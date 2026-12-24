/**
 * quick-entry.js — the "quick-entry" dashboard block.
 *
 * Each box creates one object from the typed title plus the block's fixed values,
 * then shows a link to it.
 */
(function () {
  'use strict';
  window.SemPKM = window.SemPKM || {};
  if (window.SemPKM.initQuickEntry) return;

  var TITLE = 'http://purl.org/dc/terms/title';

  function today() {
    var d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }

  function init(root) {
    if (root.dataset.quickEntryReady) return;
    root.dataset.quickEntryReady = '1';

    root.addEventListener('submit', function (e) {
      if (!e.target.matches('[data-quick-entry-form]')) return;
      e.preventDefault();
      var form = e.target;
      var entry = JSON.parse(form.dataset.entry);
      var input = form.querySelector('input');
      var status = form.parentNode.querySelector('[data-quick-entry-status]');
      var title = input.value.trim();
      if (!title) return;
      var props = Object.assign({}, entry.properties);
      props[entry.title_property || TITLE] = title;
      if (entry.link_property && root.dataset.entryLink) props[entry.link_property] = root.dataset.entryLink;
      if (entry.date_property) props[entry.date_property] = today();
      input.value = '';

      window.apiFetch('/api/commands', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify([{ command: 'object.create', params: { type: entry.item_class, properties: props } }]),
        silent: true
      }).then(function (r) { return r.json(); }).then(function (data) {
        var link = document.createElement('button');
        link.type = 'button';
        link.className = 'tasklist-title';
        link.dataset.action = 'open-tab';
        link.dataset.iri = data.results[0].iri;
        link.dataset.label = title;
        link.textContent = title;
        status.replaceChildren('Added ', link);
        document.dispatchEvent(new CustomEvent('sempkm:items-changed', { detail: { source: root } }));
      }).catch(function (err) {
        console.error('quick-entry: save failed', err);
        // Give the text back unless the person has already started the next one.
        if (!input.value) input.value = title;
        status.textContent = 'Could not save "' + title + '". Try again.';
      });
    });
  }

  window.SemPKM.initQuickEntry = function (scope) {
    (scope || document).querySelectorAll('[data-quick-entry]').forEach(init);
  };
})();
