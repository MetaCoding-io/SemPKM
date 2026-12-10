"""Immutable payload & precondition-hash command approval substrate (GH #116).

Implements ``.gsd/design/SEMANTIC-AGENTS-EPIC-REVIEW.md`` §9.7 & §9.9 Step 5:

- Persistent SQLite ``command_approvals`` table binding exact proposed command/batch
  JSON, deterministic canonical SHA-256 ``payload_hash``, ``precondition_sequence``
  (current ``EventStore`` ``sempkm:sequence``) and target-object ``precondition_hash``
  over the proposal's read-set, ``behavior_iri`` & ``run_version``, grant/capability
  snapshot, requesting principal, approving user, ``expires_at``,
  ``max_executions`` / ``execution_count``, ``autonomy_level``
  (``autonomous_reversible`` vs ``approval_required``), undo metadata, and status.
- Rejects execution with ``409 Conflict`` if:
  - payload hash changed (``payload_hash_mismatch``),
  - target objects mutated after ``precondition_sequence`` (``stale_precondition``),
  - approval expired (``approval_expired``), exhausted (``approval_exhausted``),
    rejected (``approval_rejected``), or still pending human approval
    (``approval_required``).
- Allows ``autonomous_reversible`` reversible internal actions to execute with
  visible undo metadata while gating ``approval_required`` mutations until approved.
- Prevents agent/service principals from self-approving or rejecting proposals.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import TypeAdapter
from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.auth.dependencies import require_role_or_api, scope_required
from app.auth.models import AgentPrincipal, CommandGrant, User
from app.commands.exceptions import CommandError
from app.commands.grants import (
    REVERSIBLE_COMMANDS,
    GrantDeniedError,
    _get_session_factory,
    _get_session_lock,
    _load_principal_and_grants,
)
from app.commands.schemas import (
    Command,
    CommandApprovalCreate,
    CommandApprovalDecisionRequest,
    CommandApprovalExecuteRequest,
    CommandApprovalExecuteResponse,
    CommandApprovalResponse,
)
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import get_triplestore_client, get_validation_queue, get_webhook_service
from app.events.store import EventStore
from app.rdf.namespaces import CURRENT_GRAPH
from app.services.webhooks import WebhookService
from app.sparql.builder import safe_iri
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue

logger = logging.getLogger(__name__)

_SINGLE_COMMAND_ADAPTER = TypeAdapter(Command)
_BATCH_COMMAND_ADAPTER = TypeAdapter(list[Command])

_AUTONOMY_LEVELS = frozenset({"autonomous_reversible", "approval_required"})
_NON_EXECUTABLE_GRANT_EFFECTS = frozenset({"observe", "propose"})


def _utcnow() -> datetime:
    """Return current UTC time as naive datetime matching SQLite storage conventions."""
    return datetime.now(UTC).replace(tzinfo=None)


def _normalize_dt(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def _format_dt(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    norm = _normalize_dt(dt)
    return norm.replace(tzinfo=UTC).isoformat() if norm is not None else None


def _parse_iso_datetime(raw: str | None) -> datetime | None:
    if not raw or not raw.strip():
        return None
    s = raw.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid ISO datetime for expires_at: {raw!r}",
        ) from exc
    return _normalize_dt(dt)


# ---------------------------------------------------------------------------
# SQLAlchemy ORM Model (must match migration 029_agent_approvals_and_llm_activities.py)
# ---------------------------------------------------------------------------


class CommandApproval(Base):
    """Durable, immutable-payload command approval bound to read-set preconditions."""

    __tablename__ = "command_approvals"
    __table_args__ = (
        Index("ix_command_approvals_approval_iri", "approval_iri"),
        Index("ix_command_approvals_status", "status"),
        Index("ix_command_approvals_requesting_principal", "requesting_principal"),
        Index("ix_command_approvals_run_id", "run_id"),
        Index("ix_command_approvals_behavior_iri", "behavior_iri"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    approval_iri: Mapped[str] = mapped_column(
        String(512), unique=True, nullable=False
    )
    payload_json: Mapped[str] = mapped_column(Text(), nullable=False)
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    target_graph: Mapped[str | None] = mapped_column(String(512), nullable=True)
    target_iris_json: Mapped[str] = mapped_column(
        Text(), default="[]", nullable=False
    )
    precondition_sequence: Mapped[int] = mapped_column(
        Integer(), default=0, nullable=False
    )
    precondition_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    behavior_iri: Mapped[str | None] = mapped_column(String(512), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    run_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    capability_snapshot_json: Mapped[str] = mapped_column(
        Text(), default="{}", nullable=False
    )
    requesting_principal: Mapped[str] = mapped_column(String(512), nullable=False)
    delegator_user_iri: Mapped[str | None] = mapped_column(String(512), nullable=True)
    approving_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approving_user_iri: Mapped[str | None] = mapped_column(String(512), nullable=True)
    decision_reason: Mapped[str | None] = mapped_column(Text(), nullable=True)
    autonomy_level: Mapped[str] = mapped_column(
        String(32), default="approval_required", nullable=False
    )
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    max_executions: Mapped[int] = mapped_column(Integer(), default=1, nullable=False)
    execution_count: Mapped[int] = mapped_column(Integer(), default=0, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    rejected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    executed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_event_iri: Mapped[str | None] = mapped_column(String(512), nullable=True)
    undo_metadata_json: Mapped[str | None] = mapped_column(Text(), nullable=True)
    prov_activity_iri: Mapped[str | None] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    @property
    def target_iris(self) -> list[str]:
        try:
            parsed = json.loads(self.target_iris_json or "[]")
            return [str(x) for x in parsed if str(x).strip()] if isinstance(parsed, list) else []
        except Exception:
            return []

    @property
    def capability_snapshot(self) -> dict[str, Any]:
        try:
            parsed = json.loads(self.capability_snapshot_json or "{}")
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}

    @property
    def undo_metadata(self) -> dict[str, Any] | None:
        if not self.undo_metadata_json:
            return None
        try:
            parsed = json.loads(self.undo_metadata_json)
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None


# ---------------------------------------------------------------------------
# Canonical hashing, target extraction & precondition snapshots
# ---------------------------------------------------------------------------


def parse_approval_commands(raw_commands: Any) -> list[Command]:
    """Validate single or batch command payload into typed ``Command`` models."""
    if isinstance(raw_commands, list):
        if not raw_commands:
            raise CommandError("Command batch must not be empty", status_code=400)
        return _BATCH_COMMAND_ADAPTER.validate_python(raw_commands)
    if isinstance(raw_commands, dict):
        return [_SINGLE_COMMAND_ADAPTER.validate_python(raw_commands)]
    raise CommandError("commands must be a command object or non-empty array", status_code=400)


def compute_canonical_payload_hash(
    commands: list[Command], target_graph: str | None
) -> str:
    """Compute deterministic canonical SHA-256 hex digest of normalized commands."""
    canonical_obj = {
        "target_graph": target_graph,
        "commands": [cmd.model_dump(mode="json") for cmd in commands],
    }
    canonical_json = json.dumps(
        canonical_obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(canonical_json.encode("utf-8")).hexdigest()


def serialize_canonical_commands(commands: list[Command]) -> str:
    """Serialize normalized commands deterministically for immutable storage."""
    return json.dumps(
        [cmd.model_dump(mode="json") for cmd in commands],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def extract_target_iris(
    commands: list[Command],
    read_set_iris: list[str] | None = None,
) -> list[str]:
    """Collect sorted unique target/read-set object IRIs referenced by commands."""
    iris: set[str] = set()

    def _add(val: str | None) -> None:
        if isinstance(val, str):
            trimmed = val.strip()
            if trimmed and not trimmed.startswith("@slot:"):
                iris.add(trimmed)

    for cmd in commands:
        params = cmd.params
        if hasattr(params, "iri"):
            _add(getattr(params, "iri", None))
        if hasattr(params, "source"):
            _add(getattr(params, "source", None))
        if hasattr(params, "target"):
            _add(getattr(params, "target", None))

    for extra in read_set_iris or []:
        _add(extra)

    return sorted(iris)


async def _query_max_event_sequence(client: TriplestoreClient) -> int:
    """Return MAX(sempkm:sequence) across RDF4J event graphs combined with local counter."""
    local_seq = EventStore(client).get_current_sequence()
    sparql = """PREFIX sempkm: <urn:sempkm:>
