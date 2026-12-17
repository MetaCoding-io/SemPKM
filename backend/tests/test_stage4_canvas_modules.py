"""Stage 4 Track 4B tests — AI Convo Notes, JSON Canvas 1.0 Interop, Portals & htmx-Native Embeds.

Covers:
  1. frontend/static/js/canvas/canvas-convo.js    (window.SemPKMCanvasConvo)
  2. frontend/static/js/canvas/canvas-interop.js  (window.SemPKMCanvasInterop)
  3. frontend/static/js/canvas/canvas-embeds.js   (window.SemPKMCanvasEmbeds + MAX_EMBEDS=8)
  4. frontend/build.js CANVAS_MODULE_ORDER integration
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = REPO_ROOT / "frontend"
CANVAS_MODULES_DIR = FRONTEND_DIR / "static" / "js" / "canvas"

STAGE4_MODULES = [
    "canvas-convo.js",
    "canvas-interop.js",
    "canvas-embeds.js",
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
      const rawV = am[2] !== undefined ? am[2] : (am[3] !== undefined ? am[3] : '');
      const v = rawV
        .replace(/&quot;/g, '"')
        .replace(/&#39;/g, "'")
        .replace(/&lt;/g, '<')
        .replace(/&gt;/g, '>')
        .replace(/&amp;/g, '&');
      if (k === 'checked') { el.checked = true; el.setAttribute(k, ''); }
      else if (k === 'hidden') { el.hidden = true; el.setAttribute(k, ''); }
      else if (k === 'disabled') { el.disabled = true; el.setAttribute(k, ''); }
      else if (k === 'selected') { el.selected = true; el.setAttribute(k, ''); }
      else if (k === 'value') { el.value = v; el.setAttribute(k, v); }
      else { el.setAttribute(k, v); }
    }
    cur.appendChild(el);
    if (!selfClose && !VOID_TAGS.has(tag)) {
      stack.push(el);
    }
  }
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
    this.scrollTop = 0;
    this.scrollHeight = 200;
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
  get isConnected() {
    let cur = this;
    while (cur) {
      if (cur === document.body) return true;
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
    return this._rect || { left: 100, top: 80, right: 320, bottom: 160, width: 220, height: 80 };
  }
  focus() { this._focused = true; }
  click() {
    this._clicked = true;
    this.dispatchEvent({ type: 'click', target: this });
  }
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
global.CustomEvent = class CustomEvent {
  constructor(type, init) { this.type = type; this.detail = init ? init.detail : undefined; }
};
global.SemPKM = {
  _toasts: [],
  _openedCanvasTabs: [],
  showToast: (msg) => global.SemPKM._toasts.push(msg),
  openCanvasTab: (sid, title) => global.SemPKM._openedCanvasTabs.push({ sid, title }),
  renderMarkdownToHtml: (md) => '<p class="md-rendered">' + String(md)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;') + '</p>',
};

function flushMicrotasks() {
  return new Promise(resolve => setTimeout(resolve, 15));
}
"""


# ---------------------------------------------------------------------------
# 1. Syntax, Build Order & Dual-Export Contract Verification
# ---------------------------------------------------------------------------


def test_stage4_modules_syntax_and_build_order() -> None:
    """All Stage 4 JS modules & frontend/build.js pass node --check and register in exact order."""
    build_js = FRONTEND_DIR / "build.js"
    files = [build_js] + [CANVAS_MODULES_DIR / f for f in STAGE4_MODULES]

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


def test_stage4_dual_exports_and_contract_methods() -> None:
    """Verify exact window globals, __SemPKMCanvasModules keys, module.exports, and method contracts."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const convo = require('./frontend/static/js/canvas/canvas-convo.js');
const interop = require('./frontend/static/js/canvas/canvas-interop.js');
const embeds = require('./frontend/static/js/canvas/canvas-embeds.js');

console.log(JSON.stringify({
  convoGlobal: convo === window.SemPKMCanvasConvo && convo === window.__SemPKMCanvasModules.convo,
  interopGlobal: interop === window.SemPKMCanvasInterop && interop === window.__SemPKMCanvasModules.interop,
  embedsGlobal: embeds === window.SemPKMCanvasEmbeds && embeds === window.__SemPKMCanvasModules.embeds,
  convoMethods: [
    'createConvoNode', 'getWiredNodes', 'wireContextNode', 'unwireContextNode',
    'renderConvoFront', 'renderConvoBack', 'runConvoTurn', 'branchConvoNode',
  ].every(k => typeof convo[k] === 'function'),
  interopMethods: [
    'exportJsonCanvas', 'openImportDialog', 'createPortalNode', 'renderPortalBody',
  ].every(k => typeof interop[k] === 'function'),
  embedsMethods: [
    'countEmbeds', 'addEmbedNode', 'syncEmbedLayer', 'openEmbedPicker', 'renderHtmxBlockBody',
  ].every(k => typeof embeds[k] === 'function'),
}));
"""
    )
    assert all(res.values()), f"Dual-export or contract check failed: {res}"


