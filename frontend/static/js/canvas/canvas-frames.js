/**
 * SemPKM Spatial Canvas — Smart Frames (Group, SPARQL Pull, Drop-to-Assert Push)
 *
 * Exposes window.SemPKMCanvasFrames (and __SemPKMCanvasModules.frames / module.exports):
 *   - renderFrames(state, framesLayerEl, callbacks)
 *   - findDropTargetFrame(state, worldX, worldY)
 *   - highlightDropTarget(state, framesLayerEl, frame, draggedNode)
 *   - handleDropIntoFrame(state, frame, node, callbacks)
 *   - refreshPullFrame(state, frame, callbacks)
 *   - openCreateFramePopover(state, anchorEl, callbacks)
 */
(function (root) {
  'use strict';

  var GRID = 24;
  var DEFAULT_FRAME_W = 580;
  var DEFAULT_FRAME_H = 384;
  var CARD_COL_W = 288;
  var CARD_ROW_H = 168;
  var FRAME_HEADER_PAD = 72;
  var FRAME_SIDE_PAD = 24;

  var SVG_REFRESH = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 4 23 10 17 10"></polyline><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"></path></svg>';
  var SVG_LAYOUT = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7"></rect><rect x="14" y="3" width="7" height="7"></rect><rect x="3" y="14" width="7" height="7"></rect><rect x="14" y="14" width="7" height="7"></rect></svg>';
  var SVG_X = '<svg class="spatial-icon spatial-icon-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';
  var SVG_CHEVRON_DOWN = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="6 9 12 15 18 9"></polyline></svg>';
  var SVG_PALETTE = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="13.5" cy="6.5" r="1.5"></circle><circle cx="17.5" cy="10.5" r="1.5"></circle><circle cx="8.5" cy="7.5" r="1.5"></circle><circle cx="6.5" cy="12.5" r="1.5"></circle><path d="M12 2C6.5 2 2 6.5 2 12s4.5 10 10 10c.9 0 1.6-.7 1.6-1.6 0-.4-.2-.8-.4-1.1-.3-.3-.4-.7-.4-1.1 0-.9.7-1.6 1.6-1.6H16c3.3 0 6-2.7 6-6 0-4.9-4.5-8.6-10-8.6z"></path></svg>';
  var FRAME_COLLAPSED_H = 42;
  var FRAME_COLOR_PRESETS = [
    { key: '', label: 'Default' },
    { key: '1', label: 'Red' },
    { key: '2', label: 'Orange' },
    { key: '3', label: 'Amber' },
    { key: '4', label: 'Green' },
    { key: '5', label: 'Teal' },
    { key: '6', label: 'Violet' },
    { key: 'blue', label: 'Blue' },
  ];

  var MODE_BADGES = {
    group: 'GROUP',
    pull: 'SPARQL PULL',
    push: 'DROP-TO-ASSERT',
  };

  var MODE_HINTS = {
    group: 'Visual box to organize cards \u2014 no graph query or writes.',
    pull: 'Read from graph \u2014 auto-populates cards matching a filter or SPARQL query.',
    push: 'Write to graph \u2014 drag cards into this frame to set an RDF property (or promote drafts).',
  };

  var FRAME_COLOR_CSS_MAP = {
    '1': 'var(--canvas-color-1)',
    '2': 'var(--canvas-color-2)',
    '3': 'var(--canvas-color-3)',
    '4': 'var(--canvas-color-4)',
    '5': 'var(--canvas-color-5)',
    '6': 'var(--canvas-color-6)',
    red: 'var(--canvas-color-1)',
    rose: 'var(--canvas-color-1)',
    crimson: 'var(--canvas-color-1)',
    orange: 'var(--canvas-color-2)',
    amber: 'var(--canvas-color-3)',
    yellow: 'var(--canvas-color-3)',
    gold: 'var(--canvas-color-3)',
    green: 'var(--canvas-color-4)',
    emerald: 'var(--canvas-color-4)',
    teal: 'var(--canvas-color-5)',
    cyan: 'var(--canvas-color-5)',
    aqua: 'var(--canvas-color-5)',
    blue: 'var(--canvas-color-blue)',
    sky: 'var(--canvas-color-blue)',
    violet: 'var(--canvas-color-6)',
    purple: 'var(--canvas-color-6)',
    indigo: 'var(--canvas-color-6)',
    magenta: 'var(--canvas-color-6)',
  };

  function resolveFrameColorCss(rawColor) {
    var stateMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.state;
    if (stateMod && typeof stateMod.resolveCanvasColorCss === 'function') {
      return stateMod.resolveCanvasColorCss(rawColor);
    }
    if (!rawColor || typeof rawColor !== 'string') return '';
    var trimmed = rawColor.trim();
    if (!trimmed) return '';
    if (/^#(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(trimmed)) return trimmed;
    var lower = trimmed.toLowerCase();
    if (lower === 'slate' || lower === 'gray' || lower === 'grey' || lower === 'neutral') return '';
    return FRAME_COLOR_CSS_MAP[lower] || '';
  }

  function applyFrameColorStyling(el, frame) {
    if (!el || !frame) return;
    var rawColor = frame.color ? String(frame.color).trim() : '';
    if (rawColor) {
      if (el.dataset) el.dataset.frameColor = rawColor;
      else if (el.setAttribute) el.setAttribute('data-frame-color', rawColor);
    } else {
      if (el.dataset) delete el.dataset.frameColor;
      if (el.removeAttribute) el.removeAttribute('data-frame-color');
    }

    var resolved = resolveFrameColorCss(rawColor);
    if (resolved) {
      if (el.style && typeof el.style.setProperty === 'function') {
        el.style.setProperty('--frame-color', resolved);
      }
      if (el.classList) el.classList.add('has-frame-color');
    } else {
      if (el.style && typeof el.style.removeProperty === 'function') {
        el.style.removeProperty('--frame-color');
      }
      if (el.classList) el.classList.remove('has-frame-color');
    }
  }

  function normalizeIri(value) {
    if (value == null) return '';
    var s = String(value).trim();
    if (s.length >= 2 && s.charAt(0) === '<' && s.charAt(s.length - 1) === '>') {
      s = s.slice(1, -1).trim();
    }
    return s;
  }

  function snap(value) {
    return Math.round(Number(value || 0) / GRID) * GRID;
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function getApiFetch() {
    if (typeof root.apiFetch === 'function') return root.apiFetch;
    if (typeof fetch === 'function') return fetch;
    return function () { return Promise.reject(new Error('fetch unavailable')); };
  }

  function looksLikeIri(value) {
    if (!value || typeof value !== 'string') return false;
    return value.indexOf('http://') === 0 || value.indexOf('https://') === 0 || value.indexOf('urn:') === 0;
  }

  function shortPredicateLabel(prop) {
    if (!prop) return '';
    var s = String(prop);
    var hashIdx = s.lastIndexOf('#');
    if (hashIdx !== -1 && hashIdx < s.length - 1) return s.slice(hashIdx + 1);
    var colonIdx = s.lastIndexOf(':');
    var slashIdx = s.lastIndexOf('/');
    var splitAt = Math.max(colonIdx, slashIdx);
    if (splitAt !== -1 && splitAt < s.length - 1) return s.slice(splitAt + 1);
    return s;
  }

  function buildFrameSubtitle(frame) {
    if (!frame) return '';
    if (frame.mode === 'push' && frame.assertConfig) {
      var cfg = frame.assertConfig;
      var rawProp = cfg.propertyLabel || shortPredicateLabel(cfg.property) || '';
      var propLabel = cfg.propertyLabel
        ? rawProp
        : rawProp.replace(/[_-]+/g, ' ').replace(/([a-z0-9])([A-Z])/g, '$1 $2').trim();
      if (propLabel && cfg.value !== undefined && cfg.value !== '') {
        return 'Assert ' + propLabel + ' \u2192 "' + cfg.value + '"';
      }
      if (cfg.typeLabel || cfg.typeIri) {
        return 'Promote \u2192 ' + (cfg.typeLabel || shortPredicateLabel(cfg.typeIri));
      }
      return 'Drop cards to assert';
    }
    if (frame.mode === 'pull' && frame.queryConfig) {
      var q = frame.queryConfig;
      if (q.sparql && String(q.sparql).trim()) {
        return 'Custom SPARQL query';
      }
      var parts = [];
      if (q.filterTypeLabel || q.filterType) {
        parts.push(q.filterTypeLabel || shortPredicateLabel(q.filterType));
      }
      if (q.filterProperty) {
        var pl = q.filterPropertyLabel || shortPredicateLabel(q.filterProperty);
        parts.push(q.filterValue ? (pl + ' = "' + q.filterValue + '"') : pl);
      }
      return parts.length > 0 ? parts.join(' \u00b7 ') : 'Live SPARQL Pull';
    }
    return '';
  }

  function executeCommand(cmdPayload, opts) {
    if (root.SemPKM && typeof root.SemPKM.command === 'function') {
      return root.SemPKM.command(cmdPayload, opts || {});
    }
    return getApiFetch()('/api/commands', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(cmdPayload),
    }).then(function (r) {
      if (!r || !r.ok) {
        throw new Error('Command failed (' + (r ? r.status : 'network') + ')');
      }
      return r.json ? r.json() : {};
    });
  }

  function dismissActivePopover() {
    if (root.__sempkmActiveCanvasPopover && typeof root.__sempkmActiveCanvasPopover.close === 'function') {
      root.__sempkmActiveCanvasPopover.close();
    }
  }

  function registerActivePopover(el, closeFn) {
    dismissActivePopover();
    root.__sempkmActiveCanvasPopover = { el: el, close: closeFn };
  }

  function getFrameEffectiveHeight(frame) {
    if (!frame) return DEFAULT_FRAME_H;
    if (frame.collapsed && typeof frame.expandedHeight === 'number' && frame.expandedHeight > FRAME_COLLAPSED_H) {
      return Number(frame.expandedHeight);
    }
    return Number(frame.height || DEFAULT_FRAME_H);
  }

  function getEnclosedNodes(state, frame) {
    if (!state || !frame) return [];
    var fx = Number(frame.x || 0);
    var fy = Number(frame.y || 0);
    var fw = Number(frame.width || DEFAULT_FRAME_W);
    var fh = getFrameEffectiveHeight(frame);
    var nodes = Array.isArray(state.nodes) ? state.nodes : [];
    var result = [];
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!n) continue;
      var el = (state.nodeElements && state.nodeElements.get(n.id))
        || (state.embedElements && state.embedElements.get(n.id));
      var nw = n.width !== undefined ? Number(n.width) : (el && el.offsetWidth ? el.offsetWidth : 260);
      var nh = n.height !== undefined ? Number(n.height) : (el && el.offsetHeight ? el.offsetHeight : 140);
      var cx = Number(n.x || 0) + nw / 2;
      var cy = Number(n.y || 0) + nh / 2;
      if (cx >= fx && cx <= fx + fw && cy >= fy && cy <= fy + fh) {
        result.push(n);
      }
    }
    return result;
  }

  function getEnclosedFrames(state, parentFrame) {
    if (!state || !parentFrame) return [];
    var fx = Number(parentFrame.x || 0);
    var fy = Number(parentFrame.y || 0);
    var fw = Number(parentFrame.width || DEFAULT_FRAME_W);
    var fh = getFrameEffectiveHeight(parentFrame);
    var pArea = fw * fh;
    var frames = Array.isArray(state.frames) ? state.frames : [];
    var result = [];
    for (var i = 0; i < frames.length; i++) {
      var f = frames[i];
      if (!f || f.id === parentFrame.id) continue;
      var cw = Number(f.width || DEFAULT_FRAME_W);
      var ch = getFrameEffectiveHeight(f);
      if (cw * ch >= pArea) continue;
      var cx = Number(f.x || 0) + cw / 2;
      var cy = Number(f.y || 0) + ch / 2;
      if (cx >= fx && cx <= fx + fw && cy >= fy && cy <= fy + fh) {
        result.push(f);
      }
    }
    return result;
  }

  function getCollapsedFrameHiddenNodeIds(state) {
    var hidden = new Set();
    var frames = (state && Array.isArray(state.frames)) ? state.frames : [];
    for (var i = 0; i < frames.length; i++) {
      var f = frames[i];
      if (!f || !f.collapsed) continue;
      var enclosed = getEnclosedNodes(state, f);
      for (var j = 0; j < enclosed.length; j++) {
        hidden.add(enclosed[j].id);
      }
    }
    return hidden;
  }

  function getCollapsedFrameHiddenFrameIds(state) {
    var hidden = new Set();
    var frames = (state && Array.isArray(state.frames)) ? state.frames : [];
    for (var i = 0; i < frames.length; i++) {
      var f = frames[i];
      if (!f || !f.collapsed) continue;
      var childFrames = getEnclosedFrames(state, f);
      for (var j = 0; j < childFrames.length; j++) {
        hidden.add(childFrames[j].id);
      }
    }
    return hidden;
  }

  function toggleFrameCollapse(state, frame, callbacks) {
    if (!state || !frame) return false;
    var cb = callbacks || (state && state._frameCallbacks) || {};
    if (!frame.collapsed) {
      var currentH = Number(frame.height || DEFAULT_FRAME_H);
      frame.expandedHeight = currentH > FRAME_COLLAPSED_H ? currentH : DEFAULT_FRAME_H;
      frame.collapsed = true;
      frame.height = FRAME_COLLAPSED_H;
    } else {
      frame.collapsed = false;
      frame.height = Number(frame.expandedHeight || DEFAULT_FRAME_H);
      delete frame.expandedHeight;
    }
    if (state.framesLayer) {
      renderFrames(state, state.framesLayer, cb);
    }
    if (typeof cb.onRender === 'function') {
      cb.onRender();
    }
    if (typeof cb.onMutated === 'function') {
      cb.onMutated(frame.collapsed ? ('Collapsed frame: ' + (frame.title || 'Frame')) : ('Expanded frame: ' + (frame.title || 'Frame')));
    }
    return frame.collapsed;
  }

  function startFrameInlineRename(state, frame, frameEl, callbacks) {
    if (!frame || !frameEl) return;
    var cb = callbacks || (state && state._frameCallbacks) || {};
    var titleEl = frameEl.querySelector('.spatial-frame-title');
    if (!titleEl) return;
    if (frameEl.querySelector('.spatial-frame-title-input')) return;

    var input = document.createElement('input');
    input.type = 'text';
    input.className = 'spatial-frame-title-input';
    input.value = frame.title || '';
    input.setAttribute('aria-label', 'Frame title');

    titleEl.style.display = 'none';
    titleEl.parentNode.insertBefore(input, titleEl.nextSibling);

    var finished = false;
    function cleanup() {
      if (input.parentNode) input.parentNode.removeChild(input);
      titleEl.style.display = '';
    }
    function commit() {
      if (finished) return;
      finished = true;
      var nextTitle = (input.value || '').trim();
      cleanup();
      if (nextTitle && nextTitle !== frame.title) {
        frame.title = nextTitle;
        titleEl.textContent = nextTitle;
        if (typeof cb.onMutated === 'function') {
          cb.onMutated('Renamed frame: ' + nextTitle);
        }
      }
    }
    function cancel() {
      if (finished) return;
      finished = true;
      cleanup();
    }

    input.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
    input.addEventListener('click', function (e) { e.stopPropagation(); });
    input.addEventListener('keydown', function (e) {
      e.stopPropagation();
      if (e.key === 'Enter') {
        e.preventDefault();
        commit();
      } else if (e.key === 'Escape') {
        e.preventDefault();
        cancel();
      }
    });
    input.addEventListener('blur', commit);

    if (typeof input.focus === 'function') {
      try { input.focus(); } catch (_) {}
    }
    if (typeof input.select === 'function') {
      try { input.select(); } catch (_) {}
    }
  }

  function openFrameColorPopover(state, frame, anchorEl, callbacks) {
    if (!state || !frame) return null;
    var cb = callbacks || (state && state._frameCallbacks) || {};
    dismissActivePopover();
    if (typeof document === 'undefined' || !document.body) return null;

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-frame-color-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Frame color');

    var swatchHtml = FRAME_COLOR_PRESETS.map(function (p) {
      var active = (frame.color || '') === p.key ? ' is-active' : '';
      var cssVar = p.key ? resolveFrameColorCss(p.key) : '';
      var dotStyle = cssVar ? (' style="background:' + escapeHtml(cssVar) + '"') : '';
      return '<button type="button" class="spatial-color-swatch' + active + '" data-color-key="' + escapeHtml(p.key) + '" title="' + escapeHtml(p.label) + '"><span class="spatial-color-swatch-dot"' + dotStyle + '></span><span class="spatial-color-swatch-label">' + escapeHtml(p.label) + '</span></button>';
    }).join('');

    var currentHex = (frame.color && /^#[0-9a-f]{3,8}$/i.test(frame.color.trim())) ? frame.color.trim() : '#0f766e';
    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Frame Color</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-popover-body">',
        '<div class="spatial-color-swatch-grid">', swatchHtml, '</div>',
        '<form class="spatial-color-hex-row">',
          '<input type="color" class="spatial-color-native" value="', escapeHtml(currentHex.length === 7 ? currentHex : '#0f766e'), '" aria-label="Pick hex color">',
          '<input type="text" class="spatial-popover-input spatial-color-hex-input" placeholder="#0f766e" value="', escapeHtml(frame.color || ''), '" aria-label="Hex color">',
          '<button type="submit" class="spatial-popover-btn-primary">Apply</button>',
        '</form>',
      '</div>',
    ].join('');

    positionPopoverNearAnchor(popover, anchorEl);
    document.body.appendChild(popover);

    function close() {
      if (popover.parentNode) popover.parentNode.removeChild(popover);
      document.removeEventListener('pointerdown', onOutside, true);
      document.removeEventListener('keydown', onKeyDown, true);
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    function onOutside(e) {
      if (popover.contains && popover.contains(e.target)) return;
      if (anchorEl && anchorEl.contains && anchorEl.contains(e.target)) return;
      close();
    }
    function onKeyDown(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        close();
      }
    }
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    registerActivePopover(popover, close);

    function applyColor(nextColor) {
      if (nextColor) {
        frame.color = nextColor;
      } else {
        delete frame.color;
      }
      if (state.framesLayer) {
        renderFrames(state, state.framesLayer, cb);
      }
      if (typeof cb.onMutated === 'function') {
        cb.onMutated('Updated frame color');
      }
      close();
    }

    var closeBtn = popover.querySelector('.spatial-popover-close');
    if (closeBtn) closeBtn.addEventListener('click', close);

    var grid = popover.querySelector('.spatial-color-swatch-grid');
    if (grid) {
      grid.addEventListener('click', function (e) {
        var btn = e.target && e.target.closest ? e.target.closest('[data-color-key]') : null;
        if (!btn) return;
        applyColor(btn.getAttribute('data-color-key') || '');
      });
    }

    var nativeColor = popover.querySelector('.spatial-color-native');
    var hexInput = popover.querySelector('.spatial-color-hex-input');
    if (nativeColor && hexInput) {
      nativeColor.addEventListener('input', function () {
        hexInput.value = nativeColor.value;
      });
      hexInput.addEventListener('keydown', function (e) {
        if (e.key !== 'Escape') e.stopPropagation();
      });
    }
    var hexForm = popover.querySelector('.spatial-color-hex-row');
    if (hexForm) {
      hexForm.addEventListener('submit', function (e) {
        e.preventDefault();
        var raw = hexInput ? (hexInput.value || '').trim() : '';
        applyColor(raw);
      });
    }

    return popover;
  }

  /**
   * Incrementally render state.frames inside framesLayerEl as glassmorphic Smart Frames.
   * Sorts frames largest-area-first (and by zIndex) so nested inner frames sit cleanly on top.
   */
  function renderFrames(state, framesLayerEl, callbacks) {
    if (!framesLayerEl || !state) return;
    var cb = callbacks || {};
    state._frameCallbacks = cb;
    var frames = Array.isArray(state.frames) ? state.frames.slice() : [];
    frames.sort(function (a, b) {
      var za = Number(a && a.zIndex || 0);
      var zb = Number(b && b.zIndex || 0);
      if (za !== zb) return za - zb;
      var areaA = Number(a && a.width || DEFAULT_FRAME_W) * getFrameEffectiveHeight(a);
      var areaB = Number(b && b.width || DEFAULT_FRAME_W) * getFrameEffectiveHeight(b);
      return areaB - areaA;
    });

    if (!state.frameElements || typeof state.frameElements.get !== 'function') {
      state.frameElements = new Map();
    }

    var hiddenChildFrames = getCollapsedFrameHiddenFrameIds(state);
    var activeIds = {};

    for (var i = 0; i < frames.length; i++) {
      var frame = frames[i];
      if (!frame || !frame.id) continue;
      activeIds[frame.id] = true;

      var mode = frame.mode || 'group';
      var badgeText = MODE_BADGES[mode] || 'GROUP';
      var subtitle = buildFrameSubtitle(frame);
      var w = Number(frame.width || DEFAULT_FRAME_W);
      var h = frame.collapsed ? FRAME_COLLAPSED_H : Number(frame.height || DEFAULT_FRAME_H);

      var el = state.frameElements.get(frame.id);
      if (!el || el.parentNode !== framesLayerEl) {
        el = document.createElement('section');
        el.className = 'spatial-frame spatial-frame--' + mode;
        el.dataset.frameId = frame.id;
        el.dataset.frameMode = mode;
        if (frame.color) el.dataset.frameColor = frame.color;
        el.innerHTML = [
          '<header class="spatial-frame-header">',
            '<div class="spatial-frame-header-main">',
              '<span class="spatial-frame-title" title="Double-click to rename frame"></span>',
              '<span class="spatial-frame-badge"></span>',
              '<span class="spatial-frame-policy-pill" hidden></span>',
              '<span class="spatial-frame-collapsed-count" hidden></span>',
              '<span class="spatial-frame-subtitle"></span>',
            '</div>',
            '<div class="spatial-frame-actions">',
              '<button type="button" class="spatial-frame-layout-btn" title="Frame layout &amp; refresh policy">', SVG_LAYOUT, '</button>',
              '<button type="button" class="spatial-frame-color-btn" title="Frame color">', SVG_PALETTE, '</button>',
              '<button type="button" class="spatial-frame-collapse-btn" title="Collapse / expand frame">', SVG_CHEVRON_DOWN, '</button>',
              '<button type="button" class="spatial-frame-refresh-btn" title="Refresh SPARQL Pull">', SVG_REFRESH, '</button>',
              '<button type="button" class="spatial-frame-delete-btn" title="Remove frame">', SVG_X, '</button>',
            '</div>',
          '</header>',
          '<div class="spatial-frame-layout-overlay" hidden></div>',
          '<div class="spatial-frame-drop-preview" hidden></div>',
          '<div class="spatial-frame-resize-handle" title="Resize frame"></div>',
        ].join('');

        // Bind per-frame handlers referencing latest frame object via lookup
        (function (frameId, frameEl) {
          function lookupFrame() {
            var list = Array.isArray(state.frames) ? state.frames : [];
            for (var k = 0; k < list.length; k++) {
              if (list[k].id === frameId) return list[k];
            }
            return null;
          }
          function latestCb() {
            return (state && state._frameCallbacks) || cb;
          }

          var header = frameEl.querySelector('.spatial-frame-header');
          if (header) {
            header.addEventListener('pointerdown', function (e) {
              if (e.target && e.target.closest && (e.target.closest('button') || e.target.closest('input'))) return;
              var cur = lookupFrame();
              if (!cur) return;
              var curCb = latestCb();
              if (typeof curCb.onFrameDragStart === 'function') {
                curCb.onFrameDragStart(e, cur, frameEl);
              }
            });
          }

          var titleSpan = frameEl.querySelector('.spatial-frame-title');
          if (titleSpan) {
            titleSpan.addEventListener('dblclick', function (e) {
              e.preventDefault();
              e.stopPropagation();
              var cur = lookupFrame();
              if (!cur) return;
              startFrameInlineRename(state, cur, frameEl, latestCb());
            });
          }

          var layoutBtn = frameEl.querySelector('.spatial-frame-layout-btn');
          if (layoutBtn) {
            layoutBtn.addEventListener('click', function (e) {
              e.stopPropagation();
              var cur = lookupFrame();
              if (!cur) return;
              openFrameLayoutPopover(state, cur, layoutBtn, latestCb());
            });
          }

          var colorBtn = frameEl.querySelector('.spatial-frame-color-btn');
          if (colorBtn) {
            colorBtn.addEventListener('click', function (e) {
              e.stopPropagation();
              var cur = lookupFrame();
              if (!cur) return;
              openFrameColorPopover(state, cur, colorBtn, latestCb());
            });
          }

          var collapseBtn = frameEl.querySelector('.spatial-frame-collapse-btn');
          if (collapseBtn) {
            collapseBtn.addEventListener('click', function (e) {
              e.stopPropagation();
              var cur = lookupFrame();
              if (!cur) return;
              toggleFrameCollapse(state, cur, latestCb());
            });
          }

          var refreshBtn = frameEl.querySelector('.spatial-frame-refresh-btn');
          if (refreshBtn) {
            refreshBtn.addEventListener('click', function (e) {
              e.stopPropagation();
              var cur = lookupFrame();
              if (!cur) return;
              var curCb = latestCb();
              if (typeof curCb.onRefreshFrame === 'function') {
                curCb.onRefreshFrame(cur);
              } else {
                refreshPullFrame(state, cur, curCb);
              }
            });
          }

          var deleteBtn = frameEl.querySelector('.spatial-frame-delete-btn');
          if (deleteBtn) {
            deleteBtn.addEventListener('click', function (e) {
              e.stopPropagation();
              var cur = lookupFrame();
              if (!cur) return;
              var curCb = latestCb();
              if (typeof curCb.onDeleteFrame === 'function') {
                curCb.onDeleteFrame(cur);
              } else if (Array.isArray(state.frames)) {
                state.frames = state.frames.filter(function (item) { return item.id !== frameId; });
                renderFrames(state, framesLayerEl, curCb);
                if (typeof curCb.onMutated === 'function') curCb.onMutated('Removed frame');
              }
            });
          }

          var resizeHandle = frameEl.querySelector('.spatial-frame-resize-handle');
          if (resizeHandle) {
            resizeHandle.addEventListener('pointerdown', function (e) {
              e.stopPropagation();
              var cur = lookupFrame();
              if (!cur || cur.collapsed) return;
              var curCb = latestCb();
              if (typeof curCb.onFrameResizeStart === 'function') {
                curCb.onFrameResizeStart(e, cur, frameEl);
              }
            });
          }
        })(frame.id, el);

        framesLayerEl.appendChild(el);
        state.frameElements.set(frame.id, el);
      } else {
        // Keep DOM order aligned with sorted nesting order (outer first, nested inner on top)
        framesLayerEl.appendChild(el);
      }

      // Incremental property & position sync
      el.className = 'spatial-frame spatial-frame--' + mode
        + (el.classList.contains('is-drop-target') ? ' is-drop-target' : '')
        + (frame.collapsed ? ' is-collapsed' : '')
        + (hiddenChildFrames.has(frame.id) ? ' is-frame-hidden' : '');
      el.dataset.frameMode = mode;
      applyFrameColorStyling(el, frame);
      el.style.transform = 'translate3d(' + Number(frame.x || 0) + 'px, ' + Number(frame.y || 0) + 'px, 0)';
      el.style.width = w + 'px';
      el.style.height = h + 'px';
      el.style.zIndex = String(typeof frame.zIndex === 'number' ? frame.zIndex : i);

      var titleEl = el.querySelector('.spatial-frame-title');
      if (titleEl) {
        titleEl.textContent = frame.title || 'Untitled Frame';
      }

      var badgeEl = el.querySelector('.spatial-frame-badge');
      if (badgeEl) {
        badgeEl.textContent = badgeText;
      }

      var policyPillEl = el.querySelector('.spatial-frame-policy-pill');
      if (policyPillEl) {
        var policyParts = [];
        if (mode === 'pull' && frame.refreshPolicy && frame.refreshPolicy !== 'manual') {
          policyParts.push(frame.refreshPolicy.toUpperCase());
        }
        if (frame.layout && frame.layout !== 'free') {
          policyParts.push(frame.layout.toUpperCase());
        }
        if (policyParts.length > 0 && !frame.collapsed) {
          policyPillEl.textContent = policyParts.join(' · ');
          policyPillEl.hidden = false;
        } else {
          policyPillEl.textContent = '';
          policyPillEl.hidden = true;
        }
      }

      var layoutOverlayEl = el.querySelector('.spatial-frame-layout-overlay');
      if (layoutOverlayEl) {
        if (frame.collapsed) {
          layoutOverlayEl.hidden = true;
          layoutOverlayEl.innerHTML = '';
        } else {
          var overlayHtml = [];
          var parkedCount = Array.isArray(frame.parkingStripIds) ? frame.parkingStripIds.length : 0;
          if (parkedCount > 0) {
            overlayHtml.push('<div class="spatial-frame-parking-strip">Parking Strip (' + parkedCount + ' new)</div>');
          }
          var lMeta = frame._layoutMeta;
          if (!lMeta && frame.layout && frame.layout !== 'free') {
            var enclosedForMeta = getEnclosedNodes(state, frame);
            if (frame.layout === 'kanban') {
              var gProp = (frame.layoutConfig && frame.layoutConfig.groupByProperty) || 'status';
              var bOrder = [];
              var bCounts = Object.create(null);
              for (var efi = 0; efi < enclosedForMeta.length; efi++) {
                var enNode = enclosedForMeta[efi];
                var bVal = 'Unassigned';
                if (enNode && Array.isArray(enNode.shaclChips)) {
                  for (var eci = 0; eci < enNode.shaclChips.length; eci++) {
                    var chp = enNode.shaclChips[eci];
                    if (chp && (String(chp.label || '').toLowerCase() === String(gProp).toLowerCase() || String(chp.path || '').toLowerCase().indexOf(String(gProp).toLowerCase()) !== -1)) {
                      if (chp.value != null && String(chp.value).trim()) { bVal = String(chp.value).trim(); break; }
                    }
                  }
                }
                if (!bCounts[bVal]) { bCounts[bVal] = 0; bOrder.push(bVal); }
                bCounts[bVal] += 1;
              }
              if (bOrder.length === 0) { bOrder.push('To Do'); bCounts['To Do'] = 0; }
              var rebuiltCols = [];
              for (var rbi = 0; rbi < bOrder.length; rbi++) {
                rebuiltCols.push({ label: bOrder[rbi], x: 24 + rbi * 288, width: 276, count: bCounts[bOrder[rbi]] || 0 });
              }
              lMeta = { kind: 'kanban', columns: rebuiltCols };
              frame._layoutMeta = lMeta;
            } else if (frame.layout === 'table') {
              lMeta = { kind: 'table', rowCount: enclosedForMeta.length };
              frame._layoutMeta = lMeta;
            }
          }
          if (lMeta && lMeta.kind === 'kanban' && Array.isArray(lMeta.columns)) {
            overlayHtml.push('<div class="spatial-frame-kanban-cols">');
            for (var kci = 0; kci < lMeta.columns.length; kci++) {
              var col = lMeta.columns[kci];
              overlayHtml.push(
                '<div class="spatial-frame-kanban-col" style="left:' + Number(col.x || 0) + 'px;width:' + Number(col.width || 276) + 'px">'
                + '<span class="spatial-frame-kanban-col-title">' + escapeHtml(col.label) + '</span>'
                + '<span class="spatial-frame-kanban-col-count">' + Number(col.count || 0) + '</span>'
                + '</div>'
              );
            }
            overlayHtml.push('</div>');
          } else if (lMeta && lMeta.kind === 'table') {
            overlayHtml.push('<div class="spatial-frame-table-head"><span>Card</span><span>Properties</span></div>');
          } else if (lMeta && lMeta.kind === 'timeline' && Array.isArray(lMeta.ticks)) {
            overlayHtml.push('<div class="spatial-frame-timeline-axis">');
            for (var tti = 0; tti < lMeta.ticks.length; tti++) {
              var tk = lMeta.ticks[tti];
              overlayHtml.push('<span class="spatial-frame-timeline-tick" style="left:' + Number(tk.x || 0) + 'px">' + escapeHtml(tk.label) + '</span>');
            }
            overlayHtml.push('</div>');
          }
          if (overlayHtml.length > 0) {
            layoutOverlayEl.innerHTML = overlayHtml.join('');
            layoutOverlayEl.hidden = false;
          } else {
            layoutOverlayEl.innerHTML = '';
            layoutOverlayEl.hidden = true;
          }
        }
      }

      var countEl = el.querySelector('.spatial-frame-collapsed-count');
      if (countEl) {
        if (frame.collapsed) {
          var childCount = getEnclosedNodes(state, frame).length;
          countEl.textContent = childCount + (childCount === 1 ? ' card' : ' cards');
          countEl.hidden = false;
        } else {
          countEl.textContent = '';
          countEl.hidden = true;
        }
      }

      var subEl = el.querySelector('.spatial-frame-subtitle');
      if (subEl) {
        subEl.textContent = frame.collapsed ? '' : subtitle;
        subEl.hidden = !!frame.collapsed || !subtitle;
      }

      var collapseBtnEl = el.querySelector('.spatial-frame-collapse-btn');
      if (collapseBtnEl) {
        collapseBtnEl.classList.toggle('is-collapsed', !!frame.collapsed);
        collapseBtnEl.setAttribute('aria-expanded', frame.collapsed ? 'false' : 'true');
      }

      var refreshEl = el.querySelector('.spatial-frame-refresh-btn');
      if (refreshEl) {
        refreshEl.hidden = mode !== 'pull' || !!frame.collapsed;
        refreshEl.disabled = frame.refreshPolicy === 'frozen';
        refreshEl.title = frame.refreshPolicy === 'frozen'
          ? 'Frame is frozen (change policy to refresh)'
          : 'Refresh SPARQL Pull';
      }
    }

    // Prune deleted frames
    state.frameElements.forEach(function (el, id) {
      if (!activeIds[id]) {
        if (el.parentNode) el.parentNode.removeChild(el);
        state.frameElements.delete(id);
      }
    });
  }

  /**
   * Find topmost/innermost frame containing (worldX, worldY), preferring nested frames and 'push' frames.
   */
  function findDropTargetFrame(state, worldX, worldY) {
    var frames = (state && Array.isArray(state.frames)) ? state.frames.slice() : [];
    // Sort smallest-area-first so nested inner frames win over outer parent frames
    frames.sort(function (a, b) {
      var areaA = Number(a && a.width || DEFAULT_FRAME_W) * getFrameEffectiveHeight(a);
      var areaB = Number(b && b.width || DEFAULT_FRAME_W) * getFrameEffectiveHeight(b);
      return areaA - areaB;
    });

    var bestPush = null;
    var bestAny = null;
    for (var i = 0; i < frames.length; i++) {
      var f = frames[i];
      if (!f || f.collapsed) continue;
      var fx = Number(f.x || 0);
      var fy = Number(f.y || 0);
      var fw = Number(f.width || DEFAULT_FRAME_W);
      var fh = Number(f.height || DEFAULT_FRAME_H);
      if (worldX >= fx && worldX <= fx + fw && worldY >= fy && worldY <= fy + fh) {
        if (!bestAny) bestAny = f;
        if (f.mode === 'push' && !bestPush) {
          bestPush = f;
        }
      }
    }

    // Prefer innermost frame; if the innermost frame isn't push, still prefer an enclosing push only if same size
    return bestAny && bestAny.mode === 'push' ? bestAny : (bestPush || bestAny || null);
  }

  /**
   * Classify a card's bounding-box overlap against a frame:
   *   'inside'    -> all 4 corners inside frame bounds
   *   'tentative' -> intersects frame bounds while straddling a border edge
   *   'outside'   -> disjoint (or frame is collapsed)
   */
  function classifyFrameOverlap(state, frame, node) {
    if (!frame || !node || frame.collapsed) return 'outside';
    var el = (state && state.nodeElements && state.nodeElements.get(node.id))
      || (state && state.embedElements && state.embedElements.get(node.id))
      || null;
    var nx = Number(node.x || 0);
    var ny = Number(node.y || 0);
    var nw = node.width !== undefined ? Number(node.width) : (el && el.offsetWidth ? el.offsetWidth : 260);
    var nh = node.height !== undefined ? Number(node.height) : (el && el.offsetHeight ? el.offsetHeight : 140);
    var fx = Number(frame.x || 0);
    var fy = Number(frame.y || 0);
    var fw = Number(frame.width || DEFAULT_FRAME_W);
    var fh = getFrameEffectiveHeight(frame);

    var intersects = !(nx + nw <= fx || nx >= fx + fw || ny + nh <= fy || ny >= fy + fh);
    if (!intersects) return 'outside';
    var fullyInside = nx >= fx && (nx + nw) <= (fx + fw) && ny >= fy && (ny + nh) <= (fy + fh);
    return fullyInside ? 'inside' : 'tentative';
  }

  /**
   * Recompute node.tentativeFrameIds for all Drop-to-Assert ('push') frames without writing RDF.
   */
  function syncTentativeMembership(state) {
    if (!state || !Array.isArray(state.nodes)) return;
    var frames = Array.isArray(state.frames) ? state.frames : [];
    var pushFrames = frames.filter(function (f) { return f && f.mode === 'push' && !f.collapsed; });
    for (var ni = 0; ni < state.nodes.length; ni++) {
      var n = state.nodes[ni];
      if (!n || n.nodeType === 'embed' || n.nodeType === 'portal' || n.nodeType === 'htmx-embed') continue;
      if (pushFrames.length === 0) {
        if (n.tentativeFrameIds) delete n.tentativeFrameIds;
        continue;
      }
      var tIds = [];
      for (var fi = 0; fi < pushFrames.length; fi++) {
        var rel = classifyFrameOverlap(state, pushFrames[fi], n);
        if (rel === 'tentative') {
          tIds.push(pushFrames[fi].id);
        }
      }
      if (tIds.length > 0) {
        n.tentativeFrameIds = tIds;
      } else if (n.tentativeFrameIds) {
        delete n.tentativeFrameIds;
      }
    }
  }

  function findBorderOverlapPushFrame(state, node) {
    if (!state || !node) return null;
    var frames = Array.isArray(state.frames) ? state.frames : [];
    for (var i = 0; i < frames.length; i++) {
      var f = frames[i];
      if (!f || f.mode !== 'push' || f.collapsed) continue;
      var rel = classifyFrameOverlap(state, f, node);
      if (rel === 'tentative' || rel === 'inside') {
        return { frame: f, overlap: rel };
      }
    }
    return null;
  }

  function buildDropPreviewText(frame, draggedNode, overlapKind) {
    if (!frame) return '';
    if (frame.mode === 'push' && overlapKind === 'tentative') {
      return 'Tentative candidate \u2014 drop fully inside to assert';
    }
    var isEphemeral = !!(draggedNode && draggedNode.storage === 'ephemeral');
    var cfg = frame.assertConfig || {};

    if (frame.mode === 'push') {
      if (isEphemeral) {
        var typeText = cfg.typeLabel || shortPredicateLabel(cfg.typeIri) || frame.title || 'RDF Object';
        return 'Promote + Assert \u2192 ' + typeText;
      }
      if (cfg.property) {
        var propText = cfg.propertyLabel || cfg.property;
        return 'Assert ' + propText + ' \u2192 "' + (cfg.value != null ? cfg.value : '') + '"';
      }
      return 'Drop to assert in ' + (frame.title || 'Frame');
    }

    return isEphemeral
      ? ('Place draft in ' + (frame.title || 'Frame'))
      : ('Group in ' + (frame.title || 'Frame'));
  }

  /**
   * Highlight the target frame during card drag and display a crisp bottom preview pill.
   */
  function highlightDropTarget(state, framesLayerEl, frame, draggedNode) {
    if (!framesLayerEl) return;
    var effectiveFrame = frame;
    var overlapKind = 'inside';
    if (!effectiveFrame && draggedNode && typeof draggedNode.x === 'number') {
      var borderHit = findBorderOverlapPushFrame(state, draggedNode);
      if (borderHit) {
        effectiveFrame = borderHit.frame;
        overlapKind = borderHit.overlap;
      }
    } else if (effectiveFrame && effectiveFrame.mode === 'push' && draggedNode && typeof draggedNode.x === 'number') {
      overlapKind = classifyFrameOverlap(state, effectiveFrame, draggedNode);
    }

    var allFrames = framesLayerEl.querySelectorAll ? framesLayerEl.querySelectorAll('.spatial-frame') : [];
    for (var i = 0; i < allFrames.length; i++) {
      var el = allFrames[i];
      var match = !!(effectiveFrame && (el.dataset.frameId === effectiveFrame.id || el.getAttribute('data-frame-id') === effectiveFrame.id));
      el.classList.toggle('is-drop-target', match && overlapKind !== 'tentative');
      el.classList.toggle('is-tentative-drop-target', match && overlapKind === 'tentative');
      var pill = el.querySelector ? el.querySelector('.spatial-frame-drop-preview') : null;
      if (pill) {
        if (match) {
          pill.textContent = buildDropPreviewText(effectiveFrame, draggedNode, overlapKind);
          pill.hidden = false;
        } else {
          pill.textContent = '';
          pill.hidden = true;
        }
      }
    }
  }

  /**
   * Handle dropping a node into a Smart Frame:
   *  - push + ephemeral -> callbacks.onDropToPromote(node, frame)
   *  - push + RDF + assertConfig -> object.patch command, optimistic shaclChips update, right-pane refresh
   */
  function handleDropIntoFrame(state, frame, node, callbacks) {
    var cb = callbacks || {};
    if (!frame || !node) {
      return Promise.resolve({ handled: false, action: 'none' });
    }

    if (frame.mode === 'push' && node.storage === 'ephemeral') {
      if (typeof cb.onDropToPromote === 'function') {
        cb.onDropToPromote(node, frame);
      }
      return Promise.resolve({ handled: true, action: 'promote', node: node, frame: frame });
    }

    if (frame.mode === 'push' && node.storage !== 'ephemeral' && frame.assertConfig && frame.assertConfig.property) {
      var cfg = frame.assertConfig;
      var propKey = cfg.property;
      var propVal = cfg.value;
      var propLabel = cfg.propertyLabel || shortPredicateLabel(propKey);

      var props = {};
      props[propKey] = propVal;
      var cmdPayload = {
        command: 'object.patch',
        params: {
          iri: node.id,
          properties: props,
        },
      };

      // Optimistic shaclChips update
      var prevChips = Array.isArray(node.shaclChips) ? node.shaclChips.slice() : null;
      var nextChips = Array.isArray(node.shaclChips)
        ? node.shaclChips.map(function (c) { return Object.assign({}, c); })
        : [];
      var updatedChip = false;
      for (var ci = 0; ci < nextChips.length; ci++) {
        if (nextChips[ci].path === propKey || nextChips[ci].label === propLabel) {
          nextChips[ci].value = String(propVal != null ? propVal : '');
          updatedChip = true;
          break;
        }
      }
      if (!updatedChip) {
        nextChips.push({ label: propLabel, value: String(propVal != null ? propVal : ''), path: propKey });
      }
      node.shaclChips = nextChips;

      return executeCommand(cmdPayload, {
        undoLabel: 'Undo',
        successMessage: 'Asserted ' + propLabel + ' \u2192 ' + propVal,
      })
        .then(function (resp) {
          if (typeof cb.onMutated === 'function') {
            cb.onMutated('Asserted ' + propLabel + ' \u2192 "' + propVal + '"');
          }
          if (root.SemPKM && typeof root.SemPKM.refreshRightPane === 'function') {
            try { root.SemPKM.refreshRightPane(node.id); } catch (_) {}
          }
          return { handled: true, action: 'assert', node: node, frame: frame, response: resp };
        })
        .catch(function (err) {
          // Roll back optimistic chip on failure
          if (prevChips === null) {
            delete node.shaclChips;
          } else {
            node.shaclChips = prevChips;
          }
          if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast('Failed to assert property: ' + (err && err.message ? err.message : 'error'));
          }
          throw err;
        });
    }

    return Promise.resolve({ handled: false, action: 'none' });
  }

  /**
   * Execute POST /api/canvas/smart-frame/query for a SPARQL Pull frame, place returned
   * RDF nodes in a neat 2-column grid inside the frame bounds (skipping duplicates),
   * hydrate edges, and trigger callbacks.onMutated().
   */
  function refreshPullFrame(state, frame, callbacks) {
    var cb = callbacks || {};
    if (!state || !frame) {
      return Promise.resolve({ added: 0, updated: 0, total: 0 });
    }
    if (frame.refreshPolicy === 'frozen' && !cb.force) {
      return Promise.resolve({ added: 0, updated: 0, total: 0, frozen: true });
    }

    var q = frame.queryConfig || {};
    var body = {
      filterType: q.filterType || null,
      filterProperty: q.filterProperty || null,
      filterValue: q.filterValue || null,
      sparql: q.sparql || null,
      limit: q.limit || 20,
    };

    return getApiFetch()('/api/canvas/smart-frame/query', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    })
      .then(function (r) {
        if (!r || !r.ok) {
          throw new Error('Smart Frame query failed (' + (r ? r.status : 'network') + ')');
        }
        return r.json();
      })
      .then(function (data) {
        var returnedNodes = (data && Array.isArray(data.nodes)) ? data.nodes : [];
        if (!Array.isArray(state.nodes)) state.nodes = [];
        if (!Array.isArray(state.edges)) state.edges = [];

        var existingById = {};
        for (var ei = 0; ei < state.nodes.length; ei++) {
          var en = state.nodes[ei];
          if (!en) continue;
          var normEnId = normalizeIri(en.id);
          if (normEnId) existingById[normEnId] = en;
          if (en.uri) {
            var normEnUri = normalizeIri(en.uri);
            if (normEnUri) existingById[normEnUri] = en;
          }
        }

        // Snapshot previously enclosed nodes before adding new ones so user positions stay intact
        var prevEnclosed = getEnclosedNodes(state, frame).filter(function (n) {
          return n && n.storage !== 'ephemeral' && n.nodeType !== 'embed';
        });
        var hadExistingInFrame = prevEnclosed.length > 0;
        var prevTrackedSet = Object.create(null);
        for (var pei = 0; pei < prevEnclosed.length; pei++) {
          prevTrackedSet[normalizeIri(prevEnclosed[pei].id)] = prevEnclosed[pei];
        }
        if (Array.isArray(frame.lastMatchedIds)) {
          for (var lmi = 0; lmi < frame.lastMatchedIds.length; lmi++) {
            var lm = normalizeIri(frame.lastMatchedIds[lmi]);
            if (lm && existingById[lm]) prevTrackedSet[lm] = existingById[lm];
          }
        }

        var fx = Number(frame.x || 0);
        var fy = Number(frame.y || 0);
        var fw = Number(frame.width || DEFAULT_FRAME_W);
        var fh = Number(frame.height || DEFAULT_FRAME_H);

        var placedIndex = 0;
        var added = 0;
        var updated = 0;
        var matchedIriSet = Object.create(null);
        var newlyParkedIds = [];

        for (var i = 0; i < returnedNodes.length; i++) {
          var item = returnedNodes[i];
          var normItemId = item ? normalizeIri(item.id || item.iri) : '';
          if (!item || !normItemId) continue;
          matchedIriSet[normItemId] = true;

          var existing = existingById[normItemId];
          if (existing) {
            if (item.title) existing.title = item.title;
            if (item.typeIri) existing.typeIri = item.typeIri;
            if (item.typeLabel) existing.typeLabel = item.typeLabel;
            if (item.typeIcon) existing.typeIcon = item.typeIcon;
            if (item.typeColor) existing.typeColor = item.typeColor;
            if (Array.isArray(item.shaclChips)) existing.shaclChips = item.shaclChips;
            // Clear ghost state if this node matches again
            if (Array.isArray(existing.ghostedInFrames)) {
              existing.ghostedInFrames = existing.ghostedInFrames.filter(function (fid) { return fid !== frame.id; });
              if (existing.ghostedInFrames.length === 0) delete existing.ghostedInFrames;
            }
            updated++;
            continue;
          }

          var nx, ny;
          if (hadExistingInFrame) {
            // Parking strip along top of frame so user-owned board positions never get overwritten
            nx = snap(fx + FRAME_SIDE_PAD + placedIndex * CARD_COL_W);
            ny = snap(fy + FRAME_HEADER_PAD);
          } else {
            var col = placedIndex % 2;
            var row = Math.floor(placedIndex / 2);
            nx = snap(fx + FRAME_SIDE_PAD + col * CARD_COL_W);
            ny = snap(fy + FRAME_HEADER_PAD + row * CARD_ROW_H);
          }
          placedIndex++;

          var newNode = {
            id: normItemId,
            uri: normItemId,
            title: String(item.title || normItemId),
            x: nx,
            y: ny,
            markdown: String(item.markdown || ''),
            collapsed: false,
          };
          if (hadExistingInFrame) {
            newNode.parkedInFrameId = frame.id;
            newlyParkedIds.push(normItemId);
          }
          if (item.typeIri) newNode.typeIri = item.typeIri;
          if (item.typeLabel) newNode.typeLabel = item.typeLabel;
          if (item.typeIcon) newNode.typeIcon = item.typeIcon;
          if (item.typeColor) newNode.typeColor = item.typeColor;
          if (Array.isArray(item.shaclChips) && item.shaclChips.length > 0) {
            newNode.shaclChips = item.shaclChips;
          }

          state.nodes.push(newNode);
          existingById[normItemId] = newNode;
          added++;
        }

        // Track parking strip IDs on frame (removing any manually moved/unparked)
        var nextParked = Array.isArray(frame.parkingStripIds)
          ? frame.parkingStripIds.filter(function (pid) {
            var pn = existingById[normalizeIri(pid)];
            return pn && pn.parkedInFrameId === frame.id;
          })
          : [];
        for (var npi = 0; npi < newlyParkedIds.length; npi++) {
          if (nextParked.indexOf(newlyParkedIds[npi]) === -1) nextParked.push(newlyParkedIds[npi]);
        }
        frame.parkingStripIds = nextParked;

        // Ghost out cards that stopped matching instead of silently deleting them
        var keptSet = Object.create(null);
        if (Array.isArray(frame.keptNodeIds)) {
          for (var ksi = 0; ksi < frame.keptNodeIds.length; ksi++) keptSet[frame.keptNodeIds[ksi]] = true;
        }
        var nextGhosted = [];
        var trackedKeys = Object.keys(prevTrackedSet);
        for (var tki = 0; tki < trackedKeys.length; tki++) {
          var tIri = trackedKeys[tki];
          var tNode = prevTrackedSet[tIri];
          if (!tNode) continue;
          if (!matchedIriSet[tIri] && !keptSet[tNode.id]) {
            nextGhosted.push(tNode.id);
            var gList = Array.isArray(tNode.ghostedInFrames) ? tNode.ghostedInFrames.slice() : [];
            if (gList.indexOf(frame.id) === -1) gList.push(frame.id);
            tNode.ghostedInFrames = gList;
          }
        }
        frame.ghostedNodeIds = nextGhosted;
        frame.lastMatchedIds = Object.keys(matchedIriSet);

        // Expand frame dimensions cleanly so newly placed cards fit inside bounds
        if (placedIndex > 0) {
          if (hadExistingInFrame) {
            var stripMinW = FRAME_SIDE_PAD * 2 + placedIndex * CARD_COL_W - 24;
            if (fw < stripMinW) frame.width = snap(stripMinW);
          } else {
            var rows = Math.ceil(placedIndex / 2);
            var minNeededW = FRAME_SIDE_PAD * 2 + (placedIndex > 1 ? CARD_COL_W * 2 - 24 : 260);
            var minNeededH = FRAME_HEADER_PAD + rows * CARD_ROW_H + 24;
            if (fw < minNeededW) frame.width = snap(minNeededW);
            if (fh < minNeededH) frame.height = snap(minNeededH);
          }
        }

        // Hydrate edges among RDF nodes on canvas
        var hydratePromise;
        if (typeof cb.onHydrateEdges === 'function') {
          hydratePromise = Promise.resolve(cb.onHydrateEdges());
        } else {
          var allIris = [];
          var seenIri = Object.create(null);
          for (var ni = 0; ni < state.nodes.length; ni++) {
            var sn = state.nodes[ni];
            if (sn.storage !== 'ephemeral' && sn.nodeType !== 'embed' && looksLikeIri(sn.id) && !seenIri[sn.id]) {
              seenIri[sn.id] = true;
              allIris.push(sn.id);
            }
          }
          if (allIris.length >= 2) {
            var edgeChunks = [];
            if (allIris.length <= 100) {
              edgeChunks.push(allIris);
            } else {
              var blocks = [];
              for (var bi = 0; bi < allIris.length; bi += 50) {
                blocks.push(allIris.slice(bi, bi + 50));
              }
              for (var b1 = 0; b1 < blocks.length; b1++) {
                for (var b2 = b1 + 1; b2 < blocks.length; b2++) {
                  edgeChunks.push(blocks[b1].concat(blocks[b2]));
                }
              }
            }
            var fetcher = getApiFetch();
            hydratePromise = Promise.all(edgeChunks.map(function (chunk) {
              return fetcher('/api/canvas/batch-edges', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ iris: chunk }),
                silent: true,
              })
                .then(function (er) { return er && er.ok ? er.json() : null; })
                .catch(function () { return null; });
            }))
              .then(function (responses) {
                var seenEdges = {};
                for (var si = 0; si < state.edges.length; si++) {
                  seenEdges[state.edges[si].id] = true;
                }
                for (var ri = 0; ri < responses.length; ri++) {
                  var edgeData = responses[ri];
                  if (!edgeData || !Array.isArray(edgeData.edges)) continue;
                  for (var ej = 0; ej < edgeData.edges.length; ej++) {
                    var edge = edgeData.edges[ej];
                    if (!edge || !edge.source || !edge.target) continue;
                    var eid = edge.id || (edge.source + '|' + (edge.predicate || '') + '|' + edge.target);
                    if (seenEdges[eid]) continue;
                    seenEdges[eid] = true;
                    var newEdge = {
                      id: eid,
                      source: edge.source,
                      target: edge.target,
                      label: edge.label || edge.predicate_label || '',
                      edgeKind: edge.inferred ? 'rdf-inferred' : 'rdf-asserted',
                    };
                    if (edge.predicate) newEdge.predicate = edge.predicate;
                    if (edge.inferred) newEdge.inferred = true;
                    if (edge.mirrored) newEdge.mirrored = true;
                    state.edges.push(newEdge);
                  }
                }
              });
          } else {
            hydratePromise = Promise.resolve();
          }
        }

        return hydratePromise.then(function () {
          if (typeof cb.onMutated === 'function') {
            cb.onMutated('Synced ' + added + ' card(s) in ' + (frame.title || 'Smart Frame'));
          }
          return {
            added: added,
            updated: updated,
            total: typeof data.total === 'number' ? data.total : returnedNodes.length,
          };
        });
      });
  }

  function positionPopoverNearAnchor(popover, anchorEl) {
    var rect = (anchorEl && typeof anchorEl.getBoundingClientRect === 'function')
      ? anchorEl.getBoundingClientRect()
      : { left: 160, bottom: 80, top: 48, right: 240 };
    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    var left = Math.max(12, Math.min(vw - 340, Math.round(rect.left || 160)));
    popover.style.position = 'fixed';
    popover.style.left = left + 'px';
    if (rect.top > vh * 0.62) {
      var bottomOffset = Math.max(12, Math.round(vh - rect.top + 10));
      popover.style.top = 'auto';
      popover.style.bottom = bottomOffset + 'px';
      popover.style.maxHeight = Math.max(240, Math.round(rect.top - 22)) + 'px';
    } else {
      var estH = 380;
      var top = Math.max(12, Math.min(vh - estH - 12, Math.round((rect.bottom || 80) + 6)));
      popover.style.bottom = 'auto';
      popover.style.top = top + 'px';
      popover.style.maxHeight = Math.max(240, Math.round(vh - top - 16)) + 'px';
    }
  }

  function getDefaultFrameCoords(state) {
    var scale = (state && typeof state.scale === 'number' && state.scale > 0) ? state.scale : 1;
    var tx = (state && typeof state.translateX === 'number') ? state.translateX : 0;
    var ty = (state && typeof state.translateY === 'number') ? state.translateY : 0;
    var vpRect = (state && state.viewport && typeof state.viewport.getBoundingClientRect === 'function')
      ? state.viewport.getBoundingClientRect()
      : { width: 900, height: 600 };
    var cx = ((vpRect.width || 900) / 2 - tx) / scale;
    var cy = ((vpRect.height || 600) / 2 - ty) / scale;
    return {
      x: snap(cx - DEFAULT_FRAME_W / 2),
      y: snap(cy - DEFAULT_FRAME_H / 2),
    };
  }

  /**
   * Open floating .spatial-popover to create a Group, SPARQL Pull, or Drop-to-Assert Push Smart Frame.
   * Fetches GET /api/canvas/smart-frame/presets to populate type/property/value pickers.
   */
  function openCreateFramePopover(state, anchorEl, callbacks) {
    var cb = callbacks || {};
    dismissActivePopover();

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-frame-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Create Smart Frame');

    var activeMode = 'group';
    var presets = [];

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">New Smart Frame</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-popover-tabs" role="tablist">',
        '<button type="button" class="spatial-popover-tab is-active" data-mode="group">Group</button>',
        '<button type="button" class="spatial-popover-tab" data-mode="pull">SPARQL Pull</button>',
        '<button type="button" class="spatial-popover-tab" data-mode="push">Drop-to-Assert</button>',
      '</div>',
      '<p class="spatial-frame-mode-hint" data-role="frame-mode-hint">', escapeHtml(MODE_HINTS.group), '</p>',
      '<form class="spatial-popover-form">',
        '<label class="spatial-popover-field">',
          '<span>Title</span>',
          '<input type="text" name="title" class="spatial-popover-input" placeholder="Frame title" value="New Frame">',
        '</label>',
        '<div class="spatial-frame-config-fields" data-section="semantic" hidden>',
          '<label class="spatial-popover-field">',
            '<span>Object Type</span>',
            '<select name="typeIri" class="spatial-popover-select"><option value="">Any Type</option></select>',
          '</label>',
          '<label class="spatial-popover-field">',
            '<span>Property</span>',
            '<select name="property" class="spatial-popover-select"><option value="">Select property…</option></select>',
          '</label>',
          '<label class="spatial-popover-field">',
            '<span>Value</span>',
            '<select name="valueSelect" class="spatial-popover-select" hidden></select>',
            '<input type="text" name="valueInput" class="spatial-popover-input" placeholder="e.g. In Progress">',
          '</label>',
        '</div>',
        '<div class="spatial-frame-sparql-section" data-section="sparql" hidden>',
          '<label class="spatial-popover-field">',
            '<span>Custom SPARQL (optional SELECT)</span>',
            '<textarea name="sparql" class="spatial-popover-textarea" rows="3" placeholder="SELECT ?s WHERE { ?s a ?type }"></textarea>',
          '</label>',
          '<label class="spatial-popover-field">',
            '<span>Refresh Policy</span>',
            '<select name="refreshPolicy" class="spatial-popover-select">',
              '<option value="manual">Manual</option>',
              '<option value="automatic">Automatic</option>',
              '<option value="frozen">Frozen</option>',
            '</select>',
          '</label>',
        '</div>',
        '<label class="spatial-popover-field">',
          '<span>Layout</span>',
          '<select name="layout" class="spatial-popover-select">',
            '<option value="free">Free</option>',
            '<option value="grid">Grid</option>',
            '<option value="kanban">Kanban Columns</option>',
            '<option value="table">Table</option>',
            '<option value="timeline">Timeline Axis</option>',
          '</select>',
        '</label>',
        '<div class="spatial-popover-actions">',
          '<button type="button" class="spatial-popover-btn-secondary" data-action="cancel">Cancel</button>',
          '<button type="submit" class="spatial-popover-btn-primary">Create Frame</button>',
        '</div>',
      '</form>',
    ].join('');

    positionPopoverNearAnchor(popover, anchorEl);
    document.body.appendChild(popover);

    var modeHintEl = popover.querySelector('[data-role="frame-mode-hint"]');
    var semanticSection = popover.querySelector('[data-section="semantic"]');
    var sparqlSection = popover.querySelector('[data-section="sparql"]');
    var titleInput = popover.querySelector('input[name="title"]');
    var typeSelect = popover.querySelector('select[name="typeIri"]');
    var propSelect = popover.querySelector('select[name="property"]');
    var valueSelect = popover.querySelector('select[name="valueSelect"]');
    var valueInput = popover.querySelector('input[name="valueInput"]');
    var sparqlInput = popover.querySelector('textarea[name="sparql"]');
    var policySelect = popover.querySelector('select[name="refreshPolicy"]');
    var layoutSelect = popover.querySelector('select[name="layout"]');

    function close() {
      if (popover.parentNode) popover.parentNode.removeChild(popover);
      document.removeEventListener('pointerdown', onOutside, true);
      document.removeEventListener('keydown', onKeyDown, true);
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }

    function onOutside(e) {
      if (popover.contains && popover.contains(e.target)) return;
      if (anchorEl && anchorEl.contains && anchorEl.contains(e.target)) return;
      close();
    }

    function onKeyDown(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        close();
      }
    }

    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    registerActivePopover(popover, close);

    function findTypePreset(iri) {
      for (var i = 0; i < presets.length; i++) {
        if (presets[i].iri === iri) return presets[i];
      }
      return null;
    }

    function syncValueField() {
      var tp = findTypePreset(typeSelect.value);
      var propPath = propSelect.value;
      var propDef = null;
      if (tp && Array.isArray(tp.properties)) {
        for (var i = 0; i < tp.properties.length; i++) {
          if (tp.properties[i].path === propPath) {
            propDef = tp.properties[i];
            break;
          }
        }
      }
      if (propDef && Array.isArray(propDef.values) && propDef.values.length > 0) {
        valueSelect.innerHTML = propDef.values.map(function (v) {
          return '<option value="' + escapeHtml(v) + '">' + escapeHtml(v) + '</option>';
        }).join('');
        valueSelect.hidden = false;
        valueInput.hidden = true;
      } else {
        valueSelect.hidden = true;
        valueInput.hidden = false;
      }
    }

    function syncPropertiesForType() {
      var tp = findTypePreset(typeSelect.value);
      var props = (tp && Array.isArray(tp.properties)) ? tp.properties : [];
      var opts = ['<option value="">Select property\u2026</option>'];
      for (var i = 0; i < props.length; i++) {
        opts.push('<option value="' + escapeHtml(props[i].path) + '" data-label="' + escapeHtml(props[i].label || props[i].path) + '">' + escapeHtml(props[i].label || props[i].path) + '</option>');
      }
      propSelect.innerHTML = opts.join('');
      syncValueField();
    }

    function setMode(mode) {
      activeMode = mode;
      var tabs = popover.querySelectorAll('.spatial-popover-tab');
      for (var i = 0; i < tabs.length; i++) {
        tabs[i].classList.toggle('is-active', tabs[i].dataset.mode === mode);
      }
      if (modeHintEl) {
        modeHintEl.textContent = MODE_HINTS[mode] || MODE_HINTS.group;
      }
      semanticSection.hidden = (mode === 'group');
      sparqlSection.hidden = (mode !== 'pull');
      if (titleInput && (!titleInput.value || titleInput.value === 'New Frame' || titleInput.value === 'SPARQL Pull' || titleInput.value === 'Drop-to-Assert')) {
        titleInput.value = mode === 'pull' ? 'SPARQL Pull' : (mode === 'push' ? 'Drop-to-Assert' : 'New Frame');
      }
    }

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);
    popover.querySelector('[data-action="cancel"]').addEventListener('click', close);
    popover.querySelector('.spatial-popover-tabs').addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.spatial-popover-tab') : null;
      if (!btn || !btn.dataset.mode) return;
      setMode(btn.dataset.mode);
    });

    typeSelect.addEventListener('change', syncPropertiesForType);
    propSelect.addEventListener('change', syncValueField);

    popover.querySelector('.spatial-popover-form').addEventListener('submit', function (e) {
      e.preventDefault();
      var coords = (typeof cb.worldX === 'number' && typeof cb.worldY === 'number')
        ? { x: snap(cb.worldX), y: snap(cb.worldY) }
        : getDefaultFrameCoords(state);

      var selectedType = findTypePreset(typeSelect.value);
      var propPath = propSelect.value || '';
      var propLabel = propPath;
      if (selectedType && Array.isArray(selectedType.properties)) {
        for (var pi = 0; pi < selectedType.properties.length; pi++) {
          if (selectedType.properties[pi].path === propPath) {
            propLabel = selectedType.properties[pi].label || propPath;
            break;
          }
        }
      }
      var propValue = !valueSelect.hidden ? valueSelect.value : (valueInput.value || '').trim();
      var title = (titleInput.value || '').trim() || (activeMode === 'pull' ? 'SPARQL Pull' : (activeMode === 'push' ? 'Drop-to-Assert' : 'Group'));

      var frameObj = {
        id: 'frame_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6),
        title: title,
        x: coords.x,
        y: coords.y,
        width: DEFAULT_FRAME_W,
        height: DEFAULT_FRAME_H,
        mode: activeMode,
        color: activeMode === 'push' ? 'teal' : (activeMode === 'pull' ? 'violet' : 'slate'),
        collapsed: false,
      };

      if (activeMode === 'pull') {
        frameObj.queryConfig = {
          filterType: typeSelect.value || null,
          filterTypeLabel: selectedType ? selectedType.label : null,
          filterProperty: propPath || null,
          filterPropertyLabel: propPath ? propLabel : null,
          filterValue: propValue || null,
          sparql: (sparqlInput.value || '').trim() || null,
          limit: 20,
        };
        var selPolicy = policySelect ? policySelect.value : 'manual';
        if (selPolicy && selPolicy !== 'manual') {
          frameObj.refreshPolicy = selPolicy;
        }
      } else if (activeMode === 'push') {
        frameObj.assertConfig = {
          typeIri: typeSelect.value || null,
          typeLabel: selectedType ? selectedType.label : null,
          property: propPath || null,
          propertyLabel: propPath ? propLabel : null,
          value: propValue || '',
        };
      }
      var selLayout = layoutSelect ? layoutSelect.value : 'free';
      if (selLayout && selLayout !== 'free') {
        frameObj.layout = selLayout;
      }

      close();
      if (typeof cb.onCreateFrame === 'function') {
        cb.onCreateFrame(frameObj);
      }
    });

    // Fetch presets from backend
    getApiFetch()('/api/canvas/smart-frame/presets', { silent: true })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (data) {
        if (!data || !Array.isArray(data.types)) return;
        presets = data.types;
        var opts = ['<option value="">Any Type</option>'];
        for (var i = 0; i < presets.length; i++) {
          opts.push('<option value="' + escapeHtml(presets[i].iri) + '">' + escapeHtml(presets[i].label || presets[i].iri) + '</option>');
        }
        typeSelect.innerHTML = opts.join('');
        if (presets.length > 0) {
          typeSelect.value = presets[0].iri;
          syncPropertiesForType();
        }
      });

    if (titleInput && typeof titleInput.focus === 'function') {
      try { titleInput.focus(); } catch (_) {}
    }

    return popover;
  }

  function keepGhostedCard(state, nodeId, callbacks) {
    if (!state || !nodeId) return false;
    var cb = callbacks || (state && state._frameCallbacks) || {};
    var node = (state.nodes || []).find(function (n) { return n && n.id === nodeId; });
    if (!node) return false;
    var gFrames = Array.isArray(node.ghostedInFrames) ? node.ghostedInFrames.slice() : [];
    delete node.ghostedInFrames;
    var frames = Array.isArray(state.frames) ? state.frames : [];
    for (var fi = 0; fi < frames.length; fi++) {
      var f = frames[fi];
      if (!f) continue;
      if (gFrames.indexOf(f.id) !== -1 || (Array.isArray(f.ghostedNodeIds) && f.ghostedNodeIds.indexOf(nodeId) !== -1)) {
        if (Array.isArray(f.ghostedNodeIds)) {
          f.ghostedNodeIds = f.ghostedNodeIds.filter(function (id) { return id !== nodeId; });
        }
        if (!Array.isArray(f.keptNodeIds)) f.keptNodeIds = [];
        if (f.keptNodeIds.indexOf(nodeId) === -1) f.keptNodeIds.push(nodeId);
      }
    }
    if (typeof cb.onMutated === 'function') cb.onMutated('Kept card on board');
    return true;
  }

  function dismissGhostedCard(state, nodeId, callbacks) {
    if (!state || !nodeId) return false;
    var cb = callbacks || (state && state._frameCallbacks) || {};
    var before = (state.nodes || []).length;
    state.nodes = (state.nodes || []).filter(function (n) { return n && n.id !== nodeId; });
    state.edges = (state.edges || []).filter(function (e) { return e && e.source !== nodeId && e.target !== nodeId; });
    var frames = Array.isArray(state.frames) ? state.frames : [];
    for (var fi = 0; fi < frames.length; fi++) {
      var f = frames[fi];
      if (!f) continue;
      if (Array.isArray(f.ghostedNodeIds)) {
        f.ghostedNodeIds = f.ghostedNodeIds.filter(function (id) { return id !== nodeId; });
      }
      if (Array.isArray(f.parkingStripIds)) {
        f.parkingStripIds = f.parkingStripIds.filter(function (id) { return id !== nodeId; });
      }
    }
    if ((state.nodes || []).length !== before) {
      if (typeof cb.onMutated === 'function') cb.onMutated('Dismissed ghosted card');
      return true;
    }
    return false;
  }

  function unparkCard(state, nodeId, callbacks) {
    if (!state || !nodeId) return false;
    var cb = callbacks || (state && state._frameCallbacks) || {};
    var node = (state.nodes || []).find(function (n) { return n && n.id === nodeId; });
    if (!node || !node.parkedInFrameId) return false;
    var frameId = node.parkedInFrameId;
    delete node.parkedInFrameId;
    var frame = (state.frames || []).find(function (f) { return f && f.id === frameId; });
    if (frame && Array.isArray(frame.parkingStripIds)) {
      frame.parkingStripIds = frame.parkingStripIds.filter(function (id) { return id !== nodeId; });
    }
    if (typeof cb.onMutated === 'function') cb.onMutated('Placed card from parking strip');
    return true;
  }

  function openFrameLayoutPopover(state, frame, anchorEl, callbacks) {
    if (!state || !frame || typeof document === 'undefined' || !document.body) return null;
    var cb = callbacks || (state && state._frameCallbacks) || {};
    dismissActivePopover();

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-frame-layout-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Frame Layout and Policy');

    var curLayout = frame.layout || 'free';
    var curPolicy = frame.refreshPolicy || 'manual';
    var curGroupProp = (frame.layoutConfig && frame.layoutConfig.groupByProperty) || 'status';
    var curDateProp = (frame.layoutConfig && frame.layoutConfig.dateProperty) || 'http://purl.org/dc/terms/created';

    var policyHtml = frame.mode === 'pull'
      ? [
          '<label class="spatial-popover-field">',
            '<span>Refresh Policy</span>',
            '<select name="refreshPolicy" class="spatial-popover-select">',
              '<option value="automatic"', (curPolicy === 'automatic' ? ' selected' : ''), '>Automatic (Parking Strip + Ghost)</option>',
              '<option value="manual"', (curPolicy === 'manual' ? ' selected' : ''), '>Manual</option>',
              '<option value="frozen"', (curPolicy === 'frozen' ? ' selected' : ''), '>Frozen</option>',
            '</select>',
          '</label>',
        ].join('')
      : '';

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Frame Layout &amp; Policy</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<form class="spatial-popover-form">',
        policyHtml,
        '<label class="spatial-popover-field">',
          '<span>Frame Layout</span>',
          '<select name="layout" class="spatial-popover-select">',
            '<option value="free"', (curLayout === 'free' ? ' selected' : ''), '>Free</option>',
            '<option value="grid"', (curLayout === 'grid' ? ' selected' : ''), '>Grid</option>',
            '<option value="kanban"', (curLayout === 'kanban' ? ' selected' : ''), '>Kanban Columns</option>',
            '<option value="table"', (curLayout === 'table' ? ' selected' : ''), '>Table</option>',
            '<option value="timeline"', (curLayout === 'timeline' ? ' selected' : ''), '>Timeline Axis</option>',
          '</select>',
        '</label>',
        '<label class="spatial-popover-field" data-role="kanban-prop-field"', (curLayout === 'kanban' ? '' : ' hidden'), '>',
          '<span>Kanban Group Property</span>',
          '<input type="text" name="groupByProperty" class="spatial-popover-input" value="', escapeHtml(curGroupProp), '">',
        '</label>',
        '<label class="spatial-popover-field" data-role="timeline-prop-field"', (curLayout === 'timeline' ? '' : ' hidden'), '>',
          '<span>Timeline Date Property</span>',
          '<input type="text" name="dateProperty" class="spatial-popover-input" value="', escapeHtml(curDateProp), '">',
        '</label>',
        '<div class="spatial-popover-actions">',
          '<button type="button" class="spatial-popover-btn-secondary" data-action="auto-layout-frame">Auto-Layout Subgraph</button>',
          '<button type="submit" class="spatial-popover-btn-primary">Apply</button>',
        '</div>',
      '</form>',
    ].join('');

    positionPopoverNearAnchor(popover, anchorEl);
    document.body.appendChild(popover);

    function close() {
      if (popover.parentNode) popover.parentNode.removeChild(popover);
      document.removeEventListener('pointerdown', onOutside, true);
      document.removeEventListener('keydown', onKeyDown, true);
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    function onOutside(e) {
      if (popover.contains && popover.contains(e.target)) return;
      if (anchorEl && anchorEl.contains && anchorEl.contains(e.target)) return;
      close();
    }
    function onKeyDown(e) {
      if (e.key === 'Escape') { e.preventDefault(); close(); }
    }
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    registerActivePopover(popover, close);

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);
    var layoutSel = popover.querySelector('select[name="layout"]');
    var kanbanField = popover.querySelector('[data-role="kanban-prop-field"]');
    var timelineField = popover.querySelector('[data-role="timeline-prop-field"]');
    if (layoutSel) {
      layoutSel.addEventListener('change', function () {
        if (kanbanField) kanbanField.hidden = layoutSel.value !== 'kanban';
        if (timelineField) timelineField.hidden = layoutSel.value !== 'timeline';
      });
    }

    var autoBtn = popover.querySelector('[data-action="auto-layout-frame"]');
    if (autoBtn) {
      autoBtn.addEventListener('click', function () {
        close();
        var lensMod = (root && root.SemPKMCanvasLens) || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.lens) || null;
        if (lensMod && typeof lensMod.autoLayoutSubgraph === 'function') {
          lensMod.autoLayoutSubgraph(state, { frame: frame, algorithm: 'hierarchical' }, {
            commitMutation: cb.onMutated,
            render: cb.onRender,
          });
        }
      });
    }

    var form = popover.querySelector('.spatial-popover-form');
    if (form) {
      form.addEventListener('keydown', function (e) { e.stopPropagation(); });
      form.addEventListener('submit', function (e) {
        e.preventDefault();
        var polEl = popover.querySelector('select[name="refreshPolicy"]');
        if (polEl && frame.mode === 'pull') {
          frame.refreshPolicy = polEl.value;
        }
        var nextLayout = layoutSel ? layoutSel.value : 'free';
        var groupProp = (popover.querySelector('input[name="groupByProperty"]') || {}).value || 'status';
        var dateProp = (popover.querySelector('input[name="dateProperty"]') || {}).value || 'http://purl.org/dc/terms/created';
        close();
        var lensMod = (root && root.SemPKMCanvasLens) || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.lens) || null;
        if (lensMod && typeof lensMod.applyFrameLayout === 'function') {
          lensMod.applyFrameLayout(state, frame, nextLayout, {
            groupByProperty: groupProp.trim(),
            dateProperty: dateProp.trim(),
          }, {
            commitMutation: cb.onMutated,
            render: cb.onRender,
          });
        } else {
          frame.layout = nextLayout;
          if (typeof cb.onMutated === 'function') cb.onMutated('Updated frame settings');
        }
      });
    }
    return popover;
  }

  var api = {
    DEFAULT_FRAME_W: DEFAULT_FRAME_W,
    DEFAULT_FRAME_H: DEFAULT_FRAME_H,
    FRAME_COLLAPSED_H: FRAME_COLLAPSED_H,
    renderFrames: renderFrames,
    findDropTargetFrame: findDropTargetFrame,
    classifyFrameOverlap: classifyFrameOverlap,
    syncTentativeMembership: syncTentativeMembership,
    findBorderOverlapPushFrame: findBorderOverlapPushFrame,
    highlightDropTarget: highlightDropTarget,
    handleDropIntoFrame: handleDropIntoFrame,
    refreshPullFrame: refreshPullFrame,
    openCreateFramePopover: openCreateFramePopover,
    getEnclosedNodes: getEnclosedNodes,
    getEnclosedFrames: getEnclosedFrames,
    getCollapsedFrameHiddenNodeIds: getCollapsedFrameHiddenNodeIds,
    getCollapsedFrameHiddenFrameIds: getCollapsedFrameHiddenFrameIds,
    toggleFrameCollapse: toggleFrameCollapse,
    startFrameInlineRename: startFrameInlineRename,
    openFrameColorPopover: openFrameColorPopover,
    openFrameLayoutPopover: openFrameLayoutPopover,
    keepGhostedCard: keepGhostedCard,
    dismissGhostedCard: dismissGhostedCard,
    unparkCard: unparkCard,
  };

  root.SemPKMCanvasFrames = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.frames = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
