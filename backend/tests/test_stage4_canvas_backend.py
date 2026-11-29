"""Stage 4 Track 4A tests: Spatial Canvas M-C4 Backend APIs, Interop, RDF Sync & Nginx SSE.

Covers:
1. POST /api/canvas/convo/turn SSE streaming (`markdown_delta`, `<canvas_ops>` extraction
   across arbitrary chunk boundaries, sanitization, and graceful unconfigured-LLM fallback).
2. GET /api/canvas/sessions/{session_id}/export-jsoncanvas &
   POST /api/canvas/sessions/import-jsoncanvas (Obsidian JSON Canvas 1.0 lossless round-trip
   + external plain `.canvas` import).
3. First-class `sempkm:Canvas` RDF backlink sync (`rdf_sync.py`, upsert on save/create/rename,
   stale removal, cleanup on delete, best-effort non-blocking on triplestore errors).
4. GET /api/canvas/htmx-block (`stat-card`, `object-embed`, `sparql-summary` zero-iframe HTML).
5. Stage 4 additive `CanvasNode` schema fields + v1 omission invariants.
6. Route registration order before `/{canvas_id}` and `nginx.conf` / `nginx.demo.conf` SSE checks.
"""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.canvas.convo import CanvasOpsStreamParser, sanitize_canvas_op
from app.canvas.jsoncanvas import (
    canvas_document_to_jsoncanvas,
    jsoncanvas_to_canvas_document,
    slugify_canvas_filename,
)
from app.canvas.rdf_sync import (
    DCTERMS_MODIFIED,
    DCTERMS_TITLE,
    SEMPKM_CANVAS_TYPE,
    SEMPKM_REFERENCES_OBJECT,
    build_delete_canvas_sparql,
    build_sync_canvas_sparql,
    extract_rdf_node_iris,
)
from app.canvas.router import (
    RDF_TYPE,
    api_router,
    get_canvas_icon_service,
    get_canvas_prefix_registry,
    get_canvas_service,
    router as canvas_router,
)
from app.canvas.schemas import CanvasNode
from app.canvas.service import CanvasService
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
)
from app.services.icons import IconService
from app.services.llm import LLMConfigService
from app.services.prefixes import PrefixRegistry
from app.services.shapes import NodeShapeForm, PropertyShape

REPO_ROOT = Path(__file__).resolve().parents[2]

NOTE_TYPE = "urn:sempkm:model:basic-pkm:Note"
PROJECT_TYPE = "urn:sempkm:model:basic-pkm:Project"
TASK_TYPE = "urn:sempkm:model:basic-pkm:Task"


def _make_user(role: str = "owner") -> User:
    return User(
        id=uuid.uuid4(),
        email="canvas-stage4@example.com",
        role=role,
    )


def _make_icon_service() -> IconService:
    svc = IconService(models_dir=None)
    svc.set_user_type_icons(
        {
            NOTE_TYPE: {"icon": "file-text", "color": "#0d9488"},
            PROJECT_TYPE: {"icon": "folder-kanban", "color": "#2563eb"},
            TASK_TYPE: {"icon": "check-square", "color": "#d97706"},
        }
    )
    return svc


def _make_prefix_registry() -> PrefixRegistry:
    reg = PrefixRegistry()
    reg.register_model_prefixes({"bpkm": "urn:sempkm:model:basic-pkm:"})
    return reg