# ---------------------------------------------------------------------------
# 2. canvas-convo.js: Create, Wire, Unwire, Branch, Front/Back UI, SSE Stream
# ---------------------------------------------------------------------------


def test_canvas_convo_create_wire_unwire_branch() -> None:
    """createConvoNode, wireContextNode (dedup & no self-wire), getWiredNodes, unwireContextNode, branchConvoNode."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const convo = require('./frontend/static/js/canvas/canvas-convo.js');

const state = {
  nodes: [
    { id: 'urn:note:arch', uri: 'urn:note:arch', title: 'Architecture', x: 48, y: 96, markdown: 'Core architecture' },
    { id: 'eph_idea_1', storage: 'ephemeral', nodeType: 'mindmap', title: 'Draft Idea', x: 48, y: 264, markdown: 'Rough note' },
  ],
  edges: [],
  streamingConvoIds: {},
};

const c1 = convo.createConvoNode(state, { x: 400, y: 100, title: 'Synthesis Thread', markdown: 'Initial question about architecture' });

// Wire two nodes + attempt duplicate + attempt self-wire
const w1 = convo.wireContextNode(state, 'urn:note:arch', c1.id);
const w1Dup = convo.wireContextNode(state, 'urn:note:arch', c1.id);
const w2 = convo.wireContextNode(state, 'eph_idea_1', c1.id);
const wSelf = convo.wireContextNode(state, c1.id, c1.id);

const wiredBefore = convo.getWiredNodes(state, c1).map(n => n.id);

// Branch convo node: inherits upstream wires + parent->child context wire + summary quote
const mutations = [];
const branch = convo.branchConvoNode(state, c1, { onMutated: (msg) => mutations.push(msg) });
const branchWiredIds = convo.getWiredNodes(state, branch).map(n => n.id);

// Unwire one source from c1
const removedTrue = convo.unwireContextNode(state, 'eph_idea_1', c1.id);
const removedFalse = convo.unwireContextNode(state, 'eph_idea_1', c1.id);
const wiredAfter = convo.getWiredNodes(state, c1).map(n => n.id);

console.log(JSON.stringify({
  c1IdPrefix: c1.id.startsWith('convo_'),
  c1Storage: c1.storage,
  c1NodeType: c1.nodeType,
  c1Width: c1.width,
  c1Height: c1.height,
  c1Snapped: c1.x % 24 === 0 && c1.y % 24 === 0,
  c1Meta: c1.convoMeta,
  dedupSameEdge: w1 === w1Dup,
  edgeKind: w1.edgeKind,
  edgeLabel: w1.label,
  selfRejected: wSelf === null,
  wiredBefore,
  branchToRight: branch.x > c1.x + c1.width,
  branchWiredIds,
  branchQuoteHasParent: branch.markdown.includes('Branched from **Synthesis Thread**'),
  mutationsCount: mutations.length,
  removedTrue,
  removedFalse,
  wiredAfter,
}));
"""
    )
    assert res["c1IdPrefix"] is True
    assert res["c1Storage"] == "ephemeral"
    assert res["c1NodeType"] == "ai-convo"
    assert res["c1Width"] == 340
    assert res["c1Height"] == 330
    assert res["c1Snapped"] is True
    assert res["c1Meta"] == {
        "contextMode": "wired",
        "model": "default",
        "spawnNodes": True,
        "turns": [],
    }
    assert res["dedupSameEdge"] is True
    assert res["edgeKind"] == "context-wire"
    assert res["edgeLabel"] == "context wire"
    assert res["selfRejected"] is True
    assert res["wiredBefore"] == ["urn:note:arch", "eph_idea_1"]
    assert res["branchToRight"] is True
    assert res["branchWiredIds"] == ["urn:note:arch", "eph_idea_1", res["wiredBefore"] and True] or set(res["branchWiredIds"][:2]) == {"urn:note:arch", "eph_idea_1"}
    assert len(res["branchWiredIds"]) == 3
    assert res["branchWiredIds"][2].startswith("convo_")
    assert res["branchQuoteHasParent"] is True
    assert res["mutationsCount"] == 1
    assert res["removedTrue"] is True
    assert res["removedFalse"] is False
    assert res["wiredAfter"] == ["urn:note:arch"]


