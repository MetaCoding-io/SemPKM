/**
 * Context Indicator — real-time user context display in the sidebar.
 *
 * Fetches current context on load, then subscribes to SSE for live
 * updates.  Renders location/activity/time chips with Lucide icons.
 * Falls back to "Context unknown" when stale or disconnected.
 *
 * @module context-indicator
 */
(function () {
    'use strict';

    // ── Icon mapping ────────────────────────────────────────────
    var LOCATION_ICON = 'map-pin';

    var ACTIVITY_ICONS = {
        walking:    'footprints',
        driving:    'car',
        stationary: 'armchair',
        cycling:    'bike',
        running:    'footprints'
    };
    var ACTIVITY_DEFAULT_ICON = 'activity';

    var TIME_ICONS = {
        morning:    'sunrise',
        work_hours: 'briefcase',
        afternoon:  'sun',
        evening:    'sunset',
        night:      'moon'
    };
    var TIME_DEFAULT_ICON = 'clock';

    // ── Human-readable labels ───────────────────────────────────
    var TIME_LABELS = {
        morning:    'Morning',
        work_hours: 'Work',
        afternoon:  'Afternoon',
        evening:    'Evening',
        night:      'Night'
    };

    var ACTIVITY_LABELS = {
        walking:    'Walking',
        driving:    'Driving',
        stationary: 'Stationary',
        cycling:    'Cycling',
        running:    'Running'
    };

    // ── DOM references ──────────────────────────────────────────
    var _el = null;
    var _sse = null;
    var _digestState = null;

    // ── Rendering ───────────────────────────────────────────────

    /**
     * Build a single chip element: <span class="context-chip"><i data-lucide="icon"></i><span class="context-chip-label">label</span></span>
     */
    function _chip(icon, label) {
        return '<span class="context-chip">' +
            '<i data-lucide="' + icon + '"></i>' +
            '<span class="context-chip-label">' + _esc(label) + '</span>' +
            '</span>';
    }

    function _sep() {
        return '<span class="context-separator">·</span>';
    }

    /** Minimal HTML escaping */
    function _esc(s) {
        if (!s) return '';
        return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }

    /**
     * Render the context data into the indicator element.
     * @param {object|null} data — ContextData dict from the API, or null
     */
    function _renderContext(data) {
        if (!_el) return;

        // Stale or no context → show "Context unknown"
        if (!data || data.is_stale) {
            _el.classList.add('context-stale');
            _el.innerHTML =
                '<i data-lucide="radar"></i>' +
                '<span class="context-status">Context unknown</span>';
            _renderDigestBadge();
            _refreshIcons();
            return;
        }

        // Build chip list from non-null fields
        var chips = [];

        if (data.location_zone) {
            chips.push(_chip(LOCATION_ICON, data.location_zone));
        }
        if (data.activity) {
            var actIcon = ACTIVITY_ICONS[data.activity] || ACTIVITY_DEFAULT_ICON;
            var actLabel = ACTIVITY_LABELS[data.activity] || data.activity;
            chips.push(_chip(actIcon, actLabel));
        }
        if (data.time_period) {
            var timeIcon = TIME_ICONS[data.time_period] || TIME_DEFAULT_ICON;
            var timeLabel = TIME_LABELS[data.time_period] || data.time_period;
            chips.push(_chip(timeIcon, timeLabel));
        }
        if (data.calendar_event) {
            chips.push(_chip('calendar', data.calendar_event));
        }

        // If somehow all fields are null but not stale, show unknown
        if (chips.length === 0) {
            _el.classList.add('context-stale');
            _el.innerHTML =
                '<i data-lucide="radar"></i>' +
                '<span class="context-status">Context unknown</span>';
            _renderDigestBadge();
            _refreshIcons();
            return;
        }

        // Render active context
        _el.classList.remove('context-stale');
        _el.innerHTML =
            '<i data-lucide="radar"></i>' +
            '<span class="context-chips">' +
            chips.join(_sep()) +
            '</span>';
        _renderDigestBadge();
        _refreshIcons();
    }

    /** Re-initialize Lucide icons within the indicator */
    function _refreshIcons() {
        if (typeof lucide !== 'undefined' && _el) {
            lucide.createIcons({ root: _el });
        }
    }

    // ── Data fetching ───────────────────────────────────────────

    /** Fetch current context from the REST API */
    function _fetchCurrent() {
        apiFetch('/api/context/current', { credentials: 'same-origin', silent: true })
            .then(function (res) {
                return res.json();
            })
            .then(function (json) {
                if (json && json.context) {
                    _renderContext(json.context);
                } else {
                    _renderContext(null);
                }
            })
            .catch(function () {
                _renderContext(null);
            });
    }

    // ── Auto-switch toast notification ─────────────────────────

    /**
     * Show a brief toast notification when persona auto-switches.
     * @param {string} personaName — display name of the activated persona
     * @param {string} ruleName — name of the rule that triggered the switch
     */
    function _showAutoSwitchNotice(personaName, ruleName) {
        var label = 'Auto-switched to ' + personaName;
        if (ruleName && ruleName !== 'auto') {
            label += ' (Rule: ' + ruleName + ')';
        }
        if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
            window.SemPKM.showToast(label, 'info');
            return;
        }

        // Fallback toast when ui-chrome.js is not present
        var existing = document.querySelector('.context-auto-switch-toast');
        if (existing) existing.remove();

        var toast = document.createElement('div');
        toast.className = 'context-auto-switch-toast';
        toast.setAttribute('role', 'status');
        toast.setAttribute('aria-live', 'polite');

        var msg = '<strong>Auto-switched to ' + _esc(personaName) + '</strong>';
        if (ruleName && ruleName !== 'auto') {
            msg += '<span class="context-toast-rule">Rule: ' + _esc(ruleName) + '</span>';
        }
        toast.innerHTML = msg;

        document.body.appendChild(toast);
        toast.offsetHeight; // eslint-disable-line no-unused-expressions
        toast.classList.add('context-toast-visible');

        setTimeout(function () {
            toast.classList.add('context-toast-exit');
            toast.addEventListener('animationend', function () {
                if (toast.parentNode) toast.remove();
            });
            setTimeout(function () {
                if (toast.parentNode) toast.remove();
            }, 500);
        }, 3000);
    }

    // ── SSE connection (prefers unified SemPKM.eventBus) ────────

    function _handlePersonaSwitched(data) {
        if (!data) return;
        var personaId = data.persona_id;
        var personaName = data.persona_name || 'Unknown';
        var ruleName = data.rule_name || '';

        if (typeof window.SemPKM.switchPersona === 'function') {
            window.SemPKM.switchPersona(personaId);
            _showAutoSwitchNotice(personaName, ruleName);
        } else {
            console.warn('[context-indicator] window.SemPKM.switchPersona not available');
        }
    }

    function _handleContextStale() {
        if (_el) {
            _el.classList.add('context-stale');
            var statusSpan = _el.querySelector('.context-status');
            if (statusSpan) {
                statusSpan.textContent = 'Context unknown';
            }
        }
    }

    function _connectSSE() {
        if (window.SemPKM && window.SemPKM.eventBus && typeof window.SemPKM.eventBus.subscribe === 'function') {
            window.SemPKM.eventBus.subscribe('context:update', function (data) {
                _renderContext(data);
            });
            window.SemPKM.eventBus.subscribe('persona:switched', _handlePersonaSwitched);
            window.SemPKM.eventBus.subscribe('context:stale', _handleContextStale);
            return;
        }

        // Legacy fallback when unified eventBus is not loaded
        if (_sse) {
            _sse.close();
        }

        _sse = new EventSource('/api/context/stream');

        _sse.addEventListener('context_update', function (e) {
            try {
                _renderContext(JSON.parse(e.data));
            } catch (err) {
                console.warn('[context-indicator] Failed to parse SSE data:', err);
            }
        });

        _sse.addEventListener('persona_switched', function (e) {
            try {
                _handlePersonaSwitched(JSON.parse(e.data));
            } catch (err) {
                console.error('[context-indicator] persona_switched parse error:', err);
            }
        });

        _sse.addEventListener('context_stale', _handleContextStale);

        _sse.onerror = function () {
            if (_el) {
                _el.classList.add('context-stale');
            }
        };

        window.addEventListener('beforeunload', function () {
            if (_sse) {
                _sse.close();
                _sse = null;
            }
        }, { once: true });
    }

    // ── Elective Suggestion Strip & Adaptive Preview Integration ─

    function _escAttr(s) {
        if (!s) return '';
        return String(s)
            .replace(/&/g, '&amp;')
            .replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;')
            .replace(/</g, '&lt;')
            .replace(/>/g, '&gt;');
    }

    function _fetchJson(url, opts) {
        var fetchFn = (typeof apiFetch === 'function') ? apiFetch : fetch;
        var merged = Object.assign({ credentials: 'same-origin' }, opts || {});
        if (typeof apiFetch === 'function') merged.silent = true;
        return fetchFn(url, merged).then(function (res) {
            if (!res.ok) {
                return res.text().then(function (txt) {
                    throw new Error(txt || ('HTTP ' + res.status));
                });
            }
            return res.json();
        });
    }

    function _openAdaptivePreviewTab(proposalId, title) {
        if (!proposalId) return;
        var dv = window.SemPKM && window.SemPKM._dockview;
        if (!dv || !dv.api) {
            window.location.href = '/browser/adaptive/preview/' + encodeURIComponent(proposalId);
            return;
        }
        var tabKey = 'adaptive-preview:' + proposalId;
        var panelTitle = (title || 'Adaptive View') + ' · preview';
        var existing = dv.panels.find(function (p) { return p.id === tabKey; });
        if (existing) {
            existing.api.setActive();
            if (existing.view && existing.view.content && existing.view.content.element && typeof htmx !== 'undefined') {
                htmx.ajax('GET', '/browser/adaptive/preview/' + encodeURIComponent(proposalId), {
                    target: existing.view.content.element,
                    swap: 'innerHTML'
                });
            }
            return;
        }
        if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
        window.SemPKM._tabMeta[tabKey] = {
            label: panelTitle,
            dirty: false,
            typeIcon: 'sparkles'
        };
        dv.api.addPanel({
            id: tabKey,
            component: 'special-panel',
            params: {
                specialType: 'adaptive/preview/' + encodeURIComponent(proposalId),
                isView: false,
                isSpecial: true
            },
            title: panelTitle
        });
        setTimeout(function () {
            var panel = dv.getGroupPanel ? dv.getGroupPanel(tabKey) : null;
            if (panel && panel.group && panel.group.header && panel.group.header.element) {
                var tabs = panel.group.header.element.querySelectorAll('.dv-tab');
                tabs.forEach(function (t) {
                    if (t.textContent && t.textContent.indexOf('· preview') !== -1) {
                        t.classList.add('adaptive-preview-tab');
                    }
                });
            }
        }, 60);
    }

    function _renderSuggestionStrip(suggestion) {
        var rightContent = document.getElementById('right-content');
        if (!rightContent) return;

        var strip = document.getElementById('adaptive-suggestion-strip');
        if (!strip) {
            strip = document.createElement('div');
            strip.id = 'adaptive-suggestion-strip';
            strip.className = 'adaptive-suggestion-strip';
            strip.setAttribute('data-testid', 'adaptive-suggestion-strip');
            rightContent.appendChild(strip);
        }

        if (!suggestion) {
            strip.innerHTML = '';
            return;
        }

        var spec = suggestion.spec || {};
        var label = spec.label || 'Proposed View';
        var evidence = suggestion.evidence || [];
        var evItemsHtml = evidence.map(function (ev) {
            var ts = (ev.timestamp || '').slice(0, 16).replace('T', ' ');
            return '<li data-event-iri="' + _escAttr(ev.event_iri || '') + '">' +
                '<span class="adaptive-evidence-ts">' + _esc(ts) + '</span>' +
                '<span class="adaptive-evidence-summary">' + _esc(ev.summary || '') + '</span>' +
                '</li>';
        }).join('');

        strip.innerHTML =
            '<div class="adaptive-suggestion-card adaptive-ai-dashed" ' +
                 'data-testid="adaptive-suggestion-card" ' +
                 'data-suggestion-id="' + _escAttr(suggestion.suggestion_id) + '" ' +
                 'data-proposal-id="' + _escAttr(suggestion.proposal_id) + '" ' +
                 'data-label="' + _escAttr(label) + '">' +
                '<div class="adaptive-suggestion-head">' +
                    '<span class="adaptive-suggestion-kicker">Suggestion</span>' +
                    '<span class="adaptive-badge adaptive-badge--ai">AI</span>' +
                '</div>' +
                '<p class="adaptive-suggestion-reason">' + _esc(suggestion.reason || '') + '</p>' +
                '<p class="adaptive-suggestion-headline"><strong>' + _esc(suggestion.headline || label) + '</strong></p>' +
                (suggestion.plain_language_reading
                    ? '<p class="adaptive-suggestion-reading">' + _esc(suggestion.plain_language_reading) + '</p>'
                    : '') +
                '<div class="adaptive-suggestion-actions">' +
                    '<button type="button" class="adaptive-btn adaptive-btn--sm" data-adaptive-action="toggle-why" data-testid="suggestion-why-btn" aria-expanded="false">Why?</button>' +
                    '<button type="button" class="adaptive-btn adaptive-btn--sm adaptive-btn--primary" data-adaptive-action="preview-suggestion" data-proposal-id="' + _escAttr(suggestion.proposal_id) + '" data-label="' + _escAttr(label) + '" data-testid="suggestion-preview-btn">Preview</button>' +
                    '<button type="button" class="adaptive-btn adaptive-btn--sm" data-adaptive-action="keep-suggestion" data-proposal-id="' + _escAttr(suggestion.proposal_id) + '" data-suggestion-id="' + _escAttr(suggestion.suggestion_id) + '" data-label="' + _escAttr(label) + '" data-testid="suggestion-keep-btn">Keep</button>' +
                    '<button type="button" class="adaptive-btn adaptive-btn--sm adaptive-btn--ghost" data-adaptive-action="dismiss-suggestion" data-suggestion-id="' + _escAttr(suggestion.suggestion_id) + '" data-testid="suggestion-dismiss-btn">Dismiss</button>' +
                '</div>' +
                '<div class="adaptive-suggestion-evidence" data-testid="suggestion-evidence" hidden>' +
                    '<div class="adaptive-suggestion-evidence-title">Based on recent activity:</div>' +
                    '<ul class="adaptive-suggestion-evidence-list">' + evItemsHtml + '</ul>' +
                '</div>' +
            '</div>';
    }

    function _loadSuggestionStrip() {
        if (!document.getElementById('right-content')) return;
        _fetchJson('/api/adaptive/suggestions')
            .then(function (data) {
                _renderSuggestionStrip(data && data.suggestion ? data.suggestion : null);
            })
            .catch(function () {
                // Fail silently when unauthenticated or offline
            });
    }

    function _reloadPreviewShell(shell, proposalId) {
        if (!shell || !proposalId) return;
        var target = shell.parentElement || shell;
        fetch('/browser/adaptive/preview/' + encodeURIComponent(proposalId), {
            credentials: 'same-origin',
            headers: { 'HX-Request': 'true' }
        })
            .then(function (r) { return r.text(); })
            .then(function (html) {
                target.innerHTML = html;
            })
            .catch(function (err) {
                console.warn('[adaptive] preview reload failed:', err);
            });
    }

    function _renderDigestBadge() {
        if (!_el) return;
        var existing = _el.querySelector('#adaptive-digest-badge');
        if (!_digestState || !_digestState.has_unreviewed) {
            if (existing) existing.remove();
            return;
        }
        var count = Array.isArray(_digestState.proposals)
            ? _digestState.proposals.filter(function (p) { return !p.applied && !p.dismissed; }).length
            : 0;
        if (count <= 0) {
            if (existing) existing.remove();
            return;
        }
        if (!existing) {
            existing = document.createElement('button');
            existing.type = 'button';
            existing.id = 'adaptive-digest-badge';
            existing.className = 'adaptive-digest-badge';
            existing.setAttribute('data-adaptive-action', 'open-digest');
            existing.setAttribute('data-testid', 'adaptive-digest-badge');
            existing.setAttribute('title', 'Weekly workspace digest proposals ready for review');
            _el.appendChild(existing);
        }
        existing.innerHTML = 'Digest <span class="adaptive-digest-badge-count">' + count + '</span>';
    }

    function _loadDigestBadge() {
        _fetchJson('/api/adaptive/digest')
            .then(function (data) {
                _digestState = data || null;
                _renderDigestBadge();
            })
            .catch(function () {
                // Fail silently when unauthenticated or offline
            });
    }

    function _openAdaptiveSpecialTab(tabKey, specialType, panelTitle, fallbackUrl) {
        var dv = window.SemPKM && window.SemPKM._dockview;
        if (!dv || !dv.api) {
            window.location.href = fallbackUrl;
            return;
        }
        var existing = dv.panels.find(function (p) { return p.id === tabKey; });
        if (existing) {
            existing.api.setActive();
            if (existing.view && existing.view.content && existing.view.content.element && typeof htmx !== 'undefined') {
                htmx.ajax('GET', fallbackUrl, {
                    target: existing.view.content.element,
                    swap: 'innerHTML'
                });
            }
            return;
        }
        if (!window.SemPKM._tabMeta) window.SemPKM._tabMeta = {};
        window.SemPKM._tabMeta[tabKey] = {
            label: panelTitle,
            dirty: false,
            typeIcon: 'sparkles'
        };
        dv.api.addPanel({
            id: tabKey,
            component: 'special-panel',
            params: {
                specialType: specialType,
                isView: false,
                isSpecial: true
            },
            title: panelTitle
        });
    }

    function _reloadAdaptiveUrl(shell, url) {
        if (!shell) return;
        var target = shell.parentElement || shell;
        fetch(url, {
            credentials: 'same-origin',
            headers: { 'HX-Request': 'true' }
        })
            .then(function (r) { return r.text(); })
            .then(function (html) {
                target.innerHTML = html;
            })
            .catch(function (err) {
                console.warn('[adaptive] reload failed:', err);
            });
    }

    function _bindAdaptiveActions() {
        if (!window.SemPKM) window.SemPKM = {};
        window.SemPKM.openAdaptivePreviewTab = _openAdaptivePreviewTab;
        window.SemPKM.refreshSuggestionStrip = _loadSuggestionStrip;
        window.SemPKM.refreshDigestBadge = _loadDigestBadge;
        window.SemPKM.openAdaptiveDigestTab = function () {
            _openAdaptiveSpecialTab('adaptive-digest', 'adaptive/digest', 'Weekly Digest', '/browser/adaptive/digest');
        };

        if (window.SemPKM._adaptiveDelegatedBound) return;
        window.SemPKM._adaptiveDelegatedBound = true;

        document.addEventListener('change', function (e) {
            var chk = e.target && e.target.closest ? e.target.closest('[data-adaptive-action="toggle-digest-proposal"]') : null;
            if (!chk) return;
            var card = chk.closest('.adaptive-digest-card');
            if (card) {
                var badge = card.querySelector('.adaptive-digest-state-badge');
                if (badge) {
                    badge.textContent = chk.checked ? 'Accept' : 'Off';
                    badge.classList.toggle('adaptive-badge--ok', chk.checked);
                }
            }
            var shell = chk.closest('.adaptive-digest-shell') || document;
            var checkedCount = shell.querySelectorAll('.adaptive-digest-checkbox:checked').length;
            var applyBtn = shell.querySelector('[data-adaptive-action="apply-digest"]');
            if (applyBtn) {
                applyBtn.textContent = checkedCount > 0
                    ? ('Apply ' + checkedCount + ' change' + (checkedCount === 1 ? '' : 's'))
                    : 'Apply Selected';
            }
        });

        document.addEventListener('click', function (e) {
            var btn = e.target && e.target.closest ? e.target.closest('[data-adaptive-action]') : null;
            if (!btn) return;
            var action = btn.getAttribute('data-adaptive-action');
            var proposalId = btn.getAttribute('data-proposal-id');
            var shell = btn.closest('.adaptive-preview-shell');

            if (action === 'open-digest') {
                e.preventDefault();
                _openAdaptiveSpecialTab('adaptive-digest', 'adaptive/digest', 'Weekly Digest', '/browser/adaptive/digest');
                return;
            }

            if (action === 'open-routine-preview') {
                e.preventDefault();
                var rid = btn.getAttribute('data-routine-id');
                if (!rid) return;
                var rlabel = btn.getAttribute('data-label') || 'Routine';
                _openAdaptiveSpecialTab(
                    'adaptive-routine:' + rid,
                    'adaptive/routines/' + encodeURIComponent(rid),
                    rlabel + ' · preview',
                    '/browser/adaptive/routines/' + encodeURIComponent(rid)
                );
                return;
            }

            if (action === 'open-workflow-preview') {
                e.preventDefault();
                var wfid = btn.getAttribute('data-workflow-id');
                if (!wfid) return;
                var wlabel = btn.getAttribute('data-label') || 'Workflow';
                _openAdaptiveSpecialTab(
                    'adaptive-workflow-preview:' + wfid,
                    'adaptive/workflows/' + encodeURIComponent(wfid) + '/preview',
                    wlabel + ' · BPMN',
                    '/browser/adaptive/workflows/' + encodeURIComponent(wfid) + '/preview'
                );
                return;
            }

            if (action === 'open-workflow-runner') {
                e.preventDefault();
                var runWfId = btn.getAttribute('data-workflow-id');
                if (!runWfId) return;
                var runLabel = btn.getAttribute('data-label') || 'Workflow';
                if (window.SemPKM && typeof window.SemPKM.openWorkflowTab === 'function') {
                    window.SemPKM.openWorkflowTab(runWfId, runLabel);
                } else {
                    window.location.href = '/browser/workflow/' + encodeURIComponent(runWfId) + '/run';
                }
                return;
            }

            if (action === 'apply-digest') {
                e.preventDefault();
                var dShell = btn.closest('.adaptive-digest-shell') || document;
                var selectedBoxes = dShell.querySelectorAll('.adaptive-digest-checkbox:checked');
                var selectedIds = [];
                selectedBoxes.forEach(function (box) {
                    var pid = box.getAttribute('data-proposal-id') || box.value;
                    if (pid) selectedIds.push(pid);
                });
                if (selectedIds.length === 0) {
                    if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
                        window.SemPKM.showToast('Select at least one proposal to apply', 'info');
                    }
                    return;
                }
                btn.disabled = true;
                _fetchJson('/api/adaptive/digest/apply', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ proposal_ids: selectedIds })
                }).then(function (res) {
                    _loadDigestBadge();
                    _reloadAdaptiveUrl(dShell, '/browser/adaptive/digest');
                    if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
                        window.SemPKM.showToast('Applied ' + (res.applied_count || selectedIds.length) + ' workspace change(s)', 'success');
                    }
                }).catch(function () {
                    btn.disabled = false;
                });
                return;
            }

            if (action === 'dismiss-digest') {
                e.preventDefault();
                var dimShell = btn.closest('.adaptive-digest-shell');
                btn.disabled = true;
                _fetchJson('/api/adaptive/digest/dismiss', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({})
                }).then(function () {
                    _loadDigestBadge();
                    _reloadAdaptiveUrl(dimShell, '/browser/adaptive/digest');
                }).catch(function () {
                    btn.disabled = false;
                });
                return;
            }

            if (action === 'accept-routine') {
                e.preventDefault();
                var acceptRid = btn.getAttribute('data-routine-id');
                if (!acceptRid) return;
                var rShell = btn.closest('#adaptive-routine-preview-shell');
                var digShell = btn.closest('.adaptive-digest-shell');
                btn.disabled = true;
                _fetchJson('/api/adaptive/routines/' + encodeURIComponent(acceptRid) + '/accept', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({})
                }).then(function (res) {
                    if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
                        window.SemPKM.showToast('Routine added to Workflows', 'success');
                    }
                    if (rShell && res && res.workflow_id) {
                        _reloadAdaptiveUrl(
                            rShell,
                            '/browser/adaptive/workflows/' + encodeURIComponent(res.workflow_id) + '/preview'
                        );
                    } else if (digShell) {
                        _reloadAdaptiveUrl(digShell, '/browser/adaptive/digest');
                    }
                }).catch(function () {
                    btn.disabled = false;
                });
                return;
            }

            if (action === 'dismiss-routine') {
                e.preventDefault();
                var disRid = btn.getAttribute('data-routine-id');
                if (!disRid) return;
                var disCard = btn.closest('.adaptive-digest-card');
                var disRShell = btn.closest('#adaptive-routine-preview-shell');
                var disDigShell = btn.closest('.adaptive-digest-shell');
                btn.disabled = true;
                _fetchJson('/api/adaptive/routines/' + encodeURIComponent(disRid) + '/dismiss', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({})
                }).then(function () {
                    if (disCard && disDigShell) {
                        _reloadAdaptiveUrl(disDigShell, '/browser/adaptive/digest');
                    } else if (disRShell) {
                        _reloadAdaptiveUrl(disRShell, '/browser/adaptive/digest');
                    }
                }).catch(function () {
                    btn.disabled = false;
                });
                return;
            }

            if (action === 'toggle-why') {
                e.preventDefault();
                var card = btn.closest('.adaptive-suggestion-card');
                var evBox = card ? card.querySelector('.adaptive-suggestion-evidence') : null;
                if (evBox) {
                    var nextHidden = !evBox.hidden;
                    evBox.hidden = nextHidden;
                    btn.setAttribute('aria-expanded', nextHidden ? 'false' : 'true');
                }
                return;
            }

            if (action === 'preview-suggestion') {
                e.preventDefault();
                _openAdaptivePreviewTab(proposalId, btn.getAttribute('data-label') || 'Suggested View');
                return;
            }

            if (action === 'dismiss-suggestion') {
                e.preventDefault();
                var sugId = btn.getAttribute('data-suggestion-id');
                if (!sugId) return;
                btn.disabled = true;
                _fetchJson('/api/adaptive/suggestions/' + encodeURIComponent(sugId) + '/dismiss', {
                    method: 'POST'
                }).then(function () {
                    _renderSuggestionStrip(null);
                }).catch(function () {
                    btn.disabled = false;
                });
                return;
            }

            if (action === 'keep-suggestion') {
                e.preventDefault();
                if (!proposalId) return;
                btn.disabled = true;
                _fetchJson('/api/adaptive/proposals/' + encodeURIComponent(proposalId) + '/keep', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ label: btn.getAttribute('data-label') || null })
                }).then(function () {
                    _renderSuggestionStrip(null);
                    if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
                        window.SemPKM.showToast('Suggested view saved to My views', 'success');
                    }
                    document.dispatchEvent(new CustomEvent('sempkm:adaptive-view-kept', {
                        detail: { proposalId: proposalId }
                    }));
                }).catch(function () {
                    btn.disabled = false;
                });
                return;
            }

            if (action === 'include-optional') {
                e.preventDefault();
                if (!proposalId) return;
                btn.disabled = true;
                _fetchJson('/api/adaptive/proposals/' + encodeURIComponent(proposalId), {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ include_optional: true, prompt: 'Include them' })
                }).then(function () {
                    _reloadPreviewShell(shell, proposalId);
                }).catch(function () {
                    btn.disabled = false;
                });
                return;
            }

            if (action === 'clarify-chip') {
                e.preventDefault();
                if (!proposalId) return;
                btn.disabled = true;
                _fetchJson('/api/adaptive/proposals/' + encodeURIComponent(proposalId), {
                    method: 'PATCH',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        clarify_property_path: btn.getAttribute('data-property-path'),
                        renderer_type: btn.getAttribute('data-renderer-type') || 'kanban'
                    })
                }).then(function () {
                    _reloadPreviewShell(shell, proposalId);
                }).catch(function () {
                    btn.disabled = false;
                });
                return;
            }

            if (action === 'approve-schema-diff') {
                e.preventDefault();
                if (!proposalId) return;
                btn.disabled = true;
                _fetchJson('/api/adaptive/proposals/' + encodeURIComponent(proposalId) + '/approve-schema-diff', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({})
                }).then(function () {
                    _reloadPreviewShell(shell, proposalId);
                }).catch(function () {
                    btn.disabled = false;
                });
                return;
            }

            if (action === 'keep-proposal') {
                e.preventDefault();
                if (!proposalId) return;
                var nameInput = shell ? shell.querySelector('[data-adaptive-keep-name]') : null;
                var dashSelect = shell ? shell.querySelector('[data-adaptive-pin-dashboard]') : null;
                var payload = {
                    label: nameInput && nameInput.value ? nameInput.value.trim() : null,
                    pin_to_dashboard_id: dashSelect && dashSelect.value ? dashSelect.value : null
                };
                btn.disabled = true;
                _fetchJson('/api/adaptive/proposals/' + encodeURIComponent(proposalId) + '/keep', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payload)
                }).then(function (kept) {
                    _reloadPreviewShell(shell, proposalId);
                    if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
                        window.SemPKM.showToast('View saved', 'success');
                    }
                    document.dispatchEvent(new CustomEvent('sempkm:adaptive-view-kept', {
                        detail: kept
                    }));
                }).catch(function () {
                    btn.disabled = false;
                });
                return;
            }

            if (action === 'open-generic-table') {
                e.preventDefault();
                var tc = btn.getAttribute('data-target-class') || '';
                if (window.SemPKM && typeof window.SemPKM.openGenericViewTab === 'function') {
                    window.SemPKM.openGenericViewTab('table', tc);
                } else if (window.SemPKM && typeof window.SemPKM.openViewTab === 'function') {
                    window.SemPKM.openViewTab('urn:sempkm:view:generic-table', 'Table View', 'table');
                }
            }
        });
    }

    // ── Init ────────────────────────────────────────────────────

    function _init() {
        _bindAdaptiveActions();
        _loadSuggestionStrip();
        _loadDigestBadge();

        _el = document.getElementById('context-indicator');
        if (!_el) return;

        _fetchCurrent();
        _connectSSE();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', _init);
    } else {
        _init();
    }
})();
