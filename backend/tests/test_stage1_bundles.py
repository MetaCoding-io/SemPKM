"""Stage 1 Track 1A tests: Bundle Diet + Shared Client Primitives.

Covers:
1. Frontend bundle build & manifest contract (core-vendor.js, vendor-graph.js,
   vendor-highlight.js, vendor-tour.js/.css, backward-compat vendor.js alias,
   and size reduction vs. the legacy 1.5 MB monolith).
2. Jinja2 compilation and rendering of base.html & base_embed.html in both
   dev mode (no manifest) and production mode (hashed manifest).
3. Syntax validation (`node --check`) of frontend/build.js and all 4 new
   shared JS modules (lazy-loader.js, island-host.js, command-client.js, ui-chrome.js).
4. Runtime behavior verification of all 4 JS modules via Node VM + synthetic DOM:
   - lazy-loader: dev/prod resolution, deduplication, error retry, ensure* globals
   - island-host: <sempkm-island> mount, late registration, AbortSignal, onResize,
     onVisibility (Dockview + visibilitychange), emit, teardown
   - command-client: optimistic/rollback, atomic @slot: batch, Undo toast ->
     POST /browser/events/{iri}/undo, drafts save/load/clear/TTL prune
   - ui-chrome: #sempkm-toasts stack, dialog.sempkm-dialog confirm/prompt,
     htmx:confirm interception, [popover].sempkm-popover positioning + fallback,
     htmx:beforeSwap/responseError/sendError JSON error boundary
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import jinja2
import pytest

import app.template_helpers as th
from app.middleware.csp import get_csp_nonce

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"
JS_DIR = FRONTEND_DIR / "static" / "js"
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"

NEW_JS_MODULES = [
    "lazy-loader.js",
    "island-host.js",
    "command-client.js",
    "command-palette.js",
    "ui-chrome.js",
]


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
# 1. JS Syntax & Build Output Contract
# ---------------------------------------------------------------------------


class TestBundleDietAndSyntax:
    @pytest.mark.parametrize(
        "rel_path",
        ["frontend/build.js"] + [f"frontend/static/js/{m}" for m in NEW_JS_MODULES],
    )
    def test_node_syntax_check_passes(self, rel_path: str):
        target = REPO_ROOT / rel_path
        assert target.exists(), f"Expected file {rel_path} to exist"
        proc = subprocess.run(
            ["node", "--check", str(target)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"Syntax error in {rel_path}: {proc.stderr}"

    def test_build_js_defines_split_vendor_bundles(self):
        src = (FRONTEND_DIR / "build.js").read_text(encoding="utf-8")
        for key in (
            "manifest['core-vendor.js']",
            "manifest['vendor.js']",
            "manifest['vendor-graph.js']",
            "manifest['vendor-highlight.js']",
            "manifest['vendor-tour.js']",
            "manifest['vendor-tour.css']",
            "manifest['vendor.css']",
        ):
            assert key in src, f"build.js must register {key}"

    def test_built_dist_manifest_and_bundle_sizes(self):
        dist_dir = FRONTEND_DIR / "dist"
        manifest_path = dist_dir / "manifest.json"
        if not manifest_path.exists():
            pytest.skip("frontend/dist/manifest.json not built in this environment")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        # Required split vendor bundles + backward-compatible aliases
        for key in (
            "core-vendor.js",
            "vendor.js",
            "vendor-graph.js",
            "vendor-highlight.js",
            "vendor-tour.js",
            "vendor-tour.css",
            "vendor.css",
            *NEW_JS_MODULES,
        ):
            assert key in manifest, f"{key} missing from dist/manifest.json"
            asset_file = dist_dir / manifest[key]
            assert asset_file.exists(), f"Built file missing: {asset_file}"
            assert (dist_dir / f"{manifest[key]}.gz").exists(), f"Missing .gz for {asset_file}"

        # Backward-compat alias points to lean core-vendor bundle
        assert manifest["vendor.js"] == manifest["core-vendor.js"]
        assert manifest["vendor.css"] == manifest["vendor-tour.css"]
        assert (dist_dir / "vendor.min.js").exists()

        # Core bundle must be dramatically leaner than legacy 1.5 MB vendor.js
        core_bytes = (dist_dir / manifest["core-vendor.js"]).stat().st_size
        core_gz_bytes = (dist_dir / f"{manifest['core-vendor.js']}.gz").stat().st_size
        graph_bytes = (dist_dir / manifest["vendor-graph.js"]).stat().st_size
        hljs_bytes = (dist_dir / manifest["vendor-highlight.js"]).stat().st_size
        tour_bytes = (dist_dir / manifest["vendor-tour.js"]).stat().st_size

        assert core_bytes < 700_000, f"core-vendor.js too large: {core_bytes} bytes"
        assert core_gz_bytes < 200_000, f"core-vendor.js.gz too large: {core_gz_bytes} bytes"
        assert graph_bytes > 400_000, "vendor-graph.js should hold Cytoscape + layouts"
        assert hljs_bytes > 50_000, "vendor-highlight.js should hold highlight.js"
        assert tour_bytes > 5_000, "vendor-tour.js should hold driver.js"

        # Core bundle must not contain heavy lazy-only or retired libraries
        core_text = (dist_dir / manifest["core-vendor.js"]).read_text(encoding="utf-8", errors="ignore")
        assert "cytoscape-dagre" not in core_text
        assert "cytoscape-fcose" not in core_text
        assert "ninja-keys" not in core_text

        # Shared CodeMirror 6 core deduplication contract
        assert "codemirror-core.js" in manifest
        assert "codemirror-markdown.js" in manifest
        assert "codemirror-sparql.js" in manifest
        cm_sparql_bytes = (dist_dir / manifest["codemirror-sparql.js"]).stat().st_size
        assert cm_sparql_bytes < 100_000, f"codemirror-sparql.js should be a thin lang pack, got {cm_sparql_bytes}"


# ---------------------------------------------------------------------------
# 2. Template Compilation & Rendering (base.html, base_embed.html)
# ---------------------------------------------------------------------------


class TestBaseTemplates:
    def test_base_html_renders_dev_mode_cleanly(self):
        th._manifest = None
        th._manifest_loaded = True
        env = _make_jinja_env()

        # Render with stub sidebar block override so base.html renders standalone
        child = env.from_string(
            '{% extends "base.html" %}'
            "{% block body %}<main>Hello</main>{% endblock %}"
        )
        html = child.render()

        # Loads lean core-vendor.js, NOT monolithic vendor.js
        assert '<script src="/js/core-vendor.js"></script>' in html
        assert '/js/vendor.js' not in html

        # <head> has no render-blocking gridstack.js or vendor.css
        head_match = re.search(r"<head>(.*?)</head>", html, re.DOTALL)
        assert head_match is not None
        head_html = head_match.group(1)
        assert '<script src="/js/gridstack.js"></script>' not in head_html
        assert "/css/vendor.css" not in head_html

        # Emits valid #sempkm-lazy-assets JSON config
        cfg_match = re.search(
            r'<script id="sempkm-lazy-assets" type="application/json">(.*?)</script>',
            html,
            re.DOTALL,
        )
        assert cfg_match is not None
        lazy_cfg = json.loads(cfg_match.group(1))
        assert lazy_cfg["vendor-graph.js"] == "/js/vendor-graph.js"
        assert lazy_cfg["vendor-highlight.js"] == "/js/vendor-highlight.js"
        assert lazy_cfg["vendor-tour.js"] == "/js/vendor-tour.js"
        assert lazy_cfg["vendor-tour.css"] == "/css/vendor-tour.css"
        assert lazy_cfg["gridstack.js"] == "/js/gridstack.js"
        assert lazy_cfg["codemirror-core.js"] == "/js/codemirror-core.js"
        assert lazy_cfg["codemirror-markdown.js"] == "/js/codemirror-markdown.js"
        assert lazy_cfg["codemirror-sparql.js"] == "/js/codemirror-sparql.js"

        # Single top-layer toast stack present
        assert 'id="sempkm-toasts"' in html
        assert 'popover="manual"' in html

        # Stage 1 shared scripts load in base.html BEFORE actions.js (which replaced sempkm-shims.js)
        actions_pos = html.index('/js/actions.js')
        assert '/js/theme-init.js' in html
        assert '/js/sempkm-shims.js' not in html
        for script_name in (
            "/js/lazy-loader.js",
            "/js/ui-chrome.js",
            "/js/command-client.js",
            "/js/island-host.js",
            "/js/event-bus.js",
        ):
            assert script_name in html, f"{script_name} missing from base.html"
            assert html.index(script_name) < actions_pos, (
                f"{script_name} must load before actions.js"
            )

        # Route-split: non-workspace pages using base.html stay lean (no workspace/editor/gridstack bundles)
        assert '/js/workspace.js' not in html
        assert '/js/gridstack.js" defer>' not in html
        assert '/js/codemirror-markdown.js" defer>' not in html
        assert '/css/workspace.css' not in html

    def test_workspace_html_loads_workspace_and_deferred_editor_bundles(self):
        th._manifest = None
        th._manifest_loaded = True
        env = _make_jinja_env()

        # Render workspace.html with stubbed body to verify route-split CSS & scripts
        ws_src = (TEMPLATES_DIR / "browser" / "workspace.html").read_text(encoding="utf-8")
        # Extract blocks cleanly by rendering a child that overrides heavy includes
        child = env.from_string(
            '{% extends "browser/workspace.html" %}'
            "{% block body %}<main>Workspace</main>{% endblock %}"
        )
        html = child.render()

        assert '<link rel="stylesheet" href="/css/workspace.css">' in html
        assert '<script src="/js/command-palette.js"></script>' in html
        assert '<script src="/js/workspace.js"></script>' in html
        assert html.index('/js/lazy-loader.js') < html.index('/js/workspace.js')
        assert '<script src="/js/gridstack.js" defer></script>' in html
        assert '<script src="/js/codemirror-core.js" defer></script>' in html
        assert '<script src="/js/codemirror-markdown.js" defer></script>' in html

    def test_base_html_renders_production_manifest_urls(self):
        th._manifest = {
            "core-vendor.js": "core-vendor-11111111.min.js",
            "vendor-graph.js": "vendor-graph-22222222.min.js",
            "vendor-highlight.js": "vendor-highlight-33333333.min.js",
            "vendor-tour.js": "vendor-tour-44444444.min.js",
            "vendor-tour.css": "vendor-tour-55555555.min.css",
            "gridstack.js": "gridstack-66666666.min.js",
            "gridstack.css": "gridstack-77777777.min.css",
            "codemirror-markdown.js": "codemirror-markdown-88888888.min.js",
            "editor.js": "editor-99999999.min.js",
            "lazy-loader.js": "lazy-loader-aaaaaaaa.min.js",
            "ui-chrome.js": "ui-chrome-bbbbbbbb.min.js",
            "command-client.js": "command-client-cccccccc.min.js",
            "island-host.js": "island-host-dddddddd.min.js",
            "event-bus.js": "event-bus-eeeeeeee.min.js",
        }
        th._manifest_loaded = True
        env = _make_jinja_env()

        child = env.from_string(
            '{% extends "base.html" %}'
            "{% block body %}<main>Prod</main>{% endblock %}"
        )
        html = child.render()

        assert '<script src="/assets/core-vendor-11111111.min.js"></script>' in html
        assert '<script src="/assets/lazy-loader-aaaaaaaa.min.js"></script>' in html
        assert '<script src="/assets/ui-chrome-bbbbbbbb.min.js"></script>' in html
        assert '<script src="/assets/command-client-cccccccc.min.js"></script>' in html
        assert '<script src="/assets/island-host-dddddddd.min.js"></script>' in html
        assert '<script src="/assets/event-bus-eeeeeeee.min.js"></script>' in html

        cfg_match = re.search(
            r'<script id="sempkm-lazy-assets" type="application/json">(.*?)</script>',
            html,
            re.DOTALL,
        )
        lazy_cfg = json.loads(cfg_match.group(1))
        assert lazy_cfg["vendor-graph.js"] == "/assets/vendor-graph-22222222.min.js"
        assert lazy_cfg["vendor-tour.css"] == "/assets/vendor-tour-55555555.min.css"

    def test_base_embed_html_uses_core_vendor_and_lazy_loader(self):
        th._manifest = {
            "core-vendor.js": "core-vendor-11111111.min.js",
            "vendor-graph.js": "vendor-graph-22222222.min.js",
            "lazy-loader.js": "lazy-loader-aaaaaaaa.min.js",
            "markdown-render.js": "markdown-render-ffffffff.min.js",
        }
        th._manifest_loaded = True
        env = _make_jinja_env()

        tmpl = env.get_template("base_embed.html")
        html = tmpl.render()

        assert "/assets/core-vendor-11111111.min.js" in html
        assert "vendor.js" not in html
        assert "/assets/lazy-loader-aaaaaaaa.min.js" in html
        assert html.index("/assets/lazy-loader-aaaaaaaa.min.js") < html.index(
            "/assets/markdown-render-ffffffff.min.js"
        )

    def test_base_embed_html_includes_theme_style_views_css_and_theme_sync(self):
        """Regression test: base_embed.html loads theme/style/workspace/forms/views CSS,
        syncs data-theme with parent/localStorage/postMessage, and bridges SemPKM.openTab."""
        th._manifest = None
        th._manifest_loaded = True
        env = _make_jinja_env()

        html = env.get_template("base_embed.html").render()
        for css_href in (
            "/css/theme.css",
            "/css/style.css",
            "/css/workspace.css",
            "/css/forms.css",
            "/css/views.css",
        ):
            assert f'href="{css_href}"' in html, f"{css_href} missing from base_embed.html"

        assert '<script src="/js/api-fetch.js"></script>' in html
        assert 'class="sempkm-embed-body"' in html
        assert "setAttribute('data-theme'" in html
        assert "MutationObserver" in html
        assert "sempkm:theme-change" in html
        assert "window.SemPKM.openTab" in html

        # embed_wrapper.html wraps view fragments inside .group-editor-area for htmx targets
        wrapper_tmpl = env.get_template("browser/embed_wrapper.html")
        cards_embed_html = wrapper_tmpl.render(
            content='<div class="card-grid">Card</div>',
            embed_title="Notes Cards",
            embed_kind="",
        )
        assert 'class="group-editor-area embed-view-container"' in cards_embed_html
        assert 'data-embed-mode="1"' in cards_embed_html
        assert "<title>Notes Cards — SemPKM</title>" in cards_embed_html

        dash_embed_html = wrapper_tmpl.render(
            content='<div class="dashboard-page">Dash</div>',
            embed_title="Overview",
            embed_kind="dashboard",
        )
        assert "/css/gridstack.css" in dash_embed_html
        assert "/js/gridstack.js" in dash_embed_html

        graph_embed_html = wrapper_tmpl.render(
            content='<div id="cy-container"></div>',
            embed_title="Graph",
            embed_kind="graph",
        )
        assert "/js/graph.js" in graph_embed_html

        # Verify model-spec view routes (table/card/graph) all support ?embed=1
        views_router_src = (
            REPO_ROOT / "backend" / "app" / "views" / "router.py"
        ).read_text(encoding="utf-8")
        for fn_name, tmpl_name in (
            ("async def table_view(", "browser/table_view.html"),
            ("async def cards_view(", "browser/cards_view.html"),
            ("async def graph_view(", "browser/graph_view.html"),
        ):
            fn_start = views_router_src.index(fn_name)
            fn_chunk = views_router_src[fn_start : fn_start + 6500]
            assert "embed: int = Query(default=0)" in fn_chunk, (
                f"{fn_name} must accept embed query param"
            )
            assert f'_embed_response(templates, request, "{tmpl_name}"' in fn_chunk, (
                f"{fn_name} must wrap {tmpl_name} via _embed_response when embed=1"
            )


# ---------------------------------------------------------------------------
# 3. Runtime Behavioral Tests of All 4 JS Primitives (via Node VM)
# ---------------------------------------------------------------------------


class TestClientPrimitivesRuntime:
    def test_lazy_loader_resolution_dedupe_retry_and_ensure(self):
        result = _run_node(
            f"""
