/**
 * SemPKM Sidebar - collapse/expand toggle, grouped section headers, localStorage persistence.
 */

(function() {
  var SIDEBAR_KEY = 'sempkm_sidebar_collapsed';
  var SECTION_KEY = 'sempkm_sidebar_sections';

  /** Sync aria-expanded on sidebar toggle button */
  function _syncSidebarToggleAria(layout) {
    var toggleBtn = document.querySelector('.sidebar-toggle');
    if (toggleBtn && layout) {
      toggleBtn.setAttribute('aria-expanded', layout.classList.contains('sidebar-collapsed') ? 'false' : 'true');
    }
  }

  /** Toggle sidebar collapse state */
  window.SemPKM.toggleSidebar = function() {
    var layout = document.querySelector('.dashboard-layout, .workspace-layout');
    if (!layout) return;
    var isCollapsed = layout.classList.toggle('sidebar-collapsed');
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
    _syncSidebarToggleAria(layout);
  }

  /** Initialize Lucide icons scoped to the sidebar */
  function _initLucideIcons() {
    if (typeof lucide !== 'undefined' && lucide.createIcons) {
      var sidebarRoot = document.querySelector('.sidebar, #sidebar, nav.sidebar-nav');
      lucide.createIcons({ root: sidebarRoot || document });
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
    _initLucideIcons();
    _initUserAvatars();
    _initPopoverIcons();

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
