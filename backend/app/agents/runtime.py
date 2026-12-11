"""Sequential Durable Behavior Tree Runtime for SemPKM Agents (GH #145).

Implements ``.gsd/design/SEMANTIC-AGENTS-EPIC-REVIEW.md`` §3.1–3.5, §4.1–4.2, §6, §9.6–9.9:
- Run state machine: ``ready -> running -> {suspended, blocked, completed, failed, cancelled}``
  with ``suspended -> running`` on wake signal + ancestor guard re-evaluation,
  ``blocked -> running`` on resolution, and ``cancelled`` reachable immediately
  from ``running``, ``suspended``, or ``blocked`` via operator kill switch.
- Shadow-mode gate: a deployed behavior version cannot execute live effects until
  at least one shadow run has completed and recorded ``would_have_executed`` proposals.
- Durable cursor resume: re-evaluates every ancestor ``Guard``, ``Condition``, and
  ``BudgetGuard`` along the path from root to cursor BEFORE resuming; replays
  completed recorded activities without re-executing side effects.
- Graduated autonomy: supports reversible autonomous execution (``act-reversible``)
  with 1-click Undo via ``EventQueryService.build_compensation()`` and approval-gated
  high-impact mutations via ``CommandApproval``.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from rdflib import URIRef
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.compiler import ProposalCompileError, ProposalToCommandCompiler
from app.agents.epistemic import EpistemicQuarantineService, normalize_agent_id
from app.agents.ir import (
    DEFAULT_HANDLER_VERSION,
    BehaviorIRCompiler,
    is_handler_version_available,
)
from app.agents.models import (
    AgentBehaviorDeployment,
    AgentBehaviorRun,
    AgentGlobalControl,
    AgentNodeRun,
    _format_dt,
    _utcnow,
)
from app.ai.activity import LLMActivityService
from app.auth.models import AgentPrincipal, CommandGrant
from app.commands.approvals import (
    CommandApproval,
    _build_undo_metadata,
    check_preconditions_fresh,
    parse_approval_commands,
)
from app.commands.dispatcher import dispatch
from app.commands.grants import (
    REVERSIBLE_COMMANDS,
    GrantDeniedError,
    _atomic_consume_budget,
    _load_principal_and_grants,
    refund_grant_budget,
)
from app.config import settings
from app.events.query import EventQueryService
from app.events.store import EventStore, Operation
from app.rdf.namespaces import CURRENT_GRAPH
from app.sparql.builder import safe_iri
from app.sparql.client import scope_to_current_graph
from app.triplestore.client import TriplestoreClient

logger = logging.getLogger(__name__)

_ACTIVE_WAITING_STATES = ("running", "suspended", "blocked")


class ShadowGateError(Exception):
    """Raised when attempting a live run before shadow-mode verification."""


class RunRejectedError(Exception):
    """Raised when global kill switch or pause-all blocks starting a run."""


class RunStateError(Exception):
    """Raised on invalid run state transitions (e.g. resuming a completed run)."""


def _render_template(val: Any, wm: dict[str, Any]) -> Any:
    """Recursively substitute ``{{key}}`` tokens from working memory."""
    if isinstance(val, str):
        if val.startswith("{{") and val.endswith("}}") and val.count("{{") == 1:
            key = val[2:-2].strip()
            if key in wm:
                return copy.deepcopy(wm[key])
        out = val
        for k, v in wm.items():
            token = "{{" + str(k) + "}}"
            if token in out:
                rep = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                out = out.replace(token, rep)
        return out
    if isinstance(val, list):
        return [_render_template(item, wm) for item in val]
    if isinstance(val, dict):
        return {k: _render_template(v, wm) for k, v in val.items()}
    return val


def _eval_condition(params: dict[str, Any], wm: dict[str, Any]) -> bool:
    """Evaluate a deterministic Condition/Guard predicate over working memory."""
    if "force" in params:
        return bool(params["force"])
    key = params.get("key")
    if not key:
        return True
    actual = wm.get(str(key))
    op = str(params.get("op") or "truthy").lower()
    expected = params.get("value")
    if op == "exists":
        return str(key) in wm and actual is not None
    if op == "truthy":
        return bool(actual)
    if op == "equals":
        return actual == expected
    if op == "not_equals":
        return actual != expected
    if op == "in":
        return isinstance(expected, list) and actual in expected
    if op == "not_in":
        return isinstance(expected, list) and actual not in expected
    return bool(actual)


def _node_on_path(node_path: str, target_path: str) -> bool:
    """Return True if *node_path* is an ancestor of (or equal to) *target_path*."""
    return target_path == node_path or target_path.startswith(node_path + "/")


def _path_child_index(ancestor_path: str, target_path: str) -> int | None:
    if not target_path.startswith(ancestor_path + "/"):
        return None
    rest = target_path[len(ancestor_path) + 1 :]
    head = rest.split("/", 1)[0]
    try:
        return int(head)
    except ValueError:
        return None


@dataclass
class _ExecContext:
    db: AsyncSession
    run: AgentBehaviorRun
    deployment: AgentBehaviorDeployment
    wm: dict[str, Any]
    would_have_executed: list[dict[str, Any]]
    recorded_nodes: dict[str, AgentNodeRun]
    resume_target_path: str | None = None
    wake_signal: dict[str, Any] | None = None
    handler_available_fn: Any = is_handler_version_available
    llm_service: LLMActivityService | None = None
    event_store: EventStore | None = None
    shapes_service: Any = None
    label_service: Any = None
    prefix_registry: Any = None


class SequentialBehaviorRuntime:
    """Durable sequential Behavior Tree runtime with shadow gate, resume, and kill switch."""

    def __init__(
        self,
        triplestore_client: TriplestoreClient,
        *,
        base_namespace: str | None = None,
        shapes_service: Any = None,
        label_service: Any = None,
        prefix_registry: Any = None,
        llm_service: LLMActivityService | None = None,
        handler_available_fn: Any = None,
    ) -> None:
        self._client = triplestore_client
        self._base_namespace = base_namespace or settings.base_namespace
        self._shapes_service = shapes_service
        self._label_service = label_service
        self._prefix_registry = prefix_registry
        self._llm_service = llm_service
        self._handler_available_fn = handler_available_fn or is_handler_version_available
        self._ir_compiler = BehaviorIRCompiler()
        self._proposal_compiler = ProposalToCommandCompiler(
            triplestore_client,
            prefix_registry=prefix_registry,
            base_namespace=self._base_namespace,
        )
        self._epistemic = EpistemicQuarantineService(
            triplestore_client, base_namespace=self._base_namespace
        )

    # ------------------------------------------------------------------
    # Global Operator Control & Kill Switch
    # ------------------------------------------------------------------

    async def get_global_control(self, db: AsyncSession) -> AgentGlobalControl:
        row = (
            await db.execute(
                select(AgentGlobalControl).where(AgentGlobalControl.id == "global")
            )
        ).scalar_one_or_none()
        if row is None:
            row = AgentGlobalControl(
                id="global",
                kill_switch_active=False,
                pause_all=False,
                updated_at=_utcnow(),
            )
            db.add(row)
            await db.commit()
            await db.refresh(row)
        return row

    async def set_global_control(
        self,
        db: AsyncSession,
        *,
        kill_switch_active: bool | None = None,
        pause_all: bool | None = None,
        reason: str | None = None,
        updated_by_user_iri: str | None = None,
    ) -> dict[str, Any]:
        ctrl = await self.get_global_control(db)
        now = _utcnow()
        if kill_switch_active is not None:
            ctrl.kill_switch_active = bool(kill_switch_active)
        if pause_all is not None:
            ctrl.pause_all = bool(pause_all)
        if reason is not None:
            ctrl.reason = reason
        ctrl.updated_by_user_iri = updated_by_user_iri
        ctrl.updated_at = now

        cancelled_count = 0
        if ctrl.kill_switch_active:
            cancel_reason = reason or "Cancelled immediately by operator kill switch"
            res = await db.execute(
                update(AgentBehaviorRun)
                .where(AgentBehaviorRun.state.in_(_ACTIVE_WAITING_STATES))
                .values(
                    state="cancelled",
                    kill_switch_triggered=True,
                    last_error=cancel_reason,
                    completed_at=now,
                    updated_at=now,
                )
            )
            cancelled_count = int(res.rowcount or 0)

        await db.commit()
        await db.refresh(ctrl)
        return {
            "kill_switch_active": ctrl.kill_switch_active,
            "pause_all": ctrl.pause_all,
            "reason": ctrl.reason,
            "updated_by_user_iri": ctrl.updated_by_user_iri,
            "updated_at": _format_dt(ctrl.updated_at),
            "cancelled_runs_count": cancelled_count,
        }

    # ------------------------------------------------------------------
    # Behavior Deployment
    # ------------------------------------------------------------------

    async def deploy_behavior(
        self,
        db: AsyncSession,
        *,
        behavior_iri: str,
        version: str,
        agent_iri: str,
        name: str,
        tree: dict[str, Any],
        description: str | None = None,
        handler_version: str = DEFAULT_HANDLER_VERSION,
        autonomy_level: str = "propose",
        source_rdf: Any = None,
        created_by_user_id: uuid.UUID | None = None,
        delegator_user_iri: str | None = None,
    ) -> AgentBehaviorDeployment:
        compiled = self._ir_compiler.compile(
            behavior_iri=behavior_iri,
            version=version,
            agent_iri=agent_iri,
            name=name,
            tree=tree,
            handler_version=handler_version,
            autonomy_level=autonomy_level,
            source_rdf=source_rdf,
        )

        existing = (
            await db.execute(
                select(AgentBehaviorDeployment).where(
                    AgentBehaviorDeployment.behavior_iri == compiled.behavior_iri,
                    AgentBehaviorDeployment.version == compiled.version,
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            raise ValueError(
                f"Behavior {compiled.behavior_iri!r} version {compiled.version!r} is already deployed"
            )

        now = _utcnow()
        row = AgentBehaviorDeployment(
            id=uuid.uuid4(),
            behavior_iri=compiled.behavior_iri,
            version=compiled.version,
            agent_iri=compiled.agent_iri,
            name=compiled.name,
            description=description,
            source_rdf_json=json.dumps(source_rdf or {}, sort_keys=True),
            compiled_ir_json=json.dumps(
                compiled.compiled_ir, sort_keys=True, separators=(",", ":")
            ),
            ir_hash=compiled.ir_hash,
            handler_version=compiled.handler_version,
            shadow_verified=False,
            shadow_runs_count=0,
            autonomy_level=compiled.autonomy_level,
            created_by_user_id=created_by_user_id,
            delegator_user_iri=delegator_user_iri,
            enabled=True,
            created_at=now,
            updated_at=now,
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return row

    async def get_deployment(
        self, db: AsyncSession, deployment_id: str
    ) -> AgentBehaviorDeployment | None:
        try:
            did = uuid.UUID(str(deployment_id))
        except ValueError:
            return None
        res = await db.execute(
            select(AgentBehaviorDeployment).where(AgentBehaviorDeployment.id == did)
        )
        return res.scalar_one_or_none()

    async def list_deployments(
        self, db: AsyncSession, *, limit: int = 100
    ) -> list[AgentBehaviorDeployment]:
        res = await db.execute(
            select(AgentBehaviorDeployment)
            .order_by(AgentBehaviorDeployment.created_at.desc())
            .limit(limit)
        )
        return list(res.scalars().all())

    # ------------------------------------------------------------------
    # Run Lifecycle: Start, Resume, Cancel, Undo
    # ------------------------------------------------------------------

    async def start_run(
        self,
        db: AsyncSession,
        *,
        deployment_id: str,
        shadow: bool = False,
        trigger_event_iri: str | None = None,
        initial_memory: dict[str, Any] | None = None,
        delegator_user_iri: str | None = None,
        handler_available_fn: Any = None,
    ) -> AgentBehaviorRun:
        ctrl = await self.get_global_control(db)
        if ctrl.kill_switch_active or ctrl.pause_all:
            raise RunRejectedError(
                "Agent runtime is paused or kill switch is active; new runs are blocked"
            )

        dep = await self.get_deployment(db, deployment_id)
        if dep is None:
            raise ValueError(f"Behavior deployment not found: {deployment_id}")
        if not dep.enabled:
            raise RunRejectedError(f"Behavior deployment {deployment_id} is disabled")

        # Shadow-mode gate (§3.13 & §9.9)
        if not shadow and not dep.shadow_verified:
            raise ShadowGateError(
                f"Behavior {dep.behavior_iri} v{dep.version} has not completed shadow verification; "
                "run with shadow=true before executing live effects"
            )

        run_uuid = uuid.uuid4()
        now = _utcnow()
        wm = dict(initial_memory or {})
        eff_delegator = delegator_user_iri or dep.delegator_user_iri

        run = AgentBehaviorRun(
            id=run_uuid,
            run_iri=f"urn:sempkm:agent-run:{run_uuid}",
            deployment_id=dep.id,
            behavior_iri=dep.behavior_iri,
            agent_iri=dep.agent_iri,
            delegator_user_iri=eff_delegator,
            pinned_ir_hash=dep.ir_hash,
            pinned_handler_version=dep.handler_version,
            state="ready",
            cursor_json=json.dumps({"path": "0"}),
            working_memory_json=json.dumps(wm, ensure_ascii=False),
            wake_signals_json="[]",
            would_have_executed_json="[]",
            is_shadow=bool(shadow),
            kill_switch_triggered=False,
            trigger_event_iri=trigger_event_iri,
            started_at=now,
            created_at=now,
            updated_at=now,
        )
        db.add(run)
        await db.commit()
        await db.refresh(run)

        check_fn = handler_available_fn or self._handler_available_fn
        if not check_fn(run.pinned_handler_version):
            return await self._mark_blocked_missing_handler(db, run)

        run.state = "running"
        run.updated_at = _utcnow()
        await db.commit()
        await db.refresh(run)

        return await self._execute_from_cursor(
            db,
            run,
            dep,
            resume_target_path=None,
            wake_signal=None,
            handler_available_fn=check_fn,
        )

    async def resume_run(
        self,
        db: AsyncSession,
        *,
        run_id: str,
        wake_signal: dict[str, Any] | None = None,
        handler_available_fn: Any = None,
    ) -> AgentBehaviorRun:
        run = await self.get_run(db, run_id)
        if run is None:
            raise ValueError(f"Behavior run not found: {run_id}")

        ctrl = await self.get_global_control(db)
        if ctrl.kill_switch_active:
            now = _utcnow()
            run.state = "cancelled"
            run.kill_switch_triggered = True
            run.last_error = ctrl.reason or "Cancelled by operator kill switch"
            run.completed_at = now
            run.updated_at = now
            await db.commit()
            await db.refresh(run)
            return run

        if run.state not in ("suspended", "blocked"):
            raise RunStateError(
                f"Cannot resume run in state {run.state!r}; expected 'suspended' or 'blocked'"
            )

        dep = await self.get_deployment(db, str(run.deployment_id))
        if dep is None:
            raise ValueError(f"Deployment {run.deployment_id} missing for run {run_id}")

        # Record wake signal regardless of whether handler check passes
        signals = run.wake_signals
        sig_entry = {
            "signal": (wake_signal or {}).get("type", "manual_wake"),
            "timestamp": datetime.now(UTC).isoformat(),
            "payload": wake_signal or {},
        }
        signals.append(sig_entry)
        run.wake_signals_json = json.dumps(signals, ensure_ascii=False)
        run.updated_at = _utcnow()
        await db.commit()
        await db.refresh(run)

        check_fn = handler_available_fn or self._handler_available_fn
        if not check_fn(run.pinned_handler_version):
            return await self._mark_blocked_missing_handler(db, run)

        cursor = run.cursor
        target_path = str(cursor.get("path") or "0")

        # Re-evaluate all ancestor Guard / Condition / BudgetGuard nodes BEFORE resuming
        compiled_ir = dep.compiled_ir
        root_node = compiled_ir.get("root") or {}
        wm = run.working_memory
        if isinstance(wake_signal, dict) and wake_signal:
            wm = {**wm, "_last_wake_signal": wake_signal}

        recorded_nodes = await self._load_node_runs_map(db, run.id)
        ctx = _ExecContext(
            db=db,
            run=run,
            deployment=dep,
            wm=wm,
            would_have_executed=run.would_have_executed,
            recorded_nodes=recorded_nodes,
            resume_target_path=target_path,
            wake_signal=wake_signal,
            handler_available_fn=check_fn,
            llm_service=self._llm_service,
            event_store=EventStore(self._client),
            shapes_service=self._shapes_service,
            label_service=self._label_service,
            prefix_registry=self._prefix_registry,
        )

        guard_ok, guard_reason = await self._reevaluate_ancestor_guards(
            ctx, root_node, target_path
        )
        if not guard_ok:
            now = _utcnow()
            run.state = "failed"
            run.impasse_json = json.dumps(
                {
                    "reason": "ancestor_guard_failed",
                    "detail": guard_reason,
                    "cursor_path": target_path,
                }
            )
            run.last_error = guard_reason
            run.working_memory_json = json.dumps(ctx.wm, ensure_ascii=False)
            run.completed_at = now
            run.updated_at = now
            await db.commit()
            await db.refresh(run)
            return run

        run.state = "running"
        run.impasse_json = None
        run.updated_at = _utcnow()
        await db.commit()
        await db.refresh(run)

        return await self._execute_from_cursor(
            db,
            run,
            dep,
            resume_target_path=target_path,
            wake_signal=wake_signal,
            handler_available_fn=check_fn,
            initial_wm=ctx.wm,
        )

    async def cancel_run(
        self,
        db: AsyncSession,
        *,
        run_id: str,
        reason: str = "Cancelled by operator",
    ) -> AgentBehaviorRun:
        run = await self.get_run(db, run_id)
        if run is None:
            raise ValueError(f"Behavior run not found: {run_id}")
        if run.state in ("completed", "failed", "cancelled"):
            return run
        now = _utcnow()
        run.state = "cancelled"
        run.last_error = reason
        run.completed_at = now
        run.updated_at = now
        await db.commit()
        await db.refresh(run)
        return run

    async def undo_run_effect(
        self,
        db: AsyncSession,
        *,
        run_id: str,
        event_iri: str | None = None,
        user_iri: str,
        user_role: str = "owner",
    ) -> dict[str, Any]:
        """Reverse a reversible autonomous effect executed during *run_id* via EventStore."""
        run = await self.get_run(db, run_id)
        if run is None:
            raise ValueError(f"Behavior run not found: {run_id}")

        wm = run.working_memory
        effects: list[dict[str, Any]] = list(wm.get("executed_effects") or [])
        target_effect: dict[str, Any] | None = None
        if event_iri:
            for eff in effects:
                if eff.get("event_iri") == event_iri:
                    target_effect = eff
                    break
        else:
            for eff in reversed(effects):
                if eff.get("reversible") and not eff.get("undone"):
                    target_effect = eff
                    break

        if target_effect is None:
            raise ValueError("No undoable effect found for this behavior run")
        if target_effect.get("undone"):
            raise ValueError("Effect has already been undone")

        target_ev_iri = str(target_effect["event_iri"])
        query_svc = EventQueryService(self._client)
        detail = await query_svc.get_event_detail(target_ev_iri)
        if not detail:
            raise ValueError(f"Event not found in triplestore: {target_ev_iri}")

        compensation = await query_svc.build_compensation(target_ev_iri, detail)
        if compensation is None:
            # Handle newly-added predicates on object.patch where no prior before_value existed
            op_type = detail.summary.operation_type
            if op_type == "object.patch" and detail.data_triple_terms:
                affected = list(detail.summary.affected_iris) or list(
                    dict.fromkeys(str(s) for s, _, _ in detail.data_triple_terms)
                )
                compensation = Operation(
                    operation_type="object.patch.undo",
                    affected_iris=affected,
                    description=f"Undo object.patch: {target_ev_iri}",
                    data_triples=[],
                    materialize_inserts=[],
                    materialize_deletes=list(detail.data_triple_terms),
                )
            else:
                raise ValueError(f"Event {target_ev_iri} cannot be compensated")

        store = EventStore(self._client)
        undo_res = await store.commit(
            [compensation],
            performed_by=URIRef(user_iri),
            performed_by_role=user_role,
            acted_on_behalf_of=URIRef(user_iri),
            had_plan=URIRef(run.behavior_iri),
        )
        if self._label_service is not None:
            try:
                self._label_service.invalidate(undo_res.affected_iris)
            except Exception:
                pass

        target_effect["undone"] = True
        target_effect["undo_event_iri"] = str(undo_res.event_iri)
        target_effect["undone_at"] = datetime.now(UTC).isoformat()
        wm["executed_effects"] = effects
        run.working_memory_json = json.dumps(wm, ensure_ascii=False)
        run.updated_at = _utcnow()
        await db.commit()
        await db.refresh(run)

        return {
            "run_id": str(run.id),
            "undone_event_iri": target_ev_iri,
            "undo_event_iri": str(undo_res.event_iri),
            "affected_iris": undo_res.affected_iris,
        }

    async def get_run(self, db: AsyncSession, run_id: str) -> AgentBehaviorRun | None:
        try:
            rid = uuid.UUID(str(run_id))
        except ValueError:
            return None
        res = await db.execute(
            select(AgentBehaviorRun).where(AgentBehaviorRun.id == rid)
        )
        return res.scalar_one_or_none()

    async def list_runs(
        self,
        db: AsyncSession,
        *,
        state: str | None = None,
        limit: int = 100,
    ) -> list[AgentBehaviorRun]:
        stmt = select(AgentBehaviorRun).order_by(AgentBehaviorRun.created_at.desc())
        if state:
            stmt = stmt.where(AgentBehaviorRun.state == state)
        res = await db.execute(stmt.limit(limit))
        return list(res.scalars().all())

    async def list_node_runs(
        self, db: AsyncSession, run_id: uuid.UUID
    ) -> list[AgentNodeRun]:
        res = await db.execute(
            select(AgentNodeRun)
            .where(AgentNodeRun.run_id == run_id)
            .order_by(AgentNodeRun.created_at.asc())
        )
        return list(res.scalars().all())

    # ------------------------------------------------------------------
    # Internal Execution Engine
    # ------------------------------------------------------------------

    async def _mark_blocked_missing_handler(
        self, db: AsyncSession, run: AgentBehaviorRun
    ) -> AgentBehaviorRun:
        now = _utcnow()
        impasse = {
            "reason": "missing_handler_version",
            "handler_version": run.pinned_handler_version,
            "detail": (
                f"Required handler version {run.pinned_handler_version!r} is unavailable; "
                "run placed in blocked state rather than executing under different semantics"
            ),
        }
        run.state = "blocked"
        run.impasse_json = json.dumps(impasse)
        run.last_error = impasse["detail"]
        run.updated_at = now
        await db.commit()
        await db.refresh(run)
        return run

    async def _load_node_runs_map(
        self, db: AsyncSession, run_id: uuid.UUID
    ) -> dict[str, AgentNodeRun]:
        rows = await self.list_node_runs(db, run_id)
        return {r.activity_key: r for r in rows}

    async def _reevaluate_ancestor_guards(
        self,
        ctx: _ExecContext,
        node: dict[str, Any],
        target_path: str,
    ) -> tuple[bool, str | None]:
        """Re-evaluate every Guard, Condition, and BudgetGuard on the path to *target_path*."""
        node_path = str(node.get("path") or "0")
        if not _node_on_path(node_path, target_path):
            return True, None

        node_type = str(node.get("node_type") or "")
        params = _render_template(node.get("params") or {}, ctx.wm)

        if node_type in ("Guard", "Condition"):
            ok, reason = await self._evaluate_guard_or_condition(ctx, params)
            if not ok:
                return False, reason or f"Ancestor {node_type} at {node_path} failed on resume"
        elif node_type == "BudgetGuard":
            ok, reason = await self._evaluate_budget_guard(ctx, params)
            if not ok:
                return False, reason or f"Ancestor BudgetGuard at {node_path} failed on resume"

        for child in node.get("children") or []:
            c_path = str(child.get("path") or "")
            if _node_on_path(c_path, target_path):
                c_ok, c_reason = await self._reevaluate_ancestor_guards(
                    ctx, child, target_path
                )
                if not c_ok:
                    return False, c_reason
        return True, None

    async def _execute_from_cursor(
        self,
        db: AsyncSession,
        run: AgentBehaviorRun,
        dep: AgentBehaviorDeployment,
        *,
        resume_target_path: str | None,
        wake_signal: dict[str, Any] | None,
        handler_available_fn: Any,
        initial_wm: dict[str, Any] | None = None,
    ) -> AgentBehaviorRun:
        recorded_nodes = await self._load_node_runs_map(db, run.id)
        ctx = _ExecContext(
            db=db,
            run=run,
            deployment=dep,
            wm=initial_wm if initial_wm is not None else run.working_memory,
            would_have_executed=run.would_have_executed,
            recorded_nodes=recorded_nodes,
            resume_target_path=resume_target_path,
            wake_signal=wake_signal,
            handler_available_fn=handler_available_fn,
            llm_service=self._llm_service,
            event_store=EventStore(self._client),
            shapes_service=self._shapes_service,
            label_service=self._label_service,
            prefix_registry=self._prefix_registry,
        )

        root_node = dep.compiled_ir.get("root") or {}
        try:
            status_out = await self._tick_node(ctx, root_node)
        except Exception as exc:
            logger.warning("Behavior run %s failed: %s", run.id, exc, exc_info=True)
            status_out = "error"
            run.last_error = str(exc)

        now = _utcnow()
        run.working_memory_json = json.dumps(ctx.wm, ensure_ascii=False)
        run.would_have_executed_json = json.dumps(
            ctx.would_have_executed, ensure_ascii=False
        )

        if status_out == "suspended":
            run.state = "suspended"
            run.suspended_at = now
        elif status_out == "blocked":
            run.state = "blocked"
        elif status_out == "success":
            run.state = "completed"
            run.completed_at = now
            if run.is_shadow:
                dep.shadow_verified = True
                dep.shadow_runs_count = int(dep.shadow_runs_count or 0) + 1
                dep.updated_at = now
        else:
            run.state = "failed"
            if not run.last_error:
                run.last_error = f"Tree finished with status {status_out}"
            run.completed_at = now

        run.updated_at = now
        await db.commit()
        await db.refresh(run)
        return run

    async def _tick_node(self, ctx: _ExecContext, node: dict[str, Any]) -> str:
        node_type = str(node.get("node_type") or "")
        node_path = str(node.get("path") or "0")
        node_iri = str(node.get("node_iri") or "")
        children = node.get("children") or []
        raw_params = node.get("params") or {}
        params = _render_template(raw_params, ctx.wm)

        # Control nodes
        if node_type == "Sequence":
            start_idx = 0
            if ctx.resume_target_path and _node_on_path(node_path, ctx.resume_target_path):
                idx = _path_child_index(node_path, ctx.resume_target_path)
                if idx is not None:
                    start_idx = idx
            for idx in range(start_idx, len(children)):
                res = await self._tick_node(ctx, children[idx])
                if res != "success":
                    return res
                if ctx.resume_target_path and _node_on_path(
                    str(children[idx].get("path") or ""), ctx.resume_target_path
                ):
                    ctx.resume_target_path = None
            return "success"

        if node_type == "Selector":
            start_idx = 0
            if ctx.resume_target_path and _node_on_path(node_path, ctx.resume_target_path):
                idx = _path_child_index(node_path, ctx.resume_target_path)
                if idx is not None:
                    start_idx = idx
            for idx in range(start_idx, len(children)):
                res = await self._tick_node(ctx, children[idx])
                if res in ("success", "suspended", "blocked"):
                    return res
                if ctx.resume_target_path and _node_on_path(
                    str(children[idx].get("path") or ""), ctx.resume_target_path
                ):
                    ctx.resume_target_path = None
            return "failure"

        if node_type in ("Guard", "Condition"):
            ok, reason = await self._evaluate_guard_or_condition(ctx, params)
            await self._record_node_run(
                ctx,
                node_iri=node_iri,
                node_type=node_type,
                activity_key=f"{node_iri}@{node_path}",
                is_activity=False,
                status="success" if ok else "failure",
                input_bindings=params,
                output={"passed": ok, "reason": reason},
            )
            if not ok:
                ctx.run.impasse_json = json.dumps(
                    {"reason": "guard_failed", "detail": reason, "node_iri": node_iri}
                )
                return "failure"
            return await self._tick_node(ctx, children[0])

        if node_type == "BudgetGuard":
            ok, reason = await self._evaluate_budget_guard(ctx, params)
            await self._record_node_run(
                ctx,
                node_iri=node_iri,
                node_type=node_type,
                activity_key=f"{node_iri}@{node_path}",
                is_activity=False,
                status="success" if ok else "failure",
                input_bindings=params,
                output={"passed": ok, "reason": reason},
            )
            if not ok:
                ctx.run.impasse_json = json.dumps(
                    {"reason": "budget_exhausted", "detail": reason, "node_iri": node_iri}
                )
                return "failure"
            return await self._tick_node(ctx, children[0])

        if node_type == "Retry":
            max_attempts = max(1, min(10, int(params.get("max_attempts", 2))))
            last_res = "failure"
            for attempt in range(1, max_attempts + 1):
                ctx.wm["_retry_attempt"] = attempt
                last_res = await self._tick_node(ctx, children[0])
                if last_res in ("success", "suspended", "blocked"):
                    return last_res
            return last_res

        if node_type == "Timeout":
            timeout_s = max(0.05, float(params.get("timeout_ms", 5000)) / 1000.0)
            try:
                return await asyncio.wait_for(
                    self._tick_node(ctx, children[0]), timeout=timeout_s
                )
            except TimeoutError:
                ctx.run.last_error = f"Timeout exceeded ({timeout_s}s) at {node_iri}"
                return "error"

        # Recorded Activity Leaf Nodes
        activity_key = f"{node_iri}@{node_path}"
        existing_nr = ctx.recorded_nodes.get(activity_key)
        is_waking_approval = (
            node_type == "RequestApproval"
            and ctx.resume_target_path == node_path
            and ctx.wake_signal is not None
        )
        if (
            existing_nr is not None
            and existing_nr.status == "success"
            and not is_waking_approval
        ):
            # Deterministic replay from recorded output without re-executing effects
            stored_out = existing_nr.output
            out_key = params.get("output_key")
            if out_key and isinstance(stored_out, dict) and "value" in stored_out:
                ctx.wm[str(out_key)] = stored_out["value"]
            if isinstance(stored_out, dict) and isinstance(stored_out.get("wm_updates"), dict):
                ctx.wm.update(stored_out["wm_updates"])
            return "success"

        return await self._execute_activity(
            ctx,
            node_iri=node_iri,
            node_type=node_type,
            node_path=node_path,
            activity_key=activity_key,
            params=params,
        )

    async def _evaluate_guard_or_condition(
        self, ctx: _ExecContext, params: dict[str, Any]
    ) -> tuple[bool, str | None]:
        sparql_ask = params.get("sparql_ask")
        if isinstance(sparql_ask, str) and sparql_ask.strip():
            try:
                q = scope_to_current_graph(sparql_ask.strip())
                res = await self._client.query(q)
                passed = bool(res.get("boolean")) if isinstance(res, dict) else False
                return passed, None if passed else "SPARQL ASK guard evaluated to false"
            except Exception as exc:
                return False, f"SPARQL ASK guard error: {exc}"

        ok = _eval_condition(params, ctx.wm)
        return ok, None if ok else f"Condition failed for key={params.get('key')!r}"

    async def _evaluate_budget_guard(
        self, ctx: _ExecContext, params: dict[str, Any]
    ) -> tuple[bool, str | None]:
        min_budget = max(1, int(params.get("min_budget", 1)))
        principal, grants = await _load_principal_and_grants(
            db=ctx.db, principal_id_raw=None, agent_iri=ctx.run.agent_iri
        )
        if grants:
            active_budgets = [
                g.remaining_budget
                for g in grants
                if g.enabled and g.revoked_at is None
            ]
            if not active_budgets:
                return False, "No active CommandGrant available"
            if any(b is None or b >= min_budget for b in active_budgets):
                return True, None
            return False, f"Grant remaining_budget below required {min_budget}"

        if "budget" in ctx.wm:
            rem = int(ctx.wm.get("budget") or 0)
            if rem < min_budget:
                return False, f"Working-memory budget {rem} < required {min_budget}"
        return True, None

    async def _execute_activity(
        self,
        ctx: _ExecContext,
        *,
        node_iri: str,
        node_type: str,
        node_path: str,
        activity_key: str,
        params: dict[str, Any],
    ) -> str:
        started = _utcnow()
        wm_updates: dict[str, Any] = {}
        out_payload: dict[str, Any] = {}
        status = "success"
        err_msg: str | None = None

        try:
            if node_type == "SparqlSelect":
                query = str(params.get("query") or "").strip()
                if not query:
                    raise ValueError("SparqlSelect requires 'query'")
                scoped = (
                    query
                    if params.get("all_graphs")
                    else scope_to_current_graph(query)
                )
                res = await self._client.query(scoped)
                bindings = (
                    res.get("results", {}).get("bindings", [])
                    if isinstance(res, dict)
                    else []
                )
                rows = [
                    {k: v.get("value") for k, v in row.items() if isinstance(v, dict)}
                    for row in bindings
                ]
                out_key = str(params.get("output_key") or "sparql_rows")
                wm_updates[out_key] = rows
                out_payload = {"value": rows, "row_count": len(rows), "wm_updates": wm_updates}

            elif node_type == "LLMInterpret":
                out_key = str(params.get("output_key") or "llm_output")
                schema = params.get("response_schema") or {
                    "type": "object",
                    "required": ["classification", "confidence", "recommended_tag"],
                    "properties": {
                        "classification": {"type": "string"},
                        "confidence": {"type": "number"},
                        "recommended_tag": {"type": "string"},
                        "recommended_priority": {"type": "string"},
                        "justification": {"type": "string"},
                        "uncertain": {"type": "boolean"},
                    },
                }
                sys_prompt = str(
                    params.get("system_prompt")
                    or "Classify the SemPKM object and return concise structured JSON."
                )
                user_msg = str(
                    params.get("prompt")
                    or f"Analyze context: {json.dumps(ctx.wm, default=str)}"
                )
                if ctx.llm_service is not None:
                    output, replayed, act_iri = await self._proposal_compiler.run_llm_interpret(
                        ctx.db,
                        run_id=str(ctx.run.id),
                        activity_key=activity_key,
                        system_prompt=sys_prompt,
                        messages=[{"role": "user", "content": user_msg}],
                        response_schema=schema,
                        agent_iri=ctx.run.agent_iri,
                        delegator_user_iri=ctx.run.delegator_user_iri,
                        behavior_iri=ctx.run.behavior_iri,
                        llm_service=ctx.llm_service,
                    )
                else:
                    # Deterministic fallback when no external LLM provider is configured
                    fallback = params.get("fallback_output")
                    if isinstance(fallback, dict):
                        output = fallback
                    else:
                        title_txt = str(ctx.wm.get("task_title") or "")
                        urgent = any(
                            tok in title_txt.lower()
                            for tok in ("urgent", "outage", "blocker", "asap", "critical")
                        )
                        output = {
                            "classification": "high-impact" if urgent else "ambiguous",
                            "confidence": 0.62 if not urgent else 0.88,
                            "recommended_tag": "triaged",
                            "recommended_priority": "high" if urgent else "medium",
                            "justification": "Deterministic triage heuristic over task metadata",
                            "uncertain": not urgent,
                        }
                    replayed = False
                    act_iri = f"urn:sempkm:llm-fallback:{ctx.run.id}"

                if isinstance(output, dict) and (
                    output.get("uncertain") or float(output.get("confidence", 1.0)) < 0.7
                ):
                    ctx.run.uncertainty_json = json.dumps(
                        {
                            "node_iri": node_iri,
                            "reason": output.get("justification") or "Low classification confidence",
                            "confidence": output.get("confidence"),
                            "route": params.get("uncertainty_route") or "review",
                        }
                    )

                wm_updates[out_key] = output
                out_payload = {
                    "value": output,
                    "replayed": replayed,
                    "llm_activity_iri": act_iri,
                    "wm_updates": wm_updates,
                }

            elif node_type == "ConstructProposal":
                proposal_src = params.get("proposal")
                if proposal_src is None:
                    raise ProposalCompileError("ConstructProposal requires 'proposal'")
                compiled = await self._proposal_compiler.compile_and_bind(
                    ctx.db,
                    proposal=proposal_src,
                    agent_iri=ctx.run.agent_iri,
                    target_graph=str(params.get("target_graph") or CURRENT_GRAPH),
                    read_set_iris=params.get("read_set_iris"),
                    delegator_user_iri=ctx.run.delegator_user_iri,
                    require_grant=bool(params.get("require_grant", False)),
                    validate_grants=bool(params.get("validate_grants", True)),
                )
                out_key = str(params.get("output_key") or "compiled_proposal")
                compiled_dict = compiled.to_dict()
                wm_updates[out_key] = compiled_dict
                out_payload = {"value": compiled_dict, "wm_updates": wm_updates}

            elif node_type == "WriteHypothesis":
                agent_id = normalize_agent_id(
                    str(params.get("agent_id") or ctx.run.agent_iri)
                )
                title = str(params.get("title") or "Agent Hypothesis")
                confidence = float(params.get("confidence", 0.5))
                justification = str(params.get("justification") or "")
                subject_iri = params.get("subject_iri")
                predicate_iri = params.get("predicate_iri")
                proposed_value = params.get("proposed_value")
                command_type = str(params.get("command_type") or "object.patch")
                target_type = params.get("target_type")

                if ctx.run.is_shadow:
                    shadow_item = {
                        "kind": "WriteHypothesis",
                        "node_iri": node_iri,
                        "agent_id": agent_id,
                        "quarantine_graph": f"urn:sempkm:agent:{agent_id}:hypotheses",
                        "title": title,
                        "confidence": confidence,
                        "subject_iri": subject_iri,
                        "predicate_iri": predicate_iri,
                        "proposed_value": proposed_value,
                    }
                    ctx.would_have_executed.append(shadow_item)
                    out_payload = {"shadow": True, "would_have_executed": shadow_item}
                else:
                    rec = await self._epistemic.write_hypothesis(
                        agent_id=agent_id,
                        title=title,
                        confidence=confidence,
                        justification=justification,
                        generated_by=ctx.run.run_iri,
                        subject_iri=subject_iri,
                        predicate_iri=predicate_iri,
                        proposed_value=proposed_value,
                        command_type=command_type,
                        target_type=target_type,
                        agent_iri=ctx.run.agent_iri,
                    )
                    out_key = str(params.get("output_key") or "hypothesis_iri")
                    wm_updates[out_key] = rec.hypothesis_iri
                    out_payload = {
                        "value": rec.hypothesis_iri,
                        "hypothesis": rec.to_dict(),
                        "wm_updates": wm_updates,
                    }

            elif node_type == "SemPKMCommand":
                proposal_src = params.get("proposal") or params.get("commands")
                if proposal_src is None:
                    prop_key = str(params.get("proposal_key") or "compiled_proposal")
                    cached = ctx.wm.get(prop_key)
                    if isinstance(cached, dict) and "commands" in cached:
                        proposal_src = cached["commands"]
                    else:
                        proposal_src = cached
                if proposal_src is None:
                    raise ProposalCompileError("SemPKMCommand has no proposal or commands")

                compiled = await self._proposal_compiler.compile_and_bind(
                    ctx.db,
                    proposal=proposal_src,
                    agent_iri=ctx.run.agent_iri,
                    target_graph=str(params.get("target_graph") or CURRENT_GRAPH),
                    delegator_user_iri=ctx.run.delegator_user_iri,
                    require_grant=bool(params.get("require_grant", False)),
                    validate_grants=True,
                )

                node_autonomy = str(
                    params.get("autonomy_level") or ctx.deployment.autonomy_level
                )
                if ctx.run.is_shadow:
                    shadow_item = {
                        "kind": "SemPKMCommand",
                        "node_iri": node_iri,
                        "autonomy_level": node_autonomy,
                        "commands": compiled.commands_json,
                        "payload_hash": compiled.payload_hash,
                        "target_graph": compiled.target_graph,
                        "grant_iri": compiled.grant_iri,
                    }
                    ctx.would_have_executed.append(shadow_item)
                    out_payload = {"shadow": True, "would_have_executed": shadow_item}
                else:
                    if node_autonomy in ("observe", "propose"):
                        raise GrantDeniedError(
                            f"Autonomy level {node_autonomy!r} forbids direct live mutation",
                            agent_iri=ctx.run.agent_iri,
                        )
                    if node_autonomy == "act-reversible":
                        non_rev = [
                            c.command
                            for c in compiled.commands
                            if c.command not in REVERSIBLE_COMMANDS
                        ]
                        if non_rev:
                            raise GrantDeniedError(
                                f"act-reversible forbids non-reversible commands: {non_rev}",
                                agent_iri=ctx.run.agent_iri,
                            )

                    event_res = await self._commit_commands_with_grant(
                        ctx,
                        commands=compiled.commands,
                        target_graph=compiled.target_graph,
                        idempotency_key=f"{ctx.run.id}:{activity_key}",
                        payload_hash=compiled.payload_hash,
                    )
                    ev_iri = str(event_res.event_iri)
                    undo_meta = _build_undo_metadata(
                        autonomy_level=(
                            "autonomous_reversible"
                            if node_autonomy == "act-reversible"
                            else node_autonomy
                        ),
                        commands=compiled.commands,
                        event_iri=ev_iri,
                        affected_iris=event_res.affected_iris,
                    )
                    effects = list(ctx.wm.get("executed_effects") or [])
                    effects.append(
                        {
                            "node_iri": node_iri,
                            "event_iri": ev_iri,
                            "autonomy_level": node_autonomy,
                            "commands": compiled.commands_json,
                            "undone": False,
                            **undo_meta,
                        }
                    )
                    wm_updates["executed_effects"] = effects
                    wm_updates["last_event_iri"] = ev_iri
                    out_payload = {
                        "value": ev_iri,
                        "event_iri": ev_iri,
                        "undo_metadata": undo_meta,
                        "wm_updates": wm_updates,
                    }

            elif node_type == "RequestApproval":
                proposal_src = params.get("proposal") or params.get("commands")
                if proposal_src is None:
                    prop_key = str(params.get("proposal_key") or "compiled_proposal")
                    cached = ctx.wm.get(prop_key)
                    if isinstance(cached, dict) and "commands" in cached:
                        proposal_src = cached["commands"]
                    else:
                        proposal_src = cached
                if proposal_src is None:
                    raise ProposalCompileError("RequestApproval requires 'proposal' or 'commands'")

                if ctx.run.is_shadow:
                    compiled = await self._proposal_compiler.compile_and_bind(
                        ctx.db,
                        proposal=proposal_src,
                        agent_iri=ctx.run.agent_iri,
                        target_graph=str(params.get("target_graph") or CURRENT_GRAPH),
                        delegator_user_iri=ctx.run.delegator_user_iri,
                        require_grant=False,
                        validate_grants=True,
                    )
                    shadow_item = {
                        "kind": "RequestApproval",
                        "node_iri": node_iri,
                        "commands": compiled.commands_json,
                        "payload_hash": compiled.payload_hash,
                    }
                    ctx.would_have_executed.append(shadow_item)
                    out_payload = {"shadow": True, "would_have_executed": shadow_item}
                elif ctx.resume_target_path == node_path and ctx.run.approval_id:
                    # Resuming at suspended RequestApproval
                    approval = (
                        await ctx.db.execute(
                            select(CommandApproval).where(
                                CommandApproval.id == uuid.UUID(ctx.run.approval_id)
                            )
                        )
                    ).scalar_one_or_none()
                    if approval is None:
                        raise ValueError(f"CommandApproval {ctx.run.approval_id} not found")

                    sig_decision = (ctx.wake_signal or {}).get("decision")
                    if approval.status == "rejected" or sig_decision == "reject":
                        status = "failure"
                        err_msg = "Approval rejected by operator"
                        ctx.run.impasse_json = json.dumps(
                            {"reason": "approval_rejected", "approval_id": str(approval.id)}
                        )
                        out_payload = {"approval_id": str(approval.id), "status": "rejected"}
                    elif approval.status != "approved":
                        # Still pending -> remain suspended
                        ctx.run.cursor_json = json.dumps(
                            {"path": node_path, "node_iri": node_iri, "approval_id": str(approval.id)}
                        )
                        status = "suspended"
                        out_payload = {"approval_id": str(approval.id), "status": approval.status}
                    else:
                        fresh, stale_details = await check_preconditions_fresh(
                            self._client, approval
                        )
                        if not fresh:
                            approval.status = "stale"
                            approval.updated_at = _utcnow()
                            status = "failure"
                            err_msg = "Target object(s) changed since approval proposal (stale_precondition)"
                            ctx.run.impasse_json = json.dumps(
                                {
                                    "reason": "stale_precondition",
                                    "approval_id": str(approval.id),
                                    "details": stale_details,
                                }
                            )
                            out_payload = {"approval_id": str(approval.id), "status": "stale"}
                        else:
                            cmds = parse_approval_commands(json.loads(approval.payload_json))
                            event_res = await self._commit_commands_with_grant(
                                ctx,
                                commands=cmds,
                                target_graph=approval.target_graph or CURRENT_GRAPH,
                                idempotency_key=f"{ctx.run.id}:{activity_key}:approved",
                                payload_hash=approval.payload_hash,
                            )
                            ev_iri = str(event_res.event_iri)
                            now_dt = _utcnow()
                            approval.status = "executed"
                            approval.execution_count = int(approval.execution_count or 0) + 1
                            approval.executed_at = now_dt
                            approval.last_event_iri = ev_iri
                            approval.updated_at = now_dt

                            undo_meta = _build_undo_metadata(
                                autonomy_level="approval_required",
                                commands=cmds,
                                event_iri=ev_iri,
                                affected_iris=event_res.affected_iris,
                            )
                            effects = list(ctx.wm.get("executed_effects") or [])
                            effects.append(
                                {
                                    "node_iri": node_iri,
                                    "event_iri": ev_iri,
                                    "approval_id": str(approval.id),
                                    "autonomy_level": "approval_required",
                                    "commands": [c.model_dump(mode="json") for c in cmds],
                                    "undone": False,
                                    **undo_meta,
                                }
                            )
                            wm_updates["executed_effects"] = effects
                            wm_updates["last_event_iri"] = ev_iri
                            out_payload = {
                                "approval_id": str(approval.id),
                                "event_iri": ev_iri,
                                "wm_updates": wm_updates,
                            }
                else:
                    # First visit: compile proposal, persist durable CommandApproval, suspend at cursor
                    compiled = await self._proposal_compiler.compile_and_bind(
                        ctx.db,
                        proposal=proposal_src,
                        agent_iri=ctx.run.agent_iri,
                        target_graph=str(params.get("target_graph") or CURRENT_GRAPH),
                        delegator_user_iri=ctx.run.delegator_user_iri,
                        require_grant=False,
                        validate_grants=True,
                    )
                    approval = await self._proposal_compiler.create_approval(
                        ctx.db,
                        compiled=compiled,
                        agent_iri=ctx.run.agent_iri,
                        behavior_iri=ctx.run.behavior_iri,
                        run_id=str(ctx.run.id),
                        run_version=ctx.deployment.version,
                        autonomy_level="approval_required",
                    )
                    ctx.run.approval_id = str(approval.id)
                    ctx.run.cursor_json = json.dumps(
                        {
                            "path": node_path,
                            "node_iri": node_iri,
                            "approval_id": str(approval.id),
                            "approval_iri": approval.approval_iri,
                        }
                    )
                    status = "suspended"
                    out_payload = {
                        "approval_id": str(approval.id),
                        "approval_iri": approval.approval_iri,
                        "payload_hash": approval.payload_hash,
                    }

        except Exception as exc:
            status = "failure" if isinstance(exc, (GrantDeniedError, ProposalCompileError)) else "error"
            err_msg = str(exc)
            ctx.run.last_error = err_msg
            if isinstance(exc, GrantDeniedError):
                ctx.run.impasse_json = json.dumps(
                    {
                        "reason": "grant_denied",
                        "detail": err_msg,
                        "grant_iri": exc.grant_iri,
                    }
                )
            out_payload = {"error": err_msg}

        if wm_updates:
            ctx.wm.update(wm_updates)

        await self._record_node_run(
            ctx,
            node_iri=node_iri,
            node_type=node_type,
            activity_key=activity_key,
            is_activity=True,
            status=status,
            input_bindings=params,
            output=out_payload,
            error_message=err_msg,
            started_at=started,
        )
        return status

    async def _commit_commands_with_grant(
        self,
        ctx: _ExecContext,
        *,
        commands: list[Any],
        target_graph: str,
        idempotency_key: str,
        payload_hash: str,
    ):
        """Consume grant budget (if registered) and commit commands atomically via EventStore."""
        principal, grants = await _load_principal_and_grants(
            db=ctx.db, principal_id_raw=None, agent_iri=ctx.run.agent_iri
        )
        consumed_grant_id: uuid.UUID | None = None
        cost = max(1, len(commands))
        if grants:
            now = _utcnow()
            matched_grant: CommandGrant | None = None
            from app.commands.grants import _evaluate_single_grant

            for g in grants:
                viols = await _evaluate_single_grant(
                    g,
                    commands,
                    target_graph=target_graph,
                    is_bulk=False,
                    caller_delegator_iri=ctx.run.delegator_user_iri,
                    client=self._client,
                    prefix_registry=self._prefix_registry,
                    base_namespace=self._base_namespace,
                    app_allowed_commands=None,
                    now=now,
                )
                if not viols:
                    matched_grant = g
                    break
            if matched_grant is None:
                raise GrantDeniedError(
                    "Command denied by active CommandGrant constraints",
                    agent_iri=ctx.run.agent_iri,
                )
            ok, _ = await _atomic_consume_budget(
                matched_grant,
                cost,
                now,
                db=ctx.db,
                session_factory=None,
            )
            if not ok:
                raise GrantDeniedError(
                    "Grant budget exhausted during execution",
                    agent_iri=ctx.run.agent_iri,
                    grant_iri=matched_grant.grant_iri,
                )
            consumed_grant_id = matched_grant.id

        try:
            operations: list[Operation] = []
            batch_types: dict[str, list[str] | str] = {}
            for cmd in commands:
                op = await dispatch(
                    cmd,
                    self._base_namespace,
                    client=self._client,
                    target_graph=target_graph,
                    shapes_service=self._shapes_service,
                    batch_types=batch_types,
                    pending_operations=operations,
                )
                operations.append(op)

            store = ctx.event_store or EventStore(self._client)
            eff_delegator = ctx.run.delegator_user_iri or (
                principal.delegator_user_iri if principal else None
            )
            event_res = await store.commit(
                operations,
                performed_by=URIRef(ctx.run.agent_iri),
                performed_by_role="agent",
                target_graph=target_graph if target_graph != CURRENT_GRAPH else None,
                idempotency_key=idempotency_key,
                payload_hash=payload_hash,
                idempotency_principal=ctx.run.agent_iri,
                acted_on_behalf_of=URIRef(eff_delegator) if eff_delegator else None,
                had_plan=URIRef(ctx.run.behavior_iri),
            )
            if self._label_service is not None:
                try:
                    self._label_service.invalidate(event_res.affected_iris)
                except Exception:
                    pass
            return event_res
        except Exception:
            if consumed_grant_id is not None:
                await refund_grant_budget(consumed_grant_id, cost, db=ctx.db)
            raise

    async def _record_node_run(
        self,
        ctx: _ExecContext,
        *,
        node_iri: str,
        node_type: str,
        activity_key: str,
        is_activity: bool,
        status: str,
        input_bindings: dict[str, Any],
        output: dict[str, Any],
        error_message: str | None = None,
        started_at: datetime | None = None,
    ) -> AgentNodeRun:
        now = _utcnow()
        existing = ctx.recorded_nodes.get(activity_key)
        if existing is not None:
            existing.status = status
            existing.attempt = int(existing.attempt or 1) + 1
            existing.input_bindings_json = json.dumps(
                input_bindings, default=str, ensure_ascii=False
            )
            existing.output_json = json.dumps(output, default=str, ensure_ascii=False)
            existing.error_message = error_message
            existing.finished_at = now
            await ctx.db.flush()
            return existing

        row = AgentNodeRun(
            id=uuid.uuid4(),
            run_id=ctx.run.id,
            node_iri=node_iri,
            node_type=node_type,
            activity_key=activity_key,
            is_activity=is_activity,
            status=status,
            attempt=1,
            input_bindings_json=json.dumps(
                input_bindings, default=str, ensure_ascii=False
            ),
            output_json=json.dumps(output, default=str, ensure_ascii=False),
            error_message=error_message,
            started_at=started_at or now,
            finished_at=now,
            created_at=now,
        )
        ctx.db.add(row)
        await ctx.db.flush()
        ctx.recorded_nodes[activity_key] = row
        return row


def build_task_triage_vertical_slice_tree(
    *,
    task_iri: str,
    behavior_iri: str = "urn:sempkm:behavior:task-triage",
    agent_id: str = "task-triage-assistant",
    reversible_tag: str = "triaged",
    proposed_priority: str = "high",
) -> dict[str, Any]:
    """Build a skolemised sequential BehaviorTree for the ``bpkm:Task`` vertical slice.

    Demonstrates:
    1. ``BudgetGuard`` + ``Condition`` (ancestor guard re-checked on resume)
    2. ``SparqlSelect`` + ``LLMInterpret`` (recorded activities replayed without re-calling)
    3. ``WriteHypothesis`` (epistemic quarantine in ``urn:sempkm:agent:{id}:hypotheses``)
    4. ``SemPKMCommand`` (``act-reversible`` autonomous ``object.patch`` tagging with 1-click Undo)
    5. ``RequestApproval`` (durable approval gate for high-impact ``bpkm:priority`` update)
    """
    safe_task_iri = safe_iri(task_iri)
    safe_iri(behavior_iri)
    base = behavior_iri.rstrip("/")
    return {
        "node_iri": f"{base}/node/root-guard",
        "node_type": "BudgetGuard",
        "params": {"min_budget": 1},
        "child": {
            "node_iri": f"{base}/node/active-guard",
            "node_type": "Condition",
            "params": {"key": "triage_enabled", "op": "not_equals", "value": False},
            "child": {
                "node_iri": f"{base}/node/seq-main",
                "node_type": "Sequence",
                "children": [
                    {
                        "node_iri": f"{base}/node/fetch-task",
                        "node_type": "SparqlSelect",
                        "params": {
                            "query": (
                                "SELECT ?title ?priority ?status WHERE { "
                                f"{safe_task_iri} <http://purl.org/dc/terms/title> ?title . "
                                f"OPTIONAL {{ {safe_task_iri} <urn:sempkm:model:basic-pkm:priority> ?priority }} "
                                f"OPTIONAL {{ {safe_task_iri} <urn:sempkm:model:basic-pkm:taskStatus> ?status }} "
                                "}"
                            ),
                            "output_key": "task_rows",
                        },
                    },
                    {
                        "node_iri": f"{base}/node/interpret-task",
                        "node_type": "LLMInterpret",
                        "params": {
                            "output_key": "triage_llm",
                            "uncertainty_route": "review",
                        },
                    },
                    {
                        "node_iri": f"{base}/node/quarantine-hypothesis",
                        "node_type": "WriteHypothesis",
                        "params": {
                            "agent_id": agent_id,
                            "title": f"Task priority may require escalation to {proposed_priority}",
                            "confidence": 0.65,
                            "justification": "Ambiguous urgency cues detected during task triage",
                            "subject_iri": task_iri,
                            "predicate_iri": "urn:sempkm:model:basic-pkm:priority",
                            "proposed_value": proposed_priority,
                            "command_type": "object.patch",
                            "output_key": "triage_hypothesis_iri",
                        },
                    },
                    {
                        "node_iri": f"{base}/node/reversible-tag",
                        "node_type": "SemPKMCommand",
                        "params": {
                            "autonomy_level": "act-reversible",
                            "proposal": {
                                "operation": "object.patch",
                                "iri": task_iri,
                                "properties": {
                                    "urn:sempkm:model:basic-pkm:tags": reversible_tag,
                                },
                            },
                        },
                    },
                    {
                        "node_iri": f"{base}/node/approve-priority",
                        "node_type": "RequestApproval",
                        "params": {
                            "proposal": {
                                "operation": "object.patch",
                                "iri": task_iri,
                                "properties": {
                                    "urn:sempkm:model:basic-pkm:priority": proposed_priority,
                                },
                            },
                        },
                    },
                ],
            },
        },
    }
