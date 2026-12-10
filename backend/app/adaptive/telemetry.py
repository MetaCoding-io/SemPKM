"""Element-level view, dashboard block, and workflow usage telemetry."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from app.adaptive.models import (
    VALID_USAGE_EVENT_TYPES,
    VALID_USAGE_TARGET_KINDS,
    ViewUsageEvent,
)

logger = logging.getLogger(__name__)


@dataclass
class ViewUsageEventData:
    """Read model for a persisted ViewUsageEvent."""

    id: str
    user_id: str
    target_kind: str
    target_id: str
    event_type: str
    dwell_ms: int | None = None
    session_id: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "target_kind": self.target_kind,
            "target_id": self.target_id,
            "event_type": self.event_type,
            "dwell_ms": self.dwell_ms,
            "session_id": self.session_id,
            "metadata": self.metadata,
            "created_at": self.created_at,
        }


class TelemetryService:
    """Persists and aggregates per-user ViewUsageEvent telemetry."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    async def record_event(
        self,
        *,
        user_id: uuid.UUID,
        target_kind: str,
        target_id: str,
        event_type: str,
        dwell_ms: int | None = None,
        session_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ViewUsageEventData:
        if target_kind not in VALID_USAGE_TARGET_KINDS:
            raise ValueError(f"Invalid target_kind: {target_kind!r}")
        if event_type not in VALID_USAGE_EVENT_TYPES:
            raise ValueError(f"Invalid event_type: {event_type!r}")
        if not target_id or not target_id.strip():
            raise ValueError("target_id is required")

        row = ViewUsageEvent(
            id=uuid.uuid4(),
            user_id=user_id,
            target_kind=target_kind,
            target_id=target_id.strip(),
            event_type=event_type,
            dwell_ms=dwell_ms,
            session_id=session_id,
            metadata_json=json.dumps(metadata or {}),
        )
        async with self._session_factory() as session:
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return self._to_data(row)

    async def record_batch(
        self,
        *,
        user_id: uuid.UUID,
        events: list[dict[str, Any]],
    ) -> list[ViewUsageEventData]:
        if not events:
            return []

        rows: list[ViewUsageEvent] = []
        for item in events:
            target_kind = item.get("target_kind", "")
            event_type = item.get("event_type", "")
            target_id = str(item.get("target_id") or "").strip()
            if target_kind not in VALID_USAGE_TARGET_KINDS:
                raise ValueError(f"Invalid target_kind: {target_kind!r}")
            if event_type not in VALID_USAGE_EVENT_TYPES:
                raise ValueError(f"Invalid event_type: {event_type!r}")
            if not target_id:
                raise ValueError("target_id is required")

            rows.append(
                ViewUsageEvent(
                    id=uuid.uuid4(),
                    user_id=user_id,
                    target_kind=target_kind,
                    target_id=target_id,
                    event_type=event_type,
                    dwell_ms=item.get("dwell_ms"),
                    session_id=item.get("session_id"),
                    metadata_json=json.dumps(item.get("metadata") or {}),
                )
            )

        async with self._session_factory() as session:
            session.add_all(rows)
            await session.commit()
            for r in rows:
                await session.refresh(r)
            return [self._to_data(r) for r in rows]

    async def list_events(
        self,
        user_id: uuid.UUID,
        *,
        target_kind: str | None = None,
        target_id: str | None = None,
        event_type: str | None = None,
        session_id: str | None = None,
        limit: int = 100,
    ) -> list[ViewUsageEventData]:
        async with self._session_factory() as session:
            stmt = select(ViewUsageEvent).where(ViewUsageEvent.user_id == user_id)
            if target_kind:
                stmt = stmt.where(ViewUsageEvent.target_kind == target_kind)
            if target_id:
                stmt = stmt.where(ViewUsageEvent.target_id == target_id)
            if event_type:
                stmt = stmt.where(ViewUsageEvent.event_type == event_type)
            if session_id:
                stmt = stmt.where(ViewUsageEvent.session_id == session_id)
            stmt = stmt.order_by(ViewUsageEvent.created_at.desc()).limit(
                max(1, min(limit, 1000))
            )
            res = await session.execute(stmt)
            return [self._to_data(r) for r in res.scalars().all()]

    async def summarize_usage(
        self,
        user_id: uuid.UUID,
        *,
        target_kind: str | None = None,
    ) -> list[dict[str, Any]]:
        """Aggregate open/dwell/query counts and dwell durations per target."""
        events = await self.list_events(
            user_id, target_kind=target_kind, limit=1000
        )
        agg: dict[tuple[str, str], dict[str, Any]] = {}
        for ev in events:
            key = (ev.target_kind, ev.target_id)
            bucket = agg.get(key)
            if bucket is None:
                bucket = {
                    "target_kind": ev.target_kind,
                    "target_id": ev.target_id,
                    "open_count": 0,
                    "dwell_count": 0,
                    "query_count": 0,
                    "total_dwell_ms": 0,
                    "avg_dwell_ms": 0,
                    "last_seen_at": ev.created_at,
                }
                agg[key] = bucket

            if ev.event_type == "open":
                bucket["open_count"] += 1
            elif ev.event_type == "dwell":
                bucket["dwell_count"] += 1
            elif ev.event_type == "query":
                bucket["query_count"] += 1

            if ev.dwell_ms is not None and ev.dwell_ms >= 0:
                bucket["total_dwell_ms"] += ev.dwell_ms

            if ev.created_at and (not bucket["last_seen_at"] or ev.created_at > bucket["last_seen_at"]):
                bucket["last_seen_at"] = ev.created_at

        results = []
        for bucket in agg.values():
            dwell_samples = bucket["dwell_count"] or (1 if bucket["total_dwell_ms"] > 0 else 0)
            if dwell_samples > 0 and bucket["total_dwell_ms"] > 0:
                bucket["avg_dwell_ms"] = round(bucket["total_dwell_ms"] / dwell_samples)
            results.append(bucket)

        results.sort(
            key=lambda x: (x["open_count"] + x["query_count"], x["total_dwell_ms"]),
            reverse=True,
        )
        return results

    @staticmethod
    def _to_data(row: ViewUsageEvent) -> ViewUsageEventData:
        try:
            meta = json.loads(row.metadata_json or "{}")
        except (json.JSONDecodeError, TypeError):
            meta = {}
        return ViewUsageEventData(
            id=str(row.id),
            user_id=str(row.user_id),
            target_kind=row.target_kind,
            target_id=row.target_id,
            event_type=row.event_type,
            dwell_ms=row.dwell_ms,
            session_id=row.session_id,
            metadata=meta,
            created_at=row.created_at.isoformat() if row.created_at else "",
        )
