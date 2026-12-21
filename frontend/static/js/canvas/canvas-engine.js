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
    var shaclChips = Array.isArray(entry.shaclChips) ? entry.shaclChips : (Array.isArray(entry.shacl_chips) ? entry.shacl_chips : null);
    if (!typeIri && !typeLabel && !typeIcon && !typeColor && !shaclChips) return null;
    return {
      typeIri: typeIri,
      typeLabel: typeLabel,
      typeIcon: typeIcon,
      typeColor: typeColor,
      shaclChips: shaclChips,
    };
  }

  function getLodMod() {
    return (root && root.SemPKMCanvasLod)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.lod)
      || null;
  }

  function getFramesMod() {
    return (root && root.SemPKMCanvasFrames)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.frames)
      || null;
  }

  function getMindmapMod() {
    return (root && root.SemPKMCanvasMindmap)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.mindmap)
      || null;
  }

  function getPromoteMod() {
    return (root && root.SemPKMCanvasPromote)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.promote)
      || null;
  }

  function getConvoMod() {
    return (root && root.SemPKMCanvasConvo)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.convo)
      || null;
  }

  function getInteropMod() {
    return (root && root.SemPKMCanvasInterop)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.interop)
      || null;
  }

  function getCraftMod() {
    return (root && root.SemPKMCanvasCraft)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.craft)
      || null;
  }

  function getVocabMod() {
    return (root && root.SemPKMCanvasVocab)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.vocab)
      || null;
  }

  function getLensMod() {
    return (root && root.SemPKMCanvasLens)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.lens)
      || null;
  }

  function getFormalizeMod() {
    return (root && root.SemPKMCanvasFormalize)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.formalize)
      || null;
  }

  function getSourcesAiMod() {
    return (root && root.SemPKMCanvasSourcesAi)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.sourcesAi)
      || null;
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

    var framesLayer = viewport.querySelector('.spatial-frames-layer');
    if (!framesLayer && typeof document !== 'undefined') {
      framesLayer = document.createElement('div');
      framesLayer.className = 'spatial-frames-layer';
      viewport.insertBefore(framesLayer, layer);
    }
    var marqueeEl = viewport.querySelector('.spatial-marquee-rect');
    if (!marqueeEl && typeof document !== 'undefined') {
      marqueeEl = document.createElement('div');
      marqueeEl.className = 'spatial-marquee-rect';
      marqueeEl.hidden = true;
      marqueeEl.setAttribute('hidden', '');
      viewport.appendChild(marqueeEl);
    }
    var minimapEl = viewport.querySelector('.spatial-minimap')
      || rootEl.querySelector('.spatial-minimap')
      || hostEl.querySelector('.spatial-minimap');

    var initialSessionId = (props && props.sessionId)
      || rootEl.getAttribute('data-session-id')
      || null;
    if (initialSessionId === '') initialSessionId = null;

    var canvasId = (props && props.canvasId) || initialSessionId || rootEl.getAttribute('data-canvas-id') || 'default';
    var state = stateMod.createState(canvasId, initialSessionId);
    state.embedMode = (props && props.embedMode) || rootEl.getAttribute('data-embed-mode') || null;
    state.hostEl = hostEl;
    state.rootEl = rootEl;
    state.viewport = viewport;
    state.framesLayer = framesLayer;
    state.layer = layer;
    state.embedLayer = embedLayer;
    state.marqueeEl = marqueeEl;
    state.minimapEl = minimapEl;

    // AbortController for guaranteed zero-leak teardown
    var localAc = new AbortController();
    var signal = (ctx && ctx.signal) ? ctx.signal : localAc.signal;
    var onFocusCallback = null;

    function notifyActive() {
      if (typeof onFocusCallback === 'function') onFocusCallback(instance);
    }

    function resetViewportScroll() {
      if (state.viewport) {
        if (state.viewport.scrollLeft) state.viewport.scrollLeft = 0;
        if (state.viewport.scrollTop) state.viewport.scrollTop = 0;
      }
      if (state.rootEl) {
        if (state.rootEl.scrollLeft) state.rootEl.scrollLeft = 0;
        if (state.rootEl.scrollTop) state.rootEl.scrollTop = 0;
      }
    }

    function dismissActiveCanvasPopover() {
      if (root.__sempkmActiveCanvasPopover && typeof root.__sempkmActiveCanvasPopover.close === 'function') {
        try { root.__sempkmActiveCanvasPopover.close(); } catch (_) {}
      }
    }

    function focusViewport() {
      if (!state.viewport || typeof state.viewport.focus !== 'function') return;
      try {
        state.viewport.focus({ preventScroll: true });
      } catch (_) {
        try { state.viewport.focus(); } catch (__) {}
      }
      resetViewportScroll();
    }

    function isEditableElement(el) {
      if (!el) return false;
      var tag = el.tagName ? String(el.tagName).toUpperCase() : '';
      if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
      if (el.isContentEditable) return true;
      if (el.getAttribute && el.getAttribute('contenteditable') === 'true') return true;
      if (el.closest && (
        el.closest('[contenteditable="true"]') ||
        el.closest('.cm-editor') ||
        el.closest('.spatial-node-editor-wrap')
      )) return true;
      return false;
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
        conflict: 'Conflict',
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

    function renderFramesLayer() {
      var framesMod = getFramesMod();
      if (framesMod && typeof framesMod.renderFrames === 'function' && state.framesLayer) {
        framesMod.renderFrames(state, state.framesLayer, buildFrameCallbacks());
      }
    }

    function render(options) {
      var renderOpts = Object.assign({
        convoCallbacks: buildConvoCallbacks(),
        portalCallbacks: buildPortalCallbacks(),
      }, options || {});
      state._lastRenderOpts = renderOpts;
      var framesSyncMod = getFramesMod();
      if (framesSyncMod && typeof framesSyncMod.syncTentativeMembership === 'function') {
        framesSyncMod.syncTentativeMembership(state);
      }
      nodesMod.renderAll(state, deps, renderOpts);
      renderFramesLayer();
      if (viewportMod && typeof viewportMod.updateLodAndMinimap === 'function') {
        viewportMod.updateLodAndMinimap(state);
      }
      updateHistoryButtons();
      var craftMod = getCraftMod();
      if (craftMod && state.outlineOpen && typeof craftMod.renderOutlinePanel === 'function') {
        craftMod.renderOutlinePanel(state, stateMod, buildCraftCtx());
      }
      var vocabMod = getVocabMod();
      if (vocabMod && typeof vocabMod.renderProtoProposalBanner === 'function') {
        vocabMod.renderProtoProposalBanner(state, buildVocabCtx());
      }
      var lensMod = getLensMod();
      if (lensMod) {
        if (typeof lensMod.renderLegendOverlay === 'function') {
          lensMod.renderLegendOverlay(state, buildLensCtx());
        }
        if (typeof lensMod.syncLensToolbarStates === 'function') {
          lensMod.syncLensToolbarStates(state);
        }
      }
      var formalizeMod = getFormalizeMod();
      if (formalizeMod) {
        if (typeof formalizeMod.renderStructureOverlay === 'function') {
          formalizeMod.renderStructureOverlay(state, buildFormalizeCtx());
        }
        if (typeof formalizeMod.renderTrailPlayerBar === 'function') {
          formalizeMod.renderTrailPlayerBar(state, buildFormalizeCtx());
        }
        if (typeof formalizeMod.syncFormalizeToolbarStates === 'function') {
          formalizeMod.syncFormalizeToolbarStates(state);
        }
      }
      var srcAiMod = getSourcesAiMod();
      if (srcAiMod) {
        var saCtx = buildSourcesAiCtx();
        if (typeof srcAiMod.renderMacroClustersOverlay === 'function') {
          srcAiMod.renderMacroClustersOverlay(state, saCtx);
        }
        if (typeof srcAiMod.renderInkStrokes === 'function') {
          srcAiMod.renderInkStrokes(state, saCtx);
        }
        if (typeof srcAiMod.renderNudgesOverlay === 'function') {
          srcAiMod.renderNudgesOverlay(state, saCtx);
        }
        if (typeof srcAiMod.syncSourcesAiToolbarStates === 'function') {
          srcAiMod.syncSourcesAiToolbarStates(state);
        }
      }
    }

    function commitMutation(statusMsg, options) {
      state._stateSeq = (state._stateSeq || 0) + 1;
      var historyMeta = (options && options.eventIri)
        ? { eventIri: options.eventIri, label: statusMsg || '' }
        : null;
      var lensModMut = getLensMod();
      if (lensModMut && typeof lensModMut.evaluateRulesLocal === 'function'
        && ((Array.isArray(state.styleRules) && state.styleRules.length > 0)
          || (Array.isArray(state.lenses) && state.lenses.some(function (l) { return l && l.enabled; })))) {
        lensModMut.evaluateRulesLocal(state);
      }
      stateMod.pushHistory(state, historyMeta);
      render(options);
      if (statusMsg) setStatus(statusMsg);
      stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
    }

    function syncMultiSelectDom() {
      var set = state.selectedNodeIds;
      state.nodeElements.forEach(function (el, id) {
        el.classList.toggle('is-multi-selected', !!(set && set.has(id)));
      });
      state.embedElements.forEach(function (el, id) {
        el.classList.toggle('is-multi-selected', !!(set && set.has(id)));
      });
    }

    function clearMultiSelection() {
      if (state.selectedNodeIds && state.selectedNodeIds.size > 0) {
        state.selectedNodeIds.clear();
        syncMultiSelectDom();
      }
    }

    function findEdgeById(edgeId) {
      if (!edgeId || !Array.isArray(state.edges)) return null;
      for (var i = 0; i < state.edges.length; i++) {
        if (state.edges[i] && state.edges[i].id === edgeId) return state.edges[i];
      }
      return null;
    }

    function clearEdgeSelection(skipRender) {
      var hadEdge = !!(state.selectedEdgeId || (state.selectedEdgeIds && state.selectedEdgeIds.size > 0));
      state.selectedEdgeId = null;
      if (state.selectedEdgeIds) state.selectedEdgeIds.clear();
      if (hadEdge && !skipRender) {
        var saModClr = getSourcesAiMod();
        if (saModClr && typeof saModClr.renderMacroClustersOverlay === 'function') {
          saModClr.renderMacroClustersOverlay(state, buildSourcesAiCtx());
        }
        if (edgesMod && typeof edgesMod.renderEdges === 'function') {
          edgesMod.renderEdges(state, deps);
        }
      }
    }

    function selectEdge(edgeId, additive) {
      if (!edgeId) {
        clearEdgeSelection();
        return;
      }
      if (!additive) {
        clearMultiSelection();
        if (state.selectedNodeId) selectNode(null);
        if (state.selectedEdgeIds) state.selectedEdgeIds.clear();
        state.selectedEdgeId = edgeId;
        if (state.selectedEdgeIds) state.selectedEdgeIds.add(edgeId);
      } else {
        if (!state.selectedEdgeIds) state.selectedEdgeIds = new Set();
        if (state.selectedEdgeIds.has(edgeId)) {
          state.selectedEdgeIds.delete(edgeId);
          if (state.selectedEdgeId === edgeId) {
            state.selectedEdgeId = state.selectedEdgeIds.size > 0 ? Array.from(state.selectedEdgeIds)[0] : null;
          }
        } else {
          state.selectedEdgeIds.add(edgeId);
          state.selectedEdgeId = edgeId;
        }
      }
      focusViewport();
      var saModSel = getSourcesAiMod();
      if (saModSel && typeof saModSel.renderMacroClustersOverlay === 'function') {
        saModSel.renderMacroClustersOverlay(state, buildSourcesAiCtx());
      }
      if (edgesMod && typeof edgesMod.renderEdges === 'function') {
        edgesMod.renderEdges(state, deps);
      }
    }

    function deleteSelectedNodes() {
      if (state.selectedNodeIds && state.selectedNodeIds.size > 1) {
        var removeSet = new Set(state.selectedNodeIds);
        state.nodes = state.nodes.filter(function (n) { return !removeSet.has(n.id); });
        state.edges = state.edges.filter(function (e) { return !removeSet.has(e.source) && !removeSet.has(e.target); });
        state.selectedNodeIds.clear();
        state.selectedNodeId = null;
        commitMutation('Removed ' + removeSet.size + ' cards');
        syncWorkspaceSelection(null);
        return true;
      }
      if (state.selectedNodeId) {
        return removeNode(state.selectedNodeId);
      }
      return false;
    }

    function buildCraftCtx() {
      return {
        commitMutation: commitMutation,
        render: render,
        syncMultiSelectDom: syncMultiSelectDom,
        syncWorkspaceSelection: syncWorkspaceSelection,
        selectNode: selectNode,
        setStatus: setStatus,
        getViewportCenterWorld: getViewportCenterWorld,
        enterInlineEdit: enterInlineEdit,
        flipNode: flipNode,
        deleteSelection: deleteSelectedNodes,
        createDraft: function (opts) { return createDraftNode(opts); },
        createSticky: function (opts) { return createStickyNode(opts); },
        createShape: function (opts) { return createShapeCard(opts); },
        createTextNode: function (opts) { return createBareTextCard(opts); },
        createAiConvo: function (opts) { return createAiConvoNode(opts); },
        upgradeAnnotationEdge: upgradeAnnotationEdge,
        openCreateFramePopover: openCreateFramePopover,
        fitView: function () { viewportMod.fitView(state); },
        frameCallbacks: buildFrameCallbacks(),
      };
    }

    function createShapeCard(opts) {
      var vocabMod = getVocabMod();
      if (!vocabMod || typeof vocabMod.createShapeNode !== 'function') return null;
      var o = Object.assign({}, opts || {});
      if (typeof o.x !== 'number' || typeof o.y !== 'number') {
        var center = getViewportCenterWorld();
        var spot = findFreeSpot(Math.max(48, center.x - 96), Math.max(48, center.y - 48));
        o.x = spot.x;
        o.y = spot.y;
      }
      var created = vocabMod.createShapeNode(state, o);
      clearMultiSelection();
      commitMutation('Added ' + (created.shape || 'shape') + ' shape');
      selectNode(created.id);
      return created;
    }

    function createBareTextCard(opts) {
      var vocabMod = getVocabMod();
      if (!vocabMod || typeof vocabMod.createTextNode !== 'function') return null;
      var o = Object.assign({}, opts || {});
      if (typeof o.x !== 'number' || typeof o.y !== 'number') {
        var center = getViewportCenterWorld();
        var spot = findFreeSpot(Math.max(48, center.x - 108), Math.max(48, center.y - 36));
        o.x = spot.x;
        o.y = spot.y;
      }
      var created = vocabMod.createTextNode(state, o);
      clearMultiSelection();
      commitMutation('Added bare text node');
      selectNode(created.id);
      return created;
    }

    function createLinkCard(opts) {
      var vocabMod = getVocabMod();
      if (!vocabMod || typeof vocabMod.createLinkNode !== 'function') return null;
      var o = Object.assign({}, opts || {});
      if (typeof o.x !== 'number' || typeof o.y !== 'number') {
        var center = getViewportCenterWorld();
        var spot = findFreeSpot(Math.max(48, center.x - 132), Math.max(48, center.y - 72));
        o.x = spot.x;
        o.y = spot.y;
      }
      var created = vocabMod.createLinkNode(state, o);
      clearMultiSelection();
      commitMutation('Added link card');
      selectNode(created.id);
      return created;
    }

    function createFileCard(opts) {
      var vocabMod = getVocabMod();
      if (!vocabMod || typeof vocabMod.createFileNode !== 'function') return null;
      var o = Object.assign({}, opts || {});
      if (typeof o.x !== 'number' || typeof o.y !== 'number') {
        var center = getViewportCenterWorld();
        var spot = findFreeSpot(Math.max(48, center.x - 132), Math.max(48, center.y - 84));
        o.x = spot.x;
        o.y = spot.y;
      }
      var created = vocabMod.createFileNode(state, o);
      clearMultiSelection();
      commitMutation('Added file card');
      selectNode(created.id);
      return created;
    }

    function createImageCard(opts) {
      var vocabMod = getVocabMod();
      if (!vocabMod || typeof vocabMod.createImageNode !== 'function') return null;
      var o = Object.assign({}, opts || {});
      if (typeof o.x !== 'number' || typeof o.y !== 'number') {
        var center = getViewportCenterWorld();
        var spot = findFreeSpot(Math.max(48, center.x - 144), Math.max(48, center.y - 108));
        o.x = spot.x;
        o.y = spot.y;
      }
      var created = vocabMod.createImageNode(state, o);
      clearMultiSelection();
      commitMutation('Added image card');
      selectNode(created.id);
      return created;
    }

    function upgradeAnnotationEdge(edgeId, screenX, screenY) {
      var edge = findEdgeById(edgeId);
      if (!edge || !edgesMod || typeof edgesMod.canUpgradeAnnotationEdge !== 'function') return false;
      if (!edgesMod.canUpgradeAnnotationEdge(state, edge, stateMod)) return false;
      var srcNode = stateMod.findNode(state, edge.source);
      var tgtNode = stateMod.findNode(state, edge.target);
      var promoteMod = getPromoteMod();
      if (!srcNode || !tgtNode || !promoteMod || typeof promoteMod.openPredicatePicker !== 'function') return false;
      var sx = typeof screenX === 'number' ? screenX : 360;
      var sy = typeof screenY === 'number' ? screenY : 240;
      if (typeof screenX !== 'number' && state.viewport && state.viewport.getBoundingClientRect) {
        var rect = state.viewport.getBoundingClientRect();
        sx = Math.round(rect.left + rect.width / 2);
        sy = Math.round(rect.top + rect.height / 2);
      }
      promoteMod.openPredicatePicker(state, srcNode, tgtNode, sx, sy, {
        edgeToUpgrade: edge,
        label: edge.label || '',
        onEdgeUpgraded: function (upgraded, meta) {
          var evIri = meta && meta.eventIri ? meta.eventIri : (upgraded && upgraded.createdEventIri ? upgraded.createdEventIri : null);
          commitMutation('Upgraded annotation arrow', evIri ? { eventIri: evIri } : undefined);
        },
      });
      return true;
    }

    function snapNodeCoords(x, y) {
      return {
        x: stateMod.snapToGrid(x),
        y: stateMod.snapToGrid(y),
      };
    }

    function buildVocabCtx() {
      return {
        commitMutation: commitMutation,
        render: render,
        setStatus: setStatus,
        selectNode: selectNode,
        clearMultiSelection: clearMultiSelection,
        getViewportCenterWorld: getViewportCenterWorld,
        findFreeSpot: findFreeSpot,
        snapNodeCoords: snapNodeCoords,
        enterInlineEdit: enterInlineEdit,
        exportJsonCanvas: exportJsonCanvas,
        openImportDialog: openImportDialog,
        upgradeAnnotationEdge: upgradeAnnotationEdge,
        stateMod: stateMod,
      };
    }

    function buildLensCtx() {
      return {
        commitMutation: commitMutation,
        render: render,
        setStatus: setStatus,
        selectNode: selectNode,
        stateMod: stateMod,
      };
    }

    function buildFormalizeCtx() {
      return {
        commitMutation: commitMutation,
        render: render,
        setStatus: setStatus,
        selectNode: selectNode,
        getViewportCenterWorld: getViewportCenterWorld,
        loadSession: loadSession,
        frameCallbacks: buildFrameCallbacks(),
        stateMod: stateMod,
      };
    }

    function buildSourcesAiCtx() {
      return {
        commitMutation: commitMutation,
        render: render,
        setStatus: setStatus,
        selectNode: selectNode,
        getViewportCenterWorld: getViewportCenterWorld,
        scheduleAutoSave: function () {
          stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
        },
        stateMod: stateMod,
      };
    }

    function refreshAutomaticPullFrames() {
      var framesMod = getFramesMod();
      if (!framesMod || typeof framesMod.refreshPullFrame !== 'function') return;
      var frames = Array.isArray(state.frames) ? state.frames : [];
      for (var fi = 0; fi < frames.length; fi++) {
        var f = frames[fi];
        if (f && f.mode === 'pull' && f.refreshPolicy === 'automatic') {
          framesMod.refreshPullFrame(state, f, buildFrameCallbacks());
        }
      }
    }

    function syncWorkspaceSelection(nodeId) {
      var node = nodeId ? stateMod.findNode(state, nodeId) : null;
      var iri = (node && node.nodeType !== 'embed' && node.storage !== 'ephemeral' && node.uri) ? node.uri : null;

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
      } else {
        try {
          document.dispatchEvent(new CustomEvent('sempkm:tab-activated', {
            detail: { tabId: null, isObjectTab: false, source: 'spatial-canvas' },
          }));
        } catch (_) {}
        if (root.SemPKM && typeof root.SemPKM.refreshRightPane === 'function') {
          try { root.SemPKM.refreshRightPane(null); } catch (_) {}
        }
      }
    }

    function pulseExistingNode(nodeId) {
      if (!nodeId) return;
      var el = (state.nodeElements && state.nodeElements.get(nodeId))
        || (state.embedElements && state.embedElements.get(nodeId));
      if (!el || !el.classList) return;
      el.classList.remove('is-node-highlight');
      if (el._pulseTimer) clearTimeout(el._pulseTimer);
      el.classList.add('is-node-highlight');
      el._pulseTimer = setTimeout(function () {
        el._pulseTimer = null;
        if (el.classList) el.classList.remove('is-node-highlight');
      }, 900);
    }

    function selectNode(nodeId) {
      if (nodeId) clearEdgeSelection();
      if (state.selectedNodeId === nodeId) return;
      state.selectedNodeId = nodeId;
      // Fast class toggle on affected DOM elements (zero innerHTML rebuild)
      state.nodeElements.forEach(function (el, id) {
        el.classList.toggle('spatial-node-selected', id === nodeId);
      });
      state.embedElements.forEach(function (el, id) {
        el.classList.toggle('spatial-node-selected', id === nodeId);
      });
      // Move focus out of Dockview tab bar or canvas toolbar buttons so Tab/Enter/Delete/F shortcuts reach canvas
      if (nodeId && typeof document !== 'undefined' && state.editingNodeId !== nodeId) {
        var activeEl = document.activeElement;
        if (!isEditableElement(activeEl) && activeEl !== state.viewport) {
          focusViewport();
        }
      }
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

    function applyNodeMeta(targetNode, meta) {
      if (!targetNode || !meta) return false;
      var updated = false;
      if (meta.typeIri && targetNode.typeIri !== meta.typeIri) {
        targetNode.typeIri = meta.typeIri;
        updated = true;
      }
      if (meta.typeLabel && targetNode.typeLabel !== meta.typeLabel) {
        targetNode.typeLabel = meta.typeLabel;
        updated = true;
      }
      if (meta.typeIcon && targetNode.typeIcon !== meta.typeIcon) {
        targetNode.typeIcon = meta.typeIcon;
        updated = true;
      }
      if (meta.typeColor && targetNode.typeColor !== meta.typeColor) {
        targetNode.typeColor = meta.typeColor;
        updated = true;
      }
      if (meta.shaclChips && meta.shaclChips.length > 0) {
        targetNode.shaclChips = meta.shaclChips;
        updated = true;
      }
      return updated;
    }

    var NODES_META_CHUNK_SIZE = 200;
    var BATCH_EDGES_CHUNK_SIZE = 100;

    function hydrateNodesMeta(iris) {
      if (!Array.isArray(iris) || iris.length === 0) return Promise.resolve();
      var toFetch = [];
      for (var i = 0; i < iris.length; i++) {
        var rawIri = iris[i];
        var iri = stateMod.normalizeIri ? stateMod.normalizeIri(rawIri) : String(rawIri || '').trim();
        if (!looksLikeIri(iri) || state.nodeMetaRequested[iri]) continue;
        var node = stateMod.findNodeByIri ? stateMod.findNodeByIri(state, iri) : stateMod.findNode(state, iri);
        if (!node || node.nodeType === 'embed') continue;
        if (node.typeLabel && node.typeIcon && node.typeColor) continue;
        state.nodeMetaRequested[iri] = true;
        toFetch.push(iri);
      }
      if (toFetch.length === 0) return Promise.resolve();

      function releaseChunkRequested(chunk) {
        for (var ri = 0; ri < chunk.length; ri++) {
          delete state.nodeMetaRequested[chunk[ri]];
        }
      }

      var chunks = [];
      for (var ci = 0; ci < toFetch.length; ci += NODES_META_CHUNK_SIZE) {
        chunks.push(toFetch.slice(ci, ci + NODES_META_CHUNK_SIZE));
      }

      var fetcher = getApiFetch();
      return Promise.all(chunks.map(function (chunk) {
        return fetcher('/api/canvas/nodes-meta', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ iris: chunk }),
          silent: true,
        })
          .then(function (r) {
            if (!r || !r.ok) {
              releaseChunkRequested(chunk);
              return null;
            }
            return r.json();
          })
          .catch(function () {
            releaseChunkRequested(chunk);
            return null;
          });
      }))
        .then(function (responses) {
          if (!state.mounted) return;
          var changed = false;

          for (var rIdx = 0; rIdx < responses.length; rIdx++) {
            var data = responses[rIdx];
            if (!data || typeof data !== 'object') continue;
            var map = data.meta || data.nodes || data.items || data;

            if (Array.isArray(map)) {
              for (var ai = 0; ai < map.length; ai++) {
                var item = map[ai];
                var itemIri = item && (item.iri || item.id);
                if (!itemIri) continue;
                var metaObj = extractNodeMeta(item);
                var n = stateMod.findNodeByIri ? stateMod.findNodeByIri(state, itemIri) : stateMod.findNode(state, itemIri);
                if (n && applyNodeMeta(n, metaObj)) {
                  changed = true;
                }
              }
            } else if (map && typeof map === 'object') {
              var keys = Object.keys(map);
              for (var ki = 0; ki < keys.length; ki++) {
                var k = keys[ki];
                var meta = extractNodeMeta(map[k]);
                var targetNode = stateMod.findNodeByIri ? stateMod.findNodeByIri(state, k) : stateMod.findNode(state, k);
                if (targetNode && applyNodeMeta(targetNode, meta)) {
                  changed = true;
                }
              }
            }
          }

          if (changed) {
            render();
            if (state.undoStack && state.undoStack.length > 0) {
              state.undoStack[state.undoStack.length - 1] = stateMod.createHistorySnapshot(state);
            }
            stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
          }
        })
        .catch(function () {});
    }

    function fetchNodeBody(iri) {
      if (!looksLikeIri(iri)) return Promise.resolve('');
      return getApiFetch()('/api/canvas/body?iri=' + encodeURIComponent(iri), { silent: true })
        .then(function (r) { return r && r.json ? r.json() : null; })
        .catch(function () { return null; })
        .then(function (data) {
          state.bodyLoaded[iri] = true;
          if (!data || typeof data.body !== 'string' || !state.mounted) return '';
          var node = stateMod.findNode(state, iri);
          if (node) {
            node.markdown = data.body;
            render();
          }
          return data.body;
        })
        .catch(function () { return ''; });
    }

    function fetchNodeProperties(nodeId, iri) {
      if (!looksLikeIri(iri)) return;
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
          edgesMod.scheduleEdgeUpdate(state, deps);
        })
        .catch(function () {
          if (state.mounted) {
            render();
            edgesMod.scheduleEdgeUpdate(state, deps);
          }
        });
    }

    function buildBatchEdgeChunks(iris) {
      if (!Array.isArray(iris) || iris.length === 0) return [];
      if (iris.length <= BATCH_EDGES_CHUNK_SIZE) return [iris];
      var half = Math.floor(BATCH_EDGES_CHUNK_SIZE / 2);
      var blocks = [];
      for (var bi = 0; bi < iris.length; bi += half) {
        blocks.push(iris.slice(bi, bi + half));
      }
      var chunks = [];
      for (var b1 = 0; b1 < blocks.length; b1++) {
        for (var b2 = b1 + 1; b2 < blocks.length; b2++) {
          chunks.push(blocks[b1].concat(blocks[b2]));
        }
      }
      return chunks;
    }

    function fetchBulkEdges(opts) {
      var options = opts || {};
      var allIris = [];
      var seenIris = Object.create(null);
      for (var i = 0; i < state.nodes.length; i++) {
        var node = state.nodes[i];
        if (node.nodeType !== 'embed' && node.storage !== 'ephemeral' && looksLikeIri(node.id) && !seenIris[node.id]) {
          seenIris[node.id] = true;
          allIris.push(node.id);
        }
      }
      if (allIris.length < 2) return Promise.resolve();

      var chunks = buildBatchEdgeChunks(allIris);
      var fetcher = getApiFetch();

      return Promise.all(chunks.map(function (chunk) {
        return fetcher('/api/canvas/batch-edges', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ iris: chunk }),
          silent: true,
        })
          .then(function (r) { return (r && r.ok && r.json) ? r.json() : null; })
          .catch(function () { return null; });
      }))
        .then(function (responses) {
          if (!state.mounted || !Array.isArray(responses)) return;
          var existingEdgeIds = {};
          state.edges.forEach(function (e) { existingEdgeIds[e.id] = true; });
          var added = false;

          for (var ri = 0; ri < responses.length; ri++) {
            var data = responses[ri];
            if (!data || !Array.isArray(data.edges)) continue;
            data.edges.forEach(function (edge) {
              if (!edge || !edge.source || !edge.target) return;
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
              if (stateMod && typeof stateMod.isEdgeHidden === 'function' && stateMod.isEdgeHidden(state, edgeObj)) {
                return;
              }
              state.edges.push(edgeObj);
              existingEdgeIds[edgeId] = true;
              added = true;
            });
          }

          if (added) {
            if (options.mergeHistory && state.undoStack.length > 0) {
              state.undoStack[state.undoStack.length - 1] = stateMod.createHistorySnapshot(state);
            } else {
              stateMod.pushHistory(state);
            }
            render();
            stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
          }
        })
        .catch(function () {});
    }

    // ── Inline Markdown Editor & [[wikilink]] Autocomplete ────────────

    var WIKILINK_DEBOUNCE_MS = 120;
    var wlState = {
      open: false,
      popup: null,
      items: [],
      activeIndex: 0,
      context: null,
      textarea: null,
      nodeId: null,
      debounceTimer: null,
      abortController: null,
    };

    function closeWikilinkDropdown() {
      wlState.open = false;
      wlState.items = [];
      wlState.activeIndex = 0;
      wlState.context = null;
      if (wlState.debounceTimer) {
        clearTimeout(wlState.debounceTimer);
        wlState.debounceTimer = null;
      }
      if (wlState.abortController) {
        try { wlState.abortController.abort(); } catch (_) {}
        wlState.abortController = null;
      }
      if (wlState.popup) {
        wlState.popup.style.display = 'none';
        wlState.popup.innerHTML = '';
        if (wlState.popup.parentNode) {
          wlState.popup.parentNode.removeChild(wlState.popup);
        }
        wlState.popup = null;
      }
    }

    function updateWikilinkActiveItem() {
      if (!wlState.popup) return;
      var opts = wlState.popup.querySelectorAll('.spatial-wikilink-item');
      for (var i = 0; i < opts.length; i++) {
        var active = i === wlState.activeIndex;
        opts[i].classList.toggle('is-active', active);
        opts[i].setAttribute('aria-selected', active ? 'true' : 'false');
        if (active && typeof opts[i].scrollIntoView === 'function') {
          try { opts[i].scrollIntoView({ block: 'nearest' }); } catch (_) {}
        }
      }
    }

    function acceptWikilinkSuggestion(index) {
      if (!wlState.textarea || !wlState.items.length) return false;
      var chosen = wlState.items[index];
      if (!chosen) return false;

      var textarea = wlState.textarea;
      var docText = textarea.value || '';
      var cursorPos = typeof textarea.selectionStart === 'number' ? textarea.selectionStart : docText.length;
      var ctx = nodesMod.findWikilinkContext(docText, cursorPos) || wlState.context;
      if (!ctx) {
        closeWikilinkDropdown();
        return false;
      }

      var spec = nodesMod.buildWikilinkInsert(docText, ctx, chosen);
      textarea.value = docText.slice(0, spec.from) + spec.insert + docText.slice(spec.to);
      if (typeof textarea.setSelectionRange === 'function') {
        try { textarea.setSelectionRange(spec.anchor, spec.anchor); } catch (_) {}
      }
      textarea.selectionStart = spec.anchor;
      textarea.selectionEnd = spec.anchor;

      closeWikilinkDropdown();
      if (typeof textarea.focus === 'function') {
        try { textarea.focus(); } catch (_) {}
      }
      return true;
    }

    function renderWikilinkDropdown() {
      var textarea = wlState.textarea;
      if (!textarea) return;
      var editorWrap = textarea.closest ? textarea.closest('.spatial-node-editor-wrap') : null;
      if (!editorWrap) return;

      if (!wlState.popup || wlState.popup.parentNode !== editorWrap) {
        if (wlState.popup && wlState.popup.parentNode) {
          wlState.popup.parentNode.removeChild(wlState.popup);
        }
        var dropdown = document.createElement('div');
        dropdown.className = 'spatial-wikilink-dropdown';
        dropdown.setAttribute('role', 'listbox');
        dropdown.setAttribute('aria-label', 'Wikilink suggestions');
        editorWrap.appendChild(dropdown);
        wlState.popup = dropdown;
      }

      var popup = wlState.popup;
      popup.innerHTML = '';

      // Position near active line inside the textarea
      var docBefore = (textarea.value || '').slice(0, wlState.context ? wlState.context.queryFrom : 0);
      var lineCount = docBefore.split('\n').length;
      var approxTop = Math.min(Math.max(26, lineCount * 18 + 10), (textarea.offsetHeight || 110) + 4);
      popup.style.top = approxTop + 'px';
      popup.style.left = '0px';

      if (!wlState.items.length) {
        var emptyEl = document.createElement('div');
        emptyEl.className = 'spatial-wikilink-empty';
        emptyEl.textContent = 'No matching objects';
        popup.appendChild(emptyEl);
        popup.style.display = '';
        wlState.open = true;
        return;
      }

      for (var i = 0; i < wlState.items.length; i++) {
        (function (idx, item) {
          var btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'spatial-wikilink-item' + (idx === wlState.activeIndex ? ' is-active' : '');
          btn.setAttribute('role', 'option');
          btn.setAttribute('aria-selected', idx === wlState.activeIndex ? 'true' : 'false');
          btn.setAttribute('data-wikilink-index', String(idx));

          var titleSpan = document.createElement('span');
          titleSpan.className = 'spatial-wikilink-title';
          titleSpan.textContent = item.title || item.iri || '';

          var typeSpan = document.createElement('span');
          typeSpan.className = 'spatial-wikilink-type';
          typeSpan.textContent = item.typeLabel || 'Object';

          btn.appendChild(titleSpan);
          btn.appendChild(typeSpan);
          popup.appendChild(btn);
        })(i, wlState.items[i]);
      }

      popup.style.display = '';
      wlState.open = true;
    }

    function fetchWikilinkSuggestions(query, textarea, nodeId, ctx) {
      if (wlState.abortController) {
        try { wlState.abortController.abort(); } catch (_) {}
        wlState.abortController = null;
      }
      var controller = typeof AbortController === 'function' ? new AbortController() : null;
      wlState.abortController = controller;

      var url = '/api/objects/suggest?q=' + encodeURIComponent(query) + '&limit=10';
      var fetchOpts = { credentials: 'same-origin', silent: true };
      if (controller) fetchOpts.signal = controller.signal;

      getApiFetch()(url, fetchOpts)
        .then(function (resp) {
          if (!resp || !resp.ok) return [];
          return resp.json();
        })
        .then(function (data) {
          if (controller && controller.signal && controller.signal.aborted) return;
          if (!state.mounted || state.editingNodeId !== nodeId) {
            closeWikilinkDropdown();
            return;
          }
          var curVal = textarea.value || '';
          var curPos = typeof textarea.selectionStart === 'number' ? textarea.selectionStart : curVal.length;
          var latestCtx = nodesMod.findWikilinkContext(curVal, curPos);
          if (!latestCtx || latestCtx.from !== ctx.from) {
            closeWikilinkDropdown();
            return;
          }
          wlState.context = latestCtx;
          wlState.textarea = textarea;
          wlState.nodeId = nodeId;
          wlState.items = Array.isArray(data) ? data : [];
          wlState.activeIndex = 0;
          renderWikilinkDropdown();
        })
        .catch(function (err) {
          if (err && err.name === 'AbortError') return;
          closeWikilinkDropdown();
        });
    }

    function handleEditorWikilinkTrigger(textarea, nodeId) {
      var val = textarea.value || '';
      var cursorPos = typeof textarea.selectionStart === 'number' ? textarea.selectionStart : val.length;
      var ctx = nodesMod.findWikilinkContext(val, cursorPos);
      if (!ctx) {
        if (wlState.open || wlState.debounceTimer || wlState.abortController) {
          closeWikilinkDropdown();
        }
        return;
      }
      wlState.context = ctx;
      wlState.textarea = textarea;
      wlState.nodeId = nodeId;
      if (wlState.debounceTimer) clearTimeout(wlState.debounceTimer);
      wlState.debounceTimer = setTimeout(function () {
        wlState.debounceTimer = null;
        fetchWikilinkSuggestions(ctx.query, textarea, nodeId, ctx);
      }, WIKILINK_DEBOUNCE_MS);
    }

    function resolveWikilinksForText(markdownText) {
      if (!markdownText) return Promise.resolve();
      var re = new RegExp(nodesMod.WIKILINK_RE.source, 'g');
      var titlesToResolve = [];
      var seen = {};
      var m;
      while ((m = re.exec(markdownText)) !== null) {
        var rawTarget = (m[1] || '').trim();
        if (!rawTarget || looksLikeIri(rawTarget)) continue;
        var lower = rawTarget.toLowerCase();
        if (seen[lower] || state.wikiLinkTitleMap[lower]) continue;
        seen[lower] = true;
        titlesToResolve.push(rawTarget);
      }
      if (titlesToResolve.length === 0) return Promise.resolve();

      return getApiFetch()('/api/canvas/resolve-wikilinks', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ titles: titlesToResolve }),
        silent: true,
      })
        .then(function (r) { return r && r.ok ? r.json() : null; })
        .catch(function () { return null; })
        .then(function (data) {
          if (!state.mounted || !data || !data.resolved || typeof data.resolved !== 'object') return;
          var changed = false;
          var keys = Object.keys(data.resolved);
          for (var i = 0; i < keys.length; i++) {
            var titleKey = keys[i];
            var iriVal = data.resolved[titleKey];
            if (iriVal) {
              var lk = titleKey.toLowerCase();
              if (state.resolvedWikiLinks[lk] !== iriVal) {
                state.resolvedWikiLinks[lk] = iriVal;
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

    function enterInlineEdit(nodeId, opts) {
      var model = stateMod.findNode(state, nodeId);
      if (!model || model.nodeType === 'embed') return;
      var isEphemeral = model.storage === 'ephemeral';
      var focusTitle = !!(opts && opts.focusTitle && isEphemeral);

      closeWikilinkDropdown();
      model.collapsed = false;
      model.showProperties = false;
      state.editingNodeId = nodeId;
      selectNode(nodeId);
      render();

      var article = state.nodeElements.get(nodeId);
      var titleInput = article ? article.querySelector('.spatial-node-title-editor') : null;
      var textarea = article ? article.querySelector('.spatial-node-editor') : null;
      if (titleInput && isEphemeral) {
        titleInput.value = model.title || '';
        titleInput.disabled = false;
      }
      if (textarea) {
        textarea.value = model.markdown || '';
        textarea.disabled = false;
      }
      if (focusTitle && titleInput) {
        if (typeof titleInput.focus === 'function') {
          try { titleInput.focus({ preventScroll: true }); } catch (_) {
            try { titleInput.focus(); } catch (__) {}
          }
        }
        if (typeof titleInput.select === 'function') {
          try { titleInput.select(); } catch (_) {}
        }
        resetViewportScroll();
      } else if (textarea) {
        if (typeof textarea.focus === 'function') {
          try { textarea.focus({ preventScroll: true }); } catch (_) {
            try { textarea.focus(); } catch (__) {}
          }
        }
        var endPos = textarea.value.length;
        textarea.selectionStart = endPos;
        textarea.selectionEnd = endPos;
        if (typeof textarea.setSelectionRange === 'function') {
          try { textarea.setSelectionRange(endPos, endPos); } catch (_) {}
        }
        resetViewportScroll();
      }

      // Fetch raw Markdown body if RDF object and not yet cached in memory
      var targetIri = model.uri || model.id;
      if (!isEphemeral && !model.markdown && !state.bodyLoaded[targetIri] && looksLikeIri(targetIri)) {
        fetchNodeBody(targetIri).then(function (fetchedBody) {
          if (!state.mounted || state.editingNodeId !== nodeId) return;
          if (!fetchedBody) return;
          var art = state.nodeElements.get(nodeId);
          var ta = art ? art.querySelector('.spatial-node-editor') : null;
          if (ta && !ta.value) {
            ta.value = fetchedBody;
            ta.selectionStart = fetchedBody.length;
            ta.selectionEnd = fetchedBody.length;
          }
        });
      }
    }

    function cancelInlineEdit(nodeId) {
      if (nodeId && state.editingNodeId !== nodeId) return;
      closeWikilinkDropdown();
      state.editingNodeId = null;
      render();
      focusViewport();
    }

    async function saveInlineEdit(nodeId) {
      var targetNodeId = nodeId || state.editingNodeId;
      if (!targetNodeId) return false;
      var model = stateMod.findNode(state, targetNodeId);
      if (!model || model.nodeType === 'embed') return false;

      var article = state.nodeElements.get(targetNodeId);
      var titleInput = article ? article.querySelector('.spatial-node-title-editor') : null;
      var textarea = article ? article.querySelector('.spatial-node-editor') : null;
      var saveBtn = article ? article.querySelector('.spatial-node-editor-save') : null;
      if (textarea && textarea.dataset && textarea.dataset.saving === '1') return false;

      var newText = textarea ? (textarea.value || '') : (model.markdown || '');

      // Ephemeral Drafts save locally in canvas state with Undo + auto-save (zero triplestore mutation!)
      if (model.storage === 'ephemeral') {
        if (titleInput && typeof titleInput.value === 'string') {
          var trimmedTitle = titleInput.value.trim();
          if (trimmedTitle) model.title = trimmedTitle;
        }
        closeWikilinkDropdown();
        state.editingNodeId = null;
        model.markdown = newText;
        if (article) article._renderedMdSig = '';
        commitMutation('Updated draft');
        focusViewport();
        await resolveWikilinksForText(newText);
        return true;
      }

      var prevText = model.markdown || '';
      var targetIri = model.uri || model.id;

      if (textarea && textarea.dataset) textarea.dataset.saving = '1';
      if (saveBtn) saveBtn.disabled = true;
      setStatus('Saving note body…');

      var cmdPayload = {
        command: 'body.set',
        params: { iri: targetIri, body: newText },
      };

      try {
        var cmdResp = null;
        if (root.SemPKM && typeof root.SemPKM.command === 'function') {
          cmdResp = await root.SemPKM.command(cmdPayload, { undoLabel: 'Updated note body' });
        } else {
          var resp = await getApiFetch()('/api/commands', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify(cmdPayload),
            silent: true,
          });
          if (!resp || !resp.ok) {
            throw new Error('HTTP ' + (resp ? resp.status : 'error'));
          }
          cmdResp = resp.json ? await resp.json().catch(function () { return null; }) : null;
        }

        if (!state.mounted) return true;
        closeWikilinkDropdown();
        state.editingNodeId = null;
        model.markdown = newText;
        state.bodyLoaded[targetIri] = true;
        if (article) article._renderedMdSig = '';
        var bodyEventIri = (cmdResp && cmdResp.event_iri)
          || (cmdResp && Array.isArray(cmdResp.results) && cmdResp.results[0] && cmdResp.results[0].event_iri)
          || null;
        commitMutation('Updated note body', bodyEventIri ? { eventIri: bodyEventIri } : undefined);
        focusViewport();

        // Re-run wiki-link resolution so newly inserted [[...]] spawn/update canvas edges
        await resolveWikilinksForText(newText);
        return true;
      } catch (_) {
        model.markdown = prevText;
        setStatus('Failed to save note body', true);
        if (root.SemPKM && root.SemPKM.showToast) {
          root.SemPKM.showToast('Failed to save note body');
        }
        return false;
      } finally {
        if (textarea && textarea.dataset) delete textarea.dataset.saving;
        if (saveBtn) saveBtn.disabled = false;
      }
    }

    // ── Node operations ───────────────────────────────────────────────

    function flipNode(nodeId) {
      var model = stateMod.findNode(state, nodeId);
      if (!model || model.nodeType === 'embed' || model.nodeType === 'portal' || model.nodeType === 'htmx-embed') return;
      if (state.editingNodeId === nodeId) {
        closeWikilinkDropdown();
        state.editingNodeId = null;
      }
      model.showProperties = !model.showProperties;
      if (model.showProperties) {
        model.collapsed = false;
      }
      stateMod.pushHistory(state);
      render({ animateFlipNodeId: nodeId });
      edgesMod.scheduleEdgeUpdate(state, deps);
      stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
      if (model.showProperties && model.storage !== 'ephemeral' && looksLikeIri(model.uri) && !state.propertyCache[nodeId]) {
        fetchNodeProperties(nodeId, model.uri);
      }
    }

    // ── Stage 3: Smart Frames, Mind-Map, Promote/Demote & Faceted Expand ──

    function getViewportCenterWorld() {
      var rect = state.viewport && state.viewport.getBoundingClientRect
        ? state.viewport.getBoundingClientRect()
        : { left: 0, top: 0, width: 900, height: 600 };
      return viewportMod.screenToWorld(state, rect.left + rect.width / 2, rect.top + rect.height / 2);
    }

    function getVisibleWorldBounds(cardW, cardH) {
      var rect = state.viewport && state.viewport.getBoundingClientRect
        ? state.viewport.getBoundingClientRect()
        : { left: 0, top: 0, width: 960, height: 640 };
      var w = rect.width || 960;
      var h = rect.height || 640;
      var padLeft = 28;
      var padTop = 28;
      var padRight = 220; // keep clear of bottom-right minimap
      var padBottom = 116; // keep clear of bottom floating dock
      var minScreenX = rect.left + padLeft;
      var minScreenY = rect.top + padTop;
      var maxScreenX = Math.max(minScreenX + 120, rect.left + w - Math.min(padRight, w * 0.25));
      var maxScreenY = Math.max(minScreenY + 100, rect.top + h - Math.min(padBottom, h * 0.22));
      var tl = viewportMod.screenToWorld(state, minScreenX, minScreenY);
      var br = viewportMod.screenToWorld(state, maxScreenX, maxScreenY);
      var cw = Number(cardW || 260);
      var ch = Number(cardH || 130);
      return {
        minX: tl.x,
        minY: tl.y,
        maxX: Math.max(tl.x, br.x - cw),
        maxY: Math.max(tl.y, br.y - ch),
      };
    }

    function findFreeSpot(startX, startY, opts) {
      var o = opts || {};
      var cw = Number(o.width || 260);
      var ch = Number(o.height || 130);
      var clampToViewport = o.clampToViewport !== false;
      var bounds = clampToViewport ? getVisibleWorldBounds(cw, ch) : null;

      function clampPt(px, py) {
        var rx = stateMod.snapToGrid(px);
        var ry = stateMod.snapToGrid(py);
        if (bounds) {
          rx = stateMod.snapToGrid(Math.max(bounds.minX, Math.min(bounds.maxX, rx)));
          ry = stateMod.snapToGrid(Math.max(bounds.minY, Math.min(bounds.maxY, ry)));
        }
        return { x: rx, y: ry };
      }

      function isOccupied(px, py) {
        for (var i = 0; i < state.nodes.length; i++) {
          var existing = state.nodes[i];
          if (!existing) continue;
          var ew = Number(existing.width || 260);
          var eh = Number(existing.height || 130);
          var overlapX = px < (existing.x + ew + 20) && (px + cw + 20) > existing.x;
          var overlapY = py < (existing.y + eh + 20) && (py + ch + 20) > existing.y;
          if (overlapX && overlapY) return true;
        }
        return false;
      }

      var base = clampPt(startX, startY);
      if (!isOccupied(base.x, base.y)) return base;

      var stepX = 288;
      var stepY = 144;
      var offsets = [
        [stepX, 0], [0, stepY], [-stepX, 0], [0, -stepY],
        [stepX, stepY], [-stepX, stepY], [stepX, -stepY], [-stepX, -stepY],
        [stepX * 2, 0], [0, stepY * 2], [-stepX * 2, 0], [stepX, stepY * 2],
        [-stepX, stepY * 2], [stepX * 2, stepY], [-stepX * 2, stepY],
      ];
      for (var k = 0; k < offsets.length; k++) {
        var cand = clampPt(base.x + offsets[k][0], base.y + offsets[k][1]);
        if (!isOccupied(cand.x, cand.y)) return cand;
      }
      // Fallback: slight cascade inside viewport bounds so it never spawns off-screen
      return clampPt(base.x + 24, base.y + 24);
    }

    function createDraftNode(opts) {
      var o = opts || {};
      var center = getViewportCenterWorld();
      var spot = (typeof o.x === 'number' && typeof o.y === 'number')
        ? { x: stateMod.snapToGrid(o.x), y: stateMod.snapToGrid(o.y) }
        : findFreeSpot(center.x - 130, center.y - 60);
      var nodeOpts = {
        x: spot.x,
        y: spot.y,
        title: o.title || (o.nodeType === 'sticky' ? 'Sticky Note' : 'New Idea'),
        markdown: o.markdown || '',
        nodeType: o.nodeType || 'mindmap',
        parentId: o.parentId || null,
        color: o.color || (o.nodeType === 'sticky' ? 'amber' : 'slate'),
      };
      var mmMod = getMindmapMod();
      var created = null;
      if (mmMod && typeof mmMod.createEphemeralNode === 'function') {
        created = mmMod.createEphemeralNode(state, nodeOpts);
      } else {
        created = {
          id: 'eph_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6),
          storage: 'ephemeral',
          nodeType: nodeOpts.nodeType,
          title: nodeOpts.title,
          uri: '',
          x: nodeOpts.x,
          y: nodeOpts.y,
          markdown: nodeOpts.markdown,
          parentId: nodeOpts.parentId,
          collapsed: false,
          color: nodeOpts.color,
        };
        state.nodes.push(created);
      }
      if (!created) return null;
      if (created.uri === undefined) created.uri = '';
      clearMultiSelection();
      commitMutation('Created draft');
      selectNode(created.id);
      if (o.enterEdit !== false) {
        enterInlineEdit(created.id, { focusTitle: true });
      }
      return created;
    }

    function createStickyNode(opts) {
      var merged = Object.assign({
        nodeType: 'sticky',
        title: 'Sticky Note',
        color: 'amber',
      }, opts || {});
      return createDraftNode(merged);
    }

    // ── Stage 4: AI Convo Notes, Visual Context Wiring, Portals & JSON Canvas 1.0 ──

    function wireContextBetween(sourceNodeId, convoNodeId) {
      if (!sourceNodeId || !convoNodeId || sourceNodeId === convoNodeId) return null;
      var convoMod = getConvoMod();
      if (convoMod && typeof convoMod.wireContextNode === 'function') {
        return convoMod.wireContextNode(state, sourceNodeId, convoNodeId);
      }
      for (var i = 0; i < state.edges.length; i++) {
        var existing = state.edges[i];
        if (existing.source === sourceNodeId && existing.target === convoNodeId && existing.edgeKind === 'context-wire') {
          return existing;
        }
      }
      var edge = {
        id: 'cw_' + sourceNodeId + '->' + convoNodeId,
        source: sourceNodeId,
        target: convoNodeId,
        edgeKind: 'context-wire',
        label: 'context wire',
      };
      state.edges.push(edge);
      return edge;
    }

    function createAiConvoNode(opts) {
      var o = opts || {};
      var center = getViewportCenterWorld();
      var spot = (typeof o.x === 'number' && typeof o.y === 'number')
        ? { x: stateMod.snapToGrid(o.x), y: stateMod.snapToGrid(o.y) }
        : findFreeSpot(Math.max(48, center.x - 190), Math.max(48, center.y - 185));
      var nodeOpts = Object.assign({}, o, {
        x: spot.x,
        y: spot.y,
        title: o.title || 'AI Convo Note',
      });
      var convoMod = getConvoMod();
      var created = null;
      if (convoMod && typeof convoMod.createConvoNode === 'function') {
        created = convoMod.createConvoNode(state, nodeOpts);
      } else {
        created = {
          id: 'convo_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6),
          storage: 'ephemeral',
          nodeType: 'ai-convo',
          x: spot.x,
          y: spot.y,
          width: o.width || 340,
          height: o.height || 330,
          title: nodeOpts.title,
          uri: '',
          markdown: o.markdown || '',
          collapsed: false,
          convoMeta: {
            contextMode: o.contextMode || 'wired',
            model: o.model || 'default',
            spawnNodes: o.spawnNodes !== false,
            turns: Array.isArray(o.turns) ? o.turns : [],
          },
        };
        state.nodes.push(created);
      }
      if (!created) return null;
      if (created.uri === undefined) created.uri = '';
      clearMultiSelection();
      commitMutation('Created AI Convo Note');
      selectNode(created.id);
      return created;
    }

    function spawnClusterFromConvo(convoNode, op) {
      if (!convoNode || !op) return [];
      var srcAiMod = getSourcesAiMod();
      if (srcAiMod && typeof srcAiMod.applyTentativeCanvasOp === 'function') {
        var applied = srcAiMod.applyTentativeCanvasOp(state, convoNode, op, buildSourcesAiCtx());
        return applied ? applied.nodes : [];
      }
      var rawItems = Array.isArray(op.nodes)
        ? op.nodes
        : (Array.isArray(op.items)
          ? op.items
          : (Array.isArray(op.cards) ? op.cards : (op.title || op.markdown || op.text ? [op] : [])));
      if (!rawItems.length) return [];

      var el = state.nodeElements.get(convoNode.id);
      var convoW = (el && el.offsetWidth) ? el.offsetWidth : (convoNode.width || 340);
      var baseX = stateMod.snapToGrid(Number(convoNode.x || 0) + convoW + 96);
      var baseY = Number(convoNode.y || 0);
      var mmMod = getMindmapMod();
      var tempToReal = Object.create(null);
      var spawned = [];

      for (var i = 0; i < rawItems.length; i++) {
        var item = rawItems[i];
        if (!item) continue;
        var spot = findFreeSpot(baseX, baseY + i * 144);
        var kind = (item.nodeType === 'sticky' || item.kind === 'sticky') ? 'sticky' : 'mindmap';
        var nodeOpts = {
          nodeType: kind,
          x: spot.x,
          y: spot.y,
          title: String(item.title || item.label || 'Synthesized Idea'),
          markdown: String(item.markdown || item.text || item.body || ''),
          color: item.color || (kind === 'sticky' ? 'amber' : 'slate'),
        };
        var created = null;
        if (mmMod && typeof mmMod.createEphemeralNode === 'function') {
          created = mmMod.createEphemeralNode(state, nodeOpts);
        } else {
          created = {
            id: 'eph_syn_' + Date.now().toString(36) + '_' + i + '_' + Math.random().toString(36).slice(2, 6),
            storage: 'ephemeral',
            nodeType: nodeOpts.nodeType,
            x: nodeOpts.x,
            y: nodeOpts.y,
            title: nodeOpts.title,
            markdown: nodeOpts.markdown,
            uri: '',
            parentId: null,
            collapsed: false,
            color: nodeOpts.color,
          };
          state.nodes.push(created);
        }
        if (!created) continue;
        if (created.uri === undefined) created.uri = '';
        if (item.tempId) tempToReal[item.tempId] = created.id;
        state.edges.push({
          id: 'syn_' + convoNode.id + '->' + created.id,
          source: convoNode.id,
          target: created.id,
          edgeKind: 'synthesized',
          label: item.edgeLabel || op.edgeLabel || 'synthesized',
        });
        spawned.push(created);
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

          state.edges.push({
            id: 'syn_e_' + fromId + '->' + toId + '_' + ei,
            source: fromId,
            target: toId,
            edgeKind: es.edgeKind || 'synthesized',
            label: String(es.label || ''),
          });
        }
      }

      if (spawned.length > 0) {
        commitMutation('Synthesized ' + spawned.length + ' ' + (spawned.length === 1 ? 'card' : 'cards'));
      }
      return spawned;
    }

    function createPortalNode(opts) {
      var o = opts || {};
      var center = getViewportCenterWorld();
      var spot = (typeof o.x === 'number' && typeof o.y === 'number')
        ? { x: stateMod.snapToGrid(o.x), y: stateMod.snapToGrid(o.y) }
        : findFreeSpot(center.x - 130, center.y - 58);
      var nodeOpts = {
        sessionId: o.sessionId || o.portalSessionId || o.id || '',
        name: o.name || o.title || 'Linked Canvas',
        nodeCount: typeof o.nodeCount === 'number' ? o.nodeCount : 0,
        x: spot.x,
        y: spot.y,
      };
      var interopMod = getInteropMod();
      var created = null;
      if (interopMod && typeof interopMod.createPortalNode === 'function') {
        created = interopMod.createPortalNode(state, nodeOpts);
      } else {
        created = {
          id: 'portal_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6),
          storage: 'ephemeral',
          nodeType: 'portal',
          portalSessionId: nodeOpts.sessionId,
          title: nodeOpts.name,
          uri: '',
          x: spot.x,
          y: spot.y,
          width: 260,
          height: 116,
          markdown: '',
          collapsed: false,
          portalMeta: { nodeCount: nodeOpts.nodeCount },
        };
        state.nodes.push(created);
      }
      if (!created) return null;
      if (created.uri === undefined) created.uri = '';
      clearMultiSelection();
      commitMutation('Added Canvas Portal: ' + (created.title || 'Linked Canvas'));
      selectNode(created.id);
      return created;
    }

    function buildConvoCallbacks() {
      return {
        onMutated: function (msg) {
          commitMutation(msg || 'Updated AI Convo');
        },
        onRender: function () {
          render();
        },
        onSpawnCluster: function (convoNode, op) {
          return spawnClusterFromConvo(convoNode, op);
        },
        onPromote: function (node, anchorEl) {
          openPromoteForNode(node, null, anchorEl);
        },
        onSelectNode: function (nodeId) {
          selectNode(nodeId);
        },
        onStatus: function (msg, isError) {
          setStatus(msg, isError);
        },
      };
    }

    function buildPortalCallbacks() {
      return {
        onOpenPortal: function (sessionId, title) {
          if (!sessionId) return;
          if (root.SemPKM && typeof root.SemPKM.openCanvasTab === 'function') {
            root.SemPKM.openCanvasTab(sessionId, title || 'Canvas');
          } else {
            loadSession(sessionId);
          }
        },
        onMutated: function (msg) {
          commitMutation(msg || 'Updated portal');
        },
        onStatus: function (msg, isError) {
          setStatus(msg, isError);
        },
      };
    }

    function getActiveSessionName() {
      var select = state.hostEl
        ? (state.hostEl.querySelector('[data-role="session-select"]') || state.hostEl.querySelector('.canvas-session-select'))
        : null;
      if (select && state.currentSessionId && select.options) {
        for (var i = 0; i < select.options.length; i++) {
          if (select.options[i].value === state.currentSessionId) {
            return select.options[i].textContent || 'spatial-canvas';
          }
        }
      }
      return 'spatial-canvas';
    }

    function exportJsonCanvas() {
      var interopMod = getInteropMod();
      if (!interopMod || typeof interopMod.exportJsonCanvas !== 'function') {
        setStatus('JSON Canvas export module unavailable');
        return null;
      }
      setStatus('Exporting JSON Canvas 1.0…');
      return interopMod.exportJsonCanvas(state, state.currentSessionId, getActiveSessionName());
    }

    function openImportDialog() {
      var interopMod = getInteropMod();
      if (!interopMod || typeof interopMod.openImportDialog !== 'function') {
        setStatus('JSON Canvas import module unavailable');
        return null;
      }
      return interopMod.openImportDialog(state, {
        onImported: function (sessionId, name) {
          try {
            document.dispatchEvent(new CustomEvent('sempkm:canvas-saved', {
              detail: { sessionId: sessionId, name: name, imported: true },
            }));
          } catch (_) {}
          setStatus('Imported "' + (name || 'canvas') + '"');
          if (root.SemPKM && root.SemPKM.showToast) {
            root.SemPKM.showToast('Imported "' + (name || 'canvas') + '"');
          }
          loadSessionList({ skipLoad: true }).then(function () {
            if (sessionId) loadSession(sessionId);
          });
        },
        onStatus: function (msg, isError) {
          setStatus(msg, isError);
        },
      });
    }

    function mountAnchoredPopover(className, ariaLabel, anchorEl, preferredWidth) {
      dismissActiveCanvasPopover();
      var popover = document.createElement('div');
      popover.className = 'spatial-popover ' + className;
      popover.setAttribute('role', 'dialog');
      popover.setAttribute('aria-label', ariaLabel);

      var rect = (anchorEl && typeof anchorEl.getBoundingClientRect === 'function')
        ? anchorEl.getBoundingClientRect()
        : { left: 260, right: 320, top: 44, bottom: 72 };
      var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
      var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
      var width = preferredWidth || 260;
      var desiredLeft = (typeof rect.right === 'number' && rect.right > 0) ? (rect.right - width) : (rect.left || 240);
      var left = Math.max(12, Math.min(vw - width - 12, desiredLeft));
      var top = Math.max(12, Math.min(vh - 220, (rect.bottom || 72) + 6));
      popover.style.position = 'fixed';
      popover.style.left = Math.round(left) + 'px';
      popover.style.top = Math.round(top) + 'px';

      function close() {
        if (popover.parentNode) popover.parentNode.removeChild(popover);
        document.removeEventListener('pointerdown', onOutside, true);
        document.removeEventListener('keydown', onKey, true);
        if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
          root.__sempkmActiveCanvasPopover = null;
        }
      }
      function onOutside(e) {
        if (popover.contains && popover.contains(e.target)) return;
        if (anchorEl && anchorEl.contains && anchorEl.contains(e.target)) return;
        close();
      }
      function onKey(e) {
        if (e && e.key === 'Escape') {
          e.preventDefault();
          close();
        }
      }

      document.body.appendChild(popover);
      document.addEventListener('pointerdown', onOutside, true);
      document.addEventListener('keydown', onKey, true);
      root.__sempkmActiveCanvasPopover = { el: popover, close: close };
      return { popover: popover, close: close };
    }

    function openPortalPicker(anchorEl, worldX, worldY) {
      var anchor = anchorEl
        || (state.hostEl && state.hostEl.querySelector('[data-role="canvas-io-menu"]'))
        || state.viewport;
      var mounted = mountAnchoredPopover('spatial-portal-picker', 'Insert Canvas Portal', anchor, 280);
      var popover = mounted.popover;
      var close = mounted.close;

      popover.innerHTML = [
        '<div class="spatial-popover-header">',
          '<span class="spatial-popover-title">Insert Canvas Portal</span>',
          '<button type="button" class="spatial-popover-close" aria-label="Close">×</button>',
        '</div>',
        '<div class="spatial-popover-list" role="listbox">',
          '<div class="spatial-popover-loading">Loading saved canvases…</div>',
        '</div>',
      ].join('');

      var closeBtn = popover.querySelector('.spatial-popover-close');
      if (closeBtn) closeBtn.addEventListener('click', close);
      var listEl = popover.querySelector('.spatial-popover-list');

      getApiFetch()('/api/canvas/sessions/list', { silent: true })
        .then(function (r) { return r && r.ok ? r.json() : { sessions: [] }; })
        .catch(function () { return { sessions: [] }; })
        .then(function (data) {
          if (!popover.parentNode) return;
          var sessions = (data && Array.isArray(data.sessions)) ? data.sessions : [];
          if (sessions.length === 0) {
            listEl.innerHTML = '<div class="spatial-popover-empty">No saved canvases yet — save a canvas first</div>';
            return;
          }
          listEl.innerHTML = sessions.map(function (s, idx) {
            var isCurrent = state.currentSessionId && s.id === state.currentSessionId;
            var badge = isCurrent ? '<span class="spatial-popover-badge">Current</span>' : '';
            return '<button type="button" class="spatial-popover-item" data-session-idx="' + idx + '" role="option">'
              + '<span class="spatial-popover-item-title">' + nodesMod.escapeHtml(s.name || s.id) + '</span>'
              + badge
              + '</button>';
          }).join('');

          listEl.addEventListener('click', function (e) {
            var btn = e.target && e.target.closest ? e.target.closest('.spatial-popover-item') : null;
            if (!btn) return;
            var idx = parseInt(btn.getAttribute('data-session-idx'), 10);
            var chosen = !isNaN(idx) ? sessions[idx] : null;
            if (!chosen) return;
            close();
            createPortalNode({
              sessionId: chosen.id,
              name: chosen.name || 'Linked Canvas',
              nodeCount: typeof chosen.node_count === 'number' ? chosen.node_count : 0,
              x: typeof worldX === 'number' ? worldX : undefined,
              y: typeof worldY === 'number' ? worldY : undefined,
            });
          });
        });

      return popover;
    }

    function openIoMenu(anchorEl) {
      var anchor = anchorEl
        || (state.hostEl && state.hostEl.querySelector('[data-role="canvas-io-menu"]'))
        || state.viewport;
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el
        && root.__sempkmActiveCanvasPopover.el.classList
        && root.__sempkmActiveCanvasPopover.el.classList.contains('spatial-io-popover')) {
        dismissActiveCanvasPopover();
        return null;
      }

      var mounted = mountAnchoredPopover('spatial-io-popover', 'Export or Import JSON Canvas', anchor, 248);
      var popover = mounted.popover;
      var close = mounted.close;

      popover.innerHTML = [
        '<div class="spatial-popover-header">',
          '<span class="spatial-popover-title">Canvas Interop &amp; Portals</span>',
          '<button type="button" class="spatial-popover-close" aria-label="Close">×</button>',
        '</div>',
        '<div class="spatial-popover-list" role="menu">',
          '<button type="button" class="spatial-popover-item" data-io-action="export" role="menuitem">',
            '<span class="spatial-popover-item-title">Export .canvas</span>',
            '<span class="spatial-popover-badge">JSON Canvas 1.0</span>',
          '</button>',
          '<button type="button" class="spatial-popover-item" data-io-action="export-svg" role="menuitem">',
            '<span class="spatial-popover-item-title">Export SVG (.svg)</span>',
            '<span class="spatial-popover-badge">Vector</span>',
          '</button>',
          '<button type="button" class="spatial-popover-item" data-io-action="export-png" role="menuitem">',
            '<span class="spatial-popover-item-title">Export PNG (.png)</span>',
            '<span class="spatial-popover-badge">Image</span>',
          '</button>',
          '<button type="button" class="spatial-popover-item" data-io-action="import" role="menuitem">',
            '<span class="spatial-popover-item-title">Import .canvas…</span>',
            '<span class="spatial-popover-badge">Obsidian</span>',
          '</button>',
          '<button type="button" class="spatial-popover-item" data-io-action="mermaid" role="menuitem">',
            '<span class="spatial-popover-item-title">Paste Mermaid Diagram…</span>',
            '<span class="spatial-popover-badge">flowchart</span>',
          '</button>',
          '<div class="spatial-popover-divider"></div>',
          '<button type="button" class="spatial-popover-item" data-io-action="portal" role="menuitem">',
            '<span class="spatial-popover-item-title">Insert Canvas Portal…</span>',
            '<span class="spatial-popover-badge">/portal</span>',
          '</button>',
        '</div>',
        '<div class="spatial-interop-compat-note" data-role="jsoncanvas-compat-note">',
          'External JSON Canvas readers ignore SemPKM semantic fields &amp; Smart Frames while keeping cards, shapes, and colors.',
        '</div>',
      ].join('');

      var closeBtn = popover.querySelector('.spatial-popover-close');
      if (closeBtn) closeBtn.addEventListener('click', close);

      var listEl = popover.querySelector('.spatial-popover-list');
      if (listEl) {
        listEl.addEventListener('click', function (e) {
          var btn = e.target && e.target.closest ? e.target.closest('[data-io-action]') : null;
          if (!btn) return;
          var action = btn.getAttribute('data-io-action');
          close();
          if (action === 'export') {
            exportJsonCanvas();
          } else if (action === 'export-svg') {
            var vModSvg = getVocabMod();
            if (vModSvg && typeof vModSvg.exportSvg === 'function') vModSvg.exportSvg(state, { scope: 'all' });
          } else if (action === 'export-png') {
            var vModPng = getVocabMod();
            if (vModPng && typeof vModPng.exportPng === 'function') vModPng.exportPng(state, { scope: 'all' });
          } else if (action === 'import') {
            openImportDialog();
          } else if (action === 'mermaid') {
            var vModMer = getVocabMod();
            if (vModMer && typeof vModMer.openMermaidPasteDialog === 'function') {
              vModMer.openMermaidPasteDialog(state, buildVocabCtx());
            }
          } else if (action === 'portal') {
            openPortalPicker(anchor);
          }
        });
      }

      return popover;
    }

    function spawnChildForNode(parentNode) {
      if (!parentNode) return null;
      var mmMod = getMindmapMod();
      var child = null;
      if (mmMod && typeof mmMod.spawnChildBranch === 'function') {
        child = mmMod.spawnChildBranch(state, parentNode, {});
      } else {
        var el = state.nodeElements.get(parentNode.id);
        var w = (el && el.offsetWidth) ? el.offsetWidth : (parentNode.width || 260);
        var spot = findFreeSpot(parentNode.x + w + 96, parentNode.y);
        child = {
          id: 'eph_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6),
          storage: 'ephemeral',
          nodeType: 'mindmap',
          title: 'New Branch',
          uri: '',
          x: spot.x,
          y: spot.y,
          markdown: '',
          parentId: parentNode.id,
          collapsed: false,
          color: 'slate',
        };
        parentNode.collapsed = false;
        state.nodes.push(child);
        state.edges.push({
          id: 'mm|' + parentNode.id + '|' + child.id,
          source: parentNode.id,
          target: child.id,
          edgeKind: 'mindmap-branch',
          label: '',
        });
      }
      if (!child) return null;
      if (child.uri === undefined) child.uri = '';
      clearMultiSelection();
      commitMutation('Added child branch');
      selectNode(child.id);
      enterInlineEdit(child.id, { focusTitle: true });
      return child;
    }

    function spawnSiblingForNode(node) {
      if (!node) return null;
      var mmMod = getMindmapMod();
      var sibling = null;
      if (mmMod && typeof mmMod.spawnSiblingNode === 'function') {
        sibling = mmMod.spawnSiblingNode(state, node, {});
      } else {
        var spot = findFreeSpot(node.x, node.y + 144);
        sibling = {
          id: 'eph_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6),
          storage: 'ephemeral',
          nodeType: node.nodeType || 'mindmap',
          title: 'New Idea',
          uri: '',
          x: spot.x,
          y: spot.y,
          markdown: '',
          parentId: node.parentId || null,
          collapsed: false,
          color: node.color || 'slate',
        };
        state.nodes.push(sibling);
        if (node.parentId) {
          state.edges.push({
            id: 'mm|' + node.parentId + '|' + sibling.id,
            source: node.parentId,
            target: sibling.id,
            edgeKind: 'mindmap-branch',
            label: '',
          });
        }
      }
      if (!sibling) return null;
      if (sibling.uri === undefined) sibling.uri = '';
      clearMultiSelection();
      commitMutation('Added sibling draft');
      selectNode(sibling.id);
      enterInlineEdit(sibling.id, { focusTitle: true });
      return sibling;
    }

    function toggleBranchCollapse(nodeId) {
      var model = stateMod.findNode(state, nodeId);
      if (!model) return;
      var mmMod = getMindmapMod();
      if (mmMod && typeof mmMod.toggleBranchCollapse === 'function') {
        mmMod.toggleBranchCollapse(state, nodeId);
      } else {
        model.collapsed = !model.collapsed;
      }
      commitMutation(model.collapsed ? 'Collapsed branch' : 'Expanded branch');
    }

    function autoTidyTree() {
      var mmMod = getMindmapMod();
      if (mmMod && typeof mmMod.autoTidyTree === 'function') {
        mmMod.autoTidyTree(state);
        commitMutation('Auto-tidied mind map');
      } else {
        setStatus('Mind-map layout module not loaded');
      }
    }

    function setLodTier(tier) {
      if (viewportMod && typeof viewportMod.zoomToTier === 'function') {
        viewportMod.zoomToTier(state, tier);
      }
    }

    function toggleMinimap() {
      state.minimapVisible = !state.minimapVisible;
      if (state.minimapEl) {
        state.minimapEl.hidden = !state.minimapVisible;
        if (state.minimapVisible) {
          state.minimapEl.removeAttribute('hidden');
        } else {
          state.minimapEl.setAttribute('hidden', '');
        }
      }
      var toggleBtn = state.hostEl ? state.hostEl.querySelector('[data-role="canvas-minimap-toggle"]') : null;
      if (toggleBtn) {
        toggleBtn.classList.toggle('is-active', !!state.minimapVisible);
        toggleBtn.setAttribute('aria-pressed', state.minimapVisible ? 'true' : 'false');
      }
      if (state.minimapVisible && viewportMod && typeof viewportMod.updateLodAndMinimap === 'function') {
        viewportMod.updateLodAndMinimap(state);
      }
    }

    function openPromoteForNode(draftNode, targetFrame, anchorEl) {
      if (!draftNode || draftNode.storage !== 'ephemeral') return;
      var promoteMod = getPromoteMod();
      if (!promoteMod || typeof promoteMod.openPromotePopover !== 'function') {
        setStatus('Promotion module unavailable');
        return;
      }
      var oldId = draftNode.id;
      var anchor = anchorEl || state.nodeElements.get(oldId) || state.viewport;
      promoteMod.openPromotePopover(state, draftNode, anchor, targetFrame || null, {
        onPromoted: function (promotedNode, mintedIri) {
          var newId = mintedIri || (promotedNode && promotedNode.id) || oldId;
          if (newId !== oldId) {
            if (state.selectedNodeId === oldId) state.selectedNodeId = newId;
            if (state.selectedNodeIds && state.selectedNodeIds.has(oldId)) {
              state.selectedNodeIds.delete(oldId);
              state.selectedNodeIds.add(newId);
            }
            if (state.editingNodeId === oldId) state.editingNodeId = null;
          }
          commitMutation('Promoted to RDF Store');
          if (looksLikeIri(newId)) {
            hydrateNodesMeta([newId]);
            fetchBulkEdges({ mergeHistory: true });
            syncWorkspaceSelection(newId);
          }
        },
        onMutated: function (msg) {
          commitMutation(msg || 'Promoted to RDF Store');
        },
      });
    }

    function openDemoteForNode(rdfNode, anchorEl) {
      if (!rdfNode || rdfNode.storage === 'ephemeral' || rdfNode.nodeType === 'embed') return;
      var promoteMod = getPromoteMod();
      if (!promoteMod || typeof promoteMod.openDemotePopover !== 'function') {
        setStatus('Demote module unavailable');
        return;
      }
      var oldId = rdfNode.id;
      var anchor = anchorEl || state.nodeElements.get(oldId) || state.viewport;
      promoteMod.openDemotePopover(state, rdfNode, anchor, {
        onDemoted: function (demotedNode) {
          var newId = (demotedNode && demotedNode.id) || oldId;
          if (state.selectedNodeId === oldId) state.selectedNodeId = newId;
          if (state.selectedNodeIds && state.selectedNodeIds.has(oldId)) {
            state.selectedNodeIds.delete(oldId);
            state.selectedNodeIds.add(newId);
          }
          delete state.propertyCache[oldId];
          commitMutation('Demoted to local draft');
          syncWorkspaceSelection(null);
        },
        onMutated: function (msg) {
          commitMutation(msg || 'Demoted to local draft');
        },
      });
    }

    function openFacetedExpandForNode(rdfNode, anchorEl) {
      if (!rdfNode || rdfNode.storage === 'ephemeral' || rdfNode.nodeType === 'embed') return;
      var promoteMod = getPromoteMod();
      if (!promoteMod || typeof promoteMod.openFacetedExpandPopover !== 'function') {
        toggleExpand(rdfNode.id);
        return;
      }
      var anchor = anchorEl || state.nodeElements.get(rdfNode.id) || state.viewport;
      promoteMod.openFacetedExpandPopover(state, rdfNode, anchor, {
        onExpandItems: function (sourceNode, items, facet) {
          if (!Array.isArray(items) || items.length === 0) return;
          var srcEl = state.nodeElements.get(sourceNode.id);
          var srcW = (srcEl && srcEl.offsetWidth) ? srcEl.offsetWidth : (sourceNode.width || 260);
          var existingEdgeIds = {};
          state.edges.forEach(function (e) { existingEdgeIds[e.id] = true; });

          var addedIris = [];
          var pulsedIds = [];
          var addedEdgeCount = 0;
          var existingMetaUpdated = false;
          var baseX = sourceNode.x + srcW + 120;
          var baseY = sourceNode.y;

          for (var i = 0; i < items.length; i++) {
            var item = items[i];
            var rawIri = item && (item.iri || item.id);
            var itemIri = stateMod.normalizeIri ? stateMod.normalizeIri(rawIri) : String(rawIri || '').trim();
            if (!itemIri) continue;

            var existingNode = stateMod.findNodeByIri
              ? stateMod.findNodeByIri(state, itemIri)
              : stateMod.findNode(state, itemIri);
            var resolvedNodeId;
            var meta = extractNodeMeta(item);

            if (existingNode) {
              resolvedNodeId = existingNode.id;
              if (meta && applyNodeMeta(existingNode, meta)) {
                existingMetaUpdated = true;
              }
              if (pulsedIds.indexOf(existingNode.id) === -1) {
                pulsedIds.push(existingNode.id);
              }
            } else {
              var spot = findFreeSpot(baseX, baseY + addedIris.length * 144, { clampToViewport: false });
              var newNode = {
                id: itemIri,
                title: String(item.label || item.title || itemIri),
                uri: itemIri,
                x: spot.x,
                y: spot.y,
                markdown: '',
                collapsed: false,
              };
              if (meta) applyNodeMeta(newNode, meta);
              state.nodes.push(newNode);
              resolvedNodeId = newNode.id;
              addedIris.push(itemIri);
              fetchNodeBody(itemIri);
            }

            var facetPred = (facet && facet.predicate && facet.predicate !== '*') ? facet.predicate : null;
            var facetLabel = (facet && facet.predicate !== '*' && facet.label) ? facet.label : null;
            var facetDir = (facet && facet.direction && facet.direction !== 'all') ? facet.direction : null;
            var pred = item.predicate || facetPred || 'relatedTo';
            var predLabel = item.predicateLabel || facetLabel || pred;
            var dir = item.direction || facetDir || 'out';
            var srcId = dir === 'in' ? resolvedNodeId : sourceNode.id;
            var tgtId = dir === 'in' ? sourceNode.id : resolvedNodeId;
            if (srcId === tgtId) continue;
            var edgeId = srcId + '|' + pred + '|' + tgtId;
            if (!existingEdgeIds[edgeId]) {
              var edgeObj = {
                id: edgeId,
                source: srcId,
                target: tgtId,
                label: predLabel,
                predicate: pred,
              };
              if (item.inferred) edgeObj.inferred = true;
              state.edges.push(edgeObj);
              existingEdgeIds[edgeId] = true;
              addedEdgeCount++;
            }
          }

          if (addedIris.length > 0 || addedEdgeCount > 0) {
            var msg = addedIris.length > 0
              ? ('Expanded ' + addedIris.length + ' ' + ((facet && facet.label) || 'neighbors'))
              : ('Linked ' + addedEdgeCount + ' existing ' + (addedEdgeCount === 1 ? 'card' : 'cards'));
            commitMutation(msg);
          } else {
            if (existingMetaUpdated) render();
            setStatus('All neighbors already on canvas');
          }
          if (addedIris.length > 0) hydrateNodesMeta(addedIris);
          for (var pi = 0; pi < pulsedIds.length; pi++) {
            pulseExistingNode(pulsedIds[pi]);
          }
        },
      });
    }

    function openCreateFramePopover(anchorEl, worldX, worldY) {
      var framesMod = getFramesMod();
      if (!framesMod || typeof framesMod.openCreateFramePopover !== 'function') {
        setStatus('Smart Frames module unavailable');
        return;
      }
      var anchor = anchorEl
        || (state.hostEl && state.hostEl.querySelector('[data-role="canvas-add-frame"]'))
        || state.viewport;
      var center = getViewportCenterWorld();
      var wx = typeof worldX === 'number' ? worldX : (center.x - 210);
      var wy = typeof worldY === 'number' ? worldY : (center.y - 150);
      framesMod.openCreateFramePopover(state, anchor, buildFrameCallbacks({ worldX: wx, worldY: wy }));
    }

    function openSlashPaletteAt(screenX, screenY) {
      var mmMod = getMindmapMod();
      if (!mmMod || typeof mmMod.openSlashPalette !== 'function') return;
      var rect = state.viewport && state.viewport.getBoundingClientRect
        ? state.viewport.getBoundingClientRect()
        : { left: 0, top: 0, width: 900, height: 600 };
      var sx = typeof screenX === 'number' ? screenX : (rect.left + rect.width / 2);
      var sy = typeof screenY === 'number' ? screenY : (rect.top + rect.height / 2);
      var world = viewportMod.screenToWorld(state, sx, sy);

      function addObjectFromSlash(item, wx, wy) {
        var normIri = item && (stateMod.normalizeIri ? stateMod.normalizeIri(item.iri) : String(item.iri || '').trim());
        if (!normIri) return;
        var existing = stateMod.findNodeByIri ? stateMod.findNodeByIri(state, normIri) : stateMod.findNode(state, normIri);
        if (existing) {
          selectNode(existing.id);
          pulseExistingNode(existing.id);
          setStatus('Already on canvas');
          return;
        }
        var spot = findFreeSpot(typeof wx === 'number' ? wx : world.x, typeof wy === 'number' ? wy : world.y);
        state.nodes.push({
          id: normIri,
          title: item.title || item.label || normIri,
          uri: normIri,
          x: spot.x,
          y: spot.y,
          markdown: '',
          collapsed: false,
        });
        commitMutation('Added: ' + (item.title || normIri));
        fetchNodeBody(normIri);
        hydrateNodesMeta([normIri]);
        fetchBulkEdges({ mergeHistory: true });
      }

      function normalizeDraftOpts(optsOrX, maybeY, defaults) {
        if (optsOrX && typeof optsOrX === 'object') {
          return Object.assign({}, defaults, optsOrX, { enterEdit: true });
        }
        return Object.assign({}, defaults, {
          x: typeof optsOrX === 'number' ? optsOrX : world.x,
          y: typeof maybeY === 'number' ? maybeY : world.y,
          enterEdit: true,
        });
      }

      var slashCallbacks = {
        onCreateConvo: function (opts) {
          var merged = Object.assign({ x: world.x, y: world.y }, opts || {});
          createAiConvoNode(merged);
        },
        onOpenPortalPicker: function (wx, wy) {
          openPortalPicker(null, typeof wx === 'number' ? wx : world.x, typeof wy === 'number' ? wy : world.y);
        },
        onCreatePortal: function (opts) {
          createPortalNode(Object.assign({ x: world.x, y: world.y }, opts || {}));
        },
        onOpenImport: function () {
          openImportDialog();
        },
        onCreateDraft: function (optsOrX, maybeY) {
          createDraftNode(normalizeDraftOpts(optsOrX, maybeY, { nodeType: 'mindmap', title: 'New Idea', color: 'slate' }));
        },
        onCreateNote: function (optsOrX, maybeY) {
          createDraftNode(normalizeDraftOpts(optsOrX, maybeY, { nodeType: 'mindmap', title: 'New Note', color: 'slate' }));
        },
        onCreateSticky: function (optsOrX, maybeY) {
          createDraftNode(normalizeDraftOpts(optsOrX, maybeY, { nodeType: 'sticky', title: 'Sticky Note', color: 'amber' }));
        },
        onCreateMindmap: function (optsOrX, maybeY) {
          createDraftNode(normalizeDraftOpts(optsOrX, maybeY, { nodeType: 'mindmap', title: 'Central Idea', color: 'slate' }));
        },
        onOpenCreateFrame: function (wx, wy) {
          openCreateFramePopover(null, typeof wx === 'number' ? wx : world.x, typeof wy === 'number' ? wy : world.y);
        },
        onCreateFrame: function (anchor) {
          openCreateFramePopover(anchor, world.x, world.y);
        },
        onInsertObject: addObjectFromSlash,
        onAddObject: addObjectFromSlash,
        onSelectObject: addObjectFromSlash,
        onMutated: function (msg) {
          commitMutation(msg || 'Inserted item');
        },
      };

      mmMod.openSlashPalette(state, sx, sy, world.x, world.y, slashCallbacks);
    }

    function buildFrameCallbacks(extraOpts) {
      var extra = extraOpts || {};
      return {
        worldX: extra.worldX,
        worldY: extra.worldY,
        onFrameDragStart: function (arg1, arg2) {
          // Tolerate both (event, frame, frameEl) and (frame, event) argument orders
          var event = (arg1 && typeof arg1.clientX === 'number') ? arg1 : arg2;
          var frame = (arg1 && typeof arg1.clientX === 'number') ? arg2 : arg1;
          if (!frame || !event) return;
          notifyActive();
          var world = viewportMod.screenToWorld(state, event.clientX, event.clientY);
          state.frameDragId = frame.id;
          state.frameDragStartX = event.clientX;
          state.frameDragStartY = event.clientY;
          state.frameDragOffsetX = world.x - frame.x;
          state.frameDragOffsetY = world.y - frame.y;
          state.frameDragInitialX = frame.x;
          state.frameDragInitialY = frame.y;
          state.frameDragMoved = false;
          // Capture enclosed cards & nested frames so dragging a frame moves its contents (hold Alt to move shell only)
          var framesModDrag = getFramesMod();
          var enclosed = [];
          if (framesModDrag && typeof framesModDrag.getEnclosedNodes === 'function') {
            var encNodes = framesModDrag.getEnclosedNodes(state, frame);
            for (var eni = 0; eni < encNodes.length; eni++) {
              enclosed.push({ id: encNodes[eni].id, x: encNodes[eni].x, y: encNodes[eni].y });
            }
          } else {
            var fw = frame.width || 420;
            var fh = frame.height || 300;
            for (var i = 0; i < state.nodes.length; i++) {
              var n = state.nodes[i];
              var el = state.nodeElements.get(n.id) || state.embedElements.get(n.id);
              var nw = n.width !== undefined ? n.width : (el && el.offsetWidth ? el.offsetWidth : 260);
              var nh = n.height !== undefined ? n.height : (el && el.offsetHeight ? el.offsetHeight : 140);
              var cx = n.x + nw / 2;
              var cy = n.y + nh / 2;
              if (cx >= frame.x && cx <= frame.x + fw && cy >= frame.y && cy <= frame.y + fh) {
                enclosed.push({ id: n.id, x: n.x, y: n.y });
              }
            }
          }
          state.frameDragEnclosedNodes = enclosed;
          var enclosedFrames = [];
          if (framesModDrag && typeof framesModDrag.getEnclosedFrames === 'function') {
            var encF = framesModDrag.getEnclosedFrames(state, frame);
            for (var efi = 0; efi < encF.length; efi++) {
              enclosedFrames.push({ id: encF[efi].id, x: encF[efi].x, y: encF[efi].y });
            }
          }
          state.frameDragEnclosedFrames = enclosedFrames;
        },
        onFrameResizeStart: function (arg1, arg2) {
          var event = (arg1 && typeof arg1.clientX === 'number') ? arg1 : arg2;
          var frame = (arg1 && typeof arg1.clientX === 'number') ? arg2 : arg1;
          if (!frame || !event) return;
          notifyActive();
          state.resizingFrameId = frame.id;
          state.frameResizeStartX = event.clientX;
          state.frameResizeStartY = event.clientY;
          state.frameResizeStartWidth = frame.width || 420;
          state.frameResizeStartHeight = frame.height || 300;
        },
        onRefreshFrame: function (frame) {
          var framesMod = getFramesMod();
          if (framesMod && typeof framesMod.refreshPullFrame === 'function') {
            framesMod.refreshPullFrame(state, frame, buildFrameCallbacks());
          }
        },
        onFrameRefresh: function (frame) {
          var framesMod = getFramesMod();
          if (framesMod && typeof framesMod.refreshPullFrame === 'function') {
            framesMod.refreshPullFrame(state, frame, buildFrameCallbacks());
          }
        },
        onDeleteFrame: function (frame) {
          var fid = typeof frame === 'string' ? frame : (frame && frame.id);
          if (!fid) return;
          state.frames = (state.frames || []).filter(function (f) { return f.id !== fid; });
          commitMutation('Removed frame');
        },
        onFrameDelete: function (frame) {
          var fid = typeof frame === 'string' ? frame : (frame && frame.id);
          if (!fid) return;
          state.frames = (state.frames || []).filter(function (f) { return f.id !== fid; });
          commitMutation('Removed frame');
        },
        onDropToPromote: function (draftNode, frame) {
          openPromoteForNode(draftNode, frame, state.nodeElements.get(draftNode.id));
        },
        onCreateFrame: function (frameObj) {
          if (!frameObj) return;
          if (!Array.isArray(state.frames)) state.frames = [];
          if (!stateMod.findFrame(state, frameObj.id)) {
            state.frames.push(frameObj);
          }
          commitMutation('Created frame: ' + (frameObj.title || 'Frame'));
          if (frameObj.mode === 'pull') {
            var framesMod = getFramesMod();
            if (framesMod && typeof framesMod.refreshPullFrame === 'function') {
              framesMod.refreshPullFrame(state, frameObj, buildFrameCallbacks());
            }
          }
        },
        onHydrateEdges: function () {
          return fetchBulkEdges({ mergeHistory: true });
        },
        onMutated: function (msg) {
          commitMutation(msg || 'Updated canvas');
          fetchBulkEdges({ mergeHistory: true });
        },
        onRender: function () {
          render();
        },
        hydrateNodesMeta: hydrateNodesMeta,
        fetchNodeBody: fetchNodeBody,
        fetchBulkEdges: fetchBulkEdges,
      };
    }

    function removeNode(nodeId, opts) {
      if (!nodeId) return false;
      var normId = stateMod.normalizeIri ? stateMod.normalizeIri(nodeId) : String(nodeId).trim();
      var beforeCount = state.nodes.length;
      var removedIds = {};
      removedIds[nodeId] = true;

      state.nodes = state.nodes.filter(function (n) {
        var matchExact = n.id === nodeId;
        var matchNorm = !!(normId && stateMod.normalizeIri && (
          stateMod.normalizeIri(n.id) === normId ||
          (n.uri && stateMod.normalizeIri(n.uri) === normId)
        ));
        if (matchExact || matchNorm) {
          removedIds[n.id] = true;
          return false;
        }
        return true;
      });

      // Sweep any matching DOM elements in layer & embedLayer (including stray/orphaned ghosts)
      var removedDomCount = 0;
      var containers = [state.layer, state.embedLayer];
      for (var ci = 0; ci < containers.length; ci++) {
        var container = containers[ci];
        if (!container || typeof container.querySelectorAll !== 'function') continue;
        var candidates = container.querySelectorAll('.spatial-node');
        for (var di = 0; di < candidates.length; di++) {
          var domEl = candidates[di];
          var domId = (domEl.dataset && domEl.dataset.nodeId)
            || (typeof domEl.getAttribute === 'function' ? domEl.getAttribute('data-node-id') : '');
          if (!domId) continue;
          var domMatch = !!removedIds[domId]
            || (normId && stateMod.normalizeIri && stateMod.normalizeIri(domId) === normId);
          if (domMatch) {
            if (nodesMod && typeof nodesMod.cancelFlipPending === 'function') {
              nodesMod.cancelFlipPending(state, domId);
            }
            if (nodesMod && typeof nodesMod.unobserveNodeElement === 'function') {
              nodesMod.unobserveNodeElement(state, domEl);
            }
            if (domEl.parentNode) domEl.parentNode.removeChild(domEl);
            if (state.nodeElements && state.nodeElements.get(domId) === domEl) {
              state.nodeElements.delete(domId);
            }
            if (state.embedElements && state.embedElements.get(domId) === domEl) {
              state.embedElements.delete(domId);
            }
            removedDomCount++;
          }
        }
      }

      var removedFromState = state.nodes.length < beforeCount;
      if (!removedFromState && removedDomCount === 0) return false;

      if (state.editingNodeId && removedIds[state.editingNodeId]) {
        closeWikilinkDropdown();
        state.editingNodeId = null;
      }

      state.edges = state.edges.filter(function (e) { return !removedIds[e.source] && !removedIds[e.target]; });

      var provenanceKeys = Object.keys(state.expandProvenance || {});
      for (var i = 0; i < provenanceKeys.length; i++) {
        var children = state.expandProvenance[provenanceKeys[i]];
        if (!Array.isArray(children)) continue;
        state.expandProvenance[provenanceKeys[i]] = children.filter(function (cid) { return !removedIds[cid]; });
      }
      Object.keys(removedIds).forEach(function (rid) {
        delete state.expandProvenance[rid];
        if (state.nodeMetaRequested) {
          delete state.nodeMetaRequested[rid];
          if (stateMod.normalizeIri) delete state.nodeMetaRequested[stateMod.normalizeIri(rid)];
        }
        if (state.selectedNodeIds && typeof state.selectedNodeIds.delete === 'function') {
          state.selectedNodeIds.delete(rid);
        }
      });

      var wasSelected = !!(state.selectedNodeId && removedIds[state.selectedNodeId]);
      if (wasSelected) {
        state.selectedNodeId = null;
      }
      if (removedFromState) {
        commitMutation('Removed card');
      } else {
        render();
      }
      if (wasSelected && !(opts && opts.skipSelectionSync)) {
        syncWorkspaceSelection(null);
      }
      return true;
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
        var removedSelected = !!(state.selectedNodeId && toRemove[state.selectedNodeId]);
        if (removedSelected) {
          state.selectedNodeId = null;
        }
        if (state.nodeMetaRequested) {
          Object.keys(toRemove).forEach(function (rid) {
            delete state.nodeMetaRequested[rid];
            if (stateMod.normalizeIri) delete state.nodeMetaRequested[stateMod.normalizeIri(rid)];
          });
        }
        if (state.selectedNodeIds && typeof state.selectedNodeIds.delete === 'function') {
          Object.keys(toRemove).forEach(function (rid) { state.selectedNodeIds.delete(rid); });
        }
        commitMutation('Collapsed neighbors');
        if (removedSelected) {
          syncWorkspaceSelection(null);
        }
      } else {
        expandNode(nodeId);
      }
    }

    async function expandNode(nodeId) {
      var model = stateMod.findNode(state, nodeId);
      if (!model || model.nodeType === 'embed') return;
      if (state.expandingNodes && state.expandingNodes[nodeId]) return;
      if (state.expandingNodes) state.expandingNodes[nodeId] = true;

      try {
        var response = await getApiFetch()(
          '/api/canvas/subgraph?root_uri=' + encodeURIComponent(model.uri) + '&depth=1',
          { silent: true }
        );
        var data = await response.json();
        if (!data || !Array.isArray(data.nodes) || !state.mounted) return;

        var idMap = {};
        var newNodeIds = [];
        var newNodes = [];
        var batchSeen = {};
        data.nodes.forEach(function (n) {
          var rawNid = String((n && (n.id || n.iri)) || '');
          var nid = stateMod.normalizeIri ? stateMod.normalizeIri(rawNid) : rawNid.trim();
          if (!nid) return;
          var existing = stateMod.findNodeByIri
            ? stateMod.findNodeByIri(state, nid)
            : stateMod.findNode(state, nid);
          if (existing) {
            idMap[rawNid] = existing.id;
            idMap[nid] = existing.id;
            var existingMeta = extractNodeMeta(n);
            if (existingMeta) applyNodeMeta(existing, existingMeta);
            return;
          }
          if (batchSeen[nid]) return;
          batchSeen[nid] = true;
          idMap[rawNid] = nid;
          idMap[nid] = nid;
          newNodes.push({ raw: n, nid: nid });
        });

        newNodes.forEach(function (entry, idx) {
          var node = entry.raw;
          var nid = entry.nid;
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
          if (meta) applyNodeMeta(added, meta);
          state.nodes.push(added);
          newNodeIds.push(nid);
          fetchNodeBody(nid);
        });

        if (Array.isArray(data.edges)) {
          var existingEdgeIds = {};
          state.edges.forEach(function (e) { existingEdgeIds[e.id] = true; });
          data.edges.forEach(function (edge) {
            var rawSrc = String(edge.source || '');
            var rawTgt = String(edge.target || '');
            var normSrc = stateMod.normalizeIri ? stateMod.normalizeIri(rawSrc) : rawSrc.trim();
            var normTgt = stateMod.normalizeIri ? stateMod.normalizeIri(rawTgt) : rawTgt.trim();
            var source = idMap[rawSrc] || idMap[normSrc] || normSrc;
            var target = idMap[rawTgt] || idMap[normTgt] || normTgt;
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
            if (stateMod && typeof stateMod.isEdgeHidden === 'function' && stateMod.isEdgeHidden(state, edgeObj)) {
              return;
            }
            state.edges.push(edgeObj);
            existingEdgeIds[edgeId] = true;
          });
        }

        state.expandProvenance[nodeId] = newNodeIds;
        commitMutation('Expanded ' + newNodeIds.length + ' neighbors');
        if (newNodeIds.length > 0) hydrateNodesMeta(newNodeIds);
      } catch (_) {
        setStatus('Expand failed', true);
      } finally {
        if (state.expandingNodes) delete state.expandingNodes[nodeId];
      }
    }

    function addNodeFromDrag(iri, label, clientX, clientY) {
      var normIri = stateMod.normalizeIri ? stateMod.normalizeIri(iri) : String(iri || '').trim();
      if (!normIri) return;
      var world = viewportMod.screenToWorld(state, clientX, clientY);
      var hitTarget = findNodeAtWorldPoint(world.x, world.y, null, 12);
      var targetConvo = (hitTarget && hitTarget.nodeType === 'ai-convo') ? hitTarget : null;

      var existing = stateMod.findNodeByIri ? stateMod.findNodeByIri(state, normIri) : stateMod.findNode(state, normIri);
      if (existing) {
        if (targetConvo && existing.id !== targetConvo.id) {
          wireContextBetween(existing.id, targetConvo.id);
          commitMutation('Wired ' + (existing.title || label || normIri) + ' to ' + (targetConvo.title || 'AI Convo'));
          pulseExistingNode(existing.id);
          pulseExistingNode(targetConvo.id);
          return;
        }
        pulseExistingNode(existing.id);
        setStatus('Already on canvas');
        if (root.SemPKM && root.SemPKM.showToast) root.SemPKM.showToast('Already on canvas');
        return;
      }

      var placeX = stateMod.snapToGrid(world.x);
      var placeY = stateMod.snapToGrid(world.y);
      if (targetConvo) {
        var nearSpot = findFreeSpot(Number(targetConvo.x || 0) - 312, Number(targetConvo.y || 0));
        placeX = nearSpot.x;
        placeY = nearSpot.y;
      }

      var newNode = {
        id: normIri,
        title: label || 'Resource',
        uri: normIri,
        x: placeX,
        y: placeY,
        markdown: '',
        collapsed: false,
      };
      state.nodes.push(newNode);
      if (targetConvo) {
        wireContextBetween(newNode.id, targetConvo.id);
        commitMutation('Added & wired: ' + (label || normIri));
        pulseExistingNode(targetConvo.id);
      } else {
        commitMutation('Added: ' + (label || normIri));
      }
      fetchNodeBody(normIri);
      hydrateNodesMeta([normIri]);
      fetchBulkEdges({ mergeHistory: !!targetConvo });

      // Drop-to-Assert Smart Frame hook for Explorer objects dropped directly into a Push Frame
      if (!targetConvo) {
        var framesMod = getFramesMod();
        if (framesMod && typeof framesMod.findDropTargetFrame === 'function' && typeof framesMod.handleDropIntoFrame === 'function') {
          var hitFrame = framesMod.findDropTargetFrame(state, world.x, world.y);
          if (hitFrame && hitFrame.mode === 'push') {
            framesMod.handleDropIntoFrame(state, hitFrame, newNode, buildFrameCallbacks());
          }
        }
      }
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
        var normIri = item && (stateMod.normalizeIri ? stateMod.normalizeIri(item.iri) : String(item.iri || '').trim());
        if (!normIri) return;
        var exists = stateMod.findNodeByIri ? stateMod.findNodeByIri(state, normIri) : stateMod.findNode(state, normIri);
        if (exists) return;
        var col = placed % cols;
        var row = Math.floor(placed / cols);
        state.nodes.push({
          id: normIri,
          title: item.label || 'Resource',
          uri: normIri,
          x: stateMod.snapToGrid(baseX + col * colWidth),
          y: stateMod.snapToGrid(baseY + row * rowHeight),
          markdown: '',
          collapsed: false,
        });
        addedIris.push(normIri);
        fetchNodeBody(normIri);
        placed++;
      });

      if (addedIris.length > 0) {
        commitMutation('Added ' + addedIris.length + ' nodes');
        hydrateNodesMeta(addedIris);
        fetchBulkEdges();
      }
    }

    function addEmbedNode(embedConfig, clientX, clientY) {
      if (embedConfig && embedConfig.nodeType === 'portal') {
        var portalWorld = (typeof clientX === 'number' && typeof clientY === 'number')
          ? viewportMod.screenToWorld(state, clientX, clientY)
          : null;
        return !!createPortalNode({
          sessionId: embedConfig.portalSessionId || embedConfig.sessionId || embedConfig.id || '',
          name: embedConfig.title || embedConfig.label || embedConfig.name || 'Linked Canvas',
          nodeCount: embedConfig.nodeCount || (embedConfig.portalMeta && embedConfig.portalMeta.nodeCount) || 0,
          x: portalWorld ? portalWorld.x : undefined,
          y: portalWorld ? portalWorld.y : undefined,
        });
      }
      if (embedConfig && embedConfig.nodeType === 'htmx-embed') {
        var blockWorld = (typeof clientX === 'number' && typeof clientY === 'number')
          ? viewportMod.screenToWorld(state, clientX, clientY)
          : getViewportCenterWorld();
        var blockSpot = findFreeSpot(blockWorld.x, blockWorld.y);
        var blockNode = {
          id: 'htmx_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6),
          storage: 'ephemeral',
          nodeType: 'htmx-embed',
          title: embedConfig.label || embedConfig.title || 'Live Block',
          uri: '',
          x: blockSpot.x,
          y: blockSpot.y,
          width: embedConfig.width || 300,
          height: embedConfig.height || 200,
          markdown: '',
          collapsed: false,
          blockType: embedConfig.blockType || 'stat-card',
          blockConfig: embedConfig.blockConfig || {},
        };
        state.nodes.push(blockNode);
        clearMultiSelection();
        commitMutation('Added Live Block: ' + blockNode.title);
        selectNode(blockNode.id);
        return true;
      }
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
        var framesModOut = getFramesMod();
        if (framesModOut && typeof framesModOut.highlightDropTarget === 'function' && state.framesLayer) {
          framesModOut.highlightDropTarget(state, state.framesLayer, null, null);
        }
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      if (event.dataTransfer) event.dataTransfer.dropEffect = 'copy';
      state.viewport.classList.add('canvas-drop-active');
      state.lastDragOverCanvas = { x: event.clientX, y: event.clientY };

      var framesMod = getFramesMod();
      var dragWorld = viewportMod.screenToWorld(state, event.clientX, event.clientY);
      if (framesMod && typeof framesMod.findDropTargetFrame === 'function' && typeof framesMod.highlightDropTarget === 'function' && state.framesLayer) {
        var hit = framesMod.findDropTargetFrame(state, dragWorld.x, dragWorld.y);
        var p = root.SemPKM.__canvasDragPayload;
        framesMod.highlightDropTarget(state, state.framesLayer, hit, {
          id: p && p.iri ? p.iri : '',
          title: p && p.label ? p.label : 'Object',
          storage: 'rdf',
        });
      }
      // Highlight AI Convo target card when dragging an Explorer object directly onto it
      clearPortDropHighlights();
      var dragHitNode = findNodeAtWorldPoint(dragWorld.x, dragWorld.y, null, 12);
      if (dragHitNode && dragHitNode.nodeType === 'ai-convo') {
        var convoEl = state.nodeElements.get(dragHitNode.id);
        if (convoEl) convoEl.classList.add('is-context-wire-target');
      }
    }

    function onDragLeave(event) {
      if (!isOverCanvas(event)) {
        state.viewport.classList.remove('canvas-drop-active');
        clearPortDropHighlights();
        var framesMod = getFramesMod();
        if (framesMod && typeof framesMod.highlightDropTarget === 'function' && state.framesLayer) {
          framesMod.highlightDropTarget(state, state.framesLayer, null, null);
        }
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

      if (payload && payload.type === 'source-excerpt' && payload.excerpt) {
        var saModDrop = getSourcesAiMod();
        if (saModDrop && typeof saModDrop.placeSourceExcerpt === 'function') {
          var excerptPos = viewportMod.screenToWorld(state, clientX, clientY);
          saModDrop.placeSourceExcerpt(
            state,
            payload.excerpt,
            { x: excerptPos.x - 130, y: excerptPos.y - 70 },
            buildSourcesAiCtx()
          );
          return;
        }
      }

      if (dataTransfer && dataTransfer.getData) {
        var rawExcerpt = dataTransfer.getData('application/x-sempkm-excerpt');
        if (rawExcerpt) {
          try {
            var parsedExcerpt = JSON.parse(rawExcerpt);
            var saModDt = getSourcesAiMod();
            if (parsedExcerpt && saModDt && typeof saModDt.placeSourceExcerpt === 'function') {
              var dtPos = viewportMod.screenToWorld(state, clientX, clientY);
              saModDt.placeSourceExcerpt(
                state,
                parsedExcerpt,
                { x: dtPos.x - 130, y: dtPos.y - 70 },
                buildSourcesAiCtx()
              );
              return;
            }
          } catch (_) {}
        }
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
      if (!iri && dataTransfer && dataTransfer.files && dataTransfer.files.length > 0) {
        var vocabMod = getVocabMod();
        if (vocabMod && typeof vocabMod.uploadAttachment === 'function') {
          var droppedWorld = viewportMod.screenToWorld(state, clientX, clientY);
          Array.prototype.slice.call(dataTransfer.files).forEach(function (file, idx) {
            vocabMod.uploadAttachment(file, { filename: file.name })
              .then(function (saved) {
                var isImg = String(saved.mimeType || '').indexOf('image/') === 0;
                var px = droppedWorld.x - 132 + idx * 36;
                var py = droppedWorld.y - 84 + idx * 36;
                if (isImg) {
                  createImageCard({
                    attachmentId: saved.attachmentId,
                    mimeType: saved.mimeType,
                    imageSrc: saved.url,
                    file: saved.filename,
                    fileSize: saved.sizeBytes,
                    title: saved.filename,
                    x: px,
                    y: py,
                  });
                } else {
                  createFileCard({
                    attachmentId: saved.attachmentId,
                    mimeType: saved.mimeType,
                    file: saved.url,
                    fileSize: saved.sizeBytes,
                    title: saved.filename,
                    x: px,
                    y: py,
                  });
                }
              })
              .catch(function (err) {
                if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
                  root.SemPKM.showToast((err && err.message) ? err.message : 'File upload failed', { type: 'error' });
                }
              });
          });
          return;
        }
      }
      addNodeFromDrag(iri, label, clientX, clientY);
    }

    function onDrop(event) {
      if (!isOverCanvas(event)) return;
      notifyActive();
      event.preventDefault();
      event.stopPropagation();
      state.viewport.classList.remove('canvas-drop-active');
      clearPortDropHighlights();
      var framesMod = getFramesMod();
      if (framesMod && typeof framesMod.highlightDropTarget === 'function' && state.framesLayer) {
        framesMod.highlightDropTarget(state, state.framesLayer, null, null);
      }
      state.lastDragOverCanvas = null;

      var payload = root.SemPKM ? root.SemPKM.__canvasDragPayload : null;
      handlePayloadDrop(payload, event.clientX, event.clientY, event.dataTransfer);
      if (root.SemPKM) root.SemPKM.__canvasDragPayload = null;
    }

    function onDragEnd() {
      state.viewport.classList.remove('canvas-drop-active');
      clearPortDropHighlights();
      var framesMod = getFramesMod();
      if (framesMod && typeof framesMod.highlightDropTarget === 'function' && state.framesLayer) {
        framesMod.highlightDropTarget(state, state.framesLayer, null, null);
      }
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
      var deltaScale = event.deltaMode === 1 ? 16 : (event.deltaMode === 2 ? 300 : 1);
      var dx = Number(event.deltaX || 0) * deltaScale;
      var dy = Number(event.deltaY || 0) * deltaScale;

      if (event.ctrlKey || event.metaKey) {
        event.preventDefault();
        var factor = Math.abs(dy) >= 40
          ? (dy > 0 ? 0.92 : 1.08)
          : Math.max(0.82, Math.min(1.22, Math.exp(-dy * 0.008)));
        viewportMod.zoomAtPoint(state, event.clientX, event.clientY, factor);
        return;
      }

      // Allow smooth vertical reading inside scrollable Meso/Micro card bodies & AI Convo threads
      if (event.target && event.target.closest) {
        var scrollableMd = event.target.closest('.spatial-node-markdown, .spatial-node-properties-slot, .spatial-convo-thread, .spatial-htmx-embed-body');
        if (scrollableMd && scrollableMd.scrollHeight > scrollableMd.clientHeight + 2) {
          var atTop = scrollableMd.scrollTop <= 0;
          var atBottom = scrollableMd.scrollTop + scrollableMd.clientHeight >= scrollableMd.scrollHeight - 1;
          if ((dy < 0 && !atTop) || (dy > 0 && !atBottom)) {
            return;
          }
        }
      }

      event.preventDefault();
      if (typeof viewportMod.panBy === 'function') {
        viewportMod.panBy(state, -dx, -dy);
      } else {
        state.translateX -= dx;
        state.translateY -= dy;
        viewportMod.applyTransform(state);
      }
    }

    function findNodeAtWorldPoint(worldX, worldY, excludeId, margin) {
      var pad = typeof margin === 'number' ? margin : 10;
      var boxes = edgesMod.collectNodeBoxes(state);
      for (var i = state.nodes.length - 1; i >= 0; i--) {
        var n = state.nodes[i];
        if (n.id === excludeId || n.nodeType === 'embed') continue;
        var el = state.nodeElements.get(n.id);
        if (el && el.classList && el.classList.contains('is-branch-hidden')) continue;
        var b = boxes[n.id];
        if (!b) continue;
        if (
          worldX >= b.x - pad && worldX <= b.x + b.width + pad &&
          worldY >= b.y - pad && worldY <= b.y + b.height + pad
        ) {
          return n;
        }
      }
      return null;
    }

    function clearPortDropHighlights() {
      state.nodeElements.forEach(function (el) {
        el.classList.remove('is-port-drop-target');
        el.classList.remove('is-context-wire-target');
      });
    }

    function updateMarqueeVisual(marquee) {
      if (!state.marqueeEl || !state.viewport) return;
      var rect = state.viewport.getBoundingClientRect
        ? state.viewport.getBoundingClientRect()
        : { left: 0, top: 0 };
      var x1 = marquee.startClientX - rect.left;
      var y1 = marquee.startClientY - rect.top;
      var x2 = marquee.currentClientX - rect.left;
      var y2 = marquee.currentClientY - rect.top;
      var left = Math.min(x1, x2);
      var top = Math.min(y1, y2);
      var width = Math.abs(x2 - x1);
      var height = Math.abs(y2 - y1);
      state.marqueeEl.style.left = left + 'px';
      state.marqueeEl.style.top = top + 'px';
      state.marqueeEl.style.width = width + 'px';
      state.marqueeEl.style.height = height + 'px';
    }

    function onViewportDblClick(event) {
      notifyActive();
      var target = event.target;
      if (target && target.closest) {
        var wpHandle = target.closest('.spatial-edge-waypoint-handle');
        if (wpHandle) {
          var wpEdgeId = wpHandle.getAttribute('data-edge-id');
          var wpIdx = parseInt(wpHandle.getAttribute('data-wp-idx'), 10);
          var wpEdge = findEdgeById(wpEdgeId);
          if (wpEdge && Array.isArray(wpEdge.waypoints) && !isNaN(wpIdx) && wpIdx >= 0 && wpIdx < wpEdge.waypoints.length) {
            event.preventDefault();
            event.stopPropagation();
            wpEdge.waypoints.splice(wpIdx, 1);
            if (wpEdge.waypoints.length === 0) delete wpEdge.waypoints;
            commitMutation('Removed edge waypoint');
          }
          return;
        }
        var edgeHit = target.closest('.spatial-edge-hit, .spatial-edge-label, .spatial-edge-pill, .spatial-edge-add-wp-handle');
        if (edgeHit) {
          var eId = edgeHit.getAttribute('data-edge-id');
          var edgeObj = findEdgeById(eId);
          if (edgeObj) {
            event.preventDefault();
            event.stopPropagation();
            selectEdge(edgeObj.id);
            var craftModDbl = getCraftMod();
            if (craftModDbl && typeof craftModDbl.openEdgeLabelEditor === 'function') {
              craftModDbl.openEdgeLabelEditor(state, edgeObj, event.clientX, event.clientY, buildCraftCtx());
            }
          }
          return;
        }
      }
      if (target && target.closest && (
        target.closest('.spatial-node') ||
        target.closest('.spatial-frame-header') ||
        target.closest('.spatial-frame-resize') ||
        target.closest('.spatial-frame-resize-handle') ||
        target.closest('.spatial-minimap') ||
        target.closest('.spatial-popover') ||
        target.closest('.spatial-ghost-node') ||
        target.closest('.spatial-find-bar') ||
        target.closest('.spatial-outline-panel') ||
        target.closest('.spatial-shelf-drawer')
      )) {
        return;
      }
      var world = viewportMod.screenToWorld(state, event.clientX, event.clientY);
      createDraftNode({
        x: world.x - 130,
        y: world.y - 44,
        nodeType: 'mindmap',
        title: 'New Idea',
        enterEdit: true,
      });
    }

    function onPointerDown(event) {
      notifyActive();
      state.lastPointerClientX = event.clientX;
      state.lastPointerClientY = event.clientY;
      var target = event.target;

      // Never allow right-click (button === 2) or non-primary/non-middle buttons to pan or drag
      if (event.button === 2 || (event.button !== undefined && event.button !== 0 && event.button !== 1)) {
        return;
      }

      // Middle-click (button === 1) pans viewport cleanly without disturbing selection
      if (event.button === 1) {
        if (target && target.closest && (
          target.closest('.spatial-popover') ||
          target.closest('.spatial-minimap')
        )) {
          return;
        }
        event.preventDefault();
        focusViewport();
        state.isPanning = true;
        state.panStartX = event.clientX;
        state.panStartY = event.clientY;
        state.viewport.classList.add('is-panning');
        return;
      }

      // Ignore clicks inside floating popovers, minimap, or Craft drawers/bars
      if (target && target.closest && (
        target.closest('.spatial-popover') ||
        target.closest('.spatial-minimap') ||
        target.closest('.spatial-find-bar') ||
        target.closest('.spatial-outline-panel') ||
        target.closest('.spatial-shelf-drawer')
      )) {
        return;
      }

      // Interactive SVG Edge Endpoint Reconnect Handle
      var endpointHandle = target && target.closest ? target.closest('.spatial-edge-endpoint-handle') : null;
      if (endpointHandle) {
        event.preventDefault();
        event.stopPropagation();
        var epEdgeId = endpointHandle.getAttribute('data-edge-id');
        var epEnd = endpointHandle.getAttribute('data-end') || 'target';
        var epEdge = findEdgeById(epEdgeId);
        var epGeom = state._lastEdgeGeom && state._lastEdgeGeom[epEdgeId];
        if (epEdge && epGeom) {
          var fixedX = epEnd === 'source' ? epGeom.x2 : epGeom.x1;
          var fixedY = epEnd === 'source' ? epGeom.y2 : epGeom.y1;
          var curX = epEnd === 'source' ? epGeom.x1 : epGeom.x2;
          var curY = epEnd === 'source' ? epGeom.y1 : epGeom.y2;
          state.edgeEndpointDrag = {
            edgeId: epEdgeId,
            end: epEnd,
            fixedNodeId: epEnd === 'source' ? epEdge.target : epEdge.source,
            fixedX: fixedX,
            fixedY: fixedY,
            currentX: curX,
            currentY: curY,
            hoverTargetId: null,
          };
          if (state.viewport) state.viewport.classList.add('is-port-dragging');
        }
        return;
      }

      // Interactive SVG Edge Waypoint Handle
      var wpHandleEl = target && target.closest ? target.closest('.spatial-edge-waypoint-handle') : null;
      if (wpHandleEl) {
        event.preventDefault();
        event.stopPropagation();
        var whEdgeId = wpHandleEl.getAttribute('data-edge-id');
        var whIdx = parseInt(wpHandleEl.getAttribute('data-wp-idx'), 10);
        if (findEdgeById(whEdgeId) && !isNaN(whIdx)) {
          state.edgeWaypointDrag = { edgeId: whEdgeId, idx: whIdx };
        }
        return;
      }

      // Interactive SVG Edge Add-Waypoint Midpoint Handle
      var addWpHandle = target && target.closest ? target.closest('.spatial-edge-add-wp-handle') : null;
      if (addWpHandle) {
        event.preventDefault();
        event.stopPropagation();
        var awEdgeId = addWpHandle.getAttribute('data-edge-id');
        var awEdge = findEdgeById(awEdgeId);
        if (awEdge) {
          if (!Array.isArray(awEdge.waypoints)) awEdge.waypoints = [];
          var awX = Number(addWpHandle.getAttribute('data-wp-x') || 0);
          var awY = Number(addWpHandle.getAttribute('data-wp-y') || 0);
          awEdge.waypoints.push({ x: awX, y: awY });
          state.edgeWaypointDrag = { edgeId: awEdgeId, idx: awEdge.waypoints.length - 1 };
          edgesMod.renderEdges(state, deps);
        }
        return;
      }

      // Interactive SVG Annotation Upgrade Pill
      var upgradePill = target && target.closest ? target.closest('.spatial-edge-upgrade-pill, [data-action="upgrade-annotation"]') : null;
      if (upgradePill && upgradePill.getAttribute('data-edge-id')) {
        event.preventDefault();
        event.stopPropagation();
        upgradeAnnotationEdge(upgradePill.getAttribute('data-edge-id'), event.clientX, event.clientY);
        return;
      }

      // Interactive SVG Edge Label / Pill (select + drag along path 0..1)
      var edgeLabelHit = target && target.closest ? target.closest('.spatial-edge-label, .spatial-edge-pill') : null;
      if (edgeLabelHit && edgeLabelHit.getAttribute('data-edge-id')) {
        var elEdgeId = edgeLabelHit.getAttribute('data-edge-id');
        if (findEdgeById(elEdgeId)) {
          event.stopPropagation();
          selectEdge(elEdgeId, !!event.shiftKey);
          state.edgeLabelDrag = {
            edgeId: elEdgeId,
            startClientX: event.clientX,
            startClientY: event.clientY,
            moved: false,
          };
          return;
        }
      }

      // Interactive SVG Edge Wide Hit-Test Path
      var edgeHitEl = target && target.closest ? target.closest('.spatial-edge-hit') : null;
      if (edgeHitEl) {
        var hitEdgeId = edgeHitEl.getAttribute('data-edge-id');
        if (hitEdgeId && findEdgeById(hitEdgeId)) {
          event.stopPropagation();
          selectEdge(hitEdgeId, !!event.shiftKey);
          return;
        }
      }

      // Never start drag or trigger right-pane sync when clicking Delete (×)
      if (target && target.closest && target.closest('.spatial-node-delete')) {
        event.stopPropagation();
        return;
      }

      // Suppress node drag inside inline Markdown editor, title editor & wikilink dropdown
      if (target && target.closest && (
        target.closest('.spatial-node-editor-wrap') ||
        target.closest('.spatial-node-title-editor') ||
        target.closest('.spatial-wikilink-dropdown')
      )) {
        var wlItem = target.closest('.spatial-wikilink-item');
        if (wlItem) {
          event.preventDefault();
          event.stopPropagation();
          var wlIdx = parseInt(wlItem.getAttribute('data-wikilink-index'), 10);
          if (!isNaN(wlIdx)) acceptWikilinkSuggestion(wlIdx);
          return;
        }
        var editOwner = target.closest('.spatial-node');
        if (editOwner && editOwner.dataset.nodeId && state.selectedNodeId !== editOwner.dataset.nodeId) {
          selectNode(editOwner.dataset.nodeId);
        }
        event.stopPropagation();
        return;
      }

      // Magnetic Port Drag-to-Connect — MUST precede node drag & resize!
      var portEl = target && target.closest ? target.closest('.spatial-port') : null;
      if (portEl) {
        event.preventDefault();
        event.stopPropagation();
        var pNodeEl = portEl.closest('.spatial-node');
        if (!pNodeEl || !pNodeEl.dataset.nodeId) return;
        var pNodeId = pNodeEl.dataset.nodeId;
        var boxes = edgesMod.collectNodeBoxes(state);
        var pBox = boxes[pNodeId];
        if (!pBox) return;
        var portName = portEl.getAttribute('data-port') || 'right';
        var portPos = edgesMod.getPortWorldPosition(pBox, portName);
        state.portDrag = {
          sourceId: pNodeId,
          port: portName,
          startX: portPos.x,
          startY: portPos.y,
          nx: portPos.nx,
          ny: portPos.ny,
          currentX: portPos.x,
          currentY: portPos.y,
          hoverTargetId: null,
        };
        if (state.viewport) state.viewport.classList.add('is-port-dragging');
        edgesMod.renderPortPreview(state);
        return;
      }

      if (target && target.closest && (
        target.closest('.spatial-node-markdown a') ||
        target.closest('.spatial-node-markdown input') ||
        target.closest('.spatial-node-chevron') ||
        target.closest('.spatial-branch-toggle') ||
        target.closest('.spatial-node-edit') ||
        target.closest('.spatial-node-expand') ||
        target.closest('.spatial-node-expand-facets') ||
        target.closest('.spatial-node-flip') ||
        target.closest('.spatial-node-promote') ||
        target.closest('.spatial-node-promote-cta') ||
        target.closest('.spatial-node-demote') ||
        target.closest('.spatial-node-margin-input') ||
        target.closest('.spatial-node-iri-pill') ||
        target.closest('.spatial-convo-front-slot') ||
        target.closest('.spatial-convo-back-slot') ||
        target.closest('.spatial-portal-enter-btn') ||
        target.closest('.spatial-htmx-refresh')
      )) {
        state.nodeDragMoved = false;
        // Still select the owning card if clicked on interactive child
        var owningNode = target.closest('.spatial-node');
        if (owningNode && owningNode.dataset.nodeId) {
          selectNode(owningNode.dataset.nodeId);
        }
        return;
      }

      // Smart Frame resize & header drag (handled via callbacks or fallback delegation)
      if (target && target.closest && (
        target.closest('.spatial-frame-resize') ||
        target.closest('.spatial-frame-resize-handle') ||
        target.closest('.spatial-frame-header') ||
        target.closest('.spatial-frame-actions')
      )) {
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
        if (rModel.locked) {
          focusViewport();
          selectNode(rNodeId);
          setStatus('Card is locked');
          return;
        }

        var handleType = 'corner';
        if (resizeHandle.classList.contains('spatial-node-resize-handle-right')) handleType = 'right';
        else if (resizeHandle.classList.contains('spatial-node-resize-handle-bottom')) handleType = 'bottom';

        state.resizingNodeId = rNodeId;
        state.resizeStartX = event.clientX;
        state.resizeStartY = event.clientY;
        state.resizeStartWidth = rNodeEl.offsetWidth || rModel.width || 260;
        state.resizeStartHeight = rNodeEl.offsetHeight || rModel.height || 140;
        state.resizeHandleType = handleType;
        focusViewport();
        selectNode(rNodeId);
        return;
      }

      // Clicking another card while editing commits ephemeral inline edits cleanly
      var nodeEl = target && target.closest ? target.closest('.spatial-node') : null;
      if (nodeEl) {
        var nodeId = nodeEl.dataset.nodeId;
        if (state.editingNodeId && state.editingNodeId !== nodeId) {
          var prevEd = stateMod.findNode(state, state.editingNodeId);
          if (prevEd && prevEd.storage === 'ephemeral') {
            saveInlineEdit(state.editingNodeId);
          }
        }
        focusViewport();

        // Shift+Click toggles multi-select membership
        if (event.shiftKey) {
          if (state.selectedNodeIds.has(nodeId)) {
            state.selectedNodeIds.delete(nodeId);
          } else {
            if (state.selectedNodeId && state.selectedNodeIds.size === 0) {
              state.selectedNodeIds.add(state.selectedNodeId);
            }
            state.selectedNodeIds.add(nodeId);
          }
          syncMultiSelectDom();
          selectNode(nodeId);
          return;
        }

        // If clicking a node NOT in current multi-select set, collapse multi-selection
        if (state.selectedNodeIds.size > 0 && !state.selectedNodeIds.has(nodeId)) {
          clearMultiSelection();
        }
        selectNode(nodeId);
        var model = stateMod.findNode(state, nodeId);
        if (!model) return;

        // Grouped card click: select all cards sharing groupId together
        if (model.groupId && state.selectedNodeIds.size === 0) {
          for (var gmi = 0; gmi < state.nodes.length; gmi++) {
            if (state.nodes[gmi] && state.nodes[gmi].groupId === model.groupId) {
              state.selectedNodeIds.add(state.nodes[gmi].id);
            }
          }
          syncMultiSelectDom();
        }

        if (model.locked) {
          setStatus('Card is locked');
          return;
        }

        var world = viewportMod.screenToWorld(state, event.clientX, event.clientY);
        state.nodeDragId = nodeId;
        state.nodeDragOffsetX = world.x - model.x;
        state.nodeDragOffsetY = world.y - model.y;
        state.nodeDragStartX = event.clientX;
        state.nodeDragStartY = event.clientY;
        state.nodeDragInitialModelX = model.x;
        state.nodeDragInitialModelY = model.y;
        state.nodeDragMoved = false;
        state.nodeDragAltDup = !!event.altKey;

        // Snapshot initial positions of all multi-selected cards for 60fps group drag
        if (state.selectedNodeIds.size > 1 && state.selectedNodeIds.has(nodeId)) {
          var initList = [];
          state.selectedNodeIds.forEach(function (sid) {
            var sn = stateMod.findNode(state, sid);
            if (sn && !sn.locked) {
              initList.push({ id: sid, x: sn.x, y: sn.y });
              var sEl = state.nodeElements.get(sid) || state.embedElements.get(sid);
              if (sEl) sEl.classList.add('dragging');
            }
          });
          state.multiDragInitialPositions = initList;
        } else {
          state.multiDragInitialPositions = null;
          nodeEl.classList.add('dragging');
        }
        return;
      }

      // Shift+Drag on empty canvas starts Multi-Select Marquee
      if (event.shiftKey) {
        event.preventDefault();
        focusViewport();
        var mWorld = viewportMod.screenToWorld(state, event.clientX, event.clientY);
        state.marquee = {
          startClientX: event.clientX,
          startClientY: event.clientY,
          currentClientX: event.clientX,
          currentClientY: event.clientY,
          startWorldX: mWorld.x,
          startWorldY: mWorld.y,
          currentWorldX: mWorld.x,
          currentWorldY: mWorld.y,
        };
        clearMultiSelection();
        clearEdgeSelection();
        if (state.selectedNodeId) selectNode(null);
        if (state.marqueeEl) {
          state.marqueeEl.hidden = false;
          state.marqueeEl.removeAttribute('hidden');
          updateMarqueeVisual(state.marquee);
        }
        return;
      }

      // Clicking canvas background commits ephemeral inline edit, deselects, moves focus to viewport, and begins pan
      if (state.editingNodeId) {
        var bgEd = stateMod.findNode(state, state.editingNodeId);
        if (bgEd && bgEd.storage === 'ephemeral') {
          saveInlineEdit(state.editingNodeId);
        }
      }
      focusViewport();
      clearMultiSelection();
      clearEdgeSelection();
      if (state.selectedNodeId) {
        selectNode(null);
      }
      state.isPanning = true;
      state.panStartX = event.clientX;
      state.panStartY = event.clientY;
      state.viewport.classList.add('is-panning');
    }

    function onPointerMove(event) {
      state.lastPointerClientX = event.clientX;
      state.lastPointerClientY = event.clientY;

      // 0a. Edge Endpoint Reconnect Drag
      if (state.edgeEndpointDrag) {
        var epDrag = state.edgeEndpointDrag;
        var epWorld = viewportMod.screenToWorld(state, event.clientX, event.clientY);
        var epHit = findNodeAtWorldPoint(epWorld.x, epWorld.y, null, 14);
        var prevEpTarget = epDrag.hoverTargetId;
        epDrag.hoverTargetId = epHit ? epHit.id : null;
        if (prevEpTarget !== epDrag.hoverTargetId) {
          clearPortDropHighlights();
          if (epHit) {
            var epHitEl = state.nodeElements.get(epHit.id);
            if (epHitEl) epHitEl.classList.add('is-port-drop-target');
          }
        }
        var epCurX = epWorld.x;
        var epCurY = epWorld.y;
        if (epHit) {
          var epBoxes = edgesMod.collectNodeBoxes(state);
          var epBox = epBoxes[epHit.id];
          if (epBox && typeof edgesMod.computeNearestSideAnchor === 'function') {
            var epAnchor = edgesMod.computeNearestSideAnchor(epBox, epWorld);
            epCurX = epAnchor.x;
            epCurY = epAnchor.y;
          }
        }
        state.portDrag = {
          startX: epDrag.fixedX,
          startY: epDrag.fixedY,
          nx: 0,
          ny: 0,
          currentX: epCurX,
          currentY: epCurY,
        };
        edgesMod.renderPortPreview(state);
        state.portDrag = null;
        return;
      }

      // 0b. Edge Waypoint Drag
      if (state.edgeWaypointDrag) {
        var wpDrag = state.edgeWaypointDrag;
        var wpEdge = findEdgeById(wpDrag.edgeId);
        if (wpEdge && Array.isArray(wpEdge.waypoints) && wpEdge.waypoints[wpDrag.idx]) {
          var wpWorld = viewportMod.screenToWorld(state, event.clientX, event.clientY);
          var wpSnap = !(event.ctrlKey || event.metaKey);
          wpEdge.waypoints[wpDrag.idx].x = wpSnap ? stateMod.snapToGrid(wpWorld.x) : Math.round(wpWorld.x);
          wpEdge.waypoints[wpDrag.idx].y = wpSnap ? stateMod.snapToGrid(wpWorld.y) : Math.round(wpWorld.y);
          edgesMod.scheduleEdgeUpdate(state, deps);
        }
        return;
      }

      // 0c. Edge Label Offset Drag along path (0..1)
      if (state.edgeLabelDrag) {
        var ld = state.edgeLabelDrag;
        var lDist = Math.hypot(event.clientX - ld.startClientX, event.clientY - ld.startClientY);
        if (!ld.moved && lDist < 3) return;
        ld.moved = true;
        var lEdge = findEdgeById(ld.edgeId);
        var lGeom = state._lastEdgeGeom && state._lastEdgeGeom[ld.edgeId];
        if (lEdge && lGeom && lGeom.sampleGeom && typeof edgesMod.projectPointToEdgeT === 'function') {
          var lWorld = viewportMod.screenToWorld(state, event.clientX, event.clientY);
          lEdge.labelOffset = Math.round(edgesMod.projectPointToEdgeT(lGeom.sampleGeom, lWorld) * 100) / 100;
          edgesMod.scheduleEdgeUpdate(state, deps);
        }
        return;
      }

      // 1. Magnetic Port Drag-to-Connect preview wire
      if (state.portDrag) {
        var pWorld = viewportMod.screenToWorld(state, event.clientX, event.clientY);
        var hitNode = findNodeAtWorldPoint(pWorld.x, pWorld.y, state.portDrag.sourceId, 14);
        var prevTargetId = state.portDrag.hoverTargetId;
        state.portDrag.hoverTargetId = hitNode ? hitNode.id : null;
        if (prevTargetId !== state.portDrag.hoverTargetId) {
          clearPortDropHighlights();
          if (hitNode) {
            var hitEl = state.nodeElements.get(hitNode.id);
            if (hitEl) {
              hitEl.classList.add('is-port-drop-target');
              if (hitNode.nodeType === 'ai-convo') {
                hitEl.classList.add('is-context-wire-target');
              }
            }
          }
        }
        if (hitNode) {
          var boxes = edgesMod.collectNodeBoxes(state);
          var tBox = boxes[hitNode.id];
          if (tBox) {
            var snapped = edgesMod.edgePoint(tBox, { x: state.portDrag.startX, y: state.portDrag.startY, width: 1, height: 1 });
            state.portDrag.currentX = snapped.x;
            state.portDrag.currentY = snapped.y;
          } else {
            state.portDrag.currentX = pWorld.x;
            state.portDrag.currentY = pWorld.y;
          }
        } else {
          state.portDrag.currentX = pWorld.x;
          state.portDrag.currentY = pWorld.y;
        }
        edgesMod.renderPortPreview(state);
        return;
      }

      // 2. Multi-Select Marquee (Shift+drag)
      if (state.marquee) {
        var mWorld = viewportMod.screenToWorld(state, event.clientX, event.clientY);
        state.marquee.currentClientX = event.clientX;
        state.marquee.currentClientY = event.clientY;
        state.marquee.currentWorldX = mWorld.x;
        state.marquee.currentWorldY = mWorld.y;
        updateMarqueeVisual(state.marquee);

        var minX = Math.min(state.marquee.startWorldX, state.marquee.currentWorldX);
        var maxX = Math.max(state.marquee.startWorldX, state.marquee.currentWorldX);
        var minY = Math.min(state.marquee.startWorldY, state.marquee.currentWorldY);
        var maxY = Math.max(state.marquee.startWorldY, state.marquee.currentWorldY);

        state.selectedNodeIds.clear();
        var mBoxes = edgesMod.collectNodeBoxes(state);
        for (var mi = 0; mi < state.nodes.length; mi++) {
          var mn = state.nodes[mi];
          var mEl = state.nodeElements.get(mn.id);
          if (mEl && mEl.classList && mEl.classList.contains('is-branch-hidden')) continue;
          var mb = mBoxes[mn.id];
          if (!mb) continue;
          var overlaps = !(mb.x + mb.width < minX || mb.x > maxX || mb.y + mb.height < minY || mb.y > maxY);
          if (overlaps) state.selectedNodeIds.add(mn.id);
        }
        syncMultiSelectDom();
        return;
      }

      // 3. Smart Frame Resize
      if (state.resizingFrameId) {
        var rf = stateMod.findFrame(state, state.resizingFrameId);
        if (!rf) return;
        var fdx = (event.clientX - state.frameResizeStartX) / state.scale;
        var fdy = (event.clientY - state.frameResizeStartY) / state.scale;
        rf.width = stateMod.snapToGrid(Math.max(240, state.frameResizeStartWidth + fdx));
        rf.height = stateMod.snapToGrid(Math.max(160, state.frameResizeStartHeight + fdy));
        renderFramesLayer();
        return;
      }

      // 4. Smart Frame Header Drag
      if (state.frameDragId) {
        var df = stateMod.findFrame(state, state.frameDragId);
        if (!df) return;
        var fMove = Math.hypot(event.clientX - state.frameDragStartX, event.clientY - state.frameDragStartY);
        if (!state.frameDragMoved && fMove < 4) return;
        state.frameDragMoved = true;

        var fWorld = viewportMod.screenToWorld(state, event.clientX, event.clientY);
        var nextFx = stateMod.snapToGrid(fWorld.x - state.frameDragOffsetX);
        var nextFy = stateMod.snapToGrid(fWorld.y - state.frameDragOffsetY);
        var deltaFx = nextFx - state.frameDragInitialX;
        var deltaFy = nextFy - state.frameDragInitialY;
        df.x = nextFx;
        df.y = nextFy;
        renderFramesLayer();

        // Move enclosed cards & nested child frames alongside frame unless Alt is held (Alt moves frame shell only)
        if (!event.altKey) {
          var movedEnclosed = false;
          if (Array.isArray(state.frameDragEnclosedNodes) && state.frameDragEnclosedNodes.length > 0) {
            for (var ei = 0; ei < state.frameDragEnclosedNodes.length; ei++) {
              var enc = state.frameDragEnclosedNodes[ei];
              var encNode = stateMod.findNode(state, enc.id);
              if (!encNode) continue;
              encNode.x = enc.x + deltaFx;
              encNode.y = enc.y + deltaFy;
              nodesMod.updateNodePositionFast(state, enc.id, encNode.x, encNode.y);
            }
            movedEnclosed = true;
          }
          if (Array.isArray(state.frameDragEnclosedFrames) && state.frameDragEnclosedFrames.length > 0) {
            for (var efi = 0; efi < state.frameDragEnclosedFrames.length; efi++) {
              var encF = state.frameDragEnclosedFrames[efi];
              var childF = stateMod.findFrame(state, encF.id);
              if (!childF) continue;
              childF.x = encF.x + deltaFx;
              childF.y = encF.y + deltaFy;
            }
            renderFramesLayer();
            movedEnclosed = true;
          }
          if (movedEnclosed) edgesMod.scheduleEdgeUpdate(state, deps);
        }
        return;
      }

      // 5. Card Resize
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

      // 6. Card Drag (Single or Multi-Select Group) + Alt-Drag Duplicate + Smart Guides
      if (state.nodeDragId) {
        var dNode = stateMod.findNode(state, state.nodeDragId);
        if (!dNode) return;
        var moveDist = Math.hypot(event.clientX - state.nodeDragStartX, event.clientY - state.nodeDragStartY);
        if (!state.nodeDragMoved && moveDist < 4) return;

        // Alt-drag duplicate on first movement threshold
        if (!state.nodeDragMoved && state.nodeDragAltDup) {
          state.nodeDragAltDup = false;
          var craftModDup = getCraftMod();
          if (craftModDup && typeof craftModDup.duplicateSelection === 'function') {
            var prevEl = state.nodeElements.get(state.nodeDragId) || state.embedElements.get(state.nodeDragId);
            if (prevEl) prevEl.classList.remove('dragging');
            if (Array.isArray(state.multiDragInitialPositions)) {
              state.multiDragInitialPositions.forEach(function (p) {
                var pel = state.nodeElements.get(p.id) || state.embedElements.get(p.id);
                if (pel) pel.classList.remove('dragging');
              });
            }
            var cloned = craftModDup.duplicateSelection(state, stateMod, {
              commitMutation: null,
            }, { offsetX: 0, offsetY: 0 });
            if (cloned && cloned.length > 0) {
              render();
              dNode = cloned[0];
              state.nodeDragId = dNode.id;
              state.nodeDragInitialModelX = dNode.x;
              state.nodeDragInitialModelY = dNode.y;
              if (cloned.length > 1) {
                state.multiDragInitialPositions = cloned.map(function (c) {
                  var cel = state.nodeElements.get(c.id) || state.embedElements.get(c.id);
                  if (cel) cel.classList.add('dragging');
                  return { id: c.id, x: c.x, y: c.y };
                });
              } else {
                state.multiDragInitialPositions = null;
                var newEl = state.nodeElements.get(dNode.id) || state.embedElements.get(dNode.id);
                if (newEl) newEl.classList.add('dragging');
              }
              state.nodeDragDuplicated = true;
            }
          }
        }

        state.nodeDragMoved = true;

        var world = viewportMod.screenToWorld(state, event.clientX, event.clientY);
        var rawX = world.x - state.nodeDragOffsetX;
        var rawY = world.y - state.nodeDragOffsetY;
        var snapOverride = !!(event.ctrlKey || event.metaKey);
        var snappedX = snapOverride ? Math.round(rawX) : stateMod.snapToGrid(rawX);
        var snappedY = snapOverride ? Math.round(rawY) : stateMod.snapToGrid(rawY);

        // Live Smart Alignment Guides & Equal-Spacing Snap
        var craftModGuides = getCraftMod();
        if (craftModGuides && typeof craftModGuides.computeAndRenderGuides === 'function') {
          var draggedIdSet = new Set([dNode.id]);
          if (Array.isArray(state.multiDragInitialPositions)) {
            for (var msi = 0; msi < state.multiDragInitialPositions.length; msi++) {
              draggedIdSet.add(state.multiDragInitialPositions[msi].id);
            }
          }
          var dElForGuide = state.nodeElements.get(dNode.id) || state.embedElements.get(dNode.id);
          var dwGuide = dNode.width !== undefined ? dNode.width : (dElForGuide && dElForGuide.offsetWidth ? dElForGuide.offsetWidth : 260);
          var dhGuide = dNode.height !== undefined ? dNode.height : (dElForGuide && dElForGuide.offsetHeight ? dElForGuide.offsetHeight : 140);
          var guideRes = craftModGuides.computeAndRenderGuides(state, draggedIdSet, snappedX, snappedY, dwGuide, dhGuide, !snapOverride);
          if (guideRes) {
            snappedX = guideRes.x;
            snappedY = guideRes.y;
          }
        }

        var deltaX = snappedX - state.nodeDragInitialModelX;
        var deltaY = snappedY - state.nodeDragInitialModelY;

        if (Array.isArray(state.multiDragInitialPositions) && state.multiDragInitialPositions.length > 1) {
          for (var gi = 0; gi < state.multiDragInitialPositions.length; gi++) {
            var initPos = state.multiDragInitialPositions[gi];
            var gNode = stateMod.findNode(state, initPos.id);
            if (!gNode) continue;
            gNode.x = initPos.x + deltaX;
            gNode.y = initPos.y + deltaY;
            nodesMod.updateNodePositionFast(state, initPos.id, gNode.x, gNode.y);
          }
        } else {
          dNode.x = snappedX;
          dNode.y = snappedY;
          // 60fps incremental GPU transform + rAF edge update (ZERO innerHTML rebuild!)
          nodesMod.updateNodePositionFast(state, state.nodeDragId, dNode.x, dNode.y);
        }

        // Highlight drop-target Push Smart Frame under dragged card center
        var framesMod = getFramesMod();
        if (framesMod && typeof framesMod.findDropTargetFrame === 'function' && typeof framesMod.highlightDropTarget === 'function' && state.framesLayer) {
          var dEl = state.nodeElements.get(dNode.id);
          var dw = dNode.width !== undefined ? dNode.width : (dEl && dEl.offsetWidth ? dEl.offsetWidth : 260);
          var dh = dNode.height !== undefined ? dNode.height : (dEl && dEl.offsetHeight ? dEl.offsetHeight : 140);
          var hitFrame = framesMod.findDropTargetFrame(state, dNode.x + dw / 2, dNode.y + dh / 2);
          state.activeDropTargetFrameId = hitFrame ? hitFrame.id : null;
          framesMod.highlightDropTarget(state, state.framesLayer, hitFrame, dNode);
        }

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

    function onPointerUp(event) {
      // 0a. Finish Edge Endpoint Reconnect Drag
      if (state.edgeEndpointDrag) {
        var epDrag = state.edgeEndpointDrag;
        state.edgeEndpointDrag = null;
        if (state.viewport) state.viewport.classList.remove('is-port-dragging');
        clearPortDropHighlights();
        edgesMod.renderPortPreview(state);

        var epEdge = findEdgeById(epDrag.edgeId);
        if (epEdge && event && typeof event.clientX === 'number') {
          var epUpWorld = viewportMod.screenToWorld(state, event.clientX, event.clientY);
          var epTargetNode = findNodeAtWorldPoint(epUpWorld.x, epUpWorld.y, null, 14);
          if (epTargetNode) {
            var epBoxes = edgesMod.collectNodeBoxes(state);
            var epBox = epBoxes[epTargetNode.id];
            var anchor = (epBox && typeof edgesMod.computeNearestSideAnchor === 'function')
              ? edgesMod.computeNearestSideAnchor(epBox, epUpWorld)
              : null;
            if (epDrag.end === 'source') {
              if (epTargetNode.id !== epEdge.target) epEdge.source = epTargetNode.id;
              if (anchor) epEdge.fromSide = anchor.side;
            } else {
              if (epTargetNode.id !== epEdge.source) epEdge.target = epTargetNode.id;
              if (anchor) epEdge.toSide = anchor.side;
            }
            commitMutation('Reconnected edge');
          }
        }
        return;
      }

      // 0b. Finish Edge Waypoint Drag
      if (state.edgeWaypointDrag) {
        state.edgeWaypointDrag = null;
        edgesMod.cancelEdgeUpdate(state);
        commitMutation('Updated edge waypoint');
        return;
      }

      // 0c. Finish Edge Label Drag
      if (state.edgeLabelDrag) {
        var ldMoved = state.edgeLabelDrag.moved;
        state.edgeLabelDrag = null;
        if (ldMoved) {
          edgesMod.cancelEdgeUpdate(state);
          commitMutation('Moved edge label');
        }
        return;
      }

      // 1. Finish Magnetic Port Drag-to-Connect
      if (state.portDrag) {
        var drag = state.portDrag;
        state.portDrag = null;
        if (state.viewport) state.viewport.classList.remove('is-port-dragging');
        clearPortDropHighlights();
        edgesMod.renderPortPreview(state);

        var targetId = drag.hoverTargetId;
        var upWorld = (event && typeof event.clientX === 'number')
          ? viewportMod.screenToWorld(state, event.clientX, event.clientY)
          : { x: drag.currentX, y: drag.currentY };
        if (!targetId && event && typeof event.clientX === 'number') {
          var upHit = findNodeAtWorldPoint(upWorld.x, upWorld.y, drag.sourceId, 14);
          if (upHit) targetId = upHit.id;
        }

        var srcNode = stateMod.findNode(state, drag.sourceId);
        var sx = (event && typeof event.clientX === 'number') ? event.clientX : 300;
        var sy = (event && typeof event.clientY === 'number') ? event.clientY : 200;

        if (targetId && targetId !== drag.sourceId) {
          var tgtNode = stateMod.findNode(state, targetId);
          if (srcNode && tgtNode) {
            if (tgtNode.nodeType === 'ai-convo') {
              wireContextBetween(srcNode.id, tgtNode.id);
              commitMutation('Wired context to ' + (tgtNode.title || 'AI Convo'));
            } else {
              var bothRdf = srcNode.storage !== 'ephemeral' && tgtNode.storage !== 'ephemeral'
                && srcNode.nodeType !== 'embed' && tgtNode.nodeType !== 'embed'
                && srcNode.nodeType !== 'portal' && tgtNode.nodeType !== 'portal'
                && srcNode.nodeType !== 'htmx-embed' && tgtNode.nodeType !== 'htmx-embed';
              var promoteMod = getPromoteMod();
              if (bothRdf && !state.annotationArrowMode && !event.altKey && promoteMod && typeof promoteMod.openPredicatePicker === 'function') {
                promoteMod.openPredicatePicker(state, srcNode, tgtNode, sx, sy, {
                  onEdgeCreated: function (edge, meta) {
                    if (edge && !state.edges.some(function (e) { return e.id === edge.id; })) {
                      state.edges.push(edge);
                    }
                    var edgeEventIri = meta && meta.eventIri ? meta.eventIri : (edge && edge.createdEventIri ? edge.createdEventIri : null);
                    commitMutation('Connected cards', edgeEventIri ? { eventIri: edgeEventIri } : undefined);
                  },
                });
              } else if (state.annotationArrowMode || bothRdf || srcNode.nodeType === 'shape' || tgtNode.nodeType === 'shape' || srcNode.nodeType === 'text' || tgtNode.nodeType === 'text') {
                var annEdge = {
                  id: 'ann_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6),
                  source: srcNode.id,
                  target: tgtNode.id,
                  edgeKind: 'annotation',
                  predicate: null,
                  label: '',
                  arrowheads: 'end',
                  toEnd: 'arrow',
                };
                state.edges.push(annEdge);
                selectEdge(annEdge.id);
                commitMutation('Added annotation arrow');
              } else {
                state.edges.push({
                  id: 'eph-link|' + srcNode.id + '|' + tgtNode.id + '|' + Date.now().toString(36),
                  source: srcNode.id,
                  target: tgtNode.id,
                  edgeKind: 'ephemeral-link',
                  label: '',
                });
                commitMutation('Connected draft');
              }
            }
          }
        } else if (srcNode && srcNode.nodeType !== 'embed' && srcNode.nodeType !== 'portal' && srcNode.nodeType !== 'htmx-embed' && srcNode.nodeType !== 'ai-convo') {
          // Released magnetic port drag on empty canvas (ignore tiny accidental clicks < 16px)
          var dragDist = Math.hypot(upWorld.x - drag.startX, upWorld.y - drag.startY);
          if (dragDist >= 16) {
            if (srcNode.storage === 'ephemeral') {
              // Directly spawn a connected child Ephemeral Draft at drop coordinates
              var mmMod = getMindmapMod();
              var childX = stateMod.snapToGrid(upWorld.x - 130);
              var childY = stateMod.snapToGrid(upWorld.y - 44);
              var childDraft = null;
              if (mmMod && typeof mmMod.createEphemeralNode === 'function') {
                childDraft = mmMod.createEphemeralNode(state, {
                  x: childX,
                  y: childY,
                  title: 'New Idea',
                  markdown: '',
                  nodeType: 'mindmap',
                  parentId: srcNode.id,
                  color: srcNode.color || 'slate',
                });
              } else {
                childDraft = {
                  id: 'eph_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6),
                  storage: 'ephemeral',
                  nodeType: 'mindmap',
                  title: 'New Idea',
                  uri: '',
                  x: childX,
                  y: childY,
                  markdown: '',
                  parentId: srcNode.id,
                  collapsed: false,
                  color: srcNode.color || 'slate',
                };
                state.nodes.push(childDraft);
              }
              if (childDraft) {
                if (childDraft.uri === undefined) childDraft.uri = '';
                srcNode.collapsed = false;
                state.edges.push({
                  id: 'mm_' + srcNode.id + '->' + childDraft.id,
                  source: srcNode.id,
                  target: childDraft.id,
                  edgeKind: 'mindmap-branch',
                  label: '',
                });
                clearMultiSelection();
                commitMutation('Added child branch');
                selectNode(childDraft.id);
                enterInlineEdit(childDraft.id, { focusTitle: true });
              }
            } else {
              // RDF card dragged onto empty canvas -> Connect & Create Node popover
              var ccPromoteMod = getPromoteMod();
              if (ccPromoteMod && typeof ccPromoteMod.openConnectCreatePopover === 'function') {
                ccPromoteMod.openConnectCreatePopover(state, srcNode, sx, sy, upWorld.x, upWorld.y, {
                  onNodeAndEdgeCreated: function (newNode, edgeObj, meta) {
                    if (newNode && !stateMod.findNode(state, newNode.id)) {
                      state.nodes.push(newNode);
                    }
                    if (edgeObj && !state.edges.some(function (e) { return e.id === edgeObj.id; })) {
                      state.edges.push(edgeObj);
                    }
                    clearMultiSelection();
                    var ccEventIri = meta && meta.eventIri ? meta.eventIri : null;
                    commitMutation(
                      'Created & connected: ' + (newNode && newNode.title ? newNode.title : 'node'),
                      ccEventIri ? { eventIri: ccEventIri } : undefined
                    );
                    if (newNode && newNode.id) {
                      selectNode(newNode.id);
                      if (looksLikeIri(newNode.id)) {
                        hydrateNodesMeta([newNode.id]);
                      }
                    }
                  },
                  onDraftAndEdgeCreated: function (draftNode, edgeObj) {
                    if (draftNode && !stateMod.findNode(state, draftNode.id)) {
                      state.nodes.push(draftNode);
                    }
                    if (edgeObj && !state.edges.some(function (e) { return e.id === edgeObj.id; })) {
                      state.edges.push(edgeObj);
                    }
                    clearMultiSelection();
                    commitMutation('Created connected draft');
                    if (draftNode && draftNode.id) {
                      selectNode(draftNode.id);
                      enterInlineEdit(draftNode.id, { focusTitle: true });
                    }
                  },
                });
              }
            }
          }
        }
        return;
      }

      // 2. Finish Multi-Select Marquee
      if (state.marquee) {
        state.marquee = null;
        if (state.marqueeEl) {
          state.marqueeEl.hidden = true;
          state.marqueeEl.setAttribute('hidden', '');
        }
        if (state.selectedNodeIds.size === 1) {
          var onlyId = Array.from(state.selectedNodeIds)[0];
          selectNode(onlyId);
        } else if (state.selectedNodeIds.size > 1) {
          var firstId = Array.from(state.selectedNodeIds)[0];
          state.selectedNodeId = firstId;
          setStatus('Selected ' + state.selectedNodeIds.size + ' cards');
        }
        return;
      }

      // 3. Finish Smart Frame Resize
      if (state.resizingFrameId) {
        state.resizingFrameId = null;
        commitMutation('Resized frame');
        return;
      }

      // 4. Finish Smart Frame Drag
      if (state.frameDragId) {
        var movedFrame = state.frameDragMoved;
        state.frameDragId = null;
        state.frameDragEnclosedNodes = null;
        state.frameDragEnclosedFrames = null;
        state.frameDragMoved = false;
        if (movedFrame) {
          edgesMod.cancelEdgeUpdate(state);
          edgesMod.renderEdges(state, deps);
          commitMutation('Moved frame');
        }
        return;
      }

      // 5. Finish Card Resize
      if (state.resizingNodeId) {
        var finishedResizeId = state.resizingNodeId;
        state.resizingNodeId = null;
        state.resizeHandleType = null;
        edgesMod.cancelEdgeUpdate(state);
        edgesMod.renderEdges(state, deps);
        if (stateMod.findNode(state, finishedResizeId)) {
          stateMod.pushHistory(state);
          updateHistoryButtons();
          if (viewportMod && typeof viewportMod.updateLodAndMinimap === 'function') {
            viewportMod.updateLodAndMinimap(state);
          }
          stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
        }
        return;
      }

      // 6. Finish Card Drag (Single or Multi-Select) + Drop into Push Frame
      if (state.nodeDragId) {
        var draggedId = state.nodeDragId;
        var draggedModel = stateMod.findNode(state, draggedId);
        var draggedEl = state.nodeElements.get(draggedId) || state.embedElements.get(draggedId);
        if (draggedEl) draggedEl.classList.remove('dragging');
        if (Array.isArray(state.multiDragInitialPositions)) {
          state.multiDragInitialPositions.forEach(function (p) {
            var el = state.nodeElements.get(p.id) || state.embedElements.get(p.id);
            if (el) el.classList.remove('dragging');
          });
        }
        state.nodeDragId = null;
        state.multiDragInitialPositions = null;
        state.nodeDragAltDup = false;
        var wasDuplicated = !!state.nodeDragDuplicated;
        state.nodeDragDuplicated = false;

        var craftModUp = getCraftMod();
        if (craftModUp && typeof craftModUp.clearGuides === 'function') {
          craftModUp.clearGuides(state);
        }

        var framesMod = getFramesMod();
        if (framesMod && typeof framesMod.highlightDropTarget === 'function' && state.framesLayer) {
          framesMod.highlightDropTarget(state, state.framesLayer, null, null);
        }
        state.activeDropTargetFrameId = null;

        if (state.nodeDragMoved) {
          if (draggedModel && draggedModel.parkedInFrameId) {
            if (framesMod && typeof framesMod.unparkCard === 'function') {
              framesMod.unparkCard(state, draggedModel.id, {});
            } else {
              delete draggedModel.parkedInFrameId;
            }
          }
          edgesMod.cancelEdgeUpdate(state);
          edgesMod.renderEdges(state, deps);
          if (wasDuplicated || (draggedModel && (draggedModel.x !== state.nodeDragInitialModelX || draggedModel.y !== state.nodeDragInitialModelY))) {
            stateMod.pushHistory(state);
            updateHistoryButtons();
            if (wasDuplicated) setStatus('Duplicated card(s)');
            if (viewportMod && typeof viewportMod.updateLodAndMinimap === 'function') {
              viewportMod.updateLodAndMinimap(state);
            }
            stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);

            // Drop-to-Assert / Drop-to-Promote Smart Frame execution (with Tentative border overlap check)
            if (framesMod && typeof framesMod.findDropTargetFrame === 'function' && typeof framesMod.handleDropIntoFrame === 'function') {
              var dw = draggedModel.width !== undefined ? draggedModel.width : (draggedEl && draggedEl.offsetWidth ? draggedEl.offsetWidth : 260);
              var dh = draggedModel.height !== undefined ? draggedModel.height : (draggedEl && draggedEl.offsetHeight ? draggedEl.offsetHeight : 140);
              var dropFrame = framesMod.findDropTargetFrame(state, draggedModel.x + dw / 2, draggedModel.y + dh / 2);
              var overlapHit = (!dropFrame && typeof framesMod.findBorderOverlapPushFrame === 'function')
                ? framesMod.findBorderOverlapPushFrame(state, draggedModel)
                : null;
              if (!dropFrame && overlapHit) dropFrame = overlapHit.frame;
              if (dropFrame && dropFrame.mode === 'push') {
                var overlapRel = typeof framesMod.classifyFrameOverlap === 'function'
                  ? framesMod.classifyFrameOverlap(state, dropFrame, draggedModel)
                  : 'inside';
                if (overlapRel === 'tentative') {
                  if (typeof framesMod.syncTentativeMembership === 'function') {
                    framesMod.syncTentativeMembership(state);
                  }
                  render();
                  setStatus('Tentative candidate (partially on frame border — drop fully inside or click Confirm Assert)');
                } else {
                  if (typeof framesMod.syncTentativeMembership === 'function') {
                    framesMod.syncTentativeMembership(state);
                  }
                  framesMod.handleDropIntoFrame(state, dropFrame, draggedModel, buildFrameCallbacks());
                }
              } else if (typeof framesMod.syncTentativeMembership === 'function') {
                framesMod.syncTentativeMembership(state);
                render();
              }
            }
          }
        }
        return;
      }

      if (state.isPanning) {
        state.isPanning = false;
        if (state.viewport) state.viewport.classList.remove('is-panning');
      }
    }

    function resolveWikilinkTarget(stOrTitle, anchorEl) {
      var st = (stOrTitle && typeof stOrTitle === 'object' && stOrTitle.resolvedWikiLinks) ? stOrTitle : state;
      var anchor = anchorEl || (stOrTitle && typeof stOrTitle === 'object' && typeof stOrTitle.getAttribute === 'function' ? stOrTitle : null);

      var href = anchor && anchor.getAttribute ? (anchor.getAttribute('href') || '') : '';
      var directIri = anchor && anchor.getAttribute ? (anchor.getAttribute('data-wikilink-iri') || '') : '';
      if (!directIri && looksLikeIri(href)) {
        directIri = href;
      }

      var title = '';
      if (anchor && anchor.getAttribute) {
        title = anchor.getAttribute('data-wikilink-title') || '';
        if (!title && href.indexOf('wikilink:') === 0) {
          try { title = decodeURIComponent(href.substring(9)); } catch (_) { title = href.substring(9); }
        }
        if (!title) {
          title = (anchor.textContent || '').trim();
        }
      } else if (typeof stOrTitle === 'string') {
        title = stOrTitle;
      }

      var trimmed = String(title || '').trim();
      var label = (anchor && anchor.textContent ? anchor.textContent.trim() : '') || trimmed || directIri;
      var key = trimmed.toLowerCase();

      if (directIri) {
        if (key && st.resolvedWikiLinks) {
          st.resolvedWikiLinks[key] = directIri;
        }
        return Promise.resolve({ iri: directIri, title: trimmed || label, label: label });
      }

      if (!trimmed) return Promise.resolve(null);

      var cachedIri = (st.wikiLinkTitleMap && st.wikiLinkTitleMap[key])
        || (st.resolvedWikiLinks && st.resolvedWikiLinks[key])
        || '';
      if (cachedIri) {
        if (anchor && anchor.setAttribute) anchor.setAttribute('data-wikilink-iri', cachedIri);
        return Promise.resolve({ iri: cachedIri, title: trimmed, label: label });
      }

      var fetcher = getApiFetch();
      var suggestUrl = '/api/objects/suggest?q=' + encodeURIComponent(trimmed) + '&limit=10';
      return Promise.resolve(fetcher(suggestUrl, { credentials: 'same-origin', silent: true }))
        .then(function (resp) { return resp && resp.ok ? resp.json() : []; })
        .catch(function () { return []; })
        .then(function (items) {
          if (Array.isArray(items) && items.length > 0) {
            for (var i = 0; i < items.length; i++) {
              var item = items[i];
              if (item && item.iri && String(item.title || '').trim().toLowerCase() === key) {
                st.resolvedWikiLinks[key] = item.iri;
                if (anchor && anchor.setAttribute) anchor.setAttribute('data-wikilink-iri', item.iri);
                var resolvedTitle = item.title || trimmed;
                return { iri: item.iri, title: resolvedTitle, label: resolvedTitle };
              }
            }
          }
          return Promise.resolve(fetcher('/api/canvas/resolve-wikilinks', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ titles: [trimmed] }),
            silent: true,
          }))
            .then(function (resp) { return resp && resp.ok ? resp.json() : null; })
            .catch(function () { return null; })
            .then(function (data) {
              var resolvedMap = data && data.resolved && typeof data.resolved === 'object' ? data.resolved : null;
              var iri = resolvedMap ? resolvedMap[trimmed] : null;
              if (!iri && resolvedMap) {
                var rKeys = Object.keys(resolvedMap);
                for (var rk = 0; rk < rKeys.length; rk++) {
                  if (rKeys[rk].toLowerCase() === key && resolvedMap[rKeys[rk]]) {
                    iri = resolvedMap[rKeys[rk]];
                    break;
                  }
                }
              }
              if (iri) {
                st.resolvedWikiLinks[key] = iri;
                if (anchor && anchor.setAttribute) anchor.setAttribute('data-wikilink-iri', iri);
                return { iri: iri, title: trimmed, label: label };
              }
              return null;
            });
        });
    }

    function openWikilinkAnchor(link) {
      var openTab = root.SemPKM && typeof root.SemPKM.openTab === 'function'
        ? root.SemPKM.openTab
        : null;
      var fallbackLabel = (link.textContent || '').trim() || link.getAttribute('data-wikilink-title') || '';
      if (link.classList && link.classList.contains('is-resolving')) return;

      var directIri = link.getAttribute('data-wikilink-iri') || '';
      var href = link.getAttribute('href') || '';
      if (!directIri && looksLikeIri(href)) directIri = href;
      if (directIri) {
        if (openTab) openTab(directIri, fallbackLabel || directIri);
        return;
      }

      if (link.classList) link.classList.add('is-resolving');
      resolveWikilinkTarget(state, link)
        .then(function (match) {
          if (link.classList) link.classList.remove('is-resolving');
          if (match && match.iri) {
            if (openTab) openTab(match.iri, match.title || match.label || fallbackLabel);
          } else if (fallbackLabel && root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast('Object not found: ' + fallbackLabel);
          }
        })
        .catch(function () {
          if (link.classList) link.classList.remove('is-resolving');
          if (fallbackLabel && root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast('Could not open wikilink: ' + fallbackLabel);
          }
        });
    }

    function expandWikilinkAnchor(link) {
      if (!link || (link.classList && link.classList.contains('is-resolving'))) return;

      var sourceEl = link.closest ? link.closest('.spatial-node') : null;
      var sourceNodeId = sourceEl && sourceEl.dataset ? sourceEl.dataset.nodeId : null;
      var sourceNode = sourceNodeId ? stateMod.findNode(state, sourceNodeId) : null;
      var fallbackTitle = link.getAttribute('data-wikilink-title') || (link.textContent || '').trim();

      if (link.classList) link.classList.add('is-resolving');

      resolveWikilinkTarget(state, link)
        .then(function (match) {
          if (link.classList) link.classList.remove('is-resolving');
          if (!state.mounted) return;
          if (!match || !match.iri) {
            if (fallbackTitle && root.SemPKM && typeof root.SemPKM.showToast === 'function') {
              root.SemPKM.showToast('Object not found: ' + fallbackTitle);
            }
            return;
          }

          var targetIri = stateMod.normalizeIri ? stateMod.normalizeIri(match.iri) : String(match.iri || '').trim();
          var targetTitle = match.title || match.label || fallbackTitle || targetIri;
          if (fallbackTitle) {
            state.resolvedWikiLinks[fallbackTitle.toLowerCase()] = targetIri;
          }
          if (targetTitle) {
            state.resolvedWikiLinks[targetTitle.toLowerCase()] = targetIri;
          }
          link.setAttribute('data-wikilink-iri', targetIri);

          // Helper to guarantee a persisted wikilink edge exists (renders from
          // anchor dot when visible, or card edge when source card is collapsed/flipped)
          function ensureWikilinkEdge(resolvedTargetId) {
            var tgt = resolvedTargetId || targetIri;
            if (!sourceNodeId || sourceNodeId === tgt) return false;
            var wikiEdgeId = 'wikilink|' + sourceNodeId + '|' + tgt;
            for (var ei = 0; ei < state.edges.length; ei++) {
              if (state.edges[ei].id === wikiEdgeId) return false;
            }
            state.edges.push({
              id: wikiEdgeId,
              source: sourceNodeId,
              target: tgt,
              label: targetTitle,
              wikilink: true,
            });
            return true;
          }

          var existingTarget = stateMod.findNodeByIri
            ? stateMod.findNodeByIri(state, targetIri)
            : stateMod.findNode(state, targetIri);
          if (existingTarget) {
            var edgeAdded = ensureWikilinkEdge(existingTarget.id);
            if (edgeAdded) {
              stateMod.pushHistory(state);
              stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
            }
            render();
            selectNode(existingTarget.id);
            pulseExistingNode(existingTarget.id);
            setStatus('Focused linked card: ' + existingTarget.title);
            return;
          }

          // Place to the right of source card, snapped to 24px grid, nudging downward
          // by 120px increments if another node already occupies that spot.
          var sourceWidth = (sourceEl && sourceEl.offsetWidth)
            ? sourceEl.offsetWidth
            : ((sourceNode && sourceNode.width) ? sourceNode.width : 260);
          var baseX = sourceNode ? sourceNode.x : 0;
          var baseY = sourceNode ? sourceNode.y : 0;
          var targetX = stateMod.snapToGrid(baseX + sourceWidth + 96);
          var targetY = stateMod.snapToGrid(baseY);

          for (var attempt = 0; attempt < 24; attempt++) {
            var occupied = false;
            for (var ni = 0; ni < state.nodes.length; ni++) {
              var other = state.nodes[ni];
              if (Math.abs(other.x - targetX) < 180 && Math.abs(other.y - targetY) < 96) {
                occupied = true;
                break;
              }
            }
            if (!occupied) break;
            targetY = stateMod.snapToGrid(targetY + 120);
          }

          state.nodes.push({
            id: targetIri,
            title: targetTitle,
            uri: targetIri,
            x: targetX,
            y: targetY,
            markdown: '',
            collapsed: false,
          });
          ensureWikilinkEdge();

          commitMutation('Expanded wikilink: ' + targetTitle);
          selectNode(targetIri);
          fetchNodeBody(targetIri);
          hydrateNodesMeta([targetIri]);
          fetchBulkEdges({ mergeHistory: true });
        })
        .catch(function () {
          if (link.classList) link.classList.remove('is-resolving');
          if (fallbackTitle && root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast('Could not expand wikilink: ' + fallbackTitle);
          }
        });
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
        event.preventDefault();
        event.stopPropagation();
        notifyActive();
        var dNodeEl = deleteBtn.closest('.spatial-node');
        if (dNodeEl && dNodeEl.dataset.nodeId) {
          removeNode(dNodeEl.dataset.nodeId);
        }
        return;
      }

      var editBtn = target.closest('.spatial-node-edit');
      if (editBtn) {
        event.preventDefault();
        event.stopPropagation();
        var edNodeEl = editBtn.closest('.spatial-node');
        if (edNodeEl && edNodeEl.dataset.nodeId) {
          if (state.editingNodeId === edNodeEl.dataset.nodeId) {
            cancelInlineEdit(edNodeEl.dataset.nodeId);
          } else {
            enterInlineEdit(edNodeEl.dataset.nodeId);
          }
        }
        return;
      }

      var saveEditBtn = target.closest('.spatial-node-editor-save');
      if (saveEditBtn) {
        event.preventDefault();
        event.stopPropagation();
        var sNodeEl = saveEditBtn.closest('.spatial-node');
        if (sNodeEl && sNodeEl.dataset.nodeId) {
          saveInlineEdit(sNodeEl.dataset.nodeId);
        }
        return;
      }

      var cancelEditBtn = target.closest('.spatial-node-editor-cancel');
      if (cancelEditBtn) {
        event.preventDefault();
        event.stopPropagation();
        var ceNodeEl = cancelEditBtn.closest('.spatial-node');
        if (ceNodeEl && ceNodeEl.dataset.nodeId) {
          cancelInlineEdit(ceNodeEl.dataset.nodeId);
        }
        return;
      }

      var wlOption = target.closest('.spatial-wikilink-item');
      if (wlOption) {
        event.preventDefault();
        event.stopPropagation();
        var optIdx = parseInt(wlOption.getAttribute('data-wikilink-index'), 10);
        if (!isNaN(optIdx)) acceptWikilinkSuggestion(optIdx);
        return;
      }

      var branchBtn = target.closest('.spatial-branch-toggle');
      if (branchBtn) {
        event.preventDefault();
        event.stopPropagation();
        var brNodeEl = branchBtn.closest('.spatial-node');
        if (brNodeEl && brNodeEl.dataset.nodeId) {
          toggleBranchCollapse(brNodeEl.dataset.nodeId);
        }
        return;
      }

      var tentConfirmBtn = target.closest('[data-action="confirm-tentative-assert"]');
      if (tentConfirmBtn) {
        event.preventDefault();
        event.stopPropagation();
        var tcNodeEl = tentConfirmBtn.closest('.spatial-node');
        var tcNodeId = tentConfirmBtn.getAttribute('data-node-id') || (tcNodeEl && tcNodeEl.dataset.nodeId);
        var fModTc = getFormalizeMod();
        if (tcNodeId && fModTc && typeof fModTc.confirmTentativeAssert === 'function') {
          fModTc.confirmTentativeAssert(state, tcNodeId, buildFormalizeCtx());
        }
        return;
      }

      var trailBadgeBtn = target.closest('[data-play-trail-id]');
      if (trailBadgeBtn) {
        event.preventDefault();
        event.stopPropagation();
        var tId = trailBadgeBtn.getAttribute('data-play-trail-id');
        var sIdx = parseInt(trailBadgeBtn.getAttribute('data-play-stop-idx') || '0', 10);
        var fModTr = getFormalizeMod();
        if (tId && fModTr && typeof fModTr.playTrail === 'function') {
          fModTr.playTrail(state, tId, isNaN(sIdx) ? 0 : sIdx, buildFormalizeCtx());
        }
        return;
      }

      var ghostKeepBtn = target.closest('[data-action="keep-ghosted-card"]');
      if (ghostKeepBtn) {
        event.preventDefault();
        event.stopPropagation();
        var keepId = ghostKeepBtn.getAttribute('data-node-id');
        var fmKeep = getFramesMod();
        if (fmKeep && typeof fmKeep.keepGhostedCard === 'function') {
          fmKeep.keepGhostedCard(state, keepId, buildFrameCallbacks());
        }
        return;
      }

      var ghostDismissBtn = target.closest('[data-action="dismiss-ghosted-card"]');
      if (ghostDismissBtn) {
        event.preventDefault();
        event.stopPropagation();
        var disId = ghostDismissBtn.getAttribute('data-node-id');
        var fmDis = getFramesMod();
        if (fmDis && typeof fmDis.dismissGhostedCard === 'function') {
          fmDis.dismissGhostedCard(state, disId, buildFrameCallbacks());
        }
        return;
      }

      var jumpSrcBtn = target.closest('[data-action="jump-source-pointer"]');
      if (jumpSrcBtn) {
        event.preventDefault();
        event.stopPropagation();
        var jNodeId = jumpSrcBtn.getAttribute('data-node-id');
        var jNode = jNodeId ? stateMod.findNode(state, jNodeId) : null;
        var saModJump = getSourcesAiMod();
        if (jNode && saModJump && typeof saModJump.jumpToSourcePointer === 'function') {
          saModJump.jumpToSourcePointer(state, jNode);
        }
        return;
      }

      var acceptAiBtn = target.closest('[data-action="accept-tentative-ai"]');
      if (acceptAiBtn) {
        event.preventDefault();
        event.stopPropagation();
        var accId = acceptAiBtn.getAttribute('data-node-id');
        var saModAcc = getSourcesAiMod();
        if (accId && saModAcc && typeof saModAcc.acceptTentativeBatch === 'function') {
          saModAcc.acceptTentativeBatch(state, accId, buildSourcesAiCtx());
        }
        return;
      }

      var dismissAiBtn = target.closest('[data-action="dismiss-tentative-ai"]');
      if (dismissAiBtn) {
        event.preventDefault();
        event.stopPropagation();
        var disAiId = dismissAiBtn.getAttribute('data-node-id');
        var saModDis = getSourcesAiMod();
        if (disAiId && saModDis && typeof saModDis.dismissTentativeBatch === 'function') {
          saModDis.dismissTentativeBatch(state, disAiId, buildSourcesAiCtx());
        }
        return;
      }

      var unparkBtn = target.closest('[data-action="unpark-card"]');
      if (unparkBtn) {
        event.preventDefault();
        event.stopPropagation();
        var upId = unparkBtn.getAttribute('data-node-id');
        var fmUp = getFramesMod();
        if (fmUp && typeof fmUp.unparkCard === 'function') {
          fmUp.unparkCard(state, upId, buildFrameCallbacks());
        }
        return;
      }

      var promoteBtn = target.closest('.spatial-node-promote, .spatial-node-promote-cta');
      if (promoteBtn) {
        event.preventDefault();
        event.stopPropagation();
        var prNodeEl = promoteBtn.closest('.spatial-node');
        var prModel = prNodeEl ? stateMod.findNode(state, prNodeEl.dataset.nodeId) : null;
        if (prModel) openPromoteForNode(prModel, null, promoteBtn);
        return;
      }

      var demoteBtn = target.closest('.spatial-node-demote');
      if (demoteBtn) {
        event.preventDefault();
        event.stopPropagation();
        var dmNodeEl = demoteBtn.closest('.spatial-node');
        var dmModel = dmNodeEl ? stateMod.findNode(state, dmNodeEl.dataset.nodeId) : null;
        if (dmModel) openDemoteForNode(dmModel, demoteBtn);
        return;
      }

      var facetExpandBtn = target.closest('.spatial-node-expand-facets');
      if (facetExpandBtn) {
        event.preventDefault();
        event.stopPropagation();
        var feNodeEl = facetExpandBtn.closest('.spatial-node');
        var feModel = feNodeEl ? stateMod.findNode(state, feNodeEl.dataset.nodeId) : null;
        if (feModel) openFacetedExpandForNode(feModel, facetExpandBtn);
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

      var htmxRefreshBtn = target.closest('.spatial-htmx-refresh');
      if (htmxRefreshBtn) {
        event.preventDefault();
        event.stopPropagation();
        var hrNodeEl = htmxRefreshBtn.closest('.spatial-node');
        var hrModel = hrNodeEl ? stateMod.findNode(state, hrNodeEl.dataset.nodeId) : null;
        if (hrModel) {
          hrModel._htmxRefreshSeq = (hrModel._htmxRefreshSeq || 0) + 1;
          hrNodeEl._renderedHtmxSig = '';
          render();
          setStatus('Refreshed live block');
        }
        return;
      }

      // Clicking .spatial-node-title opens the object tab for RDF cards, or edits title for ephemeral drafts
      var titleEl = target.closest('.spatial-node-title');
      if (titleEl && !state.nodeDragMoved) {
        var tNodeEl = titleEl.closest('.spatial-node');
        var tModel = tNodeEl ? stateMod.findNode(state, tNodeEl.dataset.nodeId) : null;
        if (tModel && (tModel.nodeType === 'ai-convo' || tModel.nodeType === 'portal' || tModel.nodeType === 'htmx-embed')) {
          return;
        }
        if (tModel && tModel.storage === 'ephemeral') {
          enterInlineEdit(tModel.id, { focusTitle: true });
          return;
        }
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
            var rawIri = data && data.resolved ? data.resolved[ghostTitle] : null;
            var iri = rawIri && (stateMod.normalizeIri ? stateMod.normalizeIri(rawIri) : String(rawIri).trim());
            if (!iri) {
              if (root.SemPKM && root.SemPKM.showToast) root.SemPKM.showToast('Object not found: ' + ghostTitle);
              return;
            }
            var existingGhostTarget = stateMod.findNodeByIri
              ? stateMod.findNodeByIri(state, iri)
              : stateMod.findNode(state, iri);
            if (existingGhostTarget) {
              pulseExistingNode(existingGhostTarget.id);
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
        var href = link.getAttribute('href') || '';
        var isWikilink = (link.classList && link.classList.contains('sempkm-wikilink'))
          || href.indexOf('wikilink:') === 0
          || !!link.getAttribute('data-wikilink-iri')
          || !!link.getAttribute('data-wikilink-title');

        if (isWikilink) {
          event.preventDefault();
          event.stopPropagation();
          if (event.altKey) {
            expandWikilinkAnchor(link);
          } else {
            openWikilinkAnchor(link);
          }
          return;
        }

        // Direct RDF URN or canvas-node IRI link inside markdown opens in a tab
        if (href && (href.indexOf('urn:') === 0 || stateMod.findNode(state, href))) {
          event.preventDefault();
          event.stopPropagation();
          if (root.SemPKM && typeof root.SemPKM.openTab === 'function') {
            var linkLabel = (link.textContent || '').trim() || href;
            root.SemPKM.openTab(href, linkLabel);
          }
          return;
        }

        // Standard external/internal Markdown link: allow native browser click &
        // Ctrl/Cmd+click navigation without entering inline Markdown edit mode!
        return;
      }

      // Clean click on .spatial-node-body (not after drag >4px, not on <a>/checkbox/editor) enters inline Markdown edit mode
      var bodyEl = target.closest('.spatial-node-body');
      if (bodyEl && !state.nodeDragMoved) {
        if (
          target.closest('.spatial-node-editor-wrap') ||
          target.closest('a') ||
          target.closest('input') ||
          target.closest('button')
        ) {
          return;
        }
        // Ignore if user dragged to highlight text inside the markdown body
        if (typeof root.getSelection === 'function') {
          try {
            var sel = root.getSelection();
            if (sel && String(sel).trim().length > 0) return;
          } catch (_) {}
        }
        var bNodeEl = bodyEl.closest('.spatial-node');
        var bModel = bNodeEl ? stateMod.findNode(state, bNodeEl.dataset.nodeId) : null;
        if (bModel && bModel.nodeType !== 'embed' && !bModel.showProperties && !bModel.collapsed) {
          enterInlineEdit(bModel.id);
        }
      }
    }

    function onLayerInput(event) {
      var input = event.target;
      if (!input || !input.classList) return;
      if (input.classList.contains('spatial-node-editor')) {
        var edNodeEl = input.closest('.spatial-node');
        if (edNodeEl && edNodeEl.dataset.nodeId) {
          handleEditorWikilinkTrigger(input, edNodeEl.dataset.nodeId);
        }
        return;
      }
      if (!input.classList.contains('spatial-node-margin-input')) return;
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

    function onLayerKeyDown(event) {
      var target = event.target;
      if (!target || !target.classList) return;
      if (target.classList.contains('spatial-node-title-editor')) {
        var teNodeEl = target.closest('.spatial-node');
        var teNodeId = teNodeEl ? teNodeEl.dataset.nodeId : state.editingNodeId;
        var teModel = teNodeId ? stateMod.findNode(state, teNodeId) : null;
        var isMindmapCapable = !!(teModel && teModel.storage === 'ephemeral'
          && teModel.nodeType !== 'ai-convo'
          && teModel.nodeType !== 'portal'
          && teModel.nodeType !== 'htmx-embed');
        if ((event.metaKey || event.ctrlKey) && (event.key === 'Enter' || event.key === 's' || event.key === 'S')) {
          event.preventDefault();
          event.stopPropagation();
          saveInlineEdit(teNodeId);
          return;
        }
        if (event.key === 'Tab' && !event.ctrlKey && !event.metaKey && !event.altKey) {
          event.preventDefault();
          event.stopPropagation();
          if (isMindmapCapable && !event.shiftKey) {
            saveInlineEdit(teNodeId);
            spawnChildForNode(teModel);
          } else {
            var tabBodyTa = teNodeEl ? teNodeEl.querySelector('.spatial-node-editor') : null;
            if (tabBodyTa && typeof tabBodyTa.focus === 'function') {
              try { tabBodyTa.focus(); } catch (_) {}
            }
          }
          return;
        }
        if (event.key === 'Enter') {
          event.preventDefault();
          event.stopPropagation();
          if (event.shiftKey || !isMindmapCapable) {
            var bodyTa = teNodeEl ? teNodeEl.querySelector('.spatial-node-editor') : null;
            if (bodyTa && typeof bodyTa.focus === 'function') {
              try { bodyTa.focus(); } catch (_) {}
            }
            return;
          }
          saveInlineEdit(teNodeId);
          spawnSiblingForNode(teModel);
          return;
        }
        if (event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          cancelInlineEdit(teNodeId);
          return;
        }
        event.stopPropagation();
        return;
      }
      if (!target.classList.contains('spatial-node-editor')) return;
      var edNodeEl = target.closest('.spatial-node');
      var edNodeId = edNodeEl ? edNodeEl.dataset.nodeId : state.editingNodeId;
      var key = event.key;

      if (wlState.open) {
        if (key === 'ArrowDown') {
          event.preventDefault();
          event.stopPropagation();
          if (wlState.items.length > 0) {
            wlState.activeIndex = (wlState.activeIndex + 1) % wlState.items.length;
            updateWikilinkActiveItem();
          }
          return;
        }
        if (key === 'ArrowUp') {
          event.preventDefault();
          event.stopPropagation();
          if (wlState.items.length > 0) {
            wlState.activeIndex = (wlState.activeIndex - 1 + wlState.items.length) % wlState.items.length;
            updateWikilinkActiveItem();
          }
          return;
        }
        if (key === 'Enter' || key === 'Tab') {
          if (wlState.items.length > 0) {
            event.preventDefault();
            event.stopPropagation();
            acceptWikilinkSuggestion(wlState.activeIndex);
            return;
          }
          closeWikilinkDropdown();
        }
        if (key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          closeWikilinkDropdown();
          return;
        }
      }

      if (key === 'Tab' && !event.ctrlKey && !event.metaKey && !event.altKey) {
        var edModel = edNodeId ? stateMod.findNode(state, edNodeId) : null;
        var edMindmapCapable = !!(edModel && edModel.storage === 'ephemeral'
          && edModel.nodeType !== 'ai-convo'
          && edModel.nodeType !== 'portal'
          && edModel.nodeType !== 'htmx-embed');
        event.preventDefault();
        event.stopPropagation();
        if (edMindmapCapable && !event.shiftKey && !(target.value || '').trim()) {
          saveInlineEdit(edNodeId);
          spawnChildForNode(edModel);
        } else if (typeof target.selectionStart === 'number' && typeof target.selectionEnd === 'number') {
          var sPos = target.selectionStart;
          var ePos = target.selectionEnd;
          target.value = target.value.slice(0, sPos) + '  ' + target.value.slice(ePos);
          target.selectionStart = target.selectionEnd = sPos + 2;
        }
        return;
      }

      if ((event.metaKey || event.ctrlKey) && (key === 'Enter' || key === 's' || key === 'S')) {
        event.preventDefault();
        event.stopPropagation();
        saveInlineEdit(edNodeId);
        return;
      }
      if (key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        cancelInlineEdit(edNodeId);
        return;
      }
      // Keep canvas/workspace hotkeys from firing while editing Markdown
      event.stopPropagation();
    }

    function onLayerKeyUp(event) {
      var target = event.target;
      if (!target || !target.classList || !target.classList.contains('spatial-node-editor')) return;
      if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') {
        var edNodeEl = target.closest('.spatial-node');
        if (edNodeEl && edNodeEl.dataset.nodeId) {
          handleEditorWikilinkTrigger(target, edNodeEl.dataset.nodeId);
        }
      }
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
        event.preventDefault();
        event.stopPropagation();
        notifyActive();
        var nodeEl = deleteBtn.closest('.spatial-node');
        if (nodeEl && nodeEl.dataset.nodeId) {
          removeNode(nodeEl.dataset.nodeId);
        }
      }
    }

    // ── Keyboard Navigation (Preserves E2E RDF Tab/Enter + Adds F & Undo/Redo) ──

    function onKeyDown(event) {
      var activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      if (isEditableElement(activeEl) || isEditableElement(event.target)) return;
      if (activeEl && activeEl.closest && activeEl.closest('.dv-tabs-container')) return;
      if (!state.mounted || !state.viewport || !state.visible) return;
      // Only handle keyboard shortcuts for the active focused canvas instance
      if (deps.getActiveInstance && deps.getActiveInstance() !== instance) return;

      var key = event.key;
      var mod = event.ctrlKey || event.metaKey;
      var craftMod = getCraftMod();

      // Presentation Trail Player keyboard navigation
      if (state.activeTrailId && !mod && !event.altKey) {
        var fModKey = getFormalizeMod();
        if (fModKey) {
          if (key === 'ArrowRight' || key === 'ArrowDown' || key === ' ') {
            event.preventDefault();
            fModKey.stepTrail(state, 1, buildFormalizeCtx());
            return;
          }
          if (key === 'ArrowLeft' || key === 'ArrowUp') {
            event.preventDefault();
            fModKey.stepTrail(state, -1, buildFormalizeCtx());
            return;
          }
          if (key === 'Escape') {
            event.preventDefault();
            fModKey.stopTrailPlayer(state, buildFormalizeCtx());
            return;
          }
        }
      }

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

      // Ctrl+A / Cmd+A — select all cards
      if ((key === 'a' || key === 'A') && mod && !event.altKey) {
        if (craftMod && typeof craftMod.selectAllNodes === 'function') {
          event.preventDefault();
          craftMod.selectAllNodes(state, buildCraftCtx());
          return;
        }
      }

      // Ctrl+C / Cmd+C — copy selected cards
      if ((key === 'c' || key === 'C') && mod && !event.altKey) {
        if (craftMod && typeof craftMod.copySelection === 'function') {
          event.preventDefault();
          craftMod.copySelection(state, stateMod, buildCraftCtx());
          return;
        }
      }

      // Ctrl+X / Cmd+X — cut selected cards
      if ((key === 'x' || key === 'X') && mod && !event.altKey) {
        if (craftMod && typeof craftMod.cutSelection === 'function') {
          event.preventDefault();
          craftMod.cutSelection(state, stateMod, buildCraftCtx());
          return;
        }
      }

      // Ctrl+V / Cmd+V — paste fallback (native paste event handles browser clipboard first)
      if ((key === 'v' || key === 'V') && mod && !event.altKey) {
        if (craftMod && typeof craftMod.pasteFromClipboard === 'function') {
          if (state._pendingPasteTimer) {
            clearTimeout(state._pendingPasteTimer);
          }
          state._pendingPasteTimer = setTimeout(function () {
            state._pendingPasteTimer = null;
            if (Date.now() - (state._lastPasteEventAt || 0) < 120) return;
            var wp = { x: 0, y: 0 };
            if (state.viewport && typeof state.lastPointerClientX === 'number' && typeof state.lastPointerClientY === 'number') {
              wp = viewportMod.screenToWorld(state, state.lastPointerClientX, state.lastPointerClientY);
            } else if (state.viewport) {
              var rect = state.viewport.getBoundingClientRect ? state.viewport.getBoundingClientRect() : null;
              if (rect) {
                wp = viewportMod.screenToWorld(state, rect.left + rect.width / 2, rect.top + rect.height / 2);
              }
            }
            craftMod.pasteFromClipboard(state, stateMod, buildCraftCtx(), { worldPos: wp });
          }, 25);
          return;
        }
      }

      // Ctrl+D / Cmd+D — duplicate selection
      if ((key === 'd' || key === 'D') && mod && !event.altKey) {
        if (craftMod && typeof craftMod.duplicateSelection === 'function') {
          event.preventDefault();
          craftMod.duplicateSelection(state, stateMod, buildCraftCtx());
          return;
        }
      }

      // Ctrl+F / Cmd+F — in-canvas Find bar
      if ((key === 'f' || key === 'F') && mod && !event.altKey) {
        if (craftMod && typeof craftMod.openFindBar === 'function') {
          event.preventDefault();
          craftMod.openFindBar(state, stateMod, buildCraftCtx());
          return;
        }
      }

      // Ctrl+G / Cmd+G — group selection (Ctrl+Shift+G ungroups)
      if ((key === 'g' || key === 'G') && mod && !event.altKey) {
        if (craftMod) {
          event.preventDefault();
          if (event.shiftKey && typeof craftMod.ungroupSelection === 'function') {
            craftMod.ungroupSelection(state, stateMod, buildCraftCtx());
          } else if (typeof craftMod.groupSelection === 'function') {
            craftMod.groupSelection(state, stateMod, buildCraftCtx());
          }
          return;
        }
      }

      // `/` quick-insert Slash Palette (outside inputs/editors)
      if (key === '/' && !mod && !event.altKey) {
        event.preventDefault();
        openSlashPaletteAt(state.lastPointerClientX, state.lastPointerClientY);
        return;
      }

      // Scoped Tab shortcut:
      // - Ephemeral Draft selected (without Shift): spawn child mind-map branch
      // - RDF node selected or no selection or Shift+Tab: cycle selection (100% E2E-safe!)
      if (key === 'Tab') {
        event.preventDefault();
        var tabNode = state.selectedNodeId ? stateMod.findNode(state, state.selectedNodeId) : null;
        if (tabNode && tabNode.storage === 'ephemeral' && tabNode.nodeType !== 'ai-convo' && tabNode.nodeType !== 'portal' && tabNode.nodeType !== 'htmx-embed' && !event.shiftKey) {
          spawnChildForNode(tabNode);
          return;
        }
        cycleSelection(event.shiftKey ? -1 : 1);
        return;
      }

      if (key === 'Escape') {
        dismissActiveCanvasPopover();
        if (craftMod && typeof craftMod.closeFindBar === 'function' && state.findOpen) {
          craftMod.closeFindBar(state);
        }
        clearEdgeSelection();
        clearMultiSelection();
        if (state.selectedNodeId) selectNode(null);
        return;
      }

      // Edge Delete / Backspace when edge(s) are selected and no card is selected
      var hasMultiSelected = !!(state.selectedNodeIds && state.selectedNodeIds.size > 0);
      if (!state.selectedNodeId && !hasMultiSelected) {
        if ((key === 'Delete' || key === 'Backspace') && state.selectedEdgeIds && state.selectedEdgeIds.size > 0) {
          event.preventDefault();
          var firstEdgeId = null;
          state.selectedEdgeIds.forEach(function (eid) { if (!firstEdgeId) firstEdgeId = eid; });
          var selEdge = firstEdgeId ? findEdgeById(firstEdgeId) : null;
          if (selEdge && craftMod && typeof craftMod.openEdgeDeletePopover === 'function') {
            var anchor = null;
            if (state.viewport && typeof state.viewport.getBoundingClientRect === 'function') {
              var vr = state.viewport.getBoundingClientRect();
              anchor = { clientX: vr.left + vr.width / 2, clientY: vr.top + vr.height / 2 };
            }
            craftMod.openEdgeDeletePopover(state, stateMod, selEdge, anchor, buildCraftCtx());
          }
        }
        return;
      }
      var node = state.selectedNodeId ? stateMod.findNode(state, state.selectedNodeId) : null;
      if (!node && !hasMultiSelected) return;

      // F hotkey — 3D card flip
      if ((key === 'f' || key === 'F') && !mod && !event.altKey) {
        if (state.selectedNodeId) {
          event.preventDefault();
          flipNode(state.selectedNodeId);
        }
        return;
      }

      var nudgeStep = event.altKey ? 1 : (event.shiftKey ? stateMod.GRID * 5 : stateMod.GRID);
      function nudgeSelectedCards(dx, dy) {
        var targetIds = new Set();
        if (state.selectedNodeIds && state.selectedNodeIds.size > 0) {
          state.selectedNodeIds.forEach(function (sid) { targetIds.add(sid); });
        }
        if (state.selectedNodeId) {
          targetIds.add(state.selectedNodeId);
        }
        var moved = false;
        targetIds.forEach(function (sid) {
          var targetNode = stateMod.findNode(state, sid);
          if (!targetNode || targetNode.locked) return;
          targetNode.x += dx;
          targetNode.y += dy;
          nodesMod.updateNodePositionFast(state, targetNode.id, targetNode.x, targetNode.y);
          if (typeof edgesMod.updateIncidentEdgesFast === 'function') {
            edgesMod.updateIncidentEdgesFast(state, targetNode.id, deps);
          }
          moved = true;
        });
        if (!moved) return;
        if (typeof edgesMod.updateIncidentEdgesFast !== 'function') {
          edgesMod.renderEdges(state, deps);
        }
        stateMod.pushHistory(state);
        updateHistoryButtons();
        stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
      }

      switch (key) {
        case 'ArrowUp':
          event.preventDefault();
          nudgeSelectedCards(0, -nudgeStep);
          break;
        case 'ArrowDown':
          event.preventDefault();
          nudgeSelectedCards(0, nudgeStep);
          break;
        case 'ArrowLeft':
          event.preventDefault();
          nudgeSelectedCards(-nudgeStep, 0);
          break;
        case 'ArrowRight':
          event.preventDefault();
          nudgeSelectedCards(nudgeStep, 0);
          break;
        case 'Delete':
        case 'Backspace':
          event.preventDefault();
          if (state.selectedNodeIds && state.selectedNodeIds.size > 1) {
            var removeSet = new Set(state.selectedNodeIds);
            state.nodes = state.nodes.filter(function (n) { return !removeSet.has(n.id); });
            state.edges = state.edges.filter(function (e) { return !removeSet.has(e.source) && !removeSet.has(e.target); });
            state.selectedNodeIds.clear();
            state.selectedNodeId = null;
            commitMutation('Removed ' + removeSet.size + ' cards');
            syncWorkspaceSelection(null);
            break;
          }
          var sorted = stateMod.nodesSpatialOrder(state);
          var removedIdx = -1;
          for (var i = 0; i < sorted.length; i++) {
            if (sorted[i].id === state.selectedNodeId) { removedIdx = i; break; }
          }
          removeNode(state.selectedNodeId, { skipSelectionSync: true });
          if (state.nodes.length > 0) {
            var remaining = stateMod.nodesSpatialOrder(state);
            var nextIdx = Math.min(removedIdx, remaining.length - 1);
            if (nextIdx < 0) nextIdx = 0;
            selectNode(remaining[nextIdx].id);
          } else {
            syncWorkspaceSelection(null);
          }
          break;
        case 'Enter':
          event.preventDefault();
          // Scoped Enter shortcut:
          // - Ephemeral Draft selected: spawn sibling mind-map node
          // - RDF node selected: expand 1-hop neighbors (100% E2E-safe!)
          if (node.nodeType === 'ai-convo' || node.nodeType === 'portal' || node.nodeType === 'htmx-embed') {
            break;
          }
          if (node.storage === 'ephemeral') {
            spawnSiblingForNode(node);
          } else {
            toggleExpand(state.selectedNodeId);
          }
          break;
      }
    }

    // ── Undo / Redo ───────────────────────────────────────────────────

    function applyHistorySnapshot(snap) {
      if (!snap) return;
      closeWikilinkDropdown();
      state.editingNodeId = null;
      stateMod.normalizeDocument(state, snap);
      if (state.selectedNodeId && !stateMod.findNode(state, state.selectedNodeId)) {
        state.selectedNodeId = null;
        syncWorkspaceSelection(null);
      }
      render();
      stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
    }

    function revertBackendEvent(eventIri) {
      if (!eventIri) return Promise.resolve(null);
      if (!state.undoneEventIris) state.undoneEventIris = new Set();
      if (state.undoneEventIris.has(eventIri)) return Promise.resolve(null);
      state.undoneEventIris.add(eventIri);

      var undoPromise;
      if (root.SemPKM && typeof root.SemPKM.undoEvent === 'function') {
        undoPromise = root.SemPKM.undoEvent(eventIri, { silent: true });
      } else {
        var url = '/browser/events/' + encodeURIComponent(eventIri) + '/undo';
        undoPromise = getApiFetch()(url, {
          method: 'POST',
          credentials: 'same-origin',
          silent: true,
        }).then(function (resp) {
          if (!resp || !resp.ok) {
            throw new Error('Undo failed (' + (resp ? resp.status : 'network') + ')');
          }
          return resp.json ? resp.json().catch(function () { return { status: 'ok' }; }) : { status: 'ok' };
        });
      }

      return Promise.resolve(undoPromise)
        .then(function (payload) {
          if (state.mounted) {
            setStatus('Undone (reverted in Event Log)');
          }
          if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast('Undone in Event Log', { type: 'info', duration: 3000 });
          }
          if (root.SemPKM && typeof root.SemPKM.sempkmRefreshEventLog === 'function') {
            try { root.SemPKM.sempkmRefreshEventLog(); } catch (_) {}
          }
          if (root.SemPKM && typeof root.SemPKM.refreshNavTree === 'function') {
            try { root.SemPKM.refreshNavTree(); } catch (_) {}
          }
          return payload;
        })
        .catch(function (err) {
          state.undoneEventIris.delete(eventIri);
          if (state.mounted) {
            setStatus('Failed to undo in Event Log', true);
          }
          if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast('Could not undo in Event Log: ' + (err && err.message ? err.message : 'error'), { type: 'error', duration: 5000 });
          }
          return null;
        });
    }

    function onBackendEventUndone(evt) {
      if (!state.mounted || !evt || !evt.detail || !evt.detail.event_iri) return;
      var eventIri = evt.detail.event_iri;
      if (!state.undoneEventIris) state.undoneEventIris = new Set();
      if (state.undoneEventIris.has(eventIri)) return;
      state.undoneEventIris.add(eventIri);

      // If the undone event matches the top of the canvas undo stack, pop cleanly
      var topMeta = stateMod.peekUndoMeta ? stateMod.peekUndoMeta(state) : null;
      if (topMeta && topMeta.eventIri === eventIri) {
        var prev = stateMod.undo(state);
        if (prev) {
          applyHistorySnapshot(prev);
          setStatus('Undone (reverted in Event Log)');
          return;
        }
      }

      // Otherwise strip any transient edges/nodes tagged with this eventIri
      var beforeNodes = state.nodes.length;
      var beforeEdges = state.edges.length;
      var removedNodeIds = {};
      state.nodes = state.nodes.filter(function (n) {
        if (n && n.createdEventIri === eventIri) {
          removedNodeIds[n.id] = true;
          return false;
        }
        return true;
      });
      state.edges = state.edges.filter(function (e) {
        if (e && e.createdEventIri === eventIri) return false;
        if (removedNodeIds[e.source] || removedNodeIds[e.target]) return false;
        return true;
      });
      if (state.nodes.length !== beforeNodes || state.edges.length !== beforeEdges) {
        if (state.selectedNodeId && removedNodeIds[state.selectedNodeId]) {
          state.selectedNodeId = null;
          syncWorkspaceSelection(null);
        }
        render();
        stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
        setStatus('Undone (reverted in Event Log)');
      }
    }

    function undo() {
      var topMeta = stateMod.peekUndoMeta ? stateMod.peekUndoMeta(state) : null;
      var prev = stateMod.undo(state);
      if (!prev) return false;
      applyHistorySnapshot(prev);
      setStatus('Undone');
      if (topMeta && topMeta.eventIri) {
        revertBackendEvent(topMeta.eventIri);
      }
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

    function importState(doc, opts) {
      if (!(opts && opts._fromLoadCanvas)) {
        state._stateSeq = (state._stateSeq || 0) + 1;
      }
      if (!stateMod.normalizeDocument(state, doc)) return;
      state.streamingConvoIds = {};
      state.nodeMetaRequested = {};
      stateMod.resetHistory(state);
      render();
      // A board that never recorded a camera (API-created, imported, or saved
      // before anyone panned) opens framed cleanly inside the floating HUD.
      var vpDoc = doc && doc.viewport;
      var cameraUntouched = !vpDoc || typeof vpDoc !== 'object'
        || (!Number(vpDoc.x) && !Number(vpDoc.y) && (vpDoc.zoom === undefined || Number(vpDoc.zoom) === 1));
      var hasContentImp = (state.nodes && state.nodes.length > 0) || (state.frames && state.frames.length > 0);
      if (opts && opts.frameUntouchedCamera && cameraUntouched && hasContentImp
        && typeof viewportMod.fitViewNow === 'function') {
        state._cameraAnim = null;
        viewportMod.fitViewNow(state);
      } else {
        viewportMod.applyTransform(state);
        viewportMod.updateZoomLabel(state);
      }

      var missingMetaIris = [];
      state.nodes.forEach(function (n) {
        if (n.showProperties && n.storage !== 'ephemeral' && looksLikeIri(n.uri) && !state.propertyCache[n.id]) {
          fetchNodeProperties(n.id, n.uri);
        }
        if (n.nodeType !== 'embed' && n.storage !== 'ephemeral' && looksLikeIri(n.id) && !n.typeLabel) {
          missingMetaIris.push(n.id);
        }
      });
      if (missingMetaIris.length > 0) {
        hydrateNodesMeta(missingMetaIris);
      }
      var lensModImp = getLensMod();
      if (lensModImp && typeof lensModImp.evaluateRules === 'function') {
        var hasActiveLenses = (Array.isArray(state.lenses) && state.lenses.some(function (l) { return l && l.enabled; }))
          || (Array.isArray(state.styleRules) && state.styleRules.some(function (r) { return r && r.enabled; }));
        if (hasActiveLenses) {
          lensModImp.evaluateRules(state, buildLensCtx());
        }
      }
      refreshAutomaticPullFrames();
    }

    async function loadSessionList(opts) {
      var skipLoad = !!(opts && opts.skipLoad);
      var preserveCurrentSession = !!(opts && opts.preserveCurrentSession);
      var listSeq = state._stateSeq || 0;
      try {
        var response = await getApiFetch()('/api/canvas/sessions/list', { silent: true });
        if (!response || !response.ok) return;
        var data = await response.json();
        if (!state.mounted) return;
        var sessions = data.sessions || [];
        var callerMutated = !skipLoad && ((state._stateSeq || 0) !== listSeq);
        var activeId = (preserveCurrentSession || callerMutated)
          ? (state.currentSessionId || null)
          : (state.initialSessionId || data.active_session_id || null);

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
          select.value = activeId || '';
        }

        if (callerMutated) return;

        state.currentSessionId = activeId;
        if (activeId) {
          state.canvasId = activeId;
          if (!preserveCurrentSession) {
            updateAutoSavePill(state, 'saved');
          }
          if (!skipLoad) {
            await loadCanvas(true);
          }
        } else if (!preserveCurrentSession) {
          updateAutoSavePill(state, 'idle');
        }

        // Resolve pending deep-link target (?canvas=...&node=... / ?frame=... / ?trail=...)
        var pendingDl = (props && (props.focusNodeId || props.focusFrameId || props.focusTrailId))
          ? { nodeId: props.focusNodeId || '', frameId: props.focusFrameId || '', trailId: props.focusTrailId || '' }
          : (root.__sempkmCanvasDeepLink || null);
        if (pendingDl && (pendingDl.nodeId || pendingDl.frameId || pendingDl.trailId)) {
          var fModDl = getFormalizeMod();
          if (fModDl && typeof fModDl.focusDeepLinkTarget === 'function') {
            fModDl.focusDeepLinkTarget(state, pendingDl, buildFormalizeCtx());
          }
          if (root.__sempkmCanvasDeepLink === pendingDl) {
            root.__sempkmCanvasDeepLink = null;
          }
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
        state.revision = (typeof data.revision === 'number') ? data.revision : 1;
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
      if (state.isSaving) {
        if (options.isAutoSave) {
          state._pendingAutoSave = true;
          return state._inFlightSavePromise;
        }
        while (state.isSaving && state._inFlightSavePromise) {
          try { await state._inFlightSavePromise; } catch (_) {}
        }
        if (state.isSaving) return state._inFlightSavePromise;
      }
      state._pendingAutoSave = false;
      stateMod.cancelAutoSave(state);
      if (!state.currentSessionId) {
        if (options.isAutoSave) return;
        return saveAs();
      }
      state.isSaving = true;
      state.saveStatus = 'saving';
      updateAutoSavePill(state, 'saving');
      function applyConflictState(conflictMsg) {
        stateMod.cancelAutoSave(state);
        state._pendingAutoSave = false;
        state.saveStatus = 'conflict';
        updateAutoSavePill(state, 'conflict');
        setStatus('Revision conflict — reload canvas to avoid overwriting newer edits', true);
        if (root.SemPKM && root.SemPKM.showToast) {
          root.SemPKM.showToast(
            conflictMsg || 'Canvas modified in another tab (revision conflict). Reload canvas before saving.',
            { type: 'error', duration: 6000 }
          );
        }
      }

      var runSave = (async function () {
        try {
          var putPayload = { document: exportState() };
          if (typeof state.revision === 'number') {
            putPayload.revision = state.revision;
          }
          var response = await getApiFetch()('/api/canvas/' + encodeURIComponent(state.canvasId || 'default'), {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(putPayload),
            silent: true,
          });
          if (response && response.status === 409) {
            var conflictMsg = 'Canvas modified in another tab (revision conflict). Reload canvas before saving.';
            try {
              var errBody = response.json ? await response.json() : null;
              if (errBody && errBody.detail) conflictMsg = String(errBody.detail);
            } catch (_) {}
            applyConflictState(conflictMsg);
            return false;
          }
          if (!response || !response.ok) throw new Error('HTTP ' + (response ? response.status : 'network'));
          var data = await response.json();
          if (data && typeof data.revision === 'number') {
            state.revision = data.revision;
          }
          if (data && data.document && Array.isArray(data.document.opLog)) {
            state.opLog = data.document.opLog;
          }
          state.saveStatus = 'saved';
          updateAutoSavePill(state, 'saved');
          var savedLabel = 'Saved just now';
          if (data && data.updated_at) {
            var parsedTs = Date.parse(String(data.updated_at));
            if (!isNaN(parsedTs)) {
              var ageMs = Date.now() - parsedTs;
              if (ageMs >= 60000) {
                var dt = new Date(parsedTs);
                var hh = String(dt.getHours()).padStart(2, '0');
                var mm = String(dt.getMinutes()).padStart(2, '0');
                savedLabel = 'Saved ' + hh + ':' + mm;
              }
            }
          }
          setStatus(savedLabel);
          if (!options.silent && root.SemPKM && root.SemPKM.showToast) {
            root.SemPKM.showToast('Canvas saved');
          }
          try {
            document.dispatchEvent(new CustomEvent('sempkm:canvas-saved', {
              detail: { sessionId: state.currentSessionId, revision: state.revision },
            }));
          } catch (_) {}
          return true;
        } catch (err) {
          if (err && (err.status === 409 || (err.response && err.response.status === 409))) {
            var thrownConflictMsg = 'Canvas modified in another tab (revision conflict). Reload canvas before saving.';
            if (err.body && typeof err.body === 'string') {
              try {
                var parsedBody = JSON.parse(err.body);
                if (parsedBody && parsedBody.detail) thrownConflictMsg = String(parsedBody.detail);
              } catch (_) {}
            }
            applyConflictState(thrownConflictMsg);
            return false;
          }
          state.saveStatus = 'error';
          updateAutoSavePill(state, 'error');
          setStatus('Save failed', true);
          if (!options.silent && root.SemPKM && root.SemPKM.showToast) {
            root.SemPKM.showToast('Canvas save failed');
          }
          return false;
        } finally {
          state.isSaving = false;
          state._inFlightSavePromise = null;
          if (state._pendingAutoSave && state.saveStatus !== 'conflict') {
            state._pendingAutoSave = false;
            stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
          }
        }
      })();
      state._inFlightSavePromise = runSave;
      return runSave;
    }

    async function loadCanvas(silent) {
      var seq = state._stateSeq || 0;
      try {
        var response = await getApiFetch()('/api/canvas/' + encodeURIComponent(state.canvasId || 'default'), { silent: true });
        if (!response || !response.ok) throw new Error('Load failed');
        var data = await response.json();
        if (!state.mounted || (state._stateSeq || 0) !== seq) return;
        if (data && typeof data.revision === 'number') {
          state.revision = data.revision;
        }
        if (data && data.document) {
          var hasContent = (Array.isArray(data.document.nodes) && data.document.nodes.length > 0)
            || (Array.isArray(data.document.frames) && data.document.frames.length > 0);
          if (hasContent) {
            importState(data.document, { _fromLoadCanvas: true, frameUntouchedCamera: true });
            var saLoad = getSourcesAiMod();
            if (saLoad && typeof saLoad.fetchNudges === 'function') {
              saLoad.fetchNudges(state, buildSourcesAiCtx());
            }
            if (!silent) {
              var loadedLabel = 'Loaded';
              if (data && data.updated_at) {
                var loadedTs = Date.parse(String(data.updated_at));
                if (!isNaN(loadedTs)) {
                  var loadAgeMs = Date.now() - loadedTs;
                  if (loadAgeMs < 60000 && loadAgeMs >= -5000) {
                    loadedLabel = 'Loaded · updated just now';
                  } else {
                    var ldt = new Date(loadedTs);
                    var lhh = String(ldt.getHours()).padStart(2, '0');
                    var lmm = String(ldt.getMinutes()).padStart(2, '0');
                    loadedLabel = 'Loaded · updated ' + lhh + ':' + lmm;
                  }
                }
              }
              setStatus(loadedLabel);
              if (root.SemPKM && root.SemPKM.showToast) root.SemPKM.showToast('Canvas loaded');
            }
          } else {
            var hadSelLoad = !!state.selectedNodeId;
            state.nodes = [];
            state.edges = [];
            state.frames = [];
            state.expandProvenance = {};
            state.selectedNodeId = null;
            clearMultiSelection();
            stateMod.resetHistory(state);
            render();
            if (hadSelLoad) syncWorkspaceSelection(null);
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
        var hadSelNew = !!state.selectedNodeId;
        state.nodes = [];
        state.edges = [];
        state.frames = [];
        state.expandProvenance = {};
        state.selectedNodeId = null;
        clearMultiSelection();
        state.currentSessionId = null;
        state.initialSessionId = null;
        state.revision = null;
        state.canvasId = 'new-' + Date.now();
        state.scale = 1;
        state.translateX = 0;
        state.translateY = 0;
        viewportMod.applyTransform(state);
        viewportMod.updateZoomLabel(state);
        stateMod.resetHistory(state);
        render();
        if (hadSelNew) syncWorkspaceSelection(null);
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
          var hadSelDel = !!state.selectedNodeId;
          state.nodes = [];
          state.edges = [];
          state.frames = [];
          state.expandProvenance = {};
          state.selectedNodeId = null;
          clearMultiSelection();
          state.currentSessionId = null;
          state.initialSessionId = null;
          state.revision = null;
          state.canvasId = 'default';
          stateMod.resetHistory(state);
          render();
          if (hadSelDel) syncWorkspaceSelection(null);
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

    function onContextMenu(event) {
      var targetEl = event.target;
      var activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      var isNodeEditor = Boolean(targetEl && targetEl.classList && (
        targetEl.classList.contains('spatial-node-title-editor') ||
        targetEl.classList.contains('spatial-node-editor')
      ));
      if (isEditableElement(targetEl)) {
        if (event.shiftKey || !isNodeEditor) return;
        var hasTextSelection = activeEl === targetEl
          && typeof targetEl.selectionStart === 'number'
          && typeof targetEl.selectionEnd === 'number'
          && targetEl.selectionStart !== targetEl.selectionEnd;
        if (hasTextSelection) return;
      }
      if (!state.mounted || !state.visible) return;
      var craftMod = getCraftMod();
      if (!craftMod || typeof craftMod.openContextMenu !== 'function') return;

      event.preventDefault();
      notifyActive();
      if (typeof event.clientX === 'number') state.lastPointerClientX = event.clientX;
      if (typeof event.clientY === 'number') state.lastPointerClientY = event.clientY;
      var edgeHit = targetEl && targetEl.closest ? targetEl.closest('.spatial-edge-group, .spatial-edge-hit, .spatial-edge-line, .spatial-edge-label, .spatial-edge-pill, .spatial-edge-add-wp-handle, .spatial-edge-waypoint-handle, .spatial-edge-endpoint-handle') : null;
      if (edgeHit) {
        var edgeId = edgeHit.getAttribute('data-edge-id');
        if (!edgeId && edgeHit.closest) {
          var eg = edgeHit.closest('.spatial-edge-group');
          if (eg) edgeId = eg.getAttribute('data-edge-id');
        }
        var edge = edgeId ? findEdgeById(edgeId) : null;
        if (edge) {
          selectEdge(edge.id, false);
          craftMod.openContextMenu(state, stateMod, { kind: 'edge', edge: edge }, event.clientX, event.clientY, buildCraftCtx());
          return;
        }
      }

      var nodeEl = targetEl && targetEl.closest ? targetEl.closest('.spatial-node') : null;
      if (nodeEl) {
        var nid = nodeEl.dataset && nodeEl.dataset.nodeId;
        var node = nid ? stateMod.findNode(state, nid) : null;
        if (node) {
          if (!state.selectedNodeIds.has(node.id) && state.selectedNodeId !== node.id) {
            clearMultiSelection();
            selectNode(node.id);
          }
          craftMod.openContextMenu(state, stateMod, { kind: 'node', node: node }, event.clientX, event.clientY, buildCraftCtx());
          return;
        }
      }

      var frameEl = targetEl && targetEl.closest ? targetEl.closest('.spatial-frame') : null;
      if (frameEl) {
        var fid = (frameEl.dataset && frameEl.dataset.frameId) || frameEl.getAttribute('data-frame-id');
        var frame = fid && stateMod.findFrame ? stateMod.findFrame(state, fid) : null;
        if (frame) {
          craftMod.openContextMenu(state, stateMod, { kind: 'frame', frame: frame }, event.clientX, event.clientY, buildCraftCtx());
          return;
        }
      }

      var worldPos = viewportMod.screenToWorld(state, event.clientX, event.clientY);
      craftMod.openContextMenu(state, stateMod, { kind: 'canvas', worldX: worldPos.x, worldY: worldPos.y, worldPos: worldPos }, event.clientX, event.clientY, buildCraftCtx());
    }

    function onPaste(event) {
      var activeEl = typeof document !== 'undefined' ? document.activeElement : null;
      if (isEditableElement(activeEl) || isEditableElement(event.target)) return;
      if (!state.mounted || !state.viewport || !state.visible) return;
      if (deps.getActiveInstance && deps.getActiveInstance() !== instance) return;

      var craftMod = getCraftMod();
      if (!craftMod) return;

      state._lastPasteEventAt = Date.now();
      if (state._pendingPasteTimer) {
        clearTimeout(state._pendingPasteTimer);
        state._pendingPasteTimer = null;
      }

      var wp = { x: 0, y: 0 };
      if (typeof state.lastPointerClientX === 'number' && typeof state.lastPointerClientY === 'number') {
        wp = viewportMod.screenToWorld(state, state.lastPointerClientX, state.lastPointerClientY);
      } else if (state.viewport && typeof state.viewport.getBoundingClientRect === 'function') {
        var r = state.viewport.getBoundingClientRect();
        wp = viewportMod.screenToWorld(state, r.left + r.width / 2, r.top + r.height / 2);
      }

      var cd = event.clipboardData || (typeof window !== 'undefined' ? window.clipboardData : null);
      if (cd && cd.items) {
        for (var ii = 0; ii < cd.items.length; ii++) {
          var item = cd.items[ii];
          if (item && item.type && item.type.indexOf('image/') === 0 && typeof item.getAsFile === 'function') {
            var file = item.getAsFile();
            if (file && typeof FileReader !== 'undefined') {
              event.preventDefault();
              (function (imgFile, pos) {
                var createFallbackDataUrl = function () {
                  var reader = new FileReader();
                  reader.onload = function () {
                    var dataUrl = String(reader.result || '');
                    if (!dataUrl) return;
                    var newId = stateMod.makeId('image');
                    var snapped = snapNodeCoords(pos.x - 140, pos.y - 90);
                    state.nodes.push(stateMod.normalizeNode({
                      id: newId,
                      title: imgFile.name || 'Pasted Image',
                      storage: 'ephemeral',
                      nodeType: 'image',
                      imageSrc: dataUrl,
                      markdown: '',
                      x: snapped.x,
                      y: snapped.y,
                      width: 280,
                    }));
                    clearMultiSelection();
                    selectNode(newId);
                    commitMutation('Pasted image card');
                  };
                  reader.readAsDataURL(imgFile);
                };
                var vMod = getVocabMod();
                if (vMod && typeof vMod.uploadAttachment === 'function') {
                  vMod.uploadAttachment(imgFile, { filename: imgFile.name || 'pasted-image.png' })
                    .then(function (saved) {
                      var snapped = snapNodeCoords(pos.x - 140, pos.y - 90);
                      createImageCard({
                        attachmentId: saved.attachmentId,
                        mimeType: saved.mimeType,
                        imageSrc: saved.url,
                        file: saved.filename,
                        fileSize: saved.sizeBytes,
                        title: saved.filename,
                        x: snapped.x,
                        y: snapped.y,
                      });
                    })
                    .catch(createFallbackDataUrl);
                } else {
                  createFallbackDataUrl();
                }
              })(file, wp);
              return;
            }
          }
        }
      }

      var text = cd && typeof cd.getData === 'function' ? cd.getData('text/plain') : '';
      event.preventDefault();
      // Detect multi-line indented Markdown outline (e.g. "- Root\n  - Child") -> Outline-to-Tree
      var fModPaste = getFormalizeMod();
      if (fModPaste && typeof fModPaste.importOutlineToTree === 'function'
        && /\n\s+(?:[-*+]|\d+[.)])\s+\S/.test(text || '')
        && /^\s*(?:[-*+]|\d+[.)]|#{1,6})\s+\S/.test((text || '').trim())) {
        fModPaste.importOutlineToTree(state, text, { originX: wp.x, originY: wp.y }, buildFormalizeCtx());
        return;
      }
      craftMod.pasteFromClipboard(state, stateMod, buildCraftCtx(), { text: text, worldPos: wp });
    }

    function bindEvents() {
      var opt = { signal: signal };
      var captureOpt = { capture: true, signal: signal };

      // Allow programmatic focus on viewport so clicking cards moves focus out of Dockview tabs
      if (viewport.setAttribute && !viewport.getAttribute('tabindex')) {
        viewport.setAttribute('tabindex', '-1');
      }

      viewport.addEventListener('wheel', onWheel, { passive: false, signal: signal });
      viewport.addEventListener('pointerdown', onPointerDown, opt);
      viewport.addEventListener('dblclick', onViewportDblClick, opt);
      viewport.addEventListener('contextmenu', onContextMenu, opt);
      if (state.minimapEl) state.minimapEl.addEventListener('contextmenu', onContextMenu, opt);
      viewport.addEventListener('scroll', resetViewportScroll, opt);
      viewport.addEventListener('focusin', resetViewportScroll, opt);
      rootEl.addEventListener('scroll', resetViewportScroll, opt);
      layer.addEventListener('click', onLayerClick, opt);
      layer.addEventListener('input', onLayerInput, opt);
      layer.addEventListener('keydown', onLayerKeyDown, opt);
      layer.addEventListener('keyup', onLayerKeyUp, opt);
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
      document.addEventListener('paste', onPaste, opt);
      document.addEventListener('sempkm:event-undone', onBackendEventUndone, opt);
      document.addEventListener('sempkm:command-executed', function () {
        if (!state.mounted) return;
        refreshAutomaticPullFrames();
        var lmCmd = getLensMod();
        if (lmCmd && typeof lmCmd.evaluateRules === 'function'
          && ((Array.isArray(state.lenses) && state.lenses.some(function (l) { return l && l.enabled; }))
            || (Array.isArray(state.styleRules) && state.styleRules.some(function (r) { return r && r.enabled; })))) {
          lmCmd.evaluateRules(state, buildLensCtx());
        }
      }, opt);
      document.addEventListener('sempkm:canvas-shelf-changed', function () {
        var craftMod = getCraftMod();
        if (craftMod && state.shelfOpen && typeof craftMod.renderShelfDrawer === 'function') {
          craftMod.renderShelfDrawer(state, buildCraftCtx());
        }
      }, opt);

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
            closeWikilinkDropdown();
            dismissActiveCanvasPopover();
          } else if (state.mounted) {
            notifyActive();
            viewportMod.applyTransform(state);
            edgesMod.renderEdges(state, deps);
            if (!state.editingNodeId && typeof document !== 'undefined') {
              var visActive = document.activeElement;
              if (!isEditableElement(visActive)) {
                focusViewport();
              }
            }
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
      // Preserve any mid-edit ephemeral draft title/body before snapshotting
      if (state.editingNodeId) {
        var edNode = stateMod.findNode(state, state.editingNodeId);
        var edArt = state.nodeElements.get(state.editingNodeId);
        if (edNode && edNode.storage === 'ephemeral' && edArt) {
          var edTitle = edArt.querySelector('.spatial-node-title-editor');
          var edTa = edArt.querySelector('.spatial-node-editor');
          if (edTitle && typeof edTitle.value === 'string' && edTitle.value.trim()) {
            edNode.title = edTitle.value.trim();
          }
          if (edTa && typeof edTa.value === 'string') {
            edNode.markdown = edTa.value;
          }
        }
      }
      // Dockview detaches inactive tab DOM elements on tab switch (without panel dispose).
      // Snapshot live in-memory state onto hostEl so returning to the tab preserves unsaved work!
      if (hostEl && !hostEl.__sempkmCanvasDisposing && !(props && props.initialDocument)) {
        try {
          var suspendedDoc = exportState();
          hostEl.__sempkmCanvasSuspendedState = {
            document: suspendedDoc,
            currentSessionId: state.currentSessionId || null,
            initialSessionId: state.initialSessionId || null,
            canvasId: state.canvasId || 'default',
            revision: state.revision,
            saveStatus: state.saveStatus || 'idle',
            selectedNodeId: state.selectedNodeId || null,
            lodTier: state.lodTier || 'meso',
            history: Array.isArray(state.history) ? state.history.slice() : [],
            historyIndex: typeof state.historyIndex === 'number' ? state.historyIndex : -1,
            activeTrailId: state.activeTrailId || null,
            macroZoomActive: !!state.macroZoomActive,
          };
          if (state.currentSessionId && state.saveStatus === 'unsaved' && !state.isSaving) {
            var flushPayload = { document: suspendedDoc };
            if (typeof state.revision === 'number') flushPayload.revision = state.revision;
            getApiFetch()('/api/canvas/' + encodeURIComponent(state.canvasId || state.currentSessionId), {
              method: 'PUT',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(flushPayload),
              keepalive: true,
              silent: true,
            }).catch(function () {});
          }
        } catch (_) {}
      }
      state.mounted = false;
      closeWikilinkDropdown();
      dismissActiveCanvasPopover();
      var craftMod = getCraftMod();
      if (craftMod && typeof craftMod.closeFindBar === 'function') craftMod.closeFindBar(state);
      if (state._pendingPasteTimer) {
        clearTimeout(state._pendingPasteTimer);
        state._pendingPasteTimer = null;
      }
      if (state.edgeLabelPopover && state.edgeLabelPopover.parentNode) {
        state.edgeLabelPopover.parentNode.removeChild(state.edgeLabelPopover);
        state.edgeLabelPopover = null;
      }
      if (state.cullingRafId !== null && typeof state.cullingRafId !== 'undefined') {
        try { cancelAnimationFrame(state.cullingRafId); } catch (_) {}
        state.cullingRafId = null;
      }
      state.editingNodeId = null;
      stateMod.cancelAutoSave(state);
      edgesMod.cancelEdgeUpdate(state);
      if (embedsMod && typeof embedsMod.destroyEmbedPicker === 'function') {
        embedsMod.destroyEmbedPicker(state);
      } else {
        embedsMod.closeEmbedPicker(state);
      }
      if (nodesMod && typeof nodesMod.disconnectNodeResizeObserver === 'function') {
        nodesMod.disconnectNodeResizeObserver(state);
      }
      state.flipTimers.forEach(function (_, id) {
        nodesMod.cancelFlipPending(state, id);
      });
      state.flipTimers.clear();
      try { localAc.abort(); } catch (_) {}
      state.nodeElements.clear();
      state.embedElements.clear();
      if (state.selectedNodeIds) state.selectedNodeIds.clear();
      if (state.selectedEdgeIds) state.selectedEdgeIds.clear();
      state.viewport = null;
      state.framesLayer = null;
      state.layer = null;
      state.embedLayer = null;
      state.marqueeEl = null;
      state.minimapEl = null;
      state.svgEl = null;
      state.svgWorldG = null;
      state.svgPreviewG = null;
      state.svgGuidesG = null;
      state.inkLayer = null;
      state.inkWorldG = null;
      state.macroClustersLayer = null;
    }

    // Boot instance — restore suspended state if re-attached by Dockview after tab switch
    var suspendedState = (hostEl && hostEl.__sempkmCanvasSuspendedState && !(props && props.initialDocument))
      ? hostEl.__sempkmCanvasSuspendedState
      : null;
    if (suspendedState) {
      try { delete hostEl.__sempkmCanvasSuspendedState; } catch (_) { hostEl.__sempkmCanvasSuspendedState = null; }
      state.currentSessionId = suspendedState.currentSessionId || null;
      state.initialSessionId = suspendedState.initialSessionId || null;
      state.canvasId = suspendedState.canvasId || state.canvasId;
      state.revision = suspendedState.revision;
      state.saveStatus = suspendedState.saveStatus || 'idle';
      state.lodTier = suspendedState.lodTier || state.lodTier;
      state.activeTrailId = suspendedState.activeTrailId || null;
      state.macroZoomActive = !!suspendedState.macroZoomActive;
      stateMod.normalizeDocument(state, suspendedState.document);
      if (Array.isArray(suspendedState.history) && suspendedState.history.length > 0) {
        state.history = suspendedState.history;
        state.historyIndex = suspendedState.historyIndex;
      } else {
        stateMod.resetHistory(state);
      }
      state.selectedNodeId = (suspendedState.selectedNodeId && stateMod.findNode(state, suspendedState.selectedNodeId))
        ? suspendedState.selectedNodeId
        : null;
    }

    edgesMod.ensureSvgLayer(state);
    if (!suspendedState) {
      stateMod.resetHistory(state);
    }
    render();
    viewportMod.applyTransform(state);
    viewportMod.updateZoomLabel(state);
    updateHistoryButtons();
    updateAutoSavePill(state, state.saveStatus || 'idle');
    bindEvents();
    state.mounted = true;

    var bootCraftMod = getCraftMod();
    if (bootCraftMod) {
      if (typeof bootCraftMod.ensureCraftToolbarControls === 'function') {
        bootCraftMod.ensureCraftToolbarControls(state, stateMod, buildCraftCtx());
      }
      if (typeof bootCraftMod.loadShelfFromBackend === 'function') {
        bootCraftMod.loadShelfFromBackend(state);
      }
    }
    var bootVocabMod = getVocabMod();
    if (bootVocabMod && typeof bootVocabMod.ensureVocabToolbarControls === 'function') {
      bootVocabMod.ensureVocabToolbarControls(state, buildVocabCtx());
    }
    var bootLensMod = getLensMod();
    if (bootLensMod && typeof bootLensMod.ensureLensToolbarControls === 'function') {
      bootLensMod.ensureLensToolbarControls(state, buildLensCtx());
    }
    var bootFormalizeMod = getFormalizeMod();
    if (bootFormalizeMod && typeof bootFormalizeMod.ensureFormalizeToolbarControls === 'function') {
      bootFormalizeMod.ensureFormalizeToolbarControls(state, buildFormalizeCtx());
    }
    var bootSourcesAiMod = getSourcesAiMod();
    if (bootSourcesAiMod && typeof bootSourcesAiMod.ensureSourcesAiToolbarControls === 'function') {
      bootSourcesAiMod.ensureSourcesAiToolbarControls(state, buildSourcesAiCtx());
    }

    // Read-only embed mode: disable canvas editing mutations while keeping pan/zoom/trails/fit interactive
    if (state.embedMode === 'readonly' && rootEl.setAttribute) {
      rootEl.setAttribute('data-readonly', 'true');
    }

    // Render any toolbar Lucide icons cleanly
    if (typeof window !== 'undefined' && window.lucide && typeof window.lucide.createIcons === 'function') {
      try { window.lucide.createIcons({ root: hostEl }); } catch (_) {}
    }

    // Load sessions (preserve restored unsaved/dirty state on Dockview tab switch!)
    if (!(props && props.initialDocument)) {
      if (suspendedState) {
        loadSessionList({ skipLoad: true, preserveCurrentSession: true });
      } else {
        loadSessionList();
      }
    }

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
      removeNode: removeNode,
      selectNode: selectNode,
      enterInlineEdit: enterInlineEdit,
      cancelInlineEdit: cancelInlineEdit,
      saveInlineEdit: saveInlineEdit,
      createDraft: function (opts) { notifyActive(); return createDraftNode(opts); },
      createSticky: function (opts) { notifyActive(); return createStickyNode(opts); },
      createShape: function (opts) { notifyActive(); return createShapeCard(opts); },
      createTextNode: function (opts) { notifyActive(); return createBareTextCard(opts); },
      createLinkNode: function (opts) { notifyActive(); return createLinkCard(opts); },
      createFileNode: function (opts) { notifyActive(); return createFileCard(opts); },
      createImageNode: function (opts) { notifyActive(); return createImageCard(opts); },
      pasteMermaid: function (text, opts) {
        notifyActive();
        var vm = getVocabMod();
        if (!vm || typeof vm.importMermaidToCanvas !== 'function') return null;
        var res = vm.importMermaidToCanvas(state, text, Object.assign({ stateMod: stateMod }, opts || {}));
        if (res && res.nodes && res.nodes.length > 0) {
          commitMutation('Imported Mermaid diagram (' + res.nodes.length + ' shapes)');
        }
        return res;
      },
      exportSvg: function (opts) {
        notifyActive();
        var vm = getVocabMod();
        return (vm && typeof vm.exportSvg === 'function') ? vm.exportSvg(state, opts) : '';
      },
      exportPng: function (opts) {
        notifyActive();
        var vm = getVocabMod();
        return (vm && typeof vm.exportPng === 'function') ? vm.exportPng(state, opts) : Promise.resolve(false);
      },
      copyAsPng: function (opts) {
        notifyActive();
        var vm = getVocabMod();
        return (vm && typeof vm.copyAsPng === 'function') ? vm.copyAsPng(state, opts) : Promise.resolve(false);
      },
      getProtoShapes: function () {
        var vm = getVocabMod();
        return (vm && typeof vm.fetchProtoShapes === 'function') ? vm.fetchProtoShapes() : Promise.resolve([]);
      },
      upgradeAnnotationEdge: function (edgeId, screenX, screenY) {
        notifyActive();
        return upgradeAnnotationEdge(edgeId, screenX, screenY);
      },
      createAiConvo: function (opts) { notifyActive(); return createAiConvoNode(opts); },
      createPortal: function (opts) { notifyActive(); return createPortalNode(opts); },
      exportJsonCanvas: function () { notifyActive(); return exportJsonCanvas(); },
      openImportDialog: function () { notifyActive(); return openImportDialog(); },
      openIoMenu: function (anchorEl) { notifyActive(); return openIoMenu(anchorEl); },
      openPortalPicker: function (anchorEl, wx, wy) { notifyActive(); return openPortalPicker(anchorEl, wx, wy); },
      spawnClusterFromConvo: spawnClusterFromConvo,
      wireContextNode: wireContextBetween,
      openCreateFramePopover: function (anchorEl) { notifyActive(); openCreateFramePopover(anchorEl); },
      autoTidy: function () { notifyActive(); autoTidyTree(); },
      setLodTier: function (tier) { notifyActive(); setLodTier(tier); },
      toggleMinimap: function () { notifyActive(); toggleMinimap(); },
      openSlashPalette: function (sx, sy) { notifyActive(); openSlashPaletteAt(sx, sy); },
      selectAll: function () { notifyActive(); var m = getCraftMod(); if (m && m.selectAllNodes) m.selectAllNodes(state, buildCraftCtx()); },
      copySelection: function () { notifyActive(); var m = getCraftMod(); if (m && m.copySelection) return m.copySelection(state, stateMod, buildCraftCtx()); return 0; },
      cutSelection: function () { notifyActive(); var m = getCraftMod(); if (m && m.cutSelection) return m.cutSelection(state, stateMod, buildCraftCtx()); return 0; },
      paste: function (opts) { notifyActive(); var m = getCraftMod(); if (m && m.pasteFromClipboard) return m.pasteFromClipboard(state, stateMod, buildCraftCtx(), opts || {}); return []; },
      duplicateSelection: function (opts) { notifyActive(); var m = getCraftMod(); if (m && m.duplicateSelection) return m.duplicateSelection(state, stateMod, buildCraftCtx(), opts); return []; },
      toggleShelf: function () { notifyActive(); var m = getCraftMod(); if (m && m.toggleShelfDrawer) m.toggleShelfDrawer(state, buildCraftCtx()); },
      stageToShelf: function () { notifyActive(); var m = getCraftMod(); if (m && m.stageSelectedToShelf) return m.stageSelectedToShelf(state, stateMod, buildCraftCtx()); return 0; },
      placeFromShelf: function (shelfId, worldPos, wy) {
        notifyActive();
        var m = getCraftMod();
        var pos = (typeof worldPos === 'number' && typeof wy === 'number') ? { x: worldPos, y: wy } : worldPos;
        if (m && m.placeFromShelf) return m.placeFromShelf(state, stateMod, shelfId, buildCraftCtx(), pos);
        return null;
      },
      getShelfItems: function () { var m = getCraftMod(); return (m && m.readShelfFromStorage) ? m.readShelfFromStorage() : []; },
      alignSelection: function (mode) { notifyActive(); var m = getCraftMod(); if (m && m.alignSelection) return m.alignSelection(state, stateMod, mode, buildCraftCtx()); return false; },
      distributeSelection: function (axis) { notifyActive(); var m = getCraftMod(); if (m && m.distributeSelection) return m.distributeSelection(state, stateMod, axis, buildCraftCtx()); return false; },
      tidySelection: function () { notifyActive(); var m = getCraftMod(); if (m && m.tidySelection) return m.tidySelection(state, stateMod, buildCraftCtx()); return false; },
      changeZIndex: function (op) { notifyActive(); var m = getCraftMod(); if (m && m.changeZIndex) return m.changeZIndex(state, stateMod, op, buildCraftCtx()); return false; },
      toggleLockSelection: function (locked) { notifyActive(); var m = getCraftMod(); if (m && m.toggleLockSelection) return m.toggleLockSelection(state, stateMod, buildCraftCtx(), locked); return false; },
      groupSelection: function () { notifyActive(); var m = getCraftMod(); if (m && m.groupSelection) return m.groupSelection(state, stateMod, buildCraftCtx()); return null; },
      ungroupSelection: function () { notifyActive(); var m = getCraftMod(); if (m && m.ungroupSelection) return m.ungroupSelection(state, stateMod, buildCraftCtx()); return false; },
      openArrangeMenu: function (anchorEl) { notifyActive(); var m = getCraftMod(); if (m && m.openArrangeMenu) m.openArrangeMenu(state, stateMod, anchorEl, buildCraftCtx()); },
      toggleFind: function () { notifyActive(); var m = getCraftMod(); if (m && m.toggleFindBar) m.toggleFindBar(state, stateMod, buildCraftCtx()); },
      openFind: function () { notifyActive(); var m = getCraftMod(); if (m && m.openFindBar) m.openFindBar(state, stateMod, buildCraftCtx()); },
      zoomToSelection: function () { notifyActive(); var m = getCraftMod(); if (m && m.zoomToSelection) return m.zoomToSelection(state, stateMod, buildCraftCtx()); return false; },
      toggleOutline: function () { notifyActive(); var m = getCraftMod(); if (m && m.toggleOutlinePanel) m.toggleOutlinePanel(state, stateMod, buildCraftCtx()); },
      selectEdge: selectEdge,
      hideEdgeOnCanvas: function (edgeOrId) {
        notifyActive();
        var m = getCraftMod();
        var target = typeof edgeOrId === 'string' ? findEdgeById(edgeOrId) : edgeOrId;
        if (m && m.hideEdgeOnCanvas && target) return m.hideEdgeOnCanvas(state, stateMod, target, buildCraftCtx());
        return false;
      },
      deleteEdgeFromGraph: function (edgeOrId) {
        notifyActive();
        var m = getCraftMod();
        var target = typeof edgeOrId === 'string' ? findEdgeById(edgeOrId) : edgeOrId;
        if (m && m.deleteEdgeFromGraph && target) return m.deleteEdgeFromGraph(state, stateMod, target, buildCraftCtx());
        return Promise.resolve(false);
      },
      getCullingStats: function () { return state.cullingStats || { totalNodes: state.nodes.length, visibleNodes: state.nodes.length, culledNodes: 0, totalEdges: state.edges.length, visibleEdges: state.edges.length }; },
      // NG-3 Semantic Lens, Card Fields, Edge Filters, Frame Layouts & Subgraph Auto-Layout
      toggleLens: function (lensName, enabled) {
        notifyActive();
        var lm = getLensMod();
        return (lm && typeof lm.toggleLens === 'function') ? lm.toggleLens(state, lensName, enabled, buildLensCtx()) : false;
      },
      evaluateRules: function () {
        notifyActive();
        var lm = getLensMod();
        return (lm && typeof lm.evaluateRules === 'function') ? lm.evaluateRules(state, buildLensCtx()) : Promise.resolve(null);
      },
      openLensPanel: function (tab) {
        notifyActive();
        var lm = getLensMod();
        var anchor = state.hostEl ? state.hostEl.querySelector('[data-role="canvas-lens-menu"]') : null;
        return (lm && typeof lm.openLensPanel === 'function') ? lm.openLensPanel(state, anchor || state.viewport, buildLensCtx(), tab) : null;
      },
      setEdgeFilter: function (patch) {
        notifyActive();
        var lm = getLensMod();
        if (lm && typeof lm.setEdgeFilter === 'function') lm.setEdgeFilter(state, patch, buildLensCtx());
      },
      togglePredicateFilter: function (predicateIri, visible) {
        notifyActive();
        var lm = getLensMod();
        if (lm && typeof lm.togglePredicateFilter === 'function') lm.togglePredicateFilter(state, predicateIri, visible, buildLensCtx());
      },
      applyFrameLayout: function (frameIdOrObj, layoutName, opts) {
        notifyActive();
        var lm = getLensMod();
        var fr = typeof frameIdOrObj === 'string' ? stateMod.findFrame(state, frameIdOrObj) : frameIdOrObj;
        return (lm && fr && typeof lm.applyFrameLayout === 'function') ? lm.applyFrameLayout(state, fr, layoutName, opts, buildLensCtx()) : null;
      },
      autoLayoutSubgraph: function (opts) {
        notifyActive();
        var lm = getLensMod();
        return (lm && typeof lm.autoLayoutSubgraph === 'function') ? lm.autoLayoutSubgraph(state, opts, buildLensCtx()) : null;
      },
      // NG-4 Formalize & Narrate (Pillars D & E)
      toggleStructureLens: function (enabled) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.toggleStructureLens === 'function') ? fm.toggleStructureLens(state, enabled, buildFormalizeCtx()) : Promise.resolve([]);
      },
      acceptStructureCandidate: function (candidateId, action) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.acceptStructureCandidate === 'function') ? fm.acceptStructureCandidate(state, candidateId, action, buildFormalizeCtx()) : Promise.resolve(null);
      },
      confirmTentativeAssert: function (nodeId) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.confirmTentativeAssert === 'function') ? fm.confirmTentativeAssert(state, nodeId, buildFormalizeCtx()) : Promise.resolve(false);
      },
      batchPromote: function (opts) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.batchPromote === 'function') ? fm.batchPromote(state, opts, buildFormalizeCtx()) : Promise.resolve(null);
      },
      extractPropertyToChip: function (opts) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.extractPropertyToChip === 'function') ? fm.extractPropertyToChip(state, opts, buildFormalizeCtx()) : Promise.resolve(null);
      },
      openFormalizePanel: function (tab) {
        notifyActive();
        var fm = getFormalizeMod();
        var anchor = state.hostEl ? state.hostEl.querySelector('[data-role="canvas-formalize-menu"]') : null;
        return (fm && typeof fm.openFormalizePanel === 'function') ? fm.openFormalizePanel(state, anchor || state.viewport, buildFormalizeCtx(), tab) : null;
      },
      createDiscourseCanvas: function (opts) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.createDiscourseCanvas === 'function') ? fm.createDiscourseCanvas(opts, buildFormalizeCtx()) : Promise.resolve(null);
      },
      playTrail: function (trailId, startIndex) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.playTrail === 'function') ? fm.playTrail(state, trailId, startIndex, buildFormalizeCtx()) : false;
      },
      playFirstTrail: function () {
        notifyActive();
        var fm = getFormalizeMod();
        var first = (Array.isArray(state.trails) && state.trails[0]) ? state.trails[0].id : null;
        return (fm && first && typeof fm.playTrail === 'function') ? fm.playTrail(state, first, 0, buildFormalizeCtx()) : false;
      },
      stepTrail: function (delta) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.stepTrail === 'function') ? fm.stepTrail(state, delta, buildFormalizeCtx()) : false;
      },
      stopTrailPlayer: function () {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.stopTrailPlayer === 'function') ? fm.stopTrailPlayer(state, buildFormalizeCtx()) : false;
      },
      saveTrail: function (trailPayload) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.saveTrail === 'function') ? fm.saveTrail(state, trailPayload, buildFormalizeCtx()) : Promise.resolve([]);
      },
      linearizeToMarkdown: function (opts) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.linearizeToMarkdown === 'function') ? fm.linearizeToMarkdown(state, opts) : Promise.resolve(null);
      },
      importOutlineToTree: function (markdown, opts) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.importOutlineToTree === 'function') ? fm.importOutlineToTree(state, markdown, opts, buildFormalizeCtx()) : Promise.resolve(null);
      },
      createSnapshot: function (name) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.createSnapshot === 'function') ? fm.createSnapshot(state, name) : Promise.resolve(null);
      },
      restoreSnapshot: function (snapId) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.restoreSnapshot === 'function') ? fm.restoreSnapshot(state, snapId, buildFormalizeCtx()) : Promise.resolve(null);
      },
      toggleSinceLastVisit: function (enabled) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.toggleSinceLastVisit === 'function') ? fm.toggleSinceLastVisit(state, enabled, buildFormalizeCtx()) : Promise.resolve(null);
      },
      focusDeepLinkTarget: function (target) {
        notifyActive();
        var fm = getFormalizeMod();
        return (fm && typeof fm.focusDeepLinkTarget === 'function') ? fm.focusDeepLinkTarget(state, target, buildFormalizeCtx()) : false;
      },
      // NG-5 Pillar F & Later (Sources, Tentative AI, Lens Frames, Nudges, Diagrams, Macro Clusters, Timeline, Ink)
      openSourceExcerpts: function () {
        notifyActive();
        var sm = getSourcesAiMod();
        var anchor = state.hostEl ? state.hostEl.querySelector('[data-role="canvas-sources-btn"]') : null;
        return (sm && typeof sm.openSourceExcerptPicker === 'function') ? sm.openSourceExcerptPicker(state, anchor || state.viewport, buildSourcesAiCtx()) : null;
      },
      placeSourceExcerpt: function (excerpt, opts) {
        notifyActive();
        var sm = getSourcesAiMod();
        return (sm && typeof sm.placeSourceExcerpt === 'function') ? sm.placeSourceExcerpt(state, excerpt, opts, buildSourcesAiCtx()) : null;
      },
      narrowToSection: function (nodeId, heading) {
        notifyActive();
        var sm = getSourcesAiMod();
        return (sm && typeof sm.narrowCardToSection === 'function') ? sm.narrowCardToSection(state, nodeId, heading, buildSourcesAiCtx()) : Promise.resolve(null);
      },
      acceptTentativeBatch: function (batchIdOrNodeId) {
        notifyActive();
        var sm = getSourcesAiMod();
        return (sm && typeof sm.acceptTentativeBatch === 'function') ? sm.acceptTentativeBatch(state, batchIdOrNodeId, buildSourcesAiCtx()) : 0;
      },
      dismissTentativeBatch: function (batchIdOrNodeId) {
        notifyActive();
        var sm = getSourcesAiMod();
        return (sm && typeof sm.dismissTentativeBatch === 'function') ? sm.dismissTentativeBatch(state, batchIdOrNodeId, buildSourcesAiCtx()) : 0;
      },
      runLensFrame: function (opts) {
        notifyActive();
        var sm = getSourcesAiMod();
        return (sm && typeof sm.runLensFrame === 'function') ? sm.runLensFrame(state, opts, buildSourcesAiCtx()) : Promise.resolve(null);
      },
      fetchNudges: function () {
        notifyActive();
        var sm = getSourcesAiMod();
        return (sm && typeof sm.fetchNudges === 'function') ? sm.fetchNudges(state, buildSourcesAiCtx()) : Promise.resolve([]);
      },
      dismissNudge: function (nudgeId) {
        notifyActive();
        var sm = getSourcesAiMod();
        return (sm && typeof sm.dismissNudge === 'function') ? sm.dismissNudge(state, nudgeId, buildSourcesAiCtx()) : false;
      },
      generateDiagram: function (opts) {
        notifyActive();
        var sm = getSourcesAiMod();
        return (sm && typeof sm.generateDiagram === 'function') ? sm.generateDiagram(state, opts, buildSourcesAiCtx()) : Promise.resolve(null);
      },
      toggleMacroClusters: function (forceVal) {
        notifyActive();
        var sm = getSourcesAiMod();
        return (sm && typeof sm.toggleMacroClusters === 'function') ? sm.toggleMacroClusters(state, forceVal, buildSourcesAiCtx()) : false;
      },
      stepDownMacroCluster: function (clusterKey) {
        notifyActive();
        var sm = getSourcesAiMod();
        return (sm && typeof sm.stepDownMacroCluster === 'function') ? sm.stepDownMacroCluster(state, clusterKey, buildSourcesAiCtx()) : false;
      },
      openTimelineScrubber: function () {
        notifyActive();
        var sm = getSourcesAiMod();
        var anchor = state.hostEl ? state.hostEl.querySelector('[data-role="canvas-timeline-btn"]') : null;
        return (sm && typeof sm.openTimelineScrubber === 'function') ? sm.openTimelineScrubber(state, anchor || state.viewport, buildSourcesAiCtx()) : null;
      },
      toggleInkMode: function (enabled) {
        notifyActive();
        var sm = getSourcesAiMod();
        return (sm && typeof sm.toggleInkMode === 'function') ? sm.toggleInkMode(state, enabled, buildSourcesAiCtx()) : false;
      },
      setInkTool: function (tool) {
        notifyActive();
        var sm = getSourcesAiMod();
        if (sm && typeof sm.setInkTool === 'function') sm.setInkTool(state, tool, buildSourcesAiCtx());
      },
      addInkStroke: function (stroke) {
        notifyActive();
        var sm = getSourcesAiMod();
        return (sm && typeof sm.addInkStroke === 'function') ? sm.addInkStroke(state, stroke, buildSourcesAiCtx()) : null;
      },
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
