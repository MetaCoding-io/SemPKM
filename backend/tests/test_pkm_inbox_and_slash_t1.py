"""Unit tests for GH #129: PKM Capture Inbox Triage & CM6 Slash Commands Tier 1.

Covers:
1. Route registration & SPARQL query builders
2. Workspace Home Capture Inbox card & list rendering (`GET /browser/home`)
3. Explorer INBOX partial (`GET /browser/inbox`)
4. One-click Mark Triaged endpoint (`POST /browser/inbox/triage`) preserving non-inbox tags
5. Slash helper endpoints (`GET /api/objects/suggest?type=...`, `GET /api/tags/suggest`,
   `POST /browser/slash/add-tag`, `POST /browser/slash/create-stub`)
6. Frontend JS behavior via Node (`quick-capture.js` inbox tagging & triage delegation,
   `editor.js` `/` slash context detection, suppression rules, filtering, callout/date builders)
"""

from __future__ import annotations

import json
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import jinja2
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.browser._helpers import get_icon_service
from app.browser.quickwins import (
    BPKM_TAGS_PRED,
    INBOX_TAG_VALUE,
    _build_count_inbox_sparql,
    _build_inbox_objects_sparql,
    _build_suggest_sparql,
    quickwins_api_router,
    quickwins_router,
)
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.services.icons import IconService
from app.services.labels import LabelService

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"
JS_DIR = REPO_ROOT / "frontend" / "static" / "js"


def _make_user(role: str = "owner") -> User:
    return User(
        id=uuid.uuid4(),
        email="inbox-slash-test@example.com",
        role=role,
    )


def _make_icon_service() -> IconService:
    return IconService(models_dir=str(REPO_ROOT / "models"))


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
    validation_queue=None,
    db_factory=None,
) -> FastAPI:
    app = FastAPI()
    app.state.templates = _make_templates()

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
    if validation_queue is not None:
        app.dependency_overrides[get_validation_queue] = lambda: validation_queue
    if db_factory is not None:
        async def _override_db():
            async with db_factory() as session:
                yield session

        app.dependency_overrides[get_db_session] = _override_db

    return app


@dataclass
class _FakeProp:
    path: str
    name: str
    min_count: int | None = None
    datatype: str | None = None
    target_class: str | None = None
    node_kind: str | None = None


@dataclass
class _FakeForm:
    properties: list[_FakeProp] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 1. Route Registration & SPARQL Builders
# ---------------------------------------------------------------------------


class TestRoutesAndSparqlBuilders:
    def test_main_app_registers_inbox_and_slash_routes(self):
        from app.main import app as main_app

        paths = {route.path for route in main_app.routes}
        assert "/browser/inbox" in paths
        assert "/browser/inbox/triage" in paths
        assert "/browser/slash/add-tag" in paths
        assert "/browser/slash/create-stub" in paths
        assert "/api/tags/suggest" in paths
        assert "/api/objects/suggest" in paths

    def test_inbox_sparql_builders_target_current_graph_and_bpkm_tags(self):
        count_q = _build_count_inbox_sparql(set())
        list_q = _build_inbox_objects_sparql(10, set())
        assert "urn:sempkm:current" in count_q
        assert BPKM_TAGS_PRED in count_q
        assert f'"{INBOX_TAG_VALUE}"' in count_q
        assert "COUNT(DISTINCT ?iri) AS ?inboxCount" in count_q

        assert "urn:sempkm:current" in list_q
        assert BPKM_TAGS_PRED in list_q
        assert "ORDER BY DESC(?sortDate)" in list_q

    def test_suggest_sparql_supports_type_filter(self):
        q = _build_suggest_sparql("sys", 8, set(), type_filter="urn:sempkm:model:basic-pkm:Concept")
        assert "FILTER(?typeIri = <urn:sempkm:model:basic-pkm:Concept>)" in q


# ---------------------------------------------------------------------------
# 2. Workspace Home & Explorer Inbox Endpoints
# ---------------------------------------------------------------------------


