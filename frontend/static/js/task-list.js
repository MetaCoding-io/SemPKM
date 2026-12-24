/**
 * task-list.js — the "task-list" dashboard block.
 *
 * The server renders every tab for the viewer's LOCAL date. Each change is one
 * command, after which the list reloads, so it only ever shows what was stored.
 */
(function () {
  'use strict';
  window.SemPKM = window.SemPKM || {};
  if (window.SemPKM.initTaskList) return;

  var TITLE = 'http://purl.org/dc/terms/title';

  function today() {
    var d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }

  function init(root) {
    if (root.dataset.taskReady) return;
    root.dataset.taskReady = '1';
    var config = JSON.parse(root.dataset.taskConfig);
    var home = config.default_tab || 'today';
    var tab = home;
    var loadSeq = 0;
    var saving = 0;

    function draft() { return root.querySelector('[data-task-add] input'); }

    function showTab(key) {
      if (!root.querySelector('[data-task-panel="' + key + '"]')) key = 'today';
      tab = key;
      root.querySelectorAll('[data-task-tab]').forEach(function (b) {
        b.setAttribute('aria-selected', String(b.dataset.taskTab === key));
      });
      root.querySelectorAll('[data-task-panel]').forEach(function (p) { p.hidden = p.dataset.taskPanel !== key; });
    }

    function load() {
      var seq = ++loadSeq;
      return window.apiFetch(root.dataset.taskUrl + (root.dataset.taskUrl.indexOf('?') < 0 ? '?' : '&') + 'date=' + today(), { silent: true })
        .then(function (r) { return r.text(); })
        .then(function (html) {
          if (seq !== loadSeq) return;
          var old = draft();
          var text = old ? old.value : '';
          var typing = old && document.activeElement === old;
          root.innerHTML = html;
          showTab(tab);
          if (draft()) {
            draft().value = text;
            if (typing) draft().focus();
          }
        })
        .catch(function () {
          if (seq === loadSeq) root.innerHTML = '<div class="dashboard-block-error">Could not load the list.</div>';
        });
    }

    function send(command) {
      saving++;
      return window.apiFetch('/api/commands', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify([command]),
        keepalive: true,
        silent: true
      }).then(function () { saving--; return true; }, function (err) {
        saving--;
        console.error('task-list: save failed', err);
        if (typeof window.SemPKM.showToast === 'function') {
          window.SemPKM.showToast('Could not save that change. Showing what was last saved.', 5000);
        }
        return false;
      });
    }

    // Reload once the last save in a burst lands, so quick ticks do not undo each other on screen.
    // Other blocks showing the same items (e.g. a project's progress) listen for the event.
    function settle() {
      if (saving) return;
      load();
      document.dispatchEvent(new CustomEvent('sempkm:items-changed', { detail: { source: root } }));
    }

    function patch(row, properties) {
      send({ command: 'object.patch', params: { iri: row.dataset.taskRow, properties: properties } }).then(settle);
    }

    root.addEventListener('change', function (e) {
      var row = e.target.closest('[data-task-row]');
      if (!row) return;
      var props = {};
      if (e.target.matches('[data-task-done]')) {
        props[config.done_property] = e.target.checked;
        if (config.completed_property) props[config.completed_property] = e.target.checked ? today() : [];
        row.classList.toggle('is-done', e.target.checked);
        patch(row, props);
      }
    });

    // Date boxes fire "change" on every keystroke, so save when the person leaves the box or presses Enter.
    function saveDate(el) {
      if (el.value === el.defaultValue || !el.checkValidity()) return;
      var props = {};
      props[config.date_property] = el.value || [];
      el.defaultValue = el.value;
      patch(el.closest('[data-task-row]'), props);
    }
    root.addEventListener('focusout', function (e) { if (e.target.matches('[data-task-date]')) saveDate(e.target); });
    root.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && e.target.matches('[data-task-date]')) saveDate(e.target);
    });

    root.addEventListener('submit', function (e) {
      if (!e.target.matches('[data-task-add]')) return;
      e.preventDefault();
      var input = draft();
      var title = input.value.trim();
      if (!title) return;
      var props = {};
      props[TITLE] = title;
      props[config.done_property] = false;
      if (config.add_date !== false) props[config.date_property] = today();
      if (config.link_property && root.dataset.taskLink) props[config.link_property] = root.dataset.taskLink;
      if (config.status_property) props[config.status_property] = config.active_status || 'Active';
      input.value = '';
      send({ command: 'object.create', params: { type: config.item_class, properties: props } }).then(function (ok) {
        if (!ok && draft() && !draft().value) draft().value = title;
        else if (ok) tab = home;
        settle();
      });
    });

    root.addEventListener('click', function (e) {
      var button = e.target.closest('[data-task-tab]');
      if (button) showTab(button.dataset.taskTab);
    });

    // Catch up after midnight, or after edits made in another tab.
    function onVisible() {
      if (!root.isConnected) {
        document.removeEventListener('visibilitychange', onVisible);
        document.removeEventListener('sempkm:items-changed', onChanged);
        return;
      }
      if (!document.hidden && !saving) load();
    }
    function onChanged(e) { if (e.detail.source !== root) onVisible(); }
    document.addEventListener('visibilitychange', onVisible);
    document.addEventListener('sempkm:items-changed', onChanged);
    load();
  }

  window.SemPKM.initTaskList = function (scope) {
    (scope || document).querySelectorAll('[data-task-list]').forEach(init);
  };
})();
