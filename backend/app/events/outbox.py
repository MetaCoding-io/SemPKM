"""Rebuildable SQLite event outbox over the immutable RDF4J event ledger.

Implements the derived delivery layer described in
``.gsd/design/SEMANTIC-AGENTS-EPIC-REVIEW.md`` §9.2 (GH #112):

- RDF4J remains the single source of truth for events (ordered by monotonic
  ``sempkm:sequence``).
- SQLite holds ``event_subscriptions`` (per-consumer ``(last_sequence, last_event_iri)``
  cursor and filter config) and ``event_deliveries`` (lease, retry, and
  dead-letter state).
- ``OutboxService.rebuild_from_ledger(from_sequence=0)`` can drop and rebuild
  SQLite delivery records from RDF4J without losing or reordering any event.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import uuid
import weakref
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    case,
    delete,
    func,
    select,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.sparql.builder import sparql_escape_string
from app.triplestore.client import TriplestoreClient

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    """Return current UTC time as a naive datetime for SQLite compatibility."""
    return datetime.now(UTC).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# SQLAlchemy ORM models (must match migration 027_event_outbox.py)
# ---------------------------------------------------------------------------


class EventSubscription(Base):
    """Registered consumer subscription with (last_sequence, last_event_iri) cursor."""

    __tablename__ = "event_subscriptions"

    id: Mapped[str] = mapped_column(
        Text, primary_key=True, default=lambda: str(uuid.uuid4())
    )
    name: Mapped[str] = mapped_column(Text, nullable=False, unique=True)
    consumer_type: Mapped[str] = mapped_column(
        Text, nullable=False, default="internal"
    )
    filter_config_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}"
    )
    last_sequence: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    last_event_iri: Mapped[str | None] = mapped_column(Text, nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    lease_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    @property
    def filter_config(self) -> dict[str, Any]:
        try:
            parsed = json.loads(self.filter_config_json or "{}")
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}


class EventDelivery(Base):
    """Per-subscription delivery record derived from an RDF4J ledger event."""

    __tablename__ = "event_deliveries"
    __table_args__ = (
        UniqueConstraint(
            "subscription_id",
            "event_iri",
            name="uq_event_deliveries_sub_event",
        ),
        Index("ix_event_deliveries_sub_seq", "subscription_id", "sequence"),
        Index(
            "ix_event_deliveries_status_retry",
            "subscription_id",
            "status",
            "next_retry_at",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    subscription_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey("event_subscriptions.id", ondelete="CASCADE"),
        nullable=False,
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_iri: Mapped[str] = mapped_column(Text, nullable=False)
    operation_type: Mapped[str] = mapped_column(Text, nullable=False, default="")
    affected_iris_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="[]"
    )
    performed_by: Mapped[str | None] = mapped_column(Text, nullable=True)
    event_timestamp: Mapped[str | None] = mapped_column(Text, nullable=True)
    payload_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    status: Mapped[str] = mapped_column(Text, nullable=False, default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    lease_owner: Mapped[str | None] = mapped_column(Text, nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    next_retry_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    acked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    @property
    def affected_iris(self) -> list[str]:
        try:
            parsed = json.loads(self.affected_iris_json or "[]")
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []

    @property
    def payload(self) -> dict[str, Any]:
        try:
            parsed = json.loads(self.payload_json or "{}")
            return parsed if isinstance(parsed, dict) else {}
        except Exception:
            return {}


# ---------------------------------------------------------------------------
# Ledger scan DTO & filter matching
# ---------------------------------------------------------------------------


@dataclass
class LedgerEvent:
    """One sequenced event read from the immutable RDF4J ledger."""

    sequence: int
    event_iri: str
    timestamp: str
    operation_type: str
    affected_iris: list[str] = field(default_factory=list)
    performed_by: str | None = None
    description: str | None = None

    def to_payload_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "event_iri": self.event_iri,
            "timestamp": self.timestamp,
            "operation_type": self.operation_type,
            "affected_iris": self.affected_iris,
            "performed_by": self.performed_by,
            "description": self.description,
        }


def _matches_filter(event: LedgerEvent, filter_config: dict[str, Any]) -> bool:
    """Evaluate a subscription's filter_config against a LedgerEvent."""
    if not filter_config:
        return True

    op_types = filter_config.get("operation_types")
    if isinstance(op_types, list) and op_types:
        allowed_ops = {str(o).strip() for o in op_types if str(o).strip()}
        event_ops = {
            part.strip()
            for part in (event.operation_type or "").split(",")
            if part.strip()
        }
        if not (allowed_ops & event_ops) and event.operation_type not in allowed_ops:
            return False

    performed_by_filter = filter_config.get("performed_by")
    if performed_by_filter:
        if isinstance(performed_by_filter, list):
            if event.performed_by not in performed_by_filter:
                return False
        elif event.performed_by != str(performed_by_filter):
            return False

    iri_prefixes = filter_config.get("affected_iri_prefixes")
    if isinstance(iri_prefixes, list) and iri_prefixes:
        prefixes = tuple(str(p) for p in iri_prefixes if p)
        if prefixes and not any(
            iri.startswith(prefixes) for iri in event.affected_iris
        ):
            return False

    return True


