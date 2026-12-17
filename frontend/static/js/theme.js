/**
 * SemPKM Theme Toggle
 *
 * Manages tri-state theme switching (Light / System / Dark),
 * localStorage persistence, third-party library integration,
 * and the no-transition class removal after initial paint.
 */
(function () {
  'use strict';

  var THEME_KEY = 'sempkm_theme';
  var AESTHETIC_KEY = 'sempkm_aesthetic';
  var VALID_AESTHETICS = ['studio', 'ide', 'editorial'];
  var AESTHETIC_LABELS = {
    studio: 'Studio',
    ide: 'IDE',
    editorial: 'Editorial'
  };

  function getStoredPreference() {
    return localStorage.getItem(THEME_KEY) || 'system';
  }

  function normalizeAesthetic(value) {
    return VALID_AESTHETICS.indexOf(value) !== -1 ? value : 'studio';
  }

  function getStoredAesthetic() {
    try {
      return normalizeAesthetic(localStorage.getItem(AESTHETIC_KEY) || 'studio');
    } catch (_) {
      return 'studio';
    }
  }

  function resolveTheme(preference) {
    if (preference === 'dark') return 'dark';
    if (preference === 'light') return 'light';
    // System: check OS preference once at load
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }

  function syncStyleUI() {
    var pref = getStoredPreference();
    document.querySelectorAll('.theme-btn').forEach(function (btn) {
      var active = btn.dataset.themeValue === pref;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });

    var aesthetic = getStoredAesthetic();
    document.querySelectorAll('.aesthetic-btn, .style-preset-card').forEach(function (btn) {
      var active = btn.dataset.aestheticValue === aesthetic;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });

    var badge = document.getElementById('sidebar-aesthetic-badge');
    if (badge) {
      badge.textContent = AESTHETIC_LABELS[aesthetic] || 'Studio';
    }
  }

  function applyAesthetic(preset) {
    var resolved = normalizeAesthetic(preset);
    document.documentElement.setAttribute('data-aesthetic', resolved);
    syncStyleUI();
    document.dispatchEvent(new CustomEvent('sempkm:aesthetic-changed', {
      detail: { aesthetic: resolved }
    }));
  }

  function applyTheme(resolved) {
    document.documentElement.setAttribute('data-theme', resolved);

    // Toggle ninja-keys dark class
    var ninja = document.querySelector('ninja-keys');
    if (ninja) {
      if (resolved === 'dark') {
        ninja.classList.add('dark');
      } else {
        ninja.classList.remove('dark');
      }
    }

    // Switch highlight.js theme
    var hljsLink = document.getElementById('hljs-theme');
    if (hljsLink) {
      // Use data attributes if set (production mode with local vendored assets)
      var lightHref = hljsLink.getAttribute('data-light-href');
      var darkHref = hljsLink.getAttribute('data-dark-href');
      if (lightHref && darkHref) {
        var nextHref = (resolved === 'dark') ? darkHref : lightHref;
        // Skip nonexistent dev-mode /css/hljs-github*.css fallback when no manifest is loaded
        if (nextHref.indexOf('/assets/') === 0 || nextHref.indexOf('http') === 0) {
          hljsLink.href = nextHref;
        }
      }
    }

    // Update toggle UI active state
    syncStyleUI();

    // Remove no-transition class after first paint
    requestAnimationFrame(function () {
      document.documentElement.classList.remove('no-transition');
    });

    // Switch CodeMirror editors via Compartment reconfigure
    if (typeof window.SemPKM.switchEditorThemes === 'function') {
      window.SemPKM.switchEditorThemes(resolved === 'dark');
    }

    // Switch Cytoscape graph styles
    if (typeof window.SemPKM.switchGraphTheme === 'function') {
      window.SemPKM.switchGraphTheme(resolved === 'dark');
    }

    // Dispatch event for any other listeners
    document.dispatchEvent(new CustomEvent('sempkm:theme-changed', {
      detail: { theme: resolved, preference: getStoredPreference() }
    }));
  }

  window.SemPKM.setTheme = function (preference) {
    localStorage.setItem(THEME_KEY, preference);
    applyTheme(resolveTheme(preference));
    // Persist to server settings so refresh survives.
    // SemPKMSettings.set() dispatches sempkm:setting-changed, but that listener
    // calls applyTheme() directly (not setTheme()), so there is no infinite loop.
    if (window.SemPKMSettings && typeof window.SemPKMSettings.set === 'function') {
      window.SemPKMSettings.set('core.theme', preference);
    }
  };

  window.SemPKM.getAesthetic = getStoredAesthetic;

  window.SemPKM.setAesthetic = function (preset) {
    var resolved = normalizeAesthetic(preset);
    try { localStorage.setItem(AESTHETIC_KEY, resolved); } catch (_) {}
    applyAesthetic(resolved);
    if (window.SemPKMSettings && typeof window.SemPKMSettings.set === 'function') {
      window.SemPKMSettings.set('core.aesthetic', resolved);
    }
  };

  // On load: wire up third-party libs and active states.
  // The anti-FOUC inline script in <head> already set data-theme and data-aesthetic visually.
  var pref = getStoredPreference();
  applyAesthetic(getStoredAesthetic());
  applyTheme(resolveTheme(pref));

  // Re-apply active states when user or style popover opens (Lucide icons reinitialize)
  document.addEventListener('toggle', function (e) {
    if (e.target && (e.target.id === 'user-popover' || e.target.id === 'style-popover')) {
      syncStyleUI();
      // Re-create Lucide icons scoped strictly to the popover
      if (typeof lucide !== 'undefined' && typeof lucide.createIcons === 'function') {
        lucide.createIcons({ root: e.target });
      }
    }
  }, true);

  // Settings system integration: react to sempkm:setting-changed for core.theme & core.aesthetic.
  // Calls applyTheme()/applyAesthetic() directly to avoid re-entering SemPKMSettings.set().
  document.addEventListener('sempkm:setting-changed', function (e) {
    if (!e.detail) return;
    if (e.detail.key === 'core.theme') {
      var newTheme = e.detail.value;
      try { localStorage.setItem(THEME_KEY, newTheme); } catch (_) {}
      applyTheme(resolveTheme(newTheme));
    } else if (e.detail.key === 'core.aesthetic') {
      var newAesthetic = normalizeAesthetic(e.detail.value);
      try { localStorage.setItem(AESTHETIC_KEY, newAesthetic); } catch (_) {}
      applyAesthetic(newAesthetic);
    }
  });

  // On DOMContentLoaded, sync theme & aesthetic from server settings if different from localStorage fast-path
  document.addEventListener('DOMContentLoaded', function () {
    // Small delay to let settings.js auto-fetch complete
    setTimeout(function () {
      if (!window.SemPKMSettings) return;
      var serverTheme = window.SemPKMSettings.get('core.theme');
      if (serverTheme) {
        var localTheme;
        try { localTheme = localStorage.getItem('sempkm_theme'); } catch (_) { localTheme = null; }
        if (serverTheme !== localTheme && typeof window.SemPKM.setTheme === 'function') {
          window.SemPKM.setTheme(serverTheme);
          try { localStorage.setItem('sempkm_theme', serverTheme); } catch (_) {}
        }
      }
      var serverAesthetic = window.SemPKMSettings.get('core.aesthetic');
      if (serverAesthetic) {
        var localAesthetic;
        try { localAesthetic = localStorage.getItem(AESTHETIC_KEY); } catch (_) { localAesthetic = null; }
        if (serverAesthetic !== localAesthetic && typeof window.SemPKM.setAesthetic === 'function') {
          window.SemPKM.setAesthetic(serverAesthetic);
          try { localStorage.setItem(AESTHETIC_KEY, normalizeAesthetic(serverAesthetic)); } catch (_) {}
        }
      }
    }, 300);
  });

})();
