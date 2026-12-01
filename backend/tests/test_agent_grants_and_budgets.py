"""Tests for GH #114: agent principals, SHACL-constrained command grants,
atomic SQLite budgets, and dedicated service rate-limit tier.
"""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
import rdflib
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from httpx import ASGITransport, AsyncClient
from rdflib import BNode, Literal, URIRef
from rdflib.namespace import RDF
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.apps.tokens import generate_app_token, get_app_secret
from app.auth.dependencies import generate_agent_token
from app.auth.models import ApiToken, User, UserSession
from app.auth.rate_limit import limiter
from app.auth.service import AuthService
from app.commands.router import reset_idempotency_cache, router as commands_router
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_triplestore_client,
    get_validation_queue,
    get_webhook_service,
)
from app.events.store import reset_sequence_counters
from app.rdf.namespaces import CURRENT_GRAPH
from app.services.ops_log import OperationsLogService
from app.services.prefixes import PrefixRegistry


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
    """In-memory rdflib.Dataset triplestore supporting SPARQL queries and transactions."""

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
        self._txns[txn_url].append(sparql)

    async def commit_transaction(self, txn_url: str) -> None:
        stmts = self._txns.pop(txn_url)
        for sparql in stmts:
            for part in sparql.split(" ;\n"):
                if part.strip():
                    self.dataset.update(part)

    async def rollback_transaction(self, txn_url: str) -> None:
        self._txns.pop(txn_url, None)

    def seed_object_type(
        self, subject_iri: str, class_iri: str, graph_iri: str = CURRENT_GRAPH
    ) -> None:
        graph = self.dataset.graph(URIRef(graph_iri))
        graph.add((URIRef(subject_iri), RDF.type, URIRef(class_iri)))


@pytest.fixture(autouse=True)
def _reset_state():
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
async def owner_user(db_session: AsyncSession) -> User:
    u = User(id=uuid.uuid4(), email="owner@example.com", role="owner")
    db_session.add(u)
    await db_session.commit()
    await db_session.refresh(u)
    return u


@pytest.fixture
async def member_user(db_session: AsyncSession) -> User:
    u = User(id=uuid.uuid4(), email="member@example.com", role="member")
    db_session.add(u)
    await db_session.commit()
    await db_session.refresh(u)
    return u


@pytest.fixture
async def owner_session(db_session: AsyncSession, owner_user: User) -> UserSession:
    s = UserSession(
        token=secrets.token_urlsafe(32),
        user_id=owner_user.id,
        expires_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=7),
    )
    db_session.add(s)
    await db_session.commit()
    return s


@pytest.fixture
async def owner_api_token(db_session: AsyncSession, owner_user: User) -> str:
    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    db_session.add(ApiToken(user_id=owner_user.id, name="owner-tok", token_hash=token_hash))
    await db_session.commit()
    return plaintext


@pytest.fixture
async def member_api_token(db_session: AsyncSession, member_user: User) -> str:
    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    db_session.add(ApiToken(user_id=member_user.id, name="member-tok", token_hash=token_hash))
    await db_session.commit()
    return plaintext


@pytest.fixture
def ts_client() -> InMemoryTriplestoreClient:
    return InMemoryTriplestoreClient()


def _build_app(db_session_factory, db_session, ts_client, *, with_rate_limiter: bool = False):
    app = FastAPI()
    app.state.auth_service = AuthService(db_session_factory)
    app.state.async_session_factory = db_session_factory
    app.state.triplestore_client = ts_client
    app.state.ops_log_service = OperationsLogService(ts_client)
    prefix_registry = PrefixRegistry()
    prefix_registry.register_model_prefixes({"bpkm": "urn:sempkm:model:basic-pkm:"})
    app.state.prefix_registry = prefix_registry

    vq = AsyncMock()
    vq.enqueue = AsyncMock()
    app.state.validation_queue = vq
    wh = AsyncMock()
    wh.dispatch = AsyncMock()
    app.state.webhook_service = wh

    if with_rate_limiter:
        app.state.limiter = limiter
        app.add_middleware(SlowAPIMiddleware)

        def _rl_handler(request: Request, exc: RateLimitExceeded):
            resp = JSONResponse({"error": f"Rate limit exceeded: {exc.detail}"}, status_code=429)
            resp.headers["Retry-After"] = "60"
            return resp

        app.add_exception_handler(RateLimitExceeded, _rl_handler)

    app.include_router(commands_router)

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_triplestore_client] = lambda: ts_client
    app.dependency_overrides[get_validation_queue] = lambda: vq
    app.dependency_overrides[get_webhook_service] = lambda: wh
    return app


