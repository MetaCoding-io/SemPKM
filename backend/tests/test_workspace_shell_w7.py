"""Tests for SemPKM Wave 7 workspace-shell lane (GH #99, #26, #100, #101).

Covers:
1. GH #99 (forms-shacl-wiring): HTML form POST /browser/objects (create_object) and
   POST /browser/objects/{iri}/save (save_object) wire shapes_service (and client +
   type_iris on patch) into command handlers, producing SHACL-typed RDF literals
   (xsd:boolean, xsd:integer, xsd:decimal, xsd:date, xsd:dateTime, xsd:anyURI,
   xsd:string) and sh:class / sh:nodeKind sh:IRI URIRefs that pass pyshacl.validate().
2. GH #26: Disambiguated Federation labels across Admin Portal, Admin Federation
   (SPARQL Remote Endpoints), Workspace Explorer/Right Pane (SHARED GRAPHS,
   COLLABORATION, INBOX), sparql-console.js, and guide docs while preserving
   backward-compatible routes (/admin/federation, /api/federation/*).
3. GH #100: object_tab_app.html uses Lucide icons + lucide.createIcons (no legacy
   "B I H 🔗" toolbar, zero inline handlers/styles on Lucide icons), and
   workspace.js loadViewContent() routes all viewType values (calendar, map,
   timeline, kanban, quadrant, bmc, okr, decision-matrix, graph-3d, etc.) cleanly.
4. GH #101: Updated "API Keys" / "Generate New Key" terminology to "API Tokens"
   across the 6 targeted user guide chapters.
"""

from __future__ import annotations

import os
import re
import subprocess
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest")

import pyshacl
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import RDF, XSD

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.browser.router import router as browser_router
from app.dependencies import (
    get_event_store,
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.services.shapes import ShapesService
from app.template_helpers import init_template_helpers

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"
GUIDE_DIR = REPO_ROOT / "docs" / "guide"

EX_TYPE = "urn:example:Task"
EX_PERSON = "urn:example:Person"

SHACL_FORM_TURTLE = """\
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
@prefix ex: <urn:example:> .

ex:TaskShape
    a sh:NodeShape ;
    sh:targetClass ex:Task ;
    sh:name "Task" ;
    sh:property [
        sh:path ex:title ;
        sh:name "Title" ;
        sh:datatype xsd:string ;
        sh:minCount 1 ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:done ;
        sh:name "Done" ;
        sh:datatype xsd:boolean ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:priority ;
        sh:name "Priority" ;
        sh:datatype xsd:integer ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:estimate ;
        sh:name "Estimate" ;
        sh:datatype xsd:decimal ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:dueDate ;
        sh:name "Due Date" ;
        sh:datatype xsd:date ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:scheduledAt ;
        sh:name "Scheduled At" ;
        sh:datatype xsd:dateTime ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:homepage ;
        sh:name "Homepage" ;
        sh:datatype xsd:anyURI ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:assignee ;
        sh:name "Assignee" ;
        sh:class ex:Person ;
        sh:maxCount 1 ;
    ] , [
        sh:path ex:seeAlso ;
        sh:name "See Also" ;
        sh:nodeKind sh:IRI ;
        sh:maxCount 1 ;
    ] .
"""


def _make_user(role: str = "owner") -> User:
    return User(id=uuid.uuid4(), email="w7-test@example.com", role=role)


def _make_shapes_service() -> ShapesService:
    client = AsyncMock()
    client.query = AsyncMock(
        return_value={"results": {"bindings": [{"modelId": {"value": "test"}}]}}
    )
    client.construct = AsyncMock(return_value=SHACL_FORM_TURTLE)
    return ShapesService(client, ttl=600)


def _build_browser_test_app(
    *,
    shapes_service: ShapesService,
    triplestore_client: AsyncMock,
    committed_ops: list,
) -> FastAPI:
    app = FastAPI()
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters["urlencode"] = lambda v: str(v)
    templates.env.filters["compact_iri"] = lambda iri: iri.rsplit(":", 1)[-1].rsplit("/", 1)[-1]
    templates.env.filters["dict_without"] = lambda d, k: {kk: vv for kk, vv in d.items() if kk != k}
    app.state.templates = templates
    init_template_helpers(app)

    label_svc = AsyncMock()
    label_svc.resolve_batch = AsyncMock(
        side_effect=lambda iris: {iri: iri.rsplit("/", 1)[-1] for iri in iris}
    )
    label_svc.invalidate = MagicMock()

    vq = AsyncMock()
    vq.enqueue = AsyncMock()

    async def _commit(ops, **_kwargs):
        committed_ops.extend(ops)
        res = MagicMock()
        res.event_iri = URIRef("urn:sempkm:event:w7-test")
        res.timestamp = "2026-11-30T12:00:00+00:00"
        res.affected_iris = [iri for op in ops for iri in op.affected_iris]
        return res

    event_store = AsyncMock()
    event_store.commit = AsyncMock(side_effect=_commit)

    owner = _make_user("owner")
    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_shapes_service] = lambda: shapes_service
    app.dependency_overrides[get_label_service] = lambda: label_svc
    app.dependency_overrides[get_triplestore_client] = lambda: triplestore_client
    app.dependency_overrides[get_validation_queue] = lambda: vq
    app.dependency_overrides[get_event_store] = lambda: event_store

    # Override require_role("owner", "member") dependencies on mounted routes
    app.include_router(browser_router)
    for route in app.routes:
        dependant = getattr(route, "dependant", None)
        if not dependant:
            continue
        for dep in dependant.dependencies:
            if getattr(dep.call, "__name__", "") == "_check_role":
                app.dependency_overrides[dep.call] = lambda: owner

    return app