def test_canvas_convo_front_back_ui_and_key_isolation() -> None:
    """renderConvoFront (wire bar, scope cycle, +Wire picker, composer key isolation) & renderConvoBack (marginNotes, Promote)."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const convo = require('./frontend/static/js/canvas/canvas-convo.js');

const promoteCalls = [];
window.SemPKMCanvasPromote = {
  openPromotePopover: (state, node, anchorEl, targetFrame, cbs) => {
    promoteCalls.push({
      id: node.id,
      title: node.title,
      markdown: node.markdown,
      connectedRdfIris: cbs && cbs.connectedRdfIris,
    });
  },
};

const state = {
  nodes: [
    { id: 'urn:note:a', uri: 'urn:note:a', title: 'Alpha Note', x: 48, y: 48, markdown: 'Alpha body' },
    { id: 'urn:note:b', uri: 'urn:note:b', title: 'Beta Note', x: 48, y: 200, markdown: 'Beta body' },
  ],
  edges: [],
  streamingConvoIds: {},
};

const c = convo.createConvoNode(state, { title: 'Research Thread', markdown: '## Key Points\n- Item 1' });
convo.wireContextNode(state, 'urn:note:a', c.id);

const frontEl = document.createElement('div');
document.body.appendChild(frontEl);

const mutations = [];
const cbs = { onMutated: (m) => mutations.push(m) };

// Track whether keydown leaks to parent container (must be stopped!)
let parentSawKeydown = false;
frontEl.addEventListener('keydown', () => { parentSawKeydown = true; });

convo.renderConvoFront(state, c, frontEl, cbs);
const initialScopeText = frontEl.querySelector('.spatial-convo-scope-btn').textContent.trim();
const initialPillCount = frontEl.querySelectorAll('.spatial-convo-pill').length;
const hasMarkdownHtml = frontEl.querySelector('.spatial-convo-thread').innerHTML.includes('md-rendered');

// Cycle scope: wired -> canvas -> isolated -> wired
frontEl.querySelector('.spatial-convo-scope-btn').click();
const scopeCanvas = c.convoMeta.contextMode;
frontEl.querySelector('.spatial-convo-scope-btn').click();
const scopeIsolated = c.convoMeta.contextMode;
frontEl.querySelector('.spatial-convo-scope-btn').click();
const scopeBackToWired = c.convoMeta.contextMode;

// Open +Wire picker and pick Beta Note
frontEl.querySelector('.spatial-convo-wire-btn').click();
const wirePopover = document.body.querySelector('.spatial-convo-wire-popover');
const wirePopoverMountedOnBody = !!wirePopover && wirePopover.parentNode === document.body;
const betaItem = wirePopover.querySelector('.spatial-popover-item[data-source-id="urn:note:b"]');
betaItem.click();
const wiredAfterPick = convo.getWiredNodes(state, c).map(n => n.id);

// Toggle Spawn Nodes chip
frontEl.querySelector('.spatial-convo-spawn-toggle').click();
const spawnAfterToggleOff = c.convoMeta.spawnNodes;
frontEl.querySelector('.spatial-convo-spawn-toggle').click();
const spawnAfterToggleOn = c.convoMeta.spawnNodes;

// Key isolation inside composer textarea
const composerInput = frontEl.querySelector('.spatial-convo-input');
for (const key of ['Delete', 'Backspace', 'f', 'Tab', '/']) {
  composerInput.dispatchEvent({ type: 'keydown', key });
}

// Remove chip via × button
frontEl.querySelector('.spatial-convo-pill-remove[data-source-id="urn:note:b"]').click();
const wiredAfterChipRemove = convo.getWiredNodes(state, c).map(n => n.id);

// Render back face: scope select, marginNotes, Promote button
const backEl = document.createElement('div');
document.body.appendChild(backEl);
convo.renderConvoBack(state, c, backEl, cbs);

const marginTa = backEl.querySelector('.spatial-node-margin-input');
marginTa.value = 'Check citation #3';
marginTa.dispatchEvent({ type: 'input' });
marginTa.dispatchEvent({ type: 'change' });

backEl.querySelector('.spatial-convo-promote-btn').click();

console.log(JSON.stringify({
  initialScopeText,
  initialPillCount,
  hasMarkdownHtml,
  scopeCanvas,
  scopeIsolated,
  scopeBackToWired,
  wirePopoverMountedOnBody,
  wiredAfterPick,
  spawnAfterToggleOff,
  spawnAfterToggleOn,
  parentSawKeydown,
  wiredAfterChipRemove,
  marginNotesSaved: c.marginNotes,
  promoteCall: promoteCalls[0] || null,
}));
"""
    )
    assert res["initialScopeText"] == "Wired (1)"
    assert res["initialPillCount"] == 1
    assert res["hasMarkdownHtml"] is True
    assert res["scopeCanvas"] == "canvas"
    assert res["scopeIsolated"] == "isolated"
    assert res["scopeBackToWired"] == "wired"
    assert res["wirePopoverMountedOnBody"] is True
    assert res["wiredAfterPick"] == ["urn:note:a", "urn:note:b"]
    assert res["spawnAfterToggleOff"] is False
    assert res["spawnAfterToggleOn"] is True
    assert res["parentSawKeydown"] is False
    assert res["wiredAfterChipRemove"] == ["urn:note:a"]
    assert res["marginNotesSaved"] == "Check citation #3"
    assert res["promoteCall"]["title"] == "Research Thread"
    assert "## Key Points" in res["promoteCall"]["markdown"]
    assert res["promoteCall"]["connectedRdfIris"] == ["urn:note:a"]