SELECT (MAX(?seq) AS ?maxSeq)
WHERE {
  GRAPH ?event {
    ?event sempkm:sequence ?seq .
  }
  FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
}"""
    try:
        res = await client.query(sparql)
        if isinstance(res, dict):
            bindings = res.get("results", {}).get("bindings", [])
            if bindings and isinstance(bindings[0], dict) and "maxSeq" in bindings[0]:
                raw_val = bindings[0]["maxSeq"].get("value")
                if raw_val is not None:
                    return max(local_seq, int(raw_val))
    except Exception:
        logger.warning("Failed to query MAX(sempkm:sequence) for approval precondition", exc_info=True)
    return local_seq


def _canonical_term_tuple(cell: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(cell.get("type", "")),
        str(cell.get("value", "")),
        str(cell.get("datatype", "")),
        str(cell.get("xml:lang", "")),
    )


async def compute_target_state_hash(
    client: TriplestoreClient,
    target_iris: list[str],
    *,
    target_graph: str | None = None,
) -> str:
    """Compute a deterministic SHA-256 hash of all current triples touching ``target_iris``."""
    if not target_iris:
        return hashlib.sha256(b"[]").hexdigest()

    effective_graph = target_graph or CURRENT_GRAPH
    try:
        graph_ref = safe_iri(effective_graph)
        iri_refs = [safe_iri(iri) for iri in target_iris]
    except ValueError:
        return hashlib.sha256(
            json.dumps(sorted(target_iris), separators=(",", ":")).encode("utf-8")
        ).hexdigest()

    values_block = " ".join(iri_refs)
    triples: set[tuple[str, str, str, str, str, str]] = set()

    outbound_sparql = (
        f"SELECT ?s ?p ?o WHERE {{ GRAPH {graph_ref} {{ "
        f"VALUES ?s {{ {values_block} }} ?s ?p ?o . }} }}"
    )
    inbound_sparql = (
        f"SELECT ?s ?p ?o WHERE {{ GRAPH {graph_ref} {{ "
        f"VALUES ?o {{ {values_block} }} ?s ?p ?o . }} }}"
    )

    for sparql in (outbound_sparql, inbound_sparql):
        try:
            res = await client.query(sparql)
        except Exception:
            logger.warning("Precondition state SPARQL query failed", exc_info=True)
            continue
        if not isinstance(res, dict):
            continue
        for row in res.get("results", {}).get("bindings", []):
            s_val = row.get("s", {}).get("value", "")
            p_val = row.get("p", {}).get("value", "")
            o_cell = row.get("o", {})
            o_type, o_val, o_dt, o_lang = _canonical_term_tuple(o_cell)
            if s_val and p_val:
                triples.add((s_val, p_val, o_type, o_val, o_dt, o_lang))

    canonical_rows = sorted(triples)
    serialized = json.dumps(
        canonical_rows, separators=(",", ":"), ensure_ascii=False
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


async def _find_mutated_iris_after_sequence(
    client: TriplestoreClient,
    target_iris: list[str],
    since_sequence: int,
) -> list[str]:
    """Return any IRIs in ``target_iris`` touched by an event with sequence > ``since_sequence``."""
    if not target_iris:
        return []
    try:
        iri_refs = ", ".join(safe_iri(iri) for iri in target_iris)
    except ValueError:
        return []

    sparql = f"""PREFIX sempkm: <urn:sempkm:>