def _cursor_gt(
    seq_a: int, iri_a: str | None, seq_b: int, iri_b: str | None
) -> bool:
    """Return True if cursor (seq_a, iri_a) is strictly greater than (seq_b, iri_b)."""
    if seq_a != seq_b:
        return seq_a > seq_b
    return (iri_a or "") > (iri_b or "")


# ---------------------------------------------------------------------------
# OutboxService
# ---------------------------------------------------------------------------

_session_locks_guard = threading.Lock()
_session_factory_locks: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, weakref.WeakKeyDictionary[Any, asyncio.Lock]
] = weakref.WeakKeyDictionary()


def _get_session_lock(session_factory: Any) -> asyncio.Lock:
    """Return a per-(event_loop, session_factory) asyncio.Lock.

    Serializes in-process SQLite sessions on the same loop (essential for
    in-memory ``StaticPool`` engines where sessions share one connection),
    complementing atomic SQL conditional updates for cross-connection safety.
    """
    loop = asyncio.get_running_loop()
    with _session_locks_guard:
        per_loop = _session_factory_locks.get(loop)
        if per_loop is None:
            per_loop = weakref.WeakKeyDictionary()
            _session_factory_locks[loop] = per_loop
        lock = per_loop.get(session_factory)
        if lock is None:
            lock = asyncio.Lock()
            per_loop[session_factory] = lock
        return lock


