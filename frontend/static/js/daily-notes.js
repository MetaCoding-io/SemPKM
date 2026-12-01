/**
 * SemPKM Daily Notes (Alt+D / Command Palette / Workspace Home / Prev & Next Nav)
 *
 * Provides one-keystroke idempotent Daily Note open-or-create and previous/next
 * day navigation without duplicating notes for the same YYYY-MM-DD date.
 */
(function () {
  'use strict';

  var SemPKM = (window.SemPKM = window.SemPKM || {});
  var _inFlightRequests = {};

  function _pad2(n) {
    return n < 10 ? '0' + n : String(n);
  }

  function _pad4(n) {
    if (n < 10) return '000' + n;
    if (n < 100) return '00' + n;
    if (n < 1000) return '0' + n;
    return String(n);
  }

  /**
   * Format a Date (or today if omitted) as local calendar YYYY-MM-DD.
   * @param {Date} [dt]
   * @returns {string}
   */
  function formatLocalIsoDate(dt) {
    var d = dt instanceof Date ? dt : new Date();
    return _pad4(d.getFullYear()) + '-' + _pad2(d.getMonth() + 1) + '-' + _pad2(d.getDate());
  }

  /**
   * Compute prev/next YYYY-MM-DD string from an ISO date string.
   * @param {string} dateStr
   * @param {'prev'|'next'} direction
   * @returns {string}
   */
  function shiftIsoDate(dateStr, direction) {
    var match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(dateStr || '').trim());
    if (!match) return formatLocalIsoDate();
    var year = parseInt(match[1], 10);
    var month = parseInt(match[2], 10);
    var day = parseInt(match[3], 10);
    if (year < 1 || month < 1 || month > 12 || day < 1 || day > 31) {
      return formatLocalIsoDate();
    }
    var dt = new Date(Date.UTC(2000, 0, 1));
    dt.setUTCFullYear(year, month - 1, day);
    if (
      isNaN(dt.getTime()) ||
      dt.getUTCFullYear() !== year ||
      dt.getUTCMonth() !== month - 1 ||
      dt.getUTCDate() !== day
    ) {
      return formatLocalIsoDate();
    }
    dt.setUTCDate(dt.getUTCDate() + (direction === 'prev' ? -1 : 1));
    var shiftedYear = dt.getUTCFullYear();
    if (shiftedYear < 1 || shiftedYear > 9999) {
      return formatLocalIsoDate();
    }
    return _pad4(shiftedYear) + '-' + _pad2(dt.getUTCMonth() + 1) + '-' + _pad2(dt.getUTCDate());
  }

  function _isEditableTarget(target) {
    if (!target || !target.tagName) return false;
    var tag = target.tagName.toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
    if (target.isContentEditable) return true;
    if (typeof target.closest === 'function') {
      var editableHost = target.closest('[contenteditable]');
      if (editableHost && (!editableHost.getAttribute || editableHost.getAttribute('contenteditable') !== 'false')) {
        return true;
      }
      if (target.closest('.cm-editor')) return true;
      if (target.closest('ninja-keys')) return true;
    }
    return false;
  }

  async function _postDailyNote(url) {
    var fetchFn = SemPKM.apiFetch || window.apiFetch;
    var resp;
    if (typeof fetchFn === 'function') {
      resp = await fetchFn(url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Accept': 'application/json' },
        silent: true
      });
    } else {
      resp = await fetch(url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Accept': 'application/json' }
      });
    }
    if (!resp) {
      throw new Error('Daily Note request was cancelled');
    }
    var data = null;
    try {
      data = await resp.json();
    } catch (_) {
      data = null;
    }
    if (!resp.ok) {
      var detail = (data && (data.detail || data.error)) || ('HTTP ' + resp.status);
      throw new Error(detail);
    }
    return data;
  }

  function _handleDailyNoteOpened(data) {
    if (!data || !data.iri) return data;
    if (data.created) {
      if (typeof SemPKM.refreshNavTree === 'function') {
        SemPKM.refreshNavTree();
      }
      if (typeof SemPKM.refreshWorkspaceHome === 'function') {
        SemPKM.refreshWorkspaceHome();
      }
      if (typeof SemPKM.showToast === 'function') {
        SemPKM.showToast('Created Daily Note: ' + (data.date || ''), { type: 'success' });
      }
    }
    if (typeof SemPKM.openTab === 'function') {
      SemPKM.openTab(data.iri, data.title || data.iri);
    }
    return data;
  }

  function _runDeduplicated(key, fn) {
    if (_inFlightRequests[key]) {
      return _inFlightRequests[key];
    }
    var p = Promise.resolve()
      .then(fn)
      .then(function (data) {
        return _handleDailyNoteOpened(data);
      })
      .catch(function (err) {
        console.error('[DailyNotes] Failed:', err);
        if (typeof SemPKM.showToast === 'function') {
          SemPKM.showToast('Could not open Daily Note: ' + ((err && err.message) || 'Unknown error'), {
            type: 'error'
          });
        }
        return null;
      })
      .finally(function () {
        delete _inFlightRequests[key];
      });
    _inFlightRequests[key] = p;
    return p;
  }

  /**
   * Open or create today's Daily Note (using browser local calendar date).
   * @returns {Promise<Object|null>}
   */
  function openTodayDailyNote() {
    var today = formatLocalIsoDate();
    return _runDeduplicated('open:' + today, function () {
      return _postDailyNote('/browser/daily-notes/today?date=' + encodeURIComponent(today));
    });
  }

  /**
   * Open or create a Daily Note for a specific YYYY-MM-DD date.
   * @param {string} dateStr
   * @returns {Promise<Object|null>}
   */
  function openDailyNote(dateStr) {
    var targetDate = String(dateStr || '').trim() || formatLocalIsoDate();
    return _runDeduplicated('open:' + targetDate, function () {
      return _postDailyNote('/browser/daily-notes/open?date=' + encodeURIComponent(targetDate));
    });
  }

  /**
   * Open or create the previous or next day's Daily Note relative to `fromDateStr`.
   * @param {string} fromDateStr
   * @param {'prev'|'next'} direction
   * @returns {Promise<Object|null>}
   */
  function navigateDailyNote(fromDateStr, direction) {
    var dir = direction === 'prev' ? 'prev' : 'next';
    var baseDate = String(fromDateStr || '').trim() || getActiveDailyNoteDate() || formatLocalIsoDate();
    var targetDate = shiftIsoDate(baseDate, dir);
    return _runDeduplicated('open:' + targetDate, function () {
      return _postDailyNote(
        '/browser/daily-notes/navigate?date=' +
          encodeURIComponent(baseDate) +
          '&direction=' +
          encodeURIComponent(dir)
      );
    });
  }

  /**
   * Return the YYYY-MM-DD date of the currently active Daily Note tab, if any.
   * @returns {string|null}
   */
  function getActiveDailyNoteDate() {
    var area = typeof SemPKM.getActiveEditorArea === 'function' ? SemPKM.getActiveEditorArea() : null;
    var nav = area ? area.querySelector('.daily-note-nav[data-daily-date]') : null;
    if (!nav) {
      nav = document.querySelector('.dv-groupview.dv-active-group .daily-note-nav[data-daily-date]') ||
            document.querySelector('.daily-note-nav[data-daily-date]');
    }
    return nav ? nav.getAttribute('data-daily-date') : null;
  }

  /**
   * Navigate relative to the active Daily Note tab (or today if none is active).
   * @param {'prev'|'next'} direction
   * @returns {Promise<Object|null>}
   */
  function navigateRelativeDailyNote(direction) {
    var base = getActiveDailyNoteDate() || formatLocalIsoDate();
    return navigateDailyNote(base, direction);
  }

  /**
   * Register Daily Notes commands in the <ninja-keys> command palette idempotently.
   * @param {HTMLElement} [ninja]
   * @returns {boolean}
   */
  function registerDailyNotesPalette(ninja) {
    var palette = ninja || document.querySelector('ninja-keys');
    if (!palette || !Array.isArray(palette.data)) return false;
    if (palette.data.some(function (d) { return d && d.id === 'daily-note-today'; })) {
      return true;
    }

    var entries = [
      {
        id: 'daily-note-today',
        title: "Open Today's Daily Note",
        section: 'Objects',
        hotkey: 'alt+d',
        keywords: 'daily note journal today',
        handler: function () {
          openTodayDailyNote();
        }
      },
      {
        id: 'daily-note-prev',
        title: 'Daily Note: Previous Day',
        section: 'Objects',
        keywords: 'daily note yesterday previous journal',
        handler: function () {
          navigateRelativeDailyNote('prev');
        }
      },
      {
        id: 'daily-note-next',
        title: 'Daily Note: Next Day',
        section: 'Objects',
        keywords: 'daily note tomorrow next journal',
        handler: function () {
          navigateRelativeDailyNote('next');
        }
      }
    ];

    palette.data = entries.concat(palette.data);
    return true;
  }

  // Global Alt+D shortcut (capture phase, skips editable inputs & CodeMirror)
  document.addEventListener(
    'keydown',
    function (e) {
      if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      if (e.key === 'd' || e.key === 'D' || e.code === 'KeyD') {
        if (_isEditableTarget(e.target)) return;
        e.preventDefault();
        openTodayDailyNote();
      }
    },
    true
  );

  // Self-register palette entries once ninja-keys initializes (fallback if workspace hook hasn't fired yet)
  if (typeof customElements !== 'undefined' && typeof customElements.whenDefined === 'function') {
    customElements.whenDefined('ninja-keys').then(function () {
      var attempts = 0;
      function _tryAttach() {
        var palette = document.querySelector('ninja-keys');
        if (palette && Array.isArray(palette.data) && palette.data.length > 0) {
          registerDailyNotesPalette(palette);
          return;
        }
        if (attempts < 20) {
          attempts += 1;
          setTimeout(_tryAttach, 50);
        }
      }
      _tryAttach();
    });
  }

  SemPKM.formatLocalIsoDate = formatLocalIsoDate;
  SemPKM.shiftIsoDate = shiftIsoDate;
  SemPKM.openTodayDailyNote = openTodayDailyNote;
  SemPKM.openDailyNote = openDailyNote;
  SemPKM.navigateDailyNote = navigateDailyNote;
  SemPKM.navigateRelativeDailyNote = navigateRelativeDailyNote;
  SemPKM.getActiveDailyNoteDate = getActiveDailyNoteDate;
  SemPKM.registerDailyNotesPalette = registerDailyNotesPalette;
})();
