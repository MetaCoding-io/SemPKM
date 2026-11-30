"""Unit & integration tests for Wave 7 Views/Graph improvements (GH #96, GH #97).

Covers:
1. Explorer-aligned node colors (_apply_icon_colors) and research argument
   layout detection (_has_research_context) in app.views.router.
2. Graph template rendering (graph_view.html) with defaultLayout and clean
   model-layout divider behavior (zero premature divider before 'argument').
3. Basic PKM Event geo fields (wgs84:lat / wgs84:long) detected by
   ViewSpecService._detect_geo_fields and present in seed data (TOUR #60).
4. Timeline bar click opening object tab + refreshing right pane in timeline.js
   (TOUR #56), strict CSP (zero inline event handlers), and Map View SVG divIcon.
"""

from __future__ import annotations

import json
import re
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import jinja2
import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient
from rdflib import Graph, Literal, Namespace, URIRef

import app.template_helpers as th
from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.dependencies import (
    get_label_service,
    get_query_service,
    get_shapes_service,
    get_view_spec_service,
)
from app.middleware.csp import get_csp_nonce
from app.services.shapes import NodeShapeForm, PropertyShape
from app.views.router import _apply_icon_colors, _has_research_context, router as views_router
from app.views.service import ViewSpec, ViewSpecService

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
JS_DIR = REPO_ROOT / "frontend" / "static" / "js"
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"
BASIC_PKM_DIR = REPO_ROOT / "models" / "basic-pkm"

WGS84 = Namespace("http://www.w3.org/2003/01/geo/wgs84_pos#")
BPKM = Namespace("urn:sempkm:model:basic-pkm:")


def _make_jinja_env() -> jinja2.Environment:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=True,
    )
    env.filters["asset_url"] = th.asset_url
    env.globals["asset_manifest_available"] = th.is_asset_manifest_available()
    env.globals["csp_nonce"] = get_csp_nonce
    return env


def _build_graph_test_app(
    *,
    graph_result: dict,
    spec: ViewSpec | None = None,
    icon_service=None,
    model_layouts: list[dict] | None = None,
) -> FastAPI:
    app = FastAPI()
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.filters["asset_url"] = th.asset_url
    templates.env.globals["asset_manifest_available"] = th.is_asset_manifest_available()
    templates.env.globals["csp_nonce"] = get_csp_nonce
    app.state.templates = templates
    if icon_service is not None:
        app.state.icon_service = icon_service

    user = User(id=uuid.uuid4(), email="test@example.com", role="owner")
    app.dependency_overrides[get_current_user] = lambda: user

    view_svc = MagicMock(spec=ViewSpecService)
    view_svc.get_generic_spec = MagicMock(
        return_value=spec
        or ViewSpec(
            spec_iri="urn:sempkm:view:generic-graph",
            label="Graph View",
            target_class="",
            renderer_type="graph",
            sparql_query="CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }",
            source_model="system",
        )
    )
    view_svc.get_view_spec_by_iri = AsyncMock(return_value=spec)
    view_svc.get_view_specs_for_type = AsyncMock(return_value=[])
    view_svc.build_dynamic_query = AsyncMock(
        return_value=("CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }", [])
    )
    view_svc.execute_graph_query = AsyncMock(return_value=dict(graph_result))
    view_svc.expand_neighbors = AsyncMock(return_value=dict(graph_result))
    view_svc.get_model_layouts = AsyncMock(return_value=model_layouts or [])
    app.dependency_overrides[get_view_spec_service] = lambda: view_svc

    label_svc = MagicMock()
    label_svc.resolve_batch = AsyncMock(return_value={})
    app.dependency_overrides[get_label_service] = lambda: label_svc

    shapes_svc = MagicMock()
    shapes_svc.get_types = AsyncMock(return_value=[])
    app.dependency_overrides[get_shapes_service] = lambda: shapes_svc

    query_svc = MagicMock()
    query_svc.list_user_queries = AsyncMock(return_value=[])
    query_svc.list_model_queries = AsyncMock(return_value=[])
    query_svc.get_query = AsyncMock(return_value=None)
    app.dependency_overrides[get_query_service] = lambda: query_svc

    app.include_router(views_router)
    return app


