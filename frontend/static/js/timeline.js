/**
 * timeline.js — Timeline / Gantt view module.
 *
 * Extracted from timeline_view.html.
 * Exports:
 *   window.SemPKM.initTimeline(containerId, dataUrl)  — boots Frappe Gantt
 *   window.SemPKM._sempkmTimeline                     — active Gantt instance
 */

(function () {
  'use strict';

  var SemPKM = window.SemPKM = window.SemPKM || {};

  function _getLoaderConfig() {
    var cfg = document.getElementById('frappe-gantt-loader-config');
    return {
      js: (cfg && cfg.getAttribute('data-gantt-src')) || '/js/frappe-gantt.js',
      css: (cfg && cfg.getAttribute('data-gantt-css-src')) || '/css/frappe-gantt.css'
    };
  }

  function _ensureGanttCss() {
    var cfg = _getLoaderConfig();
    if (!cfg.css) return;
    if (document.querySelector('link[data-sempkm-gantt-css="1"]') || document.querySelector('link[href*="frappe-gantt"]')) {
      return;
    }
    var link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = cfg.css;
    link.setAttribute('data-sempkm-gantt-css', '1');
    document.head.appendChild(link);
  }

  function _formatDate(d) {
    if (!d) return '';
    if (d instanceof Date) {
      var yyyy = d.getFullYear();
      var mm = String(d.getMonth() + 1).padStart(2, '0');
      var dd = String(d.getDate()).padStart(2, '0');
      return yyyy + '-' + mm + '-' + dd;
    }
    return String(d).slice(0, 10);
  }

  function _patchTimelineTask(task, start, end) {
    var payload = { iri: task.id, start: _formatDate(start) };
    if (end) payload.end = _formatDate(end);

    if (typeof SemPKM.debug === 'function') {
      SemPKM.debug('timeline', 'reschedule:', task.id,
        'start=' + payload.start,
        end ? 'end=' + payload.end : '(no end)');
    }

    apiFetch('/browser/views/calendar/patch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify(payload),
      silent: true
    }).then(function (r) {
      return r.json();
    }).then(function (result) {
      if (typeof SemPKM.debug === 'function') {
        SemPKM.debug('timeline', 'reschedule persisted, event_iri:', result.event_iri);
      }
      if (typeof SemPKM.showToast === 'function') SemPKM.showToast('Task rescheduled');
      document.dispatchEvent(new CustomEvent('sempkm:command-executed'));
    }).catch(function (err) {
      console.error('[timeline] reschedule patch failed:', err);
      if (typeof SemPKM.showToast === 'function') SemPKM.showToast('Failed to save dates');
    });
  }

  function _mapTasks(tasks) {
    return (tasks || []).map(function (t) {
      return {
        id: t.id,
        name: t.name || '(untitled)',
        start: t.start,
        end: t.end,
        progress: t.progress || 0,
        dependencies: Array.isArray(t.dependencies) ? t.dependencies.join(', ') : (t.dependencies || ''),
        custom_class: t.custom_class || ''
      };
    });
  }

  function _openTaskDetail(task, gantt) {
    if (gantt && typeof gantt.hide_popup === 'function') {
      gantt.hide_popup();
    }
    if (!task || !task.id) return;
    if (typeof SemPKM.refreshRightPane === 'function') {
      SemPKM.refreshRightPane(task.id);
    }
    if (typeof SemPKM.openTab === 'function') {
      SemPKM.openTab(task.id, task.name || '');
    }
  }

  // Per-container instance registry keyed by containerId so side-by-side
  // Timeline dockview panels manage independent listeners without stomping
  // each other.
  var _instances = {};
  var _nextToken = 0;
  var _disconnectObserver = null;

  function _isAttached(containerId, el) {
    if (!el) return false;
    if (typeof el.isConnected === 'boolean' && !el.isConnected) return false;
    if (typeof document !== 'undefined' && typeof document.getElementById === 'function') {
      if (document.getElementById(containerId) !== el) return false;
    }
    return true;
  }

  function _cleanupContainer(containerId) {
    var entry = _instances[containerId];
    if (!entry) return;
    delete _instances[containerId];
    entry.destroyed = true;

    if (entry.docClickHandler) {
      document.removeEventListener('click', entry.docClickHandler);
      entry.docClickHandler = null;
    }
    if (entry.docKeydownHandler) {
      document.removeEventListener('keydown', entry.docKeydownHandler);
      entry.docKeydownHandler = null;
    }
    if (entry.commandHandler) {
      document.removeEventListener('sempkm:command-executed', entry.commandHandler);
      entry.commandHandler = null;
    }
    if (entry.scopeHandler) {
      document.removeEventListener('sempkm:scope-changed', entry.scopeHandler);
      entry.scopeHandler = null;
    }
    if (entry.gantt && SemPKM._sempkmTimeline === entry.gantt) {
      SemPKM._sempkmTimeline = null;
    }
    entry.gantt = null;

    if (_disconnectObserver && Object.keys(_instances).length === 0) {
      try { _disconnectObserver.disconnect(); } catch (_) {}
      _disconnectObserver = null;
    }
  }

  function _pruneDetachedContainers() {
    var ids = Object.keys(_instances);
    for (var i = 0; i < ids.length; i++) {
      var id = ids[i];
      var entry = _instances[id];
      if (entry && !_isAttached(id, entry.el)) {
        _cleanupContainer(id);
      }
    }
  }

  function _ensureDisconnectObserver(el) {
    if (_disconnectObserver) return;
    if (typeof MutationObserver !== 'function') return;
    var root = (typeof document !== 'undefined' && (document.body || document.documentElement)) || (el && el.parentNode);
    if (!root || typeof root !== 'object') return;
    try {
      _disconnectObserver = new MutationObserver(function () {
        _pruneDetachedContainers();
      });
      _disconnectObserver.observe(root, { childList: true, subtree: true });
    } catch (_) {
      _disconnectObserver = null;
    }
  }

  function _initGantt(containerId, dataUrl) {
    // Tear down any prior instance bound to this specific containerId only.
    _cleanupContainer(containerId);

    var token = ++_nextToken;
    var initialEl = document.getElementById(containerId);
    var entry = {
      token: token,
      containerId: containerId,
      el: initialEl,
      gantt: null,
      docClickHandler: null,
      docKeydownHandler: null,
      commandHandler: null,
      scopeHandler: null,
      destroyed: false
    };
    _instances[containerId] = entry;

    var currentDataUrl = dataUrl;

    apiFetch(currentDataUrl, { credentials: 'include', silent: true })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (_instances[containerId] !== entry || entry.destroyed) return;

        var el = document.getElementById(containerId);
        if (!el) {
          _cleanupContainer(containerId);
          return;
        }
        entry.el = el;

        var tasks = data.tasks || [];
        var gantt = null;

        if (tasks.length === 0) {
          el.innerHTML = '<div class="view-empty-state"><p>No tasks with dates found</p></div>';
          if (typeof SemPKM.debug === 'function') SemPKM.debug('timeline', 'no tasks to render');
        } else {
          var ganttTasks = _mapTasks(tasks);
          var availableHeight = el.clientHeight > 120 ? el.clientHeight : 'auto';
          var lastDateChangeAt = 0;
          // Scrolling to today shows an empty chart when every item is in the past or future.
          var todayIso = new Date().toLocaleDateString('en-CA');
          var includesToday = tasks.some(function (t) { return t.start <= todayIso; }) &&
            tasks.some(function (t) { return (t.end || t.start) >= todayIso; });

          gantt = new Gantt('#' + containerId, ganttTasks, {
            view_mode: 'Week',
            view_mode_select: true,
            bar_height: 30,
            readonly_progress: true,
            scroll_to: includesToday ? 'today' : 'start',
            today_button: true,
            popup_on: 'hover',
            container_height: availableHeight,
            on_date_change: function (task, start, end) {
              lastDateChangeAt = Date.now();
              _patchTimelineTask(task, start, end);
            },
            on_click: function (task) {
              // Suppress synthetic click immediately after drag/resize
              if (Date.now() - lastDateChangeAt < 250) return;
              _openTaskDetail(task, gantt);
            }
          });

          entry.gantt = gantt;
          SemPKM._sempkmTimeline = gantt;

          if (typeof SemPKM.debug === 'function') {
            SemPKM.debug('timeline', 'rendered with', ganttTasks.length,
              'tasks,', (data.dependency_count || 0), 'dependencies');
          }

          function onDocClick(e) {
            if (entry.destroyed || !_isAttached(containerId, el)) {
              _cleanupContainer(containerId);
              return;
            }
            var pw = el.querySelector ? el.querySelector('.popup-wrapper') : null;
            var target = e && e.target;
            var insideBar = target && typeof target.closest === 'function' ? target.closest('.bar-wrapper') : null;
            if (pw && !pw.classList.contains('hide') && !pw.contains(target) && !insideBar) {
              gantt.hide_popup();
            }
          }
          function onDocKeydown(e) {
            if (entry.destroyed || !_isAttached(containerId, el)) {
              _cleanupContainer(containerId);
              return;
            }
            if (e && e.key === 'Escape') {
              var pw = el.querySelector ? el.querySelector('.popup-wrapper') : null;
              if (pw && !pw.classList.contains('hide')) {
                gantt.hide_popup();
              }
            }
          }
          entry.docClickHandler = onDocClick;
          entry.docKeydownHandler = onDocKeydown;
          document.addEventListener('click', onDocClick);
          document.addEventListener('keydown', onDocKeydown);
        }

        function _reloadTasks(url) {
          if (entry.destroyed || !_isAttached(containerId, el)) {
            _cleanupContainer(containerId);
            return;
          }
          apiFetch(url, { credentials: 'include', silent: true })
            .then(function (r) { return r.json(); })
            .then(function (nextData) {
              if (entry.destroyed || _instances[containerId] !== entry || !_isAttached(containerId, el)) {
                _cleanupContainer(containerId);
                return;
              }
              var nextTasks = _mapTasks(nextData.tasks || []);
              if (entry.gantt) {
                if (nextTasks.length > 0 && typeof entry.gantt.refresh === 'function') {
                  entry.gantt.refresh(nextTasks);
                } else if (nextTasks.length === 0) {
                  _initGantt(containerId, url);
                }
              } else if (nextTasks.length > 0) {
                _initGantt(containerId, url);
              }
            })
            .catch(function (err) {
              console.error('[timeline] refresh failed:', err);
            });
        }

        var commandHandler = function () {
          if (entry.destroyed || !_isAttached(containerId, el)) {
            _cleanupContainer(containerId);
            return;
          }
          _reloadTasks(currentDataUrl);
        };
        entry.commandHandler = commandHandler;
        document.addEventListener('sempkm:command-executed', commandHandler);

        var scopeHandler = function (e) {
          if (entry.destroyed || !_isAttached(containerId, el)) {
            _cleanupContainer(containerId);
            return;
          }
          var detail = (e && e.detail) || {};
          var ownPanel = typeof el.closest === 'function' ? el.closest('.dv-panel') : null;
          var ownPanelId = ownPanel ? (ownPanel.id || '') : '';
          if (detail.sourcePanel && detail.sourcePanel === ownPanelId) return;

          var baseUrl = dataUrl.replace(/[&?]scope_query=[^&]*/g, '');
          var sep = baseUrl.indexOf('?') === -1 ? '?' : '&';
          currentDataUrl = detail.scopeQuery
            ? baseUrl + sep + 'scope_query=' + encodeURIComponent(detail.scopeQuery)
            : baseUrl;

          if (el.classList) {
            el.classList.add('scope-syncing');
            setTimeout(function () { el.classList.remove('scope-syncing'); }, 300);
          }
          _reloadTasks(currentDataUrl);
        };
        entry.scopeHandler = scopeHandler;
        document.addEventListener('sempkm:scope-changed', scopeHandler);

        _ensureDisconnectObserver(el);

        if (typeof SemPKM.registerCleanup === 'function') {
          SemPKM.registerCleanup(containerId, function () {
            _cleanupContainer(containerId);
          });
        }
      })
      .catch(function (err) {
        console.error('[timeline] data fetch failed:', err);
        if (_instances[containerId] === entry) {
          _cleanupContainer(containerId);
        }
        var el = document.getElementById(containerId);
        if (el) {
          el.innerHTML = '<div class="view-empty-state"><p>Failed to load timeline data.</p></div>';
        }
      });
  }

  SemPKM.initTimeline = function (containerId, dataUrl) {
    _ensureGanttCss();
    if (typeof Gantt !== 'undefined') {
      _initGantt(containerId, dataUrl);
    } else {
      var cfg = _getLoaderConfig();
      var script = document.createElement('script');
      script.src = cfg.js;
      script.onload = function () { _initGantt(containerId, dataUrl); };
      script.onerror = function () {
        console.error('[timeline] failed to load Frappe Gantt CDN');
        var el = document.getElementById(containerId);
        if (el) {
          el.innerHTML = '<div class="view-empty-state"><p>Failed to load timeline library.</p></div>';
        }
      };
      document.head.appendChild(script);
    }
  };
})();
