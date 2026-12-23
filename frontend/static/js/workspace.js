/**
 * SemPKM IDE Workspace
 *
 * Manages the three-column resizable layout (Split.js), keyboard shortcuts,
 * and command palette (ninja-keys).
 *
 * Tab state is now delegated to dockview (workspace-layout.js).
 * All openTab/closeTab/switchTab functions delegate to window._dockview.
 */

(function () {
  'use strict';

  // --- Constants ---
  var PANE_KEY = 'sempkm_pane_sizes';
  var PANEL_KEY = 'sempkm_bottom_panel';
  var PANEL_POSITIONS_KEY = 'sempkm_panel_positions';
  var FUZZY_KEY = 'sempkm_fts_fuzzy';
  var SEARCH_EVERYWHERE_KEY = 'sempkm_fts_search_everywhere';

  // --- Persona & Lens State ---
  var _activePersonaId = null;
  var _activePersonaHomeDashboardId = null;
  var _switchingPersona = false;
  var _didOpenBootHomeDashboard = false;
  var _lensStack = [];
  var _lensClosureSet = null;

  // --- Toast Notifications ---
  // Capture platform showToast from ui-chrome.js if loaded prior to workspace.js
  var _platformShowToast = (
    window.SemPKM &&
    typeof window.SemPKM.showToast === 'function' &&
    !window.SemPKM.showToast._isWorkspaceFallback
  ) ? window.SemPKM.showToast : null;

  function showToast(message, durationOrOpts) {
    // Delegate to platform top-layer toast stack (ui-chrome.js) when available
    var uiToast = (window.SemPKM && window.SemPKM.ui && typeof window.SemPKM.ui.showToast === 'function')
      ? window.SemPKM.ui.showToast
      : _platformShowToast;
    if (uiToast) {
      var opts = (typeof durationOrOpts === 'object' && durationOrOpts !== null)
        ? durationOrOpts
        : { duration: durationOrOpts || 3000 };
      uiToast(message, opts);
      return;
    }

    var duration = (typeof durationOrOpts === 'object' && durationOrOpts !== null)
      ? (durationOrOpts.duration || 3000)
      : (durationOrOpts || 3000);
    var toast = document.createElement('div');
    toast.className = 'sempkm-toast';
    toast.setAttribute('role', 'status');
    toast.setAttribute('aria-live', 'polite');
    toast.textContent = message;
    document.body.appendChild(toast);
    requestAnimationFrame(function () { toast.classList.add('sempkm-toast--visible'); });
    setTimeout(function () {
      toast.classList.remove('sempkm-toast--visible');
      setTimeout(function () { toast.remove(); }, 300);
    }, duration);
  }
  showToast._isWorkspaceFallback = true;

  // --- Bottom Panel State ---
  var panelState = { open: false, height: 30, activeTab: 'event-log', maximized: false };

  // --- Native Pointer Events 3-Pane Splitter (replaces split.js@1.6.5) ---
  var splitInstance = null;
  var lastFullSizes = null;   // canonical 3-pane sizes [nav%, editor%, right%]
  var hiddenPanes = {};       // { 'nav-pane': true, 'right-pane': true }
  var defaultSizes = [20, 50, 30];

  function _createPaneSplitter(selectors, opts) {
    var elements = selectors.map(function (sel) { return document.querySelector(sel); }).filter(Boolean);
    var sizes = (opts.sizes && opts.sizes.length === elements.length)
      ? opts.sizes.slice()
      : elements.map(function () { return 100 / Math.max(1, elements.length); });
    var minSizes = Array.isArray(opts.minSize)
      ? opts.minSize.slice()
      : elements.map(function () { return opts.minSize || 120; });
    var gutterSize = opts.gutterSize || 5;
    var onDragEnd = typeof opts.onDragEnd === 'function' ? opts.onDragEnd : null;
    var gutters = [];

    function _applySizes() {
      var n = elements.length;
      if (n === 0) return;
      var totalGutterPx = Math.max(0, n - 1) * gutterSize;
      for (var i = 0; i < n; i++) {
        var share = totalGutterPx / n;
        elements[i].style.width = share > 0
          ? 'calc(' + sizes[i].toFixed(3) + '% - ' + share.toFixed(2) + 'px)'
          : sizes[i].toFixed(3) + '%';
      }
      for (var g = 0; g < gutters.length; g++) {
        gutters[g].setAttribute('aria-valuenow', String(Math.round(sizes[g])));
      }
    }

    function _nudgePair(idx, deltaPct) {
      var parent = elements[0] ? elements[0].parentElement : null;
      var totalW = parent ? parent.getBoundingClientRect().width : 0;
      var usableW = Math.max(1, totalW - gutters.length * gutterSize);
      var minLeftPct = totalW > 0 ? (minSizes[idx] / usableW) * 100 : 10;
      var minRightPct = totalW > 0 ? (minSizes[idx + 1] / usableW) * 100 : 10;
      var pairSum = sizes[idx] + sizes[idx + 1];
      var nextLeft = Math.max(minLeftPct, Math.min(pairSum - minRightPct, sizes[idx] + deltaPct));
      sizes[idx] = nextLeft;
      sizes[idx + 1] = pairSum - nextLeft;
      _applySizes();
      if (onDragEnd) onDragEnd(sizes.slice());
    }

    for (var i = 0; i < elements.length - 1; i++) {
      (function (idx) {
        var gutter = document.createElement('div');
        gutter.className = 'gutter gutter-horizontal';
        gutter.setAttribute('role', 'separator');
        gutter.setAttribute('aria-orientation', 'vertical');
        gutter.setAttribute('tabindex', '0');
        gutter.setAttribute('aria-label', idx === 0 ? 'Resize Explorer and Editor panes' : 'Resize Editor and Details panes');
        gutter.setAttribute('aria-valuemin', '10');
        gutter.setAttribute('aria-valuemax', '80');
        gutter.style.width = gutterSize + 'px';

        var startX = 0;
        var startLeftPct = 0;
        var startRightPct = 0;
        var dragging = false;

        gutter.addEventListener('pointerdown', function (e) {
          if (e.button !== 0 && e.pointerType === 'mouse') return;
          e.preventDefault();
          dragging = true;
          startX = e.clientX;
          startLeftPct = sizes[idx];
          startRightPct = sizes[idx + 1];
          gutter.classList.add('is-dragging');
          document.body.style.cursor = 'col-resize';
          document.body.style.userSelect = 'none';
          try { gutter.setPointerCapture(e.pointerId); } catch (_) {}
        });

        gutter.addEventListener('pointermove', function (e) {
          if (!dragging) return;
          var parent = elements[0].parentElement;
          var totalW = parent ? parent.getBoundingClientRect().width : 0;
          var usableW = Math.max(1, totalW - gutters.length * gutterSize);
          var deltaPct = ((e.clientX - startX) / usableW) * 100;
          var pairSum = startLeftPct + startRightPct;
          var minLeftPct = (minSizes[idx] / usableW) * 100;
          var minRightPct = (minSizes[idx + 1] / usableW) * 100;
          var nextLeft = Math.max(minLeftPct, Math.min(pairSum - minRightPct, startLeftPct + deltaPct));
          sizes[idx] = nextLeft;
          sizes[idx + 1] = pairSum - nextLeft;
          _applySizes();
        });

        function _endDrag(e) {
          if (!dragging) return;
          dragging = false;
          gutter.classList.remove('is-dragging');
          document.body.style.cursor = '';
          document.body.style.userSelect = '';
          try { gutter.releasePointerCapture(e.pointerId); } catch (_) {}
          if (onDragEnd) onDragEnd(sizes.slice());
        }

        gutter.addEventListener('pointerup', _endDrag);
        gutter.addEventListener('pointercancel', _endDrag);

        gutter.addEventListener('keydown', function (e) {
          var step = e.shiftKey ? 5 : 2;
          if (e.key === 'ArrowLeft') {
            e.preventDefault();
            _nudgePair(idx, -step);
          } else if (e.key === 'ArrowRight') {
            e.preventDefault();
            _nudgePair(idx, step);
          } else if (e.key === 'Enter' && elements.length === 3) {
            e.preventDefault();
            sizes = defaultSizes.slice();
            _applySizes();
            if (onDragEnd) onDragEnd(sizes.slice());
          }
        });

        elements[idx].parentNode.insertBefore(gutter, elements[idx + 1]);
        gutters.push(gutter);
      })(i);
    }

    _applySizes();

    return {
      getSizes: function () { return sizes.slice(); },
      destroy: function () {
        for (var j = 0; j < gutters.length; j++) {
          if (gutters[j].parentNode) gutters[j].parentNode.removeChild(gutters[j]);
        }
        for (var k = 0; k < elements.length; k++) {
          elements[k].style.width = '';
        }
        gutters = [];
      }
    };
  }

  function initSplit() {
    if (!document.getElementById('nav-pane')) return; // not on workspace page

    // Restore saved pane sizes (only accept valid 3-element arrays)
    try {
      var saved = localStorage.getItem(PANE_KEY);
      if (saved) {
        var parsed = JSON.parse(saved);
        if (Array.isArray(parsed) && parsed.length === 3) {
          lastFullSizes = parsed;
        }
      }
    } catch (e) {
      lastFullSizes = null;
    }

    if (splitInstance) splitInstance.destroy();
    splitInstance = _createPaneSplitter(['#nav-pane', '#editor-pane', '#right-pane'], {
      sizes: lastFullSizes || defaultSizes,
      minSize: [180, 300, 200],
      gutterSize: 1,
      onDragEnd: function (sizes) {
        if (Object.keys(hiddenPanes).length === 0) {
          lastFullSizes = sizes.slice();
        }
        try { localStorage.setItem(PANE_KEY, JSON.stringify(sizes)); } catch (e) {}
      }
    });
  }

  // --- Tab Management (delegates to dockview) ---

  function openTab(objectIri, label, mode) {
    var dv = window.SemPKM._dockview;
    if (!dv) {
      loadObjectContent(objectIri, mode);
      return;
    }

    // Check if already open — focus it
    var existing = dv.panels.find(function(p) { return p.id === objectIri; });
    if (existing) {
      existing.api.setActive();
      return;
    }

    // Register tab metadata before addPanel (so createComponent can read it if needed)
    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[objectIri] = { label: label || objectIri, dirty: false };

    dv.api.addPanel({
      id: objectIri,
      component: 'object-editor',
      params: { iri: objectIri, isView: false, isSpecial: false, mode: mode },
      title: label || objectIri
    });

    // sempkm:tab-activated is dispatched by workspace-layout.js onDidActivePanelChange — no double-dispatch here

    addObjectToCommandPalette(objectIri, label);
  }

  // --- View Tab Support ---

  function openViewTab(viewId, viewLabel, viewType) {
    var tabKey = 'view:' + viewId;
    var dv = window.SemPKM._dockview;
    if (!dv) {
      loadViewContent(viewId, viewType);
      return;
    }

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) {
      existing.api.setActive();
      return;
    }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: viewLabel, dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'view-panel',
      params: { viewId: viewId, viewType: viewType, isView: true, isSpecial: false },
      title: viewLabel
    });
  }

  function loadViewContent(viewId, viewType) {
    var editorArea = window.SemPKM.getActiveEditorArea ? window.SemPKM.getActiveEditorArea() : document.getElementById('editor-area-group-1');
    if (!editorArea) return;

    var url;
    // Handle generic view IRIs
    if (viewId.indexOf('urn:sempkm:view:generic-') === 0) {
      var renderer = viewId.split('generic-')[1]; // 'table', 'card', 'graph'
      var selectedType = localStorage.getItem('sempkm_generic_type_' + renderer) || '';
      url = '/browser/views/generic/' + renderer;
      if (selectedType) {
        url += '?type=' + encodeURIComponent(selectedType);
      }
    } else if (viewType === 'canvas') {
      url = '/browser/canvas';
    } else {
      var rendererType = viewType || 'table';
      url = '/browser/views/' + encodeURIComponent(rendererType) + '/' + encodeURIComponent(viewId);
    }

    var activeLens = getActiveLens();
    if (activeLens && viewType !== 'canvas' && url.indexOf('lens=') === -1) {
      url += (url.indexOf('?') === -1 ? '?' : '&') + 'lens=' + encodeURIComponent(activeLens);
    }

    if (typeof htmx !== 'undefined') {
      htmx.ajax('GET', url, {
        target: editorArea,
        swap: 'innerHTML'
      }).catch(function () {
        editorArea.innerHTML = '<div class="editor-empty"><p>Failed to load view.</p></div>';
      });
    }
  }

  function closeTab(objectIri) {
    var dv = window.SemPKM._dockview;
    if (!dv) return;
    var panel = dv.panels.find(function(p) { return p.id === objectIri; });
    if (panel) {
      panel.api.close();
      if (window.SemPKM._tabMeta) delete window.SemPKM._tabMeta[objectIri];
    }
  }

  function switchTab(objectIri) {
    var dv = window.SemPKM._dockview;
    if (!dv) return;
    var panel = dv.panels.find(function(p) { return p.id === objectIri; });
    if (panel) {
      panel.api.setActive();
    }
  }

  // Internal: switch tab in a specific group (also exposed as window.switchTabInGroup
  // by workspace-layout.js, but we define a local alias for internal use)
  function switchTabInGroup(tabId, groupId) {
    if (window.SemPKM.switchTabInGroup) {
      window.SemPKM.switchTabInGroup(tabId, groupId);
    }
  }

  function markDirty(objectIri, part) {
    if (!window.SemPKM._tabMeta) return;
    if (window.SemPKM._tabMeta[objectIri]) {
      var meta = window.SemPKM._tabMeta[objectIri];
      if (part === 'body') meta.bodyDirty = true;
      else if (part === 'props') meta.propsDirty = true;
      else {
        meta.bodyDirty = true;
        meta.propsDirty = true;
      }
      meta.dirty = true;
    }
  }

  function markClean(objectIri, part) {
    if (!window.SemPKM._tabMeta) return;
    if (window.SemPKM._tabMeta[objectIri]) {
      var meta = window.SemPKM._tabMeta[objectIri];
      if (part === 'body') meta.bodyDirty = false;
      else if (part === 'props') meta.propsDirty = false;
      else {
        meta.bodyDirty = false;
        meta.propsDirty = false;
      }
      meta.dirty = Boolean(meta.bodyDirty || meta.propsDirty);
    }
  }

  function getActiveTabIri() {
    var dv = window.SemPKM._dockview;
    if (!dv || !dv.activePanel) return null;
    return dv.activePanel.id;
  }

  function refreshObjectTab(objectIri) {
    loadObjectContent(objectIri);
  }

  function loadObjectContent(objectIri, mode) {
    var editorArea = window.SemPKM.getActiveEditorArea ? window.SemPKM.getActiveEditorArea() : document.getElementById('editor-area-group-1');
    if (!editorArea) return;

    // If IRI starts with 'view:', load as view tab
    if (objectIri && objectIri.indexOf('view:') === 0) {
      var dv = window.SemPKM._dockview;
      var viewType = 'table';
      if (dv) {
        var panel = dv.panels.find(function(p) { return p.id === objectIri; });
        if (panel && panel.params && panel.params.viewType) {
          viewType = panel.params.viewType;
        }
      }
      var viewId = objectIri.substring(5);
      loadViewContent(viewId, viewType);
      return;
    }

    // Build URL with optional mode parameter
    var url = '/browser/object/' + encodeURIComponent(objectIri);
    if (mode === 'edit') {
      url += '?mode=edit';
    }

    // Use htmx to load object content into active editor area
    if (typeof htmx !== 'undefined') {
      htmx.ajax('GET', url, {
        target: editorArea,
        swap: 'innerHTML'
      }).catch(function () {
        editorArea.innerHTML = '<div class="editor-empty"><p>Failed to load object.</p></div>';
      });

      // Load right pane sections (dynamic: platform + app contributions)
      loadRightPane(objectIri);
    } else {
      editorArea.innerHTML = '<div class="editor-empty"><p>Loading ' + escapeHtml(objectIri) + '...</p></div>';
    }
  }

  // Abort controllers for right-pane fetches (prevents stale responses on rapid tab switches)
  var _rightPaneRefreshAbort = null;
  var _rightPaneSectionAborts = {};

  function _abortAllRightPaneRequests() {
    if (window.SemPKM._rightPaneAbort) {
      window.SemPKM._rightPaneAbort.abort();
      window.SemPKM._rightPaneAbort = null;
    }
    if (_rightPaneRefreshAbort) {
      _rightPaneRefreshAbort.abort();
      _rightPaneRefreshAbort = null;
    }
    Object.keys(_rightPaneSectionAborts).forEach(function (key) {
      if (_rightPaneSectionAborts[key]) {
        _rightPaneSectionAborts[key].abort();
        delete _rightPaneSectionAborts[key];
      }
    });
  }

  function _setRightPaneIdleState(isIdle) {
    var dynamic = document.getElementById('right-pane-dynamic');
    if (!dynamic) return;
    var emptyBanner = document.getElementById('right-pane-empty');
    if (isIdle) {
      if (!emptyBanner) {
        emptyBanner = document.createElement('div');
        emptyBanner.id = 'right-pane-empty';
        emptyBanner.className = 'right-pane-empty';
        emptyBanner.innerHTML =
          '<i data-lucide="panel-right" class="right-pane-empty-icon"></i>' +
          '<p class="right-pane-empty-title">No object selected</p>' +
          '<p class="right-pane-empty-hint">Select an object from the Explorer to inspect its relations, validation, and comments.</p>';
        dynamic.insertBefore(emptyBanner, dynamic.firstChild);
        if (typeof lucide !== 'undefined' && lucide.createIcons) {
          lucide.createIcons({ root: emptyBanner });
        }
      }
      emptyBanner.style.display = '';
      dynamic.classList.add('is-empty');
      ['relations', 'lint', 'comments'].forEach(function (name) {
        var sec = dynamic.querySelector('details.right-section[data-panel-name="' + name + '"]');
        if (sec) {
          sec.removeAttribute('open');
          sec.classList.add('right-section--idle');
        }
      });
    } else {
      if (emptyBanner) emptyBanner.style.display = 'none';
      dynamic.classList.remove('is-empty');
      ['relations', 'lint', 'comments'].forEach(function (name) {
        var sec = dynamic.querySelector('details.right-section[data-panel-name="' + name + '"]');
        if (sec && sec.classList.contains('right-section--idle')) {
          sec.classList.remove('right-section--idle');
          sec.setAttribute('open', '');
        }
      });
    }
  }

  function showRightPaneEmpty() {
    _abortAllRightPaneRequests();
    _setRightPaneIdleState(true);
    ['relations-content', 'lint-content', 'comments-content'].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) el.innerHTML = '';
    });
  }

  function loadRightPane(objectIri) {
    // Cancel any in-flight right-pane requests
    _abortAllRightPaneRequests();
    var controller = new AbortController();
    window.SemPKM._rightPaneAbort = controller;

    var container = document.getElementById('right-pane-dynamic');
    if (!container) return;
    _setRightPaneIdleState(false);

    var url = '/browser/apps/right-pane-sections?iri=' + encodeURIComponent(objectIri);

    apiFetch(url, {
      signal: controller.signal,
      headers: { 'HX-Request': 'true' },
      silent: true
    })
      .then(function (resp) {
        if (!resp || !resp.ok) {
          var err = new Error('HTTP ' + (resp ? resp.status : 'abort'));
          err.status = resp ? resp.status : 0;
          if (!resp || controller.signal.aborted) err.name = 'AbortError';
          throw err;
        }
        return resp.text();
      })
      .then(function (html) {
        if (controller.signal.aborted) return;
        container.innerHTML = html;
        container.classList.remove('is-empty');
        // Process htmx attributes on new content (hx-get, hx-trigger)
        if (window.htmx) htmx.process(container);
        // Re-init Lucide icons for app sections
        if (typeof lucide !== 'undefined' && lucide.createIcons) {
          lucide.createIcons({ root: container });
        }
      })
      .catch(function (err) {
        if (controller.signal.aborted || (err && err.name === 'AbortError')) return; // Request cancelled — expected
        console.error('Failed to load right pane sections:', err);
      });
  }

  /**
   * Refresh all object-contextual right-pane sections using a single shared
   * AbortController so rapid tab switching cancels prior in-flight fetches.
   */
  function refreshRightPane(objectIri) {
    if (!objectIri) {
      showRightPaneEmpty();
      return;
    }
    _abortAllRightPaneRequests();
    _setRightPaneIdleState(false);

    var hasSections = document.getElementById('relations-content') &&
                      document.getElementById('lint-content') &&
                      document.getElementById('comments-content');
    if (!hasSections) {
      loadRightPane(objectIri);
      return;
    }

    var controller = new AbortController();
    _rightPaneRefreshAbort = controller;
    refreshRightPaneSection(objectIri, 'relations', controller.signal);
    refreshRightPaneSection(objectIri, 'lint', controller.signal);
    refreshRightPaneSection(objectIri, 'comments', controller.signal);
  }

  /**
   * Refresh a single right-pane section by fetching its content URL.
   * Used for targeted reloads (e.g., lint after validation, relations after delete)
   * or orchestrated via refreshRightPane() with a shared AbortSignal.
   */
  function refreshRightPaneSection(objectIri, section, externalSignal) {
    var targetId = section + '-content';
    var url;

    if (section === 'lint') {
      url = '/browser/lint/' + encodeURIComponent(objectIri);
    } else if (section === 'comments') {
      url = '/browser/object/' + encodeURIComponent(objectIri) + '/comments';
    } else {
      url = '/browser/relations/' + encodeURIComponent(objectIri);
    }

    var signal = externalSignal;
    if (!signal) {
      if (_rightPaneSectionAborts[section]) {
        _rightPaneSectionAborts[section].abort();
      }
      var localController = new AbortController();
      _rightPaneSectionAborts[section] = localController;
      signal = localController.signal;
    }

    apiFetch(url, { signal: signal, headers: { 'HX-Request': 'true' }, silent: true })
      .then(function (resp) {
        if (!resp || !resp.ok) {
          var err = new Error('HTTP ' + (resp ? resp.status : 'abort'));
          err.status = resp ? resp.status : 0;
          if (!resp || (signal && signal.aborted)) err.name = 'AbortError';
          throw err;
        }
        return resp.text();
      })
      .then(function (html) {
        if (signal && signal.aborted) return;
        // Guard against raw JSON error bodies if a 2xx response ever contained JSON
        var trimmed = (html || '').trim();
        if (trimmed && trimmed.charAt(0) === '{' && trimmed.indexOf('"detail"') !== -1) {
          return;
        }
        var el = document.getElementById(targetId);
        if (el) {
          el.innerHTML = html;
          if (section === 'comments') {
            el.setAttribute('hx-get', url);
            el.setAttribute('hx-trigger', 'commentsRefreshed from:body');
            el.setAttribute('hx-swap', 'innerHTML');
          }
          if (window.htmx) htmx.process(el);
          if (typeof lucide !== 'undefined' && lucide.createIcons) {
            lucide.createIcons({ root: el });
          }
        }
      })
      .catch(function (err) {
        if ((signal && signal.aborted) || (err && err.name === 'AbortError')) return; // Cancelled by newer tab switch
        var el = document.getElementById(targetId);
        if (!el) return;
        if (err && err.status >= 400 && err.status < 500) {
          el.innerHTML = '<div class="right-empty">Not available for this tab</div>';
        } else {
          el.innerHTML = '<div class="right-empty">Failed to load content</div>';
        }
      });
  }

  function showEditorEmpty() {
    var editorArea = window.SemPKM.getActiveEditorArea ? window.SemPKM.getActiveEditorArea() : document.getElementById('editor-area-group-1');
    if (editorArea) {
      editorArea.innerHTML = '<div class="editor-empty">' +
        '<p>Select an object from the Explorer to open it here.</p>' +
        '<p class="hint">Or press <kbd>F1</kbd> to open the command palette.</p>' +
        '</div>';
    }
  }

  // --- Bottom Panel ---

  function restorePanelState() {
    try {
      var saved = localStorage.getItem(PANEL_KEY);
      if (saved) {
        Object.assign(panelState, JSON.parse(saved));
      }
    } catch (e) {
      // localStorage unavailable or corrupt -- use defaults
    }
  }

  function savePanelState() {
    try {
      localStorage.setItem(PANEL_KEY, JSON.stringify(panelState));
    } catch (e) {
      // localStorage unavailable
    }
  }

  function _applyPanelState() {
    var panel = document.getElementById('bottom-panel');
    var handle = document.getElementById('panel-resize-handle');
    var editorCol = document.querySelector('.editor-column');

    if (!panel || !editorCol) return;

    if (!panelState.open) {
      panel.style.height = '0';
      if (handle) handle.classList.remove('panel-open');
      editorCol.classList.remove('panel-maximized');
    } else if (panelState.maximized) {
      panel.style.height = '';
      if (handle) handle.classList.add('panel-open');
      editorCol.classList.add('panel-maximized');
    } else {
      if (handle) handle.classList.add('panel-open');
      editorCol.classList.remove('panel-maximized');
      // Set height in pixels (not %) to avoid pitfall with flex layout
      var parentH = panel.parentElement ? panel.parentElement.getBoundingClientRect().height : 0;
      if (parentH > 0) {
        panel.style.height = (parentH * panelState.height / 100) + 'px';
      } else {
        panel.style.height = '30vh';
      }
    }

    // Set active panel tab and pane
    var tabs = document.querySelectorAll('.panel-tab');
    tabs.forEach(function (tab) { tab.classList.remove('active'); });
    var activeTab = document.querySelector('.panel-tab[data-panel="' + panelState.activeTab + '"]');
    if (activeTab) activeTab.classList.add('active');

    var panes = document.querySelectorAll('.panel-pane');
    panes.forEach(function (pane) { pane.classList.remove('active'); });
    var activePaneId = 'panel-' + panelState.activeTab;
    var activePane = document.getElementById(activePaneId);
    if (activePane) activePane.classList.add('active');

    // Re-init Lucide icons scoped to the bottom panel when opened
    if (panelState.open && typeof lucide !== 'undefined' && lucide.createIcons) {
      lucide.createIcons({ root: panel });
    }

    // Auto-load event log when panel opens with event-log as active tab
    // (e.g. restoring state on page load, or toggling panel open via Ctrl+J)
    if (panelState.open && panelState.activeTab === 'event-log') {
      var pane = document.getElementById('panel-event-log');
      if (pane && pane.querySelector('.panel-placeholder')) {
        htmx.ajax('GET', '/browser/events', {
          target: '#panel-event-log',
          swap: 'innerHTML'
        });
      }
    }

    // Lazy-load SPARQL console on first activation
    if (panelState.open && panelState.activeTab === 'sparql') {
      if (!window.SemPKM._sparqlConsoleInit) {
        window.SemPKM._sparqlConsoleInit = true;
        // Load codemirror-sparql bundle first, then sparql-console.js
        var sparqlConfig = document.getElementById('sparql-loader-config');
        var sparqlBundleUrl = sparqlConfig ? sparqlConfig.getAttribute('data-cm-sparql-src') : '/js/codemirror-sparql.js';
        var sparqlConsoleSrc = sparqlConfig ? sparqlConfig.getAttribute('data-sparql-console-src') : '/js/sparql-console.js';
        function _loadSparqlConsole() {
          var sc = document.createElement('script');
          sc.src = sparqlConsoleSrc;
          sc.onload = function() {
            if (typeof window.initSparqlConsole === 'function') {
              window.initSparqlConsole();
            }
          };
          sc.onerror = function() {
            console.error('Failed to load SPARQL console');
            window.SemPKM._sparqlConsoleInit = false;
          };
          document.head.appendChild(sc);
        }
        if (window.CM_Sparql) {
          _loadSparqlConsole();
        } else if (window.SemPKM && window.SemPKM.lazyLoad && typeof window.SemPKM.lazyLoad.ensureCodeMirrorSparql === 'function') {
          window.SemPKM.lazyLoad.ensureCodeMirrorSparql().then(_loadSparqlConsole).catch(function(err) {
            console.error('Failed to load CodeMirror SPARQL bundle:', err);
            window.SemPKM._sparqlConsoleInit = false;
          });
        } else {
          var cmsc = document.createElement('script');
          cmsc.src = sparqlBundleUrl;
          cmsc.onload = _loadSparqlConsole;
          cmsc.onerror = function() {
            console.error('Failed to load CodeMirror SPARQL bundle');
            window.SemPKM._sparqlConsoleInit = false;
          };
          document.head.appendChild(cmsc);
        }
      }
    }

    // Lazy-load Copilot chat on first activation
    if (panelState.open && panelState.activeTab === 'ai-copilot') {
      if (!window.SemPKM._copilotInit) {
        window.SemPKM._copilotInit = true;
        var copilotUrl = (window.SemPKM && window.SemPKM.lazyLoad && window.SemPKM.lazyLoad.resolveAsset('copilot.js')) || '/js/copilot.js';
        import(copilotUrl).then(function(mod) {
          mod.initCopilotChat();
        }).catch(function(err) {
          console.error('Failed to load copilot:', err);
          window.SemPKM._copilotInit = false;
        });
      }
    }
  }

  function toggleBottomPanel() {
    panelState.open = !panelState.open;
    panelState.maximized = false;
    _applyPanelState();
    savePanelState();
  }

  function maximizeBottomPanel() {
    if (!panelState.open) panelState.open = true;
    panelState.maximized = !panelState.maximized;
    _applyPanelState();
    savePanelState();
  }

  function initBottomPanelResize() {
    var handle = document.getElementById('panel-resize-handle');
    var panel = document.getElementById('bottom-panel');
    if (!handle || !panel) return;

    var startY, startHeight;

    function onMouseMove(e) {
      var delta = startY - e.clientY;
      var workspaceH = panel.parentElement ? panel.parentElement.getBoundingClientRect().height : 0;
      var newHeight = Math.max(80, Math.min(startHeight + delta, workspaceH * 0.8));
      panel.style.height = newHeight + 'px';
      if (workspaceH > 0) {
        panelState.height = (newHeight / workspaceH * 100);
      }
    }

    function onMouseUp() {
      document.body.style.userSelect = '';
      document.body.style.cursor = '';
      savePanelState();
      document.removeEventListener('mousemove', onMouseMove);
      document.removeEventListener('mouseup', onMouseUp);
    }

    handle.addEventListener('mousedown', function (e) {
      e.preventDefault();
      startY = e.clientY;
      startHeight = panel.getBoundingClientRect().height;
      document.body.style.userSelect = 'none';
      document.body.style.cursor = 'row-resize';
      document.addEventListener('mousemove', onMouseMove);
      document.addEventListener('mouseup', onMouseUp);
    });
  }

  function initPanelTabs() {
    document.querySelectorAll('.panel-tab').forEach(function (btn) {
      btn.addEventListener('click', function () {
        panelState.activeTab = btn.dataset.panel;
        if (!panelState.open) { panelState.open = true; }
        savePanelState();
        _applyPanelState();

        // Lazy-load event log on first activation (replace placeholder with real content)
        if (btn.dataset.panel === 'event-log') {
          var pane = document.getElementById('panel-event-log');
          if (pane && pane.querySelector('.panel-placeholder')) {
            htmx.ajax('GET', '/browser/events', {
              target: '#panel-event-log',
              swap: 'innerHTML'
            });
          }
        }

        // Focus copilot input when switching to ai-copilot tab
        if (btn.dataset.panel === 'ai-copilot' && window.SemPKM._copilotInit) {
          var copilotInput = document.getElementById('copilot-input');
          if (copilotInput && !copilotInput.disabled) {
            copilotInput.focus();
          }
        }

      });
    });
  }

  function initBottomPanel() {
    var maximizeBtn = document.getElementById('panel-maximize-btn');
    if (maximizeBtn) {
      maximizeBtn.addEventListener('click', maximizeBottomPanel);
    }
    var closeBtn = document.getElementById('panel-close-btn');
    if (closeBtn) {
      closeBtn.addEventListener('click', toggleBottomPanel);
    }
    initPanelTabs();
    initBottomPanelResize();
    restorePanelState();

    // Handle ?panel=sparql URL parameter (from sidebar link or admin redirect)
    var urlParams = new URLSearchParams(window.location.search);
    if (urlParams.get('panel') === 'sparql') {
      panelState.open = true;
      panelState.activeTab = 'sparql';
      savePanelState();
      // Clean up URL — remove only ?panel=, preserve other params (e.g. ?tab=)
      var cleanUrl = new URL(window.location.href);
      cleanUrl.searchParams.delete('panel');
      history.replaceState({}, '', cleanUrl.pathname + (cleanUrl.search || ''));
    }

    _applyPanelState();
  }

  // --- Pane Toggle ---

  function togglePane(paneId) {
    if (!splitInstance) return;
    var pane = document.getElementById(paneId);
    if (!pane) return;
    var panes = ['nav-pane', 'editor-pane', 'right-pane'];
    if (panes.indexOf(paneId) === -1) return;

    if (hiddenPanes[paneId]) {
      // Show: remove from hiddenPanes, un-hide DOM element and its gutter
      delete hiddenPanes[paneId];
      pane.style.display = '';
      var gutter = pane.previousElementSibling;
      if (gutter && gutter.classList.contains('gutter')) gutter.style.display = '';
    } else {
      // Hide: capture lastFullSizes on first hide, add to hiddenPanes, hide DOM
      if (Object.keys(hiddenPanes).length === 0) {
        lastFullSizes = splitInstance.getSizes().slice();
      }
      hiddenPanes[paneId] = true;
      pane.style.display = 'none';
      var gutter2 = pane.previousElementSibling;
      if (gutter2 && gutter2.classList.contains('gutter')) gutter2.style.display = 'none';
    }

    _rebuildFromCanonical();
  }

  function _rebuildFromCanonical() {
    var panes = ['nav-pane', 'editor-pane', 'right-pane'];
    var base = lastFullSizes || defaultSizes;
    var visibleIds = [];
    var visibleSizes = [];
    panes.forEach(function (id, i) {
      var el = document.getElementById(id);
      if (el && el.style.display !== 'none') {
        visibleIds.push('#' + id);
        visibleSizes.push(base[i]);
      }
    });
    var total = visibleSizes.reduce(function (a, b) { return a + b; }, 0);
    if (total > 0 && Math.abs(total - 100) > 0.5) {
      visibleSizes = visibleSizes.map(function (s) { return (s / total) * 100; });
    }
    _rebuildSplit(null, visibleIds, visibleSizes);
  }

  function _rebuildSplit(restoreSizes, visibleIds, visibleSizes) {
    if (splitInstance) splitInstance.destroy();

    var panes = ['nav-pane', 'editor-pane', 'right-pane'];
    var ids = visibleIds || panes.filter(function (id) {
      var el = document.getElementById(id);
      return el && el.style.display !== 'none';
    }).map(function (id) { return '#' + id; });

    var minSizes = ids.map(function (id) {
      if (id === '#editor-pane') return 300;
      if (id === '#nav-pane') return 180;
      return 200;
    });

    var sizes = visibleSizes || ids.map(function () { return 100 / ids.length; });

    splitInstance = _createPaneSplitter(ids, {
      sizes: sizes,
      minSize: minSizes,
      gutterSize: 1,
      onDragEnd: function (s) {
        if (Object.keys(hiddenPanes).length === 0) {
          lastFullSizes = s.slice();
        }
        try { localStorage.setItem(PANE_KEY, JSON.stringify(s)); } catch (e) {}
      }
    });
  }

  // --- Click-to-Edit Object View (Inline Body Edit + Edit Properties Sheet) ---

  function _dismissReadPopovers() {
    var pop = document.getElementById('ref-pill-popover');
    if (pop) pop.style.display = 'none';
    if (window.SemPKM && typeof window.SemPKM.dismissWikilinkCreatePopover === 'function') {
      window.SemPKM.dismissWikilinkCreatePopover();
    }
  }
  window.SemPKM.dismissReadPopovers = _dismissReadPopovers;

  function _refreshObjectTabSections(safeId, objectIri, sections) {
    if (!objectIri) return Promise.resolve();
    return apiFetch('/browser/object/' + encodeURIComponent(objectIri) + '?mode=read', {
      headers: { 'HX-Request': 'true' },
      silent: true
    }).then(function (resp) { return resp.text(); }).then(function (html) {
      var tmp = document.createElement('div');
      tmp.innerHTML = html;

      var tabEl = document.getElementById('object-surface-' + safeId)
        ? document.getElementById('object-surface-' + safeId).closest('.object-tab')
        : document.querySelector('.object-tab[data-object-iri="' + CSS.escape(objectIri) + '"]');
      if (!tabEl) return;

      if (sections.body) {
        var freshBodyRead = tmp.querySelector('.object-body-read');
        var curBodyRead = document.getElementById('body-read-' + safeId);
        if (freshBodyRead && curBodyRead) {
          curBodyRead.innerHTML = freshBodyRead.innerHTML;
          if (typeof lucide !== 'undefined' && lucide.createIcons) {
            lucide.createIcons({ root: curBodyRead });
          }
          var mdSources = curBodyRead.querySelectorAll('script[type="text/plain"][id^="md-source-"]');
          mdSources.forEach(function (src) {
            var renderedId = src.id.replace('md-source-', 'md-rendered-');
            var tgt = document.getElementById(renderedId);
            if (src && tgt && typeof window.SemPKM.renderMarkdownBody === 'function') {
              window.SemPKM.renderMarkdownBody(src.id, renderedId, { sourceIri: objectIri });
              if (typeof window.SemPKM.buildObjectToc === 'function') {
                window.SemPKM.buildObjectToc(renderedId);
              }
            } else if (src && tgt) {
              tgt.textContent = src.textContent;
            }
          });
        }
        var freshEditorContainer = tmp.querySelector('.codemirror-container');
        var curEditorContainer = document.getElementById('body-editor-' + safeId);
        var freshContent = freshEditorContainer ? (freshEditorContainer.dataset.initialContent || '') : '';
        if (freshEditorContainer && curEditorContainer) {
          curEditorContainer.dataset.initialContent = freshContent;
        }
        var curFallback = document.getElementById('body-fallback-' + safeId);
        if (curFallback && sections.syncEditor) {
          curFallback.value = freshContent;
        }
        if (sections.syncEditor && typeof window.SemPKM.getEditor === 'function') {
          var liveEd = window.SemPKM.getEditor(objectIri);
          if (liveEd && liveEd.state) {
            liveEd._sempkmSavedContent = freshContent;
            if (liveEd.state.doc.toString() !== freshContent) {
              liveEd.dispatch({
                changes: { from: 0, to: liveEd.state.doc.length, insert: freshContent }
              });
            }
            markClean(objectIri, 'body');
          }
        }
        var freshBadge = tmp.querySelector('.properties-toggle-badge');
        var curBadge = document.getElementById('props-toggle-' + safeId);
        if (freshBadge && curBadge) {
          curBadge.dataset.hasBody = freshBadge.dataset.hasBody || 'false';
        }
      }

      if (sections.props) {
        var freshStd = tmp.querySelector('.object-read-standard');
        var curStd = document.getElementById('read-standard-' + safeId);
        if (freshStd && curStd) {
          var freshProps = freshStd.querySelector('.properties-collapsible');
          var curProps = document.getElementById('read-props-' + safeId);
          if (freshProps && curProps) {
            curProps.innerHTML = freshProps.innerHTML;
          } else if (freshProps && !curProps) {
            curStd.insertBefore(freshProps, curStd.firstChild);
          } else if (!freshProps && curProps) {
            curProps.remove();
          }
          if (typeof lucide !== 'undefined' && lucide.createIcons) {
            lucide.createIcons({ root: curStd });
          }
        }
        var freshBadgeBtn = tmp.querySelector('.properties-toggle-badge');
        var curBadgeBtn = document.getElementById('props-toggle-' + safeId);
        var toolbarActions = tabEl.querySelector('.object-toolbar-actions');
        if (freshBadgeBtn && curBadgeBtn) {
          curBadgeBtn.dataset.propertyCount = freshBadgeBtn.dataset.propertyCount || '0';
          curBadgeBtn.dataset.hasBody = freshBadgeBtn.dataset.hasBody || 'false';
          curBadgeBtn.innerHTML = freshBadgeBtn.innerHTML;
          if (typeof lucide !== 'undefined' && lucide.createIcons) {
            lucide.createIcons({ root: curBadgeBtn });
          }
        } else if (freshBadgeBtn && !curBadgeBtn && toolbarActions) {
          var editPropsBtn = toolbarActions.querySelector('.edit-properties-btn');
          toolbarActions.insertBefore(freshBadgeBtn, editPropsBtn || null);
          if (typeof lucide !== 'undefined' && lucide.createIcons) {
            lucide.createIcons({ root: freshBadgeBtn });
          }
        } else if (!freshBadgeBtn && curBadgeBtn) {
          curBadgeBtn.remove();
        }
        if (typeof window.SemPKM.initPropertiesState === 'function') {
          var badgeNow = document.getElementById('props-toggle-' + safeId);
          var hasBodyNow = badgeNow ? badgeNow.dataset.hasBody === 'true' : true;
          window.SemPKM.initPropertiesState(safeId, objectIri, hasBodyNow);
        }
      }

      if (sections.form) {
        var sheetEl = tabEl.querySelector('.properties-sheet');
        if (sheetEl && sheetEl.classList.contains('is-open')) {
          return;
        }
        var freshFormSection = tmp.querySelector('.object-form-section');
        var curFormSection = document.getElementById('form-section-' + safeId);
        if (freshFormSection && curFormSection) {
          curFormSection.innerHTML = freshFormSection.innerHTML;
          if (window.htmx) htmx.process(curFormSection);
          if (typeof lucide !== 'undefined' && lucide.createIcons) {
            lucide.createIcons({ root: curFormSection });
          }
        }
      }
    }).catch(function () { /* keep current content on error */ });
  }

  function enterBodyEdit(safeId, objectIri) {
    var surface = document.getElementById('object-surface-' + safeId);
    var bodyRegion = document.getElementById('body-region-' + safeId);
    var bodyRead = document.getElementById('body-read-' + safeId);
    var bodyEditor = document.getElementById('editor-section-' + safeId);
    var toggleBtn = document.getElementById('mode-toggle-' + safeId);
    var saveBtn = document.getElementById('save-btn-' + safeId);
    if (!surface || !bodyRegion || !bodyRead || !bodyEditor) return;

    _dismissReadPopovers();

    bodyRead.hidden = true;
    bodyEditor.hidden = false;
    surface.dataset.mode = 'edit';
    bodyRegion.dataset.editing = 'true';
    if (toggleBtn) {
      toggleBtn.textContent = 'Cancel';
      toggleBtn.setAttribute('aria-pressed', 'true');
    }
    if (saveBtn) {
      saveBtn.hidden = false;
      saveBtn.style.display = '';
    }

    var initFn = window['_initEditMode_' + safeId];
    if (typeof initFn === 'function') {
      initFn(true);
    }
  }

  function exitBodyEdit(safeId, objectIri, opts) {
    var surface = document.getElementById('object-surface-' + safeId);
    var bodyRegion = document.getElementById('body-region-' + safeId);
    var bodyRead = document.getElementById('body-read-' + safeId);
    var bodyEditor = document.getElementById('editor-section-' + safeId);
    var toggleBtn = document.getElementById('mode-toggle-' + safeId);
    var saveBtn = document.getElementById('save-btn-' + safeId);
    if (!surface || !bodyRegion || !bodyRead || !bodyEditor) return;

    function _performExit() {
      bodyEditor.hidden = true;
      bodyRead.hidden = false;
      surface.dataset.mode = 'read';
      bodyRegion.dataset.editing = 'false';
      if (toggleBtn) {
        toggleBtn.textContent = 'Edit';
        toggleBtn.setAttribute('aria-pressed', 'false');
      }
      if (saveBtn) {
        saveBtn.hidden = true;
        saveBtn.style.display = 'none';
      }
      _refreshObjectTabSections(safeId, objectIri, { body: true });
    }

    var ed = (typeof window.SemPKM.getEditor === 'function') ? window.SemPKM.getEditor(objectIri) : null;
    var editorDirty = !!(ed && ed.state && ed._sempkmSavedContent !== undefined && ed.state.doc.toString() !== ed._sempkmSavedContent);
    var meta = window.SemPKM._tabMeta ? window.SemPKM._tabMeta[objectIri] : null;
    var isBodyDirty = editorDirty || Boolean(meta && meta.bodyDirty);

    if (isBodyDirty && !(opts && opts.force)) {
      showConfirmDialog(
        'Discard unsaved changes?',
        'You have unsaved edits on this object. Discard them and return to read view?',
        null,
        function () {
          if (ed && ed._sempkmSavedContent !== undefined) {
            ed.dispatch({
              changes: { from: 0, to: ed.state.doc.length, insert: ed._sempkmSavedContent }
            });
          }
          var fb = document.getElementById('body-fallback-' + safeId);
          var container = document.getElementById('body-editor-' + safeId);
          if (fb && container) fb.value = container.dataset.initialContent || '';
          markClean(objectIri, 'body');
          _performExit();
        },
        'Discard'
      );
      return;
    }

    markClean(objectIri, 'body');
    _performExit();
  }

  function openPropertiesSheet(safeId, objectIri) {
    var sheet = document.getElementById('props-sheet-' + safeId);
    var backdrop = document.getElementById('props-sheet-backdrop-' + safeId);
    var btn = document.getElementById('edit-props-btn-' + safeId);
    if (!sheet) return;

    closeHistorySheet(safeId, objectIri);
    _dismissReadPopovers();
    if (backdrop) backdrop.hidden = false;
    sheet.hidden = false;
    sheet.inert = false;
    if (typeof lucide !== 'undefined' && lucide.createIcons) {
      lucide.createIcons({ root: sheet });
    }
    requestAnimationFrame(function () {
      sheet.classList.add('is-open');
      if (!sheet.contains(document.activeElement)) {
        var focusTarget = sheet.querySelector('input:not([type="hidden"]), select, textarea, .properties-sheet-close');
        if (focusTarget && typeof focusTarget.focus === 'function') {
          focusTarget.focus();
        }
      }
    });
    if (btn) {
      btn.setAttribute('aria-expanded', 'true');
      btn.classList.add('is-active');
    }
  }

  function closePropertiesSheet(safeId, objectIri, opts) {
    var sheet = document.getElementById('props-sheet-' + safeId);
    var backdrop = document.getElementById('props-sheet-backdrop-' + safeId);
    var btn = document.getElementById('edit-props-btn-' + safeId);
    if (!sheet) return;

    var meta = window.SemPKM._tabMeta ? window.SemPKM._tabMeta[objectIri] : null;
    var isPropsDirty = Boolean(meta && meta.propsDirty);

    if (isPropsDirty && !(opts && opts.force)) {
      showConfirmDialog(
        'Discard unsaved property changes?',
        'You have unsaved edits in Properties. Discard them and close the panel?',
        null,
        function () {
          markClean(objectIri, 'props');
          closePropertiesSheet(safeId, objectIri, { force: true, resetForm: true });
        },
        'Discard'
      );
      return;
    }

    sheet.classList.remove('is-open');
    sheet.inert = true;
    sheet.hidden = true;
    if (backdrop) backdrop.hidden = true;
    if (btn) {
      btn.setAttribute('aria-expanded', 'false');
      btn.classList.remove('is-active');
    }
    if (opts && opts.resetForm) {
      var curForm = _findObjectForm(sheet);
      if (curForm && typeof curForm.reset === 'function') {
        curForm.reset();
      }
      _refreshObjectTabSections(safeId, objectIri, { form: true });
    }
  }

  function togglePropertiesSheet(safeId, objectIri) {
    var sheet = document.getElementById('props-sheet-' + safeId);
    if (sheet && sheet.classList.contains('is-open')) {
      closePropertiesSheet(safeId, objectIri);
    } else {
      openPropertiesSheet(safeId, objectIri);
    }
  }

  function savePropertiesSheet(safeId, objectIri) {
    var sheet = document.getElementById('props-sheet-' + safeId);
    if (!sheet) return;
    var form = _findObjectForm(sheet);
    if (form && typeof htmx !== 'undefined') {
      sheet.dataset.closeOnSave = 'true';
      htmx.trigger(form, 'submit');
    }
  }

  // --- Per-Object History Sheet & Restore (GH #117) ---

  function loadObjectHistory(safeId, objectIri) {
    var bodyEl = document.getElementById('history-sheet-body-' + safeId);
    if (!bodyEl || !objectIri) return Promise.resolve();
    bodyEl.innerHTML = '<div class="object-history-loading">Loading history\u2026</div>';
    var url = '/browser/objects/' + encodeURIComponent(objectIri) + '/history?safe_id=' + encodeURIComponent(safeId || '');
    return apiFetch(url, {
      headers: { 'HX-Request': 'true' },
      silent: true
    })
      .then(function (resp) { return resp.text(); })
      .then(function (html) {
        bodyEl.innerHTML = html;
        if (window.htmx) htmx.process(bodyEl);
        if (typeof lucide !== 'undefined' && lucide.createIcons) {
          lucide.createIcons({ root: bodyEl });
        }
      })
      .catch(function () {
        bodyEl.innerHTML = '<div class="object-history-error">Failed to load object history.</div>';
      });
  }

  function openHistorySheet(safeId, objectIri) {
    var sheet = document.getElementById('history-sheet-' + safeId);
    var backdrop = document.getElementById('history-sheet-backdrop-' + safeId);
    var btn = document.getElementById('history-btn-' + safeId);
    if (!sheet) return;

    var propsSheet = document.getElementById('props-sheet-' + safeId);
    if (propsSheet && propsSheet.classList.contains('is-open')) {
      closePropertiesSheet(safeId, objectIri);
    }

    _dismissReadPopovers();
    if (backdrop) backdrop.hidden = false;
    sheet.hidden = false;
    sheet.inert = false;
    if (typeof lucide !== 'undefined' && lucide.createIcons) {
      lucide.createIcons({ root: sheet });
    }
    requestAnimationFrame(function () {
      sheet.classList.add('is-open');
      if (!sheet.contains(document.activeElement)) {
        var focusTarget = sheet.querySelector('.history-sheet-close, button');
        if (focusTarget && typeof focusTarget.focus === 'function') {
          focusTarget.focus();
        }
      }
    });
    if (btn) {
      btn.setAttribute('aria-expanded', 'true');
      btn.classList.add('is-active');
    }
    loadObjectHistory(safeId, objectIri);
  }

  function closeHistorySheet(safeId, objectIri) {
    var sheet = document.getElementById('history-sheet-' + safeId);
    var backdrop = document.getElementById('history-sheet-backdrop-' + safeId);
    var btn = document.getElementById('history-btn-' + safeId);
    if (!sheet) return;

    sheet.classList.remove('is-open');
    sheet.inert = true;
    sheet.hidden = true;
    if (backdrop) backdrop.hidden = true;
    if (btn) {
      btn.setAttribute('aria-expanded', 'false');
      btn.classList.remove('is-active');
    }
  }

  function toggleHistorySheet(safeId, objectIri) {
    var sheet = document.getElementById('history-sheet-' + safeId);
    if (sheet && sheet.classList.contains('is-open')) {
      closeHistorySheet(safeId, objectIri);
    } else {
      openHistorySheet(safeId, objectIri);
    }
  }

  function restoreObjectHistoryEvent(btnEl) {
    if (!btnEl || btnEl.disabled) return;
    var eventIri = btnEl.dataset.eventIri || '';
    var objectIri = btnEl.dataset.objectIri || '';
    var safeId = btnEl.dataset.safeId || '';
    if (!eventIri || !objectIri) return;

    var origHtml = btnEl.innerHTML;
    btnEl.disabled = true;
    btnEl.textContent = 'Restoring\u2026';

    apiFetch('/browser/objects/' + encodeURIComponent(objectIri) + '/history/restore', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ event_iri: eventIri }),
      silent: true
    })
      .then(function (resp) { return resp.json(); })
      .then(function (data) {
        showToast((data && data.message) || 'Restored previous state');
        if (typeof window.SemPKM.invalidateTooltipCache === 'function') {
          window.SemPKM.invalidateTooltipCache(objectIri);
        }
        var newLabel = data && data.object_label ? data.object_label : null;
        if (newLabel) {
          var tabEls = document.querySelectorAll('.object-tab[data-object-iri="' + CSS.escape(objectIri) + '"]');
          tabEls.forEach(function (tabEl) {
            var titleEl = tabEl.querySelector('.object-toolbar-title');
            if (titleEl) titleEl.textContent = newLabel;
            var propsTitleEl = tabEl.querySelector('.properties-sheet-title');
            if (propsTitleEl) propsTitleEl.textContent = newLabel;
            var histTitleEl = tabEl.querySelector('.history-sheet-title');
            if (histTitleEl) histTitleEl.textContent = newLabel;
          });
          if (window.SemPKM._tabMeta && window.SemPKM._tabMeta[objectIri]) {
            window.SemPKM._tabMeta[objectIri].label = newLabel;
          }
          var dv = window.SemPKM._dockview;
          if (dv) {
            var panel = dv.panels.find(function (p) { return p.id === objectIri; });
            if (panel) panel.api.setTitle(newLabel);
          }
        }
        markClean(objectIri);
        if (safeId) {
          _refreshObjectTabSections(safeId, objectIri, {
            body: true,
            props: true,
            form: true,
            syncEditor: true
          });
          loadObjectHistory(safeId, objectIri);
        } else {
          refreshObjectTab(objectIri);
        }
        refreshRightPane(objectIri);
        refreshNavTree();
      })
      .catch(function (err) {
        var detail = 'Failed to restore state';
        if (err && err.body) {
          try { detail = JSON.parse(err.body).detail || detail; } catch (_) {}
        }
        showToast(detail, { type: 'error', duration: 4000 });
        btnEl.disabled = false;
        btnEl.innerHTML = origHtml;
      });
  }

  // --- Per-Shape Body Template Overrides (GH #120) ---

  function _updateCreateFormBodyFromTemplate(formEl, bodyPath, data) {
    if (!formEl || !data) return;
    var expanded = data.expanded || '';
    var targetPath = bodyPath || 'urn:sempkm:body';
    var textarea = formEl.querySelector('textarea[name="' + CSS.escape(targetPath) + '"]') ||
                   formEl.querySelector('textarea[name="urn:sempkm:body"]');
    if (textarea) {
      textarea.value = expanded;
      var wrapper = textarea.closest('.form-body-template-preview');
      if (wrapper) {
        wrapper.hidden = !expanded;
      }
    }
    var hiddenFlag = formEl.querySelector('input[name="_template_applied"]');
    if (expanded) {
      if (!hiddenFlag) {
        hiddenFlag = document.createElement('input');
        hiddenFlag.type = 'hidden';
        hiddenFlag.name = '_template_applied';
        hiddenFlag.value = '1';
        formEl.appendChild(hiddenFlag);
      } else {
        hiddenFlag.value = '1';
      }
    } else if (hiddenFlag) {
      hiddenFlag.remove();
    }

    var configEl = formEl.querySelector('.form-body-template-config');
    if (configEl) {
      var summary = configEl.querySelector('.form-group-summary');
      var badge = configEl.querySelector('[data-testid="body-template-badge"]');
      if (data.source === 'user' || data.source === 'shape') {
        if (!badge && summary) {
          badge = document.createElement('span');
          badge.setAttribute('data-testid', 'body-template-badge');
          summary.appendChild(badge);
        }
        if (badge) {
          badge.className = 'template-source-badge ' + (data.source === 'user' ? 'template-source-user' : 'template-source-shape');
          badge.textContent = data.source === 'user' ? 'Custom' : 'Shape Default';
        }
      } else if (badge) {
        badge.remove();
      }
      var resetBtn = configEl.querySelector('[data-testid="reset-body-template-btn"]');
      if (resetBtn) {
        resetBtn.hidden = (data.source !== 'user');
      }
    }
  }

  function saveBodyTemplateOverride(btnEl) {
    if (!btnEl) return;
    var configEl = btnEl.closest('.form-body-template-config');
    var formEl = btnEl.closest('form.object-form');
    if (!configEl || !formEl) return;
    var typeIri = btnEl.dataset.typeIri || '';
    var bodyPath = btnEl.dataset.bodyPath || 'urn:sempkm:body';
    var input = configEl.querySelector('.body-template-override-input');
    var templateVal = input ? input.value : '';
    if (!typeIri) return;

    btnEl.disabled = true;
    apiFetch('/browser/objects/body-template', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ type_iri: typeIri, template: templateVal }),
      silent: true
    })
      .then(function (resp) { return resp.json(); })
      .then(function (data) {
        _updateCreateFormBodyFromTemplate(formEl, bodyPath, data);
        showToast(data.source === 'user' ? 'Default body template saved' : 'Custom body template cleared');
      })
      .catch(function () {
        showToast('Failed to save body template', { type: 'error', duration: 4000 });
      })
      .finally(function () {
        btnEl.disabled = false;
      });
  }

  function resetBodyTemplateOverride(btnEl) {
    if (!btnEl) return;
    var configEl = btnEl.closest('.form-body-template-config');
    var formEl = btnEl.closest('form.object-form');
    if (!configEl || !formEl) return;
    var typeIri = btnEl.dataset.typeIri || '';
    var bodyPath = btnEl.dataset.bodyPath || 'urn:sempkm:body';
    if (!typeIri) return;

    btnEl.disabled = true;
    apiFetch('/browser/objects/body-template?type=' + encodeURIComponent(typeIri), {
      method: 'DELETE',
      silent: true
    })
      .then(function (resp) { return resp.json(); })
      .then(function (data) {
        var input = configEl.querySelector('.body-template-override-input');
        if (input) input.value = data.template || '';
        _updateCreateFormBodyFromTemplate(formEl, bodyPath, data);
        showToast('Body template reset to default');
      })
      .catch(function () {
        showToast('Failed to reset body template', { type: 'error', duration: 4000 });
      })
      .finally(function () {
        btnEl.disabled = false;
      });
  }

  function toggleObjectMode(safeId, objectIri) {
    var surface = document.getElementById('object-surface-' + safeId);
    if (surface) {
      var bodyRegion = document.getElementById('body-region-' + safeId);
      var isEditing = bodyRegion && bodyRegion.dataset.editing === 'true';
      if (isEditing) {
        exitBodyEdit(safeId, objectIri);
      } else {
        enterBodyEdit(safeId, objectIri);
      }
      return;
    }

    // Legacy app-renderer tab fallback (object_tab_app.html)
    var flipInner = document.getElementById('flip-inner-' + safeId);
    var toggleBtn = document.getElementById('mode-toggle-' + safeId);
    var saveBtn = document.getElementById('save-btn-' + safeId);
    if (!flipInner) return;

    var readFace = flipInner.querySelector('.object-face-read');
    var editFace = flipInner.querySelector('.object-face-edit');
    var isFlipped = flipInner.classList.contains('flipped');

    function _switchToRead() {
      flipInner.classList.remove('flipped');
      if (readFace) {
        readFace.inert = false;
        readFace.classList.add('face-visible');
      }
      if (editFace) {
        editFace.inert = true;
        editFace.classList.remove('face-visible');
      }
      if (toggleBtn) toggleBtn.textContent = 'Edit';
      if (saveBtn) saveBtn.style.display = 'none';
    }

    if (isFlipped) {
      var isDirty = false;
      if (window.SemPKM._tabMeta && window.SemPKM._tabMeta[objectIri]) {
        isDirty = window.SemPKM._tabMeta[objectIri].dirty;
      }

      if (isDirty) {
        showConfirmDialog(
          'Discard unsaved changes?',
          'You have unsaved edits on this object. Discard them and return to read view?',
          null,
          function () {
            markClean(objectIri);
            _switchToRead();
          },
          'Discard'
        );
        return;
      }
      _switchToRead();
    } else {
      var initFn = window['_initEditMode_' + safeId];
      if (typeof initFn === 'function') initFn();
      flipInner.classList.add('flipped');
      if (editFace) {
        editFace.inert = false;
        editFace.classList.add('face-visible');
      }
      if (readFace) {
        readFace.inert = true;
        readFace.classList.remove('face-visible');
      }
      if (toggleBtn) toggleBtn.textContent = 'Cancel';
      if (saveBtn) saveBtn.style.display = '';
    }
  }

  // Delegated Click-to-Edit body handler & Escape key handling (CSP-safe)
  if (!window.SemPKM._clickToEditInit) {
    window.SemPKM._clickToEditInit = true;

    document.addEventListener('click', function (e) {
      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
      if (!e.target || typeof e.target.closest !== 'function') return;

      var clickable = e.target.closest('.object-body-clickable');
      if (!clickable) return;

      // Never hijack interactive elements inside rendered Markdown (links, ref pills, embeds, buttons)
      var interactive = e.target.closest(
        'a, button, input, select, textarea, summary, [data-action], .ref-pill, .sempkm-wikilink, .sempkm-embed, .sempkm-embed-slot, .code-copy-btn, [role="button"]'
      );
      if (interactive && interactive !== clickable) return;

      // Never hijack text drag selection (user highlighting prose to copy)
      var sel = window.getSelection ? window.getSelection() : null;
      if (sel && !sel.isCollapsed && sel.toString().trim().length > 0) return;

      var region = clickable.closest('.object-body-region');
      if (!region || region.dataset.editing === 'true') return;

      var safeId = region.dataset.safeId || '';
      var objectIri = region.dataset.objectIri || '';
      if (safeId && objectIri) {
        enterBodyEdit(safeId, objectIri);
      }
    });

    // Capture-phase hook so Paper Reader exits inline edit / closes sheet cleanly
    document.addEventListener('click', function (e) {
      if (!e.target || typeof e.target.closest !== 'function') return;
      var readerBtn = e.target.closest('[data-action="toggle-paper-reader"]');
      if (!readerBtn) return;
      var safeId = readerBtn.dataset.safeId || '';
      var iri = readerBtn.dataset.iri || '';
      if (!safeId || !iri) return;
      var region = document.getElementById('body-region-' + safeId);
      if (region && region.dataset.editing === 'true') {
        exitBodyEdit(safeId, iri, { force: true });
      }
      var sheet = document.getElementById('props-sheet-' + safeId);
      if (sheet && sheet.classList.contains('is-open')) {
        closePropertiesSheet(safeId, iri, { force: true });
      }
    }, true);

    document.addEventListener('input', function (e) {
      if (!e.target || typeof e.target.closest !== 'function') return;
      var sheet = e.target.closest('.properties-sheet');
      if (sheet && sheet.dataset.objectIri) {
        markDirty(sheet.dataset.objectIri, 'props');
      }
    });

    document.addEventListener('change', function (e) {
      if (!e.target || typeof e.target.closest !== 'function') return;
      var sheet = e.target.closest('.properties-sheet');
      if (sheet && sheet.dataset.objectIri) {
        markDirty(sheet.dataset.objectIri, 'props');
      }
    });

    document.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape' || e.defaultPrevented) return;
      if (document.querySelector('dialog[open]')) return;
      var hasClosest = e.target && typeof e.target.closest === 'function';

      // Escape inside Edit Properties sheet (unless an autocomplete dropdown is open)
      var openSheet = hasClosest ? e.target.closest('.properties-sheet.is-open') : null;
      if (openSheet) {
        var openDropdown = openSheet.querySelector('.suggestions-dropdown:not(:empty)');
        if (openDropdown) {
          openDropdown.innerHTML = '';
          e.preventDefault();
          return;
        }
        e.preventDefault();
        closePropertiesSheet(openSheet.dataset.safeId || '', openSheet.dataset.objectIri || '');
        return;
      }

      // Escape inside History sheet
      var openHistorySheet = hasClosest ? e.target.closest('.history-sheet.is-open') : null;
      if (openHistorySheet) {
        e.preventDefault();
        closeHistorySheet(openHistorySheet.dataset.safeId || '', openHistorySheet.dataset.objectIri || '');
        return;
      }

      // Escape inside inline body editor toolbar/fallback (CM6 Escape is handled in editor.js)
      var bodyEditor = hasClosest ? e.target.closest('.object-body-editor') : null;
      if (bodyEditor && !e.target.closest('.cm-editor')) {
        var region = bodyEditor.closest('.object-body-region');
        if (region && region.dataset.editing === 'true') {
          e.preventDefault();
          exitBodyEdit(region.dataset.safeId || '', region.dataset.objectIri || '');
          return;
        }
      }

      // Escape at workspace level pops the top lens breadcrumb
      var lensBar = document.getElementById('workspace-lens-bar');
      var hasVisibleLens = _lensStack.length > 0 || !!(lensBar && !lensBar.hidden);
      if (
        hasVisibleLens &&
        !document.querySelector('ninja-keys[opened]') &&
        !document.querySelector('.properties-sheet.is-open, .history-sheet.is-open') &&
        (!hasClosest || !e.target.closest('input, textarea, select, [contenteditable="true"], .cm-editor'))
      ) {
        e.preventDefault();
        popLens();
      }
    });
  }

  // --- Autocomplete dropdown position (phase 19-02 investigation) ---
  // Autocomplete suggestion dropdowns use position:fixed (workspace.css line 1099)
  // with z-index:9999 and are positioned via getBoundingClientRect() in the
  // htmx:afterSwap handler in object_form.html (lines 238-253). The scroll/resize
  // reposition handler in object_form.html (lines 255-275) keeps dropdowns anchored.
  // No fix needed: position:fixed already escapes overflow:hidden containers.

  // --- Settings (standalone page, not a dockview tab) ---

  function openSettingsTab(hash) {
    var url = '/browser/settings';
    if (hash) url += '#' + hash;
    window.location.href = url;
  }
  window.SemPKM.openSettingsTab = openSettingsTab;

  // --- Docs Tab ---
  // Docs tab investigation (phase 19-02):
  //   _sidebar.html calls openDocsTab() via onclick. This function is exposed as
  //   window.openDocsTab below. workspace.js loads synchronously before any user
  //   interaction is possible. loadTabInGroup resolves 'special:docs' to /browser/docs
  //   at workspace-layout.js line 726 (special:docs branch). No bug found — the
  //   implementation follows the same pattern as openSettingsTab() (Phase 18-01).

  function openDocsTab() {
    var tabKey = 'special:docs';
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: 'Docs & Tutorials', dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: { specialType: 'docs', isView: false, isSpecial: true },
      title: 'Docs & Tutorials'
    });
  }
  window.SemPKM.openDocsTab = openDocsTab;


  function openCanvasTab(sessionId, sessionName) {
    var hasSession = typeof sessionId === 'string' && sessionId.trim().length > 0;
    var normalizedId = hasSession ? sessionId.trim() : '';
    var tabKey = hasSession ? ('special:canvas:' + normalizedId) : 'special:canvas';
    var title = hasSession ? (sessionName || 'Spatial Canvas') : 'Spatial Canvas';
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: title, dirty: false };

    var panelParams = { specialType: 'canvas', isView: false, isSpecial: true };
    if (hasSession) {
      panelParams.sessionId = normalizedId;
    }

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: panelParams,
      title: title
    });
  }
  window.SemPKM.openCanvasTab = openCanvasTab;


  function openDashboardTab(dashboardId, dashboardName) {
    var tabKey = 'dashboard:' + dashboardId;
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: dashboardName || 'Dashboard', dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: { specialType: 'dashboard', dashboardId: dashboardId, isView: false, isSpecial: true },
      title: dashboardName || 'Dashboard'
    });
  }
  window.SemPKM.openDashboardTab = openDashboardTab;


  function openAppPageTab(appId, pageId, label) {
    var tabKey = 'app-page:' + appId + ':' + pageId;
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: label || 'App Page', dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: { specialType: 'app-page', appId: appId, pageId: pageId, isView: false, isSpecial: true },
      title: label || 'App Page'
    });
  }
  window.SemPKM.openAppPageTab = openAppPageTab;


  function openAppViewTab(appId, viewId, label) {
    var tabKey = 'app-view:' + appId + ':' + viewId;
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: label || 'App View', dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: { specialType: 'app-view', appId: appId, viewId: viewId, isView: false, isSpecial: true },
      title: label || 'App View'
    });
  }
  window.SemPKM.openAppViewTab = openAppViewTab;


  function openCatalogTab() {
    var tabKey = 'catalog:list';
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: 'App Catalog', dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: { specialType: 'catalog', isView: false, isSpecial: true },
      title: 'App Catalog'
    });
  }
  window.SemPKM.openCatalogTab = openCatalogTab;


  function openCatalogDetailTab(appId, appName) {
    var tabKey = 'catalog:' + appId;
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    var label = appName || appId;
    window.SemPKM._tabMeta[tabKey] = { label: label, dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: { specialType: 'catalog-detail', appId: appId, isView: false, isSpecial: true },
      title: label
    });
  }
  window.SemPKM.openCatalogDetailTab = openCatalogDetailTab;


  function openDashboardBuilderTab(dashboardId) {
    var tabKey = dashboardId
      ? 'dashboard-builder:' + dashboardId
      : 'dashboard-builder:new';
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    var label = dashboardId ? 'Edit Dashboard' : 'New Dashboard';
    window.SemPKM._tabMeta[tabKey] = { label: label, dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: {
        specialType: 'dashboard-builder',
        dashboardId: dashboardId || null,
        isView: false,
        isSpecial: true
      },
      title: label
    });
  }
  window.SemPKM.openDashboardBuilderTab = openDashboardBuilderTab;


  function openWorkflowTab(workflowId, workflowName) {
    var tabKey = 'workflow:' + workflowId;
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: workflowName || 'Workflow', dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: { specialType: 'workflow', workflowId: workflowId, isView: false, isSpecial: true },
      title: workflowName || 'Workflow'
    });
  }
  window.SemPKM.openWorkflowTab = openWorkflowTab;


  function openWorkflowBuilderTab(workflowId) {
    var tabKey = workflowId
      ? 'workflow-builder:' + workflowId
      : 'workflow-builder:new';
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    var label = workflowId ? 'Edit Workflow' : 'New Workflow';
    window.SemPKM._tabMeta[tabKey] = { label: label, dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: {
        specialType: 'workflow-builder',
        workflowId: workflowId || null,
        isView: false,
        isSpecial: true
      },
      title: label
    });
  }
  window.SemPKM.openWorkflowBuilderTab = openWorkflowBuilderTab;


  function openVfsTab() {
    var tabKey = 'special:vfs';
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: 'VFS Browser', dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: { specialType: 'vfs', isView: false, isSpecial: true },
      title: 'VFS Browser'
    });
  }
  
  window.SemPKM.openVfsTab = openVfsTab;

  // --- Import Vault Tab ---

  function openImportTab() {
    var tabKey = 'special:import';
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: 'Import Vault', dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: { specialType: 'import', isView: false, isSpecial: true },
      title: 'Import Vault'
    });
  }
  window.SemPKM.openImportTab = openImportTab;

  // --- Import RDF Tab ---

  function openRdfImportTab() {
    var tabKey = 'special:rdf-import';
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: 'Import RDF', dirty: false };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: { specialType: 'rdf-import', isView: false, isSpecial: true },
      title: 'Import RDF'
    });
  }
  window.SemPKM.openRdfImportTab = openRdfImportTab;

  // --- Ontology Viewer Tab ---

  function openOntologyTab() {
    var tabKey = 'special:ontology';
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var existing = dv.panels.find(function(p) { return p.id === tabKey; });
    if (existing) { existing.api.setActive(); return; }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: 'Ontology Viewer', dirty: false, typeIcon: 'network' };

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: { specialType: 'ontology', isView: false, isSpecial: true },
      title: 'Ontology Viewer'
    });
  }
  window.SemPKM.openOntologyTab = openOntologyTab;

  // --- Keyboard Shortcuts ---

  var _keydownHandler = null;

  function initKeyboardShortcuts() {
    if (_keydownHandler) {
      document.removeEventListener('keydown', _keydownHandler, true);
    }
    _keydownHandler = function (e) {
      // Alt-based shortcuts avoid all browser Ctrl+key conflicts
      var alt = e.altKey && !e.ctrlKey && !e.metaKey;

      // Alt+S: Save current object
      if (alt && e.key === 's') {
        e.preventDefault();
        saveCurrentObject();
      }

      // Alt+W: Close current tab
      if (alt && e.key === 'w') {
        e.preventDefault();
        var activeIri = getActiveTabIri();
        if (activeIri) {
          closeTab(activeIri);
        }
      }

      // Alt+\: Split Right (do not fire on Alt+Shift+\ which toggles sidebar)
      if (alt && !e.shiftKey && e.key === '\\') {
        e.preventDefault();
        if (typeof window.SemPKM.splitRight === 'function') {
          window.SemPKM.splitRight();
        }
      }

      // Alt+[: Toggle explorer pane
      if (alt && e.key === '[') {
        e.preventDefault();
        togglePane('nav-pane');
      }

      // Alt+]: Toggle right panel
      if (alt && e.key === ']') {
        e.preventDefault();
        togglePane('right-pane');
      }

      // Alt+E: Toggle read/edit mode
      if (alt && e.key === 'e') {
        e.preventDefault();
        var editorArea = window.SemPKM.getActiveEditorArea ? window.SemPKM.getActiveEditorArea() : null;
        if (editorArea) {
          var objectTab = editorArea.querySelector('.object-tab');
          if (objectTab) {
            var iri = objectTab.dataset.objectIri;
            var safeId = encodeURIComponent(iri).replace(/%/g, '_');
            toggleObjectMode(safeId, iri);
          }
        }
      }

      // Alt+K or F1: Open command palette
      if ((alt && e.key === 'k') || e.key === 'F1') {
        e.preventDefault();
        var ninja = document.querySelector('ninja-keys');
        if (ninja) {
          ninja.open();
        }
      }

      // Alt+N: Quick Capture (when not typing in an editable input; falls back to type picker)
      if (alt && (e.key === 'n' || e.key === 'N')) {
        var tgt = e.target;
        var inInput = tgt && tgt.tagName && (
          tgt.tagName === 'INPUT' ||
          tgt.tagName === 'TEXTAREA' ||
          tgt.tagName === 'SELECT' ||
          tgt.isContentEditable ||
          (typeof tgt.closest === 'function' && tgt.closest('.cm-editor'))
        );
        if (!inInput) {
          e.preventDefault();
          if (typeof window.SemPKM.openQuickCapture === 'function') {
            window.SemPKM.openQuickCapture();
          } else {
            showTypePicker();
          }
        }
      }

      // Alt+J: Toggle bottom panel
      if (alt && e.key === 'j') {
        e.preventDefault();
        toggleBottomPanel();
      }

      // Alt+,: Open Settings tab
      if (alt && e.key === ',') {
        e.preventDefault();
        openSettingsTab();
        return;
      }

      // Alt+Shift+V: Run SHACL validation
      if (alt && e.shiftKey && (e.key === 'V' || e.key === 'v')) {
        e.preventDefault();
        triggerValidation();
        return;
      }

      // Ctrl+Shift+T: Reopen last closed tab
      if (e.ctrlKey && e.shiftKey && (e.key === 'T' || e.key === 't') && !e.altKey && !e.metaKey) {
        e.preventDefault();
        if (typeof window.SemPKM.reopenClosedTab === 'function') {
          window.SemPKM.reopenClosedTab();
        }
      }

      // Alt+1/2/3/4: Focus editor group by index
      if (alt && ['1', '2', '3', '4'].indexOf(e.key) !== -1) {
        e.preventDefault();
        var idx = parseInt(e.key) - 1;
        var dv2 = window.SemPKM._dockview;
        if (dv2 && dv2.groups && dv2.groups[idx]) {
          dv2.groups[idx].focus();
        }
      }
    };
    document.addEventListener('keydown', _keydownHandler, true);
  }

  function _findObjectForm(container) {
    if (!container || !container.querySelector) return null;
    return container.querySelector('form.object-form, form[id^="object-form"]');
  }

  function saveCurrentObject(triggerEl) {
    var activeTab = (triggerEl && typeof triggerEl.closest === 'function')
      ? triggerEl.closest('.object-tab')
      : null;

    var editorArea = activeTab
      ? activeTab.closest('.dv-content-container, .group-editor-area')
      : (window.SemPKM.getActiveEditorArea ? window.SemPKM.getActiveEditorArea() : document.getElementById('editor-area-group-1'));

    if (!activeTab && editorArea) {
      activeTab = editorArea.querySelector('.object-tab');
    }
    if (!activeTab) {
      var allTabs = document.querySelectorAll('.object-tab');
      if (allTabs.length === 1) activeTab = allTabs[0];
    }

    var activeIri = (activeTab && activeTab.dataset && activeTab.dataset.objectIri)
      ? activeTab.dataset.objectIri
      : getActiveTabIri();
    if (!activeIri) return;

    // Save form properties via htmx form submission ONLY if Properties Sheet is open or props are dirty
    var sheetEl = activeTab ? activeTab.querySelector('.properties-sheet') : null;
    var meta = (window.SemPKM._tabMeta && window.SemPKM._tabMeta[activeIri]) ? window.SemPKM._tabMeta[activeIri] : null;
    var shouldSaveForm = (sheetEl && sheetEl.classList.contains('is-open')) ||
                         Boolean(meta && meta.propsDirty) ||
                         !!(activeTab && activeTab.querySelector('.object-flip-container'));
    var form = _findObjectForm(activeTab) || _findObjectForm(editorArea);
    if (!form) {
      var allForms = document.querySelectorAll('form.object-form, form[id^="object-form"]');
      if (allForms.length === 1) form = allForms[0];
    }
    var formSubmitted = false;
    if (shouldSaveForm && form && typeof htmx !== 'undefined') {
      htmx.trigger(form, 'submit');
      formSubmitted = true;
    }

    // Save body via editor.js (CodeMirror)
    if (typeof window.SemPKM.getEditor === 'function') {
      var editor = window.SemPKM.getEditor(activeIri);
      if (editor) {
        var content = editor.state.doc.toString();
        // Short-circuit: skip body POST when content is unchanged
        if (content === editor._sempkmSavedContent) {
          markClean(activeIri, 'body');
          return;
        }
        var bodyContainer = activeTab ? activeTab.querySelector('.codemirror-container') : null;
        var bodyPredicate = bodyContainer && bodyContainer.dataset.bodyPredicate ? bodyContainer.dataset.bodyPredicate : '';
        var bodyUrl = '/browser/objects/' + encodeURIComponent(activeIri) + '/body';
        if (bodyPredicate) bodyUrl += '?predicate=' + encodeURIComponent(bodyPredicate);
        apiFetch(bodyUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'text/plain' },
          body: content,
          silent: true
        }).then(function (resp) {
            editor._sempkmSavedContent = content;
            if (bodyContainer) bodyContainer.dataset.initialContent = content;
            var mdSrc = activeTab ? activeTab.querySelector('script[id^="md-source-"]') : null;
            if (mdSrc) mdSrc.textContent = content;
            markClean(activeIri, 'body');
            if (typeof window.SemPKM.invalidateTooltipCache === 'function') {
              window.SemPKM.invalidateTooltipCache(activeIri);
            }
            refreshRightPaneSection(activeIri, 'relations');
        }).catch(function (err) {
          console.error('Body save error:', err);
        });
        return;
      }
    }

    // Fallback: plain textarea editor
    if (activeTab) {
      var fallback = activeTab.querySelector('.body-fallback');
      if (fallback && fallback.dataset && fallback.dataset.objectIri) {
        var fbContent = fallback.value || '';
        var fbPredicate = fallback.dataset.bodyPredicate || '';
        var fbUrl = '/browser/objects/' + encodeURIComponent(fallback.dataset.objectIri) + '/body';
        if (fbPredicate) fbUrl += '?predicate=' + encodeURIComponent(fbPredicate);
        apiFetch(fbUrl, {
          method: 'POST',
          headers: { 'Content-Type': 'text/plain' },
          body: fbContent,
          silent: true
        }).then(function (resp) {
            markClean(fallback.dataset.objectIri, 'body');
            if (typeof window.SemPKM.invalidateTooltipCache === 'function') {
              window.SemPKM.invalidateTooltipCache(fallback.dataset.objectIri);
            }
            refreshRightPaneSection(fallback.dataset.objectIri, 'relations');
        }).catch(function (err) {
          console.error('Body save error:', err);
        });
      }
    }

    // Backward-compat fallback submit only if no scoped form was already submitted
    if (shouldSaveForm && !formSubmitted && typeof htmx !== 'undefined') {
      var fallbackForm = document.getElementById('object-form');
      if (fallbackForm) {
        htmx.trigger(fallbackForm, 'submit');
      }
    }
  }

  // --- Lint Dashboard & Right-Pane Lint Panel: Health Badge & SSE Auto-refresh ---

  function updateLintBadge(data) {
    var badge = document.getElementById('lint-badge');
    if (!badge) return;
    // Remove all modifier classes
    badge.className = 'lint-badge';
    if (data.violation_count > 0) {
      badge.textContent = data.violation_count;
      badge.classList.add('lint-badge--violations');
      badge.style.display = 'inline-block';
    } else if (data.warning_count > 0) {
      badge.textContent = data.warning_count;
      badge.classList.add('lint-badge--warnings');
      badge.style.display = 'inline-block';
    } else if (data.conforms === true) {
      badge.textContent = '\u2713';
      badge.classList.add('lint-badge--pass');
      badge.style.display = 'inline-block';
    } else {
      badge.style.display = 'none';
    }
  }

  function _resolveActiveLintTargetIri() {
    var dv = window.SemPKM && window.SemPKM._dockview;
    if (dv && dv.activePanel) {
      var p = dv.activePanel;
      var params = p.params || {};
      var id = p.id || '';
      var isObjectTab = !params.isView && !params.isSpecial &&
                        id.indexOf('__new-object-') !== 0 &&
                        id.indexOf('view:') !== 0;
      return isObjectTab ? ((params && params.iri) || id) : null;
    }
    var lintPanel = document.querySelector('#lint-content [data-testid="lint-panel"]');
    return (lintPanel && lintPanel.dataset && lintPanel.dataset.objectIri) ? lintPanel.dataset.objectIri : null;
  }

  function _handleLintValidationEvent(rawData) {
    var data = rawData;
    if (typeof rawData === 'string') {
      try { data = JSON.parse(rawData); } catch (e) { return; }
    }
    if (!data || typeof data !== 'object') return;
    // Update the health badge
    updateLintBadge(data);
    // Refresh the right-pane #lint-content panel for the active object tab
    if (document.getElementById('lint-content')) {
      var activeObjectIri = _resolveActiveLintTargetIri();
      if (activeObjectIri) {
        refreshRightPaneSection(activeObjectIri, 'lint');
      }
    }
    // If the lint dashboard pane is currently visible, refresh its content
    var pane = document.getElementById('panel-lint-dashboard');
    if (pane && pane.classList.contains('active') && typeof htmx !== 'undefined') {
      var params = new URLSearchParams();
      var sev = pane.querySelector('[name="severity"]');
      if (sev && sev.value) params.set('severity', sev.value);
      var typ = pane.querySelector('[name="object_type"]');
      if (typ && typ.value) params.set('object_type', typ.value);
      var srch = pane.querySelector('[name="search"]');
      if (srch && srch.value) params.set('search', srch.value);
      var srt = pane.querySelector('[name="sort"]');
      if (srt && srt.value) params.set('sort', srt.value);
      htmx.ajax('GET', '/browser/lint-dashboard?' + params.toString(), {
        target: '#lint-dashboard-results',
        swap: 'innerHTML'
      });
    }
  }

  function initLintDashboardSSE() {
    // Prefer unified multiplexed SSE eventBus when loaded (shares 1 SSE connection across tabs)
    if (window.SemPKM && window.SemPKM.eventBus && typeof window.SemPKM.eventBus.subscribe === 'function') {
      if (!window.SemPKM._lintBusSubscribed) {
        window.SemPKM._lintBusSubscribed = true;
        window.SemPKM.eventBus.subscribe('lint:complete', _handleLintValidationEvent);
        window.SemPKM.eventBus.subscribe('validation_complete', _handleLintValidationEvent);
        if (typeof window.SemPKM.eventBus.start === 'function') {
          window.SemPKM.eventBus.start();
        }
      }
      return;
    }

    // Standalone fallback when event-bus.js is not loaded
    if (!window.SemPKM._lintSSE) {
      window.SemPKM._lintSSE = new EventSource('/api/lint/stream');
    }
    if (!window.SemPKM._lintSSE._lintDashboardBound) {
      window.SemPKM._lintSSE._lintDashboardBound = true;
      window.SemPKM._lintSSE.addEventListener('validation_complete', function(e) {
        _handleLintValidationEvent(e.data);
      });
    }
  }

  // --- Multi-Select State (Phase 55, Plan 02) ---

  var selectedIris = new Set();
  var lastClickedLeaf = null;

  // --- New-Object Temp Panel Tracker ---
  var _newObjectPanelId = null;

  function handleTreeLeafClick(e, iri, label) {
    if (e.shiftKey && lastClickedLeaf) {
      e.preventDefault();
      selectRange(lastClickedLeaf, iri);
    } else if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      toggleSelection(iri);
      lastClickedLeaf = iri;
    } else {
      clearSelection();
      openTab(iri, label);
      lastClickedLeaf = iri;
    }
    updateSelectionUI();
  }

  function selectRange(fromIri, toIri) {
    var leaves = Array.from(document.querySelectorAll('#section-objects .tree-leaf[data-iri]'));
    var fromIdx = -1;
    var toIdx = -1;
    for (var i = 0; i < leaves.length; i++) {
      var leafIri = leaves[i].getAttribute('data-iri');
      if (leafIri === fromIri) fromIdx = i;
      if (leafIri === toIri) toIdx = i;
    }
    if (fromIdx === -1 || toIdx === -1) return;
    var lo = Math.min(fromIdx, toIdx);
    var hi = Math.max(fromIdx, toIdx);
    selectedIris.clear();
    for (var j = lo; j <= hi; j++) {
      selectedIris.add(leaves[j].getAttribute('data-iri'));
    }
  }

  function toggleSelection(iri) {
    if (selectedIris.has(iri)) {
      selectedIris.delete(iri);
    } else {
      selectedIris.add(iri);
    }
  }

  function clearSelection() {
    selectedIris.clear();
    var leaves = document.querySelectorAll('#section-objects .tree-leaf.selected');
    for (var i = 0; i < leaves.length; i++) {
      leaves[i].classList.remove('selected');
    }
    updateSelectionUI();
  }

  function updateSelectionUI() {
    // Apply/remove .selected class on all tree-leaf elements
    var allLeaves = document.querySelectorAll('#section-objects .tree-leaf[data-iri]');
    for (var i = 0; i < allLeaves.length; i++) {
      var iri = allLeaves[i].getAttribute('data-iri');
      if (selectedIris.has(iri)) {
        allLeaves[i].classList.add('selected');
      } else {
        allLeaves[i].classList.remove('selected');
      }
    }

    // Show/hide selection badge and trash button
    var badge = document.getElementById('selection-badge');
    var count = document.getElementById('selection-count');
    var trashBtn = document.getElementById('bulk-delete-btn');
    var actions = document.querySelector('#section-objects .explorer-header-actions');

    if (selectedIris.size > 0) {
      if (badge) { badge.style.display = ''; }
      if (count) { count.textContent = selectedIris.size + ' selected'; }
      if (trashBtn) { trashBtn.style.display = ''; }
      if (actions) { actions.classList.add('has-selection'); }
    } else {
      if (badge) { badge.style.display = 'none'; }
      if (count) { count.textContent = ''; }
      if (trashBtn) { trashBtn.style.display = 'none'; }
      if (actions) { actions.classList.remove('has-selection'); }
    }
  }

  // Re-apply .selected class after htmx partial swaps (type node expansion)
  // Also re-populate command palette type-create entries after explorer tree swaps
  document.addEventListener('htmx:afterSwap', function(e) {
    var section = document.getElementById('section-objects');
    if (section && section.contains(e.detail.target)) {
      updateSelectionUI();
      // After explorer tree body swap, refresh command palette type-create entries
      var treeBody = document.getElementById('explorer-tree-body');
      if (e.detail.target === treeBody) {
        var ninja = document.querySelector('ninja-keys');
        if (ninja) _addTypeCreateEntries(ninja);
      }
    }
  });

  function bulkDeleteSelected() {
    if (selectedIris.size === 0) return;

    // Collect labels for selected IRIs from DOM
    var labels = [];
    selectedIris.forEach(function(iri) {
      var leaf = document.querySelector('#section-objects .tree-leaf[data-iri="' + CSS.escape(iri) + '"]');
      if (leaf) {
        var labelEl = leaf.querySelector('.tree-leaf-label');
        labels.push(labelEl ? labelEl.textContent : iri);
      } else {
        labels.push(iri);
      }
    });

    var irisArray = Array.from(selectedIris);
    var count = irisArray.length;

    showConfirmDialog(
      'Delete objects',
      'Delete ' + count + ' object' + (count !== 1 ? 's' : '') + '? This cannot be undone.',
      labels,
      function() {
        apiFetch('/browser/objects/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ iris: irisArray }),
          silent: true
        })
        .then(function(resp) {
          return resp.json();
        })
        .then(function(data) {
          clearSelection();
          refreshNavTree();
          showToast('Deleted ' + (data.deleted_count || count) + ' object' + ((data.deleted_count || count) !== 1 ? 's' : ''));
        })
        .catch(function(err) {
          showToast('Failed to delete objects: ' + err.message);
        });
      }
    );
  }

  function deleteObject(iri, label) {
    showConfirmDialog(
      'Delete object',
      'Delete "' + (label || iri) + '"? This cannot be undone.',
      null,
      function() {
        apiFetch('/browser/objects/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ iris: [iri] }),
          silent: true
        })
        .then(function(resp) { return resp.json(); })
        .then(function() {
          closeTab(iri);
          refreshNavTree();
          showToast('Object deleted');
        })
        .catch(function(err) {
          showToast('Failed to delete: ' + err.message);
        });
      }
    );
  }

  // --- Nav Tree Refresh ---

  function _reloadDefaultNavTree() {
    var body = document.getElementById('explorer-tree-body');
    if (!body) return;
    var url = '/browser/explorer/tree?mode=by-type';
    htmx.ajax('GET', url, { target: body, swap: 'innerHTML' }).then(function () {
      if (typeof lucide !== 'undefined' && lucide.createIcons) lucide.createIcons({ root: body });
      var ninja = document.querySelector('ninja-keys');
      if (ninja) _addTypeCreateEntries(ninja);
    });
  }

  function refreshNavTree() {
    // If the composable config system is loaded, delegate to it (it calls
    // reloadDefaultNavTree() when no custom explorer config is active).
    if (typeof window.SemPKM.refreshExplorerTree === 'function') {
      window.SemPKM.refreshExplorerTree();
      return;
    }
    _reloadDefaultNavTree();
  }

  // --- Command Palette ---

  function initCommandPalette() {
    customElements.whenDefined('ninja-keys').then(function () {
      var ninja = document.querySelector('ninja-keys');
      if (!ninja) return;

      // Patch open/close to reflect state as an HTML attribute so tests
      // and external code can detect open state via getAttribute('opened').
      // Also freeze body scroll to prevent ninja-keys scrollIntoView() from
      // jumping the page (#24).
      var _origOpen = ninja.open.bind(ninja);
      var _origClose = ninja.close.bind(ninja);
      var _savedOverflow = '';
      ninja.open = function (options) {
        _savedOverflow = document.body.style.overflow;
        document.body.style.overflow = 'hidden';
        _origOpen(options);
        ninja.setAttribute('opened', '');
      };
      ninja.close = function () {
        document.body.style.overflow = _savedOverflow;
        _origClose();
        ninja.removeAttribute('opened');
      };

      ninja.data = [
        {
          id: 'quick-capture',
          title: 'Quick Capture',
          section: 'Objects',
          hotkey: 'alt+n',
          handler: function () {
            if (typeof window.SemPKM.openQuickCapture === 'function') {
              window.SemPKM.openQuickCapture();
            } else {
              showTypePicker();
            }
          }
        },
        {
          id: 'new-object',
          title: 'Create new object',
          section: 'Objects',
          handler: function () { showTypePicker(); }
        },
        {
          id: 'run-validation',
          title: 'Run Validation',
          section: 'Tools',
          hotkey: 'alt+shift+v',
          handler: function () { triggerValidation(); }
        },
        {
          id: 'split-right',
          title: 'Split Right',
          section: 'View',
          hotkey: 'alt+\\',
          handler: function () {
            if (typeof window.SemPKM.splitRight === 'function') window.SemPKM.splitRight();
          }
        },
        {
          id: 'toggle-navigation-sidebar',
          title: 'Toggle Navigation Sidebar',
          section: 'View',
          hotkey: 'alt+shift+\\',
          handler: function () {
            if (typeof window.SemPKM.toggleSidebar === 'function') window.SemPKM.toggleSidebar();
          }
        },
        {
          id: 'close-group',
          title: 'Close Group',
          section: 'View',
          handler: function () {
            var dv = window.SemPKM._dockview;
            if (dv && dv.activeGroup) {
              dv.activeGroup.api.close();
            }
          }
        },
        {
          id: 'reopen-closed-tab',
          title: 'Reopen Closed Tab',
          section: 'View',
          hotkey: 'ctrl+shift+t',
          handler: function () {
            if (typeof window.SemPKM.reopenClosedTab === 'function') {
              window.SemPKM.reopenClosedTab();
            }
          }
        },
        {
          id: 'toggle-panel',
          title: 'Toggle Panel',
          section: 'View',
          hotkey: 'alt+j',
          handler: function () { toggleBottomPanel(); }
        },
        {
          id: 'maximize-panel',
          title: 'Maximize Panel',
          section: 'View',
          handler: function () { maximizeBottomPanel(); }
        },
        {
          id: 'toggle-lint-dashboard',
          title: 'Toggle Lint Dashboard',
          section: 'View',
          handler: function () {
            panelState.activeTab = 'lint-dashboard';
            if (!panelState.open) panelState.open = true;
            _applyPanelState();
            savePanelState();
          }
        },
        {
          id: 'toggle-explorer',
          title: 'Toggle Explorer Panel',
          section: 'View',
          hotkey: 'alt+[',
          handler: function () { togglePane('nav-pane'); }
        },
        {
          id: 'toggle-right',
          title: 'Toggle Details Panel',
          section: 'View',
          hotkey: 'alt+]',
          handler: function () { togglePane('right-pane'); }
        },
        {
          id: 'open-view-menu',
          title: 'Open View Menu',
          section: 'Views',
          handler: function () { openViewMenu(); }
        },
        {
          id: 'import-vault',
          title: 'Import Vault',
          section: 'Navigation',
          handler: function () {
            htmx.ajax('GET', '/browser/import', {target: '#app-content', swap: 'innerHTML'});
            history.pushState({}, '', '/browser/import');
          }
        },
        {
          id: 'import-notion',
          title: 'Import > Notion',
          section: 'Navigation',
          handler: function () {
            window.location.href = '/browser/notion/import';
          }
        },
        {
          id: 'import-rdf',
          title: 'Import > RDF Data',
          section: 'Navigation',
          handler: function () {
            openRdfImportTab();
          }
        },
        {
          id: 'theme-light',
          title: 'Theme: Light',
          section: 'Appearance',
          handler: function () { SemPKM.setTheme('light'); }
        },
        {
          id: 'theme-dark',
          title: 'Theme: Dark',
          section: 'Appearance',
          handler: function () { SemPKM.setTheme('dark'); }
        },
        {
          id: 'theme-system',
          title: 'Theme: System Default',
          section: 'Appearance',
          handler: function () { SemPKM.setTheme('system'); }
        },
        {
          id: 'toggle-edit-mode',
          title: 'Toggle Edit Mode',
          section: 'Objects',
          hotkey: 'alt+e',
          handler: function () {
            var editorArea = window.SemPKM.getActiveEditorArea ? window.SemPKM.getActiveEditorArea() : null;
            if (editorArea) {
              var activeTab = editorArea.querySelector('.object-tab');
              if (activeTab) {
                var objectIri = activeTab.dataset.objectIri;
                var safeId = activeTab.dataset.safeId;
                if (!safeId) {
                  var container = activeTab.querySelector('.object-surface, .object-flip-container');
                  if (container) {
                    safeId = container.id.replace('object-surface-', '').replace('flip-', '');
                  }
                }
                if (safeId && objectIri) {
                  toggleObjectMode(safeId, objectIri);
                }
              }
            }
          }
        },
        {
          id: 'delete-object',
          title: 'Delete Object',
          section: 'Objects',
          handler: function () {
            var iri = getActiveTabIri();
            if (!iri || iri.indexOf('view:') === 0) {
              showToast('No object selected');
              return;
            }
            var meta = window.SemPKM._tabMeta ? window.SemPKM._tabMeta[iri] : null;
            var label = meta ? meta.label : iri;
            deleteObject(iri, label);
          }
        },
        // --- Layout Management (local browser pane arrangements) ---
        {
          id: 'layout-save-as',
          title: 'Layout: Save Pane Arrangement As... (this browser)',
          section: 'Layout',
          handler: function () {
            ninja.close();
            showInputDialog('Save Pane Arrangement', 'Layout name', function (name) {
              window.SemPKMLayouts.save(name);
              showToast('Layout "' + name + '" saved');
              _refreshLayoutPaletteItems(document.querySelector('ninja-keys'));
            }, 'Save');
          }
        },
        {
          id: 'layout-restore',
          title: 'Layout: Restore Pane Arrangement...',
          section: 'Layout',
          children: []   // populated by _refreshLayoutPaletteItems
        },
        {
          id: 'layout-delete',
          title: 'Layout: Delete Saved Arrangement...',
          section: 'Layout',
          children: []   // populated by _refreshLayoutPaletteItems
        },
        // --- Persona commands (server-synced full workspace profiles) ---
        {
          id: 'persona-switch',
          title: 'Persona: Switch Workspace Profile...',
          section: 'Persona',
          children: []  // populated by _refreshPersonaPaletteItems
        },
        {
          id: 'persona-save',
          title: 'Persona: Save Current Workspace Profile',
          section: 'Persona',
          handler: function () { saveCurrentPersonaState(); }
        },
        {
          id: 'persona-create',
          title: 'Persona: Create New Workspace Profile...',
          section: 'Persona',
          handler: function () {
            ninja.close();
            showInputDialog('Create Workspace Persona', 'Persona name', function (name) {
              createNewPersona(name);
            }, 'Create');
          }
        },
        // --- Task Templates ---
        {
          id: 'create-from-template',
          title: 'Create from Template',
          section: 'Objects',
          children: []  // populated by _refreshTemplatePaletteItems
        },
        // --- Review Workflows ---
        {
          id: 'run-weekly-review',
          title: 'Run Weekly Review',
          section: 'Workflows',
          handler: function () { _launchReviewWorkflow('Weekly Review'); }
        },
        {
          id: 'run-monthly-review',
          title: 'Run Monthly Review',
          section: 'Workflows',
          handler: function () { _launchReviewWorkflow('Monthly Review'); }
        },
        {
          id: 'run-quarterly-review',
          title: 'Run Quarterly Review',
          section: 'Workflows',
          handler: function () { _launchReviewWorkflow('Quarterly Review'); }
        },
        {
          id: 'run-yearly-review',
          title: 'Run Yearly Review',
          section: 'Workflows',
          handler: function () { _launchReviewWorkflow('Yearly Review'); }
        },
        // --- Appearance & Interface Style ---
        {
          id: 'style-studio',
          title: 'Style: Precision Studio',
          section: 'Appearance',
          handler: function () {
            if (typeof window.SemPKM.setAesthetic === 'function') window.SemPKM.setAesthetic('studio');
          }
        },
        {
          id: 'style-ide',
          title: 'Style: High-Craft IDE',
          section: 'Appearance',
          handler: function () {
            if (typeof window.SemPKM.setAesthetic === 'function') window.SemPKM.setAesthetic('ide');
          }
        },
        {
          id: 'style-editorial',
          title: 'Style: Editorial Garden',
          section: 'Appearance',
          handler: function () {
            if (typeof window.SemPKM.setAesthetic === 'function') window.SemPKM.setAesthetic('editorial');
          }
        }
      ];

      // Dynamically load available views into command palette
      _loadViewCommandPaletteEntries(ninja);
      _addCanvasPaletteEntry(ninja);
      _addOntologyPaletteEntry(ninja);

      // Initialize FTS search integration for Ctrl+K palette
      _initFtsSearch(ninja);

      // Populate layout restore/delete children from saved layouts
      _refreshLayoutPaletteItems(ninja);

      // Populate persona switch children from API
      _refreshPersonaPaletteItems(ninja);

      // Populate template children from API
      _refreshTemplatePaletteItems(ninja);

      // Add per-type Create entries from nav tree DOM
      _addTypeCreateEntries(ninja);

      // Guided tours + persona walkthroughs (tutorials.js)
      _addTutorialPaletteEntries(ninja);

      // Load app command palette entries from running apps
      _loadAppCommandEntries(ninja);

      // Register Daily Notes commands if daily-notes.js is loaded
      if (typeof window.SemPKM.registerDailyNotesPalette === 'function') {
        window.SemPKM.registerDailyNotesPalette(ninja);
      }
    }).catch(function () {
      console.warn('ninja-keys custom element not available');
    });
  }

  function openViewMenu() {
    var editorArea = window.SemPKM.getActiveEditorArea ? window.SemPKM.getActiveEditorArea() : document.getElementById('editor-area-group-1');
    if (typeof htmx !== 'undefined') {
      htmx.ajax('GET', '/browser/views/menu', {
        target: editorArea,
        swap: 'innerHTML'
      }).catch(function () {
        if (editorArea) {
          editorArea.innerHTML = '<div class="editor-empty"><p>Failed to load view menu.</p></div>';
        }
      });
    }
  }


  function _addCanvasPaletteEntry(ninja) {
    if (!ninja || !ninja.data) return;
    var exists = ninja.data.find(function (d) { return d.id === 'nav-spatial-canvas'; });
    if (exists) return;

    ninja.data = ninja.data.concat([{
      id: 'nav-spatial-canvas',
      title: 'Open: Spatial Canvas',
      section: 'Views',
      handler: function () { openCanvasTab(); }
    }]);
  }

  function _addOntologyPaletteEntry(ninja) {
    if (!ninja || !ninja.data) return;
    var exists = ninja.data.find(function (d) { return d.id === 'nav-ontology-viewer'; });
    if (exists) return;

    ninja.data = ninja.data.concat([{
      id: 'nav-ontology-viewer',
      title: 'Open: Ontology Viewer',
      section: 'Views',
      handler: function () { openOntologyTab(); }
    }]);
  }

  function _loadAppCommandEntries(ninja) {
    if (!ninja) return;
    apiFetch('/api/apps/commands', { silent: true })
      .then(function (resp) { return resp.json(); })
      .then(function (commands) {
        if (!commands || commands.length === 0) return;
        var newData = ninja.data.slice();
        commands.forEach(function (cmd) {
          var exists = newData.find(function (d) { return d.id === cmd.id; });
          if (exists) return;
          newData.push({
            id: cmd.id,
            title: cmd.title,
            section: cmd.section,
            handler: function () {
              if (cmd.actionType === 'dialog') {
                htmx.ajax('GET', cmd.actionUrl, {target: '#modal-container', swap: 'innerHTML'});
              } else if (cmd.actionType === 'post') {
                htmx.ajax('POST', cmd.actionUrl, {target: '#modal-container', swap: 'innerHTML'});
              } else if (cmd.actionType === 'navigate') {
                if (cmd.appId && cmd.pageId && typeof openAppPageTab === 'function') {
                  openAppPageTab(cmd.appId, cmd.pageId, cmd.title);
                } else {
                  window.location.href = cmd.actionUrl;
                }
              }
            }
          });
        });
        ninja.data = newData;
      })
      .catch(function (err) {
        console.warn('Failed to load app commands:', err);
      });
  }

  function _loadViewCommandPaletteEntries(ninja) {
    apiFetch('/browser/views/available', { silent: true })
      .then(function (resp) { return resp.json(); })
      .then(function (views) {
        if (!views || views.length === 0) return;

        var newData = ninja.data.slice();
        views.forEach(function (v) {
          var id = 'view-' + v.spec_iri;
          var exists = newData.find(function (d) { return d.id === id; });
          if (exists) return;

          var icon = '';
          if (v.renderer_type === 'table') icon = 'Table: ';
          else if (v.renderer_type === 'card') icon = 'Cards: ';
          else if (v.renderer_type === 'graph') icon = 'Graph: ';
          else if (v.renderer_type === 'graph-3d') icon = '3D Graph: ';

          newData.push({
            id: id,
            title: 'Browse: ' + icon + v.label,
            section: 'Views',
            handler: function () { openViewTab(v.spec_iri, v.label, v.renderer_type); }
          });
        });
        ninja.data = newData;
      })
      .catch(function () {
        // Silently fail -- views might not be available yet
      });
  }

  /**
   * Map a type IRI to an inline SVG icon string for ninja-keys display.
   * Matches on the local name portion of the type IRI.
   * Falls back to a generic document icon.
   */
  function _typeToIcon(typeIri) {
    if (!typeIri) return '';
    var icons = {
      'Note': '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>',
      'Project': '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="3" width="20" height="14" rx="2"/><line x1="8" y1="21" x2="16" y2="21"/><line x1="12" y1="17" x2="12" y2="21"/></svg>',
      'Person': '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>',
      'Concept': '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/></svg>'
    };
    // Match on the local name of the type IRI
    for (var name in icons) {
      if (typeIri.indexOf(name) !== -1) return icons[name];
    }
    // Default: document icon
    return '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>';
  }

  /**
   * Initialize full-text search integration for the ninja-keys command palette.
   * Listens for the 'change' event (fired when search input changes),
   * debounces 300ms, fetches from /api/search, and injects results
   * into the 'Search' section of the palette.
   */
  function _initFtsSearch(ninja) {
    var _ftsDebounce = null;
    var _ftsAbort = null;
    var _fuzzyEnabled = localStorage.getItem(FUZZY_KEY) === 'true';
    var _searchEverywhere = localStorage.getItem(SEARCH_EVERYWHERE_KEY) === 'true';

    function _updateFuzzyTitle() {
      var idx = ninja.data.findIndex(function(d) { return d.id === 'search-fuzzy-toggle'; });
      if (idx === -1) return;
      var newData = ninja.data.slice();
      newData[idx] = Object.assign({}, newData[idx], {
        title: _fuzzyEnabled
          ? 'Search: Fuzzy Mode ON \u2014 click to disable'
          : 'Search: Fuzzy Mode OFF \u2014 click to enable'
      });
      ninja.data = newData;
    }

    function _updateSearchEverywhereTitle() {
      var idx = ninja.data.findIndex(function(d) { return d.id === 'search-everywhere-toggle'; });
      if (idx === -1) return;
      var newData = ninja.data.slice();
      newData[idx] = Object.assign({}, newData[idx], {
        title: _searchEverywhere
          ? 'Search everywhere ON (ignoring active lens) \u2014 click to scope to lens'
          : 'Search everywhere OFF (scoped to active lens) \u2014 click to search all objects'
      });
      ninja.data = newData;
    }

    // Add fuzzy and search-everywhere toggle commands. IDs do NOT start with 'fts-'
    // so they are never removed by the change listener's startsWith('fts-') filter.
    ninja.data = ninja.data.concat([{
      id: 'search-fuzzy-toggle',
      title: _fuzzyEnabled
        ? 'Search: Fuzzy Mode ON \u2014 click to disable'
        : 'Search: Fuzzy Mode OFF \u2014 click to enable',
      section: 'Search',
      handler: function() {
        _fuzzyEnabled = !_fuzzyEnabled;
        try {
          localStorage.setItem(FUZZY_KEY, String(_fuzzyEnabled));
        } catch (e) {}
        _updateFuzzyTitle();
      }
    }, {
      id: 'search-everywhere-toggle',
      title: _searchEverywhere
        ? 'Search everywhere ON (ignoring active lens) \u2014 click to scope to lens'
        : 'Search everywhere OFF (scoped to active lens) \u2014 click to search all objects',
      section: 'Search',
      handler: function() {
        _searchEverywhere = !_searchEverywhere;
        try {
          localStorage.setItem(SEARCH_EVERYWHERE_KEY, String(_searchEverywhere));
        } catch (e) {}
        _updateSearchEverywhereTitle();
      }
    }]);

    ninja.addEventListener('change', function(e) {
      var query = (e.detail && e.detail.search) ? e.detail.search : '';
      if (!query || query.length < 2) {
        // Remove FTS result entries only (startsWith 'fts-') — toggle is 'search-fuzzy-toggle'
        ninja.data = ninja.data.filter(function(d) { return !d.id.startsWith('fts-'); });
        return;
      }

      // Debounce 300ms
      clearTimeout(_ftsDebounce);
      if (_ftsAbort) { _ftsAbort.abort(); }

      _ftsDebounce = setTimeout(function() {
        var controller = new AbortController();
        _ftsAbort = controller;

        var activeLens = (!_searchEverywhere) ? getActiveLens() : '';
        var url = '/api/search?q=' + encodeURIComponent(query) + '&limit=10'
                + (_fuzzyEnabled ? '&fuzzy=true' : '')
                + (activeLens ? '&lens=' + encodeURIComponent(activeLens) : '');

        apiFetch(url, {
          signal: controller.signal,
          credentials: 'same-origin',
          silent: true
        })
          .then(function(resp) { return resp.json(); })
          .catch(function() { return null; })
          .then(function(data) {
            if (!data || !data.results) return;

            // Remove previous FTS result entries, keep non-FTS entries (including toggle)
            var baseData = ninja.data.filter(function(d) { return !d.id.startsWith('fts-'); });

            var ftsItems = data.results.map(function(r) {
              var icon = _typeToIcon(r.type);
              var snippet = r.snippet ? ' \u2014 ' + r.snippet.replace(/<\/?[^>]+>/g, '').substring(0, 60) : '';
              return {
                id: 'fts-' + r.iri,   // Keep 'fts-' prefix — E2E test checks startsWith('fts-')
                title: r.label + snippet,
                section: 'Search',
                icon: icon,
                handler: function() { openTab(r.iri, r.label); }
              };
            });

            ninja.data = baseData.concat(ftsItems);
          })
          .catch(function() {
            // Abort or network error — silently ignore
          });
      }, 300);
    });
  }

  // --- Named Layout Palette Items ---

  function _refreshLayoutPaletteItems(ninja) {
    var baseData = ninja.data.filter(function (d) {
      return !d.id.startsWith('layout-restore-') && !d.id.startsWith('layout-delete-');
    });
    var layouts = window.SemPKMLayouts ? window.SemPKMLayouts.list() : [];
    layouts.forEach(function (l) {
      baseData.push({
        id: 'layout-restore-' + l.name,
        title: l.name,
        parent: 'layout-restore',
        handler: function () {
          var result = window.SemPKMLayouts.restore(l.name);
          if (result.success) {
            showToast('Layout "' + l.name + '" restored');
          } else if (result.skipped.length > 0) {
            showToast('Layout restored with ' + result.skipped.length + ' skipped item(s)', 5000);
          }
        }
      });
      baseData.push({
        id: 'layout-delete-' + l.name,
        title: l.name,
        parent: 'layout-delete',
        handler: function () {
          window.SemPKMLayouts.remove(l.name);
          showToast('Layout "' + l.name + '" deleted');
          _refreshLayoutPaletteItems(ninja);
        }
      });
    });
    ninja.data = baseData;
  }

  /**
   * Add per-type "Create X" entries to the command palette by reading
   * type nodes from the nav tree DOM.  Existing create-* entries are
   * removed first so the list stays in sync after a tree refresh.
   */
  function _addTypeCreateEntries(ninja) {
    if (!ninja || !ninja.data) return;

    var typeNodes = document.querySelectorAll('#section-objects .tree-node[data-type-iri]');
    // If no type nodes in DOM (e.g. non-by-type mode), keep existing entries
    if (typeNodes.length === 0) return;

    // Remove any previous per-type create entries
    var baseData = ninja.data.filter(function (d) {
      return !d.id.startsWith('create-type-');
    });

    typeNodes.forEach(function (node) {
      var labelEl = node.querySelector('.tree-label');
      if (!labelEl) return;
      var typeLabel = labelEl.textContent.trim();
      if (!typeLabel) return;
      var typeIri = node.getAttribute('data-type-iri');
      // Strip trailing " Shape" for display (tree shows shape names)
      var displayLabel = typeLabel.replace(/\s+Shape$/, '');

      var id = 'create-type-' + displayLabel.toLowerCase().replace(/\s+/g, '-');
      baseData.push({
        id: id,
        title: 'Create ' + displayLabel,
        section: 'Objects',
        handler: (function (iri, label) {
          return function () { showCreateFormForType(iri, label); };
        })(typeIri, displayLabel)
      });
    });

    ninja.data = baseData;
  }

  function showTypePicker() {
    showCreateFormForType(null, null);
  }

  /**
   * Open a create form for a specific type (skipping the type picker),
   * or show the type picker if no typeIri is given.
   */
  function showCreateFormForType(typeIri, typeLabel, prefill) {
    var editorArea = null;
    var tabTitle = typeIri ? 'New ' + typeLabel : 'New Object';

    // Always create a fresh dockview panel so the type picker never
    // overwrites the content of an existing tab.
    if (window.SemPKM._dockview) {
      var panelId = '__new-object-' + Date.now();
      if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
      window.SemPKM._tabMeta[panelId] = { label: tabTitle, dirty: false };
      window.SemPKM._dockview.api.addPanel({
        id: panelId,
        component: 'empty',
        params: { isView: false, isSpecial: false },
        title: tabTitle
      });
      _newObjectPanelId = panelId;
      console.debug('[workspace] showCreateFormForType: created temp panel', panelId);
      editorArea = window.SemPKM.getActiveEditorArea ? window.SemPKM.getActiveEditorArea() : null;
    }

    // Fallback for non-dockview environments
    if (!editorArea) editorArea = document.getElementById('editor-area-group-1');

    if (typeof htmx !== 'undefined' && editorArea) {
      var url = '/browser/types';
      if (typeIri) {
        url = '/browser/objects/new?type=' + encodeURIComponent(typeIri);
        var activeLens = getActiveLens();
        if (activeLens) {
          url += '&lens=' + encodeURIComponent(activeLens);
        }
        if (prefill && typeof prefill === 'object' && Object.keys(prefill).length > 0) {
          url += '&prefill=' + encodeURIComponent(JSON.stringify(prefill));
        }
      }
      htmx.ajax('GET', url, {
        target: editorArea,
        swap: 'innerHTML'
      }).catch(function () {
        if (editorArea) {
          editorArea.innerHTML = '<div class="editor-empty"><p>Failed to load form.</p></div>';
        }
      });
    }
  }

  function triggerValidation() {
    var activeIri = _resolveActiveLintTargetIri() || getActiveTabIri();
    if (!activeIri) return;

    // Save the current object (validation_queue emits lint:complete over SSE when dirty);
    // also refresh the lint section immediately in case there were no unsaved edits.
    saveCurrentObject();

    var lintDetails = document.querySelector('#lint-content') && document.querySelector('#lint-content').closest('details.right-section');
    if (lintDetails) lintDetails.open = true;

    refreshRightPaneSection(activeIri, 'lint');
  }

  function addObjectToCommandPalette(objectIri, label) {
    var ninja = document.querySelector('ninja-keys');
    if (!ninja || !ninja.data) return;

    var id = 'open-' + objectIri;
    var exists = ninja.data.find(function (d) { return d.id === id; });
    if (exists) return;

    var newData = ninja.data.slice();
    newData.push({
      id: id,
      title: 'Open: ' + label,
      section: 'Objects',
      handler: function () { openTab(objectIri, label); }
    });
    ninja.data = newData;
  }

  // --- Tree Toggle ---

  function initTreeToggle() {
    document.addEventListener('click', function (e) {
      var node = e.target.closest('.tree-node');
      if (node) {
        node.classList.toggle('expanded');
      }
    });
  }

  // --- Nav Tree Tooltip (phase 19-02) ---
  // Shows a graph-popover-style tooltip (type + label) on hover for nav tree leaf items.
  // Uses event delegation so it works for dynamically loaded tree content (htmx swaps).
  // Data attributes data-tooltip-label and data-tooltip-type are set by tree_children.html.

  function initNavTreeTooltips() {
    var tooltip = document.createElement('div');
    tooltip.className = 'nav-tree-tooltip';
    tooltip.innerHTML = '<div class="tooltip-type"></div><div class="tooltip-label"></div>';
    tooltip.style.display = 'none';
    document.body.appendChild(tooltip);

    document.addEventListener('mouseover', function (e) {
      var leaf = e.target.closest('[data-tooltip-label]');
      if (!leaf) {
        tooltip.style.display = 'none';
        return;
      }
      var typeText = leaf.dataset.tooltipType || '';
      var labelText = leaf.dataset.tooltipLabel || '';
      tooltip.querySelector('.tooltip-type').textContent = typeText;
      tooltip.querySelector('.tooltip-label').textContent = labelText;

      var rect = leaf.getBoundingClientRect();
      tooltip.style.display = 'block';
      tooltip.style.top = rect.top + 'px';
      tooltip.style.left = (rect.right + 8) + 'px';

      // Prevent overflow past right edge of viewport
      var tRect = tooltip.getBoundingClientRect();
      if (tRect.right > window.innerWidth - 8) {
        tooltip.style.left = (rect.left - tRect.width - 8) + 'px';
      }
    });

    document.addEventListener('mouseout', function (e) {
      var leaf = e.target.closest('[data-tooltip-label]');
      if (leaf) tooltip.style.display = 'none';
    });
  }

  // --- Right Pane Tabs (legacy -- sections now always visible) ---
  function initRightPaneTabs() {
    // No-op: Relations and Lint are now separate collapsible sections, both loaded on object open
  }

  // --- Jump to Field (from lint panel click) ---

  function jumpToField(propertyPath) {
    if (!propertyPath) return;

    // Prefer the active Dockview pane so split panes target the right form
    var scope = (window.SemPKM.getActiveEditorArea && window.SemPKM.getActiveEditorArea()) || document;
    var element = null;

    function findInScope(root) {
      if (!root || !root.querySelectorAll) return null;
      var fields = root.querySelectorAll('.form-field');
      for (var i = 0; i < fields.length; i++) {
        if (fields[i].dataset && fields[i].dataset.propPath === propertyPath) {
          return fields[i];
        }
      }
      var segments = propertyPath.split(/[#\/]/);
      var lastSegment = segments[segments.length - 1];
      if (lastSegment) {
        for (var j = 0; j < fields.length; j++) {
          if (fields[j].id && fields[j].id.indexOf(lastSegment) !== -1) {
            return fields[j];
          }
        }
      }
      return null;
    }

    element = findInScope(scope);
    if (!element && scope !== document) {
      element = findInScope(document);
    }

    // Legacy ID fallbacks
    if (!element) {
      element = document.getElementById('field-' + encodeURIComponent(propertyPath)) ||
                document.getElementById('field-' + propertyPath);
    }

    if (element) {
      // If inside a closed Edit Properties sheet, open the sheet first
      var parentSheet = element.closest('.properties-sheet');
      if (parentSheet && !parentSheet.classList.contains('is-open')) {
        openPropertiesSheet(parentSheet.dataset.safeId || '', parentSheet.dataset.objectIri || '');
      }
      // Expand any collapsed <details class="form-group"> enclosing this field
      var parentGroup = element.closest('details.form-group');
      if (parentGroup && !parentGroup.open) {
        parentGroup.open = true;
      }
      // Scroll the field into view
      element.scrollIntoView({ behavior: 'smooth', block: 'center' });

      // Add highlight effect (flash yellow background for 2 seconds)
      element.classList.add('field-highlight');
      setTimeout(function () {
        element.classList.remove('field-highlight');
      }, 2000);

      // Focus the input within the field if possible
      var input = element.querySelector('input, select, textarea');
      if (input) {
        input.focus();
      }

      // Show validation message inline below the field
      var validationDiv = element.querySelector('.field-validation');
      if (validationDiv) {
        validationDiv.classList.add('error');
        if (!validationDiv.textContent.trim()) {
          validationDiv.textContent = 'Constraint violation on this field';
        }
      }
    }
  }

  // --- Client-side Required Field Validation ---

  function initClientSideValidation() {
    // Check required fields on blur for instant feedback
    document.addEventListener('focusout', function (e) {
      var input = e.target;
      if (!input || !input.closest) return;

      var field = input.closest('.form-field');
      if (!field) return;

      // Skip validation if focus is moving to another element within the same field
      // (e.g., clicking the helptext toggle button)
      if (e.relatedTarget && field.contains(e.relatedTarget)) return;

      // Check if this is a required field
      var requiredMarker = field.querySelector('.required-marker');
      if (!requiredMarker) return;

      var validationDiv = field.querySelector('.field-validation');
      if (!validationDiv) return;

      // Check if the input is empty
      var value = input.value ? input.value.trim() : '';
      if (!value) {
        validationDiv.textContent = 'This field is required';
        validationDiv.className = 'field-validation error';
        input.style.borderColor = '#c62828';
      } else {
        validationDiv.textContent = '';
        validationDiv.className = 'field-validation';
        input.style.borderColor = '';
      }
    });
  }

  // --- Utilities ---

  function escapeHtml(str) {
    var div = document.createElement('div');
    div.appendChild(document.createTextNode(str));
    return div.innerHTML;
  }

  // -----------------------------------------------------------------------
  // Phase 28: Sidebar Panel Drag-and-Drop (POLSH-02)
  // -----------------------------------------------------------------------

  function initPanelDragDrop() {
    var draggedPanelName = null;

    // dragstart: must originate from a draggable="true" element inside a [data-panel-name] panel
    document.addEventListener('dragstart', function(e) {
      var handle = e.target.closest('[draggable="true"]');
      if (!handle) return;
      var panel = handle.closest('[data-panel-name]');
      if (!panel) return;
      draggedPanelName = panel.dataset.panelName;
      e.dataTransfer.setData('text/panel-name', draggedPanelName);
      e.dataTransfer.effectAllowed = 'move';
      panel.classList.add('panel-dragging');
    });

    document.addEventListener('dragend', function() {
      draggedPanelName = null;
      document.querySelectorAll('.panel-dragging').forEach(function(el) {
        el.classList.remove('panel-dragging');
      });
      clearDropIndicators();
    });

    // document-level dragover: find nearest [data-panel-name] and show insert indicator
    document.addEventListener('dragover', function(e) {
      if (!e.dataTransfer.types || e.dataTransfer.types.indexOf('text/panel-name') === -1) return;
      var target = e.target.closest('[data-panel-name]');
      if (!target) return;
      if (target.dataset.panelName === draggedPanelName) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = 'move';

      clearDropIndicators();
      var rect = target.getBoundingClientRect();
      var mid = rect.top + rect.height / 2;
      if (e.clientY < mid) {
        target.classList.add('panel-drop-before');
      } else {
        target.classList.add('panel-drop-after');
      }
    });

    // document-level drop: move panel to insert position
    document.addEventListener('drop', function(e) {
      var panelName = e.dataTransfer.getData('text/panel-name');
      if (!panelName) return;
      var target = e.target.closest('[data-panel-name]');
      if (!target || target.dataset.panelName === panelName) {
        clearDropIndicators();
        return;
      }
      e.preventDefault();
      var insertPos = target.classList.contains('panel-drop-before') ? 'before' : 'after';
      clearDropIndicators();
      movePanel(panelName, target.dataset.panelName, insertPos);
    });
  }

  function clearDropIndicators() {
    document.querySelectorAll('.panel-drop-before, .panel-drop-after').forEach(function(el) {
      el.classList.remove('panel-drop-before', 'panel-drop-after');
    });
  }

  /**
   * Move a panel relative to a target panel (insert-before/after),
   * or force it into a zone by passing forceZone with no targetName.
   *
   * @param {string} draggedName  - data-panel-name of panel to move
   * @param {string|null} targetName  - data-panel-name of reference panel, or null
   * @param {string|null} insertPos   - 'before' | 'after', or null when using forceZone
   * @param {string} [forceZone]  - 'left' | 'right' — zone to append into (used by restore)
   */
  function movePanel(draggedName, targetName, insertPos, forceZone) {
    var panel = document.querySelector('[data-panel-name="' + draggedName + '"]');
    if (!panel) return;

    var rightContent = document.getElementById('right-content');
    var navTree = document.getElementById('nav-tree');
    if (!rightContent || !navTree) return;

    var targetZone, refNode;

    if (targetName) {
      var targetPanel = document.querySelector('[data-panel-name="' + targetName + '"]');
      if (!targetPanel) return;
      targetZone = rightContent.contains(targetPanel) ? 'right' : 'left';
      refNode = insertPos === 'before' ? targetPanel : targetPanel.nextSibling;
    } else {
      // forceZone only — append to end of the container
      targetZone = forceZone || 'right';
      refNode = null;
    }

    var container = targetZone === 'right' ? rightContent : navTree;

    // Update zone indicator classes on the panel element
    panel.classList.remove('panel-in-left', 'panel-in-right');
    panel.classList.add(targetZone === 'left' ? 'panel-in-left' : 'panel-in-right');

    // DOM move
    container.insertBefore(panel, refNode || null);

    // Re-init Lucide icons scoped to the moved panel so SVGs render
    if (typeof lucide !== 'undefined' && lucide.createIcons) {
      lucide.createIcons({ root: panel });
    }

    savePanelPositions();
  }

  function savePanelPositions() {
    var positions = {};
    ['#right-content', '#nav-tree'].forEach(function(sel) {
      var container = document.querySelector(sel);
      var zone = sel === '#right-content' ? 'right' : 'left';
      if (!container) return;
      container.querySelectorAll(':scope > [data-panel-name]').forEach(function(p, i) {
        positions[p.dataset.panelName] = { zone: zone, order: i };
      });
    });
    try {
      localStorage.setItem(PANEL_POSITIONS_KEY, JSON.stringify(positions));
    } catch (e) {
      // localStorage blocked — continue without persisting
    }
  }

  function restorePanelPositions() {
    var raw = null;
    try {
      raw = localStorage.getItem(PANEL_POSITIONS_KEY);
    } catch (e) {
      return;
    }
    if (!raw) return;
    try {
      var saved = JSON.parse(raw);

      // Migrate old string format: { relations: 'right', lint: 'left' }
      var values = Object.keys(saved).map(function(k) { return saved[k]; });
      var needsMigration = values.some(function(v) { return typeof v === 'string'; });
      if (needsMigration) {
        var migrated = {};
        var leftOrder = 0, rightOrder = 0;
        Object.keys(saved).forEach(function(name) {
          var zone = saved[name];
          migrated[name] = { zone: zone, order: zone === 'left' ? leftOrder++ : rightOrder++ };
        });
        saved = migrated;
      }

      // Sort panels by saved order within each zone, then append in order
      var leftPanels = [], rightPanels = [];
      Object.keys(saved).forEach(function(name) {
        var entry = saved[name];
        if (entry.zone === 'left') {
          leftPanels.push({ name: name, order: entry.order });
        } else {
          rightPanels.push({ name: name, order: entry.order });
        }
      });
      leftPanels.sort(function(a, b) { return a.order - b.order; });
      rightPanels.sort(function(a, b) { return a.order - b.order; });

      var rightContent = document.getElementById('right-content');
      var navTree = document.getElementById('nav-tree');
      if (!rightContent || !navTree) return;

      rightPanels.forEach(function(entry) {
        var p = document.querySelector('[data-panel-name="' + entry.name + '"]');
        if (!p) return;
        p.classList.remove('panel-in-left', 'panel-in-right');
        p.classList.add('panel-in-right');
        rightContent.appendChild(p);
      });
      leftPanels.forEach(function(entry) {
        var p = document.querySelector('[data-panel-name="' + entry.name + '"]');
        if (!p) return;
        p.classList.remove('panel-in-left', 'panel-in-right');
        p.classList.add('panel-in-left');
        navTree.appendChild(p);
      });

      if (typeof lucide !== 'undefined' && lucide.createIcons) {
        lucide.createIcons({ root: rightContent });
        lucide.createIcons({ root: navTree });
      }
    } catch (e) {
      // Ignore parse errors — positions revert to default
    }
  }

  // --- Explorer Mode State ---

  // --- Persona Management ---

  /**
   * Initialize the persona system: load personas from the server, and auto-create
   * a "Default" persona on first load if none exist.
   * Must be called after dockview is initialized (window._dockview must exist).
   */
  function _preparePersonaDockviewLayout(layoutJsonStr) {
    if (!layoutJsonStr) return null;
    try {
      var parsed = JSON.parse(layoutJsonStr);
      if (!parsed || typeof parsed !== 'object') return null;
      var cloned = Object.assign({}, parsed);
      delete cloned.home_dashboard_id;
      delete cloned.source_model;
      if (!cloned.grid || !cloned.grid.root) {
        return null;
      }
      return cloned;
    } catch (e) {
      return null;
    }
  }

  function _openPersonaHomeDashboard(homeDashboardId, personaName) {
    if (!homeDashboardId || typeof openDashboardTab !== 'function') return;
    var dv = window.SemPKM._dockview;
    if (!dv) return;
    var tabKey = 'dashboard:' + homeDashboardId;
    var existing = dv.panels.find(function (p) { return p.id === tabKey; });
    if (existing) {
      existing.api.setActive();
      return;
    }
    openDashboardTab(homeDashboardId, (personaName ? personaName + ' Home' : 'Home Dashboard'));
  }

  function initPersonas() {
    apiFetch('/api/personas', { credentials: 'same-origin', silent: true })
      .then(function (resp) {
        return resp.json();
      })
      .then(function (personas) {
        if (personas.length === 0) {
          // Auto-create "Default" persona with current workspace state
          var layoutJson = window.SemPKM._dockview ? JSON.stringify(window.SemPKM._dockview.toJSON()) : '{}';
          var sidebarJson = localStorage.getItem(PANEL_POSITIONS_KEY) || '{}';

          return apiFetch('/api/personas', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            silent: true,
            body: JSON.stringify({
              name: 'Default',
              layout_json: layoutJson,
              sidebar_positions_json: sidebarJson,
              explorer_mode: 'by-type'
            })
          })
          .then(function (resp) {
            if (!resp.ok) throw new Error('Default persona creation failed: ' + resp.status);
            return resp.json();
          })
          .then(function (created) {
            _activePersonaId = created.id;
            _activePersonaHomeDashboardId = created.home_dashboard_id || null;
            SemPKM.debug('SemPKM', 'persona init — created Default (' + created.id + ')');
          });
        } else {
          // Find active persona
          var active = personas.find(function (p) { return p.is_active; });
          if (active) {
            _activePersonaId = active.id;
            _activePersonaHomeDashboardId = active.home_dashboard_id || null;
            if (_activePersonaHomeDashboardId && !_didOpenBootHomeDashboard) {
              _didOpenBootHomeDashboard = true;
              _openPersonaHomeDashboard(_activePersonaHomeDashboardId, active.name);
            }
          }
          SemPKM.debug('SemPKM', 'persona init — active: ' + (_activePersonaId || 'none'));
        }
      })
      .catch(function (err) {
        // Persona init failure must not block workspace startup
        console.warn('SemPKM: persona init failed:', err.message || err);
      });
  }

  /**
   * Save the current workspace state (dockview layout, sidebar positions)
   * to the active persona on the server.
   * Returns a Promise so callers can await it.
   */
  function saveCurrentPersonaState() {
    if (!_activePersonaId) {
      return Promise.resolve();
    }

    var layoutJson = window.SemPKM._dockview ? JSON.stringify(window.SemPKM._dockview.toJSON()) : null;
    var sidebarJson = localStorage.getItem(PANEL_POSITIONS_KEY);
    var bodyPayload = {
      layout_json: layoutJson,
      sidebar_positions_json: sidebarJson
    };
    if (_activePersonaHomeDashboardId !== null) {
      bodyPayload.home_dashboard_id = _activePersonaHomeDashboardId;
    }

    return apiFetch('/api/personas/' + _activePersonaId + '/save-state', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(bodyPayload),
      silent: true
    })
    .then(function (resp) {
      showToast('Persona saved');
    })
    .catch(function (err) {
      console.warn('SemPKM: persona save failed:', err.message || err);
      showToast('Failed to save persona state', 3000);
    });
  }

  /**
   * Switch to a different persona: save current state, fetch new persona data,
   * activate it, and apply its layout/positions/mode.
   */
  function switchPersona(id) {
    if (id === _activePersonaId) return;

    _switchingPersona = true;
    window.SemPKM._switchingPersona = true; // expose for workspace-layout.js guard

    saveCurrentPersonaState()
      .then(function () {
        // Fetch full persona payload
        return apiFetch('/api/personas/' + id, { credentials: 'same-origin', silent: true });
      })
      .then(function (resp) {
        return resp.json();
      })
      .then(function (persona) {
        // Activate on server
        return apiFetch('/api/personas/' + id + '/activate', {
          method: 'POST',
          credentials: 'same-origin',
          silent: true
        }).then(function (resp) {
          return persona;
        });
      })
      .then(function (persona) {
        // Apply dockview layout (strip metadata keys and guard against empty stub layouts)
        if (window.SemPKM._dockview && persona.layout_json) {
          var cleanLayout = _preparePersonaDockviewLayout(persona.layout_json);
          if (cleanLayout) {
            try {
              window.SemPKM._dockview.fromJSON(cleanLayout);
            } catch (e) {
              console.warn('SemPKM: persona layout restore failed:', e.message || e);
              showToast("Layout couldn't be fully restored", 3000);
            }
          }
        }

        // Open persona's home dashboard when declared
        _activePersonaHomeDashboardId = persona.home_dashboard_id || null;
        if (_activePersonaHomeDashboardId) {
          _openPersonaHomeDashboard(_activePersonaHomeDashboardId, persona.name);
        }

        // Apply sidebar panel positions
        if (persona.sidebar_positions_json) {
          localStorage.setItem(PANEL_POSITIONS_KEY, persona.sidebar_positions_json);
          restorePanelPositions();
        }

        // Apply explorer mode (backward compat: map old modes to config system)
        if (persona.explorer_mode && persona.explorer_mode !== 'by-type') {
          // Old persona had a non-default mode — apply via config system
          if (persona.explorer_mode === 'by-tag' && typeof window.SemPKM.applyExplorerConfig === 'function') {
            // Set group-by to tag, then apply
            var primarySection = document.getElementById('section-objects');
            var groupSel = primarySection ? primarySection.querySelector('.explorer-config-group') : null;
            if (groupSel) groupSel.value = 'tag';
            window.SemPKM.applyExplorerConfig();
          }
        } else {
          // Default mode — ensure config is reset
          if (typeof window.SemPKM.resetExplorerConfig === 'function') {
            window.SemPKM.resetExplorerConfig();
          }
        }

        // Update active persona tracking
        _activePersonaId = id;

        // Clear guard flag
        _switchingPersona = false;
        window.SemPKM._switchingPersona = false;

        showToast('Switched to persona: ' + persona.name);
        SemPKM.debug('SemPKM', 'switched to persona: ' + persona.name + ' (' + id + ')');

        // Refresh persona selector in sidebar if visible
        var selectorContainer = document.getElementById('persona-selector-container');
        if (selectorContainer && typeof htmx !== 'undefined') {
          htmx.ajax('GET', '/browser/personas/selector', {
            target: '#persona-selector-container',
            swap: 'innerHTML'
          });
        }

        // Refresh command palette persona items
        var ninja = document.querySelector('ninja-keys');
        if (ninja) _refreshPersonaPaletteItems(ninja);
      })
      .catch(function (err) {
        console.warn('SemPKM: persona switch failed:', err.message || err);
        showToast('Failed to switch persona', 3000);
      })
      .finally(function () {
        _switchingPersona = false;
        window.SemPKM._switchingPersona = false;
      });
  }

  /**
   * Create a new persona with the current workspace state.
   * If name is provided (from command palette), use it directly.
   * If no name, prompt the user.
   */
  function createNewPersona(name) {
    if (!name) {
      showInputDialog('Create Persona', 'New persona name', function (enteredName) {
        createNewPersona(enteredName);
      }, 'Create');
      return;
    }
    if (!name.trim()) return;
    name = name.trim();

    // Save current persona state first so it doesn't lose unsaved changes
    saveCurrentPersonaState()
      .then(function () {
        var layoutJson = window.SemPKM._dockview ? JSON.stringify(window.SemPKM._dockview.toJSON()) : '{}';
        var sidebarJson = localStorage.getItem(PANEL_POSITIONS_KEY) || '{}';

        return apiFetch('/api/personas', {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          silent: true,
          body: JSON.stringify({
            name: name,
            layout_json: layoutJson,
            sidebar_positions_json: sidebarJson
          })
        });
      })
      .then(function (resp) {
        if (!resp.ok) throw new Error('Create persona failed: ' + resp.status);
        return resp.json();
      })
      .then(function (created) {
        // API auto-activates new persona, update tracking
        _activePersonaId = created.id;
        showToast("Persona '" + created.name + "' created");
        SemPKM.debug('SemPKM', 'persona created: ' + created.name + ' (' + created.id + ')');

        // Refresh persona selector in sidebar if visible
        var selectorContainer = document.getElementById('persona-selector-container');
        if (selectorContainer && typeof htmx !== 'undefined') {
          htmx.ajax('GET', '/browser/personas/selector', {
            target: '#persona-selector-container',
            swap: 'innerHTML'
          });
        }

        // Refresh command palette persona items
        var ninja = document.querySelector('ninja-keys');
        if (ninja) _refreshPersonaPaletteItems(ninja);
      })
      .catch(function (err) {
        console.warn('SemPKM: persona creation failed:', err.message || err);
        showToast('Failed to create persona', 3000);
      });
  }

  /**
   * Refresh the command palette persona switch/list items from the API.
   * Follows the same pattern as _refreshLayoutPaletteItems.
   */
  function _refreshPersonaPaletteItems(ninja) {
    if (!ninja) return;

    apiFetch('/api/personas', { credentials: 'same-origin', silent: true })
      .then(function (resp) {
        return resp.json();
      })
      .then(function (personas) {
        // Filter out existing persona-switch- prefixed items
        var baseData = ninja.data.filter(function (d) {
          return !d.id.startsWith('persona-switch-');
        });

        // Collect child IDs for the parent's children array
        var childIds = [];

        // Add persona switch children
        personas.forEach(function (persona) {
          var childId = 'persona-switch-' + persona.id;
          childIds.push(childId);
          baseData.push({
            id: childId,
            title: persona.name + (persona.is_active ? ' ✓' : ''),
            parent: 'persona-switch',
            handler: (function (pid) {
              return function () { switchPersona(pid); };
            })(persona.id)
          });
        });

        // Update the parent's children array so ninja-keys enables drill-down
        var parentItem = baseData.find(function (d) { return d.id === 'persona-switch'; });
        if (parentItem) {
          parentItem.children = childIds;
        }

        ninja.data = baseData;
      })
      .catch(function (err) {
        console.warn('SemPKM: persona palette refresh failed:', err.message || err);
      });
  }

  /**
   * Refresh the command palette "Create from Template" children from the API.
   * Follows the same pattern as _refreshPersonaPaletteItems.
   */
  function _refreshTemplatePaletteItems(ninja) {
    if (!ninja) return;

    apiFetch('/api/task-templates', { credentials: 'same-origin', silent: true })
      .then(function (resp) {
        return resp.json();
      })
      .then(function (templates) {
        // Filter out existing template- prefixed items
        var baseData = ninja.data.filter(function (d) {
          return !d.id.startsWith('template-');
        });

        // Collect child IDs for the parent's children array
        var childIds = [];

        // Add template children
        templates.forEach(function (tmpl) {
          var childId = 'template-' + tmpl.id;
          childIds.push(childId);
          baseData.push({
            id: childId,
            title: tmpl.title,
            parent: 'create-from-template',
            handler: (function (templateId, templateTitle) {
              return function () {
                apiFetch('/api/task-templates/' + encodeURIComponent(templateId) + '/instantiate', {
                  method: 'POST',
                  credentials: 'same-origin',
                  headers: { 'Content-Type': 'application/json' },
                  silent: true
                })
                  .then(function (resp) {
                    return resp.json();
                  })
                  .then(function (result) {
                    var primaryIri = result.created_iris && result.created_iris[0];
                    if (primaryIri) {
                      openTab(primaryIri, templateTitle);
                    } else {
                      showToast('Template created but no object IRI returned', 3000);
                    }
                  })
                  .catch(function (err) {
                    console.error('SemPKM: template instantiation failed:', err.message || err);
                    showToast('Failed to create from template: ' + (err.message || 'unknown error'), 4000);
                  });
              };
            })(tmpl.id, tmpl.title)
          });
        });

        // Update the parent's children array so ninja-keys enables drill-down
        var parentItem = baseData.find(function (d) { return d.id === 'create-from-template'; });
        if (parentItem) {
          parentItem.children = childIds;
        }

        ninja.data = baseData;
      })
      .catch(function (err) {
        console.warn('SemPKM: template palette refresh failed:', err.message || err);
      });
  }

  /**
   * Launch a review workflow by name — fetches the workflow list, finds
   * the matching workflow, and opens the stepper via openWorkflowTab().
   */
  function _launchReviewWorkflow(name) {
    apiFetch('/api/workflow', { credentials: 'same-origin', silent: true })
      .then(function (resp) {
        return resp.json();
      })
      .then(function (workflows) {
        var match = workflows.find(function (w) { return w.name === name; });
        if (match) {
          openWorkflowTab(match.id, match.name);
        } else {
          showToast('Review workflow not found. Is the PPV model installed?', 4000);
        }
      })
      .catch(function (err) {
        console.error('SemPKM: review workflow launch failed:', err.message || err);
        showToast('Failed to launch review workflow: ' + (err.message || 'unknown error'), 4000);
      });
  }

  // --- beforeunload: save persona state via sendBeacon ---
  window.addEventListener('beforeunload', function () {
    if (_activePersonaId && !_switchingPersona) {
      var layoutJson = window.SemPKM._dockview ? JSON.stringify(window.SemPKM._dockview.toJSON()) : null;
      var sidebarJson = localStorage.getItem(PANEL_POSITIONS_KEY);
      var beaconObj = {
        layout_json: layoutJson,
        sidebar_positions_json: sidebarJson
      };
      if (_activePersonaHomeDashboardId !== null) {
        beaconObj.home_dashboard_id = _activePersonaHomeDashboardId;
      }
      var payload = JSON.stringify(beaconObj);
      navigator.sendBeacon(
        '/api/personas/' + _activePersonaId + '/save-state',
        new Blob([payload], { type: 'application/json' })
      );
    }
  });

  // --- Explorer Config Initialization (replaces old explorer-mode-select dropdown) ---

  /**
   * Initialize the composable explorer config system.
   * The config panel (explorer-config.js) handles filter/group/sort;
   * this just kicks off the lazy option fetch on workspace load.
   */
  function initExplorerConfigOnLoad() {
    // Lazy-init: explorer-config.js loads options on first panel open,
    // but we pre-fetch here so the first open is snappy.
    if (typeof window.SemPKM.initExplorerConfig === 'function') {
      window.SemPKM.initExplorerConfig();
    }
  }

  // --- Lazy Explorer Section Toggle ---

  /**
   * Toggle an explorer accordion section and trigger first-open lazy loading
   * for collapsed sections using hx-trigger="explorer:open once".
   */
  function toggleExplorerSection(headerEl) {
    if (!headerEl) return;
    var section = headerEl.closest('.explorer-section');
    if (!section) return;
    var isExpanded = section.classList.toggle('expanded');
    headerEl.setAttribute('aria-expanded', isExpanded ? 'true' : 'false');
    if (isExpanded) {
      var lazyBody = section.querySelector('[data-lazy-section]');
      if (lazyBody && lazyBody.dataset.lazyLoaded !== 'true') {
        lazyBody.dataset.lazyLoaded = 'true';
        if (typeof htmx !== 'undefined') {
          htmx.trigger(lazyBody, 'explorer:open');
        } else {
          lazyBody.dispatchEvent(new CustomEvent('explorer:open'));
        }
      }
    }
  }

  // --- Initialization ---

  function init() {
    initSplit();
    initKeyboardShortcuts();
    initTreeToggle();
    initNavTreeTooltips();
    initRightPaneTabs();
    initClientSideValidation();
    initBottomPanel();
    initPanelDragDrop();
    restorePanelPositions();

    // Refresh CANVASES explorer section when a spatial canvas session is saved
    document.addEventListener('sempkm:canvas-saved', function () {
      var canvasesTree = document.getElementById('canvases-tree');
      if (canvasesTree && canvasesTree.dataset.lazyLoaded === 'true' && typeof htmx !== 'undefined') {
        htmx.trigger(document.body, 'canvasesRefreshed');
      }
    });

    // Trigger lazy load for any explorer section that is already expanded on boot
    document.querySelectorAll('.explorer-section.expanded [data-lazy-section]').forEach(function (lazyBody) {
      if (lazyBody.dataset.lazyLoaded !== 'true') {
        lazyBody.dataset.lazyLoaded = 'true';
        if (typeof htmx !== 'undefined') {
          htmx.trigger(lazyBody, 'explorer:open');
        }
      }
    });

    // Capture ?tab= and #hash BEFORE initWorkspaceLayout's replaceState overwrites them
    var _deepLinkTabId = new URLSearchParams(window.location.search).get('tab');
    var _deepLinkHash = window.location.hash;

    // Initialize workspace layout (dockview)
    if (typeof window.SemPKM.initWorkspaceLayout === 'function') {
      window.SemPKM.initWorkspaceLayout();
      // Restore accent bar based on the currently active dockview panel.
      // Accent = focused tab is an object tab; settings/views = off.
      // Must run immediately after initWorkspaceLayout so _dockview is set.
      (function restoreAccentBar() {
        var dv = window.SemPKM._dockview;
        if (!dv || !dv.activePanel) return;
        var panelId = dv.activePanel.id;
        var isObjectTab = panelId && !panelId.startsWith('view:') && !panelId.startsWith('special:');
        setContextualPanelActive(isObjectTab);
      }());

      // --- Deep-link: open tab from ?tab= query parameter ---
      // Uses _deepLinkTabId captured before initWorkspaceLayout, because
      // replaceState inside init overwrites ?tab= with the restored panel.
      (function handleDeepLink() {
        var tabId = _deepLinkTabId;
        if (!tabId) return;

        var dv = window.SemPKM._dockview;
        if (!dv) return;

        // Check if panel already open (restored from layout) — just focus it
        var existing = dv.panels.find(function(p) { return p.id === tabId; });
        if (existing) {
          existing.api.setActive();
          return;
        }

        // Determine tab type from ID format and open accordingly
        if (tabId.startsWith('special:')) {
          var specialName = tabId.substring(8); // after 'special:'
          if (specialName.indexOf('canvas:') === 0) {
            var canvasSessionId = specialName.substring(7);
            if (typeof openCanvasTab === 'function') {
              openCanvasTab(canvasSessionId);
            }
          } else {
            var specialOpeners = {
              'docs': typeof openDocsTab === 'function' ? openDocsTab : null,
              'canvas': typeof openCanvasTab === 'function' ? openCanvasTab : null,
              'vfs': typeof openVfsTab === 'function' ? openVfsTab : null,
              'import': typeof openImportTab === 'function' ? openImportTab : null,
              'rdf-import': typeof openRdfImportTab === 'function' ? openRdfImportTab : null,
              'ontology': typeof openOntologyTab === 'function' ? openOntologyTab : null
            };
            if (specialOpeners[specialName]) {
              specialOpeners[specialName]();
            }
          }
        } else if (tabId.startsWith('view:')) {
          var viewId = tabId.substring(5); // after 'view:'
          openViewTab(viewId, viewId, null);
        } else if (tabId.startsWith('generic-view:')) {
          // generic-view:<renderer>:scope:<scopeQueryId> or generic-view:<renderer>:<timestamp>
          var parts = tabId.substring(13).split(':'); // after 'generic-view:'
          var renderer = parts[0];
          if (parts[1] === 'scope' && parts[2]) {
            openGenericViewTab(renderer, parts[2]);
          } else {
            openGenericViewTab(renderer);
          }
        } else if (tabId.startsWith('dashboard:')) {
          var dashId = tabId.substring(10); // after 'dashboard:'
          openDashboardTab(dashId, dashId);
        } else if (tabId.startsWith('workflow:')) {
          var wfId = tabId.substring(9); // after 'workflow:'
          openWorkflowTab(wfId, wfId);
        } else if (tabId.startsWith('catalog:')) {
          var catPart = tabId.substring(8); // after 'catalog:'
          if (catPart === 'list') {
            openCatalogTab();
          } else {
            openCatalogDetailTab(catPart, catPart);
          }
        } else if (tabId.startsWith('app-page:')) {
          // app-page:<appId>:<pageId>
          var appPageParts = tabId.substring(9).split(':');
          if (appPageParts.length >= 2) {
            openAppPageTab(appPageParts[0], appPageParts.slice(1).join(':'), tabId);
          }
        } else if (tabId.startsWith('app-view:')) {
          // app-view:<appId>:<viewId>
          var appViewParts = tabId.substring(9).split(':');
          if (appViewParts.length >= 2) {
            openAppViewTab(appViewParts[0], appViewParts.slice(1).join(':'), tabId);
          }
        } else {
          // Default: treat as object IRI
          openTab(tabId);
        }
      }());
    }

    // Initialize command palette after workspace layout is ready
    initCommandPalette();

    // --- Handle deep-link hash to auto-open special tabs ---
    // Uses _deepLinkHash captured before initWorkspaceLayout() because
    // initWorkspaceLayout calls history.replaceState(), stripping window.location.hash.
    if ((_deepLinkHash === '#ontology-viewer' || window.location.hash === '#ontology-viewer') && typeof openOntologyTab === 'function') {
      openOntologyTab();
      // Clean hash from URL — preserve search params (e.g. ?tab=)
      if (window.location.hash && history.replaceState) {
        var noHashUrl = window.location.pathname + (window.location.search || '');
        history.replaceState(null, '', noHashUrl);
      }
    }
    if (!window.SemPKM._ontologyHashListenerBound) {
      window.SemPKM._ontologyHashListenerBound = true;
      window.addEventListener('hashchange', function () {
        if (window.location.hash === '#ontology-viewer' && typeof openOntologyTab === 'function') {
          openOntologyTab();
          if (history.replaceState) {
            history.replaceState(null, '', window.location.pathname + (window.location.search || ''));
          }
        }
      });
    }

    // --- Explorer config: composable filter/group/sort system ---
    initExplorerConfigOnLoad();

    // --- Initialize persona system (auto-creates Default persona if none exist) ---
    initPersonas();

    // --- Initialize Holon / Workspace Lens stack & tab pills ---
    _hydrateLensStackFromDom();
    loadLensStack();
    if (window.SemPKM._dockview && !window.SemPKM._lensDockviewBound) {
      window.SemPKM._lensDockviewBound = true;
      var dvLens = window.SemPKM._dockview;
      if (typeof dvLens.onDidAddPanel === 'function') {
        dvLens.onDidAddPanel(function () { setTimeout(syncTabLensPills, 50); });
      }
      if (typeof dvLens.onDidRemovePanel === 'function') {
        dvLens.onDidRemovePanel(function () { setTimeout(syncTabLensPills, 50); });
      }
      if (typeof dvLens.onDidActivePanelChange === 'function') {
        dvLens.onDidActivePanelChange(function () { setTimeout(syncTabLensPills, 50); });
      }
    }

    // Initialize lint dashboard SSE and health badge
    initLintDashboardSSE();
    apiFetch('/api/lint/status', { credentials: 'include', silent: true })
      .then(function (r) { return r.json(); })
      .then(function (data) { updateLintBadge(data); })
      .catch(function () { /* no lint status available yet */ });

    // Fetch and cache icon map for client-side use (graph shapes, tab icons)
    apiFetch('/browser/icons', { credentials: 'include', silent: true })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        window.SemPKM._sempkmIcons = data;  // { tree: {...}, tab: {...}, graph: {...} }
      })
      .catch(function () {
        window.SemPKM._sempkmIcons = { tree: {}, tab: {}, graph: {} };
      });
  }

  // Auto-start tour from ?tour= query param (e.g. linked from /guide page)
  function maybeStartTour() {
    var tour = new URLSearchParams(window.location.search).get('tour');
    if (!tour) return;
    // Remove the param from the URL without reloading
    var url = new URL(window.location.href);
    url.searchParams.delete('tour');
    history.replaceState(null, '', url.pathname + (url.search || ''));
    // Brief delay to let the workspace fully render before the tour overlay
    // Ids: 'welcome', 'create-object', 'demo', or a persona walkthrough
    // ('alice', 'maya:claims', ...) — resolved by tutorials.js.
    setTimeout(function () {
      if (typeof window.SemPKM.startTourById === 'function') {
        window.SemPKM.startTourById(tour);
      }
    }, 600);
  }

  // Command palette entries for the guided tours and persona walkthroughs
  // registered by tutorials.js (window.SemPKM.walkthroughPersonas).
  function _addTutorialPaletteEntries(ninja) {
    if (!ninja || !Array.isArray(ninja.data)) return;
    var entries = [
      { id: 'tour-welcome', title: 'Tutorial: Welcome to SemPKM', tourId: 'welcome' },
      { id: 'tour-create-object', title: 'Tutorial: Creating Your First Object', tourId: 'create-object' }
    ];
    (window.SemPKM.walkthroughPersonas || []).forEach(function (p) {
      entries.push({
        id: 'walkthrough-' + p.id,
        title: 'Walkthrough: A day as ' + p.name + ' (' + p.role + ')',
        tourId: p.id
      });
    });
    var existing = {};
    ninja.data.forEach(function (item) { existing[item.id] = true; });
    var added = entries.filter(function (e) { return !existing[e.id]; }).map(function (e) {
      return {
        id: e.id,
        title: e.title,
        section: 'Help',
        handler: function () {
          ninja.close();
          if (typeof window.SemPKM.startTourById === 'function') {
            window.SemPKM.startTourById(e.tourId);
          }
        }
      };
    });
    if (added.length) ninja.data = ninja.data.concat(added);
  }

  // Wait for DOM ready
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { init(); maybeStartTour(); });
  } else {
    init();
    maybeStartTour();
  }

  // Also reinitialize after htmx swaps (e.g., navigating back to /browser/)
  document.addEventListener('htmx:afterSwap', function (e) {
    if (e.detail.target && e.detail.target.id === 'app-content') {
      var ws = document.getElementById('workspace');
      if (ws) {
        init();
      }
    }

    // Reinitialize Lucide icons only if sidebar.js did not already bind the shared swap listener
    var target = e.detail.target;
    if (!window.SemPKM._lucideSwapListenerBound && target && typeof lucide !== 'undefined' && lucide.createIcons) {
      lucide.createIcons({ root: target });
    }

    // When tree children are loaded, add objects to command palette
    if (target && target.classList && target.classList.contains('tree-children')) {
      var leaves = target.querySelectorAll('.tree-leaf');
      leaves.forEach(function (leaf) {
        var onclick = leaf.getAttribute('onclick');
        if (onclick) {
          // Extract IRI and label from onclick="openTab('iri', 'label')"
          var match = onclick.match(/openTab\('([^']*)',\s*'([^']*)'\)/);
          if (match) {
            addObjectToCommandPalette(match[1], match[2]);
          }
        }
      });
    }
  });

  // --- HX-Trigger event listeners for create/edit flows ---

  // When an object is created via the create form, open it immediately in a tab.
  document.addEventListener('objectCreated', function (e) {
    var detail = e.detail;
    if (detail && detail.iri) {
      var label = detail.label || detail.iri;
      openTab(detail.iri, label, 'edit');
      // Clean up the temporary "New Object" panel now that the real tab is open
      if (_newObjectPanelId) {
        closeTab(_newObjectPanelId);
        _newObjectPanelId = null;
      }
    }
  });

  // When an object is saved via the edit form, mark props clean, refresh read properties, and update labels
  document.addEventListener('objectSaved', function (e) {
    var detail = e.detail;
    if (!detail || !detail.iri) return;
    var iri = detail.iri;
    markClean(iri, 'props');

    // Reload right pane sections with fresh data after save
    if (typeof loadRightPane === 'function') {
      loadRightPane(iri);
    }

    var tabEls = document.querySelectorAll('.object-tab[data-object-iri="' + CSS.escape(iri) + '"]');
    tabEls.forEach(function (tabEl) {
      var safeId = tabEl.dataset.safeId || encodeURIComponent(iri).replace(/%/g, '_');
      if (detail.label) {
        var titleEl = tabEl.querySelector('.object-toolbar-title');
        if (titleEl) titleEl.textContent = detail.label;
        var sheetTitleEl = tabEl.querySelector('.properties-sheet-title');
        if (sheetTitleEl) sheetTitleEl.textContent = detail.label;
      }
      var sheet = tabEl.querySelector('.properties-sheet');
      if (sheet && sheet.dataset.closeOnSave === 'true') {
        delete sheet.dataset.closeOnSave;
        if (!sheet.querySelector('.form-error')) {
          closePropertiesSheet(safeId, iri, { force: true });
          showToast('Properties saved');
        }
      }
      _refreshObjectTabSections(safeId, iri, { props: true });
    });

    if (!detail.label) return;
    var newLabel = detail.label;

    // Update tab label in the _tabMeta sidecar and dockview panel title
    if (window.SemPKM._tabMeta && window.SemPKM._tabMeta[iri]) {
      window.SemPKM._tabMeta[iri].label = newLabel;
    }
    var dv = window.SemPKM._dockview;
    if (dv) {
      var panel = dv.panels.find(function(p) { return p.id === iri; });
      if (panel) {
        panel.api.setTitle(newLabel);
      }
    }
  });

  // --- Event Log: Undo ---

  /**
   * Confirm and submit an undo request for a reversible event.
   * Creates a new compensating event via POST /browser/events/{iri}/undo,
   * then reloads the event log panel to show the new compensating event.
   *
   * @param {string} eventIri - The IRI of the event to undo.
   * @param {HTMLElement} btn - The Undo button element (disabled during request).
   */
  window.SemPKM.sempkmUndoEvent = function(eventIri, btn) {
    showConfirmDialog(
      'Undo event',
      'Undo this event? This will create a new compensating event. Any changes made to the same fields after this event will also be reverted.',
      null,
      function() {
        btn.disabled = true;
        btn.textContent = 'Undoing\u2026';
        apiFetch('/browser/events/' + encodeURIComponent(eventIri) + '/undo', {
          method: 'POST',
          silent: true
        }).then(function() {
          if (typeof window.SemPKM.sempkmRefreshEventLog === 'function') {
            window.SemPKM.sempkmRefreshEventLog();
          } else {
            var target = document.getElementById('panel-event-log') || document.getElementById('event-log-right');
            if (target) {
              htmx.ajax('GET', '/browser/events', {
                target: target,
                swap: 'innerHTML'
              });
            }
          }
          showToast('Event undone');
        }).catch(function(err) {
          var detail = 'Undo failed: network error';
          if (err.body) { try { detail = 'Undo failed: ' + (JSON.parse(err.body).error || err.message); } catch (_) {} }
          showToast(detail, { type: 'error', duration: 4000 });
          btn.disabled = false;
          btn.textContent = 'Undo';
        });
      },
      'Undo'
    );
  };

  // -----------------------------------------------------------------------
  // Phase 55-03: Edge inspector, confirm dialog, edge delete
  // -----------------------------------------------------------------------

  /**
   * Toggle the edge detail panel below a relation item.
   * On first expansion, fetches provenance data from /browser/edge-provenance.
   */
  function toggleEdgeDetail(itemEl) {
    var detail = itemEl.nextElementSibling;
    if (!detail || !detail.classList.contains('relation-detail')) return;

    // Toggle off if already visible
    if (detail.style.display !== 'none') {
      detail.style.display = 'none';
      itemEl.classList.remove('relation-item-expanded');
      return;
    }

    // Show and fetch provenance
    detail.style.display = '';
    itemEl.classList.add('relation-item-expanded');
    detail.innerHTML = '<div class="relation-detail-loading">Loading...</div>';

    var subjectIri = itemEl.getAttribute('data-subject-iri');
    var predicateIri = itemEl.getAttribute('data-predicate-iri');
    var targetIri = itemEl.getAttribute('data-target-iri');
    var source = itemEl.getAttribute('data-source') || 'user';

    var url = '/browser/edge-provenance?' +
      'subject=' + encodeURIComponent(subjectIri) +
      '&predicate=' + encodeURIComponent(predicateIri) +
      '&target=' + encodeURIComponent(targetIri) +
      '&source=' + encodeURIComponent(source);

    apiFetch(url, { credentials: 'same-origin', silent: true })
      .then(function(r) { return r.json(); })
      .then(function(data) {
        var html = '';

        // Predicate QName
        html += '<div class="relation-detail-row">' +
          '<span class="relation-detail-label">Predicate</span>' +
          '<span class="relation-detail-value">' + _escHtml(data.predicate_qname) + '</span>' +
          '</div>';

        // Source
        var sourceText = data.source === 'inferred'
          ? 'Inferred by OWL 2 RL reasoning'
          : 'User-asserted';
        html += '<div class="relation-detail-row">' +
          '<span class="relation-detail-label">Source</span>' +
          '<span class="relation-detail-value">' + sourceText + '</span>' +
          '</div>';

        // Timestamp and author
        if (data.timestamp) {
          var dateStr = new Date(data.timestamp).toLocaleString();
          var byStr = data.performed_by ? ' by ' + _escHtml(data.performed_by) : '';
          html += '<div class="relation-detail-row">' +
            '<span class="relation-detail-label">Created</span>' +
            '<span class="relation-detail-value">' + dateStr + byStr + '</span>' +
            '</div>';
        }

        // Event link
        if (data.event_iri) {
          html += '<div class="relation-detail-row">' +
            '<span class="relation-detail-label">Event</span>' +
            '<span class="relation-detail-value">' +
            '<span class="event-link" data-action="show-event-in-log">' +
            'View in Event Log</span></span>' +
            '</div>';
        }

        // Delete button for user-asserted edges only
        if (data.source !== 'inferred') {
          html += '<div class="relation-detail-row">' +
            '<button class="btn-danger-sm" data-action="delete-edge" ' +
            'data-subject-iri="' + _escAttr(subjectIri) + '" ' +
            'data-predicate-iri="' + _escAttr(predicateIri) + '" ' +
            'data-target-iri="' + _escAttr(targetIri) + '">Delete relationship</button>' +
            '</div>';
        }

        detail.innerHTML = html;

        // Re-init lucide icons in the detail area
        if (typeof lucide !== 'undefined') {
          lucide.createIcons({ nodes: [detail] });
        }
      })
      .catch(function() {
        detail.innerHTML = '<div class="relation-detail-error">Could not load edge provenance</div>';
      });
  }

  /** HTML-escape helper */
  function _escHtml(str) {
    if (!str) return '';
    var div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
  }

  /** Attribute-safe escape (for embedding in onclick strings) */
  function _escAttr(str) {
    if (!str) return '';
    return str.replace(/\\/g, '\\\\').replace(/'/g, "\\'").replace(/"/g, '\\"');
  }

  /**
   * Open the bottom panel to the event log tab.
   * Since the event log doesn't support deep-linking, we just open it to
   * show recent events (relevant event will be near the top).
   */
  function showEventInLog() {
    panelState.open = true;
    panelState.activeTab = 'event-log';
    savePanelState();
    _applyPanelState();
  }

  /**
   * Show a reusable confirmation dialog using the native <dialog> element.
   * @param {string} title - Dialog title
   * @param {string} message - Descriptive message
   * @param {string[]|null} itemList - Optional list of items to display
   * @param {Function} onConfirm - Callback when user confirms
   * @param {string} [confirmText="Delete"] - Text for the confirm button
   */
  function showConfirmDialog(title, message, itemList, onConfirm, confirmText) {
    confirmText = confirmText || 'Delete';

    // Delegate to unified platform <dialog> helper (ui-chrome.js) when present
    if (window.SemPKM && window.SemPKM.ui && typeof window.SemPKM.ui.confirm === 'function' && (!itemList || itemList.length === 0)) {
      var res = window.SemPKM.ui.confirm({
        title: title,
        message: message,
        confirmText: confirmText,
        danger: confirmText.toLowerCase().indexOf('delete') !== -1 || confirmText.toLowerCase().indexOf('discard') !== -1
      });
      if (res && typeof res.then === 'function') {
        res.then(function (confirmed) {
          if (confirmed && typeof onConfirm === 'function') onConfirm();
        });
        return;
      }
    }

    var dialog = document.createElement('dialog');
    dialog.className = 'confirm-dialog sempkm-dialog';

    var html = '<h3 class="confirm-dialog-title sempkm-dialog-header">' + _escHtml(title) + '</h3>';
    html += '<div class="confirm-dialog-body sempkm-dialog-body">';
    html += '<p>' + _escHtml(message) + '</p>';

    if (itemList && itemList.length > 0) {
      html += '<ul class="confirm-dialog-list">';
      for (var i = 0; i < itemList.length; i++) {
        html += '<li>' + _escHtml(itemList[i]) + '</li>';
      }
      html += '</ul>';
    }

    html += '</div>';
    html += '<div class="confirm-dialog-actions sempkm-dialog-actions">';
    html += '<button class="btn-cancel" type="button">Cancel</button>';
    html += '<button class="btn-danger" type="button">' + _escHtml(confirmText) + '</button>';
    html += '</div>';

    dialog.innerHTML = html;
    document.body.appendChild(dialog);

    var cancelBtn = dialog.querySelector('.btn-cancel');
    var confirmBtn = dialog.querySelector('.btn-danger');

    function cleanup() {
      if (dialog.open) dialog.close();
      dialog.remove();
    }

    cancelBtn.addEventListener('click', cleanup);
    confirmBtn.addEventListener('click', function() {
      if (typeof onConfirm === 'function') onConfirm();
      cleanup();
    });
    dialog.addEventListener('cancel', cleanup); // Escape key

    dialog.showModal();
  }

  /**
   * Show a modal input dialog (text field) and invoke a callback with the value.
   * Modeled on showConfirmDialog. Uses the <dialog> element with .confirm-dialog styling.
   * @param {string} title - Dialog heading
   * @param {string} placeholder - Input placeholder text
   * @param {Function} onConfirm - Called with the trimmed input value
   * @param {string} [confirmText="OK"] - Text for the confirm button
   */
  function showInputDialog(title, placeholder, onConfirm, confirmText) {
    confirmText = confirmText || 'OK';

    // Delegate to unified platform <dialog> helper (ui-chrome.js) when present
    if (window.SemPKM && window.SemPKM.ui && typeof window.SemPKM.ui.prompt === 'function') {
      var res = window.SemPKM.ui.prompt({
        title: title,
        placeholder: placeholder,
        confirmText: confirmText
      });
      if (res && typeof res.then === 'function') {
        res.then(function (val) {
          if (val !== null && val !== undefined && String(val).trim() && typeof onConfirm === 'function') {
            onConfirm(String(val).trim());
          }
        });
        return;
      }
    }

    var dialog = document.createElement('dialog');
    dialog.className = 'confirm-dialog sempkm-dialog';

    var html = '<h3 class="confirm-dialog-title sempkm-dialog-header">' + _escHtml(title) + '</h3>';
    html += '<div class="confirm-dialog-body sempkm-dialog-body">';
    html += '<input type="text" class="input-dialog-field" placeholder="' + _escHtml(placeholder) + '" autofocus />';
    html += '</div>';
    html += '<div class="confirm-dialog-actions sempkm-dialog-actions">';
    html += '<button class="btn-cancel" type="button">Cancel</button>';
    html += '<button class="btn-primary" type="button">' + _escHtml(confirmText) + '</button>';
    html += '</div>';

    dialog.innerHTML = html;
    document.body.appendChild(dialog);

    var input = dialog.querySelector('.input-dialog-field');
    var cancelBtn = dialog.querySelector('.btn-cancel');
    var confirmBtn = dialog.querySelector('.btn-primary');

    function cleanup() {
      if (dialog.open) dialog.close();
      dialog.remove();
    }

    function submit() {
      var val = input.value.trim();
      if (!val) {
        showToast('Please enter a name');
        input.focus();
        return;
      }
      if (typeof onConfirm === 'function') onConfirm(val);
      cleanup();
    }

    cancelBtn.addEventListener('click', cleanup);
    confirmBtn.addEventListener('click', submit);
    input.addEventListener('keydown', function(e) {
      if (e.key === 'Enter') { e.preventDefault(); submit(); }
    });
    dialog.addEventListener('cancel', cleanup); // Escape key

    dialog.showModal();
    // Ensure input is focused after showModal (some browsers need this)
    input.focus();
  }

  /**
   * Delete a user-asserted edge with confirmation.
   */
  function deleteEdge(subjectIri, predicateIri, targetIri) {
    showConfirmDialog(
      'Delete relationship',
      'Delete this relationship? This cannot be undone.',
      null,
      function() {
        apiFetch('/browser/edge/delete', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          silent: true,
          credentials: 'same-origin',
          body: JSON.stringify({
            subject: subjectIri,
            predicate: predicateIri,
            target: targetIri,
          }),
        })
        .then(function(r) {
          return r.json();
        })
        .then(function() {
          showToast('Relationship deleted');
          // Reload the relations panel for the current object
          var panel = document.querySelector('.relations-panel');
          if (panel) {
            var objectIri = panel.getAttribute('data-object-iri');
            if (objectIri) {
              refreshRightPaneSection(objectIri, 'relations');
            }
          }
        })
        .catch(function() {
          showToast('Failed to delete relationship');
        });
      }
    );
  }

  /**
   * Link an unlinked body mention to the current target object in one click.
   */
  function linkUnlinkedMention(btnEl) {
    if (!btnEl || btnEl.disabled) return;
    var sourceIri = btnEl.dataset ? (btnEl.dataset.sourceIri || '') : '';
    var targetIri = btnEl.dataset ? (btnEl.dataset.targetIri || '') : '';
    if (!sourceIri || !targetIri) return;

    btnEl.disabled = true;
    apiFetch('/browser/relations/link-mention', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      silent: true,
      body: JSON.stringify({
        source_iri: sourceIri,
        target_iri: targetIri
      })
    })
      .then(function(r) { return r.json(); })
      .then(function(data) {
        showToast('Linked mention to object');
        refreshRightPaneSection(targetIri, 'relations');
        if (data && data.bodyUpdated) {
          if (typeof window.SemPKM.invalidateTooltipCache === 'function') {
            window.SemPKM.invalidateTooltipCache(sourceIri);
          }
          var openTabEl = document.querySelector('.object-tab[data-object-iri="' + CSS.escape(sourceIri) + '"]');
          if (openTabEl && typeof refreshObjectTab === 'function') {
            refreshObjectTab(sourceIri);
          }
        }
      })
      .catch(function() {
        btnEl.disabled = false;
        showToast('Failed to link mention');
      });
  }

  // --- Comment reply form toggle ---
  function toggleReplyForm(btn) {
    var commentItem = btn.closest('.comment-item');
    if (!commentItem) return;
    var replyForm = commentItem.querySelector(':scope > .comment-reply-form');
    if (!replyForm) return;
    var isHidden = replyForm.style.display === 'none' || !replyForm.style.display;
    replyForm.style.display = isHidden ? 'block' : 'none';
    if (isHidden) {
      var textarea = replyForm.querySelector('textarea');
      if (textarea) textarea.focus();
    }
  }

  // --- Dashboard widget activation functions ---
  // Chart.js lazy-loader state (module-level)
  var _chartJsLoaded = false;
  var _chartJsLoading = false;
  var _chartJsCallbacks = [];

  /**
   * Ensures Chart.js is loaded from CDN, then calls the callback.
   * Queues callbacks if a load is already in progress.
   */
  function _ensureChartJs(callback) {
    if (_chartJsLoaded) { callback(); return; }
    _chartJsCallbacks.push(callback);
    if (_chartJsLoading) return;
    _chartJsLoading = true;
    var script = document.createElement('script');
    var chartjsConfig = document.getElementById('chartjs-loader-config');
    script.src = chartjsConfig ? chartjsConfig.getAttribute('data-chartjs-src') : '/js/chartjs.js';
    script.onload = function() {
      _chartJsLoaded = true;
      _chartJsLoading = false;
      var cbs = _chartJsCallbacks.splice(0);
      for (var i = 0; i < cbs.length; i++) { cbs[i](); }
    };
    script.onerror = function() {
      _chartJsLoading = false;
      console.warn('[SemPKM] Chart.js failed to load from CDN:', script.src);
      // Show error in all pending chart blocks
      var pending = document.querySelectorAll('[data-chart-query]:not([data-chart-loaded])');
      for (var i = 0; i < pending.length; i++) {
        pending[i].innerHTML = '<div class="dashboard-block-error-inline">Chart library unavailable</div>';
        pending[i].setAttribute('data-chart-loaded', '1');
      }
      _chartJsCallbacks = [];
    };
    document.head.appendChild(script);
  }

  /**
   * Finds [data-sparql-query] elements within root, executes each query via /api/sparql,
   * and populates stat-card values or sparql-result tables.
   */
  function _executeSparqlWidgets(root) {
    if (!root) return;
    var widgets = root.querySelectorAll
      ? root.querySelectorAll('[data-sparql-query]:not([data-sparql-loaded])')
      : [];
    // Also check if root itself matches
    if (root.matches && root.matches('[data-sparql-query]:not([data-sparql-loaded])')) {
      widgets = Array.prototype.slice.call(widgets);
      widgets.unshift(root);
    }
    for (var i = 0; i < widgets.length; i++) {
      (function(el) {
        el.setAttribute('data-sparql-loaded', '1');
        var query = el.dataset.sparqlQuery;
        if (!query) return;

        apiFetch('/api/sparql', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ query: query }),
          silent: true
        })
        .then(function(resp) {
          return resp.json();
        })
        .then(function(data) {
          var vars = data.head && data.head.vars ? data.head.vars : [];
          var bindings = data.results && data.results.bindings ? data.results.bindings : [];

          // Stat-card scalar mode: populate [data-stat-target] with first result
          var statTarget = el.querySelector('[data-stat-target]');
          if (statTarget) {
            if (bindings.length > 0 && vars.length > 0) {
              statTarget.textContent = bindings[0][vars[0]].value;
            } else {
              statTarget.textContent = '0';
            }
          }

          // KPI Progress mode: compute percentage against target and update bar/thresholds
          if (el.hasAttribute('data-kpi-progress')) {
            var rawVal = (bindings.length > 0 && vars.length > 0 && bindings[0][vars[0]])
              ? Number(bindings[0][vars[0]].value)
              : 0;
            if (isNaN(rawVal)) rawVal = 0;
            var kpiTarget = Number(el.dataset.kpiTarget || '100');
            if (isNaN(kpiTarget) || kpiTarget <= 0) kpiTarget = 100;
            var pct = Math.max(0, Math.min(100, Math.round((rawVal / kpiTarget) * 100)));
            var unitStr = el.dataset.kpiUnit ? (' ' + el.dataset.kpiUnit) : '';
            var valEl = el.querySelector('[data-kpi-value]');
            var pctEl = el.querySelector('[data-kpi-pct]');
            var fillEl = el.querySelector('[data-kpi-fill]');
            var trackEl = el.querySelector('.kpi-progress-track');
            if (valEl) valEl.textContent = String(rawVal) + unitStr;
            if (pctEl) pctEl.textContent = pct + '%';
            if (fillEl) {
              fillEl.style.width = pct + '%';
              if (el.dataset.kpiColor) fillEl.style.backgroundColor = el.dataset.kpiColor;
            }
            if (trackEl) trackEl.setAttribute('aria-valuenow', String(pct));
            var thresholds = {};
            try { thresholds = JSON.parse(el.dataset.kpiThresholds || '{}'); } catch (_) {}
            var okTh = (typeof thresholds.ok === 'number') ? thresholds.ok : 80;
            var warnTh = (typeof thresholds.warn === 'number') ? thresholds.warn : 40;
            el.classList.remove('kpi-status-ok', 'kpi-status-warn', 'kpi-status-crit');
            if (pct >= okTh) el.classList.add('kpi-status-ok');
            else if (pct >= warnTh) el.classList.add('kpi-status-warn');
            else el.classList.add('kpi-status-crit');
          }

          // SPARQL table mode: build <table> in .sparql-table-container
          if (el.hasAttribute('data-sparql-table')) {
            var container = el.querySelector('.sparql-table-container');
            if (container) {
              if (bindings.length === 0) {
                container.innerHTML = '<em class="dashboard-block-error-inline">No results</em>';
              } else {
                var html = '<table class="sparql-result-table"><thead><tr>';
                for (var v = 0; v < vars.length; v++) {
                  html += '<th>' + vars[v] + '</th>';
                }
                html += '</tr></thead><tbody>';
                for (var r = 0; r < bindings.length; r++) {
                  html += '<tr>';
                  for (var c = 0; c < vars.length; c++) {
                    var cell = bindings[r][vars[c]];
                    html += '<td>' + (cell ? cell.value : '') + '</td>';
                  }
                  html += '</tr>';
                }
                html += '</tbody></table>';
                container.innerHTML = html;
              }
            }
          }
        })
        .catch(function(err) {
          console.warn('[SemPKM] SPARQL widget error:', err.message, '| query:', query.substring(0, 120));
          // Show error in the block
          var statTarget = el.querySelector('[data-stat-target]');
          if (statTarget) {
            statTarget.textContent = 'Error';
            statTarget.style.color = 'var(--color-warning, #e5c07b)';
          }
          if (el.hasAttribute('data-kpi-progress')) {
            var kpiValEl = el.querySelector('[data-kpi-value]');
            if (kpiValEl) kpiValEl.textContent = 'Error';
          }
          var container = el.querySelector('.sparql-table-container');
          if (container) {
            container.innerHTML = '<div class="dashboard-block-error-inline">' + err.message + '</div>';
          }
        });
      })(widgets[i]);
    }
  }

  /**
   * Finds [data-chart-query] elements within root, lazy-loads Chart.js,
   * executes SPARQL query, and renders a Chart.js visualization.
   */
  function _initChartBlocks(root) {
    if (!root) return;
    var charts = root.querySelectorAll
      ? root.querySelectorAll('[data-chart-query]:not([data-chart-loaded])')
      : [];
    if (root.matches && root.matches('[data-chart-query]:not([data-chart-loaded])')) {
      charts = Array.prototype.slice.call(charts);
      charts.unshift(root);
    }
    for (var i = 0; i < charts.length; i++) {
      (function(el) {
        el.setAttribute('data-chart-loaded', '1');
        var query = el.dataset.chartQuery;
        var chartType = el.dataset.chartType || 'bar';
        if (!query) return;

        _ensureChartJs(function() {
          apiFetch('/api/sparql', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ query: query }),
            silent: true
          })
          .then(function(resp) {
            return resp.json();
          })
          .then(function(data) {
            var bindings = data.results && data.results.bindings ? data.results.bindings : [];
            var labels = [];
            var values = [];
            for (var r = 0; r < bindings.length; r++) {
              labels.push(bindings[r].label ? bindings[r].label.value : '');
              values.push(bindings[r].value ? Number(bindings[r].value.value) : 0);
            }
            var canvas = el.querySelector('.chart-canvas');
            if (!canvas) return;
            var labelEl = el.querySelector('.chart-label');
            var chartLabel = labelEl ? labelEl.textContent : 'Data';
            new Chart(canvas, {
              type: chartType,
              data: {
                labels: labels,
                datasets: [{
                  data: values,
                  label: chartLabel,
                  backgroundColor: chartType === 'pie'
                    ? ['#61afef', '#c678dd', '#98c379', '#e5c07b', '#e06c75', '#56b6c2', '#d19a66']
                    : 'rgba(97, 175, 239, 0.6)',
                  borderColor: chartType === 'pie' ? '#1e1e1e' : '#61afef',
                  borderWidth: 1
                }]
              },
              options: {
                responsive: true,
                maintainAspectRatio: false,
                plugins: {
                  legend: { display: chartType === 'pie' }
                }
              }
            });
          })
          .catch(function(err) {
            console.warn('[SemPKM] Chart block error:', err.message, '| query:', query.substring(0, 120));
            el.innerHTML = '<div class="dashboard-block-error-inline">' + err.message + '</div>';
          });
        });
      })(charts[i]);
    }
  }

  /**
   * Finds [data-md-block] elements within root, reads raw markdown from
   * <script type="text/plain" class="md-source">, renders via marked.js + DOMPurify.
   */
  function _renderMarkdownBlocks(root) {
    if (!root) return;
    var blocks = root.querySelectorAll
      ? root.querySelectorAll('[data-md-block]:not([data-md-rendered])')
      : [];
    if (root.matches && root.matches('[data-md-block]:not([data-md-rendered])')) {
      blocks = Array.prototype.slice.call(blocks);
      blocks.unshift(root);
    }
    for (var i = 0; i < blocks.length; i++) {
      var el = blocks[i];
      el.setAttribute('data-md-rendered', '1');
      var source = el.querySelector('script.md-source');
      var target = el.querySelector('.md-rendered');
      if (!source || !target) continue;
      var raw = source.textContent || '';
      if (typeof globalThis.marked !== 'undefined') {
        try {
          var html = globalThis.marked.parse(raw);
          if (typeof globalThis.DOMPurify !== 'undefined') {
            html = globalThis.DOMPurify.sanitize(html);
          }
          target.innerHTML = html;
        } catch (e) {
          console.warn('[SemPKM] Markdown render error:', e.message);
          target.textContent = raw; // graceful degradation — show raw content
        }
      } else {
        // No marked.js available — show raw content
        target.textContent = raw;
      }
    }
  }

  // --- htmx afterSettle: re-init Lucide icons + dashboard widgets after htmx content swaps ---
  document.body.addEventListener('htmx:afterSettle', function(e) {
    if (typeof lucide !== 'undefined' && e.detail && e.detail.elt) {
      lucide.createIcons({ root: e.detail.elt });
    }
    if (e.detail && e.detail.elt) {
      _executeSparqlWidgets(e.detail.elt);
      _initChartBlocks(e.detail.elt);
      _renderMarkdownBlocks(e.detail.elt);
    }
  });

  // --- Scope Query Support ---

  function applyScopeQuery(queryId, renderer, selectedType, sourceEl) {
    // Derive source panel ID for cross-view scope propagation
    var sourcePanel = '';
    if (sourceEl) {
      var dvPanel = sourceEl.closest('.dv-panel');
      if (dvPanel) sourcePanel = dvPanel.id || '';
    }

    // Dispatch scope-changed event BEFORE the htmx re-swap so sibling views
    // can react in parallel with the triggering view's own update.
    document.dispatchEvent(new CustomEvent('sempkm:scope-changed', {
      detail: {
        scopeQuery: queryId || '',
        renderer: renderer || '',
        selectedType: selectedType || '',
        sourcePanel: sourcePanel
      }
    }));
    SemPKM.debug('scope', 'propagated: scopeQuery=' + (queryId || '(none)') +
      ' renderer=' + renderer + ' sourcePanel=' + (sourcePanel || '(none)'));

    var url = '/browser/views/generic/' + encodeURIComponent(renderer);
    var params = [];
    if (selectedType) params.push('type=' + encodeURIComponent(selectedType));
    if (queryId) params.push('scope_query=' + encodeURIComponent(queryId));
    var toolbar = sourceEl && typeof sourceEl.closest === 'function' ? sourceEl.closest('.view-toolbar') : null;
    var filterInput = toolbar ? toolbar.querySelector('.view-filter-input') : null;
    if (filterInput && filterInput.value.trim()) {
      params.push('filter=' + encodeURIComponent(filterInput.value.trim()));
    }
    if (params.length) url += '?' + params.join('&');

    var target = (sourceEl && typeof sourceEl.closest === 'function' && sourceEl.closest('.group-editor-area'))
      || document.querySelector('.group-editor-area');
    if (target && typeof htmx !== 'undefined') {
      htmx.ajax('GET', url, { target: target, swap: 'innerHTML' });
    }
  }

  // --- Generic View Tab Support ---

  function openGenericViewTab(renderer, scopeQuery, scopeLabel, selectedType) {
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    var tabKey;
    if (scopeQuery) {
      // Scoped tabs deduplicate by renderer+scope combination
      tabKey = 'generic-view:' + renderer + ':scope:' + scopeQuery;
      var existing = dv.panels.find(function(p) { return p.id === tabKey; });
      if (existing) { existing.api.setActive(); return; }
    } else {
      // Unscoped tabs always open a fresh instance with a unique timestamp ID
      tabKey = 'generic-view:' + renderer + ':' + Date.now();
    }

    var labels = { table: 'Table View', card: 'Cards View', graph: 'Graph View', 'graph-3d': '3D Graph View', kanban: 'Kanban View', calendar: 'Calendar View', map: 'Map View', timeline: 'Timeline View' };
    var baseLabel = labels[renderer] || 'Generic View';
    var label = baseLabel;

    if (scopeLabel) {
      // Scoped tabs show the query name in the tab title
      label = baseLabel + ' — ' + scopeLabel;
    } else if (!scopeQuery) {
      // For unscoped duplicates, count existing tabs of the same renderer to differentiate
      var sameRendererCount = dv.panels.filter(function(p) {
        return p.id.indexOf('generic-view:' + renderer + ':') === 0;
      }).length;
      if (sameRendererCount > 0) {
        label = baseLabel + ' (' + (sameRendererCount + 1) + ')';
      }
    }

    if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
    window.SemPKM._tabMeta[tabKey] = { label: label, dirty: false };

    var resolvedType = selectedType || localStorage.getItem('sempkm_generic_type_' + renderer) || '';

    dv.api.addPanel({
      id: tabKey,
      component: 'special-panel',
      params: {
        specialType: 'generic-view',
        renderer: renderer,
        selectedType: resolvedType,
        scopeQuery: scopeQuery || '',
        isView: false,
        isSpecial: true
      },
      title: label
    });
  }

  // --- Export functions globally for htmx onclick handlers ---
  window.SemPKM.openTab = openTab;
  window.SemPKM.closeTab = closeTab;
  window.SemPKM.switchTab = switchTab;
  window.SemPKM.markDirty = markDirty;
  window.SemPKM.markClean = markClean;
  window.SemPKM.togglePane = togglePane;
  window.SemPKM.showTypePicker = showTypePicker;
  window.SemPKM.refreshNavTree = refreshNavTree;
  window.SemPKM.reloadDefaultNavTree = _reloadDefaultNavTree;
  window.SemPKM.jumpToField = jumpToField;
  window.SemPKM.triggerValidation = triggerValidation;
  window.SemPKM.loadRightPane = loadRightPane;
  window.SemPKM.refreshRightPane = refreshRightPane;
  window.SemPKM.refreshRightPaneSection = refreshRightPaneSection;
  window.SemPKM._resolveActiveLintTargetIri = _resolveActiveLintTargetIri;
  window.SemPKM.showRightPaneEmpty = showRightPaneEmpty;
  window.SemPKM.toggleExplorerSection = toggleExplorerSection;
  window.SemPKM.toggleReplyForm = toggleReplyForm;
  window.SemPKM.openViewTab = openViewTab;
  window.SemPKM.openGenericViewTab = openGenericViewTab;
  window.SemPKM.applyScopeQuery = applyScopeQuery;
  window.SemPKM.openViewMenu = openViewMenu;
  function _slugifyHeading(text, index) {
    var base = String(text || '')
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '');
    return base || ('section-' + index);
  }

  function buildObjectToc(renderedId) {
    var renderedEl = typeof renderedId === 'string'
      ? document.getElementById(renderedId)
      : renderedId;
    if (!renderedEl) return;

    var safeId = '';
    if (renderedEl.id && renderedEl.id.indexOf('md-rendered-') === 0) {
      safeId = renderedEl.id.slice('md-rendered-'.length);
    } else {
      var region = renderedEl.closest ? renderedEl.closest('.object-body-region') : null;
      if (region && region.dataset && region.dataset.safeId) {
        safeId = region.dataset.safeId;
      }
    }

    var tocEl = safeId
      ? document.getElementById('md-toc-' + safeId)
      : (renderedEl.parentElement ? renderedEl.parentElement.querySelector('.object-toc') : null);
    if (!tocEl) return;

    var listEl = tocEl.querySelector('.object-toc-list');
    var countEl = tocEl.querySelector('.object-toc-count');
    if (!listEl) return;

    var headings = renderedEl.querySelectorAll('h1, h2, h3, h4');
    if (!headings || headings.length < 2) {
      listEl.innerHTML = '';
      if (countEl) countEl.textContent = '';
      tocEl.hidden = true;
      return;
    }

    listEl.innerHTML = '';
    var usedSlugs = {};
    for (var i = 0; i < headings.length; i++) {
      var h = headings[i];
      var label = (h.textContent || '').trim();
      if (!label) continue;
      var level = parseInt(h.tagName.charAt(1), 10);
      if (isNaN(level) || level < 1 || level > 4) level = 2;

      var slug = _slugifyHeading(label, i + 1);
      var count = (usedSlugs[slug] || 0) + 1;
      usedSlugs[slug] = count;
      if (count > 1) slug = slug + '-' + count;

      var anchorId = 'toc-' + (safeId || 'doc') + '-' + slug;
      h.id = anchorId;

      var li = document.createElement('li');
      li.className = 'object-toc-item object-toc-item--h' + level;

      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'object-toc-link';
      btn.setAttribute('data-toc-target', anchorId);
      btn.setAttribute('data-toc-level', String(level));
      btn.textContent = label;

      li.appendChild(btn);
      listEl.appendChild(li);
    }

    if (listEl.children.length < 2) {
      listEl.innerHTML = '';
      if (countEl) countEl.textContent = '';
      tocEl.hidden = true;
      return;
    }

    if (countEl) countEl.textContent = String(listEl.children.length);
    tocEl.hidden = false;
    if (typeof lucide !== 'undefined' && typeof lucide.createIcons === 'function') {
      lucide.createIcons({ root: tocEl });
    }
  }

  if (!window.SemPKM._tocClickInit) {
    window.SemPKM._tocClickInit = true;
    document.addEventListener('click', function (e) {
      if (!e.target || typeof e.target.closest !== 'function') return;
      var tocBtn = e.target.closest('.object-toc-link[data-toc-target]');
      if (!tocBtn) return;
      e.preventDefault();
      e.stopPropagation();
      var targetId = tocBtn.getAttribute('data-toc-target');
      if (!targetId) return;
      var headingEl = document.getElementById(targetId);
      if (!headingEl) return;
      var tocEl = tocBtn.closest('.object-toc');
      if (tocEl) {
        tocEl.querySelectorAll('.object-toc-link.is-active').forEach(function (el) {
          el.classList.remove('is-active');
        });
      }
      tocBtn.classList.add('is-active');
      if (typeof headingEl.scrollIntoView === 'function') {
        headingEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    });
  }

  window.SemPKM.buildObjectToc = buildObjectToc;
  window.SemPKM.toggleObjectMode = toggleObjectMode;
  window.SemPKM.enterBodyEdit = enterBodyEdit;
  window.SemPKM.exitBodyEdit = exitBodyEdit;
  window.SemPKM.openPropertiesSheet = openPropertiesSheet;
  window.SemPKM.closePropertiesSheet = closePropertiesSheet;
  window.SemPKM.togglePropertiesSheet = togglePropertiesSheet;
  window.SemPKM.savePropertiesSheet = savePropertiesSheet;
  window.SemPKM.openHistorySheet = openHistorySheet;
  window.SemPKM.closeHistorySheet = closeHistorySheet;
  window.SemPKM.toggleHistorySheet = toggleHistorySheet;
  window.SemPKM.loadObjectHistory = loadObjectHistory;
  window.SemPKM.restoreObjectHistoryEvent = restoreObjectHistoryEvent;
  window.SemPKM.saveBodyTemplateOverride = saveBodyTemplateOverride;
  window.SemPKM.resetBodyTemplateOverride = resetBodyTemplateOverride;
  window.SemPKM.saveCurrentObject = saveCurrentObject;
  window.SemPKM.refreshObjectTab = refreshObjectTab;
  // After an edit made outside the properties form, so the form does not save old values back.
  window.SemPKM.refreshObjectProperties = function (iri) {
    document.querySelectorAll('.object-tab[data-object-iri="' + CSS.escape(iri) + '"]').forEach(function (tabEl) {
      _refreshObjectTabSections(tabEl.dataset.safeId || encodeURIComponent(iri).replace(/%/g, '_'), iri, { props: true, form: true });
    });
  };
  window.SemPKM.toggleBottomPanel = toggleBottomPanel;
  window.SemPKM.maximizeBottomPanel = maximizeBottomPanel;
  window.SemPKM.movePanel = movePanel;
  window.SemPKM.showToast = showToast;
  window.SemPKM.showCreateFormForType = showCreateFormForType;
  window.SemPKM.handleTreeLeafClick = handleTreeLeafClick;
  window.SemPKM.clearSelection = clearSelection;
  window.SemPKM.getSelectedIris = function() {
    return Array.from(selectedIris).map(function(iri) {
      var leafEl = document.querySelector('.tree-leaf[data-iri="' + CSS.escape(iri) + '"]');
      var label = leafEl ? (leafEl.querySelector('.tree-leaf-label')?.textContent || 'Resource') : 'Resource';
      return { iri: iri, label: label };
    });
  };
  window.SemPKM.bulkDeleteSelected = bulkDeleteSelected;
  window.SemPKM.deleteObject = deleteObject;
  window.SemPKM.toggleEdgeDetail = toggleEdgeDetail;
  window.SemPKM.showEventInLog = showEventInLog;
  window.SemPKM.showConfirmDialog = showConfirmDialog;
  window.SemPKM.showInputDialog = showInputDialog;
  window.SemPKM.deleteEdge = deleteEdge;
  window.SemPKM.linkUnlinkedMention = linkUnlinkedMention;

  // --- Persona functions (exposed for sidebar template onclick handlers) ---
  window.SemPKM.switchPersona = switchPersona;
  window.SemPKM.saveCurrentPersonaState = saveCurrentPersonaState;
  window.SemPKM.createNewPersona = createNewPersona;

  // -----------------------------------------------------------------------
  // Favorites: star toggle
  // -----------------------------------------------------------------------

  /**
   * Toggle the favorite (star) state for an object IRI.
   * POSTs to /browser/favorites/toggle, updates ALL star buttons for this IRI
   * across open tabs, and triggers favoritesRefreshed so the FAVORITES section
   * refreshes via htmx.
   */
  function toggleFavorite(iri) {
    var formData = new FormData();
    formData.append('object_iri', iri);

    apiFetch('/browser/favorites/toggle', {
      method: 'POST',
      body: formData,
      credentials: 'same-origin',
      silent: true
    })
    .then(function(resp) {
      // Determine new state from response — the server returns HTML with
      // class "is-favorited" when the object is now favorited.
      return resp.text().then(function(html) {
        var isFavorited = html.indexOf('is-favorited') !== -1;

        // Update ALL star buttons matching this IRI (multiple tabs may have the same object)
        document.querySelectorAll('.star-btn[data-iri="' + iri + '"]').forEach(function(btn) {
          if (isFavorited) {
            btn.classList.add('is-favorited');
            btn.title = 'Remove from favorites';
            btn.setAttribute('aria-label', 'Remove from favorites');
          } else {
            btn.classList.remove('is-favorited');
            btn.title = 'Add to favorites';
            btn.setAttribute('aria-label', 'Add to favorites');
          }
          if (typeof lucide !== 'undefined' && lucide.createIcons) {
            lucide.createIcons({ root: btn });
          }
        });

        // Dispatch favoritesRefreshed so htmx refreshes the FAVORITES section
        if (typeof htmx !== 'undefined') {
          htmx.trigger(document.body, 'favoritesRefreshed');
        }
      });
    })
    .catch(function(err) {
      console.error('toggleFavorite: fetch failed', err);
    });
  }
  window.SemPKM.toggleFavorite = toggleFavorite;

  // Backward-compat shim — callers can still pass (name, 'left'/'right')
  window.SemPKM.swapPanel = function(panelName, zone) { movePanel(panelName, null, null, zone); };

  // -----------------------------------------------------------------------
  // Phase 28: Object-contextual panel indicator (POLSH-03)
  // -----------------------------------------------------------------------

  /**
   * Toggle the contextual-panel-active class on all [data-panel-name] panels.
   * Called when an object tab is activated (isActive=true) or when all tabs
   * are closed (isActive=false).
   */
  function setContextualPanelActive(isActive) {
    document.querySelectorAll('[data-panel-name]').forEach(function(panel) {
      if (isActive) {
        panel.classList.add('contextual-panel-active');
      } else {
        panel.classList.remove('contextual-panel-active');
      }
    });
    if (isActive) {
      _setRightPaneIdleState(false);
    } else {
      showRightPaneEmpty();
    }
  }

  // Listen for tab lifecycle events dispatched by workspace-layout.js
  document.addEventListener('sempkm:tab-activated', function(e) {
    // Dismiss transient object-read popovers when switching tabs
    if (window.SemPKM && typeof window.SemPKM.dismissReadPopovers === 'function') {
      window.SemPKM.dismissReadPopovers();
    }
    // Accent bar tracks the FOCUSED tab: on for object tabs, off for settings/views.
    // Panels are contextual — they only make sense when an object is focused.
    setContextualPanelActive(!!(e.detail && e.detail.isObjectTab));
  });

  document.addEventListener('sempkm:tabs-empty', function() {
    if (window.SemPKM && typeof window.SemPKM.dismissReadPopovers === 'function') {
      window.SemPKM.dismissReadPopovers();
    }
    setContextualPanelActive(false);
  });

  // --- Holon Lens & Object-Tab View Picker ---

  function getActiveLens() {
    if (!_lensStack || _lensStack.length === 0) return '';
    return _lensStack[_lensStack.length - 1].iri || '';
  }

  function renderLensBar() {
    var bar = document.getElementById('workspace-lens-bar');
    if (!bar) return;
    if (!_lensStack || _lensStack.length === 0) {
      bar.hidden = true;
      return;
    }
    var nav = bar.querySelector('.lens-breadcrumbs');
    if (nav) {
      nav.innerHTML = '';
      var homeBtn = document.createElement('button');
      homeBtn.type = 'button';
      homeBtn.className = 'lens-crumb lens-crumb-home';
      homeBtn.setAttribute('data-action', 'lens-home');
      homeBtn.title = 'Return to unfiltered workspace';
      homeBtn.textContent = 'Home';
      nav.appendChild(homeBtn);

      _lensStack.forEach(function (crumb, idx) {
        var sep = document.createElement('span');
        sep.className = 'lens-sep';
        sep.setAttribute('aria-hidden', 'true');
        sep.innerHTML = '&rsaquo;';
        nav.appendChild(sep);

        if (idx === _lensStack.length - 1) {
          var activeSpan = document.createElement('span');
          activeSpan.className = 'lens-crumb lens-crumb-active';
          activeSpan.setAttribute('data-iri', crumb.iri);
          activeSpan.textContent = crumb.label || crumb.iri;
          nav.appendChild(activeSpan);
        } else {
          var btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'lens-crumb';
          btn.setAttribute('data-action', 'lens-pop-to');
          btn.setAttribute('data-index', String(idx + 1));
          btn.textContent = crumb.label || crumb.iri;
          nav.appendChild(btn);
        }
      });
    }
    bar.hidden = false;
    if (typeof lucide !== 'undefined' && lucide.createIcons) {
      lucide.createIcons({ root: bar });
    }
  }

  function _isObjectPanel(panel) {
    if (!panel || !panel.id) return false;
    var id = panel.id;
    return (
      id.indexOf('view:') !== 0 &&
      id.indexOf('special:') !== 0 &&
      id.indexOf('dashboard:') !== 0 &&
      id.indexOf('workflow:') !== 0 &&
      id.indexOf('catalog:') !== 0 &&
      id.indexOf('app-page:') !== 0 &&
      id.indexOf('app-view:') !== 0 &&
      id.indexOf('generic-view:') !== 0 &&
      id.indexOf('__new-object-') !== 0
    );
  }

  function syncTabLensPills() {
    var dv = window.SemPKM._dockview;
    if (!dv || !Array.isArray(dv.panels)) return;
    var hasActiveLens = _lensStack && _lensStack.length > 0 && _lensClosureSet !== null;

    dv.panels.forEach(function (panel) {
      var tabObj = panel && panel.view && panel.view.tab;
      var rawEl = tabObj && tabObj.element;
      if (!rawEl) return;
      var tabEl = rawEl.classList && rawEl.classList.contains('dv-default-tab')
        ? rawEl
        : (rawEl.querySelector ? rawEl.querySelector('.dv-default-tab') : null);
      if (!tabEl) tabEl = rawEl;

      var existingPill = tabEl.querySelector('.tab-outside-lens-pill');
      var outside = hasActiveLens && _isObjectPanel(panel) && !_lensClosureSet.has(panel.id);

      if (outside) {
        tabEl.classList.add('tab-outside-lens');
        if (!existingPill) {
          var pill = document.createElement('span');
          pill.className = 'tab-outside-lens-pill';
          pill.title = 'Outside active workspace lens';
          pill.textContent = 'Outside lens';
          var actionEl = tabEl.querySelector('.dv-default-tab-action');
          if (actionEl && actionEl.parentNode === tabEl) {
            tabEl.insertBefore(pill, actionEl);
          } else {
            tabEl.appendChild(pill);
          }
        }
      } else {
        tabEl.classList.remove('tab-outside-lens');
        if (existingPill) existingPill.remove();
      }
    });
  }

  function refreshLensClosure() {
    var activeLens = getActiveLens();
    if (!activeLens) {
      _lensClosureSet = null;
      syncTabLensPills();
      return Promise.resolve();
    }
    return apiFetch('/browser/lens/closure?lens=' + encodeURIComponent(activeLens), {
      credentials: 'same-origin',
      silent: true
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var iris = Array.isArray(data && data.iris) ? data.iris : [];
        _lensClosureSet = new Set(iris);
        syncTabLensPills();
      })
      .catch(function () {
        _lensClosureSet = null;
        syncTabLensPills();
      });
  }

  function _applyLensResponse(data, shouldRefreshTree) {
    _lensStack = Array.isArray(data && data.stack) ? data.stack : [];
    renderLensBar();
    if (shouldRefreshTree) {
      refreshNavTree();
    }
    return refreshLensClosure();
  }

  function _hydrateLensStackFromDom() {
    if (_lensStack && _lensStack.length > 0) return;
    var bar = document.getElementById('workspace-lens-bar');
    if (!bar || bar.hidden) return;
    var hydrated = [];
    bar.querySelectorAll('.lens-crumb[data-iri]').forEach(function (el) {
      var iri = el.getAttribute('data-iri') || '';
      if (iri) {
        hydrated.push({ iri: iri, label: (el.textContent || '').trim() || iri });
      }
    });
    if (hydrated.length > 0) {
      _lensStack = hydrated;
    }
  }

  function loadLensStack() {
    return apiFetch('/browser/lens', { credentials: 'same-origin', silent: true })
      .then(function (r) { return r.ok ? r.json() : { stack: [] }; })
      .then(function (data) {
        return _applyLensResponse(data, false);
      })
      .catch(function () {
        _lensStack = [];
        renderLensBar();
      });
  }

  function enterLens(iri, label) {
    if (!iri) return Promise.resolve();
    return apiFetch('/browser/lens', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ iri: iri, label: label || '' }),
      silent: true
    })
      .then(function (r) {
        if (!r.ok) throw new Error('Failed to enter lens');
        return r.json();
      })
      .then(function (data) {
        return _applyLensResponse(data, true);
      })
      .catch(function (err) {
        console.warn('SemPKM: enterLens failed:', err && err.message ? err.message : err);
      });
  }

  function popLens() {
    return apiFetch('/browser/lens', {
      method: 'DELETE',
      credentials: 'same-origin',
      silent: true
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        return _applyLensResponse(data, true);
      })
      .catch(function () {});
  }

  function popLensTo(keepCount) {
    var url = (!keepCount || keepCount <= 0)
      ? '/browser/lens?all=1'
      : '/browser/lens?keep=' + encodeURIComponent(String(keepCount));
    return apiFetch(url, {
      method: 'DELETE',
      credentials: 'same-origin',
      silent: true
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        return _applyLensResponse(data, true);
      })
      .catch(function () {});
  }

  function exitLens() {
    return popLensTo(0);
  }

  function switchObjectView(selectEl) {
    if (!selectEl) return;
    var safeId = selectEl.dataset.safeId || '';
    var tab = selectEl.closest('.object-tab');
    var surface = (tab && tab.querySelector('.object-surface')) || document.getElementById('object-surface-' + safeId);
    var lensView = (tab && tab.querySelector('.object-lens-view')) || document.getElementById('object-lens-view-' + safeId);
    if (!surface || !lensView) return;

    var url = selectEl.value || '';
    if (!url) {
      lensView.hidden = true;
      lensView.innerHTML = '';
      surface.hidden = false;
      return;
    }

    var activeLens = getActiveLens();
    if (activeLens && url.indexOf('lens=') === -1) {
      url += (url.indexOf('?') === -1 ? '?' : '&') + 'lens=' + encodeURIComponent(activeLens);
    }

    surface.hidden = true;
    lensView.hidden = false;
    lensView.innerHTML = '<div class="editor-empty"><p>Loading view...</p></div>';
    if (typeof htmx !== 'undefined') {
      htmx.ajax('GET', url, { target: lensView, swap: 'innerHTML' }).catch(function () {
        lensView.innerHTML = '<div class="editor-empty"><p>Failed to load view.</p></div>';
      });
    }
  }

  window.SemPKM.getActiveLens = getActiveLens;
  window.SemPKM.loadLensStack = loadLensStack;
  window.SemPKM.enterLens = enterLens;
  window.SemPKM.popLens = popLens;
  window.SemPKM.popLensTo = popLensTo;
  window.SemPKM.exitLens = exitLens;
  window.SemPKM.switchObjectView = switchObjectView;

  window.SemPKM.setContextualPanelActive = setContextualPanelActive;

})();

