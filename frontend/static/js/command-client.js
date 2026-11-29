/**
 * SemPKM Command Client (window.SemPKM.command) & Draft Recovery (window.SemPKM.drafts)
 *
 * Wraps POST /api/commands with:
 * - Single command object OR atomic @slot: batch array support
 * - Immediate optimistic UI hook + automatic rollback on failure
 * - Crisp Undo toast wired to POST /browser/events/{event_iri}/undo
 * - localStorage-backed unsaved draft recovery with TTL pruning
 */
(function () {
  'use strict';

  window.SemPKM = window.SemPKM || {};

  var DRAFT_PREFIX = 'sempkm_draft:';
  var DEFAULT_DRAFT_TTL_MS = 7 * 24 * 60 * 60 * 1000; // 7 days
  var _prunedOnce = false;

  /**
   * Extract a human-readable error message from a FastAPI error body or Error.
   */
  function _extractError(err, fallbackMsg) {
    if (window.SemPKM.ui && typeof window.SemPKM.ui.extractErrorMessage === 'function') {
      var body = err && typeof err.body === 'string' ? err.body : '';
      var status = err && typeof err.status === 'number' ? err.status : 0;
      if (body || status) {
        return window.SemPKM.ui.extractErrorMessage(body, status);
      }
    }

    if (err && typeof err.body === 'string' && err.body.trim()) {
      try {
        var parsed = JSON.parse(err.body);
        if (parsed && typeof parsed === 'object') {
          if (typeof parsed.detail === 'string' && parsed.detail) return parsed.detail;
          if (Array.isArray(parsed.detail) && parsed.detail.length && parsed.detail[0].msg) {
            return parsed.detail[0].msg;
          }
          if (typeof parsed.error === 'string' && parsed.error) return parsed.error;
          if (typeof parsed.message === 'string' && parsed.message) return parsed.message;
        }
      } catch (_) {
        // Non-JSON body
      }
    }

    if (err && err.message) return err.message;
    return fallbackMsg || 'Command failed';
  }

  function _notifyToast(message, opts) {
    if (typeof window.SemPKM.showToast === 'function') {
      return window.SemPKM.showToast(message, opts);
    }
    if (window.SemPKM.ui && typeof window.SemPKM.ui.showToast === 'function') {
      return window.SemPKM.ui.showToast(message, opts);
    }
    return null;
  }

  /**
   * Undo an event by IRI via POST /browser/events/{event_iri}/undo.
   *
   * @param {string} eventIri
   * @param {{ silent?: boolean }} [opts]
   * @returns {Promise<Object>}
   */
  async function undoEvent(eventIri, opts) {
    var options = opts || {};
    if (!eventIri) {
      throw new Error('[SemPKM.command] Cannot undo: missing event_iri');
    }

    var url = '/browser/events/' + encodeURIComponent(eventIri) + '/undo';
    var fetchFn = window.SemPKM.apiFetch || window.apiFetch;
    var response;

    if (typeof fetchFn === 'function') {
      response = await fetchFn(url, {
        method: 'POST',
        credentials: 'same-origin',
        silent: true
      });
    } else {
      response = await fetch(url, {
        method: 'POST',
        credentials: 'same-origin'
      });
      if (!response.ok) {
        var errText = await response.text().catch(function () { return ''; });
        var httpErr = new Error('Undo failed (' + response.status + ')');
        httpErr.status = response.status;
        httpErr.body = errText;
        throw httpErr;
      }
    }

    var payload = {};
    try {
      payload = await response.json();
    } catch (_) {
      payload = { status: 'ok' };
    }

    if (typeof document !== 'undefined') {
      document.dispatchEvent(new CustomEvent('sempkm:event-undone', {
        detail: { event_iri: eventIri, response: payload }
      }));
      document.dispatchEvent(new CustomEvent('sempkm:command-executed', {
        detail: { undo: true, event_iri: eventIri }
      }));
    }

    if (!options.silent) {
      _notifyToast(payload.message || 'Change undone', { type: 'info', duration: 3000 });
    }
    return payload;
  }

  /**
   * Execute a single command object or atomic batch array via POST /api/commands.
   *
   * @param {Object|Object[]} cmdOrBatch - Single command or array of commands (supports @slot: refs)
   * @param {{
   *   optimistic?: Function,
   *   rollback?: Function,
   *   undoLabel?: string,
   *   successMessage?: string,
   *   errorMessage?: string,
   *   silent?: boolean,
   *   signal?: AbortSignal,
   *   onSuccess?: Function,
   *   onError?: Function
   * }} [options]
   * @returns {Promise<{ results: Array, event_iri: string, timestamp: string }>}
   */
  async function command(cmdOrBatch, options) {
    var opts = options || {};
    var isArray = Array.isArray(cmdOrBatch);
    if (!cmdOrBatch || (isArray && cmdOrBatch.length === 0) || (!isArray && typeof cmdOrBatch !== 'object')) {
      throw new Error('[SemPKM.command] Expected a command object or non-empty command array');
    }

    // 1. Run optimistic UI update immediately (save optional snapshot for rollback)
    var snapshot;
    var hasOptimistic = typeof opts.optimistic === 'function';
    if (hasOptimistic) {
      snapshot = opts.optimistic();
    }

    // 2. Submit single command or atomic batch to POST /api/commands
    var fetchOpts = {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify(cmdOrBatch),
      silent: true
    };
    if (opts.signal) {
      fetchOpts.signal = opts.signal;
    }

    var response;
    try {
      var fetchFn = window.SemPKM.apiFetch || window.apiFetch;
      if (typeof fetchFn === 'function') {
        response = await fetchFn('/api/commands', fetchOpts);
        if (typeof response === 'undefined') {
          // apiFetch returns undefined on AbortError
          var abortErr = new Error('Command aborted');
          abortErr.name = 'AbortError';
          throw abortErr;
        }
      } else {
        delete fetchOpts.silent;
        response = await fetch('/api/commands', fetchOpts);
        if (!response.ok) {
          var bodyText = await response.text().catch(function () { return ''; });
          var failErr = new Error('Request failed (' + response.status + ')');
          failErr.status = response.status;
          failErr.body = bodyText;
          failErr.response = response;
          throw failErr;
        }
      }

      var data = await response.json();
      var resolvedEventIri = (data && data.event_iri)
        || (data && Array.isArray(data.results) && data.results[0] && data.results[0].event_iri)
        || null;
      if (data && typeof data === 'object' && !data.event_iri && resolvedEventIri) {
        data.event_iri = resolvedEventIri;
      }

      // 3. Notify workspace listeners
      if (typeof document !== 'undefined') {
        document.dispatchEvent(new CustomEvent('sempkm:command-executed', {
          detail: {
            results: data && data.results ? data.results : [],
            event_iri: resolvedEventIri,
            timestamp: data && data.timestamp ? data.timestamp : null,
            commands: isArray ? cmdOrBatch : [cmdOrBatch]
          }
        }));
      }

      if (typeof opts.onSuccess === 'function') {
        opts.onSuccess(data);
      }

      // 4. Show crisp Undo toast when server returns an event_iri
      if (!opts.silent) {
        if (resolvedEventIri) {
          var eventIri = resolvedEventIri;
          var label = opts.successMessage || 'Saved';
          _notifyToast(label, {
            type: 'success',
            duration: 6000,
            undoLabel: opts.undoLabel || 'Undo',
            undoAction: function () {
              return undoEvent(eventIri).then(function (undoPayload) {
                if (typeof opts.onUndo === 'function') {
                  try { opts.onUndo(undoPayload, eventIri); } catch (_) {}
                }
                return undoPayload;
              }).catch(function (undoErr) {
                _notifyToast(_extractError(undoErr, 'Could not undo change'), { type: 'error', duration: 5000 });
              });
            }
          });
        } else if (opts.successMessage) {
          _notifyToast(opts.successMessage, { type: 'success', duration: 3500 });
        }
      }

      return data;
    } catch (err) {
      // Roll back optimistic state on any failure or abort
      if (typeof opts.rollback === 'function') {
        try {
          opts.rollback(snapshot, err);
        } catch (rollbackErr) {
          console.error('[SemPKM.command] Rollback failed:', rollbackErr);
        }
      }

      if (err && err.name === 'AbortError') {
        throw err;
      }

      var message = opts.errorMessage || _extractError(err, 'Command failed');
      if (!opts.silent) {
        _notifyToast(message, { type: 'error', duration: 5000 });
      }

      if (typeof opts.onError === 'function') {
        try { opts.onError(err); } catch (_) {}
      }

      throw err;
    }
  }

  // -------------------------------------------------------------------------
  // Unsaved Draft Recovery (window.SemPKM.drafts) — localStorage + TTL pruning
  // -------------------------------------------------------------------------

  function _getStorage() {
    try {
      if (typeof window !== 'undefined' && window.localStorage) {
        return window.localStorage;
      }
    } catch (_) {}
    return null;
  }

  function _storageKey(key) {
    return DRAFT_PREFIX + String(key);
  }

  /**
   * Prune expired or malformed draft entries from localStorage.
   * @param {number} [nowMs] - Optional timestamp override (defaults to Date.now())
   * @returns {number} Number of entries removed
   */
  function pruneDrafts(nowMs) {
    var storage = _getStorage();
    if (!storage) return 0;

    var now = typeof nowMs === 'number' ? nowMs : Date.now();
    var keysToRemove = [];
    for (var i = 0; i < storage.length; i++) {
      var fullKey = storage.key(i);
      if (!fullKey || fullKey.indexOf(DRAFT_PREFIX) !== 0) continue;
      try {
        var raw = storage.getItem(fullKey);
        var parsed = JSON.parse(raw);
        if (
          !parsed ||
          typeof parsed !== 'object' ||
          typeof parsed.text !== 'string' ||
          (typeof parsed.expiresAt === 'number' && parsed.expiresAt <= now)
        ) {
          keysToRemove.push(fullKey);
        }
      } catch (_) {
        keysToRemove.push(fullKey);
      }
    }

    for (var j = 0; j < keysToRemove.length; j++) {
      try { storage.removeItem(keysToRemove[j]); } catch (_) {}
    }
    return keysToRemove.length;
  }

  /**
   * Save an unsaved draft to localStorage with TTL metadata.
   *
   * @param {string} key
   * @param {string} text
   * @param {{ ttlMs?: number, allowEmpty?: boolean }} [opts]
   * @returns {boolean} true if saved, false if cleared or storage unavailable
   */
  function saveDraft(key, text, opts) {
    if (!key) return false;
    var storage = _getStorage();
    if (!storage) return false;

    var options = opts || {};
    if (text === null || text === undefined || (text === '' && !options.allowEmpty)) {
      clearDraft(key);
      return false;
    }

    if (!_prunedOnce) {
      _prunedOnce = true;
      pruneDrafts();
    }

    var now = Date.now();
    var ttl = typeof options.ttlMs === 'number' && options.ttlMs > 0
      ? options.ttlMs
      : DEFAULT_DRAFT_TTL_MS;

    var record = JSON.stringify({
      text: String(text),
      updatedAt: now,
      expiresAt: now + ttl
    });

    try {
      storage.setItem(_storageKey(key), record);
      return true;
    } catch (err) {
      // Retry once after pruning expired entries (QuotaExceededError)
      pruneDrafts();
      try {
        storage.setItem(_storageKey(key), record);
        return true;
      } catch (_) {
        console.warn('[SemPKM.drafts] Could not persist draft:', err);
        return false;
      }
    }
  }

  /**
   * Load full draft entry { text, updatedAt, expiresAt } if present and unexpired.
   *
   * @param {string} key
   * @param {number} [nowMs]
   * @returns {{ text: string, updatedAt: number, expiresAt: number } | null}
   */
  function loadDraftEntry(key, nowMs) {
    if (!key) return null;
    var storage = _getStorage();
    if (!storage) return null;

    var fullKey = _storageKey(key);
    var raw;
    try {
      raw = storage.getItem(fullKey);
    } catch (_) {
      return null;
    }
    if (!raw) return null;

    var now = typeof nowMs === 'number' ? nowMs : Date.now();
    try {
      var parsed = JSON.parse(raw);
      if (!parsed || typeof parsed.text !== 'string') {
        storage.removeItem(fullKey);
        return null;
      }
      if (typeof parsed.expiresAt === 'number' && parsed.expiresAt <= now) {
        storage.removeItem(fullKey);
        return null;
      }
      return {
        text: parsed.text,
        updatedAt: parsed.updatedAt || 0,
        expiresAt: parsed.expiresAt || 0
      };
    } catch (_) {
      try { storage.removeItem(fullKey); } catch (__) {}
      return null;
    }
  }

  /**
   * Load draft text for a key, returning null if absent or expired.
   *
   * @param {string} key
   * @returns {string | null}
   */
  function loadDraft(key) {
    var entry = loadDraftEntry(key);
    return entry ? entry.text : null;
  }

  /**
   * Check whether a valid, unexpired draft exists for a key.
   * @param {string} key
   * @returns {boolean}
   */
  function hasDraft(key) {
    return loadDraftEntry(key) !== null;
  }

  /**
   * Remove a stored draft by key.
   * @param {string} key
   */
  function clearDraft(key) {
    if (!key) return;
    var storage = _getStorage();
    if (!storage) return;
    try {
      storage.removeItem(_storageKey(key));
    } catch (_) {}
  }

  /**
   * List metadata for all non-expired drafts currently saved.
   * @returns {Array<{ key: string, updatedAt: number, expiresAt: number }>}
   */
  function listDrafts() {
    var storage = _getStorage();
    if (!storage) return [];

    var now = Date.now();
    var results = [];
    for (var i = 0; i < storage.length; i++) {
      var fullKey = storage.key(i);
      if (!fullKey || fullKey.indexOf(DRAFT_PREFIX) !== 0) continue;
      var key = fullKey.slice(DRAFT_PREFIX.length);
      var entry = loadDraftEntry(key, now);
      if (entry) {
        results.push({
          key: key,
          updatedAt: entry.updatedAt,
          expiresAt: entry.expiresAt
        });
      }
    }
    return results;
  }

  window.SemPKM.command = command;
  window.SemPKM.undoEvent = undoEvent;
  window.SemPKM.drafts = {
    DEFAULT_TTL_MS: DEFAULT_DRAFT_TTL_MS,
    save: saveDraft,
    load: loadDraft,
    loadEntry: loadDraftEntry,
    has: hasDraft,
    clear: clearDraft,
    prune: pruneDrafts,
    list: listDrafts
  };
})();