# ── Icon Color Alignment & Research Detection ─────────────────


def test_apply_icon_colors_aligns_with_explorer_icons():
    icon_svc = MagicMock()
    icon_svc.get_icon_map.side_effect = lambda ctx="tree": (
        {
            "urn:sempkm:model:research:Claim": {"icon": "message-square", "color": "#f59e0b", "size": None},
            "urn:sempkm:model:basic-pkm:Note": {"icon": "file-text", "color": "var(--color-accent)", "size": 16},
        }
        if ctx == "tree"
        else {
            "urn:sempkm:model:research:Evidence": {"icon": "flask-conical", "color": "#10b981", "size": None},
        }
    )
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(icon_service=icon_svc)))

    result = {
        "nodes": [
            {"id": "urn:ex:c1", "type": "urn:sempkm:model:research:Claim", "color": "#aaaaaa"},
            {"id": "urn:ex:e1", "type": "urn:sempkm:model:research:Evidence", "color": "#bbbbbb"},
            {"id": "urn:ex:n1", "type": "urn:sempkm:model:basic-pkm:Note", "color": "#4e79a7"},
        ],
        "edges": [],
        "type_colors": {
            "urn:sempkm:model:research:Claim": "#aaaaaa",
            "urn:sempkm:model:basic-pkm:Note": "#4e79a7",
        },
    }

    updated = _apply_icon_colors(req, result)
    assert updated["type_colors"]["urn:sempkm:model:research:Claim"] == "#f59e0b"
    assert updated["type_colors"]["urn:sempkm:model:research:Evidence"] == "#10b981"
    # CSS var() colors must NOT replace valid hex palette colors on Cytoscape canvas
    assert updated["type_colors"]["urn:sempkm:model:basic-pkm:Note"] == "#4e79a7"
    assert updated["nodes"][0]["color"] == "#f59e0b"
    assert updated["nodes"][1]["color"] == "#10b981"


def test_apply_icon_colors_noop_when_icon_service_missing():
    req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    payload = {"nodes": [{"id": "n1", "type": "urn:ex:Note"}], "type_colors": {"urn:ex:Note": "#4e79a7"}}
    assert _apply_icon_colors(req, payload)["type_colors"] == {"urn:ex:Note": "#4e79a7"}


def test_has_research_context_variants():
    assert _has_research_context(type_iri="urn:sempkm:model:research:Claim") is True
    assert _has_research_context(spec_iri="urn:sempkm:model:research:EvidenceMapGraphView") is True
    assert _has_research_context(result={"nodes": [{"type": "urn:sempkm:model:research:Paper"}], "edges": []}) is True
    assert _has_research_context(result={"nodes": [], "edges": [{"predicate": "urn:sempkm:model:research:supports"}]}) is True
    assert _has_research_context(
        type_iri="urn:sempkm:model:basic-pkm:Note",
        spec_iri="urn:sempkm:view:generic-graph",
        result={"nodes": [{"type": "urn:sempkm:model:basic-pkm:Note"}], "edges": []},
    ) is False


def test_generic_graph_route_includes_argument_layout_and_icon_colors():
    icon_svc = MagicMock()
    icon_svc.get_icon_map.return_value = {
        "urn:sempkm:model:research:Paper": {"icon": "book-open", "color": "#6366f1", "size": None},
    }
    graph_result = {
        "nodes": [{"id": "urn:ex:p1", "label": "Paper 1", "type": "urn:sempkm:model:research:Paper", "color": "#111111"}],
        "edges": [],
        "type_colors": {"urn:sempkm:model:research:Paper": "#111111"},
    }
    app = _build_graph_test_app(graph_result=graph_result, icon_service=icon_svc)
    client = TestClient(app)

    html_resp = client.get("/browser/views/generic/graph?type=urn%3Asempkm%3Amodel%3Aresearch%3APaper")
    assert html_resp.status_code == 200
    assert '<option value="argument" selected>Claims / Evidence Hierarchy</option>' in html_resp.text
    assert "--- Model Layouts ---" not in html_resp.text
    assert '"argument"' in html_resp.text

    json_resp = client.get("/browser/views/generic/graph/data?type=urn%3Asempkm%3Amodel%3Aresearch%3APaper")
    assert json_resp.status_code == 200
    payload = json_resp.json()
    assert payload["type_colors"]["urn:sempkm:model:research:Paper"] == "#6366f1"
    assert payload["nodes"][0]["color"] == "#6366f1"


