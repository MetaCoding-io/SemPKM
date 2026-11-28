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
    assert 'data-testid="spatial-canvas-page"' in primary_html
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
        const val = am[2] !== undefined ? am[2] : (am[3] !== undefined ? am[3] : '');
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

console.log(JSON.stringify({
  svgHasNoFixed5000ViewBox: svg.getAttribute('viewBox') === null,
  worldTransform: worldG.getAttribute('transform'),
  lineCount: lines.length,
  inferredCount: inferredLines.length,
  mirroredCount: mirroredLines.length,
  firstLineX1: Number(lines[0].getAttribute('x1')),
  firstLineX2: Number(lines[0].getAttribute('x2')),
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
