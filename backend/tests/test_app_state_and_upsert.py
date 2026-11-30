"""Tests for GH #14 (app state endpoint + StateClient/SettingsClient),
GH #17 (object.create optional iri + object.upsert + SDK _IRI_PARAMS),
and GH #15 (rss-reader deduplication / idempotency).
"""

from __future__ import annotations

import hashlib
import importlib.util
import secrets
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from rdflib import Literal, URIRef, Variable
from rdflib.namespace import RDF, XSD
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.apps.router import app_proxy_router
from app.apps.tokens import generate_app_token, get_app_secret
from app.auth.models import ApiToken, User
from app.auth.service import AuthService
from app.commands.dispatcher import HANDLER_REGISTRY, dispatch
from app.commands.exceptions import InvalidCommandError
from app.commands.handlers.object_create import (
    DCTERMS_CREATED,
    DCTERMS_MODIFIED,
    handle_object_create,
)
from app.commands.handlers.object_upsert import handle_object_upsert
from app.commands.router import router as commands_router
from app.commands.schemas import ObjectCreateParams, ObjectUpsertParams
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_triplestore_client,
    get_validation_queue,
    get_webhook_service,
)
from sempkm_app_sdk.clients.commands import CommandClient
from sempkm_app_sdk.clients.settings import SettingsClient
from sempkm_app_sdk.clients.state import StateClient


BASE_NS = "https://example.org/data/"


@dataclass
class _FakeEventResult:
    event_iri: str = "urn:sempkm:event:w5-test-event-1"
    timestamp: str = "2026-11-30T00:00:00+00:00"
    affected_iris: list[str] | None = None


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
    user = User(id=uuid.uuid4(), email="w5-owner@example.com", role="owner")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def owner_api_token(db_session: AsyncSession, owner_user: User) -> str:
    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    api_token = ApiToken(user_id=owner_user.id, name="w5-token", token_hash=token_hash)
    db_session.add(api_token)
    await db_session.commit()
    return plaintext


@pytest.fixture
def live_commands_app(db_session_factory, db_session):
    app = FastAPI()
    app.state.auth_service = AuthService(db_session_factory)
    ts_client = AsyncMock()
    ts_client.query = AsyncMock(return_value={"boolean": False})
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
    app.dependency_overrides[get_triplestore_client] = lambda: app.state.triplestore_client
    app.dependency_overrides[get_validation_queue] = lambda: app.state.validation_queue
    app.dependency_overrides[get_webhook_service] = lambda: app.state.webhook_service
    return app


@pytest.fixture
def app_state_fastapi():
    app = FastAPI()
    app.include_router(app_proxy_router)
    ts = AsyncMock()
    ts.query = AsyncMock(return_value={"results": {"bindings": []}})
    ts.update = AsyncMock()
    app.state.triplestore_client = ts
    return app


# ═══════════════════════════════════════════════════════════════════════════
# GH #14: App State Endpoint + StateClient + SettingsClient
# ═══════════════════════════════════════════════════════════════════════════


