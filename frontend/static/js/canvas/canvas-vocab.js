/**
 * SemPKM Spatial Canvas — Freeform Vocabulary, Shapes, Media, Mermaid & SVG/PNG Export (v3.0-2 / Pillar B)
 *
 * Exposes window.SemPKMCanvasVocab (and __SemPKMCanvasModules.vocab / module.exports):
 *   - 8 Shape Primitives (rectangle, rounded, ellipse, diamond, pill, parallelogram, cylinder, document)
 *   - Chromeless Bare Text, Link, Image & File/PDF cards + /api/canvas/attachments upload
 *   - Shapes-as-Proto-Types (/api/canvas/proto-shapes) & 3+ recurring shape cluster proposal
 *   - Mermaid flowchart/graph (TD/TB/LR/RL) parser & layered grid importer
 *   - Client-side standalone SVG & PNG export + Copy-as-PNG
 *   - Strict-CSP Shape Picker & Export toolbar controls
 */
(function (root) {
  'use strict';

  var GRID = 24;
  var DEFAULT_SHAPE_W = 192;
  var DEFAULT_SHAPE_H = 120;
  var SVG_NS = 'http://www.w3.org/2000/svg';

  var SHAPE_DEFINITIONS = [
    { id: 'rectangle', label: 'Rectangle', hint: 'Standard block', defaultW: 192, defaultH: 120 },
    { id: 'rounded', label: 'Rounded', hint: 'Step / card', defaultW: 192, defaultH: 120 },
    { id: 'ellipse', label: 'Ellipse', hint: 'Concept / entity', defaultW: 192, defaultH: 120 },
    { id: 'diamond', label: 'Diamond', hint: 'Decision / branch', defaultW: 192, defaultH: 144 },
    { id: 'pill', label: 'Pill', hint: 'Start / milestone / tag', defaultW: 192, defaultH: 96 },
    { id: 'parallelogram', label: 'Parallelogram', hint: 'Input / process', defaultW: 216, defaultH: 120 },
    { id: 'cylinder', label: 'Cylinder', hint: 'Dataset / store', defaultW: 192, defaultH: 144 },
    { id: 'document', label: 'Document', hint: 'Note / paper', defaultW: 192, defaultH: 144 },
  ];

  var SHAPE_ID_SET = Object.create(null);
  for (var si = 0; si < SHAPE_DEFINITIONS.length; si++) {
    SHAPE_ID_SET[SHAPE_DEFINITIONS[si].id] = SHAPE_DEFINITIONS[si];
  }

  var SVG_X = '<svg class="spatial-icon spatial-icon-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

  var vocabCounter = 0;

  function snap(value) {
    return Math.round(Number(value || 0) / GRID) * GRID;
  }

  function nextVocabId(prefix) {
    vocabCounter += 1;
    return (prefix || 'voc') + '_' + Date.now().toString(36) + '_' + vocabCounter + '_' + Math.random().toString(36).slice(2, 6);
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
      try { root.__sempkmActiveCanvasPopover.close(); } catch (_) {}
    }
  }

  function registerActivePopover(el, closeFn) {
    dismissActivePopover();
    root.__sempkmActiveCanvasPopover = { el: el, close: closeFn };
  }

  function normalizeShapeName(raw) {
    if (!raw || typeof raw !== 'string') return 'rectangle';
    var lower = raw.trim().toLowerCase();
    if (lower === 'circle' || lower === 'oval') return 'ellipse';
    if (lower === 'database') return 'cylinder';
    if (lower === 'stadium') return 'pill';
    if (lower === 'rect') return 'rectangle';
    return SHAPE_ID_SET[lower] ? lower : 'rectangle';
  }

  function isValidShapeName(raw) {
    return !!(raw && typeof raw === 'string' && SHAPE_ID_SET[raw.trim().toLowerCase()]);
  }

  /**
   * Generate crisp SVG shape geometry markup inside a (0,0)-(w,h) viewBox.
   */
  function buildShapeSvgGeometry(shape, w, h, opts) {
    var kind = normalizeShapeName(shape);
    var width = Math.max(40, Number(w) || DEFAULT_SHAPE_W);
    var height = Math.max(40, Number(h) || DEFAULT_SHAPE_H);
    var pad = 3;
    var iw = width - pad * 2;
    var ih = height - pad * 2;
    var o = opts || {};
    var strokeDash = '';
    if (o.borderStyle === 'dashed') strokeDash = ' stroke-dasharray="7 5"';
    else if (o.borderStyle === 'dotted') strokeDash = ' stroke-dasharray="2.5 4"';
    var extraAttrs = 'class="spatial-shape-svg-path" vector-effect="non-scaling-stroke"' + strokeDash
      + (o.fill ? (' fill="' + escapeHtml(o.fill) + '"') : '')
      + (o.stroke ? (' stroke="' + escapeHtml(o.stroke) + '"') : '')
      + (o.strokeWidth ? (' stroke-width="' + escapeHtml(String(o.strokeWidth)) + '"') : '');

    switch (kind) {
      case 'rounded':
        return '<rect ' + extraAttrs + ' x="' + pad + '" y="' + pad + '" width="' + iw + '" height="' + ih + '" rx="16" ry="16"></rect>';
      case 'ellipse':
        return '<ellipse ' + extraAttrs + ' cx="' + (width / 2) + '" cy="' + (height / 2) + '" rx="' + (iw / 2) + '" ry="' + (ih / 2) + '"></ellipse>';
      case 'diamond': {
        var cx = width / 2;
        var cy = height / 2;
        var pts = cx + ',' + pad + ' ' + (width - pad) + ',' + cy + ' ' + cx + ',' + (height - pad) + ' ' + pad + ',' + cy;
        return '<polygon ' + extraAttrs + ' points="' + pts + '"></polygon>';
      }
      case 'pill': {
        var r = Math.min(iw, ih) / 2;
        return '<rect ' + extraAttrs + ' x="' + pad + '" y="' + pad + '" width="' + iw + '" height="' + ih + '" rx="' + r + '" ry="' + r + '"></rect>';
      }
      case 'parallelogram': {
        var skew = Math.min(28, Math.max(14, Math.round(iw * 0.14)));
        var p1 = (pad + skew) + ',' + pad;
        var p2 = (width - pad) + ',' + pad;
        var p3 = (width - pad - skew) + ',' + (height - pad);
        var p4 = pad + ',' + (height - pad);
        return '<polygon ' + extraAttrs + ' points="' + p1 + ' ' + p2 + ' ' + p3 + ' ' + p4 + '"></polygon>';
      }
      case 'cylinder': {
        var ry = Math.min(18, Math.max(10, Math.round(ih * 0.14)));
        var rx = iw / 2;
        var cxC = width / 2;
        var topY = pad + ry;
        var botY = height - pad - ry;
        var dCyl = [
          'M', pad, topY,
          'A', rx, ry, 0, 0, 1, width - pad, topY,
          'L', width - pad, botY,
          'A', rx, ry, 0, 0, 1, pad, botY,
          'Z',
          'M', pad, topY,
          'A', rx, ry, 0, 0, 0, width - pad, topY,
        ].join(' ');
        return '<path ' + extraAttrs + ' d="' + dCyl + '"></path>';
      }
      case 'document': {
        var wave = Math.min(16, Math.max(8, Math.round(ih * 0.12)));
        var baseLine = height - pad - wave;
        var q1x = pad + iw * 0.25;
        var midX = pad + iw * 0.5;
        var q3x = pad + iw * 0.75;
        var dDoc = [
          'M', pad, pad,
          'L', width - pad, pad,
          'L', width - pad, baseLine,
          'Q', q3x, baseLine - wave, midX, baseLine,
          'Q', q1x, baseLine + wave, pad, baseLine,
          'Z',
        ].join(' ');
        return '<path ' + extraAttrs + ' d="' + dDoc + '"></path>';
      }
      case 'rectangle':
      default:
        return '<rect ' + extraAttrs + ' x="' + pad + '" y="' + pad + '" width="' + iw + '" height="' + ih + '" rx="3" ry="3"></rect>';
    }
  }

  function buildShapeSvgMarkup(shape, w, h, style) {
    var width = Math.max(40, Number(w) || DEFAULT_SHAPE_W);
    var height = Math.max(40, Number(h) || DEFAULT_SHAPE_H);
    var st = style && typeof style === 'object' ? style : {};
    var geomOpts = {
      borderStyle: st.borderStyle || 'solid',
    };
    if (st.fill) geomOpts.fill = st.fill;
    if (st.border || st.stroke) geomOpts.stroke = st.border || st.stroke;
    if (st.strokeWidth) geomOpts.strokeWidth = st.strokeWidth;
    return '<svg class="spatial-shape-svg" viewBox="0 0 ' + width + ' ' + height + '" preserveAspectRatio="none" aria-hidden="true">'
      + buildShapeSvgGeometry(shape, width, height, geomOpts)
      + '</svg>';
  }

  // ------------------------------------------------------------------
  // Freeform Node Factories (Shape, Bare Text, Link, File/PDF, Image)
  // ------------------------------------------------------------------

  function createShapeNode(state, opts) {
    if (!state) return null;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    var o = opts || {};
    var shape = normalizeShapeName(o.shape || 'rounded');
    var def = SHAPE_ID_SET[shape] || SHAPE_DEFINITIONS[0];
    var node = {
      id: o.id || nextVocabId('shape'),
      storage: 'ephemeral',
      nodeType: 'shape',
      shape: shape,
      title: o.title !== undefined ? String(o.title) : def.label,
      markdown: o.markdown !== undefined ? String(o.markdown) : '',
      uri: '',
      x: snap(o.x !== undefined ? o.x : 120),
      y: snap(o.y !== undefined ? o.y : 120),
      width: Number(o.width || def.defaultW),
      height: Number(o.height || def.defaultH),
      collapsed: false,
    };
    if (o.color) node.color = String(o.color);
    if (o.style && typeof o.style === 'object' && Object.keys(o.style).length > 0) {
      node.style = Object.assign({}, o.style);
    }
    state.nodes.push(node);
    return node;
  }

  function createTextNode(state, opts) {
    if (!state) return null;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    var o = opts || {};
    var node = {
      id: o.id || nextVocabId('text'),
      storage: 'ephemeral',
      nodeType: 'text',
      title: o.title !== undefined ? String(o.title) : 'Text Label',
      markdown: o.markdown !== undefined ? String(o.markdown) : '',
      uri: '',
      x: snap(o.x !== undefined ? o.x : 120),
      y: snap(o.y !== undefined ? o.y : 120),
      width: Number(o.width || 216),
      height: Number(o.height || 72),
      collapsed: false,
    };
    if (o.color) node.color = String(o.color);
    if (o.style && typeof o.style === 'object' && Object.keys(o.style).length > 0) {
      node.style = Object.assign({}, o.style);
    }
    state.nodes.push(node);
    return node;
  }

  function deriveHostname(rawUrl) {
    try {
      var u = new URL(String(rawUrl || '').trim());
      return u.hostname || rawUrl;
    } catch (_) {
      return String(rawUrl || '').replace(/^https?:\/\//i, '').split('/')[0] || '';
    }
  }

  function createLinkNode(state, opts) {
    if (!state) return null;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    var o = opts || {};
    var url = String(o.url || 'https://example.org').trim();
    var host = deriveHostname(url);
    var node = {
      id: o.id || nextVocabId('link'),
      storage: 'ephemeral',
      nodeType: 'link',
      url: url,
      title: o.title !== undefined ? String(o.title) : (host || url),
      markdown: o.markdown !== undefined ? String(o.markdown) : '',
      uri: '',
      x: snap(o.x !== undefined ? o.x : 120),
      y: snap(o.y !== undefined ? o.y : 120),
      width: Number(o.width || 264),
      height: Number(o.height || 144),
      collapsed: false,
    };
    if (o.color) node.color = String(o.color);
    state.nodes.push(node);
    return node;
  }

  function formatBytes(bytes) {
    var n = Number(bytes);
    if (!isFinite(n) || n <= 0) return '';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return Math.round(n / 102.4) / 10 + ' KB';
    return Math.round(n / (1024 * 102.4)) / 10 + ' MB';
  }

  function createFileNode(state, opts) {
    if (!state) return null;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    var o = opts || {};
    var filename = String(o.filename || o.file || o.title || 'Document.pdf');
    var attachmentId = o.attachmentId ? String(o.attachmentId) : '';
    var fileUrl = o.url || (attachmentId ? ('/api/canvas/attachments/' + encodeURIComponent(attachmentId)) : filename);
    var node = {
      id: o.id || nextVocabId('file'),
      storage: 'ephemeral',
      nodeType: 'file',
      file: fileUrl,
      title: o.title !== undefined ? String(o.title) : filename,
      markdown: o.markdown !== undefined ? String(o.markdown) : '',
      uri: '',
      x: snap(o.x !== undefined ? o.x : 120),
      y: snap(o.y !== undefined ? o.y : 120),
      width: Number(o.width || 264),
      height: Number(o.height || 168),
      collapsed: false,
    };
    if (attachmentId) node.attachmentId = attachmentId;
    if (o.mimeType) node.mimeType = String(o.mimeType);
    if (typeof o.fileSize === 'number' && isFinite(o.fileSize)) node.fileSize = Math.round(o.fileSize);
    if (o.color) node.color = String(o.color);
    state.nodes.push(node);
    return node;
  }

  function createImageNode(state, opts) {
    if (!state) return null;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    var o = opts || {};
    var attachmentId = o.attachmentId ? String(o.attachmentId) : '';
    var imgSrc = o.imageSrc || (attachmentId ? ('/api/canvas/attachments/' + encodeURIComponent(attachmentId)) : (o.file || ''));
    var node = {
      id: o.id || nextVocabId('image'),
      storage: 'ephemeral',
      nodeType: 'image',
      imageSrc: String(imgSrc),
      file: String(o.file || imgSrc),
      title: o.title !== undefined ? String(o.title) : 'Image',
      markdown: o.markdown !== undefined ? String(o.markdown) : '',
      uri: '',
      x: snap(o.x !== undefined ? o.x : 120),
      y: snap(o.y !== undefined ? o.y : 120),
      width: Number(o.width || 288),
      height: Number(o.height || 216),
      collapsed: false,
    };
    if (attachmentId) node.attachmentId = attachmentId;
    if (o.mimeType) node.mimeType = String(o.mimeType);
    if (typeof o.fileSize === 'number' && isFinite(o.fileSize)) node.fileSize = Math.round(o.fileSize);
    if (o.color) node.color = String(o.color);
    state.nodes.push(node);
    return node;
  }

  // ------------------------------------------------------------------
  // Attachments Upload (/api/canvas/attachments)
  // ------------------------------------------------------------------

  function uploadAttachment(fileOrBlob, opts) {
    var o = opts || {};
    var fetcher = getApiFetch();
    if (typeof FormData !== 'undefined' && fileOrBlob && (typeof fileOrBlob.arrayBuffer === 'function' || typeof Blob !== 'undefined' && fileOrBlob instanceof Blob)) {
      var fd = new FormData();
      fd.append('file', fileOrBlob, o.filename || fileOrBlob.name || 'upload');
      return fetcher('/api/canvas/attachments', {
        method: 'POST',
        body: fd,
        silent: true,
      }).then(function (resp) {
        if (!resp || !resp.ok) {
          return resp && resp.json ? resp.json().catch(function () { return {}; }).then(function (e) {
            throw new Error(e.detail || ('Upload failed (' + (resp ? resp.status : 'error') + ')'));
          }) : Promise.reject(new Error('Upload failed'));
        }
        return resp.json();
      });
    }
    if (o.dataBase64 || (fileOrBlob && fileOrBlob.data)) {
      var payload = {
        filename: o.filename || (fileOrBlob && fileOrBlob.filename) || 'attachment',
        mimeType: o.mimeType || (fileOrBlob && fileOrBlob.mimeType) || '',
        data: o.dataBase64 || fileOrBlob.data,
      };
      return fetcher('/api/canvas/attachments', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        silent: true,
      }).then(function (resp) {
        if (!resp || !resp.ok) {
          throw new Error('Upload failed (' + (resp ? resp.status : 'error') + ')');
        }
        return resp.json();
      });
    }
    return Promise.reject(new Error('No file or payload provided'));
  }

  // ------------------------------------------------------------------
  // Shapes-as-Proto-Types & Recurring Shape Cluster Proposal
  // ------------------------------------------------------------------

  function fetchProtoShapes(forceRefresh) {
    if (!forceRefresh && Array.isArray(root.__sempkmProtoShapesCache)) {
      return Promise.resolve(root.__sempkmProtoShapesCache);
    }
    return getApiFetch()('/api/canvas/proto-shapes', { silent: true })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (data) {
        var list = (data && Array.isArray(data.shapes)) ? data.shapes : [];
        if (list.length > 0) {
          root.__sempkmProtoShapesCache = list;
        }
        return list;
      });
  }

  function resolveProtoTypeForShape(shape, protoShapes) {
    if (!shape) return null;
    var norm = normalizeShapeName(shape);
    var list = Array.isArray(protoShapes) ? protoShapes : (root.__sempkmProtoShapesCache || []);
    for (var i = 0; i < list.length; i++) {
      if (list[i] && normalizeShapeName(list[i].shape) === norm) {
        return list[i];
      }
    }
    return null;
  }

  function findRecurringUnpromotedShapeGroups(state, minCount) {
    var threshold = typeof minCount === 'number' ? minCount : 3;
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    var groups = Object.create(null);
    var order = [];

    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!n || n.storage !== 'ephemeral' || n.nodeType !== 'shape' || !n.shape) continue;
      var shapeKey = normalizeShapeName(n.shape);
      var colorKey = String(n.color || (n.style && n.style.fill) || 'default').trim().toLowerCase();
      var comboKey = shapeKey + '|' + colorKey;
      if (!groups[comboKey]) {
        groups[comboKey] = {
          key: comboKey,
          shape: shapeKey,
          color: colorKey,
          nodes: [],
        };
        order.push(comboKey);
      }
      groups[comboKey].nodes.push(n);
    }

    var matches = [];
    for (var j = 0; j < order.length; j++) {
      var g = groups[order[j]];
      if (g.nodes.length >= threshold) {
        matches.push({
          key: g.key,
          shape: g.shape,
          color: g.color,
          count: g.nodes.length,
          nodes: g.nodes,
        });
      }
    }
    return matches;
  }

  function renderProtoProposalBanner(state, ctx) {
    if (!state || !state.rootEl || typeof document === 'undefined') return null;
    var dismissed = state._dismissedProtoClusters || Object.create(null);
    var matches = findRecurringUnpromotedShapeGroups(state, 3).filter(function (g) {
      return !dismissed[g.key];
    });

    var existing = state.rootEl.querySelector('.spatial-proto-proposal-banner');
    if (matches.length === 0) {
      if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
      return null;
    }

    var top = matches[0];
    if (!existing) {
      existing = document.createElement('div');
      existing.className = 'spatial-proto-proposal-banner';
      existing.setAttribute('role', 'status');
      state.rootEl.appendChild(existing);
      existing.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
    }

    var shapeDef = SHAPE_ID_SET[top.shape] || { label: top.shape };
    var colorLabel = top.color && top.color !== 'default' ? (' (' + top.color + ')') : '';
    existing.setAttribute('data-cluster-key', top.key);
    existing.innerHTML = [
      '<span class="spatial-proto-proposal-text">',
        '<strong>', String(top.count), ' ', escapeHtml(shapeDef.label.toLowerCase()), ' shapes', escapeHtml(colorLabel), '</strong>',
        ' share this visual style',
      '</span>',
      '<button type="button" class="spatial-proto-proposal-btn" data-proto-op="propose">Propose custom type</button>',
      '<button type="button" class="spatial-popover-close" data-proto-op="dismiss" aria-label="Dismiss">', SVG_X, '</button>',
    ].join('');

    var proposeBtn = existing.querySelector('[data-proto-op="propose"]');
    if (proposeBtn) {
      proposeBtn.onclick = function (e) {
        e.stopPropagation();
        if (ctx && typeof ctx.onProposeCustomType === 'function') {
          ctx.onProposeCustomType(top, proposeBtn);
        } else if (top.nodes[0] && ctx && typeof ctx.openPromoteForNode === 'function') {
          ctx.openPromoteForNode(top.nodes[0], null, proposeBtn);
        }
      };
    }
    var dismissBtn = existing.querySelector('[data-proto-op="dismiss"]');
    if (dismissBtn) {
      dismissBtn.onclick = function (e) {
        e.stopPropagation();
        if (!state._dismissedProtoClusters) state._dismissedProtoClusters = Object.create(null);
        state._dismissedProtoClusters[top.key] = true;
        renderProtoProposalBanner(state, ctx);
      };
    }
    return existing;
  }

  // ------------------------------------------------------------------
  // Mermaid Flowchart / Graph Parser & Layered Grid Layout
  // ------------------------------------------------------------------

  function isMermaidDiagramText(text) {
    if (!text || typeof text !== 'string') return false;
    var lines = text.split(/\r?\n/);
    for (var i = 0; i < lines.length; i++) {
      var trimmed = lines[i].trim();
      if (!trimmed || trimmed.indexOf('%%') === 0) continue;
      return /^(?:flowchart|graph)\s+(?:TD|TB|LR|RL|BT)\b/i.test(trimmed);
    }
    return false;
  }

  function stripQuotes(str) {
    var s = String(str || '').trim();
    if (s.length >= 2) {
      var first = s.charAt(0);
      var last = s.charAt(s.length - 1);
      if ((first === '"' && last === '"') || (first === "'" && last === "'")) {
        return s.slice(1, -1);
      }
    }
    return s;
  }

  function parseMermaidNodeToken(rawToken) {
    var tok = String(rawToken || '').trim();
    if (!tok) return null;
    // Strip optional :::className suffix
    tok = tok.replace(/:::[A-Za-z0-9_-]+$/, '').trim();

    var patterns = [
      { re: /^([A-Za-z0-9_.:-]+)\s*\(\[([\s\S]+?)\]\)$/, shape: 'pill' },
      { re: /^([A-Za-z0-9_.:-]+)\s*\[\(([\s\S]+?)\)\]$/, shape: 'cylinder' },
      { re: /^([A-Za-z0-9_.:-]+)\s*\(\(([\s\S]+?)\)\)$/, shape: 'ellipse' },
      { re: /^([A-Za-z0-9_.:-]+)\s*\[\[([\s\S]+?)\]\]$/, shape: 'rectangle' },
      { re: /^([A-Za-z0-9_.:-]+)\s*\{\{([\s\S]+?)\}\}$/, shape: 'diamond' },
      { re: /^([A-Za-z0-9_.:-]+)\s*\[\/([\s\S]+?)\/\]$/, shape: 'parallelogram' },
      { re: /^([A-Za-z0-9_.:-]+)\s*\[\\([\s\S]+?)\\\]$/, shape: 'parallelogram' },
      { re: /^([A-Za-z0-9_.:-]+)\s*\{([\s\S]+?)\}$/, shape: 'diamond' },
      { re: /^([A-Za-z0-9_.:-]+)\s*\(([\s\S]+?)\)$/, shape: 'rounded' },
      { re: /^([A-Za-z0-9_.:-]+)\s*\[([\s\S]+?)\]$/, shape: 'rectangle' },
      { re: /^([A-Za-z0-9_.:-]+)$/, shape: null },
    ];

    for (var i = 0; i < patterns.length; i++) {
      var m = tok.match(patterns[i].re);
      if (m) {
        return {
          id: m[1],
          label: m[2] !== undefined ? stripQuotes(m[2]) : m[1],
          shape: patterns[i].shape,
          explicitShape: patterns[i].shape !== null,
        };
      }
    }
    return null;
  }

  function createMermaidScanner() {
    return { inQuote: null, escaped: false, stack: [] };
  }

  function advanceMermaidScanner(sc, ch) {
    if (sc.inQuote) {
      if (sc.escaped) {
        sc.escaped = false;
      } else if (ch === '\\') {
        sc.escaped = true;
      } else if (ch === sc.inQuote) {
        sc.inQuote = null;
      }
      return;
    }
    if (ch === '"') {
      sc.inQuote = ch;
      return;
    }
    if (ch === '[') sc.stack.push(']');
    else if (ch === '(') sc.stack.push(')');
    else if (ch === '{') sc.stack.push('}');
    else if (sc.stack.length > 0 && ch === sc.stack[sc.stack.length - 1]) {
      sc.stack.pop();
    }
  }

  /**
   * Split a Mermaid statement line into alternating node tokens and edge connectors,
   * ignoring connectors inside quoted or bracketed node labels.
   */
  function splitMermaidChain(line) {
    var connectorHeadRe = /^(\s*-\.->\|[^|]+\|\s*|\s*-\.\s+[^.]+\.\->\s*|\s*-\.->\s*|\s*-\.-\s*|\s*==>\|[^|]+\|\s*|\s*==\s+[^=]+==>\s*|\s*==>\s*|\s*-->\|[^|]+\|\s*|\s*--\s+[^-]+-->\s*|\s*-->\s*|\s*---\|[^|]+\|\s*|\s*---\s*)/;
    var parts = [];
    var sc = createMermaidScanner();
    var lastIdx = 0;
    var i = 0;
    while (i < line.length) {
      if (!sc.inQuote && sc.stack.length === 0) {
        var m = connectorHeadRe.exec(line.slice(i));
        if (m && m[0].length > 0) {
          var left = line.slice(lastIdx, i).trim();
          var conn = m[0].trim();
          if (left) parts.push({ kind: 'node', raw: left });
          parts.push({ kind: 'edge', raw: conn });
          i += m[0].length;
          lastIdx = i;
          continue;
        }
      }
      advanceMermaidScanner(sc, line.charAt(i));
      i += 1;
    }
    var tail = line.slice(lastIdx).trim();
    if (tail) parts.push({ kind: 'node', raw: tail });
    return parts;
  }

  function splitMermaidAmpersands(raw) {
    var str = String(raw || '');
    var sc = createMermaidScanner();
    var out = [];
    var lastIdx = 0;
    for (var i = 0; i < str.length; i++) {
      var ch = str.charAt(i);
      if (!sc.inQuote && sc.stack.length === 0 && ch === '&') {
        var part = str.slice(lastIdx, i).trim();
        if (part) out.push(part);
        lastIdx = i + 1;
        continue;
      }
      advanceMermaidScanner(sc, ch);
    }
    var tail = str.slice(lastIdx).trim();
    if (tail) out.push(tail);
    return out;
  }

  function parseMermaidConnector(rawConn) {
    var c = String(rawConn || '').trim();
    var lineStyle = 'solid';
    var arrow = 'end';
    var label = '';

    if (c.indexOf('-.') !== -1) lineStyle = 'dashed';
    else if (c.indexOf('===') !== -1 || c.indexOf('==>') !== -1) lineStyle = 'thick';

    if (c.indexOf('---') === 0 && c.indexOf('>') === -1) arrow = 'none';

    var pipeM = c.match(/\|([^|]+)\|/);
    if (pipeM) {
      label = stripQuotes(pipeM[1]);
    } else {
      var midDashed = c.match(/^-\.\s+([\s\S]+?)\s+\.->$/);
      var midSolid = c.match(/^--\s+([\s\S]+?)\s+--+>?$/);
      var midThick = c.match(/^==\s+([\s\S]+?)\s+==+>?$/);
      if (midDashed) label = stripQuotes(midDashed[1]);
      else if (midSolid) label = stripQuotes(midSolid[1]);
      else if (midThick) label = stripQuotes(midThick[1]);
    }

    return { label: label, lineStyle: lineStyle, arrow: arrow };
  }

  function parseMermaidFlowchart(text) {
    if (!text || typeof text !== 'string') {
      throw new Error('Mermaid input must be a non-empty string');
    }
    var rawLines = text.split(/\r?\n/);
    var direction = 'TD';
    var foundHeader = false;
    var nodeMap = Object.create(null);
    var nodeOrder = [];
    var edges = [];

    function upsertNode(parsed) {
      if (!parsed || !parsed.id) return null;
      var existing = nodeMap[parsed.id];
      if (!existing) {
        existing = {
          id: parsed.id,
          label: parsed.label || parsed.id,
          shape: parsed.shape || 'rounded',
          explicitShape: !!parsed.explicitShape,
        };
        nodeMap[parsed.id] = existing;
        nodeOrder.push(existing);
      } else if (parsed.explicitShape) {
        existing.shape = parsed.shape;
        existing.label = parsed.label || existing.label;
        existing.explicitShape = true;
      }
      return existing;
    }

    for (var li = 0; li < rawLines.length; li++) {
      var line = rawLines[li].trim();
      if (!line || line.indexOf('%%') === 0) continue;
      // Strip trailing semicolon
      if (line.charAt(line.length - 1) === ';') {
        line = line.slice(0, -1).trim();
      }
      if (!line) continue;

      if (!foundHeader) {
        var hdr = line.match(/^(?:flowchart|graph)\s+(TD|TB|LR|RL|BT)\b/i);
        if (!hdr) {
          throw new Error('Expected Mermaid flowchart or graph header (TD, TB, LR, RL)');
        }
        direction = hdr[1].toUpperCase();
        foundHeader = true;
        continue;
      }

      if (/^(?:subgraph\b|end\b|direction\b|classDef\b|class\b|style\b|linkStyle\b|click\b)/i.test(line)) {
        continue;
      }

      var chain = splitMermaidChain(line);
      if (chain.length === 1 && chain[0].kind === 'node') {
        var singleSplit = splitMermaidAmpersands(chain[0].raw);
        for (var ssi = 0; ssi < singleSplit.length; ssi++) {
          upsertNode(parseMermaidNodeToken(singleSplit[ssi]));
        }
        continue;
      }

      for (var ci = 0; ci < chain.length; ci++) {
        if (chain[ci].kind !== 'edge') continue;
        var prevPart = chain[ci - 1];
        var nextPart = chain[ci + 1];
        if (!prevPart || !nextPart || prevPart.kind !== 'node' || nextPart.kind !== 'node') continue;
        var srcTokens = splitMermaidAmpersands(prevPart.raw);
        var tgtTokens = splitMermaidAmpersands(nextPart.raw);
        var connMeta = parseMermaidConnector(chain[ci].raw);

        for (var si2 = 0; si2 < srcTokens.length; si2++) {
          var sNode = upsertNode(parseMermaidNodeToken(srcTokens[si2]));
          if (!sNode) continue;
          for (var ti2 = 0; ti2 < tgtTokens.length; ti2++) {
            var tNode = upsertNode(parseMermaidNodeToken(tgtTokens[ti2]));
            if (!tNode) continue;
            edges.push({
              source: sNode.id,
              target: tNode.id,
              label: connMeta.label,
              lineStyle: connMeta.lineStyle,
              arrow: connMeta.arrow,
            });
          }
        }
      }
    }

    if (!foundHeader) {
      throw new Error('Missing Mermaid flowchart/graph header');
    }

    return {
      direction: direction,
      nodes: nodeOrder,
      edges: edges,
    };
  }

  function importMermaidToCanvas(state, text, worldPos) {
    if (!state) return null;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    if (!Array.isArray(state.edges)) state.edges = [];

    var parsed = parseMermaidFlowchart(text);
    if (parsed.nodes.length === 0) {
      return { nodes: [], edges: [], direction: parsed.direction };
    }

    var pos = worldPos && typeof worldPos === 'object' ? worldPos : {};
    var nestedWp = (pos.worldPos && typeof pos.worldPos === 'object') ? pos.worldPos : null;
    var rawX = (typeof pos.originX === 'number' && isFinite(pos.originX))
      ? pos.originX
      : ((typeof pos.x === 'number' && isFinite(pos.x))
        ? pos.x
        : (nestedWp && typeof nestedWp.x === 'number' && isFinite(nestedWp.x) ? nestedWp.x : 120));
    var rawY = (typeof pos.originY === 'number' && isFinite(pos.originY))
      ? pos.originY
      : ((typeof pos.y === 'number' && isFinite(pos.y))
        ? pos.y
        : (nestedWp && typeof nestedWp.y === 'number' && isFinite(nestedWp.y) ? nestedWp.y : 120));
    var originX = snap(rawX);
    var originY = snap(rawY);

    // Topological longest-path layer assignment (cycle-safe)
    var adj = Object.create(null);
    var inDeg = Object.create(null);
    var layerOf = Object.create(null);
    for (var i = 0; i < parsed.nodes.length; i++) {
      var nid = parsed.nodes[i].id;
      adj[nid] = [];
      inDeg[nid] = 0;
      layerOf[nid] = 0;
    }
    for (var ei = 0; ei < parsed.edges.length; ei++) {
      var e = parsed.edges[ei];
      if (e.source === e.target) continue;
      adj[e.source].push(e.target);
      inDeg[e.target] = (inDeg[e.target] || 0) + 1;
    }

    var queue = [];
    for (var qi = 0; qi < parsed.nodes.length; qi++) {
      if ((inDeg[parsed.nodes[qi].id] || 0) === 0) {
        queue.push(parsed.nodes[qi].id);
      }
    }
    if (queue.length === 0) {
      queue.push(parsed.nodes[0].id);
    }

    var visitedCount = 0;
    var maxSteps = parsed.nodes.length * (parsed.edges.length + 2);
    var steps = 0;
    while (queue.length > 0 && steps < maxSteps) {
      steps++;
      var cur = queue.shift();
      visitedCount++;
      var neighbors = adj[cur] || [];
      for (var ni = 0; ni < neighbors.length; ni++) {
        var nxt = neighbors[ni];
        if (layerOf[nxt] < layerOf[cur] + 1) {
          layerOf[nxt] = Math.min(parsed.nodes.length, layerOf[cur] + 1);
        }
        inDeg[nxt] = Math.max(0, (inDeg[nxt] || 0) - 1);
        if (inDeg[nxt] === 0) {
          queue.push(nxt);
        }
      }
    }

    var byLayer = Object.create(null);
    var maxLayer = 0;
    for (var li = 0; li < parsed.nodes.length; li++) {
      var pn = parsed.nodes[li];
      var lyr = layerOf[pn.id] || 0;
      if (lyr > maxLayer) maxLayer = lyr;
      if (!byLayer[lyr]) byLayer[lyr] = [];
      byLayer[lyr].push(pn);
    }

    var dir = parsed.direction;
    var isHoriz = dir === 'LR' || dir === 'RL';
    var isReversed = dir === 'RL' || dir === 'BT';
    var STEP_X = 264;
    var STEP_Y = 192;

    var idMap = Object.create(null);
    var createdNodes = [];
    var createdEdges = [];

    for (var layerIdx = 0; layerIdx <= maxLayer; layerIdx++) {
      var bucket = byLayer[layerIdx] || [];
      var effectiveLayer = isReversed ? (maxLayer - layerIdx) : layerIdx;
      for (var posIdx = 0; posIdx < bucket.length; posIdx++) {
        var mNode = bucket[posIdx];
        var def = SHAPE_ID_SET[mNode.shape] || SHAPE_DEFINITIONS[1];
        var nx = isHoriz
          ? snap(originX + effectiveLayer * STEP_X)
          : snap(originX + posIdx * STEP_X);
        var ny = isHoriz
          ? snap(originY + posIdx * STEP_Y)
          : snap(originY + effectiveLayer * STEP_Y);

        var created = createShapeNode(state, {
          shape: mNode.shape,
          title: mNode.label,
          markdown: '',
          x: nx,
          y: ny,
          width: def.defaultW,
          height: def.defaultH,
        });
        idMap[mNode.id] = created.id;
        createdNodes.push(created);
      }
    }

    for (var eIdx = 0; eIdx < parsed.edges.length; eIdx++) {
      var pe = parsed.edges[eIdx];
      var srcId = idMap[pe.source];
      var tgtId = idMap[pe.target];
      if (!srcId || !tgtId) continue;
      var edgeObj = {
        id: nextVocabId('ann'),
        source: srcId,
        target: tgtId,
        edgeKind: 'annotation',
        predicate: null,
        label: pe.label || '',
      };
      if (pe.arrow === 'none') {
        edgeObj.arrowheads = 'none';
        edgeObj.toEnd = 'none';
      } else {
        edgeObj.arrowheads = 'end';
        edgeObj.toEnd = 'arrow';
      }
      if (pe.lineStyle === 'dashed') {
        edgeObj.styleAttributes = { path: 'dashed' };
      }
      state.edges.push(edgeObj);
      createdEdges.push(edgeObj);
    }

    return {
      direction: parsed.direction,
      nodes: createdNodes,
      edges: createdEdges,
    };
  }

  // ------------------------------------------------------------------
  // Client-Side Standalone SVG & PNG Export + Copy-as-PNG
  // ------------------------------------------------------------------

  function resolveThemePalette(state) {
    var fallback = {
      bg: '#fafafa',
      surface: '#ffffff',
      surfaceRecessed: '#f4f5f7',
      border: '#dde2e9',
      text: '#1a1a2e',
      textMuted: '#5c6370',
      accent: '#0f766e',
      c1: '#e15759',
      c2: '#ea580c',
      c3: '#f28e2b',
      c4: '#59a14f',
      c5: '#0f766e',
      c6: '#8b5cf6',
      blue: '#4e79a7',
    };
    if (typeof window === 'undefined' || typeof getComputedStyle !== 'function' || typeof document === 'undefined') {
      return fallback;
    }
    try {
      var targetEl = (state && state.rootEl) || document.documentElement;
      var cs = getComputedStyle(targetEl);
      var readVar = function (name, fb) {
        var val = (cs.getPropertyValue(name) || '').trim();
        return val || fb;
      };
      return {
        bg: readVar('--color-bg', fallback.bg),
        surface: readVar('--color-surface-elevated', readVar('--color-surface', fallback.surface)),
        surfaceRecessed: readVar('--color-surface-recessed', fallback.surfaceRecessed),
        border: readVar('--color-border', fallback.border),
        text: readVar('--color-text', fallback.text),
        textMuted: readVar('--color-text-muted', fallback.textMuted),
        accent: readVar('--color-accent', fallback.accent),
        c1: readVar('--canvas-color-1', fallback.c1),
        c2: readVar('--canvas-color-2', fallback.c2),
        c3: readVar('--canvas-color-3', fallback.c3),
        c4: readVar('--canvas-color-4', fallback.c4),
        c5: readVar('--canvas-color-5', fallback.c5),
        c6: readVar('--canvas-color-6', fallback.c6),
        blue: readVar('--canvas-color-blue', fallback.blue),
      };
    } catch (_) {
      return fallback;
    }
  }

  function resolveConcreteColor(rawColor, palette) {
    if (!rawColor || typeof rawColor !== 'string') return '';
    var trimmed = rawColor.trim();
    if (!trimmed) return '';
    if (/^#(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(trimmed)) return trimmed;
    var map = {
      '1': palette.c1, red: palette.c1, rose: palette.c1, crimson: palette.c1,
      '2': palette.c2, orange: palette.c2,
      '3': palette.c3, amber: palette.c3, yellow: palette.c3, gold: palette.c3,
      '4': palette.c4, green: palette.c4, emerald: palette.c4,
      '5': palette.c5, teal: palette.c5, cyan: palette.c5, aqua: palette.c5,
      '6': palette.c6, violet: palette.c6, purple: palette.c6, indigo: palette.c6,
      blue: palette.blue, sky: palette.blue,
    };
    return map[trimmed.toLowerCase()] || '';
  }

  function collectExportSubset(state, scope, targetFrameId) {
    var allNodes = Array.isArray(state && state.nodes) ? state.nodes : [];
    var allFrames = Array.isArray(state && state.frames) ? state.frames : [];
    var allEdges = Array.isArray(state && state.edges) ? state.edges : [];
    var effectiveScope = scope || 'all';

    var chosenFrames = [];
    var chosenNodes = [];

    if (effectiveScope === 'selection') {
      var selIds = new Set();
      if (state.selectedNodeIds && state.selectedNodeIds.size > 0) {
        state.selectedNodeIds.forEach(function (id) { selIds.add(id); });
      }
      if (state.selectedNodeId) selIds.add(state.selectedNodeId);
      chosenNodes = allNodes.filter(function (n) { return n && selIds.has(n.id); });
      if (chosenNodes.length === 0) chosenNodes = allNodes.slice();
    } else if (effectiveScope === 'frame') {
      var frame = null;
      if (targetFrameId) {
        for (var fi = 0; fi < allFrames.length; fi++) {
          if (allFrames[fi] && allFrames[fi].id === targetFrameId) { frame = allFrames[fi]; break; }
        }
      }
      if (!frame && allFrames.length > 0) frame = allFrames[0];
      if (frame) {
        chosenFrames = [frame];
        var fx = Number(frame.x || 0);
        var fy = Number(frame.y || 0);
        var fw = Number(frame.width || 420);
        var fh = Number(frame.height || 300);
        chosenNodes = allNodes.filter(function (n) {
          if (!n) return false;
          var nw = Number(n.width || 260);
          var nh = Number(n.height || 140);
          var cx = Number(n.x || 0) + nw / 2;
          var cy = Number(n.y || 0) + nh / 2;
          return cx >= fx && cx <= fx + fw && cy >= fy && cy <= fy + fh;
        });
      } else {
        chosenNodes = allNodes.slice();
      }
    } else {
      chosenFrames = allFrames.slice();
      chosenNodes = allNodes.slice();
    }

    var nodeIdSet = new Set(chosenNodes.map(function (n) { return n.id; }));
    var chosenEdges = allEdges.filter(function (e) {
      return e && nodeIdSet.has(e.source) && nodeIdSet.has(e.target);
    });

    return { frames: chosenFrames, nodes: chosenNodes, edges: chosenEdges };
  }

  function getExportNodeSize(state, n) {
    var el = state && state.nodeElements && state.nodeElements.get(n.id);
    var cached = state && state.nodeSizeCache && state.nodeSizeCache[n.id];
    var w = (n.width !== undefined && n.width !== null)
      ? Number(n.width)
      : (el && el.offsetWidth ? el.offsetWidth : (cached ? cached.w : (n.nodeType === 'shape' ? DEFAULT_SHAPE_W : 260)));
    var h = (n.height !== undefined && n.height !== null)
      ? Number(n.height)
      : (el && el.offsetHeight ? el.offsetHeight : (cached ? cached.h : (n.nodeType === 'shape' ? DEFAULT_SHAPE_H : 120)));
    return { w: Math.max(40, w), h: Math.max(40, h) };
  }

  function buildCanvasSvgExport(state, opts) {
    var o = opts || {};
    var palette = resolveThemePalette(state);
    var subset = collectExportSubset(state, o.scope || 'all', o.frameId || null);
    var padding = typeof o.padding === 'number' ? o.padding : 48;

    var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    var boxes = Object.create(null);

    for (var fi = 0; fi < subset.frames.length; fi++) {
      var f = subset.frames[fi];
      var fx = Number(f.x || 0);
      var fy = Number(f.y || 0);
      var fw = Number(f.width || 420);
      var fh = Number(f.height || 300);
      if (fx < minX) minX = fx;
      if (fy < minY) minY = fy;
      if (fx + fw > maxX) maxX = fx + fw;
      if (fy + fh > maxY) maxY = fy + fh;
    }

    for (var ni = 0; ni < subset.nodes.length; ni++) {
      var n = subset.nodes[ni];
      var sz = getExportNodeSize(state, n);
      var nx = Number(n.x || 0);
      var ny = Number(n.y || 0);
      boxes[n.id] = { x: nx, y: ny, width: sz.w, height: sz.h };
      if (nx < minX) minX = nx;
      if (ny < minY) minY = ny;
      if (nx + sz.w > maxX) maxX = nx + sz.w;
      if (ny + sz.h > maxY) maxY = ny + sz.h;
    }

    var inkStrokes = (state && Array.isArray(state.inkStrokes)) ? state.inkStrokes : [];
    for (var si = 0; si < inkStrokes.length; si++) {
      var st = inkStrokes[si];
      if (!st || !Array.isArray(st.points)) continue;
      for (var spi = 0; spi < st.points.length; spi++) {
        var pt = st.points[spi];
        if (!pt || typeof pt !== 'object') continue;
        var px = Number(pt.x);
        var py = Number(pt.y);
        if (!Number.isFinite(px) || !Number.isFinite(py)) continue;
        if (px < minX) minX = px;
        if (py < minY) minY = py;
        if (px > maxX) maxX = px;
        if (py > maxY) maxY = py;
      }
    }

    if (!isFinite(minX)) {
      minX = 0; minY = 0; maxX = 800; maxY = 500;
    }

    var vbX = Math.floor(minX - padding);
    var vbY = Math.floor(minY - padding);
    var width = Math.max(200, Math.ceil((maxX - minX) + padding * 2));
    var height = Math.max(160, Math.ceil((maxY - minY) + padding * 2));

    var parts = [
      '<?xml version="1.0" encoding="UTF-8"?>',
      '<svg xmlns="' + SVG_NS + '" width="' + width + '" height="' + height + '" viewBox="' + vbX + ' ' + vbY + ' ' + width + ' ' + height + '">',
      '<defs>',
        '<marker id="sempkm-export-arrow" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto-start-reverse">',
          '<path d="M0,0 L0,6 L7,3 z" fill="' + escapeHtml(palette.textMuted) + '"></path>',
        '</marker>',
        '<marker id="sempkm-export-arrow-accent" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto-start-reverse">',
          '<path d="M0,0 L0,6 L7,3 z" fill="' + escapeHtml(palette.accent) + '"></path>',
        '</marker>',
      '</defs>',
      '<rect x="' + vbX + '" y="' + vbY + '" width="' + width + '" height="' + height + '" fill="' + escapeHtml(palette.bg) + '"></rect>',
    ];

    // 1. Frames
    for (var fi2 = 0; fi2 < subset.frames.length; fi2++) {
      var fr = subset.frames[fi2];
      var frColor = resolveConcreteColor(fr.color, palette) || palette.border;
      parts.push(
        '<g data-export-frame="' + escapeHtml(fr.id) + '">',
          '<rect x="' + Number(fr.x || 0) + '" y="' + Number(fr.y || 0) + '" width="' + Number(fr.width || 420) + '" height="' + Number(fr.height || 300) + '" rx="10" ry="10" fill="' + escapeHtml(palette.surfaceRecessed) + '" fill-opacity="0.55" stroke="' + escapeHtml(frColor) + '" stroke-width="1.5" stroke-dasharray="6 4"></rect>',
          '<text x="' + (Number(fr.x || 0) + 14) + '" y="' + (Number(fr.y || 0) + 22) + '" font-family="sans-serif" font-size="13" font-weight="600" fill="' + escapeHtml(palette.text) + '">' + escapeHtml(fr.title || 'Frame') + '</text>',
        '</g>'
      );
    }

    // 2. Edges
    var edgesMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.edges;
    for (var ei = 0; ei < subset.edges.length; ei++) {
      var e = subset.edges[ei];
      var sBox = boxes[e.source];
      var tBox = boxes[e.target];
      if (!sBox || !tBox) continue;
      var startPt = (edgesMod && typeof edgesMod.edgePoint === 'function')
        ? edgesMod.edgePoint(sBox, tBox)
        : { x: sBox.x + sBox.width / 2, y: sBox.y + sBox.height / 2 };
      var endPt = (edgesMod && typeof edgesMod.edgePoint === 'function')
        ? edgesMod.edgePoint(tBox, sBox)
        : { x: tBox.x + tBox.width / 2, y: tBox.y + tBox.height / 2 };
      var isAnnotation = e.edgeKind === 'annotation';
      var eStroke = resolveConcreteColor(e.color, palette) || (isAnnotation ? palette.textMuted : palette.accent);
      var markerId = isAnnotation ? 'sempkm-export-arrow' : 'sempkm-export-arrow-accent';
      var markerAttr = e.arrowheads === 'none'
        ? ''
        : (e.arrowheads === 'both'
          ? (' marker-start="url(#' + markerId + ')" marker-end="url(#' + markerId + ')"')
          : (' marker-end="url(#' + markerId + ')"'));
      var dashAttr = (e.inferred || e.edgeKind === 'ephemeral-link' || e.edgeKind === 'mindmap-branch')
        ? ' stroke-dasharray="6 4"'
        : '';
      parts.push(
        '<line x1="' + Math.round(startPt.x) + '" y1="' + Math.round(startPt.y) + '" x2="' + Math.round(endPt.x) + '" y2="' + Math.round(endPt.y) + '" stroke="' + escapeHtml(eStroke) + '" stroke-width="2"' + dashAttr + markerAttr + '></line>'
      );
      if (e.label) {
        var mx = Math.round((startPt.x + endPt.x) / 2);
        var my = Math.round((startPt.y + endPt.y) / 2) - 8;
        parts.push(
          '<text x="' + mx + '" y="' + my + '" text-anchor="middle" font-family="sans-serif" font-size="11" font-weight="600" fill="' + escapeHtml(palette.text) + '">' + escapeHtml(e.label) + '</text>'
        );
      }
    }

    // 3. Nodes & Shapes
    for (var ni2 = 0; ni2 < subset.nodes.length; ni2++) {
      var node = subset.nodes[ni2];
      var b = boxes[node.id];
      var style = (node.style && typeof node.style === 'object') ? node.style : {};
      var fillCol = resolveConcreteColor(style.fill || node.color, palette) || palette.surface;
      var borderCol = resolveConcreteColor(style.border || node.typeColor || node.color, palette) || palette.border;
      var textCol = resolveConcreteColor(style.textColor, palette) || palette.text;
      var titleStr = String(node.title || node.uri || 'Card');

      parts.push('<g data-export-node="' + escapeHtml(node.id) + '" transform="translate(' + b.x + ' ' + b.y + ')">');

      if (node.nodeType === 'shape') {
        parts.push(buildShapeSvgGeometry(node.shape || 'rectangle', b.width, b.height, {
          fill: fillCol,
          stroke: borderCol,
          strokeWidth: 2,
          borderStyle: style.borderStyle || 'solid',
        }));
        parts.push(
          '<text x="' + Math.round(b.width / 2) + '" y="' + Math.round(b.height / 2 + 4) + '" text-anchor="middle" font-family="sans-serif" font-size="' + Number(style.fontSize || 13) + '" font-weight="600" fill="' + escapeHtml(textCol) + '">' + escapeHtml(titleStr) + '</text>'
        );
      } else if (node.nodeType === 'text') {
        parts.push(
          '<text x="8" y="' + Math.round(b.height / 2 + 4) + '" font-family="sans-serif" font-size="' + Number(style.fontSize || 15) + '" font-weight="600" fill="' + escapeHtml(textCol) + '">' + escapeHtml(titleStr) + '</text>'
        );
      } else {
        parts.push(
          '<rect x="0" y="0" width="' + b.width + '" height="' + b.height + '" rx="8" ry="8" fill="' + escapeHtml(fillCol) + '" stroke="' + escapeHtml(borderCol) + '" stroke-width="1.5"></rect>',
          '<text x="12" y="24" font-family="sans-serif" font-size="13" font-weight="600" fill="' + escapeHtml(textCol) + '">' + escapeHtml(titleStr.slice(0, 36)) + '</text>'
        );
        if (node.typeLabel || node.nodeType) {
          var badgeText = node.typeLabel || node.nodeType;
          parts.push(
            '<text x="12" y="42" font-family="sans-serif" font-size="10.5" fill="' + escapeHtml(palette.textMuted) + '">' + escapeHtml(badgeText) + '</text>'
          );
        }
        var subText = node.url || node.file || (node.markdown ? String(node.markdown).split(/\r?\n/)[0] : '');
        if (subText) {
          parts.push(
            '<text x="12" y="64" font-family="sans-serif" font-size="11" fill="' + escapeHtml(palette.textMuted) + '">' + escapeHtml(String(subText).slice(0, 42)) + '</text>'
          );
        }
      }

      parts.push('</g>');
    }

    // 4. Desktop Ink Annotation Layer
    var srcAiMod = root.SemPKMCanvasSourcesAi
      || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.sourcesAi)
      || null;
    if (srcAiMod && typeof srcAiMod.buildInkSvgExportMarkup === 'function') {
      parts.push(srcAiMod.buildInkSvgExportMarkup(state));
    } else if (Array.isArray(state.inkStrokes) && state.inkStrokes.length > 0) {
      var inkParts = [];
      for (var isIdx = 0; isIdx < state.inkStrokes.length; isIdx++) {
        var ist = state.inkStrokes[isIdx];
        if (!ist || !Array.isArray(ist.points) || ist.points.length === 0) continue;
        var dParts = [];
        for (var ipi = 0; ipi < ist.points.length; ipi++) {
          var ipt = ist.points[ipi];
          if (!ipt || typeof ipt !== 'object') continue;
          var ix = Number(ipt.x);
          var iy = Number(ipt.y);
          if (!Number.isFinite(ix) || !Number.isFinite(iy)) continue;
          dParts.push((dParts.length === 0 ? 'M ' : 'L ') + (Math.round(ix * 10) / 10) + ' ' + (Math.round(iy * 10) / 10));
        }
        if (dParts.length === 0) continue;
        var rawW = Number(ist.width);
        var safeW = Number.isFinite(rawW) && rawW > 0 ? Math.min(80, rawW) : (ist.tool === 'highlighter' ? 14 : 2.5);
        var rawOp = Number(ist.opacity);
        var safeOp = Number.isFinite(rawOp) && rawOp >= 0 && rawOp <= 1 ? rawOp : (ist.tool === 'highlighter' ? 0.38 : 0.92);
        inkParts.push(
          '<path d="', escapeHtml(dParts.join(' ')), '" fill="none" stroke="', escapeHtml(String(ist.color || '#0d9488')),
          '" stroke-width="', safeW, '" stroke-opacity="', safeOp,
          '" stroke-linecap="round" stroke-linejoin="round"></path>'
        );
      }
      if (inkParts.length > 0) {
        parts.push('<g class="spatial-export-ink">' + inkParts.join('') + '</g>');
      }
    }

    parts.push('</svg>');
    return {
      svg: parts.join(''),
      width: width,
      height: height,
      nodeCount: subset.nodes.length,
      edgeCount: subset.edges.length,
      frameCount: subset.frames.length,
    };
  }

  function triggerBlobDownload(filename, blobOrText, mimeType) {
    if (typeof document === 'undefined' || !document.createElement) return false;
    try {
      var blob = (typeof Blob !== 'undefined' && !(blobOrText instanceof Blob))
        ? new Blob([blobOrText], { type: mimeType || 'application/octet-stream' })
        : blobOrText;
      var url = (typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function')
        ? URL.createObjectURL(blob)
        : null;
      if (!url) return false;
      var a = document.createElement('a');
      a.setAttribute('href', url);
      a.setAttribute('download', filename);
      a.style.display = 'none';
      if (document.body) document.body.appendChild(a);
      if (typeof a.click === 'function') a.click();
      if (a.parentNode) a.parentNode.removeChild(a);
      setTimeout(function () {
        try { URL.revokeObjectURL(url); } catch (_) {}
      }, 150);
      return true;
    } catch (_) {
      return false;
    }
  }

  function exportSvg(state, opts) {
    var o = opts || {};
    var res = buildCanvasSvgExport(state, o);
    var filename = (o.filename || 'sempkm-canvas') + '.svg';
    triggerBlobDownload(filename, res.svg, 'image/svg+xml;charset=utf-8');
    if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
      root.SemPKM.showToast('Exported SVG (' + filename + ')');
    }
    return Object.assign({ ok: true, filename: filename }, res);
  }

  function renderSvgToPngBlob(svgText, width, height) {
    if (typeof document === 'undefined' || typeof Image === 'undefined') {
      return Promise.reject(new Error('Canvas PNG rendering requires a browser DOM'));
    }
    return new Promise(function (resolve, reject) {
      var scale = 2;
      var canvas = document.createElement('canvas');
      canvas.width = Math.max(1, Math.round(width * scale));
      canvas.height = Math.max(1, Math.round(height * scale));
      var ctx2d = canvas.getContext && canvas.getContext('2d');
      if (!ctx2d) {
        reject(new Error('2D canvas context unavailable'));
        return;
      }
      var svgBlob = new Blob([svgText], { type: 'image/svg+xml;charset=utf-8' });
      var url = URL.createObjectURL(svgBlob);
      var img = new Image();
      img.onload = function () {
        try {
          ctx2d.scale(scale, scale);
          ctx2d.drawImage(img, 0, 0, width, height);
          URL.revokeObjectURL(url);
          if (typeof canvas.toBlob === 'function') {
            canvas.toBlob(function (pngBlob) {
              if (pngBlob) resolve(pngBlob);
              else reject(new Error('PNG encoding failed'));
            }, 'image/png');
          } else {
            var dataUrl = canvas.toDataURL('image/png');
            var bin = atob(dataUrl.split(',')[1] || '');
            var arr = new Uint8Array(bin.length);
            for (var i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
            resolve(new Blob([arr], { type: 'image/png' }));
          }
        } catch (err) {
          URL.revokeObjectURL(url);
          reject(err);
        }
      };
      img.onerror = function () {
        URL.revokeObjectURL(url);
        reject(new Error('Failed to rasterize SVG for PNG export'));
      };
      img.src = url;
    });
  }

  function exportPng(state, opts) {
    var o = opts || {};
    var res = buildCanvasSvgExport(state, o);
    var filename = (o.filename || 'sempkm-canvas') + '.png';
    return renderSvgToPngBlob(res.svg, res.width, res.height)
      .then(function (blob) {
        triggerBlobDownload(filename, blob, 'image/png');
        if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
          root.SemPKM.showToast('Exported PNG (' + filename + ')');
        }
        return { ok: true, filename: filename, size: blob.size, width: res.width, height: res.height };
      });
  }

  function copyAsPng(state, opts) {
    var o = opts || {};
    var res = buildCanvasSvgExport(state, o);
    return renderSvgToPngBlob(res.svg, res.width, res.height)
      .then(function (blob) {
        if (
          typeof navigator !== 'undefined'
          && navigator.clipboard
          && typeof navigator.clipboard.write === 'function'
          && typeof root.ClipboardItem === 'function'
        ) {
          var item = new root.ClipboardItem({ 'image/png': blob });
          return navigator.clipboard.write([item]).then(function () {
            if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
              root.SemPKM.showToast('Copied canvas PNG to clipboard');
            }
            return { ok: true, method: 'clipboard', size: blob.size };
          });
        }
        var filename = (o.filename || 'sempkm-canvas') + '.png';
        triggerBlobDownload(filename, blob, 'image/png');
        if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
          root.SemPKM.showToast('Clipboard image unavailable — downloaded ' + filename);
        }
        return { ok: true, method: 'download-fallback', filename: filename, size: blob.size };
      });
  }

  // ------------------------------------------------------------------
  // Interactive Popovers (Shape Picker, Mermaid Paste, Export Menu)
  // ------------------------------------------------------------------

  function openMermaidPasteDialog(state, ctx) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-mermaid-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Paste Mermaid Flowchart');

    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    popover.style.position = 'fixed';
    popover.style.left = Math.max(12, Math.round((vw - 440) / 2)) + 'px';
    popover.style.top = Math.max(12, Math.round((vh - 360) / 2)) + 'px';

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Paste Mermaid Flowchart</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<form class="spatial-popover-form">',
        '<label class="spatial-popover-field">',
          '<span>Mermaid Definition (flowchart / graph TD, TB, LR, RL)</span>',
          '<textarea name="mermaid" class="spatial-popover-textarea" rows="8" placeholder="flowchart LR&#10;  A[Start] --> B{Decision}&#10;  B -->|Yes| C([Ship])&#10;  B -->|No| D[(Archive)]"></textarea>',
        '</label>',
        '<div class="spatial-popover-error" hidden></div>',
        '<div class="spatial-popover-actions">',
          '<button type="button" class="spatial-popover-btn-secondary" data-action="cancel">Cancel</button>',
          '<button type="submit" class="spatial-popover-btn-primary">Insert Diagram</button>',
        '</div>',
      '</form>',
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
      if (e.key === 'Escape') { e.preventDefault(); close(); }
    }
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    registerActivePopover(popover, close);

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);
    popover.querySelector('[data-action="cancel"]').addEventListener('click', close);

    var textarea = popover.querySelector('textarea[name="mermaid"]');
    var errorEl = popover.querySelector('.spatial-popover-error');
    if (textarea) {
      textarea.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape') e.stopPropagation();
      });
      if (typeof textarea.focus === 'function') {
        try { textarea.focus(); } catch (_) {}
      }
    }

    popover.querySelector('form').addEventListener('submit', function (e) {
      e.preventDefault();
      if (errorEl) errorEl.hidden = true;
      var raw = textarea ? String(textarea.value || '').trim() : '';
      if (!raw) {
        if (errorEl) { errorEl.textContent = 'Paste a Mermaid flowchart or graph diagram.'; errorEl.hidden = false; }
        return;
      }
      try {
        var wp = null;
        if (ctx && ctx.worldPos && typeof ctx.worldPos === 'object') {
          var wpx = typeof ctx.worldPos.x === 'number' ? ctx.worldPos.x : ctx.worldPos.originX;
          var wpy = typeof ctx.worldPos.y === 'number' ? ctx.worldPos.y : ctx.worldPos.originY;
          if (typeof wpx === 'number' && isFinite(wpx) && typeof wpy === 'number' && isFinite(wpy)) {
            wp = { x: wpx, y: wpy };
          }
        }
        if (!wp && ctx && typeof ctx.getViewportCenterWorld === 'function') {
          wp = ctx.getViewportCenterWorld();
        }
        if (!wp) wp = { x: 120, y: 120 };
        var imported = importMermaidToCanvas(state, raw, { x: wp.x - 200, y: wp.y - 120 });
        close();
        if (ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation('Imported Mermaid diagram (' + imported.nodes.length + ' shapes)');
        }
      } catch (err) {
        if (errorEl) {
          errorEl.textContent = (err && err.message) ? err.message : 'Invalid Mermaid syntax';
          errorEl.hidden = false;
        }
      }
    });

    return popover;
  }

  function openLinkPromptDialog(state, ctx, worldPos) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-link-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Insert Link Card');

    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    popover.style.position = 'fixed';
    popover.style.left = Math.max(12, Math.round((vw - 340) / 2)) + 'px';
    popover.style.top = Math.max(12, Math.round((vh - 240) / 2)) + 'px';

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Add Link Card</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<form class="spatial-popover-form">',
        '<label class="spatial-popover-field">',
          '<span>URL</span>',
          '<input type="url" name="url" class="spatial-popover-input" placeholder="https://example.org" required autocomplete="off">',
        '</label>',
        '<label class="spatial-popover-field">',
          '<span>Title (optional)</span>',
          '<input type="text" name="title" class="spatial-popover-input" placeholder="Link title" autocomplete="off">',
        '</label>',
        '<div class="spatial-popover-actions">',
          '<button type="button" class="spatial-popover-btn-secondary" data-action="cancel">Cancel</button>',
          '<button type="submit" class="spatial-popover-btn-primary">Add Link</button>',
        '</div>',
      '</form>',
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
      if (e.key === 'Escape') { e.preventDefault(); close(); }
    }
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    registerActivePopover(popover, close);

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);
    popover.querySelector('[data-action="cancel"]').addEventListener('click', close);

    var urlInput = popover.querySelector('input[name="url"]');
    var titleInput = popover.querySelector('input[name="title"]');
    [urlInput, titleInput].forEach(function (inp) {
      if (inp) inp.addEventListener('keydown', function (e) { if (e.key !== 'Escape') e.stopPropagation(); });
    });
    if (urlInput && typeof urlInput.focus === 'function') {
      try { urlInput.focus(); } catch (_) {}
    }

    popover.querySelector('form').addEventListener('submit', function (e) {
      e.preventDefault();
      var urlVal = urlInput ? String(urlInput.value || '').trim() : '';
      if (!urlVal) return;
      var wp = worldPos || (ctx && typeof ctx.getViewportCenterWorld === 'function' ? ctx.getViewportCenterWorld() : { x: 144, y: 144 });
      var node = createLinkNode(state, {
        url: urlVal,
        title: (titleInput && titleInput.value.trim()) ? titleInput.value.trim() : undefined,
        x: wp.x - 132,
        y: wp.y - 72,
      });
      close();
      if (node && ctx && typeof ctx.commitMutation === 'function') {
        ctx.commitMutation('Added link card');
        if (typeof ctx.selectNode === 'function') ctx.selectNode(node.id);
      }
    });

    return popover;
  }

  function triggerAttachmentFilePicker(state, ctx, worldPos) {
    if (typeof document === 'undefined' || !document.body) return;
    var input = document.createElement('input');
    input.type = 'file';
    input.accept = 'image/png,image/jpeg,image/webp,image/gif,image/svg+xml,application/pdf';
    input.style.display = 'none';
    document.body.appendChild(input);

    input.addEventListener('change', function () {
      var file = input.files && input.files[0];
      if (input.parentNode) input.parentNode.removeChild(input);
      if (!file) return;
      uploadAttachment(file, { filename: file.name })
        .then(function (saved) {
          var wp = worldPos || (ctx && typeof ctx.getViewportCenterWorld === 'function' ? ctx.getViewportCenterWorld() : { x: 144, y: 144 });
          var isImage = String(saved.mimeType || '').indexOf('image/') === 0;
          var node = isImage
            ? createImageNode(state, {
                attachmentId: saved.attachmentId,
                mimeType: saved.mimeType,
                imageSrc: saved.url,
                file: saved.filename,
                fileSize: saved.sizeBytes,
                title: saved.filename,
                x: wp.x - 144,
                y: wp.y - 108,
              })
            : createFileNode(state, {
                attachmentId: saved.attachmentId,
                mimeType: saved.mimeType,
                file: saved.url,
                fileSize: saved.sizeBytes,
                title: saved.filename,
                x: wp.x - 132,
                y: wp.y - 84,
              });
          if (node && ctx && typeof ctx.commitMutation === 'function') {
            ctx.commitMutation('Uploaded ' + saved.filename);
            if (typeof ctx.selectNode === 'function') ctx.selectNode(node.id);
          }
        })
        .catch(function (err) {
          if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast((err && err.message) ? err.message : 'Upload failed', { type: 'error' });
          }
        });
    });
    input.click();
  }

  function openShapePickerPopover(state, anchorEl, ctx, worldPos) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el
      && root.__sempkmActiveCanvasPopover.el.classList
      && root.__sempkmActiveCanvasPopover.el.classList.contains('spatial-shape-picker-popover')) {
      dismissActivePopover();
      return null;
    }
    dismissActivePopover();

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-shape-picker-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Insert Freeform Vocabulary Item');

    var rect = (anchorEl && typeof anchorEl.getBoundingClientRect === 'function')
      ? anchorEl.getBoundingClientRect()
      : { left: 200, top: 72, bottom: 72 };
    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    var estH = 380;
    var topPos = (rect.top > vh * 0.62)
      ? Math.max(12, Math.round(rect.top - estH - 10))
      : Math.max(12, Math.min(vh - estH - 12, Math.round((rect.bottom || 72) + 6)));
    popover.style.position = 'fixed';
    popover.style.left = Math.max(12, Math.min(vw - 296, Math.round(rect.left || 200))) + 'px';
    popover.style.top = topPos + 'px';

    var shapeBtns = SHAPE_DEFINITIONS.map(function (sh) {
      return '<button type="button" class="spatial-shape-grid-btn" data-vocab-shape="' + escapeHtml(sh.id) + '" title="' + escapeHtml(sh.hint) + '">'
        + '<span class="spatial-shape-grid-preview">' + buildShapeSvgMarkup(sh.id, 36, 26) + '</span>'
        + '<span class="spatial-shape-grid-label">' + escapeHtml(sh.label) + '</span>'
        + '</button>';
    }).join('');

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Freeform Shapes &amp; Cards</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-shape-grid" role="group" aria-label="Shapes">', shapeBtns, '</div>',
      '<div class="spatial-popover-divider"></div>',
      '<div class="spatial-popover-list" role="menu">',
        '<button type="button" class="spatial-popover-item" data-vocab-action="text" role="menuitem"><span class="spatial-popover-item-label">Bare Text Label</span><span class="spatial-popover-item-hint">Chromeless</span></button>',
        '<button type="button" class="spatial-popover-item" data-vocab-action="link" role="menuitem"><span class="spatial-popover-item-label">Link Card…</span><span class="spatial-popover-item-hint">URL + host</span></button>',
        '<button type="button" class="spatial-popover-item" data-vocab-action="upload" role="menuitem"><span class="spatial-popover-item-label">Upload Image / PDF…</span><span class="spatial-popover-item-hint">≤ 10 MB</span></button>',
        '<button type="button" class="spatial-popover-item" data-vocab-action="mermaid" role="menuitem"><span class="spatial-popover-item-label">Paste Mermaid…</span><span class="spatial-popover-item-hint">flowchart</span></button>',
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

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);

    popover.addEventListener('click', function (e) {
      var shapeBtn = e.target && e.target.closest ? e.target.closest('[data-vocab-shape]') : null;
      var wp = worldPos || (ctx && typeof ctx.getViewportCenterWorld === 'function' ? ctx.getViewportCenterWorld() : { x: 144, y: 144 });
      if (shapeBtn) {
        var shapeName = shapeBtn.getAttribute('data-vocab-shape');
        close();
        var created = createShapeNode(state, {
          shape: shapeName,
          x: wp.x - 96,
          y: wp.y - 60,
        });
        if (created && ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation('Added ' + shapeName + ' shape');
          if (typeof ctx.selectNode === 'function') ctx.selectNode(created.id);
        }
        return;
      }
      var actionBtn = e.target && e.target.closest ? e.target.closest('[data-vocab-action]') : null;
      if (!actionBtn) return;
      var action = actionBtn.getAttribute('data-vocab-action');
      close();
      if (action === 'text') {
        var txtNode = createTextNode(state, { x: wp.x - 108, y: wp.y - 36 });
        if (txtNode && ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation('Added text label');
          if (typeof ctx.selectNode === 'function') ctx.selectNode(txtNode.id);
          if (typeof ctx.enterInlineEdit === 'function') ctx.enterInlineEdit(txtNode.id, { focusTitle: true });
        }
      } else if (action === 'link') {
        openLinkPromptDialog(state, ctx, wp);
      } else if (action === 'upload') {
        triggerAttachmentFilePicker(state, ctx, wp);
      } else if (action === 'mermaid') {
        var mermaidCtx = worldPos ? Object.assign({}, ctx || {}, { worldPos: worldPos }) : ctx;
        openMermaidPasteDialog(state, mermaidCtx);
      }
    });

    return popover;
  }

  function openExportPopover(state, anchorEl, ctx) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el
      && root.__sempkmActiveCanvasPopover.el.classList
      && root.__sempkmActiveCanvasPopover.el.classList.contains('spatial-export-popover')) {
      dismissActivePopover();
      return null;
    }
    dismissActivePopover();

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-export-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Export Canvas');

    var rect = (anchorEl && typeof anchorEl.getBoundingClientRect === 'function')
      ? anchorEl.getBoundingClientRect()
      : { right: 420, bottom: 72 };
    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    popover.style.position = 'fixed';
    popover.style.left = Math.max(12, Math.min(vw - 322, Math.round((rect.right || 420) - 310))) + 'px';
    popover.style.top = Math.max(12, Math.min(vh - 380, Math.round((rect.bottom || 72) + 6))) + 'px';

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Export Canvas</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-popover-body">',
        '<label class="spatial-popover-field">',
          '<span>Scope</span>',
          '<select name="scope" class="spatial-popover-select">',
            '<option value="all">Full Canvas</option>',
            '<option value="frame">First / Selected Frame</option>',
            '<option value="selection">Current Selection</option>',
          '</select>',
        '</label>',
      '</div>',
      '<div class="spatial-popover-list" role="menu">',
        '<button type="button" class="spatial-popover-item" data-export-op="svg" role="menuitem"><span class="spatial-popover-item-label">Export SVG (.svg)</span><span class="spatial-popover-badge">Vector</span></button>',
        '<button type="button" class="spatial-popover-item" data-export-op="png" role="menuitem"><span class="spatial-popover-item-label">Export PNG (.png)</span><span class="spatial-popover-badge">2x</span></button>',
        '<button type="button" class="spatial-popover-item" data-export-op="copy-png" role="menuitem"><span class="spatial-popover-item-label">Copy as PNG</span><span class="spatial-popover-badge">Clipboard</span></button>',
        '<button type="button" class="spatial-popover-item" data-export-op="jsoncanvas" role="menuitem"><span class="spatial-popover-item-label">Export JSON Canvas (.canvas)</span><span class="spatial-popover-badge">1.0</span></button>',
      '</div>',
      '<div class="spatial-interop-compat-note" data-role="jsoncanvas-compat-note">',
        '<strong>Compatibility note:</strong> External JSON Canvas readers ignore SemPKM semantic metadata (RDF IRIs, Smart Frame queries/assertions, and asserted vs. annotation edge types), while preserving standard cards, shapes, and colors.',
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

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);
    var scopeSelect = popover.querySelector('select[name="scope"]');

    popover.addEventListener('click', function (e) {
      var btn = e.target && e.target.closest ? e.target.closest('[data-export-op]') : null;
      if (!btn) return;
      var op = btn.getAttribute('data-export-op');
      var scope = scopeSelect ? scopeSelect.value : 'all';
      close();
      if (op === 'svg') {
        exportSvg(state, { scope: scope });
      } else if (op === 'png') {
        exportPng(state, { scope: scope }).catch(function (err) {
          if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast((err && err.message) ? err.message : 'PNG export failed', { type: 'error' });
          }
        });
      } else if (op === 'copy-png') {
        copyAsPng(state, { scope: scope }).catch(function (err) {
          if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast((err && err.message) ? err.message : 'Copy PNG failed', { type: 'error' });
          }
        });
      } else if (op === 'jsoncanvas') {
        if (ctx && typeof ctx.exportJsonCanvas === 'function') {
          ctx.exportJsonCanvas();
        } else if (root.SemPKMCanvasInterop && typeof root.SemPKMCanvasInterop.exportJsonCanvas === 'function') {
          root.SemPKMCanvasInterop.exportJsonCanvas(state, state.currentSessionId, 'sempkm-canvas');
        }
      }
    });

    return popover;
  }

  function ensureVocabToolbarControls(state, ctx) {
    if (!state || !state.hostEl || typeof document === 'undefined') return;
    state._vocabCtx = ctx;
    var dockCreateEl = state.hostEl.querySelector('[data-role="canvas-dock-create"]');
    var exportSlotEl = state.hostEl.querySelector('[data-role="canvas-export-slot"]');
    var actionsEl = state.hostEl.querySelector('.canvas-page-actions');
    var targetEl = dockCreateEl || actionsEl;
    if (!targetEl) return;
    if (state.hostEl.querySelector('[data-role="canvas-vocab-group"]')) return;

    var SVG_SHAPES = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8.3 10a.7.7 0 0 1-.626-1.079L11.4 3a.7.7 0 0 1 1.198-.043L16.3 8.9a.7.7 0 0 1-.572 1.1Z"></path><rect x="3" y="14" width="7" height="7" rx="1"></rect><circle cx="17.5" cy="17.5" r="3.5"></circle></svg>';
    var SVG_ARROW = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="7" y1="17" x2="17" y2="7"></line><polyline points="7 7 17 7 17 17"></polyline></svg>';
    var SVG_EXPORT = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path><polyline points="17 8 12 3 7 8"></polyline><line x1="12" y1="3" x2="12" y2="15"></line></svg>';

    var group = document.createElement('div');
    group.className = 'canvas-toolbar-group';
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', 'Freeform vocabulary tools');
    group.setAttribute('data-role', 'canvas-vocab-group');
    var groupButtons = [
      '<button class="canvas-tb-btn" data-role="canvas-shape-menu" type="button" title="Insert shapes, bare text, links, images/PDFs, or Mermaid" aria-haspopup="menu">' + SVG_SHAPES + '<span class="canvas-tb-label">Shape</span></button>',
      '<button class="canvas-tb-btn" data-role="canvas-annotation-mode" type="button" title="Draw untyped annotation arrows on port drag" aria-pressed="false">' + SVG_ARROW + '<span class="canvas-tb-label">Arrow</span></button>',
    ];
    if (!exportSlotEl) {
      groupButtons.push('<button class="canvas-tb-btn" data-role="canvas-export-menu" type="button" title="Export SVG, PNG, or JSON Canvas" aria-haspopup="menu">' + SVG_EXPORT + '<span class="canvas-tb-label">Export</span></button>');
    }
    group.innerHTML = groupButtons.join('');

    if (dockCreateEl) {
      var dockSep = dockCreateEl.querySelector('.canvas-dock-sep');
      if (dockSep && dockSep.parentNode === dockCreateEl) {
        dockCreateEl.insertBefore(group, dockSep);
      } else {
        dockCreateEl.appendChild(group);
      }
    } else {
      var craftGroup = actionsEl.querySelector('[data-role="canvas-craft-group"]');
      var lodPill = actionsEl.querySelector('.canvas-lod-pill');
      var anchorTarget = craftGroup || lodPill;
      if (anchorTarget && anchorTarget.parentNode === actionsEl) {
        actionsEl.insertBefore(group, anchorTarget);
      } else {
        actionsEl.appendChild(group);
      }
    }

    var exportBtn = null;
    if (exportSlotEl && !exportSlotEl.querySelector('[data-role="canvas-export-menu"]')) {
      exportBtn = document.createElement('button');
      exportBtn.className = 'canvas-tb-btn';
      exportBtn.setAttribute('data-role', 'canvas-export-menu');
      exportBtn.type = 'button';
      exportBtn.title = 'Export SVG, PNG, or JSON Canvas';
      exportBtn.setAttribute('aria-haspopup', 'menu');
      exportBtn.innerHTML = SVG_EXPORT + '<span class="canvas-tb-label">Export</span>';
      exportSlotEl.appendChild(exportBtn);
    } else {
      exportBtn = group.querySelector('[data-role="canvas-export-menu"]');
    }

    var shapeBtn = group.querySelector('[data-role="canvas-shape-menu"]');
    var arrowBtn = group.querySelector('[data-role="canvas-annotation-mode"]');

    if (shapeBtn) {
      shapeBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        openShapePickerPopover(state, shapeBtn, state._vocabCtx || ctx);
      });
    }
    if (arrowBtn) {
      arrowBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        state.annotationArrowMode = !state.annotationArrowMode;
        arrowBtn.classList.toggle('is-active', !!state.annotationArrowMode);
        arrowBtn.setAttribute('aria-pressed', state.annotationArrowMode ? 'true' : 'false');
        var curCtx = state._vocabCtx || ctx;
        if (curCtx && typeof curCtx.setStatus === 'function') {
          curCtx.setStatus(state.annotationArrowMode ? 'Annotation arrow mode ON' : 'Annotation arrow mode OFF');
        }
      });
    }
    if (exportBtn) {
      exportBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        openExportPopover(state, exportBtn, state._vocabCtx || ctx);
      });
    }
  }

  var api = {
    SHAPE_DEFINITIONS: SHAPE_DEFINITIONS,
    normalizeShapeName: normalizeShapeName,
    isValidShapeName: isValidShapeName,
    buildShapeSvgGeometry: buildShapeSvgGeometry,
    buildShapeSvgMarkup: buildShapeSvgMarkup,
    createShapeNode: createShapeNode,
    createTextNode: createTextNode,
    createLinkNode: createLinkNode,
    createFileNode: createFileNode,
    createImageNode: createImageNode,
    deriveHostname: deriveHostname,
    formatBytes: formatBytes,
    uploadAttachment: uploadAttachment,
    fetchProtoShapes: fetchProtoShapes,
    resolveProtoTypeForShape: resolveProtoTypeForShape,
    findRecurringUnpromotedShapeGroups: findRecurringUnpromotedShapeGroups,
    renderProtoProposalBanner: renderProtoProposalBanner,
    isMermaidDiagramText: isMermaidDiagramText,
    parseMermaidFlowchart: parseMermaidFlowchart,
    importMermaidToCanvas: importMermaidToCanvas,
    buildCanvasSvgExport: buildCanvasSvgExport,
    exportSvg: exportSvg,
    exportPng: exportPng,
    copyAsPng: copyAsPng,
    openMermaidPasteDialog: openMermaidPasteDialog,
    openLinkPromptDialog: openLinkPromptDialog,
    triggerAttachmentFilePicker: triggerAttachmentFilePicker,
    openShapePickerPopover: openShapePickerPopover,
    openExportPopover: openExportPopover,
    ensureVocabToolbarControls: ensureVocabToolbarControls,
  };

  root.SemPKMCanvasVocab = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.vocab = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