SELECT DISTINCT ?affected
WHERE {{
  GRAPH ?event {{
    ?event a sempkm:Event ;
           sempkm:sequence ?seq ;
           sempkm:affectedIRI ?affected .
    FILTER(?seq > {int(since_sequence)})
    FILTER(?affected IN ({iri_refs}))
  }}
  FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
}}"""
    try:
        res = await client.query(sparql)
    except Exception:
        logger.warning("Precondition sequence mutation check failed", exc_info=True)
        return []

    if not isinstance(res, dict):
        return []
    mutated: list[str] = []
    for row in res.get("results", {}).get("bindings", []):
        val = row.get("affected", {}).get("value", "")
        if val and val not in mutated:
            mutated.append(val)
    return sorted(mutated)


async def check_preconditions_fresh(
    client: TriplestoreClient,
    approval: CommandApproval,
) -> tuple[bool, dict[str, Any]]:
    """Verify neither target-object state hash nor post-proposal event sequence mutated target IRIs."""
    target_iris = approval.target_iris
    current_seq = await _query_max_event_sequence(client)
    current_hash = await compute_target_state_hash(
        client, target_iris, target_graph=approval.target_graph
    )
    mutated_iris = await _find_mutated_iris_after_sequence(
        client, target_iris, approval.precondition_sequence
    )

    is_stale = bool(target_iris) and (
        current_hash != approval.precondition_hash or bool(mutated_iris)
    )
    details = {
        "precondition_sequence": approval.precondition_sequence,
        "current_sequence": current_seq,
        "precondition_hash": approval.precondition_hash,
        "current_precondition_hash": current_hash,
        "mutated_iris": mutated_iris,
    }
    return (not is_stale), details


def _build_undo_metadata(
    *,
    autonomy_level: str,
    commands: list[Command],
    event_iri: str,
    affected_iris: list[str],
) -> dict[str, Any]:
    reversible = all(cmd.command in REVERSIBLE_COMMANDS for cmd in commands)
    return {
        "reversible": reversible,
        "autonomy_level": autonomy_level,
        "event_iri": event_iri,
        "undo_endpoint": f"/browser/events/{event_iri}/undo" if reversible else None,
        "affected_iris": [iri for iri in affected_iris if iri],
        "operation_types": [cmd.command for cmd in commands],
    }


def _serialize_approval(row: CommandApproval) -> CommandApprovalResponse:
    try:
        commands_list = json.loads(row.payload_json or "[]")
        if not isinstance(commands_list, list):
            commands_list = [commands_list]
    except Exception:
        commands_list = []

    return CommandApprovalResponse(
        id=str(row.id),
        approval_iri=row.approval_iri,
        commands=commands_list,
        payload_hash=row.payload_hash,
        target_graph=row.target_graph,
        target_iris=row.target_iris,
        precondition_sequence=row.precondition_sequence,
        precondition_hash=row.precondition_hash,
        behavior_iri=row.behavior_iri,
        run_id=row.run_id,
        run_version=row.run_version,
        capability_snapshot=row.capability_snapshot,
        requesting_principal=row.requesting_principal,
        delegator_user_iri=row.delegator_user_iri,
        approving_user_id=str(row.approving_user_id) if row.approving_user_id else None,
        approving_user_iri=row.approving_user_iri,
        decision_reason=row.decision_reason,
        autonomy_level=row.autonomy_level,
        status=row.status,
        max_executions=row.max_executions,
        execution_count=row.execution_count,
        expires_at=_format_dt(row.expires_at),
        approved_at=_format_dt(row.approved_at),
        rejected_at=_format_dt(row.rejected_at),
        executed_at=_format_dt(row.executed_at),
        last_event_iri=row.last_event_iri,
        undo_metadata=row.undo_metadata,
        prov_activity_iri=row.prov_activity_iri,
        created_at=_format_dt(row.created_at),
        updated_at=_format_dt(row.updated_at),
    )


async def _load_approval_by_id_or_iri(
    db: AsyncSession, approval_id: str
) -> CommandApproval | None:
    raw = approval_id.strip()
    if raw.startswith("urn:sempkm:approval:"):
        res = await db.execute(
            select(CommandApproval)
            .where(CommandApproval.approval_iri == raw)
            .execution_options(populate_existing=True)
        )
        return res.scalar_one_or_none()
    try:
        aid = uuid.UUID(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Invalid approval_id UUID") from exc
    res = await db.execute(
        select(CommandApproval)
        .where(CommandApproval.id == aid)
        .execution_options(populate_existing=True)
    )
    return res.scalar_one_or_none()


async def _expire_if_overdue(db: AsyncSession, row: CommandApproval, now: datetime) -> bool:
    """If ``row`` is pending/approved and past ``expires_at``, mark ``expired``."""
    exp = _normalize_dt(row.expires_at)
    if exp is not None and now >= exp and row.status in ("pending", "approved"):
        row.status = "expired"
        row.updated_at = now
        await db.commit()
        await db.refresh(row)
        return True
    return False


def _conflict_response(
    *,
    code: str,
    error: str,
    approval: CommandApproval,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    content: dict[str, Any] = {
        "error": error,
        "detail": error,
        "code": code,
        "approval_id": str(approval.id),
        "approval_iri": approval.approval_iri,
        "status": approval.status,
        "payload_hash": approval.payload_hash,
    }
    if extra:
        content.update(extra)
    return JSONResponse(status_code=status.HTTP_409_CONFLICT, content=content)


async def _reserve_execution_slot(
    approval_id: uuid.UUID,
    *,
    autonomy_level: str,
    now: datetime,
    db: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession] | None,
) -> bool:
    """Atomically increment ``execution_count`` when within ``max_executions``."""
    allowed_statuses = (
        ("pending", "approved")
        if autonomy_level == "autonomous_reversible"
        else ("approved",)
    )

    async def _run(session: AsyncSession) -> bool:
        stmt = (
            update(CommandApproval)
            .where(
                CommandApproval.id == approval_id,
                CommandApproval.status.in_(allowed_statuses),
                CommandApproval.execution_count < CommandApproval.max_executions,
                or_(
                    CommandApproval.expires_at.is_(None),
                    CommandApproval.expires_at > now,
                ),
            )
            .values(
                execution_count=CommandApproval.execution_count + 1,
                updated_at=now,
            )
        )
        res = await session.execute(stmt)
        return res.rowcount == 1

    if session_factory is not None:
        async with _get_session_lock(session_factory):
            async with session_factory() as s:
                ok = await _run(s)
                if ok:
                    await s.commit()
                else:
                    await s.rollback()
                return ok
    ok = await _run(db)
    if ok:
        await db.commit()
    else:
        await db.rollback()
    return ok


async def _rollback_execution_slot(
    approval_id: uuid.UUID,
    *,
    db: AsyncSession,
    session_factory: async_sessionmaker[AsyncSession] | None,
) -> None:
    now = _utcnow()

    async def _run(session: AsyncSession) -> None:
        await session.execute(
            update(CommandApproval)
            .where(
                CommandApproval.id == approval_id,
                CommandApproval.execution_count > 0,
            )
            .values(
                execution_count=CommandApproval.execution_count - 1,
                updated_at=now,
            )
        )

    if session_factory is not None:
        async with _get_session_lock(session_factory):
            async with session_factory() as s:
                await _run(s)
                await s.commit()
    else:
        await _run(db)
        await db.commit()


# ---------------------------------------------------------------------------
# FastAPI Router (/api/commands/approvals/*)
# ---------------------------------------------------------------------------

approvals_router = APIRouter(prefix="/commands/approvals", tags=["command-approvals"])


@approvals_router.post(
    "",
    response_model=CommandApprovalResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(scope_required("commands:execute"))],
)
async def propose_command_approval(
    body: CommandApprovalCreate,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
) -> CommandApprovalResponse:
    """Propose an immutable command or batch bound to current preconditions."""
    try:
        commands = parse_approval_commands(body.commands)
    except CommandError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid commands payload: {exc}") from exc

    if body.autonomy_level not in _AUTONOMY_LEVELS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported autonomy_level: {body.autonomy_level}",
        )

    if body.autonomy_level == "autonomous_reversible":
        non_rev = [c.command for c in commands if c.command not in REVERSIBLE_COMMANDS]
        if non_rev:
            raise HTTPException(
                status_code=400,
                detail=(
                    "autonomy_level='autonomous_reversible' requires reversible commands; "
                    f"non-reversible: {', '.join(sorted(set(non_rev)))}"
                ),
            )

    now = _utcnow()
    expires_at: datetime | None = None
    if body.expires_at:
        expires_at = _parse_iso_datetime(body.expires_at)
    elif body.expires_in_seconds is not None:
        expires_at = now + timedelta(seconds=body.expires_in_seconds)

    if expires_at is not None and expires_at <= now:
        raise HTTPException(
            status_code=400,
            detail="expires_at must be in the future",
        )

    is_service = bool(getattr(request.state, "is_service_principal", False))
    principal_iri = (
        getattr(request.state, "agent_iri", None)
        if is_service
        else f"urn:sempkm:user:{user.id}"
    ) or f"urn:sempkm:user:{user.id}"
    delegator_iri: str | None = (
        getattr(request.state, "delegator_user_iri", None)
        if is_service
        else f"urn:sempkm:user:{user.id}"
    )

    # Snapshot principal + grants server-side
    grants_snapshot: list[dict[str, Any]] = []
    if is_service:
        principal_id_raw = getattr(request.state, "agent_principal_id", None)
        principal_row, grant_rows = await _load_principal_and_grants(
            db=db, principal_id_raw=principal_id_raw, agent_iri=principal_iri
        )
        if principal_row is not None and not delegator_iri:
            delegator_iri = principal_row.delegator_user_iri or (
                f"urn:sempkm:user:{principal_row.delegator_user_id}"
                if principal_row.delegator_user_id
                else None
            )
        for g in grant_rows:
            if not g.enabled or g.revoked_at is not None:
                continue
            g_exp = _normalize_dt(g.expires_at)
            if g_exp is not None and g_exp <= now:
                continue
            grants_snapshot.append(
                {
                    "grant_id": str(g.id),
                    "grant_iri": g.grant_iri,
                    "allowed_commands": g.allowed_commands,
                    "target_graph": g.target_graph,
                    "allowed_target_classes": g.allowed_target_classes,
                    "permitted_predicates": g.permitted_predicates,
                    "effect_class": g.effect_class,
                    "remaining_budget": g.remaining_budget,
                    "expires_at": _format_dt(g.expires_at),
                    "shacl_shape_hash": hashlib.sha256(
                        (g.shacl_shape_turtle or "").encode("utf-8")
                    ).hexdigest(),
                }
            )
        if body.autonomy_level == "autonomous_reversible" and grants_snapshot:
            executable_grants = [
                gs
                for gs in grants_snapshot
                if gs["effect_class"] not in _NON_EXECUTABLE_GRANT_EFFECTS
            ]
            if not executable_grants:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Agent principal only holds observe/propose grants; autonomous_reversible denied",
                )

    capability_snapshot: dict[str, Any] = {
        **body.capability_snapshot,
        "principal": principal_iri,
        "is_service_principal": is_service,
        "principal_type": getattr(request.state, "principal_type", "user"),
        "delegator_user_iri": delegator_iri,
        "grants": grants_snapshot,
    }

    payload_json = serialize_canonical_commands(commands)
    payload_hash = compute_canonical_payload_hash(commands, body.target_graph)
    target_iris = extract_target_iris(commands, body.read_set_iris)
    precondition_sequence = await _query_max_event_sequence(client)
    precondition_hash = await compute_target_state_hash(
        client, target_iris, target_graph=body.target_graph
    )

    approval_id = uuid.uuid4()
    approval_iri = f"urn:sempkm:approval:{approval_id}"

    approval = CommandApproval(
        id=approval_id,
        approval_iri=approval_iri,
        payload_json=payload_json,
        payload_hash=payload_hash,
        target_graph=body.target_graph,
        target_iris_json=json.dumps(target_iris),
        precondition_sequence=precondition_sequence,
        precondition_hash=precondition_hash,
        behavior_iri=body.behavior_iri,
        run_id=body.run_id,
        run_version=body.run_version,
        capability_snapshot_json=json.dumps(
            capability_snapshot, sort_keys=True, separators=(",", ":")
        ),
        requesting_principal=principal_iri,
        delegator_user_iri=delegator_iri,
        autonomy_level=body.autonomy_level,
        status="pending",
        max_executions=body.max_executions,
        execution_count=0,
        expires_at=expires_at,
    )
    db.add(approval)
    await db.commit()
    await db.refresh(approval)
    return _serialize_approval(approval)


def _resolve_caller_identity(request: Request, user: User) -> tuple[bool, str, bool]:
    """Return ``(is_service_principal, caller_principal_iri, is_human_owner)``."""
    is_service = bool(getattr(request.state, "is_service_principal", False))
    if is_service:
        caller_iri = (
            getattr(request.state, "agent_iri", None)
            or f"urn:sempkm:user:{user.id}"
        )
    else:
        caller_iri = f"urn:sempkm:user:{user.id}"
    is_human_owner = (user.role == "owner") and (not is_service)
    return is_service, caller_iri, is_human_owner


def _can_access_approval(
    approval: CommandApproval,
    *,
    is_service: bool,
    caller_iri: str,
    is_human_owner: bool,
) -> bool:
    if is_human_owner:
        return True
    if is_service:
        return approval.requesting_principal == caller_iri
    return (
        approval.requesting_principal == caller_iri
        or (
            approval.delegator_user_iri is not None
            and approval.delegator_user_iri == caller_iri
        )
    )


class _DelegatedAgentRequest:
    """Request proxy enforcing the proposing agent's SHACL grants when a human triggers execution."""

    def __init__(self, base_request: Request, approval: CommandApproval) -> None:
        self._base = base_request
        snap = approval.capability_snapshot
        principal_type = str(snap.get("principal_type") or "agent")
        if approval.requesting_principal.startswith("urn:sempkm:app:"):
            principal_type = "app"
        has_grants = bool(snap.get("grants")) or principal_type != "app"
        self.state = SimpleNamespace(
            is_service_principal=True,
            agent_iri=approval.requesting_principal,
            principal_type=principal_type,
            has_registered_agent_principal=has_grants,
            agent_principal_id=None,
            delegator_user_iri=approval.delegator_user_iri,
            plan_iri=approval.behavior_iri or approval.approval_iri,
            app_allowed_commands=None,
        )

    @property
    def app(self) -> Any:
        return self._base.app

    @property
    def headers(self) -> Any:
        return self._base.headers

    @property
    def cookies(self) -> Any:
        return self._base.cookies

    @property
    def client(self) -> Any:
        return self._base.client


