"""Workflow router — runner UI, builder, and API endpoints for WorkflowSpec.

Provides:
- GET /browser/workflow/explorer — workflow explorer sidebar section
- GET /browser/workflow/new — workflow builder form (create mode)
- GET /browser/workflow/{id}/edit — workflow builder form (edit mode)
- GET /browser/workflow/{id}/run — render workflow runner (stepper + step content)
- GET /browser/workflow/{id}/step/{index} — render individual step content
- GET /api/workflow — list user's workflows (JSON)
- POST /api/workflow — create workflow (JSON)
- PATCH /api/workflow/{id} — update workflow (JSON)
- DELETE /api/workflow/{id} — delete workflow
"""

from dataclasses import asdict
import html
import logging
from urllib.parse import quote
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

from app.adaptive.mining import export_workflow_bpmn
from app.auth.dependencies import get_current_user, get_current_user_or_api
from app.auth.models import User
from app.workflow.service import WorkflowService, WorkflowData, WorkflowRunData
from app.workflow.models import VALID_STEP_TYPES

logger = logging.getLogger(__name__)

browser_router = APIRouter(prefix="/browser/workflow", tags=["workflow"])
api_router = APIRouter(prefix="/api/workflow", tags=["workflow-api"])


def _get_workflow_service(request: Request) -> WorkflowService:
    """Get workflow service from app state."""
    return request.app.state.workflow_service


# ---------------------------------------------------------------------------
# Browser routes (htmx partials)
# ---------------------------------------------------------------------------


