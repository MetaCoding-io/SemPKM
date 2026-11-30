"""Integration and unit tests for Command API empty-batch validation (GH #71),
CommandClient.execute() payload alignment (GH #12), and AppContext.graph
sparql.read permission checking (GH #13).
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import yaml
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.apps.manifest import parse_app_manifest
from app.auth.models import ApiToken, User
from app.auth.service import AuthService
from app.commands.router import router as commands_router
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_triplestore_client,
    get_validation_queue,
    get_webhook_service,
)
from sempkm_app_sdk.clients.commands import CommandClient
from sempkm_app_sdk.context import AppContext


@dataclass
class _FakeEventResult:
    event_iri: str = "urn:sempkm:event:sdk-test-event-1"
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
    user = User(id=uuid.uuid4(), email="sdk-owner@example.com", role="owner")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def owner_api_token(db_session: AsyncSession, owner_user: User) -> str:
    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    api_token = ApiToken(user_id=owner_user.id, name="sdk-token", token_hash=token_hash)
    db_session.add(api_token)
    await db_session.commit()
    return plaintext


@pytest.fixture
def live_commands_app(db_session_factory, db_session):
    """Build a real FastAPI app with commands_router and AuthService."""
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


# ---------------------------------------------------------------------------
# GH #71: Empty batch rejection on POST /api/commands
# ---------------------------------------------------------------------------


class TestEmptyCommandBatchRejected:
    """GH #71: POST /api/commands with [] must be rejected without recording an event."""

    async def test_empty_array_returns_400_and_skips_event_store(
        self, live_commands_app, owner_api_token
    ):
        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(return_value=_FakeEventResult())
            MockEventStore.return_value = mock_store

            transport = ASGITransport(app=live_commands_app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/api/commands",
                    json=[],
                    headers={"Authorization": f"Bearer {owner_api_token}"},
                )

        assert resp.status_code == 400
        assert "empty" in resp.json()["error"].lower()
        mock_store.commit.assert_not_called()

    @pytest.mark.parametrize("bad_payload", ["not-an-object", 42, True])
    async def test_non_object_non_array_body_returns_400_not_500(
        self, live_commands_app, owner_api_token, bad_payload
    ):
        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(return_value=_FakeEventResult())
            MockEventStore.return_value = mock_store

            transport = ASGITransport(app=live_commands_app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/api/commands",
                    json=bad_payload,
                    headers={"Authorization": f"Bearer {owner_api_token}"},
                )

        assert resp.status_code == 400
        assert "JSON object or array" in resp.json()["error"]
        mock_store.commit.assert_not_called()

    async def test_bulk_empty_commands_rejected_with_422(
        self, live_commands_app, owner_api_token
    ):
        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit_bulk = AsyncMock(return_value=_FakeEventResult())
            MockEventStore.return_value = mock_store

            transport = ASGITransport(app=live_commands_app)
            async with AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/api/commands/bulk",
                    json={"commands": [], "summary": "empty", "source": "test"},
                    headers={"Authorization": f"Bearer {owner_api_token}"},
                )

        assert resp.status_code == 422
        mock_store.commit_bulk.assert_not_called()


# ---------------------------------------------------------------------------
# GH #12: CommandClient.execute() integration against live POST /api/commands
# ---------------------------------------------------------------------------