class OutboxService:
    """Manages SQLite event subscriptions and rebuildable delivery records."""

    def __init__(
        self,
        triplestore_client: TriplestoreClient,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        self._triplestore = triplestore_client
        self._session_factory = session_factory

    # -- Subscription management -------------------------------------------

    async def create_subscription(
        self,
        name: str,
        *,
        subscription_id: str | None = None,
        consumer_type: str = "internal",
        filter_config: dict[str, Any] | None = None,
        max_retries: int = 5,
        lease_seconds: int = 60,
        enabled: bool = True,
        start_from_sequence: int = 0,
    ) -> EventSubscription:
        """Create (or return existing by name) an outbox subscription."""
        async with self._session_factory() as session:
            existing = (
                await session.execute(
                    select(EventSubscription).where(EventSubscription.name == name)
                )
            ).scalar_one_or_none()
            if existing is not None:
                return existing

            now = _utcnow()
            sub = EventSubscription(
                id=subscription_id or str(uuid.uuid4()),
                name=name,
                consumer_type=consumer_type,
                filter_config_json=json.dumps(filter_config or {}, sort_keys=True),
                last_sequence=max(0, int(start_from_sequence)),
                last_event_iri=None,
                enabled=enabled,
                max_retries=max(1, int(max_retries)),
                lease_seconds=max(1, int(lease_seconds)),
                created_at=now,
                updated_at=now,
            )
            session.add(sub)
            await session.commit()
            await session.refresh(sub)
            return sub

    async def get_subscription(
        self, subscription_id: str
    ) -> EventSubscription | None:
        async with self._session_factory() as session:
            result = await session.execute(
                select(EventSubscription).where(
                    EventSubscription.id == subscription_id
                )
            )
            return result.scalar_one_or_none()

    async def list_subscriptions(self) -> list[EventSubscription]:
        async with self._session_factory() as session:
            result = await session.execute(
                select(EventSubscription).order_by(EventSubscription.created_at.asc())
            )
            return list(result.scalars().all())

    async def delete_subscription(self, subscription_id: str) -> bool:
        async with self._session_factory() as session:
            sub = (
                await session.execute(
                    select(EventSubscription).where(
                        EventSubscription.id == subscription_id
                    )
                )
            ).scalar_one_or_none()
            if sub is None:
                return False
            await session.delete(sub)
            await session.commit()
            return True

    # -- RDF4J ledger scanning ---------------------------------------------

    async def query_ledger_events(
        self,
        *,
        from_sequence: int = 0,
        after_sequence: int | None = None,
        after_event_iri: str | None = None,
        limit: int = 500,
    ) -> list[LedgerEvent]:
        """Query sequenced events from RDF4J in ascending (sequence, timestamp, event_iri) order."""
        filters: list[str] = []
        if after_sequence is not None:
            if after_event_iri:
                escaped_iri = sparql_escape_string(after_event_iri)
                filters.append(
                    f'FILTER(?seq > {int(after_sequence)} || (?seq = {int(after_sequence)} && STR(?event) > "{escaped_iri}"))'
                )
            else:
                filters.append(f"FILTER(?seq > {int(after_sequence)})")
        elif from_sequence > 0:
            filters.append(f"FILTER(?seq >= {int(from_sequence)})")

        filter_block = "\n  ".join(filters)

        sparql = f"""PREFIX sempkm: <urn:sempkm:>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>

SELECT ?event ?seq ?timestamp ?opType (GROUP_CONCAT(STR(?affectedIRI); separator=",") AS ?affected) ?performedBy ?description ?summary
WHERE {{
  GRAPH ?event {{
    ?event sempkm:sequence ?seq ;
           prov:startedAtTime ?timestamp .
    OPTIONAL {{ ?event sempkm:operationType ?opType }}
    OPTIONAL {{ ?event sempkm:affectedIRI ?affectedIRI }}
    OPTIONAL {{ ?event prov:wasAssociatedWith ?performedBy }}
    OPTIONAL {{ ?event rdfs:label ?description }}
    OPTIONAL {{ ?event sempkm:summary ?summary }}
  }}
  FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
  {filter_block}
}}
GROUP BY ?event ?seq ?timestamp ?opType ?performedBy ?description ?summary
ORDER BY ASC(?seq) ASC(?timestamp) ASC(STR(?event))
LIMIT {int(limit)}
"""
        result = await self._triplestore.query(sparql)
        bindings = (
            result.get("results", {}).get("bindings", [])
            if isinstance(result, dict)
            else []
        )

        events: list[LedgerEvent] = []
        for row in bindings:
            if "seq" not in row or "event" not in row:
                continue
            seq_val = int(row["seq"]["value"])
            event_iri = row["event"]["value"]
            timestamp = row.get("timestamp", {}).get("value", "")
            op_type = (
                row["opType"]["value"]
                if "opType" in row
                else ("bulk" if "summary" in row else "")
            )
            affected_raw = row.get("affected", {}).get("value", "")
            affected_iris = [
                iri for iri in affected_raw.split(",") if iri.strip()
            ]
            # Deduplicate preserving order
            affected_iris = list(dict.fromkeys(affected_iris))
            performed_by = (
                row["performedBy"]["value"] if "performedBy" in row else None
            )
            description = (
                row["description"]["value"]
                if "description" in row
                else (row["summary"]["value"] if "summary" in row else None)
            )
            events.append(
                LedgerEvent(
                    sequence=seq_val,
                    event_iri=event_iri,
                    timestamp=timestamp,
                    operation_type=op_type,
                    affected_iris=affected_iris,
                    performed_by=performed_by,
                    description=description,
                )
            )
        return events

    async def _scan_all_ledger_events(
        self,
        *,
        from_sequence: int = 0,
        batch_size: int = 500,
    ) -> list[LedgerEvent]:
        """Scan all ledger events from ``from_sequence`` upward in deterministic order."""
        collected: list[LedgerEvent] = []
        cursor_seq: int | None = None
        cursor_iri: str | None = None
        first_page = True
        while True:
            page = await self.query_ledger_events(
                from_sequence=from_sequence if first_page else 0,
                after_sequence=cursor_seq,
                after_event_iri=cursor_iri,
                limit=batch_size,
            )
            first_page = False
            if not page:
                break
            collected.extend(page)
            if len(page) < batch_size:
                break
            last = page[-1]
            cursor_seq = last.sequence
            cursor_iri = last.event_iri
        return collected

    # -- Core Outbox API: poll_and_record, rebuild_from_ledger, ack, nack --

    async def poll_and_record(
        self,
        subscription_id: str | None = None,
        batch_size: int = 200,
    ) -> dict[str, Any]:
        """Poll RDF4J for new events after each subscription's cursor and record deliveries."""
        recorded_total = 0
        sub_summaries: list[dict[str, Any]] = []

        async with self._session_factory() as session:
            stmt = select(EventSubscription).where(EventSubscription.enabled.is_(True))
            if subscription_id is not None:
                stmt = select(EventSubscription).where(
                    EventSubscription.id == subscription_id
                )
            subs = list((await session.execute(stmt)).scalars().all())

            for sub in subs:
                events = await self.query_ledger_events(
                    after_sequence=sub.last_sequence,
                    after_event_iri=sub.last_event_iri,
                    limit=batch_size,
                )
                if not events:
                    sub_summaries.append(
                        {
                            "subscription_id": sub.id,
                            "name": sub.name,
                            "scanned": 0,
                            "recorded": 0,
                            "last_sequence": sub.last_sequence,
                            "last_event_iri": sub.last_event_iri,
                        }
                    )
                    continue

                existing_iris = set(
                    (
                        await session.execute(
                            select(EventDelivery.event_iri).where(
                                EventDelivery.subscription_id == sub.id,
                                EventDelivery.event_iri.in_(
                                    [ev.event_iri for ev in events]
                                ),
                            )
                        )
                    ).scalars().all()
                )

                flt = sub.filter_config
                recorded_for_sub = 0
                now = _utcnow()
                for ev in events:
                    if ev.event_iri not in existing_iris and _matches_filter(ev, flt):
                        session.add(
                            EventDelivery(
                                subscription_id=sub.id,
                                sequence=ev.sequence,
                                event_iri=ev.event_iri,
                                operation_type=ev.operation_type,
                                affected_iris_json=json.dumps(ev.affected_iris),
                                performed_by=ev.performed_by,
                                event_timestamp=ev.timestamp,
                                payload_json=json.dumps(ev.to_payload_dict()),
                                status="pending",
                                attempts=0,
                                max_attempts=sub.max_retries,
                                created_at=now,
                                updated_at=now,
                            )
                        )
                        existing_iris.add(ev.event_iri)
                        recorded_for_sub += 1

                    if _cursor_gt(
                        ev.sequence, ev.event_iri, sub.last_sequence, sub.last_event_iri
                    ):
                        sub.last_sequence = ev.sequence
                        sub.last_event_iri = ev.event_iri

                sub.updated_at = now
                recorded_total += recorded_for_sub
                sub_summaries.append(
                    {
                        "subscription_id": sub.id,
                        "name": sub.name,
                        "scanned": len(events),
                        "recorded": recorded_for_sub,
                        "last_sequence": sub.last_sequence,
                        "last_event_iri": sub.last_event_iri,
                    }
                )

            await session.commit()

        return {
            "recorded": recorded_total,
            "subscriptions": sub_summaries,
        }

    async def _query_max_ledger_sequence(self) -> int:
        """Query the highest ``sempkm:sequence`` currently present in RDF4J."""
        sparql = """PREFIX sempkm: <urn:sempkm:>
SELECT (MAX(?seq) AS ?maxSeq)
WHERE {
  GRAPH ?event {
    ?event sempkm:sequence ?seq .
  }
  FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
}"""
        result = await self._triplestore.query(sparql)
        if isinstance(result, dict):
            bindings = result.get("results", {}).get("bindings", [])
            if bindings and isinstance(bindings[0], dict) and "maxSeq" in bindings[0]:
                raw_val = bindings[0]["maxSeq"].get("value")
                if raw_val is not None:
                    return int(raw_val)
        return 0

    async def rebuild_from_ledger(
        self,
        from_sequence: int = 0,
        *,
        subscription_id: str | None = None,
        reset: bool = False,
        batch_size: int = 500,
    ) -> dict[str, Any]:
        """Rebuild SQLite ``event_deliveries`` from the RDF4J ledger without losing or reordering events.

        Args:
            from_sequence: Lower bound on ``sempkm:sequence`` (inclusive; ``0`` rebuilds all).
            subscription_id: Optional single subscription to rebuild; ``None`` rebuilds all.
            reset: If True, drops existing ``event_deliveries`` (``>= from_sequence``) and
                resets the subscription cursor before repopulating from RDF4J.
            batch_size: Page size for scanning RDF4J.
        """
        events = await self._scan_all_ledger_events(
            from_sequence=from_sequence, batch_size=batch_size
        )

        max_ledger_seq = 0
        if events:
            max_ledger_seq = max(ev.sequence for ev in events)
        elif reset and int(from_sequence) > 1:
            max_ledger_seq = await self._query_max_ledger_sequence()

        rebuilt_total = 0
        sub_summaries: list[dict[str, Any]] = []

        async with _get_session_lock(self._session_factory):
            async with self._session_factory() as session:
                stmt = select(EventSubscription)
                if subscription_id is not None:
                    stmt = stmt.where(EventSubscription.id == subscription_id)
                subs = list((await session.execute(stmt)).scalars().all())

                now = _utcnow()
                for sub in subs:
                    if reset:
                        del_stmt = delete(EventDelivery).where(
                            EventDelivery.subscription_id == sub.id
                        )
                        if from_sequence > 0:
                            del_stmt = del_stmt.where(
                                EventDelivery.sequence >= int(from_sequence)
                            )
                        await session.execute(del_stmt)
                        requested_reset_seq = max(0, int(from_sequence) - 1)
                        if events:
                            capped_seq = min(requested_reset_seq, max_ledger_seq)
                            sub.last_sequence = capped_seq
                            sub.last_event_iri = None
                        else:
                            capped_seq = min(
                                sub.last_sequence, requested_reset_seq, max_ledger_seq
                            )
                            if capped_seq < sub.last_sequence or capped_seq == 0:
                                sub.last_sequence = capped_seq
                                sub.last_event_iri = None

                    existing_iris = set(
                        (
                            await session.execute(
                                select(EventDelivery.event_iri).where(
                                    EventDelivery.subscription_id == sub.id
                                )
                            )
                        ).scalars().all()
                    )

                    flt = sub.filter_config
                    rebuilt_for_sub = 0
                    for ev in events:
                        if ev.event_iri not in existing_iris and _matches_filter(ev, flt):
                            session.add(
                                EventDelivery(
                                    subscription_id=sub.id,
                                    sequence=ev.sequence,
                                    event_iri=ev.event_iri,
                                    operation_type=ev.operation_type,
                                    affected_iris_json=json.dumps(ev.affected_iris),
                                    performed_by=ev.performed_by,
                                    event_timestamp=ev.timestamp,
                                    payload_json=json.dumps(ev.to_payload_dict()),
                                    status="pending",
                                    attempts=0,
                                    max_attempts=sub.max_retries,
                                    created_at=now,
                                    updated_at=now,
                                )
                            )
                            existing_iris.add(ev.event_iri)
                            rebuilt_for_sub += 1

                        if _cursor_gt(
                            ev.sequence, ev.event_iri, sub.last_sequence, sub.last_event_iri
                        ):
                            sub.last_sequence = ev.sequence
                            sub.last_event_iri = ev.event_iri

                    sub.updated_at = now
                    rebuilt_total += rebuilt_for_sub
                    sub_summaries.append(
                        {
                            "subscription_id": sub.id,
                            "name": sub.name,
                            "rebuilt": rebuilt_for_sub,
                            "last_sequence": sub.last_sequence,
                            "last_event_iri": sub.last_event_iri,
                        }
                    )

                await session.commit()

        return {
            "scanned_events": len(events),
            "rebuilt_deliveries": rebuilt_total,
            "subscriptions": sub_summaries,
        }

    # -- Delivery lease / ack / nack lifecycle -----------------------------

    async def lease_deliveries(
        self,
        subscription_id: str,
        lease_owner: str,
        limit: int = 10,
    ) -> list[EventDelivery]:
        """Atomically lease pending or lease-expired deliveries in strict sequence order."""
        now = _utcnow()
        effective_limit = max(1, int(limit))
        async with _get_session_lock(self._session_factory):
            async with self._session_factory() as session:
                lease_seconds = (
                    await session.execute(
                        select(EventSubscription.lease_seconds).where(
                            EventSubscription.id == subscription_id
                        )
                    )
                ).scalar_one_or_none()
                if lease_seconds is None:
                    return []
                # End the read transaction before starting the write statements so
                # multi-connection SQLite avoids SHARED -> RESERVED upgrade deadlocks.
                await session.rollback()

                lease_until = now + timedelta(seconds=int(lease_seconds))

                # 1. Dead-letter expired leases that have exhausted max_attempts
                await session.execute(
                    update(EventDelivery)
                    .where(
                        EventDelivery.subscription_id == subscription_id,
                        EventDelivery.status == "leased",
                        EventDelivery.lease_expires_at.is_not(None),
                        EventDelivery.lease_expires_at <= now,
                        (EventDelivery.attempts + 1) >= EventDelivery.max_attempts,
                    )
                    .values(
                        status="dead_letter",
                        attempts=EventDelivery.attempts + 1,
                        lease_owner=None,
                        lease_expires_at=None,
                        next_retry_at=None,
                        last_error=func.coalesce(EventDelivery.last_error, "Lease expired"),
                        updated_at=now,
                    )
                )

                # 2. Atomically claim pending or reclaimable-expired deliveries
                eligible_cond = (
                    (
                        (EventDelivery.status == "pending")
                        & (
                            EventDelivery.next_retry_at.is_(None)
                            | (EventDelivery.next_retry_at <= now)
                        )
                    )
                    | (
                        (EventDelivery.status == "leased")
                        & EventDelivery.lease_expires_at.is_not(None)
                        & (EventDelivery.lease_expires_at <= now)
                        & ((EventDelivery.attempts + 1) < EventDelivery.max_attempts)
                    )
                )
                candidate_ids_subq = (
                    select(EventDelivery.id)
                    .where(EventDelivery.subscription_id == subscription_id, eligible_cond)
                    .order_by(EventDelivery.sequence.asc(), EventDelivery.id.asc())
                    .limit(effective_limit)
                )
                claim_stmt = (
                    update(EventDelivery)
                    .where(
                        EventDelivery.id.in_(candidate_ids_subq),
                        eligible_cond,
                    )
                    .values(
                        status="leased",
                        attempts=case(
                            (EventDelivery.status == "leased", EventDelivery.attempts + 1),
                            else_=EventDelivery.attempts,
                        ),
                        lease_owner=lease_owner,
                        lease_expires_at=lease_until,
                        updated_at=now,
                    )
                    .returning(EventDelivery.id)
                )
                claimed_ids = list((await session.execute(claim_stmt)).scalars().all())
                await session.commit()

                if not claimed_ids:
                    return []

                deliveries = list(
                    (
                        await session.execute(
                            select(EventDelivery)
                            .where(EventDelivery.id.in_(claimed_ids))
                            .order_by(EventDelivery.sequence.asc(), EventDelivery.id.asc())
                        )
                    ).scalars().all()
                )
                return deliveries

    async def ack(
        self,
        delivery_id: int,
        *,
        lease_owner: str | None = None,
    ) -> EventDelivery | None:
        """Mark a leased delivery as acknowledged."""
        now = _utcnow()
        async with _get_session_lock(self._session_factory):
            async with self._session_factory() as session:
                conds = [
                    EventDelivery.id == delivery_id,
                    EventDelivery.status == "leased",
                ]
                if lease_owner is not None:
                    conds.append(EventDelivery.lease_owner == lease_owner)
                stmt = (
                    update(EventDelivery)
                    .where(*conds)
                    .values(
                        status="acked",
                        acked_at=now,
                        lease_owner=None,
                        lease_expires_at=None,
                        next_retry_at=None,
                        last_error=None,
                        updated_at=now,
                    )
                    .returning(EventDelivery.id)
                )
                updated_id = (await session.execute(stmt)).scalar_one_or_none()
                if updated_id is None:
                    await session.rollback()
                    return None
                await session.commit()
                return (
                    await session.execute(
                        select(EventDelivery).where(EventDelivery.id == updated_id)
                    )
                ).scalar_one_or_none()

    async def nack(
        self,
        delivery_id: int,
        *,
        error: str | None = None,
        backoff_seconds: int | None = None,
        lease_owner: str | None = None,
    ) -> EventDelivery | None:
        """Record a failed delivery attempt; dead-letter once attempts >= max_attempts."""
        now = _utcnow()
        delay = (
            max(0, int(backoff_seconds))
            if backoff_seconds is not None
            else 0
        )
        retry_at = now + timedelta(seconds=delay)
        async with _get_session_lock(self._session_factory):
            async with self._session_factory() as session:
                conds = [
                    EventDelivery.id == delivery_id,
                    EventDelivery.status.in_(("pending", "leased")),
                ]
                if lease_owner is not None:
                    conds.append(EventDelivery.lease_owner == lease_owner)

                new_attempts = EventDelivery.attempts + 1
                will_dead_letter = new_attempts >= EventDelivery.max_attempts
                stmt = (
                    update(EventDelivery)
                    .where(*conds)
                    .values(
                        attempts=new_attempts,
                        lease_owner=None,
                        lease_expires_at=None,
                        last_error=error,
                        updated_at=now,
                        status=case(
                            (will_dead_letter, "dead_letter"),
                            else_="pending",
                        ),
                        next_retry_at=case(
                            (will_dead_letter, None),
                            else_=retry_at,
                        ),
                    )
                    .returning(EventDelivery.id)
                )
                updated_id = (await session.execute(stmt)).scalar_one_or_none()
                if updated_id is None:
                    await session.rollback()
                    return None
                await session.commit()
                return (
                    await session.execute(
                        select(EventDelivery).where(EventDelivery.id == updated_id)
                    )
                ).scalar_one_or_none()

    async def list_deliveries(
        self,
        *,
        subscription_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[EventDelivery]:
        async with self._session_factory() as session:
            stmt = select(EventDelivery)
            if subscription_id is not None:
                stmt = stmt.where(EventDelivery.subscription_id == subscription_id)
            if status is not None:
                stmt = stmt.where(EventDelivery.status == status)
            stmt = stmt.order_by(
                EventDelivery.sequence.asc(), EventDelivery.id.asc()
            ).limit(max(1, int(limit)))
            result = await session.execute(stmt)
            return list(result.scalars().all())

    async def get_status(self) -> dict[str, Any]:
        """Return subscription cursors and delivery counts by status."""
        async with self._session_factory() as session:
            subs = list(
                (
                    await session.execute(
                        select(EventSubscription).order_by(
                            EventSubscription.created_at.asc()
                        )
                    )
                ).scalars().all()
            )
            counts_rows = (
                await session.execute(
                    select(
                        EventDelivery.subscription_id,
                        EventDelivery.status,
                        func.count(EventDelivery.id),
                    ).group_by(EventDelivery.subscription_id, EventDelivery.status)
                )
            ).all()

        counts_by_sub: dict[str, dict[str, int]] = {}
        for sub_id, st, cnt in counts_rows:
            counts_by_sub.setdefault(sub_id, {})[st] = int(cnt)

        return {
            "subscriptions": [
                {
                    "id": s.id,
                    "name": s.name,
                    "consumer_type": s.consumer_type,
                    "last_sequence": s.last_sequence,
                    "last_event_iri": s.last_event_iri,
                    "enabled": s.enabled,
                    "counts": counts_by_sub.get(s.id, {}),
                }
                for s in subs
            ]
        }
