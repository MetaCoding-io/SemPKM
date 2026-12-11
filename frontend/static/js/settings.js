(function () {
  'use strict';

  var _cache = null;  // resolved settings dict from server

  function fetchSettings() {
    return apiFetch('/browser/settings/data', { credentials: 'include', silent: true })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        _cache = data;
        document.dispatchEvent(new CustomEvent('sempkm:settings-loaded', {
          detail: data
        }));
        return data;
      });
  }

  function get(key) {
    return _cache ? _cache[key] : null;
  }

  function set(key, value) {
    if (_cache) _cache[key] = value;
    document.dispatchEvent(new CustomEvent('sempkm:setting-changed', {
      detail: { key: key, value: value }
    }));
    return apiFetch('/browser/settings/' + encodeURIComponent(key), {
      method: 'PUT',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ value: value }),
      silent: true
    });
  }

  function reset(key) {
    return apiFetch('/browser/settings/' + encodeURIComponent(key), {
      method: 'DELETE',
      credentials: 'include',
      silent: true
    }).then(function (r) { return r.json(); })
      .then(function (data) {
        if (_cache) _cache[key] = data.default_value;
        document.dispatchEvent(new CustomEvent('sempkm:setting-changed', {
          detail: { key: key, value: data.default_value }
        }));
        return data;
      });
  }

  window.SemPKMSettings = { get: get, set: set, reset: reset, fetch: fetchSettings };

  window.SemPKM = window.SemPKM || {};
  window.SemPKM.toggleCloudZeroPeek = function (disabled) {
    var desired = Boolean(disabled);
    var toggleEl = document.getElementById('cloud-zero-peek-toggle');
    var statusEl = document.getElementById('cloud-zero-peek-status');
    if (toggleEl) toggleEl.disabled = true;

    return apiFetch('/api/auth/cloud-sso/settings', {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ zero_peek_disabled: desired }),
      silent: true
    })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        var active = Boolean(data && data.zero_peek_disabled);
        if (toggleEl) toggleEl.checked = active;
        if (statusEl) {
          statusEl.textContent = active ? 'Zero-Peek enabled' : 'Cloud SSO allowed';
        }
        if (typeof window.SemPKM.showToast === 'function') {
          window.SemPKM.showToast(
            active
              ? 'Zero-Peek enabled — Cloud SSO logins blocked'
              : 'Zero-Peek disabled — Cloud SSO logins allowed',
            { type: 'success' }
          );
        }
        return data;
      })
      .catch(function (err) {
        if (toggleEl) toggleEl.checked = !desired;
        if (statusEl) statusEl.textContent = 'Update failed';
        if (typeof window.SemPKM.showToast === 'function') {
          window.SemPKM.showToast('Failed to update Zero-Peek setting', { type: 'error' });
        }
        throw err;
      })
      .finally(function () {
        if (toggleEl) toggleEl.disabled = false;
      });
  };

  // Auto-fetch on DOM ready so cache is warm
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', fetchSettings);
  } else {
    fetchSettings();
  }
})();
