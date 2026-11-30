"""Tests for GH #113: optional command idempotency_key deduplication.

Covers:
- Header ``Idempotency-Key`` and JSON body ``idempotency_key`` (single & batch)
- Same key + identical payload -> 200 OK with ``idempotent_replay=True`` and
  original ``event_iri`` / ``results`` without creating duplicate events or
  re-mutating RDF state
- Same key + different payload by same principal -> 409 Conflict
- Principal scoping (user A vs user B sharing the same key are isolated)
- Cross-restart RDF4J fallback (``reset_idempotency_cache()`` forces SPARQL lookup)
- Concurrent identical submissions serialize cleanly via per-key asyncio lock
- Validation errors (empty key, conflicting header & body keys)
- ``sempkm_app_sdk`` ``CommandClient.execute(..., idempotency_key=...)`` &
  ``CommandClient.set_body(..., idempotency_key=...)``
"""

from __future__ import annotations

import asyncio
import gc
import hashlib
import secrets
import uuid
from typing import Any
from unittest.mock import AsyncMock

import pytest
import rdflib
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from rdflib import BNode, Literal, URIRef
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.models import ApiToken, User
from app.auth.service import AuthService
from app.commands.router import reset_idempotency_cache, router as commands_router
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_triplestore_client,
    get_validation_queue,
    get_webhook_service,
)
from app.events.models import EVENT_IDEMPOTENCY_KEY, EVENT_PAYLOAD_HASH
from app.events.store import reset_sequence_counters
from sempkm_app_sdk.clients.commands import CommandClient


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
    """Real rdflib.Dataset-backed triplestore for end-to-end command idempotency tests."""

    def __init__(self) -> None:
        self.dataset = rdflib.Dataset()
        self._txns: dict[str, list[str]] = {}
        self._txn_counter = 0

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
        assert txn_url in self._txns
        self._txns[txn_url].append(sparql)

    async def commit_transaction(self, txn_url: str) -> None:
        stmts = self._txns.pop(txn_url)
        for sparql in stmts:
            for part in sparql.split(" ;\n"):
                if part.strip():
                    self.dataset.update(part)

    async def rollback_transaction(self, txn_url: str) -> None:
        self._txns.pop(txn_url, None)

    def count_event_graphs(self) -> int:
        return sum(
            1
            for ctx in self.dataset.graphs()
            if str(ctx.identifier).startswith("urn:sempkm:event:")
        )


@pytest.fixture(autouse=True)
def _reset_caches():
    reset_idempotency_cache()
    reset_sequence_counters()
    yield
    reset_idempotency_cache()
    reset_sequence_counters()


@pytest.fixture
async def db_engine():
    engine = create_async_engine("sqlite+aiosqlite://", echo=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_session_factory(db_engine):
    return async_sessionmaker(db_engine, expire_on_commit=False)


@pytest.fixture
async def db_session(db_session_factory):
    async with db_session_factory() as session:
        yield session


@pytest.fixture
async def user_a(db_session: AsyncSession) -> User:
    u = User(id=uuid.uuid4(), email="user-a@example.com", role="owner")
    db_session.add(u)
    await db_session.commit()
    await db_session.refresh(u)
    return u


@pytest.fixture
async def user_b(db_session: AsyncSession) -> User:
    u = User(id=uuid.uuid4(), email="user-b@example.com", role="member")
    db_session.add(u)
    await db_session.commit()
    await db_session.refresh(u)
    return u


async def _mint_token(db_session: AsyncSession, user: User, name: str) -> str:
    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    db_session.add(ApiToken(user_id=user.id, name=name, token_hash=token_hash))
    await db_session.commit()
    return plaintext


@pytest.fixture
async def token_a(db_session: AsyncSession, user_a: User) -> str:
    return await _mint_token(db_session, user_a, "token-a")


@pytest.fixture
async def token_b(db_session: AsyncSession, user_b: User) -> str:
    return await _mint_token(db_session, user_b, "token-b")


@pytest.fixture
def ts_client() -> InMemoryTriplestoreClient:
    return InMemoryTriplestoreClient()


@pytest.fixture
def commands_app(db_session_factory, db_session, ts_client):
    app = FastAPI()
    app.state.auth_service = AuthService(db_session_factory)
    app.state.triplestore_client = ts_client
    validation_queue = AsyncMock()
    validation_queue.enqueue = AsyncMock()
    app.state.validation_queue = validation_queue
    webhook_service = AsyncMock()
    webhook_service.dispatch = AsyncMock()
    app.state.webhook_service = webhook_service
    app.include_router(commands_router)

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_triplestore_client] = lambda: ts_client
    app.dependency_overrides[get_validation_queue] = lambda: validation_queue
    app.dependency_overrides[get_webhook_service] = lambda: webhook_service
    return app


