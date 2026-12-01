"""Unit & integration tests for the modernized 3D WebGL Graph renderer (GH #74).

Covers:
1. Backend registry, service generic ViewSpec, CONSTRUCT query routing, and saved view support.
2. Template rendering (graph_3d_view.html, view_toolbar.html, views_explorer.html,
   base.html, base_embed.html, embed_wrapper.html) — zero CDN scripts, zero inline
   event handlers, M050 unified toolbar integration.
3. Frontend build & lazy-loader contract (vendor-graph-3d.js chunk, ensureGraph3D,
   _wrapLazyMethod('initGraph3D', ...), core-vendor stays free of 3d-force-graph).
4. FastAPI route tests for /browser/views/generic/graph-3d and /browser/views/generic/graph-3d/data.
"""

from __future__ import annotations

import json
import re
import subprocess
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import jinja2
import pytest
from fastapi import FastAPI
from fastapi.templating import Jinja2Templates
from fastapi.testclient import TestClient

import app.template_helpers as th
from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.dependencies import (
    get_label_service,
    get_query_service,
    get_shapes_service,
    get_view_spec_service,
)
from app.middleware.csp import CSPMiddleware, get_csp_nonce
from app.sparql.query_service import VALID_RENDERERS
from app.views.registry import RENDERER_REGISTRY, get_registered_renderers
from app.views.router import _VALID_RENDERERS, router as views_router
from app.views.service import ViewSpec, ViewSpecService

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"
JS_DIR = FRONTEND_DIR / "static" / "js"
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"


@pytest.fixture(autouse=True)
def _reset_manifest_state():
    th._manifest = None
    th._manifest_loaded = False
    yield
    th._manifest = None
    th._manifest_loaded = False


def _make_jinja_env() -> jinja2.Environment:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=True,
    )
    env.filters["asset_url"] = th.asset_url
    env.globals["asset_manifest_available"] = th.is_asset_manifest_available()
    env.globals["csp_nonce"] = get_csp_nonce
    return env


