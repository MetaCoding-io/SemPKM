/**
 * SemPKM Global Quick Capture (Alt+N / Ctrl+Shift+N / ⌘K / + Capture)
 *
 * Opens a native top-layer <dialog class="sempkm-dialog sempkm-quick-capture">
 * fetched from GET /browser/quick-capture, remembers the last-used type in
 * localStorage, and submits atomically via window.SemPKM.command([...]) using
 * Stage 0's @slot:qc_1 batch (object.create + optional body.set).
 */
(function () {
  'use strict';

  window.SemPKM = window.SemPKM || {};

  var STORAGE_TYPE_KEY = 'sempkm_quick_capture_type';
  var DIALOG_ID = 'sempkm-quick-capture-dialog';
  var BPKM_TAGS_PRED = 'urn:sempkm:model:basic-pkm:tags';
  var INBOX_TAG_VALUE = 'inbox';
  var _loadingPromise = null;
  var _submitting = false;
  var _lastCreated = null;

  function _isEditableTarget(target) {
    if (!target || !target.tagName) return false;
    var tag = target.tagName.toUpperCase();
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
    if (target.isContentEditable) return true;
    if (typeof target.closest === 'function' && target.closest('.cm-editor')) return true;
    return false;
  }

  /**
   * Build the atomic Stage 0 command batch for Quick Capture.
   * Pure helper exported on window.SemPKM for testing.
   *
   * @param {string} typeIri
   * @param {string} title
   * @param {string} [body]
   * @param {{ tagInbox?: boolean, tags?: string[] }} [opts]
   * @returns {Array<Object>}
   */
  function buildQuickCaptureCommands(typeIri, title, body, opts) {
    var trimmedTitle = String(title || '').trim();
    var properties = {
      'dcterms:title': trimmedTitle
    };
    if (opts && (opts.tagInbox || (Array.isArray(opts.tags) && opts.tags.length > 0))) {
      properties[BPKM_TAGS_PRED] = Array.isArray(opts.tags) && opts.tags.length > 0
        ? opts.tags.slice()
        : [INBOX_TAG_VALUE];
    }
    var commands = [
      {
        command: 'object.create',
        slot: 'qc_1',
        params: {
          type: typeIri,
          properties: properties
        }
      }
    ];
    if (typeof body === 'string' && body.trim().length > 0) {
      commands.push({
        command: 'body.set',
        params: {
          iri: '@slot:qc_1',
          body: body
        }
      });
    }
    return commands;
  }

  function _getSavedTypeIri() {
    try {
      return localStorage.getItem(STORAGE_TYPE_KEY) || '';
    } catch (_) {
      return '';
    }
  }

  function _saveTypeIri(typeIri) {
    if (!typeIri) return;
    try {
      localStorage.setItem(STORAGE_TYPE_KEY, typeIri);
    } catch (_) {}
  }

  function _getDialog() {
    return document.getElementById(DIALOG_ID);
  }

  function _setBannerError(dialog, msg) {
    var errEl = dialog.querySelector('#qc-error-banner');
    if (!errEl) return;
    if (!msg) {
      errEl.textContent = '';
      errEl.hidden = true;
      return;
    }
    errEl.textContent = msg;
    errEl.hidden = false;
  }

  function _setCreatedBanner(dialog, iri, title) {
    var banner = dialog.querySelector('#qc-created-banner');
    var msgEl = dialog.querySelector('#qc-created-msg');
    if (!banner || !msgEl) return;
    if (!iri) {
      _lastCreated = null;
      banner.hidden = true;
      msgEl.textContent = '';
      return;
    }
    _lastCreated = { iri: iri, title: title };
    msgEl.textContent = 'Captured "' + title + '"';
    banner.hidden = false;
    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons({ root: banner });
    }
  }

  function _setBusy(dialog, busy) {
    _submitting = busy;
    var submitBtn = dialog.querySelector('#qc-submit-btn');
    var createOpenBtn = dialog.querySelector('#qc-create-open-btn');
    if (submitBtn) {
      submitBtn.disabled = busy;
      submitBtn.textContent = busy ? 'Saving...' : 'Capture';
    }
    if (createOpenBtn) {
      createOpenBtn.disabled = busy;
    }
  }

  async function _submitQuickCapture(dialog, openAfter) {
    if (_submitting) return;
    var typeSelect = dialog.querySelector('#qc-type-select');
    var titleInput = dialog.querySelector('#qc-title-input');
    var bodyInput = dialog.querySelector('#qc-body-input');

    var typeIri = typeSelect ? typeSelect.value : '';
    var title = titleInput ? titleInput.value.trim() : '';
    var body = bodyInput ? bodyInput.value : '';

    _setBannerError(dialog, '');

    if (!typeIri) {
      _setBannerError(dialog, 'Select an object type before capturing.');
      if (typeSelect) typeSelect.focus();
      return;
    }
    if (!title) {
      _setBannerError(dialog, 'Please enter a title.');
      if (titleInput) titleInput.focus();
      return;
    }

    _saveTypeIri(typeIri);

    var commands = buildQuickCaptureCommands(typeIri, title, body, { tagInbox: true });
    var selectedOpt = typeSelect && typeSelect.options[typeSelect.selectedIndex];
    var typeLabel = (selectedOpt && selectedOpt.dataset && selectedOpt.dataset.typeLabel)
      ? selectedOpt.dataset.typeLabel
      : 'Object';

    if (typeof window.SemPKM.command !== 'function') {
      _setBannerError(dialog, 'Command client is not ready yet.');
      return;
    }

    _setBusy(dialog, true);
    try {
      var data = await window.SemPKM.command(commands, {
        successMessage: 'Captured ' + typeLabel + ': ' + title,
        undoLabel: 'Undo'
      });

      var createdIri = '';
      if (data && Array.isArray(data.results) && data.results.length > 0 && data.results[0].iri) {
        createdIri = data.results[0].iri;
      }

      // Refresh Explorer, Capture Inbox, and Workspace Home
      if (typeof document !== 'undefined' && typeof CustomEvent === 'function') {
        document.dispatchEvent(new CustomEvent('sempkm:inbox-updated', { detail: { iri: createdIri } }));
      }
      if (typeof window.SemPKM.refreshNavTree === 'function') {
        window.SemPKM.refreshNavTree();
      }
      if (typeof window.SemPKM.refreshWorkspaceHome === 'function') {
        window.SemPKM.refreshWorkspaceHome();
      }

      if (openAfter && createdIri) {
        closeQuickCapture();
        if (typeof window.SemPKM.openTab === 'function') {
          window.SemPKM.openTab(createdIri, title);
        }
        return;
      }

      // Reset inputs for rapid follow-up capture and show inline Open action
      if (titleInput) titleInput.value = '';
      if (bodyInput) bodyInput.value = '';
      _setCreatedBanner(dialog, createdIri, title);
      if (titleInput) titleInput.focus();
    } catch (err) {
      var msg = (err && err.message) ? err.message : 'Failed to capture object.';
      _setBannerError(dialog, msg);
    } finally {
      _setBusy(dialog, false);
    }
  }

  function _wireDialog(dialog) {
    if (dialog.dataset.qcWired === '1') return;
    dialog.dataset.qcWired = '1';

    var form = dialog.querySelector('#qc-form');
    var typeSelect = dialog.querySelector('#qc-type-select');
    var cancelBtn = dialog.querySelector('#qc-cancel-btn');
    var closeBtn = dialog.querySelector('#qc-close-btn');
    var createOpenBtn = dialog.querySelector('#qc-create-open-btn');
    var createdOpenBtn = dialog.querySelector('#qc-created-open-btn');
    var fullFormBtn = dialog.querySelector('#qc-open-type-picker');

    if (typeSelect) {
      typeSelect.addEventListener('change', function () {
        _saveTypeIri(typeSelect.value);
      });
    }

    if (form) {
      form.addEventListener('submit', function (e) {
        e.preventDefault();
        _submitQuickCapture(dialog, false);
      });
    }

    if (createOpenBtn) {
      createOpenBtn.addEventListener('click', function () {
        _submitQuickCapture(dialog, true);
      });
    }

    if (createdOpenBtn) {
      createdOpenBtn.addEventListener('click', function () {
        if (_lastCreated && _lastCreated.iri) {
          var target = _lastCreated;
          closeQuickCapture();
          if (typeof window.SemPKM.openTab === 'function') {
            window.SemPKM.openTab(target.iri, target.title);
          }
        }
      });
    }

    if (cancelBtn) {
      cancelBtn.addEventListener('click', closeQuickCapture);
    }
    if (closeBtn) {
      closeBtn.addEventListener('click', closeQuickCapture);
    }

    if (fullFormBtn) {
      fullFormBtn.addEventListener('click', function () {
        closeQuickCapture();
        if (typeof window.SemPKM.showTypePicker === 'function') {
          window.SemPKM.showTypePicker();
        }
      });
    }

    // Cmd/Ctrl+Enter submits; Shift+Cmd/Ctrl+Enter creates & opens
    dialog.addEventListener('keydown', function (e) {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        _submitQuickCapture(dialog, !!e.shiftKey);
      }
    });

    // Backdrop click closes native <dialog>
    dialog.addEventListener('click', function (e) {
      if (e.target === dialog) {
        closeQuickCapture();
      }
    });

    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons({ root: dialog });
    }
  }

  async function _ensureDialogLoaded() {
    var existing = _getDialog();
    if (existing) {
      _wireDialog(existing);
      return existing;
    }

    if (_loadingPromise) return _loadingPromise;

    _loadingPromise = (async function () {
      var fetchFn = window.SemPKM.apiFetch || window.apiFetch;
      var resp;
      if (typeof fetchFn === 'function') {
        resp = await fetchFn('/browser/quick-capture', {
          method: 'GET',
          credentials: 'same-origin',
          silent: true
        });
      } else {
        resp = await fetch('/browser/quick-capture', { credentials: 'same-origin' });
      }
      if (!resp || !resp.ok) {
        throw new Error('Could not load Quick Capture modal');
      }
      var html = await resp.text();
      var wrapper = document.createElement('div');
      wrapper.innerHTML = html;
      var dlg = wrapper.querySelector('dialog');
      if (!dlg) {
        throw new Error('Quick Capture dialog markup missing');
      }
      document.body.appendChild(dlg);
      _wireDialog(dlg);
      return dlg;
    })().finally(function () {
      _loadingPromise = null;
    });

    return _loadingPromise;
  }

  /**
   * Open the Quick Capture dialog.
   * @param {{ typeIri?: string }} [opts]
   */
  async function openQuickCapture(opts) {
    var options = opts || {};
    try {
      var dialog = await _ensureDialogLoaded();
      _setBannerError(dialog, '');
      _setCreatedBanner(dialog, '', '');

      // Select type: explicit override > saved localStorage > server default
      var typeSelect = dialog.querySelector('#qc-type-select');
      if (typeSelect) {
        var desired = options.typeIri || _getSavedTypeIri() || dialog.dataset.defaultType || '';
        if (desired) {
          for (var i = 0; i < typeSelect.options.length; i++) {
            if (typeSelect.options[i].value === desired) {
              typeSelect.value = desired;
              break;
            }
          }
        }
      }

      if (!dialog.open) {
        if (typeof dialog.showModal === 'function') {
          dialog.showModal();
        } else {
          dialog.setAttribute('open', '');
        }
      }

      var titleInput = dialog.querySelector('#qc-title-input');
      if (titleInput) {
        requestAnimationFrame(function () {
          titleInput.focus();
          titleInput.select();
        });
      }
    } catch (err) {
      console.error('[QuickCapture] Failed to open:', err);
      if (typeof window.SemPKM.showToast === 'function') {
        window.SemPKM.showToast('Could not open Quick Capture', { type: 'error' });
      }
    }
  }

  function closeQuickCapture() {
    var dialog = _getDialog();
    if (!dialog) return;
    if (dialog.open) {
      if (typeof dialog.close === 'function') {
        dialog.close();
      } else {
        dialog.removeAttribute('open');
      }
    }
  }

  // ---------------------------------------------------------------------------
  // Capture Inbox Triage & Explorer Inbox Badge Sync (strict-CSP safe)
  // ---------------------------------------------------------------------------

  function syncExplorerInboxBadge() {
    if (typeof document === 'undefined') return;
    var body = document.getElementById('explorer-inbox-body');
    var badge = document.getElementById('explorer-inbox-badge');
    if (!body || !badge) return;
    var listEl = body.querySelector('[data-inbox-list]');
    if (!listEl) return;
    var count = parseInt(listEl.getAttribute('data-inbox-count') || '0', 10);
    if (isNaN(count) || count < 0) count = 0;
    badge.textContent = String(count);
    badge.hidden = count === 0;
    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      var section = document.getElementById('explorer-inbox-section') || body;
      window.lucide.createIcons({ root: section });
    }
  }

  async function markInboxTriaged(iri, triggerEl) {
    var cleanIri = String(iri || '').trim();
    if (!cleanIri) return null;
    if (triggerEl && triggerEl.disabled) return null;
    if (triggerEl) triggerEl.disabled = true;

    try {
      var fetchFn = window.SemPKM.apiFetch || window.apiFetch;
      var resp;
      if (typeof fetchFn === 'function') {
        resp = await fetchFn('/browser/inbox/triage', {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ iri: cleanIri }),
          silent: true
        });
      } else {
        resp = await fetch('/browser/inbox/triage', {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ iri: cleanIri })
        });
      }
      if (!resp || !resp.ok) {
        throw new Error('Could not mark item as triaged');
      }
      var data = await resp.json();

      if (typeof document !== 'undefined' && typeof CustomEvent === 'function') {
        document.dispatchEvent(new CustomEvent('sempkm:inbox-updated', {
          detail: { iri: cleanIri, event_iri: data && data.event_iri }
        }));
        document.dispatchEvent(new CustomEvent('sempkm:command-executed', {
          detail: { event_iri: data && data.event_iri, iris: [cleanIri] }
        }));
      }
      if (typeof window.SemPKM.refreshWorkspaceHome === 'function') {
        window.SemPKM.refreshWorkspaceHome();
      }
      if (typeof window.SemPKM.showToast === 'function') {
        var toastOpts = { type: 'success', duration: 5000 };
        if (data && data.event_iri && typeof window.SemPKM.undoEvent === 'function') {
          var evIri = data.event_iri;
          toastOpts.undoLabel = 'Undo';
          toastOpts.undoAction = function () {
            return window.SemPKM.undoEvent(evIri).then(function (res) {
              if (typeof document !== 'undefined' && typeof CustomEvent === 'function') {
                document.dispatchEvent(new CustomEvent('sempkm:inbox-updated', { detail: { iri: cleanIri } }));
              }
              return res;
            });
          };
        }
        window.SemPKM.showToast('Marked as triaged', toastOpts);
      }
      return data;
    } catch (err) {
      if (triggerEl) triggerEl.disabled = false;
      if (typeof window.SemPKM.showToast === 'function') {
        window.SemPKM.showToast((err && err.message) || 'Failed to mark triaged', { type: 'error' });
      }
      return null;
    }
  }

  function _handleInboxClick(e) {
    if (!e || !e.target || typeof e.target.closest !== 'function') return;
    if (e._sempkmInboxHandled) return;

    var triageBtn = e.target.closest('[data-inbox-action="triage"]');
    if (triageBtn) {
      e._sempkmInboxHandled = true;
      e.preventDefault();
      e.stopPropagation();
      var iri = triageBtn.getAttribute('data-inbox-iri') || '';
      markInboxTriaged(iri, triageBtn);
      return;
    }

    var focusBtn = e.target.closest('[data-inbox-action="focus-inbox"]');
    if (focusBtn) {
      e.preventDefault();
      var section = document.getElementById('wh-inbox-section');
      if (section && typeof section.scrollIntoView === 'function') {
        section.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    }
  }

  window.SemPKM.actions = window.SemPKM.actions || {};
  window.SemPKM.actions['inbox-triage'] = function (el, evt) {
    if (evt && evt._sempkmInboxHandled) return;
    if (evt) {
      evt._sempkmInboxHandled = true;
      if (typeof evt.preventDefault === 'function') evt.preventDefault();
      if (typeof evt.stopPropagation === 'function') evt.stopPropagation();
    }
    markInboxTriaged(el ? el.getAttribute('data-inbox-iri') : '', el);
  };

  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener('click', _handleInboxClick);
    document.addEventListener('htmx:afterSwap', function (e) {
      var target = e && e.detail ? e.detail.target : null;
      if (target && target.id === 'explorer-inbox-body') {
        syncExplorerInboxBadge();
      }
    });
  }

  // Global shortcut fallback for Ctrl+Shift+N (Alt+N is also wired in workspace.js)
  document.addEventListener('keydown', function (e) {
    if (e.ctrlKey && e.shiftKey && !e.altKey && !e.metaKey && (e.key === 'N' || e.key === 'n')) {
      if (_isEditableTarget(e.target)) return;
      e.preventDefault();
      openQuickCapture();
    }
  });

  window.SemPKM.openQuickCapture = openQuickCapture;
  window.SemPKM.closeQuickCapture = closeQuickCapture;
  window.SemPKM.buildQuickCaptureCommands = buildQuickCaptureCommands;
  window.SemPKM.markInboxTriaged = markInboxTriaged;
  window.SemPKM.syncExplorerInboxBadge = syncExplorerInboxBadge;
  window.SemPKM.INBOX_TAG_PREDICATE = BPKM_TAGS_PRED;
})();