class TestCommandIdempotencyAPI:
    async def test_header_idempotency_replay_returns_original_event_without_duplicate(
        self, commands_app, token_a, ts_client
    ):
        payload = {
            "command": "object.create",
            "params": {
                "type": "urn:sempkm:model:basic-pkm:Note",
                "slug": "idem-note-1",
                "properties": {"dcterms:title": "Idem Note 1"},
            },
        }
        headers = {
            "Authorization": f"Bearer {token_a}",
            "Idempotency-Key": "create-note-key-1",
        }

        transport = ASGITransport(app=commands_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.post("/api/commands", json=payload, headers=headers)
            assert r1.status_code == 200, r1.text
            d1 = r1.json()
            assert d1["idempotent_replay"] is False
            assert ts_client.count_event_graphs() == 1

            # Replay exact same command with different key ordering in JSON
            reordered = {
                "params": {
                    "properties": {"dcterms:title": "Idem Note 1"},
                    "slug": "idem-note-1",
                    "type": "urn:sempkm:model:basic-pkm:Note",
                },
                "command": "object.create",
            }
            r2 = await client.post("/api/commands", json=reordered, headers=headers)
            assert r2.status_code == 200, r2.text
            d2 = r2.json()
            assert d2["idempotent_replay"] is True
            assert d2["event_iri"] == d1["event_iri"]
            assert d2["timestamp"] == d1["timestamp"]
            assert d2["results"] == d1["results"]
            assert ts_client.count_event_graphs() == 1

            # Verify sempkm:idempotencyKey and sempkm:payloadHash persisted in event graph
            ev_graph = ts_client.dataset.graph(URIRef(d1["event_iri"]))
            assert (
                URIRef(d1["event_iri"]),
                EVENT_IDEMPOTENCY_KEY,
                Literal("create-note-key-1"),
            ) in ev_graph
            assert list(ev_graph.objects(URIRef(d1["event_iri"]), EVENT_PAYLOAD_HASH))

    async def test_body_idempotency_key_and_cross_restart_rdf4j_fallback(
        self, commands_app, token_a, ts_client
    ):
        body_payload = {
            "command": "object.create",
            "idempotency_key": "body-key-42",
            "params": {
                "type": "urn:sempkm:model:basic-pkm:Note",
                "slug": "idem-body-42",
                "properties": {"dcterms:title": "Body Key 42"},
            },
        }
        transport = ASGITransport(app=commands_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.post(
                "/api/commands",
                json=body_payload,
                headers={"Authorization": f"Bearer {token_a}"},
            )
            assert r1.status_code == 200
            d1 = r1.json()
            assert d1["idempotent_replay"] is False

            # Simulate API server restart: wipe in-memory idempotency cache
            reset_idempotency_cache()

            # Re-submit equivalent command using Idempotency-Key header instead of body field
            header_equiv = {
                "command": "object.create",
                "params": {
                    "type": "urn:sempkm:model:basic-pkm:Note",
                    "slug": "idem-body-42",
                    "properties": {"dcterms:title": "Body Key 42"},
                },
            }
            r2 = await client.post(
                "/api/commands",
                json=header_equiv,
                headers={
                    "Authorization": f"Bearer {token_a}",
                    "Idempotency-Key": "body-key-42",
                },
            )
            assert r2.status_code == 200, r2.text
            d2 = r2.json()
            assert d2["idempotent_replay"] is True
            assert d2["event_iri"] == d1["event_iri"]
            assert d2["results"] == d1["results"]
            assert ts_client.count_event_graphs() == 1

    async def test_same_key_different_payload_returns_409_conflict(
        self, commands_app, token_a, ts_client
    ):
        headers = {
            "Authorization": f"Bearer {token_a}",
            "Idempotency-Key": "conflict-key-1",
        }
        p1 = {
            "command": "object.create",
            "params": {
                "type": "urn:sempkm:model:basic-pkm:Note",
                "slug": "conflict-a",
                "properties": {"dcterms:title": "First"},
            },
        }
        p2 = {
            "command": "object.create",
            "params": {
                "type": "urn:sempkm:model:basic-pkm:Note",
                "slug": "conflict-b",
                "properties": {"dcterms:title": "Second"},
            },
        }

        transport = ASGITransport(app=commands_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.post("/api/commands", json=p1, headers=headers)
            assert r1.status_code == 200
            ev_iri = r1.json()["event_iri"]

            # Warm-cache conflict -> 409
            r2 = await client.post("/api/commands", json=p2, headers=headers)
            assert r2.status_code == 409
            assert r2.json()["idempotency_key"] == "conflict-key-1"
            assert r2.json()["event_iri"] == ev_iri

            # Cold-cache conflict after restart -> still 409 via RDF4J lookup
            reset_idempotency_cache()
            r3 = await client.post("/api/commands", json=p2, headers=headers)
            assert r3.status_code == 409
            assert ts_client.count_event_graphs() == 1

    async def test_principal_isolation_prevents_cross_user_key_probing(
        self, commands_app, token_a, token_b, ts_client
    ):
        shared_key = "shared-key-name"
        payload_a = {
            "command": "object.create",
            "params": {
                "type": "urn:sempkm:model:basic-pkm:Note",
                "slug": "user-a-note",
                "properties": {"dcterms:title": "User A Note"},
            },
        }
        payload_b = {
            "command": "object.create",
            "params": {
                "type": "urn:sempkm:model:basic-pkm:Note",
                "slug": "user-b-note",
                "properties": {"dcterms:title": "User B Note"},
            },
        }

        transport = ASGITransport(app=commands_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            ra = await client.post(
                "/api/commands",
                json=payload_a,
                headers={"Authorization": f"Bearer {token_a}", "Idempotency-Key": shared_key},
            )
            assert ra.status_code == 200
            assert ra.json()["idempotent_replay"] is False

            # User B with the SAME key & DIFFERENT payload does NOT get 409 or User A's event
            rb = await client.post(
                "/api/commands",
                json=payload_b,
                headers={"Authorization": f"Bearer {token_b}", "Idempotency-Key": shared_key},
            )
            assert rb.status_code == 200, rb.text
            assert rb.json()["idempotent_replay"] is False
            assert rb.json()["event_iri"] != ra.json()["event_iri"]
            assert ts_client.count_event_graphs() == 2

            # After cache reset, User B replaying User B's payload still gets User B's event
            reset_idempotency_cache()
            rb_replay = await client.post(
                "/api/commands",
                json=payload_b,
                headers={"Authorization": f"Bearer {token_b}", "Idempotency-Key": shared_key},
            )
            assert rb_replay.status_code == 200
            assert rb_replay.json()["idempotent_replay"] is True
            assert rb_replay.json()["event_iri"] == rb.json()["event_iri"]

    async def test_concurrent_duplicate_submissions_commit_only_once(
        self, commands_app, token_a, ts_client
    ):
        payload = {
            "command": "object.create",
            "params": {
                "type": "urn:sempkm:model:basic-pkm:Note",
                "slug": "concurrent-idem",
                "properties": {"dcterms:title": "Concurrent"},
            },
        }
        headers = {
            "Authorization": f"Bearer {token_a}",
            "Idempotency-Key": "concurrent-key",
        }
        transport = ASGITransport(app=commands_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            responses = await asyncio.gather(
                *(
                    client.post("/api/commands", json=payload, headers=headers)
                    for _ in range(5)
                )
            )

        assert all(r.status_code == 200 for r in responses)
        bodies = [r.json() for r in responses]
        event_iris = {b["event_iri"] for b in bodies}
        assert len(event_iris) == 1
        assert sum(1 for b in bodies if b["idempotent_replay"] is False) == 1
        assert sum(1 for b in bodies if b["idempotent_replay"] is True) == 4
        assert ts_client.count_event_graphs() == 1

    async def test_batch_slot_command_idempotency_and_cold_replay(
        self, commands_app, token_a, ts_client
    ):
        batch = [
            {
                "command": "object.create",
                "slot": "note1",
                "params": {
                    "type": "urn:sempkm:model:basic-pkm:Note",
                    "slug": "batch-idem-1",
                    "properties": {"dcterms:title": "Batch Note"},
                },
            },
            {
                "command": "body.set",
                "params": {"iri": "@slot:note1", "body": "# Batch Body"},
            },
        ]
        headers = {
            "Authorization": f"Bearer {token_a}",
            "Idempotency-Key": "batch-key-1",
        }
        transport = ASGITransport(app=commands_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.post("/api/commands", json=batch, headers=headers)
            assert r1.status_code == 200
            d1 = r1.json()
            assert len(d1["results"]) == 2
            assert d1["idempotent_replay"] is False

            reset_idempotency_cache()
            r2 = await client.post("/api/commands", json=batch, headers=headers)
            assert r2.status_code == 200
            d2 = r2.json()
            assert d2["idempotent_replay"] is True
            assert d2["event_iri"] == d1["event_iri"]
            assert d2["results"] == d1["results"]
            assert ts_client.count_event_graphs() == 1

    async def test_invalid_or_conflicting_idempotency_keys_return_400(
        self, commands_app, token_a
    ):
        payload = {
            "command": "object.create",
            "idempotency_key": "body-k",
            "params": {"type": "urn:sempkm:model:basic-pkm:Note"},
        }
        transport = ASGITransport(app=commands_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r_conflict = await client.post(
                "/api/commands",
                json=payload,
                headers={
                    "Authorization": f"Bearer {token_a}",
                    "Idempotency-Key": "header-k",
                },
            )
            assert r_conflict.status_code == 400

            r_empty = await client.post(
                "/api/commands",
                json={"command": "object.create", "params": {"type": "Note"}},
                headers={"Authorization": f"Bearer {token_a}", "Idempotency-Key": "   "},
            )
            assert r_empty.status_code == 400

    async def test_single_quote_idempotency_key_cold_lookup_and_conflict(
        self, commands_app, token_a, ts_client
    ):
        payload = {
            "command": "object.create",
            "params": {
                "type": "urn:sempkm:model:basic-pkm:Note",
                "slug": "apostrophe-key-note",
                "properties": {"dcterms:title": "Apostrophe Key"},
            },
        }
        headers = {
            "Authorization": f"Bearer {token_a}",
            "Idempotency-Key": "k'1",
        }
        transport = ASGITransport(app=commands_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.post("/api/commands", json=payload, headers=headers)
            assert r1.status_code == 200, r1.text
            d1 = r1.json()
            assert d1["idempotent_replay"] is False
            assert ts_client.count_event_graphs() == 1

            # Force cold RDF4J lookup (exercises safe_literal("k'1") in rdflib & RDF4J)
            reset_idempotency_cache()
            r2 = await client.post("/api/commands", json=payload, headers=headers)
            assert r2.status_code == 200, r2.text
            d2 = r2.json()
            assert d2["idempotent_replay"] is True
            assert d2["event_iri"] == d1["event_iri"]
            assert ts_client.count_event_graphs() == 1

            # Cold conflict with different payload on key "k'1" returns 409
            reset_idempotency_cache()
            r3 = await client.post(
                "/api/commands",
                json={
                    "command": "object.create",
                    "params": {
                        "type": "urn:sempkm:model:basic-pkm:Note",
                        "slug": "apostrophe-key-other",
                        "properties": {"dcterms:title": "Different"},
                    },
                },
                headers=headers,
            )
            assert r3.status_code == 409
            assert ts_client.count_event_graphs() == 1

    async def test_idempotency_lookup_query_error_fails_closed(
        self, commands_app, token_a, ts_client
    ):
        payload = {
            "command": "object.create",
            "params": {
                "type": "urn:sempkm:model:basic-pkm:Note",
                "slug": "fail-closed-note",
                "properties": {"dcterms:title": "Fail Closed"},
            },
        }
        headers = {
            "Authorization": f"Bearer {token_a}",
            "Idempotency-Key": "fail-closed-key",
        }
        transport = ASGITransport(app=commands_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r1 = await client.post("/api/commands", json=payload, headers=headers)
            assert r1.status_code == 200
            assert ts_client.count_event_graphs() == 1

            reset_idempotency_cache()

            async def broken_query(_sparql: str) -> dict[str, Any]:
                raise RuntimeError("RDF4J unavailable")

            ts_client.query = broken_query  # type: ignore[method-assign]
            r2 = await client.post("/api/commands", json=payload, headers=headers)
            assert r2.status_code == 500
            assert ts_client.count_event_graphs() == 1

    async def test_idempotency_loop_locks_weakref_eviction(
        self, commands_app, token_a
    ):
        from app.commands.router import _idempotency_loop_locks

        loop = asyncio.get_running_loop()
        payload = {
            "command": "object.create",
            "params": {
                "type": "urn:sempkm:model:basic-pkm:Note",
                "slug": "weakref-lock-note",
                "properties": {"dcterms:title": "Weakref Lock"},
            },
        }
        transport = ASGITransport(app=commands_app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            r = await client.post(
                "/api/commands",
                json=payload,
                headers={
                    "Authorization": f"Bearer {token_a}",
                    "Idempotency-Key": "weakref-key-1",
                },
            )
            assert r.status_code == 200

        gc.collect()
        loop_map = _idempotency_loop_locks.get(loop)
        assert loop_map is not None
        assert len(loop_map) == 0


class TestSDKCommandClientIdempotency:
    async def test_sdk_command_client_execute_with_idempotency_key(
        self, commands_app, token_a, ts_client
    ):
        transport = ASGITransport(app=commands_app)
        async with AsyncClient(
            transport=transport,
            base_url="http://test",
            headers={"Authorization": f"Bearer {token_a}"},
        ) as http_client:
            cmd_client = CommandClient(
                http_client,
                allowed_commands={"object.create", "body.set"},
                iri_prefix="urn:sempkm:app:agent-test:",
            )

            params = {
                "type": "urn:sempkm:model:basic-pkm:Note",
                "iri": "urn:sempkm:app:agent-test:note-1",
                "properties": {"dcterms:title": "SDK Idem Note"},
            }
            first = await cmd_client.execute(
                "object.create", params, idempotency_key="sdk-key-1"
            )
            second = await cmd_client.execute(
                "object.create", params, idempotency_key="sdk-key-1"
            )
            assert first["idempotent_replay"] is False
            assert second["idempotent_replay"] is True
            assert second["event_iri"] == first["event_iri"]
            assert ts_client.count_event_graphs() == 1

            # Also verify set_body passes idempotency_key cleanly
            b1 = await cmd_client.set_body(
                "urn:sempkm:app:agent-test:note-1",
                "Hello SDK",
                idempotency_key="sdk-body-key-1",
            )
            b2 = await cmd_client.set_body(
                "urn:sempkm:app:agent-test:note-1",
                "Hello SDK",
                idempotency_key="sdk-body-key-1",
            )
            assert b1["idempotent_replay"] is False
            assert b2["idempotent_replay"] is True
            assert b2["event_iri"] == b1["event_iri"]
            assert ts_client.count_event_graphs() == 2
