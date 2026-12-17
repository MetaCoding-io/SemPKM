"""Stage 3 Track 3B tests — 4 Modular Canvas 2.0 + 2.1 JS Subsystems & Build Order.

Covers:
  1. frontend/static/js/canvas/canvas-lod.js      (window.SemPKMCanvasLod)
  2. frontend/static/js/canvas/canvas-frames.js   (window.SemPKMCanvasFrames)
  3. frontend/static/js/canvas/canvas-mindmap.js  (window.SemPKMCanvasMindmap)
  4. frontend/static/js/canvas/canvas-promote.js  (window.SemPKMCanvasPromote)
  5. frontend/build.js CANVAS_MODULE_ORDER integration
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"
CANVAS_MODULES_DIR = FRONTEND_DIR / "static" / "js" / "canvas"

NEW_MODULES = [
    "canvas-lod.js",
    "canvas-frames.js",
    "canvas-mindmap.js",
    "canvas-promote.js",
]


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
# Minimal DOM Harness for Node VM Module Verification
# ---------------------------------------------------------------------------

DOM_HARNESS_JS = r"""
const fs = require('fs');
const path = require('path');

class MockClassList {
  constructor() { this._set = new Set(); }
  _syncFromAttr(str) { this._set = new Set((str || '').split(/\s+/).filter(Boolean)); }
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
    if (!this._listeners[type]) this._listeners[type] = [];
    this._listeners[type].push({ fn, capture });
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
    let cur = this;
    while (cur) {
      const list = (cur._listeners[evt.type] || []).slice();
      for (const entry of list) {
        entry.fn.call(cur, evt);
      }
      if (evt._stopped) break;
      cur = cur.parentNode || null;
    }
    return !evt.defaultPrevented;
  }
}

function matchesSimple(el, s) {
  let rem = s;
  const tagM = rem.match(/^([a-zA-Z][a-zA-Z0-9-]*)/);
  if (tagM) {
    if (el.tagName.toLowerCase() !== tagM[1].toLowerCase()) return false;
    rem = rem.slice(tagM[0].length);
  }
  const idM = rem.match(/#([a-zA-Z0-9_-]+)/);
  if (idM) {
    if (el.id !== idM[1]) return false;
    rem = rem.replace(idM[0], '');
  }
  const attrRe = /\[([a-zA-Z0-9_-]+)(?:="([^"]*)")?\]/g;
  let am;
  while ((am = attrRe.exec(rem)) !== null) {
    const val = el.getAttribute(am[1]);
    if (val === null || val === undefined) return false;
    if (am[2] !== undefined && val !== am[2]) return false;
  }
  rem = rem.replace(/\[[^\]]*\]/g, '');
  const clsRe = /\.([a-zA-Z0-9_-]+)/g;
  let cm;
  while ((cm = clsRe.exec(rem)) !== null) {
    if (!el.classList.contains(cm[1])) return false;
  }
  return true;
}