// =========================================================================
// Mount Management (VFS Settings) — Phase 56-03
// =========================================================================
(function() {
  'use strict';

  // Cache for loaded mounts (used by mountEdit to avoid refetch)
  var _mountsCache = [];
  var _chainLevelCount = 0;  // Number of additional chain levels (beyond the first strategy select)

  /**
   * Initialize the mount form: populate dropdowns and load existing mounts.
   * Called when the VFS settings section is loaded.
   */
  function initMountForm() {
    var section = document.getElementById('vfs-mount-section');
    if (!section) return;

    // Auto-populate path from name on blur
    var nameInput = document.getElementById('mount-name');
    var pathInput = document.getElementById('mount-path');
    if (nameInput && pathInput) {
      nameInput.addEventListener('blur', function() {
        if (pathInput.value.trim() === '' && nameInput.value.trim() !== '') {
          pathInput.value = slugify(nameInput.value);
        }
      });
    }

    // Load properties for strategy-specific dropdowns
    apiFetch('/api/vfs/mounts/properties', { silent: true })
      .then(function(r) { return r.json(); })
      .catch(function() { return { properties: [] }; })
      .then(function(data) {
        var props = data.properties || [];
        populatePropertySelect('mount-group-property', props);
        populatePropertySelect('mount-date-property', props);
      })
      .catch(function() {
        // Properties endpoint unavailable — leave default "Loading..." options
      });

    // Load saved queries for scope dropdown
    apiFetch('/api/sparql/saved?include_shared=true', { silent: true })
      .then(function(r) { return r.json(); })
      .catch(function() { return {}; })
      .then(function(data) {
        var scopeSelect = document.getElementById('mount-scope');
        if (!scopeSelect) return;
        // Keep existing "All objects" option, clear dynamically added ones
        while (scopeSelect.options.length > 1) {
          scopeSelect.remove(1);
        }

        // Helper: add an optgroup with query options
        function addOptgroup(label, queries, valuePrefix) {
          if (!queries || queries.length === 0) return;
          var group = document.createElement('optgroup');
          group.label = label;
          queries.forEach(function(q) {
            var opt = document.createElement('option');
            // Model queries use full IRI; user queries use query:{uuid}
            opt.value = valuePrefix ? valuePrefix + q.id : 'query:' + q.id;
            var text = q.name || q.query_name || q.id;
            if (q.source) text += ' [' + q.source + ']';
            opt.textContent = text;
            group.appendChild(opt);
          });
          scopeSelect.appendChild(group);
        }

        // Add grouped queries
        addOptgroup('My Queries', data.my_queries, 'query:');
        addOptgroup('Model Queries', data.model_queries, 'query:');
        addOptgroup('Shared With Me', data.shared_with_me, 'query:');

        // Add "Custom SPARQL..." option
        var customOpt = document.createElement('option');
        customOpt.value = 'custom';
        customOpt.textContent = 'Custom SPARQL...';
        scopeSelect.appendChild(customOpt);
      })
      .catch(function() {
        // Saved queries endpoint unavailable — leave "All objects" only
      });

    // Load available types for type filter checkboxes
    apiFetch('/browser/views/type-pills', { silent: true })
      .then(function(r) { return r.json(); })
      .catch(function() { return { types: [] }; })
      .then(function(data) {
        var container = document.getElementById('mount-type-filter');
        if (!container) return;
        var types = data.types || [];
        if (types.length === 0) {
          container.innerHTML = '<span class="mount-type-filter-loading">No types available</span>';
          return;
        }
        container.innerHTML = '';
        types.forEach(function(t) {
          var label = document.createElement('label');
          var cb = document.createElement('input');
          cb.type = 'checkbox';
          cb.name = 'mount-type-filter-cb';
          cb.value = t.iri;
          label.appendChild(cb);
          label.appendChild(document.createTextNode(t.label));
          container.appendChild(label);
        });
      })
      .catch(function() {
        var container = document.getElementById('mount-type-filter');
        if (container) {
          container.innerHTML = '<span class="mount-type-filter-loading">Could not load types</span>';
        }
      });

    // Load existing mounts
    loadMountList();

    // Initialize chain button visibility for default strategy
    updateAddChainButton();
  }

  /**
   * Populate a <select> element with property options.
   */
  function populatePropertySelect(selectId, properties) {
    var sel = document.getElementById(selectId);
    if (!sel) return;
    sel.innerHTML = '';
    var emptyOpt = document.createElement('option');
    emptyOpt.value = '';
    emptyOpt.textContent = '-- Select property --';
    sel.appendChild(emptyOpt);
    properties.forEach(function(prop) {
      var opt = document.createElement('option');
      opt.value = prop.iri;
      var label = prop.name;
      if (prop.types && prop.types.length > 0) {
        label += ' (' + prop.types.join(', ') + ')';
      }
      opt.textContent = label;
      sel.appendChild(opt);
    });
  }

  /**
   * Generate a URL-safe slug from a name string.
   */
  function slugify(text) {
    return text
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .substring(0, 64);
  }

  /**
   * Show/hide strategy-specific form fields based on selected strategy.
   * Scans ALL chain levels — if ANY level needs a field, it stays visible.
   */
  function mountStrategyChanged(strategy) {
    // Collect all active strategies (first select + chain levels)
    var allStrategies = [strategy];
    var chainRows = document.querySelectorAll('#strategy-chain-container .chain-level-row select');
    chainRows.forEach(function(sel) { allStrategies.push(sel.value); });

    // Hide all strategy-specific fields first
    var fields = document.querySelectorAll('#mount-strategy-fields .mount-form-row');
    fields.forEach(function(el) { el.style.display = 'none'; });

    // Show relevant fields if ANY strategy needs them
    var needsTag = allStrategies.some(function(s) { return s === 'by-tag'; });
    var needsProp = allStrategies.some(function(s) { return s === 'by-property'; });
    var needsDate = allStrategies.some(function(s) { return s === 'by-date'; });

    if (needsTag || needsProp) {
      document.querySelectorAll('.mount-field-by-tag, .mount-field-by-property').forEach(function(el) {
        el.style.display = '';
      });
    }
    if (needsDate) {
      document.querySelectorAll('.mount-field-by-date').forEach(function(el) {
        el.style.display = '';
      });
    }

    // Hide "+Add level" button when first strategy is flat
    updateAddChainButton();
  }

  /**
   * Handle scope dropdown changes — show/hide custom SPARQL textarea.
   */
  function mountScopeChanged(value) {
    var sparqlRow = document.getElementById('mount-sparql-row');
    if (sparqlRow) {
      sparqlRow.style.display = value === 'custom' ? '' : 'none';
    }
  }

  /**
   * Show an error message in the mount form area.
   */
  function showMountError(msg) {
    var el = document.getElementById('mount-form-error');
    if (el) {
      el.textContent = msg;
    }
  }

  /**
   * Clear the mount form error message.
   */
  function clearMountError() {
    var el = document.getElementById('mount-form-error');
    if (el) el.textContent = '';
  }

  /**
   * Update the "+Add level" button visibility.
   * Hidden when: first strategy is flat, or already at max 3 levels total.
   */
  function updateAddChainButton() {
    var btn = document.getElementById('add-chain-level-btn');
    if (!btn) return;
    var firstStrategy = document.getElementById('mount-strategy').value;
    var maxReached = (_chainLevelCount + 1) >= 3;  // +1 for the first select
    btn.style.display = (firstStrategy === 'flat' || maxReached) ? 'none' : '';
  }

  /**
   * Add a new chain level select to the chain container.
   * Returns the created select element (useful for populating a value).
   */
  function addChainLevel(strategyValue) {
    if ((_chainLevelCount + 1) >= 3) return null;  // Max 3 total levels

    _chainLevelCount++;
    var idx = _chainLevelCount;

    var row = document.createElement('div');
    row.className = 'chain-level-row';
    row.setAttribute('data-chain-index', idx);

    var sel = document.createElement('select');
    sel.id = 'chain-strategy-' + idx;
    sel.className = 'settings-select';
    sel.innerHTML =
      '<option value="by-type">By Type</option>' +
      '<option value="by-date">By Date</option>' +
      '<option value="by-tag">By Tag</option>' +
      '<option value="by-property">By Property</option>';
    // No "flat" option — flat can't be part of a chain
    sel.addEventListener('change', function() {
      // Re-evaluate strategy-specific fields when any level changes
      mountStrategyChanged(document.getElementById('mount-strategy').value);
    });

    if (strategyValue) {
      sel.value = strategyValue;
    }

    var removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'chain-level-remove';
    removeBtn.title = 'Remove this level';
    removeBtn.textContent = '×';
    removeBtn.addEventListener('click', function() {
      removeChainLevel(row);
    });

    row.appendChild(sel);
    row.appendChild(removeBtn);

    var container = document.getElementById('strategy-chain-container');
    if (container) container.appendChild(row);

    updateAddChainButton();
    // Re-evaluate strategy fields for the new level
    mountStrategyChanged(document.getElementById('mount-strategy').value);
    return sel;
  }

  /**
   * Remove a chain level row and reindex remaining rows.
   */
  function removeChainLevel(rowOrIndex) {
    var row;
    if (typeof rowOrIndex === 'number' || typeof rowOrIndex === 'string') {
      row = document.querySelector('.chain-level-row[data-chain-index="' + rowOrIndex + '"]');
    } else {
      row = rowOrIndex;
    }
    if (!row) return;
    row.remove();
    _chainLevelCount--;

    // Reindex remaining rows
    var rows = document.querySelectorAll('#strategy-chain-container .chain-level-row');
    rows.forEach(function(r, i) {
      r.setAttribute('data-chain-index', i + 1);
      var sel = r.querySelector('select');
      if (sel) sel.id = 'chain-strategy-' + (i + 1);
    });

    updateAddChainButton();
    // Re-evaluate strategy fields after removal
    mountStrategyChanged(document.getElementById('mount-strategy').value);
  }

  /**
   * Apply a chain preset by setting the first strategy and adding chain levels.
   * @param {string[]} strategies - Array of strategy names, e.g. ["by-tag", "by-date"]
   */
  function applyChainPreset(strategies) {
    if (!strategies || strategies.length < 2) return;

    // Clear existing chain levels
    clearChainLevels();

    // Set first strategy
    var firstSel = document.getElementById('mount-strategy');
    if (firstSel) firstSel.value = strategies[0];

    // Add remaining strategies as chain levels
    for (var i = 1; i < strategies.length && i < 3; i++) {
      addChainLevel(strategies[i]);
    }
  }

  /**
   * Remove all chain level rows and reset counter.
   */
  function clearChainLevels() {
    var container = document.getElementById('strategy-chain-container');
    if (container) container.innerHTML = '';
    _chainLevelCount = 0;
    updateAddChainButton();
  }

  /**
   * Collect form field values into an object for API calls.
   */
  function collectFormData() {
    var strategy = document.getElementById('mount-strategy').value;
    var scopeSelect = document.getElementById('mount-scope');
    var scopeVal = scopeSelect ? scopeSelect.value : 'all';

    // Check for chain levels
    var chainSelects = document.querySelectorAll('#strategy-chain-container .chain-level-row select');
    var strategyValue;
    if (chainSelects.length > 0) {
      // Chain: send as array
      strategyValue = [strategy];
      chainSelects.forEach(function(sel) {
        strategyValue.push(sel.value);
      });
    } else {
      // Single strategy: send as string (backward compat)
      strategyValue = strategy;
    }

    var data = {
      name: document.getElementById('mount-name').value.trim(),
      path: document.getElementById('mount-path').value.trim(),
      strategy: strategyValue,
      visibility: document.getElementById('mount-visibility').value
    };

    // Filename template
    var templateInput = document.getElementById('mount-filename-template');
    if (templateInput && templateInput.value.trim()) {
      data.filename_template = templateInput.value.trim();
    }

    // Strategy-specific fields — check all strategies in the chain
    var allStrategies = Array.isArray(strategyValue) ? strategyValue : [strategyValue];
    var needsGroupProp = allStrategies.some(function(s) { return s === 'by-tag' || s === 'by-property'; });
    var needsDateProp = allStrategies.some(function(s) { return s === 'by-date'; });

    if (needsGroupProp) {
      var groupProp = document.getElementById('mount-group-property');
      if (groupProp && groupProp.value) {
        data.group_by_property = groupProp.value;
      }
    }
    if (needsDateProp) {
      var dateProp = document.getElementById('mount-date-property');
      if (dateProp && dateProp.value) {
        data.date_property = dateProp.value;
      }
    }

    // Scope handling
    if (scopeVal === 'all') {
      // No scope filter
    } else if (scopeVal === 'custom') {
      var sparqlEl = document.getElementById('mount-sparql');
      if (sparqlEl && sparqlEl.value.trim()) {
        data.sparql_scope = sparqlEl.value.trim();
      }
    } else if (scopeVal.startsWith('query:')) {
      data.scope_query = 'urn:sempkm:query:' + scopeVal.replace('query:', '');
    }

    // Type filter — collect checked type IRIs
    var typeCheckboxes = document.querySelectorAll('input[name="mount-type-filter-cb"]:checked');
    if (typeCheckboxes.length > 0) {
      data.type_filter = [];
      typeCheckboxes.forEach(function(cb) {
        data.type_filter.push(cb.value);
      });
    }

    return data;
  }

  /**
   * Submit mount form — create or update a mount definition.
   */
  function mountSubmitForm(event) {
    event.preventDefault();
    clearMountError();

    var data = collectFormData();
    var editId = document.getElementById('mount-edit-id').value;
    var isEdit = editId && editId.length > 0;

    var url = isEdit ? '/api/vfs/mounts/' + editId : '/api/vfs/mounts';
    var method = isEdit ? 'PUT' : 'POST';

    apiFetch(url, {
      method: method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
      silent: true
    })
      .then(function(r) {
        return r.json();
      })
      .then(function() {
        // Success — clear form and reload list
        resetMountForm();
        loadMountList();
      })
      .catch(function(err) {
        showMountError(err.message || 'Failed to save mount');
      });

    return false;
  }

  /**
   * Preview the directory structure for the current form values.
   */
  function mountPreview() {
    clearMountError();

    var data = collectFormData();
    var previewEl = document.getElementById('mount-preview');
    var treeEl = document.getElementById('mount-preview-tree');
    if (!previewEl || !treeEl) return;

    treeEl.innerHTML = 'Loading preview...';
    previewEl.style.display = '';

    apiFetch('/api/vfs/mounts/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
      silent: true
    })
      .then(function(r) {
        return r.json();
      })
      .then(function(result) {
        renderPreviewTree(treeEl, result.directories || []);
      })
      .catch(function(err) {
        treeEl.innerHTML = '<span style="color:var(--color-danger)">' +
          escapeHtml(err.message || 'Preview failed') + '</span>';
      });
  }

  /**
   * Render a directory tree structure in the preview area.
   */
  function renderPreviewTree(container, directories) {
    if (!directories || directories.length === 0) {
      container.innerHTML = '<span class="mount-list-empty">No directories to preview</span>';
      return;
    }
    var html = '';
    directories.forEach(function(dir) {
      html += renderPreviewDir(dir, 0);
    });
    container.innerHTML = html;
  }

  /**
   * Recursively render a single directory entry.
   */
  function renderPreviewDir(dir, depth) {
    var indent = depth * 16;
    var html = '<div class="mount-preview-folder" style="padding-left:' + indent + 'px">';
    html += escapeHtml(dir.name);
    if (typeof dir.file_count === 'number') {
      html += ' <span class="mount-preview-count">(' + dir.file_count + ' files)</span>';
    }
    html += '</div>';
    if (dir.children && dir.children.length > 0) {
      dir.children.forEach(function(child) {
        html += renderPreviewDir(child, depth + 1);
      });
    }
    return html;
  }

  /**
   * Load and render the list of existing mounts.
   */
  function loadMountList() {
    apiFetch('/api/vfs/mounts', { silent: true })
      .then(function(r) { return r.json(); })
      .catch(function() { return []; })
      .then(function(mounts) {
        _mountsCache = mounts;
        renderMountList(mounts);
      })
      .catch(function() {
        renderMountList([]);
      });
  }

  /**
   * Render the list of active mounts in the DOM.
   */
  function renderMountList(mounts) {
    var container = document.getElementById('mount-list-items');
    if (!container) return;

    if (!mounts || mounts.length === 0) {
      container.innerHTML = '<p class="mount-list-empty">No mounts configured.</p>';
      return;
    }

    // Separate model (read-only) mounts from custom (editable) mounts
    var modelMounts = mounts.filter(function(m) { return m.source === 'model'; });
    var customMounts = mounts.filter(function(m) { return m.source !== 'model'; });

    var html = '';

    // Model mounts (read-only)
    if (modelMounts.length > 0) {
      html += '<div class="mount-list-group">';
      html += '<span class="mount-list-group-label">Mental Models</span>';
      modelMounts.forEach(function(m) {
        html += '<div class="mount-list-item mount-list-item--model">';
        html += '  <div class="mount-list-item-info">';
        html += '    <span class="mount-list-item-name">' + escapeHtml(m.name) + '</span>';
        html += '    <span class="mount-list-item-meta">/dav/' + escapeHtml(m.path) +
                '/ &middot; ' + escapeHtml(m.strategy) +
                ' &middot; read-only</span>';
        html += '  </div>';
        html += '  <div class="mount-list-item-actions">';
        html += '    <span class="mount-list-badge mount-list-badge--system">System</span>';
        html += '  </div>';
        html += '</div>';
      });
      html += '</div>';
    }

    // Custom mounts (editable)
    if (customMounts.length > 0) {
      html += '<div class="mount-list-group">';
      html += '<span class="mount-list-group-label">Custom Mounts</span>';
      customMounts.forEach(function(m) {
        html += '<div class="mount-list-item" id="mount-item-' + escapeHtml(m.id) + '">';
        html += '  <div class="mount-list-item-info">';
        html += '    <span class="mount-list-item-name">' + escapeHtml(m.name) + '</span>';
        html += '    <span class="mount-list-item-meta">/dav/' + escapeHtml(m.path) +
                '/ &middot; ' + escapeHtml(m.strategy) +
                ' &middot; ' + escapeHtml(m.visibility);
        if (m.type_filter && m.type_filter.length > 0) {
          html += ' &middot; ' + m.type_filter.length + ' type' + (m.type_filter.length !== 1 ? 's' : '');
        }
        html += '</span>';
        html += '  </div>';
        html += '  <div class="mount-list-item-actions">';
        html += '    <button class="btn-secondary-sm" data-action="mount-edit" data-mount-id="' +
                escapeAttr(m.id) + '">Edit</button>';
        html += '    <button class="btn-danger-sm" data-action="mount-delete" data-mount-id="' +
                escapeAttr(m.id) + '" data-mount-name="' + escapeAttr(m.name) + '">Delete</button>';
        html += '  </div>';
        html += '</div>';
      });
      html += '</div>';
    } else if (modelMounts.length > 0) {
      // Models exist but no custom mounts — prompt to create one
      html += '<div class="mount-list-group">';
      html += '<span class="mount-list-group-label">Custom Mounts</span>';
      html += '<p class="mount-list-empty">No custom mounts yet. Use the form above to create one.</p>';
      html += '</div>';
    }

    container.innerHTML = html;
  }

  /**
   * Enter edit mode for a mount: populate the form with its values.
   */
  function mountEdit(id) {
    var mount = _mountsCache.find(function(m) { return m.id === id; });
    if (!mount) {
      // Refetch if not cached
      apiFetch('/api/vfs/mounts', { silent: true })
        .then(function(r) { return r.json(); })
        .catch(function() { return []; })
        .then(function(mounts) {
          _mountsCache = mounts;
          var m = mounts.find(function(x) { return x.id === id; });
          if (m) populateEditForm(m);
        });
      return;
    }
    populateEditForm(mount);
  }

  /**
   * Fill form fields with a mount's current values for editing.
   */
  function populateEditForm(mount) {
    document.getElementById('mount-edit-id').value = mount.id;
    document.getElementById('mount-name').value = mount.name || '';
    document.getElementById('mount-path').value = mount.path || '';
    document.getElementById('mount-visibility').value = mount.visibility || 'personal';

    // Handle chain strategy: strategy_chain is parsed array, strategy is raw string
    var chain = mount.strategy_chain || [];
    clearChainLevels();

    if (chain.length > 1) {
      // Multi-level chain
      document.getElementById('mount-strategy').value = chain[0];
      for (var i = 1; i < chain.length; i++) {
        addChainLevel(chain[i]);
      }
    } else {
      // Single strategy (may come as string or single-element array)
      var singleStrategy = chain.length === 1 ? chain[0] : (mount.strategy || 'flat');
      document.getElementById('mount-strategy').value = singleStrategy;
    }

    // Trigger strategy field visibility (scans all chain levels)
    mountStrategyChanged(document.getElementById('mount-strategy').value);

    // Set strategy-specific fields
    if (mount.group_by_property) {
      var groupProp = document.getElementById('mount-group-property');
      if (groupProp) groupProp.value = mount.group_by_property;
    }
    if (mount.date_property) {
      var dateProp = document.getElementById('mount-date-property');
      if (dateProp) dateProp.value = mount.date_property;
    }

    // Filename template
    var templateInput = document.getElementById('mount-filename-template');
    if (templateInput) {
      templateInput.value = mount.filename_template || '';
    }

    // Set scope
    var scopeSelect = document.getElementById('mount-scope');
    if (scopeSelect) {
      if (mount.scope_query) {
        var queryUuid = mount.scope_query;
        if (queryUuid.indexOf('urn:sempkm:query:') === 0) {
          queryUuid = queryUuid.replace('urn:sempkm:query:', '');
        }
        scopeSelect.value = 'query:' + queryUuid;
      } else if (mount.sparql_scope) {
        scopeSelect.value = 'custom';
        mountScopeChanged('custom');
        var sparqlEl = document.getElementById('mount-sparql');
        if (sparqlEl) sparqlEl.value = mount.sparql_scope;
      } else {
        scopeSelect.value = 'all';
      }
    }

    // Pre-check type filter checkboxes
    var savedTypes = mount.type_filter || [];
    var typeCheckboxes = document.querySelectorAll('input[name="mount-type-filter-cb"]');
    typeCheckboxes.forEach(function(cb) {
      cb.checked = savedTypes.indexOf(cb.value) !== -1;
    });

    // Update UI to reflect edit mode
    var submitBtn = document.getElementById('mount-submit-btn');
    if (submitBtn) submitBtn.textContent = 'Update Mount';
    var cancelBtn = document.getElementById('mount-cancel-btn');
    if (cancelBtn) cancelBtn.style.display = '';

    clearMountError();

    // Scroll to form
    var section = document.getElementById('vfs-mount-section');
    if (section) section.scrollIntoView({ behavior: 'smooth' });
  }

  /**
   * Cancel edit mode: clear form and restore "Create" state.
   */
  function mountCancelEdit() {
    resetMountForm();
  }

  /**
   * Reset mount form to initial "Create" state.
   */
  function resetMountForm() {
    document.getElementById('mount-edit-id').value = '';
    document.getElementById('mount-name').value = '';
    document.getElementById('mount-path').value = '';
    document.getElementById('mount-strategy').value = 'flat';
    document.getElementById('mount-visibility').value = 'personal';

    // Clear chain levels
    clearChainLevels();

    // Clear filename template
    var templateInput = document.getElementById('mount-filename-template');
    if (templateInput) templateInput.value = '';

    // Reset scope
    var scopeSelect = document.getElementById('mount-scope');
    if (scopeSelect) scopeSelect.value = 'all';
    mountScopeChanged('all');

    // Uncheck all type filter checkboxes
    var typeCheckboxes = document.querySelectorAll('input[name="mount-type-filter-cb"]');
    typeCheckboxes.forEach(function(cb) { cb.checked = false; });

    // Hide strategy fields
    mountStrategyChanged('flat');

    // Reset preview
    var previewEl = document.getElementById('mount-preview');
    if (previewEl) previewEl.style.display = 'none';

    // Reset buttons
    var submitBtn = document.getElementById('mount-submit-btn');
    if (submitBtn) submitBtn.textContent = 'Create Mount';
    var cancelBtn = document.getElementById('mount-cancel-btn');
    if (cancelBtn) cancelBtn.style.display = 'none';

    clearMountError();
  }

  /**
   * Delete a mount by ID after confirmation.
   */
  function mountDelete(id, name) {
    if (!confirm('Are you sure you want to delete the mount "' + name + '"? The directory will no longer appear in WebDAV.')) {
      return;
    }
    apiFetch('/api/vfs/mounts/' + id, { method: 'DELETE', silent: true })
      .then(function(r) {
          var row = document.getElementById('mount-item-' + id);
          if (row) row.remove();
          // Check if list is now empty
          var container = document.getElementById('mount-list-items');
          if (container && container.children.length === 0) {
            container.innerHTML = '<p class="mount-list-empty">No custom mounts yet.</p>';
          }
          // Update cache
          _mountsCache = _mountsCache.filter(function(m) { return m.id !== id; });
      })
      .catch(function(err) {
        showMountError('Failed to delete mount: ' + (err.message || 'Unknown error'));
      });
  }

  /**
   * Escape HTML special characters for safe insertion.
   */
  function escapeHtml(str) {
    if (!str) return '';
    var div = document.createElement('div');
    div.appendChild(document.createTextNode(str));
    return div.innerHTML;
  }

  /**
   * Escape a string for use in an HTML attribute (single-quoted).
   */
  function escapeAttr(str) {
    if (!str) return '';
    return str.replace(/'/g, "\\'").replace(/"/g, '&quot;');
  }

  // Expose functions globally for inline event handlers
  window.SemPKM.initMountForm = initMountForm;
  window.SemPKM.mountStrategyChanged = mountStrategyChanged;
  window.SemPKM.mountScopeChanged = mountScopeChanged;
  window.SemPKM.mountSubmitForm = mountSubmitForm;
  window.SemPKM.mountPreview = mountPreview;
  window.SemPKM.mountEdit = mountEdit;
  window.SemPKM.mountCancelEdit = mountCancelEdit;
  window.SemPKM.mountDelete = mountDelete;
  window.SemPKM.loadMountList = loadMountList;
  window.SemPKM.renderMountList = renderMountList;
  window.SemPKM.addChainLevel = addChainLevel;
  window.SemPKM.removeChainLevel = removeChainLevel;
  window.SemPKM.applyChainPreset = applyChainPreset;

  // Auto-initialize: if VFS mount section already exists in DOM, init immediately.
  // Also listen for htmx swaps that may load the VFS settings partial.
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function() {
      initMountForm();
    });
  } else {
    initMountForm();
  }

  // Re-initialize after htmx swaps (settings tab loaded via htmx)
  document.addEventListener('htmx:afterSettle', function() {
    if (document.getElementById('vfs-mount-section')) {
      initMountForm();
    }
  });

})();


