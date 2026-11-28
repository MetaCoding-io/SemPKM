/**
 * SemPKM Spatial Canvas — State, Serialization, Undo/Redo & Debounced Auto-Save
 *
 * Preserves 100% of v1 E2E serialization invariants:
 *   - Regular RDF nodes omit `nodeType` and `embedConfig`
 *   - Unresized nodes omit `width` and `height` (260px CSS default)
 *   - `showProperties` omitted when false
 *   - `marginNotes` omitted when empty
 *   - `storage` omitted when default ('rdf')
 */
(function (root) {
  'use strict';

  var GRID = 24;
  var MAX_EMBEDS = 8;
  var MAX_HISTORY = 40;
  var AUTOSAVE_DEBOUNCE_MS = 2000;

  function snapToGrid(value) {
    return Math.round(value / GRID) * GRID;
  }

  function createState(canvasId, sessionId) {
    return {
      instanceId: 'c' + Math.random().toString(36).slice(2, 9),
      mounted: false,
      visible: true,
      scale: 1,
      minScale: 0.3,
      maxScale: 2.5,
      translateX: 0,
      translateY: 0,
      isPanning: false,
      panStartX: 0,
      panStartY: 0,
      nodeDragId: null,
      nodeDragOffsetX: 0,
      nodeDragOffsetY: 0,
      nodeDragStartX: 0,
      nodeDragStartY: 0,
      nodeDragMoved: false,
      resizingNodeId: null,
      resizeStartX: 0,
      resizeStartY: 0,
      resizeStartWidth: 0,
      resizeStartHeight: 0,
      resizeHandleType: null,
      nodes: [],
      edges: [],
      expandProvenance: {},
      canvasId: canvasId || 'default',
      initialSessionId: sessionId || null,
      isSaving: false,
      currentSessionId: sessionId || null,
      selectedNodeId: null,
      editingNodeId: null,
      propertyCache: {},
      bodyLoaded: {},
      nodeMetaRequested: {},
      // Incremental DOM element maps
      nodeElements: new Map(),
      embedElements: new Map(),
      flipTimers: new Map(),
      // DOM refs
      hostEl: null,
      rootEl: null,
      viewport: null,
      layer: null,
      embedLayer: null,
      svgEl: null,
      svgWorldG: null,
      // History & autosave
      undoStack: [],
      redoStack: [],
      autosaveTimer: null,
      saveStatus: 'idle',
      lastSavedJson: '',
      // Animation frame coalescing
      edgeRafId: null,
      edgeUpdatePending: false,
      // Markdown wikilink lookup cache
      wikiLinkTitleMap: {},
      resolvedWikiLinks: {},
      // Embed picker per-instance state
      embedPickerEl: null,
      embedPickerActiveTab: 'views',
      embedPickerOutsideHandler: null,
      // Drag-and-drop fallback
      lastDragOverCanvas: null,
    };
  }

  function findNode(state, id) {
    for (var i = 0; i < state.nodes.length; i++) {
      if (state.nodes[i].id === id) return state.nodes[i];
    }
    return null;
  }

  function nodesSpatialOrder(state) {
    return state.nodes.slice().sort(function (a, b) {
      if (a.y !== b.y) return a.y - b.y;
      return a.x - b.x;
    });
  }

  /**
   * Serialize canvas state with strict E2E backward-compatibility invariants.
   */
  function getDocument(state) {
    return {
      nodes: state.nodes.map(function (n) {
        var serialized = {
          id: n.id,
          title: n.title,
          uri: n.uri,
          x: n.x,
          y: n.y,
          markdown: n.markdown || '',
          collapsed: !!n.collapsed,
        };
        // Only serialize width/height when explicitly set (resized or embed)
        if (n.width !== undefined && n.width !== null) serialized.width = n.width;
        if (n.height !== undefined && n.height !== null) serialized.height = n.height;
        // Omit showProperties when false
        if (n.showProperties) serialized.showProperties = true;
        // Omit marginNotes when empty
        if (typeof n.marginNotes === 'string' && n.marginNotes.length > 0) {
          serialized.marginNotes = n.marginNotes;
        }
        // Omit nodeType/embedConfig on regular RDF nodes
        if (n.nodeType) serialized.nodeType = n.nodeType;
        if (n.embedConfig) serialized.embedConfig = n.embedConfig;
        // Omit storage when default ('rdf')
        if (n.storage && n.storage !== 'rdf') serialized.storage = n.storage;
        // Optional semantic metadata (present only if populated)
        if (n.typeIri) serialized.typeIri = n.typeIri;
        if (n.typeLabel) serialized.typeLabel = n.typeLabel;
        if (n.typeIcon) serialized.typeIcon = n.typeIcon;
        if (n.typeColor) serialized.typeColor = n.typeColor;
        return serialized;
      }),
      edges: state.edges.map(function (e) {
        var edgeObj = {
          id: e.id,
          source: e.source,
          target: e.target,
          label: e.label || '',
        };
        if (e.inferred) edgeObj.inferred = true;
        if (e.mirrored) edgeObj.mirrored = true;
        if (e.wikilink) edgeObj.wikilink = true;
        if (e.predicate) edgeObj.predicate = e.predicate;
        return edgeObj;
      }),
      viewport: {
        x: state.translateX,
        y: state.translateY,
        zoom: state.scale,
      },
      expandProvenance: deepClone(state.expandProvenance || {}),
    };
  }

  /**
   * Deserialize a v1 or v2.1 canvas document into state.
   */
  function normalizeDocument(state, doc) {
    if (!doc || typeof doc !== 'object') return false;
    if (Array.isArray(doc.nodes)) {
      state.nodes = doc.nodes.map(function (n) {
        var node = {
          id: String(n.id || ''),
          title: String(n.title || n.id || 'Untitled'),
          uri: String(n.uri || n.id || ''),
          x: Number(n.x || 0),
          y: Number(n.y || 0),
          markdown: String(n.markdown || ''),
          collapsed: !!n.collapsed,
        };
        if (n.width !== undefined && n.width !== null) node.width = Number(n.width);
        if (n.height !== undefined && n.height !== null) node.height = Number(n.height);
        if (n.showProperties) node.showProperties = true;
        if (typeof n.marginNotes === 'string' && n.marginNotes.length > 0) {
          node.marginNotes = n.marginNotes;
        }
        if (n.nodeType) node.nodeType = n.nodeType;
        if (n.embedConfig) node.embedConfig = deepClone(n.embedConfig);
        if (n.storage && n.storage !== 'rdf') node.storage = n.storage;
        // Additive M-C1 metadata (camelCase or snake_case tolerant)
        var typeIri = n.typeIri || n.type_iri;
        var typeLabel = n.typeLabel || n.type_label;
        var typeIcon = n.typeIcon || n.type_icon || n.icon;
        var typeColor = n.typeColor || n.type_color || n.color;
        if (typeIri) node.typeIri = String(typeIri);
        if (typeLabel) node.typeLabel = String(typeLabel);
        if (typeIcon) node.typeIcon = String(typeIcon);
        if (typeColor) node.typeColor = String(typeColor);
        return node;
      });
    }
    if (Array.isArray(doc.edges)) {
      state.edges = doc.edges.map(function (e) {
        var edge = {
          id: String(e.id || (e.source + '->' + e.target)),
          source: String(e.source || ''),
          target: String(e.target || ''),
          label: String(e.label || ''),
        };
        if (e.inferred) edge.inferred = true;
        if (e.mirrored) edge.mirrored = true;
        if (e.wikilink) edge.wikilink = true;
        if (e.predicate) edge.predicate = String(e.predicate);
        return edge;
      });
    }
    if (doc.viewport && typeof doc.viewport === 'object') {
      state.translateX = Number(doc.viewport.x || 0);
      state.translateY = Number(doc.viewport.y || 0);
      state.scale = Number(doc.viewport.zoom || 1);
    }
    state.expandProvenance = deepClone(doc.expandProvenance || {});
    return true;
  }

  function deepClone(obj) {
    try {
      return JSON.parse(JSON.stringify(obj));
    } catch (_) {
      return obj;
    }
  }

  /**
   * Snapshot for undo/redo (excludes transient viewport pan/zoom so Ctrl+Z
   * undoes actual graph/card mutations rather than small pans).
   */
  function createHistorySnapshot(state) {
    var doc = getDocument(state);
    return JSON.stringify({
      nodes: doc.nodes,
      edges: doc.edges,
      expandProvenance: doc.expandProvenance,
    });
  }

  function resetHistory(state) {
    state.undoStack = [createHistorySnapshot(state)];
    state.redoStack = [];
  }

  function pushHistory(state) {
    var snap = createHistorySnapshot(state);
    var top = state.undoStack.length > 0 ? state.undoStack[state.undoStack.length - 1] : null;
    if (snap === top) return false;
    state.undoStack.push(snap);
    if (state.undoStack.length > MAX_HISTORY) {
      state.undoStack.shift();
    }
    state.redoStack = [];
    return true;
  }

  function canUndo(state) {
    return state.undoStack.length > 1;
  }

  function canRedo(state) {
    return state.redoStack.length > 0;
  }

  function undo(state) {
    if (!canUndo(state)) return null;
    var current = state.undoStack.pop();
    state.redoStack.push(current);
    var prevJson = state.undoStack[state.undoStack.length - 1];
    try {
      return JSON.parse(prevJson);
    } catch (_) {
      return null;
    }
  }

  function redo(state) {
    if (!canRedo(state)) return null;
    var nextJson = state.redoStack.pop();
    state.undoStack.push(nextJson);
    try {
      return JSON.parse(nextJson);
    } catch (_) {
      return null;
    }
  }

  function cancelAutoSave(state) {
    if (state.autosaveTimer) {
      clearTimeout(state.autosaveTimer);
      state.autosaveTimer = null;
    }
  }

  function scheduleAutoSave(state, saveFn, updatePillFn) {
    cancelAutoSave(state);
    if (!state.currentSessionId) {
      state.saveStatus = 'unsaved';
      if (updatePillFn) updatePillFn(state, 'unsaved');
      return;
    }
    state.saveStatus = 'unsaved';
    if (updatePillFn) updatePillFn(state, 'unsaved');
    state.autosaveTimer = setTimeout(function () {
      state.autosaveTimer = null;
      if (!state.mounted || !state.currentSessionId) return;
      if (typeof saveFn === 'function') {
        saveFn({ silent: true, isAutoSave: true });
      }
    }, AUTOSAVE_DEBOUNCE_MS);
  }

  var api = {
    GRID: GRID,
    MAX_EMBEDS: MAX_EMBEDS,
    MAX_HISTORY: MAX_HISTORY,
    AUTOSAVE_DEBOUNCE_MS: AUTOSAVE_DEBOUNCE_MS,
    snapToGrid: snapToGrid,
    createState: createState,
    findNode: findNode,
    nodesSpatialOrder: nodesSpatialOrder,
    getDocument: getDocument,
    normalizeDocument: normalizeDocument,
    deepClone: deepClone,
    createHistorySnapshot: createHistorySnapshot,
    resetHistory: resetHistory,
    pushHistory: pushHistory,
    canUndo: canUndo,
    canRedo: canRedo,
    undo: undo,
    redo: redo,
    cancelAutoSave: cancelAutoSave,
    scheduleAutoSave: scheduleAutoSave,
  };

  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.state = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