class TestAppStateEndpointAndClients:
    """Tests for /api/apps/{app_id}/state and SDK StateClient/SettingsClient."""

    async def test_state_client_set_and_get_route_to_dedicated_endpoint(
        self, app_state_fastapi
    ):
        stored: dict[str, str] = {}

        async def fake_update(sparql: str) -> None:
            # Verify query targets the app's state graph and not /api/sparql
            assert "urn:sempkm:app:rss-reader:state" in sparql
            assert "urn:sempkm:state:cursor" in sparql
            stored["cursor"] = 'val "1"\nline2'

        async def fake_query(sparql: str) -> dict:
            assert "urn:sempkm:app:rss-reader:state" in sparql
            assert "urn:sempkm:state:cursor" in sparql
            if "cursor" in stored:
                return {"results": {"bindings": [{"value": {"value": stored["cursor"]}}]}}
            return {"results": {"bindings": []}}

        app_state_fastapi.state.triplestore_client.update = AsyncMock(side_effect=fake_update)
        app_state_fastapi.state.triplestore_client.query = AsyncMock(side_effect=fake_query)

        token = generate_app_token("rss-reader", {}, get_app_secret("rss-reader"))
        transport = ASGITransport(app=app_state_fastapi)
        async with AsyncClient(
            transport=transport,
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as http_client:
            state = StateClient(http_client, "rss-reader")
            assert await state.get("cursor") is None
            await state.set("cursor", 'val "1"\nline2')
            assert await state.get("cursor") == 'val "1"\nline2'

    async def test_settings_client_delegates_via_dedicated_state_endpoint(
        self, app_state_fastapi
    ):
        stored: dict[str, str] = {}

        async def fake_update(sparql: str) -> None:
            assert "urn:sempkm:state:settings:articlesPerPage" in sparql
            stored["settings:articlesPerPage"] = "25"

        async def fake_query(sparql: str) -> dict:
            if "settings:articlesPerPage" in stored:
                return {"results": {"bindings": [{"value": {"value": "25"}}]}}
            return {"results": {"bindings": []}}

        app_state_fastapi.state.triplestore_client.update = AsyncMock(side_effect=fake_update)
        app_state_fastapi.state.triplestore_client.query = AsyncMock(side_effect=fake_query)

        token = generate_app_token("rss-reader", {}, get_app_secret("rss-reader"))
        transport = ASGITransport(app=app_state_fastapi)
        async with AsyncClient(
            transport=transport,
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as http_client:
            settings_client = SettingsClient(StateClient(http_client, "rss-reader"))
            assert await settings_client.get("articlesPerPage") is None
            await settings_client.set("articlesPerPage", "25")
            assert await settings_client.get("articlesPerPage") == "25"

    async def test_state_endpoint_escapes_special_characters_in_literal(
        self, app_state_fastapi
    ):
        captured_sparql = []

        async def capture_update(sparql: str) -> None:
            captured_sparql.append(sparql)

        app_state_fastapi.state.triplestore_client.update = AsyncMock(side_effect=capture_update)

        token = generate_app_token("rss-reader", {}, get_app_secret("rss-reader"))
        payload_val = 'He said "hi" \\ path\nnext line'
        transport = ASGITransport(app=app_state_fastapi)
        async with AsyncClient(
            transport=transport,
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as http_client:
            resp = await http_client.put(
                "/api/apps/rss-reader/state",
                json={"key": "special", "value": payload_val},
            )

        assert resp.status_code == 200
        assert len(captured_sparql) == 1
        sparql = captured_sparql[0]
        # Must not contain unescaped raw double quotes breaking out of literal
        assert "INSERT {" in sparql
        assert "DELETE {" in sparql
        assert "OPTIONAL {" in sparql
        assert "\\\\ path" in sparql

    async def test_state_endpoint_auth_enforcement(self, app_state_fastapi):
        transport = ASGITransport(app=app_state_fastapi)
        other_token = generate_app_token("other-app", {}, get_app_secret("other-app"))
        expired_token = generate_app_token(
            "rss-reader", {}, get_app_secret("rss-reader"), ttl_seconds=-10
        )
        mismatched_sub_token = generate_app_token(
            "other-app", {}, get_app_secret("rss-reader")
        )

        async with AsyncClient(transport=transport, base_url="http://test") as http_client:
            # Missing auth
            r1 = await http_client.get("/api/apps/rss-reader/state", params={"key": "k"})
            assert r1.status_code == 401

            # Wrong app key
            r2 = await http_client.put(
                "/api/apps/rss-reader/state",
                json={"key": "k", "value": "v"},
                headers={"Authorization": f"Bearer {other_token}"},
            )
            assert r2.status_code == 401

            # Expired token
            r3 = await http_client.get(
                "/api/apps/rss-reader/state",
                params={"key": "k"},
                headers={"Authorization": f"Bearer {expired_token}"},
            )
            assert r3.status_code == 401

            # Mismatched sub claim
            r4 = await http_client.put(
                "/api/apps/rss-reader/state",
                json={"key": "k", "value": "v"},
                headers={"Authorization": f"Bearer {mismatched_sub_token}"},
            )
            assert r4.status_code == 403

    async def test_state_endpoint_rejects_injection_key(self, app_state_fastapi):
        token = generate_app_token("rss-reader", {}, get_app_secret("rss-reader"))
        transport = ASGITransport(app=app_state_fastapi)
        async with AsyncClient(
            transport=transport,
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as http_client:
            r_get = await http_client.get(
                "/api/apps/rss-reader/state",
                params={"key": "bad> . ?s ?p ?o"},
            )
            assert r_get.status_code == 400

            r_put = await http_client.put(
                "/api/apps/rss-reader/state",
                json={"key": "bad key with spaces", "value": "v"},
            )
            assert r_put.status_code == 400

    async def test_state_endpoint_rejects_stopped_app_when_app_manager_present(
        self, app_state_fastapi
    ):
        manager = MagicMock()
        manager.get_token.return_value = None
        app_state_fastapi.state.app_manager = manager

        token = generate_app_token("rss-reader", {}, get_app_secret("rss-reader"))
        transport = ASGITransport(app=app_state_fastapi)
        async with AsyncClient(
            transport=transport,
            base_url="http://test",
            headers={"Authorization": f"Bearer {token}"},
        ) as http_client:
            r_get = await http_client.get("/api/apps/rss-reader/state", params={"key": "k"})
            r_put = await http_client.put(
                "/api/apps/rss-reader/state", json={"key": "k", "value": "v"}
            )
            assert r_get.status_code == 401
            assert r_get.json()["detail"] == "Invalid or expired API token"
            assert r_put.status_code == 401
            assert r_put.json()["detail"] == "Invalid or expired API token"

            # When app is running (get_token returns non-None), access succeeds
            manager.get_token.return_value = "active-token"
            r_ok = await http_client.get("/api/apps/rss-reader/state", params={"key": "k"})
            assert r_ok.status_code == 200


# ═══════════════════════════════════════════════════════════════════════════
# GH #17: object.create optional iri + object.upsert + SDK _IRI_PARAMS
# ═══════════════════════════════════════════════════════════════════════════


class TestObjectCreateDeterministicIRI:
    """Verify optional client-supplied iri on object.create."""

    async def test_uses_client_supplied_iri(self):
        iri = "urn:sempkm:app:rss-reader:article-123"
        params = ObjectCreateParams(
            iri=iri,
            type="urn:sempkm:model:rss-feeds:Article",
            properties={"dcterms:title": "Deterministic Article"},
        )
        op = await handle_object_create(params, BASE_NS)
        assert op.affected_iris == [iri]
        assert (URIRef(iri), RDF.type, URIRef("urn:sempkm:model:rss-feeds:Article")) in op.data_triples

    async def test_omitted_iri_mints_from_slug(self):
        params = ObjectCreateParams(type="Note", slug="auto-slug", properties={})
        op = await handle_object_create(params, BASE_NS)
        assert op.affected_iris == ["https://example.org/data/Note/auto-slug"]

    @pytest.mark.parametrize(
        "bad_iri",
        [
            "",
            "not-an-iri",
            "https://example.org/bad> . DROP",
            "javascript:alert(1)",
            "https://example.org/with space",
        ],
    )
    async def test_invalid_iri_raises_invalid_command_error(self, bad_iri):
        params = ObjectCreateParams(iri=bad_iri, type="Note", properties={})
        with pytest.raises(InvalidCommandError):
            await handle_object_create(params, BASE_NS)


class TestObjectUpsertHandler:
    """Verify object.upsert handler semantics and timestamp preservation."""

    async def test_new_object_sets_created_and_modified(self):
        iri = "urn:sempkm:app:rss-reader:article-new"
        mock_client = AsyncMock()
        mock_client.query = AsyncMock(return_value={"boolean": False})

        params = ObjectUpsertParams(
            iri=iri,
            type="urn:sempkm:model:rss-feeds:Article",
            properties={"dcterms:title": "New Article"},
        )
        op = await handle_object_upsert(params, BASE_NS, client=mock_client)

        assert op.operation_type == "object.upsert"
        assert op.affected_iris == [iri]

        subj = URIRef(iri)
        created_inserts = [t for t in op.materialize_inserts if t[1] == DCTERMS_CREATED]
        modified_inserts = [t for t in op.materialize_inserts if t[1] == DCTERMS_MODIFIED]
        assert len(created_inserts) == 1
        assert len(modified_inserts) == 1
        assert isinstance(created_inserts[0][2], Literal)
        assert created_inserts[0][2].datatype == XSD.dateTime

        # Delete patterns cover rdf:type, title, created, modified
        delete_preds = {t[1] for t in op.materialize_deletes}
        assert RDF.type in delete_preds
        assert URIRef("http://purl.org/dc/terms/title") in delete_preds
        assert DCTERMS_CREATED in delete_preds
        assert DCTERMS_MODIFIED in delete_preds

    async def test_existing_object_preserves_dcterms_created(self):
        iri = "urn:sempkm:app:rss-reader:article-existing"
        mock_client = AsyncMock()
        mock_client.query = AsyncMock(return_value={"boolean": True})

        params = ObjectUpsertParams(
            iri=iri,
            type="urn:sempkm:model:rss-feeds:Article",
            properties={"dcterms:title": "Updated Title"},
        )
        op = await handle_object_upsert(params, BASE_NS, client=mock_client)

        # Must NOT touch dcterms:created when it already exists and wasn't supplied
        created_inserts = [t for t in op.materialize_inserts if t[1] == DCTERMS_CREATED]
        created_deletes = [t for t in op.materialize_deletes if t[1] == DCTERMS_CREATED]
        assert created_inserts == []
        assert created_deletes == []

        # dcterms:modified IS updated
        modified_inserts = [t for t in op.materialize_inserts if t[1] == DCTERMS_MODIFIED]
        modified_deletes = [t for t in op.materialize_deletes if t[1] == DCTERMS_MODIFIED]
        assert len(modified_inserts) == 1
        assert len(modified_deletes) == 1

    async def test_explicit_created_replaces_without_duplication(self):
        iri = "urn:sempkm:app:rss-reader:article-explicit"
        mock_client = AsyncMock()
        mock_client.query = AsyncMock(return_value={"boolean": True})

        explicit_ts = "2026-01-15T10:30:00+00:00"
        params = ObjectUpsertParams(
            iri=iri,
            type="urn:sempkm:model:rss-feeds:Article",
            properties={
                "dcterms:title": "With Timestamp",
                "dcterms:created": explicit_ts,
            },
        )
        op = await handle_object_upsert(params, BASE_NS, client=mock_client)

        created_inserts = [t for t in op.materialize_inserts if t[1] == DCTERMS_CREATED]
        created_deletes = [t for t in op.materialize_deletes if t[1] == DCTERMS_CREATED]
        assert len(created_inserts) == 1
        assert str(created_inserts[0][2]) == explicit_ts
        assert len(created_deletes) == 1
        assert isinstance(created_deletes[0][2], Variable)
        # No extra ASK query needed when dcterms:created was explicitly supplied
        mock_client.query.assert_not_called()

    async def test_invalid_iri_raises_invalid_command_error(self):
        params = ObjectUpsertParams(iri="bad>iri", type="Note", properties={})
        with pytest.raises(InvalidCommandError):
            await handle_object_upsert(params, BASE_NS)


class TestCommandRouterAndSDKUpsertIntegration:
    """Integration tests for object.create iri, object.upsert, slots, and SDK prefix checks."""

    async def test_router_executes_object_create_with_iri_and_object_upsert(
        self, live_commands_app, owner_api_token
    ):
        committed_ops = []

        async def fake_commit(operations, **kwargs):
            committed_ops.extend(operations)
            return _FakeEventResult()

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(side_effect=fake_commit)
            MockEventStore.return_value = mock_store

            transport = ASGITransport(app=live_commands_app)
            async with AsyncClient(
                transport=transport,
                base_url="http://test",
                headers={"Authorization": f"Bearer {owner_api_token}"},
            ) as http_client:
                cmd_client = CommandClient(
                    http_client,
                    allowed_commands={"object.create", "object.upsert", "edge.create"},
                    iri_prefix="urn:sempkm:app:test-app:",
                )

                create_res = await cmd_client.execute(
                    "object.create",
                    {
                        "iri": "urn:sempkm:app:test-app:det-1",
                        "type": "Note",
                        "properties": {"dcterms:title": "Deterministic"},
                    },
                )
                assert create_res["results"][0]["iri"] == "urn:sempkm:app:test-app:det-1"

                upsert_res = await cmd_client.execute(
                    "object.upsert",
                    {
                        "iri": "urn:sempkm:app:test-app:det-2",
                        "type": "Note",
                        "properties": {"dcterms:title": "Upserted"},
                    },
                )
                assert upsert_res["results"][0]["command"] == "object.upsert"
                assert upsert_res["results"][0]["iri"] == "urn:sempkm:app:test-app:det-2"

                # Batch with slot binding on object.upsert -> edge.create @slot:
                batch_resp = await http_client.post(
                    "/api/commands",
                    json=[
                        {
                            "command": "object.upsert",
                            "slot": "target_item",
                            "params": {
                                "iri": "urn:sempkm:app:test-app:det-3",
                                "type": "Note",
                                "properties": {"dcterms:title": "Slotted Upsert"},
                            },
                        },
                        {
                            "command": "edge.create",
                            "params": {
                                "source": "urn:sempkm:app:test-app:det-1",
                                "target": "@slot:target_item",
                                "predicate": "dcterms:references",
                            },
                        },
                    ],
                )
                assert batch_resp.status_code == 200

        assert [op.operation_type for op in committed_ops] == [
            "object.create",
            "object.upsert",
            "object.upsert",
            "edge.create",
        ]
        # Webhook dispatched for object.upsert as object.changed
        live_commands_app.state.webhook_service.dispatch.assert_any_await(
            "object.changed",
            {
                "event_iri": "urn:sempkm:event:w5-test-event-1",
                "command": "object.upsert",
                "timestamp": "2026-11-30T00:00:00+00:00",
            },
        )
        assert "object.upsert" in HANDLER_REGISTRY

    def test_sdk_iri_prefix_enforced_for_create_and_upsert(self):
        mock_http = AsyncMock(spec=httpx.AsyncClient)
        cmd_client = CommandClient(
            mock_http,
            allowed_commands={"object.create", "object.upsert"},
            iri_prefix="urn:sempkm:app:rss-reader:",
        )

        # Foreign app namespace blocked on both object.create and object.upsert
        with pytest.raises(PermissionError):
            cmd_client._check_permissions(
                "object.create",
                {"iri": "urn:sempkm:app:other-app:item-1", "type": "Note"},
            )
        with pytest.raises(PermissionError):
            cmd_client._check_permissions(
                "object.upsert",
                {"iri": "urn:sempkm:data:Note/123", "type": "Note"},
            )

        # Own app namespace allowed; object.create without iri also allowed
        cmd_client._check_permissions(
            "object.create",
            {"iri": "urn:sempkm:app:rss-reader:sub-1", "type": "Note"},
        )
        cmd_client._check_permissions("object.create", {"type": "Note"})
        cmd_client._check_permissions(
            "object.upsert",
            {"iri": "urn:sempkm:app:rss-reader:article-1", "type": "Article"},
        )

    @pytest.mark.parametrize("endpoint", ["/api/commands", "/api/commands/bulk"])
    async def test_same_batch_create_then_upsert_emits_single_dcterms_created(
        self, live_commands_app, owner_api_token, endpoint
    ):
        committed_ops = []

        async def fake_commit(operations, **kwargs):
            committed_ops.extend(operations)
            return _FakeEventResult()

        target_iri = "urn:sempkm:app:test-app:batch-dedup-1"
        cmds = [
            {
                "command": "object.create",
                "params": {
                    "iri": target_iri,
                    "type": "Note",
                    "properties": {"dcterms:title": "Created"},
                },
            },
            {
                "command": "object.upsert",
                "params": {
                    "iri": target_iri,
                    "type": "Note",
                    "properties": {"dcterms:title": "Upserted"},
                },
            },
        ]
        payload = cmds if endpoint == "/api/commands" else {
            "commands": cmds,
            "summary": "create+upsert",
            "source": "test-app",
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
            ) as http_client:
                resp = await http_client.post(endpoint, json=payload)

        assert resp.status_code == 200
        assert len(committed_ops) == 2
        created_inserts = [
            t
            for op in committed_ops
            for t in op.materialize_inserts
            if t[0] == URIRef(target_iri) and t[1] == DCTERMS_CREATED
        ]
        assert len(created_inserts) == 1

    @pytest.mark.parametrize("endpoint", ["/api/commands", "/api/commands/bulk"])
    async def test_same_batch_double_upsert_emits_single_dcterms_created(
        self, live_commands_app, owner_api_token, endpoint
    ):
        committed_ops = []

        async def fake_commit(operations, **kwargs):
            committed_ops.extend(operations)
            return _FakeEventResult()

        target_iri = "urn:sempkm:app:test-app:batch-dedup-2"
        cmds = [
            {
                "command": "object.upsert",
                "params": {
                    "iri": target_iri,
                    "type": "Note",
                    "properties": {"dcterms:title": "First"},
                },
            },
            {
                "command": "object.upsert",
                "params": {
                    "iri": target_iri,
                    "type": "Note",
                    "properties": {"dcterms:title": "Second"},
                },
            },
        ]
        payload = cmds if endpoint == "/api/commands" else {
            "commands": cmds,
            "summary": "double upsert",
            "source": "test-app",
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
            ) as http_client:
                resp = await http_client.post(endpoint, json=payload)

        assert resp.status_code == 200
        assert len(committed_ops) == 2
        created_inserts = [
            t
            for op in committed_ops
            for t in op.materialize_inserts
            if t[0] == URIRef(target_iri) and t[1] == DCTERMS_CREATED
        ]
        assert len(created_inserts) == 1

    async def test_same_batch_slotted_create_then_upsert_and_edge_emits_single_created(
        self, live_commands_app, owner_api_token
    ):
        committed_ops = []

        async def fake_commit(operations, **kwargs):
            committed_ops.extend(operations)
            return _FakeEventResult()

        cmds = [
            {
                "command": "object.create",
                "slot": "art",
                "params": {
                    "type": "Note",
                    "slug": "slotted-dedup",
                    "properties": {"dcterms:title": "Created via slot"},
                },
            },
            {
                "command": "object.upsert",
                "params": {
                    "iri": "@slot:art",
                    "type": "Note",
                    "properties": {"dcterms:title": "Upserted via slot"},
                },
            },
            {
                "command": "edge.create",
                "params": {
                    "source": "urn:sempkm:app:test-app:det-1",
                    "target": "@slot:art",
                    "predicate": "dcterms:references",
                },
            },
        ]

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(side_effect=fake_commit)
            MockEventStore.return_value = mock_store

            async with AsyncClient(
                transport=ASGITransport(app=live_commands_app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {owner_api_token}"},
            ) as http_client:
                resp = await http_client.post("/api/commands", json=cmds)

        assert resp.status_code == 200
        assert len(committed_ops) == 3
        minted_iri = committed_ops[0].affected_iris[0]
        assert committed_ops[1].affected_iris == [minted_iri]
        created_inserts = [
            t
            for op in committed_ops
            for t in op.materialize_inserts
            if t[0] == URIRef(minted_iri) and t[1] == DCTERMS_CREATED
        ]
        assert len(created_inserts) == 1


# ═══════════════════════════════════════════════════════════════════════════
# GH #15: rss-reader Deduplication and Idempotency
# ═══════════════════════════════════════════════════════════════════════════


class TestRssReaderDedupIdempotency:
    """Verify rss-reader uses object.upsert and deduplicates within/across polls."""

    def _load_rss_app(self):
        app_path = (
            Path(__file__).resolve().parent.parent.parent
            / "apps"
            / "rss-reader"
            / "app.py"
        )
        spec = importlib.util.spec_from_file_location("rss_reader_w5_test", app_path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules["rss_reader_w5_test"] = mod
        spec.loader.exec_module(mod)
        return mod

    async def test_poll_feeds_deduplicates_within_feed_and_uses_upsert(self):
        mod = self._load_rss_app()

        mock_ctx = AsyncMock()
        mock_ctx.app_id = "rss-reader"
        mock_ctx.graph.query.side_effect = [
            {
                "results": {
                    "bindings": [
                        {
                            "sub": {"value": "urn:sempkm:app:rss-reader:sub-1"},
                            "feedUrl": {"value": "https://example.com/feed.xml"},
                        }
                    ]
                }
            },
            {"results": {"bindings": []}},
        ]

        mock_batch = MagicMock()
        mock_bulk_cm = MagicMock()
        mock_bulk_cm.__aenter__ = AsyncMock(return_value=mock_batch)
        mock_bulk_cm.__aexit__ = AsyncMock(return_value=False)
        mock_ctx.commands = MagicMock()
        mock_ctx.commands.bulk.return_value = mock_bulk_cm
        mock_ctx.commands.execute = AsyncMock()

        # Duplicate entry with same id appears twice in same feed
        duplicate_entries = [
            {"id": "guid-dup", "title": "Same Post", "link": "https://example.com/1"},
            {"id": "guid-dup", "title": "Same Post", "link": "https://example.com/1"},
            {"id": "guid-unique", "title": "Other Post", "link": "https://example.com/2"},
        ]

        with (
            patch.object(
                mod,
                "fetch_feed",
                new_callable=AsyncMock,
                return_value=(
                    b"<rss/>",
                    {"content_type": "application/rss+xml", "etag": None, "last_modified": None},
                    200,
                ),
            ),
            patch.object(
                mod,
                "parse_feed_content",
                return_value={"bozo": False, "entries": duplicate_entries},
            ),
            patch.object(mod, "update_subscription_state", new_callable=AsyncMock),
        ):
            result = await mod.poll_feeds(mock_ctx)

        assert result == {"feeds_polled": 1, "articles_created": 2}
        assert mock_batch.add.call_count == 2
        for call in mock_batch.add.call_args_list:
            assert call[0][0] == "object.upsert"
            assert call[0][1]["iri"].startswith("urn:sempkm:app:rss-reader:article-")

    async def test_check_subscription_exists_matches_str_for_uriref_and_literal(self):
        svc_path = (
            Path(__file__).resolve().parent.parent.parent
            / "apps"
            / "rss-reader"
            / "services"
            / "feed_service.py"
        )
        spec = importlib.util.spec_from_file_location("feed_service_w5_dedup_test", svc_path)
        svc_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(svc_mod)

        mock_graph = AsyncMock()
        mock_graph.query.return_value = {
            "results": {"bindings": [{"sub": {"value": "urn:sempkm:app:rss-reader:sub-1"}}]}
        }

        sub = await svc_mod.check_subscription_exists(
            mock_graph, 'https://example.com/feed.xml?q="test"'
        )
        assert sub == "urn:sempkm:app:rss-reader:sub-1"
        sparql = mock_graph.query.call_args[0][0]
        assert "FILTER(STR(?feedUrl) =" in sparql
        assert '\\"test\\"' in sparql
