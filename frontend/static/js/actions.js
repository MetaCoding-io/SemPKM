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
    'toggle-sidebar-submenu': function (el) { _call('toggleSidebarSubmenu', el); },
    'toggle-developer-mode': function () { _call('toggleDeveloperMode'); },
    'toggle-admin-nav': function () { _call('toggleAdminNav'); },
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
    'set-aesthetic': function (el) { _call('setAesthetic', el.dataset.aestheticValue); },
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

    // Holon / Workspace Lens & Breadcrumb
    'enter-lens': function (el) { _call('enterLens', el.dataset.iri, el.dataset.label); },
    'exit-lens': function () { _call('exitLens'); },
    'lens-home': function () { _call('exitLens'); },
    'lens-pop-to': function (el) {
      var keep = Number(el.dataset.index || 0);
      _call('popLensTo', keep);
    },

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
    'create-note-from-wikilink': function (el) { _call('createNoteFromWikilink', el); },
    'dismiss-wikilink-create-popover': function () { _call('dismissWikilinkCreatePopover'); },
    'link-unlinked-mention': function (el) { _call('linkUnlinkedMention', el); },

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
    'show-settings-category': function (el) { _call('showSettingsCategory', el.dataset.category); },

    // Spatial Canvas toolbar & sessions
    'canvas': function (el) {
      var c = window.SemPKMCanvas;
      if (!c) return;
      var op = el.dataset.canvasOp;
      if (op === 'createDraft') c.createDraft(null, el);
      else if (op === 'createSticky') c.createSticky(null, el);
      else if (op === 'createAiConvo') c.createAiConvo(null, el);
      else if (op === 'setLodTier') c.setLodTier(el.dataset.lodTier, el);
      else if (typeof c[op] === 'function') c[op](el);
    },
    'open-quick-capture': function () { _call('openQuickCapture'); },
    'open-daily-note': function () { _call('openTodayDailyNote'); },
    'daily-note-prev': function (el) { _call('navigateDailyNote', el.dataset.date, 'prev'); },
    'daily-note-next': function (el) { _call('navigateDailyNote', el.dataset.date, 'next'); },
    'open-paper-import': function () { _call('openPaperImport'); },
    'install-research-model': function (el) { _call('installResearchModel', el); },
    'toggle-paper-reader': function (el) { _call('togglePaperReader', el.dataset.safeId, el.dataset.iri); },
    'research-reader-subview': function (el) { _call('switchReaderSubview', el.dataset.safeId, el.dataset.subview); },
    'research-extract-mode': function (el) { _call('switchExtractMode', el.dataset.safeId, el.dataset.mode); },
    'research-use-selection': function (el) { _call('useSelectionAsQuote', el.dataset.safeId); },
    'research-prefill-evidence': function (el) {
      var sid = el.dataset.safeId;
      if (!sid) {
        var split = el.closest('.research-reader-split');
        if (split) sid = split.dataset.safeId || '';
      }
      _call('prefillEvidenceForClaim', sid, el.dataset.claimIri);
    },
    'create-canvas-session': function () { _call('_createCanvasSession'); },
    'open-canvas-session': function (el) { _call('openCanvasTab', el.dataset.sessionId, el.dataset.sessionName); },
    'rename-canvas-session': function (el) { _call('_renameCanvasSession', el.dataset.sessionId, el.dataset.sessionName); },
    'delete-canvas-session': function (el) { _call('_deleteCanvasSession', el.dataset.sessionId, el.dataset.sessionName); },

    // Tabs, views, tours, pagination, dialogs & generic DOM helpers
    'switch-tab': function (el) { _call('switchTab', el.dataset.tabIri); },
    'start-welcome-tour': function () { _call('startWelcomeTour'); },
    'start-create-object-tour': function () { _call('startCreateObjectTour'); },
    'clear-closest': function (el) {
      var target = el.dataset.target ? el.closest(el.dataset.target) : null;
      if (target) target.innerHTML = '';
    },
    'close-dialog': function (el) {
      var dlg = el.closest('dialog');
      if (dlg && typeof dlg.close === 'function') dlg.close();
    },
    'toggle-parent-class': function (el) {
      if (!el.parentElement) return;
      var cls = el.dataset.toggleClass || 'expanded';
      var active = el.parentElement.classList.toggle(cls);
      if (el.dataset.ariaMode === 'inverted') {
        el.setAttribute('aria-expanded', active ? 'false' : 'true');
      } else if (el.dataset.ariaMode === 'normal') {
        el.setAttribute('aria-expanded', active ? 'true' : 'false');
      }
    },
    'graph-fit': function () {
      if (SemPKM._sempkmGraph && typeof SemPKM._sempkmGraph.fit === 'function') SemPKM._sempkmGraph.fit();
    },
    'graph-3d-fit': function () {
      var fg = SemPKM._sempkmGraph3D || window._sempkmGraph3D;
      if (fg && typeof fg.zoomToFit === 'function') fg.zoomToFit(500);
    },
    'toggle-graph-icons': function () { _call('_toggleGraphIcons'); },
    'undo-event': function (el) { _call('sempkmUndoEvent', el.dataset.eventIri, el); },
    'emit-dashboard-context': function (el) { _call('emitDashboardContext', el.dataset.iri, el); },
    'select-reference': function (el) {
      var idx = (el.dataset.index === '' || el.dataset.index === undefined) ? null : Number(el.dataset.index);
      _call('selectReference', el.dataset.fieldId, el.dataset.iri, el.dataset.label, idx);
    },
    'select-tag-suggestion': function (el) {
      var chipWidget = el.closest('.bw-tag-chips-widget');
      if (chipWidget) {
        _call('_bwSelectTagSuggestion', el);
        return;
      }
      var field = el.closest('.tag-autocomplete-field');
      if (field) {
        var input = field.querySelector('input[type="text"]');
        if (input) input.value = el.dataset.tagValue || '';
        var dropdown = field.querySelector('.suggestions-dropdown');
        if (dropdown) dropdown.innerHTML = '';
      }
    },
    'instantiate-template': function (el) { _call('instantiateTemplate', el.dataset.templateId, el.dataset.templateTitle); },
    'pagination-go': function (el) {
      var inp = el.tagName === 'INPUT' ? el : el.previousElementSibling;
      if (!inp) return;
      var p = Number(inp.value);
      var max = Number(inp.dataset.totalPages || inp.max || 0);
      var template = inp.dataset.pagUrl || '';
      if (p >= 1 && p <= max && template && typeof window.htmx !== 'undefined') {
        var url = template.replace('__PAGE__', String(p));
        window.htmx.ajax('GET', url, { target: inp.closest('.group-editor-area'), swap: 'innerHTML' });
      }
    },
    'show-event-in-log': function () { _call('showEventInLog'); },
    'delete-edge': function (el) { _call('deleteEdge', el.dataset.subjectIri, el.dataset.predicateIri, el.dataset.targetIri); },
    'mount-edit': function (el) { _call('mountEdit', el.dataset.mountId); },
    'mount-delete': function (el) { _call('mountDelete', el.dataset.mountId, el.dataset.mountName); },
    'remove-property-row': function (el) { _call('removePropertyRow', el.dataset.rowId); },
    'toggle-all-sections': function (el) { _call('toggleAllSections', el); },
    'submit-form-group': function (el) { _call('_submitFormGroup', el.closest('.form-group-block')); },
    'fg-add-row': function (el) { _call('_fgAddRow', el); },
    'fg-remove-row': function (el) { _call('_fgRemoveRow', el); },
    'bw-step-number': function (el) { _call('_bwStepNumber', el); },
    'bw-select-pill': function (el) { _call('_bwSelectPill', el); },
    'bw-select-rating': function (el) { _call('_bwSelectRating', el); },
    'bw-select-swatch': function (el) { _call('_bwSelectSwatch', el); },
    'bw-date-today': function (el) { _call('_bwDateToday', el); },
    'bw-clear-reference': function (el) { _call('_bwClearReference', el); },
    'bw-add-chip': function (el, evt) {
      if (evt && typeof evt.preventDefault === 'function') evt.preventDefault();
      _call('_bwAddChip', el);
    },
    'bw-remove-chip': function (el) { _call('_bwRemoveChip', el); },
    'bw-markdown-tab': function (el) { _call('_bwMarkdownTab', el); },
    'bw-markdown-format': function (el) { _call('_bwMarkdownFormat', el); },
    'action-bar-trigger': function (el) { _call('_actionBarTrigger', el); },
    'export-dashboard-rdf': function (el) { _call('_exportDashboardRdf', el.dataset.dashboardId, el.dataset.format); },
    'reload-page': function () { window.location.reload(); },
    'history-back': function () { window.history.back(); },
    'navigate-url': function (el) { if (el.dataset.url) window.location.href = el.dataset.url; },
    'open-explorer-and-refresh': function () {
      document.dispatchEvent(new CustomEvent('sempkm:nav-refresh'));
      if (typeof window.openExplorerAndRefresh === 'function') window.openExplorerAndRefresh();
      else window.location.href = '/browser/';
    },
    'remove-parent': function (el) {
      var target = el.dataset.target ? el.closest(el.dataset.target) : el.parentElement;
      if (target) target.remove();
      if (el.dataset.afterFn) _call(el.dataset.afterFn);
    },
    'workflow-navigate': function (el) {
      _call('workflowNavigate', el.dataset.workflowId, Number(el.dataset.delta || 0), el);
    },
    'workflow-goto-step': function (el) {
      _call('workflowGoToStep', el.dataset.workflowId, Number(el.dataset.step || 0), el);
    },
    'toggle-self-class': function (el) {
      el.classList.toggle(el.dataset.toggleClass || 'expanded');
    },
    // Generic declarative page-local function caller (CSP-safe lookup, no eval)
    'call': function (el, evt) {
      if (el.dataset.selfOnly === 'true' && evt && evt.target !== el) return;
      _invokeDeclarative(el, evt, el.dataset.fn);
    }
  };

  function _invokeDeclarative(el, evt, fnName) {
    if (!fnName) return;
    var fn = (el.dataset.scope === 'window') ? window[fnName] : (SemPKM[fnName] || window[fnName]);
    if (typeof fn !== 'function') return;
    var args = [];
    if (el.dataset.passEvent === 'true') args.push(evt);
    if (el.dataset.passEl === 'true') args.push(el);
    if (el.dataset.arg0 !== undefined) args.push(el.dataset.arg0);
    if (el.dataset.arg1 !== undefined) args.push(el.dataset.arg1);
    if (el.dataset.arg2 !== undefined) args.push(el.dataset.arg2);
    if (el.dataset.passChecked === 'true') args.push(el.checked);
    if (el.dataset.passValue === 'true') args.push(el.value);
    if (el.dataset.passElLast === 'true') args.push(el);
    var res = fn.apply(el.dataset.scope === 'window' ? window : SemPKM, args);
    if (res === false && evt && typeof evt.preventDefault === 'function') {
      evt.preventDefault();
    }
    return res;
  }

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
    'object-view-select': function (el) { _call('switchObjectView', el); },
    'config-selector': function (el) { _call('onConfigSelectorChange', el); },
    'graph-layout': function (el) { _call('changeLayout', el.value); },
    'graph-3d-layout': function (el) { _call('changeLayout3D', el.value); },
    'mount-strategy': function (el) { _call('mountStrategyChanged', el.value); },
    'mount-scope': function (el) { _call('mountScopeChanged', el.value); },
    'apply-lint-preset': function (el) { _call('applyLintPreset', el.value); },
    'setting-bool': function (el) { _call('settingChanged', el.dataset.key, el.checked ? 'true' : 'false'); },
    'setting-value': function (el) { _call('settingChanged', el.dataset.key, el.value); },
    'event-autorefresh': function (el) { _call('sempkmToggleAutoRefresh', el.checked); },
    'handle-predicate-change': function (el) { _call('handlePredicateChange', el); },
    'sync-select-label': function (el) {
      var target = el.dataset.labelTarget ? (el.parentElement && el.parentElement.querySelector(el.dataset.labelTarget)) : el.nextElementSibling;
      if (target && el.options && el.selectedIndex >= 0) target.value = el.options[el.selectedIndex].text;
      if (el.dataset.alsoFn) _call(el.dataset.alsoFn, el);
    },
    'select-all-checkboxes': function (el) {
      var sel = el.dataset.targetSelector;
      if (sel) document.querySelectorAll(sel).forEach(function (cb) { cb.checked = el.checked; });
    },
    'show-file-name': function (el) {
      var target = el.dataset.targetId ? document.getElementById(el.dataset.targetId) : null;
      if (target) target.textContent = (el.files && el.files[0]) ? el.files[0].name : '';
    },
    'bw-toggle-sync': function (el) { _call('_bwToggleSync', el); },
    'bw-color-native': function (el) { _call('_bwColorNative', el); },
    'call': function (el, evt) { _invokeDeclarative(el, evt, el.dataset.changeFn || el.dataset.fn); }
  };

  // --- Built-in Input Actions ---
  var inputActions = SemPKM.inputActions = SemPKM.inputActions || {
    'filter-graph': function (el) { _call('filterGraph', el.value); },
    'filter-graph-3d': function (el) { _call('filterGraph3D', el.value); },
    'catalog-filter': function (el) {
      var q = (el.value || '').toLowerCase();
      document.querySelectorAll('.catalog-card').forEach(function (c) {
        var text = ((c.dataset.name || '') + ' ' + (c.dataset.desc || '')).toLowerCase();
        c.style.display = text.includes(q) ? '' : 'none';
      });
    },
    'sanitize-slug': function (el) {
      el.value = el.value.toLowerCase().replace(/[^a-z0-9-]/g, '');
    },
    'bw-slider-sync': function (el) { _call('_bwSliderSync', el); },
    'call': function (el, evt) { _invokeDeclarative(el, evt, el.dataset.inputFn || el.dataset.fn); }
  };

  // --- Built-in Submit Actions ---
  var submitActions = SemPKM.submitActions = SemPKM.submitActions || {
    'create-shared-graph': function (el, evt) { _call('submitCreateSharedGraph', evt); },
    'invite-shared-graph': function (el, evt) { _call('submitInvite', evt, el.dataset.graphId); },
    'mount-submit': function (el, evt) { _call('mountSubmitForm', evt); },
    'research-create-claim': function (el, evt) { _call('submitReaderClaim', el, evt); },
    'research-create-evidence': function (el, evt) { _call('submitReaderEvidence', el, evt); },
    'confirm-submit': function (el, evt) {
      if (!window.confirm(el.dataset.confirmMessage || 'Are you sure?')) {
        evt.preventDefault();
      }
    },
    'call': function (el, evt) { _invokeDeclarative(el, evt, el.dataset.submitFn || el.dataset.fn); }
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
    var el = evt.target;
    if (!el || !el.getAttribute) return;
    if (evt.key === ',' && el.classList && el.classList.contains('bw-chip-input')) {
      evt.preventDefault();
      _call('_bwAddChip', el);
      return;
    }
    if (evt.key === 'Enter' && el.dataset && el.dataset.enterAction) {
      var enterHandler = actions[el.dataset.enterAction];
      if (typeof enterHandler === 'function') enterHandler(el, evt);
      return;
    }
    if (evt.key !== 'Enter' && evt.key !== ' ') return;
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
      // CSP-safe replacements for hx-on::* attributes
      document.body.addEventListener('htmx:afterRequest', function (evt) {
        var el = evt.detail && evt.detail.elt;
        if (!el || !el.dataset || !evt.detail.successful) return;
        if (el.dataset.htmxReload === 'true') window.location.reload();
        if (el.dataset.htmxCloseDeleteConfirm === 'true') _call('closeDeleteConfirm');
      });
      document.body.addEventListener('htmx:afterSettle', function (evt) {
        var el = evt.detail && evt.detail.elt;
        if (!el || !el.dataset) return;
        if (el.dataset.htmxLucide === 'true' && typeof window.lucide !== 'undefined') {
          window.lucide.createIcons({ root: el, attrs: { class: ['lucide'] } });
        }
      });
      document.body.addEventListener('htmx:configRequest', function (evt) {
        var el = evt.detail && evt.detail.elt;
        if (!el) return;
        var reqPath = evt.detail.path || '';
        if (reqPath && typeof SemPKM.getActiveLens === 'function') {
          var activeLens = SemPKM.getActiveLens();
          if (
            activeLens &&
            (
              reqPath.indexOf('/browser/explorer/') === 0 ||
              reqPath.indexOf('/browser/nav-tree') === 0 ||
              reqPath.indexOf('/browser/tree/') === 0 ||
              reqPath.indexOf('/browser/views/') === 0 ||
              reqPath.indexOf('/browser/search') === 0 ||
              reqPath.indexOf('/browser/object-search') === 0
            )
          ) {
            var hasExplicitLens = reqPath.indexOf('lens=') !== -1 ||
              (evt.detail.parameters && Object.prototype.hasOwnProperty.call(evt.detail.parameters, 'lens'));
            if (!hasExplicitLens) {
              evt.detail.parameters = evt.detail.parameters || {};
              evt.detail.parameters['lens'] = activeLens;
            }
          }
        }
        if (evt.detail.path && evt.detail.path.indexOf('/browser/tag-suggestions') !== -1) {
          if (el.classList && el.classList.contains('bw-chip-input')) {
            evt.detail.parameters = { q: el.value || '' };
          }
        }
        if (!el.dataset) return;
        if (el.dataset.htmxSerializeProps === 'create') {
          _call('serializeProperties');
          var inp = document.getElementById('ccf-properties');
          if (inp) evt.detail.parameters['properties'] = inp.value;
        } else if (el.dataset.htmxSerializeProps === 'edit') {
          _call('serializeEditProperties');
          var einp = document.getElementById('ecf-properties');
          if (einp) evt.detail.parameters['properties'] = einp.value;
        }
      });
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', _initBaseShell);
  } else {
    _initBaseShell();
  }
})();
