/**
 * daily-checkin.js — the "daily-checkin" dashboard block.
 *
 * The server renders one day; this module asks for the viewer's LOCAL date,
 * saves each change through object.upsert, and reloads the day if a save fails
 * so the panel never shows something that was not stored.
 */
(function () {
  'use strict';
  window.SemPKM = window.SemPKM || {};
  if (window.SemPKM.initDailyCheckin) return;

  var TITLE = 'http://purl.org/dc/terms/title';

  function isoLocal(d) {
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  }

  function shiftDay(iso, delta) {
    var p = iso.split('-').map(Number);
    return isoLocal(new Date(p[0], p[1] - 1, p[2] + delta, 12));
  }

  function toast(message) {
    if (typeof window.SemPKM.showToast === 'function') window.SemPKM.showToast(message, 5000);
  }

  function init(root) {
    if (root.dataset.checkinReady) return;
    root.dataset.checkinReady = '1';
    var config = JSON.parse(root.dataset.checkinConfig);
    var queue = Promise.resolve();
    var pending = false;
    var dirty = null;
    var loadSeq = 0;
    var day = isoLocal(new Date());
    var followToday = true;

    function body() { return root.querySelector('[data-checkin-body]'); }

    function load() {
      var seq = ++loadSeq;
      return window.apiFetch(root.dataset.checkinUrl + '?date=' + day, { silent: true })
        .then(function (r) { return r.text(); })
        .then(function (html) {
          if (seq !== loadSeq) return;
          root.innerHTML = html;
          var next = root.querySelector('[data-checkin-shift="1"]');
          if (next) next.disabled = day >= isoLocal(new Date());
          var label = root.querySelector('[data-checkin-date]');
          if (label && day === isoLocal(new Date())) label.textContent = 'Today, ' + label.textContent;
          if (typeof lucide !== 'undefined') lucide.createIcons({ root: root });
        })
        .catch(function () {
          if (seq === loadSeq) root.innerHTML = '<div class="dashboard-block-error">Could not load the check-in.</div>';
        });
    }

    function send(commands, leaving) {
      return window.apiFetch('/api/commands', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(commands),
        keepalive: Boolean(leaving),
        silent: true
      });
    }

    // One save is in flight at a time; changes made meanwhile are merged into the next one.
    function save(property, value) {
      dirty = dirty || { el: body(), properties: {} };
      dirty.properties[property] = value;
      if (!pending) flush();
    }

    function command(batch) {
      var el = batch.el;
      if (!el.dataset.entryExists) {
        batch.properties[config.date_property] = el.dataset.day;
        batch.properties[TITLE] = (config.entry_title || 'Check-in') + ' ' + el.dataset.day;
      }
      return { command: 'object.upsert', params: { iri: el.dataset.entryIri, type: config.entry_class, properties: batch.properties } };
    }

    function flush() {
      var batch = dirty;
      dirty = null;
      pending = true;
      queue = send(command(batch)).then(function () {
        batch.el.dataset.entryExists = '1';
        pending = false;
        if (dirty) return flush();
      }).catch(function (err) {
        pending = false;
        dirty = null;
        console.error('daily-checkin: save failed', err);
        toast('Could not save your check-in. Showing what was last saved.');
        if (batch.el.isConnected) return load();
      });
      return queue;
    }

    // Leaving the page: hand any waiting change to the browser to finish sending.
    function onLeave() {
      if (!dirty) return;
      var batch = dirty;
      dirty = null;
      send(command(batch), true).catch(function () {});
    }
    window.addEventListener('pagehide', onLeave);

    root.addEventListener('change', function (e) {
      if (e.target.matches('[data-checkin-item]')) {
        var boxes = Array.prototype.slice.call(root.querySelectorAll('[data-checkin-item]'));
        var done = boxes.filter(function (b) { return b.checked; });
        var pct = Math.round(100 * done.length / boxes.length);
        root.querySelector('[data-checkin-percent]').textContent = pct + '%';
        var bar = root.querySelector('.checkin-trend-bar:last-child');
        if (bar) { bar.style.height = Math.max(pct, 4) + '%'; bar.title = day + ': ' + pct + '%'; }
        save(config.done_property, done.map(function (b) { return b.dataset.checkinItem; }));
      } else if (e.target.matches('[data-checkin-field]')) {
        if (!e.target.checkValidity()) { e.target.reportValidity(); return; }
        var value = e.target.value.trim();
        save(e.target.dataset.checkinField, value === '' ? [] : e.target.type === 'number' ? Number(value) : value);
      }
    });

    root.addEventListener('click', function (e) {
      var shift = e.target.closest('[data-checkin-shift]');
      if (shift) {
        day = shiftDay(day, Number(shift.dataset.checkinShift));
        followToday = day === isoLocal(new Date());
        queue.then(load);
        return;
      }
      var starter = e.target.closest('[data-checkin-starter]');
      if (starter) {
        starter.disabled = true;
        send(config.starter_items.map(function (title, i) {
          var props = {};
          props[TITLE] = title;
          props[config.item_flag_property] = true;
          if (config.item_order_property) props[config.item_order_property] = i + 1;
          return { command: 'object.create', params: { type: config.item_class, properties: props } };
        })).then(load).catch(function () {
          starter.disabled = false;
          toast('Could not add the starter habits.');
        });
      }
    });

    // A dashboard left open overnight, or edited on another device, catches up on return.
    function onVisible() {
      if (!root.isConnected) {
        document.removeEventListener('visibilitychange', onVisible);
        window.removeEventListener('pagehide', onLeave);
        return;
      }
      if (document.hidden || pending || root.contains(document.activeElement) && document.activeElement.matches('input[type=number]')) return;
      if (followToday) day = isoLocal(new Date());
      load();
    }
    document.addEventListener('visibilitychange', onVisible);
    load();
  }

  window.SemPKM.initDailyCheckin = function (scope) {
    (scope || document).querySelectorAll('[data-daily-checkin]').forEach(init);
  };
})();
