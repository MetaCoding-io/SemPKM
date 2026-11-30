"""Unit and integration tests for per-app HS256 JWT authentication.

Covers:
- Valid per-app JWT authenticating via get_current_user_or_api on:
  - POST /api/sparql and GET /api/sparql
  - POST /api/commands and POST /api/commands/bulk
- Transient User properties: role="member", deterministic UUIDv5
- Forged, expired, empty app ID, and cross-app JWTs returning 401
- Stopped/uninstalled app (app_manager.get_token(app_id) is None) returning 401
- Missing manifest permissions returning 403 (sparql.read=False / commands=[])
- Member SPARQL query restrictions (GRAPH <...> and all_graphs=True returning 403)
- Non-app JWT and opaque API tokens still falling through to AuthService.verify_api_token
- Isolated FastAPI app without app_manager deriving scopes from JWT permissions or defaulting
- AppManager.start() embedding manifest.permissions.model_dump() in generated token
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.apps.manifest import AppBackend, AppManifestSchema, AppPermissions, AppPermissionsSparql
from app.apps.tokens import generate_app_token, get_app_secret
from app.auth.models import ApiToken, User
from app.auth.service import AuthService
from app.commands.router import router as commands_router
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_prefix_registry,
    get_query_service,
    get_search_service,
    get_triplestore_client,
    get_validation_queue,
    get_webhook_service,
)
from app.sparql.router import router as sparql_router


@dataclass
class _FakeEventResult:
    event_iri: str = "urn:sempkm:event:app-jwt-test-1"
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
    user = User(id=uuid.uuid4(), email="owner@example.com", role="owner")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def owner_api_token(db_session: AsyncSession, owner_user: User) -> str:
    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    api_token = ApiToken(user_id=owner_user.id, name="owner-token", token_hash=token_hash)
    db_session.add(api_token)
    await db_session.commit()
    return plaintext


def _make_manifest(
    app_id: str = "rss-reader",
    *,
    sparql_read: bool = True,
    commands: list[str] | None = None,
) -> AppManifestSchema:
    return AppManifestSchema(
        appId=app_id,
        version="1.0.0",
        name=f"Test {app_id}",
        backend=AppBackend(entrypoint="app:test_app"),
        permissions=AppPermissions(
            sparql=AppPermissionsSparql(read=sparql_read),
            commands=["object.create"] if commands is None else commands,
        ),
    )


def _make_app_manager(
    running_apps: dict[str, AppManifestSchema] | None = None,
) -> MagicMock:
    running_apps = running_apps or {}
    manager = MagicMock()
    manager.get_token.side_effect = lambda aid: "active-token" if aid in running_apps else None
    registry = MagicMock()
    registry.get_manifest.side_effect = lambda aid: running_apps.get(aid)
    manager.registry = registry
    return manager


def _build_api_app(
    db_session_factory,
    db_session,
    *,
    app_manager=None,
):
    app = FastAPI()
    app.state.auth_service = AuthService(db_session_factory)
    if app_manager is not None:
        app.state.app_manager = app_manager

    mock_triplestore = AsyncMock()
    mock_triplestore.query = AsyncMock(
        return_value={"results": {"bindings": []}, "head": {"vars": ["s"]}}
    )
    validation_queue = AsyncMock()
    validation_queue.enqueue = AsyncMock()
    webhook_service = AsyncMock()
    webhook_service.dispatch = AsyncMock()

    label_service = AsyncMock()
    label_service.resolve_batch = AsyncMock(return_value={})
    prefix_registry = MagicMock()
    prefix_registry.compact.side_effect = lambda iri: iri
    query_service = AsyncMock()
    query_service.save_history = AsyncMock()

    app.include_router(sparql_router)
    app.include_router(commands_router)

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_triplestore_client] = lambda: mock_triplestore
    app.dependency_overrides[get_validation_queue] = lambda: validation_queue
    app.dependency_overrides[get_webhook_service] = lambda: webhook_service
    app.dependency_overrides[get_label_service] = lambda: label_service
    app.dependency_overrides[get_prefix_registry] = lambda: prefix_registry
    app.dependency_overrides[get_query_service] = lambda: query_service
    app.dependency_overrides[get_search_service] = lambda: AsyncMock()
    return app


class TestAppJwtSuccess:
    async def test_valid_app_jwt_on_sparql_post_and_get(
        self, db_session_factory, db_session
    ):
        manifest = _make_manifest("rss-reader", sparql_read=True, commands=["object.create"])
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        token = generate_app_token(
            "rss-reader", manifest.permissions.model_dump(), get_app_secret("rss-reader")
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            post_resp = await client.post(
                "/api/sparql",
                data={"query": "SELECT ?s WHERE { ?s ?p ?o } LIMIT 1"},
                headers={"Authorization": f"Bearer {token}"},
            )
            get_resp = await client.get(
                "/api/sparql",
                params={"query": "SELECT ?s WHERE { ?s ?p ?o } LIMIT 1"},
                headers={"Authorization": f"Bearer {token}"},
            )

        assert post_resp.status_code == 200
        assert get_resp.status_code == 200

    async def test_valid_app_jwt_on_commands_and_bulk_records_member_and_uuid5(
        self, db_session_factory, db_session
    ):
        manifest = _make_manifest("rss-reader", sparql_read=True, commands=["object.create"])
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        token = generate_app_token(
            "rss-reader", manifest.permissions.model_dump(), get_app_secret("rss-reader")
        )
        expected_user_id = uuid.uuid5(uuid.NAMESPACE_URL, "urn:sempkm:app:rss-reader")

        with patch("app.commands.router.EventStore") as MockEventStore:
            mock_store = AsyncMock()
            mock_store.commit = AsyncMock(return_value=_FakeEventResult())
            mock_store.commit_bulk = AsyncMock(return_value=_FakeEventResult())
            MockEventStore.return_value = mock_store

            async with AsyncClient(
                transport=ASGITransport(app=app), base_url="http://test"
            ) as client:
                cmd_resp = await client.post(
                    "/api/commands",
                    json={
                        "command": "object.create",
                        "params": {
                            "iri": "urn:sempkm:app:rss-reader:item-1",
                            "type": "urn:sempkm:model:rss-feeds:Article",
                            "properties": {"dcterms:title": "Test"},
                        },
                    },
                    headers={"Authorization": f"Bearer {token}"},
                )
                bulk_resp = await client.post(
                    "/api/commands/bulk",
                    json={
                        "commands": [
                            {
                                "command": "object.create",
                                "params": {
                                    "iri": "urn:sempkm:app:rss-reader:item-2",
                                    "type": "urn:sempkm:model:rss-feeds:Article",
                                    "properties": {"dcterms:title": "Bulk"},
                                },
                            }
                        ],
                        "summary": "Bulk test",
                        "source": "rss-reader",
                    },
                    headers={"Authorization": f"Bearer {token}"},
                )

        assert cmd_resp.status_code == 200
        assert cmd_resp.json()["results"][0]["iri"] == "urn:sempkm:app:rss-reader:item-1"
        assert bulk_resp.status_code == 200

        commit_kwargs = mock_store.commit.call_args.kwargs
        assert str(commit_kwargs["performed_by"]) == f"urn:sempkm:user:{expected_user_id}"
        assert commit_kwargs["performed_by_role"] == "member"

        bulk_kwargs = mock_store.commit_bulk.call_args.kwargs
        assert str(bulk_kwargs["performed_by"]) == f"urn:sempkm:user:{expected_user_id}"


class TestAppJwtRejection:
    async def test_forged_app_jwt_returns_401(self, db_session_factory, db_session):
        manifest = _make_manifest("rss-reader")
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        forged = generate_app_token("rss-reader", {}, "wrong-secret")

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/sparql",
                data={"query": "SELECT ?s WHERE { ?s ?p ?o }"},
                headers={"Authorization": f"Bearer {forged}"},
            )

        assert resp.status_code == 401
        assert resp.json()["detail"] == "Invalid or expired API token"

    async def test_expired_app_jwt_returns_401(self, db_session_factory, db_session):
        manifest = _make_manifest("rss-reader")
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        expired = generate_app_token(
            "rss-reader", {}, get_app_secret("rss-reader"), ttl_seconds=-10
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/commands",
                json={"command": "object.create", "params": {"type": "Note"}},
                headers={"Authorization": f"Bearer {expired}"},
            )

        assert resp.status_code == 401
        assert resp.json()["detail"] == "Invalid or expired API token"

    async def test_cross_app_signed_jwt_returns_401(self, db_session_factory, db_session):
        manifest = _make_manifest("rss-reader")
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        # Claims sub=app:rss-reader, but signed with another app's secret
        cross_app = jwt.encode(
            {"sub": "app:rss-reader", "permissions": {}},
            get_app_secret("other-app"),
            algorithm="HS256",
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/sparql",
                data={"query": "SELECT ?s WHERE { ?s ?p ?o }"},
                headers={"Authorization": f"Bearer {cross_app}"},
            )

        assert resp.status_code == 401
        assert resp.json()["detail"] == "Invalid or expired API token"

    async def test_empty_app_id_sub_returns_401(self, db_session_factory, db_session):
        app = _build_api_app(db_session_factory, db_session)
        empty_sub = jwt.encode({"sub": "app:"}, get_app_secret(""), algorithm="HS256")

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/sparql",
                data={"query": "SELECT ?s WHERE { ?s ?p ?o }"},
                headers={"Authorization": f"Bearer {empty_sub}"},
            )

        assert resp.status_code == 401
        assert resp.json()["detail"] == "Invalid or expired API token"

    async def test_stopped_app_returns_401(self, db_session_factory, db_session):
        # app_manager has no active token for rss-reader (stopped/uninstalled)
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({}),
        )
        token = generate_app_token("rss-reader", {}, get_app_secret("rss-reader"))

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/sparql",
                data={"query": "SELECT ?s WHERE { ?s ?p ?o }"},
                headers={"Authorization": f"Bearer {token}"},
            )

        assert resp.status_code == 401
        assert resp.json()["detail"] == "Invalid or expired API token"


class TestAppJwtPermissionsAndRoleEnforcement:
    async def test_missing_sparql_permission_returns_403(
        self, db_session_factory, db_session
    ):
        manifest = _make_manifest("no-sparql", sparql_read=False, commands=["object.create"])
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"no-sparql": manifest}),
        )
        token = generate_app_token(
            "no-sparql", manifest.permissions.model_dump(), get_app_secret("no-sparql")
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/sparql",
                data={"query": "SELECT ?s WHERE { ?s ?p ?o }"},
                headers={"Authorization": f"Bearer {token}"},
            )

        assert resp.status_code == 403
        assert "sparql:read" in resp.json()["detail"]

    async def test_missing_commands_permission_returns_403(
        self, db_session_factory, db_session
    ):
        manifest = _make_manifest("read-only", sparql_read=True, commands=[])
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"read-only": manifest}),
        )
        token = generate_app_token(
            "read-only", manifest.permissions.model_dump(), get_app_secret("read-only")
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            cmd_resp = await client.post(
                "/api/commands",
                json={"command": "object.create", "params": {"type": "Note"}},
                headers={"Authorization": f"Bearer {token}"},
            )
            bulk_resp = await client.post(
                "/api/commands/bulk",
                json={"commands": [], "summary": "x", "source": "read-only"},
                headers={"Authorization": f"Bearer {token}"},
            )

        assert cmd_resp.status_code == 403
        assert "commands:execute" in cmd_resp.json()["detail"]
        assert bulk_resp.status_code == 403
        assert "commands:execute" in bulk_resp.json()["detail"]

    async def test_member_sparql_graph_clause_rejected_403(
        self, db_session_factory, db_session
    ):
        manifest = _make_manifest("rss-reader", sparql_read=True, commands=["object.create"])
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        token = generate_app_token(
            "rss-reader", manifest.permissions.model_dump(), get_app_secret("rss-reader")
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            graph_resp = await client.post(
                "/api/sparql",
                data={
                    "query": "SELECT ?s WHERE { GRAPH <urn:sempkm:app:other:state> { ?s ?p ?o } }"
                },
                headers={"Authorization": f"Bearer {token}"},
            )
            all_graphs_resp = await client.post(
                "/api/sparql",
                data={"query": "SELECT ?s WHERE { ?s ?p ?o }", "all_graphs": "true"},
                headers={"Authorization": f"Bearer {token}"},
            )

        assert graph_resp.status_code == 403
        assert all_graphs_resp.status_code == 403

    @pytest.mark.parametrize(
        "query",
        [
            "SELECT ?s ?p ?o FROM<urn:sempkm:queries> WHERE { ?s ?p ?o } LIMIT 5",
            "SELECT ?s WHERE { GRAPH<urn:sempkm:events> { ?s ?p ?o } }",
            "SELECT ?s WHERE { GRAPH?g { ?s ?p ?o } }",
            "SELECT ?s WHERE { GRAPH{ ?s ?p ?o } }",
            "SELECT ?s WHERE { SERVICE<http://example.org/sparql> { ?s ?p ?o } }",
        ],
    )
    async def test_member_sparql_non_whitespace_bypass_rejected_403(
        self, db_session_factory, db_session, query
    ):
        manifest = _make_manifest("rss-reader", sparql_read=True, commands=["object.create"])
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        token = generate_app_token(
            "rss-reader", manifest.permissions.model_dump(), get_app_secret("rss-reader")
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/sparql",
                data={"query": query},
                headers={"Authorization": f"Bearer {token}"},
            )

        assert resp.status_code == 403

    async def test_member_sparql_legitimate_iris_and_strings_allowed_200(
        self, db_session_factory, db_session
    ):
        manifest = _make_manifest("rss-reader", sparql_read=True, commands=["object.create"])
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        token = generate_app_token(
            "rss-reader", manifest.permissions.model_dump(), get_app_secret("rss-reader")
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp1 = await client.post(
                "/api/sparql",
                data={"query": "SELECT ?s WHERE { ?s ?p <urn:sempkm:graph:foo> }"},
                headers={"Authorization": f"Bearer {token}"},
            )
            resp2 = await client.post(
                "/api/sparql",
                data={
                    "query": (
                        'SELECT ?s WHERE { ?s <https://example.org/service?a=1> '
                        '"FROM<urn:sempkm:queries>" }'
                    )
                },
                headers={"Authorization": f"Bearer {token}"},
            )

        assert resp1.status_code == 200
        assert resp2.status_code == 200

    @pytest.mark.parametrize(
        "query",
        [
            r"SELECT ?s ?p ?o FR\u004FM <urn:sempkm:queries> WH\u0045RE { ?s ?p ?o } LIMIT 3",
            r"SELECT ?s ?p ?o \U00000046ROM <urn:sempkm:queries> WH\u0045RE { ?s ?p ?o } LIMIT 3",
            r"SELECT DISTINCT ?g WH\u0045RE { GR\u0041PH ?g { ?s ?p ?o } } LIMIT 5",
            r"SELECT ?s WH\u0045RE { SE\u0052VICE <http://127.0.0.1:9999/sparql> { ?s ?p ?o } } LIMIT 1",
            r'SELECT ?s ?p ?o ("x\u0022 AS ?x) FROM <urn:sempkm:queries> WHERE { ?s ?p ?o } # " )',
            "SELECT ?s ?p ?o # comment \r FROM <urn:sempkm:queries> \r WHERE { ?s ?p ?o } LIMIT 3",
            r"SELECT ?s ?p ?o # comment \u000D FROM <urn:sempkm:queries> \u000D WHERE { ?s ?p ?o } LIMIT 3",
            r"SELECT DISTINCT ?g # comment \u000D WHERE { GRAPH ?g { ?s ?p ?o } } LIMIT 5",
            r"SELECT ?s # c\u000D WHERE { SERVICE <http://127.0.0.1:9999/sparql> { ?s ?p ?o } } LIMIT 1",
        ],
    )
    async def test_member_sparql_unicode_escape_bypass_rejected_403(
        self, db_session_factory, db_session, query
    ):
        manifest = _make_manifest("rss-reader", sparql_read=True, commands=["object.create"])
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        token = generate_app_token(
            "rss-reader", manifest.permissions.model_dump(), get_app_secret("rss-reader")
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            post_resp = await client.post(
                "/api/sparql",
                data={"query": query},
                headers={"Authorization": f"Bearer {token}"},
            )
            get_resp = await client.get(
                "/api/sparql",
                params={"query": query},
                headers={"Authorization": f"Bearer {token}"},
            )

        assert post_resp.status_code == 403
        assert get_resp.status_code == 403

    @pytest.mark.parametrize(
        ("query", "preserved_fragment"),
        [
            (
                r"SELECT ?s ?p ?o \u005Cu0046ROM <urn:sempkm:queries> WHERE { ?s ?p ?o } LIMIT 3",
                r"\u005Cu0046ROM",
            ),
            (
                r"SELECT ?s ?p ?o \u005CU00000046ROM <urn:sempkm:queries> WHERE { ?s ?p ?o } LIMIT 3",
                r"\u005CU00000046ROM",
            ),
            (
                r"SELECT DISTINCT ?g { \u005Cu0047RAPH ?g { ?s ?p ?o } } LIMIT 5",
                r"\u005Cu0047RAPH",
            ),
            (
                r"SELECT ?s WHERE { \u005Cu0053ERVICE <http://127.0.0.1:9999/sparql> { ?s ?p ?o } } LIMIT 1",
                r"\u005Cu0053ERVICE",
            ),
        ],
    )
    async def test_member_sparql_double_decode_escapes_preserved_not_decoded(
        self, db_session_factory, db_session, query, preserved_fragment
    ):
        manifest = _make_manifest("rss-reader", sparql_read=True, commands=["object.create"])
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        token = generate_app_token(
            "rss-reader", manifest.permissions.model_dump(), get_app_secret("rss-reader")
        )
        mock_triplestore = app.dependency_overrides[get_triplestore_client]()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/sparql",
                data={"query": query},
                headers={"Authorization": f"Bearer {token}"},
            )

        assert resp.status_code == 200
        sent_query = mock_triplestore.query.call_args.args[0]
        assert preserved_fragment in sent_query
        assert "FROM <urn:sempkm:current>" in sent_query
        assert "FROM <urn:sempkm:queries>" not in sent_query
        assert "GRAPH ?g" not in sent_query
        assert "SERVICE <http://127.0.0.1:9999/sparql>" not in sent_query

    @pytest.mark.parametrize(
        "query",
        [
            "SELECT ?s ?p ?o { ?s a <urn:sempkm:Event> . ?s ?p ?o } LIMIT 3",
            "ASK { ?s a <urn:sempkm:Event> }",
            "CONSTRUCT { ?s ?p ?o } { ?s ?p ?o }",
            "DESCRIBE ?s { ?s ?p ?o }",
            "DESCRIBE <urn:example:thing> LIMIT 1",
        ],
    )
    async def test_member_sparql_omitted_where_always_scoped_to_current_graph(
        self, db_session_factory, db_session, query
    ):
        manifest = _make_manifest("rss-reader", sparql_read=True, commands=["object.create"])
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        token = generate_app_token(
            "rss-reader", manifest.permissions.model_dump(), get_app_secret("rss-reader")
        )
        mock_triplestore = app.dependency_overrides[get_triplestore_client]()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            post_resp = await client.post(
                "/api/sparql",
                data={"query": query},
                headers={"Authorization": f"Bearer {token}"},
            )
            get_resp = await client.get(
                "/api/sparql",
                params={"query": query},
                headers={"Authorization": f"Bearer {token}"},
            )

        assert post_resp.status_code == 200
        assert get_resp.status_code == 200
        for call in mock_triplestore.query.call_args_list:
            assert "FROM <urn:sempkm:current>" in call.args[0]

    async def test_member_sparql_unrecognized_or_breakout_query_rejected_400(
        self, db_session_factory, db_session
    ):
        manifest = _make_manifest("rss-reader", sparql_read=True, commands=["object.create"])
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        token = generate_app_token(
            "rss-reader", manifest.permissions.model_dump(), get_app_secret("rss-reader")
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for bad_q in (
                r'SELECT ?s ?p ?o ("x\u005Cu0022 AS ?x) \u005Cu0046ROM <urn:sempkm:queries> WHERE { ?s ?p ?o } # ")',
                "INSERT DATA { <urn:a> <urn:b> <urn:c> }",
            ):
                resp = await client.post(
                    "/api/sparql",
                    data={"query": bad_q},
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert resp.status_code == 400

    async def test_member_sparql_hyphenated_prefixed_names_and_escaped_where_allowed(
        self, db_session_factory, db_session
    ):
        manifest = _make_manifest("rss-reader", sparql_read=True, commands=["object.create"])
        app = _build_api_app(
            db_session_factory,
            db_session,
            app_manager=_make_app_manager({"rss-reader": manifest}),
        )
        token = generate_app_token(
            "rss-reader", manifest.permissions.model_dump(), get_app_secret("rss-reader")
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for q in (
                "PREFIX ex: <http://example.org/> SELECT ?s WHERE { ?s ex:my-graph ?o } LIMIT 1",
                "PREFIX ex: <http://example.org/> SELECT ?s WHERE { ?s ex:copied-from ?o } LIMIT 1",
                "PREFIX ex: <http://example.org/> SELECT ?s WHERE { ?s ex:web-service ?o } LIMIT 1",
                r"SELECT ?s WH\u0045RE { ?s ?p ?o } LIMIT 1",
            ):
                resp = await client.get(
                    "/api/sparql",
                    params={"query": q},
                    headers={"Authorization": f"Bearer {token}"},
                )
                assert resp.status_code == 200

            bad_resp = await client.get(
                "/api/sparql",
                params={"query": r'SELECT ?s WHERE { ?s ?p "\uD800" }'},
                headers={"Authorization": f"Bearer {token}"},
            )
            assert bad_resp.status_code == 400


class TestFallbackAndIsolation:
    async def test_isolated_app_without_app_manager_derives_from_claims_or_defaults(
        self, db_session_factory, db_session
    ):
        # No app_manager on app.state (isolated unit-test FastAPI app)
        app = _build_api_app(db_session_factory, db_session, app_manager=None)

        # Empty permissions -> defaults to {"sparql:read", "commands:execute"}
        default_token = generate_app_token("rss-reader", {}, get_app_secret("rss-reader"))
        # Explicit sparql.read=False, commands=[] -> no scopes -> 403
        restricted_token = generate_app_token(
            "rss-reader",
            {"sparql": {"read": False}, "commands": []},
            get_app_secret("rss-reader"),
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            ok_resp = await client.post(
                "/api/sparql",
                data={"query": "SELECT ?s WHERE { ?s ?p ?o }"},
                headers={"Authorization": f"Bearer {default_token}"},
            )
            denied_resp = await client.post(
                "/api/sparql",
                data={"query": "SELECT ?s WHERE { ?s ?p ?o }"},
                headers={"Authorization": f"Bearer {restricted_token}"},
            )

        assert ok_resp.status_code == 200
        assert denied_resp.status_code == 403

    async def test_non_app_jwt_and_sqlite_token_still_use_auth_service(
        self, db_session_factory, db_session, owner_user, owner_api_token
    ):
        app = _build_api_app(db_session_factory, db_session)
        non_app_jwt = jwt.encode({"sub": "user:123"}, "some-secret", algorithm="HS256")

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            bad_resp = await client.post(
                "/api/sparql",
                data={"query": "SELECT ?s WHERE { ?s ?p ?o }"},
                headers={"Authorization": f"Bearer {non_app_jwt}"},
            )
            good_resp = await client.post(
                "/api/sparql",
                data={"query": "SELECT ?s WHERE { ?s ?p ?o }"},
                headers={"Authorization": f"Bearer {owner_api_token}"},
            )

        assert bad_resp.status_code == 401
        assert good_resp.status_code == 200

    async def test_app_manager_start_embeds_manifest_permissions_in_token(
        self, tmp_path
    ):
        from contextlib import asynccontextmanager
        from app.apps.manager import AppManager
        from app.apps.tokens import validate_app_token

        manifest = _make_manifest(
            "rss-reader", sparql_read=True, commands=["object.create", "object.upsert"]
        )

        @asynccontextmanager
        async def fake_session_factory():
            session = MagicMock()
            session.get = AsyncMock(return_value=None)
            yield session

        manager = AppManager(
            session_factory=fake_session_factory,
            triplestore_client=AsyncMock(),
            apps_dir=tmp_path / "apps",
            data_dir=tmp_path / "data",
            platform_url="http://127.0.0.1:8000",
        )
        manager._registry = MagicMock()
        manager._registry.get_manifest.return_value = manifest

        fake_proc = MagicMock()
        fake_proc.pid = 12345
        fake_proc.stdout = None
        fake_proc.stderr = None

        with (
            patch("app.apps.manager.asyncio.create_subprocess_exec", AsyncMock(return_value=fake_proc)),
            patch.object(manager, "_watch_process", AsyncMock()),
            patch.object(manager, "_wait_for_health", AsyncMock()),
        ):
            await manager.start("rss-reader")

        token = manager.get_token("rss-reader")
        assert token is not None
        claims = validate_app_token(token, get_app_secret("rss-reader"))
        assert claims is not None
        assert claims["permissions"]["sparql"]["read"] is True
        assert claims["permissions"]["commands"] == ["object.create", "object.upsert"]