# ---------------------------------------------------------------------------
# 1. GH #99: HTML form create_object & save_object SHACL typing
# ---------------------------------------------------------------------------


class TestFormsShaclWiring:
    @pytest.mark.asyncio
    async def test_create_object_form_persists_shacl_typed_rdf_terms(self):
        shapes_svc = _make_shapes_service()
        mock_client = AsyncMock()
        mock_client.query = AsyncMock(return_value={"results": {"bindings": []}})
        committed_ops = []
        app = _build_browser_test_app(
            shapes_service=shapes_svc,
            triplestore_client=mock_client,
            committed_ops=committed_ops,
        )

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post(
                "/browser/objects",
                data={
                    "type_iri": EX_TYPE,
                    "urn:example:title": "https://example.org/literal-url-title",
                    "urn:example:done": "true",
                    "urn:example:priority": "3",
                    "urn:example:estimate": "12.50",
                    "urn:example:dueDate": "2026-12-15",
                    "urn:example:scheduledAt": "2026-12-15T09:30",
                    "urn:example:homepage": "https://example.org/task-page",
                    "urn:example:assignee": "urn:example:alice",
                    "urn:example:seeAlso": "https://example.org/ref",
                },
            )

        assert resp.status_code == 200, resp.text
        assert "Created Task successfully" in resp.text
        assert len(committed_ops) == 1

        op = committed_ops[0]
        triples_by_pred = {str(p): o for _, p, o in op.data_triples}

        # xsd:string keeps URL-looking text as a plain literal (not URIRef)
        assert isinstance(triples_by_pred["urn:example:title"], Literal)
        assert not isinstance(triples_by_pred["urn:example:title"], URIRef)
        assert str(triples_by_pred["urn:example:title"]) == "https://example.org/literal-url-title"

        # Typed literals
        assert triples_by_pred["urn:example:done"] == Literal(True, datatype=XSD.boolean)
        assert triples_by_pred["urn:example:priority"] == Literal(3, datatype=XSD.integer)
        assert triples_by_pred["urn:example:estimate"] == Literal("12.50", datatype=XSD.decimal)
        assert triples_by_pred["urn:example:dueDate"] == Literal("2026-12-15", datatype=XSD.date)
        assert triples_by_pred["urn:example:scheduledAt"] == Literal(
            "2026-12-15T09:30:00", datatype=XSD.dateTime
        )
        # xsd:anyURI stored as typed Literal, not URIRef
        assert isinstance(triples_by_pred["urn:example:homepage"], Literal)
        assert triples_by_pred["urn:example:homepage"].datatype == XSD.anyURI

        # sh:class & sh:nodeKind sh:IRI stored as URIRefs
        assert triples_by_pred["urn:example:assignee"] == URIRef("urn:example:alice")
        assert triples_by_pred["urn:example:seeAlso"] == URIRef("https://example.org/ref")

        # Full pyshacl conformance check
        data_graph = Graph()
        for t in op.materialize_inserts:
            data_graph.add(t)
        data_graph.add((URIRef("urn:example:alice"), RDF.type, URIRef(EX_PERSON)))
        shacl_graph = Graph().parse(data=SHACL_FORM_TURTLE, format="turtle")
        conforms, _, report_text = pyshacl.validate(
            data_graph, shacl_graph=shacl_graph, advanced=True
        )
        assert conforms, f"pyshacl validation failed:\n{report_text}"

    @pytest.mark.asyncio
    async def test_save_object_form_persists_shacl_typed_rdf_terms_with_and_without_type_iri(self):
        shapes_svc = _make_shapes_service()
        object_iri = "https://example.org/data/Task/w7-edit-1"

        # 1. With type_iri present in form POST
        mock_client = AsyncMock()
        mock_client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        {"p": {"value": "urn:example:title"}, "o": {"value": "Old"}},
                        {"p": {"value": "urn:example:done"}, "o": {"value": "false"}},
                    ]
                }
            }
        )
        committed_ops = []
        app = _build_browser_test_app(
            shapes_service=shapes_svc,
            triplestore_client=mock_client,
            committed_ops=committed_ops,
        )

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.post(
                f"/browser/objects/{object_iri}/save",
                data={
                    "type_iri": EX_TYPE,
                    "urn:example:title": "https://example.org/edited-url-title",
                    "urn:example:done": "true",
                    "urn:example:priority": "7",
                    "urn:example:scheduledAt": "2026-12-20T14:45",
                    "urn:example:homepage": "https://example.org/updated",
                    "urn:example:assignee": "urn:example:bob",
                },
            )

        assert resp.status_code == 200, resp.text
        assert "Changes saved successfully" in resp.text
        assert len(committed_ops) == 1
        triples_by_pred = {str(p): o for _, p, o in committed_ops[0].data_triples}
        assert isinstance(triples_by_pred["urn:example:title"], Literal)
        assert triples_by_pred["urn:example:done"] == Literal(True, datatype=XSD.boolean)
        assert triples_by_pred["urn:example:priority"] == Literal(7, datatype=XSD.integer)
        assert triples_by_pred["urn:example:scheduledAt"] == Literal(
            "2026-12-20T14:45:00", datatype=XSD.dateTime
        )
        assert triples_by_pred["urn:example:homepage"] == Literal(
            "https://example.org/updated", datatype=XSD.anyURI
        )
        assert triples_by_pred["urn:example:assignee"] == URIRef("urn:example:bob")

        # 2. Without type_iri in form POST -> falls back to client rdf:type lookup
        committed_ops.clear()

        async def _query_with_type_fallback(sparql: str):
            if "a ?type" in sparql:
                return {"results": {"bindings": [{"type": {"value": EX_TYPE}}]}}
            return {
                "results": {
                    "bindings": [
                        {"p": {"value": "urn:example:done"}, "o": {"value": "true"}},
                    ]
                }
            }

        mock_client.query = AsyncMock(side_effect=_query_with_type_fallback)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp2 = await ac.post(
                f"/browser/objects/{object_iri}/save",
                data={
                    "urn:example:done": "false",
                    "urn:example:estimate": "4.75",
                },
            )

        assert resp2.status_code == 200, resp2.text
        assert len(committed_ops) == 1
        triples2 = {str(p): o for _, p, o in committed_ops[0].data_triples}
        assert triples2["urn:example:done"] == Literal(False, datatype=XSD.boolean)
        assert triples2["urn:example:estimate"] == Literal("4.75", datatype=XSD.decimal)


