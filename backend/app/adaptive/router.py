"""FastAPI routers for Adaptive UI Phase 0 (API + Browser htmx pages)."""

from __future__ import annotations

import html as html_mod
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse

from app.adaptive.benchmark import DEFAULT_BENCHMARK_CORPUS, evaluate_benchmark
from app.adaptive.oracle import SpecOracle
from app.adaptive.provenance import ProvenanceAccessError, ProvenanceService
from app.adaptive.schemas import (
    BenchmarkEvaluateRequest,
    ProvenanceStampRequest,
    TelemetryIngestRequest,
    ValidateSpecRequest,
)
from app.adaptive.telemetry import TelemetryService
from app.auth.dependencies import get_current_user, get_current_user_or_api
from app.auth.models import User
from app.sparql.client import scope_to_current_graph

logger = logging.getLogger(__name__)

api_router = APIRouter(prefix="/api/adaptive", tags=["adaptive"])
browser_router = APIRouter(prefix="/browser", tags=["adaptive-browser"])


def _get_oracle(request: Request) -> SpecOracle:
    oracle = getattr(request.app.state, "spec_oracle", None)
    if oracle is not None:
        return oracle
    return SpecOracle(
        triplestore_client=getattr(request.app.state, "triplestore_client", None),
        view_spec_service=getattr(request.app.state, "view_spec_service", None),
        dashboard_service=getattr(request.app.state, "dashboard_service", None),
        shapes_service=getattr(request.app.state, "shapes_service", None),
        prefix_registry=getattr(request.app.state, "prefix_registry", None),
    )


def _get_provenance(request: Request) -> ProvenanceService:
    svc = getattr(request.app.state, "provenance_service", None)
    if svc is not None:
        return svc
    return ProvenanceService(
        request.app.state.async_session_factory,
        dashboard_service=getattr(request.app.state, "dashboard_service", None),
        workflow_service=getattr(request.app.state, "workflow_service", None),
        rules_engine=getattr(request.app.state, "rules_engine", None),
        triplestore_client=getattr(request.app.state, "triplestore_client", None),
        view_spec_service=getattr(request.app.state, "view_spec_service", None),
        query_service=getattr(request.app.state, "query_service", None),
    )


def _get_telemetry(request: Request) -> TelemetryService:
    svc = getattr(request.app.state, "telemetry_service", None)
    if svc is not None:
        return svc
    return TelemetryService(request.app.state.async_session_factory)


# ---------------------------------------------------------------------------
# 1. Spec Validator Oracle
# ---------------------------------------------------------------------------


@api_router.post("/validate-spec")
async def validate_spec(
    request: Request,
    body: ValidateSpecRequest,
    user: User = Depends(get_current_user_or_api),
):
    """Validate a ViewSpec, DashboardSpec, WorkflowSpec, or ContextRule."""
    oracle = _get_oracle(request)
    result = await oracle.validate_spec(
        body.spec_kind,
        body.spec,
        dry_run=body.dry_run,
        user_id=user.id,
    )
    return JSONResponse(content=result.to_dict())


# ---------------------------------------------------------------------------
# 2. Provenance, Workspace History & Revert
# ---------------------------------------------------------------------------


@api_router.get("/history")
async def list_workspace_history(
    request: Request,
    spec_kind: str | None = Query(default=None),
    spec_id: str | None = Query(default=None),
    include_reverted: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(get_current_user_or_api),
):
    """List spec provenance records for the current user."""
    svc = _get_provenance(request)
    records = await svc.list_history(
        user.id,
        spec_kind=spec_kind,
        spec_id=spec_id,
        include_reverted=include_reverted,
        limit=limit,
    )
    return JSONResponse(content=[r.to_dict() for r in records])


