/**
 * SemPKM Spatial Canvas — Core Interactive Engine (Multi-Instance)
 *
 * Orchestrates modular state, viewport, edges, nodes, and embeds for each
 * <sempkm-island island="spatial-canvas"> instance with:
 * - Zero-leak AbortController lifecycle + Dockview visibility pause/resume
 * - 60fps incremental drag & resize (translate3d + rAF edge updates)
 * - All 11 Explorer/View/Dashboard/Query drag-and-drop sources + Dockview
 *   capture-phase dragend fallback
 * - Debounced auto-save (2000ms) + 40-step Undo/Redo (Ctrl+Z / Ctrl+Shift+Z)
 * - 3D flippable cards (Flip button + F hotkey) with marginNotes & OWL badges
 * - Title click -> SemPKM.openTab(), card select -> right-pane Details sync
 * - Batch node semantic metadata hydration via POST /api/canvas/nodes-meta
 */
(function (root) {
  'use strict';

  var EMBED_TYPES = ['dashboard', 'view', 'query', 'object-embed'];

  function getApiFetch() {
    if (typeof root.apiFetch === 'function') return root.apiFetch;
    if (typeof fetch === 'function') return fetch;
    return function () { return Promise.reject(new Error('fetch unavailable')); };
  }

  function looksLikeIri(value) {
    if (!value || typeof value !== 'string') return false;
    return value.indexOf('http://') === 0 || value.indexOf('https://') === 0 || value.indexOf('urn:') === 0;
  }

  function extractNodeMeta(entry) {
    if (!entry || typeof entry !== 'object') return null;
    var typeIri = entry.typeIri || entry.type_iri || '';
    var typeLabel = entry.typeLabel || entry.type_label || '';
    var typeIcon = entry.typeIcon || entry.type_icon || entry.icon || '';
    var typeColor = entry.typeColor || entry.type_color || entry.color || '';
    if (!typeIri && !typeLabel && !typeIcon && !typeColor) return null;
    return {
      typeIri: typeIri,
      typeLabel: typeLabel,
      typeIcon: typeIcon,
      typeColor: typeColor,
    };
  }

  function createCanvasInstance(hostEl, props, ctx, deps) {
    var stateMod = deps.state;
    var viewportMod = deps.viewport;
    var edgesMod = deps.edges;
    var nodesMod = deps.nodes;
    var embedsMod = deps.embeds;

    var rootEl = (hostEl && hostEl.classList && hostEl.classList.contains('spatial-canvas-root'))
      ? hostEl
      : (hostEl ? hostEl.querySelector('.spatial-canvas-root') : null);
    if (!rootEl) return null;

    var viewport = rootEl.querySelector('.spatial-canvas-viewport');
    var layer = rootEl.querySelector('.spatial-canvas-layer');
    var embedLayer = viewport ? viewport.querySelector('.spatial-canvas-embed-layer') : null;
    if (!viewport || !layer) return null;

    var initialSessionId = (props && props.sessionId)
      || rootEl.getAttribute('data-session-id')
      || null;
    if (initialSessionId === '') initialSessionId = null;

    var canvasId = initialSessionId || rootEl.getAttribute('data-canvas-id') || 'default';
    var state = stateMod.createState(canvasId, initialSessionId);
    state.hostEl = hostEl;
    state.rootEl = rootEl;
    state.viewport = viewport;
    state.layer = layer;
    state.embedLayer = embedLayer;

    // AbortController for guaranteed zero-leak teardown
    var localAc = new AbortController();
    var signal = (ctx && ctx.signal) ? ctx.signal : localAc.signal;
    var onFocusCallback = null;

    function notifyActive() {
      if (typeof onFocusCallback === 'function') onFocusCallback(instance);
    }

    function setStatus(message, isError) {
      var el = state.hostEl.querySelector('[data-role="canvas-status"]')
        || state.hostEl.querySelector('.canvas-page-status');
      if (!el) return;
      el.textContent = message || '';
      el.classList.toggle('error', !!isError);
    }

    function updateAutoSavePill(st, status) {
      var pill = state.hostEl.querySelector('[data-role="autosave-pill"]');
      if (!pill) return;
      var labels = {
        idle: st.currentSessionId ? 'Saved' : 'Draft',
        saved: 'Saved',
        saving: 'Saving…',
        unsaved: 'Unsaved',
        error: 'Save failed',
      };
      var effective = status || st.saveStatus || 'idle';
      pill.textContent = labels[effective] || 'Draft';
      pill.setAttribute('data-status', effective);
    }

    function updateHistoryButtons() {
      var undoBtn = state.hostEl.querySelector('[data-role="canvas-undo"]');
      var redoBtn = state.hostEl.querySelector('[data-role="canvas-redo"]');
      if (undoBtn) undoBtn.disabled = !stateMod.canUndo(state);
      if (redoBtn) redoBtn.disabled = !stateMod.canRedo(state);
    }

    function render(options) {
      nodesMod.renderAll(state, deps, options);
      updateHistoryButtons();
    }

    function commitMutation(statusMsg, options) {
      stateMod.pushHistory(state);
      render(options);
      if (statusMsg) setStatus(statusMsg);
      stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
    }

    function syncWorkspaceSelection(nodeId) {
      var node = nodeId ? stateMod.findNode(state, nodeId) : null;
      var iri = (node && node.nodeType !== 'embed' && node.uri) ? node.uri : null;

      try {
        document.dispatchEvent(new CustomEvent('sempkm:canvas-selection', {
          detail: {
            iri: iri,
            nodeId: node ? node.id : null,
            title: node ? node.title : null,
            canvasId: state.canvasId,
          },
        }));
      } catch (_) {}

      if (iri) {
        try {
          document.dispatchEvent(new CustomEvent('sempkm:tab-activated', {
            detail: { tabId: iri, isObjectTab: true, source: 'spatial-canvas' },
          }));
        } catch (_) {}
        if (root.SemPKM && typeof root.SemPKM.refreshRightPane === 'function') {
          try { root.SemPKM.refreshRightPane(iri); } catch (_) {}
        }
      }
    }

    function selectNode(nodeId) {
      if (state.selectedNodeId === nodeId) return;
      state.selectedNodeId = nodeId;
      // Fast class toggle on affected DOM elements (zero innerHTML rebuild)
      state.nodeElements.forEach(function (el, id) {
        el.classList.toggle('spatial-node-selected', id === nodeId);
      });
      state.embedElements.forEach(function (el, id) {
        el.classList.toggle('spatial-node-selected', id === nodeId);
      });
      syncWorkspaceSelection(nodeId);
    }

    function cycleSelection(direction) {
      if (state.nodes.length === 0) return;
      var sorted = stateMod.nodesSpatialOrder(state);
      var nextId;
      if (!state.selectedNodeId) {
        nextId = sorted[direction > 0 ? 0 : sorted.length - 1].id;
      } else {
        var currentIdx = -1;
        for (var i = 0; i < sorted.length; i++) {
          if (sorted[i].id === state.selectedNodeId) { currentIdx = i; break; }
        }
        if (currentIdx === -1) {
          nextId = sorted[0].id;
        } else {
          var next = currentIdx + direction;
          if (next >= sorted.length) next = 0;
          if (next < 0) next = sorted.length - 1;
          nextId = sorted[next].id;
        }
      }
      selectNode(nextId);
    }

    // ── Backend data fetchers ─────────────────────────────────────────

    function hydrateNodesMeta(iris) {
      if (!Array.isArray(iris) || iris.length === 0) return;
      var toFetch = [];
      for (var i = 0; i < iris.length; i++) {
        var iri = iris[i];
        if (!looksLikeIri(iri) || state.nodeMetaRequested[iri]) continue;
        var node = stateMod.findNode(state, iri);
        if (!node || node.nodeType === 'embed') continue;
        if (node.typeLabel && node.typeIcon && node.typeColor) continue;
        state.nodeMetaRequested[iri] = true;
        toFetch.push(iri);
      }
      if (toFetch.length === 0) return;

      var fetcher = getApiFetch();
      fetcher('/api/canvas/nodes-meta', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ iris: toFetch }),
        silent: true,
      })
        .then(function (r) { return r && r.ok ? r.json() : null; })
        .catch(function () { return null; })
        .then(function (data) {
          if (!data || typeof data !== 'object' || !state.mounted) return;
          var map = data.meta || data.nodes || data.items || data;
          var changed = false;

          if (Array.isArray(map)) {
            for (var ai = 0; ai < map.length; ai++) {
              var item = map[ai];
              var itemIri = item && (item.iri || item.id);
              if (!itemIri) continue;
              var metaObj = extractNodeMeta(item);
              var n = stateMod.findNode(state, itemIri);
              if (n && metaObj) {
                if (metaObj.typeIri) n.typeIri = metaObj.typeIri;
                if (metaObj.typeLabel) n.typeLabel = metaObj.typeLabel;
                if (metaObj.typeIcon) n.typeIcon = metaObj.typeIcon;
                if (metaObj.typeColor) n.typeColor = metaObj.typeColor;
                changed = true;
              }
            }
          } else if (map && typeof map === 'object') {
            var keys = Object.keys(map);
            for (var ki = 0; ki < keys.length; ki++) {
              var k = keys[ki];
              var meta = extractNodeMeta(map[k]);
              var targetNode = stateMod.findNode(state, k);
              if (targetNode && meta) {
                if (meta.typeIri) targetNode.typeIri = meta.typeIri;
                if (meta.typeLabel) targetNode.typeLabel = meta.typeLabel;
                if (meta.typeIcon) targetNode.typeIcon = meta.typeIcon;
                if (meta.typeColor) targetNode.typeColor = meta.typeColor;
                changed = true;
              }
            }
          }

          if (changed) {
            render();
          }
        })
        .catch(function () {});
    }

    function fetchNodeBody(iri) {
      if (!looksLikeIri(iri)) return;
      getApiFetch()('/api/canvas/body?iri=' + encodeURIComponent(iri), { silent: true })
        .then(function (r) { return r && r.json ? r.json() : null; })
        .catch(function () { return null; })
        .then(function (data) {
          if (!data || !data.body || !state.mounted) return;
          var node = stateMod.findNode(state, iri);
          if (node) {
            node.markdown = data.body;
            render();
          }
        })
        .catch(function () {});
    }

    function fetchNodeProperties(nodeId, iri) {
      getApiFetch()('/api/canvas/properties?iri=' + encodeURIComponent(iri), { silent: true })
        .then(function (r) { return r && r.json ? r.json() : null; })
        .catch(function () { return null; })
        .then(function (data) {
          if (!state.mounted) return;
          if (data) {
            state.propertyCache[nodeId] = data;
            // Opportunistically populate typeLabel if missing
            var node = stateMod.findNode(state, nodeId);
            if (node && !node.typeLabel && data.type_label) {
              node.typeLabel = data.type_label;
            }
          }
          render();
        })
        .catch(function () {
          if (state.mounted) render();
        });
    }

    function fetchBulkEdges() {
      var allIris = [];
      for (var i = 0; i < state.nodes.length; i++) {
        if (state.nodes[i].nodeType !== 'embed' && looksLikeIri(state.nodes[i].id)) {
          allIris.push(state.nodes[i].id);
        }
      }
      if (allIris.length < 2) return;

      getApiFetch()('/api/canvas/batch-edges', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ iris: allIris }),
        silent: true,
      })
        .then(function (r) { return r && r.json ? r.json() : null; })
        .catch(function () { return null; })
        .then(function (data) {
          if (!data || !Array.isArray(data.edges) || !state.mounted) return;
          var existingEdgeIds = {};
          state.edges.forEach(function (e) { existingEdgeIds[e.id] = true; });
          var added = false;
          data.edges.forEach(function (edge) {
            var edgeId = edge.source + '|' + edge.predicate + '|' + edge.target;
            if (existingEdgeIds[edgeId]) return;
            var edgeObj = {
              id: edgeId,
              source: edge.source,
              target: edge.target,
              label: edge.predicate_label || edge.predicate,
            };
            if (edge.inferred) edgeObj.inferred = true;
            if (edge.mirrored) edgeObj.mirrored = true;
            if (edge.predicate) edgeObj.predicate = edge.predicate;
            state.edges.push(edgeObj);
            existingEdgeIds[edgeId] = true;
            added = true;
          });
          if (added) {
            stateMod.pushHistory(state);
            render();
            stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
          }
        })
        .catch(function () {});
    }

    // ── Node operations ───────────────────────────────────────────────

    function flipNode(nodeId) {
      var model = stateMod.findNode(state, nodeId);
      if (!model || model.nodeType === 'embed') return;
      model.showProperties = !model.showProperties;
      if (model.showProperties) {
        model.collapsed = false;
      }
      stateMod.pushHistory(state);
      render({ animateFlipNodeId: nodeId });
      stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
      if (model.showProperties && !state.propertyCache[nodeId]) {
        fetchNodeProperties(nodeId, model.uri);
      }
    }

    function removeNode(nodeId) {
      state.nodes = state.nodes.filter(function (n) { return n.id !== nodeId; });
      state.edges = state.edges.filter(function (e) { return e.source !== nodeId && e.target !== nodeId; });

      var provenanceKeys = Object.keys(state.expandProvenance);
      for (var i = 0; i < provenanceKeys.length; i++) {
        var children = state.expandProvenance[provenanceKeys[i]];
        var idx = children.indexOf(nodeId);
        if (idx !== -1) children.splice(idx, 1);
      }
      delete state.expandProvenance[nodeId];

      if (state.selectedNodeId === nodeId) {
        state.selectedNodeId = null;
      }
      commitMutation();
    }

    function toggleExpand(nodeId) {
      if (state.expandProvenance[nodeId]) {
        var childIds = state.expandProvenance[nodeId];
        var referencedElsewhere = {};
        var provenanceKeys = Object.keys(state.expandProvenance);
        for (var i = 0; i < provenanceKeys.length; i++) {
          if (provenanceKeys[i] === nodeId) continue;
          var otherChildren = state.expandProvenance[provenanceKeys[i]];
          for (var j = 0; j < otherChildren.length; j++) {
            referencedElsewhere[otherChildren[j]] = true;
          }
        }
        var toRemove = {};
        for (var k = 0; k < childIds.length; k++) {
          if (!referencedElsewhere[childIds[k]]) {
            toRemove[childIds[k]] = true;
          }
        }
        state.nodes = state.nodes.filter(function (n) { return !toRemove[n.id]; });
        state.edges = state.edges.filter(function (e) { return !toRemove[e.source] && !toRemove[e.target]; });
        delete state.expandProvenance[nodeId];
        commitMutation('Collapsed neighbors');
      } else {
        expandNode(nodeId);
      }
    }

    async function expandNode(nodeId) {
      var model = stateMod.findNode(state, nodeId);
      if (!model || model.nodeType === 'embed') return;

      try {
        var response = await getApiFetch()(
          '/api/canvas/subgraph?root_uri=' + encodeURIComponent(model.uri) + '&depth=1',
          { silent: true }
        );
        var data = await response.json();
        if (!data || !Array.isArray(data.nodes) || !state.mounted) return;

        var existingIds = {};
        state.nodes.forEach(function (n) { existingIds[n.id] = true; });

        var newNodeIds = [];
        var newNodes = data.nodes.filter(function (n) {
          var nid = String(n.id || '');
          return nid && !existingIds[nid];
        });

        newNodes.forEach(function (node, idx) {
          var nid = String(node.id || '');
          var angle = (idx / Math.max(newNodes.length, 1)) * Math.PI * 2;
          var radius = 350;
          var added = {
            id: nid,
            title: String(node.label || node.id || 'Resource'),
            uri: nid,
            x: stateMod.snapToGrid(model.x + Math.cos(angle) * radius),
            y: stateMod.snapToGrid(model.y + Math.sin(angle) * radius),
            markdown: '',
            collapsed: false,
          };
          var meta = extractNodeMeta(node);
          if (meta) {
            if (meta.typeIri) added.typeIri = meta.typeIri;
            if (meta.typeLabel) added.typeLabel = meta.typeLabel;
            if (meta.typeIcon) added.typeIcon = meta.typeIcon;
            if (meta.typeColor) added.typeColor = meta.typeColor;
          }
          state.nodes.push(added);
          newNodeIds.push(nid);
          existingIds[nid] = true;
          fetchNodeBody(nid);
        });

        if (Array.isArray(data.edges)) {
          var existingEdgeIds = {};
          state.edges.forEach(function (e) { existingEdgeIds[e.id] = true; });
          data.edges.forEach(function (edge) {
            var source = String(edge.source || '');
            var target = String(edge.target || '');
            var predicate = String(edge.predicate || 'relatedTo');
            if (!source || !target) return;
            var edgeId = source + '|' + predicate + '|' + target;
            if (existingEdgeIds[edgeId]) return;
            var edgeObj = {
              id: edgeId,
              source: source,
              target: target,
              label: String(edge.predicate_label || predicate),
            };
            if (edge.inferred) edgeObj.inferred = true;
            if (edge.mirrored) edgeObj.mirrored = true;
            edgeObj.predicate = predicate;
            state.edges.push(edgeObj);
            existingEdgeIds[edgeId] = true;
          });
        }

        state.expandProvenance[nodeId] = newNodeIds;
        commitMutation('Expanded ' + newNodeIds.length + ' neighbors');
        if (newNodeIds.length > 0) hydrateNodesMeta(newNodeIds);
      } catch (_) {
        setStatus('Expand failed', true);
      }
    }

    function addNodeFromDrag(iri, label, clientX, clientY) {
      if (!iri) return;
      if (stateMod.findNode(state, iri)) {
        setStatus('Already on canvas');
        if (root.SemPKM && root.SemPKM.showToast) root.SemPKM.showToast('Already on canvas');
        return;
      }
      var world = viewportMod.screenToWorld(state, clientX, clientY);
      state.nodes.push({
        id: iri,
        title: label || 'Resource',
        uri: iri,
        x: stateMod.snapToGrid(world.x),
        y: stateMod.snapToGrid(world.y),
        markdown: '',
        collapsed: false,
      });
      commitMutation('Added: ' + (label || iri));
      fetchNodeBody(iri);
      hydrateNodesMeta([iri]);
      fetchBulkEdges();
    }

    function addNodesFromBulkDrop(items, clientX, clientY) {
      var world = viewportMod.screenToWorld(state, clientX, clientY);
      var baseX = stateMod.snapToGrid(world.x);
      var baseY = stateMod.snapToGrid(world.y);
      var cols = 3;
      var colWidth = 260 + stateMod.GRID;
      var rowHeight = 120 + stateMod.GRID;

      var addedIris = [];
      var placed = 0;
      items.forEach(function (item) {
        if (!item || !item.iri || stateMod.findNode(state, item.iri)) return;
        var col = placed % cols;
        var row = Math.floor(placed / cols);
        state.nodes.push({
          id: item.iri,
          title: item.label || 'Resource',
          uri: item.iri,
          x: stateMod.snapToGrid(baseX + col * colWidth),
          y: stateMod.snapToGrid(baseY + row * rowHeight),
          markdown: '',
          collapsed: false,
        });
        addedIris.push(item.iri);
        fetchNodeBody(item.iri);
        placed++;
      });

      if (addedIris.length > 0) {
        commitMutation('Added ' + addedIris.length + ' nodes');
        hydrateNodesMeta(addedIris);
        fetchBulkEdges();
      }
    }

    function addEmbedNode(embedConfig, clientX, clientY) {
      return embedsMod.addEmbedNode(state, deps, embedConfig, clientX, clientY, function (msg) {
        commitMutation(msg);
      });
    }

    // ── Drag & Drop (All 11 sources + Dockview dragend fallback) ──────

    function isOverCanvas(event) {
      if (!state.viewport || !state.visible) return false;
      var rect = state.viewport.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return false;
      return event.clientX >= rect.left && event.clientX <= rect.right &&
             event.clientY >= rect.top && event.clientY <= rect.bottom;
    }

    function onDragOver(event) {
      if (!root.SemPKM || !root.SemPKM.__canvasDragPayload) return;
      if (!isOverCanvas(event)) {
        state.viewport.classList.remove('canvas-drop-active');
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
      state.viewport.classList.add('canvas-drop-active');
      state.lastDragOverCanvas = { x: event.clientX, y: event.clientY };
    }

    function onDragLeave(event) {
      if (!isOverCanvas(event)) {
        state.viewport.classList.remove('canvas-drop-active');
      }
    }

    function handlePayloadDrop(payload, clientX, clientY, dataTransfer) {
      if (payload && Array.isArray(payload.items) && payload.items.length > 1) {
        if (payload.items.length > 20) {
          if (!root.confirm('Drop ' + payload.items.length + ' nodes? This may crowd the canvas.')) {
            return;
          }
        }
        addNodesFromBulkDrop(payload.items, clientX, clientY);
        return;
      }

      if (payload && payload.type && EMBED_TYPES.indexOf(payload.type) !== -1) {
        addEmbedNode({
          type: payload.type,
          id: payload.id || '',
          url: payload.url,
          label: payload.label || 'Embed',
        }, clientX, clientY);
        return;
      }

      var iri = (dataTransfer && dataTransfer.getData && dataTransfer.getData('text/iri'))
        || (payload && payload.iri) || '';
      var label = (dataTransfer && dataTransfer.getData && dataTransfer.getData('text/label'))
        || (payload && payload.label) || '';
      addNodeFromDrag(iri, label, clientX, clientY);
    }

    function onDrop(event) {
      if (!isOverCanvas(event)) return;
      notifyActive();
      event.preventDefault();
      event.stopPropagation();
      state.viewport.classList.remove('canvas-drop-active');
      state.lastDragOverCanvas = null;

      var payload = root.SemPKM ? root.SemPKM.__canvasDragPayload : null;
      handlePayloadDrop(payload, event.clientX, event.clientY, event.dataTransfer);
      if (root.SemPKM) root.SemPKM.__canvasDragPayload = null;
    }

    function onDragEnd() {
      state.viewport.classList.remove('canvas-drop-active');
      if (state.lastDragOverCanvas && root.SemPKM && root.SemPKM.__canvasDragPayload) {
        notifyActive();
        var pos = state.lastDragOverCanvas;
        var payload = root.SemPKM.__canvasDragPayload;
        state.lastDragOverCanvas = null;
        root.SemPKM.__canvasDragPayload = null;
        handlePayloadDrop(payload, pos.x, pos.y, null);
        return;
      }
      state.lastDragOverCanvas = null;
    }

    // ── Pointer Interactions (60fps Incremental Drag & Resize) ────────

    function onWheel(event) {
      notifyActive();
      event.preventDefault();
      var factor = event.deltaY > 0 ? 0.92 : 1.08;
      viewportMod.zoomAtPoint(state, event.clientX, event.clientY, factor);
    }

    function onPointerDown(event) {
      notifyActive();
      var target = event.target;
      if (target && target.closest && (
        target.closest('.spatial-node-markdown a') ||
        target.closest('.spatial-node-chevron') ||
        target.closest('.spatial-node-expand') ||
        target.closest('.spatial-node-flip') ||
        target.closest('.spatial-node-delete') ||
        target.closest('.spatial-node-margin-input') ||
        target.closest('.spatial-node-iri-pill')
      )) {
        // Still select the owning card if clicked on interactive child
        var owningNode = target.closest('.spatial-node');
        if (owningNode && owningNode.dataset.nodeId) {
          selectNode(owningNode.dataset.nodeId);
        }
        return;
      }

      // Resize handle detection — must precede node drag
      var resizeHandle = target && target.closest
        ? target.closest('.spatial-node-resize-handle, .spatial-node-resize-handle-right, .spatial-node-resize-handle-bottom')
        : null;
      if (resizeHandle) {
        event.stopPropagation();
        event.preventDefault();
        var rNodeEl = resizeHandle.closest('.spatial-node');
        if (!rNodeEl) return;
        var rNodeId = rNodeEl.dataset.nodeId;
        var rModel = stateMod.findNode(state, rNodeId);
        if (!rModel) return;

        var handleType = 'corner';
        if (resizeHandle.classList.contains('spatial-node-resize-handle-right')) handleType = 'right';
        else if (resizeHandle.classList.contains('spatial-node-resize-handle-bottom')) handleType = 'bottom';

        state.resizingNodeId = rNodeId;
        state.resizeStartX = event.clientX;
        state.resizeStartY = event.clientY;
        state.resizeStartWidth = rNodeEl.offsetWidth || rModel.width || 260;
        state.resizeStartHeight = rNodeEl.offsetHeight || rModel.height || 140;
        state.resizeHandleType = handleType;
        selectNode(rNodeId);
        return;
      }

      var nodeEl = target && target.closest ? target.closest('.spatial-node') : null;
      if (nodeEl) {
        var nodeId = nodeEl.dataset.nodeId;
        selectNode(nodeId);
        var model = stateMod.findNode(state, nodeId);
        if (!model) return;

        var world = viewportMod.screenToWorld(state, event.clientX, event.clientY);
        state.nodeDragId = nodeId;
        state.nodeDragOffsetX = world.x - model.x;
        state.nodeDragOffsetY = world.y - model.y;
        state.nodeDragStartX = event.clientX;
        state.nodeDragStartY = event.clientY;
        state.nodeDragInitialModelX = model.x;
        state.nodeDragInitialModelY = model.y;
        state.nodeDragMoved = false;
        nodeEl.classList.add('dragging');
        return;
      }

      // Clicking canvas background deselects and begins pan
      if (state.selectedNodeId) {
        selectNode(null);
      }
      state.isPanning = true;
      state.panStartX = event.clientX;
      state.panStartY = event.clientY;
      state.viewport.classList.add('is-panning');
    }

    function onPointerMove(event) {
      if (state.resizingNodeId) {
        var rNode = stateMod.findNode(state, state.resizingNodeId);
        if (!rNode) return;
        var dx = (event.clientX - state.resizeStartX) / state.scale;
        var dy = (event.clientY - state.resizeStartY) / state.scale;

        if (state.resizeHandleType === 'corner' || state.resizeHandleType === 'right') {
          rNode.width = stateMod.snapToGrid(Math.max(160, state.resizeStartWidth + dx));
        }
        if (state.resizeHandleType === 'corner' || state.resizeHandleType === 'bottom') {
          rNode.height = stateMod.snapToGrid(Math.max(80, state.resizeStartHeight + dy));
        }

        nodesMod.updateNodeSizeFast(state, state.resizingNodeId, rNode.width, rNode.height);
        edgesMod.scheduleEdgeUpdate(state, deps);
        return;
      }

      if (state.nodeDragId) {
        var dNode = stateMod.findNode(state, state.nodeDragId);
        if (!dNode) return;
        var moveDist = Math.hypot(event.clientX - state.nodeDragStartX, event.clientY - state.nodeDragStartY);
        if (!state.nodeDragMoved && moveDist < 4) return;
        state.nodeDragMoved = true;

        var world = viewportMod.screenToWorld(state, event.clientX, event.clientY);
        var rawX = world.x - state.nodeDragOffsetX;
        var rawY = world.y - state.nodeDragOffsetY;
        dNode.x = event.altKey ? Math.round(rawX) : stateMod.snapToGrid(rawX);
        dNode.y = event.altKey ? Math.round(rawY) : stateMod.snapToGrid(rawY);

        // 60fps incremental GPU transform + rAF edge update (ZERO innerHTML rebuild!)
        nodesMod.updateNodePositionFast(state, state.nodeDragId, dNode.x, dNode.y);
        edgesMod.scheduleEdgeUpdate(state, deps);
        return;
      }

      if (!state.isPanning) return;
      state.translateX += event.clientX - state.panStartX;
      state.translateY += event.clientY - state.panStartY;
      state.panStartX = event.clientX;
      state.panStartY = event.clientY;
      viewportMod.applyTransform(state);
    }

    function onPointerUp() {
      if (state.resizingNodeId) {
        var finishedResizeId = state.resizingNodeId;
        state.resizingNodeId = null;
        state.resizeHandleType = null;
        edgesMod.cancelEdgeUpdate(state);
        edgesMod.renderEdges(state, deps);
        if (stateMod.findNode(state, finishedResizeId)) {
          stateMod.pushHistory(state);
          updateHistoryButtons();
          stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
        }
        return;
      }

      if (state.nodeDragId) {
        var draggedId = state.nodeDragId;
        var draggedModel = stateMod.findNode(state, draggedId);
        var draggedEl = state.nodeElements.get(draggedId) || state.embedElements.get(draggedId);
        if (draggedEl) draggedEl.classList.remove('dragging');
        state.nodeDragId = null;

        if (state.nodeDragMoved) {
          edgesMod.cancelEdgeUpdate(state);
          edgesMod.renderEdges(state, deps);
          if (draggedModel && (draggedModel.x !== state.nodeDragInitialModelX || draggedModel.y !== state.nodeDragInitialModelY)) {
            stateMod.pushHistory(state);
            updateHistoryButtons();
            stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
          }
        }
        return;
      }

      if (state.isPanning) {
        state.isPanning = false;
        if (state.viewport) state.viewport.classList.remove('is-panning');
      }
    }

    // ── Click & Input Delegation ──────────────────────────────────────

    function onLayerClick(event) {
      var target = event.target;
      if (!target || !target.closest) return;

      var chevronBtn = target.closest('.spatial-node-chevron');
      if (chevronBtn) {
        var cNodeEl = chevronBtn.closest('.spatial-node');
        var cModel = cNodeEl ? stateMod.findNode(state, cNodeEl.dataset.nodeId) : null;
        if (!cModel) return;
        cModel.collapsed = !cModel.collapsed;
        commitMutation();
        return;
      }

      var deleteBtn = target.closest('.spatial-node-delete');
      if (deleteBtn) {
        var dNodeEl = deleteBtn.closest('.spatial-node');
        if (dNodeEl) removeNode(dNodeEl.dataset.nodeId);
        return;
      }

      var expandBtn = target.closest('.spatial-node-expand');
      if (expandBtn) {
        var eNodeEl = expandBtn.closest('.spatial-node');
        if (eNodeEl) toggleExpand(eNodeEl.dataset.nodeId);
        return;
      }

      var flipBtn = target.closest('.spatial-node-flip');
      if (flipBtn) {
        var fNodeEl = flipBtn.closest('.spatial-node');
        if (fNodeEl) flipNode(fNodeEl.dataset.nodeId);
        return;
      }

      var iriPill = target.closest('.spatial-node-iri-pill');
      if (iriPill) {
        var iriVal = iriPill.getAttribute('data-iri') || '';
        if (iriVal) {
          if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
            navigator.clipboard.writeText(iriVal).catch(function () {});
          }
          iriPill.classList.add('is-copied');
          setTimeout(function () { iriPill.classList.remove('is-copied'); }, 1400);
          setStatus('Copied IRI');
          if (root.SemPKM && root.SemPKM.showToast) root.SemPKM.showToast('IRI copied');
        }
        return;
      }

      // Clicking .spatial-node-title opens the object tab (when not dragging)
      var titleEl = target.closest('.spatial-node-title');
      if (titleEl && !state.nodeDragMoved) {
        var tNodeEl = titleEl.closest('.spatial-node');
        var tModel = tNodeEl ? stateMod.findNode(state, tNodeEl.dataset.nodeId) : null;
        if (tModel && tModel.nodeType !== 'embed' && tModel.uri && root.SemPKM && typeof root.SemPKM.openTab === 'function') {
          root.SemPKM.openTab(tModel.uri, tModel.title);
          return;
        }
      }

      // Ghost node click — resolve wiki-link and add full node
      var ghostNode = target.closest('.spatial-ghost-node');
      if (ghostNode) {
        var ghostTitle = ghostNode.getAttribute('data-ghost-title');
        if (!ghostTitle) return;
        var ghostX = parseInt(ghostNode.getAttribute('data-ghost-x') || ghostNode.style.left, 10) || 0;
        var ghostY = parseInt(ghostNode.getAttribute('data-ghost-y') || ghostNode.style.top, 10) || 0;
        getApiFetch()('/api/canvas/resolve-wikilinks', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ titles: [ghostTitle] }),
          silent: true,
        })
          .then(function (r) { return r.json(); })
          .catch(function () { return null; })
          .then(function (data) {
            if (!state.mounted) return;
            var iri = data && data.resolved ? data.resolved[ghostTitle] : null;
            if (!iri) {
              if (root.SemPKM && root.SemPKM.showToast) root.SemPKM.showToast('Object not found: ' + ghostTitle);
              return;
            }
            if (stateMod.findNode(state, iri)) {
              setStatus('Already on canvas');
              render();
              return;
            }
            state.nodes.push({
              id: iri,
              title: ghostTitle,
              uri: iri,
              x: stateMod.snapToGrid(ghostX),
              y: stateMod.snapToGrid(ghostY),
              markdown: '',
              collapsed: false,
            });
            commitMutation('Added: ' + ghostTitle);
            fetchNodeBody(iri);
            hydrateNodesMeta([iri]);
          })
          .catch(function () {
            if (root.SemPKM && root.SemPKM.showToast) root.SemPKM.showToast('Object not found: ' + ghostTitle);
          });
        return;
      }

      var link = target.closest('.spatial-node-markdown a');
      if (link) {
        event.preventDefault();
        var href = link.getAttribute('href') || '';
        var sourceEl = link.closest('.spatial-node');
        var source = sourceEl ? stateMod.findNode(state, sourceEl.dataset.nodeId) : null;
        if (!href || href.indexOf('wikilink:') === 0) return;
        if (stateMod.findNode(state, href)) {
          setStatus('Focused existing node: ' + href);
          selectNode(href);
          return;
        }
        if (!root.confirm('Add target node to canvas?\n' + href)) return;
        var baseX = source ? source.x + 320 : 260;
        var baseY = source ? source.y + 40 : 220;
        state.nodes.push({
          id: href,
          title: 'Linked Resource',
          uri: href,
          x: stateMod.snapToGrid(baseX),
          y: stateMod.snapToGrid(baseY),
          markdown: '',
          collapsed: false,
        });
        commitMutation('Added linked node: ' + href);
        fetchNodeBody(href);
        hydrateNodesMeta([href]);
      }
    }

    function onLayerInput(event) {
      var input = event.target;
      if (!input || !input.classList || !input.classList.contains('spatial-node-margin-input')) return;
      var nodeEl = input.closest('.spatial-node');
      var model = nodeEl ? stateMod.findNode(state, nodeEl.dataset.nodeId) : null;
      if (!model) return;
      var val = input.value || '';
      if (val.length > 0) {
        model.marginNotes = val;
      } else {
        delete model.marginNotes;
      }
      stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
    }

    function onLayerChange(event) {
      var input = event.target;
      if (!input || !input.classList || !input.classList.contains('spatial-node-margin-input')) return;
      stateMod.pushHistory(state);
      updateHistoryButtons();
    }

    function onEmbedLayerClick(event) {
      var deleteBtn = event.target && event.target.closest ? event.target.closest('.spatial-node-delete') : null;
      if (deleteBtn) {
        var nodeEl = deleteBtn.closest('.spatial-node');
        if (nodeEl) removeNode(nodeEl.dataset.nodeId);
      }
    }

    // ── Keyboard Navigation (Preserves E2E RDF Tab/Enter + Adds F & Undo/Redo) ──

    function onKeyDown(event) {
      var activeEl = document.activeElement;
      var tag = activeEl ? activeEl.tagName : '';
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      if (activeEl && activeEl.isContentEditable) return;
      if (activeEl && activeEl.closest && (
        activeEl.closest('.dv-tabs-container') ||
        activeEl.closest('.cm-editor')
      )) return;
      if (!state.mounted || !state.viewport || !state.visible) return;
      // Only handle keyboard shortcuts for the active focused canvas instance
      if (deps.getActiveInstance && deps.getActiveInstance() !== instance) return;

      var key = event.key;
      var mod = event.ctrlKey || event.metaKey;

      // Ctrl+S / Cmd+S — save canvas
      if ((key === 's' || key === 'S') && mod) {
        event.preventDefault();
        saveCanvas();
        return;
      }

      // Ctrl+Z / Cmd+Z — Undo, Ctrl+Shift+Z / Ctrl+Y — Redo
      if ((key === 'z' || key === 'Z') && mod) {
        event.preventDefault();
        if (event.shiftKey) {
          redo();
        } else {
          undo();
        }
        return;
      }
      if ((key === 'y' || key === 'Y') && mod) {
        event.preventDefault();
        redo();
        return;
      }

      // Tab / Shift+Tab — cycle selection on RDF canvas
      if (key === 'Tab') {
        event.preventDefault();
        cycleSelection(event.shiftKey ? -1 : 1);
        return;
      }

      if (!state.selectedNodeId) return;
      var node = stateMod.findNode(state, state.selectedNodeId);
      if (!node) return;

      // F hotkey — 3D card flip
      if ((key === 'f' || key === 'F') && !mod && !event.altKey) {
        event.preventDefault();
        flipNode(state.selectedNodeId);
        return;
      }

      var step = event.shiftKey ? stateMod.GRID * 5 : stateMod.GRID;
      switch (key) {
        case 'ArrowUp':
          event.preventDefault();
          node.y -= step;
          nodesMod.updateNodePositionFast(state, node.id, node.x, node.y);
          edgesMod.renderEdges(state, deps);
          stateMod.pushHistory(state);
          updateHistoryButtons();
          stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
          break;
        case 'ArrowDown':
          event.preventDefault();
          node.y += step;
          nodesMod.updateNodePositionFast(state, node.id, node.x, node.y);
          edgesMod.renderEdges(state, deps);
          stateMod.pushHistory(state);
          updateHistoryButtons();
          stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
          break;
        case 'ArrowLeft':
          event.preventDefault();
          node.x -= step;
          nodesMod.updateNodePositionFast(state, node.id, node.x, node.y);
          edgesMod.renderEdges(state, deps);
          stateMod.pushHistory(state);
          updateHistoryButtons();
          stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
          break;
        case 'ArrowRight':
          event.preventDefault();
          node.x += step;
          nodesMod.updateNodePositionFast(state, node.id, node.x, node.y);
          edgesMod.renderEdges(state, deps);
          stateMod.pushHistory(state);
          updateHistoryButtons();
          stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
          break;
        case 'Delete':
        case 'Backspace':
          event.preventDefault();
          var sorted = stateMod.nodesSpatialOrder(state);
          var removedIdx = -1;
          for (var i = 0; i < sorted.length; i++) {
            if (sorted[i].id === state.selectedNodeId) { removedIdx = i; break; }
          }
          removeNode(state.selectedNodeId);
          if (state.nodes.length > 0) {
            var remaining = stateMod.nodesSpatialOrder(state);
            var nextIdx = Math.min(removedIdx, remaining.length - 1);
            if (nextIdx < 0) nextIdx = 0;
            selectNode(remaining[nextIdx].id);
          } else {
            selectNode(null);
          }
          break;
        case 'Enter':
          event.preventDefault();
          toggleExpand(state.selectedNodeId);
          break;
        case 'Escape':
          selectNode(null);
          break;
      }
    }

    // ── Undo / Redo ───────────────────────────────────────────────────

    function applyHistorySnapshot(snap) {
      if (!snap) return;
      stateMod.normalizeDocument(state, snap);
      render();
      stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
    }

    function undo() {
      var prev = stateMod.undo(state);
      if (!prev) return false;
      applyHistorySnapshot(prev);
      setStatus('Undone');
      return true;
    }

    function redo() {
      var next = stateMod.redo(state);
      if (!next) return false;
      applyHistorySnapshot(next);
      setStatus('Redone');
      return true;
    }

    // ── Document Import / Export & Sessions ───────────────────────────

    function exportState() {
      return stateMod.getDocument(state);
    }

    function importState(doc) {
      if (!stateMod.normalizeDocument(state, doc)) return;
      stateMod.resetHistory(state);
      render();
      viewportMod.applyTransform(state);
      viewportMod.updateZoomLabel(state);

      var missingMetaIris = [];
      state.nodes.forEach(function (n) {
        if (n.showProperties && !state.propertyCache[n.id]) {
          fetchNodeProperties(n.id, n.uri);
        }
        if (n.nodeType !== 'embed' && looksLikeIri(n.id) && !n.typeLabel) {
          missingMetaIris.push(n.id);
        }
      });
      if (missingMetaIris.length > 0) {
        hydrateNodesMeta(missingMetaIris);
      }
    }

    async function loadSessionList(opts) {
      var skipLoad = !!(opts && opts.skipLoad);
      try {
        var response = await getApiFetch()('/api/canvas/sessions/list', { silent: true });
        if (!response || !response.ok) return;
        var data = await response.json();
        if (!state.mounted) return;
        var sessions = data.sessions || [];
        var activeId = state.initialSessionId || data.active_session_id || null;

        var select = state.hostEl.querySelector('[data-role="session-select"]')
          || state.hostEl.querySelector('.canvas-session-select');
        if (select) {
          select.innerHTML = '';
          var newOpt = document.createElement('option');
          newOpt.value = '';
          newOpt.textContent = 'New canvas';
          select.appendChild(newOpt);
          for (var i = 0; i < sessions.length; i++) {
            var opt = document.createElement('option');
            opt.value = sessions[i].id;
            opt.textContent = sessions[i].name;
            select.appendChild(opt);
          }
          if (activeId) {
            select.value = activeId;
          }
        }

        state.currentSessionId = activeId;
        if (activeId) {
          state.canvasId = activeId;
          updateAutoSavePill(state, 'saved');
          if (!skipLoad) {
            await loadCanvas(true);
          }
        } else {
          updateAutoSavePill(state, 'idle');
        }
      } catch (_) {
        // Fall back gracefully to empty canvas
      }
    }

    async function _persistSessionAs(name) {
      if (state.isSaving) return null;
      state.isSaving = true;
      updateAutoSavePill(state, 'saving');
      try {
        var response = await getApiFetch()('/api/canvas/sessions', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: name, document: exportState() }),
          silent: true,
        });
        if (!response.ok) throw new Error('HTTP ' + response.status);
        var data = await response.json();
        state.currentSessionId = data.session_id;
        state.canvasId = data.session_id;
        state.initialSessionId = data.session_id;
        await loadSessionList({ skipLoad: true });
        updateAutoSavePill(state, 'saved');
        setStatus('Saved as "' + name + '"');
        if (root.SemPKM && root.SemPKM.showToast) root.SemPKM.showToast('Saved as "' + name + '"');
        try {
          document.dispatchEvent(new CustomEvent('sempkm:canvas-saved', {
            detail: { sessionId: data.session_id, name: name },
          }));
        } catch (_) {}
        return data.session_id;
      } catch (_) {
        updateAutoSavePill(state, 'error');
        setStatus('Save as failed', true);
        if (root.SemPKM && root.SemPKM.showToast) root.SemPKM.showToast('Save as failed');
        return null;
      } finally {
        state.isSaving = false;
      }
    }

    async function saveAs(optionalName) {
      if (state.isSaving) return null;
      if (typeof optionalName === 'string' && optionalName.trim()) {
        return _persistSessionAs(optionalName.trim());
      }
      var showInput = (root.SemPKM && root.SemPKM.showInputDialog) || root.showInputDialog;
      if (typeof showInput === 'function') {
        showInput('Save Canvas Session', 'Session name', function (enteredName) {
          if (enteredName && enteredName.trim()) {
            _persistSessionAs(enteredName.trim());
          }
        }, 'Save');
        return null;
      }
      var fallbackName = typeof root.prompt === 'function' ? root.prompt('Session name:', '') : '';
      if (!fallbackName || !fallbackName.trim()) return null;
      return _persistSessionAs(fallbackName.trim());
    }

    async function saveCanvas(opts) {
      var options = opts || {};
      if (state.isSaving) return;
      stateMod.cancelAutoSave(state);
      if (!state.currentSessionId) {
        if (options.isAutoSave) return;
        return saveAs();
      }
      state.isSaving = true;
      updateAutoSavePill(state, 'saving');
      try {
        var response = await getApiFetch()('/api/canvas/' + encodeURIComponent(state.canvasId || 'default'), {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ document: exportState() }),
          silent: true,
        });
        if (!response.ok) throw new Error('HTTP ' + response.status);
        var data = await response.json();
        updateAutoSavePill(state, 'saved');
        setStatus('Saved ' + (data.updated_at || ''));
        if (!options.silent && root.SemPKM && root.SemPKM.showToast) {
          root.SemPKM.showToast('Canvas saved');
        }
        try {
          document.dispatchEvent(new CustomEvent('sempkm:canvas-saved', {
            detail: { sessionId: state.currentSessionId },
          }));
        } catch (_) {}
      } catch (_) {
        updateAutoSavePill(state, 'error');
        setStatus('Save failed', true);
        if (!options.silent && root.SemPKM && root.SemPKM.showToast) {
          root.SemPKM.showToast('Canvas save failed');
        }
      } finally {
        state.isSaving = false;
      }
    }

    async function loadCanvas(silent) {
      try {
        var response = await getApiFetch()('/api/canvas/' + encodeURIComponent(state.canvasId || 'default'), { silent: true });
        if (!response || !response.ok) throw new Error('Load failed');
        var data = await response.json();
        if (!state.mounted) return;
        if (data && data.document) {
          var hasContent = Array.isArray(data.document.nodes) && data.document.nodes.length > 0;
          if (hasContent) {
            importState(data.document);
            if (!silent) {
              setStatus('Loaded ' + (data.updated_at || ''));
              if (root.SemPKM && root.SemPKM.showToast) root.SemPKM.showToast('Canvas loaded');
            }
          } else {
            state.nodes = [];
            state.edges = [];
            state.expandProvenance = {};
            stateMod.resetHistory(state);
            render();
          }
          updateAutoSavePill(state, 'saved');
        }
      } catch (_) {
        if (!silent) {
          setStatus('Load failed', true);
          if (root.SemPKM && root.SemPKM.showToast) root.SemPKM.showToast('Canvas load failed');
        }
      }
    }

    async function loadSession(sessionId) {
      if (!sessionId) {
        state.nodes = [];
        state.edges = [];
        state.expandProvenance = {};
        state.currentSessionId = null;
        state.initialSessionId = null;
        state.canvasId = 'new-' + Date.now();
        stateMod.resetHistory(state);
        render();
        updateAutoSavePill(state, 'idle');
        setStatus('New canvas');
        return;
      }
      state.canvasId = sessionId;
      state.currentSessionId = sessionId;
      state.initialSessionId = sessionId;
      var select = state.hostEl.querySelector('[data-role="session-select"]')
        || state.hostEl.querySelector('.canvas-session-select');
      if (select && select.value !== sessionId) select.value = sessionId;
      getApiFetch()('/api/canvas/sessions/' + encodeURIComponent(sessionId) + '/activate', { method: 'PUT', silent: true }).catch(function () {});
      await loadCanvas(false);
    }

    async function deleteSession(sessionId) {
      var targetId = sessionId || state.currentSessionId;
      if (!targetId) return false;
      try {
        var response = await getApiFetch()('/api/canvas/sessions/' + encodeURIComponent(targetId), {
          method: 'DELETE',
          silent: true,
        });
        if (!response || !response.ok) return false;
        if (state.currentSessionId === targetId) {
          state.nodes = [];
          state.edges = [];
          state.expandProvenance = {};
          state.currentSessionId = null;
          state.initialSessionId = null;
          state.canvasId = 'default';
          stateMod.resetHistory(state);
          render();
        }
        await loadSessionList();
        try {
          document.dispatchEvent(new CustomEvent('sempkm:canvas-saved', {
            detail: { sessionId: targetId, deleted: true },
          }));
        } catch (_) {}
        return true;
      } catch (_) {
        return false;
      }
    }

    async function renameSession(sessionId, newName) {
      var targetId = sessionId || state.currentSessionId;
      if (!targetId || !newName || !newName.trim()) return false;
      try {
        var response = await getApiFetch()('/api/canvas/sessions/' + encodeURIComponent(targetId), {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: newName.trim() }),
          silent: true,
        });
        if (!response || !response.ok) return false;
        await loadSessionList({ skipLoad: true });
        try {
          document.dispatchEvent(new CustomEvent('sempkm:canvas-saved', {
            detail: { sessionId: targetId, name: newName.trim() },
          }));
        } catch (_) {}
        return true;
      } catch (_) {
        return false;
      }
    }

    // ── Event Binding with AbortController ────────────────────────────

    function bindEvents() {
      var opt = { signal: signal };
      var captureOpt = { capture: true, signal: signal };

      viewport.addEventListener('wheel', onWheel, { passive: false, signal: signal });
      viewport.addEventListener('pointerdown', onPointerDown, opt);
      layer.addEventListener('click', onLayerClick, opt);
      layer.addEventListener('input', onLayerInput, opt);
      layer.addEventListener('change', onLayerChange, opt);
      if (embedLayer) embedLayer.addEventListener('click', onEmbedLayerClick, opt);

      root.addEventListener('pointermove', onPointerMove, opt);
      root.addEventListener('pointerup', onPointerUp, opt);

      // Capture-phase drag-and-drop listeners (before Dockview intercepts)
      document.addEventListener('dragover', onDragOver, captureOpt);
      document.addEventListener('dragleave', onDragLeave, captureOpt);
      document.addEventListener('drop', onDrop, captureOpt);
      document.addEventListener('dragend', onDragEnd, captureOpt);
      document.addEventListener('keydown', onKeyDown, opt);

      // Session dropdown change
      var select = state.hostEl.querySelector('[data-role="session-select"]')
        || state.hostEl.querySelector('.canvas-session-select');
      if (select) {
        select.addEventListener('change', function () {
          notifyActive();
          loadSession(select.value);
        }, opt);
      }

      // Dockview visibility pause/resume (stops rAF work when tab is backgrounded)
      if (ctx && typeof ctx.onVisibility === 'function') {
        ctx.onVisibility(function (isVisible) {
          state.visible = !!isVisible;
          if (!state.visible) {
            edgesMod.cancelEdgeUpdate(state);
          } else if (state.mounted) {
            viewportMod.applyTransform(state);
            edgesMod.renderEdges(state, deps);
          }
        });
      }

      if (ctx && typeof ctx.onResize === 'function') {
        ctx.onResize(function () {
          if (state.mounted && state.visible) {
            viewportMod.applyTransform(state);
          }
        });
      }
    }

    function destroy() {
      if (!state.mounted) return;
      state.mounted = false;
      stateMod.cancelAutoSave(state);
      edgesMod.cancelEdgeUpdate(state);
      embedsMod.closeEmbedPicker(state);
      state.flipTimers.forEach(function (_, id) {
        nodesMod.cancelFlipPending(state, id);
      });
      state.flipTimers.clear();
      try { localAc.abort(); } catch (_) {}
      state.nodeElements.clear();
      state.embedElements.clear();
      state.viewport = null;
      state.layer = null;
      state.embedLayer = null;
      state.svgEl = null;
      state.svgWorldG = null;
    }

    // Boot instance
    edgesMod.ensureSvgLayer(state);
    stateMod.resetHistory(state);
    render();
    viewportMod.applyTransform(state);
    viewportMod.updateZoomLabel(state);
    bindEvents();
    state.mounted = true;

    // Render any toolbar Lucide icons cleanly
    if (typeof window !== 'undefined' && window.lucide && typeof window.lucide.createIcons === 'function') {
      try { window.lucide.createIcons({ nodes: [hostEl] }); } catch (_) {}
    }

    // Load sessions (skips silently in offline/unit-test environments)
    loadSessionList();

    var instance = {
      state: state,
      hostEl: hostEl,
      rootEl: rootEl,
      setOnFocus: function (cb) { onFocusCallback = cb; },
      zoomIn: function () { notifyActive(); viewportMod.zoomIn(state); },
      zoomOut: function () { notifyActive(); viewportMod.zoomOut(state); },
      resetView: function () { notifyActive(); viewportMod.fitView(state); },
      fitView: function () { notifyActive(); viewportMod.fitView(state); },
      save: function () { notifyActive(); return saveCanvas({ silent: false }); },
      saveAs: function (name) { notifyActive(); return saveAs(name); },
      load: function () { notifyActive(); return loadCanvas(false); },
      loadSession: function (id) { notifyActive(); return loadSession(id); },
      deleteSession: function (id) { notifyActive(); return deleteSession(id); },
      renameSession: function (id, name) { notifyActive(); return renameSession(id, name); },
      exportState: exportState,
      importState: importState,
      addEmbed: addEmbedNode,
      openEmbedPicker: function (anchorEl) {
        notifyActive();
        embedsMod.openEmbedPicker(state, deps, anchorEl, getApiFetch(), addEmbedNode);
      },
      undo: undo,
      redo: redo,
      flipNode: flipNode,
      selectNode: selectNode,
      destroy: destroy,
      unmount: destroy,
    };

    return instance;
  }

  var api = {
    createCanvasInstance: createCanvasInstance,
  };

  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.engine = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
