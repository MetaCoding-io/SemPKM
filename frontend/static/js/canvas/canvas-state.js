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

  var CANVAS_COLOR_CSS_MAP = {
    '1': 'var(--canvas-color-1)',
    '2': 'var(--canvas-color-2)',
    '3': 'var(--canvas-color-3)',
    '4': 'var(--canvas-color-4)',
    '5': 'var(--canvas-color-5)',
    '6': 'var(--canvas-color-6)',
    red: 'var(--canvas-color-1)',
    rose: 'var(--canvas-color-1)',
    crimson: 'var(--canvas-color-1)',
    orange: 'var(--canvas-color-2)',
    amber: 'var(--canvas-color-3)',
    yellow: 'var(--canvas-color-3)',
    gold: 'var(--canvas-color-3)',
    green: 'var(--canvas-color-4)',
    emerald: 'var(--canvas-color-4)',
    teal: 'var(--canvas-color-5)',
    cyan: 'var(--canvas-color-5)',
    aqua: 'var(--canvas-color-5)',
    blue: 'var(--canvas-color-blue)',
    sky: 'var(--canvas-color-blue)',
    violet: 'var(--canvas-color-6)',
    purple: 'var(--canvas-color-6)',
    indigo: 'var(--canvas-color-6)',
    magenta: 'var(--canvas-color-6)',
  };

  function resolveCanvasColorCss(rawColor) {
    if (!rawColor || typeof rawColor !== 'string') return '';
    var trimmed = rawColor.trim();
    if (!trimmed) return '';
    if (/^#(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(trimmed)) {
      return trimmed;
    }
    var lower = trimmed.toLowerCase();
    if (lower === 'slate' || lower === 'gray' || lower === 'grey' || lower === 'neutral') {
      return '';
    }
    return CANVAS_COLOR_CSS_MAP[lower] || '';
  }

  function normalizeIri(value) {
    if (value == null) return '';
    var s = String(value).trim();
    if (s.length >= 2 && s.charAt(0) === '<' && s.charAt(s.length - 1) === '>') {
      s = s.slice(1, -1).trim();
    }
    return s;
  }

  function createState(canvasId, sessionId) {
    return {
      instanceId: 'c' + Math.random().toString(36).slice(2, 9),
      mounted: false,
      visible: true,
      scale: 1,
      minScale: 0.2,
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
      frames: [],
      expandProvenance: {},
      canvasId: canvasId || 'default',
      initialSessionId: sessionId || null,
      isSaving: false,
      revision: null,
      currentSessionId: sessionId || null,
      selectedNodeId: null,
      selectedNodeIds: new Set(),
      selectedEdgeId: null,
      selectedEdgeIds: new Set(),
      hiddenEdges: new Set(),
      editingNodeId: null,
      editingEdgeId: null,
      lod: 'meso',
      minimapVisible: true,
      portDrag: null,
      edgeEndpointDrag: null,
      edgeWaypointDrag: null,
      edgeLabelDrag: null,
      marquee: null,
      // Craft UI & Culling state
      findOpen: false,
      findQuery: '',
      findMatches: [],
      findMatchIndex: -1,
      outlineOpen: false,
      shelfOpen: false,
      nodeSizeCache: {},
      cullingEnabled: 'auto',
      cullingRafId: null,
      cullingStats: null,
      // Multi-select drag initial positions
      multiDragInitialPositions: null,
      // Smart Frame drag/resize/drop-target state
      frameDragId: null,
      frameDragOffsetX: 0,
      frameDragOffsetY: 0,
      frameDragStartX: 0,
      frameDragStartY: 0,
      frameDragInitialX: 0,
      frameDragInitialY: 0,
      frameDragMoved: false,
      frameDragEnclosedNodes: null,
      resizingFrameId: null,
      frameResizeStartX: 0,
      frameResizeStartY: 0,
      frameResizeStartWidth: 0,
      frameResizeStartHeight: 0,
      activeDropTargetFrameId: null,
      // Last known pointer position for `/` slash palette
      lastPointerClientX: null,
      lastPointerClientY: null,
      propertyCache: {},
      bodyLoaded: {},
      nodeMetaRequested: {},
      // Incremental DOM element maps
      nodeElements: new Map(),
      embedElements: new Map(),
      flipTimers: new Map(),
      nodeResizeObserver: null,
      // DOM refs
      hostEl: null,
      rootEl: null,
      viewport: null,
      framesLayer: null,
      layer: null,
      embedLayer: null,
      marqueeEl: null,
      minimapEl: null,
      svgEl: null,
      svgWorldG: null,
      svgPreviewG: null,
      // History & autosave
      undoStack: [],
      redoStack: [],
      undoMeta: [],
      redoMeta: [],
      undoneEventIris: new Set(),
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
      embedPickerKeyHandler: null,
      embedPickerTimerId: null,
      // Drag-and-drop fallback
      lastDragOverCanvas: null,
      // In-flight expand guard
      expandingNodes: {},
      // Ephemeral AI Convo streaming tracker (never serialized)
      streamingConvoIds: {},
      // NG-3 Semantic Lens, Style Rules, Card Fields & Edge Filters
      styleRules: [],
      lenses: [],
      legend: null,
      cardFields: null,
      edgeFilter: null,
      lensPanelOpen: false,
      edgeFilterOpen: false,
      _lensNodeStyles: {},
      _lensEdgeStyles: {},
      _lensRuleResults: [],
      _lensLegendEntries: [],
      _nodePropertiesByIri: {},
      _availablePropertiesByType: {},
      // NG-4 Formalize & Narrate (Pillars D & E)
      trails: [],
      patterns: [],
      focusQuestion: null,
      structureLensActive: false,
      structureCandidates: [],
      structureOverlayLayer: null,
      activeTrailId: null,
      activeTrailStopIndex: 0,
      trailBranchStack: [],
      sinceLastVisitActive: false,
      sinceLastVisitDiff: null,
      deepLinkHighlightId: null,
      embedMode: null,
      // NG-5 Pillar F & Later (Sources, Tentative AI, Macro Clusters, Timeline, Ink)
      opLog: [],
      inkStrokes: [],
      dismissedNudges: [],
      inkMode: false,
      inkTool: 'pen',
      inkColor: '#0d9488',
      inkWidth: 2.5,
      inkLayer: null,
      inkWorldG: null,
      inkPreviewPath: null,
      macroClusterForce: null,
      macroClusterExpandedTypes: new Set(),
      macroClustersLayer: null,
      timelinePreviewIndex: null,
      nudgesList: [],
    };
  }

  function findNode(state, id) {
    for (var i = 0; i < state.nodes.length; i++) {
      if (state.nodes[i].id === id) return state.nodes[i];
    }
    return null;
  }

  function findNodeByIri(state, iri) {
    var target = normalizeIri(iri);
    if (!target) return null;
    var nodes = state.nodes || [];
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!n) continue;
      if (normalizeIri(n.id) === target) return n;
      if (n.uri && normalizeIri(n.uri) === target) return n;
    }
    return null;
  }

  function findFrame(state, id) {
    var frames = state.frames || [];
    for (var i = 0; i < frames.length; i++) {
      if (frames[i].id === id) return frames[i];
    }
    return null;
  }

  function serializeFrame(f) {
    var obj = {
      id: f.id,
      title: f.title || 'Frame',
      mode: f.mode || 'group',
      x: Number(f.x || 0),
      y: Number(f.y || 0),
      width: Number(f.width || 420),
      height: Number(f.height || 300),
    };
    if (f.color) obj.color = f.color;
    if (f.collapsed) obj.collapsed = true;
    if (f.collapsed && typeof f.expandedHeight === 'number') obj.expandedHeight = Number(f.expandedHeight);
    if (f.parentFrameId) obj.parentFrameId = String(f.parentFrameId);
    if (typeof f.zIndex === 'number' && f.zIndex !== 0) obj.zIndex = Math.round(f.zIndex);
    if (f.queryConfig) obj.queryConfig = deepClone(f.queryConfig);
    if (f.assertConfig) obj.assertConfig = deepClone(f.assertConfig);
    if (f.refreshPolicy) obj.refreshPolicy = String(f.refreshPolicy);
    if (f.layout && f.layout !== 'free') obj.layout = String(f.layout);
    if (f.layoutConfig && typeof f.layoutConfig === 'object' && Object.keys(f.layoutConfig).length > 0) {
      obj.layoutConfig = deepClone(f.layoutConfig);
    }
    if (Array.isArray(f.parkingStripIds) && f.parkingStripIds.length > 0) {
      obj.parkingStripIds = f.parkingStripIds.map(String);
    }
    if (Array.isArray(f.ghostedNodeIds) && f.ghostedNodeIds.length > 0) {
      obj.ghostedNodeIds = f.ghostedNodeIds.map(String);
    }
    if (Array.isArray(f.keptNodeIds) && f.keptNodeIds.length > 0) {
      obj.keptNodeIds = f.keptNodeIds.map(String);
    }
    if (f.tentative) obj.tentative = true;
    if (f.provenance) obj.provenance = String(f.provenance);
    if (f.lensMode) obj.lensMode = String(f.lensMode);
    return obj;
  }

  function canonicalEdgeKey(edge) {
    if (!edge) return '';
    if (edge.predicate) {
      return normalizeIri(edge.source) + '|' + normalizeIri(edge.predicate) + '|' + normalizeIri(edge.target);
    }
    return String(edge.id || (edge.source + '->' + edge.target));
  }

  function isEdgeHidden(state, edge) {
    if (!state || !state.hiddenEdges || state.hiddenEdges.size === 0 || !edge) return false;
    if (edge.id && state.hiddenEdges.has(String(edge.id))) return true;
    var canon = canonicalEdgeKey(edge);
    return !!(canon && state.hiddenEdges.has(canon));
  }

  function hideEdge(state, edge) {
    if (!state || !edge) return;
    if (!state.hiddenEdges || typeof state.hiddenEdges.add !== 'function') {
      state.hiddenEdges = new Set();
    }
    if (edge.id) state.hiddenEdges.add(String(edge.id));
    var canon = canonicalEdgeKey(edge);
    if (canon) state.hiddenEdges.add(canon);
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
    var doc = {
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
        // Stage 3 ephemeral / mind-map / promotion fields (omitted when absent)
        if (n.parentId) serialized.parentId = n.parentId;
        if (n.color) serialized.color = n.color;
        if (n.detachedFromUri) serialized.detachedFromUri = n.detachedFromUri;
        if (Array.isArray(n.shaclChips) && n.shaclChips.length > 0) {
          serialized.shaclChips = deepClone(n.shaclChips);
        }
        // Stage 4 additive fields (AI Convo, Nested Portal, htmx Block — omitted on regular RDF nodes)
        if (n.convoMeta && typeof n.convoMeta === 'object') {
          serialized.convoMeta = deepClone(n.convoMeta);
        }
        if (n.portalSessionId) serialized.portalSessionId = String(n.portalSessionId);
        if (n.portalMeta && typeof n.portalMeta === 'object') {
          serialized.portalMeta = deepClone(n.portalMeta);
        }
        if (n.blockType) serialized.blockType = String(n.blockType);
        if (n.blockConfig && typeof n.blockConfig === 'object') {
          serialized.blockConfig = deepClone(n.blockConfig);
        }
        // JSON Canvas 1.0 file/link/image attributes (omitted when absent)
        if (n.file) serialized.file = String(n.file);
        if (n.subpath) serialized.subpath = String(n.subpath);
        if (n.url) serialized.url = String(n.url);
        if (n.imageSrc) serialized.imageSrc = String(n.imageSrc);
        // Optional semantic metadata (present only if populated)
        if (n.typeIri) serialized.typeIri = n.typeIri;
        if (n.typeLabel) serialized.typeLabel = n.typeLabel;
        if (n.typeIcon) serialized.typeIcon = n.typeIcon;
        if (n.typeColor) serialized.typeColor = n.typeColor;
        // Craft v3.0-1 fields (omitted when default/unset)
        if (typeof n.zIndex === 'number' && isFinite(n.zIndex) && n.zIndex !== 0) {
          serialized.zIndex = Math.round(n.zIndex);
        }
        if (n.locked) serialized.locked = true;
        if (n.groupId) serialized.groupId = String(n.groupId);
        // Vocabulary v3.0-2 fields (omitted when unset/None on regular RDF nodes)
        if (n.shape) serialized.shape = String(n.shape);
        if (n.style && typeof n.style === 'object' && Object.keys(n.style).length > 0) {
          serialized.style = deepClone(n.style);
        }
        if (n.mimeType) serialized.mimeType = String(n.mimeType);
        if (n.attachmentId) serialized.attachmentId = String(n.attachmentId);
        if (typeof n.fileSize === 'number' && isFinite(n.fileSize)) {
          serialized.fileSize = Math.round(n.fileSize);
        }
        if (n.styleAttributes && typeof n.styleAttributes === 'object' && Object.keys(n.styleAttributes).length > 0) {
          serialized.styleAttributes = deepClone(n.styleAttributes);
        }
        // NG-3 Semantic Lens per-node fields (omitted when unset)
        if (Array.isArray(n.chipFields) && n.chipFields.length > 0) {
          serialized.chipFields = n.chipFields.map(String);
        }
        if (Array.isArray(n.ghostedInFrames) && n.ghostedInFrames.length > 0) {
          serialized.ghostedInFrames = n.ghostedInFrames.map(String);
        }
        if (n.parkedInFrameId) serialized.parkedInFrameId = String(n.parkedInFrameId);
        // NG-4 Formalize & Narrate fields (omitted when unset)
        if (Array.isArray(n.tentativeFrameIds) && n.tentativeFrameIds.length > 0) {
          serialized.tentativeFrameIds = n.tentativeFrameIds.map(String);
        }
        if (Array.isArray(n.extractedProperties) && n.extractedProperties.length > 0) {
          serialized.extractedProperties = deepClone(n.extractedProperties);
        }
        if (n.pinned) serialized.pinned = true;
        if (n.discourseRole) serialized.discourseRole = String(n.discourseRole);
        if (n.promotedFromId) serialized.promotedFromId = String(n.promotedFromId);
        // NG-5 Pillar F fields (omitted when unset)
        if (n.sourcePointer && typeof n.sourcePointer === 'object') {
          serialized.sourcePointer = deepClone(n.sourcePointer);
        }
        if (n.sectionHeading) serialized.sectionHeading = String(n.sectionHeading);
        if (n.tentative) serialized.tentative = true;
        if (n.provenance) serialized.provenance = String(n.provenance);
        if (n.tentativeBatchId) serialized.tentativeBatchId = String(n.tentativeBatchId);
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
        if (e.edgeKind) edgeObj.edgeKind = e.edgeKind;
        if (e.fromSide) edgeObj.fromSide = String(e.fromSide);
        if (e.toSide) edgeObj.toSide = String(e.toSide);
        if (e.fromEnd) edgeObj.fromEnd = String(e.fromEnd);
        if (e.toEnd) edgeObj.toEnd = String(e.toEnd);
        if (e.color) edgeObj.color = String(e.color);
        if (e.routing) edgeObj.routing = String(e.routing);
        if (Array.isArray(e.waypoints) && e.waypoints.length > 0) {
          edgeObj.waypoints = e.waypoints.map(function (wp) {
            return { x: Number(wp.x || 0), y: Number(wp.y || 0) };
          });
        }
        if (typeof e.labelOffset === 'number' && isFinite(e.labelOffset) && Math.abs(e.labelOffset - 0.5) > 0.001) {
          edgeObj.labelOffset = Math.max(0, Math.min(1, Number(e.labelOffset)));
        }
        if (e.arrowheads) edgeObj.arrowheads = String(e.arrowheads);
        if (e.styleAttributes && typeof e.styleAttributes === 'object' && Object.keys(e.styleAttributes).length > 0) {
          edgeObj.styleAttributes = deepClone(e.styleAttributes);
        }
        if (e.tentative) edgeObj.tentative = true;
        if (e.provenance) edgeObj.provenance = String(e.provenance);
        if (e.batchId) edgeObj.batchId = String(e.batchId);
        return edgeObj;
      }),
      viewport: {
        x: state.translateX,
        y: state.translateY,
        zoom: state.scale,
      },
      expandProvenance: deepClone(state.expandProvenance || {}),
    };
    if (Array.isArray(state.frames) && state.frames.length > 0) {
      doc.frames = state.frames.map(serializeFrame);
    }
    if (state.hiddenEdges && state.hiddenEdges.size > 0) {
      doc.hiddenEdges = Array.from(state.hiddenEdges);
    }
    if (state.metadata && typeof state.metadata === 'object' && Object.keys(state.metadata).length > 0) {
      doc.metadata = deepClone(state.metadata);
    }
    if (Array.isArray(state.styleRules) && state.styleRules.length > 0) {
      doc.styleRules = deepClone(state.styleRules);
    }
    if (Array.isArray(state.lenses) && state.lenses.length > 0) {
      doc.lenses = deepClone(state.lenses);
    }
    if (state.legend && typeof state.legend === 'object' && (
      state.legend.visible === false
      || (Array.isArray(state.legend.entries) && state.legend.entries.length > 0)
      || typeof state.legend.x === 'number'
    )) {
      doc.legend = deepClone(state.legend);
    }
    if (state.cardFields && typeof state.cardFields === 'object' && (
      Object.keys(state.cardFields.perType || {}).length > 0
      || Object.keys(state.cardFields.perCard || {}).length > 0
      || (Array.isArray(state.cardFields.progressProperties) && state.cardFields.progressProperties.length > 0)
    )) {
      doc.cardFields = deepClone(state.cardFields);
    }
    if (state.edgeFilter && typeof state.edgeFilter === 'object') {
      var ef = state.edgeFilter;
      var hasHiddenPreds = Array.isArray(ef.hiddenPredicates) && ef.hiddenPredicates.length > 0;
      var hasFlagOff = ef.showInferred === false || ef.showInverse === false || ef.showAnnotation === false || ef.showAsserted === false || ef.showMirrored === false;
      if (hasHiddenPreds || hasFlagOff) {
        doc.edgeFilter = deepClone(ef);
      }
    }
    if (Array.isArray(state.trails) && state.trails.length > 0) {
      doc.trails = deepClone(state.trails);
    }
    if (Array.isArray(state.patterns) && state.patterns.length > 0) {
      doc.patterns = deepClone(state.patterns);
    }
    if (state.focusQuestion) {
      doc.focusQuestion = deepClone(state.focusQuestion);
    }
    if (Array.isArray(state.opLog) && state.opLog.length > 0) {
      doc.opLog = deepClone(state.opLog);
    }
    if (Array.isArray(state.inkStrokes) && state.inkStrokes.length > 0) {
      doc.inkStrokes = deepClone(state.inkStrokes);
    }
    if (Array.isArray(state.dismissedNudges) && state.dismissedNudges.length > 0) {
      doc.dismissedNudges = state.dismissedNudges.map(String);
    }
    return doc;
  }

  /**
   * Deserialize a v1 or v2.1 canvas document into state.
   */
  function normalizeDocument(state, doc) {
    if (!doc || typeof doc !== 'object') return false;
    if (Array.isArray(doc.nodes)) {
      var seenNodeKeys = Object.create(null);
      var dedupedNodes = [];
      for (var ni = 0; ni < doc.nodes.length; ni++) {
        var n = doc.nodes[ni];
        if (!n) continue;
        var isEphemeral = n.storage === 'ephemeral';
        var isEmbed = n.nodeType === 'embed';
        var isSpecialNode = isEmbed
          || n.nodeType === 'ai-convo'
          || n.nodeType === 'portal'
          || n.nodeType === 'htmx-embed'
          || n.nodeType === 'file'
          || n.nodeType === 'link'
          || n.nodeType === 'image'
          || n.nodeType === 'shape'
          || n.nodeType === 'text';
        var rawId = String(n.id || '');
        var rawUri = (isEphemeral || isSpecialNode) ? String(n.uri || '') : String(n.uri || n.id || '');
        var normId = (isEphemeral || isSpecialNode) ? rawId : normalizeIri(rawId);
        var normUri = (isEphemeral || isSpecialNode) ? rawUri : normalizeIri(rawUri);
        var dedupKey = (!isEphemeral && !isSpecialNode && (normUri || normId))
          ? ('iri:' + (normUri || normId))
          : ('id:' + rawId);
        if (rawId && seenNodeKeys[dedupKey]) continue;
        if (rawId) seenNodeKeys[dedupKey] = true;

        var node = {
          id: normId || rawId,
          title: String(n.title || n.id || 'Untitled'),
          uri: normUri,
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
        if (n.nodeType) node.nodeType = String(n.nodeType);
        if (n.embedConfig) node.embedConfig = deepClone(n.embedConfig);
        if (n.storage && n.storage !== 'rdf') node.storage = String(n.storage);
        if (n.parentId) node.parentId = String(n.parentId);
        if (n.detachedFromUri) node.detachedFromUri = String(n.detachedFromUri);
        if (Array.isArray(n.shaclChips) && n.shaclChips.length > 0) {
          node.shaclChips = deepClone(n.shaclChips);
        }
        // Stage 4 additive fields (AI Convo, Nested Portal, htmx Block)
        if (n.convoMeta && typeof n.convoMeta === 'object') {
          node.convoMeta = deepClone(n.convoMeta);
        }
        if (n.portalSessionId) node.portalSessionId = String(n.portalSessionId);
        if (n.portalMeta && typeof n.portalMeta === 'object') {
          node.portalMeta = deepClone(n.portalMeta);
        }
        if (n.blockType) node.blockType = String(n.blockType);
        if (n.blockConfig && typeof n.blockConfig === 'object') {
          node.blockConfig = deepClone(n.blockConfig);
        }
        if (n.file) node.file = String(n.file);
        if (n.subpath) node.subpath = String(n.subpath);
        if (n.url) node.url = String(n.url);
        if (n.imageSrc) node.imageSrc = String(n.imageSrc);
        // Additive M-C1 metadata (camelCase or snake_case tolerant)
        var typeIri = n.typeIri || n.type_iri;
        var typeLabel = n.typeLabel || n.type_label;
        var typeIcon = n.typeIcon || n.type_icon || n.icon;
        var typeColor = n.typeColor || n.type_color;
        if (!typeColor && n.color && !isEphemeral && !isSpecialNode && /^(#|rgb|hsl|var\()/i.test(String(n.color))) {
          typeColor = n.color;
        }
        if (n.color) {
          node.color = String(n.color);
        }
        if (typeIri) node.typeIri = String(typeIri);
        if (typeLabel) node.typeLabel = String(typeLabel);
        if (typeIcon) node.typeIcon = String(typeIcon);
        if (typeColor) node.typeColor = String(typeColor);
        if (typeof n.zIndex === 'number' && isFinite(n.zIndex) && n.zIndex !== 0) {
          node.zIndex = Math.round(n.zIndex);
        }
        if (n.locked) node.locked = true;
        if (n.groupId) node.groupId = String(n.groupId);
        if (n.shape) node.shape = String(n.shape);
        if (n.style && typeof n.style === 'object' && Object.keys(n.style).length > 0) {
          node.style = deepClone(n.style);
        }
        if (n.mimeType) node.mimeType = String(n.mimeType);
        if (n.attachmentId) node.attachmentId = String(n.attachmentId);
        if (typeof n.fileSize === 'number' && isFinite(n.fileSize)) {
          node.fileSize = Math.round(n.fileSize);
        }
        if (n.styleAttributes && typeof n.styleAttributes === 'object' && Object.keys(n.styleAttributes).length > 0) {
          node.styleAttributes = deepClone(n.styleAttributes);
        }
        if (Array.isArray(n.chipFields) && n.chipFields.length > 0) {
          node.chipFields = n.chipFields.map(String);
        }
        if (Array.isArray(n.ghostedInFrames) && n.ghostedInFrames.length > 0) {
          node.ghostedInFrames = n.ghostedInFrames.map(String);
        }
        if (n.parkedInFrameId) node.parkedInFrameId = String(n.parkedInFrameId);
        if (Array.isArray(n.tentativeFrameIds) && n.tentativeFrameIds.length > 0) {
          node.tentativeFrameIds = n.tentativeFrameIds.map(String);
        }
        if (Array.isArray(n.extractedProperties) && n.extractedProperties.length > 0) {
          node.extractedProperties = deepClone(n.extractedProperties);
        }
        if (n.pinned) node.pinned = true;
        if (n.discourseRole) node.discourseRole = String(n.discourseRole);
        if (n.promotedFromId) node.promotedFromId = String(n.promotedFromId);
        if (n.sourcePointer && typeof n.sourcePointer === 'object') {
          node.sourcePointer = deepClone(n.sourcePointer);
        }
        if (n.sectionHeading) node.sectionHeading = String(n.sectionHeading);
        if (n.tentative) node.tentative = true;
        if (n.provenance) node.provenance = String(n.provenance);
        if (n.tentativeBatchId) node.tentativeBatchId = String(n.tentativeBatchId);
        dedupedNodes.push(node);
      }
      state.nodes = dedupedNodes;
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
        if (e.edgeKind) edge.edgeKind = String(e.edgeKind);
        if (e.fromSide) edge.fromSide = String(e.fromSide);
        if (e.toSide) edge.toSide = String(e.toSide);
        if (e.fromEnd) edge.fromEnd = String(e.fromEnd);
        if (e.toEnd) edge.toEnd = String(e.toEnd);
        if (e.color) edge.color = String(e.color);
        if (e.routing) edge.routing = String(e.routing);
        if (Array.isArray(e.waypoints) && e.waypoints.length > 0) {
          edge.waypoints = e.waypoints.map(function (wp) {
            return { x: Number(wp.x || 0), y: Number(wp.y || 0) };
          });
        }
        if (typeof e.labelOffset === 'number' && isFinite(e.labelOffset)) {
          edge.labelOffset = Math.max(0, Math.min(1, Number(e.labelOffset)));
        }
        if (e.arrowheads) edge.arrowheads = String(e.arrowheads);
        if (e.styleAttributes && typeof e.styleAttributes === 'object' && Object.keys(e.styleAttributes).length > 0) {
          edge.styleAttributes = deepClone(e.styleAttributes);
        }
        if (e.tentative) edge.tentative = true;
        if (e.provenance) edge.provenance = String(e.provenance);
        if (e.batchId) edge.batchId = String(e.batchId);
        return edge;
      });
    }
    if (Array.isArray(doc.frames)) {
      state.frames = doc.frames.map(function (f) {
        var frame = {
          id: String(f.id || ('frame_' + Math.random().toString(36).slice(2, 9))),
          title: String(f.title || 'Frame'),
          mode: String(f.mode || 'group'),
          x: Number(f.x || 0),
          y: Number(f.y || 0),
          width: Number(f.width || 420),
          height: Number(f.height || 300),
        };
        if (f.color) frame.color = String(f.color);
        if (f.collapsed) frame.collapsed = true;
        if (typeof f.expandedHeight === 'number') frame.expandedHeight = Number(f.expandedHeight);
        if (f.parentFrameId) frame.parentFrameId = String(f.parentFrameId);
        if (typeof f.zIndex === 'number' && f.zIndex !== 0) frame.zIndex = Math.round(f.zIndex);
        if (f.queryConfig) frame.queryConfig = deepClone(f.queryConfig);
        if (f.assertConfig) frame.assertConfig = deepClone(f.assertConfig);
        if (f.refreshPolicy) frame.refreshPolicy = String(f.refreshPolicy);
        if (f.layout) frame.layout = String(f.layout);
        if (f.layoutConfig && typeof f.layoutConfig === 'object') frame.layoutConfig = deepClone(f.layoutConfig);
        if (Array.isArray(f.parkingStripIds) && f.parkingStripIds.length > 0) frame.parkingStripIds = f.parkingStripIds.map(String);
        if (Array.isArray(f.ghostedNodeIds) && f.ghostedNodeIds.length > 0) frame.ghostedNodeIds = f.ghostedNodeIds.map(String);
        if (Array.isArray(f.keptNodeIds) && f.keptNodeIds.length > 0) frame.keptNodeIds = f.keptNodeIds.map(String);
        if (f.tentative) frame.tentative = true;
        if (f.provenance) frame.provenance = String(f.provenance);
        if (f.lensMode) frame.lensMode = String(f.lensMode);
        return frame;
      });
    } else {
      state.frames = [];
    }
    if (Array.isArray(doc.hiddenEdges)) {
      state.hiddenEdges = new Set(doc.hiddenEdges.map(String));
    } else {
      state.hiddenEdges = new Set();
    }
    if (doc.viewport && typeof doc.viewport === 'object') {
      state.translateX = Number(doc.viewport.x || 0);
      state.translateY = Number(doc.viewport.y || 0);
      state.scale = Number(doc.viewport.zoom || 1);
    }
    state.expandProvenance = deepClone(doc.expandProvenance || {});
    state.metadata = (doc.metadata && typeof doc.metadata === 'object') ? deepClone(doc.metadata) : null;
    state.styleRules = Array.isArray(doc.styleRules) ? deepClone(doc.styleRules) : [];
    state.lenses = Array.isArray(doc.lenses) ? deepClone(doc.lenses) : [];
    state.legend = (doc.legend && typeof doc.legend === 'object') ? deepClone(doc.legend) : null;
    state.cardFields = (doc.cardFields && typeof doc.cardFields === 'object') ? deepClone(doc.cardFields) : null;
    state.edgeFilter = (doc.edgeFilter && typeof doc.edgeFilter === 'object') ? deepClone(doc.edgeFilter) : null;
    state.trails = Array.isArray(doc.trails) ? deepClone(doc.trails) : [];
    state.patterns = Array.isArray(doc.patterns) ? deepClone(doc.patterns) : [];
    state.focusQuestion = doc.focusQuestion !== undefined ? deepClone(doc.focusQuestion) : null;
    state.opLog = Array.isArray(doc.opLog) ? deepClone(doc.opLog) : [];
    state.inkStrokes = Array.isArray(doc.inkStrokes) ? deepClone(doc.inkStrokes) : [];
    state.dismissedNudges = Array.isArray(doc.dismissedNudges) ? doc.dismissedNudges.map(String) : [];
    return true;
  }

  function makeId(prefix) {
    return (prefix || 'node') + '_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7);
  }

  function normalizeNode(n) {
    if (!n || typeof n !== 'object') return n;
    var node = {
      id: String(n.id || makeId('node')),
      title: String(n.title || n.id || 'Untitled'),
      uri: String(n.uri || ''),
      x: Number(n.x || 0),
      y: Number(n.y || 0),
      markdown: String(n.markdown || ''),
      collapsed: !!n.collapsed,
    };
    if (n.width !== undefined && n.width !== null) node.width = Number(n.width);
    if (n.height !== undefined && n.height !== null) node.height = Number(n.height);
    if (n.showProperties) node.showProperties = true;
    if (typeof n.marginNotes === 'string' && n.marginNotes.length > 0) node.marginNotes = n.marginNotes;
    if (n.nodeType) node.nodeType = String(n.nodeType);
    if (n.storage && n.storage !== 'rdf') node.storage = String(n.storage);
    if (n.color) node.color = String(n.color);
    if (n.file) node.file = String(n.file);
    if (n.subpath) node.subpath = String(n.subpath);
    if (n.url) node.url = String(n.url);
    if (n.imageSrc) node.imageSrc = String(n.imageSrc);
    if (n.shape) node.shape = String(n.shape);
    if (n.style && typeof n.style === 'object') node.style = deepClone(n.style);
    if (n.mimeType) node.mimeType = String(n.mimeType);
    if (n.attachmentId) node.attachmentId = String(n.attachmentId);
    if (typeof n.fileSize === 'number' && isFinite(n.fileSize)) node.fileSize = Math.round(n.fileSize);
    if (n.sourcePointer && typeof n.sourcePointer === 'object') node.sourcePointer = deepClone(n.sourcePointer);
    if (n.sectionHeading) node.sectionHeading = String(n.sectionHeading);
    if (n.tentative) node.tentative = true;
    if (n.provenance) node.provenance = String(n.provenance);
    if (n.tentativeBatchId) node.tentativeBatchId = String(n.tentativeBatchId);
    return node;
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
   * undoes actual graph/card/frame mutations rather than small pans).
   */
  function createHistorySnapshot(state) {
    var doc = getDocument(state);
    return JSON.stringify({
      nodes: doc.nodes,
      edges: doc.edges,
      frames: doc.frames || [],
      hiddenEdges: doc.hiddenEdges || [],
      expandProvenance: doc.expandProvenance,
      styleRules: doc.styleRules || [],
      lenses: doc.lenses || [],
      cardFields: doc.cardFields || null,
      edgeFilter: doc.edgeFilter || null,
      inkStrokes: doc.inkStrokes || [],
    });
  }

  function resetHistory(state) {
    state.undoStack = [createHistorySnapshot(state)];
    state.redoStack = [];
    state.undoMeta = [null];
    state.redoMeta = [];
  }

  function pushHistory(state, meta) {
    var snap = createHistorySnapshot(state);
    var top = state.undoStack.length > 0 ? state.undoStack[state.undoStack.length - 1] : null;
    if (snap === top) return false;
    state.undoStack.push(snap);
    if (!Array.isArray(state.undoMeta)) state.undoMeta = [];
    while (state.undoMeta.length < state.undoStack.length - 1) {
      state.undoMeta.push(null);
    }
    state.undoMeta.push(meta ? deepClone(meta) : null);
    if (state.undoStack.length > MAX_HISTORY) {
      state.undoStack.shift();
      if (state.undoMeta.length > 0) state.undoMeta.shift();
    }
    state.redoStack = [];
    state.redoMeta = [];
    return true;
  }

  function peekUndoMeta(state) {
    if (!canUndo(state) || !Array.isArray(state.undoMeta)) return null;
    var idx = state.undoStack.length - 1;
    return idx >= 0 && idx < state.undoMeta.length ? state.undoMeta[idx] : null;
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
    var meta = (Array.isArray(state.undoMeta) && state.undoMeta.length > 0)
      ? state.undoMeta.pop()
      : null;
    if (!Array.isArray(state.redoMeta)) state.redoMeta = [];
    state.redoMeta.push(meta);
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
    var meta = (Array.isArray(state.redoMeta) && state.redoMeta.length > 0)
      ? state.redoMeta.pop()
      : null;
    if (!Array.isArray(state.undoMeta)) state.undoMeta = [];
    state.undoMeta.push(meta);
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
    normalizeIri: normalizeIri,
    resolveCanvasColorCss: resolveCanvasColorCss,
    createState: createState,
    makeId: makeId,
    normalizeNode: normalizeNode,
    findNode: findNode,
    findNodeByIri: findNodeByIri,
    findFrame: findFrame,
    canonicalEdgeKey: canonicalEdgeKey,
    isEdgeHidden: isEdgeHidden,
    hideEdge: hideEdge,
    nodesSpatialOrder: nodesSpatialOrder,
    getDocument: getDocument,
    normalizeDocument: normalizeDocument,
    deepClone: deepClone,
    createHistorySnapshot: createHistorySnapshot,
    resetHistory: resetHistory,
    pushHistory: pushHistory,
    peekUndoMeta: peekUndoMeta,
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