/* ============================================
   Class Creation Form — icon picker, property editor, parent picker
   ============================================ */
(function() {

  // --- Predicate options ---
  var PREDICATES = [
    { iri: 'http://www.w3.org/2000/01/rdf-schema#comment', label: 'rdfs:comment (description)' },
    { iri: 'http://purl.org/dc/terms/title', label: 'dcterms:title' },
    { iri: 'http://purl.org/dc/terms/description', label: 'dcterms:description' },
    { iri: 'http://purl.org/dc/terms/date', label: 'dcterms:date' },
    { iri: 'http://schema.org/name', label: 'schema:name' },
    { iri: 'http://schema.org/url', label: 'schema:url' },
    { iri: 'http://schema.org/startDate', label: 'schema:startDate' },
    { iri: 'http://schema.org/endDate', label: 'schema:endDate' },
    { iri: 'http://xmlns.com/foaf/0.1/name', label: 'foaf:name' },
    { iri: 'http://www.w3.org/2004/02/skos/core#note', label: 'skos:note' },
  ];

  // --- Datatype options ---
  var DATATYPES = [
    { iri: 'http://www.w3.org/2001/XMLSchema#string', label: 'xsd:string' },
    { iri: 'http://www.w3.org/2001/XMLSchema#integer', label: 'xsd:integer' },
    { iri: 'http://www.w3.org/2001/XMLSchema#decimal', label: 'xsd:decimal' },
    { iri: 'http://www.w3.org/2001/XMLSchema#boolean', label: 'xsd:boolean' },
    { iri: 'http://www.w3.org/2001/XMLSchema#date', label: 'xsd:date' },
    { iri: 'http://www.w3.org/2001/XMLSchema#dateTime', label: 'xsd:dateTime' },
    { iri: 'http://www.w3.org/2001/XMLSchema#anyURI', label: 'xsd:anyURI' },
  ];

  var propertyCounter = 0;

  // --- Icon Picker ---

  window.SemPKM.selectIcon = function(cell, iconName) {
    // Deselect all cells
    var grid = cell.closest('.icon-picker-grid');
    var cells = grid.querySelectorAll('.icon-picker-cell');
    for (var i = 0; i < cells.length; i++) {
      cells[i].classList.remove('icon-selected');
    }
    // Select this cell
    cell.classList.add('icon-selected');
    // Update hidden input
    var hidden = document.getElementById('ccf-icon');
    if (hidden) hidden.value = iconName;
  };

  window.SemPKM.filterIconPicker = function(query) {
    var grid = document.getElementById('icon-picker-grid');
    if (!grid) return;
    var cells = grid.querySelectorAll('.icon-picker-cell');
    var q = query.toLowerCase().trim();
    for (var i = 0; i < cells.length; i++) {
      var name = cells[i].getAttribute('data-icon') || '';
      cells[i].style.display = (!q || name.indexOf(q) !== -1) ? '' : 'none';
    }
  };

  // --- Color Picker ---

  window.SemPKM.selectIconColor = function(swatch, color) {
    var row = swatch.closest('.color-picker-row');
    var swatches = row.querySelectorAll('.color-swatch');
    for (var i = 0; i < swatches.length; i++) {
      swatches[i].classList.remove('color-swatch--selected');
    }
    swatch.classList.add('color-swatch--selected');
    var hidden = document.getElementById('ccf-icon-color');
    if (hidden) hidden.value = color;
  };

  // --- Parent Class Picker ---

  window.SemPKM.selectParentClass = function(option, iri, label) {
    // Store the IRI
    var hidden = document.getElementById('ccf-parent-iri');
    if (hidden) hidden.value = iri;
    // Update display
    var labelEl = document.getElementById('ccf-parent-label');
    if (labelEl) {
      var tag = labelEl.querySelector('.parent-class-tag');
      if (tag) tag.textContent = label;
    }
    // Clear search + results
    var search = document.getElementById('ccf-parent-search');
    if (search) search.value = '';
    var results = document.getElementById('ccf-parent-results');
    if (results) results.innerHTML = '';
  };

  window.SemPKM.clearParentClass = function() {
    var hidden = document.getElementById('ccf-parent-iri');
    if (hidden) hidden.value = 'http://www.w3.org/2002/07/owl#Thing';
    var labelEl = document.getElementById('ccf-parent-label');
    if (labelEl) {
      var tag = labelEl.querySelector('.parent-class-tag');
      if (tag) tag.textContent = 'owl:Thing';
    }
  };

  // --- Property Editor ---

  function buildPredicateOptions() {
    var html = '<option value="">— select predicate —</option>';
    for (var i = 0; i < PREDICATES.length; i++) {
      html += '<option value="' + PREDICATES[i].iri + '">' + PREDICATES[i].label + '</option>';
    }
    html += '<option value="__custom__">Custom IRI…</option>';
    return html;
  }

  function buildDatatypeOptions() {
    var html = '';
    for (var i = 0; i < DATATYPES.length; i++) {
      html += '<option value="' + DATATYPES[i].iri + '"' +
              (i === 0 ? ' selected' : '') + '>' + DATATYPES[i].label + '</option>';
    }
    return html;
  }

  window.SemPKM.addPropertyRow = function() {
    var container = document.getElementById('property-rows');
    if (!container) return;

    propertyCounter++;
    var rowId = 'prop-row-' + propertyCounter;

    var row = document.createElement('div');
    row.className = 'property-row';
    row.id = rowId;
    row.setAttribute('data-testid', 'property-row');
    row.innerHTML =
      '<div class="prop-field">' +
        '<label>Display Label</label>' +
        '<input type="text" class="prop-name" placeholder="e.g. Description, Due Date" autocomplete="off">' +
      '</div>' +
      '<div class="prop-field">' +
        '<label>RDF Property</label>' +
        '<select class="prop-predicate" data-change-action="handle-predicate-change">' +
          buildPredicateOptions() +
        '</select>' +
        '<input type="text" class="prop-custom-iri" placeholder="Custom IRI (http://…)" style="display:none; margin-top:4px;" autocomplete="off">' +
      '</div>' +
      '<div class="prop-field">' +
        '<label>Value Type</label>' +
        '<select class="prop-datatype">' +
          buildDatatypeOptions() +
        '</select>' +
      '</div>' +
      '<button type="button" class="prop-remove" data-action="remove-property-row" data-row-id="' + rowId + '" title="Remove property">' +
        '<i data-lucide="trash-2"></i>' +
      '</button>';

    container.appendChild(row);

    // Initialize lucide icons in the new row
    if (window.lucide) {
      lucide.createIcons({ nodes: [row] });
    }
  };

  window.SemPKM.removePropertyRow = function(rowId) {
    var row = document.getElementById(rowId);
    if (row) row.remove();
  };

  window.SemPKM.handlePredicateChange = function(select) {
    var customInput = select.parentElement.querySelector('.prop-custom-iri');
    if (!customInput) return;
    customInput.style.display = (select.value === '__custom__') ? 'block' : 'none';
    if (select.value !== '__custom__') {
      customInput.value = '';
    }
  };

  // --- Serialize properties to JSON hidden input ---

  window.SemPKM.serializeProperties = function() {
    var rows = document.querySelectorAll('.property-row');
    var props = [];
    for (var i = 0; i < rows.length; i++) {
      var nameInput = rows[i].querySelector('.prop-name');
      var predSelect = rows[i].querySelector('.prop-predicate');
      var customIri = rows[i].querySelector('.prop-custom-iri');
      var dtSelect = rows[i].querySelector('.prop-datatype');

      var name = nameInput ? nameInput.value.trim() : '';
      var predicate = predSelect ? predSelect.value : '';
      if (predicate === '__custom__' && customIri) {
        predicate = customIri.value.trim();
      }
      var datatype = dtSelect ? dtSelect.value : '';

      if (name && predicate) {
        props.push({
          name: name,
          predicate_iri: predicate,
          datatype_iri: datatype
        });
      }
    }
    var hidden = document.getElementById('ccf-properties');
    if (hidden) hidden.value = JSON.stringify(props);
  };

  // Close parent class dropdown when clicking outside
  document.addEventListener('click', function(e) {
    var picker = document.querySelector('.parent-class-picker');
    if (picker && !picker.contains(e.target)) {
      var results = document.getElementById('ccf-parent-results');
      if (results) results.innerHTML = '';
    }
  });

  // Listen for classCreated to close modal and show global toast
  document.addEventListener('htmx:afterRequest', function(e) {
    if (e.detail && e.detail.elt && e.detail.elt.id === 'create-class-form') {
      if (e.detail.successful) {
        // Extract the class name from the response for the toast message
        var resultEl = document.getElementById('ccf-result');
        var className = '';
        if (resultEl) {
          var strong = resultEl.querySelector('strong');
          if (strong) className = strong.textContent;
        }
        // Close modal
        var overlay = document.getElementById('class-creation-overlay');
        if (overlay) overlay.style.display = 'none';
        // Reset form for next use
        var form = document.getElementById('create-class-form');
        if (form) form.reset();
        if (resultEl) resultEl.innerHTML = '';
        // Show global toast
        if (typeof _showGlobalToast === 'function' && className) {
          _showGlobalToast('Created class "' + className + '"', 'info');
        }
      }
    }
  });

})();

