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

    function focusViewport() {
      if (!state.viewport || typeof state.viewport.focus !== 'function') return;
      try {
        state.viewport.focus({ preventScroll: true });
      } catch (_) {
        try { state.viewport.focus(); } catch (__) {}
      }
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
      // Move focus out of Dockview tab bar so Delete/Backspace/F shortcuts reach canvas
      if (nodeId && typeof document !== 'undefined') {
        var activeEl = document.activeElement;
        if (!isEditableElement(activeEl) && (!activeEl || (activeEl.closest && activeEl.closest('.dv-tabs-container')))) {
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

    function fetchBulkEdges(opts) {
      var options = opts || {};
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

    function enterInlineEdit(nodeId) {
      var model = stateMod.findNode(state, nodeId);
      if (!model || model.nodeType === 'embed') return;

      closeWikilinkDropdown();
      model.collapsed = false;
      model.showProperties = false;
      state.editingNodeId = nodeId;
      selectNode(nodeId);
      render();

      var article = state.nodeElements.get(nodeId);
      var textarea = article ? article.querySelector('.spatial-node-editor') : null;
      if (textarea) {
        textarea.value = model.markdown || '';
        textarea.disabled = false;
        if (typeof textarea.focus === 'function') {
          try { textarea.focus(); } catch (_) {}
        }
        var endPos = textarea.value.length;
        textarea.selectionStart = endPos;
        textarea.selectionEnd = endPos;
        if (typeof textarea.setSelectionRange === 'function') {
          try { textarea.setSelectionRange(endPos, endPos); } catch (_) {}
        }
      }

      // Fetch raw Markdown body if not yet cached in memory
      var targetIri = model.uri || model.id;
      if (!model.markdown && !state.bodyLoaded[targetIri] && looksLikeIri(targetIri)) {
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
      var textarea = article ? article.querySelector('.spatial-node-editor') : null;
      var saveBtn = article ? article.querySelector('.spatial-node-editor-save') : null;
      if (textarea && textarea.dataset && textarea.dataset.saving === '1') return false;

      var newText = textarea ? (textarea.value || '') : (model.markdown || '');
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
        if (root.SemPKM && typeof root.SemPKM.command === 'function') {
          await root.SemPKM.command(cmdPayload, { undoLabel: 'Updated note body' });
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
        }

        if (!state.mounted) return true;
        closeWikilinkDropdown();
        state.editingNodeId = null;
        model.markdown = newText;
        state.bodyLoaded[targetIri] = true;
        if (article) article._renderedMdSig = '';
        commitMutation('Updated note body');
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
      if (!model || model.nodeType === 'embed') return;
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
      stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
      if (model.showProperties && !state.propertyCache[nodeId]) {
        fetchNodeProperties(nodeId, model.uri);
      }
    }

    function removeNode(nodeId, opts) {
      if (!nodeId) return false;
      var beforeCount = state.nodes.length;
      if (state.editingNodeId === nodeId) {
        closeWikilinkDropdown();
        state.editingNodeId = null;
      }

      state.nodes = state.nodes.filter(function (n) { return n.id !== nodeId; });
      if (state.nodes.length === beforeCount) return false;

      state.edges = state.edges.filter(function (e) { return e.source !== nodeId && e.target !== nodeId; });

      var provenanceKeys = Object.keys(state.expandProvenance || {});
      for (var i = 0; i < provenanceKeys.length; i++) {
        var children = state.expandProvenance[provenanceKeys[i]];
        if (!Array.isArray(children)) continue;
        var idx = children.indexOf(nodeId);
        if (idx !== -1) children.splice(idx, 1);
      }
      delete state.expandProvenance[nodeId];

      var wasSelected = state.selectedNodeId === nodeId;
      if (wasSelected) {
        state.selectedNodeId = null;
      }
      commitMutation('Removed card');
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

      // Never start drag or trigger right-pane sync when clicking Delete (×)
      if (target && target.closest && target.closest('.spatial-node-delete')) {
        event.stopPropagation();
        return;
      }

      // Suppress node drag inside inline Markdown editor & wikilink dropdown
      if (target && target.closest && (
        target.closest('.spatial-node-editor-wrap') ||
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

      if (target && target.closest && (
        target.closest('.spatial-node-markdown a') ||
        target.closest('.spatial-node-markdown input') ||
        target.closest('.spatial-node-chevron') ||
        target.closest('.spatial-node-edit') ||
        target.closest('.spatial-node-expand') ||
        target.closest('.spatial-node-flip') ||
        target.closest('.spatial-node-margin-input') ||
        target.closest('.spatial-node-iri-pill')
      )) {
        state.nodeDragMoved = false;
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
        focusViewport();
        selectNode(rNodeId);
        return;
      }

      var nodeEl = target && target.closest ? target.closest('.spatial-node') : null;
      if (nodeEl) {
        var nodeId = nodeEl.dataset.nodeId;
        focusViewport();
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

      // Clicking canvas background deselects, moves focus to viewport, and begins pan
      focusViewport();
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

          var targetIri = match.iri;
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
          function ensureWikilinkEdge() {
            if (!sourceNodeId || sourceNodeId === targetIri) return false;
            var wikiEdgeId = 'wikilink|' + sourceNodeId + '|' + targetIri;
            for (var ei = 0; ei < state.edges.length; ei++) {
              if (state.edges[ei].id === wikiEdgeId) return false;
            }
            state.edges.push({
              id: wikiEdgeId,
              source: sourceNodeId,
              target: targetIri,
              label: targetTitle,
              wikilink: true,
            });
            return true;
          }

          var existingTarget = stateMod.findNode(state, targetIri);
          if (existingTarget) {
            var edgeAdded = ensureWikilinkEdge();
            if (edgeAdded) {
              stateMod.pushHistory(state);
              stateMod.scheduleAutoSave(state, saveCanvas, updateAutoSavePill);
            }
            render();
            selectNode(targetIri);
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
      if (!target || !target.classList || !target.classList.contains('spatial-node-editor')) return;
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

      // Allow programmatic focus on viewport so clicking cards moves focus out of Dockview tabs
      if (viewport.setAttribute && !viewport.getAttribute('tabindex')) {
        viewport.setAttribute('tabindex', '-1');
      }

      viewport.addEventListener('wheel', onWheel, { passive: false, signal: signal });
      viewport.addEventListener('pointerdown', onPointerDown, opt);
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
          } else if (state.mounted) {
            notifyActive();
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
      closeWikilinkDropdown();
      state.editingNodeId = null;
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
      removeNode: removeNode,
      selectNode: selectNode,
      enterInlineEdit: enterInlineEdit,
      cancelInlineEdit: cancelInlineEdit,
      saveInlineEdit: saveInlineEdit,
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
