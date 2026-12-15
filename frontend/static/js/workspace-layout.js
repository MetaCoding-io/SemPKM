/**
 * SemPKM WorkspaceLayout (dockview-core 4.11.0)
 *
 * Replaces Split.js/custom-drag editor-group system with dockview-core.
 * WorkspaceLayout class is retained as a minimal metadata sidecar.
 *
 * Exposes on window:
 *   window._workspaceLayout   - the active WorkspaceLayout instance (metadata sidecar)
 *   window._dockview           - the DockviewComponent instance
 *   window._tabMeta            - { [panelId]: { label, dirty, typeIcon, typeColor } }
 *   window.getActiveEditorArea()
 *   window.splitRight(groupId)
 *   window.setActiveGroup(groupId)
 *   window.initWorkspaceLayout()
 *   window.switchTabInGroup(tabId, groupId)
 *   window.closeTabInGroup(tabId, groupId)
 *   window.renderGroupTabBar(group)
 *   window.loadTabInGroup(groupId, tabId)
 */

(function () {
  'use strict';

  var DV_LAYOUT_KEY = 'sempkm_layout_current';

  // Resolve DockviewComponent from CDN global
  // dockview-core UMD creates globalThis["dockview-core"] (hyphenated key)
  var _dvModule = window['dockview-core'] || window.DockviewCore || window.dockview;
  var DockviewComponent = _dvModule ? _dvModule.DockviewComponent : null;

  // Reference to the layout instance (set by initWorkspaceLayout)
  var layout = null;

  // Tab metadata sidecar: { [panelId]: { label, dirty, typeIcon, typeColor } }
  var _tabMeta = {};

  // Closed-tab recovery stack (max 20 entries, LIFO)
  // Each entry: { id, component, params, label }
  var _closedTabStack = [];
  var _CLOSED_TAB_MAX = 20;

  // Guard flag: when true, onDidActivePanelChange skips pushState.
  // Set by the popstate handler to prevent re-pushing state when navigating history.
  var _navigatingFromHistory = false;

  // Suppresses pushState until layout restore is complete, preventing
  // history entries from being created during dv.fromJSON().
  var _historyReady = false;

  // Track .dv-content-container nodes already processed by htmx so
  // onDidLayoutChange only processes newly mounted/unprocessed containers.
  var _htmxProcessedContainers = typeof WeakSet !== 'undefined' ? new WeakSet() : null;

  // Single AbortController for right-pane fetches triggered on tab activation
  var _rightPaneActivationAbort = null;


  // -----------------------------------------------------------------------
  // WorkspaceLayout class (minimal metadata sidecar)
  // -----------------------------------------------------------------------

  function WorkspaceLayout() {
    this._dv = null;         // reference to DockviewComponent
    this.activeGroupId = null; // track for backward-compat reads
  }

  // -----------------------------------------------------------------------
  // Custom tab renderer with type icon support
  // -----------------------------------------------------------------------

  function createTabComponentFn(options) {
    // Replicate dockview's default tab structure: dv-default-tab > [icon] + content + action
    var el = document.createElement('div');
    el.className = 'dv-default-tab';

    var iconWrap = document.createElement('span');
    iconWrap.className = 'sempkm-tab-icon';
    iconWrap.style.display = 'none';

    var content = document.createElement('div');
    content.className = 'dv-default-tab-content';

    var action = document.createElement('div');
    action.className = 'dv-default-tab-action';
    action.addEventListener('pointerdown', function (e) { e.preventDefault(); });
    action.addEventListener('click', function () {
      if (_tabApi) _tabApi.close();
    });

    el.append(iconWrap, content, action);

    var _tabApi = null;
    var _title = '';
    var _currentIcon = '';

    function render() {
      content.textContent = _title || '';

      // Look up icon from _tabMeta
      var meta = _tabApi ? _tabMeta[_tabApi.id] : null;
      if (meta && meta.typeIcon) {
        iconWrap.style.display = '';
        if (_currentIcon !== meta.typeIcon) {
          _currentIcon = meta.typeIcon;
          // Create a fresh <i data-lucide> child inside the wrapper span
          iconWrap.innerHTML = '';
          var ico = document.createElement('i');
          ico.setAttribute('data-lucide', meta.typeIcon);
          iconWrap.appendChild(ico);
          if (meta.typeColor) iconWrap.style.color = meta.typeColor;
          if (window.lucide && window.lucide.createIcons) {
            window.lucide.createIcons({ root: iconWrap });
          }
        }
      } else {
        iconWrap.style.display = 'none';
      }
    }

    return {
      element: el,
      init: function (params) {
        _tabApi = params.api;
        _title = params.title || '';
        render();

        // Listen for title changes
        params.api.onDidTitleChange(function (e) {
          _title = e.title || '';
          render();
        });

        // Re-render when tab meta updates (icon arrives after htmx settles)
        el._sempkmRender = render;
      },
      update: function () {
        render();
      },
      dispose: function () {
        _tabApi = null;
      }
    };
  }

  /**
   * Re-render a tab's icon after _tabMeta is updated (e.g. after htmx settles).
   * Finds the custom tab renderer element by walking dockview's panel → tab structure.
   */
  function rerenderTabIcon(panelId) {
    var dv = window.SemPKM._dockview;
    if (!dv) return;
    var panel = dv.getGroupPanel(panelId);
    if (!panel || !panel.group) return;
    // Walk group header tabs to find the one matching this panel
    var headerEl = panel.group.header && panel.group.header.element;
    if (!headerEl) return;
    var tabs = headerEl.querySelectorAll('.dv-default-tab');
    tabs.forEach(function (tabEl) {
      if (tabEl._sempkmRender) tabEl._sempkmRender();
    });
  }

  // -----------------------------------------------------------------------
  // createComponent factory
  // -----------------------------------------------------------------------

  function createComponentFn(options) {
    // dockview-core 4.11 IContentRenderer: { element: HTMLElement, init(params), dispose?() }
    // dockview appends `element` into the panel container DOM.
    var el = document.createElement('div');
    el.classList.add('group-editor-area');
    el.style.cssText = 'width:100%;height:100%;overflow:auto;';

    if (options.name === 'object-editor') {
      return {
        element: el,
        init: function (params) {
          var iri = params.params.iri;
          var mode = params.params.mode || 'read';
          var url = '/browser/object/' + encodeURIComponent(iri);
          if (mode !== 'read') url += '?mode=' + encodeURIComponent(mode);
          htmx.ajax('GET', url, {
            target: el, swap: 'innerHTML'
          });
          // Re-apply accent color + tab icon after htmx settles content (inline scripts set _tabMeta typeColor/typeIcon)
          el.addEventListener('htmx:afterSettle', function onSettle() {
            el.removeEventListener('htmx:afterSettle', onSettle);
            var meta = _tabMeta[iri];
            var groupEl = params.api.group ? params.api.group.element : null;
            if (meta && meta.typeColor && groupEl) {
              groupEl.style.setProperty('--tab-accent-color', meta.typeColor);
            }
            // Trigger tab icon re-render (icon data arrives via inline script in object_tab.html)
            rerenderTabIcon(iri);
          });
          // Visibility handler: re-measure CodeMirror when panel re-shown
          params.api.onDidVisibilityChange(function (event) {
            if (!event.isVisible) return;
            if (window.SemPKM._editorInstances && window.SemPKM._editorInstances[iri]) {
              var cm = window.SemPKM._editorInstances[iri];
              if (cm.requestMeasure) cm.requestMeasure();
              else if (cm.refresh) cm.refresh();
            }
          });
        },
        dispose: function () {
          var canvasIslands = el.querySelectorAll('sempkm-island[island="spatial-canvas"]');
          for (var ci = 0; ci < canvasIslands.length; ci++) {
            canvasIslands[ci].__sempkmCanvasDisposing = true;
            try { delete canvasIslands[ci].__sempkmCanvasSuspendedState; } catch (_) {}
          }
          if (el.id) window.SemPKM.runCleanup(el.id);
          var children = el.querySelectorAll('[id]');
          for (var i = 0; i < children.length; i++) {
            window.SemPKM.runCleanup(children[i].id);
          }
        }
      };
    }
    if (options.name === 'view-panel') {
      return {
        element: el,
        init: function (params) {
          var vt = params.params.viewType;
          var vid = params.params.viewId;
          var url = '/browser/views/' + vt + '/' + encodeURIComponent(vid);
          htmx.ajax('GET', url, { target: el, swap: 'innerHTML' });
        },
        dispose: function () {
          var canvasIslands = el.querySelectorAll('sempkm-island[island="spatial-canvas"]');
          for (var ci = 0; ci < canvasIslands.length; ci++) {
            canvasIslands[ci].__sempkmCanvasDisposing = true;
            try { delete canvasIslands[ci].__sempkmCanvasSuspendedState; } catch (_) {}
          }
          if (el.id) window.SemPKM.runCleanup(el.id);
          var children = el.querySelectorAll('[id]');
          for (var i = 0; i < children.length; i++) {
            window.SemPKM.runCleanup(children[i].id);
          }
        }
      };
    }
    if (options.name === 'special-panel') {
      return {
        element: el,
        init: function (params) {
          var st = params.params.specialType;
          var url = '/browser/' + st;
          // Spatial canvas panels — support optional named session_id for multi-tab canvases
          if (st === 'canvas' && params.params.sessionId) {
            url = '/browser/canvas?session_id=' + encodeURIComponent(params.params.sessionId);
          }
          // Dashboard panels need the ID appended
          if (st === 'dashboard' && params.params.dashboardId) {
            url = '/browser/dashboard/' + params.params.dashboardId;
          }
          // Dashboard builder panels — create or edit mode
          if (st === 'dashboard-builder') {
            if (params.params.dashboardId) {
              url = '/browser/dashboard/' + params.params.dashboardId + '/edit';
            } else {
              url = '/browser/dashboard/new';
            }
          }
          // Workflow panels need the ID + /run appended
          if (st === 'workflow' && params.params.workflowId) {
            url = '/browser/workflow/' + params.params.workflowId + '/run';
          }
          // Workflow builder panels — create or edit mode
          if (st === 'workflow-builder') {
            if (params.params.workflowId) {
              url = '/browser/workflow/' + params.params.workflowId + '/edit';
            } else {
              url = '/browser/workflow/new';
            }
          }
          // Generic view panels — table/card/graph with optional type filter
          if (st === 'generic-view') {
            var renderer = params.params.renderer || 'table';
            var selectedType = params.params.selectedType || '';
            var scopeQuery = params.params.scopeQuery || '';
            var queryParts = [];
            if (selectedType) queryParts.push('type=' + encodeURIComponent(selectedType));
            if (scopeQuery) queryParts.push('scope_query=' + encodeURIComponent(scopeQuery));
            url = '/browser/views/generic/' + renderer + (queryParts.length ? '?' + queryParts.join('&') : '');
          }
          // App page panels — route to /browser/apps/{appId}/page/{pageId}
          if (st === 'app-page' && params.params.appId && params.params.pageId) {
            url = '/browser/apps/' + params.params.appId + '/page/' + params.params.pageId;
          }
          // App view panels — route to /browser/apps/{appId}/view/{viewId}
          if (st === 'app-view' && params.params.appId && params.params.viewId) {
            url = '/browser/apps/' + params.params.appId + '/view/' + params.params.viewId;
          }
          // Catalog list panel
          if (st === 'catalog') {
            url = '/browser/apps/catalog';
          }
          // Catalog detail panel
          if (st === 'catalog-detail' && params.params.appId) {
            url = '/browser/apps/catalog/' + params.params.appId;
          }
          htmx.ajax('GET', url, { target: el, swap: 'innerHTML' });
        },
        dispose: function () {
          var canvasIslands = el.querySelectorAll('sempkm-island[island="spatial-canvas"]');
          for (var ci = 0; ci < canvasIslands.length; ci++) {
            canvasIslands[ci].__sempkmCanvasDisposing = true;
            try { delete canvasIslands[ci].__sempkmCanvasSuspendedState; } catch (_) {}
          }
          if (el.id) window.SemPKM.runCleanup(el.id);
          var children = el.querySelectorAll('[id]');
          for (var i = 0; i < children.length; i++) {
            window.SemPKM.runCleanup(children[i].id);
          }
        }
      };
    }
    return { element: el, init: function () {} };
  }

  // -----------------------------------------------------------------------
  // Default layout builder
  // -----------------------------------------------------------------------

  function buildDefaultLayout(dv) {
    // Empty workspace -- dockview shows empty group UI by default.
    // No panels needed; workspace.js will add panels as user navigates.
  }

  // Active Workspace Home watermark elements (supports multiple empty groups safely)
  var _activeHomeEls = typeof Set !== 'undefined' ? new Set() : [];
  var _homeRefreshTimer = null;
  var _HOME_FETCH_TIMEOUT_MS = 15000;

  function _trackHomeEl(el) {
    if (!el) return;
    if (typeof _activeHomeEls.add === 'function') {
      _activeHomeEls.add(el);
    } else if (_activeHomeEls.indexOf(el) === -1) {
      _activeHomeEls.push(el);
    }
  }

  function _untrackHomeEl(el) {
    if (!el) return;
    if (typeof _activeHomeEls.delete === 'function') {
      _activeHomeEls.delete(el);
    } else {
      var idx = _activeHomeEls.indexOf(el);
      if (idx !== -1) _activeHomeEls.splice(idx, 1);
    }
  }

  function _forEachHomeEl(cb) {
    if (typeof _activeHomeEls.forEach === 'function') {
      _activeHomeEls.forEach(cb);
    }
  }

  function _renderWorkspaceHomeSkeleton(el) {
    el.innerHTML =
      '<div class="workspace-home-loading" aria-busy="true" aria-label="Loading Workspace Home">' +
        '<span class="sempkm-skeleton sempkm-skeleton--title"></span>' +
        '<div class="wh-skeleton-actions">' +
          '<span class="sempkm-skeleton sempkm-skeleton--card"></span>' +
          '<span class="sempkm-skeleton sempkm-skeleton--card"></span>' +
          '<span class="sempkm-skeleton sempkm-skeleton--card"></span>' +
          '<span class="sempkm-skeleton sempkm-skeleton--card"></span>' +
        '</div>' +
        '<div class="wh-skeleton-grid">' +
          '<span class="sempkm-skeleton sempkm-skeleton--card"></span>' +
          '<span class="sempkm-skeleton sempkm-skeleton--card"></span>' +
        '</div>' +
        '<p class="hint wh-fallback-hint">Select an object from the Explorer or press <kbd>Ctrl+K</kbd> / <kbd>Alt+N</kbd>.</p>' +
      '</div>';
  }

  function _renderWorkspaceHomeError(el, message, showSignIn) {
    var safeMsg = _escapeHtml(message || 'Workspace Home could not be loaded right now.');
    var primaryAction = showSignIn
      ? '<a class="wh-inline-btn" href="/login.html?next=%2Fbrowser%2F">Sign in</a>'
      : '<button type="button" class="wh-inline-btn" data-wh-action="retry-home" data-testid="wh-retry-btn">' +
          '<i data-lucide="refresh-cw"></i>' +
          '<span>Retry</span>' +
        '</button>';
    el.innerHTML =
      '<div class="workspace-home">' +
        '<div class="wh-error-state" role="status" data-testid="workspace-home-error">' +
          '<h2 class="wh-error-title">Workspace Home unavailable</h2>' +
          '<p class="wh-error-message">' + safeMsg + '</p>' +
          '<div class="wh-error-actions">' +
            primaryAction +
            '<button type="button" class="wh-section-action" data-wh-action="quick-capture">' +
              '<i data-lucide="zap"></i>' +
              '<span>Quick Capture</span>' +
            '</button>' +
          '</div>' +
          '<p class="hint wh-fallback-hint">You can still select an object from the Explorer or press <kbd>Ctrl+K</kbd> / <kbd>Alt+N</kbd>.</p>' +
        '</div>' +
      '</div>';
    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons({ root: el });
    }
  }

  function _handleWorkspaceHomeClick(e) {
    var target = e.target;
    if (!target || typeof target.closest !== 'function') return;
    var hostEl = e.currentTarget || target.closest('.workspace-home-host');

    var openBtn = target.closest('[data-wh-open-iri]');
    if (openBtn) {
      e.preventDefault();
      var iri = openBtn.getAttribute('data-wh-open-iri');
      var title = openBtn.getAttribute('data-wh-open-title') || iri;
      if (iri && typeof window.SemPKM.openTab === 'function') {
        window.SemPKM.openTab(iri, title);
      }
      return;
    }

    var canvasBtn = target.closest('[data-wh-canvas-id]');
    if (canvasBtn) {
      e.preventDefault();
      var sessionId = canvasBtn.getAttribute('data-wh-canvas-id');
      var sessionName = canvasBtn.getAttribute('data-wh-canvas-name') || 'Spatial Canvas';
      if (typeof window.SemPKM.openCanvasTab === 'function') {
        window.SemPKM.openCanvasTab(sessionId, sessionName);
      }
      return;
    }

    var actionBtn = target.closest('[data-wh-action]');
    if (!actionBtn) return;
    var action = actionBtn.getAttribute('data-wh-action');
    if (action === 'retry-home') {
      e.preventDefault();
      if (hostEl) {
        _renderWorkspaceHomeSkeleton(hostEl);
        _loadWorkspaceHomeInto(hostEl);
      }
    } else if (action === 'refresh-home') {
      e.preventDefault();
      if (hostEl) {
        _loadWorkspaceHomeInto(hostEl);
      }
    } else if (action === 'open-daily-note') {
      e.preventDefault();
      if (typeof window.SemPKM.openTodayDailyNote === 'function') {
        window.SemPKM.openTodayDailyNote();
      }
    } else if (action === 'quick-capture') {
      e.preventDefault();
      if (typeof window.SemPKM.openQuickCapture === 'function') {
        window.SemPKM.openQuickCapture();
      } else if (typeof window.SemPKM.showTypePicker === 'function') {
        window.SemPKM.showTypePicker();
      }
    } else if (action === 'new-note') {
      e.preventDefault();
      var typeIri = actionBtn.getAttribute('data-type-iri') || '';
      if (typeof window.SemPKM.openQuickCapture === 'function') {
        window.SemPKM.openQuickCapture(typeIri ? { typeIri: typeIri } : {});
      } else if (typeof window.SemPKM.showTypePicker === 'function') {
        window.SemPKM.showTypePicker();
      }
    } else if (action === 'open-canvas') {
      e.preventDefault();
      if (typeof window.SemPKM.openCanvasTab === 'function') {
        window.SemPKM.openCanvasTab();
      }
    } else if (action === 'import-vault') {
      e.preventDefault();
      if (typeof window.SemPKM.openImportTab === 'function') {
        window.SemPKM.openImportTab();
      } else if (typeof htmx !== 'undefined') {
        htmx.ajax('GET', '/browser/import', { target: '#app-content', swap: 'innerHTML' });
        history.pushState({}, '', '/browser/import');
      } else {
        window.location.href = '/browser/import';
      }
    }
  }

  function _loadWorkspaceHomeInto(el) {
    if (!el) return;
    var state = el._whState;
    if (!state) {
      state = { disposed: false, abort: null, seq: 0, timeoutId: null };
      el._whState = state;
    }
    if (state.disposed) return;

    // Abort any prior in-flight load for this specific watermark element
    if (state.abort) {
      try { state.abort.abort(); } catch (_) {}
      state.abort = null;
    }
    if (state.timeoutId) {
      clearTimeout(state.timeoutId);
      state.timeoutId = null;
    }

    var seq = ++state.seq;
    var controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    state.abort = controller;

    if (controller) {
      state.timeoutId = setTimeout(function () {
        if (state.seq === seq && state.abort === controller) {
          try { controller.abort(); } catch (_) {}
          if (!state.disposed) {
            _renderWorkspaceHomeError(el, 'Loading Workspace Home timed out. Check your connection and retry.');
          }
        }
      }, _HOME_FETCH_TIMEOUT_MS);
    }

    var clearTimers = function () {
      if (state.timeoutId) {
        clearTimeout(state.timeoutId);
        state.timeoutId = null;
      }
      if (state.abort === controller) {
        state.abort = null;
      }
    };

    var fetchOpts = {
      method: 'GET',
      credentials: 'same-origin',
      headers: {
        'HX-Request': 'true',
        'Accept': 'text/html'
      }
    };
    if (controller) {
      fetchOpts.signal = controller.signal;
    }

    // Use direct fetch instead of htmx.ajax() so concurrent boot-time htmx.ajax
    // requests on document.body (which share htmx's single-slot "last" queue)
    // can never drop /browser/home, and HTTP 4xx/5xx errors always show fallback UI.
    var fetchFn = typeof window.fetch === 'function' ? window.fetch.bind(window) : fetch;
    return fetchFn('/browser/home', fetchOpts)
      .then(function (resp) {
        if (state.disposed || state.seq !== seq) return null;
        if (!resp) {
          throw new Error('No response from server.');
        }
        if (resp.status === 401) {
          clearTimers();
          _renderWorkspaceHomeError(el, 'Your session has expired. Please sign in again.', true);
          return null;
        }
        if (!resp.ok) {
          var httpErr = new Error('Server returned HTTP ' + resp.status + '.');
          httpErr.status = resp.status;
          throw httpErr;
        }
        if (resp.redirected && resp.url && resp.url.indexOf('/login.html') !== -1) {
          clearTimers();
          _renderWorkspaceHomeError(el, 'Your session has expired. Please sign in again.', true);
          return null;
        }
        return resp.text();
      })
      .then(function (html) {
        clearTimers();
        if (html === null || state.disposed || state.seq !== seq) return;
        var trimmed = String(html || '').trim();
        if (!trimmed) {
          _renderWorkspaceHomeError(el, 'Workspace Home returned an empty response.');
          return;
        }
        // Guard against full-page auth redirects being injected into the watermark pane
        if (/^<!doctype\s+html/i.test(trimmed) || /^<html[\s>]/i.test(trimmed)) {
          _renderWorkspaceHomeError(el, 'Your session has expired. Please sign in again.', true);
          return;
        }
        el.innerHTML = trimmed;
        if (window.htmx && typeof window.htmx.process === 'function') {
          try { window.htmx.process(el); } catch (_) {}
        }
        if (window.lucide && typeof window.lucide.createIcons === 'function') {
          window.lucide.createIcons({ root: el });
        }
      })
      .catch(function (err) {
        clearTimers();
        if (state.disposed || state.seq !== seq) return;
        if (err && err.name === 'AbortError') return;
        _renderWorkspaceHomeError(el, (err && err.message) ? err.message : 'Unable to load Workspace Home.');
      });
  }

  function refreshWorkspaceHome() {
    if (_homeRefreshTimer) clearTimeout(_homeRefreshTimer);
    _homeRefreshTimer = setTimeout(function () {
      _homeRefreshTimer = null;
      _forEachHomeEl(function (el) {
        if (el && el.isConnected && (!el._whState || !el._whState.disposed)) {
          _loadWorkspaceHomeInto(el);
        }
      });
    }, 200);
  }

  // Keep Workspace Home fresh when objects, favorites, or canvases change
  ['sempkm:command-executed', 'sempkm:event-undone', 'sempkm:canvas-saved'].forEach(function (evtName) {
    document.addEventListener(evtName, refreshWorkspaceHome);
  });
  if (document.body) {
    document.body.addEventListener('favoritesRefreshed', refreshWorkspaceHome);
  }

  // -----------------------------------------------------------------------
  // Initialization
  // -----------------------------------------------------------------------

  function initWorkspaceLayout() {
    var container = document.getElementById('editor-groups-container');
    if (!container) return;

    if (!DockviewComponent) {
      console.error('SemPKM: DockviewComponent not available — dockview CDN may not have loaded.');
      return;
    }

    // Migration: move old sessionStorage key to localStorage if present
    var _oldSessionKey = 'sempkm_workspace_layout_dv';
    var _oldSessionData = sessionStorage.getItem(_oldSessionKey);
    if (_oldSessionData) {
      try {
        localStorage.setItem(DV_LAYOUT_KEY, _oldSessionData);
      } catch (e) {}
      sessionStorage.removeItem(_oldSessionKey);
    }

    // Create dockview — disable built-in theme so our bridge CSS variables on :root
    // aren't overridden by .dockview-theme-abyss (the default)
    var dv = new DockviewComponent(container, {
      createComponent: createComponentFn,
      defaultTabComponent: 'sempkm-tab',
      createTabComponent: createTabComponentFn,
      createWatermarkComponent: function () {
        var el = document.createElement('div');
        el.className = 'editor-empty workspace-home-host';
        el.setAttribute('data-testid', 'workspace-home');
        el._whState = { disposed: false, abort: null, seq: 0, timeoutId: null };
        _renderWorkspaceHomeSkeleton(el);
        el.addEventListener('click', _handleWorkspaceHomeClick);
        return {
          element: el,
          init: function () {
            el._whState.disposed = false;
            _trackHomeEl(el);
            // Fetch immediately on mount (no rAF gate so background tabs and
            // rapid fromJSON()/multi-group layouts never leave skeletons stuck).
            _loadWorkspaceHomeInto(el);
          },
          dispose: function () {
            var st = el._whState;
            if (st) {
              st.disposed = true;
              if (st.timeoutId) {
                clearTimeout(st.timeoutId);
                st.timeoutId = null;
              }
              if (st.abort) {
                try { st.abort.abort(); } catch (_) {}
                st.abort = null;
              }
            }
            el.removeEventListener('click', _handleWorkspaceHomeClick);
            _untrackHomeEl(el);
          }
        };
      },
      theme: { className: '' }
    });

    // Wire layout change: save to localStorage + process only newly mounted htmx containers
    dv.onDidLayoutChange(function () {
      // Guard: skip localStorage save during persona switch to prevent overwrite
      if (window.SemPKM._switchingPersona) return;
      try {
        // Filter out ephemeral create-form panels — they can't be restored after reload
        var layout = dv.toJSON();
        if (layout && layout.grid && Array.isArray(layout.panels)) {
          layout.panels = layout.panels.filter(function (p) {
            return !p.id || !p.id.startsWith('__new-object-');
          });
        }
        localStorage.setItem(DV_LAYOUT_KEY, JSON.stringify(layout));
      } catch (e) {}
      if (typeof window.htmx !== 'undefined') {
        document.querySelectorAll('.dv-content-container').forEach(function (el) {
          if (_htmxProcessedContainers) {
            if (_htmxProcessedContainers.has(el)) return;
            _htmxProcessedContainers.add(el);
          } else if (el.dataset.sempkmHtmxProcessed === '1') {
            return;
          } else {
            el.dataset.sempkmHtmxProcessed = '1';
          }
          window.htmx.process(el);
        });
      }
    });

    // Wire active panel change: dispatch sempkm:tab-activated
    // Dockview 8.x emits { panel, ... } (DockviewActivePanelChangeEvent); support both shapes.
    dv.onDidActivePanelChange(function (evtOrPanel) {
      var panel = (evtOrPanel && typeof evtOrPanel === 'object' && 'panel' in evtOrPanel)
        ? evtOrPanel.panel
        : evtOrPanel;
      if (!panel || !panel.id) return;
      var params = panel.params || {};
      var isObjectTab = !params.isView && !params.isSpecial;
      var groupId = panel.group ? panel.group.id : null;
      document.dispatchEvent(new CustomEvent('sempkm:tab-activated', {
        detail: { tabId: panel.id, groupId: groupId, isObjectTab: isObjectTab }
      }));

      // Cancel any in-flight right-pane fetches from a previously active tab
      if (_rightPaneActivationAbort) {
        _rightPaneActivationAbort.abort();
        _rightPaneActivationAbort = null;
      }

      if (isObjectTab && !panel.id.startsWith('__new-object-')) {
        var targetIri = (params && params.iri) || panel.id;
        if (typeof window.SemPKM.refreshRightPane === 'function') {
          window.SemPKM.refreshRightPane(targetIri);
        } else if (typeof window.SemPKM.refreshRightPaneSection === 'function') {
          _rightPaneActivationAbort = new AbortController();
          var sig = _rightPaneActivationAbort.signal;
          window.SemPKM.refreshRightPaneSection(targetIri, 'relations', sig);
          window.SemPKM.refreshRightPaneSection(targetIri, 'lint', sig);
          window.SemPKM.refreshRightPaneSection(targetIri, 'comments', sig);
        }
      } else {
        // Non-object or create-form tabs have no object yet — show unified empty state
        if (typeof window.SemPKM.showRightPaneEmpty === 'function') {
          window.SemPKM.showRightPaneEmpty();
        } else {
          var emptyMsg = '<div class="right-empty">No object selected</div>';
          ['relations-content', 'lint-content', 'comments-content'].forEach(function(id) {
            var el = document.getElementById(id);
            if (el) el.innerHTML = emptyMsg;
          });
        }
      }
      if (layout) layout.activeGroupId = groupId;

      // Update URL to reflect active tab (skip ephemeral create-form tabs)
      if (_historyReady && !_navigatingFromHistory && !panel.id.startsWith('__new-object-')) {
        var url = new URL(window.location.href);
        url.searchParams.set('tab', panel.id);
        history.pushState({ tabId: panel.id }, '', url.pathname + url.search);
      }

      // Apply type-aware tab accent color per-group (not container-level)
      var meta = _tabMeta[panel.id];
      var accentColor = (meta && meta.typeColor) ? meta.typeColor : '';
      var groupEl = panel.group ? panel.group.element : null;
      if (groupEl) {
        groupEl.style.setProperty('--tab-accent-color', accentColor || '');
      }
      // Propagate accent to right pane so sidebar panels inherit the active tab's color
      var rightPane = document.getElementById('right-pane');
      if (rightPane) {
        rightPane.style.setProperty('--tab-accent-color', accentColor || '');
      }
    });

    // Wire panel remove: capture closed-tab metadata + dispatch sempkm:tabs-empty
    dv.onDidRemovePanel(function (panel) {
      // Capture metadata for closed-tab recovery BEFORE _tabMeta is cleaned up.
      // panel is the removed IDockviewPanel — it still has id, params, title.
      if (panel && panel.id && !panel.id.startsWith('__new-object-')) {
        var component = '';
        var params = {};
        // Try view.contentComponent first; fall back to inference from params
        if (panel.view && panel.view.contentComponent) {
          component = panel.view.contentComponent;
        }
        if (panel.params) {
          params = Object.assign({}, panel.params);
          if (!component) {
            // Infer component from params flags
            if (params.isView) component = 'view-panel';
            else if (params.isSpecial) component = 'special-panel';
            else component = 'object-editor';
          }
        }
        var meta = _tabMeta[panel.id];
        var label = (meta && meta.label) ? meta.label : (panel.title || panel.id);

        _closedTabStack.push({
          id: panel.id,
          component: component,
          params: params,
          label: label
        });
        if (_closedTabStack.length > _CLOSED_TAB_MAX) {
          _closedTabStack.shift();
        }
      }

      var hasObjectPanel = dv.panels.some(function (p) {
        return p.params && !p.params.isView && !p.params.isSpecial;
      });
      if (!hasObjectPanel) {
        document.dispatchEvent(new CustomEvent('sempkm:tabs-empty'));
      }
    });

    // Restore saved layout or build default (localStorage, with sessionStorage migration fallback)
    var saved = null;
    try {
      var raw = localStorage.getItem(DV_LAYOUT_KEY);
      if (raw) saved = JSON.parse(raw);
    } catch (e) {}

    if (saved) {
      try {
        // Strip ephemeral create-form panels that can't be restored
        if (Array.isArray(saved.panels)) {
          saved.panels = saved.panels.filter(function (p) {
            return !p.id || !p.id.startsWith('__new-object-');
          });
        }
        dv.fromJSON(saved);
      } catch (err) {
        console.warn('SemPKM: saved dockview layout incompatible, rebuilding.', err);
        localStorage.removeItem(DV_LAYOUT_KEY);
        // Do NOT call dv.clear() -- causes second "Invalid grid element" error
        buildDefaultLayout(dv);
      }
    } else {
      buildDefaultLayout(dv);
    }

    // Belt-and-suspenders: also save on beforeunload
    window.addEventListener('beforeunload', function () {
      if (window.SemPKM._sempkmSkipLayoutSave) return;
      try {
        localStorage.setItem(DV_LAYOUT_KEY, JSON.stringify(dv.toJSON()));
      } catch (e) {}
    });

    // Export
    window.SemPKM._dockview = dv;
    layout = new WorkspaceLayout();
    layout._dv = dv;
    window.SemPKM._workspaceLayout = layout;
    window.SemPKM._tabMeta = _tabMeta;

    // ---- History API: popstate handler for back/forward navigation ----
    window.addEventListener('popstate', function (e) {
      var state = e.state;
      if (!state || !state.tabId) {
        // No tab in state — might be the initial empty state or a non-tab entry.
        // Remove ?tab= from the URL if present (user went back past all tabs).
        var curUrl = new URL(window.location.href);
        if (curUrl.searchParams.has('tab')) {
          curUrl.searchParams.delete('tab');
          history.replaceState(null, '', curUrl.pathname + (curUrl.search || ''));
        }
        return;
      }
      var panel = dv.getGroupPanel(state.tabId);
      if (panel) {
        _navigatingFromHistory = true;
        panel.api.setActive();
        _navigatingFromHistory = false;
      } else {
        // Panel was closed — clean up stale ?tab= from URL
        var url = new URL(window.location.href);
        url.searchParams.delete('tab');
        history.replaceState(null, '', url.pathname + (url.search || ''));
      }
    });

    // ---- Enable history tracking now that layout restore is complete ----
    _historyReady = true;

    // Set initial history state via replaceState (not pushState) so the current
    // active tab is recorded without adding a new history entry.
    if (dv.activePanel && !dv.activePanel.id.startsWith('__new-object-')) {
      var initUrl = new URL(window.location.href);
      initUrl.searchParams.set('tab', dv.activePanel.id);
      history.replaceState({ tabId: dv.activePanel.id }, '', initUrl.pathname + initUrl.search);
    }
  }

  // -----------------------------------------------------------------------
  // Public API functions
  // -----------------------------------------------------------------------

  /**
   * Returns the content container of the active dockview panel.
   * Replaces all hard-coded document.getElementById('editor-area') calls.
   */
  function getActiveEditorArea() {
    var dv = window.SemPKM._dockview;
    if (dv && dv.activePanel && dv.activePanel.view && dv.activePanel.view.content) {
      return dv.activePanel.view.content.element;
    }
    return null;
  }

  /**
   * Split the editor to the right, duplicating the active panel's content.
   */
  function splitRight(groupId) {
    var dv = window.SemPKM._dockview;
    if (!dv) return;
    var activePanel = dv.activePanel;
    if (!activePanel) {
      // No active panel: ensure a left group exists, then create a split group to the right
      if (dv.groups.length === 0) {
        dv.addGroup();
      }
      dv.addGroup({ direction: 'right' });
      return;
    }
    var newId = activePanel.id + '-split-' + Date.now();
    _tabMeta[newId] = Object.assign({}, _tabMeta[activePanel.id] || {}, { dirty: false });
    dv.addPanel({
      id: newId,
      component: activePanel.view.contentComponent,
      params: Object.assign({}, activePanel.params),
      title: activePanel.title,
      position: { referencePanel: activePanel.id, direction: 'right' }
    });
  }

  /**
   * Focus an editor group by id.
   * With dockview, groups are implicit -- backward-compat stub.
   */
  function setActiveGroup(groupId) {
    if (layout) layout.activeGroupId = groupId;
  }

  /**
   * Switch to a tab (panel) within a group.
   */
  function switchTabInGroup(tabId, groupId) {
    var dv = window.SemPKM._dockview;
    if (!dv) return;
    var panel = dv.getGroupPanel(tabId);
    if (panel) panel.api.setActive();
  }

  /**
   * Close a tab (panel).
   */
  function closeTabInGroup(tabId, groupId) {
    var dv = window.SemPKM._dockview;
    if (!dv) return;
    var panel = dv.getGroupPanel(tabId);
    if (panel) panel.api.close();
    delete _tabMeta[tabId];
  }

  /**
   * No-op stub -- dockview renders tab bars natively.
   * Tab metadata updates happen via window._tabMeta[panelId].
   */
  function renderGroupTabBar(group) {
    // no-op stub
  }

  /**
   * Load a tab in a group -- delegate to switchTabInGroup for backward compat.
   */
  function loadTabInGroup(groupId, tabId) {
    switchTabInGroup(tabId, groupId);
  }

  /**
   * Close all other tabs in a group, keeping only keepTabId.
   */
  function closeOtherTabsInGroup(keepTabId, groupId) {
    var dv = window.SemPKM._dockview;
    if (!dv) return;
    var toClose = dv.panels.filter(function (p) { return p.id !== keepTabId; });
    toClose.forEach(function (p) {
      p.api.close();
      delete _tabMeta[p.id];
    });
  }

  // -----------------------------------------------------------------------
  // Tab context menu
  // -----------------------------------------------------------------------

  function showTabContextMenu(e, tabId, groupId) {
    e.preventDefault();
    e.stopPropagation();

    // Remove any existing context menu
    var existing = document.getElementById('tab-context-menu');
    if (existing) existing.remove();

    var menu = document.createElement('div');
    menu.id = 'tab-context-menu';
    menu.className = 'context-menu';

    var items = [
      { label: 'Close', action: function () { closeTabInGroup(tabId, groupId); } },
      { label: 'Close Others', action: function () { closeOtherTabsInGroup(tabId, groupId); } },
      { label: '---' },
      { label: 'Split Right', action: function () { splitRight(groupId); } }
    ];

    items.forEach(function (item) {
      if (item.label === '---') {
        var sep = document.createElement('div');
        sep.className = 'context-menu-separator';
        menu.appendChild(sep);
        return;
      }
      var li = document.createElement('div');
      li.className = 'context-menu-item';
      li.textContent = item.label;
      if (item.action) {
        li.addEventListener('click', function () {
          item.action();
          menu.remove();
        });
      }
      menu.appendChild(li);
    });

    document.body.appendChild(menu);
    var menuRect = menu.getBoundingClientRect();
    var x = Math.min(e.clientX, window.innerWidth - menuRect.width - 8);
    var y = Math.min(e.clientY, window.innerHeight - menuRect.height - 8);
    menu.style.left = x + 'px';
    menu.style.top = y + 'px';

    function dismissClick(e2) {
      if (!menu.contains(e2.target)) {
        menu.remove();
        document.removeEventListener('click', dismissClick);
        document.removeEventListener('keydown', dismissKey);
      }
    }

    function dismissKey(e2) {
      if (e2.key === 'Escape') {
        menu.remove();
        document.removeEventListener('click', dismissClick);
        document.removeEventListener('keydown', dismissKey);
      }
    }

    setTimeout(function () {
      document.addEventListener('click', dismissClick);
      document.addEventListener('keydown', dismissKey);
    }, 0);
  }

  // -----------------------------------------------------------------------
  // Utilities
  // -----------------------------------------------------------------------

  function _escapeHtml(str) {
    if (!str) return '';
    var div = document.createElement('div');
    div.appendChild(document.createTextNode(String(str)));
    return div.innerHTML;
  }

  function _escapeJs(str) {
    if (!str) return '';
    return String(str).replace(/\\/g, '\\\\').replace(/'/g, "\\'");
  }

  // -----------------------------------------------------------------------
  // Closed-tab recovery
  // -----------------------------------------------------------------------

  /**
   * Reopen the most recently closed tab. Pops from _closedTabStack and
   * dispatches to the correct opener based on the component type.
   * If the tab is already open (user reopened it manually), skips it
   * and tries the next entry.
   */
  function reopenClosedTab() {
    var dv = window.SemPKM._dockview;
    if (!dv) return;

    while (_closedTabStack.length > 0) {
      var entry = _closedTabStack.pop();

      // Skip if the tab is already open
      var existing = dv.panels.find(function (p) { return p.id === entry.id; });
      if (existing) {
        existing.api.setActive();
        continue;
      }

      var S = window.SemPKM;
      var p = entry.params || {};

      if (entry.component === 'object-editor') {
        if (typeof S.openTab === 'function') {
          S.openTab(entry.id, entry.label, p.mode);
        }
        return;
      }

      if (entry.component === 'view-panel') {
        if (typeof S.openViewTab === 'function') {
          S.openViewTab(p.viewId, entry.label, p.viewType);
        }
        return;
      }

      if (entry.component === 'special-panel') {
        var st = p.specialType;
        if (st === 'docs' && typeof S.openDocsTab === 'function') {
          S.openDocsTab();
        } else if (st === 'canvas' && typeof S.openCanvasTab === 'function') {
          S.openCanvasTab(p.sessionId, entry.label);
        } else if (st === 'dashboard' && typeof S.openDashboardTab === 'function') {
          S.openDashboardTab(p.dashboardId, entry.label);
        } else if (st === 'dashboard-builder' && typeof S.openDashboardBuilderTab === 'function') {
          S.openDashboardBuilderTab(p.dashboardId);
        } else if (st === 'workflow' && typeof S.openWorkflowTab === 'function') {
          S.openWorkflowTab(p.workflowId, entry.label);
        } else if (st === 'workflow-builder' && typeof S.openWorkflowBuilderTab === 'function') {
          S.openWorkflowBuilderTab(p.workflowId);
        } else if (st === 'generic-view' && typeof S.openGenericViewTab === 'function') {
          S.openGenericViewTab(p.renderer, p.scopeQuery, null, p.selectedType);
        } else if (st === 'app-page' && typeof S.openAppPageTab === 'function') {
          S.openAppPageTab(p.appId, p.pageId, entry.label);
        } else if (st === 'app-view' && typeof S.openAppViewTab === 'function') {
          S.openAppViewTab(p.appId, p.viewId, entry.label);
        } else if (st === 'catalog' && typeof S.openCatalogTab === 'function') {
          S.openCatalogTab();
        } else if (st === 'catalog-detail' && typeof S.openCatalogDetailTab === 'function') {
          S.openCatalogDetailTab(p.appId, entry.label);
        } else if (st === 'vfs' && typeof S.openVfsTab === 'function') {
          S.openVfsTab();
        } else if (st === 'import' && typeof S.openImportTab === 'function') {
          S.openImportTab();
        } else if (st === 'rdf-import' && typeof S.openRdfImportTab === 'function') {
          S.openRdfImportTab();
        } else if (st === 'ontology' && typeof S.openOntologyTab === 'function') {
          S.openOntologyTab();
        } else {
          // Unknown special type — can't reopen
          continue;
        }
        return;
      }

      // Unknown component type — skip and try next
    }
  }

  // -----------------------------------------------------------------------
  // Window exports
  // -----------------------------------------------------------------------

  window.SemPKM._workspaceLayout = null;  // set by initWorkspaceLayout()
  window.SemPKM._dockview = null;          // set by initWorkspaceLayout()
  window.SemPKM._tabMeta = {};             // set by initWorkspaceLayout()
  window.SemPKM.getActiveEditorArea = getActiveEditorArea;
  window.SemPKM.splitRight = splitRight;
  window.SemPKM.setActiveGroup = setActiveGroup;
  window.SemPKM.initWorkspaceLayout = initWorkspaceLayout;
  window.SemPKM.switchTabInGroup = switchTabInGroup;
  window.SemPKM.closeTabInGroup = closeTabInGroup;
  window.SemPKM.renderGroupTabBar = renderGroupTabBar;
  window.SemPKM.loadTabInGroup = loadTabInGroup;
  window.SemPKM.reopenClosedTab = reopenClosedTab;
  window.SemPKM.refreshWorkspaceHome = refreshWorkspaceHome;


})();
