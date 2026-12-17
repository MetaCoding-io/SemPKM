/**
 * SemPKM Sidebar - collapse/expand toggle, grouped section headers, localStorage persistence.
 */

(function() {
  var SIDEBAR_KEY = 'sempkm_sidebar_collapsed';
  var HOVER_EXPAND_KEY = 'sempkm_sidebar_hover_expand';
  var SECTION_KEY = 'sempkm_sidebar_sections';
  var DEV_MODE_KEY = 'sempkm_dev_mode';
  var ADMIN_NAV_KEY = 'sempkm_show_admin';

  var _hoverOpenTimer = null;
  var _hoverCloseTimer = null;
  var _suppressHoverUntilLeave = false;
  var _pointerInsideSidebar = false;

  function _isHoverExpandEnabled() {
    try {
      return localStorage.getItem(HOVER_EXPAND_KEY) !== 'false';
    } catch (e) {
      return true;
    }
  }

  function _clearHoverTimers() {
    if (_hoverOpenTimer) {
      clearTimeout(_hoverOpenTimer);
      _hoverOpenTimer = null;
    }
    if (_hoverCloseTimer) {
      clearTimeout(_hoverCloseTimer);
      _hoverCloseTimer = null;
    }
  }

  function _setHoverExpanded(expanded) {
    var sidebar = document.getElementById('app-sidebar');
    var layout = document.querySelector('.dashboard-layout, .workspace-layout');
    if (!sidebar || !layout) return;
    if (expanded && layout.classList.contains('sidebar-collapsed') && _isHoverExpandEnabled()) {
      sidebar.classList.add('is-hover-expanded');
      sidebar.setAttribute('data-hover-expanded', 'true');
      layout.classList.add('sidebar-hover-expanded');
    } else {
      sidebar.classList.remove('is-hover-expanded');
      sidebar.removeAttribute('data-hover-expanded');
      layout.classList.remove('sidebar-hover-expanded');
    }
  }

  function _initHoverExpand() {
    var sidebar = document.getElementById('app-sidebar');
    if (!sidebar) return;
    sidebar.setAttribute('data-hover-expand', _isHoverExpandEnabled() ? 'true' : 'false');
    if (sidebar.dataset.hoverPeekBound === 'true') return;
    sidebar.dataset.hoverPeekBound = 'true';

    sidebar.addEventListener('mouseenter', function() {
      _pointerInsideSidebar = true;
      _clearHoverTimers();
      var layout = document.querySelector('.dashboard-layout, .workspace-layout');
      if (!layout || !layout.classList.contains('sidebar-collapsed')) return;
      if (!_isHoverExpandEnabled() || _suppressHoverUntilLeave) return;
      var prefersReduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      _hoverOpenTimer = setTimeout(function() {
        _hoverOpenTimer = null;
        _setHoverExpanded(true);
      }, prefersReduced ? 40 : 120);
    });

    sidebar.addEventListener('mouseleave', function() {
      _pointerInsideSidebar = false;
      _suppressHoverUntilLeave = false;
      _clearHoverTimers();
      var popover = document.getElementById('user-popover');
      if (popover && typeof popover.matches === 'function') {
        try {
          if (popover.matches(':popover-open')) return;
        } catch (e) { /* ignore unsupported pseudo */ }
      }
      var prefersReduced = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      _hoverCloseTimer = setTimeout(function() {
        _hoverCloseTimer = null;
        _setHoverExpanded(false);
      }, prefersReduced ? 40 : 160);
    });
  }

  window.SemPKM.toggleSidebarHoverExpand = function(enable) {
    var next = typeof enable === 'boolean' ? enable : !_isHoverExpandEnabled();
    try {
      localStorage.setItem(HOVER_EXPAND_KEY, next ? 'true' : 'false');
    } catch (e) { /* ignore storage errors */ }
    var sidebar = document.getElementById('app-sidebar');
    if (sidebar) sidebar.setAttribute('data-hover-expand', next ? 'true' : 'false');
    if (!next) {
      _clearHoverTimers();
      _setHoverExpanded(false);
    }
    return next;
  };

  /** Sync aria-expanded on sidebar toggle button */
  function _syncSidebarToggleAria(layout) {
    var toggleBtn = document.querySelector('.sidebar-toggle');
    if (toggleBtn && layout) {
      toggleBtn.setAttribute('aria-expanded', layout.classList.contains('sidebar-collapsed') ? 'false' : 'true');
    }
  }

  /** Read boolean flag from localStorage (defaults to false) */
  function _readFlag(key) {
    try { return localStorage.getItem(key) === 'true'; } catch (e) { return false; }
  }

  function _writeFlag(key, val) {
    try { localStorage.setItem(key, val ? 'true' : 'false'); } catch (e) { /* ignore */ }
  }

  /** Apply Admin and Developer sidebar section visibility + popover toggle badges */
  function _applySidebarVisibility() {
    var showDev = _readFlag(DEV_MODE_KEY);
    var showAdmin = _readFlag(ADMIN_NAV_KEY);

    document.querySelectorAll('.sidebar-debug-group').forEach(function(el) {
      if (showDev) el.removeAttribute('hidden');
      else el.setAttribute('hidden', '');
    });
    document.querySelectorAll('.sidebar-admin-group').forEach(function(el) {
      if (showAdmin) el.removeAttribute('hidden');
      else el.setAttribute('hidden', '');
    });

    var devBtn = document.getElementById('toggle-dev-mode-btn');
    var devBadge = document.getElementById('dev-mode-badge');
    if (devBtn) devBtn.setAttribute('aria-pressed', showDev ? 'true' : 'false');
    if (devBadge) devBadge.textContent = showDev ? 'On' : 'Off';

    var adminBtn = document.getElementById('toggle-admin-nav-btn');
    var adminBadge = document.getElementById('admin-nav-badge');
    if (adminBtn) adminBtn.setAttribute('aria-pressed', showAdmin ? 'true' : 'false');
    if (adminBadge) adminBadge.textContent = showAdmin ? 'On' : 'Off';
  }

  function _syncSettingCheckbox(settingKey, enabled) {
    var cb = document.querySelector('.settings-row[data-key="' + settingKey + '"] input[type="checkbox"]');
    if (cb) cb.checked = !!enabled;
  }

  var _settingQueues = {};
  var _settingSeq = {};
  var _settingInternalEmit = {};

  function _togglePersistedFlag(lsKey, settingKey, btnId) {
    var prev = _readFlag(lsKey);
    var next = !prev;
    var btn = btnId ? document.getElementById(btnId) : null;

    _writeFlag(lsKey, next);
    _applySidebarVisibility();
    _syncSettingCheckbox(settingKey, next);

    if (!window.SemPKMSettings || typeof window.SemPKMSettings.set !== 'function') {
      return Promise.resolve(true);
    }

    var seq = (_settingSeq[settingKey] || 0) + 1;
    _settingSeq[settingKey] = seq;
    if (btn) {
      btn.disabled = true;
      btn.setAttribute('aria-busy', 'true');
    }

    var prevChain = _settingQueues[settingKey] || Promise.resolve();
    var nextChain = prevChain.catch(function() {}).then(function() {
      _settingInternalEmit[settingKey] = (_settingInternalEmit[settingKey] || 0) + 1;
      return window.SemPKMSettings.set(settingKey, next ? 'true' : 'false');
    }).then(function() {
      if (btn && _settingSeq[settingKey] === seq) {
        btn.disabled = false;
        btn.removeAttribute('aria-busy');
      }
      return true;
    }, function(err) {
      console.error('[sidebar] Failed to persist setting "' + settingKey + '":', err);
      if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
        window.SemPKM.showToast('Failed to save sidebar preference', 4000);
      }
      if (_settingSeq[settingKey] === seq) {
        _writeFlag(lsKey, prev);
        _applySidebarVisibility();
        _syncSettingCheckbox(settingKey, prev);
        if (typeof window.SemPKMSettings.fetch === 'function') {
          window.SemPKMSettings.fetch().catch(function() {});
        }
        if (btn) {
          btn.disabled = false;
          btn.removeAttribute('aria-busy');
        }
      }
      return false;
    });

    _settingQueues[settingKey] = nextChain;
    return nextChain;
  }

  /** Toggle Developer sidebar section visibility */
  window.SemPKM.toggleDeveloperMode = function() {
    return _togglePersistedFlag(DEV_MODE_KEY, 'core.developerMode', 'toggle-dev-mode-btn');
  };

  /** Toggle Admin sidebar section visibility */
  window.SemPKM.toggleAdminNav = function() {
    return _togglePersistedFlag(ADMIN_NAV_KEY, 'core.showAdminInSidebar', 'toggle-admin-nav-btn');
  };

  /** Toggle a sidebar submenu (e.g., consolidated Import entry) */
  window.SemPKM.toggleSidebarSubmenu = function(btnEl) {
    if (!btnEl) return;
    var submenu = btnEl.closest('.sidebar-submenu');
    if (!submenu) return;
    var items = submenu.querySelector('.sidebar-submenu-items');
    if (!items) return;

    var layout = document.querySelector('.dashboard-layout, .workspace-layout');
    var wasCollapsed = layout && layout.classList.contains('sidebar-collapsed');
    if (wasCollapsed && typeof window.SemPKM.toggleSidebar === 'function') {
      window.SemPKM.toggleSidebar();
      items.removeAttribute('hidden');
      submenu.classList.add('expanded');
      btnEl.setAttribute('aria-expanded', 'true');
      return;
    }

    var willExpand = items.hasAttribute('hidden');
    if (willExpand) {
      items.removeAttribute('hidden');
      submenu.classList.add('expanded');
      btnEl.setAttribute('aria-expanded', 'true');
    } else {
      items.setAttribute('hidden', '');
      submenu.classList.remove('expanded');
      btnEl.setAttribute('aria-expanded', 'false');
    }
  };

  /** Toggle sidebar collapse state */
  window.SemPKM.toggleSidebar = function() {
    var layout = document.querySelector('.dashboard-layout, .workspace-layout');
    if (!layout) return;
    _clearHoverTimers();
    _setHoverExpanded(false);
    var isCollapsed = layout.classList.toggle('sidebar-collapsed');
    _suppressHoverUntilLeave = isCollapsed;
    try {
      localStorage.setItem(SIDEBAR_KEY, isCollapsed ? 'true' : 'false');
    } catch (e) { /* ignore storage errors */ }
    _syncSidebarToggleAria(layout);

    // After transition, dispatch resize so Split.js recalculates
    // (Research Pitfall 3: Split.js may need recalc after container width change)
    setTimeout(function() {
      window.dispatchEvent(new Event('resize'));
    }, 250); // Match CSS transition duration
  };

  /** Toggle a sidebar group's collapsed state */
  window.SemPKM.toggleSidebarGroup = function(headerEl) {
    var group = headerEl.closest('.sidebar-group');
    if (!group) return;
    var isCollapsed = group.classList.toggle('collapsed');
    headerEl.setAttribute('aria-expanded', isCollapsed ? 'false' : 'true');
    _saveSectionStates();
  };

  /** Save section collapse states to localStorage */
  function _saveSectionStates() {
    var states = {};
    document.querySelectorAll('.sidebar-group').forEach(function(g) {
      var key = g.getAttribute('data-group');
      if (key) states[key] = g.classList.contains('collapsed');
    });
    try {
      localStorage.setItem(SECTION_KEY, JSON.stringify(states));
    } catch (e) { /* ignore storage errors */ }
  }

  /** Restore section collapse states from localStorage */
  function _restoreSectionStates() {
    var raw = null;
    try { raw = localStorage.getItem(SECTION_KEY); } catch (e) {}
    if (!raw) return;
    try {
      var states = JSON.parse(raw);
      Object.keys(states).forEach(function(key) {
        var group = document.querySelector('.sidebar-group[data-group="' + key + '"]');
        if (group) {
          group.classList.toggle('collapsed', !!states[key]);
          var hdr = group.querySelector('.sidebar-group-header');
          if (hdr) hdr.setAttribute('aria-expanded', states[key] ? 'false' : 'true');
        }
      });
    } catch (e) { /* ignore parse errors */ }
  }

  /** Restore sidebar collapse state from localStorage.
   *  Defaults to the 48px collapsed icon rail in /browser/ workspace ONLY
   *  when the user has no explicit saved preference.
   */
  function _restoreSidebarState() {
    var layout = document.querySelector('.dashboard-layout, .workspace-layout');
    if (!layout) return;
    var hadNoTransition = document.documentElement.classList.contains('no-transition');
    if (!hadNoTransition) {
      document.documentElement.classList.add('no-transition');
    }
    var saved = null;
    try { saved = localStorage.getItem(SIDEBAR_KEY); } catch (e) {}
    if (saved === 'true') {
      layout.classList.add('sidebar-collapsed');
    } else if (saved === 'false') {
      layout.classList.remove('sidebar-collapsed');
    } else if (layout.classList.contains('workspace-layout') ||
               (window.location && window.location.pathname && window.location.pathname.indexOf('/browser') === 0)) {
      layout.classList.add('sidebar-collapsed');
    }
    // Flush layout while html.no-transition is active so initial load never animates 220px -> 48px
    void layout.offsetWidth;
    if (!hadNoTransition) {
      requestAnimationFrame(function() {
        document.documentElement.classList.remove('no-transition');
      });
    }
    _syncSidebarToggleAria(layout);
  }

  /** Initialize Lucide icons scoped to the sidebar */
  function _initLucideIcons() {
    if (typeof lucide !== 'undefined' && lucide.createIcons) {
      var sidebarRoot = document.querySelector('.sidebar, #sidebar, nav.sidebar-nav');
      lucide.createIcons({ root: sidebarRoot || document });
      // Dashboard pages rendered server-side on a full page load never pass
      // through htmx:afterSwap, so icons in their content need one scan too.
      // (The workspace initialises its own icons.)
      var pageContent = document.querySelector('.dashboard-layout #app-content');
      if (sidebarRoot && pageContent) {
        lucide.createIcons({ root: pageContent });
      }
    }
  }

  /** Generate initials from user name */
  function _getInitials(name) {
    if (!name) return '?';
    var parts = name.trim().split(/\s+/);
    if (parts.length >= 2) return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
    return parts[0][0].toUpperCase();
  }

  /** Deterministic color from name */
  function _getAvatarColor(name) {
    var colors = ['#4A90D9', '#E67E22', '#27AE60', '#8E44AD', '#E74C3C', '#16A085', '#F39C12', '#2C3E50'];
    if (!name) return colors[0];
    var hash = 0;
    for (var i = 0; i < name.length; i++) hash = name.charCodeAt(i) + ((hash << 5) - hash);
    return colors[Math.abs(hash) % colors.length];
  }

  /** Initialize user avatars */
  function _initUserAvatars() {
    var avatarEl = document.getElementById('user-avatar');
    var avatarPopoverEl = document.getElementById('user-avatar-popover');
    if (!avatarEl) return;

    // Read name from the adjacent .user-name element
    var nameEl = avatarEl.parentElement && avatarEl.parentElement.querySelector('.user-name');
    var name = nameEl ? nameEl.textContent.trim() : 'User';

    var initials = _getInitials(name);
    var color = _getAvatarColor(name);

    // Set both avatars (sidebar + popover header)
    [avatarEl, avatarPopoverEl].forEach(function(el) {
      if (!el) return;
      el.textContent = initials;
      el.style.backgroundColor = color;
    });
  }

  /** Re-initialize Lucide icons when popover is shown */
  function _initPopoverIcons() {
    var popover = document.getElementById('user-popover');
    if (!popover) return;
    popover.addEventListener('toggle', function(e) {
      if (e.newState === 'open' && typeof lucide !== 'undefined') {
        lucide.createIcons({ root: popover });
      } else if (e.newState === 'closed' && !_pointerInsideSidebar) {
        _setHoverExpanded(false);
      }
    });
  }

  // Expose avatar helpers for potential reuse
  window.SemPKM.getAvatarColor = _getAvatarColor;
  window.SemPKM.getInitials = _getInitials;

  /** Initialize on DOM ready */
  function init() {
    _restoreSidebarState();
    _restoreSectionStates();
    _applySidebarVisibility();
    _initLucideIcons();
    _initUserAvatars();
    _initPopoverIcons();
    _initHoverExpand();

    if (!window.SemPKM._sidebarSettingsSyncBound) {
      window.SemPKM._sidebarSettingsSyncBound = true;
      document.addEventListener('sempkm:settings-loaded', function(e) {
        var data = e && e.detail;
        if (!data || typeof data !== 'object') return;
        if ('core.developerMode' in data) {
          _writeFlag(DEV_MODE_KEY, data['core.developerMode'] === 'true');
        }
        if ('core.showAdminInSidebar' in data) {
          _writeFlag(ADMIN_NAV_KEY, data['core.showAdminInSidebar'] === 'true');
        }
        _applySidebarVisibility();
      });
      document.addEventListener('sempkm:setting-changed', function(e) {
        var detail = e && e.detail;
        if (!detail) return;
        if (_settingInternalEmit[detail.key] > 0) {
          _settingInternalEmit[detail.key] -= 1;
          return;
        }
        if (detail.key === 'core.developerMode') {
          _writeFlag(DEV_MODE_KEY, detail.value === 'true');
          _applySidebarVisibility();
        } else if (detail.key === 'core.showAdminInSidebar') {
          _writeFlag(ADMIN_NAV_KEY, detail.value === 'true');
          _applySidebarVisibility();
        }
      });
    }

    // Global Alt+Shift+\ shortcut to toggle the navigation sidebar (non-colliding with Alt+\ Split Right)
    if (!window.SemPKM._sidebarShortcutBound) {
      window.SemPKM._sidebarShortcutBound = true;
      document.addEventListener('keydown', function(e) {
        if (e.altKey && e.shiftKey && !e.ctrlKey && !e.metaKey &&
            (e.key === '|' || e.code === 'Backslash')) {
          e.preventDefault();
          if (typeof window.SemPKM.toggleSidebar === 'function') {
            window.SemPKM.toggleSidebar();
          }
        }
      });
    }

    // Single deduplicated htmx:afterSwap Lucide icon scan scoped to swapped target
    if (!window.SemPKM._lucideSwapListenerBound) {
      window.SemPKM._lucideSwapListenerBound = true;
      document.addEventListener('htmx:afterSwap', function(e) {
        if (e.detail && e.detail.target && typeof lucide !== 'undefined' && lucide.createIcons) {
          lucide.createIcons({ root: e.detail.target });
        }
      });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

})();
