"""FastAPI routers for the Semantic Agent Runtime & Agent Studio Home (GH #145)."""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.epistemic import EpistemicQuarantineError, EpistemicQuarantineService
from app.agents.ir import BehaviorCompileError, DEFAULT_HANDLER_VERSION
from app.agents.models import (
    AgentBehaviorDeployment,
    AgentBehaviorRun,
    AgentNodeRun,
    _format_dt,
    _utcnow,
)
from app.agents.runtime import (
    RunRejectedError,
    RunStateError,
    SequentialBehaviorRuntime,
    ShadowGateError,
    build_task_triage_vertical_slice_tree,
)
from app.auth.dependencies import get_current_user, require_role, require_role_or_api
from app.auth.models import User
from app.commands.approvals import (
    CommandApproval,
    check_preconditions_fresh,
)
from app.commands.exceptions import CommandError
from app.db.session import get_db_session
from app.dependencies import get_label_service, get_shapes_service, get_triplestore_client
from app.events.store import EventStore
from app.services.labels import LabelService
from app.services.shapes import ShapesService
from app.sparql.builder import safe_iri
from app.triplestore.client import TriplestoreClient

logger = logging.getLogger(__name__)

agents_api_router = APIRouter(prefix="/api/agents", tags=["agents"])
agents_browser_router = APIRouter(prefix="/browser", tags=["agents-browser"])


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------


class BehaviorDeployRequest(BaseModel):
    behavior_iri: str = Field(min_length=1, max_length=512)
    version: str = Field(default="1.0.0", min_length=1, max_length=128)
    agent_iri: str = Field(min_length=1, max_length=512)
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    tree: dict[str, Any] | None = None
    preset: str | None = None
    task_iri: str | None = None
    handler_version: str = DEFAULT_HANDLER_VERSION
    autonomy_level: str = "propose"
    source_rdf: Any = None
    delegator_user_iri: str | None = None


class BehaviorRunTriggerRequest(BaseModel):
    shadow: bool = False
    trigger_event_iri: str | None = None
    initial_memory: dict[str, Any] = Field(default_factory=dict)


class BehaviorRunResumeRequest(BaseModel):
    wake_signal: dict[str, Any] = Field(default_factory=dict)


class BehaviorRunCancelRequest(BaseModel):
    reason: str = "Cancelled by operator"


class BehaviorRunUndoRequest(BaseModel):
    event_iri: str | None = None


class GlobalControlUpdateRequest(BaseModel):
    kill_switch_active: bool | None = None
    pause_all: bool | None = None
    reason: str | None = None


class HypothesisWriteRequest(BaseModel):
    agent_id: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=512)
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    justification: str = ""
    generated_by: str = "urn:sempkm:agent-run:manual"
    subject_iri: str | None = None
    predicate_iri: str | None = None
    proposed_value: Any = None
    command_type: str = "object.patch"
    target_type: str | None = None
    target_graph_override: str | None = None


class HypothesisPromoteRequest(BaseModel):
    hypothesis_iri: str = Field(min_length=1, max_length=512)
    agent_id: str | None = None


class HypothesisRetractRequest(BaseModel):
    hypothesis_iri: str = Field(min_length=1, max_length=512)
    agent_id: str | None = None
    reason: str = ""


# ---------------------------------------------------------------------------
# Helpers & Serializers
# ---------------------------------------------------------------------------


def _build_runtime(
    request: Request,
    client: TriplestoreClient,
    shapes_service: ShapesService | None = None,
    label_service: LabelService | None = None,
) -> SequentialBehaviorRuntime:
    prefix_registry = getattr(request.app.state, "prefix_registry", None)
    return SequentialBehaviorRuntime(
        client,
        shapes_service=shapes_service,
        label_service=label_service,
        prefix_registry=prefix_registry,
    )


