"""API router for Hybrid GraphRAG, Slash Tier 2 AI helpers, and Proactive Gardening."""

from __future__ import annotations

import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import (
    get_current_user_or_api,
    require_role_or_api,
    scope_required,
)
from app.auth.models import User
from app.commands.exceptions import CommandError
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_search_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.rag.embeddings import (
    LOCAL_EMBEDDING_MODEL,
    RAG_OUTBOX_SUBSCRIPTION_NAME,
    RagEntityIndexer,
)
from app.rag.gardening import GardeningService
from app.rag.models import EntityEmbedding
from app.rag.rrf import (
    extract_structured_proposals,
    find_semantic_neighbors,
    retrieve_hybrid_and_ask,
    summarize_note_text,
)
from app.rag.schemas import (
    GardeningActionResponse,
    GardeningListResponse,
    GardeningScanRequest,
    GardeningScanResponse,
    GardeningSuggestionItem,
    RagAskRequest,
    RagAskResponse,
    RagExtractRequest,
    RagExtractResponse,
    RagIndexRequest,
    RagIndexResponse,
    RagNeighborsResponse,
    RagStatusResponse,
    RagSummarizeRequest,
    RagSummarizeResponse,
)
from app.services.labels import LabelService, humanize_iri
from app.services.llm import LLMConfigService
from app.services.search import SearchService
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["rag"])


def _get_indexer(request: Request) -> RagEntityIndexer:
    indexer = getattr(request.app.state, "rag_entity_indexer", None)
    if indexer is not None:
        return indexer
    return RagEntityIndexer(
        triplestore_client=request.app.state.triplestore_client,
        session_factory=request.app.state.async_session_factory,
        label_service=getattr(request.app.state, "label_service", None),
        outbox_service=getattr(request.app.state, "outbox_service", None),
    )


def _get_gardening_service(request: Request) -> GardeningService:
    svc = getattr(request.app.state, "gardening_service", None)
    if svc is not None:
        return svc
    return GardeningService(indexer=_get_indexer(request))


async def _serialize_gardening_items(
    items,
    label_service: LabelService | None,
) -> list[GardeningSuggestionItem]:
    if not items:
        return []
    iris: list[str] = []
    for item in items:
        iris.append(item.source_iri)
        if item.target_iri:
            iris.append(item.target_iri)
    labels: dict[str, str] = {}
    if label_service is not None and iris:
        try:
            labels = await label_service.resolve_batch(list(dict.fromkeys(iris)))
        except Exception:
            pass
    out: list[GardeningSuggestionItem] = []
    for item in items:
        out.append(
            GardeningSuggestionItem(
                id=str(item.id),
                source_iri=item.source_iri,
                source_label=labels.get(item.source_iri) or humanize_iri(item.source_iri),
                target_iri=item.target_iri,
                target_label=(
                    (labels.get(item.target_iri) or humanize_iri(item.target_iri))
                    if item.target_iri
                    else ""
                ),
                suggestion_kind=item.suggestion_kind,
                predicate_iri=item.predicate_iri,
                suggested_value=item.suggested_value,
                score=item.score,
                rationale=item.rationale,
                status=item.status,
                created_at=item.created_at.isoformat() if item.created_at else None,
            )
        )
    return out


# ---------------------------------------------------------------------------
# Indexing & Status
# ---------------------------------------------------------------------------


@router.post("/rag/index", response_model=RagIndexResponse)
async def rag_index(
    request: Request,
    body: RagIndexRequest | None = None,
    user: User = Depends(get_current_user_or_api),
) -> RagIndexResponse:
    """Incrementally index entity-context embeddings (and drain EventOutbox)."""
    req = body or RagIndexRequest()
    indexer = _get_indexer(request)
    outbox_processed = 0
    if req.drain_outbox and req.iris is None:
        try:
            ob_stats = await indexer.sync_from_outbox()
            outbox_processed = int(ob_stats.get("processed", 0))
        except Exception:
            logger.debug("Outbox drain during /api/rag/index failed", exc_info=True)
    stats = await indexer.index_entities(iris=req.iris, force=req.force)
    return RagIndexResponse(
        indexed=stats["indexed"],
        skipped=stats["skipped"],
        deleted=stats["deleted"],
        total=stats["total"],
        model_id=stats["model_id"],
        outbox_processed=outbox_processed,
    )


