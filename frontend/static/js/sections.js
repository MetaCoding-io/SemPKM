/**
 * sections.js — the "sections" dashboard block (collapsible sections with tabs).
 *
 * A tab loads the first time it is shown. Which sections are open, and the tab
 * chosen in each, are remembered in this browser.
 */
(function () {
  'use strict';
  window.SemPKM = window.SemPKM || {};
  if (window.SemPKM.initSections) return;

  function init(root) {
    if (root.dataset.sectionsReady) return;
    root.dataset.sectionsReady = '1';
    var storeKey = 'sempkm_sections:' + root.dataset.sectionsUrl;
    var saved = {};
    try { saved = JSON.parse(localStorage.getItem(storeKey)) || {}; } catch (e) { saved = {}; }

    function all() { return Array.prototype.slice.call(root.querySelectorAll('[data-section]')); }

    function remember(section) {
      saved[section.dataset.sectionKey] = { open: section.open, tab: Number(section.dataset.tab || 0) };
      try { localStorage.setItem(storeKey, JSON.stringify(saved)); } catch (e) { /* private mode: not remembered */ }
    }

    function load(section) {
      var panel = section.querySelector('[data-section-panel]');
      var tab = section.dataset.tab || '0';
      var seq = String(Number(section.dataset.seq || 0) + 1);
      section.dataset.seq = seq;
      section.dataset.loaded = '1';
      window.apiFetch(root.dataset.sectionsUrl + '/' + section.dataset.section + '/' + tab + root.dataset.sectionsQuery, { silent: true })
        .then(function (r) { return r.text(); })
        .then(function (html) {
          if (section.dataset.seq !== seq) return;
          panel.innerHTML = html;
          panel.querySelectorAll('[data-section-date]').forEach(function (el) {
            var p = el.getAttribute('datetime').split('-').map(Number);
            if (p.length === 3) el.textContent = new Date(p[0], p[1] - 1, p[2]).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
          });
          if (window.htmx) window.htmx.process(panel);
        })
        .catch(function () {
          if (section.dataset.seq !== seq) return;
          delete section.dataset.loaded;
          panel.innerHTML = '<div class="dashboard-block-error">Could not load this section. Close and reopen it to try again.</div>';
        });
    }

    function selectTab(section, index) {
      section.dataset.tab = String(index);
      section.querySelectorAll('[data-section-tab]').forEach(function (b) {
        b.setAttribute('aria-selected', String(b.dataset.sectionTab === String(index)));
      });
    }

    all().forEach(function (section) {
      var state = saved[section.dataset.sectionKey];
      if (state) {
        section.open = state.open;
        if (section.querySelector('[data-section-tab="' + state.tab + '"]')) selectTab(section, state.tab);
      }
      if (section.open) load(section);
    });

    // "toggle" does not bubble, so listen in the capture phase.
    root.addEventListener('toggle', function (e) {
      if (!e.target.matches || !e.target.matches('[data-section]')) return;
      remember(e.target);
      if (e.target.open && !e.target.dataset.loaded) load(e.target);
    }, true);

    root.addEventListener('click', function (e) {
      var section = e.target.closest('[data-section]');
      var tab = e.target.closest('[data-section-tab]');
      if (tab) {
        selectTab(section, tab.dataset.sectionTab);
        remember(section);
        load(section);
        return;
      }
      var create = e.target.closest('[data-section-create]');
      if (create) window.SemPKM.showCreateFormForType(create.dataset.sectionCreate, create.textContent.trim().replace(/^New\s+/i, '') || 'item');
    });

    // Show edits made in other tabs. Closed sections reload when next opened.
    function refresh() {
      if (!root.isConnected) {
        document.removeEventListener('objectSaved', refresh);
        document.removeEventListener('sempkm:items-changed', refresh);
        document.removeEventListener('visibilitychange', onVisible);
        return;
      }
      all().forEach(function (section) {
        if (section.querySelector('.sections-embed')) return;
        if (section.open) load(section);
        else delete section.dataset.loaded;
      });
    }
    function onVisible() { if (!document.hidden) refresh(); }
    document.addEventListener('objectSaved', refresh);
    document.addEventListener('sempkm:items-changed', refresh);
    document.addEventListener('visibilitychange', onVisible);

    // Grow the dashboard cell with the content instead of scrolling inside it.
    var item = root.closest('.grid-stack-item');
    if (item && window.ResizeObserver) {
      new ResizeObserver(function () {
        var node = item.gridstackNode;
        if (!node || !node.grid || !root.offsetHeight) return;
        var rows = Math.max(1, Math.ceil((root.offsetHeight + 16) / node.grid.getCellHeight()));
        if (rows !== node.h) node.grid.update(item, { h: rows });
      }).observe(root);
    }
  }

  window.SemPKM.initSections = function (scope) {
    (scope || document).querySelectorAll('[data-sections-block]').forEach(init);
  };
})();
