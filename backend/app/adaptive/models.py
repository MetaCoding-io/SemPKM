"""SQLAlchemy models for Adaptive UI Phase 0: provenance & element telemetry."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base

VALID_SPEC_KINDS = frozenset({"view_spec", "dashboard_spec", "workflow_spec", "context_rule"})
VALID_PROVENANCE_OPS = frozenset({"create", "update", "delete", "revert"})
VALID_USAGE_EVENT_TYPES = frozenset({"open", "dwell", "query"})
VALID_USAGE_TARGET_KINDS = frozenset({"view_spec", "dashboard", "dashboard_block", "workflow"})


class SpecProvenanceRecord(Base):
    """Provenance and inverse-patch record for spec creations, edits, and reverts."""

    __tablename__ = "spec_provenance_records"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    spec_kind: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    spec_id: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    operation: Mapped[str] = mapped_column(String(32), nullable=False)
    actor: Mapped[str] = mapped_column(String(255), nullable=False)
    model_id: Mapped[str | None] = mapped_column(String(128), nullable=True, default=None)
    evidence_event_iris_json: Mapped[str] = mapped_column(
        Text(), nullable=False, default="[]", server_default="[]"
    )
    reason: Mapped[str] = mapped_column(
        Text(), nullable=False, default="", server_default=""
    )
    spec_snapshot_json: Mapped[str] = mapped_column(
        Text(), nullable=False, default="{}", server_default="{}"
    )
    undo_patch_json: Mapped[str] = mapped_column(
        Text(), nullable=False, default="{}", server_default="{}"
    )
    reverted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    reverted_by_record_id: Mapped[uuid.UUID | None] = mapped_column(
        nullable=True, default=None
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ViewUsageEvent(Base):
    """Element-level view, dashboard block, and workflow usage telemetry."""

    __tablename__ = "view_usage_events"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    target_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    target_id: Mapped[str] = mapped_column(String(512), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    dwell_ms: Mapped[int | None] = mapped_column(Integer, nullable=True, default=None)
    session_id: Mapped[str | None] = mapped_column(
        String(128), nullable=True, default=None, index=True
    )
    metadata_json: Mapped[str] = mapped_column(
        Text(), nullable=False, default="{}", server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )
