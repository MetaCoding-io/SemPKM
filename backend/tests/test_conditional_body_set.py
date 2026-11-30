"""Tests for GH #20: Server-side Markdown body content hash + conditional
``body.set`` / ``body.diff`` optimistic concurrency (``expected_hash`` / ``if_match``)
across Command API and ``sempkm_app_sdk``.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.models import ApiToken, User
from app.auth.service import AuthService
from app.commands.exceptions import ConflictError, InvalidCommandError
from app.commands.handlers.body_diff import handle_body_diff
from app.commands.handlers.body_set import (
    EMPTY_BODY_HASH,
    compute_body_hash,
    handle_body_set,
    normalize_body_hash,
)
from app.commands.router import router as commands_router
from app.commands.schemas import BodyDiffParams, BodySetParams
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_triplestore_client,
    get_validation_queue,
    get_webhook_service,
)
from sempkm_app_sdk import BodyConflictError, compute_body_hash as sdk_compute_body_hash
from sempkm_app_sdk.clients.commands import CommandClient

BASE_NS = "https://example.org/data/"


@dataclass
class _FakeEventResult:
    event_iri: str = "urn:sempkm:event:body-hash-test-1"
    timestamp: str = "2026-11-30T12:00:00+00:00"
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
    user = User(id=uuid.uuid4(), email="body-owner@example.com", role="owner")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def owner_api_token(db_session: AsyncSession, owner_user: User) -> str:
    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    api_token = ApiToken(user_id=owner_user.id, name="body-token", token_hash=token_hash)
    db_session.add(api_token)
    await db_session.commit()
    return plaintext


@pytest.fixture
def live_commands_app(db_session_factory, db_session):
    app = FastAPI()
    app.state.auth_service = AuthService(db_session_factory)
    ts_client = AsyncMock()
    ts_client.query = AsyncMock(return_value={"results": {"bindings": []}})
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


def _mock_body_query(stored_bodies: dict[str, str]):
    async def mock_query(sparql: str) -> dict:
        for iri, text in stored_bodies.items():
            if f"<{iri}>" in sparql and "?body" in sparql:
                return {
                    "results": {
                        "bindings": [{"body": {"type": "literal", "value": text}}]
                    }
                }
        return {"results": {"bindings": []}}

    return mock_query


# ═══════════════════════════════════════════════════════════════════════════
# 1. Hash helper & handler unit tests
# ═══════════════════════════════════════════════════════════════════════════


class TestBodyHashHelpersAndHandlers:
    def test_compute_and_normalize_body_hash(self):
        expected = hashlib.sha256("Hello SemPKM\nLine 2".encode("utf-8")).hexdigest()
        assert compute_body_hash("Hello SemPKM\nLine 2") == expected
        assert sdk_compute_body_hash("Hello SemPKM\nLine 2") == expected
        assert normalize_body_hash(f'  W/"{expected.upper()}"  ') == expected
        assert normalize_body_hash(f'"{expected}"') == expected

    async def test_unconditional_body_set_remains_backward_compatible(self):
        # Two-arg signature without client still works
        op = await handle_body_set(
            BodySetParams(iri="https://example.org/data/Note/1", body="# Hello"),
            BASE_NS,
        )
        assert op.operation_type == "body.set"
        assert op.affected_iris == ["https://example.org/data/Note/1"]

    async def test_conditional_body_set_match_and_conflict(self):
        iri = "https://example.org/data/Note/cond-1"
        stored = {iri: "Initial content"}
        client = AsyncMock()
        client.query = AsyncMock(side_effect=_mock_body_query(stored))

        matching_hash = compute_body_hash("Initial content")
        op = await handle_body_set(
            BodySetParams(
                iri=iri,
                body="Updated content",
                expected_hash=matching_hash,
            ),
            BASE_NS,
            client=client,
        )
        assert op.operation_type == "body.set"

        # Mismatched expected_hash raises ConflictError (409)
        with pytest.raises(ConflictError) as exc_info:
            await handle_body_set(
                BodySetParams(
                    iri=iri,
                    body="Stale overwrite",
                    expected_hash=compute_body_hash("Something else"),
                ),
                BASE_NS,
                client=client,
            )
        assert exc_info.value.status_code == 409
        assert exc_info.value.current_hash == matching_hash

    async def test_conditional_body_set_absent_body_rules(self):
        iri = "https://example.org/data/Note/no-body"
        client = AsyncMock()
        client.query = AsyncMock(return_value={"results": {"bindings": []}})

        # Empty string or SHA-256("") succeeds when no body exists yet
        op1 = await handle_body_set(
            BodySetParams(iri=iri, body="First body", expected_hash=""),
            BASE_NS,
            client=client,
        )
        assert op1.operation_type == "body.set"

        op2 = await handle_body_set(
            BodySetParams(iri=iri, body="First body", if_match=EMPTY_BODY_HASH),
            BASE_NS,
            client=client,
        )
        assert op2.operation_type == "body.set"

        # Non-empty hash raises 409 Conflict when no body exists
        with pytest.raises(ConflictError) as exc_info:
            await handle_body_set(
                BodySetParams(
                    iri=iri,
                    body="Overwrite",
                    expected_hash=compute_body_hash("Expected prior"),
                ),
                BASE_NS,
                client=client,
            )
        assert exc_info.value.status_code == 409
        assert exc_info.value.current_hash is None

    async def test_conditional_body_diff_enforces_if_match(self):
        iri = "https://example.org/data/Note/diff-1"
        client = AsyncMock()
        client.query = AsyncMock(side_effect=_mock_body_query({iri: "v1"}))

        with pytest.raises(ConflictError) as exc_info:
            await handle_body_diff(
                BodyDiffParams(
                    iri=iri,
                    body="v3",
                    diff_text="-v1\n+v3",
                    if_match=f'"{compute_body_hash("v2")}"',
                ),
                BASE_NS,
                client=client,
            )
        assert exc_info.value.status_code == 409

        op = await handle_body_diff(
            BodyDiffParams(
                iri=iri,
                body="v2",
                diff_text="-v1\n+v2",
                if_match=f'"{compute_body_hash("v1")}"',
            ),
            BASE_NS,
            client=client,
        )
        assert op.operation_type == "body.diff"

    async def test_conflicting_expected_hash_and_if_match_raises_400(self):
        with pytest.raises(InvalidCommandError, match="Conflicting"):
            await handle_body_set(
                BodySetParams(
                    iri="https://example.org/data/Note/1",
                    body="x",
                    expected_hash="aaaa",
                    if_match="bbbb",
                ),
                BASE_NS,
                client=AsyncMock(),
            )


# ═══════════════════════════════════════════════════════════════════════════
# 2. Command API HTTP + SDK Integration Tests
# ═══════════════════════════════════════════════════════════════════════════


class TestConditionalBodySetHTTPAndSDK:
    async def test_get_body_hash_endpoint_and_conditional_409_vs_200(
        self, live_commands_app, owner_api_token
    ):
        iri = "urn:sempkm:app:test-app:note-1"
        stored = {iri: "# Original\nBody"}

        live_commands_app.state.triplestore_client.query = AsyncMock(
            side_effect=_mock_body_query(stored)
        )

        async def fake_commit(operations, **kwargs):
            return _FakeEventResult(affected_iris=[iri])

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(side_effect=fake_commit)
            MockEventStore.return_value = mock_store

            async with AsyncClient(
                transport=ASGITransport(app=live_commands_app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {owner_api_token}"},
            ) as http_client:
                # 1. Query server-side body hash
                h_resp = await http_client.get(
                    "/api/commands/body-hash", params={"iri": iri}
                )
                assert h_resp.status_code == 200
                h_data = h_resp.json()
                assert h_data["exists"] is True
                orig_hash = compute_body_hash("# Original\nBody")
                assert h_data["body_hash"] == orig_hash
                assert h_resp.headers.get("x-sempkm-body-hash") == orig_hash

                # 2. Missing object body hash returns exists=False, body_hash=None
                missing_resp = await http_client.get(
                    "/api/commands/body-hash",
                    params={"iri": "urn:sempkm:app:test-app:no-body"},
                )
                assert missing_resp.status_code == 200
                assert missing_resp.json()["exists"] is False
                assert missing_resp.json()["body_hash"] is None

                # 3. Stale expected_hash -> 409 Conflict without commit
                stale_resp = await http_client.post(
                    "/api/commands",
                    json={
                        "command": "body.set",
                        "params": {
                            "iri": iri,
                            "body": "# Conflicting edit",
                            "expected_hash": compute_body_hash("stale"),
                        },
                    },
                )
                assert stale_resp.status_code == 409
                stale_json = stale_resp.json()
                assert stale_json["current_hash"] == orig_hash
                assert stale_json["expected_hash"] == compute_body_hash("stale")
                mock_store.commit.assert_not_called()

                # 4. Matching expected_hash -> 200 OK with X-SemPKM-Body-Hash & ETag
                ok_resp = await http_client.post(
                    "/api/commands",
                    json={
                        "command": "body.set",
                        "params": {
                            "iri": iri,
                            "body": "# Fresh edit",
                            "expected_hash": orig_hash,
                        },
                    },
                )
                assert ok_resp.status_code == 200
                new_hash = compute_body_hash("# Fresh edit")
                assert ok_resp.headers.get("x-sempkm-body-hash") == new_hash
                assert ok_resp.headers.get("etag") == f'"{new_hash}"'
                mock_store.commit.assert_awaited_once()

                # 5. Unconditional body.set still works with mismatched server state
                uncond_resp = await http_client.post(
                    "/api/commands",
                    json={
                        "command": "body.set",
                        "params": {"iri": iri, "body": "# Force overwrite"},
                    },
                )
                assert uncond_resp.status_code == 200

    async def test_same_batch_conditional_body_set_against_slot_created_object(
        self, live_commands_app, owner_api_token
    ):
        live_commands_app.state.triplestore_client.query = AsyncMock(
            return_value={"results": {"bindings": []}}
        )
        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(return_value=_FakeEventResult())
            MockEventStore.return_value = mock_store

            async with AsyncClient(
                transport=ASGITransport(app=live_commands_app),
                base_url="http://test",
                headers={"Authorization": f"Bearer {owner_api_token}"},
            ) as http_client:
                # Create -> body.set -> conditional body.set matching v1 succeeds
                ok_resp = await http_client.post(
                    "/api/commands",
                    json=[
                        {
                            "command": "object.create",
                            "slot": "n1",
                            "params": {"type": "Note", "properties": {"dcterms:title": "N1"}},
                        },
                        {
                            "command": "body.set",
                            "params": {"iri": "@slot:n1", "body": "v1"},
                        },
                        {
                            "command": "body.set",
                            "params": {
                                "iri": "@slot:n1",
                                "body": "v2",
                                "expected_hash": compute_body_hash("v1"),
                            },
                        },
                    ],
                )
                assert ok_resp.status_code == 200

                # Mismatched expected_hash in batch rolls back entire batch with 409
                bad_resp = await http_client.post(
                    "/api/commands",
                    json=[
                        {
                            "command": "object.create",
                            "slot": "n2",
                            "params": {"type": "Note", "properties": {"dcterms:title": "N2"}},
                        },
                        {
                            "command": "body.set",
                            "params": {"iri": "@slot:n2", "body": "v1"},
                        },
                        {
                            "command": "body.set",
                            "params": {
                                "iri": "@slot:n2",
                                "body": "v2",
                                "expected_hash": compute_body_hash("wrong"),
                            },
                        },
                    ],
                )
                assert bad_resp.status_code == 409

    async def test_sdk_command_client_get_body_hash_set_body_and_conflict_error(
        self, live_commands_app, owner_api_token
    ):
        iri = "urn:sempkm:app:test-app:sdk-note"
        stored = {iri: "SDK body v1"}
        live_commands_app.state.triplestore_client.query = AsyncMock(
            side_effect=_mock_body_query(stored)
        )

        async def fake_commit(operations, **kwargs):
            for op in operations:
                if op.operation_type == "body.set" and op.materialize_inserts:
                    stored[iri] = str(op.materialize_inserts[0][2])
            return _FakeEventResult(affected_iris=[iri])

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
                cmd_client = CommandClient(
                    http_client,
                    allowed_commands={"body.set"},
                    iri_prefix="urn:sempkm:app:test-app:",
                )

                h1 = await cmd_client.get_body_hash(iri)
                assert h1 == sdk_compute_body_hash("SDK body v1")

                # Optimistic update succeeds
                res = await cmd_client.set_body(
                    iri, "SDK body v2", expected_hash=h1
                )
                assert res["results"][0]["command"] == "body.set"

                # Reusing stale hash h1 raises BodyConflictError (subclass of HTTPStatusError)
                with pytest.raises(BodyConflictError) as exc_info:
                    await cmd_client.set_body(
                        iri, "SDK stale overwrite", expected_hash=h1
                    )
                assert isinstance(exc_info.value, httpx.HTTPStatusError)
                assert exc_info.value.current_hash == sdk_compute_body_hash("SDK body v2")
                assert exc_info.value.expected_hash == h1

                # Prefix check enforced on get_body_hash
                with pytest.raises(PermissionError):
                    await cmd_client.get_body_hash("urn:sempkm:app:other-app:secret")

                # Bulk conditional body.set also raises BodyConflictError on 409
                with pytest.raises(BodyConflictError):
                    async with cmd_client.bulk(summary="stale", source="test-app") as batch:
                        batch.add(
                            "body.set",
                            {"iri": iri, "body": "bulk stale", "expected_hash": h1},
                        )
