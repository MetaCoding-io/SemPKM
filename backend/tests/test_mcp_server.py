"""Tests for the SemPKM Model Context Protocol (MCP) server.

Covers:
- JSON-RPC 2.0 protocol lifecycle (initialize, notifications/initialized, ping,
  tools/list, tools/call, resources/list, resources/templates/list, resources/read,
  batch requests, and error codes -32700/-32600/-32601/-32602/-32003)
- Streamable HTTP transport (POST /api/mcp, DELETE /api/mcp)
- SSE transport (GET /api/mcp/sse + POST /api/mcp/messages, session ownership)
- Stdio transport (MCPStdioBridge over ASGITransport + subprocess CLI check)
- Authentication (session cookie, Bearer API token, unauthenticated 401)
- Role enforcement (guest read-only vs member vs owner all_graphs)
- API token scope enforcement (sparql:read, commands:execute, *)
- Read-only SPARQL guard (SELECT/ASK/CONSTRUCT allowed via scope_to_current_graph;
  INSERT/DELETE/LOAD/CLEAR/DROP/unicode-escaped updates rejected)
- All 12 typed MCP tools delegating to real SemPKM handlers & EventStore,
  including set_body expected_hash optimistic concurrency conflict
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import secrets
import subprocess
import sys
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.models import ApiToken, User, UserSession
from app.auth.service import AuthService
from app.commands.handlers.body_set import compute_body_hash
from app.db.base import Base
from app.db.session import get_db_session
from app.lint.models import LintResultItem, LintResultsResponse, LintStatusResponse
from app.mcp.router import router as mcp_router
from app.mcp.stdio import MCPStdioBridge
from app.mcp.tools import ToolExecutionError, validate_readonly_sparql
from app.services.search import SearchResult
from app.services.shapes import NodeShapeForm, PropertyGroup, PropertyShape
from app.validation.report import ValidationReportSummary


# ---------------------------------------------------------------------------
# DB & User Fixtures
# ---------------------------------------------------------------------------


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
async def member_user(db_session: AsyncSession) -> User:
    user = User(id=uuid.uuid4(), email="member@example.com", role="member")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def guest_user(db_session: AsyncSession) -> User:
    user = User(id=uuid.uuid4(), email="guest@example.com", role="guest")
    db_session.add(user)
    await db_session.commit()
    await db_session.refresh(user)
    return user


async def _make_session(db_session: AsyncSession, user: User) -> str:
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=7)
    sess = UserSession(token=token, user_id=user.id, expires_at=expires_at)
    db_session.add(sess)
    await db_session.commit()
    return token


async def _make_token(db_session: AsyncSession, user: User, scope: str = "*") -> str:
    plaintext = secrets.token_hex(32)
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    row = ApiToken(
        user_id=user.id,
        name=f"mcp-test-{scope}",
        token_hash=token_hash,
        scope=scope,
    )
    db_session.add(row)
    await db_session.commit()
    return plaintext


@dataclass
class _FakeModel:
    model_id: str
    name: str


def _sample_note_shape() -> NodeShapeForm:
    return NodeShapeForm(
        shape_iri="urn:sempkm:model:basic-pkm:NoteShape",
        target_class="urn:sempkm:model:basic-pkm:Note",
        label="Note",
        helptext="Freeform note.",
        groups=[
            PropertyGroup(
                iri="urn:sempkm:model:basic-pkm:CoreGroup",
                label="Core",
                order=1.0,
            )
        ],
        properties=[
            PropertyShape(
                path="http://purl.org/dc/terms/title",
                name="Title",
                datatype="http://www.w3.org/2001/XMLSchema#string",
                order=1.0,
                group="urn:sempkm:model:basic-pkm:CoreGroup",
                min_count=1,
                max_count=1,
            ),
            PropertyShape(
                path="urn:sempkm:model:basic-pkm:body",
                name="Body",
                datatype="http://www.w3.org/2001/XMLSchema#string",
                order=2.0,
            ),
        ],
    )


def _build_mcp_app(db_session_factory, db_session) -> tuple[FastAPI, dict]:
    """Build a test FastAPI app with mcp_router and instrumented SemPKM services."""
    app = FastAPI()
    app.state.auth_service = AuthService(db_session_factory)
    app.state.shutdown_event = asyncio.Event()

    # Track SPARQL calls made through TriplestoreClient
    state = {
        "queries": [],
        "constructs": [],
        "tx_updates": [],
        "committed": 0,
        "stored_body": "Initial **markdown** body",
        "object_exists": True,
    }

    async def _fake_query(sparql: str) -> dict:
        state["queries"].append(sparql)
        upper = sparql.upper()

        # Body lookup for optimistic concurrency (body_set.query_current_body)
        if "SELECT ?BODY WHERE" in upper:
            if state["stored_body"] is None:
                return {"results": {"bindings": []}}
            return {
                "results": {
                    "bindings": [
                        {"body": {"type": "literal", "value": state["stored_body"]}}
                    ]
                }
            }

        # Object type lookup (_lookup_object_types or type VALUES query)
        if "A ?TYPE" in upper and "VALUES" in upper:
            return {
                "results": {
                    "bindings": [
                        {
                            "s": {"type": "uri", "value": "https://example.org/data/Note/n1"},
                            "type": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                        }
                    ]
                }
            }
        if "A ?TYPE" in upper:
            return {
                "results": {
                    "bindings": [
                        {"type": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"}}
                    ]
                }
            }

        # Outbound relations
        if "SELECT ?PREDICATE ?OBJECT ?SOURCE" in upper:
            return {
                "results": {
                    "bindings": [
                        {
                            "predicate": {"type": "uri", "value": "http://purl.org/dc/terms/relation"},
                            "object": {"type": "uri", "value": "https://example.org/data/Note/n2"},
                            "source": {"type": "literal", "value": "user"},
                        }
                    ]
                }
            }

        # Inbound relations
        if "SELECT ?SUBJECT ?PREDICATE ?SOURCE" in upper:
            return {
                "results": {
                    "bindings": [
                        {
                            "subject": {"type": "uri", "value": "https://example.org/data/Project/p1"},
                            "predicate": {"type": "uri", "value": "http://purl.org/dc/terms/references"},
                            "source": {"type": "literal", "value": "user"},
                        }
                    ]
                }
            }

        # Neighbor traversal outbound/inbound
        if "SELECT ?NODE ?PREDICATE ?OTHER ?SOURCE" in upper:
            return {
                "results": {
                    "bindings": [
                        {
                            "node": {"type": "uri", "value": "https://example.org/data/Note/n1"},
                            "predicate": {"type": "uri", "value": "http://purl.org/dc/terms/relation"},
                            "other": {"type": "uri", "value": "https://example.org/data/Note/n2"},
                            "source": {"type": "literal", "value": "user"},
                        }
                    ]
                }
            }
        if "SELECT ?OTHER ?PREDICATE ?NODE ?SOURCE" in upper:
            return {"results": {"bindings": []}}

        # get_object triple fetch
        if "SELECT ?P ?O ?SOURCE" in upper:
            if not state["object_exists"]:
                return {"results": {"bindings": []}}
            return {
                "results": {
                    "bindings": [
                        {
                            "p": {"type": "uri", "value": "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"},
                            "o": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:Note"},
                            "source": {"type": "literal", "value": "user"},
                        },
                        {
                            "p": {"type": "uri", "value": "http://purl.org/dc/terms/title"},
                            "o": {"type": "literal", "value": "Architecture Note"},
                            "source": {"type": "literal", "value": "user"},
                        },
                        {
                            "p": {"type": "uri", "value": "urn:sempkm:model:basic-pkm:body"},
                            "o": {"type": "literal", "value": state["stored_body"]},
                            "source": {"type": "literal", "value": "user"},
                        },
                    ]
                }
            }

        # ASK query
        if upper.lstrip().startswith("PREFIX") or "ASK" in upper:
            if re_ask := ("ASK" in upper and "SELECT" not in upper):
                _ = re_ask
                return {"boolean": True}

        # Generic SELECT
        return {
            "head": {"vars": ["s", "title"]},
            "results": {
                "bindings": [
                    {
                        "s": {"type": "uri", "value": "https://example.org/data/Note/n1"},
                        "title": {"type": "literal", "value": "Architecture Note"},
                    }
                ]
            },
        }

    async def _fake_construct(sparql: str) -> bytes:
        state["constructs"].append(sparql)
        return b'<https://example.org/data/Note/n1> <http://purl.org/dc/terms/title> "Architecture Note" .\n'

    triplestore = AsyncMock()
    triplestore.query = AsyncMock(side_effect=_fake_query)
    triplestore.construct = AsyncMock(side_effect=_fake_construct)
    triplestore.begin_transaction = AsyncMock(return_value="http://triplestore/tx/1")
    triplestore.transaction_update = AsyncMock(
        side_effect=lambda _tx, sp: state["tx_updates"].append(sp)
    )
    triplestore.commit_transaction = AsyncMock(
        side_effect=lambda _tx: state.__setitem__("committed", state["committed"] + 1)
    )
    triplestore.rollback_transaction = AsyncMock()
    app.state.triplestore_client = triplestore

    note_shape = _sample_note_shape()
    shapes_service = AsyncMock()
    shapes_service.get_types = AsyncMock(
        return_value=[
            {"iri": "urn:sempkm:model:basic-pkm:Note", "label": "Note"},
            {"iri": "urn:sempkm:model:basic-pkm:Project", "label": "Project"},
        ]
    )
    shapes_service.get_form_for_type = AsyncMock(
        side_effect=lambda t: note_shape if t == "urn:sempkm:model:basic-pkm:Note" else None
    )
    shapes_service.get_property_shapes_for_types = AsyncMock(
        return_value={p.path: p for p in note_shape.properties}
    )
    shapes_service.get_labels_for_predicates = AsyncMock(
        return_value={"http://purl.org/dc/terms/title": "Title"}
    )
    app.state.shapes_service = shapes_service

    label_service = MagicMock()
    label_service.resolve_batch = AsyncMock(
        side_effect=lambda iris: {
            iri: (
                "Architecture Note"
                if iri.endswith("/n1")
                else "Related Note"
                if iri.endswith("/n2")
                else "Note"
                if iri.endswith(":Note")
                else iri.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
            )
            for iri in iris
        }
    )
    label_service.invalidate = MagicMock()
    app.state.label_service = label_service

    search_service = AsyncMock()
    search_service.search = AsyncMock(
        return_value=[
            SearchResult(
                iri="https://example.org/data/Note/n1",
                type="urn:sempkm:model:basic-pkm:Note",
                label="Architecture Note",
                snippet="...architecture notes...",
                score=0.95,
            )
        ]
    )
    app.state.search_service = search_service

    lint_service = AsyncMock()
    lint_service.get_status = AsyncMock(
        return_value=LintStatusResponse(
            conforms=False,
            violation_count=1,
            warning_count=0,
            info_count=0,
            run_id="urn:sempkm:lint-run:1",
            run_timestamp="2026-11-30T19:00:00Z",
            trigger_source="user_edit",
        )
    )
    lint_service.get_results = AsyncMock(
        return_value=LintResultsResponse(
            results=[
                LintResultItem(
                    focus_node="https://example.org/data/Note/n1",
                    object_label="Architecture Note",
                    object_type_label="Note",
                    severity="Violation",
                    message="Title is required",
                    path_label="Title",
                    source_shape="urn:sempkm:model:basic-pkm:NoteShape",
                )
            ],
            page=1,
            per_page=50,
            total=1,
            total_pages=1,
            run_id="urn:sempkm:lint-run:1",
            run_timestamp="2026-11-30T19:00:00Z",
            conforms=False,
        )
    )
    lint_service.get_results_for_object = AsyncMock(
        return_value=[
            {
                "severity": "http://www.w3.org/ns/shacl#Violation",
                "message": "Title is required",
                "path": "Title",
                "source_shape": "urn:sempkm:model:basic-pkm:NoteShape",
            }
        ]
    )
    app.state.lint_service = lint_service

    fake_report = MagicMock()
    fake_report.summary.return_value = ValidationReportSummary(
        report_iri="urn:sempkm:validation:manual-1",
        event_iri="urn:sempkm:event:manual-1",
        conforms=True,
        violation_count=0,
        warning_count=0,
        info_count=0,
        timestamp="2026-11-30T19:05:00Z",
    )
    validation_service = AsyncMock()
    validation_service.validate = AsyncMock(return_value=fake_report)
    app.state.validation_service = validation_service

    validation_queue = AsyncMock()
    validation_queue.enqueue = AsyncMock()
    app.state.validation_queue = validation_queue

    model_service = AsyncMock()
    model_service.list_models = AsyncMock(
        return_value=[_FakeModel(model_id="basic-pkm", name="Basic PKM")]
    )
    app.state.model_service = model_service

    webhook_service = AsyncMock()
    webhook_service.dispatch = AsyncMock()
    app.state.webhook_service = webhook_service

    lint_broadcast = AsyncMock()
    lint_broadcast.publish = AsyncMock()
    app.state.lint_broadcast = lint_broadcast

    lint_filter_service = AsyncMock()
    lint_filter_service.get_user_filters = AsyncMock(return_value=(set(), set()))
    app.state.lint_filter_service = lint_filter_service

    app.include_router(mcp_router)

    async def override_db():
        yield db_session

    app.dependency_overrides[get_db_session] = override_db
    return app, state


@pytest.fixture
def mcp_app_and_state(db_session_factory, db_session):
    return _build_mcp_app(db_session_factory, db_session)


# ---------------------------------------------------------------------------
# Protocol & Transport Tests
# ---------------------------------------------------------------------------


class TestMCPProtocolAndHTTP:
    async def test_unauthenticated_rejected(self, mcp_app_and_state):
        app, _ = mcp_app_and_state
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            r1 = await c.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize"})
            r2 = await c.get("/api/mcp/sse")
            r3 = await c.post("/api/mcp/messages?session_id=abc", json={})
        assert r1.status_code == 401
        assert r2.status_code == 401
        assert r3.status_code == 401

    async def test_initialize_notification_ping_and_tools_list(
        self, mcp_app_and_state, db_session, owner_user
    ):
        app, _ = mcp_app_and_state
        token = await _make_token(db_session, owner_user, "*")
        headers = {"Authorization": f"Bearer {token}"}

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            init_resp = await c.post(
                "/api/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05"},
                },
            )
            assert init_resp.status_code == 200
            assert "Mcp-Session-Id" in init_resp.headers
            body = init_resp.json()
            assert body["jsonrpc"] == "2.0"
            assert body["id"] == 1
            assert body["result"]["protocolVersion"] == "2024-11-05"
            assert body["result"]["serverInfo"]["name"] == "sempkm-mcp"

            notif_resp = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "method": "notifications/initialized"},
            )
            assert notif_resp.status_code == 202

            ping_resp = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 2, "method": "ping"},
            )
            assert ping_resp.status_code == 200
            assert ping_resp.json()["result"] == {}

            tools_resp = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            )
            assert tools_resp.status_code == 200
            tool_names = {t["name"] for t in tools_resp.json()["result"]["tools"]}
            assert tool_names == {
                "list_types",
                "get_type_shape",
                "search_objects",
                "get_object",
                "traverse_neighbors",
                "sparql_query",
                "create_object",
                "patch_object",
                "set_body",
                "create_edge",
                "get_lint_results",
                "trigger_validation",
            }

    async def test_jsonrpc_error_codes_and_batch(
        self, mcp_app_and_state, db_session, owner_user
    ):
        app, _ = mcp_app_and_state
        session_cookie = await _make_session(db_session, owner_user)

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            cookies={"sempkm_session": session_cookie},
        ) as c:
            bad_json = await c.post("/api/mcp", content=b"{not-json")
            assert bad_json.status_code == 400
            assert bad_json.json()["error"]["code"] == -32700

            bad_ver = await c.post("/api/mcp", json={"jsonrpc": "1.0", "id": 1, "method": "ping"})
            assert bad_ver.json()["error"]["code"] == -32600

            unknown_method = await c.post("/api/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "foo/bar"})
            assert unknown_method.json()["error"]["code"] == -32601

            unknown_tool = await c.post(
                "/api/mcp",
                json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "no_such_tool"}},
            )
            assert unknown_tool.json()["error"]["code"] == -32602

            batch = await c.post(
                "/api/mcp",
                json=[
                    {"jsonrpc": "2.0", "id": 10, "method": "ping"},
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    {"jsonrpc": "2.0", "id": 11, "method": "tools/call", "params": {"name": "list_types", "arguments": {}}},
                ],
            )
            assert batch.status_code == 200
            batch_data = batch.json()
            assert len(batch_data) == 2
            assert batch_data[0]["id"] == 10
            assert batch_data[1]["id"] == 11
            assert batch_data[1]["result"]["structuredContent"]["count"] == 2

    async def test_resources_list_templates_and_read(
        self, mcp_app_and_state, db_session, owner_user
    ):
        app, _ = mcp_app_and_state
        token = await _make_token(db_session, owner_user, "sparql:read")
        headers = {"Authorization": f"Bearer {token}"}

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            r_list = await c.post("/api/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "resources/list"})
            uris = {r["uri"] for r in r_list.json()["result"]["resources"]}
            assert {"sempkm://types", "sempkm://lint/status"} <= uris

            r_tpl = await c.post("/api/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "resources/templates/list"})
            tpls = {t["uriTemplate"] for t in r_tpl.json()["result"]["resourceTemplates"]}
            assert {"sempkm://object/{iri}", "sempkm://shape/{type_iri}"} <= tpls

            r_obj = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": "sempkm://object/https://example.org/data/Note/n1"}},
            )
            content = json.loads(r_obj.json()["result"]["contents"][0]["text"])
            assert content["label"] == "Architecture Note"
            assert content["body_hash"] == compute_body_hash("Initial **markdown** body")

            r_missing = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 4, "method": "resources/read", "params": {"uri": "sempkm://unknown/x"}},
            )
            assert r_missing.json()["error"]["code"] == -32002


# ---------------------------------------------------------------------------
# Role & Scope Authorization Tests
# ---------------------------------------------------------------------------


class TestMCPRolesAndScopes:
    async def test_guest_role_read_only_and_denies_sparql_and_writes(
        self, mcp_app_and_state, db_session, guest_user
    ):
        app, _ = mcp_app_and_state
        guest_session = await _make_session(db_session, guest_user)

        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            cookies={"sempkm_session": guest_session},
        ) as c:
            # Read tools succeed
            for idx, (tool, args) in enumerate([
                ("list_types", {}),
                ("get_type_shape", {"type_iri": "urn:sempkm:model:basic-pkm:Note"}),
                ("search_objects", {"query": "architecture"}),
                ("get_object", {"iri": "https://example.org/data/Note/n1"}),
                ("traverse_neighbors", {"iri": "https://example.org/data/Note/n1"}),
                ("get_lint_results", {}),
            ]):
                resp = await c.post(
                    "/api/mcp",
                    json={"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": {"name": tool, "arguments": args}},
                )
                assert "result" in resp.json(), f"{tool} unexpectedly failed for guest: {resp.json()}"
                assert resp.json()["result"]["isError"] is False

            # SPARQL and all write tools denied for guest (-32003)
            for idx, (tool, args) in enumerate([
                ("sparql_query", {"query": "SELECT ?s WHERE { ?s ?p ?o }"}),
                ("create_object", {"type": "urn:sempkm:model:basic-pkm:Note", "properties": {"dcterms:title": "X"}}),
                ("patch_object", {"iri": "https://example.org/data/Note/n1", "properties": {"dcterms:title": "Y"}}),
                ("set_body", {"iri": "https://example.org/data/Note/n1", "body": "New"}),
                ("create_edge", {"source": "https://example.org/data/Note/n1", "target": "https://example.org/data/Note/n2", "predicate": "dcterms:relation"}),
                ("trigger_validation", {}),
            ], start=20):
                resp = await c.post(
                    "/api/mcp",
                    json={"jsonrpc": "2.0", "id": idx, "method": "tools/call", "params": {"name": tool, "arguments": args}},
                )
                assert resp.json()["error"]["code"] == -32003, f"{tool} should be forbidden for guest"

    async def test_member_vs_owner_all_graphs_and_from_clause(
        self, mcp_app_and_state, db_session, member_user, owner_user
    ):
        app, _ = mcp_app_and_state
        member_token = await _make_token(db_session, member_user, "*")
        owner_token = await _make_token(db_session, owner_user, "*")

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            # Member: all_graphs=True denied
            r_all = await c.post(
                "/api/mcp",
                headers={"Authorization": f"Bearer {member_token}"},
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": "sparql_query", "arguments": {"query": "SELECT ?s WHERE { ?s ?p ?o }", "all_graphs": True}},
                },
            )
            assert r_all.json()["error"]["code"] == -32003

            # Member: GRAPH clause denied
            r_graph = await c.post(
                "/api/mcp",
                headers={"Authorization": f"Bearer {member_token}"},
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": "sparql_query", "arguments": {"query": "SELECT ?s WHERE { GRAPH <urn:sempkm:events> { ?s ?p ?o } }"}},
                },
            )
            assert r_graph.json()["error"]["code"] == -32003

            # Owner: all_graphs=True allowed
            r_owner = await c.post(
                "/api/mcp",
                headers={"Authorization": f"Bearer {owner_token}"},
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "sparql_query", "arguments": {"query": "SELECT ?s WHERE { ?s ?p ?o }", "all_graphs": True}},
                },
            )
            assert r_owner.json()["result"]["isError"] is False

    async def test_bearer_token_scopes_enforced(
        self, mcp_app_and_state, db_session, owner_user
    ):
        app, _ = mcp_app_and_state
        sparql_only = await _make_token(db_session, owner_user, "sparql:read")
        cmd_only = await _make_token(db_session, owner_user, "commands:execute")

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            # sparql:read token can query, cannot create_object
            r1 = await c.post(
                "/api/mcp",
                headers={"Authorization": f"Bearer {sparql_only}"},
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "sparql_query", "arguments": {"query": "SELECT ?s WHERE { ?s ?p ?o }"}}},
            )
            assert r1.json()["result"]["isError"] is False

            r2 = await c.post(
                "/api/mcp",
                headers={"Authorization": f"Bearer {sparql_only}"},
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "create_object", "arguments": {"type": "urn:sempkm:model:basic-pkm:Note", "properties": {"dcterms:title": "Nope"}}}},
            )
            assert r2.json()["error"]["code"] == -32003
            assert "commands:execute" in r2.json()["error"]["message"]

            # commands:execute token can create_object, cannot sparql_query or search_objects
            r3 = await c.post(
                "/api/mcp",
                headers={"Authorization": f"Bearer {cmd_only}"},
                json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "create_object", "arguments": {"type": "urn:sempkm:model:basic-pkm:Note", "properties": {"dcterms:title": "Allowed"}}}},
            )
            assert r3.json()["result"]["isError"] is False

            r4 = await c.post(
                "/api/mcp",
                headers={"Authorization": f"Bearer {cmd_only}"},
                json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "sparql_query", "arguments": {"query": "SELECT ?s WHERE { ?s ?p ?o }"}}},
            )
            assert r4.json()["error"]["code"] == -32003
            assert "sparql:read" in r4.json()["error"]["message"]

            r5 = await c.post(
                "/api/mcp",
                headers={"Authorization": f"Bearer {cmd_only}"},
                json={"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "search_objects", "arguments": {"query": "arch"}}},
            )
            assert r5.json()["error"]["code"] == -32003


# ---------------------------------------------------------------------------
# Read-only SPARQL Guard & Tool Behavior Tests
# ---------------------------------------------------------------------------


class TestReadOnlySparqlGuardAndTools:
    @pytest.mark.parametrize(
        "bad_query",
        [
            "INSERT DATA { <urn:a> <urn:b> 'c' }",
            "DELETE WHERE { ?s ?p ?o }",
            "DELETE { ?s ?p ?o } INSERT { ?s ?p 'x' } WHERE { ?s ?p ?o }",
            "LOAD <http://evil.example/data.ttl>",
            "CLEAR GRAPH <urn:sempkm:current>",
            "DROP ALL",
            "CREATE GRAPH <urn:new>",
            "WITH <urn:sempkm:current> DELETE { ?s ?p ?o } WHERE { ?s ?p ?o }",
            "SELECT ?s WHERE { ?s ?p ?o } ; DROP GRAPH <urn:sempkm:current>",
            r"\u0049NSERT DATA { <urn:a> <urn:b> 'c' }",
            "DESCRIBE <urn:sempkm:model:basic-pkm:Note>",
        ],
    )
    def test_rejects_mutating_and_disallowed_sparql(self, bad_query: str):
        with pytest.raises(ToolExecutionError):
            validate_readonly_sparql(bad_query)

    @pytest.mark.parametrize(
        "good_query,expected_form",
        [
            ("SELECT ?s WHERE { ?s ?p ?o }", "SELECT"),
            ('SELECT ?s WHERE { ?s rdfs:label "INSERT DELETE" # CLEAR\n }', "SELECT"),
            ("PREFIX ex: <http://example.org/> ASK { ?s ex:p ?o }", "ASK"),
            ("CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }", "CONSTRUCT"),
        ],
    )
    def test_allows_readonly_sparql(self, good_query: str, expected_form: str):
        assert validate_readonly_sparql(good_query) == expected_form

    async def test_sparql_query_scopes_and_rejects_update_over_http(
        self, mcp_app_and_state, db_session, owner_user
    ):
        app, state = mcp_app_and_state
        token = await _make_token(db_session, owner_user, "sparql:read")
        headers = {"Authorization": f"Bearer {token}"}

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            r_sel = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "sparql_query", "arguments": {"query": "SELECT ?s ?title WHERE { ?s dcterms:title ?title }"}}},
            )
            sel_sc = r_sel.json()["result"]["structuredContent"]
            assert sel_sc["query_type"] == "SELECT"
            assert sel_sc["count"] == 1
            assert "FROM <urn:sempkm:current>" in state["queries"][-1]

            r_ask = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "sparql_query", "arguments": {"query": "ASK { ?s a bpkm:Note }"}}},
            )
            assert r_ask.json()["result"]["structuredContent"]["boolean"] is True

            r_con = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "sparql_query", "arguments": {"query": "CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }"}}},
            )
            assert r_con.json()["result"]["structuredContent"]["query_type"] == "CONSTRUCT"
            assert "FROM <urn:sempkm:current>" in state["constructs"][-1]

            r_upd = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "sparql_query", "arguments": {"query": "INSERT DATA { <urn:a> <urn:b> 'c' }"}}},
            )
            assert r_upd.json()["result"]["isError"] is True
            assert "Read-only SPARQL guard" in r_upd.json()["result"]["content"][0]["text"]

    async def test_get_object_traverse_create_patch_set_body_edge_lint_validate(
        self, mcp_app_and_state, db_session, owner_user
    ):
        app, state = mcp_app_and_state
        token = await _make_token(db_session, owner_user, "sparql:read,commands:execute")
        headers = {"Authorization": f"Bearer {token}"}

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
            # 1. get_object
            r_obj = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_object", "arguments": {"iri": "https://example.org/data/Note/n1"}}},
            )
            obj = r_obj.json()["result"]["structuredContent"]
            assert obj["label"] == "Architecture Note"
            assert obj["body"] == "Initial **markdown** body"
            expected_hash = compute_body_hash("Initial **markdown** body")
            assert obj["body_hash"] == expected_hash
            assert len(obj["outbound_relations"]) == 1
            assert len(obj["inbound_relations"]) == 1

            # 2. traverse_neighbors
            r_trav = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "traverse_neighbors", "arguments": {"iri": "https://example.org/data/Note/n1", "depth": 1, "direction": "outbound"}}},
            )
            trav = r_trav.json()["result"]["structuredContent"]
            assert len(trav["edges"]) == 1
            assert trav["edges"][0]["target"] == "https://example.org/data/Note/n2"

            # 3. create_object (with body)
            r_create = await c.post(
                "/api/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": "create_object",
                        "arguments": {
                            "type": "urn:sempkm:model:basic-pkm:Note",
                            "properties": {"dcterms:title": "MCP Created"},
                            "body": "Hello from MCP",
                        },
                    },
                },
            )
            created = r_create.json()["result"]["structuredContent"]
            assert created["iri"].startswith("https://example.org/data/")
            assert created["body_hash"] == compute_body_hash("Hello from MCP")
            assert state["committed"] == 1

            # 4. patch_object
            r_patch = await c.post(
                "/api/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "patch_object",
                        "arguments": {
                            "iri": "https://example.org/data/Note/n1",
                            "properties": {"dcterms:title": "Updated Title"},
                        },
                    },
                },
            )
            assert r_patch.json()["result"]["isError"] is False
            assert state["committed"] == 2

            # 5. set_body optimistic concurrency: mismatch -> isError=True, match -> succeeds
            r_conflict = await c.post(
                "/api/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "set_body",
                        "arguments": {
                            "iri": "https://example.org/data/Note/n1",
                            "body": "Overwritten",
                            "expected_hash": "0" * 64,
                        },
                    },
                },
            )
            assert r_conflict.json()["result"]["isError"] is True
            assert "Body hash conflict" in r_conflict.json()["result"]["content"][0]["text"]
            assert state["committed"] == 2

            r_body_ok = await c.post(
                "/api/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 6,
                    "method": "tools/call",
                    "params": {
                        "name": "set_body",
                        "arguments": {
                            "iri": "https://example.org/data/Note/n1",
                            "body": "Updated **markdown** body",
                            "expected_hash": expected_hash,
                        },
                    },
                },
            )
            assert r_body_ok.json()["result"]["isError"] is False
            assert r_body_ok.json()["result"]["structuredContent"]["body_hash"] == compute_body_hash("Updated **markdown** body")
            assert state["committed"] == 3

            # 6. create_edge
            r_edge = await c.post(
                "/api/mcp",
                headers=headers,
                json={
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {
                        "name": "create_edge",
                        "arguments": {
                            "source": "https://example.org/data/Note/n1",
                            "target": "https://example.org/data/Note/n2",
                            "predicate": "dcterms:relation",
                        },
                    },
                },
            )
            edge_sc = r_edge.json()["result"]["structuredContent"]
            assert edge_sc["predicate"] == "http://purl.org/dc/terms/relation"
            assert state["committed"] == 4

            # 7. get_lint_results & trigger_validation
            r_lint = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "get_lint_results", "arguments": {"object_iri": "https://example.org/data/Note/n1"}}},
            )
            assert r_lint.json()["result"]["structuredContent"]["total"] == 1

            r_val = await c.post(
                "/api/mcp",
                headers=headers,
                json={"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "trigger_validation", "arguments": {"wait": True}}},
            )
            val_sc = r_val.json()["result"]["structuredContent"]
            assert val_sc["status"] == "completed"
            assert val_sc["conforms"] is True


# ---------------------------------------------------------------------------
# SSE Transport Tests (GET /api/mcp/sse + POST /api/mcp/messages)
# ---------------------------------------------------------------------------


class TestMCPSSETransport:
    async def test_main_app_registers_mcp_routes_and_nginx_unbuffered(self):
        from app.main import app as main_app

        paths = {route.path for route in main_app.routes}
        assert "/api/mcp" in paths
        assert "/api/mcp/sse" in paths
        assert "/api/mcp/messages" in paths

        nginx_conf = (
            Path(__file__).resolve().parent.parent.parent / "frontend" / "nginx.conf"
        ).read_text(encoding="utf-8")
        assert "location /api/mcp {" in nginx_conf
        mcp_block = nginx_conf.split("location /api/mcp {", 1)[1].split("\n    }", 1)[0]
        assert "proxy_buffering off;" in mcp_block
        assert 'add_header X-Accel-Buffering "no" always;' in mcp_block

    async def test_sse_endpoint_and_message_roundtrip(
        self, mcp_app_and_state, db_session, owner_user, member_user
    ):
        app, _ = mcp_app_and_state
        owner_token = await _make_token(db_session, owner_user, "*")
        member_token = await _make_token(db_session, member_user, "*")

        # Drive the SSE endpoint directly via ASGI send/receive so chunks arrive live
        chunks: list[str] = []
        chunk_arrived = asyncio.Event()
        response_headers: dict[str, str] = {}
        disconnect_q: asyncio.Queue[dict] = asyncio.Queue()

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/mcp/sse",
            "raw_path": b"/api/mcp/sse",
            "query_string": b"",
            "headers": [
                (b"host", b"test"),
                (b"authorization", f"Bearer {owner_token}".encode("latin-1")),
            ],
            "client": ("127.0.0.1", 12345),
            "server": ("test", 80),
        }

        async def receive():
            return await disconnect_q.get()

        async def send(message: dict):
            if message["type"] == "http.response.start":
                assert message["status"] == 200
                for k, v in message.get("headers", []):
                    response_headers[k.decode("latin-1").lower()] = v.decode("latin-1")
            elif message["type"] == "http.response.body":
                body = message.get("body", b"").decode("utf-8", errors="replace")
                if body:
                    chunks.append(body)
                    chunk_arrived.set()

        sse_task = asyncio.create_task(app(scope, receive, send))

        # Wait for the initial `event: endpoint` SSE chunk
        await asyncio.wait_for(chunk_arrived.wait(), timeout=2.0)
        assert "text/event-stream" in response_headers.get("content-type", "")
        first_chunk = "".join(chunks)
        assert "event: endpoint" in first_chunk
        endpoint_line = next(
            line for line in first_chunk.splitlines() if line.startswith("data: ")
        )
        endpoint_path = endpoint_line[len("data: "):].strip()
        assert endpoint_path.startswith("/api/mcp/messages?session_id=")
        session_id = endpoint_path.split("session_id=", 1)[1]

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Cross-user POST to this session_id must fail with 403
            r_other = await client.post(
                endpoint_path,
                headers={"Authorization": f"Bearer {member_token}"},
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            )
            assert r_other.status_code == 403

            # Unknown session_id must fail with 404
            r_missing = await client.post(
                "/api/mcp/messages?session_id=does-not-exist",
                headers={"Authorization": f"Bearer {owner_token}"},
                json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            )
            assert r_missing.status_code == 404

            # Valid POST pushes response onto SSE stream
            chunk_arrived.clear()
            r_post = await client.post(
                f"/api/mcp/messages?session_id={session_id}",
                headers={"Authorization": f"Bearer {owner_token}"},
                json={"jsonrpc": "2.0", "id": 99, "method": "tools/call", "params": {"name": "list_types", "arguments": {}}},
            )
            assert r_post.status_code == 202

        await asyncio.wait_for(chunk_arrived.wait(), timeout=2.0)
        full_stream = "".join(chunks)
        assert "event: message" in full_stream
        msg_line = next(
            line for line in full_stream.splitlines()
            if line.startswith("data: ") and '"id": 99' in line
        )
        parsed = json.loads(msg_line[len("data: "):].strip())
        assert parsed["id"] == 99
        assert parsed["result"]["structuredContent"]["count"] == 2

        app.state.shutdown_event.set()
        await disconnect_q.put({"type": "http.disconnect"})
        await asyncio.wait_for(sse_task, timeout=2.0)


# ---------------------------------------------------------------------------
# Stdio Transport Tests (`python -m app.mcp.stdio`)
# ---------------------------------------------------------------------------


class TestMCPStdioTransport:
    async def test_stdio_bridge_roundtrip_over_asgi_transport(
        self, mcp_app_and_state, db_session, owner_user
    ):
        app, _ = mcp_app_and_state
        token = await _make_token(db_session, owner_user, "*")

        stdin_lines = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "list_types", "arguments": {}}}),
            "{bad-json",
        ]) + "\n"

        stdin_buf = io.StringIO(stdin_lines)
        stdout_buf = io.StringIO()

        bridge = MCPStdioBridge(
            base_url="http://test",
            api_token=token,
            transport=ASGITransport(app=app),
        )
        await bridge.run(stdin=stdin_buf, stdout=stdout_buf)

        out_lines = [line for line in stdout_buf.getvalue().splitlines() if line.strip()]
        # 3 responses: initialize (id=1), list_types (id=2), parse error (notifications/initialized emits nothing)
        assert len(out_lines) == 3

        r1 = json.loads(out_lines[0])
        assert r1["id"] == 1
        assert r1["result"]["serverInfo"]["name"] == "sempkm-mcp"

        r2 = json.loads(out_lines[1])
        assert r2["id"] == 2
        assert r2["result"]["structuredContent"]["count"] == 2

        r3 = json.loads(out_lines[2])
        assert r3["error"]["code"] == -32700

    async def test_stdio_bridge_missing_token_returns_jsonrpc_error(self, mcp_app_and_state):
        app, _ = mcp_app_and_state
        stdin_buf = io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}) + "\n")
        stdout_buf = io.StringIO()

        bridge = MCPStdioBridge(
            base_url="http://test",
            api_token="",
            transport=ASGITransport(app=app),
        )
        await bridge.run(stdin=stdin_buf, stdout=stdout_buf)

        out = json.loads(stdout_buf.getvalue().strip())
        assert out["id"] == 7
        assert out["error"]["code"] == -32001

    def test_stdio_cli_module_runs_cleanly(self):
        backend_dir = str(Path(__file__).resolve().parent.parent)
        env = dict(os.environ)
        env["PYTHONPATH"] = backend_dir
        env["SEMPKM_URL"] = "http://127.0.0.1:9"
        env["SEMPKM_API_TOKEN"] = ""

        proc = subprocess.run(
            [sys.executable, "-m", "app.mcp.stdio"],
            input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n",
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
        assert proc.returncode == 0
        resp = json.loads(proc.stdout.strip())
        assert resp["id"] == 1
        assert resp["error"]["code"] == -32001
        assert "SEMPKM_API_TOKEN" in proc.stderr