function matchesSelector(el, sel) {
  if (!el || !sel) return false;
  return sel.split(',').some(part => {
    const s = part.trim();
    if (!s) return false;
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

const VOID_TAGS = new Set(['input', 'br', 'hr', 'img', 'meta', 'link']);

function parseHtmlInto(parent, html) {
  const stack = [parent];
  const tokenRe = /(<\/?[a-zA-Z][a-zA-Z0-9-]*(?:\s+[^<>]*)?\/?>)|([^<]+)/g;
  let m;
  while ((m = tokenRe.exec(html)) !== null) {
    const cur = stack[stack.length - 1];
    if (m[2]) {
      const txt = m[2]
        .replace(/&amp;/g, '&')
        .replace(/&lt;/g, '<')
        .replace(/&gt;/g, '>')
        .replace(/&quot;/g, '"')
        .replace(/&#39;/g, "'");
      if (cur.children.length === 0) cur._textContent += txt;
      continue;
    }
    const tagStr = m[1];
    if (tagStr.startsWith('</')) {
      if (stack.length > 1) stack.pop();
      continue;
    }
    const selfClose = tagStr.endsWith('/>');
    const nameM = tagStr.match(/^<([a-zA-Z][a-zA-Z0-9-]*)/);
    if (!nameM) continue;
    const tag = nameM[1].toLowerCase();
    const el = document.createElement(tag);
    const attrPart = tagStr.slice(nameM[0].length, selfClose ? -2 : -1);
    const attrRe = /([a-zA-Z_:][a-zA-Z0-9_.:-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'))?/g;
    let am;
    while ((am = attrRe.exec(attrPart)) !== null) {
      const k = am[1];
      const v = am[2] !== undefined ? am[2] : (am[3] !== undefined ? am[3] : '');
      if (k === 'checked') { el.checked = true; el.setAttribute(k, ''); }
      else if (k === 'hidden') { el.hidden = true; el.setAttribute(k, ''); }
      else if (k === 'selected') { el.selected = true; el.setAttribute(k, ''); }
      else if (k === 'value') { el.value = v; el.setAttribute(k, v); }
      else { el.setAttribute(k, v); }
    }
    cur.appendChild(el);
    if (!selfClose && !VOID_TAGS.has(tag)) {
      stack.push(el);
    }
  }
  // Sync <select> value to selected option or first option
  function syncSelects(node) {
    if (node.tagName === 'SELECT') {
      const opts = node.children.filter(c => c.tagName === 'OPTION');
      const sel = opts.find(o => o.selected) || opts[0];
      if (sel && !node.value) node.value = sel.value || sel.getAttribute('value') || '';
    }
    for (const c of node.children) syncSelects(c);
  }
  syncSelects(parent);
}

class MockElement extends MockEventTarget {
  constructor(tagName) {
    super();
    this.tagName = tagName.toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.attrs = Object.create(null);
    this.classList = new MockClassList();
    this.style = new MockStyle();
    this._textContent = '';
    this._innerHTML = '';
    this.value = '';
    this.checked = false;
    this.selected = false;
    this.hidden = false;
    this.disabled = false;
    this.offsetWidth = 260;
    this.offsetHeight = 140;
    this.dataset = new Proxy({}, {
      get: (_, prop) => {
        const attr = 'data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase());
        return this.attrs[attr];
      },
      set: (_, prop, val) => {
        const attr = 'data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase());
        this.attrs[attr] = String(val);
        return true;
      },
      deleteProperty: (_, prop) => {
        const attr = 'data-' + String(prop).replace(/[A-Z]/g, c => '-' + c.toLowerCase());
        delete this.attrs[attr];
        return true;
      }
    });
  }
  get id() { return this.attrs.id || ''; }
  set id(v) { this.attrs.id = String(v); }
  get className() { return this.classList.toString(); }
  set className(v) { this.classList._syncFromAttr(v); }
  get firstChild() { return this.children[0] || null; }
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
  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx !== -1) { this.children.splice(idx, 1); child.parentNode = null; }
    return child;
  }
  contains(node) {
    let cur = node;
    while (cur) {
      if (cur === this) return true;
      cur = cur.parentNode;
    }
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
    const walk = (n) => {
      for (const c of n.children) {
        if (matchesSelector(c, sel)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  getBoundingClientRect() {
    return this._rect || { left: 0, top: 0, right: 200, bottom: 120, width: 200, height: 120 };
  }
  focus() { this._focused = true; }
  click() { this.dispatchEvent({ type: 'click', target: this }); }
}

const mockDoc = new MockEventTarget();
mockDoc.body = new MockElement('body');
mockDoc.createElement = (tag) => new MockElement(tag);
mockDoc.createElementNS = (_, tag) => new MockElement(tag);
mockDoc.querySelector = (sel) => mockDoc.body.querySelector(sel);
mockDoc.querySelectorAll = (sel) => mockDoc.body.querySelectorAll(sel);

global.document = mockDoc;
global.window = global;
global.window.innerWidth = 1280;
global.window.innerHeight = 720;
global.SemPKM = {};

function flushMicrotasks() {
  return new Promise(resolve => setTimeout(resolve, 10));
}
"""


# ---------------------------------------------------------------------------
# 1. Syntax, Dual-Export & Build Order Verification
# ---------------------------------------------------------------------------


def test_stage3_modules_syntax_and_build_order() -> None:
    """All 4 new JS modules & frontend/build.js pass node --check and preserve exact build order."""
    build_js = FRONTEND_DIR / "build.js"
    files = [build_js] + [CANVAS_MODULES_DIR / f for f in NEW_MODULES]

    for js_file in files:
        assert js_file.is_file(), f"Missing expected file: {js_file}"
        proc = subprocess.run(
            ["node", "--check", str(js_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed for {js_file}:\n{proc.stderr}"

    build_src = build_js.read_text(encoding="utf-8")
    m = re.search(r"const\s+CANVAS_MODULE_ORDER\s*=\s*\[([^\]]+)\]", build_src, re.S)
    assert m is not None, "CANVAS_MODULE_ORDER not found in frontend/build.js"
    entries = re.findall(r"'([^']+\.js)'", m.group(1))
    assert entries == [
        "canvas-state.js",
        "canvas-viewport.js",
        "canvas-edges.js",
        "canvas-nodes.js",
        "canvas-embeds.js",
        "canvas-lod.js",
        "canvas-frames.js",
        "canvas-mindmap.js",
        "canvas-promote.js",
        "canvas-convo.js",
        "canvas-interop.js",
        "canvas-craft.js",
        "canvas-vocab.js",
        "canvas-lens.js",
        "canvas-formalize.js",
        "canvas-sources-ai.js",
        "canvas-chrome.js",
        "canvas-engine.js",
    ]


def test_all_four_modules_dual_export_globals_and_cjs() -> None:
    """Each module registers window.SemPKMCanvas*, __SemPKMCanvasModules.*, and module.exports."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const lod = require('./frontend/static/js/canvas/canvas-lod.js');
const frames = require('./frontend/static/js/canvas/canvas-frames.js');
const mindmap = require('./frontend/static/js/canvas/canvas-mindmap.js');
const promote = require('./frontend/static/js/canvas/canvas-promote.js');

console.log(JSON.stringify({
  lodMatchesGlobal: lod === window.SemPKMCanvasLod && lod === window.__SemPKMCanvasModules.lod,
  framesMatchesGlobal: frames === window.SemPKMCanvasFrames && frames === window.__SemPKMCanvasModules.frames,
  mindmapMatchesGlobal: mindmap === window.SemPKMCanvasMindmap && mindmap === window.__SemPKMCanvasModules.mindmap,
  promoteMatchesGlobal: promote === window.SemPKMCanvasPromote && promote === window.__SemPKMCanvasModules.promote,
  lodMethods: ['getLodTier', 'updateLod', 'renderMinimap'].every(k => typeof lod[k] === 'function'),
  framesMethods: ['renderFrames', 'findDropTargetFrame', 'highlightDropTarget', 'handleDropIntoFrame', 'refreshPullFrame', 'openCreateFramePopover'].every(k => typeof frames[k] === 'function'),
  mindmapMethods: ['createEphemeralNode', 'spawnChildBranch', 'spawnSiblingNode', 'toggleBranchCollapse', 'getHiddenNodeIds', 'getDescendantCount', 'autoTidyTree', 'openSlashPalette'].every(k => typeof mindmap[k] === 'function'),
  promoteMethods: ['openPredicatePicker', 'openPromotePopover', 'openDemotePopover', 'openFacetedExpandPopover'].every(k => typeof promote[k] === 'function'),
}));
"""
    )
    assert all(res.values()), f"Dual-export contract failure: {res}"


# ---------------------------------------------------------------------------
# 2. canvas-lod.js: Semantic Zoom & Interactive Minimap
# ---------------------------------------------------------------------------


def test_canvas_lod_tiers_css_vars_pill_and_minimap() -> None:
    """SemPKMCanvasLod computes LOD tiers, CSS vars, pill state, and interactive minimap."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const mindmap = require('./frontend/static/js/canvas/canvas-mindmap.js');
const lod = require('./frontend/static/js/canvas/canvas-lod.js');

const tiers = {
  s025: lod.getLodTier(0.25),
  s049: lod.getLodTier(0.49),
  s050: lod.getLodTier(0.5),
  s089: lod.getLodTier(0.89),
  s090: lod.getLodTier(0.9),
  s150: lod.getLodTier(1.5),
};

const hostEl = document.createElement('div');
hostEl.innerHTML = `
  <div class="canvas-lod-pill">
    <button data-lod-tier="macro">Macro</button>
    <button data-lod-tier="meso">Meso</button>
    <button data-lod-tier="micro">Micro</button>
  </div>
  <div class="spatial-canvas-root"></div>
`;
const rootEl = hostEl.querySelector('.spatial-canvas-root');
const state = {
  hostEl,
  scale: 0.35,
  translateX: -100,
  translateY: -50,
  viewport: { getBoundingClientRect: () => ({ left: 0, top: 0, width: 800, height: 600 }) },
  frames: [{ id: 'f1', x: 0, y: 0, width: 500, height: 320, mode: 'push' }],
  nodes: [
    { id: 'urn:a', x: 40, y: 60, typeColor: '#2563eb' },
    { id: 'eph_1', storage: 'ephemeral', nodeType: 'mindmap', x: 350, y: 120, collapsed: true },
    { id: 'eph_child', storage: 'ephemeral', nodeType: 'mindmap', parentId: 'eph_1', x: 700, y: 120 },
  ],
};

const returnedTier = lod.updateLod(state, rootEl);
const invMacro = parseFloat(rootEl.style.getPropertyValue('--inv-scale'));
const macroBtnActive = hostEl.querySelector('[data-lod-tier="macro"]').classList.contains('is-active');
const mesoBtnActive = hostEl.querySelector('[data-lod-tier="meso"]').classList.contains('is-active');

// Check clamping at high zoom (2.5 -> inv-scale clamped at 0.75) and extreme low zoom (0.1 -> clamped at 2.6)
state.scale = 2.5;
lod.updateLod(state, rootEl);
const invHigh = parseFloat(rootEl.style.getPropertyValue('--inv-scale'));
const microActive = hostEl.querySelector('[data-lod-tier="micro"]').classList.contains('is-active');

state.scale = 0.1;
lod.updateLod(state, rootEl);
const invLow = parseFloat(rootEl.style.getPropertyValue('--inv-scale'));

// Render minimap twice and verify SVG + hidden descendant exclusion + pan callback (no dup listeners)
state.scale = 0.8;
const minimapEl = document.createElement('div');
minimapEl._rect = { left: 10, top: 20, width: 180, height: 116 };
const panCalls = [];
const onPanTo = (wx, wy) => panCalls.push({ wx, wy });

lod.renderMinimap(state, minimapEl, onPanTo);
lod.renderMinimap(state, minimapEl, onPanTo);

const frameRects = minimapEl.querySelectorAll('.spatial-minimap-frame');
const rdfRects = minimapEl.querySelectorAll('.spatial-minimap-node--rdf');
const ephRects = minimapEl.querySelectorAll('.spatial-minimap-node--ephemeral');
const vpRect = minimapEl.querySelector('.spatial-minimap-viewport');

minimapEl.dispatchEvent({ type: 'pointerdown', button: 0, clientX: 100, clientY: 78 });
minimapEl.dispatchEvent({ type: 'pointermove', clientX: 120, clientY: 88 });
minimapEl.dispatchEvent({ type: 'pointerup' });

console.log(JSON.stringify({
  tiers,
  returnedTier,
  invMacro: Number(invMacro.toFixed(3)),
  macroBtnActive,
  mesoBtnActive,
  invHigh,
  microActive,
  invLow,
  frameRectCount: frameRects.length,
  rdfRectCount: rdfRects.length,
  rdfFill: rdfRects[0] ? rdfRects[0].getAttribute('fill') : null,
  ephRectCount: ephRects.length,
  ephDash: ephRects[0] ? ephRects[0].getAttribute('stroke-dasharray') : null,
  hasVpRect: !!vpRect,
  panCallCount: panCalls.length,
  panMoved: panCalls.length === 2 && panCalls[1].wx > panCalls[0].wx && panCalls[1].wy > panCalls[0].wy,
}));
"""
    )
    assert res["tiers"] == {
        "s025": "macro",
        "s049": "macro",
        "s050": "meso",
        "s089": "meso",
        "s090": "micro",
        "s150": "micro",
    }
    assert res["returnedTier"] == "macro"
    assert res["invMacro"] == 2.6  # 1/0.35 = 2.857 clamped to 2.6
    assert res["macroBtnActive"] is True
    assert res["mesoBtnActive"] is False
    assert res["invHigh"] == 0.75
    assert res["microActive"] is True
    assert res["invLow"] == 2.6
    assert res["frameRectCount"] == 1
    assert res["rdfRectCount"] == 1
    assert res["rdfFill"] == "#2563eb"
    # Collapsed child eph_child must be excluded from minimap!
    assert res["ephRectCount"] == 1
    assert res["ephDash"] == "2 1.5"
    assert res["hasVpRect"] is True
    assert res["panCallCount"] == 2
    assert res["panMoved"] is True


# ---------------------------------------------------------------------------
# 3. canvas-frames.js: Smart Frames (Group, SPARQL Pull, Drop-to-Assert Push)
# ---------------------------------------------------------------------------


def test_canvas_frames_render_hit_test_drop_pull_and_popover() -> None:
    """SemPKMCanvasFrames handles incremental rendering, nested push hit-test, drop-to-assert/promote, pull sync, and popover."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const framesMod = require('./frontend/static/js/canvas/canvas-frames.js');

(async () => {
  const framesLayer = document.createElement('div');
  const hostEl = document.createElement('div');
  document.body.appendChild(hostEl);

  const state = {
    hostEl,
    scale: 1,
    translateX: 0,
    translateY: 0,
    viewport: { getBoundingClientRect: () => ({ left: 0, top: 0, width: 1000, height: 700 }) },
    frames: [
      { id: 'f_group', title: 'Outer Group', x: 0, y: 0, width: 800, height: 600, mode: 'group' },
      {
        id: 'f_push',
        title: 'In Progress Tasks',
        x: 50,
        y: 50,
        width: 400,
        height: 300,
        mode: 'push',
        assertConfig: {
          typeIri: 'urn:bpkm:Task',
          typeLabel: 'Task',
          property: 'bpkm:status',
          propertyLabel: 'bpkm:status',
          value: 'In Progress',
        },
      },
      {
        id: 'f_pull',
        title: 'Live Notes',
        x: 900,
        y: 0,
        width: 580,
        height: 384,
        mode: 'pull',
        queryConfig: { filterType: 'urn:bpkm:Note', filterTypeLabel: 'Note' },
      },
    ],
    nodes: [
      { id: 'urn:task:1', uri: 'urn:task:1', title: 'Ship v2', x: 60, y: 60, shaclChips: [{ label: 'bpkm:status', path: 'bpkm:status', value: 'Todo' }] },
      { id: 'eph_draft_1', storage: 'ephemeral', nodeType: 'mindmap', title: 'Idea', x: 80, y: 80 },
    ],
    edges: [],
  };

  let dragStarted = null;
  let resizeStarted = null;
  const cbs = {
    onFrameDragStart: (_, f) => { dragStarted = f.id; },
    onFrameResizeStart: (_, f) => { resizeStarted = f.id; },
  };

  framesMod.renderFrames(state, framesLayer, cbs);
  const firstPushEl = state.frameElements.get('f_push');
  // Re-render incrementally: DOM node identity must be preserved
  state.frames[1].title = 'Doing Now';
  framesMod.renderFrames(state, framesLayer, cbs);
  const sameDomNode = state.frameElements.get('f_push') === firstPushEl;
  const updatedTitle = firstPushEl.querySelector('.spatial-frame-title').textContent;
  const titleTransform = firstPushEl.querySelector('.spatial-frame-title').style.transform || '';
  const badges = state.frames.map(f => state.frameElements.get(f.id).querySelector('.spatial-frame-badge').textContent);
  const pullRefreshVisible = !state.frameElements.get('f_pull').querySelector('.spatial-frame-refresh-btn').hidden;
  const groupRefreshHidden = !!state.frameElements.get('f_group').querySelector('.spatial-frame-refresh-btn').hidden;

  firstPushEl.querySelector('.spatial-frame-header').dispatchEvent({ type: 'pointerdown' });
  firstPushEl.querySelector('.spatial-frame-resize-handle').dispatchEvent({ type: 'pointerdown' });

  // Hit-testing: point inside BOTH outer group and nested push frame prefers push frame!
  const hitNested = framesMod.findDropTargetFrame(state, 100, 100);
  const hitOuterOnly = framesMod.findDropTargetFrame(state, 600, 500);
  const hitOutside = framesMod.findDropTargetFrame(state, -50, -50);

  // Highlight preview pills
  framesMod.highlightDropTarget(state, framesLayer, state.frames[1], state.nodes[0]);
  const rdfPreview = firstPushEl.querySelector('.spatial-frame-drop-preview').textContent;
  const hasDropClass = firstPushEl.classList.contains('is-drop-target');

  framesMod.highlightDropTarget(state, framesLayer, state.frames[1], state.nodes[1]);
  const ephPreview = firstPushEl.querySelector('.spatial-frame-drop-preview').textContent;

  framesMod.highlightDropTarget(state, framesLayer, null, null);
  const clearedDropClass = !firstPushEl.classList.contains('is-drop-target');

  // Drop-to-Promote (push + ephemeral)
  let promotedDrop = null;
  await framesMod.handleDropIntoFrame(state, state.frames[1], state.nodes[1], {
    onDropToPromote: (n, f) => { promotedDrop = { nodeId: n.id, frameId: f.id }; },
  });

  // Drop-to-Assert (push + RDF)
  const executedCommands = [];
  const refreshedRightPane = [];
  window.SemPKM.command = async (cmd, opts) => {
    executedCommands.push({ cmd, opts });
    return { results: [{ iri: cmd.params.iri }], event_iri: 'urn:evt:1' };
  };
  window.SemPKM.refreshRightPane = (iri) => refreshedRightPane.push(iri);

  let mutatedMsg = null;
  await framesMod.handleDropIntoFrame(state, state.frames[1], state.nodes[0], {
    onMutated: (msg) => { mutatedMsg = msg; },
  });
  const updatedChipVal = state.nodes[0].shaclChips[0].value;

  // Rollback optimistic shaclChips when command rejects
  window.SemPKM.command = async () => { throw new Error('boom'); };
  let rollbackCaught = false;
  state.frames[1].assertConfig.value = 'Done';
  try {
    await framesMod.handleDropIntoFrame(state, state.frames[1], state.nodes[0], {});
  } catch (_) {
    rollbackCaught = true;
  }
  const rolledBackChipVal = state.nodes[0].shaclChips[0].value;

  // refreshPullFrame: mock query + batch-edges, verify 2-col placement & duplicate skip
  const fetchCalls = [];
  global.apiFetch = async (url, opts) => {
    fetchCalls.push({ url, opts });
    if (url === '/api/canvas/smart-frame/query') {
      return {
        ok: true,
        json: async () => ({
          total: 3,
          nodes: [
            { id: 'urn:task:1', title: 'Ship v2 Updated', typeLabel: 'Task', typeColor: '#0d9488' },
            { id: 'urn:note:a', title: 'Note A', typeIri: 'urn:bpkm:Note', typeLabel: 'Note', typeColor: '#2563eb', shaclChips: [{ label: 'Status', value: 'Active' }] },
            { id: 'urn:note:b', title: 'Note B', typeIri: 'urn:bpkm:Note', typeLabel: 'Note', typeColor: '#2563eb' },
          ],
        }),
      };
    }
    if (url === '/api/canvas/batch-edges') {
      return {
        ok: true,
        json: async () => ({
          edges: [{ id: 'e1', source: 'urn:note:a', target: 'urn:note:b', label: 'References', predicate: 'dcterms:references' }],
        }),
      };
    }
    if (url === '/api/canvas/smart-frame/presets') {
      return {
        ok: true,
        json: async () => ({
          types: [
            { iri: 'urn:bpkm:Task', label: 'Task', icon: 'check-square', color: '#0d9488', properties: [{ path: 'bpkm:status', label: 'Status', values: ['Todo', 'In Progress', 'Done'] }] },
          ],
        }),
      };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  };

  let pullMutated = false;
  const pullResult = await framesMod.refreshPullFrame(state, state.frames[2], {
    onMutated: () => { pullMutated = true; },
  });

  const noteA = state.nodes.find(n => n.id === 'urn:note:a');
  const noteB = state.nodes.find(n => n.id === 'urn:note:b');
  const task1Updated = state.nodes.find(n => n.id === 'urn:task:1');

  // openCreateFramePopover: fetch presets, switch to Push mode, submit
  let createdFrame = null;
  const anchor = document.createElement('button');
  const pop = framesMod.openCreateFramePopover(state, anchor, {
    onCreateFrame: (f) => { createdFrame = f; },
  });
  const framePopoverMountedOnBody = pop.parentNode === document.body;
  await flushMicrotasks();
  const pushTab = pop.querySelector('.spatial-popover-tab[data-mode="push"]');
  pushTab.click();
  pop.querySelector('input[name="title"]').value = 'Done Column';
  const propSel = pop.querySelector('select[name="property"]');
  propSel.value = 'bpkm:status';
  propSel.dispatchEvent({ type: 'change' });
  const valSel = pop.querySelector('select[name="valueSelect"]');
  valSel.value = 'Done';
  pop.querySelector('.spatial-popover-form').dispatchEvent({ type: 'submit' });

  console.log(JSON.stringify({
    sameDomNode,
    updatedTitle,
    titleTransform,
    badges,
    pullRefreshVisible,
    groupRefreshHidden,
    dragStarted,
    resizeStarted,
    hitNestedId: hitNested ? hitNested.id : null,
    hitOuterId: hitOuterOnly ? hitOuterOnly.id : null,
    hitOutsideIsNull: hitOutside === null,
    rdfPreview,
    hasDropClass,
    ephPreview,
    clearedDropClass,
    promotedDrop,
    assertCmd: executedCommands[0] ? executedCommands[0].cmd : null,
    updatedChipVal,
    refreshedRightPane,
    mutatedMsg,
    rollbackCaught,
    rolledBackChipVal,
    pullResult,
    pullMutated,
    task1Title: task1Updated.title,
    twoColDistinctX: noteA && noteB && noteB.x > noteA.x && noteA.y === noteB.y,
    hydratedEdgeCount: state.edges.length,
    framePopoverMountedOnBody,
    createdFrame,
  }));
})();
"""
    )
    assert res["sameDomNode"] is True
    assert res["updatedTitle"] == "Doing Now"
    assert res["titleTransform"] == ""
    assert res["framePopoverMountedOnBody"] is True
    assert res["badges"] == ["GROUP", "DROP-TO-ASSERT", "SPARQL PULL"]
    assert res["pullRefreshVisible"] is True
    assert res["groupRefreshHidden"] is True
    assert res["dragStarted"] == "f_push"
    assert res["resizeStarted"] == "f_push"
    assert res["hitNestedId"] == "f_push"
    assert res["hitOuterId"] == "f_group"
    assert res["hitOutsideIsNull"] is True
    assert 'Assert bpkm:status → "In Progress"' == res["rdfPreview"]
    assert res["hasDropClass"] is True
    assert res["ephPreview"] == "Promote + Assert → Task"
    assert res["clearedDropClass"] is True
    assert res["promotedDrop"] == {"nodeId": "eph_draft_1", "frameId": "f_push"}
    assert res["assertCmd"] == {
        "command": "object.patch",
        "params": {"iri": "urn:task:1", "properties": {"bpkm:status": "In Progress"}},
    }
    assert res["updatedChipVal"] == "In Progress"
    assert res["refreshedRightPane"] == ["urn:task:1"]
    assert res["rollbackCaught"] is True
    assert res["rolledBackChipVal"] == "In Progress"
    assert res["pullResult"] == {"added": 2, "updated": 1, "total": 3}
    assert res["pullMutated"] is True
    assert res["task1Title"] == "Ship v2 Updated"
    assert res["twoColDistinctX"] is True
    assert res["hydratedEdgeCount"] == 1
    assert res["createdFrame"]["mode"] == "push"
    assert res["createdFrame"]["title"] == "Done Column"
    assert res["createdFrame"]["assertConfig"]["property"] == "bpkm:status"
    assert res["createdFrame"]["assertConfig"]["value"] == "Done"


# ---------------------------------------------------------------------------
# 4. canvas-mindmap.js: Ephemeral Nodes, Branching, Collapse, Auto-Tidy, / Palette
# ---------------------------------------------------------------------------


def test_canvas_mindmap_tree_collapse_tidy_and_slash_palette() -> None:
    """SemPKMCanvasMindmap handles ephemeral creation, branching, cycle-safe collapse, tidy isolation, and / palette."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const mindmap = require('./frontend/static/js/canvas/canvas-mindmap.js');

(async () => {
  const hostEl = document.createElement('div');
  document.body.appendChild(hostEl);
  const state = {
    hostEl,
    nodes: [
      { id: 'urn:rdf:fixed', uri: 'urn:rdf:fixed', title: 'RDF Object', x: 77, y: 88 },
    ],
    edges: [],
    frames: [{ id: 'f_fixed', x: 15, y: 25, width: 400, height: 300, mode: 'group' }],
  };

  const sticky = mindmap.createEphemeralNode(state, { nodeType: 'sticky', x: 500, y: 500 });
  const rootNode = mindmap.createEphemeralNode(state, { title: 'Root Idea', x: 100, y: 200 });
  rootNode.collapsed = true;
  const c1 = mindmap.spawnChildBranch(state, rootNode, { title: 'Child 1' });
  const c2 = mindmap.spawnSiblingNode(state, c1, { title: 'Child 2' });
  const gc1 = mindmap.spawnChildBranch(state, c1, { title: 'Grandchild 1' });

  const rootUnfolded = rootNode.collapsed === false;
  const descCountRoot = mindmap.getDescendantCount(state, rootNode.id);
  const descCountC1 = mindmap.getDescendantCount(state, c1.id);

  // Collapse c1 -> gc1 hidden; collapse root -> c1, c2, gc1 hidden
  const colC1 = mindmap.toggleBranchCollapse(state, c1.id);
  const hiddenAfterC1 = Array.from(mindmap.getHiddenNodeIds(state));
  const colRoot = mindmap.toggleBranchCollapse(state, rootNode.id);
  const hiddenAfterRoot = Array.from(mindmap.getHiddenNodeIds(state));
  mindmap.toggleBranchCollapse(state, rootNode.id);
  mindmap.toggleBranchCollapse(state, c1.id);

  // Cycle-safety check on synthetic cycle A <-> B
  const cycState = {
    nodes: [
      { id: 'eph_a', storage: 'ephemeral', parentId: 'eph_b', collapsed: true },
      { id: 'eph_b', storage: 'ephemeral', parentId: 'eph_a', collapsed: false },
    ],
  };
  const cycHidden = Array.from(mindmap.getHiddenNodeIds(cycState));
  const cycCount = mindmap.getDescendantCount(cycState, 'eph_a');

  // Mess up coordinates then run autoTidyTree
  c1.x = 12; c1.y = 999;
  c2.x = 14; c2.y = 1005;
  gc1.x = 18; gc1.y = 1010;
  const stickyBefore = { x: sticky.x, y: sticky.y };
  const rdfBefore = { x: state.nodes[0].x, y: state.nodes[0].y };
  const frameBefore = { x: state.frames[0].x, y: state.frames[0].y };

  const tidyRes = mindmap.autoTidyTree(state);

  const allGridSnapped = [rootNode, c1, c2, gc1].every(n => n.x % 24 === 0 && n.y % 24 === 0);
  const depthSpacingOk = (c1.x - rootNode.x) >= 312 && (gc1.x - c1.x) >= 312;
  const parentCentered = rootNode.y >= Math.min(c1.y, c2.y) && rootNode.y <= Math.max(c1.y, c2.y);
  const rdfUnmoved = state.nodes[0].x === rdfBefore.x && state.nodes[0].y === rdfBefore.y;
  const stickyUnmoved = sticky.x === stickyBefore.x && sticky.y === stickyBefore.y;
  const frameUnmoved = state.frames[0].x === frameBefore.x && state.frames[0].y === frameBefore.y;

  // Slash Palette: keyboard nav + /object live suggest
  global.apiFetch = async (url) => {
    if (url.startsWith('/api/objects/suggest')) {
      return {
        ok: true,
        json: async () => ([
          { iri: 'urn:obj:alpha', title: 'Alpha Note', typeLabel: 'Note' },
          { iri: 'urn:obj:beta', title: 'Beta Project', typeLabel: 'Project' },
        ]),
      };
    }
    return { ok: false, json: async () => [] };
  };

  let createdStickyOpts = null;
  let insertedObj = null;
  const pal1 = mindmap.openSlashPalette(state, 200, 150, 300, 400, {
    onCreateSticky: (opts) => { createdStickyOpts = opts; },
  });
  const slashMountedOnBody = pal1.parentNode === document.body;
  const search1 = pal1.querySelector('.spatial-popover-search');
  // ArrowDown once -> /sticky, then Enter
  search1.dispatchEvent({ type: 'keydown', key: 'ArrowDown' });
  search1.dispatchEvent({ type: 'keydown', key: 'Enter' });

  // Open again, choose /object mode and pick second object
  const pal2 = mindmap.openSlashPalette(state, 200, 150, 360, 420, {
    onInsertObject: (item, wx, wy) => { insertedObj = { item, wx, wy }; },
  });
  const search2 = pal2.querySelector('.spatial-popover-search');
  search2.value = 'object';
  search2.dispatchEvent({ type: 'input' });
  search2.dispatchEvent({ type: 'keydown', key: 'Enter' });
  await flushMicrotasks();
  search2.dispatchEvent({ type: 'keydown', key: 'ArrowDown' });
  search2.dispatchEvent({ type: 'keydown', key: 'Enter' });

  console.log(JSON.stringify({
    stickyColor: sticky.color,
    rootColor: rootNode.color,
    rootIdPrefix: rootNode.id.startsWith('eph_'),
    rootUnfolded,
    branchEdgesCount: state.edges.filter(e => e.edgeKind === 'mindmap-branch').length,
    c2ParentIdMatches: c2.parentId === rootNode.id,
    descCountRoot,
    descCountC1,
    colC1,
    hiddenAfterC1,
    colRoot,
    hiddenAfterRootCount: hiddenAfterRoot.length,
    cycHidden,
    cycCount,
    tidyRes,
    allGridSnapped,
    depthSpacingOk,
    parentCentered,
    rdfUnmoved,
    stickyUnmoved,
    frameUnmoved,
    createdStickyOpts,
    insertedObj,
    slashMountedOnBody,
  }));
})();
"""
    )
    assert res["slashMountedOnBody"] is True
    assert res["stickyColor"] == "amber"
    assert res["rootColor"] == "slate"
    assert res["rootIdPrefix"] is True
    assert res["rootUnfolded"] is True
    assert res["branchEdgesCount"] == 3
    assert res["c2ParentIdMatches"] is True
    assert res["descCountRoot"] == 3
    assert res["descCountC1"] == 1
    assert res["colC1"] == {"collapsed": True, "hiddenCount": 1}
    assert len(res["hiddenAfterC1"]) == 1
    assert res["colRoot"] == {"collapsed": True, "hiddenCount": 3}
    assert res["hiddenAfterRootCount"] == 3
    assert res["cycHidden"] == ["eph_b"]  # Collapsed root eph_a stays visible!
    assert res["cycCount"] == 1
    assert res["tidyRes"]["movedCount"] == 4
    assert res["allGridSnapped"] is True
    assert res["depthSpacingOk"] is True
    assert res["parentCentered"] is True
    assert res["rdfUnmoved"] is True
    assert res["stickyUnmoved"] is True
    assert res["frameUnmoved"] is True
    assert res["createdStickyOpts"]["nodeType"] == "sticky"
    assert res["insertedObj"]["item"]["iri"] == "urn:obj:beta"
    assert res["insertedObj"]["wx"] == 360


# ---------------------------------------------------------------------------
# 5. canvas-promote.js: Predicate Picker, Atomic Promote, Safe Demote, Faceted Expand
# ---------------------------------------------------------------------------


def test_canvas_promote_predicate_promote_demote_and_facets() -> None:
    """SemPKMCanvasPromote handles Predicate Picker, @slot:prom_1 atomic promote, safe 2-mode demote, and faceted expand."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const promoteMod = require('./frontend/static/js/canvas/canvas-promote.js');

(async () => {
  const hostEl = document.createElement('div');
  document.body.appendChild(hostEl);

  const rdfA = { id: 'urn:obj:a', uri: 'urn:obj:a', title: 'Alpha', x: 100, y: 100, markdown: 'Body A', marginNotes: 'Keep this note', typeLabel: 'Note' };
  const rdfB = { id: 'urn:obj:b', uri: 'urn:obj:b', title: 'Beta', x: 420, y: 100, markdown: 'Body B', typeLabel: 'Project' };
  const draft = {
    id: 'eph_draft_9',
    storage: 'ephemeral',
    nodeType: 'mindmap',
    title: 'Draft Architecture',
    markdown: 'Key design decisions',
    x: 200,
    y: 300,
  };

  const state = {
    hostEl,
    selectedNodeId: draft.id,
    selectedNodeIds: new Set([draft.id]),
    nodes: [rdfA, rdfB, draft],
    edges: [
      { id: 'eph_e1', source: draft.id, target: rdfB.id, edgeKind: 'ephemeral-link', label: '' },
    ],
  };

  const commandsLog = [];
  window.SemPKM.command = async (payload, opts) => {
    commandsLog.push({ payload, opts });
    if (Array.isArray(payload)) {
      return {
        results: [{ iri: 'urn:obj:promoted-1', command: 'object.create' }],
        event_iri: 'urn:evt:prom',
      };
    }
    return {
      results: [{ iri: payload.params.iri || payload.params.source }],
      event_iri: 'urn:evt:single',
    };
  };

  const fetchUrls = [];
  global.apiFetch = async (url, opts) => {
    fetchUrls.push({ url, body: opts && opts.body ? JSON.parse(opts.body) : null });
    if (url.startsWith('/api/canvas/suggest-predicates')) {
      return {
        ok: true,
        json: async () => ({
          predicates: [
            { predicate: 'urn:bpkm:relatesTo', label: 'Relates To', qname: 'bpkm:relatesTo', source: 'shacl' },
            { predicate: 'http://purl.org/dc/terms/references', label: 'References', qname: 'dcterms:references', source: 'common' },
          ],
        }),
      };
    }
    if (url === '/api/canvas/suggest-promotion') {
      return {
        ok: true,
        json: async () => ({
          suggestedType: { iri: 'urn:bpkm:Task', label: 'Task', icon: 'check-square', color: '#0d9488' },
          availableTypes: [
            { iri: 'urn:bpkm:Note', label: 'Note', icon: 'file-text', color: '#2563eb' },
            { iri: 'urn:bpkm:Task', label: 'Task', icon: 'check-square', color: '#0d9488' },
          ],
          suggestedProperties: [
            { path: 'http://purl.org/dc/terms/title', label: 'Title', value: 'Duplicate Title' },
            { path: 'dcterms:title', label: 'Title', value: 'Duplicate Short Title' },
            { path: 'bpkm:status', label: 'Status', value: 'In Progress', options: ['Todo', 'In Progress', 'Done'] },
          ],
          suggestedEdges: [
            { targetIri: 'urn:obj:b', targetLabel: 'Beta', predicate: 'urn:bpkm:partOf', predicateLabel: 'Part Of' },
          ],
        }),
      };
    }
    if (url.startsWith('/api/canvas/inbound-count')) {
      return {
        ok: true,
        json: async () => ({
          iri: 'urn:obj:a',
          inboundCount: 3,
          sampleSources: [{ iri: 'urn:obj:x', label: 'Spec Doc' }],
        }),
      };
    }
    if (url.startsWith('/api/canvas/expand-facets')) {
      return {
        ok: true,
        json: async () => ({
          iri: 'urn:obj:b',
          total: 3,
          facets: [
            {
              predicate: 'dcterms:references',
              label: 'references',
              direction: 'out',
              count: 2,
              items: [
                { iri: 'urn:n:1', label: 'Ref 1', typeLabel: 'Note' },
                { iri: 'urn:n:2', label: 'Ref 2', typeLabel: 'Note' },
              ],
            },
            {
              predicate: 'dcterms:isPartOf',
              label: 'part of',
              direction: 'in',
              count: 1,
              items: [
                { iri: 'urn:n:2', label: 'Ref 2', typeLabel: 'Note' },
                { iri: 'urn:n:3', label: 'Sub 3', typeLabel: 'Task' },
              ],
            },
          ],
        }),
      };
    }
    return { ok: false, json: async () => ({}) };
  };

  // 1. Predicate Picker
  let createdEdge = null;
  let createdEdgeRef = null;
  const predPop = promoteMod.openPredicatePicker(state, rdfA, rdfB, 100, 120, {
    onEdgeCreated: (e) => {
      createdEdgeRef = e;
      createdEdge = Object.assign({}, e);
    },
  });
  const predPopMountedOnBody = predPop.parentNode === document.body;
  await flushMicrotasks();
  const hasShaclBadge = !!predPop.querySelector('.spatial-badge-shacl');
  predPop.querySelector('.spatial-popover-item').click();
  await flushMicrotasks();

  // 2. Atomic Promote (@slot:prom_1)
  let promotedInfo = null;
  const anchor = document.createElement('button');
  const targetFrame = { id: 'f1', mode: 'push', assertConfig: { typeIri: 'urn:bpkm:Task', property: 'bpkm:status', value: 'In Progress' } };
  const promPop = promoteMod.openPromotePopover(state, draft, anchor, targetFrame, {
    onPromoted: (node, iri) => { promotedInfo = { id: node.id, iri, storage: node.storage, nodeType: node.nodeType, typeLabel: node.typeLabel, chips: node.shaclChips }; },
  });
  const promPopMountedOnBody = promPop.parentNode === document.body;
  await flushMicrotasks();
  const promoteFieldLabels = promPop.querySelectorAll('.spatial-popover-field span').map(el => el.textContent);
  promPop.querySelector('.spatial-popover-form').dispatchEvent({ type: 'submit' });
  await flushMicrotasks();

  const promoteBatch = commandsLog[1].payload;
  const upgradedEdgeFound = state.edges.find(e => e.source === 'urn:obj:promoted-1' && e.target === 'urn:obj:b');
  const upgradedEdge = upgradedEdgeFound ? Object.assign({}, upgradedEdgeFound) : null;

  // 3a. Safe Demote (Mode 1: Detach Local Copy — ZERO command mutation!)
  const cmdsBeforeDetach = commandsLog.length;
  let detachRes = null;
  const demPop1 = promoteMod.openDemotePopover(state, rdfA, anchor, {
    onDemoted: (n, meta) => { detachRes = { id: n.id, storage: n.storage, nodeType: n.nodeType, detachedFromUri: n.detachedFromUri, marginNotes: n.marginNotes, meta }; },
  });
  const demPopMountedOnBody = demPop1.parentNode === document.body;
  await flushMicrotasks();
  const inboundBadgeText = demPop1.querySelector('.spatial-demote-inbound-badge').textContent;
  const sampleText = demPop1.querySelector('.spatial-demote-samples').textContent;
  demPop1.querySelector('[data-mode="detach"]').click();
  await flushMicrotasks();
  const cmdsAfterDetach = commandsLog.length;

  // 3b. Explicit Demote & Archive in Store (Mode 2)
  let archiveRes = null;
  const demPop2 = promoteMod.openDemotePopover(state, rdfB, anchor, {
    onDemoted: (n, meta) => { archiveRes = { id: n.id, storage: n.storage, detachedFromUri: n.detachedFromUri, meta }; },
  });
  await flushMicrotasks();
  demPop2.querySelector('[data-mode="archive"]').click();
  await flushMicrotasks();
  const archiveCmd = commandsLog[commandsLog.length - 1].payload;

  // 4. Faceted Expand (single facet + Expand All dedup with preserved real predicates/directions)
  const facetExpansions = [];
  const facPop1 = promoteMod.openFacetedExpandPopover(state, { id: 'urn:obj:b', title: 'Beta' }, anchor, {
    onExpandItems: (node, items, facet) => facetExpansions.push({ count: items.length, label: facet.label }),
  });
  const facPopMountedOnBody = facPop1.parentNode === document.body;
  await flushMicrotasks();
  facPop1.querySelector('[data-facet-idx="0"]').click();

  const facPop2 = promoteMod.openFacetedExpandPopover(state, { id: 'urn:obj:b', title: 'Beta' }, anchor, {
    onExpandItems: (node, items, facet) => facetExpansions.push({
      count: items.length,
      label: facet.label,
      iris: items.map(i => i.iri),
      itemPredicates: items.map(i => ({ iri: i.iri, predicate: i.predicate, predicateLabel: i.predicateLabel, direction: i.direction })),
    }),
  });
  await flushMicrotasks();
  facPop2.querySelector('[data-action="expand-all"]').click();

  const suggestPromCall = fetchUrls.find(f => f.url === '/api/canvas/suggest-promotion');

  console.log(JSON.stringify({
    predPopMountedOnBody,
    promPopMountedOnBody,
    demPopMountedOnBody,
    facPopMountedOnBody,
    promoteFieldLabels,
    hasShaclBadge,
    createdEdge,
    postDemoteEdgeKind: createdEdgeRef ? createdEdgeRef.edgeKind : null,
    edgeCmd: commandsLog[0].payload,
    suggestPromConnectedIris: suggestPromCall ? suggestPromCall.body.connectedRdfIris : null,
    promoteBatch,
    promotedInfo,
    selectedRemapped: state.selectedNodeId === 'urn:obj:promoted-1',
    upgradedEdge,
    inboundBadgeText,
    sampleText,
    zeroMutationOnSafeDetach: cmdsBeforeDetach === cmdsAfterDetach,
    detachRes,
    archiveCmd,
    archiveRes,
    facetExpansions,
  }));
})();
"""
    )
    assert res["predPopMountedOnBody"] is True
    assert res["promPopMountedOnBody"] is True
    assert res["demPopMountedOnBody"] is True
    assert res["facPopMountedOnBody"] is True
    # Duplicate dcterms:title / http://purl.org/dc/terms/title skipped in suggestedProperties
    assert res["promoteFieldLabels"] == ["Title", "RDF Type", "Status"]
    assert res["hasShaclBadge"] is True
    assert res["createdEdge"]["predicate"] == "urn:bpkm:relatesTo"
    assert res["createdEdge"]["edgeKind"] == "rdf-asserted"
    assert res["postDemoteEdgeKind"] == "ephemeral-link"
    assert res["edgeCmd"] == {
        "command": "edge.create",
        "params": {"source": "urn:obj:a", "target": "urn:obj:b", "predicate": "urn:bpkm:relatesTo"},
    }
    assert res["suggestPromConnectedIris"] == ["urn:obj:b"]
    assert len(res["promoteBatch"]) == 3
    assert res["promoteBatch"][0]["command"] == "object.create"
    assert res["promoteBatch"][0]["slot"] == "prom_1"
    assert res["promoteBatch"][1] == {
        "command": "body.set",
        "params": {"iri": "@slot:prom_1", "body": "Key design decisions"},
    }
    assert res["promoteBatch"][2] == {
        "command": "edge.create",
        "params": {"source": "@slot:prom_1", "target": "urn:obj:b", "predicate": "urn:bpkm:partOf"},
    }
    assert res["promotedInfo"]["id"] == "urn:obj:promoted-1"
    assert "storage" not in res["promotedInfo"]
    assert "nodeType" not in res["promotedInfo"]
    assert res["promotedInfo"]["typeLabel"] == "Task"
    assert res["promotedInfo"]["chips"][0]["value"] == "In Progress"
    assert res["selectedRemapped"] is True
    assert res["upgradedEdge"]["edgeKind"] == "rdf-asserted"
    assert res["upgradedEdge"]["predicate"] == "urn:bpkm:partOf"
    assert "3 inbound links" in res["inboundBadgeText"]
    assert "Spec Doc" in res["sampleText"]
    assert res["zeroMutationOnSafeDetach"] is True
    assert res["detachRes"]["storage"] == "ephemeral"
    assert res["detachRes"]["nodeType"] == "mindmap"
    assert res["detachRes"]["detachedFromUri"] == "urn:obj:a"
    assert res["detachRes"]["marginNotes"] == "Keep this note"
    assert res["detachRes"]["id"].startswith("eph_")
    assert res["detachRes"]["meta"] == {"mode": "detach", "archived": False, "originalIri": "urn:obj:a"}
    assert res["archiveCmd"] == {
        "command": "object.patch",
        "params": {"iri": "urn:obj:b", "properties": {"urn:sempkm:archived": True}},
    }
    assert res["archiveRes"]["meta"] == {"mode": "archive", "archived": True, "originalIri": "urn:obj:b"}
    assert res["facetExpansions"][0] == {"count": 2, "label": "references"}
    assert res["facetExpansions"][1] == {
        "count": 3,
        "label": "Expand All",
        "iris": ["urn:n:1", "urn:n:2", "urn:n:3"],
        "itemPredicates": [
            {"iri": "urn:n:1", "predicate": "dcterms:references", "predicateLabel": "references", "direction": "out"},
            {"iri": "urn:n:2", "predicate": "dcterms:references", "predicateLabel": "references", "direction": "out"},
            {"iri": "urn:n:3", "predicate": "dcterms:isPartOf", "predicateLabel": "part of", "direction": "in"},
        ],
    }


def test_canvas_frames_mode_helper_hints_and_pull_iri_dedup() -> None:
    """+ Frame creator popover displays plain-English mode hints and refreshPullFrame deduplicates normalized IRIs."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const framesMod = require('./frontend/static/js/canvas/canvas-frames.js');

(async () => {
  const state = {
    scale: 1,
    translateX: 0,
    translateY: 0,
    nodes: [
      { id: 'legacy-1', uri: 'urn:obj:existing', title: 'Old Title', x: 48, y: 96 },
    ],
    edges: [],
    frames: [],
  };

  global.apiFetch = async (url) => {
    if (url === '/api/canvas/smart-frame/presets') {
      return { ok: true, json: async () => ({ types: [] }) };
    }
    if (url === '/api/canvas/smart-frame/query') {
      return {
        ok: true,
        json: async () => ({
          nodes: [
            { id: '<urn:obj:existing>', title: 'Updated Existing' },
            { id: 'urn:obj:fresh', title: 'Fresh Node' },
          ],
          total: 2,
        }),
      };
    }
    return { ok: true, json: async () => ({ edges: [] }) };
  };

  const anchor = document.createElement('button');
  document.body.appendChild(anchor);
  const pop = framesMod.openCreateFramePopover(state, anchor, {});
  const hintEl = pop.querySelector('[data-role="frame-mode-hint"]');
  const groupHint = hintEl ? hintEl.textContent : '';

  const tabsEl = pop.querySelector('.spatial-popover-tabs');
  tabsEl.dispatchEvent({ type: 'click', target: pop.querySelector('button[data-mode="pull"]') });
  const pullHint = hintEl ? hintEl.textContent : '';

  tabsEl.dispatchEvent({ type: 'click', target: pop.querySelector('button[data-mode="push"]') });
  const pushHint = hintEl ? hintEl.textContent : '';

  // Pull frame dedup against normalized uri
  const pullFrame = { id: 'f_pull', title: 'Pull', mode: 'pull', x: 0, y: 0, width: 580, height: 384, queryConfig: {} };
  const pullRes = await framesMod.refreshPullFrame(state, pullFrame, { onHydrateEdges: () => Promise.resolve() });

  console.log(JSON.stringify({
    groupHint,
    pullHint,
    pushHint,
    pullRes,
    nodeIds: state.nodes.map(n => n.id),
    existingTitle: state.nodes[0].title,
  }));
})();
"""
    )
    assert "Visual box to organize cards" in res["groupHint"]
    assert "Read from graph" in res["pullHint"]
    assert "Write to graph" in res["pushHint"]
    assert res["pullRes"] == {"added": 1, "updated": 1, "total": 2}
    assert res["nodeIds"] == ["legacy-1", "urn:obj:fresh"]
    assert res["existingTitle"] == "Updated Existing"


def test_meso_mode_markdown_css_no_midline_cutoff() -> None:
    """Meso mode Markdown cards must use clean scrolling (overflow-y: auto) instead of
    a fixed overflow: hidden clamp that slices lines horizontally in half."""
    css_text = (FRONTEND_DIR / "static" / "css" / "canvas.css").read_text(encoding="utf-8")
    m = re.search(
        r'\.spatial-canvas-root\[data-lod="meso"\][^{]*\.spatial-node-markdown\s*\{([^}]*)\}',
        css_text,
        re.DOTALL,
    )
    assert m is not None, "Expected Meso mode .spatial-node-markdown rule in canvas.css"
    body = m.group(1)
    assert "overflow-y: auto" in body
    assert "overflow: hidden" not in body
    assert "112px" not in body


def test_connect_create_popover_atomic_batch_and_ephemeral_draft() -> None:
    """Dragging an RDF magnetic port onto empty canvas opens Connect & Create Node,
    auto-preselects targetClass type, executes atomic @slot:new_node batch for RDF Object,
    and supports local Ephemeral Draft creation."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const promoteMod = require('./frontend/static/js/canvas/canvas-promote.js');

(async () => {
  const executedCommands = [];
  global.window.SemPKM = {
    command: async (cmdOrBatch, opts) => {
      executedCommands.push({ cmdOrBatch, opts });
      return {
        results: [
          { iri: 'urn:obj:minted-proj-1', event_iri: 'urn:sempkm:event:cc-1', command: 'object.create' },
          { iri: 'urn:edge:cc-1', event_iri: 'urn:sempkm:event:cc-1', command: 'edge.create' },
        ],
        event_iri: 'urn:sempkm:event:cc-1',
      };
    },
    refreshNavTree: () => {},
    refreshRightPane: () => {},
  };

  global.apiFetch = async (url) => {
    if (url.startsWith('/api/canvas/suggest-predicates')) {
      return {
        ok: true,
        json: async () => ({
          predicates: [
            {
              predicate: 'urn:sempkm:model:basic-pkm:project',
              label: 'Related Project',
              qname: 'bpkm:project',
              source: 'shacl',
              targetClass: 'urn:sempkm:model:basic-pkm:Project',
              targetClassLabel: 'Project',
            },
            {
              predicate: 'http://purl.org/dc/terms/references',
              label: 'References',
              qname: 'dcterms:references',
              source: 'common',
              targetClass: null,
              targetClassLabel: null,
            },
          ],
        }),
      };
    }
    if (url === '/api/canvas/smart-frame/presets') {
      return {
        ok: true,
        json: async () => ({
          types: [
            { iri: 'urn:sempkm:model:basic-pkm:Note', label: 'Note', icon: 'file-text', color: '#0d9488' },
            { iri: 'urn:sempkm:model:basic-pkm:Project', label: 'Project', icon: 'folder-kanban', color: '#2563eb' },
          ],
        }),
      };
    }
    return { ok: true, json: async () => ({}) };
  };

  const state = {
    nodes: [{ id: 'urn:obj:note-1', uri: 'urn:obj:note-1', title: 'Source Note', x: 0, y: 0 }],
    edges: [],
  };

  // 1. RDF Object creation flow
  let rdfCreated = null;
  const pop1 = promoteMod.openConnectCreatePopover(state, state.nodes[0], 420, 260, 480, 240, {
    onNodeAndEdgeCreated: (node, edge, meta) => { rdfCreated = { node, edge, meta }; },
  });
  await new Promise(r => setTimeout(r, 15));

  const preselectedType = pop1.querySelector('select[name="typeIri"]').value;
  pop1.querySelector('input[name="title"]').value = 'Q4 Roadmap';
  pop1.querySelector('.spatial-popover-form').dispatchEvent({ type: 'submit' });
  await new Promise(r => setTimeout(r, 15));

  // 2. Ephemeral Draft creation flow
  let draftCreated = null;
  const pop2 = promoteMod.openConnectCreatePopover(state, state.nodes[0], 500, 320, 600, 360, {
    onDraftAndEdgeCreated: (node, edge) => { draftCreated = { node, edge }; },
  });
  await new Promise(r => setTimeout(r, 15));
  const draftModeBtn = pop2.querySelector('button[data-create-mode="draft"]');
  draftModeBtn.dispatchEvent({ type: 'click' });
  pop2.querySelector('input[name="title"]').value = 'Scratchpad Idea';
  pop2.querySelector('.spatial-popover-form').dispatchEvent({ type: 'submit' });

  console.log(JSON.stringify({
    preselectedType,
    commandCount: executedCommands.length,
    batch: executedCommands[0] ? executedCommands[0].cmdOrBatch : null,
    undoLabel: executedCommands[0] ? executedCommands[0].opts.undoLabel : null,
    rdfCreated,
    draftCreated,
  }));
})();
"""
    )
    assert res["preselectedType"] == "urn:sempkm:model:basic-pkm:Project"
    assert res["commandCount"] == 1
    assert res["undoLabel"] == "Undo"
    assert res["batch"] == [
        {
            "command": "object.create",
            "slot": "new_node",
            "params": {
                "type": "urn:sempkm:model:basic-pkm:Project",
                "properties": {"dcterms:title": "Q4 Roadmap"},
            },
        },
        {
            "command": "edge.create",
            "params": {
                "source": "urn:obj:note-1",
                "target": "@slot:new_node",
                "predicate": "urn:sempkm:model:basic-pkm:project",
            },
        },
    ]
    assert res["rdfCreated"]["node"]["id"] == "urn:obj:minted-proj-1"
    assert res["rdfCreated"]["node"]["typeLabel"] == "Project"
    assert res["rdfCreated"]["node"]["typeColor"] == "#2563eb"
    assert res["rdfCreated"]["edge"]["edgeKind"] == "rdf-asserted"
    assert res["rdfCreated"]["meta"]["eventIri"] == "urn:sempkm:event:cc-1"
    assert res["draftCreated"]["node"]["storage"] == "ephemeral"
    assert res["draftCreated"]["node"]["title"] == "Scratchpad Idea"
    assert res["draftCreated"]["edge"]["edgeKind"] == "ephemeral-link"
    assert res["draftCreated"]["edge"]["label"] == "Related Project"


def test_edge_create_undo_and_sticky_toolbar_wiring() -> None:
    """Verify:
    1. canvas_page.html exposes 1-click Sticky toolbar button next to Draft
    2. canvas-state.js tracks undoMeta alongside undoStack (preserving eventIri)
    3. openPredicatePicker uses undoLabel='Undo' and forwards eventIri to onEdgeCreated."""
    tpl = (
        REPO_ROOT / "backend" / "app" / "templates" / "browser" / "canvas_page.html"
    ).read_text(encoding="utf-8")
    assert 'data-role="canvas-add-sticky"' in tpl
    assert 'data-action="canvas" data-canvas-op="createSticky"' in tpl

    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const stateMod = require('./frontend/static/js/canvas/canvas-state.js');
const promoteMod = require('./frontend/static/js/canvas/canvas-promote.js');

(async () => {
  const st = stateMod.createState('test-undo', null);
  st.nodes = [
    { id: 'urn:obj:a', uri: 'urn:obj:a', title: 'Alpha', x: 0, y: 0 },
    { id: 'urn:obj:b', uri: 'urn:obj:b', title: 'Beta', x: 300, y: 0 },
  ];
  stateMod.resetHistory(st);

  let seenOpts = null;
  global.window.SemPKM = {
    command: async (cmd, opts) => {
      seenOpts = opts;
      return {
        results: [{ iri: 'urn:edge:1', event_iri: 'urn:sempkm:event:edge-42', command: 'edge.create' }],
        event_iri: 'urn:sempkm:event:edge-42',
      };
    },
  };
  global.apiFetch = async () => ({
    ok: true,
    json: async () => ({
      predicates: [
        { predicate: 'http://purl.org/dc/terms/references', label: 'References', qname: 'dcterms:references', source: 'common' },
      ],
    }),
  });

  let callbackMeta = null;
  const pop = promoteMod.openPredicatePicker(st, st.nodes[0], st.nodes[1], 100, 100, {
    onEdgeCreated: (edge, meta) => {
      callbackMeta = meta;
      stateMod.pushHistory(st, { eventIri: meta.eventIri, label: 'Connected cards' });
    },
  });
  await new Promise(r => setTimeout(r, 15));
  pop.querySelector('.spatial-popover-list').dispatchEvent({
    type: 'click',
    target: pop.querySelector('.spatial-popover-item'),
  });
  await new Promise(r => setTimeout(r, 15));

  const peekBeforeUndo = stateMod.peekUndoMeta(st);
  const undoneDoc = stateMod.undo(st);
  const peekAfterUndo = stateMod.peekUndoMeta(st);

  console.log(JSON.stringify({
    undoLabel: seenOpts ? seenOpts.undoLabel : null,
    callbackMeta,
    peekBeforeUndo,
    edgesAfterUndo: undoneDoc ? undoneDoc.edges.length : -1,
    peekAfterUndo,
  }));
})();
"""
    )
    assert res["undoLabel"] == "Undo"
    assert res["callbackMeta"]["eventIri"] == "urn:sempkm:event:edge-42"
    assert res["peekBeforeUndo"]["eventIri"] == "urn:sempkm:event:edge-42"
    assert res["edgesAfterUndo"] == 0
    assert res["peekAfterUndo"] is None