@browser_router.get("/explorer")
async def workflow_explorer(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Render WORKFLOWS section content for the explorer sidebar."""
    templates = request.app.state.templates
    service = _get_workflow_service(request)
    workflows = await service.list_for_user(user.id)
    context = {
        "request": request,
        "workflows": workflows,
    }
    return templates.TemplateResponse(
        request, "browser/workflow_explorer.html", context
    )


@browser_router.get("/new")
async def workflow_builder_new(
    request: Request,
    user: User = Depends(get_current_user),
):
    """Render workflow builder form in create mode (empty fields)."""
    templates = request.app.state.templates
    context = {
        "request": request,
        "workflow": None,
        "valid_step_types": sorted(VALID_STEP_TYPES),
    }
    return templates.TemplateResponse(
        request, "browser/workflow_builder.html", context
    )


@browser_router.get("/{workflow_id}/edit")
async def workflow_builder_edit(
    request: Request,
    workflow_id: str,
    user: User = Depends(get_current_user),
):
    """Render workflow builder form in edit mode (pre-populated fields)."""
    templates = request.app.state.templates
    service = _get_workflow_service(request)

    try:
        wid = uuid.UUID(workflow_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid workflow ID")

    workflow = await service.get(wid)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")

    context = {
        "request": request,
        "workflow": workflow,
        "valid_step_types": sorted(VALID_STEP_TYPES),
    }
    return templates.TemplateResponse(
        request, "browser/workflow_builder.html", context
    )


@browser_router.get("/{workflow_id}/run")
async def run_workflow(
    request: Request,
    workflow_id: str,
    run_id: str | None = Query(default=None),
    case_id: str | None = Query(default=None),
    session_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
):
    """Render the workflow runner with stepper bar and first step content."""
    templates = request.app.state.templates
    service = _get_workflow_service(request)

    try:
        wid = uuid.UUID(workflow_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid workflow ID")

    workflow = await service.get(wid)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")

    if not workflow.steps:
        return HTMLResponse('<div class="workflow-empty">This workflow has no steps defined.</div>')

    active_run: WorkflowRunData | None = None
    if hasattr(service, "start_run"):
        try:
            if run_id:
                try:
                    active_run = await service.get_run(uuid.UUID(run_id), user.id)
                except ValueError:
                    active_run = None
            if active_run is None:
                active_run = await service.start_run(
                    wid, user.id, case_id=case_id, session_id=session_id
                )
        except Exception:
            logger.warning("Failed to persist WorkflowRun for %s", workflow_id, exc_info=True)

    # Build step metadata for stepper bar
    step_meta = []
    for i, step in enumerate(workflow.steps):
        step_meta.append({
            "index": i,
            "label": step.get("label", f"Step {i + 1}"),
            "type": step.get("type", "view"),
        })

    context = {
        "request": request,
        "workflow": workflow,
        "steps": step_meta,
        "total_steps": len(workflow.steps),
        "workflow_id": workflow_id,
        "run": active_run,
        "run_id": active_run.id if active_run else "",
    }

    return templates.TemplateResponse(
        request, "browser/workflow_runner.html", context
    )


@browser_router.get("/{workflow_id}/step/{step_index}")
async def render_step(
    request: Request,
    workflow_id: str,
    step_index: int,
    run_id: str | None = Query(default=None),
    user: User = Depends(get_current_user),
):
    """Render a single workflow step's content.

    Step types:
    - view: loads a ViewSpec via htmx
    - dashboard: loads a dashboard via htmx
    - form: loads a SHACL create form via htmx
    """
    service = _get_workflow_service(request)

    try:
        wid = uuid.UUID(workflow_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid workflow ID")

    workflow = await service.get(wid)
    if not workflow:
        raise HTTPException(status_code=404, detail="Workflow not found")

    if step_index < 0 or step_index >= len(workflow.steps):
        raise HTTPException(status_code=404, detail="Step not found")

    if run_id and hasattr(service, "advance_run"):
        try:
            await service.advance_run(
                uuid.UUID(run_id),
                user.id,
                step_index,
                event="step_rendered",
            )
        except Exception:
            logger.warning("Failed to advance WorkflowRun %s", run_id, exc_info=True)

    step = workflow.steps[step_index]
    step_type = step.get("type", "view")
    config = step.get("config", {})

    if step_type == "view":
        spec_iri = (config.get("spec_iri") or "").strip()
        renderer = (config.get("renderer_type") or "table").strip() or "table"
        if not spec_iri:
            view_url = f"/browser/views/generic/{quote(renderer, safe='')}"
        elif spec_iri.startswith("generic:"):
            parts = spec_iri.split(":", 2)
            gen_renderer = parts[1] if len(parts) > 1 and parts[1] else renderer
            gen_type = parts[2] if len(parts) > 2 else ""
            view_url = f"/browser/views/generic/{quote(gen_renderer, safe='')}"
            if gen_type:
                view_url += f"?type={quote(gen_type, safe='')}"
        else:
            view_url = f"/browser/views/{quote(renderer, safe='')}/{quote(spec_iri, safe='')}"
        return HTMLResponse(
            f'<div class="workflow-step workflow-step-view"'
            f' hx-get="{view_url}" hx-trigger="load" hx-swap="innerHTML">'
            f'<div class="workflow-step-loading">Loading view...</div></div>'
        )

    elif step_type == "dashboard":
        dashboard_id = config.get("dashboard_id", "")
        if not dashboard_id and config.get("dashboard_name"):
            dash_svc = getattr(request.app.state, "dashboard_service", None)
            if dash_svc is not None:
                try:
                    user_dashes = await dash_svc.list_for_user(user.id)
                    match = next(
                        (d for d in user_dashes if d.name == config.get("dashboard_name")),
                        None,
                    )
                    if match is not None:
                        dashboard_id = str(match.id)
                except Exception:
                    logger.debug("workflow render_step: fallback dashboard_name lookup failed", exc_info=True)
        if not dashboard_id:
            return HTMLResponse('<div class="workflow-step-error">No dashboard configured for this step.</div>')
        dash_url = f"/browser/dashboard/{quote(str(dashboard_id), safe='')}"
        return HTMLResponse(
            f'<div class="workflow-step workflow-step-dashboard"'
            f' hx-get="{dash_url}" hx-trigger="load" hx-swap="innerHTML">'
            f'<div class="workflow-step-loading">Loading dashboard...</div></div>'
        )

    elif step_type == "form":
        target_class = (config.get("target_class") or "").strip()
        if not target_class:
            # No pre-selected target class: show an inline type picker so users
            # can pick any installed type and fill its create form right inside this step.
            shapes_service = getattr(request.app.state, "shapes_service", None)
            available_types: list[dict] = []
            if shapes_service is not None:
                try:
                    from app.browser._helpers import get_hidden_types
                    available_types = await shapes_service.get_types(
                        exclude_iris=get_hidden_types()
                    )
                except Exception:
                    logger.debug("workflow render_step: failed loading types for inline picker", exc_info=True)
            if not available_types:
                return HTMLResponse(
                    '<div class="workflow-step-error">No object types are available. Install a Mental Model in Admin &rarr; Mental Models to create items.</div>'
                )
            cards_html = []
            for t in available_types:
                t_iri = t.get("iri", "")
                t_label = html.escape(t.get("label") or t_iri)
                if not t_iri:
                    continue
                create_url = f"/browser/objects/new?type={quote(t_iri, safe='')}"
                cards_html.append(
                    f'<button type="button" class="workflow-type-option"'
                    f' hx-get="{create_url}" hx-target="closest .workflow-step-form" hx-swap="innerHTML">'
                    f'{t_label}</button>'
                )
            return HTMLResponse(
                '<div class="workflow-step workflow-step-form">'
                '<div class="workflow-type-picker">'
                '<h3>Choose a type to create</h3>'
                '<p class="workflow-type-picker-hint">Select an object type below to open its creation form in this step.</p>'
                f'<div class="workflow-type-picker-grid">{"".join(cards_html)}</div>'
                '</div></div>'
            )
        form_url = f"/browser/objects/new?type={quote(target_class, safe='')}"
        return HTMLResponse(
            f'<div class="workflow-step workflow-step-form"'
            f' hx-get="{form_url}" hx-trigger="load" hx-swap="innerHTML">'
            f'<div class="workflow-step-loading">Loading form...</div></div>'
        )

    return HTMLResponse('<div class="workflow-step-error">Unknown step type.</div>')


# ---------------------------------------------------------------------------
# API routes (JSON)
# ---------------------------------------------------------------------------


@api_router.get("/runs")
async def list_workflow_runs(
    workflow_id: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    user: User = Depends(get_current_user_or_api),
    service: WorkflowService = Depends(_get_workflow_service),
):
    """List durable WorkflowRun records for the current user."""
    wid: uuid.UUID | None = None
    if workflow_id:
        try:
            wid = uuid.UUID(workflow_id)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid workflow_id")
    runs = await service.list_runs(user.id, workflow_id=wid, status=status, limit=limit)
    return JSONResponse(content=[asdict(r) for r in runs])


@api_router.get("/runs/{run_id}")
async def get_workflow_run(
    run_id: str,
    user: User = Depends(get_current_user_or_api),
    service: WorkflowService = Depends(_get_workflow_service),
):
    """Fetch a single persisted WorkflowRun record."""
    try:
        rid = uuid.UUID(run_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid run ID")
    run = await service.get_run(rid, user.id)
    if not run:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    return JSONResponse(content=asdict(run))


@api_router.post("/runs/{run_id}/step")
@api_router.patch("/runs/{run_id}")
async def advance_workflow_run(
    request: Request,
    run_id: str,
    user: User = Depends(get_current_user_or_api),
    service: WorkflowService = Depends(_get_workflow_service),
):
    """Advance a persisted WorkflowRun to a step and log the step event."""
    try:
        rid = uuid.UUID(run_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid run ID")
    body = await request.json()
    if "step_index" not in body and "current_step" not in body:
        raise HTTPException(status_code=400, detail="step_index is required")
    step_index = int(body.get("step_index", body.get("current_step", 0)))
    event = str(body.get("event", "step_visited"))
    metadata = body.get("metadata")
    try:
        run = await service.advance_run(rid, user.id, step_index, event=event, metadata=metadata)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not run:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    return JSONResponse(content=asdict(run))


@api_router.post("/runs/{run_id}/complete")
async def complete_workflow_run(
    request: Request,
    run_id: str,
    user: User = Depends(get_current_user_or_api),
    service: WorkflowService = Depends(_get_workflow_service),
):
    """Mark a persisted WorkflowRun as completed, abandoned, or failed."""
    try:
        rid = uuid.UUID(run_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid run ID")
    try:
        body = await request.json()
    except Exception:
        body = {}
    status = str((body or {}).get("status", "completed"))
    try:
        run = await service.complete_run(rid, user.id, status=status)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not run:
        raise HTTPException(status_code=404, detail="Workflow run not found")
    return JSONResponse(content=asdict(run))


@api_router.post("/{workflow_id}/runs")
async def start_workflow_run(
    request: Request,
    workflow_id: str,
    user: User = Depends(get_current_user_or_api),
    service: WorkflowService = Depends(_get_workflow_service),
):
    """Start and persist a durable WorkflowRun for *workflow_id*."""
    try:
        wid = uuid.UUID(workflow_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid workflow ID")
    try:
        body = await request.json()
    except Exception:
        body = {}
    case_id = (body or {}).get("case_id")
    session_id = (body or {}).get("session_id")
    run = await service.start_run(wid, user.id, case_id=case_id, session_id=session_id)
    if not run:
        raise HTTPException(status_code=404, detail="Workflow not found")
    return JSONResponse(content=asdict(run), status_code=201)


@api_router.get("")
async def list_workflows(
    user: User = Depends(get_current_user),
    service: WorkflowService = Depends(_get_workflow_service),
):
    """List all workflows for the current user."""
    workflows = await service.list_for_user(user.id)
    return JSONResponse(content=[
        {"id": w.id, "name": w.name, "description": w.description, "step_count": len(w.steps)}
        for w in workflows
    ])


@api_router.post("")
async def create_workflow(
    request: Request,
    user: User = Depends(get_current_user),
    service: WorkflowService = Depends(_get_workflow_service),
):
    """Create a new workflow."""
    body = await request.json()
    name = body.get("name", "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")

    try:
        workflow = await service.create(
            user_id=user.id,
            name=name,
            steps=body.get("steps", []),
            description=body.get("description", ""),
        )
    except ValueError as e:
        logger.warning("Workflow create failed: %s", e)
        raise HTTPException(status_code=400, detail="Invalid workflow data")

    return JSONResponse(
        content={"id": workflow.id, "name": workflow.name},
        status_code=201,
    )


@api_router.patch("/{workflow_id}")
async def update_workflow(
    request: Request,
    workflow_id: str,
    user: User = Depends(get_current_user),
    service: WorkflowService = Depends(_get_workflow_service),
):
    """Update a workflow."""
    try:
        wid = uuid.UUID(workflow_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid workflow ID")

    body = await request.json()
    updates = {}
    if "name" in body:
        updates["name"] = body["name"]
    if "description" in body:
        updates["description"] = body["description"]
    if "steps" in body:
        updates["steps"] = body["steps"]

    if not updates:
        raise HTTPException(status_code=400, detail="No updates provided")

    try:
        result = await service.update(wid, user.id, **updates)
    except ValueError as e:
        logger.warning("Workflow update failed: %s", e)
        raise HTTPException(status_code=400, detail="Invalid workflow data")

    if not result:
        raise HTTPException(status_code=404, detail="Workflow not found")

    return JSONResponse(content={"id": result.id, "name": result.name})


@api_router.delete("/{workflow_id}")
async def delete_workflow(
    workflow_id: str,
    user: User = Depends(get_current_user),
    service: WorkflowService = Depends(_get_workflow_service),
):
    """Delete a workflow."""
    try:
        wid = uuid.UUID(workflow_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid workflow ID")

    deleted = await service.delete(wid, user.id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Workflow not found")

    return JSONResponse(content={"deleted": True})


@api_router.get("/{workflow_id}/export-bpmn")
async def export_workflow_as_bpmn(
    workflow_id: str,
    format: str = Query(default="bpmn", pattern="^(bpmn|turtle)$"),
    user: User = Depends(get_current_user_or_api),
    service: WorkflowService = Depends(_get_workflow_service),
):
    """Export a WorkflowSpec as BPMN 2.0 XML or RDF/Turtle with seam:completedOn."""
    try:
        wid = uuid.UUID(workflow_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid workflow ID")

    wf = await service.get_for_user(wid, user.id)
    if not wf:
        raise HTTPException(status_code=404, detail="Workflow not found")

    runs = []
    if hasattr(service, "list_runs"):
        try:
            runs = await service.list_runs(user.id, workflow_id=wid, limit=20)
        except Exception:
            runs = []

    payload, media_type = export_workflow_bpmn(wf, runs, export_format=format)
    ext = "ttl" if format == "turtle" else "bpmn"
    return Response(
        content=payload,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="workflow-{workflow_id}.{ext}"'
        },
    )
