"""Tests for GH #116: immutable command approvals & recorded LLMActivity layer.

Uses an in-memory ``rdflib.Dataset`` triplestore and in-memory SQLite async
database (plus Alembic ``029`` upgrade/downgrade verification on a temp file)
so all SPARQL precondition checks, EventStore commits, PROV-O ops-log writes,
SQLite persistence, and FastAPI routes run end-to-end without mocks on the
persistence/SPARQL layers.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock

import pytest
import rdflib
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from rdflib import BNode, Literal, URIRef
from rdflib.namespace import RDF
from sqlalchemy import inspect, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.ai.activity import (
    LLMActivity,
    LLMActivityService,
    redact_sensitive_text,
    validate_json_schema,
)
from app.api.ai import ai_router
from app.auth.models import ApiToken, User, UserSession
from app.commands.approvals import (
    CommandApproval,
    compute_canonical_payload_hash,
)
from app.commands.router import reset_idempotency_cache, router as commands_router
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_triplestore_client,
    get_validation_queue,
    get_webhook_service,
)
from app.events.store import reset_sequence_counters
from app.rdf.namespaces import CURRENT_GRAPH, OPS_LOG_GRAPH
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
    """In-memory rdflib.Dataset triplestore supporting SPARQL queries & transactions."""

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

    def seed_object(
        self,
        subject_iri: str,
        class_iri: str,
        properties: dict[str, str] | None = None,
        graph_iri: str = CURRENT_GRAPH,
    ) -> None:
        g = self.dataset.graph(URIRef(graph_iri))
        subj = URIRef(subject_iri)
        g.add((subj, RDF.type, URIRef(class_iri)))
        for pred, val in (properties or {}).items():
            g.add((subj, URIRef(pred), Literal(val)))


@pytest.fixture(autouse=True)
def _reset_globals():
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
async def member_session(db_session: AsyncSession, member_user: User) -> UserSession:
    s = UserSession(
        token=secrets.token_urlsafe(32),
        user_id=member_user.id,
        expires_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=7),
    )
    db_session.add(s)
    await db_session.commit()
    return s


@pytest.fixture
async def second_member_session(db_session: AsyncSession) -> UserSession:
    u = User(id=uuid.uuid4(), email="member2@example.com", role="member")
    db_session.add(u)
    await db_session.commit()
    await db_session.refresh(u)
    s = UserSession(
        token=secrets.token_urlsafe(32),
        user_id=u.id,
        expires_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(days=7),
    )
    db_session.add(s)
    await db_session.commit()
    return s


@pytest.fixture
async def owner_api_token(db_session: AsyncSession, owner_user: User) -> str:
    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    db_session.add(
        ApiToken(user_id=owner_user.id, name="owner-tok", token_hash=token_hash)
    )
    await db_session.commit()
    return plaintext


@pytest.fixture
def ts_client() -> InMemoryTriplestoreClient:
    return InMemoryTriplestoreClient()


def _build_app(
    db_session_factory,
    db_session,
    ts_client,
    *,
    llm_activity_service: LLMActivityService | None = None,
) -> FastAPI:
    from app.auth.service import AuthService

    app = FastAPI()
    app.state.auth_service = AuthService(db_session_factory)
    app.state.async_session_factory = db_session_factory
    app.state.triplestore_client = ts_client
    app.state.ops_log_service = OperationsLogService(ts_client)
    prefix_registry = PrefixRegistry()
    prefix_registry.register_model_prefixes({"bpkm": "urn:sempkm:model:basic-pkm:"})
    app.state.prefix_registry = prefix_registry
    if llm_activity_service is not None:
        app.state.llm_activity_service = llm_activity_service

    vq = AsyncMock()
    vq.enqueue = AsyncMock()
    app.state.validation_queue = vq
    wh = AsyncMock()
    wh.dispatch = AsyncMock()
    app.state.webhook_service = wh

    app.include_router(commands_router)
    app.include_router(ai_router)

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_db
    app.dependency_overrides[get_triplestore_client] = lambda: ts_client
    app.dependency_overrides[get_validation_queue] = lambda: vq
    app.dependency_overrides[get_webhook_service] = lambda: wh
    return app


# ---------------------------------------------------------------------------
# 1. Alembic 029 migration tests
# ---------------------------------------------------------------------------


class TestAlembic029Migration:
    def test_alembic_029_upgrade_and_downgrade(self, tmp_path: Path):
        db_file = tmp_path / "mig029.db"
        backend_dir = Path(__file__).resolve().parent.parent
        cfg = AlembicConfig(str(backend_dir / "alembic.ini"))
        cfg.set_main_option("script_location", str(backend_dir / "migrations"))

        import os

        orig_db_url = os.environ.get("DATABASE_URL")
        # Alembic env.py reads app.config.settings.database_url; patch settings cleanly
        from app.config import settings

        prev_url = settings.database_url
        settings.database_url = f"sqlite+aiosqlite:///{db_file}"
        try:
            alembic_command.upgrade(cfg, "head")

            import sqlite3

            conn = sqlite3.connect(db_file)
            try:
                ver = conn.execute("SELECT version_num FROM alembic_version").fetchone()
                assert ver is not None and ver[0] == "029"

                tables = {
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                assert "command_approvals" in tables
                assert "llm_activities" in tables

                approval_cols = {
                    r[1]
                    for r in conn.execute("PRAGMA table_info(command_approvals)").fetchall()
                }
                for col in (
                    "id",
                    "approval_iri",
                    "payload_json",
                    "payload_hash",
                    "precondition_sequence",
                    "precondition_hash",
                    "behavior_iri",
                    "run_version",
                    "capability_snapshot_json",
                    "requesting_principal",
                    "approving_user_iri",
                    "expires_at",
                    "max_executions",
                    "execution_count",
                    "autonomy_level",
                    "status",
                    "undo_metadata_json",
                ):
                    assert col in approval_cols, f"Missing column {col} in command_approvals"

                llm_cols = {
                    r[1]
                    for r in conn.execute("PRAGMA table_info(llm_activities)").fetchall()
                }
                for col in (
                    "activity_key",
                    "run_id",
                    "model_id",
                    "prompt_hash",
                    "system_hash",
                    "schema_hash",
                    "input_tokens",
                    "output_tokens",
                    "latency_ms",
                    "repair_rounds",
                    "status",
                    "output_json",
                    "prov_activity_iri",
                ):
                    assert col in llm_cols, f"Missing column {col} in llm_activities"
            finally:
                conn.close()

            alembic_command.downgrade(cfg, "028")
            conn = sqlite3.connect(db_file)
            try:
                tables = {
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                assert "command_approvals" not in tables
                assert "llm_activities" not in tables
            finally:
                conn.close()
        finally:
            settings.database_url = prev_url
            if orig_db_url is not None:
                os.environ["DATABASE_URL"] = orig_db_url


# ---------------------------------------------------------------------------
# 2. Approval substrate tests
# ---------------------------------------------------------------------------


class TestCommandApprovals:
    async def test_canonical_payload_hash_is_order_independent(self):
        from app.commands.approvals import parse_approval_commands

        c1 = parse_approval_commands(
            {
                "command": "object.patch",
                "params": {
                    "iri": "https://example.org/data/Task/1",
                    "properties": {"b": "2", "a": "1"},
                },
            }
        )
        c2 = parse_approval_commands(
            [
                {
                    "command": "object.patch",
                    "params": {
                        "iri": "https://example.org/data/Task/1",
                        "properties": {"a": "1", "b": "2"},
                    },
                }
            ]
        )
        assert compute_canonical_payload_hash(c1, None) == compute_canonical_payload_hash(
            c2, None
        )

    async def test_approval_required_lifecycle_and_payload_immutability(
        self, db_session_factory, db_session, ts_client, owner_session
    ):
        task_iri = "https://example.org/data/Task/t1"
        ts_client.seed_object(
            task_iri,
            "urn:sempkm:model:basic-pkm:Task",
            {"http://purl.org/dc/terms/title": "Original Task"},
        )
        app = _build_app(db_session_factory, db_session, ts_client)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # 1. Propose an approval_required patch
            prop_resp = await client.post(
                "/api/commands/approvals",
                json={
                    "commands": [
                        {
                            "command": "object.patch",
                            "params": {
                                "iri": task_iri,
                                "properties": {"bpkm:taskStatus": "done"},
                            },
                        }
                    ],
                    "behavior_iri": "urn:sempkm:behavior:task-triage",
                    "run_id": "run-001",
                    "run_version": "v1.0.0",
                    "autonomy_level": "approval_required",
                    "max_executions": 1,
                    "expires_in_seconds": 3600,
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert prop_resp.status_code == 201, prop_resp.text
            approval = prop_resp.json()
            approval_id = approval["id"]
            assert approval["status"] == "pending"
            assert approval["autonomy_level"] == "approval_required"
            assert approval["behavior_iri"] == "urn:sempkm:behavior:task-triage"
            assert approval["run_version"] == "v1.0.0"
            assert task_iri in approval["target_iris"]
            assert len(approval["payload_hash"]) == 64
            assert len(approval["precondition_hash"]) == 64

            # 2. Executing while pending -> 409 Conflict
            early_exec = await client.post(
                f"/api/commands/approvals/{approval_id}/execute",
                json={},
                cookies={"sempkm_session": owner_session.token},
            )
            assert early_exec.status_code == 409
            assert early_exec.json()["code"] == "approval_required"

            # 3. Approve with wrong expected_payload_hash -> 409 Conflict
            bad_approve = await client.post(
                f"/api/commands/approvals/{approval_id}/approve",
                json={"expected_payload_hash": "0" * 64},
                cookies={"sempkm_session": owner_session.token},
            )
            assert bad_approve.status_code == 409
            assert bad_approve.json()["code"] == "payload_hash_mismatch"

            # 4. Human owner approves with matching hash
            ok_approve = await client.post(
                f"/api/commands/approvals/{approval_id}/approve",
                json={
                    "reason": "Looks good",
                    "expected_payload_hash": approval["payload_hash"],
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert ok_approve.status_code == 200, ok_approve.text
            approved_data = ok_approve.json()
            assert approved_data["status"] == "approved"
            assert approved_data["decision_reason"] == "Looks good"
            assert approved_data["approving_user_iri"] is not None

            # 5. Executing with tampered command payload -> 409 Conflict
            tamper_exec = await client.post(
                f"/api/commands/approvals/{approval_id}/execute",
                json={
                    "commands": [
                        {
                            "command": "object.patch",
                            "params": {
                                "iri": task_iri,
                                "properties": {"bpkm:taskStatus": "cancelled"},
                            },
                        }
                    ]
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert tamper_exec.status_code == 409
            assert tamper_exec.json()["code"] == "payload_hash_mismatch"

            # 6. Execute with exact payload -> 200 OK
            exec_resp = await client.post(
                f"/api/commands/approvals/{approval_id}/execute",
                json={"expected_payload_hash": approval["payload_hash"]},
                cookies={"sempkm_session": owner_session.token},
            )
            assert exec_resp.status_code == 200, exec_resp.text
            exec_data = exec_resp.json()
            assert exec_data["event_iri"].startswith("urn:sempkm:event:")
            assert exec_data["approval"]["status"] == "executed"
            assert exec_data["approval"]["execution_count"] == 1
            assert exec_data["undo_metadata"]["reversible"] is True
            assert exec_data["undo_metadata"]["undo_endpoint"].endswith("/undo")

            # 7. Re-executing after max_executions=1 -> 409 approval_exhausted
            second_exec = await client.post(
                f"/api/commands/approvals/{approval_id}/execute",
                json={},
                cookies={"sempkm_session": owner_session.token},
            )
            assert second_exec.status_code == 409
            assert second_exec.json()["code"] == "approval_exhausted"

    async def test_stale_precondition_rejects_when_target_mutates_and_ignores_unrelated(
        self, db_session_factory, db_session, ts_client, owner_session
    ):
        task_a = "https://example.org/data/Task/a"
        task_b = "https://example.org/data/Task/b"
        ts_client.seed_object(
            task_a,
            "urn:sempkm:model:basic-pkm:Task",
            {"http://purl.org/dc/terms/title": "Task A"},
        )
        ts_client.seed_object(
            task_b,
            "urn:sempkm:model:basic-pkm:Task",
            {"http://purl.org/dc/terms/title": "Task B"},
        )
        app = _build_app(db_session_factory, db_session, ts_client)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Propose patch on Task A
            prop_resp = await client.post(
                "/api/commands/approvals",
                json={
                    "commands": {
                        "command": "object.patch",
                        "params": {
                            "iri": task_a,
                            "properties": {"bpkm:taskStatus": "done"},
                        },
                    },
                    "autonomy_level": "approval_required",
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert prop_resp.status_code == 201
            approval_id = prop_resp.json()["id"]

            # Approve Task A proposal
            app_resp = await client.post(
                f"/api/commands/approvals/{approval_id}/approve",
                json={},
                cookies={"sempkm_session": owner_session.token},
            )
            assert app_resp.status_code == 200

            # Mutate UNRELATED Task B — Task A approval must still execute!
            mut_b = await client.post(
                "/api/commands",
                json={
                    "command": "object.patch",
                    "params": {
                        "iri": task_b,
                        "properties": {"http://purl.org/dc/terms/title": "Task B updated"},
                    },
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert mut_b.status_code == 200

            # Propose a second approval on Task A BEFORE Task A mutates
            prop2 = await client.post(
                "/api/commands/approvals",
                json={
                    "commands": {
                        "command": "object.patch",
                        "params": {
                            "iri": task_a,
                            "properties": {"bpkm:priority": "high"},
                        },
                    },
                    "autonomy_level": "autonomous_reversible",
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert prop2.status_code == 201
            approval2_id = prop2.json()["id"]

            # Execute first approval on Task A (succeeds because Task A itself wasn't mutated)
            exec1 = await client.post(
                f"/api/commands/approvals/{approval_id}/execute",
                json={},
                cookies={"sempkm_session": owner_session.token},
            )
            assert exec1.status_code == 200, exec1.text

            # Now Task A HAS mutated after approval2's precondition_sequence -> 409 stale_precondition
            exec2 = await client.post(
                f"/api/commands/approvals/{approval2_id}/execute",
                json={},
                cookies={"sempkm_session": owner_session.token},
            )
            assert exec2.status_code == 409
            err2 = exec2.json()
            assert err2["code"] == "stale_precondition"
            assert task_a in err2["mutated_iris"]

            # Detail view reflects status == "stale"
            detail2 = await client.get(
                f"/api/commands/approvals/{approval2_id}",
                cookies={"sempkm_session": owner_session.token},
            )
            assert detail2.status_code == 200
            assert detail2.json()["status"] == "stale"

    async def test_autonomous_reversible_and_agent_grant_enforcement(
        self, db_session_factory, db_session, ts_client, owner_session
    ):
        task_iri = "https://example.org/data/Task/auto1"
        ts_client.seed_object(
            task_iri,
            "urn:sempkm:model:basic-pkm:Task",
            {"http://purl.org/dc/terms/title": "Auto Task"},
        )
        app = _build_app(db_session_factory, db_session, ts_client)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Create agent principal + reversible grant
            p_resp = await client.post(
                "/api/commands/grants/principals",
                json={"agent_iri": "urn:sempkm:agent:helper", "name": "Helper Agent"},
                cookies={"sempkm_session": owner_session.token},
            )
            assert p_resp.status_code == 201
            agent_token = p_resp.json()["token"]

            g_resp = await client.post(
                "/api/commands/grants",
                json={
                    "agent_iri": "urn:sempkm:agent:helper",
                    "name": "Reversible Task Patch",
                    "allowed_commands": ["object.patch"],
                    "allowed_target_classes": ["bpkm:Task"],
                    "permitted_predicates": ["bpkm:taskStatus"],
                    "effect_class": "reversible",
                    "max_budget": 3,
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert g_resp.status_code == 201

            # Non-reversible command under autonomous_reversible -> 400
            bad_auto = await client.post(
                "/api/commands/approvals",
                json={
                    "commands": {
                        "command": "object.upsert",
                        "params": {"iri": task_iri, "type": "bpkm:Task"},
                    },
                    "autonomy_level": "autonomous_reversible",
                },
                headers={"Authorization": f"Bearer {agent_token}"},
            )
            assert bad_auto.status_code == 400

            # Valid autonomous_reversible proposal by agent
            prop_resp = await client.post(
                "/api/commands/approvals",
                json={
                    "commands": {
                        "command": "object.patch",
                        "params": {
                            "iri": task_iri,
                            "properties": {"bpkm:taskStatus": "in-progress"},
                        },
                    },
                    "behavior_iri": "urn:sempkm:behavior:auto-triage",
                    "run_id": "run-auto-1",
                    "run_version": "v2",
                    "autonomy_level": "autonomous_reversible",
                },
                headers={"Authorization": f"Bearer {agent_token}"},
            )
            assert prop_resp.status_code == 201, prop_resp.text
            approval_id = prop_resp.json()["id"]
            assert prop_resp.json()["capability_snapshot"]["grants"]

            # Agent CANNOT self-approve even a pending approval -> 403 Forbidden
            self_approve = await client.post(
                f"/api/commands/approvals/{approval_id}/approve",
                json={},
                headers={"Authorization": f"Bearer {agent_token}"},
            )
            assert self_approve.status_code == 403

            # Agent CAN execute autonomous_reversible directly without approval -> 200 with undo_metadata
            exec_resp = await client.post(
                f"/api/commands/approvals/{approval_id}/execute",
                json={},
                headers={"Authorization": f"Bearer {agent_token}"},
            )
            assert exec_resp.status_code == 200, exec_resp.text
            data = exec_resp.json()
            assert data["undo_metadata"]["reversible"] is True
            assert data["undo_metadata"]["autonomy_level"] == "autonomous_reversible"
            assert data["undo_metadata"]["undo_endpoint"].startswith("/browser/events/")
            assert data["approval"]["prov_activity_iri"] is not None

            # Verify grant budget decremented from 3 -> 2
            grants_list = await client.get(
                "/api/commands/grants?agent_iri=urn:sempkm:agent:helper",
                cookies={"sempkm_session": owner_session.token},
            )
            assert grants_list.json()[0]["remaining_budget"] == 2

    async def test_expired_and_rejected_approvals_return_409(
        self, db_session_factory, db_session, ts_client, owner_session
    ):
        app = _build_app(db_session_factory, db_session, ts_client)
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Propose and reject
            p1 = await client.post(
                "/api/commands/approvals",
                json={
                    "commands": {
                        "command": "object.create",
                        "params": {"type": "Note", "properties": {"rdfs:label": "Rejected"}},
                    },
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert p1.status_code == 201
            id1 = p1.json()["id"]

            rej = await client.post(
                f"/api/commands/approvals/{id1}/reject",
                json={"reason": "Not needed"},
                cookies={"sempkm_session": owner_session.token},
            )
            assert rej.status_code == 200
            assert rej.json()["status"] == "rejected"

            exec_rej = await client.post(
                f"/api/commands/approvals/{id1}/execute",
                json={},
                cookies={"sempkm_session": owner_session.token},
            )
            assert exec_rej.status_code == 409
            assert exec_rej.json()["code"] == "approval_rejected"

            # Propose with expiry, then move expires_at to the past
            p2 = await client.post(
                "/api/commands/approvals",
                json={
                    "commands": {
                        "command": "object.create",
                        "params": {"type": "Note", "properties": {"rdfs:label": "Expiring"}},
                    },
                    "expires_in_seconds": 60,
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert p2.status_code == 201
            id2 = p2.json()["id"]

            await db_session.execute(
                update(CommandApproval)
                .where(CommandApproval.id == uuid.UUID(id2))
                .values(expires_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=10))
            )
            await db_session.commit()

            exec_exp = await client.post(
                f"/api/commands/approvals/{id2}/execute",
                json={},
                cookies={"sempkm_session": owner_session.token},
            )
            assert exec_exp.status_code == 409
            assert exec_exp.json()["code"] == "approval_expired"
            assert exec_exp.json()["status"] == "expired"


# ---------------------------------------------------------------------------
# 3. Recorded LLMActivity layer tests
# ---------------------------------------------------------------------------


class TestLLMActivityLayer:
    def test_json_schema_validator_and_redaction(self):
        schema = {
            "type": "object",
            "required": ["priority", "tags"],
            "additionalProperties": False,
            "properties": {
                "priority": {"type": "string", "enum": ["low", "medium", "high"]},
                "tags": {
                    "type": "array",
                    "minItems": 1,
                    "items": {"type": "string", "minLength": 2},
                },
                "score": {"type": "integer", "minimum": 0, "maximum": 100},
            },
        }
        assert validate_json_schema({"priority": "high", "tags": ["work"], "score": 80}, schema) == []
        errs = validate_json_schema(
            {"priority": "urgent", "tags": [], "score": True, "extra": 1}, schema
        )
        assert len(errs) >= 4

        redacted = redact_sensitive_text(
            "Use Authorization: Bearer abcdef123456 and spkm_agent_1234567890abcdef and sk-testsecret12345"
        )
        assert "abcdef123456" not in redacted
        assert "spkm_agent_1234567890abcdef" not in redacted
        assert "sk-testsecret12345" not in redacted

    async def test_repair_loop_prov_dual_link_and_deterministic_replay(
        self, db_session_factory, db_session, ts_client, owner_session
    ):
        calls: list[list[dict[str, str]]] = []

        async def mock_completion(
            model: str, messages: list[dict[str, str]], temperature: float
        ) -> dict[str, Any]:
            idx = len(calls)
            calls.append(messages)
            if idx == 0:
                # Round 0: invalid non-JSON prose
                content = "Sure! Here is my recommendation: set priority to high."
            elif idx == 1:
                # Round 1: JSON missing required 'rationale' and invalid enum
                content = '{"priority": "super-urgent"}'
            else:
                # Round 2: valid schema-conforming JSON inside code fence
                content = '```json\n{"priority": "high", "rationale": "Due tomorrow"}\n```'
            return {
                "choices": [{"message": {"content": content}}],
                "usage": {"prompt_tokens": 50 + idx * 10, "completion_tokens": 20 + idx * 5},
            }

        svc = LLMActivityService(completion_fn=mock_completion)
        app = _build_app(
            db_session_factory, db_session, ts_client, llm_activity_service=svc
        )

        schema = {
            "type": "object",
            "required": ["priority", "rationale"],
            "additionalProperties": False,
            "properties": {
                "priority": {"type": "string", "enum": ["low", "medium", "high"]},
                "rationale": {"type": "string", "minLength": 3},
            },
        }

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            exec_resp = await client.post(
                "/api/ai/activities/execute",
                json={
                    "run_id": "run-llm-1",
                    "activity_key": "triage-step",
                    "system_prompt": "Classify task priority with sk-secretkey99999999",
                    "messages": [
                        {
                            "role": "user",
                            "content": "Classify task due tomorrow. Bearer tok_secret_xyz",
                        }
                    ],
                    "response_schema": schema,
                    "model": "test-model",
                    "max_repair_rounds": 3,
                    "behavior_iri": "urn:sempkm:behavior:triage",
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert exec_resp.status_code == 200, exec_resp.text
            data = exec_resp.json()
            assert data["status"] == "completed"
            assert data["replayed"] is False
            assert data["repair_rounds"] == 2
            assert data["output"] == {"priority": "high", "rationale": "Due tomorrow"}
            assert data["input_tokens"] == 50 + 60 + 70
            assert data["output_tokens"] == 20 + 25 + 30
            assert len(data["prompt_hash"]) == 64
            assert len(data["system_hash"]) == 64
            assert len(data["schema_hash"]) == 64
            assert data["prov_activity_iri"].startswith("urn:sempkm:ops-log:")
            assert data["prov_activity"]["rdf_type"] == "prov:Activity"
            # Secrets redacted in recorded prompt
            redacted_str = json.dumps(data["redacted_prompt"])
            assert "sk-secretkey99999999" not in redacted_str
            assert "tok_secret_xyz" not in redacted_str
            assert len(calls) == 3

            # Verify prov:Activity actually written into urn:sempkm:ops-log
            ops_res = await ts_client.query(
                f"SELECT ?s WHERE {{ GRAPH <{OPS_LOG_GRAPH}> {{ "
                f"<{data['prov_activity_iri']}> a <http://www.w3.org/ns/prov#Activity> . "
                f"BIND(<{data['prov_activity_iri']}> AS ?s) }} }}"
            )
            assert len(ops_res["results"]["bindings"]) == 1

            # Deterministic replay via execute endpoint -> NO new LLM call!
            replay_exec = await client.post(
                "/api/ai/activities/execute",
                json={
                    "run_id": "run-llm-1",
                    "activity_key": "triage-step",
                    "system_prompt": "Classify task priority with sk-secretkey99999999",
                    "messages": [
                        {
                            "role": "user",
                            "content": "Classify task due tomorrow. Bearer tok_secret_xyz",
                        }
                    ],
                    "response_schema": schema,
                    "model": "test-model",
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert replay_exec.status_code == 200
            assert replay_exec.json()["replayed"] is True
            assert replay_exec.json()["output"] == data["output"]
            assert len(calls) == 3  # Still 3 — never re-called!

            # Explicit /replay endpoint + strict mismatch 409 + unknown 404
            replay_explicit = await client.post(
                "/api/ai/activities/replay",
                json={"run_id": "run-llm-1", "activity_key": "triage-step"},
                cookies={"sempkm_session": owner_session.token},
            )
            assert replay_explicit.status_code == 200
            assert replay_explicit.json()["replayed"] is True

            replay_conflict = await client.post(
                "/api/ai/activities/replay",
                json={
                    "run_id": "run-llm-1",
                    "activity_key": "triage-step",
                    "expected_schema_hash": "f" * 64,
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert replay_conflict.status_code == 409

            replay_missing = await client.post(
                "/api/ai/activities/replay",
                json={"run_id": "run-llm-1", "activity_key": "does-not-exist"},
                cookies={"sempkm_session": owner_session.token},
            )
            assert replay_missing.status_code == 404

            # List & inspect endpoints
            listed = await client.get(
                "/api/ai/activities?run_id=run-llm-1",
                cookies={"sempkm_session": owner_session.token},
            )
            assert listed.status_code == 200
            assert len(listed.json()) == 1

            inspected = await client.get(
                f"/api/ai/activities/{data['id']}",
                cookies={"sempkm_session": owner_session.token},
            )
            assert inspected.status_code == 200
            assert inspected.json()["activity_key"] == "triage-step"

    async def test_bounded_repair_exhaustion_produces_structured_refusal(
        self, db_session_factory, db_session, ts_client, owner_session
    ):
        call_count = 0

        async def always_bad_completion(
            model: str, messages: list[dict[str, str]], temperature: float
        ) -> dict[str, Any]:
            nonlocal call_count
            call_count += 1
            return {
                "choices": [{"message": {"content": '{"wrong_field": 123}'}}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 10},
            }

        svc = LLMActivityService(completion_fn=always_bad_completion)
        app = _build_app(
            db_session_factory, db_session, ts_client, llm_activity_service=svc
        )

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            resp = await client.post(
                "/api/ai/activities/execute",
                json={
                    "run_id": "run-refuse-1",
                    "activity_key": "step-fail",
                    "prompt": "Return structured output",
                    "response_schema": {
                        "type": "object",
                        "required": ["answer"],
                        "properties": {"answer": {"type": "string"}},
                    },
                    "max_repair_rounds": 2,
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["status"] == "refused"
            assert data["repair_rounds"] == 2
            assert call_count == 3  # 1 initial + 2 repair attempts
            assert data["output"]["refused"] is True
            assert data["output"]["validation_errors"]
            assert data["error_message"]

    async def test_replay_if_recorded_false_returns_409_without_calling_llm(
        self, db_session_factory, db_session, ts_client, owner_session
    ):
        call_count = 0

        async def mock_completion(
            model: str, messages: list[dict[str, str]], temperature: float
        ) -> dict[str, Any]:
            nonlocal call_count
            call_count += 1
            return {
                "choices": [{"message": {"content": '{"ok": true}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }

        svc = LLMActivityService(completion_fn=mock_completion)
        app = _build_app(
            db_session_factory, db_session, ts_client, llm_activity_service=svc
        )
        schema = {
            "type": "object",
            "required": ["ok"],
            "properties": {"ok": {"type": "boolean"}},
        }

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            first = await client.post(
                "/api/ai/activities/execute",
                json={
                    "run_id": "run-noreplay-1",
                    "activity_key": "step-1",
                    "prompt": "Return ok",
                    "response_schema": schema,
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert first.status_code == 200
            assert call_count == 1

            dup = await client.post(
                "/api/ai/activities/execute",
                json={
                    "run_id": "run-noreplay-1",
                    "activity_key": "step-1",
                    "prompt": "Return ok",
                    "response_schema": schema,
                    "replay_if_recorded": False,
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert dup.status_code == 409, dup.text
            assert dup.json()["code"] == "activity_already_recorded"
            assert call_count == 1  # Failed fast before invoking the LLM

    def test_cyclic_ref_schemas_terminate_without_recursion_error(self):
        direct_cycle = {
            "$defs": {"A": {"allOf": [{"$ref": "#/$defs/A"}]}},
            "$ref": "#/$defs/A",
        }
        assert validate_json_schema({"x": 1}, direct_cycle) == []

        nested_cycle = {
            "$defs": {
                "Node": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "child": {"$ref": "#/$defs/Node"},
                        "items": {"type": "array", "items": {"$ref": "#/$defs/Node"}},
                        "alt": {"anyOf": [{"$ref": "#/$defs/Node"}, {"type": "null"}]},
                        "single": {"oneOf": [{"$ref": "#/$defs/Node"}, {"type": "integer"}]},
                    },
                }
            },
            "$ref": "#/$defs/Node",
        }
        assert validate_json_schema(
            {
                "name": "root",
                "child": {"name": "c1", "child": {"name": "c2"}},
                "items": [{"name": "i1"}],
                "alt": None,
                "single": 42,
            },
            nested_cycle,
        ) == []

        negated_cycle = {
            "$defs": {"Neg": {"not": {"$ref": "#/$defs/Neg"}}},
            "$ref": "#/$defs/Neg",
        }
        # Terminates without RecursionError
        validate_json_schema("anything", negated_cycle)


# ---------------------------------------------------------------------------
# 4. Security, Authorization & Error-Rollback Regression Tests
# ---------------------------------------------------------------------------


class TestGate2SecurityAndRollbackRegressions:
    async def test_execute_error_rolls_back_slot_without_typeerror(
        self, db_session_factory, db_session, ts_client, owner_session, monkeypatch
    ):
        app = _build_app(db_session_factory, db_session, ts_client)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            prop = await client.post(
                "/api/commands/approvals",
                json={
                    "commands": {
                        "command": "object.create",
                        "params": {"type": "Note", "properties": {"rdfs:label": "Rollback"}},
                    },
                    "autonomy_level": "autonomous_reversible",
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert prop.status_code == 201
            approval_id = prop.json()["id"]

            async def boom(**kwargs):
                raise RuntimeError("simulated unexpected failure")

            import app.commands.router as cmd_router

            monkeypatch.setattr(cmd_router, "execute_parsed_commands", boom)

            err_resp = await client.post(
                f"/api/commands/approvals/{approval_id}/execute",
                json={},
                cookies={"sempkm_session": owner_session.token},
            )
            assert err_resp.status_code == 500
            assert "simulated unexpected failure" in err_resp.json()["error"]

            detail = await client.get(
                f"/api/commands/approvals/{approval_id}",
                cookies={"sempkm_session": owner_session.token},
            )
            assert detail.status_code == 200
            assert detail.json()["execution_count"] == 0
            assert detail.json()["status"] == "pending"

    async def test_execute_enforces_caller_auth_and_agent_shacl_grants_under_human_delegator(
        self,
        db_session_factory,
        db_session,
        ts_client,
        owner_session,
        member_user,
        member_session,
        second_member_session,
    ):
        task_iri = "https://example.org/data/Task/delegated-grant"
        ts_client.seed_object(
            task_iri,
            "urn:sempkm:model:basic-pkm:Task",
            {"http://purl.org/dc/terms/title": "Delegated Grant Task"},
        )
        app = _build_app(db_session_factory, db_session, ts_client)

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # Register agent delegated by member_user
            p1 = await client.post(
                "/api/commands/grants/principals",
                json={
                    "agent_iri": "urn:sempkm:agent:member-bot",
                    "name": "Member Bot",
                    "delegator_user_id": str(member_user.id),
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert p1.status_code == 201
            agent_token = p1.json()["token"]

            # Grant only allows bpkm:taskStatus, NOT bpkm:priority
            g1 = await client.post(
                "/api/commands/grants",
                json={
                    "agent_iri": "urn:sempkm:agent:member-bot",
                    "name": "Narrow Status Grant",
                    "delegator_user_id": str(member_user.id),
                    "allowed_commands": ["object.patch"],
                    "allowed_target_classes": ["bpkm:Task"],
                    "permitted_predicates": ["bpkm:taskStatus"],
                    "effect_class": "reversible",
                    "max_budget": 2,
                },
                cookies={"sempkm_session": owner_session.token},
            )
            assert g1.status_code == 201

            # Register a second unrelated agent
            p2 = await client.post(
                "/api/commands/grants/principals",
                json={"agent_iri": "urn:sempkm:agent:other-bot", "name": "Other Bot"},
                cookies={"sempkm_session": owner_session.token},
            )
            assert p2.status_code == 201
            other_agent_token = p2.json()["token"]

            # 1. Agent proposes a DISALLOWED predicate (bpkm:priority)
            bad_prop = await client.post(
                "/api/commands/approvals",
                json={
                    "commands": {
                        "command": "object.patch",
                        "params": {
                            "iri": task_iri,
                            "properties": {"bpkm:priority": "critical"},
                        },
                    },
                    "autonomy_level": "approval_required",
                },
                headers={"Authorization": f"Bearer {agent_token}"},
            )
            assert bad_prop.status_code == 201
            bad_id = bad_prop.json()["id"]

            # Delegating member approves it
            app_bad = await client.post(
                f"/api/commands/approvals/{bad_id}/approve",
                json={},
                cookies={"sempkm_session": member_session.token},
            )
            assert app_bad.status_code == 200

            # Unrelated member2 CANNOT execute -> 403
            m2_exec = await client.post(
                f"/api/commands/approvals/{bad_id}/execute",
                json={},
                cookies={"sempkm_session": second_member_session.token},
            )
            assert m2_exec.status_code == 403

            # Unrelated other_agent CANNOT execute -> 403
            a2_exec = await client.post(
                f"/api/commands/approvals/{bad_id}/execute",
                json={},
                headers={"Authorization": f"Bearer {other_agent_token}"},
            )
            assert a2_exec.status_code == 403

            # Human delegator (member_session) executing agent's proposal STILL enforces agent's SHACL grant -> 403!
            delegator_exec_bad = await client.post(
                f"/api/commands/approvals/{bad_id}/execute",
                json={},
                cookies={"sempkm_session": member_session.token},
            )
            assert delegator_exec_bad.status_code == 403
            assert delegator_exec_bad.json()["violations"][0]["constraint"] == "permitted_predicates"

            # Verify execution_count was rolled back to 0 on 403
            detail_bad = await client.get(
                f"/api/commands/approvals/{bad_id}",
                cookies={"sempkm_session": member_session.token},
            )
            assert detail_bad.json()["execution_count"] == 0

            # 2. Agent proposes ALLOWED predicate (bpkm:taskStatus) and delegator executes -> 200 and consumes agent budget!
            good_prop = await client.post(
                "/api/commands/approvals",
                json={
                    "commands": {
                        "command": "object.patch",
                        "params": {
                            "iri": task_iri,
                            "properties": {"bpkm:taskStatus": "done"},
                        },
                    },
                    "autonomy_level": "approval_required",
                },
                headers={"Authorization": f"Bearer {agent_token}"},
            )
            assert good_prop.status_code == 201
            good_id = good_prop.json()["id"]

            assert (
                await client.post(
                    f"/api/commands/approvals/{good_id}/approve",
                    json={},
                    cookies={"sempkm_session": member_session.token},
                )
            ).status_code == 200

            delegator_exec_good = await client.post(
                f"/api/commands/approvals/{good_id}/execute",
                json={},
                cookies={"sempkm_session": member_session.token},
            )
            assert delegator_exec_good.status_code == 200, delegator_exec_good.text

            grants_after = await client.get(
                "/api/commands/grants?agent_iri=urn:sempkm:agent:member-bot",
                cookies={"sempkm_session": owner_session.token},
            )
            assert grants_after.json()[0]["remaining_budget"] == 1

    async def test_cross_user_and_cross_agent_read_replay_scoping(
        self,
        db_session_factory,
        db_session,
        ts_client,
        owner_session,
        member_session,
        second_member_session,
    ):
        async def mock_completion(
            model: str, messages: list[dict[str, str]], temperature: float
        ) -> dict[str, Any]:
            return {
                "choices": [{"message": {"content": '{"summary": "ok"}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            }

        svc = LLMActivityService(completion_fn=mock_completion)
        app = _build_app(
            db_session_factory, db_session, ts_client, llm_activity_service=svc
        )

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # member_1 proposes an approval and runs an LLMActivity
            prop1 = await client.post(
                "/api/commands/approvals",
                json={
                    "commands": {
                        "command": "object.create",
                        "params": {"type": "Note", "properties": {"rdfs:label": "M1 Note"}},
                    }
                },
                cookies={"sempkm_session": member_session.token},
            )
            assert prop1.status_code == 201
            app1_id = prop1.json()["id"]

            act1 = await client.post(
                "/api/ai/activities/execute",
                json={
                    "run_id": "run-m1",
                    "activity_key": "k1",
                    "prompt": "Summarize",
                    "response_schema": {
                        "type": "object",
                        "required": ["summary"],
                        "properties": {"summary": {"type": "string"}},
                    },
                },
                cookies={"sempkm_session": member_session.token},
            )
            assert act1.status_code == 200
            act1_id = act1.json()["id"]

            # member_2 CANNOT read or replay member_1's approval or activity
            assert (
                await client.get(
                    f"/api/commands/approvals/{app1_id}",
                    cookies={"sempkm_session": second_member_session.token},
                )
            ).status_code == 403
            m2_approvals = await client.get(
                "/api/commands/approvals",
                cookies={"sempkm_session": second_member_session.token},
            )
            assert m2_approvals.status_code == 200
            assert m2_approvals.json() == []

            assert (
                await client.get(
                    f"/api/ai/activities/{act1_id}",
                    cookies={"sempkm_session": second_member_session.token},
                )
            ).status_code == 403
            assert (
                await client.post(
                    "/api/ai/activities/replay",
                    json={"run_id": "run-m1", "activity_key": "k1"},
                    cookies={"sempkm_session": second_member_session.token},
                )
            ).status_code == 403
            assert (
                await client.post(
                    "/api/ai/activities/execute",
                    json={
                        "run_id": "run-m1",
                        "activity_key": "k1",
                        "prompt": "Summarize",
                        "response_schema": {
                            "type": "object",
                            "required": ["summary"],
                            "properties": {"summary": {"type": "string"}},
                        },
                    },
                    cookies={"sempkm_session": second_member_session.token},
                )
            ).status_code == 403
            m2_acts = await client.get(
                "/api/ai/activities",
                cookies={"sempkm_session": second_member_session.token},
            )
            assert m2_acts.status_code == 200
            assert m2_acts.json() == []

            # owner CAN list and read member_1's records
            assert (
                await client.get(
                    f"/api/commands/approvals/{app1_id}",
                    cookies={"sempkm_session": owner_session.token},
                )
            ).status_code == 200
            assert (
                await client.get(
                    f"/api/ai/activities/{act1_id}",
                    cookies={"sempkm_session": owner_session.token},
                )
            ).status_code == 200
            assert (
                await client.post(
                    "/api/ai/activities/replay",
                    json={"run_id": "run-m1", "activity_key": "k1"},
                    cookies={"sempkm_session": owner_session.token},
                )
            ).status_code == 200