@router.get("/rag/status", response_model=RagStatusResponse)
async def rag_status(
    request: Request,
    user: User = Depends(get_current_user_or_api),
    db: AsyncSession = Depends(get_db_session),
) -> RagStatusResponse:
    """Return embedding index count, active model, and outbox cursor status."""
    total = int(
        (await db.execute(select(func.count(EntityEmbedding.object_iri)))).scalar()
        or 0
    )
    first_model = (
        await db.execute(select(EntityEmbedding.model_id).limit(1))
    ).scalar_one_or_none()

    sub_id = None
    last_seq = 0
    outbox = getattr(request.app.state, "outbox_service", None)
    if outbox is not None:
        try:
            st = await outbox.get_status()
            for sub in st.get("subscriptions", []):
                if sub.get("name") == RAG_OUTBOX_SUBSCRIPTION_NAME:
                    sub_id = sub.get("id")
                    last_seq = int(sub.get("last_sequence", 0))
                    break
        except Exception:
            pass

    llm_cfg = await LLMConfigService().get_config(db)
    llm_configured = bool((llm_cfg.get("api_base_url") or "").strip())

    return RagStatusResponse(
        total_embeddings=total,
        model_id=first_model or LOCAL_EMBEDDING_MODEL,
        outbox_subscription_id=sub_id,
        outbox_last_sequence=last_seq,
        llm_configured=llm_configured,
    )


# ---------------------------------------------------------------------------
# Hybrid GraphRAG Ask & Alias + Semantic Neighbors / Summarize / Extract
# ---------------------------------------------------------------------------


@router.post("/rag/ask", response_model=RagAskResponse)
@router.post("/ask", response_model=RagAskResponse)
async def rag_ask(
    request: Request,
    body: RagAskRequest,
    user: User = Depends(get_current_user_or_api),
    db: AsyncSession = Depends(get_db_session),
    client: TriplestoreClient = Depends(get_triplestore_client),
    search_service: SearchService = Depends(get_search_service),
    label_service: LabelService = Depends(get_label_service),
) -> RagAskResponse:
    """Hybrid Vector + Lucene FTS + 1-hop SPARQL RRF GraphRAG question answering."""
    indexer = _get_indexer(request)
    result = await retrieve_hybrid_and_ask(
        query=body.query,
        db=db,
        triplestore_client=client,
        search_service=search_service,
        label_service=label_service,
        indexer=indexer,
        top_k=body.top_k,
        object_iri=body.object_iri,
        focus_iris=body.focus_iris,
    )
    return RagAskResponse(**result)


@router.get("/rag/neighbors", response_model=RagNeighborsResponse)
async def rag_neighbors(
    request: Request,
    iri: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=8, ge=1, le=25),
    user: User = Depends(get_current_user_or_api),
    db: AsyncSession = Depends(get_db_session),
    client: TriplestoreClient = Depends(get_triplestore_client),
    search_service: SearchService = Depends(get_search_service),
    label_service: LabelService = Depends(get_label_service),
) -> RagNeighborsResponse:
    """Return top semantic + graph neighbors for ``/suggest-links``."""
    indexer = _get_indexer(request)
    neighbors = await find_semantic_neighbors(
        db=db,
        triplestore_client=client,
        search_service=search_service,
        label_service=label_service,
        indexer=indexer,
        object_iri=iri,
        query=q,
        limit=limit,
    )
    return RagNeighborsResponse(neighbors=neighbors)


@router.post("/rag/summarize", response_model=RagSummarizeResponse)
async def rag_summarize(
    body: RagSummarizeRequest,
    user: User = Depends(get_current_user_or_api),
    db: AsyncSession = Depends(get_db_session),
) -> RagSummarizeResponse:
    """Summarize note body or selection into a ``> [!NOTE] Summary`` callout."""
    res = await summarize_note_text(text=body.text, db=db, title=body.title)
    return RagSummarizeResponse(**res)