def _run_node(script: str) -> dict:
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert proc.returncode == 0, (
        f"Node script failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout.strip())


# ---------------------------------------------------------------------------
# 1. Registry, Service & Saved View Registration
# ---------------------------------------------------------------------------


class TestGraph3DRegistryAndService:
    def test_graph_3d_registered_in_renderer_registry(self):
        assert "graph-3d" in RENDERER_REGISTRY
        entry = get_registered_renderers()["graph-3d"]
        assert entry["type"] == "graph-3d"
        assert entry["template"] == "browser/graph_3d_view.html"

    def test_graph_3d_in_router_and_saved_view_valid_renderers(self):
        assert "graph-3d" in _VALID_RENDERERS
        assert "graph-3d" in VALID_RENDERERS

    def test_generic_specs_includes_graph_3d(self):
        svc = ViewSpecService(
            client=MagicMock(),
            label_service=MagicMock(),
            shapes_service=MagicMock(),
        )
        svc.register_generic_views()
        iris = {s.spec_iri: s for s in svc._generic_specs}
        assert "urn:sempkm:view:generic-graph-3d" in iris
        spec = svc.get_generic_spec("graph-3d")
        assert spec is not None
        assert spec.spec_iri == "urn:sempkm:view:generic-graph-3d"
        assert spec.renderer_type == "graph-3d"
        assert spec.label == "3D Graph View"

    @pytest.mark.asyncio
    async def test_build_dynamic_query_routes_graph_3d_to_construct(self):
        svc = ViewSpecService(
            client=MagicMock(),
            label_service=MagicMock(),
            shapes_service=MagicMock(),
        )
        query, columns = await svc.build_dynamic_query(None, "graph-3d")
        assert "CONSTRUCT" in query
        assert columns == []


# ---------------------------------------------------------------------------
# 2. Templates & Strict CSP Hygiene
# ---------------------------------------------------------------------------


class TestGraph3DTemplates:
    def test_graph_3d_view_template_csp_and_m050_alignment(self):
        raw = (TEMPLATES_DIR / "browser" / "graph_3d_view.html").read_text(encoding="utf-8")
        assert "unpkg.com" not in raw
        assert "jsdelivr.net" not in raw
        assert "type_filter_pills.html" not in raw
        assert 'onchange=' not in raw
        assert 'onclick=' not in raw
        assert 'data-change-action="graph-3d-layout"' in raw
        assert 'data-action="graph-3d-fit"' in raw

        env = _make_jinja_env()
        spec = ViewSpec(
            spec_iri="urn:sempkm:view:generic-graph-3d",
            label="All Objects",
            target_class="",
            renderer_type="graph-3d",
            sparql_query="",
            source_model="system",
        )
        html = env.get_template("browser/graph_3d_view.html").render(
            spec=spec,
            spec_iri=spec.spec_iri,
            spec_iri_encoded="urn%3Asempkm%3Aview%3Ageneric-graph-3d",
            type_label="All Objects",
            type_iri="",
            type_colors={"urn:ex:Note": "#4e79a7"},
            available_layouts=[
                {"name": "d3-force-3d", "label": "Force-Directed 3D"},
                {"name": "ngraph", "label": "ngraph 3D"},
            ],
            sort_col="",
            sort_dir="asc",
            current_filter="",
            is_generic=True,
            selected_type="",
            graph_data_url="/browser/views/generic/graph-3d/data",
            types=[{"iri": "urn:ex:Note", "label": "Note"}],
            renderer="graph-3d",
            scope_query="",
            user_saved_queries=[],
            model_saved_queries=[],
        )
        assert 'id="fg3d-container"' in html
        assert 'data-testid="graph-3d-view"' in html
        assert 'data-input-action="filter-graph-3d"' in html
        assert 'id="layout-picker-3d"' in html
        assert 'SemPKM.initGraph3D' in html
        assert "unpkg.com" not in html

    def test_base_and_embed_templates_register_vendor_graph_3d(self):
        th._manifest = None
        th._manifest_loaded = True
        env = _make_jinja_env()

        base_html = env.from_string(
            '{% extends "base.html" %}{% block body %}<main>Hi</main>{% endblock %}'
        ).render()
        cfg = json.loads(
            re.search(
                r'<script id="sempkm-lazy-assets" type="application/json">(.*?)</script>',
                base_html,
                re.DOTALL,
            ).group(1)
        )
        assert cfg["vendor-graph-3d.js"] == "/js/vendor-graph-3d.js"
        assert "/js/graph-3d.js" not in base_html

        embed_html = env.get_template("base_embed.html").render()
        embed_cfg = json.loads(
            re.search(
                r'<script id="sempkm-lazy-assets" type="application/json">(.*?)</script>',
                embed_html,
                re.DOTALL,
            ).group(1)
        )
        assert embed_cfg["vendor-graph-3d.js"] == "/js/vendor-graph-3d.js"

        wrapper_html = env.get_template("browser/embed_wrapper.html").render(
            content='<div id="fg3d-container"></div>',
            embed_title="3D Graph View",
            embed_kind="graph-3d",
        )
        assert "/js/graph-3d.js" in wrapper_html

    def test_views_explorer_has_csp_safe_graph_3d_entry(self):
        env = _make_jinja_env()
        html = env.get_template("browser/views_explorer.html").render()
        assert 'data-renderer="graph-3d"' in html
        assert 'data-embed-url="/browser/views/generic/graph-3d?embed=1"' in html
        assert "3D Graph View" in html
        assert "onclick=" not in html
        assert "ondragstart=" not in html


# ---------------------------------------------------------------------------
# 3. Frontend Bundle & Lazy Loader Contract
# ---------------------------------------------------------------------------


class TestGraph3DLazyBundle:
    def test_graph_3d_js_syntax_and_dist_bundle(self):
        for rel in ("frontend/static/js/graph-3d.js", "frontend/src/vendor-graph-3d-entry.js"):
            target = REPO_ROOT / rel
            assert target.exists(), f"Missing {rel}"

        proc = subprocess.run(
            ["node", "--check", str(JS_DIR / "graph-3d.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr

        dist_dir = FRONTEND_DIR / "dist"
        manifest_path = dist_dir / "manifest.json"
        if not manifest_path.exists():
            pytest.skip("frontend/dist/manifest.json not built")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert "vendor-graph-3d.js" in manifest
        assert "graph-3d.js" in manifest
        v3d_file = dist_dir / manifest["vendor-graph-3d.js"]
        assert v3d_file.exists()
        assert (dist_dir / f"{manifest['vendor-graph-3d.js']}.gz").exists()
        assert v3d_file.stat().st_size > 200_000

        core_text = (dist_dir / manifest["core-vendor.js"]).read_text(encoding="utf-8", errors="ignore")
        assert "ForceGraph3D" not in core_text

    def test_lazy_loader_ensure_graph_3d_and_init_wrapper(self):
        result = _run_node(
            f"""
const fs = require('fs');
const vm = require('vm');

const createdScripts = [];
function makeEl(tag) {{
  const evs = {{}};
  return {{
    tagName: tag.toUpperCase(),
    dataset: {{}},
    attrs: {{}},
    parentNode: null,
    setAttribute(k, v) {{ this.attrs[k] = v; }},
    addEventListener(name, fn) {{ (evs[name] = evs[name] || []).push(fn); }},
    trigger(name) {{ (evs[name] || []).forEach(fn => fn()); }},
  }};
}}
const head = {{
  children: [],
  appendChild(el) {{ el.parentNode = this; this.children.push(el); createdScripts.push(el); }},
  removeChild(el) {{ this.children = this.children.filter(c => c !== el); el.parentNode = null; }},
}};
const listeners = {{}};
const sandbox = {{
  console, Promise, Object, Error, JSON,
  document: {{
    readyState: 'loading',
    head,
    documentElement: head,
    getElementById(id) {{
      if (id === 'sempkm-lazy-assets') {{
        return {{ textContent: JSON.stringify({{ 'vendor-graph-3d.js': '/assets/vendor-graph-3d-abcdef12.min.js' }}) }};
      }}
      return null;
    }},
    querySelector() {{ return null; }},
    createElement: makeEl,
    addEventListener(name, fn) {{ (listeners[name] = listeners[name] || []).push(fn); }},
  }},
}};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync({str(JS_DIR / 'lazy-loader.js')!r}, 'utf8'), sandbox);

let origCalledWith = null;
sandbox.SemPKM.initGraph3D = function(cid) {{ origCalledWith = cid; return 'ok'; }};
sandbox.initGraph3D = sandbox.SemPKM.initGraph3D;

// Fire DOMContentLoaded so _installCompatWrappers runs
(listeners['DOMContentLoaded'] || []).forEach(fn => fn());

(async () => {{
  const p = sandbox.SemPKM.initGraph3D('fg3d-container');
  const scriptSrc = createdScripts[0] && createdScripts[0].src;
  const fakeFG = function() {{}};
  sandbox.ForceGraph3D = fakeFG;
  createdScripts[0].trigger('load');
  const res = await p;
  const resolved = await sandbox.SemPKM.lazyLoad.ensureGraph3D();
  console.log(JSON.stringify({{
    scriptCount: createdScripts.length,
    scriptSrc,
    origCalledWith,
    res,
    sameGlobal: resolved === fakeFG,
    wrapped: Boolean(sandbox.SemPKM.initGraph3D._sempkmLazyWrapped),
  }}));
}})();
"""
        )
        assert result["scriptCount"] == 1
        assert result["scriptSrc"] == "/assets/vendor-graph-3d-abcdef12.min.js"
        assert result["origCalledWith"] == "fg3d-container"
        assert result["res"] == "ok"
        assert result["sameGlobal"] is True
        assert result["wrapped"] is True


# ---------------------------------------------------------------------------
# 4. FastAPI Route Tests
# ---------------------------------------------------------------------------


def _build_views_test_app() -> TestClient:
    app = FastAPI()
    app.add_middleware(CSPMiddleware)
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.filters["asset_url"] = th.asset_url
    templates.env.globals["asset_manifest_available"] = False
    templates.env.globals["csp_nonce"] = get_csp_nonce
    app.state.templates = templates
    app.include_router(views_router)

    fake_user = MagicMock(spec=User)
    fake_user.id = uuid.uuid4()
    fake_user.email = "owner@example.com"
    fake_user.role = "owner"

    mock_view_svc = MagicMock(spec=ViewSpecService)
    mock_view_svc._DEFAULT_COLUMNS = []
    mock_view_svc.build_dynamic_query = AsyncMock(
        return_value=("CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o }", [])
    )
    mock_view_svc.execute_graph_query = AsyncMock(
        return_value={
            "nodes": [
                {"id": "urn:ex:n1", "label": "Node One", "type": "urn:ex:Note", "type_label": "Note"},
                {"id": "urn:ex:n2", "label": "Node Two", "type": "urn:ex:Note", "type_label": "Note"},
            ],
            "edges": [
                {"source": "urn:ex:n1", "target": "urn:ex:n2", "predicate": "urn:ex:rel", "predicate_label": "related"}
            ],
            "type_colors": {"urn:ex:Note": "#4e79a7"},
        }
    )
    mock_view_svc.get_all_view_specs = AsyncMock(return_value=[])
    mock_view_svc.get_compatible_types = AsyncMock(
        return_value=[{"iri": "urn:ex:Note", "label": "Note"}]
    )

    mock_label_svc = MagicMock()
    mock_label_svc.resolve_batch = AsyncMock(return_value={})

    mock_shapes_svc = MagicMock()
    mock_shapes_svc.get_types = AsyncMock(
        return_value=[{"iri": "urn:ex:Note", "label": "Note"}]
    )

    mock_query_svc = MagicMock()
    mock_query_svc.list_user_queries = AsyncMock(return_value=[])
    mock_query_svc.list_model_queries = AsyncMock(return_value=[])

    app.dependency_overrides[get_current_user] = lambda: fake_user
    app.dependency_overrides[get_view_spec_service] = lambda: mock_view_svc
    app.dependency_overrides[get_label_service] = lambda: mock_label_svc
    app.dependency_overrides[get_shapes_service] = lambda: mock_shapes_svc
    app.dependency_overrides[get_query_service] = lambda: mock_query_svc

    return TestClient(app)


class TestGraph3DRoutes:
    def test_generic_graph_3d_route_renders_strict_csp_html(self):
        client = _build_views_test_app()
        resp = client.get("/browser/views/generic/graph-3d")
        assert resp.status_code == 200
        assert 'id="fg3d-container"' in resp.text
        assert 'data-testid="graph-3d-view"' in resp.text
        assert 'data-change-action="graph-3d-layout"' in resp.text
        assert 'data-action="graph-3d-fit"' in resp.text
        assert 'data-input-action="filter-graph-3d"' in resp.text
        assert "unpkg.com" not in resp.text
        csp = resp.headers.get("content-security-policy", "")
        assert "'unsafe-inline'" not in csp.split("style-src")[0]
        assert "'nonce-" in csp

    def test_generic_graph_3d_embed_mode(self):
        client = _build_views_test_app()
        resp = client.get("/browser/views/generic/graph-3d?embed=1")
        assert resp.status_code == 200
        assert resp.headers.get("x-embed-mode") == "1"
        assert "/js/graph-3d.js" in resp.text
        assert "vendor-graph-3d.js" in resp.text
        assert 'id="fg3d-container"' in resp.text

    def test_generic_graph_3d_data_endpoint_returns_graph_payload(self):
        client = _build_views_test_app()
        resp = client.get("/browser/views/generic/graph-3d/data")
        assert resp.status_code == 200
        payload = resp.json()
        assert len(payload["nodes"]) == 2
        assert len(payload["edges"]) == 1
        assert payload["type_colors"] == {"urn:ex:Note": "#4e79a7"}