# ---------------------------------------------------------------------------
# 2. GH #26: Federation label disambiguation
# ---------------------------------------------------------------------------


class TestFederationDisambiguation:
    def test_admin_templates_disambiguate_sparql_remote_endpoints(self):
        admin_index = (TEMPLATES_DIR / "admin" / "index.html").read_text(encoding="utf-8")
        assert "<h2>SPARQL Remote Endpoints</h2>" in admin_index
        assert "<h2>Federation</h2>" not in admin_index
        assert 'href="/admin/federation"' in admin_index

        admin_fed = (TEMPLATES_DIR / "admin" / "federation.html").read_text(encoding="utf-8")
        assert "SPARQL Remote Endpoints" in admin_fed
        assert "/admin/federation/add" in admin_fed
        assert "/admin/federation/remove" in admin_fed

    def test_workspace_partials_label_shared_graphs_and_keep_api_paths(self):
        shared_sec = (TEMPLATES_DIR / "browser" / "partials" / "shared_nav_section.html").read_text(
            encoding="utf-8"
        )
        shared_cnt = (TEMPLATES_DIR / "browser" / "partials" / "shared_nav_content.html").read_text(
            encoding="utf-8"
        )
        assert "SHARED GRAPHS" in shared_sec
        assert "SHARED GRAPHS" in shared_cnt
        assert "/api/federation/shared-nav" in shared_sec

        inbox = (TEMPLATES_DIR / "browser" / "partials" / "inbox_panel.html").read_text(encoding="utf-8")
        collab = (TEMPLATES_DIR / "browser" / "partials" / "collaboration_panel.html").read_text(
            encoding="utf-8"
        )
        assert "LDN" in inbox
        assert "Shared Graphs" in collab
        assert "/api/federation/inbox-partial" in inbox
        assert "/api/federation/collab-partial" in collab

    def test_sparql_console_js_references_sparql_remote_endpoints_allowlist(self):
        js = (REPO_ROOT / "frontend" / "static" / "js" / "sparql-console.js").read_text(
            encoding="utf-8"
        )
        assert "SPARQL Remote Endpoints allowlist" in js
        assert "federation allowlist" not in js


