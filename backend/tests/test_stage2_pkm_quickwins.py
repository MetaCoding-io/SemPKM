"""Stage 2 Track 2C tests: PKM Quick Wins.

Covers:
1. Route registration on app.main.app (/api/objects/suggest, /browser/home, /browser/quick-capture)
2. GET /api/objects/suggest (auth, ranked SPARQL match, empty-query recent fallback,
   LuceneSail fallback & deduplication, error resilience, humanized type labels + icons)
3. GET /browser/home (auth, Quick Actions, Recent Objects, Starred Favorites with dangling filter,
   Saved Spatial Canvases, Onboarding card threshold, graceful failure handling)
4. GET /browser/quick-capture (auth, native <dialog>, ShapesService types, Note default vs fallback)
5. Template & asset wiring (workspace.html loads canvas.css, workspace-home.css, quick-capture.js,
   + Capture Explorer button, CANVASES Explorer section) + Jinja2 syntax validation
6. Frontend JS behavior via Node (quick-capture @slot:qc_1 batching, editor.js [[wikilink]]
   context detection & insertion without double-closing brackets, multi-tab openCanvasTab)
"""

from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import jinja2
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import User, UserSetting
from app.browser._helpers import get_icon_service
from app.browser.quickwins import (
    _humanize_type_label,
    _pick_default_note_type,
    _rank_suggestion,
    quickwins_api_router,
    quickwins_router,
)
from app.browser.router import router as browser_router
from app.canvas.service import CanvasService
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
)
from app.favorites.models import UserFavorite
from app.services.icons import IconService
from app.services.labels import LabelService
from app.services.prefixes import PrefixRegistry
from app.services.search import SearchResult

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"
JS_DIR = REPO_ROOT / "frontend" / "static" / "js"


def _make_user(role: str = "owner") -> User:
    return User(
        id=uuid.uuid4(),
        email="quickwins-test@example.com",
        role=role,
    )


def _make_icon_service() -> IconService:
    svc = IconService(models_dir=str(REPO_ROOT / "models"))
    return svc


def _make_templates() -> Jinja2Blocks:
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters["asset_url"] = lambda name: f"/static/{name}"
    return templates


async def _make_sqlite_session():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    return engine, factory


def _build_test_app(
    *,
    user: User | None = None,
    triplestore_client=None,
    label_service=None,
    shapes_service=None,
    icon_service=None,
    search_service=None,
    db_factory=None,
) -> FastAPI:
    app = FastAPI()
    app.state.templates = _make_templates()
    if search_service is not None:
        app.state.search_service = search_service

    app.include_router(quickwins_api_router)
    app.include_router(quickwins_router, prefix="/browser")

    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user

    if triplestore_client is not None:
        app.state.triplestore_client = triplestore_client
        app.dependency_overrides[get_triplestore_client] = lambda: triplestore_client

    if label_service is not None:
        app.dependency_overrides[get_label_service] = lambda: label_service

    if shapes_service is not None:
        app.dependency_overrides[get_shapes_service] = lambda: shapes_service

    if icon_service is not None:
        app.dependency_overrides[get_icon_service] = lambda: icon_service

    if db_factory is not None:
        async def _override_db():
            async with db_factory() as session:
                yield session

        app.dependency_overrides[get_db_session] = _override_db

    return app


# ---------------------------------------------------------------------------
# 1. Router Registration & Pure Helpers
# ---------------------------------------------------------------------------


class TestRouterRegistrationAndHelpers:
    def test_main_app_registers_quickwins_and_browser_routes(self):
        from app.main import app as main_app

        paths = {route.path for route in main_app.routes}
        assert "/api/objects/suggest" in paths
        assert "/browser/home" in paths
        assert "/browser/quick-capture" in paths
        assert "/browser/" in paths
        assert "/browser/favorites/list" in paths

    def test_browser_router_exposes_both_browser_and_api_routes(self):
        paths = {route.path for route in browser_router.routes}
        assert "/api/objects/suggest" in paths
        assert "/browser/home" in paths
        assert "/browser/quick-capture" in paths

    def test_humanize_type_label_strips_shape_and_camel_case(self):
        assert _humanize_type_label("urn:sempkm:model:basic-pkm:Note", "Note Shape") == "Note"
        assert _humanize_type_label("urn:sempkm:model:basic-pkm:ActionItem", None) == "Action Item"
        assert _humanize_type_label("", None) == "Object"

    def test_pick_default_note_type(self):
        types = [
            {"iri": "urn:sempkm:model:basic-pkm:Project", "label": "Project"},
            {"iri": "urn:sempkm:model:basic-pkm:Note", "label": "Note"},
        ]
        assert _pick_default_note_type(types)["label"] == "Note"

        no_note = [
            {"iri": "urn:sempkm:model:crm:Contact", "label": "Contact"},
            {"iri": "urn:sempkm:model:crm:Deal", "label": "Deal"},
        ]
        assert _pick_default_note_type(no_note)["label"] == "Contact"
        assert _pick_default_note_type([]) is None

    def test_rank_suggestion_orders_exact_prefix_word_contains(self):
        items = ["Super Arch", "Architecture Notes", "Arch", "Monarch"]
        ranked = sorted(items, key=lambda t: _rank_suggestion(t, "arch"))
        assert ranked == ["Arch", "Architecture Notes", "Super Arch", "Monarch"]


# ---------------------------------------------------------------------------
# 2. GET /api/objects/suggest
# ---------------------------------------------------------------------------


