"""SQLAlchemy ORM models for entity embeddings and proactive gardening suggestions."""

from __future__ import annotations

import json
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class EntityEmbedding(Base):
    """Persisted dense vector representation of an RDF object's entity context."""

    __tablename__ = "entity_embeddings"

    object_iri: Mapped[str] = mapped_column(Text, primary_key=True)
    type_iri: Mapped[str] = mapped_column(Text, nullable=False, default="")
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    context_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    context_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    model_id: Mapped[str] = mapped_column(
        String(128), nullable=False, default="local-hash-256"
    )
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False, default=256)
    vector_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    @property
    def vector(self) -> list[float]:
        try:
            parsed = json.loads(self.vector_json or "[]")
            return [float(x) for x in parsed] if isinstance(parsed, list) else []
        except Exception:
            return []


class GardeningSuggestion(Base):
    """Proactive knowledge gardening suggestion (link, tag, or revisit)."""

    __tablename__ = "gardening_suggestions"
    __table_args__ = (
        Index("ix_gardening_suggestions_user_status", "user_id", "status"),
        Index("ix_gardening_suggestions_source", "source_iri"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_iri: Mapped[str] = mapped_column(Text, nullable=False)
    target_iri: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    suggestion_kind: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # link | tag | revisit
    predicate_iri: Mapped[str] = mapped_column(Text, nullable=False, default="")
    suggested_value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", index=True
    )  # pending | approved | dismissed
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