def _serialize_deployment(d: AgentBehaviorDeployment) -> dict[str, Any]:
    return {
        "id": str(d.id),
        "behavior_iri": d.behavior_iri,
        "version": d.version,
        "agent_iri": d.agent_iri,
        "name": d.name,
        "description": d.description,
        "ir_hash": d.ir_hash,
        "handler_version": d.handler_version,
        "shadow_verified": d.shadow_verified,
        "shadow_runs_count": d.shadow_runs_count,
        "autonomy_level": d.autonomy_level,
        "delegator_user_iri": d.delegator_user_iri,
        "enabled": d.enabled,
        "compiled_ir": d.compiled_ir,
        "created_at": _format_dt(d.created_at),
        "updated_at": _format_dt(d.updated_at),
    }


def _serialize_node_run(nr: AgentNodeRun) -> dict[str, Any]:
    return {
        "id": str(nr.id),
        "run_id": str(nr.run_id),
        "node_iri": nr.node_iri,
        "node_type": nr.node_type,
        "activity_key": nr.activity_key,
        "is_activity": nr.is_activity,
        "status": nr.status,
        "attempt": nr.attempt,
        "input_bindings": nr.input_bindings,
        "output": nr.output,
        "error_message": nr.error_message,
        "started_at": _format_dt(nr.started_at),
        "finished_at": _format_dt(nr.finished_at),
    }


def _serialize_run(
    run: AgentBehaviorRun, node_runs: list[AgentNodeRun] | None = None
) -> dict[str, Any]:
    data = {
        "id": str(run.id),
        "run_iri": run.run_iri,
        "deployment_id": str(run.deployment_id),
        "behavior_iri": run.behavior_iri,
        "agent_iri": run.agent_iri,
        "delegator_user_iri": run.delegator_user_iri,
        "pinned_ir_hash": run.pinned_ir_hash,
        "pinned_handler_version": run.pinned_handler_version,
        "state": run.state,
        "cursor": run.cursor,
        "working_memory": run.working_memory,
        "wake_signals": run.wake_signals,
        "would_have_executed": run.would_have_executed,
        "approval_id": run.approval_id,
        "impasse": run.impasse,
        "uncertainty": run.uncertainty,
        "is_shadow": run.is_shadow,
        "kill_switch_triggered": run.kill_switch_triggered,
        "trigger_event_iri": run.trigger_event_iri,
        "last_error": run.last_error,
        "started_at": _format_dt(run.started_at),
        "suspended_at": _format_dt(run.suspended_at),
        "completed_at": _format_dt(run.completed_at),
        "created_at": _format_dt(run.created_at),
        "updated_at": _format_dt(run.updated_at),
    }
    if node_runs is not None:
        data["node_runs"] = [_serialize_node_run(nr) for nr in node_runs]
    return data


def _forbid_service_principal(request: Request, action: str) -> None:
    if getattr(request.state, "is_service_principal", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Agent principals cannot perform {action}",
        )


# ---------------------------------------------------------------------------
# REST API (/api/agents/*)
# ---------------------------------------------------------------------------


@agents_api_router.post("/behaviors", status_code=status.HTTP_201_CREATED)
async def deploy_behavior(
    body: BehaviorDeployRequest,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
):
    try:
        safe_iri(body.behavior_iri)
        if body.task_iri is not None:
            safe_iri(body.task_iri)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    tree = body.tree
    if tree is None and body.preset == "task_triage":
        if not body.task_iri:
            raise HTTPException(status_code=400, detail="task_iri is required for preset='task_triage'")
        try:
            tree = build_task_triage_vertical_slice_tree(
                task_iri=body.task_iri,
                behavior_iri=body.behavior_iri,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if tree is None:
        raise HTTPException(status_code=422, detail="Behavior 'tree' (or 'preset') is required")

    rt = _build_runtime(request, client)
    try:
        dep = await rt.deploy_behavior(
            db,
            behavior_iri=body.behavior_iri,
            version=body.version,
            agent_iri=body.agent_iri,
            name=body.name,
            tree=tree,
            description=body.description,
            handler_version=body.handler_version,
            autonomy_level=body.autonomy_level,
            source_rdf=body.source_rdf,
            created_by_user_id=user.id,
            delegator_user_iri=body.delegator_user_iri or f"urn:sempkm:user:{user.id}",
        )
    except BehaviorCompileError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return JSONResponse(status_code=201, content=_serialize_deployment(dep))


@agents_api_router.get("/behaviors")
async def list_behaviors(
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client)
    rows = await rt.list_deployments(db)
    return [_serialize_deployment(d) for d in rows]


@agents_api_router.post("/behaviors/{deployment_id}/run")
async def trigger_behavior_run(
    deployment_id: str,
    body: BehaviorRunTriggerRequest,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client, shapes_service, label_service)
    try:
        run = await rt.start_run(
            db,
            deployment_id=deployment_id,
            shadow=body.shadow,
            trigger_event_iri=body.trigger_event_iri,
            initial_memory=body.initial_memory,
            delegator_user_iri=f"urn:sempkm:user:{user.id}",
        )
    except (ShadowGateError, RunRejectedError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    node_runs = await rt.list_node_runs(db, run.id)
    return _serialize_run(run, node_runs)


@agents_api_router.get("/runs")
async def list_behavior_runs(
    request: Request,
    state: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client)
    runs = await rt.list_runs(db, state=state, limit=limit)
    return [_serialize_run(r) for r in runs]


@agents_api_router.get("/runs/{run_id}")
async def get_behavior_run(
    run_id: str,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client)
    run = await rt.get_run(db, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Behavior run not found")
    node_runs = await rt.list_node_runs(db, run.id)
    return _serialize_run(run, node_runs)


@agents_api_router.post("/runs/{run_id}/resume")
async def resume_behavior_run(
    run_id: str,
    request: Request,
    body: BehaviorRunResumeRequest | None = None,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client, shapes_service, label_service)
    try:
        run = await rt.resume_run(
            db,
            run_id=run_id,
            wake_signal=body.wake_signal if body else None,
        )
    except RunStateError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    node_runs = await rt.list_node_runs(db, run.id)
    return _serialize_run(run, node_runs)


@agents_api_router.post("/runs/{run_id}/cancel")
async def cancel_behavior_run(
    run_id: str,
    request: Request,
    body: BehaviorRunCancelRequest | None = None,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client)
    try:
        run = await rt.cancel_run(
            db,
            run_id=run_id,
            reason=body.reason if body else "Cancelled by operator",
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return _serialize_run(run)


@agents_api_router.post("/runs/{run_id}/undo")
async def undo_behavior_run_effect(
    run_id: str,
    request: Request,
    body: BehaviorRunUndoRequest | None = None,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    db: AsyncSession = Depends(get_db_session),
):
    _forbid_service_principal(request, "undo")
    rt = _build_runtime(request, client, label_service=label_service)
    try:
        result = await rt.undo_run_effect(
            db,
            run_id=run_id,
            event_iri=body.event_iri if body else None,
            user_iri=f"urn:sempkm:user:{user.id}",
            user_role=user.role,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return result


@agents_api_router.get("/control")
async def get_global_control(
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client)
    ctrl = await rt.get_global_control(db)
    return {
        "kill_switch_active": ctrl.kill_switch_active,
        "pause_all": ctrl.pause_all,
        "reason": ctrl.reason,
        "updated_by_user_iri": ctrl.updated_by_user_iri,
        "updated_at": _format_dt(ctrl.updated_at),
    }


@agents_api_router.post("/control")
async def update_global_control(
    body: GlobalControlUpdateRequest,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
):
    _forbid_service_principal(request, "global kill switch control")
    rt = _build_runtime(request, client)
    return await rt.set_global_control(
        db,
        kill_switch_active=body.kill_switch_active,
        pause_all=body.pause_all,
        reason=body.reason,
        updated_by_user_iri=f"urn:sempkm:user:{user.id}",
    )


@agents_api_router.get("/hypotheses")
async def list_quarantined_hypotheses(
    agent_id: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    svc = EpistemicQuarantineService(client)
    items = await svc.list_hypotheses(agent_id=agent_id, status=status_filter)
    return [i.to_dict() for i in items]


@agents_api_router.post("/hypotheses/write", status_code=status.HTTP_201_CREATED)
async def write_quarantined_hypothesis(
    body: HypothesisWriteRequest,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    svc = EpistemicQuarantineService(client)
    try:
        rec = await svc.write_hypothesis(
            agent_id=body.agent_id,
            title=body.title,
            confidence=body.confidence,
            justification=body.justification,
            generated_by=body.generated_by,
            subject_iri=body.subject_iri,
            predicate_iri=body.predicate_iri,
            proposed_value=body.proposed_value,
            command_type=body.command_type,
            target_type=body.target_type,
            target_graph_override=body.target_graph_override,
        )
    except (EpistemicQuarantineError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return rec.to_dict()


@agents_api_router.post("/hypotheses/promote")
async def promote_quarantined_hypothesis(
    body: HypothesisPromoteRequest,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    db: AsyncSession = Depends(get_db_session),
):
    _forbid_service_principal(request, "hypothesis promotion")
    svc = EpistemicQuarantineService(client)
    try:
        return await svc.promote_hypothesis(
            hypothesis_iri=body.hypothesis_iri,
            agent_id=body.agent_id,
            user_iri=f"urn:sempkm:user:{user.id}",
            user_role=user.role,
            event_store=EventStore(client),
            shapes_service=shapes_service,
        )
    except (EpistemicQuarantineError, CommandError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@agents_api_router.post("/hypotheses/retract")
async def retract_quarantined_hypothesis(
    body: HypothesisRetractRequest,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    _forbid_service_principal(request, "hypothesis retraction")
    svc = EpistemicQuarantineService(client)
    try:
        return await svc.retract_hypothesis(
            hypothesis_iri=body.hypothesis_iri,
            agent_id=body.agent_id,
            reason=body.reason,
            retracted_by=f"urn:sempkm:user:{user.id}",
        )
    except EpistemicQuarantineError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------------------------------------------------------------------------
# Agent Studio Home UI (/browser/agents)
# ---------------------------------------------------------------------------


async def _build_studio_context(
    request: Request,
    user: User,
    client: TriplestoreClient,
    db: AsyncSession,
    *,
    status_message: str | None = None,
    error_message: str | None = None,
) -> dict[str, Any]:
    rt = _build_runtime(request, client)
    ctrl = await rt.get_global_control(db)
    deployments = await rt.list_deployments(db, limit=50)
    runs = await rt.list_runs(db, limit=50)

    # 1. What is it waiting on? (suspended / blocked runs)
    waiting_runs = [
        _serialize_run(r)
        for r in runs
        if r.state in ("suspended", "blocked")
    ]

    # 2. What did it do recently? (completed / failed / cancelled / shadow runs + undoable effects)
    recent_runs = [
        _serialize_run(r)
        for r in runs
        if r.state in ("completed", "failed", "cancelled")
    ][:15]
    undoable_effects: list[dict[str, Any]] = []
    for r in runs:
        for eff in r.working_memory.get("executed_effects") or []:
            if eff.get("reversible"):
                undoable_effects.append(
                    {
                        "run_id": str(r.id),
                        "behavior_iri": r.behavior_iri,
                        **eff,
                    }
                )

    # 3. What does it want to do next? (deployments + shadow would_have_executed proposals)
    dep_items = [_serialize_deployment(d) for d in deployments]
    shadow_proposals: list[dict[str, Any]] = []
    for r in runs:
        if r.is_shadow and r.would_have_executed:
            for item in r.would_have_executed:
                shadow_proposals.append(
                    {
                        "run_id": str(r.id),
                        "behavior_iri": r.behavior_iri,
                        **item,
                    }
                )

    # 4. What does it need from me? (pending CommandApprovals + quarantined Hypotheses + Uncertainties)
    approvals_res = await db.execute(
        select(CommandApproval)
        .where(CommandApproval.status == "pending")
        .order_by(CommandApproval.created_at.desc())
        .limit(50)
    )
    pending_approvals: list[dict[str, Any]] = []
    for a in approvals_res.scalars().all():
        try:
            cmds = json.loads(a.payload_json or "[]")
        except Exception:
            cmds = []
        pending_approvals.append(
            {
                "id": str(a.id),
                "approval_iri": a.approval_iri,
                "requesting_principal": a.requesting_principal,
                "behavior_iri": a.behavior_iri,
                "run_id": a.run_id,
                "autonomy_level": a.autonomy_level,
                "payload_hash": a.payload_hash,
                "commands": cmds,
                "created_at": _format_dt(a.created_at),
            }
        )

    hyp_svc = EpistemicQuarantineService(client)
    try:
        all_hyps = await hyp_svc.list_hypotheses(limit=50)
        quarantined_hypotheses = [h.to_dict() for h in all_hyps]
    except Exception:
        logger.warning("Failed to list quarantined hypotheses for Agent Studio", exc_info=True)
        quarantined_hypotheses = []

    uncertainties = [
        {"run_id": str(r.id), "behavior_iri": r.behavior_iri, **r.uncertainty}
        for r in runs
        if r.uncertainty
    ]

    return {
        "request": request,
        "user": user,
        "active_page": "agents",
        "control": {
            "kill_switch_active": ctrl.kill_switch_active,
            "pause_all": ctrl.pause_all,
            "reason": ctrl.reason,
        },
        "waiting_runs": waiting_runs,
        "recent_runs": recent_runs,
        "undoable_effects": undoable_effects,
        "deployments": dep_items,
        "shadow_proposals": shadow_proposals,
        "pending_approvals": pending_approvals,
        "quarantined_hypotheses": quarantined_hypotheses,
        "uncertainties": uncertainties,
        "status_message": status_message,
        "error_message": error_message,
    }


def _render_studio(request: Request, context: dict[str, Any], *, partial: bool = False):
    templates = request.app.state.templates
    if partial or request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request, "browser/agent_studio.html", context, block_name="content"
        )
    return templates.TemplateResponse(request, "browser/agent_studio.html", context)


@agents_browser_router.get("/agents")
async def agent_studio_home(
    request: Request,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
):
    """Render Agent Studio Home answering the 4 legibility questions."""
    ctx = await _build_studio_context(request, user, client, db)
    return _render_studio(request, ctx)


@agents_browser_router.post("/agents/control")
async def agent_studio_toggle_control(
    request: Request,
    action: str = Form("toggle_kill_switch"),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client)
    ctrl = await rt.get_global_control(db)
    if action == "activate_kill_switch":
        out = await rt.set_global_control(
            db,
            kill_switch_active=True,
            pause_all=True,
            reason="Operator activated Kill Switch in Agent Studio",
            updated_by_user_iri=f"urn:sempkm:user:{user.id}",
        )
        msg = f"Kill switch activated. Cancelled {out['cancelled_runs_count']} active/waiting run(s)."
    elif action == "release_kill_switch":
        await rt.set_global_control(
            db,
            kill_switch_active=False,
            pause_all=False,
            reason="Operator resumed runtime in Agent Studio",
            updated_by_user_iri=f"urn:sempkm:user:{user.id}",
        )
        msg = "Kill switch released; runtime is accepting runs."
    else:
        next_ks = not ctrl.kill_switch_active
        out = await rt.set_global_control(
            db,
            kill_switch_active=next_ks,
            pause_all=next_ks,
            reason="Toggled from Agent Studio",
            updated_by_user_iri=f"urn:sempkm:user:{user.id}",
        )
        msg = (
            f"Kill switch activated ({out['cancelled_runs_count']} run(s) cancelled)."
            if next_ks
            else "Kill switch released."
        )

    ctx = await _build_studio_context(request, user, client, db, status_message=msg)
    return _render_studio(request, ctx, partial=True)


@agents_browser_router.post("/agents/behaviors/{deployment_id}/run")
async def agent_studio_run_behavior(
    deployment_id: str,
    request: Request,
    shadow: str = Form("true"),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client, shapes_service, label_service)
    is_shadow = shadow.lower() in ("true", "1", "yes", "on")
    status_msg: str | None = None
    err_msg: str | None = None
    try:
        run = await rt.start_run(
            db,
            deployment_id=deployment_id,
            shadow=is_shadow,
            delegator_user_iri=f"urn:sempkm:user:{user.id}",
        )
        status_msg = f"Started {'shadow' if is_shadow else 'live'} run {run.id} (state: {run.state})."
    except (ShadowGateError, RunRejectedError, ValueError) as exc:
        err_msg = str(exc)

    ctx = await _build_studio_context(
        request, user, client, db, status_message=status_msg, error_message=err_msg
    )
    return _render_studio(request, ctx, partial=True)


@agents_browser_router.post("/agents/runs/{run_id}/resume")
async def agent_studio_resume_run(
    run_id: str,
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client, shapes_service, label_service)
    status_msg: str | None = None
    err_msg: str | None = None
    try:
        run = await rt.resume_run(
            db, run_id=run_id, wake_signal={"type": "studio_manual_resume"}
        )
        status_msg = f"Resumed run {run.id} -> state: {run.state}."
    except (RunStateError, ValueError) as exc:
        err_msg = str(exc)

    ctx = await _build_studio_context(
        request, user, client, db, status_message=status_msg, error_message=err_msg
    )
    return _render_studio(request, ctx, partial=True)


@agents_browser_router.post("/agents/runs/{run_id}/cancel")
async def agent_studio_cancel_run(
    run_id: str,
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client)
    status_msg: str | None = None
    err_msg: str | None = None
    try:
        run = await rt.cancel_run(db, run_id=run_id, reason="Cancelled from Agent Studio")
        status_msg = f"Cancelled run {run.id}."
    except ValueError as exc:
        err_msg = str(exc)

    ctx = await _build_studio_context(
        request, user, client, db, status_message=status_msg, error_message=err_msg
    )
    return _render_studio(request, ctx, partial=True)


@agents_browser_router.post("/agents/runs/{run_id}/undo")
async def agent_studio_undo_run(
    run_id: str,
    request: Request,
    event_iri: str = Form(""),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client, label_service=label_service)
    status_msg: str | None = None
    err_msg: str | None = None
    try:
        res = await rt.undo_run_effect(
            db,
            run_id=run_id,
            event_iri=event_iri or None,
            user_iri=f"urn:sempkm:user:{user.id}",
            user_role=user.role,
        )
        status_msg = f"Undid effect {res['undone_event_iri']} (compensation {res['undo_event_iri']})."
    except ValueError as exc:
        err_msg = str(exc)

    ctx = await _build_studio_context(
        request, user, client, db, status_message=status_msg, error_message=err_msg
    )
    return _render_studio(request, ctx, partial=True)


@agents_browser_router.post("/agents/approvals/{approval_id}/approve")
async def agent_studio_approve_and_resume(
    approval_id: str,
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    label_service: LabelService = Depends(get_label_service),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client, shapes_service, label_service)
    status_msg: str | None = None
    err_msg: str | None = None
    try:
        aid = uuid.UUID(approval_id)
        approval = (
            await db.execute(select(CommandApproval).where(CommandApproval.id == aid))
        ).scalar_one_or_none()
        if approval is None:
            raise ValueError("Approval not found")
        if user.role != "owner" and f"urn:sempkm:user:{user.id}" != approval.delegator_user_iri:
            raise ValueError("Only owner or delegator can approve")
        fresh, _ = await check_preconditions_fresh(client, approval)
        if not fresh:
            approval.status = "stale"
            approval.updated_at = _utcnow()
            await db.commit()
            raise ValueError("Target object changed since proposal (stale precondition)")
        now = _utcnow()
        approval.status = "approved"
        approval.approving_user_id = user.id
        approval.approving_user_iri = f"urn:sempkm:user:{user.id}"
        approval.approved_at = now
        approval.updated_at = now
        await db.commit()

        if approval.run_id:
            run = await rt.resume_run(
                db,
                run_id=approval.run_id,
                wake_signal={"type": "approval_granted", "decision": "approve", "approval_id": approval_id},
            )
            status_msg = f"Approved and resumed run {run.id} (state: {run.state})."
        else:
            status_msg = f"Approved {approval_id}."
    except Exception as exc:
        err_msg = str(exc)

    ctx = await _build_studio_context(
        request, user, client, db, status_message=status_msg, error_message=err_msg
    )
    return _render_studio(request, ctx, partial=True)


@agents_browser_router.post("/agents/approvals/{approval_id}/reject")
async def agent_studio_reject_approval(
    approval_id: str,
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
):
    rt = _build_runtime(request, client)
    status_msg: str | None = None
    err_msg: str | None = None
    try:
        aid = uuid.UUID(approval_id)
        approval = (
            await db.execute(select(CommandApproval).where(CommandApproval.id == aid))
        ).scalar_one_or_none()
        if approval is None:
            raise ValueError("Approval not found")
        if user.role != "owner" and f"urn:sempkm:user:{user.id}" != approval.delegator_user_iri:
            raise ValueError("Only owner or delegator can reject")
        now = _utcnow()
        approval.status = "rejected"
        approval.approving_user_id = user.id
        approval.approving_user_iri = f"urn:sempkm:user:{user.id}"
        approval.rejected_at = now
        approval.updated_at = now
        await db.commit()

        if approval.run_id:
            run = await rt.resume_run(
                db,
                run_id=approval.run_id,
                wake_signal={"type": "approval_rejected", "decision": "reject", "approval_id": approval_id},
            )
            status_msg = f"Rejected approval and updated run {run.id} (state: {run.state})."
        else:
            status_msg = f"Rejected approval {approval_id}."
    except Exception as exc:
        err_msg = str(exc)

    ctx = await _build_studio_context(
        request, user, client, db, status_message=status_msg, error_message=err_msg
    )
    return _render_studio(request, ctx, partial=True)


@agents_browser_router.post("/agents/hypotheses/promote")
async def agent_studio_promote_hypothesis(
    request: Request,
    hypothesis_iri: str = Form(...),
    agent_id: str = Form(""),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    shapes_service: ShapesService = Depends(get_shapes_service),
    db: AsyncSession = Depends(get_db_session),
):
    svc = EpistemicQuarantineService(client)
    status_msg: str | None = None
    err_msg: str | None = None
    try:
        res = await svc.promote_hypothesis(
            hypothesis_iri=hypothesis_iri,
            agent_id=agent_id or None,
            user_iri=f"urn:sempkm:user:{user.id}",
            user_role=user.role,
            event_store=EventStore(client),
            shapes_service=shapes_service,
        )
        status_msg = f"Promoted hypothesis into urn:sempkm:current ({res['event_iri']})."
    except Exception as exc:
        err_msg = str(exc)

    ctx = await _build_studio_context(
        request, user, client, db, status_message=status_msg, error_message=err_msg
    )
    return _render_studio(request, ctx, partial=True)


@agents_browser_router.post("/agents/hypotheses/retract")
async def agent_studio_retract_hypothesis(
    request: Request,
    hypothesis_iri: str = Form(...),
    agent_id: str = Form(""),
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
):
    svc = EpistemicQuarantineService(client)
    status_msg: str | None = None
    err_msg: str | None = None
    try:
        await svc.retract_hypothesis(
            hypothesis_iri=hypothesis_iri,
            agent_id=agent_id or None,
            reason="Retracted in Agent Studio",
            retracted_by=f"urn:sempkm:user:{user.id}",
        )
        status_msg = f"Retracted hypothesis {hypothesis_iri}."
    except Exception as exc:
        err_msg = str(exc)

    ctx = await _build_studio_context(
        request, user, client, db, status_message=status_msg, error_message=err_msg
    )
    return _render_studio(request, ctx, partial=True)