@api_router.post("/history")
async def stamp_workspace_history(
    request: Request,
    body: ProvenanceStampRequest,
    user: User = Depends(get_current_user_or_api),
):
    """Stamp a spec creation/edit with provenance and optional live application."""
    svc = _get_provenance(request)
    try:
        if body.apply_spec:
            rec = await svc.apply_and_stamp(
                user_id=user.id,
                spec_kind=body.spec_kind,
                spec_id=body.spec_id,
                operation=body.operation,
                actor=body.actor,
                model_id=body.model_id,
                evidence_event_iris=body.evidence_event_iris,
                reason=body.reason,
                spec=body.spec,
                previous_spec=body.previous_spec,
            )
        else:
            resolved_id = (body.spec_id or "").strip() or str(
                body.spec.get("spec_iri") or body.spec.get("id") or uuid.uuid4()
            )
            rec = await svc.stamp_change(
                user_id=user.id,
                spec_kind=body.spec_kind,
                spec_id=resolved_id,
                operation=body.operation,
                actor=body.actor,
                model_id=body.model_id,
                evidence_event_iris=body.evidence_event_iris,
                reason=body.reason,
                spec_snapshot=body.spec,
                previous_spec=body.previous_spec,
            )
    except ProvenanceAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    return JSONResponse(content=rec.to_dict(), status_code=201)


