"""FastAPI API & browser UI routers for Hypothes.is annotation integration."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote, unquote

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.browser._helpers import _validate_iri
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.services.labels import LabelService
from app.services.shapes import ShapesService
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue

from .client import HypothesisClient
from .discovery import (
    CANONICAL_COMPLAINT_TAGS,
    MESSAGING_TERRITORIES,
    VALID_DISCOVERY_STAGES,
    DiscoveryService,
    get_corpus_summary,
)
from .doc_feedback import DocFeedbackService, VALID_FEEDBACK_STATUSES
from .schemas import (
    BetaInterviewCreate,
    BetaInterviewResponse,
    BetaParticipantCreate,
    BetaParticipantResponse,
    BetaParticipantUpdate,
    DEFAULT_HYPOTHESIS_API_BASE,
    DiscoveryCorpusResponse,
    DiscoverySummaryResponse,
    DocFeedbackRespondRequest,
    DocFeedbackShareRequest,
    DocFeedbackShareResponse,
    DocFeedbackStatusRequest,
    DocFeedbackStatusResponse,
    HypothesisConfigResponse,
    HypothesisConfigUpdate,
    HypothesisSyncRequest,
    HypothesisSyncResponse,
    HypothesisTestResponse,
    PromoteAnnotationRequest,
    PromoteAnnotationResponse,
)
from .service import (
    HypothesisSyncService,
    get_decrypted_hypothesis_token,
    get_hypothesis_config,
    save_hypothesis_config,
)

logger = logging.getLogger(__name__)

api_router = APIRouter(prefix="/api/hypothesis", tags=["hypothesis"])
browser_router = APIRouter(prefix="/browser/hypothesis", tags=["hypothesis-ui"])


def _build_sync_service(
    client: TriplestoreClient,
    label_service: LabelService,
    shapes_service: ShapesService,
    validation_queue: AsyncValidationQueue,
) -> HypothesisSyncService:
    return HypothesisSyncService(
        client=client,
        label_service=label_service,
        shapes_service=shapes_service,
        validation_queue=validation_queue,
    )


def _build_doc_feedback_service(
    client: TriplestoreClient,
    label_service: LabelService | None = None,
    shapes_service: ShapesService | None = None,
    validation_queue: AsyncValidationQueue | None = None,
) -> DocFeedbackService:
    from app.shell.router import GUIDE_SECTIONS

    guide_files = [
        item["filename"]
        for section in GUIDE_SECTIONS
        if section.get("type") == "chapters"
        for item in section.get("items", [])
        if item.get("filename")
    ]
    return DocFeedbackService(
        client=client,
        label_service=label_service,
        shapes_service=shapes_service,
        validation_queue=validation_queue,
        guide_filenames=guide_files,
    )


# ---------------------------------------------------------------------------
# JSON REST API (/api/hypothesis/*)
# ---------------------------------------------------------------------------


@api_router.get("/config", response_model=HypothesisConfigResponse)
async def api_get_config(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> HypothesisConfigResponse:
    """Return masked per-user Hypothes.is configuration."""
    return await get_hypothesis_config(user.id, db)


@api_router.put("/config", response_model=HypothesisConfigResponse)
async def api_update_config(
    payload: HypothesisConfigUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> HypothesisConfigResponse:
    """Validate (including SSRF check) and persist per-user Hypothes.is configuration."""
    try:
        return await save_hypothesis_config(user.id, payload, db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.post("/test", response_model=HypothesisTestResponse)
async def api_test_connection(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> HypothesisTestResponse:
    """Test the configured Hypothes.is API connection and token."""
    cfg = await get_hypothesis_config(user.id, db)
    token = await get_decrypted_hypothesis_token(user.id, db)
    http_client = getattr(request.app.state, "hypothesis_http_client", None)
    try:
        client = HypothesisClient(
            api_base_url=cfg.api_base_url,
            api_token=token,
            http_client=http_client,
            validate_url=(http_client is None),
        )
    except ValueError as exc:
        return HypothesisTestResponse(ok=False, message=str(exc))
    return await client.test_connection()


@api_router.post("/sync", response_model=HypothesisSyncResponse)
async def api_sync_annotations(
    request: Request,
    payload: HypothesisSyncRequest | None = None,
    user: User = Depends(require_role("owner", "member")),
    db: AsyncSession = Depends(get_db_session),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> HypothesisSyncResponse:
    """Sync annotations from Hypothes.is API (or offline fixture payload) into RDF."""
    req = payload or HypothesisSyncRequest()
    if req.fixture_annotations is None and req.fixture_payload is None:
        app_fixtures = getattr(request.app.state, "hypothesis_fixtures", None)
        if app_fixtures is not None:
            req = req.model_copy(update={"fixture_payload": app_fixtures})

    http_client = getattr(request.app.state, "hypothesis_http_client", None)
    svc = _build_sync_service(client, label_service, shapes_service, validation_queue)
    try:
        return await svc.sync_annotations(
            user_id=user.id,
            user_role=user.role,
            db=db,
            req=req,
            http_client=http_client,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.warning("Hypothesis sync failed: %s", exc, exc_info=True)
        raise HTTPException(status_code=502, detail=f"Hypothes.is sync failed: {exc}") from exc


@api_router.get("/annotations")
async def api_list_annotations(
    resource_iri: str | None = Query(default=None),
    paper_iri: str | None = Query(default=None),
    target_uri: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> JSONResponse:
    """List synced ``oa:Annotation`` items from ``urn:sempkm:current``."""
    filter_resource = paper_iri or resource_iri
    if filter_resource:
        filter_resource = unquote(filter_resource)
        if not _validate_iri(filter_resource):
            raise HTTPException(status_code=400, detail="Invalid resource IRI")

    svc = _build_sync_service(client, label_service, shapes_service, validation_queue)
    items = await svc.list_annotations(
        resource_iri=filter_resource,
        target_uri=target_uri,
    )
    return JSONResponse(content={"annotations": items, "total": len(items)})


@api_router.post("/annotations/promote", response_model=PromoteAnnotationResponse)
async def api_promote_annotation(
    payload: PromoteAnnotationRequest,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> PromoteAnnotationResponse:
    """Promote a synced ``oa:Annotation`` into a ``res:Claim`` or ``res:Evidence``."""
    svc = _build_sync_service(client, label_service, shapes_service, validation_queue)
    try:
        return await svc.promote_annotation(
            user_id=user.id,
            user_role=user.role,
            req=payload,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.post("/docs-feedback/share", response_model=DocFeedbackShareResponse)
async def api_share_doc_feedback(
    payload: DocFeedbackShareRequest,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> DocFeedbackShareResponse:
    """Opt-in copy of consented ``urn:sempkm:doc:*`` annotations into a shared graph."""
    svc = _build_doc_feedback_service(client, label_service, shapes_service, validation_queue)
    try:
        result = await svc.share_doc_annotations(
            user_id=user.id,
            user_role=user.role,
            annotation_iris=payload.annotation_iris,
            share_all_doc_annotations=payload.share_all_doc_annotations,
            shared_graph_iri=payload.shared_graph_iri,
            graph_name=payload.graph_name,
            maintainer_webid=payload.maintainer_webid,
            notify_maintainer=payload.notify_maintainer,
        )
        return DocFeedbackShareResponse(**result)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.get("/docs-feedback/clusters")
async def api_list_doc_feedback_clusters(
    doc_slug: str | None = Query(default=None),
    status: str | None = Query(default=None),
    current_commit: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> JSONResponse:
    """Aggregate and cluster documentation feedback across current and shared graphs."""
    if status and status not in VALID_FEEDBACK_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid status filter {status!r}; expected one of {sorted(VALID_FEEDBACK_STATUSES)}",
        )
    svc = _build_doc_feedback_service(client)
    data = await svc.get_clusters(
        doc_slug_filter=doc_slug,
        status_filter=status,
        current_commit=current_commit,
    )
    return JSONResponse(content=data)


@api_router.post("/docs-feedback/clusters/{cluster_id}/respond")
async def api_respond_doc_feedback_cluster(
    cluster_id: str,
    payload: DocFeedbackRespondRequest,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> JSONResponse:
    """Record a maintainer ``oa:replying`` annotation on a feedback cluster."""
    svc = _build_doc_feedback_service(client, label_service, shapes_service, validation_queue)
    try:
        res = await svc.respond_to_cluster(
            cluster_id=cluster_id,
            body=payload.body,
            user_id=user.id,
            user_role=user.role,
            user_label=user.email or user.display_name,
            target_annotation_iri=payload.target_annotation_iri,
            target_graph=payload.target_graph,
            status=payload.status,
        )
        return JSONResponse(content=res, status_code=201)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Beta Customer Discovery & Cohort Tracking API (/api/hypothesis/discovery/*)
# ---------------------------------------------------------------------------


def _build_discovery_service(client: TriplestoreClient) -> DiscoveryService:
    return DiscoveryService(client=client)


@api_router.get("/discovery/corpus", response_model=DiscoveryCorpusResponse)
async def api_get_discovery_corpus(
    user: User = Depends(get_current_user),
) -> DiscoveryCorpusResponse:
    """Return the coded PKM complaint corpus summary and 11-tag taxonomy."""
    return DiscoveryCorpusResponse(**get_corpus_summary())


@api_router.get("/discovery/participants")
async def api_list_discovery_participants(
    stage: str | None = Query(default=None),
    cohort_wave: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> JSONResponse:
    """List beta cohort participants stored in ``urn:sempkm:beta-discovery``."""
    svc = _build_discovery_service(client)
    try:
        items = await svc.list_participants(
            stage=stage,
            cohort_wave=cohort_wave,
            tag=tag,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"participants": items, "total": len(items)})


@api_router.post("/discovery/participants", response_model=BetaParticipantResponse, status_code=201)
async def api_create_discovery_participant(
    payload: BetaParticipantCreate,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> BetaParticipantResponse:
    """Register a beta cohort participant in ``urn:sempkm:beta-discovery``."""
    svc = _build_discovery_service(client)
    try:
        created = await svc.create_participant(
            handle=payload.handle,
            channel=payload.channel,
            cohort_wave=payload.cohort_wave,
            stage=payload.stage,
            primary_tools=payload.primary_tools,
            complaint_tags=payload.complaint_tags,
            doc_feedback_webid=payload.doc_feedback_webid,
            notes=payload.notes,
        )
        return BetaParticipantResponse(**created)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.patch("/discovery/participants/{participant_id}", response_model=BetaParticipantResponse)
async def api_update_discovery_participant(
    participant_id: str,
    payload: BetaParticipantUpdate,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> BetaParticipantResponse:
    """Update a beta cohort participant's stage, tags, tools, or feedback link."""
    svc = _build_discovery_service(client)
    try:
        updated = await svc.update_participant(
            participant_id,
            handle=payload.handle,
            channel=payload.channel,
            cohort_wave=payload.cohort_wave,
            stage=payload.stage,
            primary_tools=payload.primary_tools,
            complaint_tags=payload.complaint_tags,
            doc_feedback_webid=payload.doc_feedback_webid,
            notes=payload.notes,
        )
        return BetaParticipantResponse(**updated)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.get("/discovery/interviews")