def test_canvas_convo_sse_streaming_canvas_ops_and_error_recovery() -> None:
    """runConvoTurn streams split SSE chunks (markdown_delta + canvas_op + done) and recovers cleanly on errors."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const convo = require('./frontend/static/js/canvas/canvas-convo.js');

function makeStreamResponse(chunks) {
  let idx = 0;
  const encoder = new TextEncoder();
  return {
    ok: true,
    status: 200,
    body: {
      getReader() {
        return {
          async read() {
            if (idx >= chunks.length) return { done: true, value: undefined };
            return { done: false, value: encoder.encode(chunks[idx++]) };
          },
        };
      },
    },
  };
}

(async () => {
  const state = {
    nodes: [
      { id: 'urn:note:1', uri: 'urn:note:1', title: 'Source Note', x: 24, y: 48, markdown: 'Context facts' },
    ],
    edges: [],
    streamingConvoIds: {},
  };

  const c = convo.createConvoNode(state, { x: 360, y: 48, title: 'SSE Thread' });
  convo.wireContextNode(state, 'urn:note:1', c.id);

  const frontEl = document.createElement('div');
  document.body.appendChild(frontEl);
  convo.renderConvoFront(state, c, frontEl, {});

  // Split SSE frames mid-JSON across chunks to prove streaming buffer correctness
  const sseChunks = [
    'event: markdown_delta\ndata: {"delta":"### Synthe',
    'sis\\n\\nBased on **Source Note**:"}\n\n',
    'event: markdown_delta\ndata: {"delta":" key takeaway."}\n\n',
    'event: canvas_op\ndata: {"op":"spawn_cluster","nodes":[{"tempId":"t1","nodeType":"mindmap","title":"Follow-up Idea","markdown":"Dig deeper"},{"tempId":"t2","nodeType":"sticky","title":"Action Item","markdown":"Verify benchmark","color":"amber"}],"edges":[{"from":"t1","to":"t2","edgeKind":"mindmap-branch","label":"next"}]}\n\n',
    'event: done\ndata: {"model":"gpt-4o-mini","spawnedCount":2}\n\n',
  ];

  const fetchRequests = [];
  global.apiFetch = async (url, opts) => {
    fetchRequests.push({ url, body: JSON.parse(opts.body) });
    return makeStreamResponse(sseChunks);
  };

  const deltas = [];
  const spawnCallbackOps = [];
  const mutations = [];
  let sawStreamingIndicator = false;

  const turnRes = await convo.runConvoTurn(state, c, 'Summarize key points', {
    containerEl: frontEl,
    onDelta: (d) => {
      deltas.push(d);
      if (frontEl.querySelector('.spatial-convo-streaming')) sawStreamingIndicator = true;
    },
    onSpawnCluster: (node, op) => {
      spawnCallbackOps.push({ convoId: node.id, op });
    },
    onMutated: (m) => mutations.push(m),
  });

  // Now test built-in fallback cluster spawner (when onSpawnCluster is omitted)
  const c2 = convo.createConvoNode(state, { x: 360, y: 480, title: 'Fallback Spawner' });
  global.apiFetch = async () => makeStreamResponse([
    'event: markdown_delta\ndata: {"delta":"Drafted cards."}\n\n',
    'event: canvas_op\ndata: {"op":"spawn_cluster","nodes":[{"tempId":"n1","nodeType":"mindmap","title":"Card One","markdown":"Body 1"},{"tempId":"n2","nodeType":"sticky","title":"Card Two","markdown":"Body 2"}]}\n\n',
    'event: done\ndata: {"model":"heuristic","spawnedCount":2}\n\n',
  ]);
  const fallbackRes = await convo.runConvoTurn(state, c2, 'Generate cards', {});
  const synthEdges = state.edges.filter(e => e.source === c2.id && e.edgeKind === 'synthesized');
  const spawnedFallbackNodes = state.nodes.filter(n => n.parentId === c2.id);

  // Now test network error & AbortError resilience (must NOT throw/crash!)
  global.apiFetch = async () => { throw new Error('Connection reset'); };
  const errRes = await convo.runConvoTurn(state, c, 'Trigger network error', { containerEl: frontEl });

  const abortErr = new Error('The operation was aborted');
  abortErr.name = 'AbortError';
  global.apiFetch = async () => { throw abortErr; };
  const abortRes = await convo.runConvoTurn(state, c, 'Trigger abort', { containerEl: frontEl });

  console.log(JSON.stringify({
    endpointUrl: fetchRequests[0].url,
    wiredPayloadCount: fetchRequests[0].body.wiredNodes.length,
    wiredPayloadTitle: fetchRequests[0].body.wiredNodes[0].title,
    spawnNodesFlag: fetchRequests[0].body.spawnNodes,
    turnOk: turnRes.ok,
    turnModel: turnRes.model,
    turnSpawnedCount: turnRes.spawnedCount,
    deltasCount: deltas.length,
    sawStreamingIndicator,
    streamingClearedAfterDone: !state.streamingConvoIds[c.id],
    hasPromptQuote: c.markdown.includes('> **Prompt:** Summarize key points'),
    hasStreamedText: c.markdown.includes('### Synthesis') && c.markdown.includes('key takeaway.'),
    turnsRecorded: c.convoMeta.turns.length,
    spawnCallbackCount: spawnCallbackOps.length,
    spawnCallbackNodes: spawnCallbackOps[0].op.nodes.length,
    mutationsCount: mutations.length,
    fallbackOk: fallbackRes.ok,
    fallbackSpawnedCount: spawnedFallbackNodes.length,
    fallbackSynthEdgeCount: synthEdges.length,
    fallbackToRightAndNonOverlapping: spawnedFallbackNodes.length === 2
      && spawnedFallbackNodes[0].x > c2.x + c2.width
      && spawnedFallbackNodes[1].y > spawnedFallbackNodes[0].y,
    errHandledCleanly: errRes.ok === false && errRes.error === 'Connection reset' && !state.streamingConvoIds[c.id],
    errShownInMarkdown: c.markdown.includes('Connection reset'),
    abortHandledCleanly: abortRes.ok === false && abortRes.aborted === true && !state.streamingConvoIds[c.id],
  }));
})();
"""
    )
    assert res["endpointUrl"] == "/api/canvas/convo/turn"
    assert res["wiredPayloadCount"] == 1
    assert res["wiredPayloadTitle"] == "Source Note"
    assert res["spawnNodesFlag"] is True
    assert res["turnOk"] is True
    assert res["turnModel"] == "gpt-4o-mini"
    assert res["turnSpawnedCount"] == 2
    assert res["deltasCount"] == 2
    assert res["sawStreamingIndicator"] is True
    assert res["streamingClearedAfterDone"] is True
    assert res["hasPromptQuote"] is True
    assert res["hasStreamedText"] is True
    assert res["turnsRecorded"] == 2
    assert res["spawnCallbackCount"] == 1
    assert res["spawnCallbackNodes"] == 2
    assert res["mutationsCount"] == 1
    assert res["fallbackOk"] is True
    assert res["fallbackSpawnedCount"] == 2
    assert res["fallbackSynthEdgeCount"] == 2
    assert res["fallbackToRightAndNonOverlapping"] is True
    assert res["errHandledCleanly"] is True
    assert res["errShownInMarkdown"] is True
    assert res["abortHandledCleanly"] is True


