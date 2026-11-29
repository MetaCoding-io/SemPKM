"""Stage 2 Track 2B tests — Spatial Canvas M-C1 modular engine, CSS, template, build & Node VM runtime."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import jinja2
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"
JS_DIR = FRONTEND_DIR / "static" / "js"
CANVAS_MODULES_DIR = JS_DIR / "canvas"
CSS_DIR = FRONTEND_DIR / "static" / "css"
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"


def _run_node(script: str) -> dict:
    """Execute a Node.js verification script and parse its JSON stdout."""
    proc = subprocess.run(
        ["node", "-e", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, (
        f"Node script failed (rc={proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    return json.loads(proc.stdout.strip())


# ---------------------------------------------------------------------------
# 1. Template & Multi-Tab ID Scoping Tests
# ---------------------------------------------------------------------------


def test_canvas_page_template_primary_and_secondary_sessions() -> None:
    """canvas_page.html renders primary #spatial-canvas-root and suffixed secondary IDs."""
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
        autoescape=True,
    )
    template = env.get_template("browser/canvas_page.html")

    # Primary canvas tab (no session_id) — preserves all E2E selectors
    primary_html = template.render()
    assert '<sempkm-island' in primary_html
    assert 'island="spatial-canvas"' in primary_html
    assert 'id="spatial-canvas-root"' in primary_html
    assert 'id="spatial-canvas-zoom"' in primary_html
    assert 'id="canvas-session-select"' in primary_html
    assert 'id="canvas-hint"' in primary_html
    assert 'id="spatial-canvas-status"' in primary_html
    assert 'canvas-embed-picker-btn' in primary_html
    assert 'data-role="autosave-pill"' in primary_html
    assert 'data-role="canvas-undo"' in primary_html
    assert 'data-role="canvas-redo"' in primary_html
    assert 'data-role="canvas-add-draft"' in primary_html
    assert 'data-role="canvas-add-sticky"' in primary_html
    assert 'data-role="canvas-add-convo"' in primary_html
    assert 'data-role="canvas-io-menu"' in primary_html
    assert 'data-role="canvas-add-frame"' in primary_html
    assert 'data-role="canvas-auto-tidy"' in primary_html
    assert 'canvas-lod-pill' in primary_html
    assert 'data-lod-tier="macro"' in primary_html
    assert 'data-lod-tier="meso"' in primary_html
    assert 'data-lod-tier="micro"' in primary_html
    assert 'data-role="canvas-minimap-toggle"' in primary_html
    assert 'class="spatial-frames-layer"' in primary_html
    assert 'class="spatial-marquee-rect"' in primary_html
    assert 'class="spatial-minimap"' in primary_html
    assert 'data-lod="meso"' in primary_html
    assert 'data-testid="spatial-canvas-page"' in primary_html
    assert 'data-lucide="save"' in primary_html
    assert '<span class="canvas-tb-label">Save</span>' in primary_html
    assert 'data-lucide="copy-plus"' in primary_html
    assert '<span class="canvas-tb-label">Save as…</span>' in primary_html
    # No inline icon sizes on Lucide <i> tags
    assert not re.search(r'<i\s+data-lucide="[^"]*"\s+style=', primary_html)

    # Secondary multi-tab canvas (?session_id=sess-42) — unique suffixed IDs
    secondary_html = template.render(session_id="sess-42")
    assert 'id="spatial-canvas-root-sess-42"' in secondary_html
    assert 'id="spatial-canvas-root"' not in secondary_html
    assert 'data-session-id="sess-42"' in secondary_html
    assert '"sessionId": "sess-42"' in secondary_html


# ---------------------------------------------------------------------------
# 2. CSS Contract & 3D Flip KI-001 Guardrail Tests
# ---------------------------------------------------------------------------


def test_canvas_css_3d_flip_and_lucide_guardrails() -> None:
    """canvas.css upholds KI-001 3D flip rules, reduced motion, and Lucide flex-shrink."""
    css_path = CSS_DIR / "canvas.css"
    assert css_path.is_file(), "frontend/static/css/canvas.css must exist"
    css = css_path.read_text(encoding="utf-8")

    # KI-001 3D flip guardrails
    assert "perspective: 1150px" in css
    assert "transform-style: preserve-3d" in css
    assert "backface-visibility: hidden" in css
    assert "-webkit-backface-visibility: hidden" in css
    assert ".card-face.face-hidden" in css
    assert "prefers-reduced-motion: reduce" in css

    # .spatial-node MUST use overflow: visible (only .spatial-node-embed uses overflow: hidden)
    node_block = re.search(r"\.spatial-node\s*\{([^}]*)\}", css)
    assert node_block is not None
    assert "overflow: visible" in node_block.group(1)
    assert "overflow: hidden" not in node_block.group(1)

    embed_block = re.search(r"\.spatial-node-embed\s*\{([^}]*)\}", css)
    assert embed_block is not None
    assert "overflow: hidden" in embed_block.group(1)

    # Edge ribbons for asserted, inferred (dashed violet), mirrored (dotted teal), markdown
    assert ".spatial-edge-line-inferred" in css
    assert ".spatial-edge-line-mirrored" in css
    assert ".spatial-edge-line-markdown" in css
    assert ".prop-owl-badge" in css
    assert ".spatial-node-margin-input" in css
    assert ".canvas-autosave-pill" in css

    # Lucide icons inside flex buttons must be flex-safe
    assert "flex-shrink: 0" in css
    assert "stroke: currentColor" in css

    # Stage 3 viewport overflow: clip prevents programmatic scroll from shifting minimap
    vp_blocks = re.findall(r"\.spatial-canvas-viewport\s*\{([^}]*)\}", css)
    assert vp_blocks and any("overflow: clip" in blk for blk in vp_blocks)

    # Stage 3 Macro Smart Frame title uses font-size calc instead of transform scale
    assert "font-size: calc(13px * var(--inv-scale, 1))" in css

    # Stage 3 popover search wrap is flex so slash prefix and input sit inline
    search_wrap_block = re.search(r"\.spatial-popover-search-wrap\s*\{([^}]*)\}", css)
    assert search_wrap_block is not None
    assert "display: flex" in search_wrap_block.group(1)

    # Stage 3 popover sub-elements styled cleanly
    for cls in (
        ".spatial-demote-option",
        ".spatial-demote-option--safe",
        ".spatial-demote-option--archive",
        ".spatial-promote-section-label",
        ".spatial-promote-edge-row",
        ".spatial-facet-dir",
        ".spatial-slash-prefix",
        ".spatial-popover-item-cmd",
        ".spatial-popover-item-hint",
        ".spatial-popover-item-title",
        ".spatial-node-ai-convo",
        ".spatial-convo-context-bar",
        ".spatial-convo-pill",
        ".spatial-convo-scope-btn",
        ".spatial-convo-thread",
        ".spatial-convo-composer",
        ".spatial-convo-spawn-toggle",
        ".spatial-convo-streaming",
        ".spatial-edge-context-wire",
        ".spatial-node-portal",
        ".spatial-portal-enter-btn",
        ".spatial-node-htmx-embed",
    ):
        assert cls in css, f"Missing CSS rule for {cls}"


# ---------------------------------------------------------------------------
# 3. Syntax & Modular Architecture Checks
# ---------------------------------------------------------------------------


