"""Tests for GH #112: monotonic sempkm:sequence, cursor tie-breaking, Alembic 027,
and rebuildable SQLite event outbox.

Uses an in-memory ``rdflib.Dataset`` triplestore so all SPARQL queries,
updates, transactions, ``GROUP_CONCAT``, ``COALESCE``, and ``MAX(sempkm:sequence)``
execute against real RDF graphs rather than canned mock responses.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest
import rdflib
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from rdflib import BNode, Literal, URIRef
from rdflib.namespace import RDF, XSD
from sqlalchemy import delete, inspect, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.models import User
from app.db.base import Base
from app.events.models import (
    EVENT_AFFECTED,
    EVENT_DESCRIPTION,
    EVENT_OPERATION,
    EVENT_PERFORMED_BY,
    EVENT_SEQUENCE,
    EVENT_TIMESTAMP,
    EVENT_TYPE,
)
from app.events.outbox import EventDelivery, EventSubscription, OutboxService
from app.events.outbox_router import router as outbox_router
from app.events.query import EventQueryService
from app.events.store import EventStore, Operation, reset_sequence_counters


def _term_to_sparql_binding(term: Any) -> dict[str, str]:
    if isinstance(term, URIRef):
        return {"type": "uri", "value": str(term)}
    if isinstance(term, BNode):
        return {"type": "bnode", "value": str(term)}
    if isinstance(term, Literal):
        cell: dict[str, str] = {"type": "literal", "value": str(term)}
        if term.language:
            cell["xml:lang"] = term.language
        elif term.datatype:
            cell["datatype"] = str(term.datatype)
        return cell
    return {"type": "literal", "value": str(term)}


class InMemoryTriplestoreClient:
    """Real rdflib.Dataset-backed triplestore implementing TriplestoreClient methods."""

    def __init__(self) -> None:
        self.dataset = rdflib.Dataset()
        self._txns: dict[str, list[str]] = {}
        self._txn_counter = 0
        self.fail_next_commit = False

    async def query(self, sparql: str) -> dict[str, Any]:
        qres = self.dataset.query(sparql)
        vars_list = [str(v) for v in (qres.vars or [])]
        bindings: list[dict[str, Any]] = []
        for row in qres:
            binding: dict[str, Any] = {}
            for idx, var_name in enumerate(vars_list):
                val = row[idx]
                if val is not None:
                    binding[var_name] = _term_to_sparql_binding(val)
            bindings.append(binding)
        return {"head": {"vars": vars_list}, "results": {"bindings": bindings}}

    async def update(self, sparql: str) -> None:
        self.dataset.update(sparql)

    async def begin_transaction(self) -> str:
        self._txn_counter += 1
        txn_url = f"http://inmem/txn/{self._txn_counter}"
        self._txns[txn_url] = []
        return txn_url

    async def transaction_update(self, txn_url: str, sparql: str) -> None:
        assert txn_url in self._txns, f"Unknown txn {txn_url}"
        self._txns[txn_url].append(sparql)

    async def commit_transaction(self, txn_url: str) -> None:
        stmts = self._txns.pop(txn_url)
        if self.fail_next_commit:
            self.fail_next_commit = False
            raise RuntimeError("Simulated commit failure")
        for sparql in stmts:
            for part in sparql.split(" ;\n"):
                if part.strip():
                    self.dataset.update(part)

    async def rollback_transaction(self, txn_url: str) -> None:
        self._txns.pop(txn_url, None)

    def insert_raw_event(
        self,
        event_iri: str,
        *,
        timestamp: str,
        op_type: str = "object.create",
        affected_iris: list[str] | None = None,
        performed_by: str | None = None,
        description: str = "test event",
        sequence: int | None = None,
    ) -> None:
        """Directly seed an event graph (e.g. with controlled identical timestamp)."""
        g = self.dataset.graph(URIRef(event_iri))
        ev = URIRef(event_iri)
        g.add((ev, RDF.type, EVENT_TYPE))
        g.add((ev, EVENT_TIMESTAMP, Literal(timestamp, datatype=XSD.dateTime)))
        g.add((ev, EVENT_OPERATION, Literal(op_type)))
        for iri in (affected_iris or ["https://example.org/data/Note/1"]):
            g.add((ev, EVENT_AFFECTED, URIRef(iri)))
        g.add((ev, EVENT_DESCRIPTION, Literal(description)))
        if performed_by:
            g.add((ev, EVENT_PERFORMED_BY, URIRef(performed_by)))
        if sequence is not None:
            g.add((ev, EVENT_SEQUENCE, Literal(sequence, datatype=XSD.integer)))


@pytest.fixture(autouse=True)
def _clean_sequences():
    reset_sequence_counters()
    yield
    reset_sequence_counters()


@pytest.fixture
def ts_client() -> InMemoryTriplestoreClient:
    return InMemoryTriplestoreClient()


@pytest.fixture
async def db_engine():
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session_factory(db_engine):
    return async_sessionmaker(db_engine, expire_on_commit=False)


# ---------------------------------------------------------------------------
# 1. Monotonic sempkm:sequence & startup hydration
# ---------------------------------------------------------------------------


class TestMonotonicSequence:
    async def test_commit_and_bulk_write_monotonic_sequence(self, ts_client):
        store = EventStore(ts_client)
        op1 = Operation(
            operation_type="object.create",
            affected_iris=["https://example.org/data/Note/n1"],
            description="Create n1",
            data_triples=[],
            materialize_inserts=[
                (
                    URIRef("https://example.org/data/Note/n1"),
                    RDF.type,
                    URIRef("urn:sempkm:model:basic-pkm:Note"),
                )
            ],
        )
        op2 = Operation(
            operation_type="object.patch",
            affected_iris=["https://example.org/data/Note/n1"],
            description="Patch n1",
            data_triples=[],
        )

        r1 = await store.commit([op1], performed_by=URIRef("urn:sempkm:user:u1"))
        r2 = await store.commit([op2], performed_by=URIRef("urn:sempkm:user:u1"))
        r3 = await store.commit_bulk([op1], performed_by=URIRef("urn:sempkm:user:u1"), summary="bulk")

        assert [r1.sequence, r2.sequence, r3.sequence] == [1, 2, 3]

        # Verify sempkm:sequence xsd:integer triples exist inside each event graph
        for res, expected_seq in [(r1, 1), (r2, 2), (r3, 3)]:
            g = ts_client.dataset.graph(res.event_iri)
            seqs = list(g.objects(res.event_iri, EVENT_SEQUENCE))
            assert len(seqs) == 1
            assert int(seqs[0]) == expected_seq
            assert seqs[0].datatype == XSD.integer

    async def test_concurrent_commits_produce_strictly_unique_monotonic_sequences(
        self, ts_client
    ):
        store = EventStore(ts_client)

        async def do_commit(idx: int):
            op = Operation(
                operation_type="object.create",
                affected_iris=[f"https://example.org/data/Note/c-{idx}"],
                description=f"Concurrent {idx}",
                data_triples=[],
            )
            return await store.commit([op])

        results = await asyncio.gather(*(do_commit(i) for i in range(10)))
        sequences = sorted(r.sequence for r in results)
        assert sequences == list(range(1, 11))

    async def test_failed_commit_does_not_advance_sequence_counter(self, ts_client):
        store = EventStore(ts_client)
        op = Operation(
            operation_type="object.create",
            affected_iris=["https://example.org/data/Note/ok"],
            description="ok",
            data_triples=[],
        )
        r1 = await store.commit([op])
        assert r1.sequence == 1

        ts_client.fail_next_commit = True
        with pytest.raises(RuntimeError, match="Simulated commit failure"):
            await store.commit([op])

        r2 = await store.commit([op])
        assert r2.sequence == 2

    async def test_startup_hydration_resumes_from_max_sequence_in_rdf4j(self, ts_client):
        store1 = EventStore(ts_client)
        op = Operation(
            operation_type="object.create",
            affected_iris=["https://example.org/data/Note/h1"],
            description="h1",
            data_triples=[],
        )
        await store1.commit([op])
        await store1.commit([op])
        assert (await store1.commit([op])).sequence == 3

        # Simulate process restart: wipe process-local counters and re-hydrate from RDF4J
        reset_sequence_counters()
        store2 = EventStore(ts_client)
        hydrated_val = await store2.hydrate_sequence()
        assert hydrated_val == 3

        r4 = await store2.commit([op])
        assert r4.sequence == 4

    async def test_hydration_on_empty_ledger_starts_at_zero(self, ts_client):
        store = EventStore(ts_client)
        assert await store.hydrate_sequence() == 0
        op = Operation(
            operation_type="object.create",
            affected_iris=["https://example.org/data/Note/first"],
            description="first",
            data_triples=[],
        )
        assert (await store.commit([op])).sequence == 1

    async def test_cross_thread_two_event_loop_concurrent_commits_no_deadlock(self):
        class ThreadSafeTriplestoreClient(InMemoryTriplestoreClient):
            def __init__(self) -> None:
                super().__init__()
                self.base_url = "http://inmem"
                self.repository_id = "cross-thread-test"
                self._ds_lock = threading.Lock()
                self.slow_first_commit = True

            async def query(self, sparql: str) -> dict[str, Any]:
                with self._ds_lock:
                    return await super().query(sparql)

            async def begin_transaction(self) -> str:
                with self._ds_lock:
                    return await super().begin_transaction()

            async def transaction_update(self, txn_url: str, sparql: str) -> None:
                with self._ds_lock:
                    await super().transaction_update(txn_url, sparql)

            async def commit_transaction(self, txn_url: str) -> None:
                if self.slow_first_commit:
                    self.slow_first_commit = False
                    await asyncio.sleep(0.15)
                with self._ds_lock:
                    await super().commit_transaction(txn_url)

        client = ThreadSafeTriplestoreClient()
        main_store = EventStore(client)

        def make_op(tag: str) -> Operation:
            return Operation(
                operation_type="object.create",
                affected_iris=[f"https://example.org/data/Note/{tag}"],
                description=tag,
                data_triples=[],
            )

        thread_results: list[Any] = []
        thread_errors: list[BaseException] = []
        thread_started = threading.Event()

        def worker_loop_commit(tag: str) -> None:
            async def _run() -> None:
                thread_started.set()
                worker_store = EventStore(client)
                res = await worker_store.commit([make_op(tag)])
                thread_results.append(res)

            try:
                asyncio.run(_run())
            except BaseException as exc:  # pragma: no cover - surfaced in assertion
                thread_errors.append(exc)

        main_task = asyncio.create_task(main_store.commit([make_op("main-1")]))
        await asyncio.sleep(0.02)
        t1 = threading.Thread(target=worker_loop_commit, args=("dav-1",))
        t2 = threading.Thread(target=worker_loop_commit, args=("dav-2",))
        t1.start()
        thread_started.wait(timeout=2.0)
        t2.start()

        main_res = await asyncio.wait_for(main_task, timeout=5.0)
        await asyncio.to_thread(t1.join, 5.0)
        await asyncio.to_thread(t2.join, 5.0)

        assert not thread_errors, f"Cross-thread commit failed: {thread_errors}"
        assert len(thread_results) == 2

        # Subsequent commit on main loop must not deadlock
        follow_up = await asyncio.wait_for(
            main_store.commit([make_op("main-2")]), timeout=5.0
        )
        all_seqs = sorted([main_res.sequence, follow_up.sequence, *(r.sequence for r in thread_results)])
        assert all_seqs == [1, 2, 3, 4]

    async def test_sequence_coordinator_cancellation_does_not_leak_locks(self):
        from app.events.store import _SequenceCoordinator

        coord = _SequenceCoordinator()
        held = threading.Event()
        release = threading.Event()

        def holder() -> None:
            coord._thread_lock.acquire()
            held.set()
            release.wait(timeout=2.0)
            coord._thread_lock.release()

        t = threading.Thread(target=holder)
        t.start()
        held.wait(timeout=2.0)

        async def waiter() -> None:
            async with coord.acquire():
                pass

        task = asyncio.create_task(waiter())
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        release.set()
        await asyncio.to_thread(t.join, 2.0)

        # Neither _thread_lock nor loop_lock leaked
        async with asyncio.timeout(1.0):
            async with coord.acquire():
                entered = True
        assert entered is True

    async def test_hydrate_sequence_failure_keeps_hydrated_false_and_recovers_on_commit(
        self, ts_client
    ):
        from app.events.store import _get_sequence_coordinator

        ts_client.insert_raw_event(
            "urn:sempkm:event:existing-1",
            timestamp="2026-11-30T10:00:00+00:00",
            sequence=1,
        )
        ts_client.insert_raw_event(
            "urn:sempkm:event:existing-2",
            timestamp="2026-11-30T10:01:00+00:00",
            sequence=2,
        )

        orig_query = ts_client.query
        fail_state = {"fail": True}

        async def flaky_query(sparql: str) -> dict[str, Any]:
            if fail_state["fail"]:
                raise RuntimeError("Simulated RDF4J startup outage")
            return await orig_query(sparql)

        ts_client.query = flaky_query  # type: ignore[method-assign]
        store = EventStore(ts_client)
        assert await store.hydrate_sequence() == 0
        assert _get_sequence_coordinator(ts_client).hydrated is False

        # RDF4J recovers before first commit/commit_bulk -> lazy hydration avoids seq collision
        fail_state["fail"] = False
        op = Operation(
            operation_type="object.create",
            affected_iris=["https://example.org/data/Note/recovered"],
            description="recovered",
            data_triples=[],
        )
        res = await store.commit([op])
        assert res.sequence == 3
        assert _get_sequence_coordinator(ts_client).hydrated is True

        # Reset and verify commit_bulk() also lazily hydrates
        reset_sequence_counters()
        fail_state["fail"] = True
        assert await store.hydrate_sequence() == 0
        assert _get_sequence_coordinator(ts_client).hydrated is False
        fail_state["fail"] = False
        bulk_res = await store.commit_bulk([op], summary="bulk recovered", source="test")
        assert bulk_res.sequence == 4


# ---------------------------------------------------------------------------
# 2. EventQueryService timestamp-tie pagination & backward compatibility
# ---------------------------------------------------------------------------


class TestEventQuerySequencePagination:
    async def test_identical_timestamp_events_paginate_without_skipping(self, ts_client):
        shared_ts = "2026-11-30T12:00:00+00:00"
        for seq in range(1, 6):
            ts_client.insert_raw_event(
                f"urn:sempkm:event:tie-{seq}",
                timestamp=shared_ts,
                op_type="object.patch",
                affected_iris=[f"https://example.org/data/Note/t-{seq}"],
                performed_by="urn:sempkm:user:u1",
                description=f"Tie event {seq}",
                sequence=seq,
            )

        qsvc = EventQueryService(ts_client)

        p1, c1 = await qsvc.list_events(limit=2)
        assert [e.sequence for e in p1] == [5, 4]
        assert c1 is not None and c1.startswith("seq:4:")

        p2, c2 = await qsvc.list_events(cursor_timestamp=c1, limit=2)
        assert [e.sequence for e in p2] == [3, 2]
        assert c2 is not None and c2.startswith("seq:2:")

        p3, c3 = await qsvc.list_events(cursor_timestamp=c2, limit=2)
        assert [e.sequence for e in p3] == [1]
        assert c3 is None

        # Combined set is lossless and strictly ordered DESC
        all_seqs = [e.sequence for e in p1 + p2 + p3]
        assert all_seqs == [5, 4, 3, 2, 1]

    async def test_explicit_cursor_sequence_and_event_iri_tie_breaker(self, ts_client):
        shared_ts = "2026-11-30T12:00:00+00:00"
        # Two events with identical sequence & timestamp (e.g., imported legacy tie)
        ts_client.insert_raw_event(
            "urn:sempkm:event:b-ev", timestamp=shared_ts, sequence=10
        )
        ts_client.insert_raw_event(
            "urn:sempkm:event:a-ev", timestamp=shared_ts, sequence=10
        )
        ts_client.insert_raw_event(
            "urn:sempkm:event:older", timestamp="2026-11-30T11:00:00+00:00", sequence=9
        )

        qsvc = EventQueryService(ts_client)
        page1, _ = await qsvc.list_events(limit=1)
        assert [e.event_iri for e in page1] == ["urn:sempkm:event:b-ev"]

        page2, _ = await qsvc.list_events(
            cursor_sequence=10,
            cursor_event_iri="urn:sempkm:event:b-ev",
            limit=2,
        )
        assert [e.event_iri for e in page2] == [
            "urn:sempkm:event:a-ev",
            "urn:sempkm:event:older",
        ]

    async def test_legacy_cursor_timestamp_caller_still_works(self, ts_client):
        ts_client.insert_raw_event(
            "urn:sempkm:event:old", timestamp="2026-11-29T10:00:00+00:00", sequence=1
        )
        ts_client.insert_raw_event(
            "urn:sempkm:event:new", timestamp="2026-11-30T10:00:00+00:00", sequence=2
        )

        qsvc = EventQueryService(ts_client)
        events, nxt = await qsvc.list_events(cursor_timestamp="2026-11-30T00:00:00+00:00")
        assert [e.event_iri for e in events] == ["urn:sempkm:event:old"]
        assert nxt is None

    async def test_get_event_detail_excludes_sequence_from_data_triples(self, ts_client):
        store = EventStore(ts_client)
        subj = URIRef("https://example.org/data/Note/detail-1")
        pred = URIRef("http://purl.org/dc/terms/title")
        op = Operation(
            operation_type="object.create",
            affected_iris=[str(subj)],
            description="Create detail note",
            data_triples=[(subj, pred, Literal("Hello"))],
            materialize_inserts=[(subj, pred, Literal("Hello"))],
        )
        res = await store.commit([op], performed_by=URIRef("urn:sempkm:user:u1"))

        qsvc = EventQueryService(ts_client)
        detail = await qsvc.get_event_detail(str(res.event_iri))
        assert detail is not None
        assert detail.summary.sequence == 1
        assert detail.data_triples == [(str(subj), str(pred), "Hello")]

    async def test_equal_sort_seq_differing_timestamps_paginate_without_skipping(
        self, ts_client
    ):
        ts_client.insert_raw_event(
            "urn:sempkm:event:a-newer",
            timestamp="2026-11-30T12:00:00+00:00",
            sequence=10,
        )
        ts_client.insert_raw_event(
            "urn:sempkm:event:z-older",
            timestamp="2026-11-30T11:00:00+00:00",
            sequence=10,
        )

        qsvc = EventQueryService(ts_client)
        page1, c1 = await qsvc.list_events(limit=1)
        assert [e.event_iri for e in page1] == ["urn:sempkm:event:a-newer"]
        assert c1 is not None

        page2, c2 = await qsvc.list_events(cursor_timestamp=c1, limit=1)
        assert [e.event_iri for e in page2] == ["urn:sempkm:event:z-older"]
        assert c2 is None

    async def test_list_events_fallback_many_affected_iris_does_not_truncate(
        self, ts_client
    ):
        many_iris = [f"https://example.org/data/Note/m-{i}" for i in range(12)]
        ts_client.insert_raw_event(
            "urn:sempkm:event:many-affected-2",
            timestamp="2026-11-30T12:00:00+00:00",
            affected_iris=many_iris,
            sequence=2,
        )
        ts_client.insert_raw_event(
            "urn:sempkm:event:older-1",
            timestamp="2026-11-30T11:00:00+00:00",
            affected_iris=["https://example.org/data/Note/o-1"],
            sequence=1,
        )

        orig_query = ts_client.query

        async def no_group_concat_query(sparql: str) -> dict[str, Any]:
            if "GROUP_CONCAT" in sparql:
                raise RuntimeError("GROUP_CONCAT not supported")
            return await orig_query(sparql)

        ts_client.query = no_group_concat_query  # type: ignore[method-assign]
        qsvc = EventQueryService(ts_client)

        p1, c1 = await qsvc.list_events(limit=1)
        assert [e.event_iri for e in p1] == ["urn:sempkm:event:many-affected-2"]
        assert len(p1[0].affected_iris) == 12
        assert c1 is not None

        p2, c2 = await qsvc.list_events(cursor_timestamp=c1, limit=1)
        assert [e.event_iri for e in p2] == ["urn:sempkm:event:older-1"]
        assert c2 is None


# ---------------------------------------------------------------------------
# 3. Alembic migration 027_event_outbox.py
# ---------------------------------------------------------------------------


class TestAlembicMigration027:
    def test_upgrade_and_downgrade_027(self, tmp_path: Path):
        db_file = tmp_path / "outbox_mig.db"
        backend_dir = Path(__file__).resolve().parents[1]
        cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "migrations"))
        sync_url = f"sqlite+aiosqlite:///{db_file}"

        from app.config import settings

        orig_url = settings.database_url
        settings.database_url = sync_url
        try:
            alembic_command.upgrade(cfg, "head")

            import sqlite3

            conn = sqlite3.connect(db_file)
            try:
                tables = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                assert "event_subscriptions" in tables
                assert "event_deliveries" in tables

                sub_cols = {
                    row[1]
                    for row in conn.execute("PRAGMA table_info(event_subscriptions)")
                }
                assert {
                    "id",
                    "name",
                    "consumer_type",
                    "filter_config_json",
                    "last_sequence",
                    "last_event_iri",
                    "enabled",
                    "max_retries",
                    "lease_seconds",
                }.issubset(sub_cols)

                deliv_cols = {
                    row[1]
                    for row in conn.execute("PRAGMA table_info(event_deliveries)")
                }
                assert {
                    "id",
                    "subscription_id",
                    "sequence",
                    "event_iri",
                    "status",
                    "attempts",
                    "max_attempts",
                    "lease_owner",
                    "lease_expires_at",
                    "next_retry_at",
                    "last_error",
                    "acked_at",
                }.issubset(deliv_cols)
            finally:
                conn.close()

            alembic_command.downgrade(cfg, "026")
            conn2 = sqlite3.connect(db_file)
            try:
                tables2 = {
                    row[0]
                    for row in conn2.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                assert "event_subscriptions" not in tables2
                assert "event_deliveries" not in tables2
            finally:
                conn2.close()
        finally:
            settings.database_url = orig_url


# ---------------------------------------------------------------------------
# 4. OutboxService: poll, filter, lease, ack, nack/dead-letter, drop & rebuild
# ---------------------------------------------------------------------------


class TestOutboxService:
    async def test_poll_filter_ack_nack_dead_letter_and_drop_rebuild(
        self, ts_client, session_factory
    ):
        store = EventStore(ts_client)
        for i in range(1, 6):
            op_type = "object.create" if i % 2 == 1 else "object.patch"
            op = Operation(
                operation_type=op_type,
                affected_iris=[f"https://example.org/data/Note/ob-{i}"],
                description=f"Op {i}",
                data_triples=[],
            )
            await store.commit([op], performed_by=URIRef("urn:sempkm:user:u1"))

        outbox = OutboxService(ts_client, session_factory)

        sub_all = await outbox.create_subscription(
            "agent-all", consumer_type="agent", max_retries=2
        )
        sub_creates = await outbox.create_subscription(
            "agent-creates",
            consumer_type="agent",
            filter_config={"operation_types": ["object.create"]},
        )

        poll_res = await outbox.poll_and_record()
        assert poll_res["recorded"] == 8  # 5 for all + 3 for creates (seq 1, 3, 5)

        deliveries_all = await outbox.list_deliveries(subscription_id=sub_all.id)
        assert [d.sequence for d in deliveries_all] == [1, 2, 3, 4, 5]
        expected_iris = [d.event_iri for d in deliveries_all]

        deliveries_creates = await outbox.list_deliveries(subscription_id=sub_creates.id)
        assert [d.sequence for d in deliveries_creates] == [1, 3, 5]

        # Polling again is a no-op (cursor already at seq 5)
        poll_again = await outbox.poll_and_record()
        assert poll_again["recorded"] == 0

        # Lease -> Ack delivery 1; Lease -> Nack twice -> dead_letter on delivery 2
        leased = await outbox.lease_deliveries(sub_all.id, lease_owner="worker-1", limit=2)
        assert [d.sequence for d in leased] == [1, 2]

        acked = await outbox.ack(leased[0].id)
        assert acked is not None and acked.status == "acked"

        n1 = await outbox.nack(leased[1].id, error="transient timeout")
        assert n1 is not None and n1.status == "pending" and n1.attempts == 1
        n2 = await outbox.nack(leased[1].id, error="fatal")
        assert n2 is not None and n2.status == "dead_letter" and n2.attempts == 2

        # Drop ALL SQLite deliveries and reset cursors, then rebuild from RDF4J ledger
        async with session_factory() as session:
            await session.execute(delete(EventDelivery))
            await session.commit()

        assert await outbox.list_deliveries(subscription_id=sub_all.id) == []

        rebuild_res = await outbox.rebuild_from_ledger(from_sequence=0, reset=True)
        assert rebuild_res["scanned_events"] == 5
        assert rebuild_res["rebuilt_deliveries"] == 8

        rebuilt_all = await outbox.list_deliveries(subscription_id=sub_all.id)
        assert [d.sequence for d in rebuilt_all] == [1, 2, 3, 4, 5]
        assert [d.event_iri for d in rebuilt_all] == expected_iris

        rebuilt_creates = await outbox.list_deliveries(subscription_id=sub_creates.id)
        assert [d.sequence for d in rebuilt_creates] == [1, 3, 5]

        # Partial rebuild from_sequence=4 preserves seq 1..3 when reset=False
        async with session_factory() as session:
            await session.execute(
                delete(EventDelivery).where(EventDelivery.sequence >= 4)
            )
            await session.commit()

        partial = await outbox.rebuild_from_ledger(
            from_sequence=4, subscription_id=sub_all.id, reset=False
        )
        assert partial["rebuilt_deliveries"] == 2
        after_partial = await outbox.list_deliveries(subscription_id=sub_all.id)
        assert [d.sequence for d in after_partial] == [1, 2, 3, 4, 5]

    async def test_rebuild_from_ledger_high_from_sequence_does_not_skip_future_events(
        self, ts_client, session_factory
    ):
        store = EventStore(ts_client)
        for i in range(1, 6):
            op = Operation(
                operation_type="object.create",
                affected_iris=[f"https://example.org/data/Note/r-{i}"],
                description=f"Op {i}",
                data_triples=[],
            )
            await store.commit([op])

        outbox = OutboxService(ts_client, session_factory)
        sub = await outbox.create_subscription("sub-high-reset", consumer_type="agent")
        await outbox.poll_and_record(subscription_id=sub.id)
        sub_after_poll = await outbox.get_subscription(sub.id)
        assert sub_after_poll is not None and sub_after_poll.last_sequence == 5

        await outbox.rebuild_from_ledger(
            from_sequence=10, subscription_id=sub.id, reset=True
        )
        sub_after_reset = await outbox.get_subscription(sub.id)
        assert sub_after_reset is not None and sub_after_reset.last_sequence == 5

        # Commit seq 6 and ensure poll_and_record picks it up cleanly
        await store.commit(
            [
                Operation(
                    operation_type="object.create",
                    affected_iris=["https://example.org/data/Note/r-6"],
                    description="Op 6",
                    data_triples=[],
                )
            ]
        )
        poll_res = await outbox.poll_and_record(subscription_id=sub.id)
        assert poll_res["recorded"] == 1
        deliveries = await outbox.list_deliveries(subscription_id=sub.id)
        assert [d.sequence for d in deliveries] == [1, 2, 3, 4, 5, 6]

    async def test_concurrent_lease_deliveries_has_zero_overlap(
        self, ts_client, session_factory, tmp_path: Path
    ):
        store = EventStore(ts_client)
        for i in range(1, 7):
            await store.commit(
                [
                    Operation(
                        operation_type="object.create",
                        affected_iris=[f"https://example.org/data/Note/cl-{i}"],
                        description=f"CL {i}",
                        data_triples=[],
                    )
                ]
            )

        # 1. In-memory StaticPool concurrency
        outbox = OutboxService(ts_client, session_factory)
        sub = await outbox.create_subscription("concurrent-lease", consumer_type="agent")
        await outbox.poll_and_record(subscription_id=sub.id)

        res_a, res_b = await asyncio.gather(
            outbox.lease_deliveries(sub.id, "worker-A", limit=3),
            outbox.lease_deliveries(sub.id, "worker-B", limit=3),
        )
        seqs_a = [d.sequence for d in res_a]
        seqs_b = [d.sequence for d in res_b]
        assert len(seqs_a) == 3 and len(seqs_b) == 3
        assert set(seqs_a).isdisjoint(set(seqs_b))
        assert sorted(seqs_a + seqs_b) == [1, 2, 3, 4, 5, 6]

        # 2. Multi-connection file-backed SQLite concurrency with separate OutboxService instances
        db_file = tmp_path / "concurrent_outbox.db"
        file_engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}", echo=False)
        async with file_engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        try:
            sf_1 = async_sessionmaker(file_engine, expire_on_commit=False)
            sf_2 = async_sessionmaker(file_engine, expire_on_commit=False)
            ob_1 = OutboxService(ts_client, sf_1)
            ob_2 = OutboxService(ts_client, sf_2)
            sub_f = await ob_1.create_subscription("file-concurrent", consumer_type="agent")
            await ob_1.poll_and_record(subscription_id=sub_f.id)

            f_a, f_b = await asyncio.gather(
                ob_1.lease_deliveries(sub_f.id, "file-wA", limit=3),
                ob_2.lease_deliveries(sub_f.id, "file-wB", limit=3),
            )
            f_seqs_a = [d.sequence for d in f_a]
            f_seqs_b = [d.sequence for d in f_b]
            assert set(f_seqs_a).isdisjoint(set(f_seqs_b))
            assert sorted(f_seqs_a + f_seqs_b) == [1, 2, 3, 4, 5, 6]
        finally:
            await file_engine.dispose()

    async def test_expired_lease_reclaim_increments_attempts_and_dead_letters(
        self, ts_client, session_factory
    ):
        from sqlalchemy import update

        store = EventStore(ts_client)
        await store.commit(
            [
                Operation(
                    operation_type="object.create",
                    affected_iris=["https://example.org/data/Note/exp-1"],
                    description="exp",
                    data_triples=[],
                )
            ]
        )

        outbox = OutboxService(ts_client, session_factory)
        sub = await outbox.create_subscription(
            "exp-sub", consumer_type="agent", max_retries=2, lease_seconds=60
        )
        await outbox.poll_and_record(subscription_id=sub.id)

        first = await outbox.lease_deliveries(sub.id, "w1", limit=1)
        assert len(first) == 1 and first[0].attempts == 0

        # Force lease expiry -> w2 reclaims with attempts=1
        expired_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=5)
        async with session_factory() as session:
            await session.execute(
                update(EventDelivery)
                .where(EventDelivery.id == first[0].id)
                .values(lease_expires_at=expired_at)
            )
            await session.commit()

        second = await outbox.lease_deliveries(sub.id, "w2", limit=1)
        assert len(second) == 1
        assert second[0].id == first[0].id
        assert second[0].attempts == 1
        assert second[0].lease_owner == "w2"

        # Stale worker w1 cannot ack w2's reclaimed lease
        assert await outbox.ack(first[0].id, lease_owner="w1") is None

        # Force lease expiry a second time -> exceeds max_retries=2 -> dead_letter
        async with session_factory() as session:
            await session.execute(
                update(EventDelivery)
                .where(EventDelivery.id == first[0].id)
                .values(lease_expires_at=expired_at)
            )
            await session.commit()

        third = await outbox.lease_deliveries(sub.id, "w3", limit=1)
        assert third == []
        dead = await outbox.list_deliveries(subscription_id=sub.id, status="dead_letter")
        assert len(dead) == 1 and dead[0].attempts == 2

    async def test_ack_and_nack_state_transition_guards(
        self, ts_client, session_factory
    ):
        store = EventStore(ts_client)
        await store.commit(
            [
                Operation(
                    operation_type="object.create",
                    affected_iris=["https://example.org/data/Note/guard-1"],
                    description="guard",
                    data_triples=[],
                )
            ]
        )

        outbox = OutboxService(ts_client, session_factory)
        sub = await outbox.create_subscription("guard-sub", consumer_type="agent")
        await outbox.poll_and_record(subscription_id=sub.id)
        pending = await outbox.list_deliveries(subscription_id=sub.id)
        assert len(pending) == 1

        # Cannot ack a pending delivery
        assert await outbox.ack(pending[0].id) is None

        leased = await outbox.lease_deliveries(sub.id, "w1", limit=1)
        assert len(leased) == 1
        assert await outbox.nack(leased[0].id, lease_owner="wrong-owner") is None

        acked = await outbox.ack(leased[0].id, lease_owner="w1")
        assert acked is not None and acked.status == "acked"

        # Cannot nack or re-ack an already acked delivery
        assert await outbox.nack(acked.id, error="late fail") is None
        assert await outbox.ack(acked.id) is None
        final = await outbox.list_deliveries(subscription_id=sub.id)
        assert final[0].status == "acked"


# ---------------------------------------------------------------------------
# 5. Outbox HTTP API router
# ---------------------------------------------------------------------------


class TestOutboxRouterAPI:
    async def test_outbox_endpoints_lifecycle_and_role_guard(
        self, ts_client, session_factory, monkeypatch
    ):
        from app.auth.dependencies import get_current_user_or_api

        store = EventStore(ts_client)
        await store.commit(
            [
                Operation(
                    operation_type="object.create",
                    affected_iris=["https://example.org/data/Note/api-1"],
                    description="API 1",
                    data_triples=[],
                )
            ]
        )
        await store.commit(
            [
                Operation(
                    operation_type="object.patch",
                    affected_iris=["https://example.org/data/Note/api-1"],
                    description="API 2",
                    data_triples=[],
                )
            ]
        )

        owner = User(id=uuid.uuid4(), email="owner@example.com", role="owner")
        member = User(id=uuid.uuid4(), email="member@example.com", role="member")
        active_user = {"user": owner}

        app = FastAPI()
        app.state.triplestore_client = ts_client
        app.state.async_session_factory = session_factory
        app.state.outbox_service = OutboxService(ts_client, session_factory)
        app.include_router(outbox_router)
        app.dependency_overrides[get_current_user_or_api] = lambda: active_user["user"]

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            # Member rejected on owner-only outbox admin API
            active_user["user"] = member
            denied = await client.get("/api/events/outbox/status")
            assert denied.status_code == 403

            active_user["user"] = owner
            sub_resp = await client.post(
                "/api/events/outbox/subscriptions",
                json={"name": "e2e-sub", "consumer_type": "agent"},
            )
            assert sub_resp.status_code == 201
            sub_id = sub_resp.json()["id"]

            poll_resp = await client.post("/api/events/outbox/poll", json={})
            assert poll_resp.status_code == 200
            assert poll_resp.json()["recorded"] == 2

            lease_resp = await client.post(
                f"/api/events/outbox/subscriptions/{sub_id}/lease",
                json={"lease_owner": "runner-1", "limit": 1},
            )
            assert lease_resp.status_code == 200
            deliveries = lease_resp.json()["deliveries"]
            assert len(deliveries) == 1
            assert deliveries[0]["sequence"] == 1

            ack_resp = await client.post(
                f"/api/events/outbox/deliveries/{deliveries[0]['id']}/ack"
            )
            assert ack_resp.status_code == 200
            assert ack_resp.json()["status"] == "acked"

            rebuild_resp = await client.post(
                "/api/events/outbox/rebuild",
                json={"from_sequence": 0, "reset": True},
            )
            assert rebuild_resp.status_code == 200
            assert rebuild_resp.json()["rebuilt_deliveries"] == 2

            list_resp = await client.get(
                f"/api/events/outbox/deliveries?subscription_id={sub_id}"
            )
            assert list_resp.status_code == 200
            assert [d["sequence"] for d in list_resp.json()["deliveries"]] == [1, 2]
