/**
 * SemPKM Delegated Action Dispatcher (CSP-safe event delegation)
 *
 * Replaces inline onclick/onchange/oninput/onkeydown/ondragstart template
 * handlers with declarative data-action / data-change-action / data-input-action /
 * data-drag-action / data-submit-action attributes routed through a single
 * document-level listener.
 *
 * Also handles active sidebar nav highlighting and safe docs iframe loading
 * (moved out of inline <script> in base.html).
 */
(function () {
  'use strict';

  var SemPKM = window.SemPKM = window.SemPKM || {};
  var actions = SemPKM.actions = SemPKM.actions || {};

  function registerAction(name, fn) {
    actions[name] = fn;
  }
  SemPKM.registerAction = registerAction;

  function _hidePopover(id) {
    var pop = document.getElementById(id || 'user-popover');
    if (pop && typeof pop.hidePopover === 'function') {
      try { pop.hidePopover(); } catch (_) {}
    }
  }

  function _call(fnName) {
    var fn = SemPKM[fnName] || window[fnName];
    if (typeof fn === 'function') {
      var args = Array.prototype.slice.call(arguments, 1);
      return fn.apply(SemPKM, args);
    }
  }

  // --- Built-in Click Actions ---
  var builtInClick = {
    // Sidebar & user menu
    'toggle-sidebar': function () { _call('toggleSidebar'); },
    'toggle-sidebar-group': function (el) { _call('toggleSidebarGroup', el); },
    'hide-popover': function (el) { _hidePopover(el.dataset.popoverId); },
    'open-command-palette': function (el) {
      var n = document.querySelector('ninja-keys');
      if (n && typeof n.open === 'function') {
        if (el.dataset.parent) n.open({ parent: el.dataset.parent });
        else n.open();
      }
      if (el.dataset.hidePopover) _hidePopover(el.dataset.popoverId);
    },
    'set-theme': function (el) { _call('setTheme', el.dataset.themeValue); },
    'clear-and-reload': function () {
      SemPKM._sempkmSkipLayoutSave = true;
      localStorage.clear();
      location.reload();
    },
    'logout': function () {
      if (typeof window.handleLogout === 'function') window.handleLogout();
    },

    // Personas
    'create-persona': function () { _call('createNewPersona'); },
    'switch-persona': function (el) {
      _call('switchPersona', el.dataset.personaId);
      _hidePopover('user-popover');
    },
    'save-persona-state': function () {
      _call('saveCurrentPersonaState');
      _hidePopover('user-popover');
    },

    // Workspace chrome & explorer
    'toggle-pane': function (el) { _call('togglePane', el.dataset.paneId); },
    'toggle-explorer-section': function (el) {
      if (typeof SemPKM.toggleExplorerSection === 'function') {
        SemPKM.toggleExplorerSection(el);
      } else if (el.parentElement) {
        el.parentElement.classList.toggle('expanded');
      }
    },
    'toggle-tree-group': function (el) {
      var exp = el.classList.toggle('expanded');
      el.setAttribute('aria-expanded', exp ? 'true' : 'false');
      var ch = el.nextElementSibling;
      if (ch) ch.style.display = exp ? '' : 'none';
    },
    'bulk-delete-selected': function () { _call('bulkDeleteSelected'); },
    'toggle-explorer-config': function () { _call('toggleExplorerConfig'); },
    'duplicate-explorer-section': function () { _call('duplicateExplorerSection'); },
    'refresh-nav-tree': function () { _call('refreshNavTree'); },
    'start-demo-tour': function () { _call('startDemoTour'); },
    'dismiss-demo-cta': function () {
      if (typeof window.dismissDemoCta === 'function') window.dismissDemoCta();
    },

    // Explorer config panel
    'config-save': function (el) { _call('saveCurrentConfig', el); },
    'config-delete': function (el) { _call('deleteSelectedConfig', el); },
    'config-open-summary': function (el) { _call('_openPanelFromSummary', el); },
    'config-reset-summary': function (el) { _call('_resetFromSummary', el); },
    'config-toggle-sort': function (el) {
      el.dataset.order = el.dataset.order === 'asc' ? 'desc' : 'asc';
      el.innerHTML = el.dataset.order === 'asc' ? '&#9650;' : '&#9660;';
    },
    'config-apply': function (el) { _call('_applyFromPanel', el); },
    'config-reset': function (el) { _call('_resetFromPanel', el); },

    // Navigation & tabs
    'open-tab': function (el) { _call('openTab', el.dataset.iri, el.dataset.label); },
    'tree-leaf-click': function (el, evt) { _call('handleTreeLeafClick', evt, el.dataset.iri, el.dataset.label); },
    'open-canvas-tab': function () { _call('openCanvasTab'); },
    'open-ontology-tab': function () { _call('openOntologyTab'); },
    'open-generic-view': function (el) {
      _call('openGenericViewTab', el.dataset.renderer, el.dataset.scopeQuery || '', el.dataset.label || undefined, el.dataset.typeFilter || '');
    },
    'open-view-tab': function (el) {
      _call('openViewTab', el.dataset.viewId, el.dataset.label, el.dataset.renderer);
    },
    'open-dashboard-tab': function (el) { _call('openDashboardTab', el.dataset.dashboardId, el.dataset.label); },
    'open-dashboard-builder': function (el) {
      if (el.dataset.dashboardId) _call('openDashboardBuilderTab', el.dataset.dashboardId);
      else _call('openDashboardBuilderTab');
    },
    'delete-dashboard': function (el) { _call('_deleteDashboard', el.dataset.dashboardId, el.dataset.label); },
    'open-workflow-tab': function (el) { _call('openWorkflowTab', el.dataset.workflowId, el.dataset.label); },
    'open-workflow-builder': function (el) {
      if (el.dataset.workflowId) _call('openWorkflowBuilderTab', el.dataset.workflowId);
      else _call('openWorkflowBuilderTab');
    },
    'delete-workflow': function (el) { _call('_deleteWorkflow', el.dataset.workflowId, el.dataset.label); },
    'open-app-page-tab': function (el) { _call('openAppPageTab', el.dataset.appId, el.dataset.pageId, el.dataset.label); },
    'open-app-view-tab': function (el) { _call('openAppViewTab', el.dataset.appId, el.dataset.viewId, el.dataset.label); },
    'open-catalog-tab': function () { _call('openCatalogTab'); },
    'open-catalog-detail-tab': function (el) { _call('openCatalogDetailTab', el.dataset.appId, el.dataset.label); },
    'open-mount-settings': function () { _call('openMountSettings'); },
    'close-tab': function (el) { _call('closeTab', el.dataset.tabId); },

    // Views & cards
    'demote-view': function (el) { _call('demoteView', el.dataset.queryId); },
    'delete-saved-view': function (el) { _call('deleteSavedView', el.dataset.viewId); },
    'save-current-view': function (el) { _call('saveCurrentView', el); },
    'open-column-settings': function (el) {
      if (SemPKM.ColumnPrefs && typeof SemPKM.ColumnPrefs.openColumnSettings === 'function') {
        var cols = [];
        try { cols = JSON.parse(el.dataset.columns || '[]'); } catch (_) {}
        SemPKM.ColumnPrefs.openColumnSettings(el.dataset.typeIri || '', cols);
      }
    },
    'focus-card': function (el) {
      if (typeof window.focusCard === 'function') window.focusCard(el.closest('.flip-card'));
    },
    'flip-card': function (el) {
      var card = el.closest('.flip-card');
      if (card) card.classList.toggle('flipped');
    },
    'toggle-card-group': function (el) {
      if (typeof window.toggleCardGroup === 'function') window.toggleCardGroup(el);
    },

    // Object tab & SHACL forms
    'toggle-favorite': function (el) { _call('toggleFavorite', el.dataset.iri); },
    'refresh-object-tab': function (el) { _call('refreshObjectTab', el.dataset.iri); },
    'delete-object': function (el) { _call('deleteObject', el.dataset.iri, el.dataset.label); },
    'toggle-properties': function (el) { _call('toggleProperties', el.dataset.safeId, el.dataset.iri); },
    'toggle-object-mode': function (el) { _call('toggleObjectMode', el.dataset.safeId, el.dataset.iri); },
    'save-current-object': function (el) { _call('saveCurrentObject', el); },
    'editor-action': function (el) { _call('editorAction', el.dataset.editorCmd, el); },
    'toggle-editor-maximize': function (el) { _call('toggleEditorMaximize', el.dataset.safeId, el); },
    'toggle-field-help': function (el) { _call('toggleFieldHelp', el.dataset.fieldId); },
    'remove-multi-value': function (el) { _call('removeMultiValue', el); },
    'add-multi-value': function (el) { _call('addMultiValue', el.dataset.fieldId, el.dataset.propPath, el); },
    'toggle-edge-detail': function (el) { _call('toggleEdgeDetail', el); },
    'toggle-reply-form': function (el) { _call('toggleReplyForm', el); },

    // Lint
    'jump-to-field': function (el) { _call('jumpToField', el.dataset.path); },
    'dismiss-lint-result': function (el) { _call('dismissLintResult', el.dataset.objectIri, el.dataset.sourceShape || el.dataset.ruleIri, el); },
    'suppress-lint-rule': function (el) { _call('suppressLintRule', el.dataset.ruleIri); },
    'apply-lint-preset': function (el) { _call('applyLintPreset', el.dataset.presetId); },
    'save-lint-preset': function () { _call('saveLintPreset'); },
    'delete-lint-preset': function (el) { _call('deleteLintPreset', el.dataset.presetId); },
    'rename-lint-preset': function (el) { _call('renameLintPreset', el.dataset.presetId, el.dataset.presetName); },
    'remove-suppression': function (el) { _call('removeSuppression', el.dataset.suppressionId); },
    'remove-dismissal': function (el) { _call('removeDismissal', el.dataset.dismissalId); },
    'clear-all-suppressions': function () { _call('clearAllSuppressions'); },
    'clear-all-dismissals': function () { _call('clearAllDismissals'); },

    // Federation / Collaboration / Inbox
    'show-create-shared-graph': function () { _call('showCreateSharedGraph'); },
    'hide-create-shared-graph': function () { _call('hideCreateSharedGraph'); },
    'submit-create-shared-graph': function () { _call('submitCreateSharedGraph'); },
    'show-invite-form': function (el) { _call('showInviteForm', el.dataset.graphIri || el.dataset.graphId); },
    'submit-invite': function (el) { _call('submitInvite', el.dataset.graphIri, el.dataset.graphId); },
    'hide-element': function (el) {
      var target = el.dataset.targetId ? document.getElementById(el.dataset.targetId) : null;
      if (target) target.style.display = 'none';
    },
    'sync-shared-graph': function (el) { _call('syncSharedGraph', el.dataset.graphId, el); },
    'dismiss-notification': function (el) {
      if (el.dataset.status) _call('dismissNotification', el.dataset.notifId, el.dataset.status);
      else _call('dismissNotification', el.dataset.notifId);
    },
    'mark-notification-read': function (el) { _call('markNotificationRead', el.dataset.notifId); },
    'sync-from-notification': function (el) { _call('syncFromNotification', el.dataset.notifId, el.dataset.target || el.dataset.graphId); },

    // VFS Mounts settings
    'mount-add-chain-level': function () { _call('addChainLevel'); },
    'mount-apply-chain-preset': function (el) {
      var preset = [];
      try { preset = JSON.parse(el.dataset.preset || '[]'); } catch (_) {}
      _call('applyChainPreset', preset);
    },
    'mount-cancel-edit': function () { _call('mountCancelEdit'); },
    'mount-preview': function () { _call('mountPreview'); },
    'copy-text': function (el) {
      var txt = el.dataset.copyText || '';
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(txt);
      }
      if (el.dataset.copiedLabel) el.textContent = el.dataset.copiedLabel;
    },

    // Settings
    'show-settings-category': function (el) { _call('showSettingsCategory', el.dataset.category); }
  };

  Object.keys(builtInClick).forEach(function (k) {
    if (!actions[k]) actions[k] = builtInClick[k];
  });

  // --- Built-in Change Actions ---
  var changeActions = SemPKM.changeActions = SemPKM.changeActions || {
    'view-type-filter': function (el) {
      var renderer = el.dataset.renderer || 'table';
      var url = '/browser/views/generic/' + encodeURIComponent(renderer) + '?type=' + encodeURIComponent(el.value);
      var toolbar = el.closest('.view-toolbar');
      var scopeSelect = toolbar ? toolbar.querySelector('.view-scope-select') : null;
      var scopeQuery = scopeSelect ? scopeSelect.value : (el.dataset.scopeQuery || '');
      if (scopeQuery) url += '&scope_query=' + encodeURIComponent(scopeQuery);
      var filterInput = toolbar ? toolbar.querySelector('.view-filter-input') : null;
      var filterVal = filterInput ? filterInput.value.trim() : '';
      if (filterVal) url += '&filter=' + encodeURIComponent(filterVal);
      try { localStorage.setItem('sempkm_generic_type_' + renderer, el.value); } catch (_) {}
      var target = el.closest('.group-editor-area') || document.querySelector('.group-editor-area');
      if (target && typeof window.htmx !== 'undefined') {
        window.htmx.ajax('GET', url, { target: target, swap: 'innerHTML' });
      }
    },
    'view-scope-query': function (el) {
      _call('applyScopeQuery', el.value, el.dataset.renderer || 'table', el.dataset.selectedType || '', el);
    },
    'config-selector': function (el) { _call('onConfigSelectorChange', el); },
    'graph-layout': function (el) { _call('changeLayout', el.value); },
    'mount-strategy': function (el) { _call('mountStrategyChanged', el.value); },
    'mount-scope': function (el) { _call('mountScopeChanged', el.value); },
    'apply-lint-preset': function (el) { _call('applyLintPreset', el.value); },
    'setting-bool': function (el) { _call('settingChanged', el.dataset.key, el.checked ? 'true' : 'false'); },
    'setting-value': function (el) { _call('settingChanged', el.dataset.key, el.value); }
  };

  // --- Built-in Input Actions ---
  var inputActions = SemPKM.inputActions = SemPKM.inputActions || {
    'filter-graph': function (el) { _call('filterGraph', el.value); }
  };

  // --- Built-in Submit Actions ---
  var submitActions = SemPKM.submitActions = SemPKM.submitActions || {
    'create-shared-graph': function (el, evt) { _call('submitCreateSharedGraph', evt); },
    'invite-shared-graph': function (el, evt) { _call('submitInvite', evt, el.dataset.graphId); },
    'mount-submit': function (el, evt) { _call('mountSubmitForm', evt); }
  };

  // --- Built-in Dragstart Actions ---
  var dragActions = SemPKM.dragActions = SemPKM.dragActions || {
    'view-embed': function (el, evt) {
      var label = el.dataset.embedLabel || el.dataset.label || '';
      var id = el.dataset.embedId || '';
      var url = el.dataset.embedUrl || '';
      var type = el.dataset.embedType || 'view';
      if (evt.dataTransfer) {
        evt.dataTransfer.setData('text/plain', label);
        evt.dataTransfer.effectAllowed = 'copy';
      }
      SemPKM.__canvasDragPayload = { type: type, id: id, label: label, url: url };
    },
    'object-leaf': function (el, evt) {
      var thisIri = el.dataset.iri || '';
      var thisLabel = el.dataset.label || el.dataset.tooltipLabel || '';
      var items = null;
      if (el.dataset.multiDrag === 'true' && typeof SemPKM.getSelectedIris === 'function') {
        var sel = SemPKM.getSelectedIris();
        var inSel = sel.some(function (s) { return s.iri === thisIri; });
        if (inSel && sel.length > 1) items = sel;
      }
      if (!items) items = [{ iri: thisIri, label: thisLabel }];
      if (evt.dataTransfer) {
        evt.dataTransfer.setData('text/iri', thisIri);
        evt.dataTransfer.setData('text/label', thisLabel);
        evt.dataTransfer.effectAllowed = 'copy';
      }
      SemPKM.__canvasDragPayload = items.length > 1 ? { items: items } : { iri: thisIri, label: thisLabel };
    }
  };

  // --- Document-level Delegated Listeners ---
  document.addEventListener('click', function (evt) {
    var el = evt.target && evt.target.closest ? evt.target.closest('[data-action]') : null;
    if (!el) return;
    if (el.dataset.stopPropagation === 'true') evt.stopPropagation();
    if (el.dataset.preventDefault === 'true' || (el.tagName === 'A' && el.getAttribute('href') === '#')) {
      evt.preventDefault();
    }
    var name = el.dataset.action;
    var handler = actions[name];
    if (typeof handler === 'function') {
      handler(el, evt);
    }
  });

  document.addEventListener('keydown', function (evt) {
    if (evt.key !== 'Enter' && evt.key !== ' ') return;
    var el = evt.target;
    if (!el || !el.getAttribute) return;
    // Only synthesize click for non-native interactive elements (role="button" on div/span)
    var tag = el.tagName;
    if (tag === 'BUTTON' || tag === 'A' || tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (el.getAttribute('role') === 'button' && (el.hasAttribute('data-action') || el.hasAttribute('data-kbd-click'))) {
      evt.preventDefault();
      el.click();
    }
  });

  document.addEventListener('change', function (evt) {
    var el = evt.target && evt.target.closest ? evt.target.closest('[data-change-action]') : null;
    if (!el) return;
    var handler = changeActions[el.dataset.changeAction];
    if (typeof handler === 'function') handler(el, evt);
  });

  document.addEventListener('input', function (evt) {
    var el = evt.target && evt.target.closest ? evt.target.closest('[data-input-action]') : null;
    if (!el) return;
    var handler = inputActions[el.dataset.inputAction];
    if (typeof handler === 'function') handler(el, evt);
  });

  document.addEventListener('submit', function (evt) {
    var el = evt.target && evt.target.closest ? evt.target.closest('[data-submit-action]') : null;
    if (!el) return;
    var handler = submitActions[el.dataset.submitAction];
    if (typeof handler === 'function') handler(el, evt);
  });

  document.addEventListener('dragstart', function (evt) {
    var el = evt.target && evt.target.closest ? evt.target.closest('[data-drag-action]') : null;
    if (!el) return;
    var handler = dragActions[el.dataset.dragAction];
    if (typeof handler === 'function') handler(el, evt);
  });

  // --- Base Shell Nav Highlight & Safe Docs Iframe Loader (moved from base.html inline script) ---
  function updateActiveNav() {
    var path = window.location.pathname;
    var bestLink = null;
    var bestLen = 0;
    var links = document.querySelectorAll('.sidebar-nav .nav-link');
    links.forEach(function (link) {
      link.classList.remove('active');
      var href = link.getAttribute('href');
      if (!href || href === '#') return;
      var match = (path === '/' && href === '/') ||
                  (href !== '/' && path.startsWith(href));
      if (match && href.length > bestLen) {
        bestLen = href.length;
        bestLink = link;
      }
    });
    if (bestLink) bestLink.classList.add('active');
  }

  function loadDocsIframe(url, linkEl) {
    if (!/^(\/|https?:\/\/)/.test(String(url || ''))) {
      console.warn('Blocked disallowed docs iframe URL:', url);
      return false;
    }
    var content = document.getElementById('app-content');
    if (!content) return false;
    var iframe = document.createElement('iframe');
    iframe.src = url;
    iframe.className = 'docs-iframe';
    iframe.title = (linkEl && linkEl.textContent ? linkEl.textContent.trim() : 'Documentation');
    content.innerHTML = '';
    content.appendChild(iframe);
    history.pushState(null, '', url);
    document.querySelectorAll('.sidebar-nav .nav-link').forEach(function (l) {
      l.classList.remove('active');
    });
    if (linkEl) linkEl.classList.add('active');
    return false;
  }

  window.updateActiveNav = updateActiveNav;
  window.loadDocsIframe = loadDocsIframe;
  SemPKM.updateActiveNav = updateActiveNav;
  SemPKM.loadDocsIframe = loadDocsIframe;

  function _initBaseShell() {
    updateActiveNav();
    if (typeof window.checkAuthStatus === 'function') {
      window.checkAuthStatus();
    }
    if (document.body) {
      document.body.addEventListener('htmx:pushedIntoHistory', updateActiveNav);
      document.body.addEventListener('htmx:historyRestore', updateActiveNav);
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', _initBaseShell);
  } else {
    _initBaseShell();
  }
})();
