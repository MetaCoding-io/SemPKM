/**
 * SemPKM Spatial Canvas — Entry Point, <sempkm-island> Registration & Facade
 *
 * Registers the `spatial-canvas` Light-DOM island via window.SemPKM.islands,
 * manages multiple concurrent Dockview canvas instances, and exposes the 100%
 * backward-compatible `window.SemPKMCanvas` facade proxying to the active
 * focused canvas instance.
 *
 * Dev mode: automatically loads modular scripts under /js/canvas/*.js in order.
 * Prod mode: frontend/build.js bundles all /js/canvas/*.js + canvas.js into a
 * single minified content-hashed bundle (manifest key: `canvas.js`).
 */
(function (root) {
  'use strict';

  var SUBMODULE_PATHS = [
    '/js/canvas/canvas-state.js',
    '/js/canvas/canvas-viewport.js',
    '/js/canvas/canvas-edges.js',
    '/js/canvas/canvas-nodes.js',
    '/js/canvas/canvas-embeds.js',
    '/js/canvas/canvas-lod.js',
    '/js/canvas/canvas-frames.js',
    '/js/canvas/canvas-mindmap.js',
    '/js/canvas/canvas-promote.js',
    '/js/canvas/canvas-convo.js',
    '/js/canvas/canvas-interop.js',
    '/js/canvas/canvas-craft.js',
    '/js/canvas/canvas-vocab.js',
    '/js/canvas/canvas-lens.js',
    '/js/canvas/canvas-formalize.js',
    '/js/canvas/canvas-sources-ai.js',
    '/js/canvas/canvas-chrome.js',
    '/js/canvas/canvas-engine.js',
  ];

  // Capture canvas deep-link params (?canvas=<id>&node=<node_id>&frame=<frame_id>&trail=<trail_id>)
  // synchronously before workspace-layout.js overwrites window.location.search via replaceState.
  (function captureCanvasDeepLink() {
    if (typeof window === 'undefined' || !window.location || !window.location.search) return;
    try {
      var sp = new URLSearchParams(window.location.search);
      var rawCanvas = sp.get('canvas');
      var rawNode = sp.get('node');
      var rawFrame = sp.get('frame');
      var rawTrail = sp.get('trail');
      if (!rawCanvas && !rawNode && !rawFrame && !rawTrail) return;

      var resolvedCanvasId = rawCanvas ? String(rawCanvas).trim() : '';
      if (resolvedCanvasId.indexOf('urn:sempkm:canvas:') === 0) {
        var parts = resolvedCanvasId.split(':');
        resolvedCanvasId = parts[parts.length - 1] || 'default';
      }
      root.__sempkmCanvasDeepLink = {
        canvasId: resolvedCanvasId || 'default',
        nodeId: rawNode ? String(rawNode) : '',
        frameId: rawFrame ? String(rawFrame) : '',
        trailId: rawTrail ? String(rawTrail) : '',
      };

      var openDeepLinkedCanvas = function () {
        var dl = root.__sempkmCanvasDeepLink;
        if (!dl) return;
        if (root.SemPKM && typeof root.SemPKM.openCanvasTab === 'function' && root.SemPKM._dockview) {
          var sid = dl.canvasId && dl.canvasId !== 'default' ? dl.canvasId : '';
          root.SemPKM.openCanvasTab(sid);
          return;
        }
        setTimeout(openDeepLinkedCanvas, 60);
      };
      if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') {
          document.addEventListener('DOMContentLoaded', function () { setTimeout(openDeepLinkedCanvas, 30); }, { once: true });
        } else {
          setTimeout(openDeepLinkedCanvas, 30);
        }
      }
    } catch (_) {}
  })();

  var _instances = new Map(); // rootEl -> instance
  var _activeInstance = null;
  var _modulesReadyPromise = null;

  function _hasAllModules() {
    var m = root.__SemPKMCanvasModules;
    return !!(m && m.state && m.viewport && m.edges && m.nodes && m.embeds && m.engine);
  }

  /**
   * In dev mode (unbundled /js/canvas.js), load all modular helpers strictly
   * in order with `async = false` so they are ready before user interaction.
   */
  function _ensureModulesLoaded() {
    if (_hasAllModules()) return Promise.resolve(root.__SemPKMCanvasModules);
    if (_modulesReadyPromise) return _modulesReadyPromise;

    if (typeof document === 'undefined' || !document.head) {
      return Promise.reject(new Error('[SemPKMCanvas] Submodules not loaded'));
    }

    _modulesReadyPromise = new Promise(function (resolve, reject) {
      var remaining = SUBMODULE_PATHS.length;
      var failed = false;

      for (var i = 0; i < SUBMODULE_PATHS.length; i++) {
        var src = SUBMODULE_PATHS[i];
        var existing = document.querySelector('script[data-sempkm-canvas-mod="' + src + '"]');
        if (existing) {
          remaining--;
          if (remaining === 0) resolve(root.__SemPKMCanvasModules);
          continue;
        }
        var s = document.createElement('script');
        s.src = src;
        s.async = false;
        s.setAttribute('data-sempkm-canvas-mod', src);
        s.onload = function () {
          remaining--;
          if (remaining === 0 && !failed) {
            resolve(root.__SemPKMCanvasModules);
          }
        };
        s.onerror = function (err) {
          if (!failed) {
            failed = true;
            reject(err);
          }
        };
        document.head.appendChild(s);
      }
    });

    return _modulesReadyPromise;
  }

  // Kick off dev-mode submodule preloading immediately at page boot
  if (!_hasAllModules() && typeof document !== 'undefined' && document.head) {
    _ensureModulesLoaded().catch(function (err) {
      if (typeof console !== 'undefined' && console.warn) {
        console.warn('[SemPKMCanvas] Dev module preload failed:', err);
      }
    });
  }

  function _getDeps() {
    var m = root.__SemPKMCanvasModules || {};
    return {
      state: m.state,
      viewport: m.viewport,
      edges: m.edges,
      nodes: m.nodes,
      embeds: m.embeds,
      engine: m.engine,
      getActiveInstance: function () { return _activeInstance; },
    };
  }

  function _resolveInstance(elOrNothing) {
    if (elOrNothing && elOrNothing.closest) {
      var host = elOrNothing.closest('sempkm-island[island="spatial-canvas"]')
        || elOrNothing.closest('.canvas-page')
        || elOrNothing.closest('.spatial-canvas-root');
      if (host) {
        var rootEl = host.classList && host.classList.contains('spatial-canvas-root')
          ? host
          : host.querySelector('.spatial-canvas-root');
        if (rootEl && _instances.has(rootEl)) {
          var inst = _instances.get(rootEl);
          _activeInstance = inst;
          return inst;
        }
      }
    }
    if (_activeInstance && _activeInstance.state && _activeInstance.state.mounted) {
      return _activeInstance;
    }
    // Fall back to any mounted instance
    var first = null;
    _instances.forEach(function (inst) {
      if (!first && inst && inst.state && inst.state.mounted) first = inst;
    });
    if (first) {
      _activeInstance = first;
      return first;
    }
    return null;
  }

  function _mountHostSync(hostEl, props, ctx) {
    var rootEl = (hostEl && hostEl.classList && hostEl.classList.contains('spatial-canvas-root'))
      ? hostEl
      : (hostEl ? hostEl.querySelector('.spatial-canvas-root') : null);
    if (!rootEl) return null;

    // Idempotent: if already mounted on this rootEl, keep existing instance
    if (_instances.has(rootEl)) {
      var existing = _instances.get(rootEl);
      if (existing && existing.state && existing.state.mounted) {
        _activeInstance = existing;
        return existing;
      }
      _instances.delete(rootEl);
    }

    var deps = _getDeps();
    var inst = deps.engine.createCanvasInstance(hostEl, props || {}, ctx || null, deps);
    if (!inst) return null;

    inst.setOnFocus(function (focused) {
      _activeInstance = focused;
    });

    _instances.set(rootEl, inst);
    _activeInstance = inst;

    var origDestroy = inst.destroy;
    inst.destroy = function () {
      origDestroy();
      _instances.delete(rootEl);
      if (_activeInstance === inst) {
        _activeInstance = null;
        _instances.forEach(function (other) {
          if (!_activeInstance && other && other.state && other.state.mounted) {
            _activeInstance = other;
          }
        });
      }
    };
    inst.unmount = inst.destroy;

    // Backward-compatible Dockview cleanup hook for primary tab
    if (rootEl.id && root.SemPKM && typeof root.SemPKM.registerCleanup === 'function') {
      root.SemPKM.registerCleanup(rootEl.id, function () {
        inst.destroy();
      });
    }

    return inst;
  }

  function _islandMount(el, props, ctx) {
    if (_hasAllModules()) {
      return _mountHostSync(el, props, ctx);
    }
    return _ensureModulesLoaded().then(function () {
      if (ctx && ctx.signal && ctx.signal.aborted) return null;
      return _mountHostSync(el, props, ctx);
    });
  }

  // Register <sempkm-island island="spatial-canvas"> when island-host.js is present
  if (root.SemPKM && root.SemPKM.islands && typeof root.SemPKM.islands.register === 'function') {
    root.SemPKM.islands.register('spatial-canvas', { mount: _islandMount });
  }

  /**
   * Programmatic mount fallback (for legacy callers, direct calls, or tests
   * running without <sempkm-island>).
   */
  function mount(targetEl) {
    var host = targetEl
      || (typeof document !== 'undefined' && (
        document.querySelector('sempkm-island[island="spatial-canvas"]')
        || document.querySelector('.canvas-page')
        || document.querySelector('.spatial-canvas-root')
      ));
    if (!host) return null;
    if (_hasAllModules()) {
      return _mountHostSync(host, {}, null);
    }
    return _ensureModulesLoaded().then(function () {
      return _mountHostSync(host, {}, null);
    });
  }

  function unmount(targetEl) {
    var inst = _resolveInstance(targetEl);
    if (inst) inst.destroy();
  }

  // Public backward-compatible facade proxying to the active focused canvas instance
  var facade = {
    GRID: 24,
    MAX_EMBEDS: 8,
    mount: mount,
    unmount: unmount,
    zoomIn: function (el) { var i = _resolveInstance(el); if (i) i.zoomIn(); },
    zoomOut: function (el) { var i = _resolveInstance(el); if (i) i.zoomOut(); },
    resetView: function (el) { var i = _resolveInstance(el); if (i) i.resetView(); },
    fitView: function (el) { var i = _resolveInstance(el); if (i) i.fitView(); },
    save: function (el) { var i = _resolveInstance(el); return i ? i.save() : undefined; },
    saveAs: function (nameOrEl) {
      if (typeof nameOrEl === 'string') {
        var i = _resolveInstance();
        return i ? i.saveAs(nameOrEl) : Promise.resolve(null);
      }
      var inst = _resolveInstance(nameOrEl);
      return inst ? inst.saveAs() : Promise.resolve(null);
    },
    load: function (el) { var i = _resolveInstance(el); return i ? i.load() : undefined; },
    loadSession: function (sessionId, el) { var i = _resolveInstance(el); return i ? i.loadSession(sessionId) : undefined; },
    deleteSession: function (sessionId, el) { var i = _resolveInstance(el); return i ? i.deleteSession(sessionId) : Promise.resolve(false); },
    renameSession: function (sessionId, newName, el) { var i = _resolveInstance(el); return i ? i.renameSession(sessionId, newName) : Promise.resolve(false); },
    exportState: function (el) { var i = _resolveInstance(el); return i ? i.exportState() : { nodes: [], edges: [], viewport: { x: 0, y: 0, zoom: 1 }, expandProvenance: {} }; },
    importState: function (doc, el) { var i = _resolveInstance(el); if (i) i.importState(doc); },
    addEmbed: function (config, x, y, el) { var i = _resolveInstance(el); return i ? i.addEmbed(config, x, y) : false; },
    openEmbedPicker: function (anchorEl) { var i = _resolveInstance(anchorEl); if (i) i.openEmbedPicker(anchorEl); },
    undo: function (el) { var i = _resolveInstance(el); return i ? i.undo() : false; },
    redo: function (el) { var i = _resolveInstance(el); return i ? i.redo() : false; },
    flipNode: function (nodeId, el) { var i = _resolveInstance(el); if (i) i.flipNode(nodeId); },
    createDraft: function (opts, el) { var i = _resolveInstance(el); return i ? i.createDraft(opts) : null; },
    createSticky: function (opts, el) { var i = _resolveInstance(el); return i ? i.createSticky(opts) : null; },
    createAiConvo: function (opts, el) { var i = _resolveInstance(el); return i && i.createAiConvo ? i.createAiConvo(opts) : null; },
    createPortal: function (opts, el) { var i = _resolveInstance(el); return i && i.createPortal ? i.createPortal(opts) : null; },
    exportJsonCanvas: function (el) { var i = _resolveInstance(el); return i && i.exportJsonCanvas ? i.exportJsonCanvas() : null; },
    openImportDialog: function (el) { var i = _resolveInstance(el); return i && i.openImportDialog ? i.openImportDialog() : null; },
    openIoMenu: function (anchorEl) { var i = _resolveInstance(anchorEl); return i && i.openIoMenu ? i.openIoMenu(anchorEl) : null; },
    openCreateFramePopover: function (anchorEl) { var i = _resolveInstance(anchorEl); if (i) i.openCreateFramePopover(anchorEl); },
    autoTidy: function (el) { var i = _resolveInstance(el); if (i) i.autoTidy(); },
    setLodTier: function (tier, el) { var i = _resolveInstance(el); if (i) i.setLodTier(tier); },
    toggleMinimap: function (el) { var i = _resolveInstance(el); if (i) i.toggleMinimap(); },
    openSlashPalette: function (el) { var i = _resolveInstance(el); if (i) i.openSlashPalette(); },
    // Pillar A Craft APIs
    selectAll: function (el) { var i = _resolveInstance(el); return i && i.selectAll ? i.selectAll() : 0; },
    copySelection: function (el) { var i = _resolveInstance(el); return i && i.copySelection ? i.copySelection() : null; },
    cutSelection: function (el) { var i = _resolveInstance(el); return i && i.cutSelection ? i.cutSelection() : null; },
    paste: function (opts, el) { var i = _resolveInstance(el); return i && i.paste ? i.paste(opts) : []; },
    duplicateSelection: function (opts, el) { var i = _resolveInstance(el); return i && i.duplicateSelection ? i.duplicateSelection(opts) : []; },
    toggleShelf: function (el) { var i = _resolveInstance(el); return i && i.toggleShelf ? i.toggleShelf() : false; },
    stageToShelf: function (el) { var i = _resolveInstance(el); return i && i.stageToShelf ? i.stageToShelf() : []; },
    placeFromShelf: function (shelfId, wx, wy, el) {
      var worldPos;
      var targetEl = el;
      if (wx && typeof wx === 'object' && typeof wx.x === 'number') {
        worldPos = wx;
        if (!targetEl && wy) targetEl = wy;
      } else if (typeof wx === 'number' && typeof wy === 'number') {
        worldPos = { x: wx, y: wy };
      } else if (wx && typeof wx !== 'number') {
        targetEl = wx;
      }
      var i = _resolveInstance(targetEl);
      return i && i.placeFromShelf ? i.placeFromShelf(shelfId, worldPos) : null;
    },
    getShelfItems: function (el) { var i = _resolveInstance(el); return i && i.getShelfItems ? i.getShelfItems() : []; },
    alignSelection: function (mode, el) { var i = _resolveInstance(el); return i && i.alignSelection ? i.alignSelection(mode) : false; },
    distributeSelection: function (axis, el) { var i = _resolveInstance(el); return i && i.distributeSelection ? i.distributeSelection(axis) : false; },
    tidySelection: function (el) { var i = _resolveInstance(el); return i && i.tidySelection ? i.tidySelection() : 0; },
    bringForward: function (el) { var i = _resolveInstance(el); return i && i.changeZIndex ? i.changeZIndex('forward') : false; },
    bringToFront: function (el) { var i = _resolveInstance(el); return i && i.changeZIndex ? i.changeZIndex('front') : false; },
    sendBackward: function (el) { var i = _resolveInstance(el); return i && i.changeZIndex ? i.changeZIndex('backward') : false; },
    sendToBack: function (el) { var i = _resolveInstance(el); return i && i.changeZIndex ? i.changeZIndex('back') : false; },
    toggleLockSelection: function (locked, el) { var i = _resolveInstance(el); return i && i.toggleLockSelection ? i.toggleLockSelection(locked) : false; },
    groupSelection: function (el) { var i = _resolveInstance(el); return i && i.groupSelection ? i.groupSelection() : null; },
    ungroupSelection: function (el) { var i = _resolveInstance(el); return i && i.ungroupSelection ? i.ungroupSelection() : false; },
    openArrangeMenu: function (anchorEl) { var i = _resolveInstance(anchorEl); return i && i.openArrangeMenu ? i.openArrangeMenu(anchorEl) : null; },
    toggleFind: function (el) { var i = _resolveInstance(el); return i && i.toggleFind ? i.toggleFind() : false; },
    openFind: function (el) { var i = _resolveInstance(el); return i && i.openFind ? i.openFind() : null; },
    zoomToSelection: function (el) { var i = _resolveInstance(el); return i && i.zoomToSelection ? i.zoomToSelection() : false; },
    toggleOutline: function (el) { var i = _resolveInstance(el); return i && i.toggleOutline ? i.toggleOutline() : false; },
    selectEdge: function (edgeId, el) { var i = _resolveInstance(el); if (i && i.selectEdge) i.selectEdge(edgeId); },
    hideEdgeOnCanvas: function (edgeIdOrObj, el) { var i = _resolveInstance(el); return i && i.hideEdgeOnCanvas ? i.hideEdgeOnCanvas(edgeIdOrObj) : false; },
    deleteEdgeFromGraph: function (edgeIdOrObj, el) { var i = _resolveInstance(el); return i && i.deleteEdgeFromGraph ? i.deleteEdgeFromGraph(edgeIdOrObj) : Promise.resolve(false); },
    getCullingStats: function (el) { var i = _resolveInstance(el); return i && i.getCullingStats ? i.getCullingStats() : null; },
    // Pillar B Vocabulary, Annotation Arrows, Proto-Types, Mermaid & Export APIs
    createShape: function (opts, el) { var i = _resolveInstance(el); return i && i.createShape ? i.createShape(opts) : null; },
    createTextNode: function (opts, el) { var i = _resolveInstance(el); return i && i.createTextNode ? i.createTextNode(opts) : null; },
    createLinkNode: function (opts, el) { var i = _resolveInstance(el); return i && i.createLinkNode ? i.createLinkNode(opts) : null; },
    createFileNode: function (opts, el) { var i = _resolveInstance(el); return i && i.createFileNode ? i.createFileNode(opts) : null; },
    createImageNode: function (opts, el) { var i = _resolveInstance(el); return i && i.createImageNode ? i.createImageNode(opts) : null; },
    pasteMermaid: function (text, opts, el) { var i = _resolveInstance(el); return i && i.pasteMermaid ? i.pasteMermaid(text, opts) : null; },
    parseMermaid: function (text) {
      var v = typeof window !== 'undefined' ? window.SemPKMCanvasVocab : null;
      return v && v.parseMermaidFlowchart ? v.parseMermaidFlowchart(text) : null;
    },
    exportSvg: function (opts, el) { var i = _resolveInstance(el); return i && i.exportSvg ? i.exportSvg(opts) : ''; },
    exportPng: function (opts, el) { var i = _resolveInstance(el); return i && i.exportPng ? i.exportPng(opts) : Promise.resolve(false); },
    copyAsPng: function (opts, el) { var i = _resolveInstance(el); return i && i.copyAsPng ? i.copyAsPng(opts) : Promise.resolve(false); },
    getProtoShapes: function (el) { var i = _resolveInstance(el); return i && i.getProtoShapes ? i.getProtoShapes() : Promise.resolve([]); },
    upgradeAnnotationEdge: function (edgeId, screenX, screenY, el) {
      var i = _resolveInstance(el);
      return i && i.upgradeAnnotationEdge ? i.upgradeAnnotationEdge(edgeId, screenX, screenY) : false;
    },
    // Pillar C Semantic Lens, Card Fields, Edge Filters, Frame Layouts & Subgraph Auto-Layout APIs
    toggleLens: function (lensName, enabled, el) {
      var i = _resolveInstance(el);
      return i && i.toggleLens ? i.toggleLens(lensName, enabled) : false;
    },
    evaluateRules: function (el) {
      var i = _resolveInstance(el);
      return i && i.evaluateRules ? i.evaluateRules() : Promise.resolve(null);
    },
    openLensPanel: function (tab, el) {
      var i = _resolveInstance(el);
      return i && i.openLensPanel ? i.openLensPanel(tab) : null;
    },
    setEdgeFilter: function (patch, el) {
      var i = _resolveInstance(el);
      if (i && i.setEdgeFilter) i.setEdgeFilter(patch);
    },
    togglePredicateFilter: function (predicateIri, visible, el) {
      var i = _resolveInstance(el);
      if (i && i.togglePredicateFilter) i.togglePredicateFilter(predicateIri, visible);
    },
    applyFrameLayout: function (frameIdOrObj, layoutName, opts, el) {
      var i = _resolveInstance(el);
      return i && i.applyFrameLayout ? i.applyFrameLayout(frameIdOrObj, layoutName, opts) : null;
    },
    autoLayoutSubgraph: function (opts, el) {
      var i = _resolveInstance(el);
      return i && i.autoLayoutSubgraph ? i.autoLayoutSubgraph(opts) : null;
    },
    // Pillar D & E Formalize & Narrate APIs
    toggleStructureLens: function (enabled, el) {
      var i = _resolveInstance(el);
      return i && i.toggleStructureLens ? i.toggleStructureLens(enabled) : Promise.resolve([]);
    },
    acceptStructureCandidate: function (candidateId, action, el) {
      var i = _resolveInstance(el);
      return i && i.acceptStructureCandidate ? i.acceptStructureCandidate(candidateId, action) : Promise.resolve(null);
    },
    confirmTentativeAssert: function (nodeId, el) {
      var i = _resolveInstance(el);
      return i && i.confirmTentativeAssert ? i.confirmTentativeAssert(nodeId) : Promise.resolve(false);
    },
    batchPromote: function (opts, el) {
      var i = _resolveInstance(el);
      return i && i.batchPromote ? i.batchPromote(opts) : Promise.resolve(null);
    },
    extractPropertyToChip: function (opts, el) {
      var i = _resolveInstance(el);
      return i && i.extractPropertyToChip ? i.extractPropertyToChip(opts) : Promise.resolve(null);
    },
    openFormalizePanel: function (tab, el) {
      var i = _resolveInstance(el);
      return i && i.openFormalizePanel ? i.openFormalizePanel(tab) : null;
    },
    createDiscourseCanvas: function (opts, el) {
      var i = _resolveInstance(el);
      return i && i.createDiscourseCanvas ? i.createDiscourseCanvas(opts) : Promise.resolve(null);
    },
    playTrail: function (trailId, startIndex, el) {
      var i = _resolveInstance(el);
      return i && i.playTrail ? i.playTrail(trailId, startIndex) : false;
    },
    playFirstTrail: function (el) {
      var i = _resolveInstance(el);
      return i && i.playFirstTrail ? i.playFirstTrail() : false;
    },
    stepTrail: function (delta, el) {
      var i = _resolveInstance(el);
      return i && i.stepTrail ? i.stepTrail(delta) : false;
    },
    stopTrailPlayer: function (el) {
      var i = _resolveInstance(el);
      return i && i.stopTrailPlayer ? i.stopTrailPlayer() : false;
    },
    saveTrail: function (trailPayload, el) {
      var i = _resolveInstance(el);
      return i && i.saveTrail ? i.saveTrail(trailPayload) : Promise.resolve([]);
    },
    linearizeToMarkdown: function (opts, el) {
      var i = _resolveInstance(el);
      return i && i.linearizeToMarkdown ? i.linearizeToMarkdown(opts) : Promise.resolve(null);
    },
    importOutlineToTree: function (markdown, opts, el) {
      var i = _resolveInstance(el);
      return i && i.importOutlineToTree ? i.importOutlineToTree(markdown, opts) : Promise.resolve(null);
    },
    createSnapshot: function (name, el) {
      var i = _resolveInstance(el);
      return i && i.createSnapshot ? i.createSnapshot(name) : Promise.resolve(null);
    },
    restoreSnapshot: function (snapId, el) {
      var i = _resolveInstance(el);
      return i && i.restoreSnapshot ? i.restoreSnapshot(snapId) : Promise.resolve(null);
    },
    toggleSinceLastVisit: function (enabled, el) {
      var i = _resolveInstance(el);
      return i && i.toggleSinceLastVisit ? i.toggleSinceLastVisit(enabled) : Promise.resolve(null);
    },
    focusDeepLinkTarget: function (target, el) {
      var i = _resolveInstance(el);
      return i && i.focusDeepLinkTarget ? i.focusDeepLinkTarget(target) : false;
    },
    // NG-5 Pillar F & Later APIs
    openSourceExcerpts: function (el) {
      var i = _resolveInstance(el);
      return i && i.openSourceExcerpts ? i.openSourceExcerpts() : null;
    },
    placeSourceExcerpt: function (excerpt, opts, el) {
      var i = _resolveInstance(el);
      return i && i.placeSourceExcerpt ? i.placeSourceExcerpt(excerpt, opts) : null;
    },
    narrowToSection: function (nodeId, heading, el) {
      var i = _resolveInstance(el);
      return i && i.narrowToSection ? i.narrowToSection(nodeId, heading) : Promise.resolve(null);
    },
    acceptTentativeBatch: function (batchIdOrNodeId, el) {
      var i = _resolveInstance(el);
      return i && i.acceptTentativeBatch ? i.acceptTentativeBatch(batchIdOrNodeId) : 0;
    },
    dismissTentativeBatch: function (batchIdOrNodeId, el) {
      var i = _resolveInstance(el);
      return i && i.dismissTentativeBatch ? i.dismissTentativeBatch(batchIdOrNodeId) : 0;
    },
    runLensFrame: function (opts, el) {
      var i = _resolveInstance(el);
      return i && i.runLensFrame ? i.runLensFrame(opts) : Promise.resolve(null);
    },
    fetchNudges: function (el) {
      var i = _resolveInstance(el);
      return i && i.fetchNudges ? i.fetchNudges() : Promise.resolve([]);
    },
    dismissNudge: function (nudgeId, el) {
      var i = _resolveInstance(el);
      return i && i.dismissNudge ? i.dismissNudge(nudgeId) : false;
    },
    generateDiagram: function (opts, el) {
      var i = _resolveInstance(el);
      return i && i.generateDiagram ? i.generateDiagram(opts) : Promise.resolve(null);
    },
    toggleMacroClusters: function (forceVal, el) {
      var i = _resolveInstance(el);
      return i && i.toggleMacroClusters ? i.toggleMacroClusters(forceVal) : false;
    },
    stepDownMacroCluster: function (clusterKey, el) {
      var i = _resolveInstance(el);
      return i && i.stepDownMacroCluster ? i.stepDownMacroCluster(clusterKey) : false;
    },
    openTimelineScrubber: function (el) {
      var i = _resolveInstance(el);
      return i && i.openTimelineScrubber ? i.openTimelineScrubber() : null;
    },
    toggleInkMode: function (enabled, el) {
      var i = _resolveInstance(el);
      return i && i.toggleInkMode ? i.toggleInkMode(enabled) : false;
    },
    setInkTool: function (tool, el) {
      var i = _resolveInstance(el);
      if (i && i.setInkTool) i.setInkTool(tool);
    },
    addInkStroke: function (stroke, el) {
      var i = _resolveInstance(el);
      return i && i.addInkStroke ? i.addInkStroke(stroke) : null;
    },
    getActiveInstance: function () { return _resolveInstance(); },
    _getInstances: function () { return _instances; },
  };

  root.SemPKMCanvas = facade;

  // Fallback htmx:afterSwap hook if <sempkm-island> custom element wasn't registered
  if (typeof document !== 'undefined' && document.body) {
    document.body.addEventListener('htmx:afterSwap', function (event) {
      if (!event || !event.target || !event.target.querySelector) return;
      if (root.SemPKM && root.SemPKM.islands && root.SemPKM.islands.has('spatial-canvas')) {
        // <sempkm-island> handles mount & teardown automatically
        return;
      }
      var page = event.target.querySelector('.canvas-page');
      if (page) mount(page);
    });
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = facade;
  }
})(typeof window !== 'undefined' ? window : globalThis);
