/**
 * SemPKM UI Chrome Primitives (window.SemPKM.ui & window.SemPKM.showToast)
 *
 * Consolidates shared top-layer UI surfaces and global htmx error handling:
 * 1. Unified single top-layer toast stack (#sempkm-toasts[popover="manual"])
 *    with .sempkm-toast, .sempkm-toast--{success,error,info,warning}, .sempkm-toast-undo
 * 2. Native <dialog class="sempkm-dialog"> helpers (confirm, prompt) wired to
 *    htmx:confirm so hx-confirm renders a styled dialog instead of window.confirm()
 * 3. Native [popover].sempkm-popover positioning helper using CSS Anchor Positioning
 *    with a ~15-line viewport-clamped getBoundingClientRect() fallback
 * 4. Global htmx:beforeSwap / htmx:responseError / htmx:sendError boundary that
 *    prevents raw JSON error payloads ({"detail":...}) from rendering into panes
 */
(function () {
  'use strict';

  window.SemPKM = window.SemPKM || {};
  window.SemPKM.ui = window.SemPKM.ui || {};

  var MAX_VISIBLE_TOASTS = 5;
  var _anchorCounter = 0;

  // -------------------------------------------------------------------------
  // Helpers
  // -------------------------------------------------------------------------

  function _escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function _supportsPopover(el) {
    return Boolean(el && typeof el.showPopover === 'function' && typeof el.hidePopover === 'function');
  }

  function _supportsAnchorPositioning() {
    return Boolean(
      typeof CSS !== 'undefined' &&
      typeof CSS.supports === 'function' &&
      CSS.supports('anchor-name', '--a') &&
      CSS.supports('position-anchor', '--a')
    );
  }

  /**
   * Extract a readable human error message from a FastAPI/HTTP response body
   * and status code. Never returns raw JSON blobs.
   *
   * @param {string|XMLHttpRequest|null} xhrOrText
   * @param {number} [statusCode]
   * @returns {string}
   */
  function extractErrorMessage(xhrOrText, statusCode) {
    var text = '';
    var status = typeof statusCode === 'number' ? statusCode : 0;

    if (xhrOrText && typeof xhrOrText === 'object' && 'responseText' in xhrOrText) {
      text = xhrOrText.responseText || '';
      if (!status && typeof xhrOrText.status === 'number') {
        status = xhrOrText.status;
      }
    } else if (typeof xhrOrText === 'string') {
      text = xhrOrText;
    }

    var trimmed = text.trim();
    if (trimmed && trimmed.charAt(0) === '{') {
      try {
        var parsed = JSON.parse(trimmed);
        if (parsed && typeof parsed === 'object') {
          if (typeof parsed.detail === 'string' && parsed.detail.trim()) {
            return parsed.detail.trim();
          }
          if (Array.isArray(parsed.detail) && parsed.detail.length) {
            var first = parsed.detail[0];
            if (typeof first === 'string') return first;
            if (first && typeof first.msg === 'string') {
              var loc = Array.isArray(first.loc) ? first.loc[first.loc.length - 1] : '';
              return loc ? (String(loc) + ': ' + first.msg) : first.msg;
            }
          }
          if (typeof parsed.error === 'string' && parsed.error.trim()) {
            return parsed.error.trim();
          }
          if (typeof parsed.message === 'string' && parsed.message.trim()) {
            return parsed.message.trim();
          }
        }
      } catch (_) {
        // Not valid JSON
      }
    }

    if (status === 401) return 'Session expired — please log in again.';
    if (status === 403) return 'Access denied — you don\u2019t have permission for this action.';
    if (status === 404) return 'The requested item could not be found.';
    if (status === 422) return 'Validation error — please check your input.';
    if (status === 429) return 'Too many requests — please wait a moment and try again.';
    if (status >= 500) return 'Server error (' + status + ') — please try again later.';
    if (status >= 400) return 'Request failed (' + status + ').';
    return 'An unexpected error occurred.';
  }

  function _looksLikeJsonError(xhr) {
    if (!xhr) return false;
    var ct = '';
    try {
      ct = (xhr.getResponseHeader && xhr.getResponseHeader('Content-Type')) || '';
    } catch (_) {}
    if (ct.toLowerCase().indexOf('application/json') !== -1) {
      return true;
    }
    var trimmed = (xhr.responseText || '').trim();
    if (trimmed.charAt(0) === '{' && trimmed.charAt(trimmed.length - 1) === '}') {
      try {
        var obj = JSON.parse(trimmed);
        return Boolean(obj && typeof obj === 'object' && ('detail' in obj || 'error' in obj || 'message' in obj));
      } catch (_) {
        return false;
      }
    }
    return false;
  }

  // -------------------------------------------------------------------------
  // 1. Unified Top-Layer Toast Stack (#sempkm-toasts)
  // -------------------------------------------------------------------------

  function _ensureToastStack() {
    var stack = document.getElementById('sempkm-toasts');
    if (!stack) {
      stack = document.createElement('div');
      stack.id = 'sempkm-toasts';
      stack.setAttribute('popover', 'manual');
      stack.setAttribute('role', 'status');
      stack.setAttribute('aria-live', 'polite');
      stack.setAttribute('aria-atomic', 'false');
      (document.body || document.documentElement).appendChild(stack);
    }
    return stack;
  }

  function _openToastLayer(stack) {
    if (_supportsPopover(stack)) {
      try {
        if (!stack.matches || !stack.matches(':popover-open')) {
          stack.showPopover();
        }
      } catch (_) {
        // Already open or unsupported in headless env
      }
    }
  }

  function _closeToastLayerIfEmpty(stack) {
    if (stack.children.length === 0 && _supportsPopover(stack)) {
      try {
        stack.hidePopover();
      } catch (_) {}
    }
  }

  /**
   * Show a toast notification in the single top-layer #sempkm-toasts stack.
   *
   * Supports both modern options object and legacy positional duration:
   *   SemPKM.showToast('Saved', { type: 'success', duration: 5000, undoAction: fn, undoLabel: 'Undo' })
   *   SemPKM.showToast('Saved', 3000)
   *
   * @param {string} message
   * @param {{ type?: string, duration?: number, undoAction?: Function, undoLabel?: string } | number | string} [optsOrDuration]
   * @returns {HTMLElement}
   */
  function showToast(message, optsOrDuration) {
    var opts = {};
    if (typeof optsOrDuration === 'number') {
      opts.duration = optsOrDuration;
    } else if (typeof optsOrDuration === 'string') {
      opts.type = optsOrDuration;
    } else if (optsOrDuration && typeof optsOrDuration === 'object') {
      opts = optsOrDuration;
    }

    var type = opts.type || 'info';
    var validTypes = { success: true, error: true, info: true, warning: true };
    if (!validTypes[type]) type = 'info';

    var duration = typeof opts.duration === 'number'
      ? opts.duration
      : (type === 'error' ? 5000 : (typeof opts.undoAction === 'function' ? 6000 : 3500));

    var stack = _ensureToastStack();

    // Evict oldest toast if stack exceeds cap
    while (stack.children.length >= MAX_VISIBLE_TOASTS) {
      var oldest = stack.firstElementChild;
      if (oldest && typeof oldest.dismiss === 'function') {
        oldest.dismiss();
      } else if (oldest) {
        oldest.remove();
      } else {
        break;
      }
    }

    var toast = document.createElement('div');
    toast.className = 'sempkm-toast sempkm-toast--' + type;
    toast.setAttribute('role', type === 'error' ? 'alert' : 'status');

    var textSpan = document.createElement('span');
    textSpan.className = 'sempkm-toast-message';
    textSpan.textContent = String(message || '');
    toast.appendChild(textSpan);

    var dismissed = false;
    var timerId = null;

    function dismiss() {
      if (dismissed) return;
      dismissed = true;
      if (timerId !== null) {
        clearTimeout(timerId);
        timerId = null;
      }
      toast.classList.remove('sempkm-toast--visible');
      setTimeout(function () {
        if (toast.parentNode) {
          toast.parentNode.removeChild(toast);
        }
        _closeToastLayerIfEmpty(stack);
      }, 220);
    }

    toast.dismiss = dismiss;

    if (typeof opts.undoAction === 'function') {
      var undoBtn = document.createElement('button');
      undoBtn.type = 'button';
      undoBtn.className = 'sempkm-toast-undo';
      undoBtn.textContent = opts.undoLabel || 'Undo';
      undoBtn.addEventListener('click', function () {
        undoBtn.disabled = true;
        try {
          var res = opts.undoAction();
          if (res && typeof res.finally === 'function') {
            res.finally(dismiss);
            return;
          }
        } catch (err) {
          console.error('[SemPKM.ui] Toast undoAction error:', err);
        }
        dismiss();
      });
      toast.appendChild(undoBtn);
    }

    stack.appendChild(toast);
    _openToastLayer(stack);

    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(function () {
        toast.classList.add('sempkm-toast--visible');
      });
    } else {
      toast.classList.add('sempkm-toast--visible');
    }

    function startTimer() {
      if (duration > 0 && !dismissed) {
        timerId = setTimeout(dismiss, duration);
      }
    }

    function pauseTimer() {
      if (timerId !== null) {
        clearTimeout(timerId);
        timerId = null;
      }
    }

    toast.addEventListener('mouseenter', pauseTimer);
    toast.addEventListener('focusin', pauseTimer);
    toast.addEventListener('mouseleave', startTimer);
    toast.addEventListener('focusout', startTimer);

    startTimer();
    return toast;
  }

  // -------------------------------------------------------------------------
  // 2. Native <dialog class="sempkm-dialog"> Helpers (confirm & prompt)
  // -------------------------------------------------------------------------

  function _openModalDialog(dialog) {
    (document.body || document.documentElement).appendChild(dialog);
    if (typeof dialog.showModal === 'function') {
      try {
        dialog.showModal();
        return;
      } catch (_) {
        // Fallback when showModal fails in synthetic test DOM
      }
    }
    dialog.setAttribute('open', '');
  }

  function _closeModalDialog(dialog) {
    if (typeof dialog.close === 'function') {
      try { dialog.close(); } catch (_) {}
    } else {
      dialog.removeAttribute('open');
    }
    if (dialog.parentNode) {
      dialog.parentNode.removeChild(dialog);
    }
  }

  /**
   * Show a native <dialog class="sempkm-dialog"> confirmation modal.
   *
   * @param {string|{ title?: string, message?: string, items?: string[], confirmText?: string, cancelText?: string, danger?: boolean }} messageOrOpts
   * @param {Object} [maybeOpts]
   * @returns {Promise<boolean>}
   */
  function confirmDialog(messageOrOpts, maybeOpts) {
    var opts = {};
    if (typeof messageOrOpts === 'string') {
      opts = Object.assign({ message: messageOrOpts }, maybeOpts || {});
    } else if (messageOrOpts && typeof messageOrOpts === 'object') {
      opts = Object.assign({}, messageOrOpts);
    }

    var title = opts.title || 'Confirm';
    var message = opts.message || '';
    var items = Array.isArray(opts.items) ? opts.items : null;
    var confirmText = opts.confirmText || (opts.danger ? 'Delete' : 'Confirm');
    var cancelText = opts.cancelText || 'Cancel';
    var confirmClass = opts.danger ? 'btn btn-danger' : 'btn btn-primary';

    return new Promise(function (resolve) {
      var settled = false;
      var dialog = document.createElement('dialog');
      dialog.className = 'sempkm-dialog';

      var bodyHtml = '';
      if (message) {
        bodyHtml += '<p>' + _escapeHtml(message) + '</p>';
      }
      if (items && items.length > 0) {
        bodyHtml += '<ul class="sempkm-dialog-list">';
        for (var i = 0; i < items.length; i++) {
          bodyHtml += '<li>' + _escapeHtml(items[i]) + '</li>';
        }
        bodyHtml += '</ul>';
      }

      dialog.innerHTML =
        '<div class="sempkm-dialog-header">' +
          '<h3 class="sempkm-dialog-title">' + _escapeHtml(title) + '</h3>' +
        '</div>' +
        '<div class="sempkm-dialog-body">' + bodyHtml + '</div>' +
        '<div class="sempkm-dialog-actions">' +
          '<button type="button" class="btn btn-secondary btn-cancel" data-dialog-action="cancel">' + _escapeHtml(cancelText) + '</button>' +
          '<button type="button" class="' + confirmClass + '" data-dialog-action="confirm">' + _escapeHtml(confirmText) + '</button>' +
        '</div>';

      function finish(result) {
        if (settled) return;
        settled = true;
        _closeModalDialog(dialog);
        resolve(result);
      }

      var cancelBtn = dialog.querySelector('[data-dialog-action="cancel"]');
      var confirmBtn = dialog.querySelector('[data-dialog-action="confirm"]');

      cancelBtn.addEventListener('click', function () { finish(false); });
      confirmBtn.addEventListener('click', function () { finish(true); });
      dialog.addEventListener('cancel', function (e) {
        e.preventDefault();
        finish(false);
      });
      dialog.addEventListener('click', function (e) {
        if (e.target === dialog) {
          finish(false);
        }
      });

      _openModalDialog(dialog);
      confirmBtn.focus();
    });
  }

  /**
   * Show a native <dialog class="sempkm-dialog"> text prompt modal.
   *
   * @param {string|{ title?: string, message?: string, placeholder?: string, defaultValue?: string, confirmText?: string, cancelText?: string }} titleOrOpts
   * @param {string|Object} [maybeOptsOrPlaceholder]
   * @returns {Promise<string|null>}
   */
  function promptDialog(titleOrOpts, maybeOptsOrPlaceholder) {
    var opts = {};
    if (typeof titleOrOpts === 'string') {
      if (typeof maybeOptsOrPlaceholder === 'string') {
        opts = { title: titleOrOpts, placeholder: maybeOptsOrPlaceholder };
      } else {
        opts = Object.assign({ title: titleOrOpts }, maybeOptsOrPlaceholder || {});
      }
    } else if (titleOrOpts && typeof titleOrOpts === 'object') {
      opts = Object.assign({}, titleOrOpts);
    }

    var title = opts.title || 'Input';
    var message = opts.message || '';
    var placeholder = opts.placeholder || '';
    var defaultValue = opts.defaultValue !== undefined && opts.defaultValue !== null ? String(opts.defaultValue) : '';
    var confirmText = opts.confirmText || 'OK';
    var cancelText = opts.cancelText || 'Cancel';

    return new Promise(function (resolve) {
      var settled = false;
      var dialog = document.createElement('dialog');
      dialog.className = 'sempkm-dialog';

      dialog.innerHTML =
        '<form method="dialog" class="sempkm-dialog-form">' +
          '<div class="sempkm-dialog-header">' +
            '<h3 class="sempkm-dialog-title">' + _escapeHtml(title) + '</h3>' +
          '</div>' +
          '<div class="sempkm-dialog-body">' +
            (message ? '<p>' + _escapeHtml(message) + '</p>' : '') +
            '<input type="text" class="sempkm-dialog-input input-dialog-field" ' +
              'placeholder="' + _escapeHtml(placeholder) + '" ' +
              'value="' + _escapeHtml(defaultValue) + '" autofocus />' +
          '</div>' +
          '<div class="sempkm-dialog-actions">' +
            '<button type="button" class="btn btn-secondary btn-cancel" data-dialog-action="cancel">' + _escapeHtml(cancelText) + '</button>' +
            '<button type="submit" class="btn btn-primary" data-dialog-action="confirm">' + _escapeHtml(confirmText) + '</button>' +
          '</div>' +
        '</form>';

      function finish(value) {
        if (settled) return;
        settled = true;
        _closeModalDialog(dialog);
        resolve(value);
      }

      var form = dialog.querySelector('form');
      var input = dialog.querySelector('.sempkm-dialog-input');
      var cancelBtn = dialog.querySelector('[data-dialog-action="cancel"]');

      cancelBtn.addEventListener('click', function () { finish(null); });
      form.addEventListener('submit', function (e) {
        e.preventDefault();
        finish(input ? input.value : '');
      });
      dialog.addEventListener('cancel', function (e) {
        e.preventDefault();
        finish(null);
      });
      dialog.addEventListener('click', function (e) {
        if (e.target === dialog) {
          finish(null);
        }
      });

      _openModalDialog(dialog);
      if (input) {
        input.focus();
        if (defaultValue) {
          input.select();
        }
      }
    });
  }

  // -------------------------------------------------------------------------
  // 3. Native [popover].sempkm-popover Positioning Helper
  //    Uses CSS Anchor Positioning when supported, with a compact
  //    viewport-clamped getBoundingClientRect() fallback.
  // -------------------------------------------------------------------------

  /**
   * Position a native [popover] relative to an anchor element.
   *
   * @param {HTMLElement} popoverEl
   * @param {HTMLElement} anchorEl
   * @param {{ offset?: number, open?: boolean }} [options]
   */
  function positionPopover(popoverEl, anchorEl, options) {
    if (!popoverEl || !anchorEl) return;
    var opts = options || {};
    var offset = typeof opts.offset === 'number' ? opts.offset : 4;

    popoverEl.classList.add('sempkm-popover');
    if (!popoverEl.hasAttribute('popover')) {
      popoverEl.setAttribute('popover', 'auto');
    }

    if (_supportsAnchorPositioning()) {
      var anchorName = anchorEl.style.anchorName;
      if (!anchorName) {
        _anchorCounter += 1;
        anchorName = '--sempkm-anchor-' + _anchorCounter;
        anchorEl.style.anchorName = anchorName;
      }
      popoverEl.style.positionAnchor = anchorName;
      popoverEl.style.top = '';
      popoverEl.style.left = '';
      if (opts.open !== false && _supportsPopover(popoverEl)) {
        try { popoverEl.showPopover(); } catch (_) {}
      }
      return;
    }

    // Fallback when @supports not (anchor-name: --a): viewport-clamped fixed coords
    if (opts.open !== false && _supportsPopover(popoverEl)) {
      try { popoverEl.showPopover(); } catch (_) {}
    }
    var margin = 8;
    var anchorRect = anchorEl.getBoundingClientRect();
    var popRect = popoverEl.getBoundingClientRect();
    var vw = window.innerWidth || document.documentElement.clientWidth || 1024;
    var vh = window.innerHeight || document.documentElement.clientHeight || 768;

    var top = anchorRect.bottom + offset;
    if (top + popRect.height > vh - margin && anchorRect.top - offset - popRect.height >= margin) {
      top = anchorRect.top - offset - popRect.height;
    }
    top = Math.max(margin, Math.min(top, Math.max(margin, vh - popRect.height - margin)));
    var left = Math.max(margin, Math.min(anchorRect.left, Math.max(margin, vw - popRect.width - margin)));

    popoverEl.style.position = 'fixed';
    popoverEl.style.margin = '0';
    popoverEl.style.top = Math.round(top) + 'px';
    popoverEl.style.left = Math.round(left) + 'px';
  }

  // -------------------------------------------------------------------------
  // 4. Global htmx Listeners: hx-confirm <dialog> + Error Boundary
  // -------------------------------------------------------------------------

  function _renderInlineErrorCard(target, message, status) {
    if (!target || target.children.length > 0) return;
    var card = document.createElement('div');
    card.className = 'sempkm-error-card';
    card.setAttribute('role', 'alert');
    card.innerHTML =
      '<div class="sempkm-error-card-title">' +
        _escapeHtml(status ? 'Request failed (' + status + ')' : 'Unable to load content') +
      '</div>' +
      '<p class="sempkm-error-card-message">' + _escapeHtml(message) + '</p>';
    target.appendChild(card);
  }

  function _bindGlobalHtmxListeners() {
    if (typeof document === 'undefined' || window.SemPKM._uiChromeBound) return;
    window.SemPKM._uiChromeBound = true;

    // 4a. Route hx-confirm through native <dialog class="sempkm-dialog">
    document.addEventListener('htmx:confirm', function (evt) {
      if (!evt || !evt.detail || !evt.detail.question) {
        return; // Not an hx-confirm request — let htmx proceed normally
      }
      evt.preventDefault();

      var triggerEl = evt.detail.elt;
      var title = (triggerEl && triggerEl.getAttribute && triggerEl.getAttribute('data-confirm-title')) || 'Confirm';
      var confirmText = (triggerEl && triggerEl.getAttribute && triggerEl.getAttribute('data-confirm-ok')) || 'Confirm';
      var isDanger = Boolean(
        (triggerEl && triggerEl.getAttribute && triggerEl.getAttribute('data-confirm-danger') === 'true') ||
        /\b(delete|remove|purge|destroy|reset)\b/i.test(evt.detail.question)
      );

      confirmDialog({
        title: title,
        message: evt.detail.question,
        confirmText: confirmText,
        danger: isDanger
      }).then(function (confirmed) {
        if (confirmed && typeof evt.detail.issueRequest === 'function') {
          evt.detail.issueRequest(true);
        }
      });
    });

    // 4b. Prevent raw JSON error payloads ({"detail":...}) from swapping into DOM panes
    document.addEventListener('htmx:beforeSwap', function (evt) {
      var detail = evt && evt.detail;
      var xhr = detail && detail.xhr;
      if (!xhr || xhr.status < 400) return;

      if (_looksLikeJsonError(xhr)) {
        detail.shouldSwap = false;
      }
    });

    // 4c. Global htmx:responseError — readable toast + clean inline card if target is empty
    document.addEventListener('htmx:responseError', function (evt) {
      var detail = evt && evt.detail;
      var xhr = detail && detail.xhr;
      var status = xhr ? xhr.status : 0;
      var message = extractErrorMessage(xhr, status);
      var toastType = status >= 500 || status === 401 || status === 403 ? 'error' : 'warning';

      showToast(message, { type: toastType, duration: status >= 500 ? 5000 : 4000 });

      if (detail && detail.target && _looksLikeJsonError(xhr)) {
        _renderInlineErrorCard(detail.target, message, status);
      }
    });

    // 4d. Global htmx:sendError — network / offline failure
    document.addEventListener('htmx:sendError', function () {
      showToast('Network error — could not reach the server.', { type: 'error', duration: 5000 });
    });

    // 4e. Server-driven HX-Trigger toast notifications: HX-Trigger: {"sempkm:toast": ...}
    document.addEventListener('sempkm:toast', function (evt) {
      var detail = evt && evt.detail;
      if (!detail) return;
      if (typeof detail === 'string') {
        showToast(detail, { type: 'info' });
        return;
      }
      var msg = detail.message || detail.value || '';
      if (msg) {
        showToast(msg, {
          type: detail.type || detail.level || 'info',
          duration: detail.duration
        });
      }
    });
  }

  _bindGlobalHtmxListeners();

  // Public exports
  window.SemPKM.showToast = showToast;
  window.SemPKM.ui.showToast = showToast;
  window.SemPKM.ui.toast = showToast;
  window.SemPKM.ui.confirm = confirmDialog;
  window.SemPKM.ui.prompt = promptDialog;
  window.SemPKM.ui.positionPopover = positionPopover;
  window.SemPKM.ui.extractErrorMessage = extractErrorMessage;

  // -------------------------------------------------------------------------
  // 5. Navigation progress bar
  //    A 2px bar across the top of the viewport while an htmx page-level
  //    navigation is in flight. It only appears if the request is still
  //    pending after 120ms, so fast swaps stay instant and slow ones get
  //    immediate feedback instead of a frozen-looking page. Background
  //    polling and small fragment refreshes never trigger it.
  // -------------------------------------------------------------------------
  var _progressEl = null;
  var _progressPending = 0;
  var _progressShowTimer = null;
  var _progressHideTimer = null;

  function _isPageNavigation(evt) {
    var d = evt && evt.detail;
    if (!d) return false;
    if (d.boosted) return true;
    var target = d.target;
    if (target && target.id === 'app-content') return true;
    var elt = d.elt;
    return !!(elt && elt.getAttribute && elt.getAttribute('hx-push-url') === 'true');
  }

  function _progressStart() {
    _progressPending++;
    if (_progressPending > 1 || _progressShowTimer) return;
    _progressShowTimer = setTimeout(function () {
      _progressShowTimer = null;
      if (_progressPending < 1) return;
      if (!_progressEl) {
        _progressEl = document.createElement('div');
        _progressEl.id = 'sempkm-progress';
        _progressEl.setAttribute('aria-hidden', 'true');
        document.body.appendChild(_progressEl);
      }
      clearTimeout(_progressHideTimer);
      _progressEl.classList.remove('is-done');
      // Force a reflow so re-adding the class restarts the animation.
      void _progressEl.offsetWidth;
      _progressEl.classList.add('is-active');
    }, 120);
  }

  function _progressDone() {
    _progressPending = Math.max(0, _progressPending - 1);
    if (_progressPending > 0) return;
    if (_progressShowTimer) {
      clearTimeout(_progressShowTimer);
      _progressShowTimer = null;
    }
    if (!_progressEl || !_progressEl.classList.contains('is-active')) return;
    _progressEl.classList.add('is-done');
    _progressHideTimer = setTimeout(function () {
      if (_progressEl) _progressEl.classList.remove('is-active', 'is-done');
    }, 260);
  }

  document.addEventListener('htmx:beforeRequest', function (evt) {
    if (!_isPageNavigation(evt)) return;
    evt.detail.xhr.__sempkmProgress = true;
    _progressStart();
  });

  ['htmx:afterRequest', 'htmx:sendError', 'htmx:timeout', 'htmx:sendAbort'].forEach(function (name) {
    document.addEventListener(name, function (evt) {
      var xhr = evt && evt.detail && evt.detail.xhr;
      if (!xhr || !xhr.__sempkmProgress) return;
      xhr.__sempkmProgress = false;
      _progressDone();
    });
  });

  // Backward-compat global bridge for legacy base.html callers
  window._showGlobalToast = function (message, type) {
    return showToast(message, { type: type || 'info' });
  };
})();