def test_js_syntax_and_modular_files() -> None:
    """All modular canvas JS files, canvas.js facade, and frontend/build.js pass node --check."""
    expected_modules = [
        "canvas-state.js",
        "canvas-viewport.js",
        "canvas-edges.js",
        "canvas-nodes.js",
        "canvas-embeds.js",
        "canvas-engine.js",
    ]
    files_to_check = [JS_DIR / "canvas.js", FRONTEND_DIR / "build.js"]
    for mod in expected_modules:
        mod_path = CANVAS_MODULES_DIR / mod
        assert mod_path.is_file(), f"Missing modular canvas helper: {mod_path}"
        files_to_check.append(mod_path)

    for js_file in files_to_check:
        proc = subprocess.run(
            ["node", "--check", str(js_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed for {js_file}:\n{proc.stderr}"


# ---------------------------------------------------------------------------
# 4. Node VM Runtime Tests (Incremental Drag, Infinite SVG, 3D Flip, Undo/Redo,
#    Zoom-to-Fit, E2E Export Invariants, Workspace Coupling, Multi-Instance)
# ---------------------------------------------------------------------------

DOM_HARNESS_JS = r"""
const fs = require('fs');
const path = require('path');

// Minimal spec-faithful DOM implementation for exercising the real canvas engine in Node
class MockClassList {
  constructor(el) { this.el = el; this._set = new Set(); }
  _syncFromAttr(str) {
    this._set = new Set((str || '').split(/\s+/).filter(Boolean));
  }
  add(...cls) { cls.forEach(c => c && this._set.add(c)); }
  remove(...cls) { cls.forEach(c => this._set.delete(c)); }
  contains(c) { return this._set.has(c); }
  toggle(c, force) {
    if (force === undefined) {
      if (this._set.has(c)) { this._set.delete(c); return false; }
      this._set.add(c); return true;
    }
    if (force) { this._set.add(c); return true; }
    this._set.delete(c); return false;
  }
  toString() { return Array.from(this._set).join(' '); }
}

class MockStyle {
  constructor() { this._props = Object.create(null); }
  setProperty(k, v) { this._props[k] = String(v); }
  removeProperty(k) { delete this._props[k]; }
  getPropertyValue(k) { return this._props[k] || ''; }
}

class MockEventTarget {
  constructor() { this._listeners = Object.create(null); }
  addEventListener(type, fn, opts) {
    const capture = typeof opts === 'boolean' ? opts : !!(opts && opts.capture);
    const signal = opts && typeof opts === 'object' ? opts.signal : null;
    if (signal && signal.aborted) return;
    if (!this._listeners[type]) this._listeners[type] = [];
    const entry = { fn, capture };
    this._listeners[type].push(entry);
    if (signal) {
      signal.addEventListener('abort', () => this.removeEventListener(type, fn, capture), { once: true });
    }
  }
  removeEventListener(type, fn, opts) {
    const capture = typeof opts === 'boolean' ? opts : !!(opts && opts.capture);
    const list = this._listeners[type];
    if (!list) return;
    this._listeners[type] = list.filter(e => !(e.fn === fn && e.capture === capture));
  }
  dispatchEvent(evt) {
    evt.target = evt.target || this;
    evt.preventDefault = evt.preventDefault || (() => { evt.defaultPrevented = true; });
    evt.stopPropagation = evt.stopPropagation || (() => { evt._stopped = true; });
    const list = (this._listeners[evt.type] || []).slice();
    for (const entry of list) {
      entry.fn.call(this, evt);
    }
    return !evt.defaultPrevented;
  }
}

function matchesSelector(el, sel) {
  if (!el || !sel) return false;
  return sel.split(',').some(part => {
    const s = part.trim();
    if (!s) return false;
    // Handle simple space-separated descendant selector (e.g. ".spatial-node .spatial-node-flip")
    const parts = s.split(/\s+/);
    if (parts.length > 1) {
      if (!matchesSimple(el, parts[parts.length - 1])) return false;
      let cur = el.parentNode;
      let idx = parts.length - 2;
      while (cur && idx >= 0) {
        if (matchesSimple(cur, parts[idx])) idx--;
        cur = cur.parentNode;
      }
      return idx < 0;
    }
    return matchesSimple(el, s);
  });
}

function matchesSimple(el, s) {
  let rem = s;
  // Tag prefix
  const tagM = rem.match(/^([a-zA-Z][a-zA-Z0-9-]*)/);
  if (tagM) {
    if (el.tagName.toLowerCase() !== tagM[1].toLowerCase()) return false;
    rem = rem.slice(tagM[0].length);
  }
  // ID
  const idM = rem.match(/#([a-zA-Z0-9_-]+)/);
  if (idM) {
    if (el.id !== idM[1]) return false;
    rem = rem.replace(idM[0], '');
  }
  // Attribute selectors [k="v"] or [k]
  const attrRe = /\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]/g;
  let am;
  while ((am = attrRe.exec(rem)) !== null) {
    const val = el.getAttribute(am[1]);
    if (val === null || val === undefined) return false;
    if (am[2] !== undefined && val !== am[2]) return false;
  }
  rem = rem.replace(/\[[^\]]*\]/g, '');
  // Class selectors
  const clsRe = /\.([a-zA-Z0-9_-]+)/g;
  let cm;
  while ((cm = clsRe.exec(rem)) !== null) {
    if (!el.classList.contains(cm[1])) return false;
  }
  return true;
}

class MockElement extends MockEventTarget {
  constructor(tagName) {
    super();
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.attrs = Object.create(null);
    this.dataset = new Proxy({}, {
      get: (_, prop) => {
        const attr = 'data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase());
        return this.attrs[attr];
      },
      set: (_, prop, val) => {
        const attr = 'data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase());
        this.attrs[attr] = String(val);
        return true;
      }
    });
    this.classList = new MockClassList(this);
    this.style = new MockStyle();
    this._textContent = '';
    this._innerHTML = '';
    this.value = '';
    this.disabled = false;
    this.offsetWidth = 260;
    this.offsetHeight = 140;
  }
  get id() { return this.attrs.id || ''; }
  set id(v) { this.attrs.id = String(v); }
  get className() { return this.classList.toString(); }
  set className(v) { this.classList._syncFromAttr(v); }
  get isConnected() {
    let cur = this;
    while (cur) {
      if (cur === document.body || cur === document.head) return true;
      cur = cur.parentNode;
    }
    return false;
  }
  get textContent() {
    if (this.children.length === 0) return this._textContent;
    return this.children.map(c => c.textContent).join('');
  }
  set textContent(v) {
    this.children = [];
    this._innerHTML = '';
    this._textContent = String(v == null ? '' : v);
  }
  get innerHTML() {
    if (this._innerHTML && this.children.length === 0) return this._innerHTML;
    return this.children.map(c => c.outerHTML).join('') || this._innerHTML;
  }
  set innerHTML(html) {
    this.children = [];
    this._textContent = '';
    this._innerHTML = String(html || '');
    parseHtmlInto(this, this._innerHTML);
  }
  get outerHTML() {
    const attrs = Object.entries(this.attrs).map(([k, v]) => ` ${k}="${v}"`).join('');
    const cls = this.className ? ` class="${this.className}"` : '';
    const inner = this.children.length ? this.children.map(c => c.outerHTML).join('') : (this._innerHTML || this._textContent);
    return `<${this.tagName.toLowerCase()}${cls}${attrs}>${inner}</${this.tagName.toLowerCase()}>`;
  }
  setAttribute(k, v) {
    if (k === 'class') { this.className = v; return; }
    this.attrs[k] = String(v);
  }
  getAttribute(k) {
    if (k === 'class') return this.className;
    return Object.prototype.hasOwnProperty.call(this.attrs, k) ? this.attrs[k] : null;
  }
  removeAttribute(k) { delete this.attrs[k]; }
  appendChild(child) {
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    this.children.push(child);
    return child;
  }
  insertBefore(child, ref) {
    if (child.parentNode) child.parentNode.removeChild(child);
    child.parentNode = this;
    const idx = this.children.indexOf(ref);
    if (idx === -1) this.children.push(child);
    else this.children.splice(idx, 0, child);
    return child;
  }
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx !== -1) this.children.splice(idx, 1);
    child.parentNode = null;
    return child;
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  contains(other) {
    let cur = other;
    while (cur) { if (cur === this) return true; cur = cur.parentNode; }
    return false;
  }
  closest(sel) {
    let cur = this;
    while (cur) {
      if (matchesSelector(cur, sel)) return cur;
      cur = cur.parentNode;
    }
    return null;
  }
  querySelectorAll(sel) {
    const out = [];
    const walk = (node) => {
      for (const c of node.children) {
        if (matchesSelector(c, sel)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  getBoundingClientRect() {
    return this._rect || { left: 0, top: 0, width: this.offsetWidth || 900, height: this.offsetHeight || 600, right: this.offsetWidth || 900, bottom: this.offsetHeight || 600 };
  }
  focus() {
    global.document.activeElement = this;
  }
  setSelectionRange(start, end) {
    this.selectionStart = start;
    this.selectionEnd = end;
  }
}

// Lightweight recursive HTML parser sufficient for canvas templates & SVG fragments
function parseHtmlInto(parent, html) {
  const voidTags = new Set(['br', 'hr', 'img', 'input', 'meta', 'link']);
  const stack = [parent];
  const tokenRe = /<\/([a-zA-Z0-9-]+)\s*>|<([a-zA-Z0-9-]+)([^>]*?)(\/?)>|([^<]+)/g;
  let m;
  while ((m = tokenRe.exec(html)) !== null) {
    const top = stack[stack.length - 1];
    if (m[1]) {
      for (let i = stack.length - 1; i > 0; i--) {
        if (stack[i].tagName.toLowerCase() === m[1].toLowerCase()) {
          stack.length = i;
          break;
        }
      }
    } else if (m[2]) {
      const tag = m[2];
      const attrStr = m[3] || '';
      const selfClose = Boolean(m[4]) || voidTags.has(tag.toLowerCase());
      const el = new MockElement(tag);
      const attrRe = /([a-zA-Z0-9_:-]+)(?:=(?:"([^"]*)"|'([^']*)'))?/g;
      let am;
      while ((am = attrRe.exec(attrStr)) !== null) {
        const key = am[1];
        const rawVal = am[2] !== undefined ? am[2] : (am[3] !== undefined ? am[3] : '');
        const val = rawVal
          .replace(/&quot;/g, '"')
          .replace(/&#39;/g, "'")
          .replace(/&lt;/g, '<')
          .replace(/&gt;/g, '>')
          .replace(/&amp;/g, '&');
        if (key === 'style') {
          val.split(';').forEach(pair => {
            const idx = pair.indexOf(':');
            if (idx > 0) {
              const sk = pair.slice(0, idx).trim();
              const sv = pair.slice(idx + 1).trim();
              el.style[sk] = sv;
              el.style.setProperty(sk, sv);
            }
          });
        } else {
          el.setAttribute(key, val);
        }
      }
      top.appendChild(el);
      if (!selfClose) stack.push(el);
    } else if (m[5]) {
      const txt = m[5];
      if (top.children.length === 0) top._textContent += txt;
    }
  }
}

const documentEvents = new MockEventTarget();
global.document = {
  body: new MockElement('body'),
  head: new MockElement('head'),
  activeElement: null,
  createElement: (tag) => new MockElement(tag),
  createElementNS: (_ns, tag) => new MockElement(tag),
  querySelector: (sel) => global.document.body.querySelector(sel),
  querySelectorAll: (sel) => global.document.body.querySelectorAll(sel),
  getElementById: (id) => global.document.body.querySelector('#' + id),
  addEventListener: documentEvents.addEventListener.bind(documentEvents),
  removeEventListener: documentEvents.removeEventListener.bind(documentEvents),
  dispatchEvent: documentEvents.dispatchEvent.bind(documentEvents),
};

const winEvents = new MockEventTarget();
global.window = global;
global.addEventListener = winEvents.addEventListener.bind(winEvents);
global.removeEventListener = winEvents.removeEventListener.bind(winEvents);
global.dispatchEvent = winEvents.dispatchEvent.bind(winEvents);
global.CustomEvent = class CustomEvent {
  constructor(type, init) { this.type = type; this.detail = init ? init.detail : undefined; }
};
global.requestAnimationFrame = (cb) => setTimeout(cb, 0);
global.cancelAnimationFrame = (id) => clearTimeout(id);
global.CSS = { escape: (s) => String(s).replace(/([^a-zA-Z0-9_-])/g, '\\$1') };
global.matchMedia = () => ({ matches: false });

global.SemPKM = {
  _openedTabs: [],
  _refreshedRightPane: [],
  _toasts: [],
  openTab: (iri, title) => { global.SemPKM._openedTabs.push({ iri, title }); },
  refreshRightPane: (iri) => { global.SemPKM._refreshedRightPane.push(iri); },
  showToast: (msg) => { global.SemPKM._toasts.push(msg); },
  islands: {
    _defs: {},
    register: (name, def) => { global.SemPKM.islands._defs[name] = def; },
    has: (name) => Boolean(global.SemPKM.islands._defs[name]),
    get: (name) => global.SemPKM.islands._defs[name] || null,
  },
};

function createCanvasDom(sessionId) {
  const isPrimary = !sessionId;
  const suffix = isPrimary ? '' : ('-' + sessionId);
  const host = document.createElement('sempkm-island');
  host.setAttribute('island', 'spatial-canvas');
  host.innerHTML = `
    <div class="canvas-page" data-testid="spatial-canvas-page">
      <div class="canvas-page-toolbar">
        <span class="canvas-autosave-pill" data-role="autosave-pill" data-status="idle">Draft</span>
        <button data-role="canvas-undo" disabled></button>
        <button data-role="canvas-redo" disabled></button>
        <span id="spatial-canvas-zoom${suffix}" data-role="canvas-zoom" class="canvas-page-zoom">100%</span>
        <span class="canvas-embed-picker-anchor">
          <button class="canvas-embed-picker-btn">Embed</button>
        </span>
        <select id="canvas-session-select${suffix}" data-role="session-select" class="canvas-session-select"></select>
      </div>
      <div id="spatial-canvas-root${suffix}" class="spatial-canvas-root" data-canvas-id="${sessionId || 'default'}" data-session-id="${sessionId || ''}">
        <div class="spatial-canvas-viewport">
          <div class="spatial-canvas-layer"></div>
          <div class="spatial-canvas-embed-layer"></div>
          <div class="spatial-canvas-hint" id="canvas-hint${suffix}" data-role="canvas-hint">Hint</div>
        </div>
      </div>
      <div id="spatial-canvas-status${suffix}" data-role="canvas-status" class="canvas-page-status"></div>
    </div>
  `;
  const vp = host.querySelector('.spatial-canvas-viewport');
  vp._rect = { left: 0, top: 0, width: 1000, height: 700, right: 1000, bottom: 700 };
  document.body.appendChild(host);
  return host;
}

// Load all modular canvas files + facade in exact order
const jsDir = path.join(process.cwd(), 'frontend', 'static', 'js');
[
  'canvas/canvas-state.js',
  'canvas/canvas-viewport.js',
  'canvas/canvas-edges.js',
  'canvas/canvas-nodes.js',
  'canvas/canvas-embeds.js',
  'canvas/canvas-engine.js',
  'canvas.js',
].forEach(rel => require(path.join(jsDir, rel)));
"""


def test_runtime_facade_serialization_invariants_and_max_embeds() -> None:
    """Verify all window.SemPKMCanvas methods, E2E exportState invariants, and MAX_EMBEDS=8."""
    script = DOM_HARNESS_JS + r"""
global.apiFetch = async (url) => ({
  ok: true,
  status: 200,
  json: async () => ({ sessions: [], active_session_id: null }),
});

const host = createCanvasDom('');
window.SemPKMCanvas.mount(host);

const requiredMethods = [
  'mount', 'unmount', 'zoomIn', 'zoomOut', 'resetView', 'fitView',
  'save', 'saveAs', 'load', 'loadSession', 'deleteSession', 'renameSession',
  'exportState', 'importState', 'addEmbed', 'openEmbedPicker', 'undo', 'redo', 'flipNode'
];
const missingMethods = requiredMethods.filter(m => typeof window.SemPKMCanvas[m] !== 'function');

// Import regular RDF node (v1 shape) + resized node + marginNotes node
window.SemPKMCanvas.importState({
  nodes: [
    { id: 'urn:test:plain', title: 'Plain', uri: 'urn:test:plain', x: 48, y: 96 },
    { id: 'urn:test:resized', title: 'Resized', uri: 'urn:test:resized', x: 300, y: 120, width: 480, height: 240, showProperties: true, marginNotes: 'My note' },
    { id: 'urn:test:empty-notes', title: 'EmptyNotes', uri: 'urn:test:empty-notes', x: 600, y: 120, marginNotes: '' },
  ],
  edges: [{ id: 'e1', source: 'urn:test:plain', target: 'urn:test:resized', label: 'links' }],
});

const exp = window.SemPKMCanvas.exportState();
const plain = exp.nodes.find(n => n.id === 'urn:test:plain');
const resized = exp.nodes.find(n => n.id === 'urn:test:resized');
const emptyNotes = exp.nodes.find(n => n.id === 'urn:test:empty-notes');

// Test MAX_EMBEDS = 8 enforcement
window.SemPKMCanvas.importState({ nodes: [], edges: [] });
for (let i = 0; i < 10; i++) {
  window.SemPKMCanvas.addEmbed({ type: 'view', id: 'v' + i, url: '/browser/views/generic/table?embed=1', label: 'V' + i }, 100 + i * 24, 100);
}
const afterEmbeds = window.SemPKMCanvas.exportState();
const embedCount = afterEmbeds.nodes.filter(n => n.nodeType === 'embed').length;

console.log(JSON.stringify({
  islandRegistered: window.SemPKM.islands.has('spatial-canvas'),
  missingMethods,
  maxEmbedsConst: window.SemPKMCanvas.MAX_EMBEDS,
  gridConst: window.SemPKMCanvas.GRID,
  plainHasNodeType: 'nodeType' in plain,
  plainHasEmbedConfig: 'embedConfig' in plain,
  plainHasWidth: 'width' in plain,
  plainHasHeight: 'height' in plain,
  plainHasShowProps: 'showProperties' in plain,
  plainHasMarginNotes: 'marginNotes' in plain,
  plainHasStorage: 'storage' in plain,
  resizedWidth: resized.width,
  resizedHeight: resized.height,
  resizedShowProps: resized.showProperties,
  resizedMarginNotes: resized.marginNotes,
  emptyNotesHasMarginNotes: 'marginNotes' in emptyNotes,
  embedCount,
}));
"""
    res = _run_node(script)
    assert res["islandRegistered"] is True
    assert res["missingMethods"] == []
    assert res["maxEmbedsConst"] == 8
    assert res["gridConst"] == 24
    assert res["plainHasNodeType"] is False
    assert res["plainHasEmbedConfig"] is False
    assert res["plainHasWidth"] is False
    assert res["plainHasHeight"] is False
    assert res["plainHasShowProps"] is False
    assert res["plainHasMarginNotes"] is False
    assert res["plainHasStorage"] is False
    assert res["resizedWidth"] == 480
    assert res["resizedHeight"] == 240
    assert res["resizedShowProps"] is True
    assert res["resizedMarginNotes"] == "My note"
    assert res["emptyNotesHasMarginNotes"] is False
    assert res["embedCount"] == 8


def test_runtime_incremental_drag_infinite_svg_and_zoom_fit() -> None:
    """Verify 60fps incremental drag (no DOM rebuild), infinite negative/large SVG, anchor zoom math & fitView."""
    script = DOM_HARNESS_JS + r"""
global.apiFetch = async () => ({ ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) });

const host = createCanvasDom('');
const inst = window.SemPKMCanvas.mount(host);
const rootEl = host.querySelector('#spatial-canvas-root');
const viewport = rootEl.querySelector('.spatial-canvas-viewport');

// Import nodes at negative and >5000px coordinates with asserted/inferred/mirrored edges
window.SemPKMCanvas.importState({
  nodes: [
    { id: 'neg', title: 'Negative', uri: 'urn:test:neg', x: -1200, y: -800 },
    { id: 'far', title: 'Far', uri: 'urn:test:far', x: 6400, y: 5800 },
  ],
  edges: [
    { id: 'e-assert', source: 'neg', target: 'far', label: 'asserted' },
    { id: 'e-inf', source: 'neg', target: 'far', label: 'inferred', inferred: true },
    { id: 'e-mir', source: 'far', target: 'neg', label: 'mirrored', mirrored: true },
  ],
});

const svg = viewport.querySelector('svg.spatial-edges');
const worldG = svg.querySelector('.spatial-edges-world');
const lines = svg.querySelectorAll('.spatial-edge-line');
const inferredLines = svg.querySelectorAll('.spatial-edge-line-inferred');
const mirroredLines = svg.querySelectorAll('.spatial-edge-line-mirrored');

// Capture exact DOM node references before drag
const negElBefore = rootEl.querySelector('.spatial-node[data-node-id="neg"]');
const farElBefore = rootEl.querySelector('.spatial-node[data-node-id="far"]');

// Simulate pointer drag on 'neg' by (+48, +24)
viewport.dispatchEvent({ type: 'pointerdown', target: negElBefore, clientX: 100, clientY: 100 });
window.dispatchEvent({ type: 'pointermove', target: negElBefore, clientX: 148, clientY: 124 });
window.dispatchEvent({ type: 'pointerup', target: negElBefore, clientX: 148, clientY: 124 });

const negElAfter = rootEl.querySelector('.spatial-node[data-node-id="neg"]');
const farElAfter = rootEl.querySelector('.spatial-node[data-node-id="far"]');
const movedNode = window.SemPKMCanvas.exportState().nodes.find(n => n.id === 'neg');

// Zoom-scaled markdown anchor dot math
const { computeScaledAnchorY } = global.__SemPKMCanvasModules.edges;
const anchorAt05 = computeScaledAnchorY({ y: 100 }, { top: 150, height: 10 }, { top: 100 }, 0.5);
const anchorAt20 = computeScaledAnchorY({ y: 100 }, { top: 200, height: 20 }, { top: 100 }, 2.0);

// True zoom-to-fit across negative & >5000px bounding box
window.SemPKMCanvas.fitView();
const fitted = window.SemPKMCanvas.exportState().viewport;

// Empty canvas fit resets to scale=1, (0, 0)
window.SemPKMCanvas.importState({ nodes: [], edges: [] });
window.SemPKMCanvas.resetView();
const emptyFit = window.SemPKMCanvas.exportState().viewport;

const firstD = lines[0].getAttribute('d') || '';
const pathMatch = firstD.match(/^M\s+(-?\d+)\s+(-?\d+)\s+Q\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)$/);
const firstLineX1 = pathMatch ? Number(pathMatch[1]) : Number(lines[0].getAttribute('x1'));
const firstLineX2 = pathMatch ? Number(pathMatch[5]) : Number(lines[0].getAttribute('x2'));

console.log(JSON.stringify({
  svgHasNoFixed5000ViewBox: svg.getAttribute('viewBox') === null,
  worldTransform: worldG.getAttribute('transform'),
  lineCount: lines.length,
  inferredCount: inferredLines.length,
  mirroredCount: mirroredLines.length,
  firstLineX1,
  firstLineX2,
  sameDomRefDragged: negElBefore === negElAfter,
  sameDomRefSibling: farElBefore === farElAfter,
  draggedTransform: negElAfter.style.transform,
  movedX: movedNode.x,
  movedY: movedNode.y,
  anchorAt05,
  anchorAt20,
  fittedZoom: fitted.zoom,
  emptyFit,
}));
"""
    res = _run_node(script)
    assert res["svgHasNoFixed5000ViewBox"] is True
    assert "translate(" in res["worldTransform"] and "scale(" in res["worldTransform"]
    assert res["lineCount"] == 3
    assert res["inferredCount"] == 1
    assert res["mirroredCount"] == 1
    assert res["firstLineX1"] < 0
    assert res["firstLineX2"] > 5000
    assert res["sameDomRefDragged"] is True
    assert res["sameDomRefSibling"] is True
    # (-1200 + 48) = -1152 (exact 24px grid), snapToGrid(-800 + 24) = snapToGrid(-776) = -768
    assert res["draggedTransform"] == "translate3d(-1152px, -768px, 0)"
    assert res["movedX"] == -1152
    assert res["movedY"] == -768
    assert res["anchorAt05"] == 210  # 100 + (50 + 5) / 0.5
    assert res["anchorAt20"] == 155  # 100 + (100 + 10) / 2.0
    assert 0.3 <= res["fittedZoom"] < 1.0
    assert res["emptyFit"] == {"x": 0, "y": 0, "zoom": 1}


def test_runtime_3d_flip_rapid_clicks_owl_badge_and_margin_notes() -> None:
    """Verify two-layer 3D flip, rapid-click safety, OWL badges, marginNotes, and undo/redo."""
    script = DOM_HARNESS_JS + r"""
(async () => {
  global.apiFetch = async (url) => {
    if (url.startsWith('/api/canvas/properties')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          type_label: 'Architecture Note',
          properties: [
            { name: 'Title', values: [{ value: 'Design Doc' }], source: 'current' },
            { name: 'Related', values: [{ value: 'urn:x', ref_label: 'Core' }], source: 'inferred' },
          ],
        }),
      };
    }
    return { ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) };
  };

  const host = createCanvasDom('');
  const inst = window.SemPKMCanvas.mount(host);
  const rootEl = host.querySelector('#spatial-canvas-root');
  const layer = rootEl.querySelector('.spatial-canvas-layer');

  window.SemPKMCanvas.importState({
    nodes: [{ id: 'urn:test:card1', title: 'Card 1', uri: 'urn:test:card1', x: 120, y: 120, markdown: 'Hello' }],
    edges: [],
  });

  // Flip to back
  window.SemPKMCanvas.flipNode('urn:test:card1');
  await new Promise(r => setTimeout(r, 20)); // let properties fetch settle

  const nodeEl = rootEl.querySelector('.spatial-node[data-node-id="urn:test:card1"]');
  const propsEl = nodeEl.querySelector('.spatial-node-properties');
  const owlBadge = nodeEl.querySelector('.prop-owl-badge');
  const flipBtn = nodeEl.querySelector('.spatial-node-flip');
  const flipBtnIsFlipped = flipBtn.classList.contains('is-flipped');
  const backVisibleAfterFlip = !nodeEl.querySelector('.card-face-back').classList.contains('face-hidden');

  // Edit Margin Notes on back face
  const textarea = nodeEl.querySelector('.spatial-node-margin-input');
  textarea.value = 'Check scalability assumptions';
  layer.dispatchEvent({ type: 'input', target: textarea });
  layer.dispatchEvent({ type: 'change', target: textarea });

  const exportedWithNotes = window.SemPKMCanvas.exportState().nodes[0];

  // Rapidly re-click flip 5 times before 620ms safety timer completes (odd count -> lands on front!)
  for (let i = 0; i < 5; i++) {
    window.SemPKMCanvas.flipNode('urn:test:card1');
  }
  await new Promise(r => setTimeout(r, 700));

  const frontHiddenAfterRapid = nodeEl.querySelector('.card-face-front').classList.contains('face-hidden');
  const backHiddenAfterRapid = nodeEl.querySelector('.card-face-back').classList.contains('face-hidden');
  const propsGoneOnFront = !nodeEl.querySelector('.spatial-node-properties');

  // Undo restores flipped state, then Undo again restores pre-notes, etc.
  const canUndoBefore = inst.undo();
  const afterFirstUndoFlipped = Boolean(window.SemPKMCanvas.exportState().nodes[0].showProperties);
  const canRedo = inst.redo();
  const afterRedoFlipped = Boolean(window.SemPKMCanvas.exportState().nodes[0].showProperties);

  // Verify history stack caps cleanly at 40
  for (let i = 0; i < 50; i++) {
    inst.state.nodes[0].x += 24;
    global.__SemPKMCanvasModules.state.pushHistory(inst.state);
  }
  const cappedHistoryLen = inst.state.undoStack.length;

  console.log(JSON.stringify({
    hasPropsOnBack: Boolean(propsEl),
    hasOwlBadge: Boolean(owlBadge),
    flipBtnIsFlipped,
    backVisibleAfterFlip,
    savedMarginNotes: exportedWithNotes.marginNotes,
    frontHiddenAfterRapid,
    backHiddenAfterRapid,
    propsGoneOnFront,
    canUndoBefore,
    afterFirstUndoFlipped,
    canRedo,
    afterRedoFlipped,
    cappedHistoryLen,
  }));
})();
"""
    res = _run_node(script)
    assert res["hasPropsOnBack"] is True
    assert res["hasOwlBadge"] is True
    assert res["flipBtnIsFlipped"] is True
    assert res["backVisibleAfterFlip"] is True
    assert res["savedMarginNotes"] == "Check scalability assumptions"
    # After 5 rapid flips from back -> lands on front: front visible, back hidden, properties unmounted
    assert res["frontHiddenAfterRapid"] is False
    assert res["backHiddenAfterRapid"] is True
    assert res["propsGoneOnFront"] is True
    assert res["canUndoBefore"] is True
    assert res["afterFirstUndoFlipped"] is True
    assert res["canRedo"] is True
    assert res["afterRedoFlipped"] is False
    assert res["cappedHistoryLen"] <= 40


def test_runtime_workspace_coupling_save_as_and_multi_instance() -> None:
    """Verify title openTab, right-pane sync, Save As single .json() read, and multi-tab isolation."""
    script = DOM_HARNESS_JS + r"""
(async () => {
  let saveAsJsonCalls = 0;
  let nodesMetaRequested = false;
  global.apiFetch = async (url, opts) => {
    if (url === '/api/canvas/sessions' && opts && opts.method === 'POST') {
      return {
        ok: true,
        status: 200,
        json: async () => {
          saveAsJsonCalls++;
          if (saveAsJsonCalls > 1) throw new Error('body stream already read');
          return { session_id: 'sess-99', name: 'Board A' };
        },
      };
    }
    if (url === '/api/canvas/nodes-meta') {
      nodesMetaRequested = true;
      return {
        ok: true,
        status: 200,
        json: async () => ({
          meta: {
            'urn:sempkm:note-1': {
              typeIri: 'urn:bpkm:Note',
              typeLabel: 'Note',
              typeIcon: 'file-text',
              typeColor: '#0f766e',
            },
          },
        }),
      };
    }
    return { ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null, document: { nodes: [], edges: [] } }) };
  };

  const tabActivatedEvents = [];
  document.addEventListener('sempkm:tab-activated', (e) => tabActivatedEvents.push(e.detail));

  const host1 = createCanvasDom('');
  const host2 = createCanvasDom('sess-2');
  const inst1 = window.SemPKMCanvas.mount(host1);
  const inst2 = window.SemPKMCanvas.mount(host2);

  // Import different nodes into each tab
  inst1.importState({ nodes: [{ id: 'urn:sempkm:note-1', title: 'Alpha', uri: 'urn:sempkm:note-1', x: 24, y: 24 }], edges: [] });
  inst2.importState({ nodes: [{ id: 'urn:sempkm:note-2', title: 'Beta', uri: 'urn:sempkm:note-2', x: 48, y: 48 }], edges: [] });

  await new Promise(r => setTimeout(r, 20)); // allow nodes-meta hydration

  // Click card title on inst1 -> selects card (syncs right pane) + opens object tab
  const card1 = host1.querySelector('.spatial-node[data-node-id="urn:sempkm:note-1"]');
  const title1 = card1.querySelector('.spatial-node-title');
  const vp1 = host1.querySelector('.spatial-canvas-viewport');
  const layer1 = host1.querySelector('.spatial-canvas-layer');
  vp1.dispatchEvent({ type: 'pointerdown', target: title1, clientX: 50, clientY: 50 });
  window.dispatchEvent({ type: 'pointerup', target: title1, clientX: 50, clientY: 50 });
  layer1.dispatchEvent({ type: 'click', target: title1 });

  // Programmatic saveAs(name) — must NOT throw double response.json()
  const savedId = await window.SemPKMCanvas.saveAs('Board A');

  // Unmount secondary instance cleanly without breaking primary instance
  inst2.destroy();

  console.log(JSON.stringify({
    nodesMetaRequested,
    hydratedTypeLabel: card1.querySelector('.spatial-node-type-badge').textContent,
    openedTabs: window.SemPKM._openedTabs,
    refreshedRightPane: window.SemPKM._refreshedRightPane,
    tabActivatedCount: tabActivatedEvents.length,
    savedId,
    saveAsJsonCalls,
    inst1NodeCount: inst1.exportState().nodes.length,
    inst2MountedAfterDestroy: inst2.state.mounted,
    activeAfterDestroyIsInst1: window.SemPKMCanvas.getActiveInstance() === inst1,
  }));
})();
"""
    res = _run_node(script)
    assert res["nodesMetaRequested"] is True
    assert res["hydratedTypeLabel"] == "Note"
    assert res["openedTabs"] == [{"iri": "urn:sempkm:note-1", "title": "Alpha"}]
    assert "urn:sempkm:note-1" in res["refreshedRightPane"]
    assert res["tabActivatedCount"] >= 1
    assert res["savedId"] == "sess-99"
    assert res["saveAsJsonCalls"] == 1
    assert res["inst1NodeCount"] == 1
    assert res["inst2MountedAfterDestroy"] is False
    assert res["activeAfterDestroyIsInst1"] is True


def test_build_script_bundles_canvas_js_and_canvas_css() -> None:
    """Running frontend/build.js bundles canvas/ modules into canvas.js and includes canvas.css."""
    if not (FRONTEND_DIR / "node_modules").exists():
        pytest.skip("frontend/node_modules not installed in this checkout")
    proc = subprocess.run(
        ["node", "build.js"],
        cwd=str(FRONTEND_DIR),
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert proc.returncode == 0, f"frontend/build.js failed:\n{proc.stdout}\n{proc.stderr}"

    manifest_path = FRONTEND_DIR / "dist" / "manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert "canvas.js" in manifest
    assert "canvas.css" in manifest

    bundled_canvas = (FRONTEND_DIR / "dist" / manifest["canvas.js"]).read_text(encoding="utf-8")
    assert "spatial-canvas" in bundled_canvas
    assert "SemPKMCanvas" in bundled_canvas
    assert "spatial-edges-world" in bundled_canvas
    assert "card-flip-inner" in bundled_canvas
    assert "marginNotes" in bundled_canvas

    bundled_css = (FRONTEND_DIR / "dist" / manifest["canvas.css"]).read_text(encoding="utf-8")
    assert "card-flip-inner" in bundled_css
    assert "1150px" in bundled_css


def test_runtime_delete_button_keyboard_undo_and_textarea_guard() -> None:
    """Verify node/embed deletion via x button AND Delete/Backspace, Undo restore, Dockview focus fix, and textarea guard."""
    script = DOM_HARNESS_JS + r"""
global.apiFetch = async () => ({
  ok: true,
  status: 200,
  json: async () => ({ sessions: [], active_session_id: null }),
});

const host = createCanvasDom('');
const inst = window.SemPKMCanvas.mount(host);
const rootEl = host.querySelector('#spatial-canvas-root');
const viewport = rootEl.querySelector('.spatial-canvas-viewport');
const layer = rootEl.querySelector('.spatial-canvas-layer');
const embedLayer = rootEl.querySelector('.spatial-canvas-embed-layer');

// Simulate Dockview tab header holding focus initially (the real live focus trap!)
const dvTabs = document.createElement('div');
dvTabs.className = 'dv-tabs-container';
const dvTab = document.createElement('div');
dvTab.className = 'dv-tab';
dvTabs.appendChild(dvTab);
document.body.appendChild(dvTabs);
document.activeElement = dvTab;

window.SemPKMCanvas.importState({
  nodes: [
    { id: 'urn:test:n1', title: 'Node 1', uri: 'urn:test:n1', x: 120, y: 120 },
    { id: 'urn:test:n2', title: 'Node 2', uri: 'urn:test:n2', x: 480, y: 120 },
    { id: 'urn:test:n3', title: 'Node 3', uri: 'urn:test:n3', x: 120, y: 360 },
  ],
  edges: [
    { id: 'e12', source: 'urn:test:n1', target: 'urn:test:n2', label: 'links' },
    { id: 'e23', source: 'urn:test:n2', target: 'urn:test:n3', label: 'mentions' },
  ],
});
window.SemPKMCanvas.addEmbed({ type: 'view', id: 'v1', url: '/browser/views/generic/table?embed=1', label: 'Table' }, 600, 300);

// 1. Delete RDF node via its x button
const n1El = rootEl.querySelector('.spatial-node[data-node-id="urn:test:n1"]');
const n1DelBtn = n1El.querySelector('.spatial-node-delete');
viewport.dispatchEvent({ type: 'pointerdown', target: n1DelBtn, clientX: 200, clientY: 130 });
layer.dispatchEvent({ type: 'click', target: n1DelBtn });

const afterBtnDeleteNodes = window.SemPKMCanvas.exportState().nodes.map(n => n.id);
const afterBtnDeleteEdges = window.SemPKMCanvas.exportState().edges.map(e => e.id);
const n1DomGone = !rootEl.querySelector('.spatial-node[data-node-id="urn:test:n1"]');
const undoAfterBtn = inst.undo();
const restoredAfterBtnNodes = window.SemPKMCanvas.exportState().nodes.map(n => n.id);
const restoredAfterBtnEdges = window.SemPKMCanvas.exportState().edges.map(e => e.id);

// 2. Delete embed node via its x button (removes embed article + iframe from embedLayer)
const embedEl = embedLayer.querySelector('.spatial-node-embed');
const embedId = embedEl.dataset.nodeId;
const embedDelBtn = embedEl.querySelector('.spatial-node-delete');
viewport.dispatchEvent({ type: 'pointerdown', target: embedDelBtn, clientX: 620, clientY: 310 });
embedLayer.dispatchEvent({ type: 'click', target: embedDelBtn });
const embedRemovedFromDom = !embedLayer.querySelector('.spatial-node-embed');
const embedRemovedFromState = !window.SemPKMCanvas.exportState().nodes.some(n => n.id === embedId);
inst.undo();
const embedRestoredInDom = Boolean(embedLayer.querySelector('.spatial-node-embed'));

// 3. Click card while focus was trapped on .dv-tab -> moves focus to viewport -> Delete key removes node + edges
document.activeElement = dvTab;
const n2El = rootEl.querySelector('.spatial-node[data-node-id="urn:test:n2"]');
viewport.dispatchEvent({ type: 'pointerdown', target: n2El, clientX: 500, clientY: 140 });
window.dispatchEvent({ type: 'pointerup', target: n2El, clientX: 500, clientY: 140 });
const focusMovedOffDvTab = document.activeElement === viewport;

document.dispatchEvent({ type: 'keydown', key: 'Delete', target: viewport });
const afterDelKeyNodes = window.SemPKMCanvas.exportState().nodes.map(n => n.id);
const afterDelKeyEdges = window.SemPKMCanvas.exportState().edges.map(e => e.id);
const undoAfterDelKey = inst.undo();
const restoredAfterDelKeyNodes = window.SemPKMCanvas.exportState().nodes.map(n => n.id);
const restoredAfterDelKeyEdges = window.SemPKMCanvas.exportState().edges.map(e => e.id);

// 4. Delete/Backspace MUST NOT delete node when focused in <textarea>, <input>, or [contenteditable]
inst.selectNode('urn:test:n3');
const n3El = rootEl.querySelector('.spatial-node[data-node-id="urn:test:n3"]');
const marginTa = n3El.querySelector('.spatial-node-margin-input');
document.activeElement = marginTa;
document.dispatchEvent({ type: 'keydown', key: 'Delete', target: marginTa });
document.dispatchEvent({ type: 'keydown', key: 'Backspace', target: marginTa });
const countAfterTextareaDelete = window.SemPKMCanvas.exportState().nodes.length;

const ceDiv = document.createElement('div');
ceDiv.isContentEditable = true;
document.body.appendChild(ceDiv);
document.activeElement = ceDiv;
document.dispatchEvent({ type: 'keydown', key: 'Backspace', target: ceDiv });
const countAfterContentEditableDelete = window.SemPKMCanvas.exportState().nodes.length;

console.log(JSON.stringify({
  afterBtnDeleteNodes,
  afterBtnDeleteEdges,
  n1DomGone,
  undoAfterBtn,
  restoredAfterBtnNodes,
  restoredAfterBtnEdges,
  embedRemovedFromDom,
  embedRemovedFromState,
  embedRestoredInDom,
  focusMovedOffDvTab,
  afterDelKeyNodes,
  afterDelKeyEdges,
  undoAfterDelKey,
  restoredAfterDelKeyNodes,
  restoredAfterDelKeyEdges,
  countAfterTextareaDelete,
  countAfterContentEditableDelete,
}));
"""
    res = _run_node(script)
    assert "urn:test:n1" not in res["afterBtnDeleteNodes"]
    assert res["afterBtnDeleteEdges"] == ["e23"]
    assert res["n1DomGone"] is True
    assert res["undoAfterBtn"] is True
    assert "urn:test:n1" in res["restoredAfterBtnNodes"]
    assert set(res["restoredAfterBtnEdges"]) == {"e12", "e23"}
    assert res["embedRemovedFromDom"] is True
    assert res["embedRemovedFromState"] is True
    assert res["embedRestoredInDom"] is True
    assert res["focusMovedOffDvTab"] is True
    assert "urn:test:n2" not in res["afterDelKeyNodes"]
    assert res["afterDelKeyEdges"] == []
    assert res["undoAfterDelKey"] is True
    assert "urn:test:n2" in res["restoredAfterDelKeyNodes"]
    assert set(res["restoredAfterDelKeyEdges"]) == {"e12", "e23"}
    assert res["countAfterTextareaDelete"] == 4
    assert res["countAfterContentEditableDelete"] == 4


def test_runtime_parallel_and_bidirectional_edges_bezier_fanout() -> None:
    """Verify 3 parallel/bidirectional edges between the same two nodes produce 3 distinct Bezier paths and non-overlapping labels."""
    script = DOM_HARNESS_JS + r"""
global.apiFetch = async () => ({
  ok: true,
  status: 200,
  json: async () => ({ sessions: [], active_session_id: null }),
});

const host = createCanvasDom('');
window.SemPKMCanvas.mount(host);
const viewport = host.querySelector('.spatial-canvas-viewport');

window.SemPKMCanvas.importState({
  nodes: [
    { id: 'urn:test:a', title: 'Alpha', uri: 'urn:test:a', x: 100, y: 200 },
    { id: 'urn:test:b', title: 'Beta', uri: 'urn:test:b', x: 540, y: 200 },
    { id: 'urn:test:c', title: 'Gamma', uri: 'urn:test:c', x: 540, y: 480 },
  ],
  edges: [
    { id: 'e1', source: 'urn:test:a', target: 'urn:test:b', label: 'depends on' },
    { id: 'e2', source: 'urn:test:a', target: 'urn:test:b', label: 'references' },
    { id: 'e3', source: 'urn:test:b', target: 'urn:test:a', label: 'informs' },
    { id: 'e4', source: 'urn:test:b', target: 'urn:test:c', label: 'parent of' },
  ],
});

const svg = viewport.querySelector('svg.spatial-edges');
const edgeEls = svg.querySelectorAll('.spatial-edge-line');
const labelEls = svg.querySelectorAll('.spatial-edge-label');

// First 3 edges are the parallel/bidirectional pair (A <-> B)
const parallelPaths = edgeEls.slice(0, 3).map(el => ({
  tag: el.tagName.toLowerCase(),
  fill: el.getAttribute('fill'),
  d: el.getAttribute('d'),
}));
const singleEdge = {
  tag: edgeEls[3].tagName.toLowerCase(),
  cls: edgeEls[3].className,
};

const parallelLabels = labelEls.slice(0, 3).map(el => ({
  text: el.textContent,
  x: Number(el.getAttribute('x')),
  y: Number(el.getAttribute('y')),
}));

// Verify each label sits at exact Bezier midpoint t=0.5 of its curve
const midpointMatches = parallelPaths.map((p, idx) => {
  const m = p.d.match(/^M\s+(-?\d+)\s+(-?\d+)\s+Q\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)$/);
  if (!m) return false;
  const [, x1, y1, cx, cy, x2, y2] = m.map(Number);
  const mx = Math.round(0.25 * x1 + 0.5 * cx + 0.25 * x2);
  const my = Math.round(0.25 * y1 + 0.5 * cy + 0.25 * y2);
  return parallelLabels[idx].x === mx && parallelLabels[idx].y === my;
});

const uniqueDs = new Set(parallelPaths.map(p => p.d)).size;
const uniqueLabelYs = new Set(parallelLabels.map(l => l.y)).size;
const sortedYs = parallelLabels.map(l => l.y).sort((a, b) => a - b);
const minVerticalGap = Math.min(sortedYs[1] - sortedYs[0], sortedYs[2] - sortedYs[1]);

console.log(JSON.stringify({
  totalEdges: edgeEls.length,
  totalLabels: labelEls.length,
  parallelTags: parallelPaths.map(p => p.tag),
  parallelFills: parallelPaths.map(p => p.fill),
  uniqueDs,
  uniqueLabelYs,
  minVerticalGap,
  midpointMatches,
  singleEdge,
}));
"""
    res = _run_node(script)
    assert res["totalEdges"] == 4
    assert res["totalLabels"] == 4
    assert res["parallelTags"] == ["path", "path", "path"]
    assert res["parallelFills"] == ["none", "none", "none"]
    assert res["uniqueDs"] == 3
    assert res["uniqueLabelYs"] == 3
    assert res["minVerticalGap"] >= 40
    assert res["midpointMatches"] == [True, True, True]
    assert res["singleEdge"]["tag"] == "line"
    assert "spatial-edge-line" in res["singleEdge"]["cls"]


def test_runtime_inline_markdown_edit_and_wikilink_autocomplete() -> None:
    """Verify inline Markdown edit mode (click body + pencil button, drag/link guard), body.set save, and [[wikilink]] autocomplete."""
    script = DOM_HARNESS_JS + r"""
(async () => {
  const commandCalls = [];
  const suggestCalls = [];
  const bodyFetchCalls = [];
  const resolveCalls = [];

  global.SemPKM.command = async (cmd, opts) => {
    commandCalls.push({ cmd, opts });
    return { results: [{ iri: cmd.params.iri }], event_iri: 'urn:event:1' };
  };

  global.apiFetch = async (url, opts) => {
    if (url.startsWith('/api/canvas/body')) {
      bodyFetchCalls.push(url);
      return { ok: true, status: 200, json: async () => ({ iri: 'urn:test:alpha', body: 'Initial notes' }) };
    }
    if (url.startsWith('/api/objects/suggest')) {
      suggestCalls.push(url);
      return {
        ok: true,
        status: 200,
        json: async () => ([
          { iri: 'urn:test:beta', title: 'Architecture', typeLabel: 'Note' },
          { iri: 'urn:test:other', title: 'Archive Plan', typeLabel: 'Project' },
        ]),
      };
    }
    if (url === '/api/canvas/resolve-wikilinks') {
      const parsed = JSON.parse(opts.body);
      resolveCalls.push(parsed.titles);
      return {
        ok: true,
        status: 200,
        json: async () => ({ resolved: { Gamma: 'urn:test:gamma' } }),
      };
    }
    return { ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) };
  };

  const host = createCanvasDom('');
  const inst = window.SemPKMCanvas.mount(host);
  const rootEl = host.querySelector('#spatial-canvas-root');
  const viewport = rootEl.querySelector('.spatial-canvas-viewport');
  const layer = rootEl.querySelector('.spatial-canvas-layer');

  window.SemPKMCanvas.importState({
    nodes: [
      { id: 'urn:test:alpha', title: 'Alpha', uri: 'urn:test:alpha', x: 100, y: 100, markdown: '' },
      { id: 'urn:test:beta', title: 'Architecture', uri: 'urn:test:beta', x: 520, y: 100, markdown: '' },
    ],
    edges: [],
  });

  const alphaEl = rootEl.querySelector('.spatial-node[data-node-id="urn:test:alpha"]');
  const alphaBody = alphaEl.querySelector('.spatial-node-body');

  // 1. Dragging >4px on card body MUST NOT open inline editor
  viewport.dispatchEvent({ type: 'pointerdown', target: alphaBody, clientX: 120, clientY: 140 });
  window.dispatchEvent({ type: 'pointermove', target: alphaBody, clientX: 168, clientY: 140 });
  window.dispatchEvent({ type: 'pointerup', target: alphaBody, clientX: 168, clientY: 140 });
  layer.dispatchEvent({ type: 'click', target: alphaBody });
  const openedAfterDrag = alphaEl.classList.contains('is-editing');

  // 2. Clean click on .spatial-node-body enters inline edit mode & fetches body
  viewport.dispatchEvent({ type: 'pointerdown', target: alphaBody, clientX: 168, clientY: 140 });
  window.dispatchEvent({ type: 'pointerup', target: alphaBody, clientX: 168, clientY: 140 });
  layer.dispatchEvent({ type: 'click', target: alphaBody });
  await new Promise(r => setTimeout(r, 20));

  const editor = alphaEl.querySelector('.spatial-node-editor');
  const openedOnCleanClick = alphaEl.classList.contains('is-editing');
  const editorFocused = document.activeElement === editor;
  const fetchedPrefill = editor.value;

  // 3. Canvas keyboard shortcuts (F, Delete, Backspace) MUST be suppressed while editing
  document.dispatchEvent({ type: 'keydown', key: 'f', target: editor });
  document.dispatchEvent({ type: 'keydown', key: 'Delete', target: editor });
  document.dispatchEvent({ type: 'keydown', key: 'Backspace', target: editor });
  const stillHasBothNodesAfterEditorKeys = window.SemPKMCanvas.exportState().nodes.length === 2;
  const notFlippedAfterEditorF = !alphaEl.classList.contains('is-flipped');

  // 4. Type [[Arc into editor -> 120ms debounce -> dropdown opens -> ArrowDown/Up + Enter inserts [[Architecture]] cleanly
  editor.value = 'See [[Arc]] and [[Gamma]]';
  editor.selectionStart = 9; // right after "[[Arc" and before "]]"
  editor.selectionEnd = 9;
  layer.dispatchEvent({ type: 'input', target: editor });
  await new Promise(r => setTimeout(r, 170));

  const dropdown = alphaEl.querySelector('.spatial-wikilink-dropdown');
  const suggestionCount = dropdown ? dropdown.querySelectorAll('.spatial-wikilink-item').length : 0;

  // Navigate down to second option, back up to first, then press Enter
  layer.dispatchEvent({ type: 'keydown', key: 'ArrowDown', target: editor });
  const activeAfterDown = dropdown.querySelectorAll('.spatial-wikilink-item')[1].classList.contains('is-active');
  layer.dispatchEvent({ type: 'keydown', key: 'ArrowUp', target: editor });
  layer.dispatchEvent({ type: 'keydown', key: 'Enter', target: editor });

  const valueAfterAutocomplete = editor.value;
  const dropdownClosedAfterSelect = !alphaEl.querySelector('.spatial-wikilink-dropdown');

  // Also test buildWikilinkInsert across all bracket edge cases (no stray [ or ])
  const { findWikilinkContext, buildWikilinkInsert } = global.__SemPKMCanvasModules.nodes;
  const bracketCases = [
    ['Hello [[Arc', 11],
    ['Hello [[Arc]', 11],
    ['Hello [[Arc]]', 11],
    ['Hello [[]]', 8],
  ].map(([text, pos]) => {
    const ctx = findWikilinkContext(text, pos);
    const spec = buildWikilinkInsert(text, ctx, { title: 'Architecture' });
    return text.slice(0, spec.from) + spec.insert + text.slice(spec.to);
  });

  // 5. Cmd+Enter saves via SemPKM.command('body.set'), re-renders markdown, spawns edge, and resolves [[Gamma]]
  layer.dispatchEvent({ type: 'keydown', key: 'Enter', metaKey: true, target: editor });
  await new Promise(r => setTimeout(r, 30));

  const closedAfterSave = !alphaEl.classList.contains('is-editing');
  const savedMarkdown = window.SemPKMCanvas.exportState().nodes.find(n => n.id === 'urn:test:alpha').markdown;
  const renderedLinks = alphaEl.querySelectorAll('.spatial-node-markdown a').map(a => ({
    href: a.getAttribute('href'),
    text: a.textContent,
  }));
  const markdownEdgeCount = rootEl.querySelectorAll('.spatial-edge-line-markdown').length;

  // 6. Pencil button opens inline edit, Esc cancels cleanly
  const editBtn = alphaEl.querySelector('.spatial-node-edit');
  layer.dispatchEvent({ type: 'click', target: editBtn });
  const openedViaPencil = alphaEl.classList.contains('is-editing');
  layer.dispatchEvent({ type: 'keydown', key: 'Escape', target: editor });
  const closedViaEsc = !alphaEl.classList.contains('is-editing');

  console.log(JSON.stringify({
    openedAfterDrag,
    openedOnCleanClick,
    editorFocused,
    bodyFetchCalls,
    fetchedPrefill,
    stillHasBothNodesAfterEditorKeys,
    notFlippedAfterEditorF,
    suggestCalls,
    suggestionCount,
    activeAfterDown,
    valueAfterAutocomplete,
    dropdownClosedAfterSelect,
    bracketCases,
    commandCalls,
    closedAfterSave,
    savedMarkdown,
    renderedLinks,
    markdownEdgeCount,
    resolveCalls,
    openedViaPencil,
    closedViaEsc,
  }));
})();
"""
    res = _run_node(script)
    assert res["openedAfterDrag"] is False
    assert res["openedOnCleanClick"] is True
    assert res["editorFocused"] is True
    assert any("/api/canvas/body?iri=" in u for u in res["bodyFetchCalls"])
    assert res["fetchedPrefill"] == "Initial notes"
    assert res["stillHasBothNodesAfterEditorKeys"] is True
    assert res["notFlippedAfterEditorF"] is True
    assert any("/api/objects/suggest?q=Arc" in u for u in res["suggestCalls"])
    assert res["suggestionCount"] == 2
    assert res["activeAfterDown"] is True
    # ZERO stray brackets: "See [[Arc]] and [[Gamma]]" -> "See [[Architecture]] and [[Gamma]]"
    assert res["valueAfterAutocomplete"] == "See [[Architecture]] and [[Gamma]]"
    assert res["dropdownClosedAfterSelect"] is True
    assert res["bracketCases"] == [
        "Hello [[Architecture]]",
        "Hello [[Architecture]]",
        "Hello [[Architecture]]",
        "Hello [[Architecture]]",
    ]
    assert len(res["commandCalls"]) == 1
    assert res["commandCalls"][0]["cmd"] == {
        "command": "body.set",
        "params": {
            "iri": "urn:test:alpha",
            "body": "See [[Architecture]] and [[Gamma]]",
        },
    }
    assert res["commandCalls"][0]["opts"] == {"undoLabel": "Updated note body"}
    assert res["closedAfterSave"] is True
    assert res["savedMarkdown"] == "See [[Architecture]] and [[Gamma]]"
    assert any(l["href"] == "urn:test:beta" and l["text"] == "Architecture" for l in res["renderedLinks"])
    assert res["markdownEdgeCount"] >= 1
    assert res["resolveCalls"] == [["Gamma"]]
    assert res["openedViaPencil"] is True
    assert res["closedViaEsc"] is True


def test_runtime_canvas_markdown_links_and_wikilinks_clickable() -> None:
    """Verify clicking AND Ctrl/Cmd+clicking rendered .sempkm-wikilink and standard Markdown links inside canvas cards."""
    script = DOM_HARNESS_JS + r"""
(async () => {
  const suggestCalls = [];
  const resolveCalls = [];

  global.apiFetch = async (url, opts) => {
    if (url.startsWith('/api/objects/suggest')) {
      suggestCalls.push(url);
      if (url.includes('Event%20Sourcing')) {
        return {
          ok: true,
          status: 200,
          json: async () => ([
            { iri: 'urn:test:event-sourcing', title: 'Architecture Decision: Event Sourcing', typeLabel: 'Note' },
          ]),
        };
      }
      return { ok: true, status: 200, json: async () => ([]) };
    }
    if (url === '/api/canvas/resolve-wikilinks') {
      const parsed = JSON.parse(opts.body);
      resolveCalls.push(parsed.titles);
      return {
        ok: true,
        status: 200,
        json: async () => ({ resolved: { 'Fallback Target': 'urn:test:fallback' } }),
      };
    }
    return { ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) };
  };

  const host = createCanvasDom('');
  const inst = window.SemPKMCanvas.mount(host);
  const rootEl = host.querySelector('#spatial-canvas-root');
  const viewport = rootEl.querySelector('.spatial-canvas-viewport');
  const layer = rootEl.querySelector('.spatial-canvas-layer');

  window.SemPKMCanvas.importState({
    nodes: [
      {
        id: 'urn:test:card',
        title: 'Canvas Card',
        uri: 'urn:test:card',
        x: 100,
        y: 100,
        markdown: [
          'Known: [[On Canvas Note]]',
          'Remote: [[Architecture Decision: Event Sourcing]]',
          'Fallback: [[Fallback Target]]',
          'External: [Example](https://example.com)',
          'Internal: [Guide](/guide/01.md)',
        ].join('\n'),
      },
      {
        id: 'urn:test:on-canvas',
        title: 'On Canvas Note',
        uri: 'urn:test:on-canvas',
        x: 520,
        y: 100,
        markdown: '',
      },
    ],
    edges: [],
  });

  const cardEl = rootEl.querySelector('.spatial-node[data-node-id="urn:test:card"]');
  const links = cardEl.querySelectorAll('.spatial-node-markdown a');
  const knownWiki = links.find(a => a.textContent === 'On Canvas Note');
  const remoteWiki = links.find(a => a.textContent === 'Architecture Decision: Event Sourcing');
  const fallbackWiki = links.find(a => a.textContent === 'Fallback Target');
  const extLink = links.find(a => a.textContent === 'Example');
  const intLink = links.find(a => a.textContent === 'Guide');

  // 1. Regular click on known wikilink -> opens tab immediately, does NOT drag or edit
  viewport.dispatchEvent({ type: 'pointerdown', target: knownWiki, clientX: 120, clientY: 160 });
  const dragStartedOnWiki = Boolean(inst.state.nodeDragId);
  window.dispatchEvent({ type: 'pointerup', target: knownWiki, clientX: 120, clientY: 160 });
  const clickKnownEvt = { type: 'click', target: knownWiki };
  layer.dispatchEvent(clickKnownEvt);
  const editingAfterKnownClick = cardEl.classList.contains('is-editing');

  // 2. Ctrl+click on known wikilink -> opens tab cleanly, calls preventDefault + stopPropagation, does NOT edit
  const ctrlClickKnownEvt = { type: 'click', target: knownWiki, ctrlKey: true };
  layer.dispatchEvent(ctrlClickKnownEvt);
  const editingAfterCtrlClick = cardEl.classList.contains('is-editing');

  // 3. Cmd+click on remote wikilink -> resolves via /api/objects/suggest, caches data-wikilink-iri, opens tab
  const cmdClickRemoteEvt = { type: 'click', target: remoteWiki, metaKey: true };
  layer.dispatchEvent(cmdClickRemoteEvt);
  await new Promise(r => setTimeout(r, 30));
  const editingAfterRemoteClick = cardEl.classList.contains('is-editing');
  const remoteCachedIri = remoteWiki.getAttribute('data-wikilink-iri');

  // 4. Regular click on fallback wikilink -> falls back to /api/canvas/resolve-wikilinks, opens tab
  layer.dispatchEvent({ type: 'click', target: fallbackWiki });
  await new Promise(r => setTimeout(r, 30));
  const fallbackCachedIri = fallbackWiki.getAttribute('data-wikilink-iri');

  // 5. External Markdown link: has target="_blank" & rel="noopener noreferrer",
  //    neither regular click nor Ctrl+click calls preventDefault(), drags, or enters edit mode
  viewport.dispatchEvent({ type: 'pointerdown', target: extLink, clientX: 120, clientY: 200 });
  const dragStartedOnExt = Boolean(inst.state.nodeDragId);
  window.dispatchEvent({ type: 'pointerup', target: extLink, clientX: 120, clientY: 200 });
  const extClickEvt = { type: 'click', target: extLink };
  layer.dispatchEvent(extClickEvt);
  const extCtrlClickEvt = { type: 'click', target: extLink, ctrlKey: true };
  layer.dispatchEvent(extCtrlClickEvt);
  const editingAfterExtClick = cardEl.classList.contains('is-editing');

  // 6. Internal relative link: no target="_blank", not prevented, does NOT enter edit mode
  const intClickEvt = { type: 'click', target: intLink };
  layer.dispatchEvent(intClickEvt);
  const editingAfterIntClick = cardEl.classList.contains('is-editing');

  console.log(JSON.stringify({
    knownIsWikilink: knownWiki.classList.contains('sempkm-wikilink'),
    knownIriAttr: knownWiki.getAttribute('data-wikilink-iri'),
    knownTitleAttr: knownWiki.getAttribute('data-wikilink-title'),
    remoteIsWikilink: remoteWiki.classList.contains('sempkm-wikilink'),
    remoteTitleAttr: remoteWiki.getAttribute('data-wikilink-title'),
    dragStartedOnWiki,
    knownPrevented: Boolean(clickKnownEvt.defaultPrevented),
    knownStopped: Boolean(clickKnownEvt._stopped),
    editingAfterKnownClick,
    ctrlKnownPrevented: Boolean(ctrlClickKnownEvt.defaultPrevented),
    ctrlKnownStopped: Boolean(ctrlClickKnownEvt._stopped),
    editingAfterCtrlClick,
    cmdRemotePrevented: Boolean(cmdClickRemoteEvt.defaultPrevented),
    editingAfterRemoteClick,
    remoteCachedIri,
    fallbackCachedIri,
    suggestCalls,
    resolveCalls,
    openedTabs: window.SemPKM._openedTabs,
    extHref: extLink.getAttribute('href'),
    extTarget: extLink.getAttribute('target'),
    extRel: extLink.getAttribute('rel'),
    dragStartedOnExt,
    extPrevented: Boolean(extClickEvt.defaultPrevented),
    extCtrlPrevented: Boolean(extCtrlClickEvt.defaultPrevented),
    editingAfterExtClick,
    intHref: intLink.getAttribute('href'),
    intTarget: intLink.getAttribute('target'),
    intPrevented: Boolean(intClickEvt.defaultPrevented),
    editingAfterIntClick,
    ghostCount: rootEl.querySelectorAll('.spatial-ghost-node').length,
    markdownEdgeCount: rootEl.querySelectorAll('.spatial-edge-line-markdown').length,
  }));
})();
"""
    res = _run_node(script)
    assert res["knownIsWikilink"] is True
    assert res["knownIriAttr"] == "urn:test:on-canvas"
    assert res["knownTitleAttr"] == "On Canvas Note"
    assert res["remoteIsWikilink"] is True
    assert res["remoteTitleAttr"] == "Architecture Decision: Event Sourcing"
    assert res["dragStartedOnWiki"] is False
    assert res["knownPrevented"] is True
    assert res["knownStopped"] is True
    assert res["editingAfterKnownClick"] is False
    assert res["ctrlKnownPrevented"] is True
    assert res["ctrlKnownStopped"] is True
    assert res["editingAfterCtrlClick"] is False
    assert res["cmdRemotePrevented"] is True
    assert res["editingAfterRemoteClick"] is False
    assert res["remoteCachedIri"] == "urn:test:event-sourcing"
    assert res["fallbackCachedIri"] == "urn:test:fallback"
    assert res["openedTabs"] == [
        {"iri": "urn:test:on-canvas", "title": "On Canvas Note"},
        {"iri": "urn:test:on-canvas", "title": "On Canvas Note"},
        {"iri": "urn:test:event-sourcing", "title": "Architecture Decision: Event Sourcing"},
        {"iri": "urn:test:fallback", "title": "Fallback Target"},
    ]
    assert res["extHref"] == "https://example.com"
    assert res["extTarget"] == "_blank"
    assert res["extRel"] == "noopener noreferrer"
    assert res["dragStartedOnExt"] is False
    assert res["extPrevented"] is False
    assert res["extCtrlPrevented"] is False
    assert res["editingAfterExtClick"] is False
    assert res["intHref"] == "/guide/01.md"
    assert res["intTarget"] is None
    assert res["intPrevented"] is False
    assert res["editingAfterIntClick"] is False
    assert res["ghostCount"] >= 2
    assert res["markdownEdgeCount"] >= 1


def test_runtime_alt_click_wikilink_expand_and_wavy_dashed_edges() -> None:
    """Verify Alt+Click wikilink canvas expansion, collision nudge, Undo, wavy dashed SVG path & parallel RDF fan-out, while preserving click/Ctrl+Click."""
    script = DOM_HARNESS_JS + r"""
(async () => {
  const bodyCalls = [];
  const metaCalls = [];
  const batchEdgeCalls = [];
  const suggestCalls = [];
  const resolveCalls = [];

  global.apiFetch = async (url, opts) => {
    if (url.startsWith('/api/objects/suggest')) {
      suggestCalls.push(url);
      if (url.includes('Event%20Sourcing')) {
        return {
          ok: true,
          status: 200,
          json: async () => ([
            { iri: 'urn:test:event-sourcing', title: 'Architecture Decision: Event Sourcing', typeLabel: 'Note' },
          ]),
        };
      }
      if (url.includes('CQRS')) {
        return {
          ok: true,
          status: 200,
          json: async () => ([
            { iri: 'urn:test:cqrs', title: 'CQRS Pattern', typeLabel: 'Concept' },
          ]),
        };
      }
      return { ok: true, status: 200, json: async () => ([]) };
    }
    if (url === '/api/canvas/resolve-wikilinks') {
      const parsed = JSON.parse(opts.body);
      resolveCalls.push(parsed.titles);
      return { ok: true, status: 200, json: async () => ({ resolved: {} }) };
    }
    if (url.startsWith('/api/canvas/body')) {
      bodyCalls.push(url);
      return {
        ok: true,
        status: 200,
        json: async () => ({ iri: 'urn:test:event-sourcing', body: 'Event sourcing stores state transitions as immutable events.' }),
      };
    }
    if (url === '/api/canvas/nodes-meta') {
      const parsed = JSON.parse(opts.body);
      metaCalls.push(parsed.iris);
      return {
        ok: true,
        status: 200,
        json: async () => ({
          meta: {
            'urn:test:event-sourcing': {
              typeIri: 'urn:bpkm:Note',
              typeLabel: 'Note',
              typeIcon: 'file-text',
              typeColor: '#0f766e',
            },
            'urn:test:cqrs': {
              typeIri: 'urn:bpkm:Concept',
              typeLabel: 'Concept',
              typeIcon: 'lightbulb',
              typeColor: '#d97706',
            },
          },
        }),
      };
    }
    if (url === '/api/canvas/batch-edges') {
      const parsed = JSON.parse(opts.body);
      batchEdgeCalls.push(parsed.iris);
      return {
        ok: true,
        status: 200,
        json: async () => ({
          edges: [
            {
              source: 'urn:test:source',
              target: 'urn:test:event-sourcing',
              predicate: 'urn:bpkm:relatedTo',
              predicate_label: 'related to',
            },
          ],
        }),
      };
    }
    return { ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) };
  };

  const host = createCanvasDom('');
  const inst = window.SemPKMCanvas.mount(host);
  const rootEl = host.querySelector('#spatial-canvas-root');
  const viewport = rootEl.querySelector('.spatial-canvas-viewport');
  const layer = rootEl.querySelector('.spatial-canvas-layer');

  // Verify buildWavyPath geometry directly
  const { buildWavyPath } = global.__SemPKMCanvasModules.edges;
  const straightWavy = buildWavyPath(100, 200, 320, 200, 0);
  const curvedWavy = buildWavyPath(100, 200, 320, 200, 28);
  const straightWaveSegs = (straightWavy.match(/\bC\b/g) || []).length;
  const curvedWaveSegs = (curvedWavy.match(/\bC\b/g) || []).length;

  window.SemPKMCanvas.importState({
    nodes: [
      {
        id: 'urn:test:source',
        title: 'Architecture Notes',
        uri: 'urn:test:source',
        x: 96,
        y: 96,
        markdown: 'Decisions: [[Architecture Decision: Event Sourcing]] and [[CQRS Pattern]]',
      },
    ],
    edges: [],
  });

  const sourceEl = rootEl.querySelector('.spatial-node[data-node-id="urn:test:source"]');
  const wikiLinks = sourceEl.querySelectorAll('.spatial-node-markdown a.sempkm-wikilink');
  const esLink = wikiLinks.find(a => a.textContent === 'Architecture Decision: Event Sourcing');
  const cqrsLink = wikiLinks.find(a => a.textContent === 'CQRS Pattern');
  const tooltip = esLink ? esLink.getAttribute('title') : null;

  // 1. Alt+Click on [[Architecture Decision: Event Sourcing]] expands canvas (no openTab, no inline edit!)
  const altEvt1 = { type: 'click', target: esLink, altKey: true };
  layer.dispatchEvent(altEvt1);
  await new Promise(r => setTimeout(r, 40));

  const nodesAfterFirstAlt = window.SemPKMCanvas.exportState().nodes;
  const esNode = nodesAfterFirstAlt.find(n => n.id === 'urn:test:event-sourcing');
  const editingAfterAlt1 = sourceEl.classList.contains('is-editing');
  const openTabsAfterAlt1 = window.SemPKM._openedTabs.length;

  // Inspect rendered SVG edges: should have 1 RDF edge (curved Q) + 1 Wikilink edge (wavy dashed C) fanned out cleanly!
  const svg = viewport.querySelector('svg.spatial-edges');
  const allEdgeEls = svg.querySelectorAll('.spatial-edge-line');
  const wikiEdgeEls = svg.querySelectorAll('.spatial-edge-wikilink');
  const rdfEdgeEls = allEdgeEls.filter(el => !el.classList.contains('spatial-edge-wikilink'));
  const wikiEdgeEl = wikiEdgeEls[0];
  const rdfEdgeEl = rdfEdgeEls[0];
  const wikiPillTextEl = svg.querySelector('.spatial-edge-label-wikilink');
  const rdfLabelEl = svg.querySelectorAll('.spatial-edge-label').find(el => !el.classList.contains('spatial-edge-label-wikilink'));

  const wikiEdgeInfo = wikiEdgeEl ? {
    tag: wikiEdgeEl.tagName.toLowerCase(),
    cls: wikiEdgeEl.className,
    fill: wikiEdgeEl.getAttribute('fill'),
    dasharray: wikiEdgeEl.getAttribute('stroke-dasharray'),
    markerEnd: wikiEdgeEl.getAttribute('marker-end'),
    d: wikiEdgeEl.getAttribute('d'),
    cCount: ((wikiEdgeEl.getAttribute('d') || '').match(/\bC\b/g) || []).length,
  } : null;

  const rdfEdgeInfo = rdfEdgeEl ? {
    tag: rdfEdgeEl.tagName.toLowerCase(),
    cls: rdfEdgeEl.className,
    d: rdfEdgeEl.getAttribute('d'),
  } : null;

  const wikiLabelY = wikiPillTextEl ? Number(wikiPillTextEl.getAttribute('y')) : null;
  const rdfLabelY = rdfLabelEl ? Number(rdfLabelEl.getAttribute('y')) : null;

  // 2. Second Alt+Click on SAME wikilink -> does NOT duplicate node, selects existing target, no openTab!
  const esLinkAfterRender = sourceEl.querySelectorAll('.spatial-node-markdown a.sempkm-wikilink')
    .find(a => a.textContent === 'Architecture Decision: Event Sourcing');
  layer.dispatchEvent({ type: 'click', target: esLinkAfterRender, altKey: true });
  await new Promise(r => setTimeout(r, 30));
  const nodeCountAfterDupAlt = window.SemPKMCanvas.exportState().nodes.length;
  const selectedAfterDupAlt = inst.state.selectedNodeId;

  // 3. Alt+Click on SECOND wikilink ([[CQRS Pattern]]) -> nudges downward by 120px to avoid stacking!
  const cqrsLinkCurrent = sourceEl.querySelectorAll('.spatial-node-markdown a.sempkm-wikilink')
    .find(a => a.textContent === 'CQRS Pattern');
  layer.dispatchEvent({ type: 'click', target: cqrsLinkCurrent, altKey: true });
  await new Promise(r => setTimeout(r, 30));
  const cqrsNode = window.SemPKMCanvas.exportState().nodes.find(n => n.id === 'urn:test:cqrs');

  // 4. Undo (Ctrl+Z) twice cleanly removes CQRS, then removes Event Sourcing back to initial 1-node canvas!
  const undo1 = inst.undo();
  const countAfterUndo1 = window.SemPKMCanvas.exportState().nodes.length;
  const undo2 = inst.undo();
  const countAfterUndo2 = window.SemPKMCanvas.exportState().nodes.length;

  // 5. Regular click & Ctrl+Click STILL open object tab cleanly!
  const esLinkFinal = sourceEl.querySelectorAll('.spatial-node-markdown a.sempkm-wikilink')
    .find(a => a.textContent === 'Architecture Decision: Event Sourcing');
  layer.dispatchEvent({ type: 'click', target: esLinkFinal });
  await new Promise(r => setTimeout(r, 20));
  layer.dispatchEvent({ type: 'click', target: esLinkFinal, ctrlKey: true });
  await new Promise(r => setTimeout(r, 20));

  console.log(JSON.stringify({
    straightWaveSegs,
    curvedWaveSegs,
    straightDiffersFromCurved: straightWavy !== curvedWavy,
    tooltip,
    altPrevented: Boolean(altEvt1.defaultPrevented),
    altStopped: Boolean(altEvt1._stopped),
    editingAfterAlt1,
    openTabsAfterAlt1,
    esNode,
    bodyCalls,
    metaCalls,
    batchEdgeCalls,
    wikiEdgeInfo,
    rdfEdgeInfo,
    wikiPillText: wikiPillTextEl ? wikiPillTextEl.textContent : null,
    rdfLabelText: rdfLabelEl ? rdfLabelEl.textContent : null,
    labelSeparationY: (wikiLabelY !== null && rdfLabelY !== null) ? Math.abs(wikiLabelY - rdfLabelY) : null,
    nodeCountAfterDupAlt,
    selectedAfterDupAlt,
    cqrsNode,
    undo1,
    countAfterUndo1,
    undo2,
    countAfterUndo2,
    openedTabsFinal: window.SemPKM._openedTabs,
  }));
})();
"""
    res = _run_node(script)
    assert res["straightWaveSegs"] >= 3
    assert res["curvedWaveSegs"] >= 3
    assert res["straightDiffersFromCurved"] is True
    assert res["tooltip"] == "Click to open · Alt+Click to expand on canvas"
    assert res["altPrevented"] is True
    assert res["altStopped"] is True
    assert res["editingAfterAlt1"] is False
    assert res["openTabsAfterAlt1"] == 0
    assert res["esNode"] is not None
    assert res["esNode"]["x"] == 456  # snapToGrid(96 + 260 + 96) = 456
    assert res["esNode"]["y"] == 96
    assert "immutable events" in res["esNode"]["markdown"]
    assert res["esNode"]["typeLabel"] == "Note"
    assert any("urn%3Atest%3Aevent-sourcing" in u for u in res["bodyCalls"])
    assert any("urn:test:event-sourcing" in iris for iris in res["metaCalls"])
    assert len(res["batchEdgeCalls"]) >= 1
    assert res["wikiEdgeInfo"] is not None
    assert res["wikiEdgeInfo"]["tag"] == "path"
    assert "spatial-edge-line" in res["wikiEdgeInfo"]["cls"]
    assert "spatial-edge-line-markdown" in res["wikiEdgeInfo"]["cls"]
    assert "spatial-edge-wikilink" in res["wikiEdgeInfo"]["cls"]
    assert res["wikiEdgeInfo"]["fill"] == "none"
    assert res["wikiEdgeInfo"]["dasharray"] == "7 5"
    assert "spatial-edge-arrow-wikilink" in (res["wikiEdgeInfo"]["markerEnd"] or "")
    assert res["wikiEdgeInfo"]["cCount"] >= 3
    assert res["rdfEdgeInfo"] is not None
    assert res["rdfEdgeInfo"]["tag"] == "path"
    assert "Q " in (res["rdfEdgeInfo"]["d"] or "")
    assert res["wikiPillText"] == "[[link]]"
    assert res["rdfLabelText"] == "related to"
    assert res["labelSeparationY"] is not None and res["labelSeparationY"] >= 36
    assert res["nodeCountAfterDupAlt"] == 2
    assert res["selectedAfterDupAlt"] == "urn:test:event-sourcing"
    assert res["cqrsNode"] is not None
    assert res["cqrsNode"]["x"] == 456
    assert res["cqrsNode"]["y"] == 216  # 96 + 120px nudge!
    assert res["undo1"] is True
    assert res["countAfterUndo1"] == 2
    assert res["undo2"] is True
    assert res["countAfterUndo2"] == 1
    assert len(res["openedTabsFinal"]) == 2
    assert res["openedTabsFinal"][0]["iri"] == "urn:test:event-sourcing"
    assert res["openedTabsFinal"][1]["iri"] == "urn:test:event-sourcing"


def test_runtime_stage3_canvas_engine_integration() -> None:
    """Verify Stage 3 Track 3C engine integration: LOD, Smart Frames, Magnetic Ports, Marquee, Dual-State Cards & Scoped Mind-Map Keys."""
    script = DOM_HARNESS_JS + r"""
(async () => {
  const lodCalls = { updateLod: 0, renderMinimap: 0 };
  const frameCalls = { renderFrames: 0, highlight: [], dropHandled: [], openCreate: 0 };
  const promoteCalls = { predicatePicker: 0, promote: 0, demote: 0, facetExpand: 0 };
  const slashCalls = [];
  const commandCalls = [];
  const subgraphCalls = [];
  const propertyCalls = [];

  global.SemPKM.command = async (cmd, opts) => {
    commandCalls.push({ cmd, opts });
    return { results: [], event_iri: 'urn:event:stage3' };
  };

  global.apiFetch = async (url) => {
    if (url.startsWith('/api/canvas/properties')) {
      propertyCalls.push(url);
      return { ok: true, status: 200, json: async () => ({ properties: [] }) };
    }
    if (url.startsWith('/api/canvas/subgraph')) {
      subgraphCalls.push(url);
      return { ok: true, status: 200, json: async () => ({ nodes: [], edges: [] }) };
    }
    return { ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null }) };
  };

  // Mock Track 3B optional module contracts to test Track 3C integration cleanly
  window.SemPKMCanvasLod = {
    getLodTier: (s) => (s < 0.5 ? 'macro' : (s < 0.9 ? 'meso' : 'micro')),
    updateLod: (state, rootEl) => {
      lodCalls.updateLod++;
      const tier = state.scale < 0.5 ? 'macro' : (state.scale < 0.9 ? 'meso' : 'micro');
      state.lod = tier;
      rootEl.dataset.lod = tier;
      rootEl.setAttribute('data-lod', tier);
    },
    renderMinimap: () => { lodCalls.renderMinimap++; },
  };

  window.SemPKMCanvasFrames = {
    renderFrames: (state, framesLayerEl) => {
      frameCalls.renderFrames++;
      framesLayerEl.setAttribute('data-frame-count', String((state.frames || []).length));
    },
    findDropTargetFrame: (state, wx, wy) => {
      for (const f of (state.frames || [])) {
        if (wx >= f.x && wx <= f.x + f.width && wy >= f.y && wy <= f.y + f.height) return f;
      }
      return null;
    },
    highlightDropTarget: (_state, _layer, frame) => {
      frameCalls.highlight.push(frame ? frame.id : null);
    },
    handleDropIntoFrame: (_state, frame, node) => {
      frameCalls.dropHandled.push({ frameId: frame.id, nodeId: node.id });
    },
    refreshPullFrame: () => {},
    openCreateFramePopover: () => { frameCalls.openCreate++; },
  };

  window.SemPKMCanvasPromote = {
    openPredicatePicker: (_state, src, tgt, _sx, _sy, cb) => {
      promoteCalls.predicatePicker++;
      if (cb && cb.onEdgeCreated) {
        cb.onEdgeCreated({ id: 'rdf-edge|1', source: src.id, target: tgt.id, label: 'references', predicate: 'dcterms:references' });
      }
    },
    openPromotePopover: () => { promoteCalls.promote++; },
    openDemotePopover: () => { promoteCalls.demote++; },
    openFacetedExpandPopover: (_state, rdfNode, _anchor, cb) => {
      promoteCalls.facetExpand++;
      if (cb && cb.onExpandItems) {
        cb.onExpandItems(
          rdfNode,
          [
            { iri: 'urn:test:facet-child', label: 'Facet Child', typeLabel: 'Note', predicate: 'dcterms:references', predicateLabel: 'references', direction: 'out' },
            { iri: 'urn:test:facet-parent', label: 'Facet Parent', typeLabel: 'Project', predicate: 'dcterms:isPartOf', predicateLabel: 'part of', direction: 'in' },
          ],
          { predicate: '*', label: 'Expand All', direction: 'all' }
        );
      }
    },
  };

  window.SemPKMCanvasMindmap = {
    createEphemeralNode: (state, opts) => {
      const node = {
        id: 'eph_' + (state.nodes.length + 1),
        storage: 'ephemeral',
        nodeType: (opts && opts.nodeType) || 'mindmap',
        title: (opts && opts.title) || 'New Idea',
        uri: '',
        x: opts ? opts.x : 0,
        y: opts ? opts.y : 0,
        markdown: (opts && opts.markdown) || '',
        parentId: (opts && opts.parentId) || null,
        collapsed: false,
        color: (opts && opts.color) || 'slate',
      };
      state.nodes.push(node);
      return node;
    },
    spawnChildBranch: (state, parent) => {
      const child = {
        id: 'eph_child_' + (state.nodes.length + 1),
        storage: 'ephemeral',
        nodeType: 'mindmap',
        title: 'Child Idea',
        uri: '',
        x: parent.x + 360,
        y: parent.y,
        markdown: '',
        parentId: parent.id,
        collapsed: false,
        color: 'slate',
      };
      parent.collapsed = false;
      state.nodes.push(child);
      state.edges.push({ id: 'mm|' + parent.id + '|' + child.id, source: parent.id, target: child.id, edgeKind: 'mindmap-branch', label: '' });
      return child;
    },
    spawnSiblingNode: (state, node) => {
      const sib = {
        id: 'eph_sib_' + (state.nodes.length + 1),
        storage: 'ephemeral',
        nodeType: 'mindmap',
        title: 'Sibling Idea',
        uri: '',
        x: node.x,
        y: node.y + 144,
        markdown: '',
        parentId: node.parentId || null,
        collapsed: false,
        color: 'slate',
      };
      state.nodes.push(sib);
      if (node.parentId) {
        state.edges.push({ id: 'mm|' + node.parentId + '|' + sib.id, source: node.parentId, target: sib.id, edgeKind: 'mindmap-branch', label: '' });
      }
      return sib;
    },
    toggleBranchCollapse: (state, nodeId) => {
      const n = state.nodes.find(x => x.id === nodeId);
      if (n) n.collapsed = !n.collapsed;
      return { collapsed: n ? n.collapsed : false, hiddenCount: 1 };
    },
    getHiddenNodeIds: (state) => {
      const hidden = new Set();
      const byId = Object.fromEntries(state.nodes.map(n => [n.id, n]));
      for (const n of state.nodes) {
        let pid = n.parentId;
        while (pid) {
          const p = byId[pid];
          if (!p) break;
          if (p.collapsed) { hidden.add(n.id); break; }
          pid = p.parentId;
        }
      }
      return hidden;
    },
    getDescendantCount: (state, nodeId) => state.nodes.filter(n => n.parentId === nodeId).length,
    autoTidyTree: (state) => {
      for (const n of state.nodes) {
        if (n.storage === 'ephemeral' && n.parentId) n.x = 480;
      }
    },
    openSlashPalette: (_state, sx, sy, wx, wy) => {
      slashCalls.push({ sx, sy, wx, wy });
    },
  };

  // Mount DOM including Stage 3 elements
  const host = createCanvasDom('');
  const vp = host.querySelector('.spatial-canvas-viewport');
  const mmDiv = document.createElement('div');
  mmDiv.className = 'spatial-minimap';
  vp.appendChild(mmDiv);
  const inst = window.SemPKMCanvas.mount(host);
  const rootEl = host.querySelector('#spatial-canvas-root');
  const layer = rootEl.querySelector('.spatial-canvas-layer');
  const framesLayer = rootEl.querySelector('.spatial-frames-layer');

  // 1. State round-trip: RDF + Ephemeral Mindmap + Sticky + Frame + edgeKind
  window.SemPKMCanvas.importState({
    nodes: [
      { id: 'urn:test:rdf1', title: 'RDF One', uri: 'urn:test:rdf1', x: 48, y: 48, shaclChips: [{ label: 'Status', value: 'Active' }] },
      { id: 'urn:test:rdf2', title: 'RDF Two', uri: 'urn:test:rdf2', x: 480, y: 48 },
      { id: 'eph_sticky', title: 'Quick Sticky', uri: '', x: 48, y: 312, storage: 'ephemeral', nodeType: 'sticky', color: 'amber', markdown: 'Sticky text', showProperties: true },
    ],
    edges: [
      { id: 'e-eph', source: 'eph_sticky', target: 'urn:test:rdf1', edgeKind: 'ephemeral-link', label: '' },
    ],
    frames: [
      { id: 'frame_push_1', title: 'Done Tasks', mode: 'push', x: 420, y: 260, width: 420, height: 300, assertConfig: { property: 'bpkm:status', value: 'Done' } },
    ],
  });

  const exported = window.SemPKMCanvas.exportState();
  const rdf2Export = exported.nodes.find(n => n.id === 'urn:test:rdf2');
  const stickyExport = exported.nodes.find(n => n.id === 'eph_sticky');

  // 2. Semantic zoom LOD tiers + framesLayer sync + minimap toggle
  window.SemPKMCanvas.setLodTier('macro');
  const lodAfterMacro = rootEl.getAttribute('data-lod');
  const scaleAfterMacro = inst.state.scale;
  const framesTransformSynced = framesLayer.style.transform === layer.style.transform;
  window.SemPKMCanvas.setLodTier('micro');
  const lodAfterMicro = rootEl.getAttribute('data-lod');
  window.SemPKMCanvas.toggleMinimap();
  const minimapHiddenAfterToggle = Boolean(mmDiv.hidden);
  window.SemPKMCanvas.toggleMinimap();

  // 3. Dual-state card DOM, 4 magnetic ports, SHACL chips, sticky class, 3D flip CTAs
  const rdf1El = rootEl.querySelector('.spatial-node[data-node-id="urn:test:rdf1"]');
  const stickyEl = rootEl.querySelector('.spatial-node[data-node-id="eph_sticky"]');
  const portCount = rdf1El.querySelectorAll('.spatial-port').length;
  const shaclChipCount = rdf1El.querySelectorAll('.spatial-shacl-chip').length;
  const stickyHasClasses = stickyEl.classList.contains('spatial-node-ephemeral') && stickyEl.classList.contains('spatial-node-sticky');

  // Flipped ephemeral sticky imported with showProperties: true must NOT call /api/canvas/properties?iri=
  const propertyCallsAfterEphemeralImport = propertyCalls.slice();
  const ephBackHasPromoteCta = stickyEl.querySelector('.spatial-node-promote-cta').style.display !== 'none';
  const ephBackHidesDemote = stickyEl.querySelector('.spatial-node-demote').style.display === 'none';
  window.SemPKMCanvas.flipNode('eph_sticky'); // flip back to front so Promote pill is clickable later

  // Flip RDF card -> Demote button visible
  window.SemPKMCanvas.flipNode('urn:test:rdf1');
  const rdfBackHasDemote = rdf1El.querySelector('.spatial-node-demote').style.display !== 'none';
  window.SemPKMCanvas.flipNode('urn:test:rdf1'); // flip back to front

  // 4. Double-click empty canvas -> creates ephemeral draft & opens inline edit; saving edits locally without body.set!
  vp.dispatchEvent({ type: 'dblclick', target: vp, clientX: 220, clientY: 520 });
  const createdDraftId = inst.state.editingNodeId;
  const createdDraftEl = rootEl.querySelector('.spatial-node[data-node-id="' + createdDraftId + '"]');
  const titleEditor = createdDraftEl.querySelector('.spatial-node-title-editor');
  const mdEditor = createdDraftEl.querySelector('.spatial-node-editor');
  titleEditor.value = 'Brainstorm Root';
  mdEditor.value = 'Local scratch note';
  await inst.saveInlineEdit(createdDraftId);
  const savedDraft = window.SemPKMCanvas.exportState().nodes.find(n => n.id === createdDraftId);

  // 5. Scoped Keyboard Shortcuts:
  // 5a. With RDF node selected -> Tab cycles selection (NOT child spawn), Enter expands 1-hop (NOT sibling spawn)
  inst.selectNode('urn:test:rdf1');
  const countBeforeRdfKeys = inst.state.nodes.length;
  document.dispatchEvent({ type: 'keydown', key: 'Tab', target: vp });
  const selectedAfterRdfTab = inst.state.selectedNodeId;
  inst.selectNode('urn:test:rdf1');
  document.dispatchEvent({ type: 'keydown', key: 'Enter', target: vp });
  await new Promise(r => setTimeout(r, 20));
  const countAfterRdfKeys = inst.state.nodes.length;

  // 5b. With Ephemeral Draft selected -> Tab spawns child branch, Enter spawns sibling!
  inst.selectNode(createdDraftId);
  document.dispatchEvent({ type: 'keydown', key: 'Tab', target: vp });
  const childId = inst.state.selectedNodeId;
  inst.cancelInlineEdit(childId);
  document.dispatchEvent({ type: 'keydown', key: 'Enter', target: vp });
  const siblingId = inst.state.selectedNodeId;
  inst.cancelInlineEdit(siblingId);

  const mindmapEdgeCount = vp.querySelectorAll('.spatial-edge-mindmap').length;

  // Collapse branch via .spatial-branch-toggle -> hides children & edges
  const rootDraftEl = rootEl.querySelector('.spatial-node[data-node-id="' + createdDraftId + '"]');
  const branchBtn = rootDraftEl.querySelector('.spatial-branch-toggle');
  const branchBtnLabelOpen = branchBtn.textContent;
  layer.dispatchEvent({ type: 'click', target: branchBtn });
  const childHiddenAfterCollapse = rootEl.querySelector('.spatial-node[data-node-id="' + childId + '"]').classList.contains('is-branch-hidden');
  const mindmapEdgeCountCollapsed = vp.querySelectorAll('.spatial-edge-mindmap').length;
  layer.dispatchEvent({ type: 'click', target: branchBtn }); // re-expand

  // 5c. Typing `/` opens Slash Palette
  document.dispatchEvent({ type: 'keydown', key: '/', target: vp });

  // 6. Magnetic Port Drag-to-Connect (RDF -> RDF opens Predicate Picker; Draft -> RDF adds ephemeral-link)
  // Reset zoom to 1 for exact world=client math
  inst.state.scale = 1;
  inst.state.translateX = 0;
  inst.state.translateY = 0;
  global.__SemPKMCanvasModules.viewport.applyTransform(inst.state);

  const rdf1RightPort = rdf1El.querySelector('.spatial-port[data-port="right"]');
  vp.dispatchEvent({ type: 'pointerdown', target: rdf1RightPort, clientX: 308, clientY: 118 });
  window.dispatchEvent({ type: 'pointermove', target: vp, clientX: 520, clientY: 90 });
  const previewWireVisible = Boolean(vp.querySelector('.spatial-edge-preview'));
  window.dispatchEvent({ type: 'pointerup', target: vp, clientX: 520, clientY: 90 });
  const previewWireCleared = !vp.querySelector('.spatial-edge-preview');

  // 7. Multi-Select Marquee (Shift+drag) & Group Drag
  vp.dispatchEvent({ type: 'pointerdown', target: vp, shiftKey: true, clientX: 20, clientY: 20 });
  window.dispatchEvent({ type: 'pointermove', target: vp, shiftKey: true, clientX: 760, clientY: 220 });
  window.dispatchEvent({ type: 'pointerup', target: vp, shiftKey: true, clientX: 760, clientY: 220 });
  const marqueeSelectedCount = inst.state.selectedNodeIds.size;

  // Drag rdf1 by (+48, +24) -> moves both rdf1 and rdf2 together!
  const rdf2BeforeX = inst.state.nodes.find(n => n.id === 'urn:test:rdf2').x;
  vp.dispatchEvent({ type: 'pointerdown', target: rdf1El, clientX: 100, clientY: 100 });
  window.dispatchEvent({ type: 'pointermove', target: vp, clientX: 148, clientY: 124 });
  window.dispatchEvent({ type: 'pointerup', target: vp, clientX: 148, clientY: 124 });
  const rdf2AfterGroupDragX = inst.state.nodes.find(n => n.id === 'urn:test:rdf2').x;

  // 8. Drag single card into Push Frame -> triggers highlightDropTarget & handleDropIntoFrame
  inst.state.selectedNodeIds.clear();
  const stickyElNow = rootEl.querySelector('.spatial-node[data-node-id="eph_sticky"]');
  vp.dispatchEvent({ type: 'pointerdown', target: stickyElNow, clientX: 80, clientY: 340 });
  window.dispatchEvent({ type: 'pointermove', target: vp, clientX: 540, clientY: 380 });
  window.dispatchEvent({ type: 'pointerup', target: vp, clientX: 540, clientY: 380 });

  // 9. Card Action Buttons: Promote, Demote, Faceted Expand, Create Frame
  layer.dispatchEvent({ type: 'click', target: stickyElNow.querySelector('.spatial-node-promote') });
  layer.dispatchEvent({ type: 'click', target: rdf1El.querySelector('.spatial-node-demote') });
  layer.dispatchEvent({ type: 'click', target: rdf1El.querySelector('.spatial-node-expand-facets') });
  window.SemPKMCanvas.openCreateFramePopover();

  const facetExpandedNode = window.SemPKMCanvas.exportState().nodes.find(n => n.id === 'urn:test:facet-child');
  const facetOutEdge = inst.state.edges.find(e => e.target === 'urn:test:facet-child');
  const facetInEdge = inst.state.edges.find(e => e.source === 'urn:test:facet-parent' && e.target === 'urn:test:rdf1');

  // 10. destroy() dismisses active document.body canvas popover cleanly
  let activePopoverDismissed = false;
  window.__sempkmActiveCanvasPopover = { el: document.createElement('div'), close: () => { activePopoverDismissed = true; } };
  inst.destroy();

  console.log(JSON.stringify({
    frameCountExported: (exported.frames || []).length,
    rdf2PlainOmissions: {
      hasStorage: 'storage' in rdf2Export,
      hasNodeType: 'nodeType' in rdf2Export,
      hasParentId: 'parentId' in rdf2Export,
      hasColor: 'color' in rdf2Export,
      hasChips: 'shaclChips' in rdf2Export,
    },
    stickyExport: { storage: stickyExport.storage, nodeType: stickyExport.nodeType, color: stickyExport.color },
    lodAfterMacro,
    scaleAfterMacro,
    framesTransformSynced,
    lodAfterMicro,
    minimapHiddenAfterToggle,
    lodCalls,
    portCount,
    shaclChipCount,
    stickyHasClasses,
    ephBackHasPromoteCta,
    ephBackHidesDemote,
    rdfBackHasDemote,
    savedDraftTitle: savedDraft && savedDraft.title,
    savedDraftMarkdown: savedDraft && savedDraft.markdown,
    commandCallsCount: commandCalls.length,
    countBeforeRdfKeys,
    countAfterRdfKeys,
    selectedAfterRdfTabChanged: selectedAfterRdfTab !== 'urn:test:rdf1',
    subgraphCallsCount: subgraphCalls.length,
    mindmapEdgeCount,
    branchBtnLabelOpen,
    childHiddenAfterCollapse,
    mindmapEdgeCountCollapsed,
    slashCallsCount: slashCalls.length,
    previewWireVisible,
    previewWireCleared,
    predicatePickerCalls: promoteCalls.predicatePicker,
    marqueeSelectedCount,
    groupDragDeltaX: rdf2AfterGroupDragX - rdf2BeforeX,
    frameDropHandled: frameCalls.dropHandled,
    frameHighlightHit: frameCalls.highlight.includes('frame_push_1'),
    promoteCalls,
    frameOpenCreate: frameCalls.openCreate,
    facetExpandedExists: Boolean(facetExpandedNode),
    facetOutEdge: facetOutEdge ? { predicate: facetOutEdge.predicate, label: facetOutEdge.label } : null,
    facetInEdge: facetInEdge ? { predicate: facetInEdge.predicate, label: facetInEdge.label } : null,
    propertyCallsAfterEphemeralImport,
    activePopoverDismissed,
  }));
})();
"""
    res = _run_node(script)
    assert res["frameCountExported"] == 1
    assert res["rdf2PlainOmissions"] == {
        "hasStorage": False,
        "hasNodeType": False,
        "hasParentId": False,
        "hasColor": False,
        "hasChips": False,
    }
    assert res["stickyExport"] == {"storage": "ephemeral", "nodeType": "sticky", "color": "amber"}
    assert res["lodAfterMacro"] == "macro"
    assert abs(res["scaleAfterMacro"] - 0.42) < 0.01
    assert res["framesTransformSynced"] is True
    assert res["lodAfterMicro"] == "micro"
    assert res["minimapHiddenAfterToggle"] is True
    assert res["lodCalls"]["updateLod"] >= 2
    assert res["lodCalls"]["renderMinimap"] >= 2
    assert res["portCount"] == 4
    assert res["shaclChipCount"] == 1
    assert res["stickyHasClasses"] is True
    assert res["ephBackHasPromoteCta"] is True
    assert res["ephBackHidesDemote"] is True
    assert res["rdfBackHasDemote"] is True
    assert res["savedDraftTitle"] == "Brainstorm Root"
    assert res["savedDraftMarkdown"] == "Local scratch note"
    assert res["commandCallsCount"] == 0  # Ephemeral save does NOT call body.set
    assert res["countAfterRdfKeys"] == res["countBeforeRdfKeys"]
    assert res["selectedAfterRdfTabChanged"] is True
    assert res["subgraphCallsCount"] == 1  # Enter on RDF node still expands 1-hop
    assert res["mindmapEdgeCount"] == 2  # Tab child + Enter sibling
    assert "(2" in res["branchBtnLabelOpen"]
    assert res["childHiddenAfterCollapse"] is True
    assert res["mindmapEdgeCountCollapsed"] == 0
    assert res["slashCallsCount"] == 1
    assert res["previewWireVisible"] is True
    assert res["previewWireCleared"] is True
    assert res["predicatePickerCalls"] == 1
    assert res["marqueeSelectedCount"] >= 2
    assert res["groupDragDeltaX"] == 48
    assert res["frameHighlightHit"] is True
    assert any(d["frameId"] == "frame_push_1" and d["nodeId"] == "eph_sticky" for d in res["frameDropHandled"])
    assert res["promoteCalls"]["promote"] == 1
    assert res["promoteCalls"]["demote"] == 1
    assert res["promoteCalls"]["facetExpand"] == 1
    assert res["frameOpenCreate"] == 1
    assert res["facetExpandedExists"] is True
    assert res["facetOutEdge"] == {"predicate": "dcterms:references", "label": "references"}
    assert res["facetInEdge"] == {"predicate": "dcterms:isPartOf", "label": "part of"}
    assert res["propertyCallsAfterEphemeralImport"] == []
    assert res["activePopoverDismissed"] is True


def test_runtime_stage3_live_bugfix_regressions() -> None:
    """Regression suite for all 4 live Stage 3 canvas bugs:
    1. Incident SVG edges re-anchor on 3D card flip (settle + properties + ResizeObserver)
    2. Right-hand Details pane resets to empty on delete, draft select, and canvas deselect
    3. Embed Picker mounts on document.body (position: fixed, clamped), spawns & cleans up on destroy
    4. (+) Faceted Expand deduplicates existing targets by normalized id/uri and sweeps stray ghost DOM nodes
    """
    script = DOM_HARNESS_JS + r"""
(async () => {
  // Instrument ResizeObserver in Node VM to verify observe / callback / disconnect
  const roInstances = [];
  global.ResizeObserver = class MockResizeObserver {
    constructor(cb) {
      this._cb = cb;
      this.observed = [];
      this.unobserved = [];
      this.disconnected = false;
      roInstances.push(this);
    }
    observe(el) { this.observed.push(el); }
    unobserve(el) { this.unobserved.push(el); }
    disconnect() { this.disconnected = true; }
    trigger(el) { this._cb([{ target: el }]); }
  };
  window.ResizeObserver = global.ResizeObserver;

  const loadedModules = [];
  const mods = [
    'canvas-state.js', 'canvas-viewport.js', 'canvas-edges.js',
    'canvas-nodes.js', 'canvas-embeds.js', 'canvas-lod.js',
    'canvas-frames.js', 'canvas-mindmap.js', 'canvas-promote.js',
    'canvas-engine.js',
  ];
  for (const m of mods) {
    require('./frontend/static/js/canvas/' + m);
    loadedModules.push(m);
  }
  require('./frontend/static/js/canvas.js');

  global.apiFetch = async (url) => {
    if (url.startsWith('/api/canvas/properties')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          type_label: 'Note',
          properties: [
            { name: 'Status', values: ['Active'], source: 'asserted' },
            { name: 'Tags', values: ['#canvas', '#rdf'], source: 'asserted' },
          ],
        }),
      };
    }
    if (url.startsWith('/api/canvas/expand-facets')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          iri: 'urn:obj:alpha',
          total: 2,
          facets: [
            {
              predicate: 'dcterms:references',
              label: 'References',
              direction: 'out',
              count: 2,
              items: [
                // Already on canvas (with angle-bracket formatting & id/uri mismatch!)
                { iri: '<urn:obj:beta>', label: 'Beta', typeLabel: 'Note' },
                // Brand new neighbor
                { iri: 'urn:obj:gamma', label: 'Gamma', typeLabel: 'Note' },
              ],
            },
          ],
        }),
      };
    }
    if (url === '/browser/views/available') {
      return {
        ok: true,
        status: 200,
        json: async () => [
          { spec_iri: 'urn:view:notes', label: 'Notes Table', renderer_type: 'table', target_class: 'urn:bpkm:Note' },
        ],
      };
    }
    if (url === '/api/dashboard') {
      return {
        ok: true,
        status: 200,
        json: async () => [{ id: 'dash-1', name: 'Workspace Overview' }],
      };
    }
    if (url === '/api/sparql/saved') {
      return {
        ok: true,
        status: 200,
        json: async () => [{ id: 'q-1', name: 'All Notes' }],
      };
    }
    if (url.startsWith('/api/canvas/body')) {
      return { ok: true, status: 200, json: async () => ({ body: 'Sample markdown' }) };
    }
    return {
      ok: true,
      status: 200,
      json: async () => ({ sessions: [], active_session_id: null, document: { nodes: [], edges: [] } }),
    };
  };

  const tabEvents = [];
  document.addEventListener('sempkm:tab-activated', (e) => tabEvents.push(e.detail));

  const host = createCanvasDom('');
  const inst = window.SemPKMCanvas.mount(host);
  const vp = host.querySelector('.spatial-canvas-viewport');
  const layer = host.querySelector('.spatial-canvas-layer');

  // Seed 2 connected nodes (node beta has custom id != uri to test strict IRI dedup!)
  inst.importState({
    nodes: [
      { id: 'urn:obj:alpha', uri: 'urn:obj:alpha', title: 'Alpha', x: 0, y: 0 },
      { id: 'legacy-beta-id', uri: 'urn:obj:beta', title: 'Beta', x: 400, y: 0 },
    ],
    edges: [
      { id: 'e1', source: 'urn:obj:alpha', target: 'legacy-beta-id', label: 'links' },
    ],
  });

  // ── BUG 1: Flip card front -> back -> front + ResizeObserver edge re-anchor ──
  const alphaEl = layer.querySelector('.spatial-node[data-node-id="urn:obj:alpha"]');
  alphaEl.offsetWidth = 260;
  alphaEl.offsetHeight = 120;
  const betaEl = layer.querySelector('.spatial-node[data-node-id="legacy-beta-id"]');
  betaEl.offsetWidth = 260;
  betaEl.offsetHeight = 120;

  // Initial edge render at height=120 -> y1 should be 60
  inst.state.svgLinesG.innerHTML = '';
  window.__SemPKMCanvasModules.edges.renderEdges(inst.state, { state: window.__SemPKMCanvasModules.state });
  const initialLineY1 = (inst.state.svgLinesG.innerHTML.match(/y1="(\d+)"/) || [])[1];

  // Flip alpha to back -> card grows tall (340px) when properties render & settle
  inst.flipNode('urn:obj:alpha');
  alphaEl.offsetHeight = 340;
  await new Promise(r => setTimeout(r, 30)); // allow fetchNodeProperties + rAF edge update
  const backLineY1 = (inst.state.svgLinesG.innerHTML.match(/y1="(\d+)"/) || [])[1];

  // Flip alpha back to front -> card stays 340px during CSS transition, then snaps to 120px on transitionend!
  inst.flipNode('urn:obj:alpha');
  const innerEl = alphaEl.querySelector('.card-flip-inner');
  alphaEl.offsetHeight = 120;
  innerEl.dispatchEvent({ type: 'transitionend', target: innerEl, propertyName: 'transform' });
  await new Promise(r => setTimeout(r, 25)); // allow rAF edge update after finishFlip
  const frontAfterSettleY1 = (inst.state.svgLinesG.innerHTML.match(/y1="(\d+)"/) || [])[1];

  // ResizeObserver callback also re-anchors edges when height changes asynchronously
  alphaEl.offsetHeight = 220;
  const ro = roInstances[0];
  const roObservedCount = ro ? ro.observed.length : 0;
  if (ro) ro.trigger(alphaEl);
  await new Promise(r => setTimeout(r, 25));
  const afterResizeObserverY1 = (inst.state.svgLinesG.innerHTML.match(/y1="(\d+)"/) || [])[1];

  // ── BUG 2: Right-hand Details pane clears on delete, draft select, and background click ──
  window.SemPKM._refreshedRightPane.length = 0;
  tabEvents.length = 0;

  // Select RDF card -> populates right pane
  inst.selectNode('urn:obj:alpha');
  const afterSelectRdf = {
    lastRefresh: window.SemPKM._refreshedRightPane[window.SemPKM._refreshedRightPane.length - 1],
    lastTab: tabEvents[tabEvents.length - 1],
  };

  // Create & select ephemeral draft -> clears right pane (does NOT leave stale RDF object)
  const draft = inst.createDraft({ title: 'Scratch', enterEdit: false });
  const afterSelectDraft = {
    lastRefresh: window.SemPKM._refreshedRightPane[window.SemPKM._refreshedRightPane.length - 1],
    lastTab: tabEvents[tabEvents.length - 1],
  };

  // Re-select RDF card, then delete it -> clears right pane cleanly
  inst.selectNode('urn:obj:alpha');
  const beforeDeleteLen = window.SemPKM._refreshedRightPane.length;
  inst.removeNode('urn:obj:alpha');
  const afterDeleteSelectedRdf = {
    refreshCountDelta: window.SemPKM._refreshedRightPane.length - beforeDeleteLen,
    lastRefresh: window.SemPKM._refreshedRightPane[window.SemPKM._refreshedRightPane.length - 1],
    lastTab: tabEvents[tabEvents.length - 1],
  };

  // Re-add alpha and test empty canvas click deselect -> clears right pane
  inst.importState({
    nodes: [
      { id: 'urn:obj:alpha', uri: 'urn:obj:alpha', title: 'Alpha', x: 0, y: 0 },
      { id: 'legacy-beta-id', uri: 'urn:obj:beta', title: 'Beta', x: 400, y: 0 },
    ],
    edges: [],
  });
  inst.selectNode('urn:obj:alpha');
  vp.dispatchEvent({ type: 'pointerdown', target: vp, clientX: 600, clientY: 500 });
  window.dispatchEvent({ type: 'pointerup', target: vp, clientX: 600, clientY: 500 });
  const afterEmptyCanvasClick = {
    selectedNodeId: inst.state.selectedNodeId,
    lastRefresh: window.SemPKM._refreshedRightPane[window.SemPKM._refreshedRightPane.length - 1],
    lastTab: tabEvents[tabEvents.length - 1],
  };

  // ── BUG 3: Embed Picker mounts on document.body (position: fixed) & spawns/deletes embed ──
  const embedBtn = host.querySelector('.canvas-embed-picker-btn');
  embedBtn.getBoundingClientRect = () => ({ left: 980, right: 1060, top: 44, bottom: 70, width: 80, height: 26 });
  window.SemPKMCanvas.openEmbedPicker(embedBtn);
  await new Promise(r => setTimeout(r, 20));
  const pickerEl = document.body.querySelector('.canvas-embed-picker');
  const pickerMountedOnBody = Boolean(pickerEl && pickerEl.parentNode === document.body);
  const pickerPositionFixed = Boolean(pickerEl && pickerEl.style.position === 'fixed');
  const pickerViewItems = pickerEl ? pickerEl.querySelectorAll('.canvas-embed-picker-item').length : 0;

  // Switch to Dashboards tab
  const dashTab = pickerEl && pickerEl.querySelector('button[data-tab="dashboards"]');
  if (dashTab) pickerEl.querySelector('.canvas-embed-picker-tabs').dispatchEvent({ type: 'click', target: dashTab });
  await new Promise(r => setTimeout(r, 20));
  const pickerDashItems = pickerEl ? pickerEl.querySelectorAll('.canvas-embed-picker-item').length : 0;

  // Click dashboard item -> spawns embed node
  const firstDashItem = pickerEl && pickerEl.querySelector('.canvas-embed-picker-item');
  if (firstDashItem) pickerEl.querySelector('.canvas-embed-picker-body').dispatchEvent({ type: 'click', target: firstDashItem });
  const spawnedEmbed = inst.state.nodes.find(n => n.nodeType === 'embed');
  const embedRemoved = spawnedEmbed ? inst.removeNode(spawnedEmbed.id) : false;
  const remainingEmbeds = inst.state.nodes.filter(n => n.nodeType === 'embed').length;

  // ── BUG 4: (+) Faceted Expand deduplicates existing target & sweeps stray ghost DOM nodes ──
  const alphaCardNow = layer.querySelector('.spatial-node[data-node-id="urn:obj:alpha"]');
  const facetBtn = alphaCardNow.querySelector('.spatial-node-expand-facets');
  layer.dispatchEvent({ type: 'click', target: facetBtn });
  await new Promise(r => setTimeout(r, 25));

  const facetPopover = document.body.querySelector('.spatial-facets-popover');
  const firstFacetRow = facetPopover && facetPopover.querySelector('.spatial-popover-item[data-facet-idx="0"]');
  if (firstFacetRow) {
    facetPopover.querySelector('.spatial-popover-list').dispatchEvent({ type: 'click', target: firstFacetRow });
  }
  await new Promise(r => setTimeout(r, 20));

  const nodeIdsAfterExpand = inst.state.nodes.map(n => n.id);
  const betaEdgeConnectedToExisting = inst.state.edges.some(
    e => e.source === 'urn:obj:alpha' && e.target === 'legacy-beta-id' && e.predicate === 'dcterms:references'
  );
  const betaDomEl = layer.querySelector('.spatial-node[data-node-id="legacy-beta-id"]');
  const betaPulsed = Boolean(betaDomEl && betaDomEl.classList.contains('is-node-highlight'));

  // Simulate an orphaned duplicate DOM card (ghost) for legacy-beta-id and verify removeNode clears ALL of them!
  const strayGhost = document.createElement('article');
  strayGhost.className = 'spatial-node';
  strayGhost.dataset.nodeId = 'legacy-beta-id';
  layer.appendChild(strayGhost);
  const domCountWithGhost = layer.querySelectorAll('.spatial-node[data-node-id="legacy-beta-id"]').length;

  // Delete every node and verify 0 stuck ghost nodes remain!
  const idsToDelete = inst.state.nodes.map(n => n.id);
  idsToDelete.forEach(id => inst.removeNode(id));
  const domCountAfterDeleteAll = layer.querySelectorAll('.spatial-node').length;
  const stateCountAfterDeleteAll = inst.state.nodes.length;

  // Destroy cleans up ResizeObserver AND removes body-mounted Embed Picker
  inst.destroy();
  const roDisconnectedAfterDestroy = Boolean(ro && ro.disconnected);
  const pickerRemovedAfterDestroy = !document.body.querySelector('.canvas-embed-picker');

  console.log(JSON.stringify({
    initialLineY1,
    backLineY1,
    frontAfterSettleY1,
    afterResizeObserverY1,
    roObservedCount,
    roDisconnectedAfterDestroy,
    afterSelectRdf,
    afterSelectDraft,
    afterDeleteSelectedRdf,
    afterEmptyCanvasClick,
    pickerMountedOnBody,
    pickerPositionFixed,
    pickerViewItems,
    pickerDashItems,
    spawnedEmbedExists: Boolean(spawnedEmbed),
    embedRemoved,
    remainingEmbeds,
    pickerRemovedAfterDestroy,
    nodeIdsAfterExpand,
    betaEdgeConnectedToExisting,
    betaPulsed,
    domCountWithGhost,
    domCountAfterDeleteAll,
    stateCountAfterDeleteAll,
  }));
})();
"""
    res = _run_node(script)
    # Bug 1 assertions: edges track height changes across flip, transitionend settle, and ResizeObserver
    # alpha(0,0,260xH) -> beta(400,0,260x120): right-edge intersection y1 = cy_a + (60 - cy_a) * (130 / 400)
    # H=120 -> cy_a=60 -> y1=60; H=340 -> cy_a=170 -> y1=134; H=220 -> cy_a=110 -> y1=94
    assert res["initialLineY1"] == "60"
    assert res["backLineY1"] == "134"
    assert res["frontAfterSettleY1"] == "60"
    assert res["afterResizeObserverY1"] == "94"
    assert res["roObservedCount"] >= 2
    assert res["roDisconnectedAfterDestroy"] is True

    # Bug 2 assertions: right pane populates on RDF select and resets on draft select, delete, & deselect
    assert res["afterSelectRdf"]["lastRefresh"] == "urn:obj:alpha"
    assert res["afterSelectRdf"]["lastTab"]["isObjectTab"] is True
    assert res["afterSelectDraft"]["lastRefresh"] is None
    assert res["afterSelectDraft"]["lastTab"]["isObjectTab"] is False
    assert res["afterDeleteSelectedRdf"]["refreshCountDelta"] >= 1
    assert res["afterDeleteSelectedRdf"]["lastRefresh"] is None
    assert res["afterDeleteSelectedRdf"]["lastTab"]["isObjectTab"] is False
    assert res["afterEmptyCanvasClick"]["selectedNodeId"] is None
    assert res["afterEmptyCanvasClick"]["lastRefresh"] is None
    assert res["afterEmptyCanvasClick"]["lastTab"]["isObjectTab"] is False

    # Bug 3 assertions: Embed Picker mounts unclipped on document.body, spawns & deletes embeds, cleans up
    assert res["pickerMountedOnBody"] is True
    assert res["pickerPositionFixed"] is True
    assert res["pickerViewItems"] == 1
    assert res["pickerDashItems"] == 1
    assert res["spawnedEmbedExists"] is True
    assert res["embedRemoved"] is True
    assert res["remainingEmbeds"] == 0
    assert res["pickerRemovedAfterDestroy"] is True

    # Bug 4 assertions: (+) Faceted Expand deduplicates existing node by normalized IRI & 0 ghost cards
    assert res["nodeIdsAfterExpand"] == ["urn:obj:alpha", "legacy-beta-id", "urn:obj:gamma"]
    assert res["betaEdgeConnectedToExisting"] is True
    assert res["betaPulsed"] is True
    assert res["domCountWithGhost"] == 2
    assert res["domCountAfterDeleteAll"] == 0
    assert res["stateCountAfterDeleteAll"] == 0


def test_expand_and_hydrate_immediate_type_color_and_in_place_dom_update() -> None:
    """Regression test:
    1. (+) Faceted Expand immediately colors newly added nodes AND backfills existing uncolored DOM cards in-place.
    2. (+) / (+) Subgraph expand + async hydrateNodesMeta updates existing DOM cards' --node-type-color,
       --type-color, .has-type-accent, type badge, and Lucide icon using scoped { root: iconWrap }.
    3. Removing/collapsing a node clears nodeMetaRequested so re-expanding re-hydrates cleanly.
    """
    script = DOM_HARNESS_JS + r"""
(async () => {
  const mods = [
    'canvas-state.js', 'canvas-viewport.js', 'canvas-edges.js',
    'canvas-nodes.js', 'canvas-embeds.js', 'canvas-lod.js',
    'canvas-frames.js', 'canvas-mindmap.js', 'canvas-promote.js',
    'canvas-engine.js',
  ];
  for (const m of mods) {
    require('./frontend/static/js/canvas/' + m);
  }
  require('./frontend/static/js/canvas.js');

  const lucideCalls = [];
  window.lucide = {
    createIcons(opts) {
      lucideCalls.push(opts);
    },
  };

  let nodesMetaCalls = 0;
  let subgraphCalls = 0;
  global.apiFetch = async (url, opts) => {
    if (url.startsWith('/api/canvas/expand-facets')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          iri: 'urn:obj:carol',
          total: 2,
          facets: [
            {
              predicate: 'urn:bpkm:organizer',
              label: 'Organizer',
              direction: 'in',
              count: 2,
              items: [
                {
                  iri: 'urn:obj:event-1',
                  label: 'Weekly Design Review',
                  typeIri: 'urn:bpkm:Event',
                  typeLabel: 'Event',
                  typeIcon: 'calendar',
                  typeColor: '#8b5cf6',
                },
                {
                  iri: 'urn:obj:existing-task',
                  label: 'Review PR #42',
                  typeIri: 'urn:bpkm:Task',
                  typeLabel: 'Task',
                  typeIcon: 'check-square',
                  typeColor: '#10b981',
                },
              ],
            },
          ],
        }),
      };
    }
    if (url.startsWith('/api/canvas/subgraph')) {
      subgraphCalls++;
      return {
        ok: true,
        status: 200,
        json: async () => ({
          root_uri: 'urn:obj:carol',
          depth: 1,
          nodes: [
            {
              id: 'urn:obj:carol',
              label: 'Carol Singh',
              typeIri: 'urn:bpkm:Person',
              typeLabel: 'Person',
              typeIcon: 'user',
              typeColor: '#e11d48',
            },
            {
              id: 'urn:obj:project-1',
              label: 'Knowledge Garden',
              typeIri: 'urn:bpkm:Project',
              typeLabel: 'Project',
              typeIcon: 'folder-kanban',
              typeColor: '#4f46e5',
            },
            {
              id: 'urn:obj:late-hydrated',
              label: 'Late Hydrated Note',
              // Deliberately omit typeColor to test async hydrateNodesMeta in-place update!
            },
          ],
          edges: [
            { source: 'urn:obj:carol', target: 'urn:obj:project-1', predicate: 'urn:bpkm:participatesIn', predicate_label: 'Projects' },
            { source: 'urn:obj:carol', target: 'urn:obj:late-hydrated', predicate: 'urn:bpkm:related', predicate_label: 'Related' },
          ],
        }),
      };
    }
    if (url === '/api/canvas/nodes-meta') {
      nodesMetaCalls++;
      const parsed = opts && opts.body ? JSON.parse(opts.body) : { iris: [] };
      const nodes = {};
      (parsed.iris || []).forEach((iri) => {
        if (iri === 'urn:obj:late-hydrated') {
          nodes[iri] = {
            iri,
            typeIri: 'urn:bpkm:Note',
            typeLabel: 'Note',
            typeIcon: 'file-text',
            typeColor: '#0d9488',
          };
        }
      });
      return { ok: true, status: 200, json: async () => ({ nodes }) };
    }
    if (url.startsWith('/api/canvas/body')) {
      return { ok: true, status: 200, json: async () => ({ body: '' }) };
    }
    return { ok: true, status: 200, json: async () => ({ sessions: [], active_session_id: null, document: { nodes: [], edges: [] } }) };
  };

  const host = createCanvasDom('');
  const inst = window.SemPKMCanvas.mount(host);
  const layer = host.querySelector('.spatial-canvas-layer');

  // Seed Carol (colored) and an existing Task card WITHOUT metadata yet
  inst.importState({
    nodes: [
      { id: 'urn:obj:carol', uri: 'urn:obj:carol', title: 'Carol Singh', x: 0, y: 0, typeIri: 'urn:bpkm:Person', typeLabel: 'Person', typeIcon: 'user', typeColor: '#e11d48' },
      { id: 'urn:obj:existing-task', uri: 'urn:obj:existing-task', title: 'Review PR #42', x: 320, y: 0 },
    ],
    edges: [],
  });

  const existingTaskElBefore = layer.querySelector('.spatial-node[data-node-id="urn:obj:existing-task"]');
  const existingTaskColorBefore = existingTaskElBefore.style.getPropertyValue('--node-type-color');
  const existingTaskHasAccentBefore = existingTaskElBefore.classList.contains('has-type-accent');

  // 1. Trigger (+) Faceted Expand on Carol -> select first facet
  const carolEl = layer.querySelector('.spatial-node[data-node-id="urn:obj:carol"]');
  layer.dispatchEvent({ type: 'click', target: carolEl.querySelector('.spatial-node-expand-facets') });
  await new Promise(r => setTimeout(r, 25));

  const popover = document.body.querySelector('.spatial-facets-popover');
  const firstRow = popover && popover.querySelector('.spatial-popover-item[data-facet-idx="0"]');
  popover.querySelector('.spatial-popover-list').dispatchEvent({ type: 'click', target: firstRow });

  // IMMEDIATELY after synchronous onExpandItems (zero page refresh, zero async wait):
  const eventEl = layer.querySelector('.spatial-node[data-node-id="urn:obj:event-1"]');
  const eventImmediate = {
    nodeTypeColor: eventEl ? eventEl.style.getPropertyValue('--node-type-color') : '',
    typeColorVar: eventEl ? eventEl.style.getPropertyValue('--type-color') : '',
    hasAccent: Boolean(eventEl && eventEl.classList.contains('has-type-accent')),
    badgeText: eventEl ? eventEl.querySelector('.spatial-node-type-badge').textContent : '',
    iconName: eventEl ? eventEl.querySelector('.spatial-node-type-icon').getAttribute('data-icon-name') : '',
  };
  const existingTaskAfter = {
    sameDomNode: layer.querySelector('.spatial-node[data-node-id="urn:obj:existing-task"]') === existingTaskElBefore,
    nodeTypeColor: existingTaskElBefore.style.getPropertyValue('--node-type-color'),
    typeColorVar: existingTaskElBefore.style.getPropertyValue('--type-color'),
    hasAccent: existingTaskElBefore.classList.contains('has-type-accent'),
    badgeText: existingTaskElBefore.querySelector('.spatial-node-type-badge').textContent,
    iconName: existingTaskElBefore.querySelector('.spatial-node-type-icon').getAttribute('data-icon-name'),
  };

  // 2. Trigger (+) Subgraph Expand on Carol -> immediate Project color + async hydrateNodesMeta in-place update!
  layer.dispatchEvent({ type: 'click', target: carolEl.querySelector('.spatial-node-expand') });
  await new Promise(r => setTimeout(r, 40));

  const projectEl = layer.querySelector('.spatial-node[data-node-id="urn:obj:project-1"]');
  const lateEl = layer.querySelector('.spatial-node[data-node-id="urn:obj:late-hydrated"]');
  const projectResult = {
    nodeTypeColor: projectEl ? projectEl.style.getPropertyValue('--node-type-color') : '',
    hasAccent: Boolean(projectEl && projectEl.classList.contains('has-type-accent')),
    badgeText: projectEl ? projectEl.querySelector('.spatial-node-type-badge').textContent : '',
    iconName: projectEl ? projectEl.querySelector('.spatial-node-type-icon').getAttribute('data-icon-name') : '',
  };
  const lateHydratedResult = {
    nodeTypeColor: lateEl ? lateEl.style.getPropertyValue('--node-type-color') : '',
    typeColorVar: lateEl ? lateEl.style.getPropertyValue('--type-color') : '',
    hasAccent: Boolean(lateEl && lateEl.classList.contains('has-type-accent')),
    badgeText: lateEl ? lateEl.querySelector('.spatial-node-type-badge').textContent : '',
    iconName: lateEl ? lateEl.querySelector('.spatial-node-type-icon').getAttribute('data-icon-name') : '',
  };

  // 3. Collapse via (+) toggle, then re-expand: nodeMetaRequested must have been cleared so late-hydrated re-colors!
  const nodesMetaBeforeReexpand = nodesMetaCalls;
  layer.dispatchEvent({ type: 'click', target: carolEl.querySelector('.spatial-node-expand') }); // collapse
  const lateMetaCleared = !inst.state.nodeMetaRequested['urn:obj:late-hydrated'];
  layer.dispatchEvent({ type: 'click', target: carolEl.querySelector('.spatial-node-expand') }); // re-expand
  await new Promise(r => setTimeout(r, 40));
  const lateReexpandedEl = layer.querySelector('.spatial-node[data-node-id="urn:obj:late-hydrated"]');
  const lateReexpandedColor = lateReexpandedEl ? lateReexpandedEl.style.getPropertyValue('--node-type-color') : '';
  const nodesMetaIncrementedOnReexpand = nodesMetaCalls > nodesMetaBeforeReexpand;

  // Verify scoped lucide.createIcons({ root: ... }) was called (never legacy { nodes: ... })
  const allLucideUseRoot = lucideCalls.length > 0 && lucideCalls.every(c => c && c.root && !c.nodes);

  inst.destroy();
  console.log(JSON.stringify({
    existingTaskColorBefore,
    existingTaskHasAccentBefore,
    eventImmediate,
    existingTaskAfter,
    projectResult,
    lateHydratedResult,
    lateMetaCleared,
    lateReexpandedColor,
    nodesMetaIncrementedOnReexpand,
    allLucideUseRoot,
    subgraphCalls,
  }));
})();
"""
    res = _run_node(script)
    assert res["existingTaskColorBefore"] == ""
    assert res["existingTaskHasAccentBefore"] is False
    # New node from (+) Faceted Expand is immediately colored purple with Event badge & calendar icon
    assert res["eventImmediate"]["nodeTypeColor"] == "#8b5cf6"
    assert res["eventImmediate"]["typeColorVar"] == "#8b5cf6"
    assert res["eventImmediate"]["hasAccent"] is True
    assert res["eventImmediate"]["badgeText"] == "Event"
    assert res["eventImmediate"]["iconName"] == "calendar"
    # Existing uncolored DOM card was updated in-place to green Task without DOM replacement
    assert res["existingTaskAfter"]["sameDomNode"] is True
    assert res["existingTaskAfter"]["nodeTypeColor"] == "#10b981"
    assert res["existingTaskAfter"]["typeColorVar"] == "#10b981"
    assert res["existingTaskAfter"]["hasAccent"] is True
    assert res["existingTaskAfter"]["badgeText"] == "Task"
    assert res["existingTaskAfter"]["iconName"] == "check-square"
    # Subgraph expand immediately colored Project and async hydrateNodesMeta colored late-hydrated card in-place
    assert res["projectResult"]["nodeTypeColor"] == "#4f46e5"
    assert res["projectResult"]["hasAccent"] is True
    assert res["projectResult"]["badgeText"] == "Project"
    assert res["projectResult"]["iconName"] == "folder-kanban"
    assert res["lateHydratedResult"]["nodeTypeColor"] == "#0d9488"
    assert res["lateHydratedResult"]["typeColorVar"] == "#0d9488"
    assert res["lateHydratedResult"]["hasAccent"] is True
    assert res["lateHydratedResult"]["badgeText"] == "Note"
    assert res["lateHydratedResult"]["iconName"] == "file-text"
    # Collapse clears nodeMetaRequested so re-expanding re-hydrates and re-colors cleanly
    assert res["lateMetaCleared"] is True
    assert res["nodesMetaIncrementedOnReexpand"] is True
    assert res["lateReexpandedColor"] == "#0d9488"
    assert res["allLucideUseRoot"] is True
    assert res["subgraphCalls"] == 2


def test_stage4_ai_convo_portal_htmx_context_wire_and_v1_invariants() -> None:
    """Stage 4 Track 4C integration test in Node VM:
    1. canvas.js exposes createAiConvo, exportJsonCanvas, openImportDialog, openIoMenu & preloads convo/interop.
    2. ai-convo, portal, and htmx-embed cards dispatch & delegate to Track 4B contracts + 3D flip + refresh.
    3. context-wire & synthesized edges render with distinct classes, arrowheads, and context wire pill.
    4. Magnetic port drag onto ai-convo AND Explorer drop onto ai-convo wire context-wire edges cleanly.
    5. onSpawnCluster spawns collision-free 24px-snapped draft/sticky cards + synthesized edges in 1 undo step.
    6. Slash palette includes /convo, /portal, /import; IO menu popover mounts on document.body.
    7. exportState() preserves Stage 4 fields, omits streamingConvoIds, and keeps E2E v1 RDF invariants 100%.
    """
    script = DOM_HARNESS_JS + r"""
(async () => {
  const mods = [
    'canvas-state.js', 'canvas-viewport.js', 'canvas-edges.js',
    'canvas-nodes.js', 'canvas-embeds.js', 'canvas-lod.js',
    'canvas-frames.js', 'canvas-mindmap.js', 'canvas-promote.js',
    'canvas-engine.js',
  ];
  for (const m of mods) {
    require('./frontend/static/js/canvas/' + m);
  }
  require('./frontend/static/js/canvas.js');

  const canvasSrc = fs.readFileSync('./frontend/static/js/canvas.js', 'utf8');
  const preloadsConvo = canvasSrc.indexOf("'/js/canvas/canvas-convo.js'") !== -1
    && canvasSrc.indexOf("'/js/canvas/canvas-convo.js'") < canvasSrc.indexOf("'/js/canvas/canvas-engine.js'");
  const preloadsInterop = canvasSrc.indexOf("'/js/canvas/canvas-interop.js'") !== -1
    && canvasSrc.indexOf("'/js/canvas/canvas-interop.js'") < canvasSrc.indexOf("'/js/canvas/canvas-engine.js'");

  // Mock Track 4B contracts on window
  let convoFrontCalls = 0;
  let convoBackCalls = 0;
  let wireCalls = [];
  let capturedConvoCallbacks = null;
  window.SemPKMCanvasConvo = {
    createConvoNode(st, opts) {
      const n = {
        id: 'convo_test_1',
        storage: 'ephemeral',
        nodeType: 'ai-convo',
        x: opts.x !== undefined ? opts.x : 240,
        y: opts.y !== undefined ? opts.y : 120,
        width: 340,
        height: 330,
        title: opts.title || 'AI Convo Note',
        uri: '',
        markdown: opts.markdown || '',
        collapsed: false,
        convoMeta: { contextMode: 'wired', model: 'default', spawnNodes: true, turns: [] },
      };
      st.nodes.push(n);
      return n;
    },
    getWiredNodes(st, convoNode) {
      const ids = new Set(st.edges.filter(e => e.edgeKind === 'context-wire' && e.target === convoNode.id).map(e => e.source));
      return st.nodes.filter(n => ids.has(n.id));
    },
    wireContextNode(st, srcId, tgtId) {
      wireCalls.push({ srcId, tgtId });
      if (srcId === tgtId) return null;
      const existing = st.edges.find(e => e.source === srcId && e.target === tgtId && e.edgeKind === 'context-wire');
      if (existing) return existing;
      const edge = { id: 'cw_' + srcId + '->' + tgtId, source: srcId, target: tgtId, edgeKind: 'context-wire', label: 'context wire' };
      st.edges.push(edge);
      return edge;
    },
    unwireContextNode(st, srcId, tgtId) {
      const before = st.edges.length;
      st.edges = st.edges.filter(e => !(e.source === srcId && e.target === tgtId && e.edgeKind === 'context-wire'));
      return st.edges.length < before;
    },
    renderConvoFront(st, node, containerEl, callbacks) {
      convoFrontCalls++;
      capturedConvoCallbacks = callbacks;
      const wired = this.getWiredNodes(st, node);
      containerEl.innerHTML = '<div class="spatial-convo-context-bar"><span class="spatial-convo-scope-btn">Wired (' + wired.length + ')</span></div><div class="spatial-convo-thread">Rendered Front</div>';
    },
    renderConvoBack(st, node, containerEl, callbacks) {
      convoBackCalls++;
      containerEl.innerHTML = '<div class="spatial-convo-back-sources">Back Sources</div>';
    },
  };

  let portalRenderCalls = 0;
  let exportCalls = 0;
  let importCalls = 0;
  window.SemPKMCanvasInterop = {
    exportJsonCanvas(st, sid, sname) {
      exportCalls++;
      return { sid, sname, count: st.nodes.length };
    },
    openImportDialog(st, cb) {
      importCalls++;
      return true;
    },
    createPortalNode(st, opts) {
      const p = {
        id: 'portal_test_1',
        storage: 'ephemeral',
        nodeType: 'portal',
        portalSessionId: opts.sessionId || 'sess-99',
        title: opts.name || 'Linked Canvas',
        uri: '',
        x: opts.x || 0,
        y: opts.y || 360,
        width: 260,
        height: 116,
        markdown: '',
        collapsed: false,
        portalMeta: { nodeCount: opts.nodeCount || 4 },
      };
      st.nodes.push(p);
      return p;
    },
    renderPortalBody(st, node, bodyEl, cb) {
      portalRenderCalls++;
      bodyEl.innerHTML = '<button type="button" class="spatial-portal-enter-btn">Enter Portal →</button>';
    },
  };

  let htmxRenderCalls = 0;
  window.SemPKMCanvasEmbeds = Object.assign({}, window.__SemPKMCanvasModules.embeds, {
    renderHtmxBlockBody(st, node, bodyEl) {
      htmxRenderCalls++;
      bodyEl.innerHTML = '<div class="spatial-htmx-stat-grid">Block ' + (node.blockType || '') + ' #' + htmxRenderCalls + '</div>';
    },
  });

  global.apiFetch = async (url) => {
    if (url.startsWith('/api/canvas/sessions/list')) {
      return { ok: true, status: 200, json: async () => ({ sessions: [{ id: 'sess-99', name: 'Project Map', node_count: 4 }], active_session_id: null }) };
    }
    if (url.startsWith('/api/canvas/body')) {
      return { ok: true, status: 200, json: async () => ({ body: '' }) };
    }
    return { ok: true, status: 200, json: async () => ({ nodes: {}, edges: [] }) };
  };

  const host = createCanvasDom('');
  const inst = window.SemPKMCanvas.mount(host);
  const layer = host.querySelector('.spatial-canvas-layer');
  const viewport = host.querySelector('.spatial-canvas-viewport');

  // Seed one plain RDF node (to verify v1 E2E invariants!), one portal, one htmx-embed
  inst.importState({
    nodes: [
      { id: 'urn:obj:alpha', uri: 'urn:obj:alpha', title: 'Alpha Note', x: 0, y: 0, markdown: 'Plain RDF' },
      { id: 'portal_1', storage: 'ephemeral', nodeType: 'portal', portalSessionId: 'sess-99', title: 'Architecture Map', x: 0, y: 240, width: 260, height: 116, portalMeta: { nodeCount: 4 } },
      { id: 'htmx_1', storage: 'ephemeral', nodeType: 'htmx-embed', title: 'Graph Stats', x: 0, y: 408, width: 300, height: 192, blockType: 'stat-card', blockConfig: { limit: 5 } },
    ],
    edges: [],
  });

  // 1. Create AI Convo via facade
  const convo = window.SemPKMCanvas.createAiConvo({ x: 384, y: 0, title: 'Synthesis Thread' });
  const convoEl = layer.querySelector('.spatial-node-ai-convo[data-node-id="' + convo.id + '"]');
  const portalEl = layer.querySelector('.spatial-node-portal[data-node-id="portal_1"]');
  const htmxEl = layer.querySelector('.spatial-node-htmx-embed[data-node-id="htmx_1"]');

  // Verify streaming class toggle (ephemeral only)
  inst.state.streamingConvoIds[convo.id] = true;
  window.__SemPKMCanvasModules.nodes.renderAll(inst.state, {
    state: window.__SemPKMCanvasModules.state,
    viewport: window.__SemPKMCanvasModules.viewport,
    edges: window.__SemPKMCanvasModules.edges,
    nodes: window.__SemPKMCanvasModules.nodes,
    embeds: window.__SemPKMCanvasModules.embeds,
  }, {});
  const streamingClassOn = convoEl.classList.contains('spatial-convo-streaming');
  delete inst.state.streamingConvoIds[convo.id];

  // Verify 3D flip on AI Convo delegates to renderConvoBack
  inst.flipNode(convo.id);
  const convoBackFlipped = convoEl.classList.contains('is-flipped') && convoBackCalls >= 1;
  inst.flipNode(convo.id); // flip back to front

  // Verify htmx-embed refresh button triggers re-render
  const htmxCallsBeforeRefresh = htmxRenderCalls;
  layer.dispatchEvent({ type: 'click', target: htmxEl.querySelector('.spatial-htmx-refresh') });
  const htmxRefreshed = htmxRenderCalls > htmxCallsBeforeRefresh;

  // 2. Visual Context Wiring #1: Magnetic port drag from RDF alpha -> ai-convo
  const alphaEl = layer.querySelector('.spatial-node[data-node-id="urn:obj:alpha"]');
  const alphaPort = alphaEl.querySelector('.spatial-port-right');
  viewport.dispatchEvent({ type: 'pointerdown', target: alphaPort, clientX: 260, clientY: 60 });
  window.dispatchEvent({ type: 'pointermove', clientX: 460, clientY: 80 });
  const targetHighlightedDuringDrag = convoEl.classList.contains('is-context-wire-target');
  window.dispatchEvent({ type: 'pointerup', clientX: 460, clientY: 80 });

  // Verify context-wire edge + SVG classes + pill rendered
  const cwEdge = inst.state.edges.find(e => e.edgeKind === 'context-wire' && e.source === 'urn:obj:alpha' && e.target === convo.id);
  const svgLinesHtml = inst.state.svgLinesG ? inst.state.svgLinesG.innerHTML : '';
  const svgLabelsHtml = inst.state.svgLabelsG ? inst.state.svgLabelsG.innerHTML : '';
  const hasContextWireSvg = svgLinesHtml.indexOf('spatial-edge-context-wire') !== -1
    && svgLinesHtml.indexOf('spatial-edge-arrow-context-wire') !== -1
    && svgLabelsHtml.indexOf('context wire') !== -1;

  // 3. Visual Context Wiring #2: Explorer drag-and-drop directly onto AI Convo card
  window.SemPKM = Object.assign(window.SemPKM || {}, {
    __canvasDragPayload: { iri: 'urn:obj:beta', label: 'Beta Spec' },
  });
  document.dispatchEvent({ type: 'drop', clientX: 460, clientY: 80, dataTransfer: { getData: () => '' } });
  const betaNode = inst.state.nodes.find(n => n.id === 'urn:obj:beta');
  const betaWired = inst.state.edges.some(e => e.edgeKind === 'context-wire' && e.source === 'urn:obj:beta' && e.target === convo.id);

  // 4. onSpawnCluster spawns collision-free 24px-snapped cards + synthesized edges in 1 Undo snapshot
  const nodeCountBeforeSpawn = inst.state.nodes.length;
  const spawned = capturedConvoCallbacks.onSpawnCluster(convo, {
    nodes: [
      { title: 'Cluster A', markdown: 'Idea A', nodeType: 'mindmap' },
      { title: 'Cluster B', markdown: 'Idea B', nodeType: 'sticky' },
    ],
  });
  const spawnedCount = spawned.length;
  const spawnedAllToRightAndSnapped = spawned.every(s => s.x > convo.x && s.x % 24 === 0 && s.y % 24 === 0);
  const synthesizedEdgeCount = inst.state.edges.filter(e => e.edgeKind === 'synthesized' && e.source === convo.id).length;
  const hasSynthesizedSvg = (inst.state.svgLinesG ? inst.state.svgLinesG.innerHTML : '').indexOf('spatial-edge-synthesized') !== -1;
  // Single Undo reverts the entire spawned cluster!
  inst.undo();
  const undoRevertedCluster = inst.state.nodes.length === nodeCountBeforeSpawn;

  // 5. Slash palette includes /convo, /portal, /import
  const slashCmds = window.SemPKMCanvasMindmap.SLASH_COMMANDS.map(c => c.cmd);

  // 6. IO Menu popover mounts on document.body and triggers export/import
  const ioPop = window.SemPKMCanvas.openIoMenu();
  const ioOnBody = Boolean(ioPop && ioPop.parentNode === document.body);
  ioPop.querySelector('.spatial-popover-list').dispatchEvent({ type: 'click', target: ioPop.querySelector('[data-io-action="export"]') });
  const ioPop2 = window.SemPKMCanvas.openIoMenu();
  ioPop2.querySelector('.spatial-popover-list').dispatchEvent({ type: 'click', target: ioPop2.querySelector('[data-io-action="import"]') });

  // 7. exportState() Stage 4 preservation & E2E v1 RDF omission invariants
  const exported = window.SemPKMCanvas.exportState();
  const expAlpha = exported.nodes.find(n => n.id === 'urn:obj:alpha');
  const expConvo = exported.nodes.find(n => n.id === convo.id);
  const expPortal = exported.nodes.find(n => n.id === 'portal_1');
  const expHtmx = exported.nodes.find(n => n.id === 'htmx_1');

  const v1AlphaClean = expAlpha
    && !('nodeType' in expAlpha)
    && !('embedConfig' in expAlpha)
    && !('width' in expAlpha)
    && !('height' in expAlpha)
    && !('showProperties' in expAlpha)
    && !('marginNotes' in expAlpha)
    && !('storage' in expAlpha)
    && !('convoMeta' in expAlpha)
    && !('portalSessionId' in expAlpha)
    && !('portalMeta' in expAlpha)
    && !('blockType' in expAlpha)
    && !('blockConfig' in expAlpha);

  const stage4FieldsPreserved = Boolean(
    expConvo && expConvo.nodeType === 'ai-convo' && expConvo.convoMeta && expConvo.convoMeta.contextMode === 'wired'
    && expPortal && expPortal.nodeType === 'portal' && expPortal.portalSessionId === 'sess-99' && expPortal.portalMeta && expPortal.portalMeta.nodeCount === 4
    && expHtmx && expHtmx.nodeType === 'htmx-embed' && expHtmx.blockType === 'stat-card' && expHtmx.blockConfig && expHtmx.blockConfig.limit === 5
    && !('streamingConvoIds' in exported)
  );

  inst.destroy();
  console.log(JSON.stringify({
    preloadsConvo,
    preloadsInterop,
    facadeMethodsOk: typeof window.SemPKMCanvas.createAiConvo === 'function'
      && typeof window.SemPKMCanvas.exportJsonCanvas === 'function'
      && typeof window.SemPKMCanvas.openImportDialog === 'function',
    convoElExists: Boolean(convoEl),
    portalElExists: Boolean(portalEl),
    htmxElExists: Boolean(htmxEl),
    convoFrontCalls,
    convoBackFlipped,
    streamingClassOn,
    portalRenderCalls,
    htmxRefreshed,
    targetHighlightedDuringDrag,
    cwEdgeCreated: Boolean(cwEdge),
    wireCallsCount: wireCalls.length,
    hasContextWireSvg,
    betaPlacedNearby: Boolean(betaNode && betaNode.x !== convo.x),
    betaWired,
    spawnedCount,
    spawnedAllToRightAndSnapped,
    synthesizedEdgeCount,
    hasSynthesizedSvg,
    undoRevertedCluster,
    slashCmds,
    ioOnBody,
    exportCalls,
    importCalls,
    v1AlphaClean,
    stage4FieldsPreserved,
  }));
})();
"""
    res = _run_node(script)
    assert res["preloadsConvo"] is True
    assert res["preloadsInterop"] is True
    assert res["facadeMethodsOk"] is True
    assert res["convoElExists"] is True
    assert res["portalElExists"] is True
    assert res["htmxElExists"] is True
    assert res["convoFrontCalls"] >= 1
    assert res["convoBackFlipped"] is True
    assert res["streamingClassOn"] is True
    assert res["portalRenderCalls"] >= 1
    assert res["htmxRefreshed"] is True
    assert res["targetHighlightedDuringDrag"] is True
    assert res["cwEdgeCreated"] is True
    assert res["wireCallsCount"] >= 2
    assert res["hasContextWireSvg"] is True
    assert res["betaPlacedNearby"] is True
    assert res["betaWired"] is True
    assert res["spawnedCount"] == 2
    assert res["spawnedAllToRightAndSnapped"] is True
    assert res["synthesizedEdgeCount"] == 2
    assert res["hasSynthesizedSvg"] is True
    assert res["undoRevertedCluster"] is True
    assert "/convo" in res["slashCmds"]
    assert "/portal" in res["slashCmds"]
    assert "/import" in res["slashCmds"]
    assert res["ioOnBody"] is True
    assert res["exportCalls"] == 1
    assert res["importCalls"] == 1
    assert res["v1AlphaClean"] is True
    assert res["stage4FieldsPreserved"] is True





