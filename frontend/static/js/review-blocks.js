/**
 * review-blocks.js — the "periods" block (open or start this week's object) and
 * the "fields" block (edit the open object's properties in place).
 */
(function () {
  'use strict';
  window.SemPKM = window.SemPKM || {};
  if (window.SemPKM.initReviewBlocks) return;

  var TITLE = 'http://purl.org/dc/terms/title';

  function today() {
    var d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }

  function send(command) {
    return window.apiFetch('/api/commands', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify([command]),
      keepalive: true,
      silent: true
    }).then(function (r) { return r.json(); }).then(function (data) { return data.results[0].iri; });
  }

  function announce(root) {
    document.dispatchEvent(new CustomEvent('sempkm:items-changed', { detail: { source: root } }));
  }

  function init(root) {
    if (root.dataset.reviewReady) return;
    root.dataset.reviewReady = '1';
    var isFields = root.dataset.reviewBlock === 'fields';
    var iri = root.dataset.objectIri;
    var queue = Promise.resolve();
    var pending = 0;

    function load() {
      var url = root.dataset.blockUrl;
      if (!isFields) url += '?date=' + today();
      return window.apiFetch(url, { silent: true }).then(function (r) { return r.text(); }).then(function (html) {
        // Never replace text the person is typing or that is still being saved.
        if (pending || (isFields && root.contains(document.activeElement))) return;
        root.innerHTML = html;
        root.querySelectorAll('textarea').forEach(grow);
      }).catch(function () {
        if (!root.querySelector('textarea, button')) root.innerHTML = '<div class="dashboard-block-error">Could not load this. Reopen the tab to try again.</div>';
      });
    }

    function grow(el) {
      el.style.height = 'auto';
      if (el.scrollHeight) el.style.height = el.scrollHeight + 2 + 'px';
    }

    // Saves run one at a time, so a slow one cannot land after a newer one.
    // Ticks and prompts appear nowhere else on the page, so only ratings reload the other blocks.
    function save(command, onSaved, shownElsewhere) {
      pending++;
      queue = queue.then(command).then(send).then(function (saved) {
        pending--;
        status('Saved');
        if (onSaved) onSaved(saved);
        if (pending) return;
        if (shownElsewhere) announce(root);
        if (iri && window.SemPKM.refreshObjectProperties) window.SemPKM.refreshObjectProperties(iri);
      }).catch(function (err) {
        pending--;
        console.error('review-blocks: save failed', err);
        status('Could not save the last change. Edit it again to retry.');
      });
    }

    function status(text) {
      var el = root.querySelector('[data-fields-status]');
      if (el) el.textContent = text;
    }

    function patch(property, value, target) {
      var properties = {};
      properties[property] = value;
      return { command: 'object.patch', params: { iri: target || iri, properties: properties } };
    }

    root.addEventListener('input', function (e) { if (e.target.matches('textarea')) grow(e.target); });

    root.addEventListener('change', function (e) {
      var el = e.target;
      if (el.matches('[data-field-check]')) {
        var property = el.dataset.fieldCheck;
        save(function () {
          return patch(property, Array.prototype.filter.call(root.querySelectorAll('[data-field-check]:checked'), function (c) {
            return c.dataset.fieldCheck === property;
          }).map(function (c) { return c.value; }));
        });
      } else if (el.matches('[data-field-rating]')) {
        save(function () { return patch(el.dataset.fieldRating, Number(el.value)); }, null, true);
      } else if (el.matches('[data-field-text]')) {
        save(function () { return patch(el.dataset.fieldText, el.value.trim() || []); });
      } else if (el.matches('[data-field-question]')) {
        var spec = JSON.parse(root.dataset.answers);
        save(function () {
          if (el.dataset.answerIri) return patch(spec.answer_property, el.value.trim() || [], el.dataset.answerIri);
          var properties = {};
          properties[TITLE] = el.dataset.fieldQuestion;
          properties[spec.link_property] = iri;
          if (el.value.trim()) properties[spec.answer_property] = el.value.trim();
          return { command: 'object.create', params: { type: spec.item_class, properties: properties } };
        }, function (saved) { if (!el.dataset.answerIri) el.dataset.answerIri = saved; });
      }
    });

    root.addEventListener('click', function (e) {
      var button = e.target.closest('[data-period-create]');
      if (!button) return;
      var plan = JSON.parse(button.dataset.periodCreate);
      root.querySelectorAll('[data-period-create]').forEach(function (b) { b.disabled = true; });
      // Longest period first, so each new object can link to the one above it.
      plan.create.reduce(function (before, step) {
        return before.then(function (parent) {
          var properties = Object.assign({}, step.properties);
          if (parent && step.parent_property) properties[step.parent_property] = parent;
          return send({ command: 'object.create', params: { type: step.type, properties: properties } });
        });
      }, Promise.resolve(plan.parent)).then(function (created) {
        announce(root);
        window.SemPKM.openTab(created, plan.title, 'read');
      }).catch(function (err) {
        console.error('review-blocks: create failed', err);
        if (window.SemPKM.showToast) window.SemPKM.showToast('Could not start ' + plan.title + '. Try again.', 5000);
      }).then(load);
    });

    function onChanged(e) {
      if (!root.isConnected) {
        document.removeEventListener('objectSaved', onChanged);
        document.removeEventListener('visibilitychange', onChanged);
        return;
      }
      if (!document.hidden) load();
    }
    document.addEventListener('objectSaved', onChanged);
    document.addEventListener('visibilitychange', onChanged);
    load();
  }

  window.SemPKM.initReviewBlocks = function (scope) {
    (scope || document).querySelectorAll('[data-review-block]').forEach(init);
  };
})();
