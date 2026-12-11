/**
 * SemPKM Spatial Canvas — Mind-Map Outliner, Ephemeral Drafts, Auto-Tidy Tree & / Slash Palette
 *
 * Exposes window.SemPKMCanvasMindmap (and __SemPKMCanvasModules.mindmap / module.exports):
 *   - createEphemeralNode(state, opts)
 *   - spawnChildBranch(state, parentNode, opts)
 *   - spawnSiblingNode(state, node, opts)
 *   - toggleBranchCollapse(state, nodeId)
 *   - getHiddenNodeIds(state)
 *   - getDescendantCount(state, nodeId)
 *   - autoTidyTree(state)
 *   - openSlashPalette(state, screenX, screenY, worldX, worldY, callbacks)
 */
(function (root) {
  'use strict';

  var GRID = 24;
  var DEFAULT_NODE_W = 260;
  var DEFAULT_NODE_H = 120;
  var CHILD_GAP_X = 96;
  var HORIZ_SPACING = 320;
  var LEAF_SPACING = 156;

  var idCounter = 0;

  var SLASH_COMMANDS = [
    { id: 'note', cmd: '/note', label: 'Ephemeral Draft', hint: 'Quick scratchpad idea card' },
    { id: 'sticky', cmd: '/sticky', label: 'Sticky Note', hint: 'Warm amber sticky note' },
    { id: 'shape', cmd: '/shape', label: 'Shape Node', hint: 'Freeform diagram shape (rectangle, diamond, pill…)' },
    { id: 'text', cmd: '/text', label: 'Bare Text', hint: 'Chromeless canvas label / heading' },
    { id: 'link', cmd: '/link', label: 'Web Link Card', hint: 'URL bookmark card with hostname pill' },
    { id: 'mindmap', cmd: '/mindmap', label: 'Mind-Map Root', hint: 'Start a collapsible idea tree' },
    { id: 'frame', cmd: '/frame', label: 'Smart Frame', hint: 'Group, SPARQL Pull, or Drop-to-Assert' },
    { id: 'object', cmd: '/object', label: 'Add Existing RDF Object', hint: 'Search knowledge graph objects' },
    { id: 'convo', cmd: '/convo', label: 'AI Convo Note', hint: 'Growing Markdown LLM thread + canvas synthesis' },
    { id: 'portal', cmd: '/portal', label: 'Canvas Portal', hint: 'Link to another saved canvas' },
    { id: 'mermaid', cmd: '/mermaid', label: 'Paste Mermaid', hint: 'Convert Mermaid flowchart to shapes & arrows' },
    { id: 'outline', cmd: '/outline', label: 'Outline to Tree', hint: 'Paste indented Markdown outline as mind-map tree' },
    { id: 'linearize', cmd: '/linearize', label: 'Linearize to Markdown', hint: 'Export canvas, frame, or trail to Markdown' },
    { id: 'discourse', cmd: '/discourse', label: 'New Discourse Canvas', hint: 'Start a Question / Claim / Evidence synthesis board' },
    { id: 'structure', cmd: '/structure', label: 'Structure Lens', hint: 'Detect spatial stacks & clusters' },
    { id: 'trails', cmd: '/trails', label: 'Narrative Trails', hint: 'Author & play guided canvas presentations' },
    { id: 'snapshots', cmd: '/snapshots', label: 'Snapshots & Diff', hint: 'Capture immutable snapshots & Since-Last-Visit diff' },
    { id: 'import', cmd: '/import', label: 'Import .canvas', hint: 'Obsidian JSON Canvas 1.0' },
  ];

  function snap(value) {
    return Math.round(Number(value || 0) / GRID) * GRID;
  }

  function nextEphemeralId() {
    idCounter += 1;
    return 'eph_' + Date.now().toString(36) + '_' + idCounter + '_' + Math.random().toString(36).slice(2, 6);
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function getApiFetch() {
    if (typeof root.apiFetch === 'function') return root.apiFetch;
    if (typeof fetch === 'function') return fetch;
    return function () { return Promise.reject(new Error('fetch unavailable')); };
  }

  function dismissActivePopover() {
    if (root.__sempkmActiveCanvasPopover && typeof root.__sempkmActiveCanvasPopover.close === 'function') {
      root.__sempkmActiveCanvasPopover.close();
    }
  }

  function registerActivePopover(el, closeFn) {
    dismissActivePopover();
    root.__sempkmActiveCanvasPopover = { el: el, close: closeFn };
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
    var w = width || DEFAULT_NODE_W;
    var h = height || DEFAULT_NODE_H;
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      var nw = Number(n.width || DEFAULT_NODE_W);
      var nh = Number(n.height || DEFAULT_NODE_H);
      if (x < n.x + nw - 12 && x + w > n.x + 12 && y < n.y + nh - 12 && y + h > n.y + 12) {
        return true;
      }
    }
    return false;
  }

  function findFreeY(state, x, startY) {
    var y = snap(startY);
    var guard = 0;
    while (hasOverlap(state, x, y, DEFAULT_NODE_W, DEFAULT_NODE_H) && guard < 80) {
      y = snap(y + LEAF_SPACING);
      guard++;
    }
    return y;
  }

  /**
   * Create an ephemeral mind-map or sticky node and append it to state.nodes.
   */
  function createEphemeralNode(state, opts) {
    if (!state) return null;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    var o = opts || {};
    var nodeType = o.nodeType || 'mindmap';
    var node = {
      id: o.id || nextEphemeralId(),
      storage: 'ephemeral',
      nodeType: nodeType,
      x: snap(o.x !== undefined ? o.x : 120),
      y: snap(o.y !== undefined ? o.y : 120),
      title: o.title !== undefined ? String(o.title) : (nodeType === 'sticky' ? 'Sticky Note' : 'New Idea'),
      markdown: o.markdown !== undefined ? String(o.markdown) : '',
      uri: '',
      parentId: o.parentId || null,
      collapsed: false,
      color: o.color || (nodeType === 'sticky' ? 'amber' : 'slate'),
    };
    state.nodes.push(node);
    return node;
  }

  /**
   * Spawn a new ephemeral mind-map child to the right of parentNode, connect with a
   * mindmap-branch edge, unfold parentNode, and return the child node.
   */
  function spawnChildBranch(state, parentNode, opts) {
    if (!state || !parentNode) return null;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    if (!Array.isArray(state.edges)) state.edges = [];
    var o = opts || {};

    var parentW = Number(parentNode.width || DEFAULT_NODE_W);
    var childX = snap(Number(parentNode.x || 0) + parentW + CHILD_GAP_X);

    // Find lowest existing child of this parent so new children stack cleanly
    var lowestChildY = null;
    for (var i = 0; i < state.nodes.length; i++) {
      var n = state.nodes[i];
      if (n.parentId === parentNode.id) {
        if (lowestChildY === null || n.y > lowestChildY) {
          lowestChildY = n.y;
        }
      }
    }
    var desiredY = lowestChildY !== null ? (lowestChildY + LEAF_SPACING) : Number(parentNode.y || 0);
    var childY = findFreeY(state, childX, desiredY);

    var child = createEphemeralNode(state, {
      nodeType: o.nodeType || 'mindmap',
      x: childX,
      y: childY,
      title: o.title !== undefined ? o.title : 'New Idea',
      markdown: o.markdown !== undefined ? o.markdown : '',
      parentId: parentNode.id,
      color: o.color || parentNode.color || 'slate',
    });

    state.edges.push({
      id: 'mm_' + parentNode.id + '->' + child.id,
      source: parentNode.id,
      target: child.id,
      edgeKind: 'mindmap-branch',
      label: '',
    });

    parentNode.collapsed = false;
    return child;
  }

  /**
   * Spawn a new ephemeral sibling below node, sharing node.parentId (and adding a
   * mindmap-branch edge from the parent when node.parentId exists).
   */
  function spawnSiblingNode(state, node, opts) {
    if (!state || !node) return null;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    if (!Array.isArray(state.edges)) state.edges = [];
    var o = opts || {};

    var sibX = snap(Number(node.x || 0));
    var baseY = Number(node.y || 0) + LEAF_SPACING;
    if (node.parentId) {
      for (var i = 0; i < state.nodes.length; i++) {
        var existing = state.nodes[i];
        if (existing.parentId === node.parentId && existing.y >= baseY - 24) {
          baseY = existing.y + LEAF_SPACING;
        }
      }
    }
    var sibY = findFreeY(state, sibX, baseY);

    var sibling = createEphemeralNode(state, {
      nodeType: o.nodeType || node.nodeType || 'mindmap',
      x: sibX,
      y: sibY,
      title: o.title !== undefined ? o.title : 'New Idea',
      markdown: o.markdown !== undefined ? o.markdown : '',
      parentId: node.parentId || null,
      color: o.color || node.color || 'slate',
    });

    if (node.parentId) {
      state.edges.push({
        id: 'mm_' + node.parentId + '->' + sibling.id,
        source: node.parentId,
        target: sibling.id,
        edgeKind: 'mindmap-branch',
        label: '',
      });
    }

    return sibling;
  }

  function buildChildrenMap(state) {
    var map = Object.create(null);
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!n || !n.parentId || n.parentId === n.id) continue;
      if (!map[n.parentId]) map[n.parentId] = [];
      map[n.parentId].push(n.id);
    }
    return map;
  }

  /**
   * Cycle-safe count of direct + transitive children via parentId.
   */
  function getDescendantCount(state, nodeId) {
    if (!state || !nodeId) return 0;
    var childrenMap = buildChildrenMap(state);
    var visited = new Set([nodeId]);
    var queue = (childrenMap[nodeId] || []).slice();
    var count = 0;

    while (queue.length > 0) {
      var cur = queue.shift();
      if (visited.has(cur)) continue;
      visited.add(cur);
      count++;
      var kids = childrenMap[cur];
      if (kids && kids.length > 0) {
        for (var i = 0; i < kids.length; i++) {
          if (!visited.has(kids[i])) queue.push(kids[i]);
        }
      }
    }
    return count;
  }

  /**
   * Cycle-safe Set<string> of all descendant node IDs hidden beneath any collapsed: true ancestor.
   */
  function getHiddenNodeIds(state) {
    var hidden = new Set();
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    if (nodes.length === 0) return hidden;

    var childrenMap = buildChildrenMap(state);
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!n || !n.collapsed) continue;
      var localVisited = new Set([n.id]);
      var queue = (childrenMap[n.id] || []).slice();
      while (queue.length > 0) {
        var cid = queue.shift();
        if (localVisited.has(cid)) continue;
        localVisited.add(cid);
        hidden.add(cid);
        var kids = childrenMap[cid];
        if (kids && kids.length > 0) {
          for (var k = 0; k < kids.length; k++) {
            if (!localVisited.has(kids[k])) queue.push(kids[k]);
          }
        }
      }
    }
    return hidden;
  }

  /**
   * Toggle node.collapsed and return { collapsed, hiddenCount }.
   */
  function toggleBranchCollapse(state, nodeId) {
    var node = findNodeById(state, nodeId);
    if (!node) return { collapsed: false, hiddenCount: 0 };
    node.collapsed = !node.collapsed;
    return {
      collapsed: node.collapsed,
      hiddenCount: node.collapsed ? getDescendantCount(state, nodeId) : 0,
    };
  }

  function isTidyEligible(node) {
    return !!(
      node
      && node.storage === 'ephemeral'
      && node.nodeType !== 'sticky'
      && node.nodeType !== 'embed'
      && node.nodeType !== 'ai-convo'
      && node.nodeType !== 'portal'
      && node.nodeType !== 'htmx-embed'
    );
  }

  /**
   * Compute clean non-overlapping hierarchical tree coordinates strictly for ephemeral
   * mind-map nodes (NEVER moves RDF-backed objects or Smart Frames!), snapped to 24px grid.
   */
  function autoTidyTree(state) {
    if (!state || !Array.isArray(state.nodes)) return { movedCount: 0, rootCount: 0 };

    var eligibleMap = Object.create(null);
    var eligibleList = [];
    for (var i = 0; i < state.nodes.length; i++) {
      var n = state.nodes[i];
      if (isTidyEligible(n)) {
        eligibleMap[n.id] = n;
        eligibleList.push(n);
      }
    }
    if (eligibleList.length === 0) return { movedCount: 0, rootCount: 0 };

    var childrenMap = Object.create(null);
    var roots = [];
    for (var j = 0; j < eligibleList.length; j++) {
      var node = eligibleList[j];
      if (node.parentId && node.parentId !== node.id && eligibleMap[node.parentId]) {
        if (!childrenMap[node.parentId]) childrenMap[node.parentId] = [];
        childrenMap[node.parentId].push(node);
      } else {
        roots.push(node);
      }
    }

    // Break pure cycles where every node in a component has an eligible parent
    if (roots.length === 0 && eligibleList.length > 0) {
      roots.push(eligibleList[0]);
    }

    function spatialCmp(a, b) {
      if (a.y !== b.y) return a.y - b.y;
      return a.x - b.x;
    }

    roots.sort(spatialCmp);
    var parentKeys = Object.keys(childrenMap);
    for (var pk = 0; pk < parentKeys.length; pk++) {
      childrenMap[parentKeys[pk]].sort(spatialCmp);
    }

    var visited = new Set();
    var placedNodes = [];
    var currentCursorY = snap(roots[0].y);

    function layoutSubtree(curNode, depth, baseX) {
      visited.add(curNode.id);
      var rawKids = childrenMap[curNode.id] || [];
      var kids = [];
      for (var k = 0; k < rawKids.length; k++) {
        if (!visited.has(rawKids[k].id)) {
          kids.push(rawKids[k]);
        }
      }

      var targetX = snap(baseX + depth * HORIZ_SPACING);
      var targetY;

      if (kids.length === 0) {
        targetY = snap(currentCursorY);
        currentCursorY += LEAF_SPACING;
      } else {
        var childYs = [];
        for (var ci = 0; ci < kids.length; ci++) {
          childYs.push(layoutSubtree(kids[ci], depth + 1, baseX));
        }
        var midY = (childYs[0] + childYs[childYs.length - 1]) / 2;
        targetY = snap(midY);
      }

      curNode.x = targetX;
      curNode.y = targetY;
      placedNodes.push(curNode.id);
      return targetY;
    }

    for (var r = 0; r < roots.length; r++) {
      var rootNode = roots[r];
      if (visited.has(rootNode.id)) continue;
      if (r > 0) {
        currentCursorY = Math.max(currentCursorY + LEAF_SPACING / 2, snap(rootNode.y));
      }
      var rootBaseX = snap(rootNode.x);
      layoutSubtree(rootNode, 0, rootBaseX);
    }

    // Handle any remaining disconnected cyclic nodes
    for (var u = 0; u < eligibleList.length; u++) {
      if (!visited.has(eligibleList[u].id)) {
        layoutSubtree(eligibleList[u], 0, snap(eligibleList[u].x));
      }
    }

    return { movedCount: placedNodes.length, rootCount: roots.length };
  }

  /**
   * Open keyboard-navigable '/' Quick-Insert floating palette at (screenX, screenY).
   * Supports /note, /sticky, /mindmap, /frame, and /object (via /api/objects/suggest).
   */
  function openSlashPalette(state, screenX, screenY, worldX, worldY, callbacks) {
    var cb = callbacks || {};
    dismissActivePopover();

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-slash-palette';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Canvas Quick Insert');

    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    var left = Math.max(12, Math.min(vw - 356, Number(screenX || 120)));
    var top = Math.max(12, Math.min(vh - 300, Number(screenY || 120)));
    popover.style.position = 'fixed';
    popover.style.left = left + 'px';
    popover.style.top = top + 'px';

    popover.innerHTML = [
      '<div class="spatial-popover-search-wrap">',
        '<span class="spatial-slash-prefix">/</span>',
        '<input type="text" class="spatial-popover-search" placeholder="Insert convo, note, sticky, frame, portal, object, import…" autocomplete="off">',
      '</div>',
      '<div class="spatial-popover-list" role="listbox"></div>',
    ].join('');

    document.body.appendChild(popover);

    var input = popover.querySelector('.spatial-popover-search');
    var listEl = popover.querySelector('.spatial-popover-list');

    var objectMode = false;
    var activeIndex = 0;
    var visibleItems = SLASH_COMMANDS.slice();
    var debounceTimer = null;

    function close() {
      if (debounceTimer) {
        clearTimeout(debounceTimer);
        debounceTimer = null;
      }
      if (popover.parentNode) popover.parentNode.removeChild(popover);
      document.removeEventListener('pointerdown', onOutside, true);
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }

    function onOutside(e) {
      if (popover.contains && popover.contains(e.target)) return;
      close();
    }

    document.addEventListener('pointerdown', onOutside, true);
    registerActivePopover(popover, close);

    function renderItems() {
      if (visibleItems.length === 0) {
        listEl.innerHTML = '<div class="spatial-popover-empty">' + (objectMode ? 'No matching RDF objects' : 'No matching commands') + '</div>';
        return;
      }
      if (activeIndex < 0) activeIndex = 0;
      if (activeIndex >= visibleItems.length) activeIndex = visibleItems.length - 1;

      listEl.innerHTML = visibleItems.map(function (item, idx) {
        var activeCls = idx === activeIndex ? ' is-active' : '';
        if (objectMode) {
          var badge = item.typeLabel ? '<span class="spatial-popover-badge">' + escapeHtml(item.typeLabel) + '</span>' : '';
          return '<button type="button" class="spatial-popover-item' + activeCls + '" data-idx="' + idx + '" role="option">'
            + '<span class="spatial-popover-item-title">' + escapeHtml(item.title || item.iri) + '</span>'
            + badge
            + '</button>';
        }
        return '<button type="button" class="spatial-popover-item' + activeCls + '" data-idx="' + idx + '" role="option">'
          + '<span class="spatial-popover-item-cmd">' + escapeHtml(item.cmd) + '</span>'
          + '<span class="spatial-popover-item-label">' + escapeHtml(item.label) + '</span>'
          + '<span class="spatial-popover-item-hint">' + escapeHtml(item.hint) + '</span>'
          + '</button>';
      }).join('');
    }

    function queryObjects(query) {
      listEl.innerHTML = '<div class="spatial-popover-loading">Searching objects\u2026</div>';
      var url = '/api/objects/suggest?q=' + encodeURIComponent(query || '') + '&limit=10';
      return getApiFetch()(url, { silent: true })
        .then(function (r) { return r && r.ok ? r.json() : []; })
        .catch(function () { return []; })
        .then(function (data) {
          var items = Array.isArray(data) ? data : (data && Array.isArray(data.items) ? data.items : []);
          visibleItems = items;
          activeIndex = 0;
          renderItems();
        });
    }

    function executeItem(item) {
      if (!item) return;

      if (objectMode) {
        close();
        if (typeof cb.onInsertObject === 'function') {
          cb.onInsertObject(item, worldX, worldY);
        }
        return;
      }

      if (item.id === 'object') {
        objectMode = true;
        input.value = '';
        input.placeholder = 'Search RDF objects to place on canvas…';
        queryObjects('');
        if (typeof input.focus === 'function') {
          try { input.focus(); } catch (_) {}
        }
        return;
      }

      close();

      if (item.id === 'convo') {
        if (typeof cb.onCreateConvo === 'function') {
          cb.onCreateConvo({ x: worldX, y: worldY });
        } else if (root.SemPKMCanvasConvo && typeof root.SemPKMCanvasConvo.createConvoNode === 'function') {
          root.SemPKMCanvasConvo.createConvoNode(state, { x: worldX, y: worldY });
          if (typeof cb.onMutated === 'function') cb.onMutated('Added AI Convo Note');
        }
      } else if (item.id === 'portal') {
        if (typeof cb.onOpenPortalPicker === 'function') {
          cb.onOpenPortalPicker(worldX, worldY);
        } else if (typeof cb.onCreatePortal === 'function') {
          cb.onCreatePortal({ x: worldX, y: worldY });
        }
      } else if (item.id === 'import') {
        if (typeof cb.onOpenImport === 'function') {
          cb.onOpenImport();
        } else if (root.SemPKMCanvasInterop && typeof root.SemPKMCanvasInterop.openImportDialog === 'function') {
          root.SemPKMCanvasInterop.openImportDialog(state, {});
        }
      } else if (item.id === 'note') {
        if (typeof cb.onCreateDraft === 'function') {
          cb.onCreateDraft({ nodeType: 'mindmap', x: worldX, y: worldY, title: 'New Idea' });
        } else {
          createEphemeralNode(state, { nodeType: 'mindmap', x: worldX, y: worldY, title: 'New Idea' });
          if (typeof cb.onMutated === 'function') cb.onMutated('Added draft note');
        }
      } else if (item.id === 'sticky') {
        if (typeof cb.onCreateSticky === 'function') {
          cb.onCreateSticky({ nodeType: 'sticky', x: worldX, y: worldY, title: 'Sticky Note', color: 'amber' });
        } else if (typeof cb.onCreateDraft === 'function') {
          cb.onCreateDraft({ nodeType: 'sticky', x: worldX, y: worldY, title: 'Sticky Note', color: 'amber' });
        } else {
          createEphemeralNode(state, { nodeType: 'sticky', x: worldX, y: worldY, title: 'Sticky Note', color: 'amber' });
          if (typeof cb.onMutated === 'function') cb.onMutated('Added sticky note');
        }
      } else if (item.id === 'mindmap') {
        if (typeof cb.onCreateMindmap === 'function') {
          cb.onCreateMindmap({ nodeType: 'mindmap', x: worldX, y: worldY, title: 'Central Idea' });
        } else if (typeof cb.onCreateDraft === 'function') {
          cb.onCreateDraft({ nodeType: 'mindmap', x: worldX, y: worldY, title: 'Central Idea' });
        } else {
          createEphemeralNode(state, { nodeType: 'mindmap', x: worldX, y: worldY, title: 'Central Idea' });
          if (typeof cb.onMutated === 'function') cb.onMutated('Added mind-map root');
        }
      } else if (item.id === 'shape') {
        if (typeof cb.onCreateShape === 'function') {
          cb.onCreateShape({ shape: 'rounded', x: worldX, y: worldY });
        } else if (root.SemPKMCanvasVocab && typeof root.SemPKMCanvasVocab.createShapeNode === 'function') {
          root.SemPKMCanvasVocab.createShapeNode(state, { shape: 'rounded', x: worldX, y: worldY });
          if (typeof cb.onMutated === 'function') cb.onMutated('Added shape node');
        }
      } else if (item.id === 'text') {
        if (typeof cb.onCreateTextNode === 'function') {
          cb.onCreateTextNode({ x: worldX, y: worldY });
        } else if (root.SemPKMCanvasVocab && typeof root.SemPKMCanvasVocab.createTextNode === 'function') {
          root.SemPKMCanvasVocab.createTextNode(state, { x: worldX, y: worldY });
          if (typeof cb.onMutated === 'function') cb.onMutated('Added bare text node');
        }
      } else if (item.id === 'link') {
        if (root.SemPKMCanvasVocab && typeof root.SemPKMCanvasVocab.openLinkPromptDialog === 'function') {
          root.SemPKMCanvasVocab.openLinkPromptDialog(state, { commitMutation: cb.onMutated }, { x: worldX, y: worldY });
        }
      } else if (item.id === 'mermaid') {
        if (root.SemPKMCanvasVocab && typeof root.SemPKMCanvasVocab.openMermaidPasteDialog === 'function') {
          root.SemPKMCanvasVocab.openMermaidPasteDialog(state, { commitMutation: cb.onMutated, worldPos: { x: worldX, y: worldY } });
        }
      } else if (item.id === 'frame') {
        if (typeof cb.onOpenCreateFrame === 'function') {
          cb.onOpenCreateFrame(worldX, worldY);
        }
      } else if (item.id === 'outline' || item.id === 'linearize' || item.id === 'discourse' || item.id === 'structure' || item.id === 'trails' || item.id === 'snapshots') {
        var fMod = root.SemPKMCanvasFormalize || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.formalize);
        if (fMod) {
          var fCtx = { commitMutation: cb.onMutated };
          if (item.id === 'outline' || item.id === 'linearize') fMod.openFormalizePanel(state, state.viewport, fCtx, 'linearize');
          else if (item.id === 'discourse') fMod.openFormalizePanel(state, state.viewport, fCtx, 'discourse');
          else if (item.id === 'structure') fMod.toggleStructureLens(state, undefined, fCtx);
          else if (item.id === 'trails') fMod.openTrailsPanel(state, state.viewport, fCtx);
          else if (item.id === 'snapshots') fMod.openSnapshotsPanel(state, state.viewport, fCtx);
        }
      }
    }

    input.addEventListener('input', function () {
      var raw = (input.value || '').trim();
      var lower = raw.toLowerCase();

      if (objectMode) {
        if (debounceTimer) clearTimeout(debounceTimer);
        debounceTimer = setTimeout(function () { queryObjects(raw); }, 100);
        return;
      }

      if (lower.indexOf('/object ') === 0 || lower.indexOf('object ') === 0) {
        objectMode = true;
        var q = raw.replace(/^\/?object\s+/i, '');
        input.value = q;
        queryObjects(q);
        return;
      }

      var needle = lower.replace(/^\//, '');
      visibleItems = SLASH_COMMANDS.filter(function (c) {
        if (!needle) return true;
        return c.cmd.toLowerCase().indexOf(needle) !== -1
          || c.label.toLowerCase().indexOf(needle) !== -1
          || c.hint.toLowerCase().indexOf(needle) !== -1;
      });
      activeIndex = 0;
      renderItems();
    });

    input.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (visibleItems.length > 0) {
          activeIndex = (activeIndex + 1) % visibleItems.length;
          renderItems();
        }
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        if (visibleItems.length > 0) {
          activeIndex = (activeIndex - 1 + visibleItems.length) % visibleItems.length;
          renderItems();
        }
      } else if (e.key === 'Enter') {
        e.preventDefault();
        executeItem(visibleItems[activeIndex]);
      } else if (e.key === 'Escape') {
        e.preventDefault();
        close();
      }
    });

    listEl.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.spatial-popover-item') : null;
      if (!btn) return;
      var idx = parseInt(btn.dataset.idx, 10);
      if (!isNaN(idx) && visibleItems[idx]) {
        executeItem(visibleItems[idx]);
      }
    });

    renderItems();
    if (typeof input.focus === 'function') {
      try { input.focus(); } catch (_) {}
    }

    return popover;
  }

  var api = {
    HORIZ_SPACING: HORIZ_SPACING,
    LEAF_SPACING: LEAF_SPACING,
    SLASH_COMMANDS: SLASH_COMMANDS,
    createEphemeralNode: createEphemeralNode,
    spawnChildBranch: spawnChildBranch,
    spawnSiblingNode: spawnSiblingNode,
    toggleBranchCollapse: toggleBranchCollapse,
    getHiddenNodeIds: getHiddenNodeIds,
    getDescendantCount: getDescendantCount,
    autoTidyTree: autoTidyTree,
    openSlashPalette: openSlashPalette,
  };

  root.SemPKMCanvasMindmap = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.mindmap = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