class TestInboxSurfaces:
    @pytest.mark.asyncio
    async def test_workspace_home_renders_inbox_count_card_and_untriaged_list(self):
        engine, factory = await _make_sqlite_session()
        user = _make_user()
        inbox_iri = "https://example.org/data/qc-note-1"
        try:
            async def _fake_sparql(sparql: str):
                if "COUNT(DISTINCT ?iri) AS ?inboxCount" in sparql:
                    return {"results": {"bindings": [{"inboxCount": {"value": "1"}}]}}
                if "COUNT(DISTINCT ?iri) AS ?count" in sparql:
                    return {"results": {"bindings": [{"count": {"value": "3"}}]}}
                if BPKM_TAGS_PRED in sparql:
                    return {
                        "results": {
                            "bindings": [
                                {
                                    "iri": {"value": inbox_iri},
                                    "typeIri": {"value": "urn:sempkm:model:basic-pkm:Note"},
                                    "sortDate": {"value": "2026-12-10T05:00:00+00:00"},
                                }
                            ]
                        }
                    }
                return {"results": {"bindings": []}}

            client = MagicMock()
            client.query = AsyncMock(side_effect=_fake_sparql)
            label_svc = MagicMock(spec=LabelService)
            label_svc.resolve_batch = AsyncMock(
                return_value={
                    inbox_iri: "Captured Fleeting Idea",
                    "urn:sempkm:model:basic-pkm:Note": "Note",
                }
            )
            shapes_svc = MagicMock()
            shapes_svc.get_types = AsyncMock(
                return_value=[{"iri": "urn:sempkm:model:basic-pkm:Note", "label": "Note"}]
            )

            app = _build_test_app(
                user=user,
                triplestore_client=client,
                label_service=label_svc,
                shapes_service=shapes_svc,
                icon_service=_make_icon_service(),
                db_factory=factory,
            )
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.get("/browser/home")
                assert resp.status_code == 200
                html = resp.text

            assert 'data-testid="wh-inbox-count-card"' in html
            assert 'data-testid="wh-inbox-count">1<' in html
            assert 'data-testid="wh-inbox-section"' in html
            assert "Captured Fleeting Idea" in html
            assert 'data-inbox-action="triage"' in html
            assert f'data-inbox-iri="{inbox_iri}"' in html
            assert "onclick=" not in html.lower()
            assert "hx-on:" not in html.lower()
        finally:
            await engine.dispose()

    @pytest.mark.asyncio
    async def test_explorer_inbox_partial_renders_items_and_empty_state(self):
        inbox_iri = "https://example.org/data/qc-note-2"

        async def _populated_sparql(sparql: str):
            if "COUNT(DISTINCT ?iri) AS ?inboxCount" in sparql:
                return {"results": {"bindings": [{"inboxCount": {"value": "1"}}]}}
            return {
                "results": {
                    "bindings": [
                        {
                            "iri": {"value": inbox_iri},
                            "typeIri": {"value": "urn:sempkm:model:basic-pkm:Note"},
                            "sortDate": {"value": "2026-12-10T05:00:00+00:00"},
                        }
                    ]
                }
            }

        client = MagicMock()
        client.query = AsyncMock(side_effect=_populated_sparql)
        label_svc = MagicMock(spec=LabelService)
        label_svc.resolve_batch = AsyncMock(
            return_value={
                inbox_iri: "Inbox Explorer Item",
                "urn:sempkm:model:basic-pkm:Note": "Note",
            }
        )

        app = _build_test_app(
            user=_make_user(),
            triplestore_client=client,
            label_service=label_svc,
            icon_service=_make_icon_service(),
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get("/browser/inbox")
            assert resp.status_code == 200
            assert 'data-inbox-count="1"' in resp.text
            assert "Inbox Explorer Item" in resp.text
            assert 'data-testid="explorer-inbox-triage-btn"' in resp.text

        # Empty state
        client.query = AsyncMock(return_value={"results": {"bindings": []}})
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            empty_resp = await ac.get("/browser/inbox")
            assert empty_resp.status_code == 200
            assert 'data-inbox-count="0"' in empty_resp.text
            assert 'data-testid="explorer-inbox-empty"' in empty_resp.text

    def test_nav_tree_template_renders_inbox_section_and_parses_cleanly(self):
        env = jinja2.Environment()
        src = (TEMPLATES_DIR / "browser" / "nav_tree.html").read_text(encoding="utf-8")
        env.parse(src)
        assert 'id="explorer-inbox-section"' in src
        assert 'id="explorer-inbox-badge"' in src
        assert 'hx-get="/browser/inbox"' in src


# ---------------------------------------------------------------------------
# 3. Mark Triaged & Slash Backend Endpoints
# ---------------------------------------------------------------------------


class TestInboxTriageAndSlashEndpoints:
    @pytest.mark.asyncio
    async def test_triage_rejects_guest_and_invalid_iri(self):
        client = MagicMock()
        val_q = MagicMock()
        val_q.enqueue = AsyncMock()

        app = _build_test_app(
            user=_make_user(role="guest"),
            triplestore_client=client,
            label_service=MagicMock(spec=LabelService),
            shapes_service=MagicMock(),
            validation_queue=val_q,
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            guest_resp = await ac.post(
                "/browser/inbox/triage",
                json={"iri": "https://example.org/data/note-1"},
            )
            assert guest_resp.status_code == 403

        app_owner = _build_test_app(
            user=_make_user(role="owner"),
            triplestore_client=client,
            label_service=MagicMock(spec=LabelService),
            shapes_service=MagicMock(),
            validation_queue=val_q,
        )
        async with AsyncClient(transport=ASGITransport(app=app_owner), base_url="http://test") as ac:
            bad_resp = await ac.post(
                "/browser/inbox/triage",
                json={"iri": "not a valid iri"},
            )
            assert bad_resp.status_code == 400

    @pytest.mark.asyncio
    async def test_triage_removes_inbox_and_preserves_other_tags_via_event_store(self):
        target_iri = "https://example.org/data/note-inbox-1"

        async def _query(sparql: str):
            if BPKM_TAGS_PRED in sparql:
                return {
                    "results": {
                        "bindings": [
                            {"tag": {"value": "inbox"}},
                            {"tag": {"value": "architecture"}},
                            {"tag": {"value": "q4"}},
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = MagicMock()
        client.query = AsyncMock(side_effect=_query)
        label_svc = MagicMock(spec=LabelService)
        label_svc.invalidate = MagicMock()
        shapes_svc = MagicMock()
        shapes_svc.get_property_shapes_for_types = AsyncMock(return_value={})
        val_q = MagicMock()
        val_q.enqueue = AsyncMock()

        fake_event = SimpleNamespace(
            event_iri="urn:sempkm:event:triage-1",
            timestamp="2026-12-10T06:00:00Z",
            affected_iris=[target_iri],
        )

        app = _build_test_app(
            user=_make_user(role="owner"),
            triplestore_client=client,
            label_service=label_svc,
            shapes_service=shapes_svc,
            validation_queue=val_q,
        )
        with patch("app.browser.quickwins.EventStore") as mock_es_cls:
            mock_es = MagicMock()
            mock_es.commit = AsyncMock(return_value=fake_event)
            mock_es_cls.return_value = mock_es

            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.post(
                    "/browser/inbox/triage",
                    json={"iri": target_iri},
                )

        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["removed_inbox"] is True
        assert data["remaining_tags"] == ["architecture", "q4"]
        assert data["event_iri"] == "urn:sempkm:event:triage-1"
        committed_ops = mock_es.commit.call_args.args[0]
        assert len(committed_ops) == 1
        assert committed_ops[0].operation_type == "object.patch"
        tag_vals = [str(o) for _, p, o in committed_ops[0].data_triples if str(p) == BPKM_TAGS_PRED]
        assert tag_vals == ["architecture", "q4"]

    @pytest.mark.asyncio
    async def test_slash_add_tag_appends_without_dropping_existing_tags(self):
        target_iri = "https://example.org/data/note-tag-1"

        async def _query(sparql: str):
            if BPKM_TAGS_PRED in sparql:
                return {"results": {"bindings": [{"tag": {"value": "inbox"}}]}}
            return {"results": {"bindings": []}}

        client = MagicMock()
        client.query = AsyncMock(side_effect=_query)
        label_svc = MagicMock(spec=LabelService)
        label_svc.invalidate = MagicMock()
        shapes_svc = MagicMock()
        shapes_svc.get_property_shapes_for_types = AsyncMock(return_value={})
        val_q = MagicMock()
        val_q.enqueue = AsyncMock()

        fake_event = SimpleNamespace(
            event_iri="urn:sempkm:event:tag-1",
            timestamp="2026-12-10T06:00:00Z",
            affected_iris=[target_iri],
        )

        app = _build_test_app(
            user=_make_user(role="member"),
            triplestore_client=client,
            label_service=label_svc,
            shapes_service=shapes_svc,
            validation_queue=val_q,
        )
        with patch("app.browser.quickwins.EventStore") as mock_es_cls:
            mock_es = MagicMock()
            mock_es.commit = AsyncMock(return_value=fake_event)
            mock_es_cls.return_value = mock_es

            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.post(
                    "/browser/slash/add-tag",
                    json={"iri": target_iri, "tag": "#research"},
                )

        assert resp.status_code == 200
        data = resp.json()
        assert data["tag"] == "research"
        assert data["tags"] == ["inbox", "research"]
        assert data["added"] is True

    @pytest.mark.asyncio
    async def test_slash_create_stub_uses_shacl_label_predicate(self):
        person_type = "urn:sempkm:model:basic-pkm:Person"
        client = MagicMock()
        client.query = AsyncMock(return_value={"results": {"bindings": []}})
        label_svc = MagicMock(spec=LabelService)
        label_svc.invalidate = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={person_type: "Person"})
        shapes_svc = MagicMock()
        shapes_svc.get_form_for_type = AsyncMock(
            return_value=_FakeForm(
                properties=[
                    _FakeProp(
                        path="http://xmlns.com/foaf/0.1/name",
                        name="Name",
                        min_count=1,
                    )
                ]
            )
        )
        shapes_svc.get_property_shapes_for_types = AsyncMock(return_value={})
        val_q = MagicMock()
        val_q.enqueue = AsyncMock()

        fake_event = SimpleNamespace(
            event_iri="urn:sempkm:event:stub-1",
            timestamp="2026-12-10T06:00:00Z",
            affected_iris=[],
        )

        app = _build_test_app(
            user=_make_user(role="owner"),
            triplestore_client=client,
            label_service=label_svc,
            shapes_service=shapes_svc,
            validation_queue=val_q,
        )
        with patch("app.browser.quickwins.EventStore") as mock_es_cls:
            mock_es = MagicMock()
            mock_es.commit = AsyncMock(return_value=fake_event)
            mock_es_cls.return_value = mock_es

            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                resp = await ac.post(
                    "/browser/slash/create-stub",
                    json={"type_iri": person_type, "title": "Ada Lovelace"},
                )

        assert resp.status_code == 200
        data = resp.json()
        assert data["title"] == "Ada Lovelace"
        assert data["typeLabel"] == "Person"
        committed_ops = mock_es.commit.call_args.args[0]
        assert committed_ops[0].operation_type == "object.create"
        preds = {str(p) for _, p, _ in committed_ops[0].data_triples}
        assert "http://xmlns.com/foaf/0.1/name" in preds

    @pytest.mark.asyncio
    async def test_tags_suggest_json_endpoint(self):
        client = MagicMock()
        client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        {"tagValue": {"value": "inbox"}, "count": {"value": "4"}},
                        {"tagValue": {"value": "insight"}, "count": {"value": "2"}},
                    ]
                }
            }
        )
        app = _build_test_app(
            user=_make_user(),
            triplestore_client=client,
        )
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get("/api/tags/suggest?q=in")
        assert resp.status_code == 200
        assert resp.json() == [
            {"value": "inbox", "count": 4},
            {"value": "insight", "count": 2},
        ]