def test_generic_graph_non_research_keeps_fcose_default():
    graph_result = {
        "nodes": [{"id": "urn:ex:n1", "label": "Note 1", "type": "urn:sempkm:model:basic-pkm:Note"}],
        "edges": [],
        "type_colors": {"urn:sempkm:model:basic-pkm:Note": "#4e79a7"},
    }
    app = _build_graph_test_app(graph_result=graph_result)
    client = TestClient(app)

    html_resp = client.get("/browser/views/generic/graph")
    assert html_resp.status_code == 200
    assert '<option value="fcose" selected>Force-Directed</option>' in html_resp.text
    assert 'value="argument"' not in html_resp.text


# ── Basic PKM Geo Shapes & Seed Data (TOUR #60) ───────────────


@pytest.mark.asyncio
async def test_basic_pkm_event_shape_and_seed_have_wgs84_geo_coordinates():
    shapes_data = json.loads((BASIC_PKM_DIR / "shapes" / "basic-pkm.jsonld").read_text(encoding="utf-8"))
    event_shapes = [
        node for node in shapes_data.get("@graph", [])
        if node.get("@id") == "bpkm:EventShape"
    ]
    assert len(event_shapes) == 1
    prop_paths = {p["sh:path"]["@id"] for p in event_shapes[0]["sh:property"]}
    assert "wgs84:lat" in prop_paths
    assert "wgs84:long" in prop_paths

    # Verify ViewSpecService._detect_geo_fields recognizes the exact EventShape properties
    form = NodeShapeForm(
        shape_iri="urn:sempkm:model:basic-pkm:EventShape",
        target_class=str(BPKM.Event),
        label="Event",
        properties=[
            PropertyShape(path=str(WGS84.lat), name="Latitude", order=4.1, datatype="http://www.w3.org/2001/XMLSchema#decimal"),
            PropertyShape(path=str(WGS84.long), name="Longitude", order=4.2, datatype="http://www.w3.org/2001/XMLSchema#decimal"),
        ],
    )
    shapes_mock = MagicMock()
    shapes_mock.get_form_for_type = AsyncMock(return_value=form)
    svc = ViewSpecService(client=MagicMock(), label_service=MagicMock(), shapes_service=shapes_mock)
    lat_field, lng_field = await svc._detect_geo_fields(str(BPKM.Event))
    assert lat_field is not None and lat_field.path == str(WGS84.lat)
    assert lng_field is not None and lng_field.path == str(WGS84.long)

    # Verify seed JSON-LD parses with >= 2 geotagged Event nodes with numeric lat/long
    seed_graph = Graph()
    seed_graph.parse(data=(BASIC_PKM_DIR / "seed" / "basic-pkm.jsonld").read_text(encoding="utf-8"), format="json-ld")
    geotagged = []
    for subj in (BPKM["seed-event-offsite"], BPKM["seed-event-review-exception"]):
        lat = seed_graph.value(subj, WGS84.lat)
        lng = seed_graph.value(subj, WGS84.long)
        assert isinstance(lat, Literal) and isinstance(lng, Literal)
        lat_val = float(lat)
        lng_val = float(lng)
        assert -90.0 <= lat_val <= 90.0
        assert -180.0 <= lng_val <= 180.0
        geotagged.append((str(subj), lat_val, lng_val))
    assert len(geotagged) == 2


# ── Timeline Bar Click & Map View Templates (TOUR #56, #60) ───