class TestObjectsSuggestEndpoint:
    @pytest.mark.asyncio
    async def test_suggest_requires_auth(self):
        client = MagicMock()
        app = _build_test_app(
            user=None,
            triplestore_client=client,
            label_service=LabelService(client, PrefixRegistry()),
            icon_service=_make_icon_service(),
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/api/objects/suggest?q=arch")
            assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_suggest_non_empty_query_ranks_and_enriches(self):
        client = MagicMock()
        client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        {
                            "iri": {"value": "https://example.org/data/monarch"},
                            "typeIri": {"value": "urn:sempkm:model:basic-pkm:Concept"},
                            "matchedLabel": {"value": "Monarch Butterfly"},
                        },
                        {
                            "iri": {"value": "https://example.org/data/arch-doc"},
                            "typeIri": {"value": "urn:sempkm:model:basic-pkm:Note"},
                            "matchedLabel": {"value": "Architecture Overview"},
                        },
                        {
                            "iri": {"value": "https://example.org/data/arch-exact"},
                            "typeIri": {"value": "urn:sempkm:model:basic-pkm:Project"},
                            "matchedLabel": {"value": "Arch"},
                        },
                    ]
                }
            }
        )
        label_service = MagicMock(spec=LabelService)
        label_service.resolve_batch = AsyncMock(
            return_value={
                "https://example.org/data/monarch": "Monarch Butterfly",
                "https://example.org/data/arch-doc": "Architecture Overview",
                "https://example.org/data/arch-exact": "Arch",
                "urn:sempkm:model:basic-pkm:Note": "Note Shape",
                "urn:sempkm:model:basic-pkm:Project": "Project",
                "urn:sempkm:model:basic-pkm:Concept": "Concept",
            }
        )

        app = _build_test_app(
            user=_make_user(),
            triplestore_client=client,
            label_service=label_service,
            icon_service=_make_icon_service(),
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/api/objects/suggest?q=arch&limit=10")
            assert resp.status_code == 200
            data = resp.json()

        assert len(data) == 3
        assert [item["title"] for item in data] == [
            "Arch",
            "Architecture Overview",
            "Monarch Butterfly",
        ]
        # Verify exact contract fields and stripped " Shape" suffix
        note_item = data[1]
        assert set(note_item.keys()) == {
            "iri",
            "title",
            "typeIri",
            "typeLabel",
            "typeIcon",
            "typeColor",
        }
        assert note_item["typeLabel"] == "Note"
        assert note_item["typeIcon"]
        assert note_item["typeColor"]

    @pytest.mark.asyncio
    async def test_suggest_empty_query_returns_recent_objects(self):
        client = MagicMock()
        client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        {
                            "iri": {"value": "https://example.org/data/n1"},
                            "typeIri": {"value": "urn:sempkm:model:basic-pkm:Note"},
                            "sortDate": {"value": "2026-11-28T05:00:00+00:00"},
                        },
                        {
                            "iri": {"value": "https://example.org/data/n2"},
                            "typeIri": {"value": "urn:sempkm:model:basic-pkm:Project"},
                            "sortDate": {"value": "2026-11-27T05:00:00+00:00"},
                        },
                    ]
                }
            }
        )
        label_service = MagicMock(spec=LabelService)
        label_service.resolve_batch = AsyncMock(
            return_value={
                "https://example.org/data/n1": "Newest Note",
                "https://example.org/data/n2": "Older Project",
                "urn:sempkm:model:basic-pkm:Note": "Note",
                "urn:sempkm:model:basic-pkm:Project": "Project",
            }
        )

        app = _build_test_app(
            user=_make_user(),
            triplestore_client=client,
            label_service=label_service,
            icon_service=_make_icon_service(),
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/api/objects/suggest?q=&limit=5")
            assert resp.status_code == 200
            data = resp.json()

        assert [item["title"] for item in data] == ["Newest Note", "Older Project"]

    @pytest.mark.asyncio
    async def test_suggest_merges_lucene_fallback_without_duplicates(self):
        client = MagicMock()
        client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        {
                            "iri": {"value": "https://example.org/data/a"},
                            "typeIri": {"value": "urn:sempkm:model:basic-pkm:Note"},
                            "matchedLabel": {"value": "Graph Query"},
                        }
                    ]
                }
            }
        )
        search_service = MagicMock()
        search_service.search = AsyncMock(
            return_value=[
                SearchResult(
                    iri="https://example.org/data/a",
                    type="urn:sempkm:model:basic-pkm:Note",
                    label="Graph Query",
                    snippet="...",
                    score=1.0,
                ),
                SearchResult(
                    iri="https://example.org/data/b",
                    type="urn:sempkm:model:basic-pkm:Note",
                    label="Knowledge Base",
                    snippet="mentions graph",
                    score=0.8,
                ),
            ]
        )
        label_service = MagicMock(spec=LabelService)
        label_service.resolve_batch = AsyncMock(
            return_value={
                "https://example.org/data/a": "Graph Query",
                "https://example.org/data/b": "Knowledge Base",
                "urn:sempkm:model:basic-pkm:Note": "Note",
            }
        )

        app = _build_test_app(
            user=_make_user(),
            triplestore_client=client,
            label_service=label_service,
            icon_service=_make_icon_service(),
            search_service=search_service,
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/api/objects/suggest?q=graph&limit=10")
            assert resp.status_code == 200
            data = resp.json()

        assert [item["iri"] for item in data] == [
            "https://example.org/data/a",
            "https://example.org/data/b",
        ]

    @pytest.mark.asyncio
    async def test_suggest_degrades_gracefully_on_triplestore_error(self):
        client = MagicMock()
        client.query = AsyncMock(side_effect=RuntimeError("RDF4J offline"))
        label_service = MagicMock(spec=LabelService)
        label_service.resolve_batch = AsyncMock(return_value={})

        app = _build_test_app(
            user=_make_user(),
            triplestore_client=client,
            label_service=label_service,
            icon_service=_make_icon_service(),
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/api/objects/suggest?q=test")
            assert resp.status_code == 200
            assert resp.json() == []


# ---------------------------------------------------------------------------
# 3. GET /browser/home
# ---------------------------------------------------------------------------


class TestWorkspaceHomeEndpoint:
    @pytest.mark.asyncio
    async def test_home_requires_auth(self):
        engine, factory = await _make_sqlite_session()
        try:
            client = MagicMock()
            app = _build_test_app(
                user=None,
                triplestore_client=client,
                label_service=LabelService(client, PrefixRegistry()),
                shapes_service=MagicMock(),
                icon_service=_make_icon_service(),
                db_factory=factory,
            )
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                resp = await ac.get("/browser/home")
                assert resp.status_code == 401
        finally:
            await engine.dispose()

    @pytest.mark.asyncio
    async def test_home_renders_sections_favorites_and_canvases_without_onboarding(self):
        engine, factory = await _make_sqlite_session()
        user = _make_user()
        try:
            async with factory() as session:
                session.add(user)
                session.add(
                    UserFavorite(
                        user_id=user.id,
                        object_iri="https://example.org/data/fav-1",
                    )
                )
                session.add(
                    UserFavorite(
                        user_id=user.id,
                        object_iri="https://example.org/data/dangling",
                    )
                )
                await session.commit()
                await CanvasService().save_session_as(
                    user.id,
                    "System Architecture",
                    {"nodes": [], "edges": [], "viewport": {"x": 0, "y": 0, "zoom": 1}},
                    session,
                )

            async def _fake_sparql(sparql: str):
                if "COUNT(DISTINCT ?iri)" in sparql:
                    return {"results": {"bindings": [{"count": {"value": "12"}}]}}
                if "VALUES ?iri" in sparql:
                    return {
                        "results": {
                            "bindings": [
                                {
                                    "iri": {"value": "https://example.org/data/fav-1"},
                                    "typeIri": {"value": "urn:sempkm:model:basic-pkm:Project"},
                                }
                            ]
                        }
                    }
                return {
                    "results": {
                        "bindings": [
                            {
                                "iri": {"value": "https://example.org/data/n1"},
                                "typeIri": {"value": "urn:sempkm:model:basic-pkm:Note"},
                                "sortDate": {"value": "2026-11-28T05:00:00+00:00"},
                            }
                        ]
                    }
                }

            client = MagicMock()
            client.query = AsyncMock(side_effect=_fake_sparql)

            label_service = MagicMock(spec=LabelService)
            label_service.resolve_batch = AsyncMock(
                return_value={
                    "https://example.org/data/n1": "Research Synthesis",
                    "https://example.org/data/fav-1": "SemPKM Roadmap",
                    "https://example.org/data/dangling": "https://example.org/data/dangling",
                    "urn:sempkm:model:basic-pkm:Note": "Note",
                    "urn:sempkm:model:basic-pkm:Project": "Project",
                }
            )

            shapes_service = MagicMock()
            shapes_service.get_types = AsyncMock(
                return_value=[
                    {"iri": "urn:sempkm:model:basic-pkm:Note", "label": "Note"},
                    {"iri": "urn:sempkm:model:basic-pkm:Project", "label": "Project"},
                ]
            )

            app = _build_test_app(
                user=user,
                triplestore_client=client,
                label_service=label_service,
                shapes_service=shapes_service,
                icon_service=_make_icon_service(),
                db_factory=factory,
            )
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                resp = await ac.get("/browser/home")
                assert resp.status_code == 200
                html = resp.text

            assert "Workspace Home" in html
            assert "Quick Capture" in html
            assert "Research Synthesis" in html
            assert "SemPKM Roadmap" in html
            assert "https://example.org/data/dangling" not in html
            assert "System Architecture" in html
            assert 'data-testid="wh-onboarding-card"' not in html
        finally:
            await engine.dispose()

    @pytest.mark.asyncio
    async def test_home_renders_onboarding_card_when_graph_is_empty(self):
        engine, factory = await _make_sqlite_session()
        user = _make_user()
        try:
            client = MagicMock()
            client.query = AsyncMock(return_value={"results": {"bindings": []}})
            label_service = MagicMock(spec=LabelService)
            label_service.resolve_batch = AsyncMock(return_value={})
            shapes_service = MagicMock()
            shapes_service.get_types = AsyncMock(return_value=[])

            app = _build_test_app(
                user=user,
                triplestore_client=client,
                label_service=label_service,
                shapes_service=shapes_service,
                icon_service=_make_icon_service(),
                db_factory=factory,
            )
            transport = ASGITransport(app=app)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                resp = await ac.get("/browser/home")
                assert resp.status_code == 200
                html = resp.text

            assert 'data-testid="wh-onboarding-card"' in html
            assert "Capture your first note" in html
            assert "Import an existing vault" in html
        finally:
            await engine.dispose()


# ---------------------------------------------------------------------------
# 4. GET /browser/quick-capture
# ---------------------------------------------------------------------------


class TestQuickCaptureEndpoint:
    @pytest.mark.asyncio
    async def test_quick_capture_requires_auth(self):
        shapes_service = MagicMock()
        shapes_service.get_types = AsyncMock(return_value=[])
        app = _build_test_app(
            user=None,
            shapes_service=shapes_service,
            icon_service=_make_icon_service(),
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/browser/quick-capture")
            assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_quick_capture_defaults_to_note_and_renders_dialog(self):
        shapes_service = MagicMock()
        shapes_service.get_types = AsyncMock(
            return_value=[
                {"iri": "urn:sempkm:model:basic-pkm:Project", "label": "Project"},
                {"iri": "urn:sempkm:model:basic-pkm:Note", "label": "Note"},
                {"iri": "urn:sempkm:model:basic-pkm:Person", "label": "Person"},
            ]
        )
        app = _build_test_app(
            user=_make_user(),
            shapes_service=shapes_service,
            icon_service=_make_icon_service(),
        )
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get("/browser/quick-capture")
            assert resp.status_code == 200
            html = resp.text

        assert 'class="sempkm-dialog sempkm-quick-capture"' in html
        assert 'data-default-type="urn:sempkm:model:basic-pkm:Note"' in html
        assert 'id="qc-type-select"' in html
        assert 'id="qc-title-input"' in html
        assert 'id="qc-body-input"' in html
        assert 'id="qc-create-open-btn"' in html


# ---------------------------------------------------------------------------
# 5. Template Wiring & Jinja2 Parsing
# ---------------------------------------------------------------------------


class TestTemplateWiring:
    def test_workspace_template_includes_stage2_assets_and_canvases_explorer(self):
        ws_html = (TEMPLATES_DIR / "browser" / "workspace.html").read_text(encoding="utf-8")
        assert "{{ 'canvas.css' | asset_url }}" in ws_html
        assert "{{ 'workspace-home.css' | asset_url }}" in ws_html
        assert "{{ 'quick-capture.js' | asset_url }}" in ws_html
        assert 'id="quick-capture-btn"' in ws_html
        assert 'id="section-canvases"' in ws_html
        assert 'hx-get="/browser/canvas/explorer"' in ws_html
        assert "explorer:open once" in ws_html
        assert "sempkm:canvas-saved" in ws_html

    def test_all_stage2_jinja_templates_parse_cleanly(self):
        env = jinja2.Environment()
        for rel in (
            "browser/workspace.html",
            "browser/workspace_home.html",
            "browser/partials/quick_capture_modal.html",
        ):
            src = (TEMPLATES_DIR / rel).read_text(encoding="utf-8")
            env.parse(src)


# ---------------------------------------------------------------------------
# 6. Frontend JS Logic Verification (Node)
# ---------------------------------------------------------------------------


class TestFrontendJsBehavior:
    def test_quick_capture_command_batch_builder(self):
        script = f"""
const fs = require('fs');
const vm = require('vm');
const sandbox = {{
  window: {{ SemPKM: {{}} }},
  document: {{ addEventListener: () => {{}} }},
  localStorage: {{ getItem: () => null, setItem: () => {{}} }},
  console,
}};
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync({json.dumps(str(JS_DIR / 'quick-capture.js'))}, 'utf8'), sandbox);

const fn = sandbox.window.SemPKM.buildQuickCaptureCommands;
const noBody = fn('urn:sempkm:model:basic-pkm:Note', '  Fleeting Thought  ', '   ');
const withBody = fn('urn:sempkm:model:basic-pkm:Note', 'Meeting Notes', 'See [[Roadmap]]');
console.log(JSON.stringify({{ noBody, withBody }}));
"""
        proc = subprocess.run(
            ["node", "-e", script],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(proc.stdout)
        assert out["noBody"] == [
            {
                "command": "object.create",
                "slot": "qc_1",
                "params": {
                    "type": "urn:sempkm:model:basic-pkm:Note",
                    "properties": {"dcterms:title": "Fleeting Thought"},
                },
            }
        ]
        assert out["withBody"] == [
            {
                "command": "object.create",
                "slot": "qc_1",
                "params": {
                    "type": "urn:sempkm:model:basic-pkm:Note",
                    "properties": {"dcterms:title": "Meeting Notes"},
                },
            },
            {
                "command": "body.set",
                "params": {
                    "iri": "@slot:qc_1",
                    "body": "See [[Roadmap]]",
                },
            },
        ]

    def test_editor_wikilink_context_and_insertion(self):
        editor_src = (JS_DIR / "editor.js").read_text(encoding="utf-8")
        # Strip ESM export keywords for quick vm test of pure helpers
        commonjs_src = editor_src.replace("export function ", "function ")
        script = f"""
const vm = require('vm');
const sandbox = {{
  window: {{ SemPKM: {{}} }},
  document: {{ body: {{ appendChild: () => {{}} }}, createElement: () => ({{}}) }},
  console,
}};
sandbox.globalThis = sandbox;
vm.runInNewContext({json.dumps(commonjs_src)}, sandbox);

const findCtx = sandbox.window.SemPKM.findWikilinkContext;
const buildIns = sandbox.window.SemPKM.buildWikilinkInsert;

const c1 = findCtx('Hello [[Arc', 11);
const c2 = findCtx('Embed ![[img', 12);
const c3 = findCtx('Done [[Closed]] more', 20);
const c4 = findCtx('Line1 [[open\\nLine2', 18);
const c5 = findCtx('Auto [[My]]', 9);
const insPlain = buildIns('Hello [[Arc', c1, {{ title: 'Architecture' }});
const insAutoClosed = buildIns('Auto [[My]]', c5, {{ title: 'My Note' }});
console.log(JSON.stringify({{ c1, c2, c3, c4, c5, insPlain, insAutoClosed }}));
"""
        proc = subprocess.run(
            ["node", "-e", script],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(proc.stdout)
        assert out["c1"] == {"from": 6, "queryFrom": 8, "to": 11, "query": "Arc"}
        assert out["c2"] is None
        assert out["c3"] is None
        assert out["c4"] is None
        assert out["insPlain"] == {
            "from": 6,
            "to": 11,
            "insert": "[[Architecture]]",
            "anchor": 22,
        }
        # Consumes trailing auto-closed `]]` so we never emit `[[My Note]]]]`
        assert out["insAutoClosed"] == {
            "from": 5,
            "to": 11,
            "insert": "[[My Note]]",
            "anchor": 16,
        }

    def test_editor_wikilink_insertion_all_bracket_states_zero_stray_brackets(self):
        editor_src = (JS_DIR / "editor.js").read_text(encoding="utf-8")
        commonjs_src = editor_src.replace("export function ", "function ")
        script = f"""
const vm = require('vm');
const sandbox = {{
  window: {{ SemPKM: {{}} }},
  document: {{ body: {{ appendChild: () => {{}} }}, createElement: () => ({{}}) }},
  console,
}};
sandbox.globalThis = sandbox;
vm.runInNewContext({json.dumps(commonjs_src)}, sandbox);

const findCtx = sandbox.window.SemPKM.findWikilinkContext;
const buildIns = sandbox.window.SemPKM.buildWikilinkInsert;

function applyCase(doc, cursor, item) {{
  const ctx = findCtx(doc, cursor);
  if (!ctx) return {{ ctx: null, result: null }};
  const spec = buildIns(doc, ctx, item);
  const result = doc.slice(0, spec.from) + spec.insert + doc.slice(spec.to);
  return {{ ctx, spec, result }};
}}

const item = {{ title: 'Architecture Overview', iri: 'urn:sempkm:model:basic-pkm:arch' }};
console.log(JSON.stringify({{
  emptyAutoClosed: applyCase('[[]]', 2, item),
  typedAutoClosed: applyCase('[[Arch]]', 6, item),
  noAutoClose: applyCase('[[Arch', 6, item),
  singleTrailingBracket: applyCase('[[Arch]', 6, item),
  spaceBeforeDoubleClose: applyCase('[[Arch ]]', 6, item),
  spaceBeforeSingleClose: applyCase('[[ ]', 2, item),
  cursorInsideExisting: applyCase('See [[Ar|ch]] next'.replace('|', ''), 8, item),
  preservesFollowingWikilink: applyCase('See [[Arch and [[Other]]', 10, item),
  preservesOuterBracket: applyCase('[outer [[Arch]]]', 13, item),
}}));
"""
        proc = subprocess.run(
            ["node", "-e", script],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(proc.stdout)
        assert out["emptyAutoClosed"]["result"] == "[[Architecture Overview]]"
        assert out["typedAutoClosed"]["result"] == "[[Architecture Overview]]"
        assert out["noAutoClose"]["result"] == "[[Architecture Overview]]"
        assert out["singleTrailingBracket"]["result"] == "[[Architecture Overview]]"
        assert out["spaceBeforeDoubleClose"]["result"] == "[[Architecture Overview]]"
        assert out["spaceBeforeSingleClose"]["result"] == "[[Architecture Overview]]"
        assert out["cursorInsideExisting"]["result"] == "See [[Architecture Overview]] next"
        assert out["preservesFollowingWikilink"]["result"] == "See [[Architecture Overview]] and [[Other]]"
        assert out["preservesOuterBracket"]["result"] == "[outer [[Architecture Overview]]]"

    def test_markdown_render_wikilinks_dompurify_and_click_navigation(self):
        md_src = (JS_DIR / "markdown-render.js").read_text(encoding="utf-8")
        script = f"""
const vm = require('vm');

// Minimal faithful Marked + DOMPurify harness (independent of node_modules)
class FakeMarked {{
  constructor() {{ this.extensions = []; }}
  use(cfg) {{
    if (cfg && Array.isArray(cfg.extensions)) {{
      this.extensions.push(...cfg.extensions);
    }}
  }}
  parse(text) {{
    const ext = this.extensions.find((e) => e.name === 'sempkmWikilink');
    // Skip fenced code blocks and inline backtick code spans like real Marked
    const parts = text.split(/(```[\\s\\S]*?```|`[^`]+`)/g);
    const rendered = parts.map((chunk) => {{
      if (chunk.startsWith('`')) return '<code>' + chunk.replace(/^`+|`+$/g, '') + '</code>';
      let out = '';
      let rest = chunk;
      while (rest.length > 0) {{
        const idx = ext ? ext.start(rest) : undefined;
        if (idx === undefined || idx < 0) {{
          out += rest;
          break;
        }}
        if (idx > 0) {{
          out += rest.slice(0, idx);
          rest = rest.slice(idx);
        }}
        const tok = ext.tokenizer(rest);
        if (tok && tok.type === 'sempkmWikilink') {{
          out += ext.renderer(tok);
          rest = rest.slice(tok.raw.length);
        }} else if (tok && tok.type === 'text') {{
          out += tok.text;
          rest = rest.slice(tok.raw.length);
        }} else {{
          out += rest[0];
          rest = rest.slice(1);
        }}
      }}
      return out;
    }}).join('');
    return '<p>' + rendered + '</p>';
  }}
}}

const dompurifyCalls = [];
const openedTabs = [];
const toasts = [];
let clickHandler = null;

const sandbox = {{
  window: {{
    SemPKM: {{
      openTab: (iri, title) => openedTabs.push({{ iri, title }}),
      showToast: (msg) => toasts.push(msg),
    }},
    fetch: async (url) => {{
      if (String(url).startsWith('/api/objects/suggest')) {{
        if (String(url).includes('Architecture%20Overview')) {{
          return {{
            ok: true,
            json: async () => [{{ iri: 'urn:sempkm:note:arch', title: 'Architecture Overview' }}],
          }};
        }}
        return {{ ok: true, json: async () => [] }};
      }}
      return {{ ok: true, json: async () => ({{ resolved: {{}} }}) }};
    }},
  }},
  document: {{
    addEventListener: (evt, fn) => {{ if (evt === 'click') clickHandler = fn; }},
    getElementById: () => null,
  }},
  marked: {{ Marked: FakeMarked }},
  DOMPurify: {{
    sanitize: (html, cfg) => {{
      dompurifyCalls.push({{ html, cfg }});
      // Simulate DOMPurify stripping inline handlers & javascript: hrefs while preserving data-wikilink-*
      return html.replace(/\\son\\w+="[^"]*"/gi, '').replace(/href="javascript:[^"]*"/gi, 'href="#"');
    }},
  }},
  console,
  encodeURIComponent,
}};
sandbox.globalThis = sandbox;
vm.runInNewContext({json.dumps(md_src)}, sandbox);

const renderHtml = sandbox.window.SemPKM.renderMarkdownToHtml;
const htmlPlain = renderHtml('See [[Architecture Overview]] now');
const htmlIri = renderHtml('See [[urn:sempkm:model:basic-pkm:note-1|Architecture Overview]]');
const htmlIriFrag = renderHtml('Ref [[https://example.org/ns#Item|My Item]]');
const htmlAlias = renderHtml('See [[Architecture Overview|Arch]] and [[Architecture Overview#Decisions]]');
const htmlProtected = renderHtml('Embed ![[img.png]] and `[[Code Link]]` and ```\\n[[Block Link]]\\n```');
const htmlXss = renderHtml('[[<img src=x onerror=alert(1)>]]');

function makeLink(attrs) {{
  const classes = new Set();
  const map = Object.assign({{}}, attrs);
  return {{
    attrs: map,
    textContent: map._text || '',
    classList: {{
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
    }},
    getAttribute: (k) => (k in map ? map[k] : null),
    setAttribute: (k, v) => {{ map[k] = v; }},
    closest: (sel) => (sel === 'a.sempkm-wikilink' ? thisLink : null),
  }};
  var thisLink;
}}

function makeAnchor(attrs) {{
  const classes = new Set();
  const map = Object.assign({{}}, attrs);
  const el = {{
    attrs: map,
    textContent: map._text || '',
    classList: {{
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      contains: (c) => classes.has(c),
    }},
    getAttribute: (k) => (k in map ? map[k] : null),
    setAttribute: (k, v) => {{ map[k] = v; }},
  }};
  el.closest = (sel) => (sel === 'a.sempkm-wikilink' ? el : null);
  return el;
}}

(async () => {{
  const iriAnchor = makeAnchor({{ 'data-wikilink-iri': 'urn:sempkm:direct', 'data-wikilink-title': 'Direct Note', _text: 'Direct Note' }});
  clickHandler({{ target: iriAnchor, preventDefault: () => {{}} }});

  const titleAnchor = makeAnchor({{ 'data-wikilink-title': 'Architecture Overview', _text: 'Architecture Overview' }});
  clickHandler({{ target: titleAnchor, preventDefault: () => {{}} }});

  const missingAnchor = makeAnchor({{ 'data-wikilink-title': 'Does Not Exist', _text: 'Does Not Exist' }});
  clickHandler({{ target: missingAnchor, preventDefault: () => {{}} }});

  await new Promise((r) => setTimeout(r, 20));
  console.log(JSON.stringify({{
    htmlPlain,
    htmlIri,
    htmlIriFrag,
    htmlAlias,
    htmlProtected,
    htmlXss,
    dompurifyAddAttr: dompurifyCalls[0] && dompurifyCalls[0].cfg && dompurifyCalls[0].cfg.ADD_ATTR,
    openedTabs,
    toasts,
    cachedIriOnTitleAnchor: titleAnchor.getAttribute('data-wikilink-iri'),
  }}));
}})();
"""
        proc = subprocess.run(
            ["node", "-e", script],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(proc.stdout)
        assert (
            '<a href="#" class="sempkm-wikilink" data-wikilink-title="Architecture Overview">Architecture Overview</a>'
            in out["htmlPlain"]
        )
        assert "[[Architecture Overview]]" not in out["htmlPlain"]
        assert (
            '<a href="#" class="sempkm-wikilink" data-wikilink-iri="urn:sempkm:model:basic-pkm:note-1" data-wikilink-title="Architecture Overview">Architecture Overview</a>'
            in out["htmlIri"]
        )
        assert 'data-wikilink-iri="https://example.org/ns#Item"' in out["htmlIriFrag"]
        assert ">My Item</a>" in out["htmlIriFrag"]
        assert (
            '<a href="#" class="sempkm-wikilink" data-wikilink-title="Architecture Overview">Arch</a>'
            in out["htmlAlias"]
        )
        assert (
            '<a href="#" class="sempkm-wikilink" data-wikilink-title="Architecture Overview">Architecture Overview#Decisions</a>'
            in out["htmlAlias"]
        )
        assert "![[img.png]]" in out["htmlProtected"]
        assert "sempkm-wikilink" not in out["htmlProtected"]
        assert "<img" not in out["htmlXss"]
        assert "&lt;img src=x onerror=alert(1)&gt;" in out["htmlXss"]
        assert out["dompurifyAddAttr"] == ["data-wikilink-iri", "data-wikilink-title"]
        assert out["openedTabs"] == [
            {"iri": "urn:sempkm:direct", "title": "Direct Note"},
            {"iri": "urn:sempkm:note:arch", "title": "Architecture Overview"},
        ]
        assert out["cachedIriOnTitleAnchor"] == "urn:sempkm:note:arch"
        assert any("Does Not Exist" in msg for msg in out["toasts"])

    def test_workspace_home_watermark_uses_direct_fetch_and_handles_errors(self):
        layout_src = (JS_DIR / "workspace-layout.js").read_text(encoding="utf-8")
        script = f"""
const vm = require('vm');

let capturedWatermarkFactory = null;
const htmxAjaxCalls = [];
const htmxProcessCalls = [];
const lucideCalls = [];
const fetchCalls = [];
let fetchMode = 'ok';

function makeElement(tag) {{
  const attrs = {{}};
  const listeners = {{}};
  return {{
    tagName: tag.toUpperCase(),
    className: '',
    innerHTML: '',
    isConnected: true,
    style: {{ setProperty: () => {{}} }},
    dataset: {{}},
    setAttribute: (k, v) => {{ attrs[k] = v; }},
    getAttribute: (k) => attrs[k] || null,
    addEventListener: (evt, fn) => {{ listeners[evt] = fn; }},
    removeEventListener: (evt, fn) => {{ if (listeners[evt] === fn) delete listeners[evt]; }},
    appendChild: (node) => {{
      if (node && node._text !== undefined) this.innerHTML += node._text;
    }},
    querySelectorAll: () => [],
    _listeners: listeners,
    _attrs: attrs,
  }};
}}

class FakeDockview {{
  constructor(container, opts) {{
    capturedWatermarkFactory = opts.createWatermarkComponent;
    this.panels = [];
  }}
  onDidLayoutChange() {{}}
  onDidActivePanelChange() {{}}
  onDidRemovePanel() {{}}
  toJSON() {{ return {{ grid: {{}}, panels: [] }}; }}
  fromJSON() {{}}
}}

const sandbox = {{
  window: {{
    SemPKM: {{}},
    'dockview-core': {{ DockviewComponent: FakeDockview }},
    htmx: {{
      ajax: (...args) => {{ htmxAjaxCalls.push(args); return Promise.resolve(); }},
      process: (el) => {{ htmxProcessCalls.push(el); }},
    }},
    lucide: {{
      createIcons: (opts) => {{ lucideCalls.push(opts); }},
    }},
    fetch: async (url, opts) => {{
      fetchCalls.push({{ url, opts }});
      if (fetchMode === 'ok') {{
        return {{
          ok: true,
          status: 200,
          redirected: false,
          url: '/browser/home',
          text: async () => '<div class="workspace-home">Loaded Home</div>',
        }};
      }}
      if (fetchMode === '500') {{
        return {{ ok: false, status: 500, redirected: false, url: '/browser/home', text: async () => 'err' }};
      }}
      if (fetchMode === 'network') {{
        throw new Error('Network offline');
      }}
      return {{ ok: false, status: 401, redirected: false, url: '/browser/home', text: async () => '' }};
    }},
    location: {{ href: 'http://localhost:4000/browser/' }},
    addEventListener: () => {{}},
  }},
  document: {{
    body: {{ addEventListener: () => {{}} }},
    addEventListener: () => {{}},
    getElementById: (id) => (id === 'editor-groups-container' ? makeElement('div') : null),
    createElement: (tag) => {{
      const el = makeElement(tag);
      el.appendChild = (node) => {{
        if (node && node._text !== undefined) {{
          el.innerHTML = String(node._text)
            .replace(/&/g, '&amp;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;');
        }}
      }};
      return el;
    }},
    createTextNode: (t) => ({{ _text: t }}),
    querySelectorAll: () => [],
  }},
  localStorage: {{ getItem: () => null, setItem: () => {{}}, removeItem: () => {{}} }},
  sessionStorage: {{ getItem: () => null, removeItem: () => {{}} }},
  AbortController,
  setTimeout,
  clearTimeout,
  URL,
  console,
}};
sandbox.globalThis = sandbox;
sandbox.fetch = sandbox.window.fetch;
vm.runInNewContext({json.dumps(layout_src)}, sandbox);
sandbox.window.SemPKM.initWorkspaceLayout();

(async () => {{
  // 1. Two simultaneous empty watermarks both load cleanly via direct fetch (NOT htmx.ajax)
  const wm1 = capturedWatermarkFactory();
  const wm2 = capturedWatermarkFactory();
  wm1.init();
  wm2.init();
  await new Promise((r) => setTimeout(r, 20));
  const wm1HtmlOk = wm1.element.innerHTML;
  const wm2HtmlOk = wm2.element.innerHTML;

  // 2. HTTP 500 renders actionable error fallback with Retry button (no stuck skeleton)
  fetchMode = '500';
  const wmErr = capturedWatermarkFactory();
  wmErr.init();
  await new Promise((r) => setTimeout(r, 20));
  const errHtml = wmErr.element.innerHTML;

  // 3. Clicking Retry button recovers when server comes back
  fetchMode = 'ok';
  const retryBtn = {{
    getAttribute: (k) => (k === 'data-wh-action' ? 'retry-home' : null),
    closest: (sel) => (sel === '[data-wh-action]' ? retryBtn : null),
  }};
  wmErr.element._listeners.click({{
    target: retryBtn,
    currentTarget: wmErr.element,
    preventDefault: () => {{}},
  }});
  await new Promise((r) => setTimeout(r, 20));
  const recoveredHtml = wmErr.element.innerHTML;

  // 4. Clean disposal
  wm1.dispose();
  wm2.dispose();
  wmErr.dispose();

  console.log(JSON.stringify({{
    htmxAjaxCallsCount: htmxAjaxCalls.length,
    htmxProcessCallsCount: htmxProcessCalls.length,
    lucideCallsCount: lucideCalls.length,
    fetchUrls: fetchCalls.map((c) => c.url),
    firstFetchHeaders: fetchCalls[0] && fetchCalls[0].opts && fetchCalls[0].opts.headers,
    firstFetchCreds: fetchCalls[0] && fetchCalls[0].opts && fetchCalls[0].opts.credentials,
    wm1HtmlOk,
    wm2HtmlOk,
    errHtml,
    recoveredHtml,
  }}));
}})();
"""
        proc = subprocess.run(
            ["node", "-e", script],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(proc.stdout)
        assert out["htmxAjaxCallsCount"] == 0, "Must use direct fetch, never htmx.ajax on document.body"
        assert out["firstFetchCreds"] == "same-origin"
        assert out["firstFetchHeaders"]["HX-Request"] == "true"
        assert "Loaded Home" in out["wm1HtmlOk"]
        assert "Loaded Home" in out["wm2HtmlOk"]
        assert out["htmxProcessCallsCount"] >= 3
        assert out["lucideCallsCount"] >= 3
        assert 'data-testid="workspace-home-error"' in out["errHtml"]
        assert 'data-wh-action="retry-home"' in out["errHtml"]
        assert "workspace-home-loading" not in out["errHtml"]
        assert "Loaded Home" in out["recoveredHtml"]

    def test_open_canvas_tab_preserves_default_and_supports_named_sessions(self):
        workspace_js = (JS_DIR / "workspace.js").read_text(encoding="utf-8")
        layout_js = (JS_DIR / "workspace-layout.js").read_text(encoding="utf-8")
        assert "special:canvas:' + normalizedId" in workspace_js
        assert "'special:canvas'" in workspace_js
        assert "params.params.sessionId" in layout_js
        assert "/browser/canvas?session_id=" in layout_js
        assert "S.openCanvasTab(p.sessionId, entry.label)" in layout_js

    def test_editor_wikilink_capture_phase_keydown_precedence_and_teardown(self):
        editor_src = (JS_DIR / "editor.js").read_text(encoding="utf-8")
        commonjs_src = editor_src.replace("export function ", "function ")
        script = f"""
const vm = require('vm');

function makeNode(tag) {{
  const listeners = [];
  const attrs = {{}};
  const classes = new Set();
  const children = [];
  const node = {{
    tagName: tag.toUpperCase(),
    className: '',
    hidden: false,
    isConnected: false,
    parentNode: null,
    style: {{ setProperty: () => {{}} }},
    offsetWidth: 260,
    offsetHeight: 160,
    children,
    _listeners: listeners,
    setAttribute(k, v) {{ attrs[k] = v; }},
    getAttribute(k) {{ return k in attrs ? attrs[k] : null; }},
    hasAttribute(k) {{ return k in attrs; }},
    appendChild(child) {{
      child.parentNode = node;
      child.isConnected = true;
      children.push(child);
      return child;
    }},
    removeChild(child) {{
      const idx = children.indexOf(child);
      if (idx !== -1) children.splice(idx, 1);
      child.parentNode = null;
      child.isConnected = false;
    }},
    addEventListener(type, fn, opts) {{
      const capture = typeof opts === 'boolean' ? opts : Boolean(opts && opts.capture);
      listeners.push({{ type, fn, capture }});
    }},
    removeEventListener(type, fn, opts) {{
      const capture = typeof opts === 'boolean' ? opts : Boolean(opts && opts.capture);
      const idx = listeners.findIndex((l) => l.type === type && l.fn === fn && l.capture === capture);
      if (idx !== -1) listeners.splice(idx, 1);
    }},
    querySelectorAll(sel) {{
      if (sel === '.sempkm-wikilink-option') {{
        return children.filter((c) => c.className.includes('sempkm-wikilink-option'));
      }}
      return [];
    }},
    classList: {{
      toggle(c, force) {{
        if (force) classes.add(c); else classes.delete(c);
        const parts = node.className.split(/\\s+/).filter(Boolean).filter((p) => p !== c);
        if (force) parts.push(c);
        node.className = parts.join(' ');
      }},
    }},
    dispatchDomKeydown(key) {{
      const ev = {{
        key,
        defaultPrevented: false,
        propagationStopped: false,
        immediatePropagationStopped: false,
        preventDefault() {{ this.defaultPrevented = true; }},
        stopPropagation() {{ this.propagationStopped = true; }},
        stopImmediatePropagation() {{ this.immediatePropagationStopped = true; }},
      }};
      // WHATWG DOM spec: capture-phase listeners execute before bubble-phase listeners
      const ordered = [
        ...listeners.filter((l) => l.type === 'keydown' && l.capture),
        ...listeners.filter((l) => l.type === 'keydown' && !l.capture),
      ];
      for (const l of ordered) {{
        l.fn(ev);
        if (ev.immediatePropagationStopped) break;
      }}
      return ev;
    }},
  }};
  Object.defineProperty(node, 'innerHTML', {{
    get() {{ return ''; }},
    set(val) {{
      if (val === '') {{
        children.forEach((c) => {{ c.parentNode = null; c.isConnected = false; }});
        children.length = 0;
      }}
    }},
  }});
  return node;
}}

const body = makeNode('body');
body.isConnected = true;
const container = makeNode('div');
container.isConnected = true;

let capturedDomEventHandlersSpec = null;
let capturedUpdateListener = null;
const cmBubbleKeydowns = [];

class FakeEditorView {{
  constructor(cfg) {{
    this._doc = cfg.state.doc;
    this._head = 0;
    this.contentDOM = makeNode('div');
    this.dom = makeNode('div');
    this.destroyed = false;
    // Mirror @codemirror/view: CM attaches keydown in bubble phase (capture: false)
    this.contentDOM.addEventListener('keydown', (e) => {{
      cmBubbleKeydowns.push(e.key);
    }}, false);
    this.state = {{
      doc: {{ toString: () => this._doc }},
      selection: {{ main: {{ empty: true, head: this._head, from: this._head, to: this._head }} }},
    }};
  }}
  coordsAtPos() {{ return {{ left: 100, top: 100, bottom: 120 }}; }}
  focus() {{}}
  destroy() {{ this.destroyed = true; }}
  dispatch(tr) {{
    if (tr.changes) {{
      this._doc = this._doc.slice(0, tr.changes.from) + tr.changes.insert + this._doc.slice(tr.changes.to);
    }}
    if (tr.selection) {{
      this._head = tr.selection.anchor;
    }}
    this.state = {{
      doc: {{ toString: () => this._doc }},
      selection: {{ main: {{ empty: true, head: this._head, from: this._head, to: this._head }} }},
    }};
  }}
  simulateTyping(doc, head) {{
    this._doc = doc;
    this._head = head;
    this.state = {{
      doc: {{ toString: () => this._doc }},
      selection: {{ main: {{ empty: true, head: this._head, from: this._head, to: this._head }} }},
    }};
    capturedUpdateListener({{ docChanged: true, selectionSet: true, state: this.state, view: this }});
  }}
}}
FakeEditorView.theme = () => ({{}});
FakeEditorView.lineWrapping = {{}};
FakeEditorView.domEventHandlers = (spec) => {{
  capturedDomEventHandlersSpec = spec;
  return {{}};
}};
FakeEditorView.updateListener = {{
  of: (fn) => {{
    capturedUpdateListener = fn;
    return {{}};
  }},
}};

const suggestions = [
  {{ iri: 'urn:test:arch', title: 'Architecture Overview', typeLabel: 'Note', typeIcon: 'file-text' }},
  {{ iri: 'urn:test:kickoff', title: 'Meeting: Project Kickoff', typeLabel: 'Note', typeIcon: 'file-text' }},
];

const sandbox = {{
  window: {{
    innerWidth: 1280,
    innerHeight: 720,
    SemPKM: {{
      apiFetch: async () => ({{ ok: true, json: async () => suggestions }}),
    }},
    CM_Markdown: {{
      EditorView: FakeEditorView,
      EditorState: {{ create: (c) => c }},
      keymap: {{ of: () => ({{}}) }},
      basicSetup: {{}},
      markdown: () => ({{}}),
    }},
  }},
  document: {{
    body,
    getElementById: (id) => (id === 'ed-1' ? container : null),
    createElement: (tag) => makeNode(tag),
  }},
  AbortController,
  setTimeout,
  clearTimeout,
  console,
}};
sandbox.globalThis = sandbox;
vm.runInNewContext({json.dumps(commonjs_src)}, sandbox);

(async () => {{
  const view = sandbox.window.SemPKM.initEditor('ed-1', '', 'urn:test:obj1');

  // 1. Capture listener attached on view.contentDOM; no bubbling keydown in domEventHandlers
  const captureListenersBeforeDestroy = view.contentDOM._listeners.filter(
    (l) => l.type === 'keydown' && l.capture === true
  ).length;
  const hasDomEventKeydown = Boolean(capturedDomEventHandlersSpec && capturedDomEventHandlersSpec.keydown);

  // 2. When popup is closed, Enter passes straight through to CM bubble keymap
  view.contentDOM.dispatchDomKeydown('Enter');
  const cmSawEnterWhenClosed = cmBubbleKeydowns.slice();

  // 3. Type [[ (auto-closed [[]], cursor at 2) and wait for debounce + fetch
  view.simulateTyping('Test: [[]]', 8);
  await new Promise((r) => setTimeout(r, 170));

  const openAfterType = view._sempkmWikilinkCtrl.isOpen;
  // ArrowDown -> select item 1 ('Meeting: Project Kickoff'), must NOT hit CM
  const evDown = view.contentDOM.dispatchDomKeydown('ArrowDown');
  // ArrowUp -> back to item 0 ('Architecture Overview'), must NOT hit CM
  const evUp = view.contentDOM.dispatchDomKeydown('ArrowUp');
  // Enter -> accept item 0, must NOT hit CM, must produce exact [[Architecture Overview]]
  const evEnter = view.contentDOM.dispatchDomKeydown('Enter');
  const docAfterEnter = view.state.doc.toString();
  const openAfterEnter = view._sempkmWikilinkCtrl.isOpen;

  // 4. Re-open popup and test Escape closes without hitting CM
  view.simulateTyping('Esc: [[]]', 7);
  await new Promise((r) => setTimeout(r, 170));
  const evEsc = view.contentDOM.dispatchDomKeydown('Escape');
  const openAfterEsc = view._sempkmWikilinkCtrl.isOpen;

  // 5. Re-open popup and test mouse mousedown selection produces exact [[Title]] with zero stray brackets
  view.simulateTyping('Mouse: [[]]', 9);
  await new Promise((r) => setTimeout(r, 170));
  const popupEl = body.children.find((c) => c.className === 'sempkm-wikilink-popup');
  const secondOption = popupEl.querySelectorAll('.sempkm-wikilink-option')[1];
  const mdListener = secondOption._listeners.find((l) => l.type === 'mousedown');
  let mdPrevented = false;
  mdListener.fn({{ preventDefault: () => {{ mdPrevented = true; }}, stopPropagation: () => {{}} }});
  const docAfterMouse = view.state.doc.toString();

  // 6. Destroy cleans up capture-phase listener on view.contentDOM
  sandbox.window.SemPKM.destroyEditor('urn:test:obj1');
  const captureListenersAfterDestroy = view.contentDOM._listeners.filter(
    (l) => l.type === 'keydown' && l.capture === true
  ).length;

  console.log(JSON.stringify({{
    captureListenersBeforeDestroy,
    hasDomEventKeydown,
    cmSawEnterWhenClosed,
    openAfterType,
    evDownStopped: evDown.defaultPrevented && evDown.propagationStopped && evDown.immediatePropagationStopped,
    evUpStopped: evUp.defaultPrevented && evUp.propagationStopped && evUp.immediatePropagationStopped,
    evEnterStopped: evEnter.defaultPrevented && evEnter.propagationStopped && evEnter.immediatePropagationStopped,
    evEscStopped: evEsc.defaultPrevented && evEsc.propagationStopped && evEsc.immediatePropagationStopped,
    cmBubbleKeydowns,
    docAfterEnter,
    openAfterEnter,
    openAfterEsc,
    mdPrevented,
    docAfterMouse,
    captureListenersAfterDestroy,
  }}));
}})();
"""
        proc = subprocess.run(
            ["node", "-e", script],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(proc.stdout)
        assert out["captureListenersBeforeDestroy"] == 1
        assert out["hasDomEventKeydown"] is False
        assert out["cmSawEnterWhenClosed"] == ["Enter"]
        assert out["openAfterType"] is True
        assert out["evDownStopped"] is True
        assert out["evUpStopped"] is True
        assert out["evEnterStopped"] is True
        assert out["evEscStopped"] is True
        # CodeMirror's bubble-phase listener NEVER saw ArrowDown/ArrowUp/Enter/Escape while open
        assert out["cmBubbleKeydowns"] == ["Enter"]
        assert out["docAfterEnter"] == "Test: [[Architecture Overview]]"
        assert out["openAfterEnter"] is False
        assert out["openAfterEsc"] is False
        assert out["mdPrevented"] is True
        assert out["docAfterMouse"] == "Mouse: [[Meeting: Project Kickoff]]"
        assert out["captureListenersAfterDestroy"] == 0
