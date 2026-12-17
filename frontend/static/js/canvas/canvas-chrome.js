/**
 * SemPKM Spatial Canvas — Chrome v4 (floating islands, tool rail, tooltips, popover placement)
 *
 * The canvas chrome is assembled by several feature modules that each inject
 * their own text-only buttons (craft, vocab, lens, formalize, sources-ai). This
 * module is the single place that turns those buttons into one coherent,
 * icon-first interface:
 *
 *   1. TOOL_META — icon, short label, shortcut and rail group for every tool,
 *      keyed by the button's stable `data-role`. Feature modules keep owning
 *      their buttons and click handlers; adding a tool only needs a row here.
 *   2. decorate() — stamps icons / aria-labels / rail groups onto those buttons.
 *   3. Tooltips — one shared rich tooltip (label, description, shortcut) that
 *      opens on the side facing the canvas for whichever island it belongs to.
 *   4. Popover placement — popovers opened from the bottom dock, the left rail
 *      or the zoom island are flipped to open *away* from their trigger and are
 *      kept inside the viewport (they used to open downward off-screen).
 *   5. Status line — transient status messages fade out instead of occupying
 *      a permanent footer row.
 *
 * Exposes window.SemPKMCanvasChrome (and __SemPKMCanvasModules.chrome).
 */
