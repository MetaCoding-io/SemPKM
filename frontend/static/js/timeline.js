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

  var _commandHandler = null;
  var _scopeHandler = null;

  function _initGantt(containerId, dataUrl) {
    if (_commandHandler) {
      document.removeEventListener('sempkm:command-executed', _commandHandler);
      _commandHandler = null;
    }
    if (_scopeHandler) {
      document.removeEventListener('sempkm:scope-changed', _scopeHandler);
      _scopeHandler = null;
    }

    var currentDataUrl = dataUrl;

    apiFetch(currentDataUrl, { credentials: 'include', silent: true })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var el = document.getElementById(containerId);
        if (!el) return;

        var tasks = data.tasks || [];
        if (tasks.length === 0) {
          el.innerHTML = '<div class="view-empty-state"><p>No tasks with dates found</p></div>';
          if (typeof SemPKM.debug === 'function') SemPKM.debug('timeline', 'no tasks to render');
          return;
        }

        var ganttTasks = _mapTasks(tasks);
        var availableHeight = el.clientHeight > 120 ? el.clientHeight : 'auto';
        var lastDateChangeAt = 0;

        var gantt = new Gantt('#' + containerId, ganttTasks, {
          view_mode: 'Week',
          view_mode_select: true,
          bar_height: 30,
          readonly_progress: true,
          scroll_to: 'today',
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

        SemPKM._sempkmTimeline = gantt;

        if (typeof SemPKM.debug === 'function') {
          SemPKM.debug('timeline', 'rendered with', ganttTasks.length,
            'tasks,', (data.dependency_count || 0), 'dependencies');
        }

        function onDocClick(e) {
          var pw = el.querySelector('.popup-wrapper');
          if (pw && !pw.classList.contains('hide') && !pw.contains(e.target) && !e.target.closest('.bar-wrapper')) {
            gantt.hide_popup();
          }
        }
        function onDocKeydown(e) {
          if (e.key === 'Escape') {
            var pw = el.querySelector('.popup-wrapper');
            if (pw && !pw.classList.contains('hide')) {
              gantt.hide_popup();
            }
          }
        }
        document.addEventListener('click', onDocClick);
        document.addEventListener('keydown', onDocKeydown);

        function _reloadTasks(url) {
          apiFetch(url, { credentials: 'include', silent: true })
            .then(function (r) { return r.json(); })
            .then(function (nextData) {
              if (!document.getElementById(containerId)) return;
              var nextTasks = _mapTasks(nextData.tasks || []);
              if (nextTasks.length > 0 && typeof gantt.refresh === 'function') {
                gantt.refresh(nextTasks);
              }
            })
            .catch(function (err) {
              console.error('[timeline] refresh failed:', err);
            });
        }

        _commandHandler = function () {
          _reloadTasks(currentDataUrl);
        };
        document.addEventListener('sempkm:command-executed', _commandHandler);

        _scopeHandler = function (e) {
          var detail = e.detail || {};
          var ownPanel = el.closest('.dv-panel');
          var ownPanelId = ownPanel ? (ownPanel.id || '') : '';
          if (detail.sourcePanel && detail.sourcePanel === ownPanelId) return;

          var baseUrl = dataUrl.replace(/[&?]scope_query=[^&]*/g, '');
          var sep = baseUrl.indexOf('?') === -1 ? '?' : '&';
          currentDataUrl = detail.scopeQuery
            ? baseUrl + sep + 'scope_query=' + encodeURIComponent(detail.scopeQuery)
            : baseUrl;

          el.classList.add('scope-syncing');
          setTimeout(function () { el.classList.remove('scope-syncing'); }, 300);
          _reloadTasks(currentDataUrl);
        };
        document.addEventListener('sempkm:scope-changed', _scopeHandler);

        if (typeof SemPKM.registerCleanup === 'function') {
          SemPKM.registerCleanup(containerId, function () {
            document.removeEventListener('click', onDocClick);
            document.removeEventListener('keydown', onDocKeydown);
            if (_commandHandler) {
              document.removeEventListener('sempkm:command-executed', _commandHandler);
              _commandHandler = null;
            }
            if (_scopeHandler) {
              document.removeEventListener('sempkm:scope-changed', _scopeHandler);
              _scopeHandler = null;
            }
            if (SemPKM._sempkmTimeline === gantt) {
              SemPKM._sempkmTimeline = null;
            }
          });
        }
      })
      .catch(function (err) {
        console.error('[timeline] data fetch failed:', err);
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