# ---------------------------------------------------------------------------
# 4. Frontend JS Behavior via Node
# ---------------------------------------------------------------------------


class TestFrontendInboxAndSlashJs:
    def test_quick_capture_js_syntax_auto_inbox_tag_and_triage_delegation(self):
        proc = subprocess.run(
            ["node", "--check", str(JS_DIR / "quick-capture.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr

        script = f"""
const fs = require('fs');
const vm = require('vm');

const fetchCalls = [];
const dispatchedEvents = [];
let homeRefreshed = 0;
const badgeEl = {{ textContent: '0', hidden: true }};
const bodyEl = {{
  querySelector: (sel) => (sel === '[data-inbox-list]' ? {{ getAttribute: (k) => (k === 'data-inbox-count' ? '3' : null) }} : null),
}};

const sandbox = {{
  window: {{ SemPKM: {{ refreshWorkspaceHome: () => {{ homeRefreshed += 1; }}, showToast: () => {{}} }} }},
  document: {{
    addEventListener: () => {{}},
    dispatchEvent: (ev) => dispatchedEvents.push(ev.type),
    getElementById: (id) => {{
      if (id === 'explorer-inbox-body') return bodyEl;
      if (id === 'explorer-inbox-badge') return badgeEl;
      return null;
    }},
  }},
  CustomEvent: function(type, init) {{ this.type = type; this.detail = init && init.detail; }},
  localStorage: {{ getItem: () => null, setItem: () => {{}} }},
  fetch: async (url, init) => {{
    fetchCalls.push({{ url, method: init.method, body: JSON.parse(init.body) }});
    return {{ ok: true, json: async () => ({{ status: 'ok', event_iri: 'urn:ev:1', remaining_tags: [] }}) }};
  }},
  console,
}};
sandbox.globalThis = sandbox;
vm.runInNewContext(fs.readFileSync({json.dumps(str(JS_DIR / 'quick-capture.js'))}, 'utf8'), sandbox);

const buildCmds = sandbox.window.SemPKM.buildQuickCaptureCommands;
const legacy = buildCmds('urn:sempkm:model:basic-pkm:Note', 'Legacy Note', '');
const inboxTagged = buildCmds('urn:sempkm:model:basic-pkm:Note', 'Inbox Note', 'Body', {{ tagInbox: true }});

sandbox.window.SemPKM.syncExplorerInboxBadge();
sandbox.window.SemPKM.markInboxTriaged('https://example.org/data/n1', {{ disabled: false }}).then((res) => {{
  console.log(JSON.stringify({{
    legacy,
    inboxTagged,
    badgeText: badgeEl.textContent,
    badgeHidden: badgeEl.hidden,
    fetchCalls,
    dispatchedEvents,
    homeRefreshed,
    res
  }}));
}});
"""
        eval_proc = subprocess.run(
            ["node", "-e", script],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(eval_proc.stdout)
        # 3-arg call remains untouched for backward compat
        assert out["legacy"][0]["params"]["properties"] == {"dcterms:title": "Legacy Note"}
        # Quick Capture call auto-tags with inbox
        assert out["inboxTagged"][0]["params"]["properties"][BPKM_TAGS_PRED] == ["inbox"]
        assert out["badgeText"] == "3"
        assert out["badgeHidden"] is False
        assert out["fetchCalls"] == [
            {
                "url": "/browser/inbox/triage",
                "method": "POST",
                "body": {"iri": "https://example.org/data/n1"},
            }
        ]
        assert "sempkm:inbox-updated" in out["dispatchedEvents"]
        assert "sempkm:command-executed" in out["dispatchedEvents"]
        assert out["homeRefreshed"] == 1

    def test_editor_js_slash_context_suppression_filtering_and_builders(self):
        proc = subprocess.run(
            ["node", "--check", str(JS_DIR / "editor.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr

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

const findSlash = sandbox.window.SemPKM.findSlashCommandContext;
const filterCmds = sandbox.window.SemPKM.filterSlashCommands;
const buildCallout = sandbox.window.SemPKM.buildSlashCalloutText;
const buildDate = sandbox.window.SemPKM.buildSlashDateInsert;

const fixedDate = new Date(2026, 11, 10, 12, 0, 0);
const fs = (s) => findSlash(s, s.length);

console.log(JSON.stringify({{
  atDocStart: fs('/'),
  atLineStartQuery: fs('hello\\n/li'),
  afterSpace: fs('See /cal'),
  midWordSuppressed: fs('foo/bar'),
  urlSuppressed: fs('https://example.com/path'),
  mdLinkUrlSuppressed: fs('[site](https://x.com/a'),
  fencedBacktickSuppressed: fs('```markdown\\n/link'),
  fencedTildeSuppressed: fs('~~~\\n/date'),
  afterFenceClosedTriggers: fs('```\\ncode\\n```\\n/date'),
  inlineCodeSuppressed: fs('Use `/tag` or `/lin'),
  afterInlineCodeClosedTriggers: fs('Use `x` /tag'),
  htmlTagSuppressed: fs('<a href="/foo'),
  htmlAttrSuppressed: fs('<div class="a" /'),
  wikilinkSuppressed: fs('[[Note /link'),
  allCount: filterCmds('').length,
  allIds: filterCmds('').map(c => c.id),
  filteredLi: filterCmds('li').map(c => c.id),
  filteredDa: filterCmds('da').map(c => c.id),
  calloutNote: buildCallout('note'),
  calloutTip: buildCallout('tip'),
  calloutWarn: buildCallout('warning'),
  dateIso: buildDate('iso', fixedDate),
  dateDaily: buildDate('daily-link', fixedDate),
}}));
"""
        eval_proc = subprocess.run(
            ["node", "-e", script],
            check=True,
            capture_output=True,
            text=True,
        )
        out = json.loads(eval_proc.stdout)
        assert out["atDocStart"] == {"from": 0, "queryFrom": 1, "to": 1, "query": ""}
        assert out["atLineStartQuery"] == {"from": 6, "queryFrom": 7, "to": 9, "query": "li"}
        assert out["afterSpace"] == {"from": 4, "queryFrom": 5, "to": 8, "query": "cal"}
        assert out["midWordSuppressed"] is None
        assert out["urlSuppressed"] is None
        assert out["mdLinkUrlSuppressed"] is None
        assert out["fencedBacktickSuppressed"] is None
        assert out["fencedTildeSuppressed"] is None
        assert out["afterFenceClosedTriggers"] == {"from": 13, "queryFrom": 14, "to": 18, "query": "date"}
        assert out["inlineCodeSuppressed"] is None
        assert out["afterInlineCodeClosedTriggers"] == {"from": 8, "queryFrom": 9, "to": 12, "query": "tag"}
        assert out["htmlTagSuppressed"] is None
        assert out["htmlAttrSuppressed"] is None
        assert out["wikilinkSuppressed"] is None
        assert out["allIds"] == ["link", "type", "tag", "template", "callout", "date"]
        assert out["filteredLi"] == ["link", "type"]
        assert out["filteredDa"] == ["date"]
        assert out["calloutNote"]["text"] == "> [!NOTE]\n> "
        assert out["calloutTip"]["text"] == "> [!TIP]\n> "
        assert out["calloutWarn"]["text"] == "> [!WARNING]\n> "
        assert out["dateIso"] == "2026-12-10"
        assert out["dateDaily"] == "[[Daily Note \u2014 2026-12-10]]"
