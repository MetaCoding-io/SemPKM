/**
 * SemPKM Spatial Canvas — Pillar A Craft Subsystems (v3.0-1)
 *
 * Exposes window.SemPKMCanvasCraft (and __SemPKMCanvasModules.craft / module.exports):
 *   - Selection & Clipboard (Ctrl+A, Ctrl+C/X/V, Ctrl+D, plain text / URL / image paste)
 *   - Persistent Cross-Canvas Shelf Drawer (localStorage + /api/canvas/shelf sync)
 *   - Strict-CSP Right-Click Context Menu (canvas, cards, edges, frames)
 *   - Live Smart Alignment Guides & Equal-Spacing Readout Pills
 *   - Align, Distribute, Minimal-Movement Tidy Selection, zIndex, Lock, Ctrl+G Grouping
 *   - Two-Mode Edge Delete Popover (Hide on canvas vs POST /browser/edge/delete)
 *   - Inline Edge Label Editor
 *   - Ctrl+F In-Canvas Find Bar & Toggleable Outline Panel
 */
(function (root) {
  'use strict';

  var SHELF_STORAGE_KEY = 'sempkm.canvas.shelf.v1';
  var GUIDE_SNAP_THRESHOLD = 8;
  var SVG_NS = 'http://www.w3.org/2000/svg';

  var SVG_X = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

  var CARD_COLOR_PRESETS = [
    { key: '', label: 'Default' },
    { key: '1', label: 'Red' },
    { key: '2', label: 'Orange' },
    { key: '3', label: 'Amber' },
    { key: '4', label: 'Green' },
    { key: '5', label: 'Teal' },
    { key: '6', label: 'Violet' },
  ];

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function deepClone(obj) {
    try {
      return JSON.parse(JSON.stringify(obj));
    } catch (_) {
      return obj;
    }
  }

  function getApiFetch() {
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

  function getSelectedNodeList(state, stateMod) {
    var ids = [];
    var seen = Object.create(null);
    if (state.selectedNodeIds && state.selectedNodeIds.size > 0) {
      state.selectedNodeIds.forEach(function (id) {
        if (!seen[id]) { seen[id] = true; ids.push(id); }
      });
    }
    if (state.selectedNodeId && !seen[state.selectedNodeId]) {
      seen[state.selectedNodeId] = true;
      ids.push(state.selectedNodeId);
    }
    var out = [];
    for (var i = 0; i < ids.length; i++) {
      var n = stateMod.findNode(state, ids[i]);
      if (n) out.push(n);
    }
    return out;
  }

  function getNodeBox(state, node) {
    var el = (state.nodeElements && state.nodeElements.get(node.id))
      || (state.embedElements && state.embedElements.get(node.id));
    var cached = state.nodeSizeCache && state.nodeSizeCache[node.id];
    var w = (node.width !== undefined && node.width !== null)
      ? Number(node.width)
      : (el && el.offsetWidth ? el.offsetWidth : (cached ? cached.w : 260));
    var h = (node.height !== undefined && node.height !== null)
      ? Number(node.height)
      : (el && el.offsetHeight ? el.offsetHeight : (cached ? cached.h : 140));
    return { x: Number(node.x || 0), y: Number(node.y || 0), width: w, height: h };
  }

  function makeCloneId(prefix) {
    return (prefix || 'eph') + '_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7);
  }

  // ------------------------------------------------------------------
  // 1. Clipboard & Duplicate
  // ------------------------------------------------------------------

  function buildClipboardPayload(state, nodes) {
    var idSet = new Set(nodes.map(function (n) { return n.id; }));
    var copiedNodes = nodes.map(function (n) {
      var c = deepClone(n);
      delete c._htmxRefreshSeq;
      return c;
    });
    var copiedEdges = (state.edges || [])
      .filter(function (e) { return e && idSet.has(e.source) && idSet.has(e.target); })
      .map(function (e) { return deepClone(e); });

    return {
      sempkmCanvasClipboard: 1,
      sourceCanvasId: state.canvasId || 'default',
      copiedAt: Date.now(),
      nodes: copiedNodes,
      edges: copiedEdges,
    };
  }

  function selectAllNodes(state, ctx) {
    if (!state || !Array.isArray(state.nodes)) return 0;
    var mmMod = root.SemPKMCanvasMindmap || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.mindmap) || null;
    var hiddenIds = (mmMod && typeof mmMod.getHiddenNodeIds === 'function') ? mmMod.getHiddenNodeIds(state) : new Set();

    state.selectedNodeIds.clear();
    if (state.selectedEdgeIds) state.selectedEdgeIds.clear();
    state.selectedEdgeId = null;

    var firstId = null;
    for (var i = 0; i < state.nodes.length; i++) {
      var n = state.nodes[i];
      if (!n || (hiddenIds && hiddenIds.has(n.id))) continue;
      state.selectedNodeIds.add(n.id);
      if (!firstId) firstId = n.id;
    }
    state.selectedNodeId = firstId;
    if (ctx && typeof ctx.syncMultiSelectDom === 'function') ctx.syncMultiSelectDom();
    if (ctx && typeof ctx.render === 'function') ctx.render();
    if (ctx && typeof ctx.setStatus === 'function') {
      ctx.setStatus('Selected ' + state.selectedNodeIds.size + ' cards');
    }
    return state.selectedNodeIds.size;
  }

  function copySelection(state, stateMod, ctx) {
    var selected = getSelectedNodeList(state, stateMod);
    if (selected.length === 0) return null;
    var payload = buildClipboardPayload(state, selected);
    root.__sempkmCanvasClipboard = payload;
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        var summary = selected.map(function (n) { return n.title || n.uri || 'Card'; }).join('\n');
        navigator.clipboard.writeText(summary).catch(function () {});
        payload.textSignature = summary;
      }
    } catch (_) {}
    if (ctx && typeof ctx.setStatus === 'function') {
      ctx.setStatus('Copied ' + selected.length + (selected.length === 1 ? ' card' : ' cards'));
    }
    return payload;
  }

  function cutSelection(state, stateMod, ctx) {
    var selected = getSelectedNodeList(state, stateMod);
    if (selected.length === 0) return null;
    var payload = copySelection(state, stateMod, ctx);
    var removeIds = new Set(selected.map(function (n) { return n.id; }));
    state.nodes = state.nodes.filter(function (n) { return !removeIds.has(n.id); });
    state.edges = state.edges.filter(function (e) { return !removeIds.has(e.source) && !removeIds.has(e.target); });
    state.selectedNodeIds.clear();
    state.selectedNodeId = null;
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Cut ' + selected.length + (selected.length === 1 ? ' card' : ' cards'));
    }
    if (ctx && typeof ctx.syncWorkspaceSelection === 'function') {
      ctx.syncWorkspaceSelection(null);
    }
    return payload;
  }

  function instantiateClonedNodes(state, stateMod, rawNodes, rawEdges, offsetX, offsetY, targetOrigin) {
    if (!Array.isArray(rawNodes) || rawNodes.length === 0) return [];
    var minX = Infinity;
    var minY = Infinity;
    for (var i = 0; i < rawNodes.length; i++) {
      var rn = rawNodes[i];
      if (Number(rn.x || 0) < minX) minX = Number(rn.x || 0);
      if (Number(rn.y || 0) < minY) minY = Number(rn.y || 0);
    }
    var useOrigin = targetOrigin && typeof targetOrigin.x === 'number' && typeof targetOrigin.y === 'number';
    var idMap = Object.create(null);
    var createdNodes = [];
    var newIds = [];

    for (var j = 0; j < rawNodes.length; j++) {
      var orig = rawNodes[j];
      var clone = deepClone(orig);
      delete clone.locked;
      var nx = useOrigin
        ? stateMod.snapToGrid(targetOrigin.x + (Number(orig.x || 0) - minX))
        : stateMod.snapToGrid(Number(orig.x || 0) + (offsetX || 24));
      var ny = useOrigin
        ? stateMod.snapToGrid(targetOrigin.y + (Number(orig.y || 0) - minY))
        : stateMod.snapToGrid(Number(orig.y || 0) + (offsetY || 24));
      clone.x = nx;
      clone.y = ny;

      var isEphemeral = clone.storage === 'ephemeral';
      var isSpecial = clone.nodeType === 'embed' || clone.nodeType === 'ai-convo' || clone.nodeType === 'portal'
        || clone.nodeType === 'htmx-embed' || clone.nodeType === 'file' || clone.nodeType === 'link' || clone.nodeType === 'image';

      if (!isEphemeral && !isSpecial && clone.uri) {
        var existingOnCanvas = stateMod.findNodeByIri
          ? stateMod.findNodeByIri(state, clone.uri)
          : stateMod.findNode(state, clone.uri);
        if (existingOnCanvas) {
          // On same canvas where RDF IRI already sits, duplicate as detached local draft copy
          clone.detachedFromUri = clone.uri;
          clone.id = makeCloneId('eph');
          clone.uri = '';
          clone.storage = 'ephemeral';
          clone.nodeType = 'mindmap';
        }
      } else {
        clone.id = makeCloneId(clone.nodeType === 'ai-convo' ? 'convo' : (clone.nodeType === 'portal' ? 'portal' : 'eph'));
      }

      if (clone.parentId && idMap[clone.parentId]) {
        clone.parentId = idMap[clone.parentId];
      } else if (clone.parentId && !idMap[clone.parentId]) {
        // Keep parentId only if parent isn't part of this cloned batch? Clear to avoid dangling mindmap parent if duplicated detached
        if (!stateMod.findNode(state, clone.parentId)) delete clone.parentId;
      }

      idMap[orig.id] = clone.id;
      state.nodes.push(clone);
      createdNodes.push(clone);
      newIds.push(clone.id);
    }

    if (Array.isArray(rawEdges)) {
      for (var ei = 0; ei < rawEdges.length; ei++) {
        var re = rawEdges[ei];
        var src = idMap[re.source];
        var tgt = idMap[re.target];
        if (!src || !tgt) continue;
        var edgeClone = deepClone(re);
        edgeClone.id = makeCloneId('edge');
        edgeClone.source = src;
        edgeClone.target = tgt;
        if (!edgeClone.edgeKind && (src.indexOf('eph_') === 0 || tgt.indexOf('eph_') === 0)) {
          edgeClone.edgeKind = 'ephemeral-link';
          delete edgeClone.predicate;
        }
        state.edges.push(edgeClone);
      }
    }

    state.selectedNodeIds.clear();
    for (var si = 0; si < newIds.length; si++) {
      state.selectedNodeIds.add(newIds[si]);
    }
    state.selectedNodeId = newIds[0] || null;
    return createdNodes;
  }

  function duplicateSelection(state, stateMod, ctx, opts) {
    var selected = getSelectedNodeList(state, stateMod);
    if (selected.length === 0) return [];
    var payload = buildClipboardPayload(state, selected);
    var offsetX = (opts && typeof opts.offsetX === 'number') ? opts.offsetX : 24;
    var offsetY = (opts && typeof opts.offsetY === 'number') ? opts.offsetY : 24;
    var created = instantiateClonedNodes(state, stateMod, payload.nodes, payload.edges, offsetX, offsetY, null);
    if (created.length > 0 && ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Duplicated ' + created.length + (created.length === 1 ? ' card' : ' cards'));
    }
    return created;
  }

  function createNodeFromPastedText(state, stateMod, text, worldPos, ctx) {
    var trimmed = String(text || '').trim();
    if (!trimmed) return null;
    var origin = worldPos || (ctx && typeof ctx.getViewportCenterWorld === 'function' ? ctx.getViewportCenterWorld() : { x: 120, y: 120 });
    var x = stateMod.snapToGrid(origin.x - 130);
    var y = stateMod.snapToGrid(origin.y - 60);

    var isUrl = /^https?:\/\/[^\s<>"]+$/i.test(trimmed);
    var node;
    if (isUrl) {
      var title = trimmed;
      try {
        var u = new URL(trimmed);
        title = u.hostname + (u.pathname && u.pathname !== '/' ? u.pathname.slice(0, 32) : '');
      } catch (_) {}
      node = {
        id: makeCloneId('link'),
        storage: 'ephemeral',
        nodeType: 'link',
        url: trimmed,
        title: title,
        uri: '',
        x: x,
        y: y,
        markdown: '[' + title + '](' + trimmed + ')',
        collapsed: false,
      };
    } else {
      var firstLine = trimmed.split(/\r?\n/)[0].replace(/^#+\s*/, '').trim();
      var draftTitle = firstLine ? firstLine.slice(0, 72) : 'Pasted Note';
      node = {
        id: makeCloneId('eph'),
        storage: 'ephemeral',
        nodeType: 'mindmap',
        title: draftTitle,
        uri: '',
        x: x,
        y: y,
        markdown: trimmed,
        collapsed: false,
        color: 'slate',
      };
    }

    state.nodes.push(node);
    state.selectedNodeIds.clear();
    state.selectedNodeIds.add(node.id);
    state.selectedNodeId = node.id;
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation(isUrl ? 'Pasted link card' : 'Pasted draft card');
    }
    return node;
  }

  function pasteFromClipboard(state, stateMod, ctx, opts) {
    var o = opts || {};
    var rawPos = o.worldPos
      || ((typeof o.originX === 'number' && typeof o.originY === 'number') ? { x: o.originX, y: o.originY } : null)
      || ((typeof o.x === 'number' && typeof o.y === 'number') ? { x: o.x, y: o.y } : null)
      || (ctx && typeof ctx.getViewportCenterWorld === 'function' ? ctx.getViewportCenterWorld() : { x: 144, y: 144 });
    var worldPos = {
      x: typeof rawPos.x === 'number' && isFinite(rawPos.x) ? rawPos.x : (typeof rawPos.originX === 'number' && isFinite(rawPos.originX) ? rawPos.originX : 144),
      y: typeof rawPos.y === 'number' && isFinite(rawPos.y) ? rawPos.y : (typeof rawPos.originY === 'number' && isFinite(rawPos.originY) ? rawPos.originY : 144),
    };
    var clip = root.__sempkmCanvasClipboard;

    if (typeof o.text === 'string' && o.text.trim()) {
      // If text matches internal clipboard signature (or no text change), paste rich cards
      if (clip && Array.isArray(clip.nodes) && clip.nodes.length > 0 && clip.textSignature === o.text.trim()) {
        var sameCanvas = clip.sourceCanvasId === state.canvasId;
        var pastedFromSig = instantiateClonedNodes(
          state,
          stateMod,
          clip.nodes,
          clip.edges,
          24,
          24,
          sameCanvas ? null : worldPos
        );
        if (pastedFromSig.length > 0 && ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation('Pasted ' + pastedFromSig.length + (pastedFromSig.length === 1 ? ' card' : ' cards'));
        }
        return pastedFromSig;
      }
      var vocabMod = root.SemPKMCanvasVocab || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.vocab);
      if (vocabMod && typeof vocabMod.isMermaidDiagramText === 'function' && vocabMod.isMermaidDiagramText(o.text)) {
        var mResult = vocabMod.importMermaidToCanvas(state, o.text, {
          x: worldPos.x,
          y: worldPos.y,
          originX: worldPos.x,
          originY: worldPos.y,
          stateMod: stateMod,
        });
        if (mResult && mResult.nodes && mResult.nodes.length > 0) {
          if (ctx && typeof ctx.commitMutation === 'function') {
            ctx.commitMutation('Imported Mermaid diagram (' + mResult.nodes.length + ' shapes)');
          }
          return mResult.nodes;
        }
      }
      var textNode = createNodeFromPastedText(state, stateMod, o.text, worldPos, ctx);
      return textNode ? [textNode] : [];
    }

    if (clip && Array.isArray(clip.nodes) && clip.nodes.length > 0) {
      var isSame = clip.sourceCanvasId === state.canvasId;
      var pasted = instantiateClonedNodes(
        state,
        stateMod,
        clip.nodes,
        clip.edges,
        24,
        24,
        isSame ? null : worldPos
      );
      if (pasted.length > 0 && ctx && typeof ctx.commitMutation === 'function') {
        ctx.commitMutation('Pasted ' + pasted.length + (pasted.length === 1 ? ' card' : ' cards'));
      }
      return pasted;
    }

    return [];
  }

  // ------------------------------------------------------------------
  // 2. Cross-Canvas Shelf
  // ------------------------------------------------------------------

  function readShelfFromStorage() {
    if (Array.isArray(root.__sempkmCanvasShelf)) {
      return root.__sempkmCanvasShelf;
    }
    try {
      if (typeof localStorage !== 'undefined') {
        var raw = localStorage.getItem(SHELF_STORAGE_KEY);
        if (raw) {
          var parsed = JSON.parse(raw);
          if (Array.isArray(parsed)) {
            root.__sempkmCanvasShelf = parsed;
            return parsed;
          }
        }
      }
    } catch (_) {}
    root.__sempkmCanvasShelf = [];
    return root.__sempkmCanvasShelf;
  }

  function writeShelfToStorage(items, syncBackend) {
    var list = Array.isArray(items) ? items.slice(0, 200) : [];
    root.__sempkmCanvasShelf = list;
    try {
      if (typeof localStorage !== 'undefined') {
        localStorage.setItem(SHELF_STORAGE_KEY, JSON.stringify(list));
      }
    } catch (_) {}
    try {
      if (typeof document !== 'undefined' && typeof CustomEvent === 'function') {
        document.dispatchEvent(new CustomEvent('sempkm:canvas-shelf-changed', { detail: { count: list.length } }));
      }
    } catch (_) {}
    if (syncBackend !== false) {
      try {
        getApiFetch()('/api/canvas/shelf', {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ items: list }),
          silent: true,
        }).catch(function () {});
      } catch (_) {}
    }
    return list;
  }

  function loadShelfFromBackend(state) {
    try {
      return getApiFetch()('/api/canvas/shelf', { silent: true })
        .then(function (r) { return r && r.ok ? r.json() : null; })
        .catch(function () { return null; })
        .then(function (data) {
          if (!data || !Array.isArray(data.items)) return readShelfFromStorage();
          var local = readShelfFromStorage();
          if (local.length === 0 && data.items.length > 0) {
            writeShelfToStorage(data.items, false);
            if (state && state.shelfOpen) renderShelfDrawer(state);
          }
          return readShelfFromStorage();
        });
    } catch (_) {
      return Promise.resolve(readShelfFromStorage());
    }
  }

  function stageSelectedToShelf(state, stateMod, ctx) {
    var selected = getSelectedNodeList(state, stateMod);
    if (selected.length === 0) {
      if (ctx && typeof ctx.setStatus === 'function') ctx.setStatus('Select card(s) to stage on Shelf');
      return [];
    }
    var shelf = readShelfFromStorage().slice();
    var added = [];
    for (var i = 0; i < selected.length; i++) {
      var n = selected[i];
      var snap = deepClone(n);
      delete snap._htmxRefreshSeq;
      var entry = {
        shelfId: makeCloneId('shelf'),
        sourceCanvasId: state.canvasId || 'default',
        addedAt: new Date().toISOString(),
        title: snap.title || snap.uri || 'Untitled',
        nodeType: snap.nodeType || (snap.storage === 'ephemeral' ? 'draft' : 'rdf'),
        typeLabel: snap.typeLabel || '',
        color: snap.color || snap.typeColor || '',
        node: snap,
      };
      shelf.unshift(entry);
      added.push(entry);
    }
    writeShelfToStorage(shelf, true);
    if (state.shelfOpen) renderShelfDrawer(state, ctx);
    if (ctx && typeof ctx.setStatus === 'function') {
      ctx.setStatus('Staged ' + added.length + ' card(s) to Cross-Canvas Shelf');
    }
    return added;
  }

  function placeFromShelf(state, stateMod, shelfId, ctx, worldPos) {
    var shelf = readShelfFromStorage();
    var item = null;
    for (var i = 0; i < shelf.length; i++) {
      if (shelf[i].shelfId === shelfId || shelf[i].id === shelfId) { item = shelf[i]; break; }
    }
    if (!item || !item.node) return null;
    var origin = worldPos || (ctx && typeof ctx.getViewportCenterWorld === 'function' ? ctx.getViewportCenterWorld() : { x: 144, y: 144 });
    var placed = instantiateClonedNodes(state, stateMod, [item.node], [], 24, 24, {
      x: origin.x - 130,
      y: origin.y - 60,
    });
    if (placed.length > 0 && ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Placed from Shelf: ' + (placed[0].title || 'Card'));
    }
    return placed[0] || null;
  }

  function removeFromShelf(state, shelfId, ctx) {
    var shelf = readShelfFromStorage().filter(function (s) { return s.shelfId !== shelfId; });
    writeShelfToStorage(shelf, true);
    if (state && state.shelfOpen) renderShelfDrawer(state, ctx);
  }

  function clearShelf(state, ctx) {
    writeShelfToStorage([], true);
    if (state && state.shelfOpen) renderShelfDrawer(state, ctx);
  }

  function renderShelfDrawer(state, ctx) {
    if (!state || !state.rootEl) return null;
    var drawer = state.rootEl.querySelector('.spatial-shelf-drawer');
    if (!state.shelfOpen) {
      if (drawer) drawer.hidden = true;
      return drawer;
    }
    if (!drawer) {
      drawer = document.createElement('aside');
      drawer.className = 'spatial-shelf-drawer';
      drawer.setAttribute('aria-label', 'Cross-Canvas Shelf');
      drawer.innerHTML = [
        '<div class="spatial-panel-header">',
          '<span class="spatial-panel-title">Cross-Canvas Shelf</span>',
          '<div class="spatial-panel-header-actions">',
            '<button type="button" class="spatial-panel-action-btn" data-shelf-op="stage" title="Stage selected cards">+ Stage</button>',
            '<button type="button" class="spatial-panel-action-btn" data-shelf-op="clear" title="Clear shelf">Clear</button>',
            '<button type="button" class="spatial-popover-close" data-shelf-op="close" aria-label="Close Shelf">', SVG_X, '</button>',
          '</div>',
        '</div>',
        '<div class="spatial-shelf-list"></div>',
      ].join('');
      state.rootEl.appendChild(drawer);

      drawer.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
      drawer.addEventListener('click', function (e) {
        e.stopPropagation();
        var btn = e.target && e.target.closest ? e.target.closest('[data-shelf-op]') : null;
        if (!btn) return;
        var op = btn.getAttribute('data-shelf-op');
        var curCtx = state._craftCtx || ctx;
        var stateMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.state;
        if (op === 'close') {
          state.shelfOpen = false;
          renderShelfDrawer(state, curCtx);
          syncToolbarToggleStates(state);
        } else if (op === 'stage') {
          if (stateMod) stageSelectedToShelf(state, stateMod, curCtx);
        } else if (op === 'clear') {
          clearShelf(state, curCtx);
        } else if (op === 'place') {
          var sid = btn.getAttribute('data-shelf-id');
          if (stateMod && sid) placeFromShelf(state, stateMod, sid, curCtx);
        } else if (op === 'remove') {
          var rsid = btn.getAttribute('data-shelf-id');
          if (rsid) removeFromShelf(state, rsid, curCtx);
        }
      });
    }

    if (ctx) state._craftCtx = ctx;
    drawer.hidden = false;
    var listEl = drawer.querySelector('.spatial-shelf-list');
    var items = readShelfFromStorage();
    if (listEl) {
      if (items.length === 0) {
        listEl.innerHTML = '<div class="spatial-panel-empty">Shelf is empty. Select card(s) and click <strong>+ Stage</strong> or use right-click → Send to Shelf.</div>';
      } else {
        listEl.innerHTML = items.map(function (it) {
          var badge = it.typeLabel || it.nodeType || 'Card';
          return [
            '<div class="spatial-shelf-item" data-shelf-id="', escapeHtml(it.shelfId), '">',
              '<div class="spatial-shelf-item-info">',
                '<div class="spatial-shelf-item-title">', escapeHtml(it.title || 'Untitled'), '</div>',
                '<div class="spatial-shelf-item-meta">', escapeHtml(badge), '</div>',
              '</div>',
              '<div class="spatial-shelf-item-actions">',
                '<button type="button" class="spatial-panel-action-btn" data-shelf-op="place" data-shelf-id="', escapeHtml(it.shelfId), '" title="Place on canvas">Place</button>',
                '<button type="button" class="spatial-panel-remove-btn" data-shelf-op="remove" data-shelf-id="', escapeHtml(it.shelfId), '" aria-label="Remove from shelf">', SVG_X, '</button>',
              '</div>',
            '</div>',
          ].join('');
        }).join('');
      }
    }
    return drawer;
  }

  function toggleShelfDrawer(state, ctx) {
    if (!state) return false;
    state.shelfOpen = !state.shelfOpen;
    renderShelfDrawer(state, ctx);
    syncToolbarToggleStates(state);
    if (state.shelfOpen) loadShelfFromBackend(state);
    return state.shelfOpen;
  }

  // ------------------------------------------------------------------
  // 3. Smart Alignment Guides & Equal-Spacing Pills
  // ------------------------------------------------------------------

  function clearGuides(state) {
    if (state && state.svgGuidesG) {
      state.svgGuidesG.innerHTML = '';
    }
  }

  function computeAndRenderGuides(state, draggedIds, candX, candY, candW, candH, snapAllowed) {
    var out = { x: candX, y: candY, guides: [], spacings: [] };
    if (!state || !Array.isArray(state.nodes)) return out;

    var dragSet = draggedIds instanceof Set ? draggedIds : new Set(draggedIds || []);
    var others = [];
    for (var i = 0; i < state.nodes.length; i++) {
      var n = state.nodes[i];
      if (!n || dragSet.has(n.id)) continue;
      var el = state.nodeElements && state.nodeElements.get(n.id);
      if (el && el.classList && el.classList.contains('is-branch-hidden')) continue;
      var box = getNodeBox(state, n);
      others.push(box);
    }
    if (others.length === 0) {
      clearGuides(state);
      return out;
    }

    var thr = GUIDE_SNAP_THRESHOLD / Math.max(0.4, Math.min(2, state.scale || 1));

    var dragAnchorsX = [
      { kind: 'left', val: candX, offset: 0 },
      { kind: 'center', val: candX + candW / 2, offset: candW / 2 },
      { kind: 'right', val: candX + candW, offset: candW },
    ];
    var dragAnchorsY = [
      { kind: 'top', val: candY, offset: 0 },
      { kind: 'middle', val: candY + candH / 2, offset: candH / 2 },
      { kind: 'bottom', val: candY + candH, offset: candH },
    ];

    var bestDX = null;
    var bestXRef = null;
    var bestDY = null;
    var bestYRef = null;

    for (var oi = 0; oi < others.length; oi++) {
      var b = others[oi];
      var bAnchorsX = [b.x, b.x + b.width / 2, b.x + b.width];
      var bAnchorsY = [b.y, b.y + b.height / 2, b.y + b.height];

      for (var ax = 0; ax < dragAnchorsX.length; ax++) {
        for (var bx = 0; bx < bAnchorsX.length; bx++) {
          var diffX = bAnchorsX[bx] - dragAnchorsX[ax].val;
          if (Math.abs(diffX) <= thr && (bestDX === null || Math.abs(diffX) < Math.abs(bestDX))) {
            bestDX = diffX;
            bestXRef = { lineX: bAnchorsX[bx], otherBox: b };
          }
        }
      }

      for (var ay = 0; ay < dragAnchorsY.length; ay++) {
        for (var by = 0; by < bAnchorsY.length; by++) {
          var diffY = bAnchorsY[by] - dragAnchorsY[ay].val;
          if (Math.abs(diffY) <= thr && (bestDY === null || Math.abs(diffY) < Math.abs(bestDY))) {
            bestDY = diffY;
            bestYRef = { lineY: bAnchorsY[by], otherBox: b };
          }
        }
      }
    }

    if (snapAllowed && bestDX !== null) out.x = Math.round(candX + bestDX);
    if (snapAllowed && bestDY !== null) out.y = Math.round(candY + bestDY);

    var guidesHtml = [];
    if (bestXRef) {
      var minGy = Math.min(out.y, bestXRef.otherBox.y) - 24;
      var maxGy = Math.max(out.y + candH, bestXRef.otherBox.y + bestXRef.otherBox.height) + 24;
      out.guides.push({ axis: 'x', coord: bestXRef.lineX });
      guidesHtml.push(
        '<line class="spatial-guide-line" x1="', Math.round(bestXRef.lineX), '" y1="', Math.round(minGy),
        '" x2="', Math.round(bestXRef.lineX), '" y2="', Math.round(maxGy), '"></line>'
      );
    }
    if (bestYRef) {
      var minGx = Math.min(out.x, bestYRef.otherBox.x) - 24;
      var maxGx = Math.max(out.x + candW, bestYRef.otherBox.x + bestYRef.otherBox.width) + 24;
      out.guides.push({ axis: 'y', coord: bestYRef.lineY });
      guidesHtml.push(
        '<line class="spatial-guide-line" x1="', Math.round(minGx), '" y1="', Math.round(bestYRef.lineY),
        '" x2="', Math.round(maxGx), '" y2="', Math.round(bestYRef.lineY), '"></line>'
      );
    }

    // Equal horizontal spacing check (cards overlapping vertically with dragged box)
    var rowPeers = others.filter(function (b) {
      return !(b.y + b.height < out.y + 8 || b.y > out.y + candH - 8);
    });
    if (rowPeers.length >= 2) {
      var leftPeers = rowPeers.filter(function (b) { return b.x + b.width <= out.x + 4; })
        .sort(function (a, b) { return (b.x + b.width) - (a.x + a.width); });
      var rightPeers = rowPeers.filter(function (b) { return b.x >= out.x + candW - 4; })
        .sort(function (a, b) { return a.x - b.x; });
      if (leftPeers.length >= 1 && rightPeers.length >= 1) {
        var lp = leftPeers[0];
        var rp = rightPeers[0];
        var gapL = out.x - (lp.x + lp.width);
        var gapR = rp.x - (out.x + candW);
        if (gapL > 4 && gapR > 4 && Math.abs(gapL - gapR) <= thr * 1.5) {
          if (snapAllowed) {
            var eqX = Math.round(((lp.x + lp.width) + (rp.x - candW)) / 2);
            out.x = eqX;
            gapL = out.x - (lp.x + lp.width);
            gapR = rp.x - (out.x + candW);
          }
          var avgGapH = Math.round((gapL + gapR) / 2);
          var midYH = Math.round(out.y + candH / 2);
          out.spacings.push({ axis: 'x', gap: avgGapH });
          guidesHtml.push(
            buildSpacingPillSvg(lp.x + lp.width, midYH, out.x, midYH, avgGapH + 'px'),
            buildSpacingPillSvg(out.x + candW, midYH, rp.x, midYH, avgGapH + 'px')
          );
        }
      }
    }

    // Equal vertical spacing check (cards overlapping horizontally with dragged box)
    var colPeers = others.filter(function (b) {
      return !(b.x + b.width < out.x + 8 || b.x > out.x + candW - 8);
    });
    if (colPeers.length >= 2) {
      var topPeers = colPeers.filter(function (b) { return b.y + b.height <= out.y + 4; })
        .sort(function (a, b) { return (b.y + b.height) - (a.y + a.height); });
      var botPeers = colPeers.filter(function (b) { return b.y >= out.y + candH - 4; })
        .sort(function (a, b) { return a.y - b.y; });
      if (topPeers.length >= 1 && botPeers.length >= 1) {
        var tp = topPeers[0];
        var bp = botPeers[0];
        var gapT = out.y - (tp.y + tp.height);
        var gapB = bp.y - (out.y + candH);
        if (gapT > 4 && gapB > 4 && Math.abs(gapT - gapB) <= thr * 1.5) {
          if (snapAllowed) {
            var eqY = Math.round(((tp.y + tp.height) + (bp.y - candH)) / 2);
            out.y = eqY;
            gapT = out.y - (tp.y + tp.height);
            gapB = bp.y - (out.y + candH);
          }
          var avgGapV = Math.round((gapT + gapB) / 2);
          var midXV = Math.round(out.x + candW / 2);
          out.spacings.push({ axis: 'y', gap: avgGapV });
          guidesHtml.push(
            buildSpacingPillSvg(midXV, tp.y + tp.height, midXV, out.y, avgGapV + 'px'),
            buildSpacingPillSvg(midXV, out.y + candH, midXV, bp.y, avgGapV + 'px')
          );
        }
      }
    }

    if (state.svgGuidesG) {
      state.svgGuidesG.innerHTML = guidesHtml.join('');
    }
    return out;
  }

  function buildSpacingPillSvg(x1, y1, x2, y2, text) {
    var mx = Math.round((x1 + x2) / 2);
    var my = Math.round((y1 + y2) / 2);
    var pw = Math.max(36, text.length * 6.5 + 10);
    var ph = 16;
    return [
      '<line class="spatial-guide-spacing-line" x1="', Math.round(x1), '" y1="', Math.round(y1), '" x2="', Math.round(x2), '" y2="', Math.round(y2), '"></line>',
      '<rect class="spatial-guide-pill-bg" x="', Math.round(mx - pw / 2), '" y="', Math.round(my - ph / 2), '" width="', pw, '" height="', ph, '" rx="8" ry="8"></rect>',
      '<text class="spatial-guide-pill-text" x="', mx, '" y="', my, '">', escapeHtml(text), '</text>',
    ].join('');
  }

  // ------------------------------------------------------------------
  // 4. Align, Distribute, Tidy Selection, zIndex, Lock, Grouping
  // ------------------------------------------------------------------

  function alignSelection(state, stateMod, mode, ctx) {
    var selected = getSelectedNodeList(state, stateMod).filter(function (n) { return !n.locked; });
    if (selected.length < 2) {
      if (ctx && typeof ctx.setStatus === 'function') ctx.setStatus('Select 2+ unlocked cards to align');
      return false;
    }
    var boxes = selected.map(function (n) { return { node: n, box: getNodeBox(state, n) }; });
    var minX = Math.min.apply(null, boxes.map(function (b) { return b.box.x; }));
    var maxX = Math.max.apply(null, boxes.map(function (b) { return b.box.x + b.box.width; }));
    var minY = Math.min.apply(null, boxes.map(function (b) { return b.box.y; }));
    var maxY = Math.max.apply(null, boxes.map(function (b) { return b.box.y + b.box.height; }));
    var midX = (minX + maxX) / 2;
    var midY = (minY + maxY) / 2;

    for (var i = 0; i < boxes.length; i++) {
      var item = boxes[i];
      if (mode === 'left') item.node.x = Math.round(minX);
      else if (mode === 'center') item.node.x = Math.round(midX - item.box.width / 2);
      else if (mode === 'right') item.node.x = Math.round(maxX - item.box.width);
      else if (mode === 'top') item.node.y = Math.round(minY);
      else if (mode === 'middle') item.node.y = Math.round(midY - item.box.height / 2);
      else if (mode === 'bottom') item.node.y = Math.round(maxY - item.box.height);
    }
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Aligned ' + boxes.length + ' cards (' + mode + ')');
    }
    return true;
  }

  function distributeSelection(state, stateMod, axis, ctx) {
    var selected = getSelectedNodeList(state, stateMod).filter(function (n) { return !n.locked; });
    if (selected.length < 3) {
      if (ctx && typeof ctx.setStatus === 'function') ctx.setStatus('Select 3+ unlocked cards to distribute');
      return false;
    }
    var items = selected.map(function (n) { return { node: n, box: getNodeBox(state, n) }; });
    if (axis === 'horizontal') {
      items.sort(function (a, b) { return a.box.x - b.box.x; });
      var totalW = items.reduce(function (sum, it) { return sum + it.box.width; }, 0);
      var span = (items[items.length - 1].box.x + items[items.length - 1].box.width) - items[0].box.x;
      var gap = (span - totalW) / (items.length - 1);
      var curX = items[0].box.x + items[0].box.width + gap;
      for (var i = 1; i < items.length - 1; i++) {
        items[i].node.x = Math.round(curX);
        curX += items[i].box.width + gap;
      }
    } else {
      items.sort(function (a, b) { return a.box.y - b.box.y; });
      var totalH = items.reduce(function (sum, it) { return sum + it.box.height; }, 0);
      var spanY = (items[items.length - 1].box.y + items[items.length - 1].box.height) - items[0].box.y;
      var gapY = (spanY - totalH) / (items.length - 1);
      var curY = items[0].box.y + items[0].box.height + gapY;
      for (var j = 1; j < items.length - 1; j++) {
        items[j].node.y = Math.round(curY);
        curY += items[j].box.height + gapY;
      }
    }
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Distributed ' + items.length + ' cards (' + axis + ')');
    }
    return true;
  }

  /**
   * Minimal-movement Tidy Selection: groups selected unlocked cards into clean
   * 24px-snapped rows near their current bounding box while preserving relative order.
   */
  function tidySelection(state, stateMod, ctx) {
    var selected = getSelectedNodeList(state, stateMod).filter(function (n) { return !n.locked; });
    if (selected.length < 2) {
      selected = (state.nodes || []).filter(function (n) { return n && !n.locked; });
    }
    if (selected.length < 2) return 0;

    var items = selected.map(function (n) { return { node: n, box: getNodeBox(state, n) }; });
    var minX = Infinity;
    var minY = Infinity;
    for (var i = 0; i < items.length; i++) {
      if (items[i].box.x < minX) minX = items[i].box.x;
      if (items[i].box.y < minY) minY = items[i].box.y;
    }

    // Sort by coarse row band (120px) then X so movement is minimal
    items.sort(function (a, b) {
      var ra = Math.round(a.box.y / 120);
      var rb = Math.round(b.box.y / 120);
      if (ra !== rb) return ra - rb;
      return a.box.x - b.box.x;
    });

    var cols = Math.max(2, Math.ceil(Math.sqrt(items.length)));
    var gap = 24;
    var startX = stateMod.snapToGrid(minX);
    var curY = stateMod.snapToGrid(minY);
    var moved = 0;

    for (var rowStart = 0; rowStart < items.length; rowStart += cols) {
      var rowItems = items.slice(rowStart, rowStart + cols);
      var curX = startX;
      var rowMaxH = 0;
      for (var c = 0; c < rowItems.length; c++) {
        var it = rowItems[c];
        var nextX = stateMod.snapToGrid(curX);
        var nextY = stateMod.snapToGrid(curY);
        if (it.node.x !== nextX || it.node.y !== nextY) {
          it.node.x = nextX;
          it.node.y = nextY;
          moved++;
        }
        curX = nextX + it.box.width + gap;
        if (it.box.height > rowMaxH) rowMaxH = it.box.height;
      }
      curY = stateMod.snapToGrid(curY + rowMaxH + gap);
    }

    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Tidied ' + items.length + ' cards');
    }
    return moved;
  }

  function changeZIndex(state, stateMod, op, ctx) {
    var selected = getSelectedNodeList(state, stateMod);
    if (selected.length === 0) return false;

    var maxZ = 0;
    var minZ = 0;
    for (var i = 0; i < (state.nodes || []).length; i++) {
      var z = Number(state.nodes[i].zIndex || 0);
      if (z > maxZ) maxZ = z;
      if (z < minZ) minZ = z;
    }

    for (var j = 0; j < selected.length; j++) {
      var n = selected[j];
      var curZ = Number(n.zIndex || 0);
      if (op === 'front') n.zIndex = maxZ + 1 + j;
      else if (op === 'forward') n.zIndex = curZ + 1;
      else if (op === 'backward') n.zIndex = curZ - 1;
      else if (op === 'back') n.zIndex = minZ - 1 - j;
    }

    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Updated layer order');
    }
    return true;
  }

  function toggleLockSelection(state, stateMod, ctx, explicitLocked) {
    var selected = getSelectedNodeList(state, stateMod);
    if (selected.length === 0) return false;
    var targetState = typeof explicitLocked === 'boolean'
      ? explicitLocked
      : !selected.every(function (n) { return !!n.locked; });
    for (var i = 0; i < selected.length; i++) {
      if (targetState) selected[i].locked = true;
      else delete selected[i].locked;
    }
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation(targetState ? ('Locked ' + selected.length + ' card(s)') : ('Unlocked ' + selected.length + ' card(s)'));
    }
    return targetState;
  }

  function groupSelection(state, stateMod, ctx) {
    var selected = getSelectedNodeList(state, stateMod);
    if (selected.length < 2) {
      if (ctx && typeof ctx.setStatus === 'function') ctx.setStatus('Select 2+ cards to group (Ctrl+G)');
      return null;
    }
    var groupId = makeCloneId('grp');
    for (var i = 0; i < selected.length; i++) {
      selected[i].groupId = groupId;
    }
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Grouped ' + selected.length + ' cards');
    }
    return groupId;
  }

  function ungroupSelection(state, stateMod, ctx) {
    var selected = getSelectedNodeList(state, stateMod);
    if (selected.length === 0) return false;
    var groupIds = new Set();
    for (var i = 0; i < selected.length; i++) {
      if (selected[i].groupId) groupIds.add(selected[i].groupId);
    }
    if (groupIds.size === 0) return false;
    for (var j = 0; j < state.nodes.length; j++) {
      if (state.nodes[j].groupId && groupIds.has(state.nodes[j].groupId)) {
        delete state.nodes[j].groupId;
      }
    }
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Ungrouped cards');
    }
    return true;
  }

  // ------------------------------------------------------------------
  // 5. Two-Mode Edge Delete & Inline Edge Label Editor
  // ------------------------------------------------------------------

  function openEdgeDeletePopover(state, stateMod, edge, coords, ctx) {
    if (!state || !edge) return null;
    dismissActivePopover();
    if (typeof document === 'undefined' || !document.body) return null;

    var isRdfTriple = !!(
      edge.predicate
      && !edge.inferred
      && edge.edgeKind !== 'annotation'
      && edge.edgeKind !== 'ephemeral-link'
      && edge.edgeKind !== 'context-wire'
      && edge.edgeKind !== 'synthesized'
      && edge.edgeKind !== 'mindmap-branch'
      && !edge.wikilink
      && edge.id.indexOf('md|') !== 0
    );

    if (!isRdfTriple) {
      // Non-RDF canvas edge: remove immediately with Undo
      state.edges = state.edges.filter(function (e) { return e.id !== edge.id; });
      if (state.selectedEdgeIds) state.selectedEdgeIds.delete(edge.id);
      if (state.selectedEdgeId === edge.id) state.selectedEdgeId = null;
      if (ctx && typeof ctx.commitMutation === 'function') {
        ctx.commitMutation('Removed edge');
      }
      return null;
    }

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-edge-delete-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Delete Relationship Edge');

    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    var cx = (coords && typeof coords.clientX === 'number') ? coords.clientX : Math.round(vw / 2 - 160);
    var cy = (coords && typeof coords.clientY === 'number') ? coords.clientY : Math.round(vh / 2 - 100);
    popover.style.position = 'fixed';
    popover.style.left = Math.max(12, Math.min(vw - 332, cx)) + 'px';
    popover.style.top = Math.max(12, Math.min(vh - 240, cy)) + 'px';

    var edgeLabel = edge.label || edge.predicate || 'relationship';
    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Delete Edge: ', escapeHtml(edgeLabel), '</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-demote-options">',
        '<button type="button" class="spatial-demote-option spatial-demote-option--safe" data-edge-delete-mode="hide">',
          '<span class="spatial-demote-option-top"><strong class="spatial-demote-option-title">Hide on this canvas</strong><span class="spatial-popover-badge">Default</span></span>',
          '<span class="spatial-demote-option-desc">Removes this arrow from the current canvas only. The RDF triple stays intact in your knowledge graph.</span>',
        '</button>',
        '<button type="button" class="spatial-demote-option spatial-demote-option--danger" data-edge-delete-mode="graph">',
          '<span class="spatial-demote-option-top"><strong class="spatial-demote-option-title">Remove relationship from graph</strong><span class="spatial-popover-badge">Undoable</span></span>',
          '<span class="spatial-demote-option-desc">Deletes the underlying RDF triple via the Event Log and removes this edge from the canvas.</span>',
        '</button>',
      '</div>',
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
      close();
    }
    function onKeyDown(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        close();
      }
    }
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    registerActivePopover(popover, close);

    var closeBtn = popover.querySelector('.spatial-popover-close');
    if (closeBtn) closeBtn.addEventListener('click', close);

    var hideBtn = popover.querySelector('[data-edge-delete-mode="hide"]');
    if (hideBtn) {
      hideBtn.addEventListener('click', function () {
        close();
        hideEdgeOnCanvas(state, stateMod, edge, ctx);
      });
    }

    var graphBtn = popover.querySelector('[data-edge-delete-mode="graph"]');
    if (graphBtn) {
      graphBtn.addEventListener('click', function () {
        graphBtn.disabled = true;
        deleteEdgeFromGraph(state, stateMod, edge, ctx).finally(close);
      });
    }

    return popover;
  }

  function resolveEdgeArg(state, edgeOrId) {
    if (!state || !edgeOrId) return null;
    if (typeof edgeOrId === 'string') {
      var list = Array.isArray(state.edges) ? state.edges : [];
      for (var i = 0; i < list.length; i++) {
        if (list[i] && list[i].id === edgeOrId) return list[i];
      }
      return null;
    }
    return edgeOrId;
  }

  function hideEdgeOnCanvas(state, stateMod, edgeOrId, ctx) {
    var edge = resolveEdgeArg(state, edgeOrId);
    if (!state || !edge) return false;
    if (typeof stateMod.hideEdge === 'function') {
      stateMod.hideEdge(state, edge);
    }
    state.edges = (state.edges || []).filter(function (e) { return e.id !== edge.id; });
    if (state.selectedEdgeIds) state.selectedEdgeIds.delete(edge.id);
    if (state.selectedEdgeId === edge.id) state.selectedEdgeId = null;
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Hidden edge on this canvas');
    }
    return true;
  }

  function deleteEdgeFromGraph(state, stateMod, edgeOrId, ctx) {
    var edge = resolveEdgeArg(state, edgeOrId);
    if (!state || !edge || !edge.predicate) return Promise.resolve(false);
    return getApiFetch()('/browser/edge/delete', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify({
        subject: edge.source,
        predicate: edge.predicate,
        target: edge.target,
      }),
      silent: true,
    })
      .then(function (resp) {
        if (!resp || (typeof resp.ok === 'boolean' && !resp.ok)) {
          throw new Error('HTTP ' + (resp ? resp.status : 'error'));
        }
        return resp.json ? resp.json().catch(function () { return {}; }) : {};
      })
      .then(function (data) {
        state.edges = (state.edges || []).filter(function (e) { return e.id !== edge.id; });
        if (state.selectedEdgeIds) state.selectedEdgeIds.delete(edge.id);
        if (state.selectedEdgeId === edge.id) state.selectedEdgeId = null;
        var eventIri = data && data.event_iri ? data.event_iri : null;
        if (ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation('Removed relationship from graph', eventIri ? { eventIri: eventIri } : undefined);
        }
        if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
          root.SemPKM.showToast('Relationship removed from graph');
        }
        return true;
      })
      .catch(function (err) {
        if (ctx && typeof ctx.setStatus === 'function') {
          ctx.setStatus('Failed to delete edge from graph', true);
        }
        if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
          root.SemPKM.showToast('Failed to delete edge: ' + (err && err.message ? err.message : 'error'), { type: 'error' });
        }
        return false;
      });
  }

  function openEdgeLabelEditor(state, edge, screenX, screenY, ctx) {
    if (!state || !edge || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();
    state.editingEdgeId = edge.id;

    var wrap = document.createElement('div');
    wrap.className = 'spatial-edge-label-editor-popover spatial-popover';
    wrap.setAttribute('role', 'dialog');
    wrap.setAttribute('aria-label', 'Edit Edge Label');

    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    wrap.style.position = 'fixed';
    wrap.style.left = Math.max(12, Math.min(vw - 240, Math.round((screenX || 200) - 100))) + 'px';
    wrap.style.top = Math.max(12, Math.min(vh - 80, Math.round((screenY || 200) - 18))) + 'px';

    var input = document.createElement('input');
    input.type = 'text';
    input.className = 'spatial-popover-input spatial-edge-label-input';
    input.value = edge.label || '';
    input.placeholder = 'Edge label…';
    wrap.appendChild(input);
    document.body.appendChild(wrap);

    var done = false;
    function close(commit) {
      if (done) return;
      done = true;
      state.editingEdgeId = null;
      var val = (input.value || '').trim();
      if (wrap.parentNode) wrap.parentNode.removeChild(wrap);
      document.removeEventListener('pointerdown', onOutside, true);
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === wrap) {
        root.__sempkmActiveCanvasPopover = null;
      }
      if (commit && val !== (edge.label || '')) {
        edge.label = val;
        if (ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation('Updated edge label');
        }
      }
    }
    function onOutside(e) {
      if (wrap.contains && wrap.contains(e.target)) return;
      close(true);
    }

    document.addEventListener('pointerdown', onOutside, true);
    registerActivePopover(wrap, function () { close(false); });

    input.addEventListener('keydown', function (e) {
      e.stopPropagation();
      if (e.key === 'Enter') {
        e.preventDefault();
        close(true);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        close(false);
      }
    });

    if (typeof input.focus === 'function') {
      try { input.focus(); } catch (_) {}
    }
    if (typeof input.select === 'function') {
      try { input.select(); } catch (_) {}
    }
    return wrap;
  }

  // ------------------------------------------------------------------
  // 6. Strict-CSP Right-Click Context Menu
  // ------------------------------------------------------------------

  function openContextMenu(state, stateMod, targetInfo, clientX, clientY, ctx) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();

    var menu = document.createElement('div');
    menu.className = 'spatial-popover spatial-context-menu';
    menu.setAttribute('role', 'menu');
    menu.setAttribute('aria-label', 'Canvas context menu');

    var items = [];
    var kind = targetInfo && targetInfo.kind ? targetInfo.kind : 'canvas';

    if (kind === 'edge' && targetInfo.edge) {
      var edge = targetInfo.edge;
      var curRouting = edge.routing || 'straight';
      var curArrow = edge.arrowheads || (edge.fromEnd === 'arrow' ? 'both' : (edge.toEnd === 'none' ? 'none' : 'end'));
      var edgesMod = root.SemPKMCanvasEdges || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.edges);
      if (edgesMod && typeof edgesMod.canUpgradeAnnotationEdge === 'function' && edgesMod.canUpgradeAnnotationEdge(state, edge, stateMod)) {
        items.push({ id: 'edge-upgrade', label: '↑ Upgrade to Relationship…' });
        items.push({ divider: true });
      }
      items.push(
        { id: 'edge-label', label: 'Edit Label', hint: 'Double-click' },
        { divider: true },
        { id: 'edge-route-curved', label: (curRouting === 'curved' ? '✓ ' : '') + 'Routing: Curved' },
        { id: 'edge-route-straight', label: (curRouting === 'straight' ? '✓ ' : '') + 'Routing: Straight' },
        { id: 'edge-route-elbow', label: (curRouting === 'elbow' ? '✓ ' : '') + 'Routing: Elbow' },
        { divider: true },
        { id: 'edge-arrow-end', label: (curArrow === 'end' ? '✓ ' : '') + 'Arrowhead: End' },
        { id: 'edge-arrow-both', label: (curArrow === 'both' ? '✓ ' : '') + 'Arrowhead: Both' },
        { id: 'edge-arrow-none', label: (curArrow === 'none' ? '✓ ' : '') + 'Arrowhead: None' }
      );
      if (Array.isArray(edge.waypoints) && edge.waypoints.length > 0) {
        items.push({ id: 'edge-clear-wp', label: 'Clear Waypoints' });
      }
      items.push(
        { divider: true },
        { id: 'edge-delete', label: 'Delete / Hide Edge…', danger: true }
      );
    } else if (kind === 'node' && targetInfo.node) {
      var node = targetInfo.node;
      var selectedList = getSelectedNodeList(state, stateMod);
      var multiCount = selectedList.length;
      items.push(
        { id: 'node-edit', label: 'Edit Markdown' },
        { id: 'node-flip', label: 'Flip Card', hint: 'F' },
        { id: 'node-duplicate', label: 'Duplicate', hint: 'Ctrl+D' },
        { id: 'node-copy', label: 'Copy', hint: 'Ctrl+C' },
        { id: 'node-cut', label: 'Cut', hint: 'Ctrl+X' },
        { id: 'node-shelf', label: 'Send to Shelf' },
        { divider: true },
        { colorRow: true, currentColor: node.color || '' },
        { divider: true },
        { id: 'z-front', label: 'Bring to Front' },
        { id: 'z-forward', label: 'Bring Forward' },
        { id: 'z-backward', label: 'Send Backward' },
        { id: 'z-back', label: 'Send to Back' },
        { divider: true },
        { id: 'node-lock', label: node.locked ? 'Unlock Card' : 'Lock Card' }
      );
      if (node.storage !== 'ephemeral' && node.nodeType !== 'embed') {
        items.push({ id: 'node-card-fields', label: 'Configure Card Fields…' });
      }
      if (node.storage === 'ephemeral' || node.nodeType === 'shape' || node.nodeType === 'sticky' || node.nodeType === 'mindmap' || node.nodeType === 'draft') {
        items.push({ id: 'node-extract-prop', label: 'Extract Property Chip…' });
        items.push({ id: 'node-batch-promote', label: 'Batch Promote to RDF…' });
      }
      items.push({ id: 'node-narrow-section', label: 'Narrow to Heading Section…' });
      items.push({ id: 'node-lens-frame', label: 'AI Lens (Extract Claims / Counter)…' });
      items.push({ id: 'node-copy-deeplink', label: 'Copy Deep Link' });
      if (node.nodeType === 'shape') {
        items.push({ id: 'node-shape-cycle', label: 'Next Shape (' + (node.shape || 'rounded') + ')' });
      }
      if (multiCount >= 2) {
        items.push(
          { id: 'group-create', label: 'Group Selection', hint: 'Ctrl+G' },
          { id: 'align-left', label: 'Align Left' },
          { id: 'align-center', label: 'Align Center' },
          { id: 'align-top', label: 'Align Top' },
          { id: 'tidy-sel', label: 'Tidy Selection' },
          { id: 'layout-hier', label: 'Auto-Layout: Hierarchical' },
          { id: 'layout-radial', label: 'Auto-Layout: Radial Brain' }
        );
      }
      if (multiCount >= 3) {
        items.push(
          { id: 'dist-h', label: 'Distribute Horizontally' },
          { id: 'dist-v', label: 'Distribute Vertically' }
        );
      }
      if (selectedList.some(function (n) { return !!n.groupId; })) {
        items.push({ id: 'group-ungroup', label: 'Ungroup', hint: 'Ctrl+Shift+G' });
      }
      items.push(
        { divider: true },
        { id: 'node-delete', label: 'Remove from Canvas', hint: 'Del', danger: true }
      );
    } else if (kind === 'frame' && targetInfo.frame) {
      var frame = targetInfo.frame;
      items.push(
        { id: 'frame-rename', label: 'Rename Frame' },
        { id: 'frame-color', label: 'Frame Color…' },
        { id: 'frame-layout', label: 'Frame Layout & Policy…' },
        { id: 'frame-auto-layout', label: 'Auto-Layout Frame Subgraph' },
        { id: 'frame-collapse', label: frame.collapsed ? 'Expand Frame' : 'Collapse Frame' }
      );
      if (frame.mode === 'pull') {
        items.push({ id: 'frame-refresh', label: 'Refresh SPARQL Pull' });
      }
      items.push(
        { id: 'frame-batch-promote', label: 'Batch Promote Contents…' },
        { id: 'frame-lens-run', label: 'Run AI Lens Frame…' },
        { id: 'frame-linearize', label: 'Linearize Frame to Markdown…' },
        { id: 'frame-copy-deeplink', label: 'Copy Frame Deep Link' }
      );
      items.push(
        { divider: true },
        { id: 'frame-delete', label: 'Delete Frame', danger: true }
      );
    } else {
      items.push(
        { id: 'canvas-draft', label: 'New Draft Card Here' },
        { id: 'canvas-sticky', label: 'New Sticky Note Here' },
        { id: 'canvas-shape', label: 'New Shape Here' },
        { id: 'canvas-text', label: 'New Text Label Here' },
        { id: 'canvas-convo', label: 'New AI Convo Here' },
        { id: 'canvas-frame', label: 'New Smart Frame Here' },
        { id: 'canvas-mermaid', label: 'Paste Mermaid Diagram…' },
        { divider: true },
        { id: 'canvas-paste', label: 'Paste Here', hint: 'Ctrl+V' },
        { id: 'canvas-select-all', label: 'Select All', hint: 'Ctrl+A' },
        { divider: true },
        { id: 'canvas-find', label: 'Find on Canvas…', hint: 'Ctrl+F' },
        { id: 'canvas-outline', label: 'Toggle Outline Panel' },
        { id: 'canvas-shelf', label: 'Toggle Cross-Canvas Shelf' },
        { id: 'canvas-fit', label: 'Fit View' }
      );
    }

    var bodyHtml = items.map(function (it) {
      if (it.divider) return '<div class="spatial-popover-divider"></div>';
      if (it.colorRow) {
        var dots = CARD_COLOR_PRESETS.map(function (c) {
          var cls = 'spatial-context-color-dot' + ((it.currentColor || '') === c.key ? ' is-active' : '');
          return '<button type="button" class="' + cls + '" data-ctx-color="' + escapeHtml(c.key) + '" title="' + escapeHtml(c.label) + '"></button>';
        }).join('');
        return '<div class="spatial-context-color-row" role="group" aria-label="Card color">' + dots + '</div>';
      }
      var cls = 'spatial-popover-item' + (it.danger ? ' is-danger' : '');
      var hintHtml = it.hint ? ('<span class="spatial-popover-item-hint">' + escapeHtml(it.hint) + '</span>') : '';
      return '<button type="button" class="' + cls + '" data-ctx-op="' + escapeHtml(it.id) + '" role="menuitem"><span class="spatial-popover-item-label">' + escapeHtml(it.label) + '</span>' + hintHtml + '</button>';
    }).join('');

    menu.innerHTML = '<div class="spatial-popover-list">' + bodyHtml + '</div>';

    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    menu.style.position = 'fixed';
    menu.style.left = Math.max(8, Math.min(vw - 240, Math.round(clientX || 120))) + 'px';
    menu.style.top = Math.max(8, Math.min(vh - 340, Math.round(clientY || 120))) + 'px';

    document.body.appendChild(menu);

    function close() {
      if (menu.parentNode) menu.parentNode.removeChild(menu);
      document.removeEventListener('pointerdown', onOutside, true);
      document.removeEventListener('keydown', onKeyDown, true);
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === menu) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    function onOutside(e) {
      if (menu.contains && menu.contains(e.target)) return;
      close();
    }
    function onKeyDown(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        close();
      }
    }
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    registerActivePopover(menu, close);

    menu.addEventListener('click', function (e) {
      var colorBtn = e.target && e.target.closest ? e.target.closest('[data-ctx-color]') : null;
      if (colorBtn && targetInfo.node) {
        var col = colorBtn.getAttribute('data-ctx-color') || '';
        var sel = getSelectedNodeList(state, stateMod);
        var targets = sel.length > 0 ? sel : [targetInfo.node];
        for (var ci = 0; ci < targets.length; ci++) {
          if (col) targets[ci].color = col;
          else delete targets[ci].color;
        }
        close();
        if (ctx && typeof ctx.commitMutation === 'function') ctx.commitMutation('Updated card color');
        return;
      }

      var btn = e.target && e.target.closest ? e.target.closest('[data-ctx-op]') : null;
      if (!btn) return;
      var op = btn.getAttribute('data-ctx-op');
      close();

      if (kind === 'edge' && targetInfo.edge) {
        var ed = targetInfo.edge;
        if (op === 'edge-upgrade' && ctx && typeof ctx.upgradeAnnotationEdge === 'function') {
          ctx.upgradeAnnotationEdge(ed.id, clientX, clientY);
        }
        else if (op === 'edge-label') openEdgeLabelEditor(state, ed, clientX, clientY, ctx);
        else if (op === 'edge-route-curved') { ed.routing = 'curved'; ctx.commitMutation('Edge routing: curved'); }
        else if (op === 'edge-route-straight') { ed.routing = 'straight'; ctx.commitMutation('Edge routing: straight'); }
        else if (op === 'edge-route-elbow') { ed.routing = 'elbow'; ctx.commitMutation('Edge routing: elbow'); }
        else if (op === 'edge-arrow-end') { ed.arrowheads = 'end'; ed.fromEnd = 'none'; ed.toEnd = 'arrow'; ctx.commitMutation('Arrowhead: end'); }
        else if (op === 'edge-arrow-both') { ed.arrowheads = 'both'; ed.fromEnd = 'arrow'; ed.toEnd = 'arrow'; ctx.commitMutation('Arrowhead: both'); }
        else if (op === 'edge-arrow-none') { ed.arrowheads = 'none'; ed.fromEnd = 'none'; ed.toEnd = 'none'; ctx.commitMutation('Arrowhead: none'); }
        else if (op === 'edge-clear-wp') { delete ed.waypoints; ctx.commitMutation('Cleared edge waypoints'); }
        else if (op === 'edge-delete') { openEdgeDeletePopover(state, stateMod, ed, { clientX: clientX, clientY: clientY }, ctx); }
        return;
      }

      if (kind === 'node' && targetInfo.node) {
        if (op === 'node-edit' && ctx.enterInlineEdit) ctx.enterInlineEdit(targetInfo.node.id);
        else if (op === 'node-flip' && ctx.flipNode) ctx.flipNode(targetInfo.node.id);
        else if (op === 'node-duplicate') duplicateSelection(state, stateMod, ctx);
        else if (op === 'node-copy') copySelection(state, stateMod, ctx);
        else if (op === 'node-cut') cutSelection(state, stateMod, ctx);
        else if (op === 'node-shelf') stageSelectedToShelf(state, stateMod, ctx);
        else if (op === 'z-front') changeZIndex(state, stateMod, 'front', ctx);
        else if (op === 'z-forward') changeZIndex(state, stateMod, 'forward', ctx);
        else if (op === 'z-backward') changeZIndex(state, stateMod, 'backward', ctx);
        else if (op === 'z-back') changeZIndex(state, stateMod, 'back', ctx);
        else if (op === 'node-lock') toggleLockSelection(state, stateMod, ctx);
        else if (op === 'node-card-fields') {
          var lMod = root.SemPKMCanvasLens || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.lens);
          if (lMod && typeof lMod.openLensPanel === 'function') {
            var nodeElRef = state.nodeElements && state.nodeElements.get(targetInfo.node.id);
            lMod.openLensPanel(state, nodeElRef || state.viewport, ctx, 'fields');
          }
        }
        else if (op === 'node-extract-prop') {
          var fModEx = root.SemPKMCanvasFormalize || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.formalize);
          if (fModEx && typeof fModEx.openExtractPropertyDialog === 'function') {
            var exNodeEl = state.nodeElements && state.nodeElements.get(targetInfo.node.id);
            fModEx.openExtractPropertyDialog(state, targetInfo.node, '', exNodeEl || state.viewport, ctx);
          }
        }
        else if (op === 'node-batch-promote') {
          var fModBp = root.SemPKMCanvasFormalize || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.formalize);
          if (fModBp && typeof fModBp.openBatchPromoteDialog === 'function') {
            var bpNodeEl = state.nodeElements && state.nodeElements.get(targetInfo.node.id);
            fModBp.openBatchPromoteDialog(state, bpNodeEl || state.viewport, ctx);
          }
        }
        else if (op === 'node-narrow-section') {
          var saModNar = root.SemPKMCanvasSourcesAi || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.sourcesAi);
          if (saModNar && typeof saModNar.openNarrowToSectionDialog === 'function') {
            var narNodeEl = state.nodeElements && state.nodeElements.get(targetInfo.node.id);
            saModNar.openNarrowToSectionDialog(state, targetInfo.node, narNodeEl || state.viewport, ctx);
          }
        }
        else if (op === 'node-lens-frame') {
          var saModLens = root.SemPKMCanvasSourcesAi || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.sourcesAi);
          if (saModLens && typeof saModLens.openLensFrameDialog === 'function') {
            var lensNodeEl = state.nodeElements && state.nodeElements.get(targetInfo.node.id);
            saModLens.openLensFrameDialog(state, targetInfo.node, lensNodeEl || state.viewport, ctx);
          }
        }
        else if (op === 'node-copy-deeplink') {
          var cid = state.currentSessionId || state.canvasId || 'default';
          var link = (typeof window !== 'undefined' ? window.location.origin : '') + '/browser/?canvas=' + encodeURIComponent(cid) + '&node=' + encodeURIComponent(targetInfo.node.id);
          if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(link).catch(function () {});
          }
          if (ctx && typeof ctx.setStatus === 'function') ctx.setStatus('Copied card deep link');
        }
        else if (op === 'layout-hier' || op === 'layout-radial') {
          var lMod2 = root.SemPKMCanvasLens || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.lens);
          if (lMod2 && typeof lMod2.autoLayoutSubgraph === 'function') {
            lMod2.autoLayoutSubgraph(state, { algorithm: op === 'layout-radial' ? 'radial' : 'hierarchical' }, ctx);
          }
        }
        else if (op === 'node-shape-cycle' && targetInfo.node) {
          var vMod = root.SemPKMCanvasVocab || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.vocab);
          if (vMod && Array.isArray(vMod.SHAPE_DEFINITIONS)) {
            var defs = vMod.SHAPE_DEFINITIONS;
            var curIdx = 0;
            for (var si = 0; si < defs.length; si++) {
              if (defs[si].id === targetInfo.node.shape) { curIdx = si; break; }
            }
            var nextDef = defs[(curIdx + 1) % defs.length];
            targetInfo.node.shape = nextDef.id;
            if (ctx && typeof ctx.commitMutation === 'function') ctx.commitMutation('Shape: ' + nextDef.label);
          }
        }
        else if (op === 'group-create') groupSelection(state, stateMod, ctx);
        else if (op === 'group-ungroup') ungroupSelection(state, stateMod, ctx);
        else if (op === 'align-left') alignSelection(state, stateMod, 'left', ctx);
        else if (op === 'align-center') alignSelection(state, stateMod, 'center', ctx);
        else if (op === 'align-top') alignSelection(state, stateMod, 'top', ctx);
        else if (op === 'dist-h') distributeSelection(state, stateMod, 'horizontal', ctx);
        else if (op === 'dist-v') distributeSelection(state, stateMod, 'vertical', ctx);
        else if (op === 'tidy-sel') tidySelection(state, stateMod, ctx);
      else if (op === 'layout-hier' || op === 'layout-radial') {
        var lModArr = root.SemPKMCanvasLens || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.lens);
        if (lModArr && typeof lModArr.autoLayoutSubgraph === 'function') {
          lModArr.autoLayoutSubgraph(state, { algorithm: op === 'layout-radial' ? 'radial' : 'hierarchical' }, ctx);
        }
      }
        else if (op === 'node-delete' && ctx.deleteSelection) ctx.deleteSelection();
        return;
      }

      if (kind === 'frame' && targetInfo.frame) {
        var fr = targetInfo.frame;
        var framesMod = root.SemPKMCanvasFrames || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.frames);
        var frameEl = state.frameElements && state.frameElements.get(fr.id);
        if (op === 'frame-rename' && framesMod && frameEl) framesMod.startFrameInlineRename(state, fr, frameEl, ctx.frameCallbacks);
        else if (op === 'frame-color' && framesMod) framesMod.openFrameColorPopover(state, fr, frameEl || state.viewport, ctx.frameCallbacks);
        else if (op === 'frame-layout' && framesMod && typeof framesMod.openFrameLayoutPopover === 'function') framesMod.openFrameLayoutPopover(state, fr, frameEl || state.viewport, ctx.frameCallbacks);
        else if (op === 'frame-auto-layout') {
          var lModFr = root.SemPKMCanvasLens || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.lens);
          if (lModFr && typeof lModFr.autoLayoutSubgraph === 'function') {
            lModFr.autoLayoutSubgraph(state, { frame: fr, algorithm: 'hierarchical' }, ctx);
          }
        }
        else if (op === 'frame-collapse' && framesMod) framesMod.toggleFrameCollapse(state, fr, ctx.frameCallbacks);
        else if (op === 'frame-refresh' && framesMod) framesMod.refreshPullFrame(state, fr, ctx.frameCallbacks);
        else if (op === 'frame-batch-promote') {
          var fModFrBp = root.SemPKMCanvasFormalize || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.formalize);
          if (fModFrBp && typeof fModFrBp.openBatchPromoteDialog === 'function') {
            fModFrBp.openBatchPromoteDialog(state, frameEl || state.viewport, ctx, fr.id);
          }
        }
        else if (op === 'frame-lens-run') {
          var saModFr = root.SemPKMCanvasSourcesAi || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.sourcesAi);
          if (saModFr && typeof saModFr.openLensFrameDialog === 'function') {
            saModFr.openLensFrameDialog(state, fr, frameEl || state.viewport, ctx);
          }
        }
        else if (op === 'frame-linearize') {
          var fModFrLin = root.SemPKMCanvasFormalize || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.formalize);
          if (fModFrLin && typeof fModFrLin.openFormalizePanel === 'function') {
            fModFrLin.openFormalizePanel(state, frameEl || state.viewport, ctx, 'linearize');
          }
        }
        else if (op === 'frame-copy-deeplink') {
          var cidFr = state.currentSessionId || state.canvasId || 'default';
          var linkFr = (typeof window !== 'undefined' ? window.location.origin : '') + '/browser/?canvas=' + encodeURIComponent(cidFr) + '&frame=' + encodeURIComponent(fr.id);
          if (typeof navigator !== 'undefined' && navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(linkFr).catch(function () {});
          }
          if (ctx && typeof ctx.setStatus === 'function') ctx.setStatus('Copied frame deep link');
        }
        else if (op === 'frame-delete' && ctx.frameCallbacks && ctx.frameCallbacks.onDeleteFrame) ctx.frameCallbacks.onDeleteFrame(fr);
        return;
      }

      var rawWx = (targetInfo && targetInfo.worldPos && typeof targetInfo.worldPos.x === 'number')
        ? targetInfo.worldPos.x
        : (targetInfo ? targetInfo.worldX : undefined);
      var rawWy = (targetInfo && targetInfo.worldPos && typeof targetInfo.worldPos.y === 'number')
        ? targetInfo.worldPos.y
        : (targetInfo ? targetInfo.worldY : undefined);
      var wx = (typeof rawWx === 'number' && isFinite(rawWx)) ? rawWx : 0;
      var wy = (typeof rawWy === 'number' && isFinite(rawWy)) ? rawWy : 0;
      if (op === 'canvas-draft' && ctx.createDraft) ctx.createDraft({ x: wx - 130, y: wy - 44 });
      else if (op === 'canvas-sticky' && ctx.createSticky) ctx.createSticky({ x: wx - 130, y: wy - 44 });
      else if (op === 'canvas-shape' && ctx.createShape) ctx.createShape({ shape: 'rounded', x: wx - 96, y: wy - 48 });
      else if (op === 'canvas-text' && ctx.createTextNode) ctx.createTextNode({ x: wx - 96, y: wy - 36 });
      else if (op === 'canvas-convo' && ctx.createAiConvo) ctx.createAiConvo({ x: wx - 170, y: wy - 120 });
      else if (op === 'canvas-frame' && ctx.openCreateFramePopover) ctx.openCreateFramePopover(null, wx, wy);
      else if (op === 'canvas-mermaid') {
        var vm = root.SemPKMCanvasVocab || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.vocab);
        if (vm && typeof vm.openMermaidPasteDialog === 'function') {
          var mermaidCtx = (typeof rawWx === 'number' && isFinite(rawWx) && typeof rawWy === 'number' && isFinite(rawWy))
            ? Object.assign({}, ctx || {}, { worldPos: { x: wx, y: wy } })
            : ctx;
          vm.openMermaidPasteDialog(state, mermaidCtx);
        }
      }
      else if (op === 'canvas-paste') pasteFromClipboard(state, stateMod, ctx, { worldPos: { x: wx, y: wy } });
      else if (op === 'canvas-select-all') selectAllNodes(state, ctx);
      else if (op === 'canvas-find') openFindBar(state, stateMod, ctx);
      else if (op === 'canvas-outline') toggleOutlinePanel(state, stateMod, ctx);
      else if (op === 'canvas-shelf') toggleShelfDrawer(state, ctx);
      else if (op === 'canvas-fit' && ctx.fitView) ctx.fitView();
    });

    return menu;
  }

  function openArrangeMenu(state, stateMod, anchorEl, ctx) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el
      && root.__sempkmActiveCanvasPopover.el.classList
      && root.__sempkmActiveCanvasPopover.el.classList.contains('spatial-arrange-popover')) {
      dismissActivePopover();
      return null;
    }
    dismissActivePopover();

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-arrange-popover';
    popover.setAttribute('role', 'menu');
    popover.setAttribute('aria-label', 'Arrange selection');

    var rect = (anchorEl && typeof anchorEl.getBoundingClientRect === 'function')
      ? anchorEl.getBoundingClientRect()
      : { left: 200, right: 232, top: 72, bottom: 72, width: 32 };
    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    var estH = 380;
    var isLeftRail = (rect.width > 0 && rect.width <= 52 && rect.left < 400 && rect.top > 50);
    var leftPos = isLeftRail
      ? Math.min(vw - 248, Math.round((rect.right || 64) + 10))
      : Math.max(12, Math.min(vw - 248, Math.round(rect.left || 200)));
    var topPos = isLeftRail
      ? Math.max(12, Math.min(vh - estH - 12, Math.round((rect.top || 120) - 12)))
      : (rect.top > vh * 0.62
        ? Math.max(12, Math.round(rect.top - estH - 10))
        : Math.max(12, Math.min(vh - estH - 12, Math.round((rect.bottom || 72) + 6))));
    popover.style.position = 'fixed';
    popover.style.left = leftPos + 'px';
    popover.style.top = topPos + 'px';

    popover.innerHTML = [
      '<div class="spatial-popover-list">',
        '<button type="button" class="spatial-popover-item" data-arr-op="align-left"><span class="spatial-popover-item-label">Align Left</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="align-center"><span class="spatial-popover-item-label">Align Center</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="align-right"><span class="spatial-popover-item-label">Align Right</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="align-top"><span class="spatial-popover-item-label">Align Top</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="align-middle"><span class="spatial-popover-item-label">Align Middle</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="align-bottom"><span class="spatial-popover-item-label">Align Bottom</span></button>',
        '<div class="spatial-popover-divider"></div>',
        '<button type="button" class="spatial-popover-item" data-arr-op="dist-h"><span class="spatial-popover-item-label">Distribute Horizontally</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="dist-v"><span class="spatial-popover-item-label">Distribute Vertically</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="tidy-sel"><span class="spatial-popover-item-label">Tidy Selection</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="layout-hier"><span class="spatial-popover-item-label">Auto-Layout: Hierarchical</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="layout-radial"><span class="spatial-popover-item-label">Auto-Layout: Radial Brain</span></button>',
        '<div class="spatial-popover-divider"></div>',
        '<button type="button" class="spatial-popover-item" data-arr-op="z-front"><span class="spatial-popover-item-label">Bring to Front</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="z-back"><span class="spatial-popover-item-label">Send to Back</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="lock"><span class="spatial-popover-item-label">Lock / Unlock</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="group"><span class="spatial-popover-item-label">Group Selection</span><span class="spatial-popover-item-hint">Ctrl+G</span></button>',
        '<button type="button" class="spatial-popover-item" data-arr-op="ungroup"><span class="spatial-popover-item-label">Ungroup</span><span class="spatial-popover-item-hint">Ctrl+Shift+G</span></button>',
      '</div>',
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
      if (e.key === 'Escape') { e.preventDefault(); close(); }
    }
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    registerActivePopover(popover, close);

    popover.addEventListener('click', function (e) {
      var btn = e.target && e.target.closest ? e.target.closest('[data-arr-op]') : null;
      if (!btn) return;
      var op = btn.getAttribute('data-arr-op');
      close();
      if (op.indexOf('align-') === 0) alignSelection(state, stateMod, op.slice(6), ctx);
      else if (op === 'dist-h') distributeSelection(state, stateMod, 'horizontal', ctx);
      else if (op === 'dist-v') distributeSelection(state, stateMod, 'vertical', ctx);
      else if (op === 'tidy-sel') tidySelection(state, stateMod, ctx);
      else if (op === 'layout-hier' || op === 'layout-radial') {
        var lModArr = root.SemPKMCanvasLens || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.lens);
        if (lModArr && typeof lModArr.autoLayoutSubgraph === 'function') {
          lModArr.autoLayoutSubgraph(state, { algorithm: op === 'layout-radial' ? 'radial' : 'hierarchical' }, ctx);
        }
      }
      else if (op === 'z-front') changeZIndex(state, stateMod, 'front', ctx);
      else if (op === 'z-back') changeZIndex(state, stateMod, 'back', ctx);
      else if (op === 'lock') toggleLockSelection(state, stateMod, ctx);
      else if (op === 'group') groupSelection(state, stateMod, ctx);
      else if (op === 'ungroup') ungroupSelection(state, stateMod, ctx);
    });

    return popover;
  }

  // ------------------------------------------------------------------
  // 7. Ctrl+F Find Bar & Toggleable Outline Panel
  // ------------------------------------------------------------------

  function computeFindMatches(state, query) {
    var q = String(query || '').trim().toLowerCase();
    if (!q) return [];
    var matches = [];
    var nodes = Array.isArray(state.nodes) ? state.nodes : [];
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!n) continue;
      var hay = [n.title || '', n.markdown || '', n.typeLabel || '', n.uri || '', n.marginNotes || '']
        .join('\n').toLowerCase();
      if (hay.indexOf(q) !== -1) {
        matches.push({ kind: 'node', id: n.id, title: n.title || n.uri || 'Untitled', node: n });
      }
    }
    var frames = Array.isArray(state.frames) ? state.frames : [];
    for (var fi = 0; fi < frames.length; fi++) {
      var f = frames[fi];
      if (!f) continue;
      if (String(f.title || '').toLowerCase().indexOf(q) !== -1) {
        matches.push({ kind: 'frame', id: f.id, title: f.title || 'Frame', frame: f });
      }
    }
    return matches;
  }

  function applyFindHighlights(state) {
    var matchIds = new Set();
    var currentId = null;
    if (state.findOpen && Array.isArray(state.findMatches)) {
      for (var i = 0; i < state.findMatches.length; i++) {
        if (state.findMatches[i].kind === 'node') matchIds.add(state.findMatches[i].id);
      }
      if (state.findMatchIndex >= 0 && state.findMatchIndex < state.findMatches.length) {
        var cur = state.findMatches[state.findMatchIndex];
        if (cur && cur.kind === 'node') currentId = cur.id;
      }
    }
    if (state.nodeElements) {
      state.nodeElements.forEach(function (el, id) {
        el.classList.toggle('is-find-match', matchIds.has(id));
        el.classList.toggle('is-find-current', id === currentId);
      });
    }
  }

  function jumpToFindMatch(state, stateMod, idx, ctx) {
    if (!state.findMatches || state.findMatches.length === 0) {
      state.findMatchIndex = -1;
      applyFindHighlights(state);
      updateFindCountEl(state);
      return null;
    }
    var len = state.findMatches.length;
    var norm = ((idx % len) + len) % len;
    state.findMatchIndex = norm;
    var match = state.findMatches[norm];
    var viewportMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.viewport;

    if (match.kind === 'node' && match.node) {
      var box = getNodeBox(state, match.node);
      if (ctx && typeof ctx.selectNode === 'function') ctx.selectNode(match.node.id);
      if (viewportMod && typeof viewportMod.panToWorld === 'function') {
        viewportMod.panToWorld(state, box.x + box.width / 2, box.y + box.height / 2);
      }
    } else if (match.kind === 'frame' && match.frame) {
      var f = match.frame;
      if (viewportMod && typeof viewportMod.panToWorld === 'function') {
        viewportMod.panToWorld(state, Number(f.x || 0) + Number(f.width || 420) / 2, Number(f.y || 0) + Number(f.height || 300) / 2);
      }
    }
    applyFindHighlights(state);
    updateFindCountEl(state);
    return match;
  }

  function updateFindCountEl(state) {
    if (!state || !state.rootEl) return;
    var countEl = state.rootEl.querySelector('.spatial-find-count');
    if (!countEl) return;
    var total = state.findMatches ? state.findMatches.length : 0;
    if (!state.findQuery) countEl.textContent = '';
    else if (total === 0) countEl.textContent = '0 / 0';
    else countEl.textContent = (state.findMatchIndex + 1) + ' / ' + total;
  }

  function zoomToSelection(state, stateMod, ctx) {
    var viewportMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.viewport;
    if (!viewportMod || typeof viewportMod.zoomToNodes !== 'function') return false;
    var selected = getSelectedNodeList(state, stateMod);
    if (selected.length > 0) {
      viewportMod.zoomToNodes(state, selected.map(function (n) { return n.id; }));
      return true;
    }
    if (state.findOpen && state.findMatchIndex >= 0 && state.findMatches && state.findMatches[state.findMatchIndex]) {
      var m = state.findMatches[state.findMatchIndex];
      if (m.kind === 'node') {
        viewportMod.zoomToNodes(state, [m.id]);
        return true;
      }
    }
    if (ctx && typeof ctx.fitView === 'function') ctx.fitView();
    return false;
  }

  function openFindBar(state, stateMod, ctx) {
    if (!state || !state.rootEl) return null;
    if (ctx) state._craftCtx = ctx;
    state.findOpen = true;
    var bar = state.rootEl.querySelector('.spatial-find-bar');
    if (!bar) {
      bar = document.createElement('div');
      bar.className = 'spatial-find-bar';
      bar.setAttribute('role', 'search');
      bar.setAttribute('aria-label', 'Find on canvas');
      bar.innerHTML = [
        '<input type="search" class="spatial-find-input" placeholder="Find cards &amp; frames…" autocomplete="off">',
        '<span class="spatial-find-count"></span>',
        '<button type="button" class="spatial-find-btn" data-find-op="prev" title="Previous match (Shift+Enter)">↑</button>',
        '<button type="button" class="spatial-find-btn" data-find-op="next" title="Next match (Enter)">↓</button>',
        '<button type="button" class="spatial-find-btn" data-find-op="zoom" title="Zoom to selection">Zoom</button>',
        '<button type="button" class="spatial-popover-close" data-find-op="close" aria-label="Close Find">', SVG_X, '</button>',
      ].join('');
      state.rootEl.appendChild(bar);

      var input = bar.querySelector('.spatial-find-input');
      bar.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
      bar.addEventListener('click', function (e) {
        e.stopPropagation();
        var btn = e.target && e.target.closest ? e.target.closest('[data-find-op]') : null;
        if (!btn) return;
        var op = btn.getAttribute('data-find-op');
        var curCtx = state._craftCtx || ctx;
        if (op === 'prev') jumpToFindMatch(state, stateMod, state.findMatchIndex - 1, curCtx);
        else if (op === 'next') jumpToFindMatch(state, stateMod, state.findMatchIndex + 1, curCtx);
        else if (op === 'zoom') zoomToSelection(state, stateMod, curCtx);
        else if (op === 'close') closeFindBar(state);
      });

      if (input) {
        input.addEventListener('input', function () {
          state.findQuery = input.value || '';
          state.findMatches = computeFindMatches(state, state.findQuery);
          if (state.findMatches.length > 0) {
            jumpToFindMatch(state, stateMod, 0, state._craftCtx || ctx);
          } else {
            state.findMatchIndex = -1;
            applyFindHighlights(state);
            updateFindCountEl(state);
          }
        });
        input.addEventListener('keydown', function (e) {
          e.stopPropagation();
          if (e.key === 'Enter') {
            e.preventDefault();
            jumpToFindMatch(state, stateMod, state.findMatchIndex + (e.shiftKey ? -1 : 1), state._craftCtx || ctx);
          } else if (e.key === 'Escape') {
            e.preventDefault();
            closeFindBar(state);
          }
        });
      }
    }

    bar.hidden = false;
    var inp = bar.querySelector('.spatial-find-input');
    if (inp) {
      if (state.findQuery && inp.value !== state.findQuery) inp.value = state.findQuery;
      if (typeof inp.focus === 'function') {
        try { inp.focus(); } catch (_) {}
      }
      if (typeof inp.select === 'function') {
        try { inp.select(); } catch (_) {}
      }
    }
    syncToolbarToggleStates(state);
    return bar;
  }

  function closeFindBar(state) {
    if (!state) return;
    state.findOpen = false;
    state.findMatches = [];
    state.findMatchIndex = -1;
    applyFindHighlights(state);
    if (state.rootEl) {
      var bar = state.rootEl.querySelector('.spatial-find-bar');
      if (bar) bar.hidden = true;
    }
    syncToolbarToggleStates(state);
  }

  function toggleFindBar(state, stateMod, ctx) {
    if (!state) return false;
    if (state.findOpen) {
      closeFindBar(state);
      return false;
    }
    openFindBar(state, stateMod, ctx);
    return true;
  }

  function renderOutlinePanel(state, stateMod, ctx) {
    if (!state || !state.rootEl) return null;
    var panel = state.rootEl.querySelector('.spatial-outline-panel');
    if (!state.outlineOpen) {
      if (panel) panel.hidden = true;
      return panel;
    }
    if (ctx) state._craftCtx = ctx;
    if (!panel) {
      panel = document.createElement('aside');
      panel.className = 'spatial-outline-panel';
      panel.setAttribute('aria-label', 'Canvas Outline');
      panel.innerHTML = [
        '<div class="spatial-panel-header">',
          '<span class="spatial-panel-title">Outline</span>',
          '<button type="button" class="spatial-popover-close" data-outline-close aria-label="Close Outline">', SVG_X, '</button>',
        '</div>',
        '<div class="spatial-outline-search-wrap">',
          '<input type="search" class="spatial-outline-filter" placeholder="Filter outline…">',
        '</div>',
        '<div class="spatial-outline-list"></div>',
      ].join('');
      state.rootEl.appendChild(panel);

      panel.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
      panel.addEventListener('click', function (e) {
        e.stopPropagation();
        if (e.target && e.target.closest && e.target.closest('[data-outline-close]')) {
          state.outlineOpen = false;
          renderOutlinePanel(state, stateMod, ctx);
          syncToolbarToggleStates(state);
          return;
        }
        var row = e.target && e.target.closest ? e.target.closest('[data-outline-kind]') : null;
        if (!row) return;
        var kind = row.getAttribute('data-outline-kind');
        var id = row.getAttribute('data-outline-id');
        var viewportMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.viewport;
        var curCtx = state._craftCtx || ctx;
        if (kind === 'node') {
          var node = stateMod.findNode(state, id);
          if (node) {
            if (curCtx && typeof curCtx.selectNode === 'function') curCtx.selectNode(node.id);
            var box = getNodeBox(state, node);
            if (viewportMod && typeof viewportMod.panToWorld === 'function') {
              viewportMod.panToWorld(state, box.x + box.width / 2, box.y + box.height / 2);
            }
          }
        } else if (kind === 'frame') {
          var frame = stateMod.findFrame(state, id);
          if (frame && viewportMod && typeof viewportMod.panToWorld === 'function') {
            viewportMod.panToWorld(state, Number(frame.x || 0) + Number(frame.width || 420) / 2, Number(frame.y || 0) + Number(frame.height || 300) / 2);
          }
        }
      });

      var filterInp = panel.querySelector('.spatial-outline-filter');
      if (filterInp) {
        filterInp.addEventListener('input', function () {
          state.outlineFilter = filterInp.value || '';
          renderOutlinePanel(state, stateMod, ctx);
        });
        filterInp.addEventListener('keydown', function (e) { e.stopPropagation(); });
      }
    }

    panel.hidden = false;
    var listEl = panel.querySelector('.spatial-outline-list');
    if (!listEl) return panel;

    var needle = String(state.outlineFilter || '').trim().toLowerCase();
    var frames = Array.isArray(state.frames) ? state.frames : [];
    var nodes = Array.isArray(state.nodes) ? state.nodes : [];
    var framesMod = root.SemPKMCanvasFrames || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.frames) || null;
    var ownerFrameByNode = Object.create(null);
    var enclosedByFrame = Object.create(null);

    for (var fi0 = 0; fi0 < frames.length; fi0++) {
      var f0 = frames[fi0];
      if (!f0) continue;
      enclosedByFrame[f0.id] = [];
    }
    for (var ni0 = 0; ni0 < nodes.length; ni0++) {
      var n0 = nodes[ni0];
      if (!n0) continue;
      var box0 = getNodeBox(state, n0);
      var cx0 = box0.x + box0.width / 2;
      var cy0 = box0.y + box0.height / 2;
      var bestFrame = null;
      var bestArea = Infinity;
      for (var fi1 = 0; fi1 < frames.length; fi1++) {
        var f1 = frames[fi1];
        if (!f1) continue;
        var fx1 = Number(f1.x || 0);
        var fy1 = Number(f1.y || 0);
        var fw1 = Number(f1.width || 420);
        var fh1 = (f1.collapsed && typeof f1.expandedHeight === 'number') ? Number(f1.expandedHeight) : Number(f1.height || 300);
        if (cx0 >= fx1 && cx0 <= fx1 + fw1 && cy0 >= fy1 && cy0 <= fy1 + fh1) {
          var area1 = fw1 * fh1;
          if (area1 < bestArea) {
            bestArea = area1;
            bestFrame = f1;
          }
        }
      }
      if (bestFrame) {
        ownerFrameByNode[n0.id] = bestFrame.id;
        enclosedByFrame[bestFrame.id].push(n0);
      }
    }

    var assignedNodeIds = new Set();
    var html = [];

    for (var fi = 0; fi < frames.length; fi++) {
      var f = frames[fi];
      if (!f) continue;
      var enclosed = enclosedByFrame[f.id] || [];
      var frameMatch = !needle || String(f.title || '').toLowerCase().indexOf(needle) !== -1;
      var matchedChildren = enclosed.filter(function (n) {
        return !needle || String(n.title || n.uri || '').toLowerCase().indexOf(needle) !== -1;
      });
      if (!frameMatch && matchedChildren.length === 0) continue;

      var nestedCls = f.parentFrameId ? ' is-indented' : '';
      html.push(
        '<button type="button" class="spatial-outline-item spatial-outline-frame', nestedCls, '" data-outline-kind="frame" data-outline-id="', escapeHtml(f.id), '">',
          '<span class="spatial-outline-badge">', escapeHtml((f.mode || 'group').toUpperCase()), '</span>',
          '<span class="spatial-outline-label">', escapeHtml(f.title || 'Frame'), '</span>',
          '<span class="spatial-outline-count">', enclosed.length, '</span>',
        '</button>'
      );
      for (var ci = 0; ci < enclosed.length; ci++) {
        var cn = enclosed[ci];
        assignedNodeIds.add(cn.id);
        if (needle && String(cn.title || cn.uri || '').toLowerCase().indexOf(needle) === -1 && !frameMatch) continue;
        html.push(renderOutlineNodeRow(state, cn, true));
      }
    }

    for (var ni = 0; ni < nodes.length; ni++) {
      var n = nodes[ni];
      if (!n || assignedNodeIds.has(n.id)) continue;
      if (needle && String(n.title || n.uri || '').toLowerCase().indexOf(needle) === -1) continue;
      html.push(renderOutlineNodeRow(state, n, false));
    }

    if (html.length === 0) {
      listEl.innerHTML = '<div class="spatial-panel-empty">No matching frames or cards</div>';
    } else {
      listEl.innerHTML = html.join('');
    }
    return panel;
  }

  function renderOutlineNodeRow(state, n, indented) {
    var selCls = state.selectedNodeId === n.id ? ' is-selected' : '';
    var indentCls = indented ? ' is-indented' : '';
    var badge = n.typeLabel || (n.nodeType === 'sticky' ? 'Sticky' : (n.storage === 'ephemeral' ? 'Draft' : 'Object'));
    return [
      '<button type="button" class="spatial-outline-item spatial-outline-node', indentCls, selCls,
      '" data-outline-kind="node" data-outline-id="', escapeHtml(n.id), '">',
        '<span class="spatial-outline-label">', escapeHtml(n.title || n.uri || 'Untitled'), '</span>',
        '<span class="spatial-outline-meta">', escapeHtml(badge), '</span>',
      '</button>',
    ].join('');
  }

  function toggleOutlinePanel(state, stateMod, ctx) {
    if (!state) return false;
    state.outlineOpen = !state.outlineOpen;
    renderOutlinePanel(state, stateMod, ctx);
    syncToolbarToggleStates(state);
    return state.outlineOpen;
  }

  // ------------------------------------------------------------------
  // 8. Toolbar Controls Injection (Strict-CSP, no canvas_page.html edit needed)
  // ------------------------------------------------------------------

  function syncToolbarToggleStates(state) {
    if (!state || !state.hostEl) return;
    var findBtn = state.hostEl.querySelector('[data-role="canvas-find-toggle"]');
    var outlineBtn = state.hostEl.querySelector('[data-role="canvas-outline-toggle"]');
    var shelfBtn = state.hostEl.querySelector('[data-role="canvas-shelf-toggle"]');
    if (findBtn) {
      findBtn.classList.toggle('is-active', !!state.findOpen);
      findBtn.setAttribute('aria-pressed', state.findOpen ? 'true' : 'false');
    }
    if (outlineBtn) {
      outlineBtn.classList.toggle('is-active', !!state.outlineOpen);
      outlineBtn.setAttribute('aria-pressed', state.outlineOpen ? 'true' : 'false');
    }
    if (shelfBtn) {
      shelfBtn.classList.toggle('is-active', !!state.shelfOpen);
      shelfBtn.setAttribute('aria-pressed', state.shelfOpen ? 'true' : 'false');
    }
  }

  function ensureCraftToolbarControls(state, stateMod, ctx) {
    if (!state || !state.hostEl || typeof document === 'undefined') return;
    state._craftCtx = ctx;
    var dockUtilEl = state.hostEl.querySelector('[data-role="canvas-dock-utility"]');
    var panelSlotEl = state.hostEl.querySelector('[data-role="canvas-panel-toggles-slot"]');
    var actionsEl = dockUtilEl || state.hostEl.querySelector('.canvas-page-actions');
    if (!actionsEl) return;
    if (state.hostEl.querySelector('[data-role="canvas-craft-group"]')) return;

    var SVG_ARRANGE = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="4" y1="21" x2="4" y2="14"></line><line x1="4" y1="10" x2="4" y2="3"></line><line x1="12" y1="21" x2="12" y2="12"></line><line x1="12" y1="8" x2="12" y2="3"></line><line x1="20" y1="21" x2="20" y2="16"></line><line x1="20" y1="12" x2="20" y2="3"></line><line x1="2" y1="14" x2="6" y2="14"></line><line x1="10" y1="8" x2="14" y2="8"></line><line x1="18" y1="16" x2="22" y2="16"></line></svg>';
    var SVG_FIND = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"></circle><line x1="21" y1="21" x2="16.65" y2="16.65"></line></svg>';
    var SVG_OUTLINE = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="8" y1="6" x2="21" y2="6"></line><line x1="8" y1="12" x2="21" y2="12"></line><line x1="8" y1="18" x2="21" y2="18"></line><line x1="3" y1="6" x2="3.01" y2="6"></line><line x1="3" y1="12" x2="3.01" y2="12"></line><line x1="3" y1="18" x2="3.01" y2="18"></line></svg>';
    var SVG_SHELF = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 16 12 14 15 10 15 8 12 2 12"></polyline><path d="M5.45 5.11L2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"></path></svg>';

    var group = document.createElement('div');
    group.className = 'canvas-toolbar-group';
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', 'Craft tools');
    group.setAttribute('data-role', 'canvas-craft-group');

    var panelButtonsHtml = [
      '<button class="canvas-tb-btn" data-role="canvas-find-toggle" type="button" title="Find on canvas (Ctrl+F)" aria-pressed="false">', SVG_FIND, '<span class="canvas-tb-label">Find</span></button>',
      '<button class="canvas-tb-btn" data-role="canvas-outline-toggle" type="button" title="Toggle canvas Outline panel" aria-pressed="false">', SVG_OUTLINE, '<span class="canvas-tb-label">Outline</span></button>',
      '<button class="canvas-tb-btn" data-role="canvas-shelf-toggle" type="button" title="Toggle Cross-Canvas Shelf" aria-pressed="false">', SVG_SHELF, '<span class="canvas-tb-label">Shelf</span></button>',
    ].join('');

    if (panelSlotEl) {
      group.innerHTML = '<button class="canvas-tb-btn" data-role="canvas-arrange-menu" type="button" title="Align, distribute, tidy selection &amp; layer order" aria-haspopup="menu">' + SVG_ARRANGE + '<span class="canvas-tb-label">Arrange</span></button>';
      panelSlotEl.innerHTML = panelButtonsHtml;
    } else {
      group.innerHTML = '<button class="canvas-tb-btn" data-role="canvas-arrange-menu" type="button" title="Align, distribute, tidy selection &amp; layer order" aria-haspopup="menu">' + SVG_ARRANGE + '<span class="canvas-tb-label">Arrange</span></button>' + panelButtonsHtml;
    }

    var lodPill = actionsEl.querySelector('.canvas-lod-pill');
    if (lodPill && lodPill.parentNode === actionsEl) {
      actionsEl.insertBefore(group, lodPill);
    } else {
      actionsEl.appendChild(group);
    }

    var arrangeBtn = state.hostEl.querySelector('[data-role="canvas-arrange-menu"]');
    var findBtn = state.hostEl.querySelector('[data-role="canvas-find-toggle"]');
    var outlineBtn = state.hostEl.querySelector('[data-role="canvas-outline-toggle"]');
    var shelfBtn = state.hostEl.querySelector('[data-role="canvas-shelf-toggle"]');

    if (arrangeBtn) {
      arrangeBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        openArrangeMenu(state, stateMod, arrangeBtn, state._craftCtx || ctx);
      });
    }
    if (findBtn) {
      findBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        toggleFindBar(state, stateMod, state._craftCtx || ctx);
      });
    }
    if (outlineBtn) {
      outlineBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        toggleOutlinePanel(state, stateMod, state._craftCtx || ctx);
      });
    }
    if (shelfBtn) {
      shelfBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        toggleShelfDrawer(state, state._craftCtx || ctx);
      });
    }
  }

  var api = {
    SHELF_STORAGE_KEY: SHELF_STORAGE_KEY,
    GUIDE_SNAP_THRESHOLD: GUIDE_SNAP_THRESHOLD,
    selectAllNodes: selectAllNodes,
    copySelection: copySelection,
    cutSelection: cutSelection,
    pasteFromClipboard: pasteFromClipboard,
    duplicateSelection: duplicateSelection,
    createNodeFromPastedText: createNodeFromPastedText,
    readShelfFromStorage: readShelfFromStorage,
    loadShelfFromBackend: loadShelfFromBackend,
    stageSelectedToShelf: stageSelectedToShelf,
    placeFromShelf: placeFromShelf,
    removeFromShelf: removeFromShelf,
    clearShelf: clearShelf,
    renderShelfDrawer: renderShelfDrawer,
    toggleShelfDrawer: toggleShelfDrawer,
    computeAndRenderGuides: computeAndRenderGuides,
    clearGuides: clearGuides,
    alignSelection: alignSelection,
    distributeSelection: distributeSelection,
    tidySelection: tidySelection,
    changeZIndex: changeZIndex,
    toggleLockSelection: toggleLockSelection,
    groupSelection: groupSelection,
    ungroupSelection: ungroupSelection,
    openArrangeMenu: openArrangeMenu,
    openEdgeDeletePopover: openEdgeDeletePopover,
    hideEdgeOnCanvas: hideEdgeOnCanvas,
    deleteEdgeFromGraph: deleteEdgeFromGraph,
    openEdgeLabelEditor: openEdgeLabelEditor,
    openContextMenu: openContextMenu,
    openFindBar: openFindBar,
    closeFindBar: closeFindBar,
    toggleFindBar: toggleFindBar,
    zoomToSelection: zoomToSelection,
    renderOutlinePanel: renderOutlinePanel,
    toggleOutlinePanel: toggleOutlinePanel,
    ensureCraftToolbarControls: ensureCraftToolbarControls,
  };

  root.SemPKMCanvasCraft = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.craft = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