@pytest.fixture
def grants_app(db_session_factory, db_session, ts_client):
    return _build_app(db_session_factory, db_session, ts_client)


class TestPrincipalAndGrantManagementAPI:
    async def test_owner_crud_principals_and_grants(
        self, grants_app, owner_session, member_api_token
    ):
        async with AsyncClient(
            transport=ASGITransport(app=grants_app), base_url="http://test"
        ) as client:
            # Member cannot create agent principal
            deny = await client.post(
                "/api/commands/grants/principals",
                json={"agent_iri": "urn:sempkm:agent:denied", "name": "Denied"},
                headers={"Authorization": f"Bearer {member_api_token}"},
            )
            assert deny.status_code == 403

            # Owner creates agent principal
            p_resp = await client.post(
                "/api/commands/grants/principals",
                json={
                    "agent_iri": "urn:sempkm:agent:triage",
                    "name": "Triage Bot",
                    "principal_type": "agent",
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert p_resp.status_code == 201, p_resp.text
            p_data = p_resp.json()
            assert p_data["agent_iri"] == "urn:sempkm:agent:triage"
            assert p_data["token"].startswith("spkm_agent_")
            agent_token = p_data["token"]

            # Listing never leaks token_hash or token
            list_resp = await client.get(
                "/api/commands/grants/principals",
                cookies={"sempkm_session": owner_session.token},
            )
            assert list_resp.status_code == 200
            assert len(list_resp.json()) == 1
            assert "token" not in list_resp.json()[0]
            assert "token_hash" not in list_resp.json()[0]

            # Owner creates SHACL-constrained grant
            g_resp = await client.post(
                "/api/commands/grants",
                json={
                    "agent_iri": "urn:sempkm:agent:triage",
                    "name": "Task Triage Grant",
                    "allowed_commands": ["object.create", "object.patch"],
                    "allowed_target_classes": ["bpkm:Task"],
                    "permitted_predicates": ["dcterms:title", "bpkm:taskStatus"],
                    "effect_class": "reversible",
                    "max_budget": 5,
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert g_resp.status_code == 201, g_resp.text
            g_data = g_resp.json()
            assert g_data["remaining_budget"] == 5
            assert "sh:NodeShape" in g_data["shacl_shape_turtle"]
            assert "urn:sempkm:model:basic-pkm:Task" in g_data["allowed_target_classes"]

            # Agent principal CANNOT manufacture or widen grants
            escalate = await client.post(
                "/api/commands/grants",
                json={
                    "agent_iri": "urn:sempkm:agent:triage",
                    "allowed_commands": ["*"],
                },
                headers={"Authorization": f"Bearer {agent_token}"},
            )
            assert escalate.status_code == 403

            # Owner can top-up budget & revoke grant
            patch_resp = await client.patch(
                f"/api/commands/grants/{g_data['id']}",
                json={"remaining_budget": 10},
                cookies={"sempkm_session": owner_session.token},
            )
            assert patch_resp.status_code == 200
            assert patch_resp.json()["remaining_budget"] == 10

            del_resp = await client.delete(
                f"/api/commands/grants/{g_data['id']}",
                cookies={"sempkm_session": owner_session.token},
            )
            assert del_resp.status_code == 200
            assert del_resp.json()["revoked"] is True


class TestGrantConstraintEnforcement:
    async def _setup_agent(self, client: AsyncClient, owner_session: UserSession, grant_body: dict) -> tuple[str, dict]:
        slug = uuid.uuid4().hex[:8]
        p_resp = await client.post(
            "/api/commands/grants/principals",
            json={
                "agent_iri": f"urn:sempkm:agent:bot-{slug}",
                "name": f"Bot {slug}",
            },
            cookies={"sempkm_session": owner_session.token},
        )
        assert p_resp.status_code == 201
        agent_token = p_resp.json()["token"]
        agent_iri = p_resp.json()["agent_iri"]

        g_resp = await client.post(
            "/api/commands/grants",
            json={"agent_iri": agent_iri, **grant_body},
            cookies={"sempkm_session": owner_session.token},
        )
        assert g_resp.status_code == 201, g_resp.text
        return agent_token, g_resp.json()

    async def test_command_type_target_graph_class_predicate_checks(
        self, grants_app, owner_session, ts_client
    ):
        ts_client.seed_object_type(
            "https://example.org/data/Task/t1",
            "urn:sempkm:model:basic-pkm:Task",
        )
        ts_client.seed_object_type(
            "https://example.org/data/Note/n1",
            "urn:sempkm:model:basic-pkm:Note",
        )

        async with AsyncClient(
            transport=ASGITransport(app=grants_app), base_url="http://test"
        ) as client:
            agent_token, _ = await self._setup_agent(
                client,
                owner_session,
                {
                    "allowed_commands": ["object.create", "object.patch"],
                    "target_graph": CURRENT_GRAPH,
                    "allowed_target_classes": ["urn:sempkm:model:basic-pkm:Task"],
                    "permitted_predicates": [
                        "http://purl.org/dc/terms/title",
                        "urn:sempkm:model:basic-pkm:taskStatus",
                    ],
                    "effect_class": "reversible",
                    "max_budget": 10,
                },
            )
            hdrs = {"Authorization": f"Bearer {agent_token}"}

            # 1. Valid object.create passes
            ok_create = await client.post(
                "/api/commands",
                json={
                    "command": "object.create",
                    "params": {
                        "type": "urn:sempkm:model:basic-pkm:Task",
                        "properties": {"dcterms:title": "Triage inbox"},
                    },
                },
                headers=hdrs,
            )
            assert ok_create.status_code == 200, ok_create.text
            assert ok_create.headers.get("X-SemPKM-Remaining-Budget") == "9"

            # 2. Valid object.patch on existing Task passes (SPARQL class check)
            ok_patch = await client.post(
                "/api/commands",
                json={
                    "command": "object.patch",
                    "params": {
                        "iri": "https://example.org/data/Task/t1",
                        "properties": {"urn:sempkm:model:basic-pkm:taskStatus": "done"},
                    },
                },
                headers=hdrs,
            )
            assert ok_patch.status_code == 200, ok_patch.text
            assert ok_patch.headers.get("X-SemPKM-Remaining-Budget") == "8"

            # 3. Disallowed command type -> 403
            bad_cmd = await client.post(
                "/api/commands",
                json={
                    "command": "body.set",
                    "params": {"iri": "https://example.org/data/Task/t1", "body": "hi"},
                },
                headers=hdrs,
            )
            assert bad_cmd.status_code == 403
            assert any(v["constraint"] == "command_type" for v in bad_cmd.json()["violations"])

            # 4. Disallowed target_graph -> 403
            bad_graph = await client.post(
                "/api/commands",
                json={
                    "command": "object.create",
                    "target_graph": "urn:sempkm:shared:team",
                    "params": {
                        "type": "urn:sempkm:model:basic-pkm:Task",
                        "properties": {"dcterms:title": "Shared leak"},
                    },
                },
                headers=hdrs,
            )
            assert bad_graph.status_code == 403
            assert any(v["constraint"] == "target_graph" for v in bad_graph.json()["violations"])

            # 5. Disallowed RDF target class on existing Note -> 403 (SPARQL check)
            bad_class = await client.post(
                "/api/commands",
                json={
                    "command": "object.patch",
                    "params": {
                        "iri": "https://example.org/data/Note/n1",
                        "properties": {"dcterms:title": "Mutate note"},
                    },
                },
                headers=hdrs,
            )
            assert bad_class.status_code == 403
            assert any(v["constraint"] == "target_class" for v in bad_class.json()["violations"])

            # 6. Disallowed predicate -> 403
            bad_pred = await client.post(
                "/api/commands",
                json={
                    "command": "object.patch",
                    "params": {
                        "iri": "https://example.org/data/Task/t1",
                        "properties": {"rdfs:comment": "Unpermitted predicate"},
                    },
                },
                headers=hdrs,
            )
            assert bad_pred.status_code == 403
            assert any(v["constraint"] == "permitted_predicates" for v in bad_pred.json()["violations"])

            # Failed 403 requests must NOT have consumed budget (still 8)
            g_list = await client.get(
                "/api/commands/grants",
                cookies={"sempkm_session": owner_session.token},
            )
            assert g_list.json()[0]["remaining_budget"] == 8

    async def test_shacl_turtle_constraints_and_reversible_effect_class(
        self, grants_app, owner_session
    ):
        shacl_turtle = """
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix sempkm: <urn:sempkm:> .
@prefix dcterms: <http://purl.org/dc/terms/> .
@prefix bpkm: <urn:sempkm:model:basic-pkm:> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

<urn:sempkm:grant:shape1> a sh:NodeShape ;
    sh:targetClass bpkm:Task ;
    sempkm:allowedCommand "object.create", "object.upsert" ;
    sempkm:effectClass "reversible" ;
    sh:property [
        sh:path dcterms:title ;
        sh:datatype xsd:string ;
    ] ;
    sh:property [
        sh:path bpkm:priority ;
        sh:in ( "low" "medium" "high" ) ;
    ] ;
    sh:property [
        sh:path bpkm:effortPoints ;
        sh:datatype xsd:integer ;
    ] .
"""
        async with AsyncClient(
            transport=ASGITransport(app=grants_app), base_url="http://test"
        ) as client:
            agent_token, _ = await self._setup_agent(
                client,
                owner_session,
                {"shacl_shape_turtle": shacl_turtle},
            )
            hdrs = {"Authorization": f"Bearer {agent_token}"}

            # sh:in violation ("critical" not in low/medium/high) -> 403
            bad_in = await client.post(
                "/api/commands",
                json={
                    "command": "object.create",
                    "params": {
                        "type": "urn:sempkm:model:basic-pkm:Task",
                        "properties": {
                            "dcterms:title": "T",
                            "urn:sempkm:model:basic-pkm:priority": "critical",
                        },
                    },
                },
                headers=hdrs,
            )
            assert bad_in.status_code == 403
            assert any(v["constraint"] == "shacl_in" for v in bad_in.json()["violations"])

            # sh:datatype xsd:integer violation -> 403
            bad_dt = await client.post(
                "/api/commands",
                json={
                    "command": "object.create",
                    "params": {
                        "type": "urn:sempkm:model:basic-pkm:Task",
                        "properties": {
                            "dcterms:title": "T",
                            "urn:sempkm:model:basic-pkm:effortPoints": "not-an-int",
                        },
                    },
                },
                headers=hdrs,
            )
            assert bad_dt.status_code == 403
            assert any(v["constraint"] == "shacl_datatype" for v in bad_dt.json()["violations"])

            # Reversible-only effect class rejects object.upsert and /api/commands/bulk
            bad_upsert = await client.post(
                "/api/commands",
                json={
                    "command": "object.upsert",
                    "params": {
                        "iri": "https://example.org/data/Task/u1",
                        "type": "urn:sempkm:model:basic-pkm:Task",
                        "properties": {"dcterms:title": "Upsert"},
                    },
                },
                headers=hdrs,
            )
            assert bad_upsert.status_code == 403
            assert any(v["constraint"] == "effect_class" for v in bad_upsert.json()["violations"])

            bad_bulk = await client.post(
                "/api/commands/bulk",
                json={
                    "summary": "bulk",
                    "source": "agent",
                    "commands": [
                        {
                            "command": "object.create",
                            "params": {
                                "type": "urn:sempkm:model:basic-pkm:Task",
                                "properties": {"dcterms:title": "Bulk Task"},
                            },
                        }
                    ],
                },
                headers=hdrs,
            )
            assert bad_bulk.status_code == 403
            assert any(v["constraint"] == "effect_class" for v in bad_bulk.json()["violations"])

            # Valid command satisfying all SHACL constraints -> 200
            ok = await client.post(
                "/api/commands",
                json={
                    "command": "object.create",
                    "params": {
                        "type": "urn:sempkm:model:basic-pkm:Task",
                        "properties": {
                            "dcterms:title": "Valid SHACL Task",
                            "urn:sempkm:model:basic-pkm:priority": "high",
                            "urn:sempkm:model:basic-pkm:effortPoints": 3,
                        },
                    },
                },
                headers=hdrs,
            )
            assert ok.status_code == 200, ok.text

    async def test_expiry_and_delegator_mismatch_rejected_403(
        self, grants_app, owner_session, owner_user
    ):
        async with AsyncClient(
            transport=ASGITransport(app=grants_app), base_url="http://test"
        ) as client:
            expired_at = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
            tok_exp, _ = await self._setup_agent(
                client,
                owner_session,
                {
                    "allowed_commands": ["object.create"],
                    "expires_at": expired_at,
                },
            )
            r_exp = await client.post(
                "/api/commands",
                json={"command": "object.create", "params": {"type": "Note", "properties": {}}},
                headers={"Authorization": f"Bearer {tok_exp}"},
            )
            assert r_exp.status_code == 403
            assert any(v["constraint"] == "expiry" for v in r_exp.json()["violations"])

            # Delegator mismatch via signed agent JWT claiming a different delegator
            p_resp = await client.post(
                "/api/commands/grants/principals",
                json={"agent_iri": "urn:sempkm:agent:jwt-bot", "name": "JWT Bot"},
                cookies={"sempkm_session": owner_session.token},
            )
            assert p_resp.status_code == 201
            await client.post(
                "/api/commands/grants",
                json={
                    "agent_iri": "urn:sempkm:agent:jwt-bot",
                    "delegator_user_iri": f"urn:sempkm:user:{owner_user.id}",
                    "allowed_commands": ["object.create"],
                },
                cookies={"sempkm_session": owner_session.token},
            )
            wrong_delegator_jwt = generate_agent_token(
                "jwt-bot", delegator="urn:sempkm:user:other-user-999"
            )
            r_del = await client.post(
                "/api/commands",
                json={"command": "object.create", "params": {"type": "Note", "properties": {}}},
                headers={"Authorization": f"Bearer {wrong_delegator_jwt}"},
            )
            assert r_del.status_code == 403
            assert any(v["constraint"] == "delegator" for v in r_del.json()["violations"])

    async def test_budget_exhaustion_concurrency_idempotency_and_restart_persistence(
        self, tmp_path, ts_client
    ):
        # File-backed SQLite DB to verify budget survives engine/session restart
        db_file = tmp_path / "grants_restart.db"
        db_url = f"sqlite+aiosqlite:///{db_file}"
        engine1 = create_async_engine(db_url, echo=False)
        async with engine1.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        factory1 = async_sessionmaker(engine1, expire_on_commit=False)

        async with factory1() as s1:
            owner = User(id=uuid.uuid4(), email="persist@example.com", role="owner")
            s1.add(owner)
            sess = UserSession(
                token=secrets.token_urlsafe(32),
                user_id=owner.id,
                expires_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=7),
            )
            s1.add(sess)
            await s1.commit()

            app1 = _build_app(factory1, s1, ts_client)
            async with AsyncClient(
                transport=ASGITransport(app=app1), base_url="http://test"
            ) as client1:
                p_resp = await client1.post(
                    "/api/commands/grants/principals",
                    json={"agent_iri": "urn:sempkm:agent:budget-bot", "name": "Budget Bot"},
                    cookies={"sempkm_session": sess.token},
                )
                agent_token = p_resp.json()["token"]
                g_resp = await client1.post(
                    "/api/commands/grants",
                    json={
                        "agent_iri": "urn:sempkm:agent:budget-bot",
                        "allowed_commands": ["object.create"],
                        "max_budget": 2,
                    },
                    cookies={"sempkm_session": sess.token},
                )
                grant_id = g_resp.json()["id"]

                # Consume 1 of 2 budget before simulated restart
                r1 = await client1.post(
                    "/api/commands",
                    json={
                        "command": "object.create",
                        "params": {"type": "Note", "slug": "b1", "properties": {}},
                    },
                    headers={
                        "Authorization": f"Bearer {agent_token}",
                        "Idempotency-Key": "budget-key-1",
                    },
                )
                assert r1.status_code == 200
                assert r1.headers.get("X-SemPKM-Remaining-Budget") == "1"

        await engine1.dispose()

        # Simulate process restart with a brand-new engine & session factory
        engine2 = create_async_engine(db_url, echo=False)
        factory2 = async_sessionmaker(engine2, expire_on_commit=False)
        async with factory2() as s2:
            app2 = _build_app(factory2, s2, ts_client)
            async with AsyncClient(
                transport=ASGITransport(app=app2), base_url="http://test"
            ) as client2:
                # Verify remaining_budget == 1 survived restart
                g_check = await client2.get(
                    f"/api/commands/grants/{grant_id}",
                    cookies={"sempkm_session": sess.token},
                )
                assert g_check.status_code == 200
                assert g_check.json()["remaining_budget"] == 1

                # Fire 5 concurrent commands against remaining_budget=1 -> exactly 1 wins!
                async def _fire(idx: int):
                    return await client2.post(
                        "/api/commands",
                        json={
                            "command": "object.create",
                            "params": {"type": "Note", "slug": f"conc-{idx}", "properties": {}},
                        },
                        headers={"Authorization": f"Bearer {agent_token}"},
                    )

                responses = await asyncio.gather(*(_fire(i) for i in range(5)))
                codes = sorted(r.status_code for r in responses)
                assert codes == [200, 403, 403, 403, 403]

                # Idempotent replay of first command STILL succeeds even at remaining_budget=0
                replay = await client2.post(
                    "/api/commands",
                    json={
                        "command": "object.create",
                        "params": {"type": "Note", "slug": "b1", "properties": {}},
                    },
                    headers={
                        "Authorization": f"Bearer {agent_token}",
                        "Idempotency-Key": "budget-key-1",
                    },
                )
                assert replay.status_code == 200
                assert replay.json()["idempotent_replay"] is True

        await engine2.dispose()

    async def test_human_session_and_api_token_backward_compatible_and_app_jwt_enforced(
        self, grants_app, owner_session, owner_api_token
    ):
        async with AsyncClient(
            transport=ASGITransport(app=grants_app), base_url="http://test"
        ) as client:
            # Human session works with no grant
            r_sess = await client.post(
                "/api/commands",
                json={
                    "command": "object.create",
                    "params": {"type": "Note", "slug": "human-s", "properties": {}},
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert r_sess.status_code == 200

            # Personal human API token works with no grant
            r_tok = await client.post(
                "/api/commands",
                json={
                    "command": "object.create",
                    "params": {"type": "Note", "slug": "human-t", "properties": {}},
                },
                headers={"Authorization": f"Bearer {owner_api_token}"},
            )
            assert r_tok.status_code == 200

            # App JWT server-side manifest command allowlist rejects unpermitted command
            app_tok = generate_app_token(
                "rss-reader",
                {"sparql": {"read": True}, "commands": ["object.create"]},
                get_app_secret("rss-reader"),
            )
            r_app_bad = await client.post(
                "/api/commands",
                json={
                    "command": "object.patch",
                    "params": {"iri": "https://example.org/data/Note/1", "properties": {"dcterms:title": "x"}},
                },
                headers={"Authorization": f"Bearer {app_tok}"},
            )
            assert r_app_bad.status_code == 403
            assert any(v["constraint"] == "command_type" for v in r_app_bad.json()["violations"])


class TestServiceRateLimitTier:
    @pytest.fixture(autouse=True)
    def enable_and_reset_limiter(self):
        original = limiter.enabled
        limiter.enabled = True
        limiter.reset()
        yield
        limiter.reset()
        limiter.enabled = original

    async def test_agent_principal_uses_configurable_service_rate_limit_tier(
        self, db_session_factory, db_session, ts_client, owner_session, owner_api_token, monkeypatch
    ):
        monkeypatch.setenv("SEMPKM_SERVICE_RATE_LIMIT", "25/minute")
        app = _build_app(db_session_factory, db_session, ts_client, with_rate_limiter=True)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            p_resp = await client.post(
                "/api/commands/grants/principals",
                json={"agent_iri": "urn:sempkm:agent:rl-bot", "name": "Rate Bot"},
                cookies={"sempkm_session": owner_session.token},
            )
            agent_token = p_resp.json()["token"]
            await client.post(
                "/api/commands/grants",
                json={
                    "agent_iri": "urn:sempkm:agent:rl-bot",
                    "allowed_commands": ["object.create"],
                    "max_budget": 100,
                },
                cookies={"sempkm_session": owner_session.token},
            )

            # Service tier allows >20/minute (human API limit) up to configured 25/minute
            for i in range(25):
                resp = await client.post(
                    "/api/commands",
                    json={
                        "command": "object.create",
                        "params": {"type": "Note", "slug": f"rl-{i}", "properties": {}},
                    },
                    headers={"Authorization": f"Bearer {agent_token}"},
                )
                assert resp.status_code == 200, f"Service req {i + 1} failed: {resp.text}"

            resp_26 = await client.post(
                "/api/commands",
                json={
                    "command": "object.create",
                    "params": {"type": "Note", "slug": "rl-26", "properties": {}},
                },
                headers={"Authorization": f"Bearer {agent_token}"},
            )
            assert resp_26.status_code == 429

            # Personal human API token bucket is isolated and still capped at 20/minute
            for i in range(20):
                r_human = await client.post(
                    "/api/commands",
                    json={
                        "command": "object.create",
                        "params": {"type": "Note", "slug": f"hrl-{i}", "properties": {}},
                    },
                    headers={"Authorization": f"Bearer {owner_api_token}"},
                )
                assert r_human.status_code == 200

            r_human_21 = await client.post(
                "/api/commands",
                json={
                    "command": "object.create",
                    "params": {"type": "Note", "slug": "hrl-21", "properties": {}},
                },
                headers={"Authorization": f"Bearer {owner_api_token}"},
            )
            assert r_human_21.status_code == 429
