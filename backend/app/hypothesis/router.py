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
from .schemas import (
    DEFAULT_HYPOTHESIS_API_BASE,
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