(function (root) {
  'use strict';

  // Rail groups, top to bottom. Buttons are ordered by group via CSS `order`.
  var RAIL_GROUPS = ['navigate', 'arrange', 'lens', 'formalize', 'time'];

  var TOOL_META = {
    // ── Bottom dock: creation tools ──────────────────────────────────
    'canvas-add-draft': { icon: 'file-plus-2', label: 'Draft card', kbd: 'Double-click' },
    'canvas-add-sticky': { icon: 'sticky-note', label: 'Sticky note' },
    'canvas-shape-menu': { icon: 'shapes', label: 'Shapes, text & media' },
    'canvas-annotation-mode': { icon: 'move-up-right', label: 'Arrow' },
    'canvas-add-frame': { icon: 'frame', label: 'Smart Frame' },
    'canvas-embed-picker': { icon: 'layout-grid', label: 'Embed' },
    'canvas-ink-btn': { icon: 'pen-tool', label: 'Ink' },
    'canvas-add-convo': { icon: 'sparkles', label: 'AI Convo' },

    // ── Top-right actions ────────────────────────────────────────────
    'canvas-export-menu': { icon: 'download', label: 'Export' },

    // ── Left rail: navigate ──────────────────────────────────────────
    'canvas-find-toggle': { icon: 'search', label: 'Find', kbd: 'Ctrl+F', group: 'navigate' },
    'canvas-outline-toggle': { icon: 'list-tree', label: 'Outline', group: 'navigate' },
    'canvas-shelf-toggle': { icon: 'archive', label: 'Shelf', group: 'navigate' },

    // ── Left rail: arrange ───────────────────────────────────────────
    'canvas-auto-tidy': { icon: 'network', label: 'Tidy mind-map', group: 'arrange' },
    'canvas-arrange-menu': { icon: 'align-horizontal-distribute-center', label: 'Arrange', group: 'arrange' },
    'canvas-subgraph-layout-btn': { icon: 'workflow', label: 'Auto-layout', group: 'arrange' },

    // ── Left rail: semantic lens ─────────────────────────────────────
    'canvas-lens-menu': { icon: 'glasses', label: 'Lenses', group: 'lens' },
    'canvas-edge-filter-btn': { icon: 'filter', label: 'Edge filters', group: 'lens' },
    'canvas-structure-lens-btn': { icon: 'scan-search', label: 'Structure lens', group: 'lens' },
    'canvas-macro-cluster-btn': { icon: 'boxes', label: 'Clusters', group: 'lens' },

    // ── Left rail: formalize ─────────────────────────────────────────
    'canvas-formalize-menu': { icon: 'git-pull-request-arrow', label: 'Formalize', group: 'formalize' },
    'canvas-sources-btn': { icon: 'quote', label: 'Sources', group: 'formalize' },
    'canvas-diagram-btn': { icon: 'git-fork', label: 'Diagram', group: 'formalize' },

    // ── Left rail: time & narrative ──────────────────────────────────
    'canvas-trails-btn': { icon: 'route', label: 'Trails', group: 'time' },
    'canvas-snapshots-btn': { icon: 'camera', label: 'Snapshots', group: 'time' },
    'canvas-timeline-btn': { icon: 'history', label: 'Timeline', group: 'time' },
  };

  var TOOLTIP_DELAY_MS = 320;
  var TOOLTIP_WARM_MS = 600;
  var TRIGGER_FRESH_MS = 900;
  var POPOVER_GAP = 10;
  var VIEWPORT_PAD = 10;
  var STATUS_VISIBLE_MS = 3600;

  function hasDom() {
    return typeof document !== 'undefined' && typeof window !== 'undefined';
  }

  function escapeHtml(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  // ------------------------------------------------------------------
  // 1. Decorate injected buttons (icons, labels, rail groups)
  // ------------------------------------------------------------------

  function decorate(hostEl) {
    if (!hostEl || typeof hostEl.querySelectorAll !== 'function') return 0;
    var buttons = hostEl.querySelectorAll('[data-role]');
    var touched = 0;
    for (var i = 0; i < buttons.length; i++) {
      var btn = buttons[i];
      var meta = TOOL_META[btn.getAttribute('data-role')];
      if (!meta) continue;
      if (meta.icon && !btn.querySelector('svg, i[data-lucide]')) {
        var iconEl = document.createElement('i');
        iconEl.setAttribute('data-lucide', meta.icon);
        btn.insertBefore(iconEl, btn.firstChild);
        touched += 1;
      }
      if (meta.label) {
        if (!btn.getAttribute('aria-label')) btn.setAttribute('aria-label', meta.label);
        btn.setAttribute('data-tip', meta.label);
      }
      if (meta.kbd && !btn.getAttribute('data-kbd')) btn.setAttribute('data-kbd', meta.kbd);
      if (meta.group) btn.setAttribute('data-rail-group', meta.group);
    }

    // Mark the first button of every rail group so CSS can draw group dividers
    // independently of which feature module injected which button.
    var rail = hostEl.querySelector('.canvas-tool-rail');
    if (rail) {
      for (var g = 0; g < RAIL_GROUPS.length; g++) {
        var members = rail.querySelectorAll('[data-rail-group="' + RAIL_GROUPS[g] + '"]');
        for (var m = 0; m < members.length; m++) {
          if (m === 0 && g > 0) members[m].setAttribute('data-rail-start', 'true');
          else members[m].removeAttribute('data-rail-start');
        }
      }
    }

    if (touched > 0 && root.lucide && typeof root.lucide.createIcons === 'function') {
      try { root.lucide.createIcons({ root: hostEl }); } catch (_) {}
    }
    return touched;
  }

  // ------------------------------------------------------------------
  // 2. Geometry helpers shared by tooltips & popovers
  // ------------------------------------------------------------------

  /** Which side of a chrome control faces the open canvas. */
  function sideFor(el) {
    if (!el || typeof el.closest !== 'function') return 'bottom';
    if (el.closest('.canvas-tool-rail')) return 'right';
    if (el.closest('.canvas-floating-dock')) return 'top';
    var zoom = el.closest('.canvas-island--zoom');
    if (zoom) {
      // The zoom island stacks into a column in narrow editor groups.
      var dir = '';
      try { dir = window.getComputedStyle(zoom).flexDirection || ''; } catch (_) {}
      return dir.indexOf('column') === 0 ? 'left' : 'top';
    }
    return 'bottom';
  }

  function clamp(v, lo, hi) {
    return Math.max(lo, Math.min(hi, v));
  }

  function computePlacement(anchorRect, w, h, side, align) {
    var vw = window.innerWidth || 1280;
    var vh = window.innerHeight || 720;
    var left;
    var top;
    if (side === 'right') {
      left = anchorRect.right + POPOVER_GAP;
      top = anchorRect.top - 6;
      if (left + w > vw - VIEWPORT_PAD) left = anchorRect.left - POPOVER_GAP - w;
    } else if (side === 'left') {
      left = anchorRect.left - POPOVER_GAP - w;
      top = anchorRect.top - 6;
      if (left < VIEWPORT_PAD) left = anchorRect.right + POPOVER_GAP;
    } else {
      if (align === 'end') left = anchorRect.right - w;
      else if (align === 'start') left = anchorRect.left;
      else left = anchorRect.left + anchorRect.width / 2 - w / 2;
      if (side === 'top') {
        top = anchorRect.top - POPOVER_GAP - h;
        if (top < VIEWPORT_PAD) { top = anchorRect.bottom + POPOVER_GAP; side = 'bottom'; }
      } else {
        top = anchorRect.bottom + POPOVER_GAP;
        if (top + h > vh - VIEWPORT_PAD && anchorRect.top - POPOVER_GAP - h >= VIEWPORT_PAD) {
          top = anchorRect.top - POPOVER_GAP - h;
          side = 'top';
        }
      }
    }
    return {
      left: Math.round(clamp(left, VIEWPORT_PAD, Math.max(VIEWPORT_PAD, vw - w - VIEWPORT_PAD))),
      top: Math.round(clamp(top, VIEWPORT_PAD, Math.max(VIEWPORT_PAD, vh - h - VIEWPORT_PAD))),
      side: side,
    };
  }

  // ------------------------------------------------------------------
  // 3. Tooltips
  // ------------------------------------------------------------------

  var tipEl = null;
  var tipTimer = null;
  var tipTarget = null;
  var tipLastHide = 0;
  // A control that was just pressed stays quiet: its tooltip must not pop up
  // over the popover or panel the press has just opened.
  var tipSuppressEl = null;
  var tipSuppressUntil = 0;

  function ensureTipEl() {
    if (tipEl && tipEl.isConnected) return tipEl;
    tipEl = document.createElement('div');
    tipEl.className = 'canvas-tooltip';
    tipEl.setAttribute('role', 'tooltip');
    tipEl.hidden = true;
    document.body.appendChild(tipEl);
    return tipEl;
  }

  function tipTargetFrom(node) {
    if (!node || typeof node.closest !== 'function') return null;
    var el = node.closest('.canvas-tb-btn, .canvas-lod-btn, .canvas-autosave-pill, .canvas-page-zoom');
    if (!el || !el.closest('.canvas-page')) return null;
    return el;
  }

  function stashTitle(el) {
    // Native `title` tooltips would double up with ours (and lag ~1s behind).
    var t = el.getAttribute('title');
    if (t) {
      el.setAttribute('data-cv-title', t);
      el.removeAttribute('title');
    }
  }

  function restoreTitle(el) {
    if (!el) return;
    var t = el.getAttribute('data-cv-title');
    if (t && !el.getAttribute('title')) el.setAttribute('title', t);
    el.removeAttribute('data-cv-title');
  }

  function showTip(el) {
    if (!el || !el.isConnected) return;
    var label = el.getAttribute('data-tip') || '';
    var desc = el.getAttribute('data-cv-title') || el.getAttribute('title') || '';
    var kbd = el.getAttribute('data-kbd') || '';
    // Fold a trailing "(Ctrl+F)" out of legacy titles into the shortcut chip.
    var m = /^(.*?)\s*\(((?:Ctrl|Cmd|Alt|Shift)\+[^)]+)\)\s*$/.exec(desc);
    if (m) { desc = m[1]; if (!kbd) kbd = m[2]; }
    if (!label) { label = desc; desc = ''; }
    if (desc && desc.toLowerCase() === label.toLowerCase()) desc = '';
    if (!label) return;

    var tip = ensureTipEl();
    var kbdHtml = '';
    if (kbd) {
      kbdHtml = '<span class="canvas-tooltip-kbd">' + kbd.split('+').map(function (k) {
        return '<kbd>' + escapeHtml(k) + '</kbd>';
      }).join('') + '</span>';
    }
    tip.innerHTML = '<span class="canvas-tooltip-row"><span class="canvas-tooltip-label">' + escapeHtml(label) + '</span>' + kbdHtml + '</span>'
      + (desc ? '<span class="canvas-tooltip-desc">' + escapeHtml(desc) + '</span>' : '');
    tip.hidden = false;
    tip.classList.remove('is-visible');
    var rect = el.getBoundingClientRect();
    var side = sideFor(el);
    var place = computePlacement(rect, tip.offsetWidth, tip.offsetHeight, side, 'center');
    if (place.side === 'right' || place.side === 'left') place.top = Math.round(clamp(rect.top + rect.height / 2 - tip.offsetHeight / 2, VIEWPORT_PAD, (window.innerHeight || 720) - tip.offsetHeight - VIEWPORT_PAD));
    tip.style.left = place.left + 'px';
    tip.style.top = place.top + 'px';
    tip.setAttribute('data-side', place.side);
    // Next frame so the entry transition runs from the hidden state.
    requestAnimationFrame(function () { if (tipTarget === el) tip.classList.add('is-visible'); });
  }

  function hideTip() {
    if (tipTimer) { clearTimeout(tipTimer); tipTimer = null; }
    if (tipTarget) restoreTitle(tipTarget);
    if (tipEl && !tipEl.hidden) {
      tipEl.hidden = true;
      tipEl.classList.remove('is-visible');
      tipLastHide = Date.now();
    }
    tipTarget = null;
  }

  function onTipEnter(e) {
    var el = tipTargetFrom(e.target);
    if (!el || el === tipTarget) return;
    if (el === tipSuppressEl && Date.now() < tipSuppressUntil) return;
    hideTip();
    tipTarget = el;
    stashTitle(el);
    // Once one tooltip has been read, neighbours appear instantly (scan mode).
    var warm = Date.now() - tipLastHide < TOOLTIP_WARM_MS;
    tipTimer = setTimeout(function () { tipTimer = null; showTip(el); }, warm ? 40 : TOOLTIP_DELAY_MS);
  }

  function onTipLeave(e) {
    if (!tipTarget) return;
    var to = e.relatedTarget;
    if (to && tipTarget.contains && tipTarget.contains(to)) return;
    var from = tipTargetFrom(e.target);
    if (from === tipTarget) hideTip();
  }

  // ------------------------------------------------------------------
  // 4. Popover placement
  // ------------------------------------------------------------------

  var lastTrigger = null; // { el, at }
  var placed = typeof WeakMap === 'function' ? new WeakMap() : null;

  function isCanvasPopover(el) {
    if (!el || el.nodeType !== 1 || !el.classList) return false;
    return el.classList.contains('spatial-popover') || el.classList.contains('canvas-embed-picker');
  }

  /**
   * Place `popover` next to `anchorEl`, opening away from the island the anchor
   * lives in, and keep it there while its content resizes. Returns true when
   * the popover was placed.
   */
  function placePopover(popover, anchorEl) {
    if (!hasDom() || !popover || !anchorEl || !anchorEl.isConnected) return false;
    if (typeof anchorEl.getBoundingClientRect !== 'function') return false;
    var side = sideFor(anchorEl);
    var align = 'start';
    if (side === 'top') align = 'center';
    else if (anchorEl.closest && anchorEl.closest('.canvas-island--actions')) align = 'end';

    function apply() {
      if (!popover.isConnected || !anchorEl.isConnected) return;
      var w = popover.offsetWidth;
      var h = popover.offsetHeight;
      if (!w || !h) return;
      var place = computePlacement(anchorEl.getBoundingClientRect(), w, h, side, align);
      popover.style.position = 'fixed';
      popover.style.left = place.left + 'px';
      popover.style.top = place.top + 'px';
      popover.style.right = 'auto';
      popover.style.bottom = 'auto';
      popover.setAttribute('data-cv-side', place.side);
    }

    apply();
    if (placed && !placed.has(popover) && typeof ResizeObserver === 'function') {
      // Lists that load asynchronously grow after first paint; re-anchor so a
      // popover above the dock keeps hugging it instead of sliding over it.
      var ro = new ResizeObserver(function () {
        if (!popover.isConnected) { ro.disconnect(); return; }
        apply();
      });
      ro.observe(popover);
      placed.set(popover, ro);
    }
    return true;
  }

  /** Keep a point-anchored popover (context menu, card popovers) on screen. */
  function keepOnScreen(popover) {
    if (!popover || !popover.isConnected) return;
    var rect = popover.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    var vw = window.innerWidth || 1280;
    var vh = window.innerHeight || 720;
    var left = clamp(rect.left, VIEWPORT_PAD, Math.max(VIEWPORT_PAD, vw - rect.width - VIEWPORT_PAD));
    var top = clamp(rect.top, VIEWPORT_PAD, Math.max(VIEWPORT_PAD, vh - rect.height - VIEWPORT_PAD));
    if (Math.abs(left - rect.left) > 0.5) popover.style.left = Math.round(left) + 'px';
    if (Math.abs(top - rect.top) > 0.5) popover.style.top = Math.round(top) + 'px';
  }

  function freshTrigger() {
    if (!lastTrigger || !lastTrigger.el || !lastTrigger.el.isConnected) return null;
    if (Date.now() - lastTrigger.at > TRIGGER_FRESH_MS) return null;
    return lastTrigger.el;
  }

  function onPopoverAdded(popover) {
    var trigger = freshTrigger();
    // Only chrome buttons outside the top bar need re-anchoring: popovers from
    // the top islands already open downward, which is correct there.
    if (trigger && sideFor(trigger) !== 'bottom') {
      placePopover(popover, trigger);
    } else if (trigger && trigger.closest('.canvas-island--actions')) {
      placePopover(popover, trigger);
    } else {
      keepOnScreen(popover);
    }
  }

  function onTriggerPointerDown(e) {
    hideTip();
    var t = e.target;
    if (!t || typeof t.closest !== 'function') return;
    var btn = t.closest('.canvas-page .canvas-tb-btn');
    if (btn) lastTrigger = { el: btn, at: Date.now() };
    tipSuppressEl = tipTargetFrom(t);
    tipSuppressUntil = Date.now() + 1200;
  }

  function onTriggerKeyDown(e) {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    var a = document.activeElement;
    if (a && typeof a.closest === 'function' && a.closest('.canvas-page .canvas-tb-btn')) {
      lastTrigger = { el: a, at: Date.now() };
    }
  }

  // ------------------------------------------------------------------
  // 4b. Fit insets — how much of each viewport edge the islands cover
  // ------------------------------------------------------------------

  /**
   * Measured from the live DOM so it stays correct when islands collapse at
   * narrow widths or hide in presentation mode. `base` is the breathing room
   * kept between content and whatever bounds that side.
   */
  function getFitInsets(state, base) {
    var pad = typeof base === 'number' ? base : 64;
    var out = { top: pad, right: pad, bottom: pad, left: pad };
    if (!hasDom() || !state || !state.hostEl || !state.viewport) return out;
    if (typeof state.viewport.getBoundingClientRect !== 'function') return out;
    var page = state.hostEl.querySelector('.canvas-page[data-canvas-chrome]');
    if (!page) return out;
    var vp = state.viewport.getBoundingClientRect();
    if (!(vp.width > 0 && vp.height > 0)) return out;
    var gap = 14;

    function visibleRect(sel) {
      var el = page.querySelector(sel);
      if (!el) return null;
      var cs = window.getComputedStyle(el);
      if (cs.display === 'none' || cs.visibility === 'hidden') return null;
      var r = el.getBoundingClientRect();
      return (r.width > 0 && r.height > 0) ? r : null;
    }

    var top = visibleRect('.canvas-page-toolbar');
    var rail = visibleRect('.canvas-tool-rail');
    var dock = visibleRect('.canvas-floating-dock');
    if (top) out.top = Math.max(gap, top.bottom - vp.top + gap);
    if (rail) out.left = Math.max(gap, rail.right - vp.left + gap);
    // The dock spans the bottom centre; the zoom island and minimap only cover
    // a corner, so they are allowed to overlap the fitted area.
    if (dock) out.bottom = Math.max(gap, vp.bottom - dock.top + gap);
    out.right = gap + 2;
    // Never let the insets swallow a small viewport.
    if (out.left + out.right > vp.width * 0.5) { out.left = gap; out.right = gap; }
    if (out.top + out.bottom > vp.height * 0.5) { out.top = gap; out.bottom = gap; }
    return out;
  }

  // ------------------------------------------------------------------
  // 5. Transient status line
  // ------------------------------------------------------------------

  function watchStatus(hostEl) {
    var el = hostEl.querySelector('[data-role="canvas-status"]');
    if (!el || el.__cvStatusWatched || typeof MutationObserver !== 'function') return null;
    el.__cvStatusWatched = true;
    var timer = null;
    function refresh() {
      if (timer) { clearTimeout(timer); timer = null; }
      var hasText = !!(el.textContent && el.textContent.trim());
      el.classList.toggle('is-fresh', hasText);
      // Errors stay until replaced; ordinary notices fade away.
      if (hasText && !el.classList.contains('error')) {
        timer = setTimeout(function () { el.classList.remove('is-fresh'); }, STATUS_VISIBLE_MS);
      }
    }
    var mo = new MutationObserver(refresh);
    mo.observe(el, { childList: true, characterData: true, subtree: true });
    refresh();
    return function () {
      mo.disconnect();
      if (timer) clearTimeout(timer);
      el.__cvStatusWatched = false;
    };
  }

  // ------------------------------------------------------------------
  // 6. Lifecycle
  // ------------------------------------------------------------------

  var globalsInstalled = false;
  var bodyObserver = null;

  function installGlobals() {
    if (globalsInstalled || !hasDom()) return;
    globalsInstalled = true;
    document.addEventListener('pointerover', onTipEnter, true);
    document.addEventListener('pointerout', onTipLeave, true);
    document.addEventListener('focusin', function (e) {
      // Keyboard focus only: a mouse click also focuses the button, and a
      // tooltip popping up over the popover it just opened is noise.
      var el = tipTargetFrom(e.target);
      if (el && el.matches && el.matches(':focus-visible')) onTipEnter(e);
    }, true);
    document.addEventListener('focusout', function () { hideTip(); }, true);
    document.addEventListener('pointerdown', onTriggerPointerDown, true);
    document.addEventListener('keydown', onTriggerKeyDown, true);
    window.addEventListener('blur', hideTip);
    document.addEventListener('wheel', hideTip, { capture: true, passive: true });

    if (typeof MutationObserver === 'function' && document.body) {
      bodyObserver = new MutationObserver(function (records) {
        for (var r = 0; r < records.length; r++) {
          var added = records[r].addedNodes;
          for (var i = 0; i < added.length; i++) {
            if (isCanvasPopover(added[i])) onPopoverAdded(added[i]);
          }
        }
      });
      bodyObserver.observe(document.body, { childList: true });
    }
  }

  /**
   * Called once per canvas instance by the engine after every feature module
   * has injected its toolbar controls. Returns a teardown function.
   */
  function mountChrome(state) {
    if (!hasDom() || !state || !state.hostEl) return function () {};
    var hostEl = state.hostEl;
    installGlobals();
    decorate(hostEl);

    // Feature modules can re-inject controls later (e.g. after a readonly →
    // interactive switch); keep late arrivals decorated too.
    var mo = null;
    var targets = hostEl.querySelectorAll('.canvas-tool-rail, [data-role="canvas-dock-create"], [data-role="canvas-export-slot"]');
    if (typeof MutationObserver === 'function' && targets.length) {
      var pending = false;
      mo = new MutationObserver(function () {
        if (pending) return;
        pending = true;
        Promise.resolve().then(function () { pending = false; decorate(hostEl); });
      });
      for (var i = 0; i < targets.length; i++) mo.observe(targets[i], { childList: true, subtree: true });
    }
    var unwatchStatus = watchStatus(hostEl);

    return function unmountChrome() {
      if (mo) mo.disconnect();
      if (unwatchStatus) unwatchStatus();
      hideTip();
    };
  }

  var api = {
    TOOL_META: TOOL_META,
    RAIL_GROUPS: RAIL_GROUPS,
    decorate: decorate,
    mountChrome: mountChrome,
    placePopover: placePopover,
    keepOnScreen: keepOnScreen,
    getFitInsets: getFitInsets,
    sideFor: sideFor,
    computePlacement: computePlacement,
    hideTooltip: hideTip,
  };

  root.SemPKMCanvasChrome = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.chrome = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
