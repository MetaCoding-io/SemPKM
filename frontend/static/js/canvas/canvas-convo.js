/**
 * SemPKM Spatial Canvas — AI Convo Notes UI, Visual Context Wiring & Streaming canvas_ops Consumer
 *
 * Exposes window.SemPKMCanvasConvo (and __SemPKMCanvasModules.convo / module.exports):
 *   - createConvoNode(state, opts)
 *   - getWiredNodes(state, convoNode)
 *   - wireContextNode(state, sourceNodeId, convoNodeId)
 *   - unwireContextNode(state, sourceNodeId, convoNodeId)
 *   - renderConvoFront(state, node, containerEl, callbacks)
 *   - renderConvoBack(state, node, containerEl, callbacks)
 *   - runConvoTurn(state, convoNode, promptText, callbacks)
 *   - branchConvoNode(state, parentConvoNode, callbacks)
 */
(function (root) {
  'use strict';

  var GRID = 24;
  var DEFAULT_CONVO_W = 340;
  var DEFAULT_CONVO_H = 330;
  var DEFAULT_SPAWN_W = 260;
  var DEFAULT_SPAWN_H = 140;
  var BRANCH_GAP_X = 96;
  var STACK_GAP_Y = 168;

  var CONTEXT_MODES = ['wired', 'canvas', 'isolated'];

  var SVG_X = '<svg class="spatial-icon spatial-icon-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

  var convoCounter = 0;
  var wireCounter = 0;
  var spawnCounter = 0;

  function snap(value) {
    return Math.round(Number(value || 0) / GRID) * GRID;
  }

  function nextConvoId() {
    convoCounter += 1;
    return 'convo_' + Date.now().toString(36) + '_' + convoCounter + '_' + Math.random().toString(36).slice(2, 6);
  }

  function nextWireId() {
    wireCounter += 1;
    return 'cw_' + Date.now().toString(36) + '_' + wireCounter + '_' + Math.random().toString(36).slice(2, 6);
  }

  function nextSpawnId() {
    spawnCounter += 1;
    return 'eph_' + Date.now().toString(36) + '_' + spawnCounter + '_' + Math.random().toString(36).slice(2, 6);
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function looksLikeIri(value) {
    if (!value || typeof value !== 'string') return false;
    return value.indexOf('http://') === 0 || value.indexOf('https://') === 0 || value.indexOf('urn:') === 0;
  }

  function getApiFetch() {
    if (typeof root.apiFetch === 'function') return root.apiFetch;
    if (typeof fetch === 'function') return fetch;
    return function () { return Promise.reject(new Error('fetch unavailable')); };
  }

  function getStreamingFetch() {
    if (typeof root.apiFetch === 'function') return root.apiFetch;
    if (typeof fetch === 'function') return fetch;
    return function () { return Promise.reject(new Error('fetch unavailable')); };
  }

  function dismissActivePopover() {
    if (root.__sempkmActiveCanvasPopover && typeof root.__sempkmActiveCanvasPopover.close === 'function') {
      try { root.__sempkmActiveCanvasPopover.close(); } catch (_) {}
    }
  }

  function registerActivePopover(el, closeFn) {
    dismissActivePopover();
    root.__sempkmActiveCanvasPopover = { el: el, close: closeFn };
  }

  function ensureConvoMeta(node) {
    if (!node) return { contextMode: 'wired', model: 'default', spawnNodes: true, turns: [] };
    if (!node.convoMeta || typeof node.convoMeta !== 'object') {
      node.convoMeta = {
        contextMode: 'wired',
        model: 'default',
        spawnNodes: true,
        turns: [],
      };
    } else {
      if (CONTEXT_MODES.indexOf(node.convoMeta.contextMode) === -1) {
        node.convoMeta.contextMode = 'wired';
      }
      if (!node.convoMeta.model) node.convoMeta.model = 'default';
      if (typeof node.convoMeta.spawnNodes !== 'boolean') node.convoMeta.spawnNodes = true;
      if (!Array.isArray(node.convoMeta.turns)) node.convoMeta.turns = [];
    }
    return node.convoMeta;
  }

  function findNodeById(state, id) {
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].id === id) return nodes[i];
    }
    return null;
  }

  function hasOverlap(state, x, y, width, height) {
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    var w = width || DEFAULT_SPAWN_W;
    var h = height || DEFAULT_SPAWN_H;
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      var nw = Number(n.width || 260);
      var nh = Number(n.height || 140);
      if (x < n.x + nw - 12 && x + w > n.x + 12 && y < n.y + nh - 12 && y + h > n.y + 12) {
        return true;
      }
    }
    return false;
  }

  function findFreeY(state, x, startY, width, height) {
    var y = snap(startY);
    var step = Math.max(STACK_GAP_Y, snap((height || DEFAULT_SPAWN_H) + 24));
    var guard = 0;
    while (hasOverlap(state, x, y, width, height) && guard < 80) {
      y = snap(y + step);
      guard += 1;
    }
    return y;
  }

  function renderMarkdownSafe(state, markdownText) {
    if (!markdownText || !String(markdownText).trim()) return '';
    var text = String(markdownText);

    if (root.SemPKM && typeof root.SemPKM.renderMarkdownToHtml === 'function') {
      try {
        var rendered = root.SemPKM.renderMarkdownToHtml(text);
        if (rendered !== null && rendered !== undefined) return rendered;
      } catch (_) {}
    }

    var nodesMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.nodes;
    if (nodesMod && typeof nodesMod.renderMarkdown === 'function') {
      try {
        return nodesMod.renderMarkdown(state, text);
      } catch (_) {}
    }

    if (typeof globalThis !== 'undefined' && globalThis.marked && typeof globalThis.marked.parse === 'function') {
      try {
        var html = globalThis.marked.parse(text);
        if (typeof DOMPurify !== 'undefined' && typeof DOMPurify.sanitize === 'function') {
          html = DOMPurify.sanitize(html);
        }
        return html;
      } catch (_) {}
    }

    // Lightweight clean fallback for offline / minimal Node VM environments
    var escaped = escapeHtml(text);
    escaped = escaped.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    escaped = escaped.replace(/\*([^*]+)\*/g, '<em>$1</em>');
    return escaped.replace(/\n/g, '<br>');
  }

  function enhanceLinksSafe(state, el) {
    var nodesMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.nodes;
    if (nodesMod && typeof nodesMod.enhanceRenderedLinks === 'function') {
      try { nodesMod.enhanceRenderedLinks(state, el); } catch (_) {}
    }
  }

  function isStreaming(state, nodeId) {
    return !!(state && state.streamingConvoIds && state.streamingConvoIds[nodeId]);
  }

  function formatScopeLabel(contextMode, wiredCount) {
    if (contextMode === 'canvas') return 'Canvas';
    if (contextMode === 'isolated') return 'Isolated';
    return 'Wired (' + wiredCount + ')';
  }

  /**
   * 1. Create a new AI Convo Note node and push it to state.nodes.
   */
  function createConvoNode(state, opts) {
    if (!state) return null;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    var o = opts || {};
    var contextMode = CONTEXT_MODES.indexOf(o.contextMode) !== -1 ? o.contextMode : 'wired';
    var node = {
      id: o.id || nextConvoId(),
      storage: 'ephemeral',
      nodeType: 'ai-convo',
      x: snap(o.x !== undefined ? o.x : 120),
      y: snap(o.y !== undefined ? o.y : 120),
      width: Number(o.width || DEFAULT_CONVO_W),
      height: Number(o.height || DEFAULT_CONVO_H),
      title: o.title || 'AI Convo Note',
      uri: '',
      markdown: o.markdown !== undefined ? String(o.markdown) : '',
      collapsed: false,
      convoMeta: {
        contextMode: contextMode,
        model: o.model || 'default',
        spawnNodes: o.spawnNodes !== false,
        turns: Array.isArray(o.turns) ? o.turns.slice() : [],
      },
    };
    state.nodes.push(node);
    return node;
  }

  /**
   * 2. Return upstream nodes wired into convoNode via edgeKind === 'context-wire'.
   */
  function getWiredNodes(state, convoNode) {
    if (!state || !convoNode) return [];
    var targetId = typeof convoNode === 'string' ? convoNode : convoNode.id;
    if (!targetId) return [];
    var edges = Array.isArray(state.edges) ? state.edges : [];
    var result = [];
    var seen = Object.create(null);

    for (var i = 0; i < edges.length; i++) {
      var e = edges[i];
      if (!e || e.edgeKind !== 'context-wire' || e.target !== targetId) continue;
      if (!e.source || e.source === targetId || seen[e.source]) continue;
      var srcNode = findNodeById(state, e.source);
      if (srcNode) {
        seen[e.source] = true;
        result.push(srcNode);
      }
    }
    return result;
  }

  /**
   * 3. Deduplicated helper adding a context-wire edge from sourceNodeId -> convoNodeId.
   */
  function wireContextNode(state, sourceNodeId, convoNodeId) {
    if (!state || !sourceNodeId || !convoNodeId) return null;
    if (sourceNodeId === convoNodeId) return null;
    if (!Array.isArray(state.edges)) state.edges = [];

    for (var i = 0; i < state.edges.length; i++) {
      var e = state.edges[i];
      if (e && e.edgeKind === 'context-wire' && e.source === sourceNodeId && e.target === convoNodeId) {
        return e;
      }
    }

    var edge = {
      id: nextWireId(),
      source: sourceNodeId,
      target: convoNodeId,
      edgeKind: 'context-wire',
      label: 'context wire',
    };
    state.edges.push(edge);
    return edge;
  }

  /**
   * 4. Remove matching context-wire edge(s) and return boolean.
   */
  function unwireContextNode(state, sourceNodeId, convoNodeId) {
    if (!state || !Array.isArray(state.edges) || !sourceNodeId || !convoNodeId) return false;
    var before = state.edges.length;
    state.edges = state.edges.filter(function (e) {
      return !(e && e.edgeKind === 'context-wire' && e.source === sourceNodeId && e.target === convoNodeId);
    });
    return state.edges.length < before;
  }

  /**
   * Quick popover picker to wire another canvas node into convoNode.
   */
  function openWireNodePicker(state, convoNode, anchorEl, onPicked) {
    dismissActivePopover();
    if (!state || !convoNode || typeof document === 'undefined' || !document.body) return null;

    var wiredIds = Object.create(null);
    var wired = getWiredNodes(state, convoNode);
    for (var wi = 0; wi < wired.length; wi++) {
      wiredIds[wired[wi].id] = true;
    }

    var candidates = (state.nodes || []).filter(function (n) {
      return n && n.id !== convoNode.id && !wiredIds[n.id] && n.nodeType !== 'embed';
    });

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-convo-wire-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Wire Context Node');

    var rect = (anchorEl && typeof anchorEl.getBoundingClientRect === 'function')
      ? anchorEl.getBoundingClientRect()
      : { left: 200, bottom: 140 };
    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    var left = Math.max(12, Math.min(vw - 292, Number(rect.left || 200)));
    var top = Math.max(12, Math.min(vh - 280, Number(rect.bottom || 140) + 6));
    popover.style.position = 'fixed';
    popover.style.left = Math.round(left) + 'px';
    popover.style.top = Math.round(top) + 'px';

    var listHtml;
    if (candidates.length === 0) {
      listHtml = '<div class="spatial-popover-empty">All eligible canvas cards are already wired</div>';
    } else {
      listHtml = candidates.map(function (c) {
        var badge = c.nodeType === 'ai-convo'
          ? 'AI Convo'
          : (c.storage === 'ephemeral' ? 'Draft' : (c.typeLabel || 'RDF'));
        return '<button type="button" class="spatial-popover-item" data-source-id="' + escapeHtml(c.id) + '" role="option">'
          + '<span class="spatial-popover-item-title">' + escapeHtml(c.title || c.id) + '</span>'
          + '<span class="spatial-popover-badge">' + escapeHtml(badge) + '</span>'
          + '</button>';
      }).join('');
    }

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Wire Context Card</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-popover-list" role="listbox">', listHtml, '</div>',
    ].join('');

    document.body.appendChild(popover);

    function close() {
      if (popover.parentNode) popover.parentNode.removeChild(popover);
      document.removeEventListener('pointerdown', onOutside, true);
      document.removeEventListener('keydown', onKeyDown, true);
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    function onOutside(e) {
      if (popover.contains && popover.contains(e.target)) return;
      if (anchorEl && anchorEl.contains && anchorEl.contains(e.target)) return;
      close();
    }
    function onKeyDown(e) {
      if (e && e.key === 'Escape') {
        e.preventDefault();
        close();
      }
    }

    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    registerActivePopover(popover, close);

    var closeBtn = popover.querySelector('.spatial-popover-close');
    if (closeBtn) closeBtn.addEventListener('click', close);

    var listEl = popover.querySelector('.spatial-popover-list');
    if (listEl) {
      listEl.addEventListener('click', function (e) {
        var btn = e.target && e.target.closest ? e.target.closest('.spatial-popover-item') : null;
        if (!btn) return;
        var srcId = btn.dataset ? btn.dataset.sourceId : btn.getAttribute('data-source-id');
        if (!srcId) return;
        var edge = wireContextNode(state, srcId, convoNode.id);
        close();
        if (edge && typeof onPicked === 'function') {
          onPicked(srcId, edge);
        }
      });
    }

    return popover;
  }

  /**
   * Helper to refresh just the thread HTML inside an already-rendered AI Convo card.
   */
  function updateLiveThreadDom(state, node, containerEl) {
    var host = containerEl;
    if (!host && state && state.nodeElements && typeof state.nodeElements.get === 'function') {
      host = state.nodeElements.get(node.id) || null;
    }
    if (!host || typeof host.querySelector !== 'function') return;

    var threadEl = host.querySelector('.spatial-convo-thread');
    if (!threadEl) return;

    var streaming = isStreaming(state, node.id);
    var mdHtml = renderMarkdownSafe(state, node.markdown || '');
    var contentHtml = mdHtml
      ? '<div class="spatial-node-markdown spatial-convo-markdown">' + mdHtml + '</div>'
      : '<div class="spatial-convo-empty">Wire cards above or ask a question below to grow this Markdown thread\u2026</div>';
    if (streaming) {
      contentHtml += '<div class="spatial-convo-streaming" role="status" aria-live="polite">Streaming response\u2026</div>';
    }
    threadEl.innerHTML = contentHtml;
    enhanceLinksSafe(state, threadEl);

    if (typeof threadEl.scrollHeight === 'number') {
      threadEl.scrollTop = threadEl.scrollHeight;
    }

    var runBtn = host.querySelector('.spatial-convo-run-btn');
    if (runBtn) {
      runBtn.disabled = streaming;
      runBtn.textContent = streaming ? 'Running\u2026' : 'Run';
    }
  }

  /**
   * 5. Render the AI Convo card front face (Context Wire Bar, Markdown Thread, Inline Composer).
   */
  function renderConvoFront(state, node, containerEl, callbacks) {
    if (!state || !node || !containerEl) return null;
    var cb = callbacks || {};
    var meta = ensureConvoMeta(node);
    var wired = getWiredNodes(state, node);
    var streaming = isStreaming(state, node.id);

    // Preserve unsent prompt text across incremental re-renders
    var prevInput = typeof containerEl.querySelector === 'function'
      ? containerEl.querySelector('.spatial-convo-input')
      : null;
    var preservedDraft = prevInput ? String(prevInput.value || '') : '';

    var chipsHtml = wired.map(function (w) {
      return '<span class="spatial-convo-pill" data-wired-id="' + escapeHtml(w.id) + '">'
        + '<span class="spatial-convo-pill-label">' + escapeHtml(w.title || w.id) + '</span>'
        + '<button type="button" class="spatial-convo-pill-remove" data-source-id="' + escapeHtml(w.id) + '" title="Unwire context" aria-label="Unwire ' + escapeHtml(w.title || w.id) + '">\u00d7</button>'
        + '</span>';
    }).join('');

    var scopeLabel = formatScopeLabel(meta.contextMode, wired.length);
    var mdHtml = renderMarkdownSafe(state, node.markdown || '');
    var threadInner = mdHtml
      ? '<div class="spatial-node-markdown spatial-convo-markdown">' + mdHtml + '</div>'
      : '<div class="spatial-convo-empty">Wire cards above or ask a question below to grow this Markdown thread\u2026</div>';
    if (streaming) {
      threadInner += '<div class="spatial-convo-streaming" role="status" aria-live="polite">Streaming response\u2026</div>';
    }

    var spawnActiveCls = meta.spawnNodes ? ' is-active' : '';

    containerEl.innerHTML = [
      '<div class="spatial-convo-context-bar">',
        '<button type="button" class="spatial-convo-scope-btn" data-context-mode="', escapeHtml(meta.contextMode), '" title="Click to cycle context scope">',
          escapeHtml(scopeLabel),
        '</button>',
        '<div class="spatial-convo-pills">', chipsHtml, '</div>',
        '<button type="button" class="spatial-convo-wire-btn" title="Wire another canvas card as context">+ Wire</button>',
      '</div>',
      '<div class="spatial-convo-thread">', threadInner, '</div>',
      '<div class="spatial-convo-composer">',
        '<textarea class="spatial-convo-input" rows="2" placeholder="Ask about wired notes\u2026 (Enter to run)" aria-label="AI Convo prompt"></textarea>',
        '<div class="spatial-convo-composer-actions">',
          '<button type="button" class="spatial-convo-spawn-toggle', spawnActiveCls, '" aria-pressed="', meta.spawnNodes ? 'true' : 'false', '" title="Allow AI to synthesize draft cards to the right">\u2726 Spawn Nodes</button>',
          '<div class="spatial-convo-composer-right">',
            '<button type="button" class="spatial-convo-branch-btn" title="Fork a branched AI Convo Note">Branch \u2197</button>',
            '<button type="button" class="spatial-convo-run-btn"', (streaming ? ' disabled' : ''), '>', (streaming ? 'Running\u2026' : 'Run'), '</button>',
          '</div>',
        '</div>',
      '</div>',
    ].join('');

    var threadEl = containerEl.querySelector('.spatial-convo-thread');
    if (threadEl) enhanceLinksSafe(state, threadEl);

    var inputEl = containerEl.querySelector('.spatial-convo-input');
    if (inputEl && preservedDraft) {
      inputEl.value = preservedDraft;
    }

    // Stop pointerdown propagation inside interactive controls so typing/clicking never starts a card drag
    var interactiveAreas = [
      containerEl.querySelector('.spatial-convo-context-bar'),
      containerEl.querySelector('.spatial-convo-composer'),
    ];
    for (var ia = 0; ia < interactiveAreas.length; ia++) {
      if (interactiveAreas[ia]) {
        interactiveAreas[ia].addEventListener('pointerdown', function (e) {
          e.stopPropagation();
        });
      }
    }

    // Scope cycle button
    var scopeBtn = containerEl.querySelector('.spatial-convo-scope-btn');
    if (scopeBtn) {
      scopeBtn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        var idx = CONTEXT_MODES.indexOf(meta.contextMode);
        meta.contextMode = CONTEXT_MODES[(idx + 1) % CONTEXT_MODES.length];
        renderConvoFront(state, node, containerEl, cb);
        if (typeof cb.onMutated === 'function') {
          cb.onMutated('Context scope: ' + meta.contextMode);
        }
      });
    }

    // Removable wired-node chips
    var pillsWrap = containerEl.querySelector('.spatial-convo-pills');
    if (pillsWrap) {
      pillsWrap.addEventListener('click', function (e) {
        var rmBtn = e.target && e.target.closest ? e.target.closest('.spatial-convo-pill-remove') : null;
        if (!rmBtn) return;
        e.preventDefault();
        e.stopPropagation();
        var srcId = rmBtn.dataset ? rmBtn.dataset.sourceId : rmBtn.getAttribute('data-source-id');
        if (srcId && unwireContextNode(state, srcId, node.id)) {
          renderConvoFront(state, node, containerEl, cb);
          if (typeof cb.onMutated === 'function') {
            cb.onMutated('Unwired context node');
          }
        }
      });
    }

    // + Wire button
    var wireBtn = containerEl.querySelector('.spatial-convo-wire-btn');
    if (wireBtn) {
      wireBtn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        openWireNodePicker(state, node, wireBtn, function (srcId) {
          var srcNode = findNodeById(state, srcId);
          renderConvoFront(state, node, containerEl, cb);
          if (typeof cb.onMutated === 'function') {
            cb.onMutated('Wired context: ' + ((srcNode && srcNode.title) || srcId));
          }
        });
      });
    }

    // Spawn Nodes toggle chip
    var spawnBtn = containerEl.querySelector('.spatial-convo-spawn-toggle');
    if (spawnBtn) {
      spawnBtn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        meta.spawnNodes = !meta.spawnNodes;
        spawnBtn.classList.toggle('is-active', meta.spawnNodes);
        spawnBtn.setAttribute('aria-pressed', meta.spawnNodes ? 'true' : 'false');
        if (typeof cb.onMutated === 'function') {
          cb.onMutated(meta.spawnNodes ? 'Spawn Nodes enabled' : 'Spawn Nodes disabled');
        }
      });
    }

    // Submit helper
    function submitPrompt() {
      if (!inputEl) return;
      var text = String(inputEl.value || '').trim();
      if (!text || isStreaming(state, node.id)) return;
      inputEl.value = '';
      var turnCallbacks = Object.assign({}, cb, { containerEl: containerEl });
      runConvoTurn(state, node, text, turnCallbacks);
    }

    // Composer keyboard isolation (NEVER leak Delete/Backspace/F/Tab// to canvas!)
    if (inputEl) {
      inputEl.addEventListener('keydown', function (e) {
        e.stopPropagation();
        if (e.key === 'Enter' && (!e.shiftKey || e.metaKey || e.ctrlKey)) {
          e.preventDefault();
          submitPrompt();
        }
      });
    }

    // Run button
    var runBtn = containerEl.querySelector('.spatial-convo-run-btn');
    if (runBtn) {
      runBtn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        submitPrompt();
      });
    }

    // Branch ↗ button
    var branchBtn = containerEl.querySelector('.spatial-convo-branch-btn');
    if (branchBtn) {
      branchBtn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        branchConvoNode(state, node, cb);
      });
    }

    return containerEl;
  }

  /**
   * 6. Render the 3D flipped back face for an AI Convo Note.
   */
  function renderConvoBack(state, node, containerEl, callbacks) {
    if (!state || !node || !containerEl) return null;
    var cb = callbacks || {};
    var meta = ensureConvoMeta(node);
    var wired = getWiredNodes(state, node);

    var wiredListHtml;
    if (wired.length === 0) {
      wiredListHtml = '<div class="spatial-convo-wired-empty">No context cards wired yet. Drag a port onto this card or click + Wire on the front.</div>';
    } else {
      wiredListHtml = wired.map(function (w) {
        var kind = w.nodeType === 'ai-convo'
          ? 'AI Convo'
          : (w.storage === 'ephemeral' ? 'Draft' : (w.typeLabel || 'RDF'));
        return '<div class="spatial-convo-wired-row" data-wired-id="' + escapeHtml(w.id) + '">'
          + '<span class="spatial-convo-wired-badge">' + escapeHtml(kind) + '</span>'
          + '<span class="spatial-convo-wired-title">' + escapeHtml(w.title || w.id) + '</span>'
          + '<button type="button" class="spatial-convo-wired-remove" data-source-id="' + escapeHtml(w.id) + '" title="Remove context wire" aria-label="Remove ' + escapeHtml(w.title || w.id) + '">\u00d7</button>'
          + '</div>';
      }).join('');
    }

    containerEl.innerHTML = [
      '<div class="spatial-convo-back-section">',
        '<label class="spatial-convo-back-label">',
          '<span>Context Scope</span>',
          '<select class="spatial-convo-scope-select">',
            '<option value="wired"', (meta.contextMode === 'wired' ? ' selected' : ''), '>Wired Nodes Only</option>',
            '<option value="canvas"', (meta.contextMode === 'canvas' ? ' selected' : ''), '>Whole Canvas</option>',
            '<option value="isolated"', (meta.contextMode === 'isolated' ? ' selected' : ''), '>Isolated (No Context)</option>',
          '</select>',
        '</label>',
      '</div>',
      '<div class="spatial-convo-back-section">',
        '<div class="spatial-convo-back-heading">Wired Context Sources (', wired.length, ')</div>',
        '<div class="spatial-convo-wired-list">', wiredListHtml, '</div>',
      '</div>',
      '<div class="spatial-node-margin-wrap">',
        '<label class="spatial-node-margin-label">Margin Notes</label>',
        '<textarea class="spatial-node-margin-input" rows="3" placeholder="Add private margin annotations\u2026">', escapeHtml(node.marginNotes || ''), '</textarea>',
      '</div>',
      '<div class="spatial-convo-back-actions">',
        '<button type="button" class="spatial-convo-promote-btn">\u2191 Promote Thread to RDF Note</button>',
      '</div>',
    ].join('');

    // Stop pointerdown propagation on interactive elements
    var controls = containerEl.querySelectorAll('select, textarea, button');
    for (var ci = 0; ci < controls.length; ci++) {
      controls[ci].addEventListener('pointerdown', function (e) { e.stopPropagation(); });
    }

    // Scope select
    var scopeSelect = containerEl.querySelector('.spatial-convo-scope-select');
    if (scopeSelect) {
      scopeSelect.addEventListener('change', function (e) {
        e.stopPropagation();
        var nextMode = scopeSelect.value;
        if (CONTEXT_MODES.indexOf(nextMode) !== -1) {
          meta.contextMode = nextMode;
          if (typeof cb.onMutated === 'function') {
            cb.onMutated('Context scope: ' + nextMode);
          }
        }
      });
    }

    // Wired context remove buttons
    var wiredListEl = containerEl.querySelector('.spatial-convo-wired-list');
    if (wiredListEl) {
      wiredListEl.addEventListener('click', function (e) {
        var btn = e.target && e.target.closest ? e.target.closest('.spatial-convo-wired-remove') : null;
        if (!btn) return;
        e.preventDefault();
        e.stopPropagation();
        var srcId = btn.dataset ? btn.dataset.sourceId : btn.getAttribute('data-source-id');
        if (srcId && unwireContextNode(state, srcId, node.id)) {
          renderConvoBack(state, node, containerEl, cb);
          if (typeof cb.onMutated === 'function') {
            cb.onMutated('Unwired context node');
          }
        }
      });
    }

    // Margin annotations textarea
    var marginInput = containerEl.querySelector('.spatial-node-margin-input');
    if (marginInput) {
      marginInput.value = node.marginNotes || '';
      marginInput.addEventListener('keydown', function (e) {
        e.stopPropagation();
      });
      marginInput.addEventListener('input', function () {
        var val = String(marginInput.value || '');
        if (val.length > 0) {
          node.marginNotes = val;
        } else {
          delete node.marginNotes;
        }
      });
      marginInput.addEventListener('change', function () {
        if (typeof cb.onMutated === 'function') {
          cb.onMutated('Updated margin notes');
        }
      });
    }

    // Promote Thread to RDF Note button
    var promoteBtn = containerEl.querySelector('.spatial-convo-promote-btn');
    if (promoteBtn) {
      promoteBtn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        var connectedRdfIris = getWiredNodes(state, node)
          .filter(function (w) { return w.storage !== 'ephemeral' && w.nodeType !== 'embed' && looksLikeIri(w.id); })
          .map(function (w) { return w.id; });

        var promoteMod = root.SemPKMCanvasPromote
          || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.promote)
          || null;

        if (promoteMod && typeof promoteMod.openPromotePopover === 'function') {
          promoteMod.openPromotePopover(state, node, promoteBtn, null, {
            connectedRdfIris: connectedRdfIris,
            onPromoted: function (promotedNode, mintedIri) {
              if (typeof cb.onPromoted === 'function') {
                cb.onPromoted(promotedNode, mintedIri);
              } else if (typeof cb.onMutated === 'function') {
                cb.onMutated('Promoted AI Convo to RDF Note');
              }
            },
          });
        } else if (typeof cb.onPromote === 'function') {
          cb.onPromote(node, promoteBtn, connectedRdfIris);
        }
      });
    }

    return containerEl;
  }

  /**
   * Collect serialized context nodes according to convoNode.convoMeta.contextMode.
   */
  function collectContextPayload(state, convoNode) {
    var meta = ensureConvoMeta(convoNode);
    if (meta.contextMode === 'isolated') return [];
    var sourceNodes = meta.contextMode === 'canvas'
      ? (state.nodes || []).filter(function (n) { return n && n.id !== convoNode.id && n.nodeType !== 'embed'; })
      : getWiredNodes(state, convoNode);

    return sourceNodes.map(function (n) {
      var item = {
        id: n.id,
        title: n.title || n.id,
        nodeType: n.nodeType || (n.storage === 'ephemeral' ? 'mindmap' : 'rdf'),
        markdown: String(n.markdown || '').slice(0, 4000),
      };
      if (n.uri) item.uri = n.uri;
      if (n.typeLabel) item.typeLabel = n.typeLabel;
      if (n.typeIri) item.typeIri = n.typeIri;
      if (n.marginNotes) item.marginNotes = String(n.marginNotes).slice(0, 1000);
      if (Array.isArray(n.shaclChips) && n.shaclChips.length > 0) item.shaclChips = n.shaclChips;
      return item;
    });
  }

  /**
   * Default collision-free cluster spawner used when callbacks.onSpawnCluster is not supplied.
   */
  function spawnClusterFallback(state, convoNode, op) {
    if (!state || !convoNode || !op) return { nodes: [], edges: [] };
    var srcAiMod = root.SemPKMCanvasSourcesAi
      || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.sourcesAi)
      || null;
    if (srcAiMod && typeof srcAiMod.applyTentativeCanvasOp === 'function') {
      return srcAiMod.applyTentativeCanvasOp(state, convoNode, op, null);
    }
    if (!Array.isArray(op.nodes)) return { nodes: [], edges: [] };
    if (!Array.isArray(state.nodes)) state.nodes = [];
    if (!Array.isArray(state.edges)) state.edges = [];

    var batchId = String(op.batchId || ('ai_batch_' + Date.now().toString(36)));
    var baseX = snap(Number(convoNode.x || 0) + Number(convoNode.width || DEFAULT_CONVO_W) + BRANCH_GAP_X);
    var cursorY = snap(Number(convoNode.y || 0));
    var tempToReal = Object.create(null);
    var spawnedNodes = [];
    var spawnedEdges = [];

    for (var i = 0; i < op.nodes.length; i++) {
      var spec = op.nodes[i];
      if (!spec || typeof spec !== 'object') continue;
      var nType = spec.nodeType === 'sticky' ? 'sticky' : 'mindmap';
      var y = findFreeY(state, baseX, cursorY, DEFAULT_SPAWN_W, DEFAULT_SPAWN_H);
      cursorY = y + STACK_GAP_Y;

      var created = {
        id: nextSpawnId(),
        storage: 'ephemeral',
        nodeType: nType,
        x: baseX,
        y: y,
        title: String(spec.title || 'Synthesized Idea'),
        markdown: String(spec.markdown || ''),
        uri: '',
        parentId: convoNode.id,
        collapsed: false,
        color: spec.color || (nType === 'sticky' ? 'amber' : 'teal'),
        tentative: true,
        provenance: 'ai',
        tentativeBatchId: batchId,
      };
      if (spec.suggestedRdfType) created.suggestedRdfType = String(spec.suggestedRdfType);

      state.nodes.push(created);
      spawnedNodes.push(created);
      if (spec.tempId) tempToReal[spec.tempId] = created.id;

      var synthEdge = {
        id: 'synth_' + convoNode.id + '->' + created.id,
        source: convoNode.id,
        target: created.id,
        edgeKind: 'synthesized',
        label: 'synthesized',
        tentative: true,
        provenance: 'ai',
        batchId: batchId,
      };
      state.edges.push(synthEdge);
      spawnedEdges.push(synthEdge);
    }

    if (Array.isArray(op.edges)) {
      for (var ei = 0; ei < op.edges.length; ei++) {
        var es = op.edges[ei];
        if (!es) continue;
        var rawFrom = String(es.from || es.source || '').trim();
        var rawTo = String(es.to || es.target || '').trim();
        var rawFromLower = rawFrom.toLowerCase();
        var fromId = (rawFromLower === 'root' || rawFromLower === 'convo')
          ? convoNode.id
          : (tempToReal[rawFrom] || rawFrom);
        var toId = tempToReal[rawTo] || rawTo;
        if (!fromId || !toId || fromId === toId) continue;

        // If an explicit root/convo edge targets a newly spawned card, refine the default synthesized edge instead of duplicating it
        var existingEdge = null;
        for (var exi = 0; exi < state.edges.length; exi++) {
          if (state.edges[exi].source === fromId && state.edges[exi].target === toId) {
            existingEdge = state.edges[exi];
            break;
          }
        }
        if (existingEdge) {
          if (es.label) existingEdge.label = String(es.label);
          if (es.edgeKind) existingEdge.edgeKind = es.edgeKind;
          continue;
        }

        var extraEdge = {
          id: 'synth_e_' + fromId + '->' + toId + '_' + ei,
          source: fromId,
          target: toId,
          edgeKind: es.edgeKind || 'synthesized',
          label: String(es.label || ''),
          tentative: true,
          provenance: 'ai',
          batchId: batchId,
        };
        state.edges.push(extraEdge);
        spawnedEdges.push(extraEdge);
      }
    }

    return { nodes: spawnedNodes, edges: spawnedEdges };
  }

  /**
   * Parse SSE event blocks from a text buffer, invoking onEvent(eventName, dataStr)
   * and returning the remaining incomplete trailing fragment.
   */
  function parseSseChunks(buffer, onEvent, flushAll) {
    var normalized = String(buffer || '').replace(/\r\n/g, '\n');
    var blocks = normalized.split('\n\n');
    var remainder = flushAll ? '' : blocks.pop();

    for (var i = 0; i < blocks.length; i++) {
      var rawBlock = blocks[i];
      if (!rawBlock || !rawBlock.trim()) continue;
      var lines = rawBlock.split('\n');
      var eventName = 'message';
      var dataLines = [];
      for (var li = 0; li < lines.length; li++) {
        var line = lines[li];
        if (!line || line.charAt(0) === ':') continue;
        if (line.indexOf('event:') === 0) {
          eventName = line.slice(6).trim();
        } else if (line.indexOf('data:') === 0) {
          var payload = line.slice(5);
          if (payload.charAt(0) === ' ') payload = payload.slice(1);
          dataLines.push(payload);
        }
      }
      if (dataLines.length > 0) {
        onEvent(eventName, dataLines.join('\n'));
      }
    }

    return remainder;
  }

  /**
   * 7. Stream an AI Convo turn via POST /api/canvas/convo/turn SSE.
   */
  function runConvoTurn(state, convoNode, promptText, callbacks) {
    var cb = callbacks || {};
    var cleanPrompt = String(promptText == null ? '' : promptText).trim();
    if (!state || !convoNode || !cleanPrompt) {
      return Promise.resolve({ ok: false, error: 'Empty prompt' });
    }

    var meta = ensureConvoMeta(convoNode);
    if (!state.streamingConvoIds || typeof state.streamingConvoIds !== 'object') {
      state.streamingConvoIds = {};
    }
    if (state.streamingConvoIds[convoNode.id]) {
      return Promise.resolve({ ok: false, error: 'Turn already in progress' });
    }

    state.streamingConvoIds[convoNode.id] = true;

    var separator = (convoNode.markdown && convoNode.markdown.trim().length > 0) ? '\n\n---\n\n' : '';
    convoNode.markdown = (convoNode.markdown || '') + separator + '> **Prompt:** ' + cleanPrompt + '\n\n';
    updateLiveThreadDom(state, convoNode, cb.containerEl);

    var requestBody = {
      prompt: cleanPrompt,
      wiredNodes: collectContextPayload(state, convoNode),
      history: meta.turns.slice(-12),
      contextMode: meta.contextMode,
      model: meta.model === 'default' ? null : meta.model,
      spawnNodes: meta.spawnNodes !== false,
    };

    var assistantAccum = '';
    var doneInfo = null;
    var spawnedCount = 0;
    var streamError = null;

    function handleSseEvent(eventName, dataStr) {
      var parsed = null;
      try {
        parsed = JSON.parse(dataStr);
      } catch (_) {
        if (eventName === 'markdown_delta') {
          parsed = { delta: dataStr };
        } else {
          return;
        }
      }

      if (eventName === 'markdown_delta') {
        var delta = parsed && typeof parsed.delta === 'string' ? parsed.delta : '';
        if (delta) {
          assistantAccum += delta;
          convoNode.markdown = (convoNode.markdown || '') + delta;
          updateLiveThreadDom(state, convoNode, cb.containerEl);
          if (typeof cb.onDelta === 'function') {
            cb.onDelta(delta, convoNode);
          }
        }
      } else if (eventName === 'canvas_op') {
        if (parsed && typeof parsed === 'object') {
          var opNodes = Array.isArray(parsed.nodes) ? parsed.nodes.length : 0;
          spawnedCount += opNodes;
          if (typeof cb.onSpawnCluster === 'function') {
            cb.onSpawnCluster(convoNode, parsed);
          } else {
            spawnClusterFallback(state, convoNode, parsed);
          }
        }
      } else if (eventName === 'done') {
        doneInfo = parsed || {};
      } else if (eventName === 'error') {
        streamError = (parsed && (parsed.error || parsed.message || parsed.detail)) || 'Streaming error';
      }
    }

    var fetchOpts = {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Accept': 'text/event-stream',
      },
      body: JSON.stringify(requestBody),
      silent: true,
    };
    if (cb.signal) fetchOpts.signal = cb.signal;

    return Promise.resolve()
      .then(function () {
        return getStreamingFetch()('/api/canvas/convo/turn', fetchOpts);
      })
      .then(function (response) {
        if (!response || (typeof response.ok === 'boolean' && !response.ok)) {
          var statusCode = response ? response.status : 'network';
          throw new Error('AI Convo request failed (' + statusCode + ')');
        }

        // ReadableStream SSE path
        if (response.body && typeof response.body.getReader === 'function') {
          var reader = response.body.getReader();
          var decoder = (typeof TextDecoder !== 'undefined') ? new TextDecoder('utf-8') : null;
          var sseBuffer = '';

          function readNext() {
            return reader.read().then(function (chunk) {
              if (chunk.done) {
                if (decoder) {
                  sseBuffer += decoder.decode();
                }
                if (sseBuffer.trim()) {
                  parseSseChunks(sseBuffer, handleSseEvent, true);
                }
                return;
              }
              var piece = '';
              if (typeof chunk.value === 'string') {
                piece = chunk.value;
              } else if (chunk.value && decoder) {
                piece = decoder.decode(chunk.value, { stream: true });
              } else if (chunk.value && typeof Buffer !== 'undefined') {
                piece = Buffer.from(chunk.value).toString('utf8');
              }
              sseBuffer = parseSseChunks(sseBuffer + piece, handleSseEvent, false);
              return readNext();
            });
          }

          return readNext();
        }

        // Fallback for environments where response.text() is returned instead of ReadableStream
        if (typeof response.text === 'function') {
          return response.text().then(function (fullText) {
            parseSseChunks(fullText, handleSseEvent, true);
          });
        }
      })
      .then(function () {
        delete state.streamingConvoIds[convoNode.id];

        if (streamError) {
          convoNode.markdown = (convoNode.markdown || '') + '\n\n> *Error: ' + streamError + '*';
          updateLiveThreadDom(state, convoNode, cb.containerEl);
          if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast('AI Convo error: ' + streamError);
          }
          if (typeof cb.onMutated === 'function') cb.onMutated('AI Convo turn failed');
          return { ok: false, error: streamError, spawnedCount: spawnedCount };
        }

        var nowIso = new Date().toISOString();
        var usedModel = (doneInfo && doneInfo.model) || meta.model || 'default';
        var finalSpawned = (doneInfo && typeof doneInfo.spawnedCount === 'number')
          ? Math.max(doneInfo.spawnedCount, spawnedCount)
          : spawnedCount;

        meta.turns.push({ role: 'user', content: cleanPrompt, ts: nowIso });
        meta.turns.push({
          role: 'assistant',
          content: assistantAccum.trim(),
          model: usedModel,
          spawnedCount: finalSpawned,
          ts: nowIso,
        });

        updateLiveThreadDom(state, convoNode, cb.containerEl);

        if (typeof cb.onRecordHistory === 'function') {
          cb.onRecordHistory();
        } else if (!cb.onMutated && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.state && typeof root.__SemPKMCanvasModules.state.pushHistory === 'function') {
          root.__SemPKMCanvasModules.state.pushHistory(state);
        }

        if (typeof cb.onScheduleAutoSave === 'function') {
          cb.onScheduleAutoSave();
        }

        if (typeof cb.onMutated === 'function') {
          cb.onMutated('AI Convo turn completed');
        }

        return {
          ok: true,
          model: usedModel,
          spawnedCount: finalSpawned,
          markdown: assistantAccum,
          done: doneInfo,
        };
      })
      .catch(function (err) {
        delete state.streamingConvoIds[convoNode.id];
        var isAbort = !!(err && (err.name === 'AbortError' || String(err.message || '').toLowerCase().indexOf('abort') !== -1));
        var msg = isAbort
          ? 'Generation cancelled.'
          : ((err && err.message) ? err.message : 'Unable to reach AI Convo service.');

        convoNode.markdown = (convoNode.markdown || '') + '\n\n> *Error: ' + msg + '*';
        updateLiveThreadDom(state, convoNode, cb.containerEl);

        if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
          root.SemPKM.showToast(msg);
        }
        if (typeof cb.onError === 'function') {
          cb.onError(err, msg, convoNode);
        }
        if (typeof cb.onMutated === 'function') {
          cb.onMutated('AI Convo error');
        }

        return { ok: false, error: msg, aborted: isAbort };
      });
  }

  /**
   * 8. Fork a child AI Convo Note to the right of parentConvoNode,
   *    inheriting all upstream context-wires + wiring parent -> child.
   */
  function branchConvoNode(state, parentConvoNode, callbacks) {
    if (!state || !parentConvoNode) return null;
    var cb = callbacks || {};
    var parentMeta = ensureConvoMeta(parentConvoNode);
    var parentW = Number(parentConvoNode.width || DEFAULT_CONVO_W);
    var parentH = Number(parentConvoNode.height || DEFAULT_CONVO_H);

    var childX = snap(Number(parentConvoNode.x || 0) + parentW + BRANCH_GAP_X);
    var childY = findFreeY(state, childX, Number(parentConvoNode.y || 0), DEFAULT_CONVO_W, DEFAULT_CONVO_H);

    // Compact summary quote from parent markdown
    var rawParentMd = String(parentConvoNode.markdown || '').replace(/\s+/g, ' ').trim();
    var excerpt = rawParentMd.length > 220 ? (rawParentMd.slice(0, 217) + '\u2026') : rawParentMd;
    var quoteLines = ['> *Branched from **' + (parentConvoNode.title || 'AI Convo Note') + '***'];
    if (excerpt) {
      quoteLines.push('> ' + excerpt);
    }

    var childTitle = (parentConvoNode.title || 'AI Convo Note').replace(/\s*\(Branch\)\s*$/, '') + ' (Branch)';
    var child = createConvoNode(state, {
      x: childX,
      y: childY,
      width: parentW,
      height: parentH,
      title: childTitle,
      markdown: quoteLines.join('\n'),
      contextMode: parentMeta.contextMode,
      model: parentMeta.model,
      spawnNodes: parentMeta.spawnNodes,
      turns: [],
    });

    // Copy upstream context-wire sources from parent -> child
    var upstream = getWiredNodes(state, parentConvoNode);
    for (var i = 0; i < upstream.length; i++) {
      wireContextNode(state, upstream[i].id, child.id);
    }
    // Wire parent -> child
    wireContextNode(state, parentConvoNode.id, child.id);

    if (typeof cb.onMutated === 'function') {
      cb.onMutated('Branched AI Convo: ' + child.title);
    }

    return child;
  }

  var api = {
    createConvoNode: createConvoNode,
    getWiredNodes: getWiredNodes,
    wireContextNode: wireContextNode,
    unwireContextNode: unwireContextNode,
    renderConvoFront: renderConvoFront,
    renderConvoBack: renderConvoBack,
    runConvoTurn: runConvoTurn,
    branchConvoNode: branchConvoNode,
    // Internal helpers exposed for diagnostics/testing
    _parseSseChunks: parseSseChunks,
    _collectContextPayload: collectContextPayload,
  };

  root.SemPKMCanvasConvo = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.convo = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