@pytest.fixture
async def db_session():
    """Isolated in-memory SQLite AsyncSession for Stage 4 tests."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        yield session
    await engine.dispose()


def _build_test_app(
    *,
    user: User,
    db_session: AsyncSession | None = None,
    triplestore_client=None,
    label_service=None,
    shapes_service=None,
    icon_service: IconService | None = None,
    prefix_registry: PrefixRegistry | None = None,
) -> FastAPI:
    app = FastAPI()
    app.include_router(canvas_router)

    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_canvas_icon_service] = lambda: (
        icon_service or _make_icon_service()
    )
    app.dependency_overrides[get_canvas_prefix_registry] = lambda: (
        prefix_registry or _make_prefix_registry()
    )
    app.dependency_overrides[get_canvas_service] = lambda: CanvasService()

    if db_session is not None:
        async def _override_db():
            yield db_session

        app.dependency_overrides[get_db_session] = _override_db

    if triplestore_client is not None:
        app.dependency_overrides[get_triplestore_client] = lambda: triplestore_client
    if label_service is not None:
        app.dependency_overrides[get_label_service] = lambda: label_service
    if shapes_service is not None:
        app.dependency_overrides[get_shapes_service] = lambda: shapes_service

    return app


def _parse_sse_events(body_text: str) -> list[tuple[str, dict]]:
    """Parse SSE text into a list of (event_name, json_data) tuples."""
    events: list[tuple[str, dict]] = []
    for raw_block in body_text.strip().split("\n\n"):
        if not raw_block.strip():
            continue
        event_name = "message"
        data_lines: list[str] = []
        for line in raw_block.splitlines():
            if line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event_name, json.loads("\n".join(data_lines))))
    return events


class _FakeStreamResponse:
    """Async context manager mocking httpx streaming response."""

    def __init__(self, status_code: int, lines: list[str], error_text: str = "") -> None:
        self.status_code = status_code
        self._lines = lines
        self._error_text = error_text

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    async def aiter_lines(self):
        for line in self._lines:
            yield line

    async def aiter_text(self):
        if self._error_text:
            yield self._error_text


class _FakeAsyncClient:
    """Mock httpx.AsyncClient capturing outgoing stream requests."""

    def __init__(self, response: _FakeStreamResponse, captured: dict | None = None) -> None:
        self._response = response
        self._captured = captured

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False

    def stream(self, method: str, url: str, headers: dict | None = None, json: dict | None = None):
        if self._captured is not None:
            self._captured["method"] = method
            self._captured["url"] = url
            self._captured["headers"] = headers
            self._captured["json"] = json
        return self._response


# ---------------------------------------------------------------------------
# 1. Streaming AI Convo Turn SSE + <canvas_ops> parser
# ---------------------------------------------------------------------------


class TestConvoStreaming:
    def test_canvas_ops_stream_parser_strips_split_tags_char_by_char(self):
        full = (
            "## Key Insights\n\n- Alpha links to Beta.\n"
            "<canvas_ops>\n"
            '{"op": "spawn_cluster", "nodes": [{"tempId": "n1", "nodeType": "mindmap", '
            '"title": "Alpha Summary", "markdown": "- Bullet 1", "suggestedRdfType": "Note", '
            '"color": "teal"}], "edges": []}\n'
            "</canvas_ops>\n"
            "Done!"
        )
        parser = CanvasOpsStreamParser()
        emitted = "".join(parser.feed(ch) for ch in full) + parser.finalize()

        assert "<canvas_ops>" not in emitted
        assert "</canvas_ops>" not in emitted
        assert "spawn_cluster" not in emitted
        assert "## Key Insights" in emitted
        assert "Alpha links to Beta." in emitted
        assert "Done!" in emitted
        assert len(parser.raw_ops_blocks) == 1

        op = sanitize_canvas_op(parser.raw_ops_blocks[0])
        assert op is not None
        assert op["op"] == "spawn_cluster"
        assert len(op["nodes"]) == 1
        assert op["nodes"][0]["title"] == "Alpha Summary"

    def test_sanitize_canvas_op_handles_fences_invalid_json_and_bad_edges(self):
        assert sanitize_canvas_op("not valid json") is None
        assert sanitize_canvas_op('{"op": "drop_table", "nodes": []}') is None

        fenced = (
            "```json\n"
            '{"op": "spawn_cluster", "nodes": ['
            '{"tempId": "c1", "nodeType": "UNKNOWN", "title": "First", "markdown": "Body", "color": "javascript:alert(1)"},'
            '{"tempId": "c2", "nodeType": "sticky", "title": "Second", "markdown": "Todo", "color": "#f59e0b"}'
            '], "edges": ['
            '{"from": "c1", "to": "c2", "edgeKind": "mindmap-branch", "label": "next"},'
            '{"from": "c1", "to": "nonexistent", "edgeKind": "mindmap-branch", "label": "bad"}'
            "]}\n"
            "```"
        )
        op = sanitize_canvas_op(fenced)
        assert op is not None
        assert len(op["nodes"]) == 2
        assert op["nodes"][0]["nodeType"] == "mindmap"
        assert op["nodes"][0]["color"] == "teal"  # unsafe color sanitized
        assert op["nodes"][1]["nodeType"] == "sticky"
        assert op["nodes"][1]["color"] == "#f59e0b"
        assert len(op["edges"]) == 1
        assert op["edges"][0] == {
            "from": "c1",
            "to": "c2",
            "edgeKind": "mindmap-branch",
            "label": "next",
        }

    @pytest.mark.asyncio
    async def test_convo_turn_unconfigured_llm_graceful_fallback_with_spawn(self, db_session):
        user = _make_user()
        app = _build_test_app(user=user, db_session=db_session)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post(
                "/api/canvas/convo/turn",
                json={
                    "prompt": "Synthesize our Q3 architecture priorities",
                    "wiredNodes": [
                        {
                            "id": "urn:sempkm:obj:proj-1",
                            "uri": "urn:sempkm:obj:proj-1",
                            "title": "Spatial Canvas Roadmap",
                            "typeLabel": "Project",
                            "markdown": "Core goals for M-C4.",
                        },
                        {
                            "id": "draft_1",
                            "title": "Open Questions",
                            "nodeType": "mindmap",
                            "markdown": "How do portals sync?",
                        },
                    ],
                    "history": [],
                    "contextMode": "wired",
                    "spawnNodes": True,
                },
            )

        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers.get("content-type", "")
        assert resp.headers.get("cache-control") == "no-cache"
        assert resp.headers.get("x-accel-buffering") == "no"

        events = _parse_sse_events(resp.text)
        md_text = "".join(data["delta"] for name, data in events if name == "markdown_delta")
        op_events = [data for name, data in events if name == "canvas_op"]
        done_events = [data for name, data in events if name == "done"]

        assert "Spatial Canvas Roadmap" in md_text
        assert "Open Questions" in md_text
        assert "Configure an LLM in Settings → AI to enable live LLM responses" in md_text

        assert len(op_events) == 1
        assert op_events[0]["op"] == "spawn_cluster"
        assert 1 <= len(op_events[0]["nodes"]) <= 2
        assert len(done_events) == 1
        assert done_events[0]["model"] == "heuristic-fallback"
        assert done_events[0]["spawnedCount"] == len(op_events[0]["nodes"])

    @pytest.mark.asyncio
    async def test_convo_turn_unconfigured_isolated_no_spawn(self, db_session):
        user = _make_user()
        app = _build_test_app(user=user, db_session=db_session)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post(
                "/api/canvas/convo/turn",
                json={
                    "prompt": "Brainstorm isolated note",
                    "wiredNodes": [{"id": "n1", "title": "Secret Wired Card"}],
                    "contextMode": "isolated",
                    "spawnNodes": False,
                },
            )

        assert resp.status_code == 200
        events = _parse_sse_events(resp.text)
        md_text = "".join(data["delta"] for name, data in events if name == "markdown_delta")
        assert "Secret Wired Card" not in md_text
        assert not [data for name, data in events if name == "canvas_op"]
        done = [data for name, data in events if name == "done"][0]
        assert done["spawnedCount"] == 0

    @pytest.mark.asyncio
    async def test_convo_turn_configured_llm_streams_and_extracts_canvas_ops(self, db_session):
        user = _make_user()
        svc = LLMConfigService()
        await svc.save_config(
            db_session,
            api_base_url="http://mock-llm.local:11434",
            default_model="qwen2.5:14b",
        )

        # Split <canvas_ops> right in the middle of the tag across SSE chunks
        tokens = [
            "Here is your synthesis:\n\n",
            "- Connected **Alpha** to **Beta**.\n",
            "<can",
            'vas_ops>{"op": "spawn_cluster", "nodes": [',
            '{"tempId": "a1", "nodeType": "mindmap", "title": "Alpha-Beta Link", '
            '"markdown": "Shared architecture", "suggestedRdfType": "Concept", "color": "teal"},',
            '{"tempId": "a2", "nodeType": "sticky", "title": "Follow Up", '
            '"markdown": "- [ ] Verify backlinks", "suggestedRdfType": "Task", "color": "amber"}',
            '], "edges": [{"from": "a1", "to": "a2", "edgeKind": "mindmap-branch", "label": "action"}]}',
            "</canvas_ops>",
        ]
        sse_lines = [
            f"data: {json.dumps({'choices': [{'delta': {'content': tok}}]})}"
            for tok in tokens
        ] + ["data: [DONE]"]

        captured: dict = {}
        fake_resp = _FakeStreamResponse(200, sse_lines)
        app = _build_test_app(user=user, db_session=db_session)

        with patch("app.canvas.convo.httpx.AsyncClient", return_value=_FakeAsyncClient(fake_resp, captured)):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                resp = await ac.post(
                    "/api/canvas/convo/turn",
                    json={
                        "prompt": "Connect Alpha and Beta",
                        "wiredNodes": [{"id": "n1", "title": "Alpha"}],
                        "history": [{"role": "user", "content": "Earlier Q"}],
                        "contextMode": "wired",
                        "model": "default",
                        "spawnNodes": True,
                    },
                )

        assert resp.status_code == 200
        assert captured["url"] == "http://mock-llm.local:11434/v1/chat/completions"
        assert captured["json"]["model"] == "qwen2.5:14b"
        assert captured["json"]["stream"] is True

        events = _parse_sse_events(resp.text)
        md_text = "".join(data["delta"] for name, data in events if name == "markdown_delta")
        ops = [data for name, data in events if name == "canvas_op"]
        done = [data for name, data in events if name == "done"][0]

        assert "Here is your synthesis:" in md_text
        assert "Connected **Alpha** to **Beta**." in md_text
        assert "<canvas_ops>" not in md_text
        assert "spawn_cluster" not in md_text

        assert len(ops) == 1
        assert len(ops[0]["nodes"]) == 2
        assert ops[0]["nodes"][0]["tempId"] == "a1"
        assert ops[0]["edges"][0]["from"] == "a1"
        assert ops[0]["edges"][0]["to"] == "a2"
        assert done == {"model": "qwen2.5:14b", "spawnedCount": 2}

    @pytest.mark.asyncio
    async def test_convo_turn_upstream_error_degrades_gracefully(self, db_session):
        user = _make_user()
        svc = LLMConfigService()
        await svc.save_config(
            db_session,
            api_base_url="http://mock-llm.local:11434",
            default_model="gpt-4o",
        )
        fake_resp = _FakeStreamResponse(503, [], error_text="Service Unavailable")
        app = _build_test_app(user=user, db_session=db_session)

        with patch("app.canvas.convo.httpx.AsyncClient", return_value=_FakeAsyncClient(fake_resp)):
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                resp = await ac.post(
                    "/api/canvas/convo/turn",
                    json={"prompt": "Hello", "spawnNodes": True},
                )

        assert resp.status_code == 200
        events = _parse_sse_events(resp.text)
        md_text = "".join(data["delta"] for name, data in events if name == "markdown_delta")
        done = [data for name, data in events if name == "done"][0]
        assert "503" in md_text
        assert done["spawnedCount"] == 0


# ---------------------------------------------------------------------------
# 2. JSON Canvas 1.0 Export / Import Round-Trip
# ---------------------------------------------------------------------------


class TestJsonCanvasInterop:
    def test_slugify_canvas_filename(self):
        assert slugify_canvas_filename("Q3 Research Board!") == "q3-research-board"
        assert slugify_canvas_filename("   ") == "canvas"

    @pytest.mark.asyncio
    async def test_export_and_import_lossless_round_trip(self, db_session):
        user = _make_user()
        mock_ts = AsyncMock()
        mock_ts.update = AsyncMock()
        app = _build_test_app(user=user, db_session=db_session, triplestore_client=mock_ts)

        original_doc = {
            "schemaVersion": "2.0",
            "viewport": {"x": -120, "y": 48, "zoom": 0.9},
            "frames": [
                {
                    "id": "frame_1",
                    "title": "Architecture Cluster",
                    "mode": "group",
                    "x": 0,
                    "y": 0,
                    "width": 640,
                    "height": 420,
                    "color": "#0d9488",
                }
            ],
            "nodes": [
                {
                    "id": "urn:sempkm:obj:note-1",
                    "uri": "urn:sempkm:obj:note-1",
                    "title": "Core Design",
                    "x": 40,
                    "y": 60,
                    "width": 260,
                    "height": 180,
                    "marginNotes": "Double-check RDF backlinks",
                    "typeIri": NOTE_TYPE,
                    "typeColor": "#0d9488",
                },
                {
                    "id": "convo_1",
                    "uri": "",
                    "storage": "ephemeral",
                    "nodeType": "ai-convo",
                    "title": "AI Synthesis Thread",
                    "markdown": "> **Prompt:** Summarize\n\nKey takeaway.",
                    "x": 360,
                    "y": 60,
                    "width": 340,
                    "height": 330,
                    "convoMeta": {"contextMode": "wired", "model": "default", "spawnNodes": True, "turns": []},
                },
                {
                    "id": "portal_1",
                    "uri": "",
                    "storage": "ephemeral",
                    "nodeType": "portal",
                    "title": "Sub-Canvas",
                    "portalSessionId": "sess-xyz",
                    "portalMeta": {"nodeCount": 5},
                    "x": 360,
                    "y": 440,
                    "width": 260,
                    "height": 116,
                },
            ],
            "edges": [
                {
                    "id": "cw_1",
                    "source": "urn:sempkm:obj:note-1",
                    "target": "convo_1",
                    "edgeKind": "context-wire",
                    "label": "context wire",
                }
            ],
        }

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            create_resp = await ac.post(
                "/api/canvas/sessions",
                json={"name": "Q4 Architecture Map", "document": original_doc},
            )
            assert create_resp.status_code == 200
            session_id = create_resp.json()["session_id"]

            # Export to JSON Canvas 1.0
            export_resp = await ac.get(f"/api/canvas/sessions/{session_id}/export-jsoncanvas")
            assert export_resp.status_code == 200
            cd = export_resp.headers.get("content-disposition", "")
            assert 'attachment; filename="q4-architecture-map.canvas"' in cd

            jc = export_resp.json()
            assert "nodes" in jc and "edges" in jc
            types = [n["type"] for n in jc["nodes"]]
            assert types[0] == "group"  # frames exported first
            assert types.count("text") == 3

            rdf_jc = next(n for n in jc["nodes"] if n["id"] == "urn:sempkm:obj:note-1")
            assert rdf_jc["sempkm"]["uri"] == "urn:sempkm:obj:note-1"
            assert rdf_jc["sempkm"]["marginNotes"] == "Double-check RDF backlinks"

            convo_jc = next(n for n in jc["nodes"] if n["id"] == "convo_1")
            assert convo_jc["sempkm"]["convoMeta"]["contextMode"] == "wired"

            portal_jc = next(n for n in jc["nodes"] if n["id"] == "portal_1")
            assert portal_jc["sempkm"]["portalSessionId"] == "sess-xyz"

            assert jc["edges"][0]["fromNode"] == "urn:sempkm:obj:note-1"
            assert jc["edges"][0]["toNode"] == "convo_1"
            assert jc["edges"][0]["sempkm"]["edgeKind"] == "context-wire"

            # Import back into a brand-new session
            import_resp = await ac.post(
                "/api/canvas/sessions/import-jsoncanvas",
                json={"name": "Reimported Map", "jsonCanvas": jc},
            )
            assert import_resp.status_code == 200
            imp_data = import_resp.json()
            assert imp_data["name"] == "Reimported Map"
            assert imp_data["node_count"] == 3
            assert imp_data["edge_count"] == 1
            assert imp_data["frame_count"] == 1
            assert imp_data["session_id"] != session_id

            # Load imported session and verify lossless fidelity
            loaded_resp = await ac.get(f"/api/canvas/{imp_data['session_id']}")
            assert loaded_resp.status_code == 200
            loaded_doc = loaded_resp.json()["document"]
            assert len(loaded_doc["frames"]) == 1
            assert loaded_doc["frames"][0]["title"] == "Architecture Cluster"

            nodes_by_id = {n["id"]: n for n in loaded_doc["nodes"]}
            assert nodes_by_id["urn:sempkm:obj:note-1"]["uri"] == "urn:sempkm:obj:note-1"
            assert nodes_by_id["urn:sempkm:obj:note-1"]["marginNotes"] == "Double-check RDF backlinks"
            assert nodes_by_id["convo_1"]["convoMeta"]["contextMode"] == "wired"
            assert nodes_by_id["portal_1"]["portalSessionId"] == "sess-xyz"

    @pytest.mark.asyncio
    async def test_import_plain_obsidian_json_canvas_file(self, db_session):
        user = _make_user()
        app = _build_test_app(user=user, db_session=db_session)

        obsidian_canvas = {
            "nodes": [
                {
                    "id": "grp-1",
                    "type": "group",
                    "x": -40,
                    "y": -40,
                    "width": 520,
                    "height": 340,
                    "label": "Reading Notes",
                    "color": "4",
                },
                {
                    "id": "txt-1",
                    "type": "text",
                    "x": 0,
                    "y": 0,
                    "width": 240,
                    "height": 140,
                    "text": "# Graph Theory\n\nNodes and edges represent relationships.",
                },
                {
                    "id": "txt-2",
                    "type": "text",
                    "x": 280,
                    "y": 0,
                    "width": 240,
                    "height": 140,
                    "text": "Quick scratch note without heading",
                },
            ],
            "edges": [
                {
                    "id": "e-1",
                    "fromNode": "txt-1",
                    "toNode": "txt-2",
                    "label": "inspires",
                }
            ],
        }

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post(
                "/api/canvas/sessions/import-jsoncanvas",
                json={"name": "Obsidian Vault Canvas", "jsonCanvas": obsidian_canvas},
            )
            assert resp.status_code == 200
            data = resp.json()
            assert data["node_count"] == 2
            assert data["edge_count"] == 1
            assert data["frame_count"] == 1

            loaded = (await ac.get(f"/api/canvas/{data['session_id']}")).json()["document"]
            assert loaded["frames"][0]["title"] == "Reading Notes"
            assert loaded["frames"][0]["mode"] == "group"

            n1 = next(n for n in loaded["nodes"] if n["id"] == "txt-1")
            assert n1["storage"] == "ephemeral"
            assert n1["title"] == "Graph Theory"
            assert "Nodes and edges" in n1["markdown"]

            n2 = next(n for n in loaded["nodes"] if n["id"] == "txt-2")
            assert n2["storage"] == "ephemeral"
            assert n2["title"] == "Quick scratch note without heading"

            assert loaded["edges"][0]["source"] == "txt-1"
            assert loaded["edges"][0]["target"] == "txt-2"
            assert loaded["edges"][0]["label"] == "inspires"

    @pytest.mark.asyncio
    async def test_export_unknown_session_404_and_invalid_import_400(self, db_session):
        user = _make_user()
        app = _build_test_app(user=user, db_session=db_session)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            exp_resp = await ac.get("/api/canvas/sessions/nonexistent-id/export-jsoncanvas")
            assert exp_resp.status_code == 404

            bad_resp = await ac.post(
                "/api/canvas/sessions/import-jsoncanvas",
                json={"name": "Bad Canvas", "jsonCanvas": {"nodes": "not-a-list"}},
            )
            assert bad_resp.status_code == 400


# ---------------------------------------------------------------------------
# 3. First-Class sempkm:Canvas RDF Backlink Sync
# ---------------------------------------------------------------------------


class TestCanvasRdfBacklinkSync:
    def test_sparql_generation_includes_only_rdf_nodes_and_cleans_up(self):
        doc = {
            "nodes": [
                {"id": "urn:sempkm:obj:note-1", "uri": "urn:sempkm:obj:note-1", "title": "Note 1"},
                {"id": "https://example.org/data/Task/2", "title": "Task 2"},
                {"id": "draft_1", "storage": "ephemeral", "nodeType": "mindmap", "title": "Draft"},
                {"id": "convo_1", "storage": "ephemeral", "nodeType": "ai-convo", "title": "AI"},
                {"id": "portal_1", "storage": "ephemeral", "nodeType": "portal", "title": "Portal"},
            ]
        }
        iris = extract_rdf_node_iris(doc)
        assert iris == ["urn:sempkm:obj:note-1", "https://example.org/data/Task/2"]

        sparql = build_sync_canvas_sparql("sess-42", 'Research "Alpha"', doc, modified_iso="2026-11-28T20:00:00Z")
        assert "<urn:sempkm:canvas:sess-42>" in sparql
        assert f"<{RDF_TYPE}> <{SEMPKM_CANVAS_TYPE}>" in sparql
        assert f'<{DCTERMS_TITLE}> "Research \\"Alpha\\""' in sparql
        assert f"<{DCTERMS_MODIFIED}>" in sparql
        assert f"<{SEMPKM_REFERENCES_OBJECT}> <urn:sempkm:obj:note-1>" in sparql
        assert f"<{SEMPKM_REFERENCES_OBJECT}> <https://example.org/data/Task/2>" in sparql
        assert "draft_1" not in sparql
        assert "DELETE" in sparql and "INSERT" in sparql and "OPTIONAL" in sparql

        del_sparql = build_delete_canvas_sparql("sess-42")
        assert "DELETE" in del_sparql
        assert "<urn:sempkm:canvas:sess-42> ?p ?o" in del_sparql

    @pytest.mark.asyncio
    async def test_save_update_remove_and_delete_trigger_rdf_sync(self, db_session):
        user = _make_user()
        updates: list[str] = []
        mock_ts = AsyncMock()
        mock_ts.update = AsyncMock(side_effect=lambda q: updates.append(q))

        app = _build_test_app(user=user, db_session=db_session, triplestore_client=mock_ts)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            # 1. Create session with 2 RDF nodes
            res = await ac.post(
                "/api/canvas/sessions",
                json={
                    "name": "Sync Board",
                    "document": {
                        "nodes": [
                            {"id": "urn:sempkm:obj:n1", "uri": "urn:sempkm:obj:n1", "x": 0, "y": 0, "title": "N1"},
                            {"id": "urn:sempkm:obj:n2", "uri": "urn:sempkm:obj:n2", "x": 100, "y": 0, "title": "N2"},
                        ],
                        "edges": [],
                        "viewport": {"x": 0, "y": 0, "zoom": 1},
                    },
                },
            )
            assert res.status_code == 200
            sid = res.json()["session_id"]
            assert len(updates) == 1
            assert "<urn:sempkm:obj:n1>" in updates[-1]
            assert "<urn:sempkm:obj:n2>" in updates[-1]

            # 2. Save document removing n2 -> stale reference omitted in atomic DELETE/INSERT
            put_res = await ac.put(
                f"/api/canvas/{sid}",
                json={
                    "document": {
                        "nodes": [
                            {"id": "urn:sempkm:obj:n1", "uri": "urn:sempkm:obj:n1", "x": 0, "y": 0, "title": "N1"},
                        ],
                        "edges": [],
                        "viewport": {"x": 0, "y": 0, "zoom": 1},
                    }
                },
            )
            assert put_res.status_code == 200
            assert len(updates) == 2
            assert "<urn:sempkm:obj:n1>" in updates[-1]
            assert "<urn:sempkm:obj:n2>" not in updates[-1]

            # 3. Delete session -> cleanup SPARQL DELETE runs
            del_res = await ac.delete(f"/api/canvas/sessions/{sid}")
            assert del_res.status_code == 200
            assert len(updates) == 3
            assert f"<urn:sempkm:canvas:{sid}> ?p ?o" in updates[-1]
            assert "INSERT" not in updates[-1]

    @pytest.mark.asyncio
    async def test_rdf_sync_failure_never_breaks_user_settings_save(self, db_session):
        user = _make_user()
        broken_ts = AsyncMock()
        broken_ts.update = AsyncMock(side_effect=RuntimeError("Triplestore offline"))

        app = _build_test_app(user=user, db_session=db_session, triplestore_client=broken_ts)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            put_res = await ac.put(
                "/api/canvas/default",
                json={
                    "document": {
                        "nodes": [{"id": "urn:sempkm:obj:n1", "uri": "urn:sempkm:obj:n1", "x": 0, "y": 0, "title": "N1"}],
                        "edges": [],
                        "viewport": {"x": 0, "y": 0, "zoom": 1},
                    }
                },
            )
            assert put_res.status_code == 200
            get_res = await ac.get("/api/canvas/default")
            assert get_res.status_code == 200
            assert len(get_res.json()["document"]["nodes"]) == 1


# ---------------------------------------------------------------------------
# 4. Lightweight htmx Block Fragment Endpoint (GET /api/canvas/htmx-block)
# ---------------------------------------------------------------------------


class TestHtmxBlockEndpoint:
    @pytest.mark.asyncio
    async def test_stat_card_renders_live_counts_without_iframe(self):
        user = _make_user()
        mock_ts = AsyncMock()

        async def _fake_query(sparql: str):
            if "AS ?objects" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {"objects": {"value": "42"}, "types": {"value": "6"}}
                        ]
                    }
                }
            return {"results": {"bindings": [{"edges": {"value": "128"}}]}}

        mock_ts.query = AsyncMock(side_effect=_fake_query)
        app = _build_test_app(user=user, triplestore_client=mock_ts)

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/api/canvas/htmx-block", params={"block_type": "stat-card"})

        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("content-type", "")
        body = resp.text
        assert "<iframe" not in body.lower()
        assert 'data-block-type="stat-card"' in body
        assert ">42<" in body
        assert ">6<" in body
        assert ">128<" in body

    @pytest.mark.asyncio
    async def test_object_embed_renders_type_props_excerpt_and_safe_open_button(self):
        user = _make_user()
        target_iri = "urn:sempkm:obj:note-99"
        mock_ts = AsyncMock()
        mock_ts.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        {"p": {"value": RDF_TYPE}, "o": {"type": "uri", "value": NOTE_TYPE}},
                        {"p": {"value": "http://purl.org/dc/terms/title"}, "o": {"type": "literal", "value": 'Design <Note> "A"'}},
                        {"p": {"value": "urn:sempkm:model:basic-pkm:status"}, "o": {"type": "literal", "value": "Active"}},
                        {"p": {"value": "urn:sempkm:model:basic-pkm:tags"}, "o": {"type": "literal", "value": "canvas, rdf"}},
                        {"p": {"value": "urn:sempkm:body"}, "o": {"type": "literal", "value": "This is the note body excerpt for quick canvas preview."}},
                    ]
                }
            }
        )
        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={NOTE_TYPE: "Note Shape", target_iri: 'Design <Note> "A"'}
        )
        shapes_svc = AsyncMock()
        shapes_svc.get_form_for_type = AsyncMock(
            return_value=NodeShapeForm(
                shape_iri="urn:sempkm:model:basic-pkm:NoteShape",
                target_class=NOTE_TYPE,
                label="Note Shape",
                properties=[
                    PropertyShape(path="urn:sempkm:model:basic-pkm:status", name="Status", order=1.0),
                    PropertyShape(path="urn:sempkm:model:basic-pkm:tags", name="Tags", order=2.0),
                ],
            )
        )

        app = _build_test_app(
            user=user,
            triplestore_client=mock_ts,
            label_service=label_svc,
            shapes_service=shapes_svc,
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get(
                "/api/canvas/htmx-block",
                params={"block_type": "object-embed", "iri": target_iri},
            )

        assert resp.status_code == 200
        body = resp.text
        assert "<iframe" not in body.lower()
        assert "Note" in body
        assert "Note Shape" not in body
        assert "Design &lt;Note&gt; &quot;A&quot;" in body
        assert "Status" in body and "Active" in body
        assert "This is the note body excerpt" in body
        assert 'data-action="open-tab"' in body
        assert f'data-iri="{target_iri}"' in body

    @pytest.mark.asyncio
    async def test_sparql_summary_renders_top_8_objects_for_type_and_saved_query(self):
        user = _make_user()
        iris = [f"urn:sempkm:obj:task-{i}" for i in range(1, 10)]
        mock_ts = AsyncMock()

        async def _fake_query(sparql: str):
            if "urn:sempkm:queries" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "qtext": {"value": "SELECT ?s WHERE { ?s a <urn:sempkm:model:basic-pkm:Task> }"},
                                "qlabel": {"value": "Open Tasks"},
                            }
                        ]
                    }
                }
            if "VALUES ?s" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {"s": {"value": u}, "type": {"value": TASK_TYPE}, "src": {"value": "current"}}
                            for u in iris[:8]
                        ]
                    }
                }
            return {
                "head": {"vars": ["s"]},
                "results": {"bindings": [{"s": {"type": "uri", "value": u}} for u in iris]},
            }

        mock_ts.query = AsyncMock(side_effect=_fake_query)
        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                TASK_TYPE: "Task",
                **{u: f"Task Item {i}" for i, u in enumerate(iris, 1)},
            }
        )

        app = _build_test_app(user=user, triplestore_client=mock_ts, label_service=label_svc)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get(
                "/api/canvas/htmx-block",
                params={"block_type": "sparql-summary", "iri": "urn:sempkm:query:open-tasks"},
            )

        assert resp.status_code == 200
        body = resp.text
        assert "<iframe" not in body.lower()
        assert "Open Tasks" in body
        assert "Task Item 1" in body
        assert "Task Item 8" in body
        assert "Task Item 9" not in body  # Capped at top 8 rows

    @pytest.mark.asyncio
    async def test_htmx_block_validation_errors(self):
        user = _make_user()
        app = _build_test_app(user=user, triplestore_client=AsyncMock())
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            bad_type = await ac.get("/api/canvas/htmx-block", params={"block_type": "invalid"})
            assert bad_type.status_code == 400

            bad_obj = await ac.get("/api/canvas/htmx-block", params={"block_type": "object-embed", "iri": "not-an-iri"})
            assert bad_obj.status_code == 400


# ---------------------------------------------------------------------------
# 5. Stage 4 Schema Fields, Route Ordering & Nginx SSE Config
# ---------------------------------------------------------------------------


class TestStage4SchemasRoutingAndNginx:
    def test_canvas_node_stage4_fields_and_v1_omission_invariant(self):
        # Regular v1 RDF node omits all optional Stage 4 keys
        v1_node = CanvasNode(id="urn:sempkm:obj:n1", x=10, y=20, title="V1 Card", uri="urn:sempkm:obj:n1")
        dumped = v1_node.model_dump(exclude_none=True)
        for key in ("convoMeta", "portalSessionId", "portalMeta", "blockType", "blockConfig"):
            assert key not in dumped

        # Stage 4 nodes round-trip cleanly
        convo_node = CanvasNode(
            id="convo_1",
            x=100,
            y=100,
            title="AI Convo",
            storage="ephemeral",
            nodeType="ai-convo",
            convoMeta={"contextMode": "wired", "model": "default", "spawnNodes": True, "turns": []},
        )
        assert convo_node.convoMeta["contextMode"] == "wired"

        portal_node = CanvasNode(
            id="portal_1",
            x=200,
            y=200,
            title="Linked Canvas",
            storage="ephemeral",
            nodeType="portal",
            portalSessionId="sess-1",
            portalMeta={"nodeCount": 4},
        )
        assert portal_node.portalSessionId == "sess-1"

        block_node = CanvasNode(
            id="blk_1",
            x=300,
            y=300,
            title="Graph Stats",
            storage="ephemeral",
            nodeType="htmx-embed",
            blockType="stat-card",
            blockConfig={"typeIri": NOTE_TYPE},
        )
        assert block_node.blockType == "stat-card"
        assert block_node.blockConfig == {"typeIri": NOTE_TYPE}

    def test_all_stage4_routes_registered_before_canvas_id_catchall(self):
        route_paths = [route.path for route in api_router.routes]
        catchall_idx = route_paths.index("/api/canvas/{canvas_id}")

        for expected_path in (
            "/api/canvas/convo/turn",
            "/api/canvas/htmx-block",
            "/api/canvas/sessions/import-jsoncanvas",
            "/api/canvas/sessions/{session_id}/export-jsoncanvas",
        ):
            assert expected_path in route_paths, f"Missing route: {expected_path}"
            assert route_paths.index(expected_path) < catchall_idx, (
                f"{expected_path} must be registered before /api/canvas/{{canvas_id}}"
            )

    @pytest.mark.parametrize("filename", ["nginx.conf", "nginx.demo.conf"])
    def test_nginx_convo_turn_sse_and_preserved_invariants(self, filename: str):
        conf = (REPO_ROOT / "frontend" / filename).read_text(encoding="utf-8")

        pattern = re.compile(
            r"location\s+=\s+/api/canvas/convo/turn\s*\{(.*?)\n\s*\}",
            re.DOTALL,
        )
        match = pattern.search(conf)
        assert match is not None, f"Missing location = /api/canvas/convo/turn in {filename}"
        block = match.group(1)

        assert "proxy_buffering off;" in block
        assert "proxy_cache off;" in block
        assert "proxy_read_timeout 300s;" in block
        assert "proxy_set_header Host $http_host;" in block
        assert 'add_header X-Accel-Buffering "no" always;' in block
        assert 'add_header X-Content-Type-Options "nosniff" always;' in block
        assert 'add_header X-Frame-Options "DENY" always;' in block
        # Per-request nonce CSP is emitted by FastAPI CSPMiddleware (no duplicate nginx CSP)
        assert "Content-Security-Policy" not in block
        from app.middleware.csp import build_csp_header
        csp = build_csp_header("test-nonce", allow_same_origin_framing=False)
        assert "object-src 'none'" in csp
        assert "base-uri 'self'" in csp
        assert "form-action 'self'" in csp

        # Preserved global invariants (both nginx.conf and nginx.demo.conf use lazy Docker DNS)
        assert "absolute_redirect off;" in conf
        assert "proxy_set_header Host $host;" not in conf
        assert "resolver 127.0.0.11" in conf
        assert 'set $sempkm_api "api:8000";' in conf
        assert "proxy_pass http://$sempkm_api$request_uri;" in block
        if filename == "nginx.conf":
            assert "location /api/copilot/chat" in conf
            assert "location = /api/context/stream" in conf
            assert "location = /api/events/stream" in conf