@approvals_router.get("", response_model=list[CommandApprovalResponse])
async def list_command_approvals(
    request: Request,
    status_filter: str | None = Query(default=None, alias="status"),
    run_id: str | None = Query(default=None),
    behavior_iri: str | None = Query(default=None),
    autonomy_level: str | None = Query(default=None),
    requesting_principal: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: User = Depends(require_role_or_api("owner", "member")),
    db: AsyncSession = Depends(get_db_session),
) -> list[CommandApprovalResponse]:
    """List proposed command approvals scoped to the caller's principal/delegation."""
    is_service, caller_iri, is_human_owner = _resolve_caller_identity(request, user)
    now = _utcnow()
    # Lazily expire overdue pending/approved proposals before filtering
    await db.execute(
        update(CommandApproval)
        .where(
            CommandApproval.status.in_(("pending", "approved")),
            CommandApproval.expires_at.is_not(None),
            CommandApproval.expires_at <= now,
        )
        .values(status="expired", updated_at=now)
    )
    await db.commit()

    stmt = select(CommandApproval).order_by(CommandApproval.created_at.desc())
    if not is_human_owner:
        if is_service:
            stmt = stmt.where(CommandApproval.requesting_principal == caller_iri)
        else:
            stmt = stmt.where(
                or_(
                    CommandApproval.requesting_principal == caller_iri,
                    CommandApproval.delegator_user_iri == caller_iri,
                )
            )
    if status_filter:
        stmt = stmt.where(CommandApproval.status == status_filter)
    if run_id:
        stmt = stmt.where(CommandApproval.run_id == run_id)
    if behavior_iri:
        stmt = stmt.where(CommandApproval.behavior_iri == behavior_iri)
    if autonomy_level:
        stmt = stmt.where(CommandApproval.autonomy_level == autonomy_level)
    if requesting_principal:
        stmt = stmt.where(CommandApproval.requesting_principal == requesting_principal)

    stmt = stmt.offset(offset).limit(limit)
    rows = (await db.execute(stmt)).scalars().all()
    return [_serialize_approval(r) for r in rows]