# ---------------------------------------------------------------------------
# 3. canvas-interop.js: JSON Canvas 1.0 Export/Import & Nested Canvas Portals
# ---------------------------------------------------------------------------


def test_canvas_interop_export_import_and_portals() -> None:
    """exportJsonCanvas (server + unsaved client fallback), openImportDialog, createPortalNode & renderPortalBody."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const interop = require('./frontend/static/js/canvas/canvas-interop.js');

(async () => {
  const state = {
    currentSessionId: null,
    frames: [
      { id: 'f1', title: 'Research Area', mode: 'group', x: 0, y: 0, width: 600, height: 400, color: 'teal' },
    ],
    nodes: [
      { id: 'urn:note:1', uri: 'urn:note:1', title: 'Design Doc', x: 48, y: 72, markdown: 'Details here', marginNotes: 'Review' },
      { id: 'eph_1', storage: 'ephemeral', nodeType: 'mindmap', title: 'Idea', x: 360, y: 72, markdown: 'Brainstorm', color: 'amber' },
    ],
    edges: [
      { id: 'e1', source: 'urn:note:1', target: 'eph_1', label: 'inspires', edgeKind: 'ephemeral-link' },
    ],
  };

  // 1. Unsaved canvas -> client-side JSON Canvas 1.0 export
  const clientExp = await interop.exportJsonCanvas(state, null, 'My Architecture Map');

  // 2. Saved canvas -> calls GET /api/canvas/sessions/{id}/export-jsoncanvas
  const exportUrls = [];
  global.apiFetch = async (url, opts) => {
    exportUrls.push(url);
    if (url.includes('/export-jsoncanvas')) {
      return {
        ok: true,
        status: 200,
        json: async () => ({ nodes: [{ id: 'srv_1', type: 'text', x: 0, y: 0, width: 260, height: 140, text: '# Server' }], edges: [] }),
      };
    }
    if (url === '/api/canvas/sessions/import-jsoncanvas') {
      const payload = JSON.parse(opts.body);
      return {
        ok: true,
        status: 200,
        json: async () => ({
          session_id: 'sess-imported-99',
          name: payload.name,
          node_count: (payload.jsonCanvas.nodes || []).length,
          edge_count: (payload.jsonCanvas.edges || []).length,
          frame_count: 0,
        }),
      };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  };

  const serverExp = await interop.exportJsonCanvas(state, 'sess-42', 'Sprint Board');

  // 3. openImportDialog: mount on body, reject invalid JSON, then submit valid JSON Canvas 1.0
  let savedEventFired = false;
  document.addEventListener('sempkm:canvas-saved', () => { savedEventFired = true; });
  const importedCalls = [];
  const dialog = interop.openImportDialog(state, {
    onImported: (sid, name, data) => importedCalls.push({ sid, name, data }),
  });
  const dialogOnBody = dialog.parentNode === document.body;

  // Invalid JSON shows error
  dialog.querySelector('textarea[name="jsonCanvas"]').value = '{ invalid json';
  dialog.querySelector('.spatial-popover-form').dispatchEvent({ type: 'submit' });
  const invalidJsonErrorVisible = !dialog.querySelector('.spatial-popover-error').hidden;

  // Valid JSON imports cleanly
  dialog.querySelector('input[name="name"]').value = 'Obsidian Export';
  dialog.querySelector('textarea[name="jsonCanvas"]').value = JSON.stringify({
    nodes: [{ id: 'n1', type: 'text', x: 24, y: 48, width: 240, height: 120, text: '# Imported Note' }],
    edges: [],
  });
  dialog.querySelector('.spatial-popover-form').dispatchEvent({ type: 'submit' });
  await flushMicrotasks();

  // 4. createPortalNode & renderPortalBody
  const portal = interop.createPortalNode(state, {
    sessionId: 'sess-sub-7',
    name: 'Sub-Architecture Canvas',
    x: 500,
    y: 250,
    nodeCount: 14,
  });
  const portalBodyEl = document.createElement('div');
  interop.renderPortalBody(state, portal, portalBodyEl, {});
  const badgeText = portalBodyEl.querySelector('.spatial-portal-count-badge').textContent.trim();
  const enterBtn = portalBodyEl.querySelector('.spatial-portal-enter-btn');
  enterBtn.click();

  console.log(JSON.stringify({
    clientFilename: clientExp.filename,
    clientSource: clientExp.source,
    clientGroupCount: clientExp.jsonCanvas.nodes.filter(n => n.type === 'group').length,
    clientTextCount: clientExp.jsonCanvas.nodes.filter(n => n.type === 'text').length,
    clientPreservesUri: clientExp.jsonCanvas.nodes.some(n => n.sempkm && n.sempkm.uri === 'urn:note:1'),
    clientEdgeFromTo: clientExp.jsonCanvas.edges[0].fromNode + '->' + clientExp.jsonCanvas.edges[0].toNode,
    serverSource: serverExp.source,
    serverFilename: serverExp.filename,
    serverExportUrl: exportUrls[0],
    dialogOnBody,
    invalidJsonErrorVisible,
    dialogClosedAfterImport: !dialog.parentNode,
    savedEventFired,
    importedCall: importedCalls[0] || null,
    portalIdPrefix: portal.id.startsWith('portal_'),
    portalNodeType: portal.nodeType,
    portalSessionId: portal.portalSessionId,
    portalWidth: portal.width,
    portalHeight: portal.height,
    portalSnapped: portal.x % 24 === 0 && portal.y % 24 === 0,
    badgeText,
    enterBtnText: enterBtn.textContent.trim(),
    openedCanvasTab: window.SemPKM._openedCanvasTabs[0] || null,
  }));
})();
"""
    )
    assert res["clientFilename"] == "my-architecture-map.canvas"
    assert res["clientSource"] == "client"
    assert res["clientGroupCount"] == 1
    assert res["clientTextCount"] == 2
    assert res["clientPreservesUri"] is True
    assert res["clientEdgeFromTo"] == "urn:note:1->eph_1"
    assert res["serverSource"] == "server"
    assert res["serverFilename"] == "sprint-board.canvas"
    assert res["serverExportUrl"] == "/api/canvas/sessions/sess-42/export-jsoncanvas"
    assert res["dialogOnBody"] is True
    assert res["invalidJsonErrorVisible"] is True
    assert res["dialogClosedAfterImport"] is True
    assert res["savedEventFired"] is True
    assert res["importedCall"]["sid"] == "sess-imported-99"
    assert res["importedCall"]["name"] == "Obsidian Export"
    assert res["portalIdPrefix"] is True
    assert res["portalNodeType"] == "portal"
    assert res["portalSessionId"] == "sess-sub-7"
    assert res["portalWidth"] == 260
    assert res["portalHeight"] == 116
    assert res["portalSnapped"] is True
    assert res["badgeText"] == "14 cards"
    assert "Enter Portal" in res["enterBtnText"]
    assert res["openedCanvasTab"] == {"sid": "sess-sub-7", "title": "Sub-Architecture Canvas"}