def test_timeline_and_map_templates_are_csp_clean_and_wire_behaviors():
    env = _make_jinja_env()

    tl_html = env.get_template("browser/timeline_view.html").render(
        spec=SimpleNamespace(spec_iri="urn:sempkm:view:generic-timeline", label="Timeline View", renderer_type="timeline"),
        spec_iri_encoded="urn%3Asempkm%3Aview%3Ageneric-timeline",
        date_fields={"start": "urn:sempkm:model:basic-pkm:scheduledStart"},
        timeline_data_url="/browser/views/generic/timeline/data",
        type_label="Task",
        selected_type="urn:sempkm:model:basic-pkm:Task",
        is_generic=True,
        scope_query="",
        types=[],
        renderer="timeline",
        pagination_base_url="/browser/views/generic/timeline",
        pag_extra="",
        type_iri="urn:sempkm:model:basic-pkm:Task",
        current_filter="",
        model_view_specs=[],
        user_saved_queries=[],
        model_saved_queries=[],
    )
    assert "SemPKM.initTimeline" in tl_html
    assert "hx-on:" not in tl_html

    map_html = env.get_template("browser/map_view.html").render(
        spec=SimpleNamespace(spec_iri="urn:sempkm:view:generic-map", label="Map View", renderer_type="map"),
        spec_iri_encoded="urn%3Asempkm%3Aview%3Ageneric-map",
        geo_fields={"lat": "http://www.w3.org/2003/01/geo/wgs84_pos#lat", "lng": "http://www.w3.org/2003/01/geo/wgs84_pos#long"},
        map_data_url="/browser/views/generic/map/data",
        type_label="Event",
        selected_type="urn:sempkm:model:basic-pkm:Event",
        is_generic=True,
        scope_query="",
        types=[],
        renderer="map",
        pagination_base_url="/browser/views/generic/map",
        pag_extra="",
        type_iri="urn:sempkm:model:basic-pkm:Event",
        current_filter="",
        model_view_specs=[],
        user_saved_queries=[],
        model_saved_queries=[],
    )
    assert "map-pin-marker" in map_html
    assert "L.divIcon" in map_html
    assert "SemPKM.openTab" in map_html
    assert "hx-on:" not in map_html


def test_timeline_js_on_click_opens_tab_and_refreshes_right_pane():
    timeline_js = JS_DIR / "timeline.js"
    assert timeline_js.is_file()

    script = f"""
    const assert = require('assert');
    const fs = require('fs');
    const calls = {{ openTab: [], refreshRightPane: [] }};
    let capturedOpts = null;
    const containerEl = {{
      id: 'timeline-container',
      innerHTML: '',
      querySelectorAll: () => [],
      parentElement: {{ parentElement: null }},
      closest: () => null,
    }};
    global.apiFetch = async () => ({{
      ok: true,
      json: async () => ({{
        tasks: [{{ id: 'urn:sempkm:task:1', name: 'Draft Spec', start: '2026-11-01', end: '2026-11-02', progress: 0 }}]
      }})
    }});
    global.window = {{
      SemPKM: {{
        openTab: (id, title) => calls.openTab.push([id, title]),
        refreshRightPane: (id) => calls.refreshRightPane.push(id),
        registerCleanup: () => {{}},
        apiFetch: global.apiFetch,
      }}
    }};
    global.document = {{
      getElementById: (id) => (id === 'timeline-container' ? containerEl : null),
      createElement: () => ({{ setAttribute: () => {{}} }}),
      head: {{ appendChild: () => {{}} }},
      addEventListener: () => {{}},
      removeEventListener: () => {{}},
      querySelectorAll: () => [],
      querySelector: () => null,
    }};
    global.Gantt = function(_selector, _tasks, opts) {{
      capturedOpts = opts;
      this.change_view_mode = () => {{}};
      this.hide_popup = () => {{ calls.hidPopup = true; }};
    }};
    eval(fs.readFileSync({json.dumps(str(timeline_js))}, 'utf8'));
    (async () => {{
      window.SemPKM.initTimeline(
        'timeline-container',
        '/browser/views/generic/timeline/data'
      );
      await new Promise((r) => setTimeout(r, 20));
      assert(capturedOpts && typeof capturedOpts.on_click === 'function', 'on_click handler registered');
      assert.strictEqual(capturedOpts.popup_on, 'hover');
      capturedOpts.on_click({{ id: 'urn:sempkm:task:1', name: 'Draft Spec' }});
      assert.deepStrictEqual(calls.refreshRightPane, ['urn:sempkm:task:1']);
      assert.deepStrictEqual(calls.openTab, [['urn:sempkm:task:1', 'Draft Spec']]);
    }})().catch((err) => {{ console.error(err); process.exit(1); }});
    """
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert proc.returncode == 0, f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