@api_router.post("/history/{record_id}/revert")
async def revert_workspace_history(
    request: Request,
    record_id: str,
    user: User = Depends(get_current_user_or_api),
):
    """Revert a provenance-tracked spec change via its inverse undo_patch."""
    try:
        rid = uuid.UUID(record_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid history record ID")

    svc = _get_provenance(request)
    try:
        outcome = await svc.revert(rid, user.id, actor=f"user:{user.id}")
    except ProvenanceAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    if outcome is None:
        raise HTTPException(status_code=404, detail="History record not found")

    reverted, compensating = outcome
    return JSONResponse(
        content={
            "reverted": reverted.to_dict(),
            "compensating_record": compensating.to_dict(),
        }
    )


# ---------------------------------------------------------------------------
# 3. Immutable Everything Directory
# ---------------------------------------------------------------------------


@api_router.get("/everything")
async def everything_directory_api(
    request: Request,
    q: str | None = Query(default=None),
    user: User = Depends(get_current_user_or_api),
):
    """Return every installed and user view, dashboard, and workflow regardless of persona/demotion."""
    svc = _get_provenance(request)
    data = await svc.list_everything(user.id)
    if q and q.strip():
        needle = q.strip().lower()
        data["views"] = [
            v
            for v in data["views"]
            if needle in (v.get("label") or "").lower()
            or needle in (v.get("id") or "").lower()
            or needle in (v.get("renderer_type") or "").lower()
        ]
        data["dashboards"] = [
            d
            for d in data["dashboards"]
            if needle in (d.get("name") or "").lower()
            or needle in (d.get("description") or "").lower()
        ]
        data["workflows"] = [
            w
            for w in data["workflows"]
            if needle in (w.get("name") or "").lower()
            or needle in (w.get("description") or "").lower()
        ]
        data["totals"] = {
            "views": len(data["views"]),
            "dashboards": len(data["dashboards"]),
            "workflows": len(data["workflows"]),
        }
    return JSONResponse(content=data)


# ---------------------------------------------------------------------------
# 4. Element Usage Telemetry
# ---------------------------------------------------------------------------


@api_router.post("/telemetry")
async def ingest_telemetry(
    request: Request,
    body: TelemetryIngestRequest,
    user: User = Depends(get_current_user_or_api),
):
    """Persist one or more ViewUsageEvent rows for the current user."""
    svc = _get_telemetry(request)
    try:
        if body.events is not None:
            saved = await svc.record_batch(
                user_id=user.id,
                events=[ev.model_dump() for ev in body.events],
            )
            return JSONResponse(
                content={"recorded": len(saved), "events": [e.to_dict() for e in saved]},
                status_code=201,
            )

        if not body.target_kind or not body.target_id or not body.event_type:
            raise HTTPException(
                status_code=400,
                detail="target_kind, target_id, and event_type (or events list) are required",
            )
        saved_one = await svc.record_event(
            user_id=user.id,
            target_kind=body.target_kind,
            target_id=body.target_id,
            event_type=body.event_type,
            dwell_ms=body.dwell_ms,
            session_id=body.session_id,
            metadata=body.metadata,
        )
        return JSONResponse(
            content={"recorded": 1, "event": saved_one.to_dict()},
            status_code=201,
        )
    except ProvenanceAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@api_router.get("/telemetry")
async def list_telemetry(
    request: Request,
    target_kind: str | None = Query(default=None),
    target_id: str | None = Query(default=None),
    event_type: str | None = Query(default=None),
    session_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
    user: User = Depends(get_current_user_or_api),
):
    """List usage telemetry events for the current user."""
    svc = _get_telemetry(request)
    events = await svc.list_events(
        user.id,
        target_kind=target_kind,
        target_id=target_id,
        event_type=event_type,
        session_id=session_id,
        limit=limit,
    )
    return JSONResponse(content=[e.to_dict() for e in events])


@api_router.get("/telemetry/summary")
async def summarize_telemetry(
    request: Request,
    target_kind: str | None = Query(default=None),
    user: User = Depends(get_current_user_or_api),
):
    """Summarize per-target open, dwell, and query counts."""
    svc = _get_telemetry(request)
    summary = await svc.summarize_usage(user.id, target_kind=target_kind)
    return JSONResponse(content={"targets": summary})


# ---------------------------------------------------------------------------
# 5. Model-Edit Benchmark
# ---------------------------------------------------------------------------


@api_router.get("/benchmark/corpus")
async def benchmark_corpus(
    user: User = Depends(get_current_user_or_api),
):
    """Return the deterministic Model-Edit Benchmark corpus."""
    return JSONResponse(
        content={"cases": [c.to_dict() for c in DEFAULT_BENCHMARK_CORPUS]}
    )


@api_router.post("/benchmark/evaluate")
async def benchmark_evaluate(
    request: Request,
    body: BenchmarkEvaluateRequest | None = None,
    user: User = Depends(get_current_user_or_api),
):
    """Evaluate candidate spec patches against the Model-Edit Benchmark."""
    oracle = _get_oracle(request)
    submissions = (
        [s.model_dump() for s in body.submissions]
        if body and body.submissions is not None
        else None
    )
    case_ids = body.case_ids if body else None
    report = await evaluate_benchmark(
        submissions=submissions,
        case_ids=case_ids,
        oracle=oracle,
    )
    return JSONResponse(content=report)


# ---------------------------------------------------------------------------
# 6. Browser HTML / htmx Routes (Strict CSP)
# ---------------------------------------------------------------------------


@browser_router.get("/workspace-history")
async def workspace_history_page(
    request: Request,
    spec_kind: str | None = Query(default=None),
    user: User = Depends(get_current_user),
):
    """Render Workspace History page or htmx partial."""
    templates = request.app.state.templates
    svc = _get_provenance(request)
    records = await svc.list_history(user.id, spec_kind=spec_kind, limit=100)
    context: dict[str, Any] = {
        "request": request,
        "user": user,
        "active_page": "workspace-history",
        "records": records,
        "spec_kind_filter": spec_kind or "",
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request, "browser/workspace_history.html", context, block_name="content"
        )
    return templates.TemplateResponse(request, "browser/workspace_history.html", context)


@browser_router.post("/workspace-history/{record_id}/revert")
async def workspace_history_revert_htmx(
    request: Request,
    record_id: str,
    user: User = Depends(get_current_user),
):
    """Revert a history entry from htmx and return refreshed content."""
    try:
        rid = uuid.UUID(record_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid history record ID")

    svc = _get_provenance(request)
    error_message: str | None = None
    try:
        outcome = await svc.revert(rid, user.id, actor=f"user:{user.id}")
        if outcome is None:
            raise HTTPException(status_code=404, detail="History record not found")
    except ValueError as exc:
        error_message = str(exc)

    templates = request.app.state.templates
    records = await svc.list_history(user.id, limit=100)
    context: dict[str, Any] = {
        "request": request,
        "user": user,
        "active_page": "workspace-history",
        "records": records,
        "spec_kind_filter": "",
        "status_message": "Reverted change successfully." if not error_message else None,
        "error_message": error_message,
    }
    return templates.TemplateResponse(
        request, "browser/workspace_history.html", context, block_name="content"
    )


@browser_router.get("/everything")
async def everything_directory_page(
    request: Request,
    q: str | None = Query(default=None),
    user: User = Depends(get_current_user),
):
    """Render immutable Everything directory page or htmx partial."""
    templates = request.app.state.templates
    svc = _get_provenance(request)
    directory = await svc.list_everything(user.id)
    needle = (q or "").strip().lower()
    if needle:
        directory["views"] = [
            v
            for v in directory["views"]
            if needle in (v.get("label") or "").lower()
            or needle in (v.get("id") or "").lower()
            or needle in (v.get("renderer_type") or "").lower()
        ]
        directory["dashboards"] = [
            d
            for d in directory["dashboards"]
            if needle in (d.get("name") or "").lower()
            or needle in (d.get("description") or "").lower()
        ]
        directory["workflows"] = [
            w
            for w in directory["workflows"]
            if needle in (w.get("name") or "").lower()
            or needle in (w.get("description") or "").lower()
        ]
        directory["totals"] = {
            "views": len(directory["views"]),
            "dashboards": len(directory["dashboards"]),
            "workflows": len(directory["workflows"]),
        }

    context: dict[str, Any] = {
        "request": request,
        "user": user,
        "active_page": "everything",
        "directory": directory,
        "search_query": q or "",
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request, "browser/everything_directory.html", context, block_name="content"
        )
    return templates.TemplateResponse(
        request, "browser/everything_directory.html", context
    )


@browser_router.get("/adaptive/view")
async def adaptive_view_page(
    request: Request,
    spec_iri: str = Query(..., min_length=1),
    user: User = Depends(get_current_user),
):
    """Render a user-owned adaptive ViewSpec stored in urn:sempkm:adaptive:views."""
    svc = _get_provenance(request)
    try:
        spec = await svc.get_adaptive_view_spec(spec_iri, user.id)
    except ProvenanceAccessError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    if spec is None:
        raise HTTPException(status_code=404, detail="Adaptive view not found")

    oracle = _get_oracle(request)
    oracle_res = await oracle.validate_view_spec(spec)
    rows: list[dict[str, str]] = []
    cols: list[str] = list(spec.get("columns") or oracle_res.projected_variables or [])
    query_error: str | None = None

    client = getattr(request.app.state, "triplestore_client", None)
    sparql_query = str(spec.get("sparql_query") or "").strip()
    if client is not None and sparql_query and oracle_res.valid:
        try:
            res = await client.query(scope_to_current_graph(sparql_query))
            vars_list = res.get("head", {}).get("vars") or cols
            if vars_list and not cols:
                cols = list(vars_list)
            for b in res.get("results", {}).get("bindings", [])[:100]:
                rows.append({c: b.get(c, {}).get("value", "") for c in cols})
        except Exception as exc:
            query_error = str(exc)

    title_esc = html_mod.escape(str(spec.get("label") or spec_iri))
    renderer_esc = html_mod.escape(str(spec.get("renderer_type") or "table"))
    reading_esc = html_mod.escape(oracle_res.plain_language_reading or "")

    header_cells = "".join(f"<th>{html_mod.escape(c)}</th>" for c in cols)
    body_rows = "".join(
        "<tr>"
        + "".join(f"<td>{html_mod.escape(str(r.get(c, '')))}</td>" for c in cols)
        + "</tr>"
        for r in rows
    )
    err_html = (
        f'<div class="adaptive-view-err">{html_mod.escape(query_error)}</div>'
        if query_error
        else ""
    )
    table_html = (
        f"<table><thead><tr>{header_cells}</tr></thead><tbody>{body_rows}</tbody></table>"
        if cols
        else "<p>No columns projected.</p>"
    )
    html_body = (
        '<div class="adaptive-view-container" data-testid="adaptive-view-page">'
        f"<h2>{title_esc}</h2>"
        f'<p class="adaptive-view-meta">Renderer: <span>{renderer_esc}</span></p>'
        f'<p class="adaptive-view-reading">{reading_esc}</p>'
        f"{err_html}"
        f"{table_html}"
        '<p><a href="/browser/everything">Back to Everything</a></p>'
        "</div>"
    )
    return HTMLResponse(content=html_body)