// =========================================================================
// Lint Filter Controls (Dismiss, Suppress, Presets) — M030/S03
// =========================================================================
(function() {
  'use strict';

  /**
   * Dismiss a specific lint result (object + rule pair).
   * Calls POST /api/lint/dismiss, then refreshes the lint panel via htmx.
   */
  function dismissLintResult(objectIri, sourceShape, btn) {
    apiFetch('/api/lint/dismiss', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ object_iri: objectIri, rule_source_iri: sourceShape }),
      silent: true
    })
    .then(function(resp) {
      return resp.json();
    })
    .then(function() {
      // Re-fetch lint panel to reflect the dismissal
      var panel = btn.closest('.lint-panel');
      if (panel && typeof htmx !== 'undefined') {
        htmx.ajax('GET', '/browser/lint/' + encodeURIComponent(objectIri), {
          target: panel,
          swap: 'outerHTML'
        });
      }
    })
    .catch(function(err) {
      console.error('dismissLintResult error:', err);
    });
  }

  /**
   * Suppress all lint results for a given rule source IRI.
   * Calls POST /api/lint/suppress, then refreshes the dashboard.
   */
  function suppressLintRule(sourceShape) {
    apiFetch('/api/lint/suppress', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ rule_source_iri: sourceShape }),
      silent: true
    })
    .then(function(resp) {
      return resp.json();
    })
    .then(function() {
      refreshLintDashboard();
    })
    .catch(function(err) {
      console.error('suppressLintRule error:', err);
    });
  }

  /**
   * Apply a saved preset: replaces all active suppressions with the preset's rules.
   * Calls POST /api/lint/presets/{id}/apply, then refreshes the dashboard.
   */
  function applyLintPreset(presetId) {
    if (!presetId) {
      // "No preset" selected — clear all suppressions
      apiFetch('/api/lint/suppressions', { method: 'DELETE', silent: true })
        .then(function() { refreshLintDashboard(); })
        .catch(function(err) { console.error('clearSuppressions error:', err); });
      return;
    }
    apiFetch('/api/lint/presets/' + presetId + '/apply', { method: 'POST', silent: true })
      .then(function(resp) {
        return resp.json();
      })
      .then(function() {
        refreshLintDashboard();
      })
      .catch(function(err) {
        console.error('applyLintPreset error:', err);
      });
  }

  /**
   * Save current active suppressions as a named preset.
   * Prompts for a name, fetches current suppressions, and creates the preset.
   */
  function saveLintPreset() {
    var name = prompt('Preset name:');
    if (!name || !name.trim()) return;
    name = name.trim();

    // Fetch current suppressions to capture their rule IRIs
    apiFetch('/api/lint/suppressions', { silent: true })
      .then(function(resp) { return resp.json(); })
      .then(function(suppressions) {
        var rules = suppressions.map(function(s) { return s.rule_source_iri; });
        if (rules.length === 0) {
          alert('No active suppressions to save.');
          return;
        }
        return apiFetch('/api/lint/presets', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: name, suppressed_rules: rules }),
          silent: true
        });
      })
      .then(function(resp) {
        if (resp) refreshLintDashboard();
      })
      .catch(function(err) {
        console.error('saveLintPreset error:', err);
      });
  }

  /**
   * Refresh the lint dashboard by re-fetching the full container via htmx.
   */
  function refreshLintDashboard() {
    var container = document.getElementById('lint-dashboard-container');
    if (container && typeof htmx !== 'undefined') {
      htmx.ajax('GET', '/browser/lint-dashboard', {
        target: '#lint-dashboard-container',
        swap: 'outerHTML'
      });
    }
  }

  /**
   * Refresh the lint settings section by re-fetching via htmx.
   */
  function refreshLintSettings() {
    var container = document.getElementById('lint-dashboard-container') || document.getElementById('lint-settings-container');
    if (container && typeof htmx !== 'undefined') {
      htmx.ajax('GET', '/browser/lint-settings', {
        target: container,
        swap: 'innerHTML'
      });
    }
  }

  /**
   * Remove a single suppression from lint settings.
   */
  function removeSuppression(id) {
    apiFetch('/api/lint/suppress/' + id, { method: 'DELETE', silent: true })
      .then(function(res) {
        refreshLintSettings();
      })
      .catch(function(err) {
        console.error('removeSuppression error:', err);
      });
  }

  /**
   * Clear all suppressions from lint settings.
   */
  function clearAllSuppressions() {
    if (!confirm('Remove all suppressions? Suppressed rules will appear in lint results again.')) return;
    apiFetch('/api/lint/suppressions', { method: 'DELETE', silent: true })
      .then(function(res) {
        refreshLintSettings();
      })
      .catch(function(err) {
        console.error('clearAllSuppressions error:', err);
      });
  }

  /**
   * Remove a single dismissal from lint settings.
   */
  function removeDismissal(id) {
    apiFetch('/api/lint/dismiss/' + id, { method: 'DELETE', silent: true })
      .then(function(res) {
        refreshLintSettings();
      })
      .catch(function(err) {
        console.error('removeDismissal error:', err);
      });
  }

  /**
   * Clear all dismissals from lint settings.
   */
  function clearAllDismissals() {
    if (!confirm('Remove all dismissals? Dismissed results will appear again.')) return;
    apiFetch('/api/lint/dismissals', { method: 'DELETE', silent: true })
      .then(function(res) {
        refreshLintSettings();
      })
      .catch(function(err) {
        console.error('clearAllDismissals error:', err);
      });
  }

  /**
   * Delete a preset from lint settings.
   */
  function deleteLintPreset(id) {
    if (!confirm('Delete this preset?')) return;
    apiFetch('/api/lint/presets/' + id, { method: 'DELETE', silent: true })
      .then(function(res) {
        refreshLintSettings();
      })
      .catch(function(err) {
        console.error('deleteLintPreset error:', err);
      });
  }

  /**
   * Rename a preset from lint settings.
   */
  function renameLintPreset(id, currentName) {
    var newName = prompt('Rename preset:', currentName);
    if (!newName || newName === currentName) return;
    apiFetch('/api/lint/presets/' + id, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: newName }),
      silent: true
    })
      .then(function(res) {
        refreshLintSettings();
      })
      .catch(function(err) {
        console.error('renameLintPreset error:', err);
      });
  }

  // Expose to global scope for onclick handlers in templates
  window.SemPKM.dismissLintResult = dismissLintResult;
  window.SemPKM.suppressLintRule = suppressLintRule;
  window.SemPKM.applyLintPreset = applyLintPreset;
  window.SemPKM.saveLintPreset = saveLintPreset;
  window.SemPKM.removeSuppression = removeSuppression;
  window.SemPKM.clearAllSuppressions = clearAllSuppressions;
  window.SemPKM.removeDismissal = removeDismissal;
  window.SemPKM.clearAllDismissals = clearAllDismissals;
  window.SemPKM.deleteLintPreset = deleteLintPreset;
  window.SemPKM.renameLintPreset = renameLintPreset;

})();