class TestCommandClientExecuteIntegration:
    """GH #12: CommandClient.execute() sends payload accepted by POST /api/commands."""

    async def test_execute_object_create_against_live_route(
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
                    allowed_commands={"object.create"},
                    iri_prefix="urn:sempkm:app:test-app:",
                )
                result = await cmd_client.execute(
                    "object.create",
                    {
                        "type": "urn:sempkm:model:basic-pkm:Note",
                        "slug": "sdk-created-note",
                        "properties": {"dcterms:title": "SDK Created Note"},
                    },
                )

        assert result["event_iri"] == "urn:sempkm:event:sdk-test-event-1"
        assert len(result["results"]) == 1
        assert result["results"][0]["command"] == "object.create"
        assert result["results"][0]["iri"].endswith("/Note/sdk-created-note")
        assert len(committed_ops) == 1
        assert committed_ops[0].operation_type == "object.create"

    async def test_execute_object_patch_body_set_and_edge_create_against_live_route(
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
                    allowed_commands={"object.patch", "body.set", "edge.create"},
                    iri_prefix="urn:sempkm:app:test-app:",
                )

                patch_resp = await cmd_client.execute(
                    "object.patch",
                    {
                        "iri": "urn:sempkm:app:test-app:item-1",
                        "properties": {"dcterms:title": "Updated"},
                    },
                )
                body_resp = await cmd_client.execute(
                    "body.set",
                    {
                        "iri": "urn:sempkm:app:test-app:item-1",
                        "body": "# Hello from SDK",
                    },
                )
                edge_resp = await cmd_client.execute(
                    "edge.create",
                    {
                        "source": "urn:sempkm:app:test-app:item-1",
                        "target": "urn:sempkm:app:test-app:item-2",
                        "predicate": "dcterms:references",
                    },
                )

        assert patch_resp["results"][0]["command"] == "object.patch"
        assert body_resp["results"][0]["command"] == "body.set"
        assert edge_resp["results"][0]["command"] == "edge.create"
        assert [op.operation_type for op in committed_ops] == [
            "object.patch",
            "body.set",
            "edge.create",
        ]

    async def test_execute_payload_shape_unit(self):
        mock_http = AsyncMock(spec=httpx.AsyncClient)
        mock_resp = MagicMock(spec=httpx.Response)
        mock_resp.json.return_value = {"results": [], "event_iri": "urn:e:1", "timestamp": "t"}
        mock_resp.raise_for_status = MagicMock()
        mock_http.post.return_value = mock_resp

        cmd_client = CommandClient(mock_http, allowed_commands={"object.create"})
        await cmd_client.execute("object.create", {"type": "Note", "slug": "s"})

        mock_http.post.assert_called_once_with(
            "/api/commands",
            json={
                "command": "object.create",
                "params": {"type": "Note", "slug": "s"},
            },
        )

    async def test_bulk_add_and_submit_against_live_route(
        self, live_commands_app, owner_api_token
    ):
        committed_bulk = []

        async def fake_commit_bulk(operations, **kwargs):
            committed_bulk.extend(operations)
            return _FakeEventResult()

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit_bulk = AsyncMock(side_effect=fake_commit_bulk)
            MockEventStore.return_value = mock_store

            transport = ASGITransport(app=live_commands_app)
            async with AsyncClient(
                transport=transport,
                base_url="http://test",
                headers={"Authorization": f"Bearer {owner_api_token}"},
            ) as http_client:
                cmd_client = CommandClient(
                    http_client,
                    allowed_commands={"object.create", "body.set"},
                    iri_prefix="urn:sempkm:app:test-app:",
                )
                async with cmd_client.bulk(summary="sdk bulk", source="test-app") as batch:
                    batch.add("object.create", {"type": "Note", "slug": "bulk-note"})
                    batch.add(
                        "body.set",
                        {"iri": "urn:sempkm:app:test-app:bulk-note", "body": "Body"},
                    )

        assert [op.operation_type for op in committed_bulk] == ["object.create", "body.set"]


# ---------------------------------------------------------------------------
# GH #13: AppContext.graph sparql.read permission check aligned with manifest
# ---------------------------------------------------------------------------


class TestGraphPermissionParsing:
    """GH #13: AppContext.graph must read manifest permissions['sparql']['read']."""

    def _make_ctx(self, permissions: dict) -> AppContext:
        return AppContext(
            app_id="test-app",
            app_dir=Path("/tmp/test-app"),
            platform_url="http://localhost:8000",
            app_token="test-token",
            permissions=permissions,
        )

    async def test_nested_sparql_read_true_allows_query(self):
        ctx = self._make_ctx({"sparql": {"read": True}})
        mock_http = AsyncMock(spec=httpx.AsyncClient)
        mock_resp = MagicMock(spec=httpx.Response)
        mock_resp.json.return_value = {"results": {"bindings": []}}
        mock_resp.raise_for_status = MagicMock()
        mock_http.post.return_value = mock_resp
        ctx._platform_client = mock_http

        res = await ctx.graph.query("SELECT * WHERE { ?s ?p ?o } LIMIT 1")
        assert res == {"results": {"bindings": []}}
        mock_http.post.assert_called_once_with(
            "/api/sparql",
            data={"query": "SELECT * WHERE { ?s ?p ?o } LIMIT 1"},
        )

    @pytest.mark.parametrize(
        "permissions",
        [
            {"sparql": {"read": False}},
            {"sparql": {}},
            {"sparql": None},
            {},
            {"sparql": {"read": False}, "sparql_read": True},
        ],
    )
    async def test_nested_sparql_read_false_or_missing_denies_query(self, permissions):
        ctx = self._make_ctx(permissions)
        with pytest.raises(PermissionError, match=r"sparql: \{read: true\}"):
            await ctx.graph.query("SELECT * WHERE { ?s ?p ?o }")

    async def test_legacy_flat_sparql_read_still_accepted_defensively(self):
        ctx = self._make_ctx({"sparql_read": True})
        assert ctx.graph._sparql_read is True

    def test_real_test_app_manifest_grants_ctx_graph_read(self):
        manifest_path = Path(__file__).resolve().parents[2] / "apps" / "test-app" / "manifest.yaml"
        schema = parse_app_manifest(str(manifest_path))
        assert schema.permissions.sparql.read is True

        raw_manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        ctx = self._make_ctx(raw_manifest.get("permissions", {}))
        assert ctx.graph._sparql_read is True