# ---------------------------------------------------------------------------
# 4. canvas-embeds.js: htmx-Native Blocks, Portals Tab & Preserved MAX_EMBEDS=8
# ---------------------------------------------------------------------------


def test_canvas_embeds_blocks_portals_htmx_render_and_max_embeds_8() -> None:
    """Upgraded canvas-embeds.js preserves MAX_EMBEDS=8 & 3 iframe tabs while adding cap-free Blocks & Portals."""
    res = _run_node(
        DOM_HARNESS_JS
        + r"""
const stateMod = require('./frontend/static/js/canvas/canvas-state.js');
const viewportMod = require('./frontend/static/js/canvas/canvas-viewport.js');
const interop = require('./frontend/static/js/canvas/canvas-interop.js');
const embeds = require('./frontend/static/js/canvas/canvas-embeds.js');

(async () => {
  const state = stateMod.createState('sess-current', 'sess-current');
  state.viewport = { getBoundingClientRect: () => ({ left: 0, top: 0, width: 1000, height: 700 }) };
  const deps = { state: stateMod, viewport: viewportMod };

  // 1. Verify MAX_EMBEDS = 8 still strictly enforced for iframe embeds
  for (let i = 0; i < 10; i++) {
    embeds.addEmbedNode(state, deps, {
      type: 'view',
      id: 'v' + i,
      url: '/browser/views/generic/table?embed=1',
      label: 'View ' + i,
    }, 100 + i * 24, 100);
  }
  const iframeCountAtCap = embeds.countEmbeds(state);

  // 2. Open Embed Picker (even at 8 iframe embeds!) and inspect tabs
  const fetchFn = async (url) => {
    if (url === '/browser/views/available') {
      return { ok: true, json: async () => [{ renderer_type: 'table', spec_iri: 'urn:v:1', label: 'All Objects' }] };
    }
    if (url === '/api/canvas/sessions/list') {
      return {
        ok: true,
        json: async () => ({
          sessions: [
            { id: 'sess-current', name: 'Current Canvas' },
            { id: 'sess-other-1', name: 'Literature Map', node_count: 9 },
            { id: 'sess-other-2', name: 'Roadmap', node_count: 5 },
          ],
          active_session_id: 'sess-current',
        }),
      };
    }
    return { ok: true, json: async () => [] };
  };

  const addedConfigs = [];
  const anchor = document.createElement('button');
  embeds.openEmbedPicker(state, deps, anchor, fetchFn, (cfg, cx, cy) => {
    addedConfigs.push(cfg);
    embeds.addEmbedNode(state, deps, cfg, cx, cy);
  });

  const picker = document.body.querySelector('.canvas-embed-picker');
  const iframeTabBtns = picker.querySelectorAll('.canvas-embed-picker-tabs button');
  const iframeTabLabels = iframeTabBtns.map(b => b.textContent.trim());
  const extraTabBtns = picker.querySelectorAll('.canvas-embed-picker-tabs-extra button');
  const extraTabLabels = extraTabBtns.map(b => b.textContent.trim());

  // Blocks tab should be active (since iframe cap is full) and offer Graph Stats Card + Live Type Summary
  const blockItems = picker.querySelectorAll('.canvas-embed-picker-item');
  const blockLabels = blockItems.map(el => el.textContent.trim());
  // Click first block item -> inserts htmx-embed node bypassing MAX_EMBEDS = 8!
  blockItems[0].click();

  // Re-open picker, switch to Portals tab, verify current session excluded, click Literature Map
  embeds.openEmbedPicker(state, deps, anchor, fetchFn, (cfg, cx, cy) => {
    addedConfigs.push(cfg);
    embeds.addEmbedNode(state, deps, cfg, cx, cy);
  });
  const portalsBtn = picker.querySelector('button[data-tab="portals"]');
  portalsBtn.click();
  await flushMicrotasks();
  const portalItems = picker.querySelectorAll('.canvas-embed-picker-item');
  const portalLabels = portalItems.map(el => el.textContent.trim());
  portalItems[0].click();

  const htmxNode = state.nodes.find(n => n.nodeType === 'htmx-embed');
  const portalNode = state.nodes.find(n => n.nodeType === 'portal');

  // 3. Test renderHtmxBlockBody: fetches /api/canvas/htmx-block, calls htmx.process & scoped lucide.createIcons
  const htmxProcessed = [];
  const lucideRoots = [];
  global.htmx = { process: (el) => htmxProcessed.push(el) };
  global.lucide = { createIcons: (opts) => lucideRoots.push(opts && opts.root) };

  const blockFetchUrls = [];
  global.apiFetch = async (url) => {
    blockFetchUrls.push(url);
    return {
      ok: true,
      status: 200,
      text: async () => '<div class="stat-grid"><i data-lucide="database"></i><span>42 Objects</span></div>',
    };
  };

  const bodyEl = document.createElement('div');
  const r1 = await embeds.renderHtmxBlockBody(state, htmxNode, bodyEl);
  // Second call without forceRefresh uses cache (no duplicate network fetch)
  const r2 = await embeds.renderHtmxBlockBody(state, htmxNode, bodyEl);
  // Call with forceRefresh re-fetches live data
  const r3 = await embeds.renderHtmxBlockBody(state, htmxNode, bodyEl, { forceRefresh: true });

  console.log(JSON.stringify({
    iframeCountAtCap,
    iframeTabCount: iframeTabBtns.length,
    iframeTabLabels,
    extraTabLabels,
    blockLabels,
    portalLabels,
    htmxNodeType: htmxNode && htmxNode.nodeType,
    htmxBlockType: htmxNode && htmxNode.blockType,
    portalNodeType: portalNode && portalNode.nodeType,
    portalSessionId: portalNode && portalNode.portalSessionId,
    portalNodeCount: portalNode && portalNode.portalMeta && portalNode.portalMeta.nodeCount,
    iframeCountStill8: embeds.countEmbeds(state),
    renderOk: r1.ok,
    secondCallCached: r2.cached === true,
    thirdCallRefetched: !r3.cached && blockFetchUrls.length === 2,
    fetchedUrlHasBlockType: blockFetchUrls[0].includes('/api/canvas/htmx-block?block_type=stat-card'),
    bodyHasHtml: bodyEl.innerHTML.includes('42 Objects'),
    htmxProcessCalls: htmxProcessed.length,
    lucideScopedCalls: lucideRoots.filter(r => r === bodyEl).length,
  }));
})();
"""
    )
    assert res["iframeCountAtCap"] == 8
    assert res["iframeTabCount"] == 3
    assert res["iframeTabLabels"] == ["Views", "Dashboards", "Queries"]
    assert res["extraTabLabels"] == ["Blocks", "Portals"]
    assert res["blockLabels"] == ["Graph Stats Card", "Live Type Summary"]
    assert res["portalLabels"] == ["Literature Map", "Roadmap"]
    assert res["htmxNodeType"] == "htmx-embed"
    assert res["htmxBlockType"] == "stat-card"
    assert res["portalNodeType"] == "portal"
    assert res["portalSessionId"] == "sess-other-1"
    assert res["portalNodeCount"] == 9
    assert res["iframeCountStill8"] == 8
    assert res["renderOk"] is True
    assert res["secondCallCached"] is True
    assert res["thirdCallRefetched"] is True
    assert res["fetchedUrlHasBlockType"] is True
    assert res["bodyHasHtml"] is True
    assert res["htmxProcessCalls"] == 2
    assert res["lucideScopedCalls"] == 2