async def api_list_discovery_interviews(
    participant_id: str | None = Query(default=None),
    pain_tag: str | None = Query(default=None),
    min_evidence: int | None = Query(default=None, ge=1, le=5),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> JSONResponse:
    """List structured discovery interviews stored in ``urn:sempkm:beta-discovery``."""
    svc = _build_discovery_service(client)
    try:
        items = await svc.list_interviews(
            participant_id=participant_id,
            pain_tag=pain_tag,
            min_evidence=min_evidence,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"interviews": items, "total": len(items)})


@api_router.post("/discovery/interviews", response_model=BetaInterviewResponse, status_code=201)
async def api_create_discovery_interview(
    payload: BetaInterviewCreate,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> BetaInterviewResponse:
    """Record a structured customer discovery interview in ``urn:sempkm:beta-discovery``."""
    svc = _build_discovery_service(client)
    try:
        created = await svc.create_interview(
            participant_id=payload.participant_id,
            date=payload.date,
            evidence_score=payload.evidence_score,
            pain_tags=payload.pain_tags,
            message_resonance=payload.message_resonance,
            key_quotes=payload.key_quotes,
            follow_up_action=payload.follow_up_action,
        )
        return BetaInterviewResponse(**created)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.get("/discovery/summary", response_model=DiscoverySummaryResponse)
async def api_get_discovery_summary(
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> DiscoverySummaryResponse:
    """Return cohort funnel, weighted pain tags, Wave 1 progress, and docs-feedback cross-link."""
    svc = _build_discovery_service(client)
    doc_svc = _build_doc_feedback_service(client)
    summary = await svc.get_summary(doc_feedback_service=doc_svc)
    return DiscoverySummaryResponse(**summary)


@api_router.post("/docs-feedback/clusters/{cluster_id}/status", response_model=DocFeedbackStatusResponse)
async def api_update_doc_feedback_status(
    cluster_id: str,
    payload: DocFeedbackStatusRequest,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> DocFeedbackStatusResponse:
    """Transition a feedback cluster status (``open|responded|verify_close|closed``)."""
    svc = _build_doc_feedback_service(client, label_service, shapes_service, validation_queue)
    try:
        res = await svc.update_cluster_status(
            cluster_id=cluster_id,
            status=payload.status,
            user_id=user.id,
            user_role=user.role,
            target_graph=payload.target_graph,
        )
        return DocFeedbackStatusResponse(**res)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Beta Customer Discovery & Cohort Tracking API (/api/hypothesis/discovery/*)
# ---------------------------------------------------------------------------


def _build_discovery_service(client: TriplestoreClient) -> DiscoveryService:
    return DiscoveryService(client=client)


@api_router.get("/discovery/corpus", response_model=DiscoveryCorpusResponse)
async def api_get_discovery_corpus(
    user: User = Depends(get_current_user),
) -> DiscoveryCorpusResponse:
    """Return the coded PKM complaint corpus summary and 11-tag taxonomy."""
    return DiscoveryCorpusResponse(**get_corpus_summary())


@api_router.get("/discovery/participants")
async def api_list_discovery_participants(
    stage: str | None = Query(default=None),
    cohort_wave: str | None = Query(default=None),
    tag: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> JSONResponse:
    """List beta cohort participants stored in ``urn:sempkm:beta-discovery``."""
    svc = _build_discovery_service(client)
    try:
        items = await svc.list_participants(
            stage=stage,
            cohort_wave=cohort_wave,
            tag=tag,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"participants": items, "total": len(items)})


@api_router.post("/discovery/participants", response_model=BetaParticipantResponse, status_code=201)
async def api_create_discovery_participant(
    payload: BetaParticipantCreate,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> BetaParticipantResponse:
    """Register a beta cohort participant in ``urn:sempkm:beta-discovery``."""
    svc = _build_discovery_service(client)
    try:
        created = await svc.create_participant(
            handle=payload.handle,
            channel=payload.channel,
            cohort_wave=payload.cohort_wave,
            stage=payload.stage,
            primary_tools=payload.primary_tools,
            complaint_tags=payload.complaint_tags,
            doc_feedback_webid=payload.doc_feedback_webid,
            notes=payload.notes,
        )
        return BetaParticipantResponse(**created)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.patch("/discovery/participants/{participant_id}", response_model=BetaParticipantResponse)
async def api_update_discovery_participant(
    participant_id: str,
    payload: BetaParticipantUpdate,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> BetaParticipantResponse:
    """Update a beta cohort participant's stage, tags, tools, or feedback link."""
    svc = _build_discovery_service(client)
    try:
        updated = await svc.update_participant(
            participant_id,
            handle=payload.handle,
            channel=payload.channel,
            cohort_wave=payload.cohort_wave,
            stage=payload.stage,
            primary_tools=payload.primary_tools,
            complaint_tags=payload.complaint_tags,
            doc_feedback_webid=payload.doc_feedback_webid,
            notes=payload.notes,
        )
        return BetaParticipantResponse(**updated)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.get("/discovery/interviews")
async def api_list_discovery_interviews(
    participant_id: str | None = Query(default=None),
    pain_tag: str | None = Query(default=None),
    min_evidence: int | None = Query(default=None, ge=1, le=5),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> JSONResponse:
    """List structured discovery interviews stored in ``urn:sempkm:beta-discovery``."""
    svc = _build_discovery_service(client)
    try:
        items = await svc.list_interviews(
            participant_id=participant_id,
            pain_tag=pain_tag,
            min_evidence=min_evidence,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return JSONResponse(content={"interviews": items, "total": len(items)})


@api_router.post("/discovery/interviews", response_model=BetaInterviewResponse, status_code=201)
async def api_create_discovery_interview(
    payload: BetaInterviewCreate,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> BetaInterviewResponse:
    """Record a structured customer discovery interview in ``urn:sempkm:beta-discovery``."""
    svc = _build_discovery_service(client)
    try:
        created = await svc.create_interview(
            participant_id=payload.participant_id,
            date=payload.date,
            evidence_score=payload.evidence_score,
            pain_tags=payload.pain_tags,
            message_resonance=payload.message_resonance,
            key_quotes=payload.key_quotes,
            follow_up_action=payload.follow_up_action,
        )
        return BetaInterviewResponse(**created)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@api_router.get("/discovery/summary", response_model=DiscoverySummaryResponse)
async def api_get_discovery_summary(
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> DiscoverySummaryResponse:
    """Return cohort funnel, weighted pain tags, Wave 1 progress, and docs-feedback cross-link."""
    svc = _build_discovery_service(client)
    doc_svc = _build_doc_feedback_service(client)
    summary = await svc.get_summary(doc_feedback_service=doc_svc)
    return DiscoverySummaryResponse(**summary)


# ---------------------------------------------------------------------------
# Browser UI / htmx Routes (/browser/hypothesis/*)
# ---------------------------------------------------------------------------


@browser_router.get("/settings", response_class=HTMLResponse)
async def browser_hypothesis_settings(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """Render the Hypothes.is settings panel partial."""
    templates = request.app.state.templates
    cfg = await get_hypothesis_config(user.id, db)
    return templates.TemplateResponse(
        request,
        "browser/partials/hypothesis_settings.html",
        {
            "request": request,
            "user": user,
            "hypothesis_config": cfg,
            "hypothesis_status": None,
            "hypothesis_error": None,
        },
    )


@browser_router.post("/settings", response_class=HTMLResponse)
async def browser_save_hypothesis_settings(
    request: Request,
    username: str = Form(default=""),
    group: str = Form(default=""),
    api_base_url: str = Form(default=DEFAULT_HYPOTHESIS_API_BASE),
    api_token: str = Form(default=""),
    clear_token: str = Form(default=""),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """Save Hypothes.is settings from the settings page form."""
    templates = request.app.state.templates
    status_msg = None
    error_msg = None
    try:
        cfg = await save_hypothesis_config(
            user.id,
            HypothesisConfigUpdate(
                username=username,
                group=group,
                api_base_url=api_base_url or DEFAULT_HYPOTHESIS_API_BASE,
                api_token=api_token or None,
                clear_token=(clear_token.lower() in ("true", "1", "on", "yes")),
            ),
            db,
        )
        status_msg = "Hypothes.is settings saved."
    except ValueError as exc:
        cfg = await get_hypothesis_config(user.id, db)
        error_msg = str(exc)

    return templates.TemplateResponse(
        request,
        "browser/partials/hypothesis_settings.html",
        {
            "request": request,
            "user": user,
            "hypothesis_config": cfg,
            "hypothesis_status": status_msg,
            "hypothesis_error": error_msg,
        },
        status_code=200,
    )


@browser_router.post("/test", response_class=HTMLResponse)
async def browser_test_hypothesis(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """Test Hypothes.is API connectivity and return an HTML status badge."""
    res = await api_test_connection(request=request, user=user, db=db)
    css_cls = "hypothesis-status--ok" if res.ok else "hypothesis-status--error"
    from html import escape

    return HTMLResponse(
        content=f'<span class="hypothesis-inline-status {css_cls}" data-testid="hypothesis-test-result">{escape(res.message)}</span>'
    )


@browser_router.post("/sync")
async def browser_sync_hypothesis(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    db: AsyncSession = Depends(get_db_session),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
):
    """Trigger Hypothes.is sync from Settings (htmx HTML) or Paper Reader (JSON)."""
    content_type = request.headers.get("content-type", "").lower()
    accept = request.headers.get("accept", "").lower()
    wants_json = "application/json" in accept and not request.headers.get("HX-Request")

    req_kwargs: dict[str, Any] = {}
    if "application/json" in content_type:
        body = await request.json()
        if isinstance(body, dict):
            req_kwargs = body
    else:
        form = await request.form()
        raw_fixture = str(form.get("fixture_payload") or "").strip()
        if raw_fixture:
            req_kwargs["fixture_payload"] = raw_fixture
        if form.get("paper_iri"):
            req_kwargs["paper_iri"] = str(form.get("paper_iri"))
        if form.get("uri"):
            req_kwargs["uri"] = str(form.get("uri"))
        if str(form.get("force") or "").lower() in ("true", "1", "on"):
            req_kwargs["force"] = True

    sync_req = HypothesisSyncRequest(**req_kwargs)
    if sync_req.fixture_annotations is None and sync_req.fixture_payload is None:
        app_fixtures = getattr(request.app.state, "hypothesis_fixtures", None)
        if app_fixtures is not None:
            sync_req = sync_req.model_copy(update={"fixture_payload": app_fixtures})

    http_client = getattr(request.app.state, "hypothesis_http_client", None)
    svc = _build_sync_service(client, label_service, shapes_service, validation_queue)

    status_msg = None
    error_msg = None
    result: HypothesisSyncResponse | None = None
    try:
        result = await svc.sync_annotations(
            user_id=user.id,
            user_role=user.role,
            db=db,
            req=sync_req,
            http_client=http_client,
        )
        status_msg = (
            f"Synced {result.fetched} annotation(s): "
            f"{result.created} created, {result.updated} updated, "
            f"{result.skipped} unchanged, {result.linked} auto-linked."
        )
    except Exception as exc:
        error_msg = str(exc)

    if wants_json:
        if error_msg or result is None:
            raise HTTPException(status_code=400, detail=error_msg or "Sync failed")
        return JSONResponse(content=result.model_dump())

    templates = request.app.state.templates
    cfg = await get_hypothesis_config(user.id, db)
    return templates.TemplateResponse(
        request,
        "browser/partials/hypothesis_settings.html",
        {
            "request": request,
            "user": user,
            "hypothesis_config": cfg,
            "hypothesis_status": status_msg,
            "hypothesis_error": error_msg,
        },
        status_code=200,
    )


@browser_router.get("/paper-annotations", response_class=HTMLResponse)
async def browser_paper_annotations_panel(
    request: Request,
    iri: str = Query(...),
    safe_id: str = Query(default=""),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> HTMLResponse:
    """Render the synced Hypothes.is annotations sidebar partial for a ``res:Paper``."""
    from app.browser.research import load_paper_reader_context

    decoded_iri = unquote(iri)
    if not _validate_iri(decoded_iri):
        raise HTTPException(status_code=400, detail="Invalid paper IRI")

    ctx = await load_paper_reader_context(
        paper_iri=decoded_iri,
        client=client,
        label_service=label_service,
    )
    computed_safe_id = safe_id or quote(decoded_iri, safe="").replace("%", "_")
    templates = request.app.state.templates
    return templates.TemplateResponse(
        request,
        "browser/partials/hypothesis_annotations_panel.html",
        {
            "request": request,
            "user": user,
            "safe_id": computed_safe_id,
            **ctx,
        },
    )


@browser_router.post("/promote")
async def browser_promote_annotation(
    payload: PromoteAnnotationRequest,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> JSONResponse:
    """Promote an annotation to a Claim or Evidence from the Paper Reader sidebar."""
    svc = _build_sync_service(client, label_service, shapes_service, validation_queue)
    try:
        res = await svc.promote_annotation(
            user_id=user.id,
            user_role=user.role,
            req=payload,
        )
        return JSONResponse(content=res.model_dump(), status_code=201)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def _render_docs_feedback_dashboard(
    request: Request,
    *,
    user: User,
    client: TriplestoreClient,
    doc_slug: str | None = None,
    status_filter: str | None = None,
    current_commit: str | None = None,
    feedback_status: str | None = None,
    feedback_error: str | None = None,
) -> HTMLResponse:
    svc = _build_doc_feedback_service(client)
    data = await svc.get_clusters(
        doc_slug_filter=doc_slug,
        status_filter=status_filter,
        current_commit=current_commit,
    )
    templates = request.app.state.templates
    ctx = {
        "request": request,
        "user": user,
        "active_page": "docs-feedback",
        "clusters": data["clusters"],
        "total_clusters": data["total_clusters"],
        "total_annotations": data["total_annotations"],
        "current_commit": data["current_commit"],
        "doc_slug_filter": doc_slug or "",
        "status_filter": status_filter or "",
        "feedback_status": feedback_status,
        "feedback_error": feedback_error,
        "valid_statuses": ["open", "responded", "verify_close", "closed"],
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request,
            "browser/doc_feedback_clusters.html",
            ctx,
            block_name="content",
        )
    return templates.TemplateResponse(
        request,
        "browser/doc_feedback_clusters.html",
        ctx,
    )


@browser_router.get("/docs-feedback", response_class=HTMLResponse)
async def browser_docs_feedback_dashboard(
    request: Request,
    doc_slug: str | None = Query(default=None),
    status: str | None = Query(default=None),
    current_commit: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Render the strict-CSP htmx maintainer docs-feedback triage dashboard."""
    clean_status = status if status in VALID_FEEDBACK_STATUSES else None
    return await _render_docs_feedback_dashboard(
        request,
        user=user,
        client=client,
        doc_slug=doc_slug,
        status_filter=clean_status,
        current_commit=current_commit,
    )


@browser_router.post("/docs-feedback/share", response_class=HTMLResponse)
async def browser_share_doc_feedback(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> HTMLResponse:
    """Opt-in share selected/consented doc annotations from the triage dashboard."""
    form = await request.form()
    ann_iris = [str(v).strip() for v in form.getlist("annotation_iris") if str(v).strip()]
    share_all = str(form.get("share_all_doc_annotations") or "").lower() in ("true", "1", "on", "yes")
    maintainer_webid = str(form.get("maintainer_webid") or "").strip() or None
    shared_graph_iri = str(form.get("shared_graph_iri") or "").strip() or None

    svc = _build_doc_feedback_service(client, label_service, shapes_service, validation_queue)
    status_msg = None
    error_msg = None
    try:
        res = await svc.share_doc_annotations(
            user_id=user.id,
            user_role=user.role,
            annotation_iris=ann_iris,
            share_all_doc_annotations=share_all,
            shared_graph_iri=shared_graph_iri,
            maintainer_webid=maintainer_webid,
            notify_maintainer=bool(maintainer_webid),
        )
        status_msg = (
            f"Shared {res['shared_count']} doc annotation(s) to {res['shared_graph_iri']} "
            f"(LDN: {res['ldn_status']})."
        )
    except Exception as exc:
        error_msg = str(exc)

    return await _render_docs_feedback_dashboard(
        request,
        user=user,
        client=client,
        feedback_status=status_msg,
        feedback_error=error_msg,
    )


async def _render_discovery_hub(
    request: Request,
    *,
    user: User,
    client: TriplestoreClient,
    stage_filter: str | None = None,
    wave_filter: str | None = None,
    discovery_status: str | None = None,
    discovery_error: str | None = None,
) -> HTMLResponse:
    svc = _build_discovery_service(client)
    doc_svc = _build_doc_feedback_service(client)
    corpus = get_corpus_summary()
    participants = await svc.list_participants(
        stage=stage_filter if stage_filter in VALID_DISCOVERY_STAGES else None,
        cohort_wave=wave_filter or None,
    )
    all_participants = (
        participants
        if not stage_filter and not wave_filter
        else await svc.list_participants()
    )
    interviews = await svc.list_interviews()
    summary = await svc.get_summary(doc_feedback_service=doc_svc)

    templates = request.app.state.templates
    ctx = {
        "request": request,
        "user": user,
        "active_page": "beta-discovery",
        "corpus": corpus,
        "summary": summary,
        "participants": participants,
        "all_participants": all_participants,
        "interviews": interviews,
        "valid_stages": list(VALID_DISCOVERY_STAGES),
        "canonical_tags": list(CANONICAL_COMPLAINT_TAGS),
        "messaging_territories": MESSAGING_TERRITORIES,
        "stage_filter": stage_filter or "",
        "wave_filter": wave_filter or "",
        "discovery_status": discovery_status,
        "discovery_error": discovery_error,
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request,
            "browser/beta_discovery_hub.html",
            ctx,
            block_name="content",
        )
    return templates.TemplateResponse(
        request,
        "browser/beta_discovery_hub.html",
        ctx,
    )


@browser_router.get("/discovery", response_class=HTMLResponse)
async def browser_beta_discovery_hub(
    request: Request,
    stage: str | None = Query(default=None),
    cohort_wave: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Render the strict-CSP htmx Beta Customer Discovery Hub dashboard."""
    clean_stage = stage if stage in VALID_DISCOVERY_STAGES else None
    return await _render_discovery_hub(
        request,
        user=user,
        client=client,
        stage_filter=clean_stage,
        wave_filter=(cohort_wave or "").strip() or None,
    )


@browser_router.post("/discovery/participants", response_class=HTMLResponse)
async def browser_create_discovery_participant(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Create a beta cohort participant from the discovery hub htmx form."""
    form = await request.form()
    handle = str(form.get("handle") or "").strip()
    channel = str(form.get("channel") or "direct").strip() or "direct"
    cohort_wave = str(form.get("cohort_wave") or "wave-1").strip() or "wave-1"
    stage = str(form.get("stage") or "recruited").strip() or "recruited"
    raw_tools = str(form.get("primary_tools") or "")
    primary_tools = [t.strip() for t in raw_tools.split(",") if t.strip()]
    complaint_tags = [str(v).strip() for v in form.getlist("complaint_tags") if str(v).strip()]
    doc_feedback_webid = str(form.get("doc_feedback_webid") or "").strip() or None
    notes = str(form.get("notes") or "").strip() or None

    svc = _build_discovery_service(client)
    status_msg = None
    error_msg = None
    try:
        created = await svc.create_participant(
            handle=handle,
            channel=channel,
            cohort_wave=cohort_wave,
            stage=stage,
            primary_tools=primary_tools,
            complaint_tags=complaint_tags,
            doc_feedback_webid=doc_feedback_webid,
            notes=notes,
        )
        status_msg = f"Registered participant {created['handle']} ({created['stage']})."
    except Exception as exc:
        error_msg = str(exc)

    return await _render_discovery_hub(
        request,
        user=user,
        client=client,
        discovery_status=status_msg,
        discovery_error=error_msg,
    )


@browser_router.post("/discovery/participants/{participant_id}/stage", response_class=HTMLResponse)
async def browser_update_discovery_participant_stage(
    participant_id: str,
    request: Request,
    stage: str = Form(...),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Advance or update a cohort participant's pipeline stage via htmx."""
    svc = _build_discovery_service(client)
    status_msg = None
    error_msg = None
    try:
        updated = await svc.update_participant(participant_id, stage=stage)
        status_msg = f"Updated {updated['handle']} stage to {updated['stage']}."
    except Exception as exc:
        error_msg = str(exc)

    return await _render_discovery_hub(
        request,
        user=user,
        client=client,
        discovery_status=status_msg,
        discovery_error=error_msg,
    )


@browser_router.post("/discovery/interviews", response_class=HTMLResponse)
async def browser_create_discovery_interview(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Record a structured customer discovery interview note via htmx."""
    form = await request.form()
    participant_id = str(form.get("participant_id") or "").strip()
    date = str(form.get("date") or "").strip()
    raw_score = str(form.get("evidence_score") or "3").strip()
    pain_tags = [str(v).strip() for v in form.getlist("pain_tags") if str(v).strip()]
    message_resonance = str(form.get("message_resonance") or "").strip()
    key_quotes = str(form.get("key_quotes") or "").strip()
    follow_up_action = str(form.get("follow_up_action") or "").strip()

    svc = _build_discovery_service(client)
    status_msg = None
    error_msg = None
    try:
        score = int(raw_score)
        created = await svc.create_interview(
            participant_id=participant_id,
            date=date,
            evidence_score=score,
            pain_tags=pain_tags,
            message_resonance=message_resonance,
            key_quotes=key_quotes,
            follow_up_action=follow_up_action,
        )
        status_msg = (
            f"Recorded interview {created['id']} for {created['participant_handle']} "
            f"(evidence {created['evidence_score']}/5)."
        )
    except Exception as exc:
        error_msg = str(exc)

    return await _render_discovery_hub(
        request,
        user=user,
        client=client,
        discovery_status=status_msg,
        discovery_error=error_msg,
    )


@browser_router.post("/docs-feedback/clusters/{cluster_id}/respond", response_class=HTMLResponse)
async def browser_respond_doc_feedback_cluster(
    cluster_id: str,
    request: Request,
    body: str = Form(default=""),
    target_annotation_iri: str = Form(default=""),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> HTMLResponse:
    """Record a maintainer reply from the htmx triage dashboard."""
    svc = _build_doc_feedback_service(client, label_service, shapes_service, validation_queue)
    status_msg = None
    error_msg = None
    try:
        await svc.respond_to_cluster(
            cluster_id=cluster_id,
            body=body,
            user_id=user.id,
            user_role=user.role,
            user_label=user.email or user.display_name,
            target_annotation_iri=target_annotation_iri or None,
        )
        status_msg = f"Recorded maintainer reply on cluster {cluster_id}."
    except Exception as exc:
        error_msg = str(exc)

    return await _render_docs_feedback_dashboard(
        request,
        user=user,
        client=client,
        feedback_status=status_msg,
        feedback_error=error_msg,
    )


async def _render_discovery_hub(
    request: Request,
    *,
    user: User,
    client: TriplestoreClient,
    stage_filter: str | None = None,
    wave_filter: str | None = None,
    discovery_status: str | None = None,
    discovery_error: str | None = None,
) -> HTMLResponse:
    svc = _build_discovery_service(client)
    doc_svc = _build_doc_feedback_service(client)
    corpus = get_corpus_summary()
    participants = await svc.list_participants(
        stage=stage_filter if stage_filter in VALID_DISCOVERY_STAGES else None,
        cohort_wave=wave_filter or None,
    )
    all_participants = (
        participants
        if not stage_filter and not wave_filter
        else await svc.list_participants()
    )
    interviews = await svc.list_interviews()
    summary = await svc.get_summary(doc_feedback_service=doc_svc)

    templates = request.app.state.templates
    ctx = {
        "request": request,
        "user": user,
        "active_page": "beta-discovery",
        "corpus": corpus,
        "summary": summary,
        "participants": participants,
        "all_participants": all_participants,
        "interviews": interviews,
        "valid_stages": list(VALID_DISCOVERY_STAGES),
        "canonical_tags": list(CANONICAL_COMPLAINT_TAGS),
        "messaging_territories": MESSAGING_TERRITORIES,
        "stage_filter": stage_filter or "",
        "wave_filter": wave_filter or "",
        "discovery_status": discovery_status,
        "discovery_error": discovery_error,
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request,
            "browser/beta_discovery_hub.html",
            ctx,
            block_name="content",
        )
    return templates.TemplateResponse(
        request,
        "browser/beta_discovery_hub.html",
        ctx,
    )


@browser_router.get("/discovery", response_class=HTMLResponse)
async def browser_beta_discovery_hub(
    request: Request,
    stage: str | None = Query(default=None),
    cohort_wave: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Render the strict-CSP htmx Beta Customer Discovery Hub dashboard."""
    clean_stage = stage if stage in VALID_DISCOVERY_STAGES else None
    return await _render_discovery_hub(
        request,
        user=user,
        client=client,
        stage_filter=clean_stage,
        wave_filter=(cohort_wave or "").strip() or None,
    )


@browser_router.post("/discovery/participants", response_class=HTMLResponse)
async def browser_create_discovery_participant(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Create a beta cohort participant from the discovery hub htmx form."""
    form = await request.form()
    handle = str(form.get("handle") or "").strip()
    channel = str(form.get("channel") or "direct").strip() or "direct"
    cohort_wave = str(form.get("cohort_wave") or "wave-1").strip() or "wave-1"
    stage = str(form.get("stage") or "recruited").strip() or "recruited"
    raw_tools = str(form.get("primary_tools") or "")
    primary_tools = [t.strip() for t in raw_tools.split(",") if t.strip()]
    complaint_tags = [str(v).strip() for v in form.getlist("complaint_tags") if str(v).strip()]
    doc_feedback_webid = str(form.get("doc_feedback_webid") or "").strip() or None
    notes = str(form.get("notes") or "").strip() or None

    svc = _build_discovery_service(client)
    status_msg = None
    error_msg = None
    try:
        created = await svc.create_participant(
            handle=handle,
            channel=channel,
            cohort_wave=cohort_wave,
            stage=stage,
            primary_tools=primary_tools,
            complaint_tags=complaint_tags,
            doc_feedback_webid=doc_feedback_webid,
            notes=notes,
        )
        status_msg = f"Registered participant {created['handle']} ({created['stage']})."
    except Exception as exc:
        error_msg = str(exc)

    return await _render_discovery_hub(
        request,
        user=user,
        client=client,
        discovery_status=status_msg,
        discovery_error=error_msg,
    )


@browser_router.post("/discovery/participants/{participant_id}/stage", response_class=HTMLResponse)
async def browser_update_discovery_participant_stage(
    participant_id: str,
    request: Request,
    stage: str = Form(...),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Advance or update a cohort participant's pipeline stage via htmx."""
    svc = _build_discovery_service(client)
    status_msg = None
    error_msg = None
    try:
        updated = await svc.update_participant(participant_id, stage=stage)
        status_msg = f"Updated {updated['handle']} stage to {updated['stage']}."
    except Exception as exc:
        error_msg = str(exc)

    return await _render_discovery_hub(
        request,
        user=user,
        client=client,
        discovery_status=status_msg,
        discovery_error=error_msg,
    )


@browser_router.post("/discovery/interviews", response_class=HTMLResponse)
async def browser_create_discovery_interview(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Record a structured customer discovery interview note via htmx."""
    form = await request.form()
    participant_id = str(form.get("participant_id") or "").strip()
    date = str(form.get("date") or "").strip()
    raw_score = str(form.get("evidence_score") or "3").strip()
    pain_tags = [str(v).strip() for v in form.getlist("pain_tags") if str(v).strip()]
    message_resonance = str(form.get("message_resonance") or "").strip()
    key_quotes = str(form.get("key_quotes") or "").strip()
    follow_up_action = str(form.get("follow_up_action") or "").strip()

    svc = _build_discovery_service(client)
    status_msg = None
    error_msg = None
    try:
        score = int(raw_score)
        created = await svc.create_interview(
            participant_id=participant_id,
            date=date,
            evidence_score=score,
            pain_tags=pain_tags,
            message_resonance=message_resonance,
            key_quotes=key_quotes,
            follow_up_action=follow_up_action,
        )
        status_msg = (
            f"Recorded interview {created['id']} for {created['participant_handle']} "
            f"(evidence {created['evidence_score']}/5)."
        )
    except Exception as exc:
        error_msg = str(exc)

    return await _render_discovery_hub(
        request,
        user=user,
        client=client,
        discovery_status=status_msg,
        discovery_error=error_msg,
    )


@browser_router.post("/docs-feedback/clusters/{cluster_id}/status", response_class=HTMLResponse)
async def browser_update_doc_feedback_status(
    cluster_id: str,
    request: Request,
    status: str = Form(...),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    shapes_service: ShapesService = Depends(get_shapes_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
) -> HTMLResponse:
    """Transition cluster workflow status from the htmx triage dashboard."""
    svc = _build_doc_feedback_service(client, label_service, shapes_service, validation_queue)
    status_msg = None
    error_msg = None
    try:
        await svc.update_cluster_status(
            cluster_id=cluster_id,
            status=status,
            user_id=user.id,
            user_role=user.role,
        )
        status_msg = f"Updated cluster {cluster_id} status to {status}."
    except Exception as exc:
        error_msg = str(exc)

    return await _render_docs_feedback_dashboard(
        request,
        user=user,
        client=client,
        feedback_status=status_msg,
        feedback_error=error_msg,
    )


async def _render_discovery_hub(
    request: Request,
    *,
    user: User,
    client: TriplestoreClient,
    stage_filter: str | None = None,
    wave_filter: str | None = None,
    discovery_status: str | None = None,
    discovery_error: str | None = None,
) -> HTMLResponse:
    svc = _build_discovery_service(client)
    doc_svc = _build_doc_feedback_service(client)
    corpus = get_corpus_summary()
    participants = await svc.list_participants(
        stage=stage_filter if stage_filter in VALID_DISCOVERY_STAGES else None,
        cohort_wave=wave_filter or None,
    )
    all_participants = (
        participants
        if not stage_filter and not wave_filter
        else await svc.list_participants()
    )
    interviews = await svc.list_interviews()
    summary = await svc.get_summary(doc_feedback_service=doc_svc)

    templates = request.app.state.templates
    ctx = {
        "request": request,
        "user": user,
        "active_page": "beta-discovery",
        "corpus": corpus,
        "summary": summary,
        "participants": participants,
        "all_participants": all_participants,
        "interviews": interviews,
        "valid_stages": list(VALID_DISCOVERY_STAGES),
        "canonical_tags": list(CANONICAL_COMPLAINT_TAGS),
        "messaging_territories": MESSAGING_TERRITORIES,
        "stage_filter": stage_filter or "",
        "wave_filter": wave_filter or "",
        "discovery_status": discovery_status,
        "discovery_error": discovery_error,
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request,
            "browser/beta_discovery_hub.html",
            ctx,
            block_name="content",
        )
    return templates.TemplateResponse(
        request,
        "browser/beta_discovery_hub.html",
        ctx,
    )


@browser_router.get("/discovery", response_class=HTMLResponse)
async def browser_beta_discovery_hub(
    request: Request,
    stage: str | None = Query(default=None),
    cohort_wave: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Render the strict-CSP htmx Beta Customer Discovery Hub dashboard."""
    clean_stage = stage if stage in VALID_DISCOVERY_STAGES else None
    return await _render_discovery_hub(
        request,
        user=user,
        client=client,
        stage_filter=clean_stage,
        wave_filter=(cohort_wave or "").strip() or None,
    )


@browser_router.post("/discovery/participants", response_class=HTMLResponse)
async def browser_create_discovery_participant(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Create a beta cohort participant from the discovery hub htmx form."""
    form = await request.form()
    handle = str(form.get("handle") or "").strip()
    channel = str(form.get("channel") or "direct").strip() or "direct"
    cohort_wave = str(form.get("cohort_wave") or "wave-1").strip() or "wave-1"
    stage = str(form.get("stage") or "recruited").strip() or "recruited"
    raw_tools = str(form.get("primary_tools") or "")
    primary_tools = [t.strip() for t in raw_tools.split(",") if t.strip()]
    complaint_tags = [str(v).strip() for v in form.getlist("complaint_tags") if str(v).strip()]
    doc_feedback_webid = str(form.get("doc_feedback_webid") or "").strip() or None
    notes = str(form.get("notes") or "").strip() or None

    svc = _build_discovery_service(client)
    status_msg = None
    error_msg = None
    try:
        created = await svc.create_participant(
            handle=handle,
            channel=channel,
            cohort_wave=cohort_wave,
            stage=stage,
            primary_tools=primary_tools,
            complaint_tags=complaint_tags,
            doc_feedback_webid=doc_feedback_webid,
            notes=notes,
        )
        status_msg = f"Registered participant {created['handle']} ({created['stage']})."
    except Exception as exc:
        error_msg = str(exc)

    return await _render_discovery_hub(
        request,
        user=user,
        client=client,
        discovery_status=status_msg,
        discovery_error=error_msg,
    )


@browser_router.post("/discovery/participants/{participant_id}/stage", response_class=HTMLResponse)
async def browser_update_discovery_participant_stage(
    participant_id: str,
    request: Request,
    stage: str = Form(...),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Advance or update a cohort participant's pipeline stage via htmx."""
    svc = _build_discovery_service(client)
    status_msg = None
    error_msg = None
    try:
        updated = await svc.update_participant(participant_id, stage=stage)
        status_msg = f"Updated {updated['handle']} stage to {updated['stage']}."
    except Exception as exc:
        error_msg = str(exc)

    return await _render_discovery_hub(
        request,
        user=user,
        client=client,
        discovery_status=status_msg,
        discovery_error=error_msg,
    )


@browser_router.post("/discovery/interviews", response_class=HTMLResponse)
async def browser_create_discovery_interview(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Record a structured customer discovery interview note via htmx."""
    form = await request.form()
    participant_id = str(form.get("participant_id") or "").strip()
    date = str(form.get("date") or "").strip()
    raw_score = str(form.get("evidence_score") or "3").strip()
    pain_tags = [str(v).strip() for v in form.getlist("pain_tags") if str(v).strip()]
    message_resonance = str(form.get("message_resonance") or "").strip()
    key_quotes = str(form.get("key_quotes") or "").strip()
    follow_up_action = str(form.get("follow_up_action") or "").strip()

    svc = _build_discovery_service(client)
    status_msg = None
    error_msg = None
    try:
        score = int(raw_score)
        created = await svc.create_interview(
            participant_id=participant_id,
            date=date,
            evidence_score=score,
            pain_tags=pain_tags,
            message_resonance=message_resonance,
            key_quotes=key_quotes,
            follow_up_action=follow_up_action,
        )
        status_msg = (
            f"Recorded interview {created['id']} for {created['participant_handle']} "
            f"(evidence {created['evidence_score']}/5)."
        )
    except Exception as exc:
        error_msg = str(exc)

    return await _render_discovery_hub(
        request,
        user=user,
        client=client,
        discovery_status=status_msg,
        discovery_error=error_msg,
    )