@router.post("/rag/extract", response_model=RagExtractResponse)
async def rag_extract(
    request: Request,
    body: RagExtractRequest,
    user: User = Depends(get_current_user_or_api),
    db: AsyncSession = Depends(get_db_session),
    client: TriplestoreClient = Depends(get_triplestore_client),
    search_service: SearchService = Depends(get_search_service),
    label_service: LabelService = Depends(get_label_service),
) -> RagExtractResponse:
    """Extract reviewable claim, task, and link proposals from note text."""
    indexer = _get_indexer(request)
    neighbors = await find_semantic_neighbors(
        db=db,
        triplestore_client=client,
        search_service=search_service,
        label_service=label_service,
        indexer=indexer,
        object_iri=body.object_iri,
        query=body.text[:300],
        limit=5,
    )
    res = await extract_structured_proposals(
        text=body.text,
        db=db,
        object_iri=body.object_iri,
        title=body.title,
        neighbors=neighbors,
    )
    return RagExtractResponse(**res)


# ---------------------------------------------------------------------------
# Proactive Knowledge Gardening
# ---------------------------------------------------------------------------


@router.get("/rag/gardening", response_model=GardeningListResponse)
async def list_gardening_suggestions(
    request: Request,
    object_iri: str | None = Query(default=None),
    status: str = Query(default="pending"),
    user: User = Depends(get_current_user_or_api),
    db: AsyncSession = Depends(get_db_session),
    label_service: LabelService = Depends(get_label_service),
) -> GardeningListResponse:
    """List proactive gardening suggestions for the current user (optionally filtered by object_iri)."""
    svc = _get_gardening_service(request)
    items = await svc.list_suggestions(
        db=db,
        user_id=user.id,
        object_iri=object_iri,
        status=status,
    )
    serialized = await _serialize_gardening_items(items, label_service)
    return GardeningListResponse(suggestions=serialized)


@router.post("/rag/gardening/scan", response_model=GardeningScanResponse)
async def scan_gardening_suggestions(
    request: Request,
    body: GardeningScanRequest | None = None,
    object_iri: str | None = Query(default=None),
    user: User = Depends(get_current_user_or_api),
    db: AsyncSession = Depends(get_db_session),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
) -> GardeningScanResponse:
    """Run proactive gardening scan and return current pending suggestions."""
    req = body or GardeningScanRequest()
    target_iri = object_iri or req.object_iri
    svc = _get_gardening_service(request)
    created = await svc.scan(
        db=db,
        user_id=user.id,
        triplestore_client=client,
        object_iri=target_iri,
        limit=req.limit,
    )
    all_pending = await svc.list_suggestions(
        db=db,
        user_id=user.id,
        object_iri=target_iri,
        status="pending",
    )
    serialized = await _serialize_gardening_items(all_pending, label_service)
    return GardeningScanResponse(created=len(created), suggestions=serialized)


@router.post(
    "/rag/gardening/{suggestion_id}/approve",
    response_model=GardeningActionResponse,
    dependencies=[Depends(scope_required("commands:execute"))],
)
async def approve_gardening_suggestion(
    request: Request,
    suggestion_id: UUID,
    user: User = Depends(require_role_or_api("owner", "member")),
    db: AsyncSession = Depends(get_db_session),
    client: TriplestoreClient = Depends(get_triplestore_client),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> GardeningActionResponse:
    """Approve a gardening suggestion and commit via event-sourced command handlers."""
    svc = _get_gardening_service(request)
    shapes_service = getattr(request.app.state, "shapes_service", None)
    try:
        res = await svc.approve_suggestion(
            db=db,
            suggestion_id=suggestion_id,
            user_id=user.id,
            user_role=user.role,
            triplestore_client=client,
            validation_queue=validation_queue,
            shapes_service=shapes_service,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except CommandError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return GardeningActionResponse(**res)


@router.post(
    "/rag/gardening/{suggestion_id}/dismiss",
    response_model=GardeningActionResponse,
)
async def dismiss_gardening_suggestion(
    request: Request,
    suggestion_id: UUID,
    user: User = Depends(get_current_user_or_api),
    db: AsyncSession = Depends(get_db_session),
) -> GardeningActionResponse:
    """Dismiss a gardening suggestion."""
    svc = _get_gardening_service(request)
    try:
        res = await svc.dismiss_suggestion(
            db=db,
            suggestion_id=suggestion_id,
            user_id=user.id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return GardeningActionResponse(**res)
