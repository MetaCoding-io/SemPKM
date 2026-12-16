/**
 * SemPKM Spatial Canvas — JSON Canvas 1.0 Interop & Nested Canvas Portals
 *
 * Exposes window.SemPKMCanvasInterop (and __SemPKMCanvasModules.interop / module.exports):
 *   - exportJsonCanvas(state, sessionId, sessionName)
 *   - openImportDialog(state, callbacks)
 *   - createPortalNode(state, opts)
 *   - renderPortalBody(state, node, bodyEl, callbacks)
 */
(function (root) {
  'use strict';

  var GRID = 24;
  var DEFAULT_PORTAL_W = 260;
  var DEFAULT_PORTAL_H = 116;

  var SVG_X = '<svg class="spatial-icon spatial-icon-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

  var COLOR_NAME_TO_JSONCANVAS = {
    red: '1',
    orange: '2',
    amber: '3',
    yellow: '3',
    green: '4',
    emerald: '4',
    teal: '5',
    cyan: '5',
    blue: '5',
    violet: '6',
    purple: '6',
  };

  var portalCounter = 0;

  function snap(value) {
    return Math.round(Number(value || 0) / GRID) * GRID;
  }

  function nextPortalId() {
    portalCounter += 1;
    return 'portal_' + Date.now().toString(36) + '_' + portalCounter + '_' + Math.random().toString(36).slice(2, 6);
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function slugifyFilename(name) {
    var base = String(name || 'sempkm-canvas')
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '');
    return (base || 'sempkm-canvas') + '.canvas';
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

  function mapColorToJsonCanvas(color) {
    if (!color || typeof color !== 'string') return undefined;
    var trimmed = color.trim();
    if (/^#[0-9a-f]{6}$/i.test(trimmed)) return trimmed.toLowerCase();
    if (/^#[0-9a-f]{3}$/i.test(trimmed)) {
      return ('#' + trimmed[1] + trimmed[1] + trimmed[2] + trimmed[2] + trimmed[3] + trimmed[3]).toLowerCase();
    }
    if (/^#[0-9a-f]{8}$/i.test(trimmed)) return ('#' + trimmed.slice(1, 7)).toLowerCase();
    if (/^[1-6]$/.test(trimmed)) return trimmed;
    return COLOR_NAME_TO_JSONCANVAS[trimmed.toLowerCase()];
  }

  /**
   * Build a spec-compliant Obsidian JSON Canvas 1.0 object client-side
   * (used for unsaved canvases or when the server export endpoint is unavailable).
   */
  function buildJsonCanvasClientSide(state) {
    var jcNodes = [];
    var jcEdges = [];
    var frames = (state && Array.isArray(state.frames)) ? state.frames : [];
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    var edges = (state && Array.isArray(state.edges)) ? state.edges : [];

    for (var fi = 0; fi < frames.length; fi++) {
      var f = frames[fi];
      if (!f) continue;
      var groupNode = {
        id: String(f.id || ('frame_' + fi)),
        type: 'group',
        x: Math.round(Number(f.x || 0)),
        y: Math.round(Number(f.y || 0)),
        width: Math.round(Number(f.width || 420)),
        height: Math.round(Number(f.height || 300)),
        label: String(f.title || 'Frame'),
      };
      var fColor = mapColorToJsonCanvas(f.color);
      if (fColor) groupNode.color = fColor;
      var frameMeta = { mode: f.mode || 'group' };
      if (f.collapsed) frameMeta.collapsed = true;
      if (f.queryConfig) frameMeta.queryConfig = f.queryConfig;
      if (f.assertConfig) frameMeta.assertConfig = f.assertConfig;
      groupNode.sempkm = frameMeta;
      jcNodes.push(groupNode);
    }

    for (var ni = 0; ni < nodes.length; ni++) {
      var n = nodes[ni];
      if (!n) continue;
      var title = String(n.title || n.id || 'Untitled');
      var md = String(n.markdown || '').trim();
      var text = md
        ? (md.indexOf('#') === 0 ? md : ('# ' + title + '\n\n' + md))
        : ('# ' + title);

      var jcNode = {
        id: String(n.id),
        x: Math.round(Number(n.x || 0)),
        y: Math.round(Number(n.y || 0)),
        width: Math.round(Number(n.width || 260)),
        height: Math.round(Number(n.height || 160)),
      };
      if ((n.nodeType === 'link' || (n.url && !n.uri)) && n.url) {
        jcNode.type = 'link';
        jcNode.url = String(n.url);
      } else if ((n.nodeType === 'file' || n.nodeType === 'image' || n.file) && (n.file || n.imageSrc)) {
        jcNode.type = 'file';
        jcNode.file = String(n.file || n.imageSrc);
        if (n.subpath) jcNode.subpath = String(n.subpath);
      } else {
        jcNode.type = 'text';
        jcNode.text = text;
      }
      var nColor = mapColorToJsonCanvas(n.color || n.typeColor);
      if (nColor) jcNode.color = nColor;

      var sempkmMeta = { title: title };
      if (n.uri) sempkmMeta.uri = n.uri;
      if (n.storage) sempkmMeta.storage = n.storage;
      if (n.nodeType) sempkmMeta.nodeType = n.nodeType;
      if (n.file) sempkmMeta.file = n.file;
      if (n.subpath) sempkmMeta.subpath = n.subpath;
      if (n.url) sempkmMeta.url = n.url;
      if (n.imageSrc) sempkmMeta.imageSrc = n.imageSrc;
      if (n.marginNotes) sempkmMeta.marginNotes = n.marginNotes;
      if (n.convoMeta) sempkmMeta.convoMeta = n.convoMeta;
      if (n.portalSessionId) sempkmMeta.portalSessionId = n.portalSessionId;
      if (n.portalMeta) sempkmMeta.portalMeta = n.portalMeta;
      if (n.blockType) sempkmMeta.blockType = n.blockType;
      if (n.blockConfig) sempkmMeta.blockConfig = n.blockConfig;
      if (n.parentId) sempkmMeta.parentId = n.parentId;
      if (n.typeIri) sempkmMeta.typeIri = n.typeIri;
      if (n.typeLabel) sempkmMeta.typeLabel = n.typeLabel;
      if (n.embedConfig) sempkmMeta.embedConfig = n.embedConfig;
      if (n.shape) sempkmMeta.shape = n.shape;
      if (n.style) sempkmMeta.style = n.style;
      if (n.mimeType) sempkmMeta.mimeType = n.mimeType;
      if (n.attachmentId) sempkmMeta.attachmentId = n.attachmentId;
      if (n.fileSize) sempkmMeta.fileSize = n.fileSize;
      jcNode.sempkm = sempkmMeta;

      if (n.styleAttributes && typeof n.styleAttributes === 'object') {
        jcNode.styleAttributes = Object.assign({}, n.styleAttributes);
      } else if (n.shape || (n.style && (n.style.borderStyle || n.style.textAlign))) {
        var sa = {};
        if (n.shape) sa.shape = n.shape;
        if (n.style && n.style.borderStyle) sa.border = n.style.borderStyle;
        if (n.style && n.style.textAlign) sa.textAlign = n.style.textAlign;
        if (Object.keys(sa).length > 0) jcNode.styleAttributes = sa;
      }
      if (n.zIndex != null) jcNode.zIndex = n.zIndex;
      if (n.locked) jcNode.locked = true;

      jcNodes.push(jcNode);
    }

    for (var ei = 0; ei < edges.length; ei++) {
      var e = edges[ei];
      if (!e || !e.source || !e.target) continue;
      var jcEdge = {
        id: String(e.id || (e.source + '->' + e.target)),
        fromNode: String(e.source),
        toNode: String(e.target),
      };
      if (e.fromSide) jcEdge.fromSide = String(e.fromSide);
      if (e.toSide) jcEdge.toSide = String(e.toSide);
      if (e.fromEnd) jcEdge.fromEnd = String(e.fromEnd);
      if (e.toEnd) jcEdge.toEnd = String(e.toEnd);
      var eColor = mapColorToJsonCanvas(e.color);
      if (eColor) jcEdge.color = eColor;
      if (e.label) jcEdge.label = String(e.label);
      var edgeMeta = {};
      if (e.edgeKind) edgeMeta.edgeKind = e.edgeKind;
      if (e.predicate) edgeMeta.predicate = e.predicate;
      if (e.inferred) edgeMeta.inferred = true;
      if (e.mirrored) edgeMeta.mirrored = true;
      if (e.wikilink) edgeMeta.wikilink = true;
      if (Object.keys(edgeMeta).length > 0) jcEdge.sempkm = edgeMeta;
      if (e.styleAttributes && typeof e.styleAttributes === 'object') {
        jcEdge.styleAttributes = Object.assign({}, e.styleAttributes);
      }
      jcEdges.push(jcEdge);
    }

    var docOut = {
      nodes: jcNodes,
      edges: jcEdges,
    };
    if (state && state.metadata && typeof state.metadata === 'object' && Object.keys(state.metadata).length > 0) {
      docOut.metadata = Object.assign({}, state.metadata);
    }
    return docOut;
  }

  /**
   * Trigger a client-side file download cleanly in browser environments.
   */
  function triggerFileDownload(filename, jsonString) {
    if (typeof document === 'undefined' || !document.createElement) return false;
    try {
      var url = null;
      var shouldRevoke = false;
      if (typeof Blob !== 'undefined' && typeof URL !== 'undefined' && typeof URL.createObjectURL === 'function') {
        var blob = new Blob([jsonString], { type: 'application/json;charset=utf-8' });
        url = URL.createObjectURL(blob);
        shouldRevoke = true;
      } else {
        url = 'data:application/json;charset=utf-8,' + encodeURIComponent(jsonString);
      }

      var a = document.createElement('a');
      a.setAttribute('href', url);
      a.setAttribute('download', filename);
      a.style.display = 'none';
      if (document.body) document.body.appendChild(a);
      if (typeof a.click === 'function') a.click();
      if (a.parentNode) a.parentNode.removeChild(a);
      if (shouldRevoke && typeof URL.revokeObjectURL === 'function') {
        setTimeout(function () {
          try { URL.revokeObjectURL(url); } catch (_) {}
        }, 100);
      }
      return true;
    } catch (_) {
      return false;
    }
  }

  /**
   * 1. Download a `.canvas` JSON Canvas 1.0 file.
   *    Calls GET /api/canvas/sessions/{sessionId}/export-jsoncanvas when saved,
   *    or builds a spec-compliant client-side JSON Canvas 1.0 fallback when unsaved.
   */
  function exportJsonCanvas(state, sessionId, sessionName) {
    var effectiveSessionId = sessionId || (state && state.currentSessionId) || null;
    var filename = slugifyFilename(sessionName || 'sempkm-canvas');

    function finishDownload(jsonCanvas, source) {
      var serialized = JSON.stringify(jsonCanvas, null, 2);
      triggerFileDownload(filename, serialized);
      if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
        root.SemPKM.showToast('Exported .canvas (' + filename + ')');
      }
      return {
        ok: true,
        filename: filename,
        source: source,
        jsonCanvas: jsonCanvas,
      };
    }

    if (effectiveSessionId) {
      var url = '/api/canvas/sessions/' + encodeURIComponent(effectiveSessionId) + '/export-jsoncanvas';
      return Promise.resolve()
        .then(function () { return getApiFetch()(url, { silent: true }); })
        .then(function (resp) {
          if (!resp || (typeof resp.ok === 'boolean' && !resp.ok)) {
            throw new Error('Server export unavailable');
          }
          return resp.json();
        })
        .then(function (data) {
          if (!data || typeof data !== 'object') {
            throw new Error('Invalid JSON Canvas response');
          }
          return finishDownload(data, 'server');
        })
        .catch(function () {
          // Graceful client-side fallback if session isn't persisted or offline
          return finishDownload(buildJsonCanvasClientSide(state), 'client-fallback');
        });
    }

    return Promise.resolve(finishDownload(buildJsonCanvasClientSide(state), 'client'));
  }

  /**
   * 2. Mount a document.body dialog letting the user upload a .canvas file
   *    or paste JSON Canvas 1.0, posting to POST /api/canvas/sessions/import-jsoncanvas.
   */
  function openImportDialog(state, callbacks) {
    var cb = callbacks || {};
    dismissActivePopover();
    if (typeof document === 'undefined' || !document.body) return null;

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-interop-import-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Import JSON Canvas 1.0');

    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    var dialogW = 420;
    var dialogH = 380;
    popover.style.position = 'fixed';
    popover.style.left = Math.max(12, Math.round((vw - dialogW) / 2)) + 'px';
    popover.style.top = Math.max(12, Math.round((vh - dialogH) / 2)) + 'px';

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Import JSON Canvas 1.0 (.canvas)</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<form class="spatial-popover-form">',
        '<label class="spatial-popover-field">',
          '<span>Canvas Name</span>',
          '<input type="text" name="name" class="spatial-popover-input" placeholder="Imported Canvas" autocomplete="off">',
        '</label>',
        '<label class="spatial-popover-field">',
          '<span>Upload .canvas File</span>',
          '<input type="file" name="file" class="spatial-interop-file-input" accept=".canvas,.json,application/json">',
        '</label>',
        '<label class="spatial-popover-field">',
          '<span>Or Paste JSON Canvas 1.0</span>',
          '<textarea name="jsonCanvas" class="spatial-popover-textarea" rows="6" placeholder="{ &quot;nodes&quot;: [...], &quot;edges&quot;: [...] }"></textarea>',
        '</label>',
        '<div class="spatial-interop-compat-note">',
          'Supports JSON Canvas 1.0 and Advanced Canvas <code>styleAttributes</code> (shapes, borders, path styles). Strict JSON Canvas 1.0 viewers gracefully ignore extended fields.',
        '</div>',
        '<div class="spatial-popover-error" hidden></div>',
        '<div class="spatial-popover-actions">',
          '<button type="button" class="spatial-popover-btn-secondary" data-action="cancel">Cancel</button>',
          '<button type="submit" class="spatial-popover-btn-primary">Import Canvas</button>',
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
    var cancelBtn = popover.querySelector('[data-action="cancel"]');
    if (cancelBtn) cancelBtn.addEventListener('click', close);

    var form = popover.querySelector('.spatial-popover-form');
    var nameInput = popover.querySelector('input[name="name"]');
    var fileInput = popover.querySelector('input[name="file"]');
    var jsonTextarea = popover.querySelector('textarea[name="jsonCanvas"]');
    var errorEl = popover.querySelector('.spatial-popover-error');
    var submitBtn = popover.querySelector('button[type="submit"]');
    var submitting = false;

    function showError(msg) {
      if (errorEl) {
        errorEl.textContent = msg;
        errorEl.hidden = false;
      }
    }

    // Isolate typing inside inputs from canvas hotkeys
    [nameInput, jsonTextarea].forEach(function (inp) {
      if (!inp) return;
      inp.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape') e.stopPropagation();
      });
    });

    // File upload handler
    if (fileInput) {
      fileInput.addEventListener('change', function () {
        var file = fileInput.files && fileInput.files[0];
        if (!file) return;
        if (nameInput && !String(nameInput.value || '').trim() && file.name) {
          nameInput.value = String(file.name).replace(/\.(canvas|json)$/i, '');
        }
        if (typeof file.text === 'function') {
          file.text().then(function (txt) {
            if (jsonTextarea) jsonTextarea.value = txt;
            if (errorEl) errorEl.hidden = true;
          }).catch(function () {
            showError('Could not read selected file.');
          });
        } else if (typeof FileReader !== 'undefined') {
          var reader = new FileReader();
          reader.onload = function () {
            if (jsonTextarea) jsonTextarea.value = String(reader.result || '');
            if (errorEl) errorEl.hidden = true;
          };
          reader.onerror = function () { showError('Could not read selected file.'); };
          reader.readAsText(file);
        }
      });
    }

    if (form) {
      form.addEventListener('submit', function (e) {
        e.preventDefault();
        if (submitting) return;
        if (errorEl) errorEl.hidden = true;

        var rawJson = jsonTextarea ? String(jsonTextarea.value || '').trim() : '';
        if (!rawJson) {
          showError('Please upload a .canvas file or paste JSON Canvas 1.0 content.');
          return;
        }

        var parsed;
        try {
          parsed = JSON.parse(rawJson);
        } catch (parseErr) {
          showError('Invalid JSON: ' + (parseErr && parseErr.message ? parseErr.message : 'syntax error'));
          return;
        }

        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          showError('JSON Canvas payload must be a JSON object with nodes/edges arrays.');
          return;
        }
        if (parsed.nodes !== undefined && !Array.isArray(parsed.nodes)) {
          showError('JSON Canvas "nodes" field must be an array.');
          return;
        }
        if (parsed.edges !== undefined && !Array.isArray(parsed.edges)) {
          showError('JSON Canvas "edges" field must be an array.');
          return;
        }

        var canvasName = (nameInput ? String(nameInput.value || '').trim() : '') || 'Imported Canvas';
        submitting = true;
        if (submitBtn) submitBtn.disabled = true;

        getApiFetch()('/api/canvas/sessions/import-jsoncanvas', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            name: canvasName,
            jsonCanvas: parsed,
          }),
          silent: true,
        })
          .then(function (resp) {
            if (!resp || (typeof resp.ok === 'boolean' && !resp.ok)) {
              throw new Error('Import failed (' + (resp ? resp.status : 'network') + ')');
            }
            return resp.json();
          })
          .then(function (data) {
            var sessionId = data && (data.session_id || data.id);
            var finalName = (data && data.name) || canvasName;
            if (!sessionId) {
              throw new Error('Server did not return an imported session ID');
            }

            close();

            // Refresh CANVASES explorer section
            if (typeof document !== 'undefined' && typeof document.dispatchEvent === 'function' && typeof CustomEvent === 'function') {
              try {
                document.dispatchEvent(new CustomEvent('sempkm:canvas-saved', {
                  detail: { sessionId: sessionId, name: finalName, imported: true },
                }));
              } catch (_) {}
            }

            if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
              root.SemPKM.showToast('Imported canvas: ' + finalName);
            }

            if (typeof cb.onImported === 'function') {
              cb.onImported(sessionId, finalName, data);
            } else if (root.SemPKM && typeof root.SemPKM.openCanvasTab === 'function') {
              root.SemPKM.openCanvasTab(sessionId, finalName);
            }
          })
          .catch(function (err) {
            submitting = false;
            if (submitBtn) submitBtn.disabled = false;
            showError((err && err.message) ? err.message : 'Failed to import JSON Canvas.');
          });
      });
    }

    if (nameInput && typeof nameInput.focus === 'function') {
      try { nameInput.focus(); } catch (_) {}
    }

    return popover;
  }

  /**
   * 3. Create a Nested Canvas Portal node and append it to state.nodes.
   */
  function createPortalNode(state, opts) {
    if (!state) return null;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    var o = opts || {};
    var nodeCount = Number(
      o.nodeCount !== undefined
        ? o.nodeCount
        : (o.portalMeta && o.portalMeta.nodeCount !== undefined ? o.portalMeta.nodeCount : 0)
    ) || 0;

    var node = {
      id: o.id || nextPortalId(),
      storage: 'ephemeral',
      nodeType: 'portal',
      portalSessionId: String(o.sessionId || o.portalSessionId || ''),
      title: String(o.name || o.title || 'Linked Canvas'),
      uri: '',
      x: snap(o.x !== undefined ? o.x : 120),
      y: snap(o.y !== undefined ? o.y : 120),
      width: Number(o.width || DEFAULT_PORTAL_W),
      height: Number(o.height || DEFAULT_PORTAL_H),
      markdown: '',
      collapsed: false,
      portalMeta: {
        nodeCount: nodeCount,
      },
    };
    state.nodes.push(node);
    return node;
  }

  /**
   * 4. Render a clean Nested Canvas Portal card interior with node count badge & Enter Portal -> button.
   */
  function renderPortalBody(state, node, bodyEl, callbacks) {
    if (!node || !bodyEl) return null;
    var cb = callbacks || {};
    var count = Number(node.portalMeta && node.portalMeta.nodeCount) || 0;
    var countLabel = count === 1 ? '1 card' : (count + ' cards');

    bodyEl.innerHTML = [
      '<div class="spatial-portal-body">',
        '<div class="spatial-portal-meta">',
          '<span class="spatial-portal-count-badge">', escapeHtml(countLabel), '</span>',
          '<span class="spatial-portal-subtitle">Nested Canvas</span>',
        '</div>',
        '<button type="button" class="spatial-portal-enter-btn" data-session-id="', escapeHtml(node.portalSessionId || ''), '">Enter Portal \u2192</button>',
      '</div>',
    ].join('');

    var enterBtn = bodyEl.querySelector('.spatial-portal-enter-btn');
    if (enterBtn) {
      enterBtn.addEventListener('pointerdown', function (e) {
        e.stopPropagation();
      });
      enterBtn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        if (!node.portalSessionId) {
          if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast('Portal target canvas is missing');
          }
          return;
        }
        if (root.SemPKM && typeof root.SemPKM.openCanvasTab === 'function') {
          root.SemPKM.openCanvasTab(node.portalSessionId, node.title || 'Linked Canvas');
        }
        if (typeof cb.onEnterPortal === 'function') {
          cb.onEnterPortal(node);
        }
      });
    }

    return bodyEl;
  }

  var api = {
    exportJsonCanvas: exportJsonCanvas,
    openImportDialog: openImportDialog,
    createPortalNode: createPortalNode,
    renderPortalBody: renderPortalBody,
    buildJsonCanvasClientSide: buildJsonCanvasClientSide,
    slugifyFilename: slugifyFilename,
  };

  root.SemPKMCanvasInterop = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.interop = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