// =========================================================================
// Form-Group Block Submission & Block Widget Library — M032/S01 + GH #122
// =========================================================================
(function() {
  'use strict';

  var SKIP_FIELDS = ['type_iri', 'object_iri', '_template_applied', 'q'];

  function _flushChipInputs(formEl) {
    var chipInputs = formEl.querySelectorAll('.bw-chip-input');
    for (var i = 0; i < chipInputs.length; i++) {
      if (chipInputs[i].value && chipInputs[i].value.trim()) {
        _bwAddChip(chipInputs[i]);
      }
    }
  }

  /**
   * Collect form field values from a single SHACL sub-form inside a slot container.
   * Collects both standard form controls and widget hidden value inputs (unless
   * marked data-widget-ignore="true" or listed in SKIP_FIELDS).
   */
  function _collectFormFields(formEl) {
    _flushChipInputs(formEl);
    var properties = {};
    var inputs = formEl.querySelectorAll('[name]');
    for (var i = 0; i < inputs.length; i++) {
      var input = inputs[i];
      var name = input.name;
      if (!name || SKIP_FIELDS.indexOf(name) !== -1) continue;
      if (input.getAttribute('data-widget-ignore') === 'true') continue;
      if (input.type === 'hidden' && !input.closest('.bw-control') && !input.closest('.reference-field')) {
        continue;
      }

      var value = input.value;
      if (input.type === 'checkbox') {
        value = input.checked ? 'true' : '';
      }
      if (!value) continue;

      if (properties[name] !== undefined) {
        if (!Array.isArray(properties[name])) {
          properties[name] = [properties[name]];
        }
        properties[name].push(value);
      } else {
        properties[name] = value;
      }
    }
    return properties;
  }

  function _resetFormWidgets(blockEl) {
    var forms = blockEl.querySelectorAll('.form-group-slot form');
    for (var k = 0; k < forms.length; k++) {
      forms[k].reset();
    }
    blockEl.querySelectorAll('.bw-chips-list').forEach(function(list) { list.innerHTML = ''; });
    blockEl.querySelectorAll('.bw-pill-btn.active').forEach(function(btn) {
      btn.classList.remove('active');
      btn.setAttribute('aria-checked', 'false');
    });
    blockEl.querySelectorAll('.bw-star-btn.active').forEach(function(btn) {
      btn.classList.remove('active');
      btn.setAttribute('aria-checked', 'false');
    });
    blockEl.querySelectorAll('.bw-rating-readout').forEach(function(r) {
      var wrap = r.closest('.bw-stars-wrap');
      var maxS = wrap ? (wrap.dataset.maxStars || '5') : '5';
      r.textContent = '0/' + maxS;
    });
    blockEl.querySelectorAll('.bw-swatch-btn.active').forEach(function(btn) {
      btn.classList.remove('active');
      btn.setAttribute('aria-checked', 'false');
    });
    blockEl.querySelectorAll('.bw-swatch-hex').forEach(function(el) { el.textContent = 'None'; });
    blockEl.querySelectorAll('.bw-toggle-hidden').forEach(function(hid) {
      var wrap = hid.closest('.bw-toggle-wrap');
      var chk = wrap ? wrap.querySelector('.bw-toggle-checkbox') : null;
      var st = wrap ? wrap.querySelector('.bw-toggle-state') : null;
      if (chk) chk.checked = false;
      hid.value = hid.dataset.falseVal || 'false';
      if (st) st.textContent = 'No';
    });
  }

  /**
   * Submit all sub-forms in a form-group block as a single atomic batch command.
   * Supports both single-instance slots and repeatable multi-row child slots,
   * expanding edges across all created slot instances via @slot: references.
   */
  function _submitFormGroup(blockEl) {
    if (!blockEl) return;
    var resultArea = blockEl.querySelector('.form-group-result');
    var submitBtn = blockEl.querySelector('.form-group-submit');
    var slots = blockEl.querySelectorAll('.form-group-slot');
    var edgesJson = blockEl.getAttribute('data-edges');
    var edges = [];

    try {
      edges = JSON.parse(edgesJson || '[]');
    } catch (e) {
      console.error('[form-group] Failed to parse data-edges:', e);
    }

    if (!slots.length) {
      if (resultArea) {
        resultArea.innerHTML = '<div class="form-group-error">No form slots found.</div>';
      }
      return;
    }

    var commands = [];
    var slotInstanceMap = {}; // logical slotName -> [cmdSlotId, ...]
    var hasEmptySlot = false;

    for (var i = 0; i < slots.length; i++) {
      var slotEl = slots[i];
      var slotName = slotEl.getAttribute('data-slot');
      var targetClass = slotEl.getAttribute('data-target-class');
      var isRepeatable = slotEl.getAttribute('data-repeatable') === 'true';

      if (isRepeatable) {
        var rows = slotEl.querySelectorAll('.form-group-slot-row');
        var rowForms = [];
        for (var r = 0; r < rows.length; r++) {
          var rowForm = rows[r].querySelector('form');
          if (rowForm) rowForms.push(rowForm);
        }
        if (!rowForms.length) {
          hasEmptySlot = true;
          continue;
        }
        var instanceIds = [];
        for (var rf = 0; rf < rowForms.length; rf++) {
          var rowProps = _collectFormFields(rowForms[rf]);
          // If user left extra blank rows in a repeatable slot, skip completely empty ones (keep at least 1 if all empty)
          if (Object.keys(rowProps).length === 0 && rowForms.length > 1 && (rf > 0 || instanceIds.length > 0)) {
            continue;
          }
          var cmdSlot = slotName + '__' + rf;
          instanceIds.push(cmdSlot);
          commands.push({
            command: 'object.create',
            slot: cmdSlot,
            params: {
              type: targetClass,
              properties: rowProps
            }
          });
        }
        if (instanceIds.length) {
          slotInstanceMap[slotName] = instanceIds;
        }
      } else {
        var formEl = slotEl.querySelector('form');
        if (!formEl) {
          console.warn('[form-group] Slot "' + slotName + '" has no form element — skipping');
          hasEmptySlot = true;
          continue;
        }
        var properties = _collectFormFields(formEl);
        slotInstanceMap[slotName] = [slotName];
        commands.push({
          command: 'object.create',
          slot: slotName,
          params: {
            type: targetClass,
            properties: properties
          }
        });
      }
    }

    if (hasEmptySlot && commands.length === 0) {
      if (resultArea) {
        resultArea.innerHTML = '<div class="form-group-error">Forms not loaded yet. Please wait and try again.</div>';
      }
      return;
    }

    for (var j = 0; j < edges.length; j++) {
      var edge = edges[j];
      var srcKey = edge.source_slot || edge.source;
      var tgtKey = edge.target_slot || edge.target;
      var srcInstances = slotInstanceMap[srcKey] || [];
      var tgtInstances = slotInstanceMap[tgtKey] || [];
      for (var s = 0; s < srcInstances.length; s++) {
        for (var t = 0; t < tgtInstances.length; t++) {
          commands.push({
            command: 'edge.create',
            params: {
              source: '@slot:' + srcInstances[s],
              target: '@slot:' + tgtInstances[t],
              predicate: edge.predicate
            }
          });
        }
      }
    }

    if (submitBtn) submitBtn.disabled = true;
    if (resultArea) {
      resultArea.innerHTML = '<div class="form-group-loading">Creating objects…</div>';
    }

    apiFetch('/api/commands', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(commands),
      silent: true
    })
    .then(function(res) {
      if (!res.ok) {
        return res.json().then(function(errBody) {
          throw new Error(errBody.error || errBody.detail || 'Batch command failed');
        });
      }
      return res.json();
    })
    .then(function(data) {
      var count = (data.results || []).length;
      if (resultArea) {
        resultArea.innerHTML =
          '<div class="form-group-success">' +
          '✓ Created ' + count + ' item(s) successfully.' +
          '</div>';
      }
      _resetFormWidgets(blockEl);
    })
    .catch(function(err) {
      console.error('[form-group] Batch submission error:', err);
      if (resultArea) {
        resultArea.innerHTML =
          '<div class="form-group-error">' +
          'Error: ' + err.message +
          '</div>';
      }
    })
    .finally(function() {
      if (submitBtn) submitBtn.disabled = false;
    });
  }

  function _renumberSlotRows(rowsContainer) {
    var rows = rowsContainer.querySelectorAll('.form-group-slot-row');
    for (var i = 0; i < rows.length; i++) {
      rows[i].setAttribute('data-row-index', String(i));
      var lbl = rows[i].querySelector('.form-group-row-label');
      if (lbl) lbl.textContent = 'Row ' + (i + 1);
    }
  }

  function _fgAddRow(btnEl) {
    var slotEl = btnEl ? btnEl.closest('.form-group-slot') : null;
    if (!slotEl) return;
    var rowsContainer = slotEl.querySelector('.form-group-repeatable-rows');
    if (!rowsContainer) return;
    var maxRows = parseInt(slotEl.getAttribute('data-max-rows') || '20', 10);
    var existingRows = rowsContainer.querySelectorAll('.form-group-slot-row');
    if (existingRows.length >= maxRows) return;

    var nextIdx = existingRows.length;
    var slotUrl = slotEl.getAttribute('data-slot-url') || '';
    var rowEl = document.createElement('div');
    rowEl.className = 'form-group-slot-row';
    rowEl.setAttribute('data-row-index', String(nextIdx));

    var hdr = document.createElement('div');
    hdr.className = 'form-group-row-header';
    var lbl = document.createElement('span');
    lbl.className = 'form-group-row-label';
    lbl.textContent = 'Row ' + (nextIdx + 1);
    var rmBtn = document.createElement('button');
    rmBtn.type = 'button';
    rmBtn.className = 'btn-icon form-group-remove-row-btn';
    rmBtn.title = 'Remove row';
    rmBtn.setAttribute('aria-label', 'Remove row ' + (nextIdx + 1));
    rmBtn.setAttribute('data-action', 'fg-remove-row');
    rmBtn.innerHTML = '<i data-lucide="trash-2" aria-hidden="true"></i>';
    hdr.appendChild(lbl);
    hdr.appendChild(rmBtn);

    var bodyEl = document.createElement('div');
    bodyEl.className = 'form-group-row-body';
    bodyEl.innerHTML = '<div class="dashboard-block-loading">Loading form…</div>';
    rowEl.appendChild(hdr);
    rowEl.appendChild(bodyEl);
    rowsContainer.appendChild(rowEl);
    if (typeof lucide !== 'undefined') lucide.createIcons({ root: rowEl });

    if (slotUrl && typeof window.htmx !== 'undefined') {
      var sep = slotUrl.indexOf('?') !== -1 ? '&' : '?';
      window.htmx.ajax('GET', slotUrl + sep + 'row_index=' + nextIdx, {
        target: bodyEl,
        swap: 'innerHTML'
      });
    }
  }

  function _fgRemoveRow(btnEl) {
    var rowEl = btnEl ? btnEl.closest('.form-group-slot-row') : null;
    var slotEl = btnEl ? btnEl.closest('.form-group-slot') : null;
    if (!rowEl || !slotEl) return;
    var rowsContainer = slotEl.querySelector('.form-group-repeatable-rows');
    if (!rowsContainer) return;
    var minRows = parseInt(slotEl.getAttribute('data-min-rows') || '1', 10);
    if (minRows < 1) minRows = 1;
    if (rowsContainer.querySelectorAll('.form-group-slot-row').length <= minRows) {
      return;
    }
    rowEl.remove();
    _renumberSlotRows(rowsContainer);
  }

  // ------ Block Widget Library Delegated Handlers ------

  function _bwStepNumber(btnEl) {
    var wrap = btnEl.closest('.bw-stepper-wrap');
    if (!wrap) return;
    var input = wrap.querySelector('.bw-stepper-input');
    if (!input) return;
    var delta = parseFloat(btnEl.dataset.delta || '1');
    var step = parseFloat(input.step || '1');
    if (isNaN(step) || step <= 0) step = 1;
    var cur = parseFloat(input.value);
    if (isNaN(cur)) cur = 0;
    var next = cur + (delta * step);
    if (input.min !== '' && !isNaN(parseFloat(input.min))) next = Math.max(parseFloat(input.min), next);
    if (input.max !== '' && !isNaN(parseFloat(input.max))) next = Math.min(parseFloat(input.max), next);
    // Avoid floating point noise like 0.30000000000000004
    next = Math.round(next * 1000000) / 1000000;
    input.value = String(next);
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function _bwSliderSync(inputEl) {
    var wrap = inputEl.closest('.bw-slider-wrap');
    var out = wrap ? wrap.querySelector('.bw-slider-value') : null;
    if (out) out.textContent = inputEl.value;
  }

  function _bwToggleSync(chkEl) {
    var wrap = chkEl.closest('.bw-toggle-wrap');
    if (!wrap) return;
    var hid = wrap.querySelector('.bw-toggle-hidden');
    var stateEl = wrap.querySelector('.bw-toggle-state');
    if (hid) {
      hid.value = chkEl.checked ? (hid.dataset.trueVal || 'true') : (hid.dataset.falseVal || 'false');
    }
    if (stateEl) stateEl.textContent = chkEl.checked ? 'Yes' : 'No';
  }

  function _bwSelectPill(btnEl) {
    var wrap = btnEl.closest('.bw-pills-wrap');
    if (!wrap) return;
    var hid = wrap.querySelector('.bw-value-input');
    var val = btnEl.dataset.value || '';
    if (hid) hid.value = val;
    wrap.querySelectorAll('.bw-pill-btn').forEach(function(b) {
      var active = b === btnEl;
      b.classList.toggle('active', active);
      b.setAttribute('aria-checked', active ? 'true' : 'false');
    });
  }

  function _bwSelectRating(btnEl) {
    var wrap = btnEl.closest('.bw-stars-wrap');
    if (!wrap) return;
    var hid = wrap.querySelector('.bw-value-input');
    var readout = wrap.querySelector('.bw-rating-readout');
    var maxStars = parseInt(wrap.dataset.maxStars || '5', 10);
    var selected = parseInt(btnEl.dataset.value || '0', 10);
    if (hid) hid.value = String(selected);
    wrap.querySelectorAll('.bw-star-btn').forEach(function(b) {
      var v = parseInt(b.dataset.value || '0', 10);
      b.classList.toggle('active', v <= selected);
      b.setAttribute('aria-checked', v === selected ? 'true' : 'false');
    });
    if (readout) readout.textContent = selected + '/' + maxStars;
  }

  function _bwSelectSwatch(btnEl) {
    var wrap = btnEl.closest('.bw-swatch-wrap');
    if (!wrap) return;
    var hid = wrap.querySelector('.bw-value-input');
    var hexEl = wrap.querySelector('.bw-swatch-hex');
    var nativeEl = wrap.querySelector('.bw-swatch-native');
    var color = btnEl.dataset.value || '';
    if (hid) hid.value = color;
    if (hexEl) hexEl.textContent = color || 'None';
    if (nativeEl && /^#[0-9a-fA-F]{6}$/.test(color)) nativeEl.value = color;
    wrap.querySelectorAll('.bw-swatch-btn').forEach(function(b) {
      var active = b === btnEl;
      b.classList.toggle('active', active);
      b.setAttribute('aria-checked', active ? 'true' : 'false');
    });
  }

  function _bwColorNative(inputEl) {
    var wrap = inputEl.closest('.bw-swatch-wrap');
    if (!wrap) return;
    var hid = wrap.querySelector('.bw-value-input');
    var hexEl = wrap.querySelector('.bw-swatch-hex');
    var color = inputEl.value || '';
    if (hid) hid.value = color;
    if (hexEl) hexEl.textContent = color;
    wrap.querySelectorAll('.bw-swatch-btn').forEach(function(b) {
      var active = (b.dataset.value || '').toLowerCase() === color.toLowerCase();
      b.classList.toggle('active', active);
      b.setAttribute('aria-checked', active ? 'true' : 'false');
    });
  }

  function _bwDateToday(btnEl) {
    var wrap = btnEl.closest('.bw-date-wrap');
    if (!wrap) return;
    var input = wrap.querySelector('.bw-date-input');
    if (!input) return;
    var now = new Date();
    var pad = function(n) { return n < 10 ? '0' + n : String(n); };
    var datePart = now.getFullYear() + '-' + pad(now.getMonth() + 1) + '-' + pad(now.getDate());
    if (btnEl.dataset.datetime === 'true') {
      input.value = datePart + 'T' + pad(now.getHours()) + ':' + pad(now.getMinutes());
    } else {
      input.value = datePart;
    }
    input.dispatchEvent(new Event('change', { bubbles: true }));
  }

  function _bwClearReference(btnEl) {
    var fieldId = btnEl.dataset.fieldId;
    var wrap = btnEl.closest('.bw-ref-wrap');
    var searchEl = (fieldId && document.getElementById('input-' + fieldId + '-search')) || (wrap && wrap.querySelector('.bw-ref-search'));
    var hiddenEl = (fieldId && document.getElementById('input-' + fieldId + '-hidden')) || (wrap && wrap.querySelector('input[type="hidden"]'));
    var dropEl = (fieldId && document.getElementById('suggestions-' + fieldId)) || (wrap && wrap.querySelector('.suggestions-dropdown'));
    if (searchEl) searchEl.value = '';
    if (hiddenEl) hiddenEl.value = '';
    if (dropEl) dropEl.innerHTML = '';
  }

  function _appendTagChip(widgetEl, tagValue) {
    var clean = (tagValue || '').trim();
    if (!clean || !widgetEl) return;
    var list = widgetEl.querySelector('.bw-chips-list');
    var propName = widgetEl.dataset.propName || '';
    if (!list || !propName) return;

    // Deduplicate case-sensitively within the widget
    var existing = list.querySelectorAll('input[type="hidden"]');
    for (var i = 0; i < existing.length; i++) {
      if (existing[i].value === clean) return;
    }

    var chip = document.createElement('span');
    chip.className = 'bw-chip';
    var txt = document.createElement('span');
    txt.className = 'bw-chip-text';
    txt.textContent = clean;
    var rm = document.createElement('button');
    rm.type = 'button';
    rm.className = 'bw-chip-remove';
    rm.setAttribute('data-action', 'bw-remove-chip');
    rm.setAttribute('aria-label', 'Remove tag ' + clean);
    rm.textContent = '\u00D7';
    var hid = document.createElement('input');
    hid.type = 'hidden';
    hid.name = propName;
    hid.value = clean;
    chip.appendChild(txt);
    chip.appendChild(rm);
    chip.appendChild(hid);
    list.appendChild(chip);
  }

  function _bwAddChip(inputEl) {
    var widget = inputEl ? inputEl.closest('.bw-tag-chips-widget') : null;
    if (!widget) return;
    var raw = (inputEl.value || '').split(',');
    for (var i = 0; i < raw.length; i++) {
      _appendTagChip(widget, raw[i]);
    }
    inputEl.value = '';
    var drop = widget.querySelector('.suggestions-dropdown');
    if (drop) drop.innerHTML = '';
  }

  function _bwRemoveChip(btnEl) {
    var chip = btnEl ? btnEl.closest('.bw-chip') : null;
    if (chip) chip.remove();
  }

  function _bwSelectTagSuggestion(suggestionEl) {
    var widget = suggestionEl ? suggestionEl.closest('.bw-tag-chips-widget') : null;
    if (!widget) return;
    _appendTagChip(widget, suggestionEl.dataset.tagValue || '');
    var input = widget.querySelector('.bw-chip-input');
    if (input) input.value = '';
    var drop = widget.querySelector('.suggestions-dropdown');
    if (drop) drop.innerHTML = '';
  }

  function _bwMarkdownTab(btnEl) {
    var editor = btnEl.closest('[data-bw-markdown]');
    if (!editor) return;
    var mode = btnEl.dataset.mode || 'write';
    var ta = editor.querySelector('.bw-markdown-textarea');
    var preview = editor.querySelector('.bw-markdown-preview');
    editor.querySelectorAll('.bw-md-tab').forEach(function(t) {
      var active = t === btnEl;
      t.classList.toggle('active', active);
      t.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    if (mode === 'preview') {
      if (preview && ta) {
        var raw = ta.value || '';
        if (typeof globalThis.marked !== 'undefined') {
          var html = globalThis.marked.parse(raw);
          if (typeof globalThis.DOMPurify !== 'undefined') html = globalThis.DOMPurify.sanitize(html);
          preview.innerHTML = html;
        } else {
          preview.textContent = raw;
        }
        preview.hidden = false;
        ta.hidden = true;
      }
    } else {
      if (ta) ta.hidden = false;
      if (preview) preview.hidden = true;
    }
  }

  function _bwMarkdownFormat(btnEl) {
    var editor = btnEl.closest('[data-bw-markdown]');
    var ta = editor ? editor.querySelector('.bw-markdown-textarea') : null;
    if (!ta) return;
    var fmt = btnEl.dataset.fmt;
    var start = ta.selectionStart || 0;
    var end = ta.selectionEnd || 0;
    var selected = ta.value.substring(start, end) || 'text';
    var replacement = selected;
    if (fmt === 'bold') replacement = '**' + selected + '**';
    else if (fmt === 'italic') replacement = '_' + selected + '_';
    else if (fmt === 'code') replacement = '`' + selected + '`';
    else if (fmt === 'list') replacement = '\n- ' + selected;
    ta.value = ta.value.substring(0, start) + replacement + ta.value.substring(end);
    ta.focus();
  }

  function _actionBarTrigger(btnEl) {
    var action = btnEl.dataset.barAction || '';
    var target = btnEl.dataset.barTarget || '';
    var label = btnEl.dataset.barLabel || '';
    if (action === 'open-create-form') {
      if (target && typeof window.SemPKM.showCreateFormForType === 'function') {
        window.SemPKM.showCreateFormForType(target, label || undefined);
      } else if (typeof window.SemPKM.openQuickCapture === 'function') {
        window.SemPKM.openQuickCapture();
      }
    } else if (action === 'open-dashboard' && target && typeof window.SemPKM.openDashboardTab === 'function') {
      window.SemPKM.openDashboardTab(target, label || 'Dashboard');
    } else if (action === 'open-view' && target && typeof window.SemPKM.openGenericViewTab === 'function') {
      window.SemPKM.openGenericViewTab(target);
    } else if (action === 'open-workflow' && target && typeof window.SemPKM.openWorkflowTab === 'function') {
      window.SemPKM.openWorkflowTab(target, label || 'Workflow');
    } else if (action === 'open-quick-capture' && typeof window.SemPKM.openQuickCapture === 'function') {
      window.SemPKM.openQuickCapture();
    } else if (action === 'open-url' && /^(\/|https?:\/\/)/.test(target)) {
      window.open(target, '_blank', 'noopener');
    }
  }

  function _exportDashboardRdf(dashboardId, format) {
    if (!dashboardId) return;
    var fmt = format || 'turtle';
    apiFetch('/api/dashboards/' + encodeURIComponent(dashboardId) + '/rdf?format=' + encodeURIComponent(fmt), {
      silent: true
    })
    .then(function(resp) {
      if (!resp.ok) throw new Error('Export failed (' + resp.status + ')');
      return resp.text();
    })
    .then(function(text) {
      var ext = (fmt === 'json-ld' || fmt === 'jsonld') ? 'jsonld' : 'ttl';
      var mime = ext === 'jsonld' ? 'application/ld+json' : 'text/turtle';
      var blob = new Blob([text], { type: mime });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = 'dashboard-' + dashboardId + '.' + ext;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      if (typeof window.SemPKM.showToast === 'function') {
        window.SemPKM.showToast('Exported dashboard as ' + ext.toUpperCase(), 'success');
      }
    })
    .catch(function(err) {
      if (typeof window.SemPKM.showToast === 'function') {
        window.SemPKM.showToast(err.message || 'Failed to export RDF', 'error');
      }
    });
  }

  function copyRelationIri(btnEl) {
    var iri = (btnEl && btnEl.dataset && btnEl.dataset.iri) || '';
    if (!iri) return;

    function _markCopied() {
      if (!btnEl) return;
      if (!btnEl.dataset.origTitle) {
        btnEl.dataset.origTitle = btnEl.getAttribute('title') || ('Copy IRI: ' + iri);
      }
      btnEl.classList.add('is-copied');
      btnEl.setAttribute('title', 'Copied IRI');
      btnEl.setAttribute('aria-label', 'Copied IRI');
      if (btnEl._copyTimer) clearTimeout(btnEl._copyTimer);
      btnEl._copyTimer = setTimeout(function() {
        btnEl.classList.remove('is-copied');
        btnEl.setAttribute('title', btnEl.dataset.origTitle || ('Copy IRI: ' + iri));
        btnEl.setAttribute('aria-label', 'Copy IRI');
      }, 1500);
      if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
        window.SemPKM.showToast('Copied IRI to clipboard', 'success');
      }
    }

    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      navigator.clipboard.writeText(iri).then(_markCopied, function() {
        _fallbackCopyText(iri);
        _markCopied();
      });
    } else {
      _fallbackCopyText(iri);
      _markCopied();
    }
  }

  function _fallbackCopyText(text) {
    var ta = document.createElement('textarea');
    ta.value = text;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    ta.style.pointerEvents = 'none';
    document.body.appendChild(ta);
    ta.select();
    try { document.execCommand('copy'); } catch (_) {}
    ta.remove();
  }

  window.SemPKM.copyRelationIri = copyRelationIri;
  window.SemPKM._submitFormGroup = _submitFormGroup;
  window.SemPKM._fgAddRow = _fgAddRow;
  window.SemPKM._fgRemoveRow = _fgRemoveRow;
  window.SemPKM._bwStepNumber = _bwStepNumber;
  window.SemPKM._bwSliderSync = _bwSliderSync;
  window.SemPKM._bwToggleSync = _bwToggleSync;
  window.SemPKM._bwSelectPill = _bwSelectPill;
  window.SemPKM._bwSelectRating = _bwSelectRating;
  window.SemPKM._bwSelectSwatch = _bwSelectSwatch;
  window.SemPKM._bwColorNative = _bwColorNative;
  window.SemPKM._bwDateToday = _bwDateToday;
  window.SemPKM._bwClearReference = _bwClearReference;
  window.SemPKM._bwAddChip = _bwAddChip;
  window.SemPKM._bwRemoveChip = _bwRemoveChip;
  window.SemPKM._bwSelectTagSuggestion = _bwSelectTagSuggestion;
  window.SemPKM._bwMarkdownTab = _bwMarkdownTab;
  window.SemPKM._bwMarkdownFormat = _bwMarkdownFormat;
  window.SemPKM._actionBarTrigger = _actionBarTrigger;
  window.SemPKM._exportDashboardRdf = _exportDashboardRdf;

})();