const fs = require('fs');
const vm = require('vm');

const createdScripts = [];
const createdLinks = [];
const listeners = {{}};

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
  appendChild(el) {{
    el.parentNode = this;
    this.children.push(el);
    if (el.tagName === 'SCRIPT') createdScripts.push(el);
    if (el.tagName === 'LINK') createdLinks.push(el);
  }},
  removeChild(el) {{
    this.children = this.children.filter(c => c !== el);
    el.parentNode = null;
  }}
}};

const sandbox = {{
  console,
  Promise,
  Object,
  Error,
  JSON,
  document: {{
    readyState: 'complete',
    head,
    documentElement: head,
    getElementById(id) {{
      if (id === 'sempkm-lazy-assets') {{
        return {{ textContent: JSON.stringify({{
          'vendor-graph.js': '/assets/vendor-graph-deadbeef.min.js',
          'vendor-tour.js': '/assets/vendor-tour-12345678.min.js',
          'vendor-tour.css': '/assets/vendor-tour-87654321.min.css'
        }}) }};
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

(async () => {{
  const ll = sandbox.SemPKM.lazyLoad;

  // 1. Resolution: prod config vs dev fallback
  const prodUrl = ll.resolveAsset('vendor-graph.js');
  const devJsUrl = ll.resolveAsset('custom-widget.js');
  const devCssUrl = ll.resolveAsset('custom-widget.css');

  // 2. Concurrent deduplication for ensureCytoscape()
  const p1 = ll.ensureCytoscape();
  const p2 = ll.ensureCytoscape();
  const scriptsAfterTwoCalls = createdScripts.length;
  const fakeCy = function() {{}};
  sandbox.cytoscape = fakeCy;
  createdScripts[0].trigger('load');
  const [r1, r2] = await Promise.all([p1, p2]);

  // 3. Immediate resolve when global already present
  const scriptsBeforeRepeat = createdScripts.length;
  const r3 = await ll.ensureCytoscape();
  const scriptsAfterRepeat = createdScripts.length;

  // 4. Error eviction + retry
  const failPromise = ll.loadScript('/js/flaky.js');
  createdScripts[createdScripts.length - 1].trigger('error');
  let errored = false;
  try {{ await failPromise; }} catch (_) {{ errored = true; }}
  const retryPromise = ll.loadScript('/js/flaky.js');
  createdScripts[createdScripts.length - 1].trigger('load');
  await retryPromise;

  // 5. ensureDriver loads both CSS and JS
  const dPromise = ll.ensureDriver();
  sandbox.driver = {{ js: {{ driver: function() {{ return 'drv'; }} }} }};
  createdLinks[createdLinks.length - 1].trigger('load');
  createdScripts[createdScripts.length - 1].trigger('load');
  const drv = await dPromise;

  console.log(JSON.stringify({{
    prodUrl,
    devJsUrl,
    devCssUrl,
    scriptsAfterTwoCalls,
    sameResolved: r1 === fakeCy && r2 === fakeCy && r3 === fakeCy,
    noExtraScriptOnCachedGlobal: scriptsBeforeRepeat === scriptsAfterRepeat,
    errored,
    driverResult: drv(),
    tourCssHref: createdLinks[0].href,
  }}));
}})();
"""
        )
        assert result["prodUrl"] == "/assets/vendor-graph-deadbeef.min.js"
        assert result["devJsUrl"] == "/js/custom-widget.js"
        assert result["devCssUrl"] == "/css/custom-widget.css"
        assert result["scriptsAfterTwoCalls"] == 1
        assert result["sameResolved"] is True
        assert result["noExtraScriptOnCachedGlobal"] is True
        assert result["errored"] is True
        assert result["driverResult"] == "drv"
        assert result["tourCssHref"] == "/assets/vendor-tour-87654321.min.css"

    def test_lazy_loader_awaits_pending_deferred_script_while_loading(self):
        """Regression test for Critic #3: static <script defer> while readyState === 'loading'."""
        result = _run_node(
            f"""
const fs = require('fs');
const vm = require('vm');

const createdScripts = [];
const docListeners = {{}};

function makeScript(src, isDefer) {{
  const evs = {{}};
  return {{
    tagName: 'SCRIPT',
    src,
    defer: Boolean(isDefer),
    dataset: {{}},
    attrs: isDefer ? {{ defer: '' }} : {{}},
    parentNode: null,
    hasAttribute(k) {{ return k in this.attrs; }},
    setAttribute(k, v) {{ this.attrs[k] = v; }},
    addEventListener(name, fn) {{ (evs[name] = evs[name] || []).push(fn); }},
    removeEventListener(name, fn) {{
      evs[name] = (evs[name] || []).filter(f => f !== fn);
    }},
    trigger(name) {{ (evs[name] || []).slice().forEach(fn => fn()); }},
  }};
}}

const existingCm = makeScript('/assets/codemirror-markdown-deadbeef.min.js', true);
const existingErr = makeScript('/assets/broken-defer.min.js', true);
const existingByUrl = {{
  '/assets/codemirror-markdown-deadbeef.min.js': existingCm,
  '/assets/broken-defer.min.js': existingErr,
}};

const head = {{
  children: [],
  appendChild(el) {{
    el.parentNode = this;
    this.children.push(el);
    createdScripts.push(el);
  }},
  removeChild(el) {{
    this.children = this.children.filter(c => c !== el);
    el.parentNode = null;
  }},
}};

const sandbox = {{
  console,
  Promise,
  Object,
  Error,
  JSON,
  document: {{
    readyState: 'loading',
    head,
    documentElement: head,
    getElementById(id) {{
      if (id === 'sempkm-lazy-assets') {{
        return {{
          textContent: JSON.stringify({{
            'codemirror-markdown.js': '/assets/codemirror-markdown-deadbeef.min.js',
          }}),
        }};
      }}
      return null;
    }},
    querySelector(sel) {{
      const m = sel.match(/script\\[src="([^"]+)"\\]/);
      return m ? (existingByUrl[m[1]] || null) : null;
    }},
    createElement(tag) {{ return makeScript('', false); }},
    addEventListener(name, fn) {{ (docListeners[name] = docListeners[name] || []).push(fn); }},
    removeEventListener(name, fn) {{
      docListeners[name] = (docListeners[name] || []).filter(f => f !== fn);
    }},
    trigger(name) {{ (docListeners[name] || []).slice().forEach(fn => fn()); }},
  }},
}};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync({str(JS_DIR / 'lazy-loader.js')!r}, 'utf8'), sandbox);

(async () => {{
  const ll = sandbox.SemPKM.lazyLoad;

  // 1. Call ensureCodeMirror() twice while document.readyState === 'loading'
  let settledEarly = false;
  const p1 = ll.ensureCodeMirror().then(v => {{ settledEarly = true; return v; }});
  const p2 = ll.ensureCodeMirror();

  // Flush microtasks — must NOT resolve before deferred script executes!
  await Promise.resolve();
  await Promise.resolve();
  const stillPendingBeforeDCL = !settledEarly;

  // 2. Simulate deferred script executing just before DOMContentLoaded
  const fakeCm = {{ EditorView: function() {{}} }};
  sandbox.CM_Markdown = fakeCm;
  sandbox.document.readyState = 'interactive';
  sandbox.document.trigger('DOMContentLoaded');

  const [r1, r2] = await Promise.all([p1, p2]);

  // 3. Deferred script error rejects cleanly & evicts cache for retry
  sandbox.document.readyState = 'loading';
  const errP = ll.loadScript('/assets/broken-defer.min.js');
  existingErr.trigger('error');
  let deferErrored = false;
  try {{ await errP; }} catch (_) {{ deferErrored = true; }}

  // Retry succeeds when load fires on the deferred script
  const retryP = ll.loadScript('/assets/broken-defer.min.js');
  existingErr.trigger('load');
  await retryP;

  console.log(JSON.stringify({{
    stillPendingBeforeDCL,
    resolvedSameCm: r1 === fakeCm && r2 === fakeCm,
    noDuplicateScriptInjected: createdScripts.length === 0,
    markedLoaded: existingCm.dataset.sempkmLoaded === 'true',
    deferErrored,
    errMarkedLoadedOnRetry: existingErr.dataset.sempkmLoaded === 'true',
  }}));
}})();
"""
        )
        assert result["stillPendingBeforeDCL"] is True
        assert result["resolvedSameCm"] is True
        assert result["noDuplicateScriptInjected"] is True
        assert result["markedLoaded"] is True
        assert result["deferErrored"] is True
        assert result["errMarkedLoadedOnRetry"] is True

    def test_island_host_lifecycle_abort_resize_visibility_and_emit(self):
        result = _run_node(
            f"""
const fs = require('fs');
const vm = require('vm');

const definedElements = {{}};
const resizeObservers = [];
let docHidden = false;
const docListeners = {{}};
let panelVisCb = null;
let panelDisposed = false;

class FakeHTMLElement {{
  constructor() {{
    this.attrs = {{}};
    this.isConnected = false;
    this.emitted = [];
  }}
  getAttribute(k) {{ return k in this.attrs ? this.attrs[k] : null; }}
  setAttribute(k, v) {{ this.attrs[k] = String(v); }}
  removeAttribute(k) {{ delete this.attrs[k]; }}
  querySelector() {{ return null; }}
  dispatchEvent(ev) {{ this.emitted.push(ev); return true; }}
}}

class FakeResizeObserver {{
  constructor(cb) {{ this.cb = cb; this.disconnected = false; resizeObservers.push(this); }}
  observe(el) {{ this.el = el; }}
  disconnect() {{ this.disconnected = true; }}
  fire(rect) {{ this.cb([{{ contentRect: rect }}]); }}
}}

class FakeCustomEvent {{
  constructor(type, init) {{
    this.type = type;
    this.detail = init && init.detail;
    this.bubbles = Boolean(init && init.bubbles);
    this.composed = Boolean(init && init.composed);
  }}
}}

const panelEl = {{ contains: () => true }};
const sandbox = {{
  console,
  AbortController,
  HTMLElement: FakeHTMLElement,
  ResizeObserver: FakeResizeObserver,
  CustomEvent: FakeCustomEvent,
  customElements: {{
    define(name, cls) {{ definedElements[name] = cls; }},
    get(name) {{ return definedElements[name]; }},
  }},
  document: {{
    get hidden() {{ return docHidden; }},
    addEventListener(name, fn) {{ (docListeners[name] = docListeners[name] || []).push(fn); }},
    removeEventListener(name, fn) {{
      docListeners[name] = (docListeners[name] || []).filter(f => f !== fn);
    }},
  }},
  SemPKM: {{
    _dockview: {{
      panels: [{{
        view: {{ element: panelEl }},
        api: {{
          isVisible: true,
          onDidVisibilityChange(cb) {{
            panelVisCb = cb;
            return {{ dispose() {{ panelDisposed = true; }} }};
          }}
        }}
      }}]
    }}
  }}
}};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync({str(JS_DIR / 'island-host.js')!r}, 'utf8'), sandbox);

const IslandCls = definedElements['sempkm-island'];
const el = new IslandCls();
el.setAttribute('island', 'castle');
el.setAttribute('data-props', JSON.stringify({{ room: 'library', fps: 60 }}));
el.isConnected = true;
// Connect BEFORE registration to verify late-registration mount
el.connectedCallback();

const log = {{ mountedProps: null, resizes: [], vis: [], aborted: false, destroyed: false }};
sandbox.SemPKM.islands.register('castle', {{
  mount(hostEl, props, ctx) {{
    log.mountedProps = props;
    ctx.signal.addEventListener('abort', () => {{ log.aborted = true; }});
    ctx.onResize(rect => log.resizes.push(rect.width));
    ctx.onVisibility(v => log.vis.push(v));
    ctx.emit('castle:ready', {{ ok: true }});
    return {{ destroy() {{ log.destroyed = true; }} }};
  }}
}});

resizeObservers[0].fire({{ width: 640, height: 480 }});
panelVisCb({{ isVisible: false }});
panelVisCb({{ isVisible: true }});
docHidden = true;
(docListeners['visibilitychange'] || []).forEach(fn => fn());

const mountedAttrBefore = el.getAttribute('data-island-mounted');
el.isConnected = false;
el.disconnectedCallback();
const mountedAttrAfter = el.getAttribute('data-island-mounted');

console.log(JSON.stringify({{
  defined: Boolean(IslandCls),
  mountedProps: log.mountedProps,
  resizes: log.resizes,
  vis: log.vis,
  emitted: el.emitted.map(e => ({{ type: e.type, detail: e.detail, bubbles: e.bubbles }})),
  aborted: log.aborted,
  destroyed: log.destroyed,
  roDisconnected: resizeObservers[0].disconnected,
  panelDisposed,
  mountedAttrBefore,
  mountedAttrAfter,
}}));
"""
        )
        assert result["defined"] is True
        assert result["mountedProps"] == {"room": "library", "fps": 60}
        assert result["resizes"] == [640]
        assert result["vis"] == [True, False, True, False]
        assert result["emitted"] == [
            {"type": "castle:ready", "detail": {"ok": True}, "bubbles": True}
        ]
        assert result["aborted"] is True
        assert result["destroyed"] is True
        assert result["roDisconnected"] is True
        assert result["panelDisposed"] is True
        assert result["mountedAttrBefore"] == "true"
        assert result["mountedAttrAfter"] is None

    def test_command_client_optimistic_rollback_undo_and_drafts(self):
        result = _run_node(
            f"""
const fs = require('fs');
const vm = require('vm');

const fetchCalls = [];
const toasts = [];
const docEvents = [];
const store = new Map();

const localStorageMock = {{
  get length() {{ return store.size; }},
  key(i) {{ return Array.from(store.keys())[i] || null; }},
  getItem(k) {{ return store.has(k) ? store.get(k) : null; }},
  setItem(k, v) {{ store.set(k, String(v)); }},
  removeItem(k) {{ store.delete(k); }},
}};

class FakeCustomEvent {{
  constructor(type, init) {{ this.type = type; this.detail = init && init.detail; }}
}}

let nextFetchMode = 'ok';
async function fakeFetch(url, opts) {{
  fetchCalls.push({{ url, method: opts && opts.method, body: opts && opts.body }});
  if (url.includes('/undo')) {{
    return {{ ok: true, status: 200, json: async () => ({{ status: 'ok', message: 'Undo applied successfully' }}) }};
  }}
  if (nextFetchMode === 'fail') {{
    return {{
      ok: false,
      status: 422,
      text: async () => JSON.stringify({{ detail: 'Title is required' }}),
    }};
  }}
  return {{
    ok: true,
    status: 200,
    json: async () => ({{
      results: [{{ iri: 'urn:test:obj1', event_iri: 'urn:sempkm:event:ev1', command: 'object.create' }}],
      event_iri: 'urn:sempkm:event:ev1',
      timestamp: '2026-11-27T00:00:00Z',
    }}),
  }};
}}

const sandbox = {{
  console,
  fetch: fakeFetch,
  CustomEvent: FakeCustomEvent,
  localStorage: localStorageMock,
  document: {{
    dispatchEvent(ev) {{ docEvents.push(ev); return true; }},
  }},
  SemPKM: {{
    showToast(msg, opts) {{ toasts.push({{ msg, opts }}); }},
  }},
}};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync({str(JS_DIR / 'command-client.js')!r}, 'utf8'), sandbox);

(async () => {{
  // 1. Atomic batch with @slot: + optimistic + Undo toast
  let uiState = 'initial';
  const batch = [
    {{ command: 'object.create', slot: 'note1', params: {{ type: 'bpkm:Note', properties: {{}} }} }},
    {{ command: 'body.set', params: {{ iri: '@slot:note1', body: '# Hello' }} }},
  ];
  const res = await sandbox.SemPKM.command(batch, {{
    optimistic: () => {{ uiState = 'optimistic'; return 'prev'; }},
    rollback: () => {{ uiState = 'rolled-back'; }},
    undoLabel: 'Undo create',
  }});

  // Trigger Undo action from toast
  const successToast = toasts[toasts.length - 1];
  await successToast.opts.undoAction();

  // 2. Failure triggers rollback + error toast
  nextFetchMode = 'fail';
  let rolledBackWith = null;
  let caughtStatus = null;
  try {{
    await sandbox.SemPKM.command({{ command: 'object.patch', params: {{ iri: 'urn:x', properties: {{}} }} }}, {{
      optimistic: () => 'snap-42',
      rollback: (snap) => {{ rolledBackWith = snap; }},
    }});
  }} catch (e) {{
    caughtStatus = e.status;
  }}
  const errorToast = toasts[toasts.length - 1];

  // 3. Drafts save/load/clear + TTL pruning
  const drafts = sandbox.SemPKM.drafts;
  drafts.save('urn:note:fresh', 'Fresh draft text', {{ ttlMs: 60_000 }});
  drafts.save('urn:note:stale', 'Old draft text', {{ ttlMs: 1 }});
  const loadedFresh = drafts.load('urn:note:fresh');
  const prunedCount = drafts.prune(Date.now() + 10_000);
  const loadedStaleAfterPrune = drafts.load('urn:note:stale');
  drafts.clear('urn:note:fresh');
  const loadedAfterClear = drafts.load('urn:note:fresh');

  console.log(JSON.stringify({{
    uiState,
    eventIri: res.event_iri,
    batchSentAsArray: Array.isArray(JSON.parse(fetchCalls[0].body)),
    undoUrl: fetchCalls[1].url,
    undoLabel: successToast.opts.undoLabel,
    rolledBackWith,
    caughtStatus,
    errorToastMsg: errorToast.msg,
    errorToastType: errorToast.opts.type,
    loadedFresh,
    prunedCount,
    loadedStaleAfterPrune,
    loadedAfterClear,
    eventTypes: docEvents.map(e => e.type),
  }}));
}})();
"""
        )
        assert result["uiState"] == "optimistic"
        assert result["eventIri"] == "urn:sempkm:event:ev1"
        assert result["batchSentAsArray"] is True
        assert result["undoUrl"] == "/browser/events/urn%3Asempkm%3Aevent%3Aev1/undo"
        assert result["undoLabel"] == "Undo create"
        assert result["rolledBackWith"] == "snap-42"
        assert result["caughtStatus"] == 422
        assert result["errorToastMsg"] == "Title is required"
        assert result["errorToastType"] == "error"
        assert result["loadedFresh"] == "Fresh draft text"
        assert result["prunedCount"] == 1
        assert result["loadedStaleAfterPrune"] is None
        assert result["loadedAfterClear"] is None
        assert "sempkm:command-executed" in result["eventTypes"]
        assert "sempkm:event-undone" in result["eventTypes"]

    def test_ui_chrome_toasts_dialogs_htmx_confirm_popover_and_error_boundary(self):
        result = _run_node(
            f"""
const fs = require('fs');
const vm = require('vm');

const docListeners = {{}};

class FakeClassList {{
  constructor(el) {{ this.el = el; this.set = new Set(); }}
  add(...names) {{ names.forEach(n => this.set.add(n)); this.el._syncClass(); }}
  remove(...names) {{ names.forEach(n => this.set.delete(n)); this.el._syncClass(); }}
  contains(n) {{ return this.set.has(n); }}
}}

class FakeEl {{
  constructor(tag) {{
    this.tagName = tag.toUpperCase();
    this.id = '';
    this.children = [];
    this.parentNode = null;
    this.attrs = {{}};
    this.style = {{}};
    this.evs = {{}};
    this._innerHTML = '';
    this.textContent = '';
    this.value = '';
    this.classList = new FakeClassList(this);
    this.popoverOpen = false;
    this.modalOpen = false;
  }}
  _syncClass() {{ this._className = Array.from(this.classList.set).join(' '); }}
  get className() {{ return this._className || ''; }}
  set className(v) {{
    this.classList.set = new Set(String(v || '').split(/\\s+/).filter(Boolean));
    this._syncClass();
  }}
  set innerHTML(html) {{ this._innerHTML = String(html); }}
  get innerHTML() {{ return this._innerHTML; }}
  setAttribute(k, v) {{ this.attrs[k] = String(v); if (k === 'id') this.id = String(v); }}
  getAttribute(k) {{ return k in this.attrs ? this.attrs[k] : null; }}
  hasAttribute(k) {{ return k in this.attrs; }}
  removeAttribute(k) {{ delete this.attrs[k]; }}
  appendChild(child) {{ child.parentNode = this; this.children.push(child); return child; }}
  removeChild(child) {{ this.children = this.children.filter(c => c !== child); child.parentNode = null; return child; }}
  remove() {{ if (this.parentNode) this.parentNode.removeChild(this); }}
  get firstElementChild() {{ return this.children[0] || null; }}
  addEventListener(name, fn) {{ (this.evs[name] = this.evs[name] || []).push(fn); }}
  trigger(name, ev) {{ (this.evs[name] || []).forEach(fn => fn(ev || {{ preventDefault() {{}} }})); }}
  showPopover() {{ this.popoverOpen = true; }}
  hidePopover() {{ this.popoverOpen = false; }}
  matches(sel) {{ return sel === ':popover-open' ? this.popoverOpen : false; }}
  showModal() {{ this.modalOpen = true; this.setAttribute('open', ''); }}
  close() {{ this.modalOpen = false; this.removeAttribute('open'); }}
  focus() {{}}
  select() {{}}
  getBoundingClientRect() {{ return this._rect || {{ top: 0, bottom: 20, left: 0, right: 100, width: 100, height: 20 }}; }}
  querySelector(sel) {{
    if (!this._syntheticChildren) this._syntheticChildren = {{}};
    if (!this._syntheticChildren[sel]) {{
      const el = new FakeEl('button');
      if (sel.includes('input')) el.value = 'My Layout';
      this._syntheticChildren[sel] = el;
    }}
    return this._syntheticChildren[sel];
  }}
}}

const body = new FakeEl('body');
const sandbox = {{
  console,
  setTimeout: (fn) => {{ return 1; }},
  clearTimeout: () => {{}},
  requestAnimationFrame: (fn) => fn(),
  innerWidth: 800,
  innerHeight: 600,
  CSS: {{ supports: () => false }},
  document: {{
    body,
    documentElement: body,
    createElement: (tag) => new FakeEl(tag),
    getElementById(id) {{
      return body.children.find(c => c.id === id) || null;
    }},
    addEventListener(name, fn) {{ (docListeners[name] = docListeners[name] || []).push(fn); }},
    dispatchEvent(name, evt) {{ (docListeners[name] || []).forEach(fn => fn(evt)); }},
  }},
}};
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync({str(JS_DIR / 'ui-chrome.js')!r}, 'utf8'), sandbox);

(async () => {{
  // 1. Toast stack contract + undo action + legacy numeric duration
  let undoCalled = false;
  const toast1 = sandbox.SemPKM.showToast('Object updated', {{
    type: 'success',
    undoAction: () => {{ undoCalled = true; }},
  }});
  const toast2 = sandbox.SemPKM.showToast('Legacy duration toast', 2500);
  const stack = sandbox.document.getElementById('sempkm-toasts');
  const undoBtn = toast1.children.find(c => c.className === 'sempkm-toast-undo');
  undoBtn.trigger('click');

  // 2. Native <dialog class="sempkm-dialog"> confirm + htmx:confirm integration
  let htmxIssuedArg = null;
  let htmxDefaultPrevented = false;
  const confirmEvt = {{
    detail: {{
      question: 'Delete this object?',
      elt: new FakeEl('button'),
      issueRequest(skip) {{ htmxIssuedArg = skip; }},
    }},
    preventDefault() {{ htmxDefaultPrevented = true; }},
  }};
  sandbox.document.dispatchEvent('htmx:confirm', confirmEvt);
  const openDialog = body.children.find(c => c.tagName === 'DIALOG');
  const dialogClass = openDialog.className;
  const dialogHtml = openDialog.innerHTML;
  openDialog.querySelector('[data-dialog-action="confirm"]').trigger('click');
  await Promise.resolve();
  const dialogRemovedAfterConfirm = !body.children.includes(openDialog);

  // Non-confirm htmx:confirm (empty question) MUST NOT preventDefault
  let nonConfirmPrevented = false;
  sandbox.document.dispatchEvent('htmx:confirm', {{
    detail: {{ question: null }},
    preventDefault() {{ nonConfirmPrevented = true; }},
  }});

  // 3. Popover positioning fallback (CSS.supports = false)
  const anchor = new FakeEl('button');
  anchor._rect = {{ top: 550, bottom: 580, left: 760, right: 790, width: 30, height: 30 }};
  const pop = new FakeEl('div');
  pop._rect = {{ top: 0, bottom: 120, left: 0, right: 200, width: 200, height: 120 }};
  sandbox.SemPKM.ui.positionPopover(pop, anchor);

  // 3b. Native <dialog class="sempkm-dialog"> prompt helper
  const promptPromise = sandbox.SemPKM.ui.prompt({{ title: 'Save Layout', placeholder: 'Name' }});
  const promptDlg = body.children.find(c => c.tagName === 'DIALOG');
  promptDlg.querySelector('form').trigger('submit', {{ preventDefault() {{}} }});
  const promptValue = await promptPromise;

  // 4. Global htmx JSON error boundary (htmx:beforeSwap + htmx:responseError + htmx:sendError)
  const pane = new FakeEl('div');
  const xhr = {{
    status: 403,
    responseText: JSON.stringify({{ detail: 'Forbidden for viewer role' }}),
    getResponseHeader: () => 'application/json',
  }};
  const swapEvt = {{ detail: {{ xhr, shouldSwap: true, target: pane }} }};
  sandbox.document.dispatchEvent('htmx:beforeSwap', swapEvt);
  sandbox.document.dispatchEvent('htmx:responseError', {{ detail: {{ xhr, target: pane }} }});
  const toastCountBeforeSendErr = stack.children.length;
  sandbox.document.dispatchEvent('htmx:sendError', {{ detail: {{}} }});
  const sendErrToastAdded = stack.children.length > toastCountBeforeSendErr;

  console.log(JSON.stringify({{
    stackId: stack.id,
    stackPopover: stack.getAttribute('popover'),
    stackPopoverOpen: stack.popoverOpen,
    toast1Class: toast1.className,
    toast2Class: toast2.className,
    undoCalled,
    htmxDefaultPrevented,
    htmxIssuedArg,
    nonConfirmPrevented,
    dialogClass,
    hasHeader: dialogHtml.includes('sempkm-dialog-header'),
    hasBody: dialogHtml.includes('sempkm-dialog-body'),
    hasActions: dialogHtml.includes('sempkm-dialog-actions'),
    hasBtnSecondary: dialogHtml.includes('btn btn-secondary'),
    hasBtnDanger: dialogHtml.includes('btn btn-danger'),
    dialogRemovedAfterConfirm,
    promptValue,
    popClass: pop.className,
    popPopoverAttr: pop.getAttribute('popover'),
    popTopPx: parseInt(pop.style.top, 10),
    popLeftPx: parseInt(pop.style.left, 10),
    jsonSwapBlocked: swapEvt.detail.shouldSwap === false,
    inlineErrorCardCount: pane.children.length,
    inlineErrorCardClass: pane.children[0] ? pane.children[0].className : null,
    inlineErrorText: pane.children[0] ? pane.children[0].innerHTML : '',
    sendErrToastAdded,
  }}));
}})();
"""
        )
        assert result["stackId"] == "sempkm-toasts"
        assert result["stackPopover"] == "manual"
        assert result["stackPopoverOpen"] is True
        assert "sempkm-toast" in result["toast1Class"]
        assert "sempkm-toast--success" in result["toast1Class"]
        assert "sempkm-toast--info" in result["toast2Class"]
        assert result["undoCalled"] is True
        assert result["htmxDefaultPrevented"] is True
        assert result["htmxIssuedArg"] is True
        assert result["nonConfirmPrevented"] is False
        assert result["dialogClass"] == "sempkm-dialog"
        assert result["hasHeader"] is True
        assert result["hasBody"] is True
        assert result["hasActions"] is True
        assert result["hasBtnSecondary"] is True
        assert result["hasBtnDanger"] is True
        assert result["dialogRemovedAfterConfirm"] is True
        assert result["promptValue"] == "My Layout"
        assert "sempkm-popover" in result["popClass"]
        assert result["popPopoverAttr"] == "auto"
        # Flipped above anchor (550 - 4 - 120 = 426) and clamped left (800 - 200 - 8 = 592)
        assert result["popTopPx"] == 426
        assert result["popLeftPx"] == 592
        assert result["jsonSwapBlocked"] is True
        assert result["inlineErrorCardCount"] == 1
        assert result["inlineErrorCardClass"] == "sempkm-error-card"
        assert "Forbidden for viewer role" in result["inlineErrorText"]
        assert '{"detail"' not in result["inlineErrorText"]
        assert result["sendErrToastAdded"] is True