# ---------------------------------------------------------------------------
# 3. GH #100: object_tab_app.html Lucide toolbar + workspace.js loadViewContent
# ---------------------------------------------------------------------------


class TestShellUiCleanup:
    def test_object_tab_app_uses_lucide_editor_toolbar_and_no_legacy_text(self):
        tpl = (TEMPLATES_DIR / "browser" / "object_tab_app.html").read_text(encoding="utf-8")
        assert "<b>B</b>" not in tpl
        assert "<i>I</i>" not in tpl
        assert "&#128279;" not in tpl
        for icon_name in ("bold", "italic", "heading-2", "list", "list-ordered", "quote", "code", "link", "file-symlink"):
            assert f'data-lucide="{icon_name}"' in tpl
        assert "lucide.createIcons" in tpl
        assert 'role="toolbar"' in tpl
        assert 'id="editor-status-{{ safe_id }}"' in tpl

    def test_workspace_js_load_view_content_routes_all_view_types(self):
        js_path = REPO_ROOT / "frontend" / "static" / "js" / "workspace.js"
        js_text = js_path.read_text(encoding="utf-8")

        chk = subprocess.run(
            ["node", "--check", str(js_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert chk.returncode == 0, chk.stderr

        # Extract loadViewContent function body and verify URL construction for every renderer
        m = re.search(r"function loadViewContent\(viewId,\s*viewType\)\s*\{(.*?)\n  \}", js_text, re.S)
        assert m, "loadViewContent not found in workspace.js"
        fn_src = "function loadViewContent(viewId, viewType) {" + m.group(1) + "\n}"

        harness = f"""
const assert = require('assert');
const calls = [];
global.window = {{
  SemPKM: {{
    getActiveEditorArea: () => ({{ innerHTML: '' }})
  }}
}};
global.document = {{ getElementById: () => null }};
global.localStorage = {{ getItem: () => '' }};
global.htmx = {{
  ajax(method, url, opts) {{
    calls.push({{ method, url }});
    return Promise.resolve();
  }}
}};
{fn_src}

loadViewContent('urn:spec:cal', 'calendar');
loadViewContent('urn:spec:map', 'map');
loadViewContent('urn:spec:tl', 'timeline');
loadViewContent('urn:spec:kb', 'kanban');
loadViewContent('urn:spec:qd', 'quadrant');
loadViewContent('urn:spec:bmc', 'bmc');
loadViewContent('urn:spec:okr', 'okr');
loadViewContent('urn:spec:dm', 'decision-matrix');
loadViewContent('urn:spec:g3d', 'graph-3d');
loadViewContent('urn:spec:tbl', 'table');
loadViewContent('urn:spec:crd', 'card');
loadViewContent('urn:spec:grp', 'graph');
loadViewContent('urn:spec:cvs', 'canvas');
loadViewContent('urn:spec:fallback', undefined);
loadViewContent('urn:sempkm:view:generic-kanban', 'kanban');

assert.deepStrictEqual(calls.map(c => c.url), [
  '/browser/views/calendar/urn%3Aspec%3Acal',
  '/browser/views/map/urn%3Aspec%3Amap',
  '/browser/views/timeline/urn%3Aspec%3Atl',
  '/browser/views/kanban/urn%3Aspec%3Akb',
  '/browser/views/quadrant/urn%3Aspec%3Aqd',
  '/browser/views/bmc/urn%3Aspec%3Abmc',
  '/browser/views/okr/urn%3Aspec%3Aokr',
  '/browser/views/decision-matrix/urn%3Aspec%3Adm',
  '/browser/views/graph-3d/urn%3Aspec%3Ag3d',
  '/browser/views/table/urn%3Aspec%3Atbl',
  '/browser/views/card/urn%3Aspec%3Acrd',
  '/browser/views/graph/urn%3Aspec%3Agrp',
  '/browser/canvas',
  '/browser/views/table/urn%3Aspec%3Afallback',
  '/browser/views/generic/kanban',
]);
console.log('LOAD_VIEW_CONTENT_OK');
"""
        run = subprocess.run(
            ["node", "-e", harness],
            capture_output=True,
            text=True,
            check=False,
        )
        assert run.returncode == 0, run.stderr
        assert "LOAD_VIEW_CONTENT_OK" in run.stdout


# ---------------------------------------------------------------------------
# 4. GH #101 & #26: Documentation hygiene assertions
# ---------------------------------------------------------------------------


class TestWave7DocsSync:
    @pytest.mark.parametrize(
        "filename",
        [
            "04-workspace-interface.md",
            "14-settings.md",
            "34-browser-extension.md",
            "35-context-overlay.md",
            "46-mobile-app-context.md",
            "appendix-d-glossary.md",
        ],
    )
    def test_stale_api_keys_terminology_replaced_with_api_tokens(self, filename: str):
        text = (GUIDE_DIR / filename).read_text(encoding="utf-8")
        assert "API Keys" not in text, f"{filename} still contains 'API Keys'"
        assert "Generate New Key" not in text, f"{filename} still contains 'Generate New Key'"

    def test_federation_docs_disambiguate_shared_graphs_vs_sparql_remote_endpoints(self):
        ch50 = (GUIDE_DIR / "50-federation.md").read_text(encoding="utf-8")
        assert "SPARQL Remote Endpoints" in ch50
        assert "SHARED GRAPHS" in ch50
        assert "Admin > Federation Endpoints" not in ch50

        ch23 = (GUIDE_DIR / "23-sparql-console.md").read_text(encoding="utf-8")
        assert "SPARQL Remote Endpoints" in ch23
        assert "50-federation.md" in ch23

        glossary = (GUIDE_DIR / "appendix-d-glossary.md").read_text(encoding="utf-8")
        assert "**Federation (Shared Graphs & Instance Sync)**" in glossary
        assert "**SPARQL Remote Endpoints (Federated SPARQL)**" in glossary