@approvals_router.get("/{approval_id}", response_model=CommandApprovalResponse)
async def get_command_approval(
    approval_id: str,
    request: Request,
    user: User = Depends(require_role_or_api("owner", "member")),
    db: AsyncSession = Depends(get_db_session),
) -> CommandApprovalResponse:
    """Fetch full details of a proposed command approval (scoped by principal/delegator)."""
    approval = await _load_approval_by_id_or_iri(db, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Command approval not found")
    is_service, caller_iri, is_human_owner = _resolve_caller_identity(request, user)
    if not _can_access_approval(
        approval,
        is_service=is_service,
        caller_iri=caller_iri,
        is_human_owner=is_human_owner,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to access this command approval",
        )
    await _expire_if_overdue(db, approval, _utcnow())
    return _serialize_approval(approval)


@approvals_router.post("/{approval_id}/approve", response_model=CommandApprovalResponse)
async def approve_command_approval(
    approval_id: str,
    request: Request,
    body: CommandApprovalDecisionRequest | None = None,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    db: AsyncSession = Depends(get_db_session),
) -> Any:
    """Approve a pending command proposal (human principals only)."""
    if getattr(request.state, "is_service_principal", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Agent/service principals cannot approve command proposals",
        )

    approval = await _load_approval_by_id_or_iri(db, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Command approval not found")

    if (
        user.role != "owner"
        and f"urn:sempkm:user:{user.id}" != approval.delegator_user_iri
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the delegating user or an instance owner may approve this proposal",
        )

    now = _utcnow()
    if await _expire_if_overdue(db, approval, now):
        return _conflict_response(
            code="approval_expired",
            error="Cannot approve: approval has expired",
            approval=approval,
        )

    if body and body.expected_payload_hash and body.expected_payload_hash != approval.payload_hash:
        return _conflict_response(
            code="payload_hash_mismatch",
            error="expected_payload_hash does not match stored immutable payload_hash",
            approval=approval,
            extra={
                "expected_payload_hash": body.expected_payload_hash,
                "actual_payload_hash": approval.payload_hash,
            },
        )

    if approval.status != "pending":
        code_map = {
            "approved": "already_approved",
            "rejected": "approval_rejected",
            "expired": "approval_expired",
            "stale": "stale_precondition",
            "executed": "approval_exhausted",
        }
        return _conflict_response(
            code=code_map.get(approval.status, "invalid_state"),
            error=f"Cannot approve proposal in status '{approval.status}'",
            approval=approval,
        )

    fresh, details = await check_preconditions_fresh(client, approval)
    if not fresh:
        approval.status = "stale"
        approval.updated_at = now
        await db.commit()
        await db.refresh(approval)
        return _conflict_response(
            code="stale_precondition",
            error="Cannot approve: target object(s) mutated since proposal",
            approval=approval,
            extra=details,
        )

    approval.status = "approved"
    approval.approving_user_id = user.id
    approval.approving_user_iri = f"urn:sempkm:user:{user.id}"
    approval.decision_reason = body.reason if body else None
    approval.approved_at = now
    approval.updated_at = now
    await db.commit()
    await db.refresh(approval)
    return _serialize_approval(approval)


@approvals_router.post("/{approval_id}/reject", response_model=CommandApprovalResponse)
async def reject_command_approval(
    approval_id: str,
    request: Request,
    body: CommandApprovalDecisionRequest | None = None,
    user: User = Depends(require_role_or_api("owner", "member")),
    db: AsyncSession = Depends(get_db_session),
) -> Any:
    """Reject a pending or approved-but-unexecuted command proposal."""
    if getattr(request.state, "is_service_principal", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Agent/service principals cannot reject command proposals",
        )

    approval = await _load_approval_by_id_or_iri(db, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Command approval not found")

    if (
        user.role != "owner"
        and f"urn:sempkm:user:{user.id}" != approval.delegator_user_iri
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only the delegating user or an instance owner may reject this proposal",
        )

    now = _utcnow()
    if await _expire_if_overdue(db, approval, now):
        return _conflict_response(
            code="approval_expired",
            error="Cannot reject: approval has expired",
            approval=approval,
        )

    if body and body.expected_payload_hash and body.expected_payload_hash != approval.payload_hash:
        return _conflict_response(
            code="payload_hash_mismatch",
            error="expected_payload_hash does not match stored immutable payload_hash",
            approval=approval,
        )

    if approval.status not in ("pending", "approved"):
        return _conflict_response(
            code=f"approval_{approval.status}",
            error=f"Cannot reject proposal in status '{approval.status}'",
            approval=approval,
        )

    approval.status = "rejected"
    approval.approving_user_id = user.id
    approval.approving_user_iri = f"urn:sempkm:user:{user.id}"
    approval.decision_reason = body.reason if body else None
    approval.rejected_at = now
    approval.updated_at = now
    await db.commit()
    await db.refresh(approval)
    return _serialize_approval(approval)


@approvals_router.post(
    "/{approval_id}/execute",
    response_model=CommandApprovalExecuteResponse,
    dependencies=[Depends(scope_required("commands:execute"))],
)
async def execute_command_approval(
    approval_id: str,
    request: Request,
    response: Response,
    body: CommandApprovalExecuteRequest | None = None,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    webhook_service: WebhookService = Depends(get_webhook_service),
    db: AsyncSession = Depends(get_db_session),
) -> Any:
    """Execute an approved (or ``autonomous_reversible``) command proposal.

    Enforces:
    1. Immutable canonical ``payload_hash`` verification (rejects with ``409`` if changed).
    2. Expiry and ``max_executions`` bounds (``409``).
    3. Autonomy gate (``approval_required`` must be ``approved``; ``autonomous_reversible``
       may execute from ``pending`` or ``approved`` when all commands are reversible).
    4. Precondition freshness against ``precondition_sequence`` and target-object
       ``precondition_hash`` (``409`` ``stale_precondition``).
    5. Server-side SHACL-constrained grant evaluation for service/agent principals.
    """
    approval = await _load_approval_by_id_or_iri(db, approval_id)
    if approval is None:
        raise HTTPException(status_code=404, detail="Command approval not found")

    is_service, caller_iri, is_human_owner = _resolve_caller_identity(request, user)
    if not _can_access_approval(
        approval,
        is_service=is_service,
        caller_iri=caller_iri,
        is_human_owner=is_human_owner,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not authorized to execute this command approval",
        )

    req_body = body or CommandApprovalExecuteRequest()

    # 1. Immutable payload verification
    try:
        stored_commands = parse_approval_commands(json.loads(approval.payload_json))
    except Exception as exc:
        return _conflict_response(
            code="payload_hash_mismatch",
            error=f"Stored approval payload failed validation: {exc}",
            approval=approval,
        )

    recomputed_hash = compute_canonical_payload_hash(stored_commands, approval.target_graph)
    if recomputed_hash != approval.payload_hash:
        return _conflict_response(
            code="payload_hash_mismatch",
            error="Stored approval payload hash mismatch",
            approval=approval,
            extra={
                "expected_payload_hash": approval.payload_hash,
                "actual_payload_hash": recomputed_hash,
            },
        )

    if req_body.expected_payload_hash and req_body.expected_payload_hash != approval.payload_hash:
        return _conflict_response(
            code="payload_hash_mismatch",
            error="Payload hash mismatch: expected_payload_hash differs from approved payload",
            approval=approval,
            extra={
                "expected_payload_hash": approval.payload_hash,
                "actual_payload_hash": req_body.expected_payload_hash,
            },
        )

    if req_body.commands is not None or req_body.target_graph is not None:
        try:
            caller_cmds = (
                parse_approval_commands(req_body.commands)
                if req_body.commands is not None
                else stored_commands
            )
        except CommandError as exc:
            return _conflict_response(
                code="payload_hash_mismatch",
                error=f"Supplied commands differ or are invalid: {exc.message}",
                approval=approval,
            )
        caller_graph = (
            req_body.target_graph
            if req_body.target_graph is not None
            else approval.target_graph
        )
        caller_hash = compute_canonical_payload_hash(caller_cmds, caller_graph)
        if caller_hash != approval.payload_hash:
            return _conflict_response(
                code="payload_hash_mismatch",
                error="Payload hash mismatch: supplied payload differs from approved payload",
                approval=approval,
                extra={
                    "expected_payload_hash": approval.payload_hash,
                    "actual_payload_hash": caller_hash,
                },
            )

    # 2. Expiry & status checks
    now = _utcnow()
    if await _expire_if_overdue(db, approval, now):
        return _conflict_response(
            code="approval_expired",
            error="Approval has expired",
            approval=approval,
        )

    if approval.status == "rejected":
        return _conflict_response(
            code="approval_rejected",
            error="Approval has been rejected",
            approval=approval,
        )
    if approval.status == "expired":
        return _conflict_response(
            code="approval_expired",
            error="Approval has expired",
            approval=approval,
        )
    if approval.status == "stale":
        return _conflict_response(
            code="stale_precondition",
            error="Approval precondition is stale; re-propose required",
            approval=approval,
        )
    if approval.status == "executed" or approval.execution_count >= approval.max_executions:
        return _conflict_response(
            code="approval_exhausted",
            error="Approval execution budget exhausted",
            approval=approval,
            extra={
                "execution_count": approval.execution_count,
                "max_executions": approval.max_executions,
            },
        )

    if approval.autonomy_level == "approval_required" and approval.status != "approved":
        return _conflict_response(
            code="approval_required",
            error="Approval is pending human approval before execution",
            approval=approval,
        )

    if approval.autonomy_level == "autonomous_reversible":
        non_rev = [
            c.command for c in stored_commands if c.command not in REVERSIBLE_COMMANDS
        ]
        if non_rev:
            return _conflict_response(
                code="non_reversible_command",
                error="autonomous_reversible approval contains non-reversible commands",
                approval=approval,
            )

    # 3. Precondition freshness check (target-object state hash + sequence)
    fresh, precond_details = await check_preconditions_fresh(client, approval)
    if not fresh:
        approval.status = "stale"
        approval.updated_at = now
        await db.commit()
        await db.refresh(approval)
        return _conflict_response(
            code="stale_precondition",
            error="Precondition is stale: target object(s) mutated since proposal",
            approval=approval,
            extra=precond_details,
        )

    # 4. Reserve execution slot atomically before mutating triplestore
    session_factory = _get_session_factory(request)
    reserved = await _reserve_execution_slot(
        approval.id,
        autonomy_level=approval.autonomy_level,
        now=now,
        db=db,
        session_factory=session_factory,
    )
    if not reserved:
        await db.refresh(approval)
        return _conflict_response(
            code="approval_exhausted",
            error="Approval execution slot could not be reserved",
            approval=approval,
        )

    # 5. Execute through the shared command pipeline (grant check + dispatch + EventStore)
    from app.commands.router import execute_parsed_commands

    idempotency_key = req_body.idempotency_key or request.headers.get("Idempotency-Key")
    if idempotency_key is not None:
        idempotency_key = idempotency_key.strip() or None

    is_agent_proposal = bool(
        approval.capability_snapshot.get("is_service_principal")
        or approval.requesting_principal.startswith(("urn:sempkm:agent:", "urn:sempkm:app:"))
    )
    eff_request: Any = (
        _DelegatedAgentRequest(request, approval)
        if (not is_service and is_agent_proposal)
        else request
    )

    try:
        exec_outcome = await execute_parsed_commands(
            request=eff_request,
            response=response,
            user=user,
            client=client,
            validation_queue=validation_queue,
            webhook_service=webhook_service,
            commands=stored_commands,
            target_graph=approval.target_graph,
            idempotency_key=idempotency_key,
            plan_iri_override=approval.behavior_iri or approval.approval_iri,
        )
    except GrantDeniedError as exc:
        await _rollback_execution_slot(
            approval.id, db=db, session_factory=session_factory
        )
        return JSONResponse(status_code=403, content=exc.to_payload())
    except CommandError as exc:
        await _rollback_execution_slot(
            approval.id, db=db, session_factory=session_factory
        )
        content: dict[str, Any] = {"error": exc.message}
        details = getattr(exc, "details", None)
        if isinstance(details, dict) and details:
            content.update(details)
        return JSONResponse(status_code=exc.status_code, content=content)
    except Exception as exc:
        await _rollback_execution_slot(
            approval.id, db=db, session_factory=session_factory
        )
        logger.exception("Approval execution failed for %s", approval.id)
        return JSONResponse(
            status_code=500,
            content={"error": f"Internal error: {exc}"},
        )

    if isinstance(exec_outcome, JSONResponse):
        await _rollback_execution_slot(
            approval.id, db=db, session_factory=session_factory
        )
        return exec_outcome

    cmd_resp = exec_outcome
    affected_iris = [r.iri for r in cmd_resp.results if r.iri]
    undo_metadata = _build_undo_metadata(
        autonomy_level=approval.autonomy_level,
        commands=stored_commands,
        event_iri=cmd_resp.event_iri,
        affected_iris=affected_iris,
    )

    # Log PROV-O activity if ops_log_service is mounted on app.state
    prov_activity_iri: str | None = None
    ops_log = getattr(request.app.state, "ops_log_service", None)
    if ops_log is not None:
        try:
            prov_activity_iri = await ops_log.log_activity(
                activity_type="agent.approval.execute",
                label=(
                    f"Executed {approval.autonomy_level} approval {approval.approval_iri}"
                ),
                actor=approval.requesting_principal,
                acted_on_behalf_of=approval.delegator_user_iri,
                had_plan=approval.behavior_iri or approval.approval_iri,
                used_iris=[approval.approval_iri, cmd_resp.event_iri, *affected_iris[:8]],
                status="success",
            )
        except Exception:
            logger.warning("Failed to log approval execution to ops log", exc_info=True)

    # Refresh and finalize approval row
    async def _finalize(session: AsyncSession) -> CommandApproval:
        row = (
            await session.execute(
                select(CommandApproval).where(CommandApproval.id == approval.id)
            )
        ).scalar_one()
        row.executed_at = now
        row.last_event_iri = cmd_resp.event_iri
        row.undo_metadata_json = json.dumps(
            undo_metadata, sort_keys=True, separators=(",", ":")
        )
        if prov_activity_iri:
            row.prov_activity_iri = prov_activity_iri
        if row.execution_count >= row.max_executions:
            row.status = "executed"
        row.updated_at = now
        return row

    if session_factory is not None:
        async with _get_session_lock(session_factory):
            async with session_factory() as s:
                final_row = await _finalize(s)
                await s.commit()
                await s.refresh(final_row)
    else:
        final_row = await _finalize(db)
        await db.commit()
        await db.refresh(final_row)

    response.headers["X-SemPKM-Approval-IRI"] = final_row.approval_iri
    response.headers["X-SemPKM-Event-IRI"] = cmd_resp.event_iri

    return CommandApprovalExecuteResponse(
        approval=_serialize_approval(final_row),
        results=cmd_resp.results,
        event_iri=cmd_resp.event_iri,
        timestamp=cmd_resp.timestamp,
        idempotent_replay=cmd_resp.idempotent_replay,
        undo_metadata=undo_metadata,
    )
