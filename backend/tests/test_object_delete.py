"""Tests for GH #18: object.delete command handler, EventStore undo/reversal,
POST /api/commands & POST /api/commands/bulk integration, and sempkm_app_sdk CommandClient.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import quote

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError
from rdflib import BNode, Literal, URIRef, Variable
from rdflib.namespace import RDF, XSD
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import ApiToken, User
from app.auth.service import AuthService
from app.browser.events import events_router
from app.commands.dispatcher import HANDLER_REGISTRY, dispatch
from app.commands.exceptions import InvalidCommandError, ObjectNotFoundError
from app.commands.handlers.object_delete import handle_object_delete
from app.commands.router import _COMMAND_EVENT_MAP, _SLOT_RESOLVABLE_FIELDS
from app.commands.router import router as commands_router
from app.commands.schemas import ObjectDeleteCommand, ObjectDeleteParams
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_event_store,
    get_label_service,
    get_triplestore_client,
    get_validation_queue,
    get_webhook_service,
)
from app.events.query import EventDetail, EventQueryService, EventSummary
from app.events.store import EventStore
from app.rdf.namespaces import CURRENT_GRAPH, SEMPKM
from sempkm_app_sdk.clients.commands import CommandClient

BASE_NS = "https://example.org/data/"


@dataclass
class _FakeEventResult:
    event_iri: str = "urn:sempkm:event:delete-test-event-1"
    timestamp: str = "2026-11-30T00:00:00+00:00"
    affected_iris: list[str] | None = None


def _binding_for_term(term) -> dict:
    if isinstance(term, URIRef):
        return {"type": "uri", "value": str(term)}
    if isinstance(term, BNode):
        return {"type": "bnode", "value": str(term)}
    cell: dict = {"type": "literal", "value": str(term)}
    if isinstance(term, Literal):
        if term.datatype:
            cell["datatype"] = str(term.datatype)
        elif term.language:
            cell["xml:lang"] = term.language
    return cell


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
async def owner_user(db_session: AsyncSession) -> User:
    user = User(id=uuid.uuid4(), email="delete-owner@example.com", role="owner")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def owner_api_token(db_session: AsyncSession, owner_user: User) -> str:
    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    api_token = ApiToken(user_id=owner_user.id, name="delete-token", token_hash=token_hash)
    db_session.add(api_token)
    await db_session.commit()
    return plaintext


@pytest.fixture
def live_commands_app(db_session_factory, db_session):
    app = FastAPI()
    app.state.auth_service = AuthService(db_session_factory)
    app.state.triplestore_client = AsyncMock()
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
    app.dependency_overrides[get_triplestore_client] = lambda: app.state.triplestore_client
    app.dependency_overrides[get_validation_queue] = lambda: app.state.validation_queue
    app.dependency_overrides[get_webhook_service] = lambda: app.state.webhook_service
    return app


# ═══════════════════════════════════════════════════════════════════════════
# 1. Unit tests for handle_object_delete
# ═══════════════════════════════════════════════════════════════════════════


class TestHandleObjectDelete:
    """Unit tests for object.delete handler logic and validation."""

    async def test_deletes_outbound_inbound_and_cascades_edges(self):
        obj_iri = "https://example.org/data/Note/note-1"
        other_iri = "https://example.org/data/Note/note-2"
        edge_iri = "https://example.org/data/Edge/edge-1"

        async def mock_query(sparql: str) -> dict:
            if f"<{obj_iri}> ?p ?o" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "p": {"type": "uri", "value": str(RDF.type)},
                                "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                            },
                            {
                                "p": {"type": "uri", "value": "http://purl.org/dc/terms/title"},
                                "o": {"type": "literal", "value": "Delete Me", "xml:lang": "en"},
                            },
                            {
                                "p": {"type": "uri", "value": "http://purl.org/dc/terms/created"},
                                "o": {
                                    "type": "literal",
                                    "value": "2026-11-30T10:00:00+00:00",
                                    "datatype": str(XSD.dateTime),
                                },
                            },
                        ]
                    }
                }
            if f"?s ?p <{obj_iri}>" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "s": {"type": "uri", "value": other_iri},
                                "p": {"type": "uri", "value": "http://purl.org/dc/terms/references"},
                            },
                            {
                                "s": {"type": "uri", "value": edge_iri},
                                "p": {"type": "uri", "value": str(SEMPKM.source)},
                            },
                        ]
                    }
                }
            if f"<{edge_iri}> a <{SEMPKM.Edge}>" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "p": {"type": "uri", "value": str(RDF.type)},
                                "o": {"type": "uri", "value": str(SEMPKM.Edge)},
                            },
                            {
                                "p": {"type": "uri", "value": str(SEMPKM.source)},
                                "o": {"type": "uri", "value": obj_iri},
                            },
                            {
                                "p": {"type": "uri", "value": str(SEMPKM.target)},
                                "o": {"type": "uri", "value": other_iri},
                            },
                            {
                                "p": {"type": "uri", "value": str(SEMPKM.predicate)},
                                "o": {"type": "uri", "value": "http://purl.org/dc/terms/references"},
                            },
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = AsyncMock()
        client.query = AsyncMock(side_effect=mock_query)

        op = await handle_object_delete(
            ObjectDeleteParams(iri=obj_iri), BASE_NS, client=client
        )

        assert op.operation_type == "object.delete"
        assert op.affected_iris[0] == obj_iri
        assert other_iri in op.affected_iris
        assert edge_iri in op.affected_iris
        assert op.materialize_inserts == []
        assert op.materialize_deletes == []

        # Outbound + inbound + edge triples deduplicated cleanly
        assert (URIRef(obj_iri), RDF.type, URIRef("urn:sempkm:model:basic-pkm:Note")) in op.data_triples
        assert (URIRef(obj_iri), URIRef("http://purl.org/dc/terms/title"), Literal("Delete Me", lang="en")) in op.data_triples
        assert (
            URIRef(obj_iri),
            URIRef("http://purl.org/dc/terms/created"),
            Literal("2026-11-30T10:00:00+00:00", datatype=XSD.dateTime),
        ) in op.data_triples
        assert (URIRef(other_iri), URIRef("http://purl.org/dc/terms/references"), URIRef(obj_iri)) in op.data_triples
        assert (URIRef(edge_iri), SEMPKM.target, URIRef(other_iri)) in op.data_triples

        # Ground triples batch into materialize_delete_data
        assert len(op.materialize_delete_data) == len(op.data_triples)
        assert set(op.materialize_delete_data) == set(op.data_triples)

    async def test_bnode_triples_use_materialize_deletes_wildcards(self):
        obj_iri = "https://example.org/data/Note/with-bnode"
        bnode = BNode("b0")

        async def mock_query(sparql: str) -> dict:
            if f"<{obj_iri}> ?p ?o" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "p": {"type": "uri", "value": "urn:sempkm:meta"},
                                "o": {"type": "bnode", "value": "b0"},
                            },
                            {
                                "p": {"type": "uri", "value": str(RDF.type)},
                                "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                            },
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = AsyncMock()
        client.query = AsyncMock(side_effect=mock_query)

        op = await handle_object_delete(
            ObjectDeleteParams(iri=obj_iri), BASE_NS, client=client
        )

        assert (URIRef(obj_iri), URIRef("urn:sempkm:meta"), bnode) in op.data_triples
        assert len(op.materialize_delete_data) == 1
        assert len(op.materialize_deletes) == 1
        s, p, o = op.materialize_deletes[0]
        assert s == URIRef(obj_iri)
        assert p == URIRef("urn:sempkm:meta")
        assert isinstance(o, Variable)

    async def test_respects_target_graph(self):
        obj_iri = "https://example.org/data/Note/shared-1"
        shared_graph = "urn:sempkm:shared:team-1"
        seen_sparql: list[str] = []

        async def mock_query(sparql: str) -> dict:
            seen_sparql.append(sparql)
            if "?p ?o" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "p": {"type": "uri", "value": str(RDF.type)},
                                "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                            }
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = AsyncMock()
        client.query = AsyncMock(side_effect=mock_query)

        await handle_object_delete(
            ObjectDeleteParams(iri=obj_iri),
            BASE_NS,
            client=client,
            target_graph=shared_graph,
        )

        assert all(f"GRAPH <{shared_graph}>" in q for q in seen_sparql)
        assert all(f"GRAPH <{CURRENT_GRAPH}>" not in q for q in seen_sparql)

    async def test_not_found_raises_object_not_found_error(self):
        client = AsyncMock()
        client.query = AsyncMock(return_value={"results": {"bindings": []}})

        with pytest.raises(ObjectNotFoundError) as exc_info:
            await handle_object_delete(
                ObjectDeleteParams(iri="https://example.org/data/Note/missing"),
                BASE_NS,
                client=client,
            )
        assert exc_info.value.status_code == 404

    @pytest.mark.parametrize(
        "bad_iri",
        [
            "not-an-iri",
            "https://example.org/bad> . DROP",
            "javascript:alert(1)",
            "https://example.org/with space",
        ],
    )
    async def test_invalid_iri_raises_invalid_command_error(self, bad_iri):
        client = AsyncMock()
        with pytest.raises(InvalidCommandError):
            await handle_object_delete(
                ObjectDeleteParams(iri=bad_iri), BASE_NS, client=client
            )

    def test_empty_iri_rejected_by_schema(self):
        with pytest.raises(ValidationError):
            ObjectDeleteParams(iri="")

    async def test_missing_client_raises_invalid_command_error(self):
        with pytest.raises(InvalidCommandError, match="Triplestore client"):
            await handle_object_delete(
                ObjectDeleteParams(iri="https://example.org/data/Note/n1"),
                BASE_NS,
                client=None,
            )


# ═══════════════════════════════════════════════════════════════════════════
# 2. Dispatcher, Router (/api/commands & /api/commands/bulk), and @slot:
# ═══════════════════════════════════════════════════════════════════════════


class TestObjectDeleteCommandAPI:
    """Integration tests for POST /api/commands and POST /api/commands/bulk."""

    def test_command_registered_in_dispatcher_and_router_maps(self):
        assert "object.delete" in _COMMAND_EVENT_MAP
        assert _COMMAND_EVENT_MAP["object.delete"] == "object.changed"
        assert _SLOT_RESOLVABLE_FIELDS["object.delete"] == ("iri",)

        cmd = ObjectDeleteCommand(
            command="object.delete",
            params=ObjectDeleteParams(iri="https://example.org/data/Note/1"),
        )
        assert cmd.command == "object.delete"

    async def test_dispatch_registers_and_forwards_client_and_target_graph(self):
        obj_iri = "https://example.org/data/Note/dispatched"
        client = AsyncMock()
        client.query = AsyncMock(
            side_effect=[
                {
                    "results": {
                        "bindings": [
                            {
                                "p": {"type": "uri", "value": str(RDF.type)},
                                "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                            }
                        ]
                    }
                },
                {"results": {"bindings": []}},
            ]
        )
        cmd = ObjectDeleteCommand(
            command="object.delete",
            params=ObjectDeleteParams(iri=obj_iri),
        )
        op = await dispatch(
            cmd, BASE_NS, client=client, target_graph="urn:sempkm:shared:g1"
        )
        assert "object.delete" in HANDLER_REGISTRY
        assert op.operation_type == "object.delete"
        assert op.affected_iris == [obj_iri]

    async def test_single_object_delete_via_api_commands(
        self, live_commands_app, owner_api_token
    ):
        obj_iri = "https://example.org/data/Note/api-del-1"

        async def mock_query(sparql: str) -> dict:
            if f"<{obj_iri}> ?p ?o" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "p": {"type": "uri", "value": str(RDF.type)},
                                "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                            },
                            {
                                "p": {"type": "uri", "value": "http://purl.org/dc/terms/title"},
                                "o": {"type": "literal", "value": "API Delete Note"},
                            },
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        live_commands_app.state.triplestore_client.query = AsyncMock(side_effect=mock_query)

        committed_ops = []

        async def fake_commit(operations, **kwargs):
            committed_ops.extend(operations)
            return _FakeEventResult(affected_iris=[obj_iri])

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(side_effect=fake_commit)
            MockEventStore.return_value = mock_store

            async with AsyncClient(
                transport=ASGITransport(app=live_commands_app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {owner_api_token}"},
            ) as client:
                resp = await client.post(
                    "/api/commands",
                    json={"command": "object.delete", "params": {"iri": obj_iri}},
                )

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["event_iri"] == "urn:sempkm:event:delete-test-event-1"
        assert body["results"] == [
            {
                "iri": obj_iri,
                "event_iri": "urn:sempkm:event:delete-test-event-1",
                "command": "object.delete",
            }
        ]
        assert len(committed_ops) == 1
        assert committed_ops[0].operation_type == "object.delete"
        live_commands_app.state.validation_queue.enqueue.assert_awaited_once()
        live_commands_app.state.webhook_service.dispatch.assert_any_await(
            "object.changed",
            {
                "event_iri": "urn:sempkm:event:delete-test-event-1",
                "command": "object.delete",
                "timestamp": "2026-11-30T00:00:00+00:00",
            },
        )

    async def test_missing_object_returns_404_without_committing(
        self, live_commands_app, owner_api_token
    ):
        live_commands_app.state.triplestore_client.query = AsyncMock(
            return_value={"results": {"bindings": []}}
        )
        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock()
            MockEventStore.return_value = mock_store

            async with AsyncClient(
                transport=ASGITransport(app=live_commands_app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {owner_api_token}"},
            ) as client:
                resp = await client.post(
                    "/api/commands",
                    json={
                        "command": "object.delete",
                        "params": {"iri": "https://example.org/data/Note/does-not-exist"},
                    },
                )

        assert resp.status_code == 404
        assert "Object not found" in resp.json()["error"]
        mock_store.commit.assert_not_called()

    async def test_batch_and_bulk_object_delete(
        self, live_commands_app, owner_api_token
    ):
        iri_a = "https://example.org/data/Note/batch-a"
        iri_b = "https://example.org/data/Note/batch-b"

        async def mock_query(sparql: str) -> dict:
            for iri in (iri_a, iri_b):
                if f"<{iri}> ?p ?o" in sparql:
                    return {
                        "results": {
                            "bindings": [
                                {
                                    "p": {"type": "uri", "value": str(RDF.type)},
                                    "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                                }
                            ]
                        }
                    }
            return {"results": {"bindings": []}}

        live_commands_app.state.triplestore_client.query = AsyncMock(side_effect=mock_query)
        committed_bulk = []

        async def fake_commit_bulk(operations, **kwargs):
            committed_bulk.extend(operations)
            return _FakeEventResult(affected_iris=[iri_a, iri_b])

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit_bulk = AsyncMock(side_effect=fake_commit_bulk)
            MockEventStore.return_value = mock_store

            async with AsyncClient(
                transport=ASGITransport(app=live_commands_app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {owner_api_token}"},
            ) as client:
                resp = await client.post(
                    "/api/commands/bulk",
                    json={
                        "summary": "Bulk delete notes",
                        "source": "cleanup-job",
                        "commands": [
                            {"command": "object.delete", "params": {"iri": iri_a}},
                            {"command": "object.delete", "params": {"iri": iri_b}},
                        ],
                    },
                )

        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["operation_count"] == 2
        assert data["affected_count"] == 2
        assert [op.operation_type for op in committed_bulk] == [
            "object.delete",
            "object.delete",
        ]

    async def test_slot_resolution_for_object_delete(
        self, live_commands_app, owner_api_token
    ):
        existing_iri = "urn:sempkm:app:test-app:slot-target"

        async def mock_query(sparql: str) -> dict:
            if "ASK" in sparql:
                return {"boolean": True}
            if f"<{existing_iri}> ?p ?o" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "p": {"type": "uri", "value": str(RDF.type)},
                                "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                            }
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        live_commands_app.state.triplestore_client.query = AsyncMock(side_effect=mock_query)
        committed_ops = []

        async def fake_commit(operations, **kwargs):
            committed_ops.extend(operations)
            return _FakeEventResult()

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(side_effect=fake_commit)
            MockEventStore.return_value = mock_store

            async with AsyncClient(
                transport=ASGITransport(app=live_commands_app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {owner_api_token}"},
            ) as client:
                # Unresolved slot returns 400
                bad_resp = await client.post(
                    "/api/commands",
                    json=[{"command": "object.delete", "params": {"iri": "@slot:missing"}}],
                )
                assert bad_resp.status_code == 400
                assert "Unresolved slot reference: @slot:missing" in bad_resp.json()["error"]

                # Bound slot on object.upsert resolves cleanly into object.delete
                ok_resp = await client.post(
                    "/api/commands",
                    json=[
                        {
                            "command": "object.upsert",
                            "slot": "target",
                            "params": {"iri": existing_iri, "type": "Note", "properties": {}},
                        },
                        {
                            "command": "object.delete",
                            "params": {"iri": "@slot:target"},
                        },
                    ],
                )
                assert ok_resp.status_code == 200
                assert ok_resp.json()["results"][1]["iri"] == existing_iri
                assert committed_ops[1].affected_iris == [existing_iri]


# ═══════════════════════════════════════════════════════════════════════════
# 3. EventStore commit + EventQueryService undo/reversal
# ═══════════════════════════════════════════════════════════════════════════


class TestObjectDeleteEventReversal:
    """Verify EventStore recording and EventQueryService undo compensation."""

    async def test_event_store_commit_writes_data_triples_and_deletes_data(self):
        obj_iri = "https://example.org/data/Note/store-del-1"
        client = AsyncMock()
        client.query = AsyncMock(
            side_effect=[
                {
                    "results": {
                        "bindings": [
                            {
                                "p": {"type": "uri", "value": str(RDF.type)},
                                "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                            },
                            {
                                "p": {"type": "uri", "value": "http://purl.org/dc/terms/title"},
                                "o": {"type": "literal", "value": "Stored Note"},
                            },
                        ]
                    }
                },
                {"results": {"bindings": []}},
            ]
        )
        executed_updates: list[str] = []
        client.begin_transaction = AsyncMock(return_value="http://rdf4j/txn/del-1")
        client.transaction_update = AsyncMock(
            side_effect=lambda _txn, sparql: executed_updates.append(sparql)
        )
        client.commit_transaction = AsyncMock()
        client.rollback_transaction = AsyncMock()

        op = await handle_object_delete(
            ObjectDeleteParams(iri=obj_iri), BASE_NS, client=client
        )
        store = EventStore(client)
        result = await store.commit(
            [op], performed_by=URIRef("urn:sempkm:user:u1"), performed_by_role="owner"
        )

        assert str(result.event_iri).startswith("urn:sempkm:event:")
        assert client.commit_transaction.await_count == 1
        # Update 0: INSERT DATA event graph with metadata + deleted triples
        # Update 1: batched DELETE DATA in urn:sempkm:current
        assert len(executed_updates) == 2
        assert '"object.delete"' in executed_updates[0]
        assert f"<{obj_iri}>" in executed_updates[0]
        assert '"Stored Note"' in executed_updates[0]
        assert "DELETE DATA" in executed_updates[1]
        assert f"<{CURRENT_GRAPH}>" in executed_updates[1]
        assert f"<{obj_iri}>" in executed_updates[1]

    async def test_undo_endpoint_reverses_object_delete_preserving_datatypes(self):
        obj_iri = "https://example.org/data/Note/undo-del-1"
        deleted_triples = [
            (URIRef(obj_iri), RDF.type, URIRef("urn:sempkm:model:basic-pkm:Note")),
            (URIRef(obj_iri), URIRef("http://purl.org/dc/terms/title"), Literal("Restore Me")),
            (
                URIRef(obj_iri),
                URIRef("http://purl.org/dc/terms/created"),
                Literal("2026-11-30T10:00:00+00:00", datatype=XSD.dateTime),
            ),
            (
                URIRef(obj_iri),
                URIRef("urn:sempkm:model:basic-pkm:isArchived"),
                Literal(False),
            ),
        ]

        async def handle_op_query(sparql: str) -> dict:
            if f"<{obj_iri}> ?p ?o" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {"p": {"type": "uri", "value": str(p)}, "o": _binding_for_term(o)}
                            for (_s, p, o) in deleted_triples
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        op_client = AsyncMock()
        op_client.query = AsyncMock(side_effect=handle_op_query)
        delete_op = await handle_object_delete(
            ObjectDeleteParams(iri=obj_iri), BASE_NS, client=op_client
        )

        event_iri = "urn:sempkm:event:object-delete-undo-1"
        executed_updates: list[str] = []

        async def undo_query(sparql: str) -> dict:
            if "prov:startedAtTime ?timestamp" in sparql and f"GRAPH <{event_iri}>" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "timestamp": {"type": "literal", "value": "2026-11-30T10:05:00+00:00"},
                                "opType": {"type": "literal", "value": "object.delete"},
                                "affectedIRI": {"type": "uri", "value": obj_iri},
                            }
                        ]
                    }
                }
            if "SELECT ?s ?p ?o" in sparql and f"GRAPH <{event_iri}>" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "s": {"type": "uri", "value": str(s)},
                                "p": {"type": "uri", "value": str(p)},
                                "o": _binding_for_term(o),
                            }
                            for (s, p, o) in delete_op.data_triples
                        ]
                    }
                }
            raise AssertionError(f"Unexpected SPARQL query during object.delete undo: {sparql}")

        undo_client = AsyncMock()
        undo_client.query = AsyncMock(side_effect=undo_query)
        undo_client.begin_transaction = AsyncMock(return_value="http://rdf4j/txn/undo-1")
        undo_client.transaction_update = AsyncMock(
            side_effect=lambda _txn, sparql: executed_updates.append(sparql)
        )
        undo_client.commit_transaction = AsyncMock()
        undo_client.rollback_transaction = AsyncMock()

        label_service = AsyncMock()
        label_service.invalidate = MagicMock()
        user = User(id=uuid.uuid4(), email="undo-owner@example.com", role="owner")

        app = FastAPI()
        app.include_router(events_router, prefix="/browser")
        app.dependency_overrides[get_current_user] = lambda: user
        app.dependency_overrides[get_triplestore_client] = lambda: undo_client
        app.dependency_overrides[get_event_store] = lambda: EventStore(undo_client)
        app.dependency_overrides[get_label_service] = lambda: label_service

        encoded_iri = quote(event_iri, safe="")
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(f"/browser/events/{encoded_iri}/undo")

        assert resp.status_code == 200, resp.text
        payload = resp.json()
        assert payload["status"] == "ok"
        assert payload["undone_event_iri"] == event_iri
        assert payload["undo_event_iri"].startswith("urn:sempkm:event:")

        assert undo_client.commit_transaction.await_count == 1
        assert len(executed_updates) == 2
        assert '"object.delete.undo"' in executed_updates[0]
        assert f"Undo object.delete: {event_iri}" in executed_updates[0]

        # Current state INSERT DATA restores all triples with exact datatypes
        restore_sparql = executed_updates[1]
        assert f"GRAPH <{CURRENT_GRAPH}>" in restore_sparql
        assert f"<{obj_iri}>" in restore_sparql
        assert str(XSD.dateTime) in restore_sparql
        assert str(XSD.boolean) in restore_sparql
        assert '"Restore Me"' in restore_sparql

    async def test_get_event_detail_and_no_undo_on_undo_event(self):
        obj_iri = "https://example.org/data/Note/detail-del-1"
        client = AsyncMock()
        client.query = AsyncMock(
            side_effect=[
                {
                    "results": {
                        "bindings": [
                            {
                                "timestamp": {"type": "literal", "value": "2026-11-30T10:00:00+00:00"},
                                "opType": {"type": "literal", "value": "object.delete"},
                                "affectedIRI": {"type": "uri", "value": obj_iri},
                            }
                        ]
                    }
                },
                {
                    "results": {
                        "bindings": [
                            {
                                "s": {"type": "uri", "value": obj_iri},
                                "p": {"type": "uri", "value": "http://purl.org/dc/terms/title"},
                                "o": {"type": "literal", "value": "Gone"},
                            }
                        ]
                    }
                },
            ]
        )

        svc = EventQueryService(client)
        detail = await svc.get_event_detail("urn:sempkm:event:del-detail-1")
        assert detail is not None
        assert detail.new_values == {}
        assert detail.before_values == {"http://purl.org/dc/terms/title": "Gone"}
        # Only 2 queries (meta + data), no backward _query_before_value call
        assert client.query.await_count == 2

        comp = await svc.build_compensation("urn:sempkm:event:del-detail-1", detail)
        assert comp is not None
        assert comp.operation_type == "object.delete.undo"

        # object.delete.undo itself is not reversible
        undo_detail = EventDetail(
            summary=EventSummary(
                event_iri="urn:sempkm:event:del-undo-1",
                timestamp="2026-11-30T10:05:00+00:00",
                operation_type="object.delete.undo",
                affected_iris=[obj_iri],
            ),
            data_triples=[(obj_iri, "http://purl.org/dc/terms/title", "Gone")],
            before_values={},
            new_values={},
            body_diff=None,
        )
        assert await svc.build_compensation("urn:sempkm:event:del-undo-1", undo_detail) is None


# ═══════════════════════════════════════════════════════════════════════════
# 4. sempkm_app_sdk CommandClient integration & prefix enforcement
# ═══════════════════════════════════════════════════════════════════════════


class TestSDKCommandClientObjectDelete:
    """Verify sempkm_app_sdk CommandClient supports object.delete cleanly."""

    async def test_sdk_execute_and_bulk_object_delete_against_live_route(
        self, live_commands_app, owner_api_token
    ):
        iri_1 = "urn:sempkm:app:test-app:item-1"
        iri_2 = "urn:sempkm:app:test-app:item-2"

        async def mock_query(sparql: str) -> dict:
            for iri in (iri_1, iri_2):
                if f"<{iri}> ?p ?o" in sparql:
                    return {
                        "results": {
                            "bindings": [
                                {
                                    "p": {"type": "uri", "value": str(RDF.type)},
                                    "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                                }
                            ]
                        }
                    }
            return {"results": {"bindings": []}}

        live_commands_app.state.triplestore_client.query = AsyncMock(side_effect=mock_query)
        committed_single = []
        committed_bulk = []

        async def fake_commit(operations, **kwargs):
            committed_single.extend(operations)
            return _FakeEventResult(affected_iris=[iri_1])

        async def fake_commit_bulk(operations, **kwargs):
            committed_bulk.extend(operations)
            return _FakeEventResult(affected_iris=[iri_1, iri_2])

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(side_effect=fake_commit)
            mock_store.commit_bulk = AsyncMock(side_effect=fake_commit_bulk)
            MockEventStore.return_value = mock_store

            async with AsyncClient(
                transport=ASGITransport(app=live_commands_app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {owner_api_token}"},
            ) as http_client:
                cmd_client = CommandClient(
                    http_client,
                    allowed_commands={"object.delete"},
                    iri_prefix="urn:sempkm:app:test-app:",
                )
                single_res = await cmd_client.execute("object.delete", {"iri": iri_1})
                assert single_res["results"][0]["command"] == "object.delete"
                assert single_res["results"][0]["iri"] == iri_1

                async with cmd_client.bulk(summary="cleanup", source="test-app") as batch:
                    batch.add("object.delete", {"iri": iri_1})
                    batch.add("object.delete", {"iri": iri_2})

        assert [op.operation_type for op in committed_single] == ["object.delete"]
        assert [op.operation_type for op in committed_bulk] == [
            "object.delete",
            "object.delete",
        ]

    def test_sdk_iri_prefix_and_whitelist_enforced_for_object_delete(self):
        mock_http = AsyncMock(spec=httpx.AsyncClient)

        disallowed = CommandClient(
            mock_http,
            allowed_commands={"object.create"},
            iri_prefix="urn:sempkm:app:test-app:",
        )
        with pytest.raises(PermissionError, match="not permitted"):
            disallowed._check_permissions(
                "object.delete", {"iri": "urn:sempkm:app:test-app:item-1"}
            )

        scoped = CommandClient(
            mock_http,
            allowed_commands={"object.delete"},
            iri_prefix="urn:sempkm:app:test-app:",
        )
        # Foreign app and data namespaces blocked
        with pytest.raises(PermissionError, match="does not start with required prefix"):
            scoped._check_permissions(
                "object.delete", {"iri": "urn:sempkm:app:other-app:item-1"}
            )
        with pytest.raises(PermissionError, match="does not start with required prefix"):
            scoped._check_permissions(
                "object.delete", {"iri": "urn:sempkm:data:Note/1"}
            )

        # Own app namespace allowed
        scoped._check_permissions(
            "object.delete", {"iri": "urn:sempkm:app:test-app:item-1"}
        )

    async def test_sdk_bulk_add_supports_optional_slot(self):
        mock_http = AsyncMock(spec=httpx.AsyncClient)
        mock_resp = MagicMock(spec=httpx.Response)
        mock_resp.json.return_value = {"event_iri": "urn:e:1", "timestamp": "t"}
        mock_resp.raise_for_status = MagicMock()
        mock_http.post.return_value = mock_resp

        cmd_client = CommandClient(
            mock_http,
            allowed_commands={"object.upsert", "object.delete"},
            iri_prefix="urn:sempkm:app:test-app:",
        )
        async with cmd_client.bulk(summary="s", source="test-app") as batch:
            batch.add(
                "object.upsert",
                {"iri": "urn:sempkm:app:test-app:x", "type": "Note"},
                slot="x",
            )
            batch.add("object.delete", {"iri": "@slot:x"})

        mock_http.post.assert_called_once_with(
            "/api/commands/bulk",
            json={
                "commands": [
                    {
                        "command": "object.upsert",
                        "params": {"iri": "urn:sempkm:app:test-app:x", "type": "Note"},
                        "slot": "x",
                    },
                    {
                        "command": "object.delete",
                        "params": {"iri": "@slot:x"},
                    },
                ],
                "summary": "s",
                "source": "test-app",
            },
        )


# ═══════════════════════════════════════════════════════════════════════════
# 5. GH #103: Same-batch @slot: create->delete pruning & event_log.html undo
# ═══════════════════════════════════════════════════════════════════════════


class TestSameBatchSlotOrderingAndEventLogUndo:
    """GH #103: same-batch @slot:<name> create/upsert->delete & event_log.html undo."""

    @pytest.mark.parametrize("endpoint", ["/api/commands", "/api/commands/bulk"])
    async def test_same_batch_create_edge_and_delete_via_slot_prunes_pending_inserts(
        self, live_commands_app, owner_api_token, endpoint
    ):
        """object.create(@slot:temp) + edge.create + object.delete(@slot:temp) in one batch
        resolves @slot:temp without 404 and prunes deleted inserts while keeping other objects."""
        live_commands_app.state.triplestore_client.query = AsyncMock(
            return_value={"results": {"bindings": []}}
        )
        committed_ops = []

        async def fake_commit(operations, **kwargs):
            committed_ops.extend(operations)
            return _FakeEventResult(affected_iris=[])

        cmds = [
            {
                "command": "object.create",
                "slot": "keep",
                "params": {"type": "Note", "slug": "keep-note", "properties": {"dcterms:title": "Keep"}},
            },
            {
                "command": "object.create",
                "slot": "temp",
                "params": {"type": "Note", "slug": "temp-note", "properties": {"dcterms:title": "Temp"}},
            },
            {
                "command": "edge.create",
                "params": {
                    "source": "@slot:keep",
                    "target": "@slot:temp",
                    "predicate": "dcterms:references",
                },
            },
            {
                "command": "object.delete",
                "params": {"iri": "@slot:temp"},
            },
        ]
        payload = cmds if endpoint == "/api/commands" else {
            "commands": cmds,
            "summary": "create and delete in batch",
            "source": "test",
        }

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(side_effect=fake_commit)
            mock_store.commit_bulk = AsyncMock(side_effect=fake_commit)
            MockEventStore.return_value = mock_store

            async with AsyncClient(
                transport=ASGITransport(app=live_commands_app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {owner_api_token}"},
            ) as client:
                resp = await client.post(endpoint, json=payload)

        assert resp.status_code == 200, resp.text
        assert len(committed_ops) == 4
        keep_iri = committed_ops[0].affected_iris[0]
        temp_iri = committed_ops[1].affected_iris[0]
        edge_iri = committed_ops[2].affected_iris[0]

        # Kept object inserts remain intact
        assert any(t[0] == URIRef(keep_iri) for t in committed_ops[0].materialize_inserts)
        # Deleted object and cascaded edge inserts were pruned so Step 3 doesn't resurrect them
        assert committed_ops[1].materialize_inserts == []
        assert committed_ops[2].materialize_inserts == []
        # object.delete captured both temp_iri and cascaded edge_iri
        delete_op = committed_ops[3]
        assert temp_iri in delete_op.affected_iris
        assert edge_iri in delete_op.affected_iris

    async def test_double_delete_in_same_batch_returns_404_on_second_delete(
        self, live_commands_app, owner_api_token
    ):
        obj_iri = "https://example.org/data/Note/double-del"

        async def mock_query(sparql: str) -> dict:
            if f"<{obj_iri}> ?p ?o" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "p": {"type": "uri", "value": str(RDF.type)},
                                "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                            }
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        live_commands_app.state.triplestore_client.query = AsyncMock(side_effect=mock_query)

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock()
            MockEventStore.return_value = mock_store

            async with AsyncClient(
                transport=ASGITransport(app=live_commands_app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {owner_api_token}"},
            ) as client:
                resp = await client.post(
                    "/api/commands",
                    json=[
                        {"command": "object.delete", "params": {"iri": obj_iri}},
                        {"command": "object.delete", "params": {"iri": obj_iri}},
                    ],
                )

        assert resp.status_code == 404
        mock_store.commit.assert_not_called()

    def test_event_log_template_enables_undo_for_object_delete_and_disables_for_undo(self):
        from pathlib import Path
        from jinja2 import Environment, FileSystemLoader

        templates_dir = Path(__file__).resolve().parents[1] / "app" / "templates"
        env = Environment(loader=FileSystemLoader(str(templates_dir)), autoescape=True)
        env.filters["dict_without"] = lambda d, k: {kk: vv for kk, vv in d.items() if kk != k}
        tmpl = env.get_template("browser/event_log.html")

        events = [
            EventSummary(
                event_iri="urn:sempkm:event:del-1",
                timestamp="2026-11-30T10:00:00+00:00",
                operation_type="object.delete",
                affected_iris=["https://example.org/data/Note/1"],
            ),
            EventSummary(
                event_iri="urn:sempkm:event:del-undo-1",
                timestamp="2026-11-30T10:05:00+00:00",
                operation_type="object.delete.undo",
                affected_iris=["https://example.org/data/Note/1"],
            ),
        ]
        html = tmpl.render(
            events=events,
            labels={},
            user_names={},
            next_cursor=None,
            active_filters=[],
            current_params={},
        )
        assert 'data-action="undo-event" data-event-iri="urn:sempkm:event:del-1"' in html
        assert 'data-action="undo-event" data-event-iri="urn:sempkm:event:del-undo-1"' not in html
