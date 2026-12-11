"""SQLAlchemy ORM models for the Semantic Agent Runtime (migration 032)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def _utcnow() -> datetime:
    """Return naive UTC datetime matching SQLite storage conventions."""
    return datetime.now(UTC).replace(tzinfo=None)


def _format_dt(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(UTC).replace(tzinfo=None)
    return dt.replace(tzinfo=UTC).isoformat()


def _load_json(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        parsed = json.loads(raw)
        return parsed
    except Exception:
        return default


class AgentBehaviorDeployment(Base):
    """Compiled BehaviorSpec deployment pinned by SHA-256 IR hash and handler version."""

    __tablename__ = "agent_behavior_deployments"
    __table_args__ = (
        UniqueConstraint(
            "behavior_iri",
            "version",
            name="uq_agent_behavior_deployments_iri_ver",
        ),
        Index("ix_agent_behavior_deployments_behavior_iri", "behavior_iri"),
        Index("ix_agent_behavior_deployments_agent_iri", "agent_iri"),
        Index("ix_agent_behavior_deployments_ir_hash", "ir_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    behavior_iri: Mapped[str] = mapped_column(String(512), nullable=False)
    version: Mapped[str] = mapped_column(String(128), nullable=False)
    agent_iri: Mapped[str] = mapped_column(String(512), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text(), nullable=True)
    source_rdf_json: Mapped[str] = mapped_column(Text(), default="{}", nullable=False)
    compiled_ir_json: Mapped[str] = mapped_column(Text(), nullable=False)
    ir_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    handler_version: Mapped[str] = mapped_column(
        String(64), default="1.0.0", nullable=False
    )
    shadow_verified: Mapped[bool] = mapped_column(
        Boolean(), default=False, nullable=False
    )
    shadow_runs_count: Mapped[int] = mapped_column(
        Integer(), default=0, nullable=False
    )
    autonomy_level: Mapped[str] = mapped_column(
        String(32), default="propose", nullable=False
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    delegator_user_iri: Mapped[str | None] = mapped_column(
        String(512), nullable=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean(), default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    @property
    def compiled_ir(self) -> dict[str, Any]:
        val = _load_json(self.compiled_ir_json, {})
        return val if isinstance(val, dict) else {}

    @property
    def source_rdf(self) -> dict[str, Any]:
        val = _load_json(self.source_rdf_json, {})
        return val if isinstance(val, dict) else {}


class AgentBehaviorRun(Base):
    """Durable behavior execution with pinned IR hash, cursor, and working memory."""

    __tablename__ = "agent_behavior_runs"
    __table_args__ = (
        Index("ix_agent_behavior_runs_deployment_id", "deployment_id"),
        Index("ix_agent_behavior_runs_behavior_iri", "behavior_iri"),
        Index("ix_agent_behavior_runs_agent_iri", "agent_iri"),
        Index("ix_agent_behavior_runs_state", "state"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    run_iri: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    deployment_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_behavior_deployments.id", ondelete="CASCADE"), nullable=False
    )
    behavior_iri: Mapped[str] = mapped_column(String(512), nullable=False)
    agent_iri: Mapped[str] = mapped_column(String(512), nullable=False)
    delegator_user_iri: Mapped[str | None] = mapped_column(
        String(512), nullable=True
    )
    pinned_ir_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pinned_handler_version: Mapped[str] = mapped_column(
        String(64), default="1.0.0", nullable=False
    )
    state: Mapped[str] = mapped_column(String(32), default="ready", nullable=False)
    cursor_json: Mapped[str] = mapped_column(Text(), default="{}", nullable=False)
    working_memory_json: Mapped[str] = mapped_column(
        Text(), default="{}", nullable=False
    )
    wake_signals_json: Mapped[str] = mapped_column(
        Text(), default="[]", nullable=False
    )
    would_have_executed_json: Mapped[str] = mapped_column(
        Text(), default="[]", nullable=False
    )
    approval_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    impasse_json: Mapped[str | None] = mapped_column(Text(), nullable=True)
    uncertainty_json: Mapped[str | None] = mapped_column(Text(), nullable=True)
    is_shadow: Mapped[bool] = mapped_column(Boolean(), default=False, nullable=False)
    kill_switch_triggered: Mapped[bool] = mapped_column(
        Boolean(), default=False, nullable=False
    )
    trigger_event_iri: Mapped[str | None] = mapped_column(String(512), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text(), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    suspended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    @property
    def cursor(self) -> dict[str, Any]:
        val = _load_json(self.cursor_json, {})
        return val if isinstance(val, dict) else {}

    @property
    def working_memory(self) -> dict[str, Any]:
        val = _load_json(self.working_memory_json, {})
        return val if isinstance(val, dict) else {}

    @property
    def wake_signals(self) -> list[dict[str, Any]]:
        val = _load_json(self.wake_signals_json, [])
        return val if isinstance(val, list) else []

    @property
    def would_have_executed(self) -> list[dict[str, Any]]:
        val = _load_json(self.would_have_executed_json, [])
        return val if isinstance(val, list) else []

    @property
    def impasse(self) -> dict[str, Any] | None:
        val = _load_json(self.impasse_json, None)
        return val if isinstance(val, dict) else None

    @property
    def uncertainty(self) -> dict[str, Any] | None:
        val = _load_json(self.uncertainty_json, None)
        return val if isinstance(val, dict) else None


class AgentNodeRun(Base):
    """Recorded node execution / activity output for deterministic replay."""

    __tablename__ = "agent_node_runs"
    __table_args__ = (
        UniqueConstraint(
            "run_id",
            "activity_key",
            name="uq_agent_node_runs_run_activity_key",
        ),
        Index("ix_agent_node_runs_run_id", "run_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_behavior_runs.id", ondelete="CASCADE"), nullable=False
    )
    node_iri: Mapped[str] = mapped_column(String(512), nullable=False)
    node_type: Mapped[str] = mapped_column(String(64), nullable=False)
    activity_key: Mapped[str] = mapped_column(String(255), nullable=False)
    is_activity: Mapped[bool] = mapped_column(Boolean(), default=False, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    attempt: Mapped[int] = mapped_column(Integer(), default=1, nullable=False)
    input_bindings_json: Mapped[str] = mapped_column(
        Text(), default="{}", nullable=False
    )
    output_json: Mapped[str] = mapped_column(Text(), default="{}", nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text(), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    @property
    def input_bindings(self) -> dict[str, Any]:
        val = _load_json(self.input_bindings_json, {})
        return val if isinstance(val, dict) else {}

    @property
    def output(self) -> dict[str, Any]:
        val = _load_json(self.output_json, {})
        return val if isinstance(val, dict) else {}


class AgentGlobalControl(Base):
    """Global operator kill switch and pause-all control row."""

    __tablename__ = "agent_global_control"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default="global")
    kill_switch_active: Mapped[bool] = mapped_column(
        Boolean(), default=False, nullable=False
    )
    pause_all: Mapped[bool] = mapped_column(Boolean(), default=False, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text(), nullable=True)
    updated_by_user_iri: Mapped[str | None] = mapped_column(
        String(512), nullable=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
