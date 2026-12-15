/**
 * SemPKM Spatial Canvas — Semantic Zoom (LOD) & Interactive Minimap
 *
 * Exposes window.SemPKMCanvasLod (and __SemPKMCanvasModules.lod / module.exports):
 *   - getLodTier(scale) -> 'macro' | 'meso' | 'micro'
 *   - updateLod(state, rootEl)
 *   - renderMinimap(state, minimapEl, onPanTo)
 */
(function (root) {
  'use strict';

  var SVG_NS = 'http://www.w3.org/2000/svg';
  var DEFAULT_NODE_WIDTH = 260;
  var DEFAULT_NODE_HEIGHT = 140;
  var DEFAULT_FRAME_WIDTH = 480;
  var DEFAULT_FRAME_HEIGHT = 320;
  var MINIMAP_VIEWBOX_W = 180;
  var MINIMAP_VIEWBOX_H = 116;
  var MINIMAP_PAD = 8;

  var LOD_SCALES = {
    macro: 0.42,
    meso: 0.75,
    micro: 1.05,
  };

  /**
   * Determine the semantic zoom LOD tier for a given viewport scale.
   *   scale < 0.5  -> 'macro'
   *   scale < 0.9  -> 'meso'
   *   scale >= 0.9 -> 'micro'
   */
  function getLodTier(scale) {
    var s = (typeof scale === 'number' && !isNaN(scale) && isFinite(scale)) ? scale : 1;
    if (s < 0.5) return 'macro';
    if (s < 0.9) return 'meso';
    return 'micro';
  }

  /**
   * Compute counter-scale factor so Smart Frame titles remain readable at Macro zoom.
   */
  function computeInvScale(scale) {
    var s = (typeof scale === 'number' && !isNaN(scale) && isFinite(scale)) ? scale : 1;
    return Math.min(2.6, Math.max(0.75, 1 / Math.max(0.2, s)));
  }

  /**
   * Update state.lod, rootEl.dataset.lod, CSS custom properties (--canvas-scale, --inv-scale),
   * and .is-active state on any .canvas-lod-pill [data-lod-tier] buttons.
   */
  function updateLod(state, rootEl) {
    var scale = (state && typeof state.scale === 'number' && !isNaN(state.scale) && isFinite(state.scale))
      ? state.scale
      : 1;
    var tier = getLodTier(scale);
    var invScale = computeInvScale(scale);

    if (state) {
      state.lod = tier;
      if (scale >= 0.35 && state.macroClusterForce !== true && state.macroClusterExpandedTypes && typeof state.macroClusterExpandedTypes.clear === 'function') {
        state.macroClusterExpandedTypes.clear();
      }
    }

    if (rootEl) {
      if (rootEl.dataset) {
        rootEl.dataset.lod = tier;
      }
      if (typeof rootEl.setAttribute === 'function') {
        rootEl.setAttribute('data-lod', tier);
      }
      if (rootEl.style && typeof rootEl.style.setProperty === 'function') {
        rootEl.style.setProperty('--canvas-scale', String(scale));
        rootEl.style.setProperty('--inv-scale', String(invScale));
      }
    }

    // Sync LOD pill buttons if present in hostEl or rootEl
    var searchRoot = (state && state.hostEl) || rootEl;
    if (searchRoot && typeof searchRoot.querySelectorAll === 'function') {
      var btns = searchRoot.querySelectorAll('.canvas-lod-pill [data-lod-tier]');
      for (var i = 0; i < btns.length; i++) {
        var btn = btns[i];
        var btnTier = (btn.dataset && btn.dataset.lodTier)
          || (typeof btn.getAttribute === 'function' ? btn.getAttribute('data-lod-tier') : '');
        var isActive = btnTier === tier;
        if (btn.classList && typeof btn.classList.toggle === 'function') {
          btn.classList.toggle('is-active', isActive);
        }
        if (typeof btn.setAttribute === 'function') {
          btn.setAttribute('aria-pressed', isActive ? 'true' : 'false');
        }
      }
    }

    var srcAiMod = root.SemPKMCanvasSourcesAi
      || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.sourcesAi)
      || null;
    if (srcAiMod && typeof srcAiMod.renderMacroClustersOverlay === 'function') {
      srcAiMod.renderMacroClustersOverlay(state, state._sourcesAiCtx || null);
      if (typeof srcAiMod.syncSourcesAiToolbarStates === 'function') {
        srcAiMod.syncSourcesAiToolbarStates(state);
      }
    }

    return tier;
  }

  function getHiddenSet(state) {
    if (root.SemPKMCanvasMindmap && typeof root.SemPKMCanvasMindmap.getHiddenNodeIds === 'function') {
      try {
        var hidden = root.SemPKMCanvasMindmap.getHiddenNodeIds(state);
        if (hidden && typeof hidden.has === 'function') return hidden;
      } catch (_) {}
    }
    return null;
  }

  function getViewportWorldRect(state) {
    var scale = (state && typeof state.scale === 'number' && state.scale > 0) ? state.scale : 1;
    var tx = (state && typeof state.translateX === 'number') ? state.translateX : 0;
    var ty = (state && typeof state.translateY === 'number') ? state.translateY : 0;
    var vpRect = (state && state.viewport && typeof state.viewport.getBoundingClientRect === 'function')
      ? state.viewport.getBoundingClientRect()
      : { width: 900, height: 600 };
    var vw = (vpRect && vpRect.width > 0) ? vpRect.width : 900;
    var vh = (vpRect && vpRect.height > 0) ? vpRect.height : 600;
    return {
      x: -tx / scale,
      y: -ty / scale,
      width: vw / scale,
      height: vh / scale,
    };
  }

  function computeWorldBounds(state, hiddenIds) {
    var vp = getViewportWorldRect(state);
    var minX = vp.x;
    var minY = vp.y;
    var maxX = vp.x + vp.width;
    var maxY = vp.y + vp.height;

    var frames = (state && Array.isArray(state.frames)) ? state.frames : [];
    for (var fi = 0; fi < frames.length; fi++) {
      var f = frames[fi];
      if (!f) continue;
      var fx = Number(f.x || 0);
      var fy = Number(f.y || 0);
      var fw = Number(f.width || DEFAULT_FRAME_WIDTH);
      var fh = Number(f.height || DEFAULT_FRAME_HEIGHT);
      if (fx < minX) minX = fx;
      if (fy < minY) minY = fy;
      if (fx + fw > maxX) maxX = fx + fw;
      if (fy + fh > maxY) maxY = fy + fh;
    }

    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    for (var ni = 0; ni < nodes.length; ni++) {
      var n = nodes[ni];
      if (!n) continue;
      if (hiddenIds && hiddenIds.has(n.id)) continue;
      var nx = Number(n.x || 0);
      var ny = Number(n.y || 0);
      var nw = (n.width !== undefined && n.width !== null) ? Number(n.width) : DEFAULT_NODE_WIDTH;
      var nh = (n.height !== undefined && n.height !== null) ? Number(n.height) : DEFAULT_NODE_HEIGHT;
      if (nx < minX) minX = nx;
      if (ny < minY) minY = ny;
      if (nx + nw > maxX) maxX = nx + nw;
      if (ny + nh > maxY) maxY = ny + nh;
    }

    var pad = 120;
    minX -= pad;
    minY -= pad;
    maxX += pad;
    maxY += pad;

    return {
      minX: minX,
      minY: minY,
      maxX: maxX,
      maxY: maxY,
      width: Math.max(maxX - minX, 1),
      height: Math.max(maxY - minY, 1),
      viewport: vp,
    };
  }

  function createSvgEl(tag, attrs) {
    var el = (typeof document.createElementNS === 'function')
      ? document.createElementNS(SVG_NS, tag)
      : document.createElement(tag);
    if (attrs) {
      var keys = Object.keys(attrs);
      for (var i = 0; i < keys.length; i++) {
        el.setAttribute(keys[i], String(attrs[keys[i]]));
      }
    }
    return el;
  }

  function bindMinimapInteractions(minimapEl) {
    if (!minimapEl || minimapEl.__sempkmMinimapBound) return;
    minimapEl.__sempkmMinimapBound = true;

    var dragging = false;

    function dispatchPan(e) {
      var info = minimapEl.__sempkmMinimapState;
      if (!info || typeof info.onPanTo !== 'function') return;
      var rect = typeof minimapEl.getBoundingClientRect === 'function'
        ? minimapEl.getBoundingClientRect()
        : { left: 0, top: 0, width: MINIMAP_VIEWBOX_W, height: MINIMAP_VIEWBOX_H };
      var rw = rect.width > 0 ? rect.width : MINIMAP_VIEWBOX_W;
      var rh = rect.height > 0 ? rect.height : MINIMAP_VIEWBOX_H;
      var localX = ((e.clientX || 0) - rect.left) * (MINIMAP_VIEWBOX_W / rw);
      var localY = ((e.clientY || 0) - rect.top) * (MINIMAP_VIEWBOX_H / rh);
      var worldX = info.bounds.minX + (localX - info.offsetX) / info.mapScale;
      var worldY = info.bounds.minY + (localY - info.offsetY) / info.mapScale;
      info.onPanTo(worldX, worldY);
    }

    minimapEl.addEventListener('pointerdown', function (e) {
      if (e.button !== undefined && e.button !== 0) return;
      dragging = true;
      if (typeof e.stopPropagation === 'function') e.stopPropagation();
      if (typeof e.preventDefault === 'function') e.preventDefault();
      if (typeof minimapEl.setPointerCapture === 'function' && e.pointerId !== undefined) {
        try { minimapEl.setPointerCapture(e.pointerId); } catch (_) {}
      }
      dispatchPan(e);
    });

    minimapEl.addEventListener('pointermove', function (e) {
      if (!dragging) return;
      if (typeof e.stopPropagation === 'function') e.stopPropagation();
      dispatchPan(e);
    });

    function endDrag(e) {
      if (!dragging) return;
      dragging = false;
      if (typeof minimapEl.releasePointerCapture === 'function' && e && e.pointerId !== undefined) {
        try { minimapEl.releasePointerCapture(e.pointerId); } catch (_) {}
      }
    }

    minimapEl.addEventListener('pointerup', endDrag);
    minimapEl.addEventListener('pointercancel', endDrag);

    // Also handle plain synthetic click events cleanly when pointerdown wasn't dispatched
    minimapEl.addEventListener('click', function (e) {
      if (typeof e.stopPropagation === 'function') e.stopPropagation();
      dispatchPan(e);
    });
  }

  /**
   * Render an interactive SVG minimap inside minimapEl showing frames, RDF/ephemeral nodes,
   * and a live translucent Teal viewport rectangle. Clicking or dragging calls onPanTo(worldX, worldY).
   */
  function renderMinimap(state, minimapEl, onPanTo) {
    if (!minimapEl || !state) return null;

    var hiddenIds = getHiddenSet(state);
    var bounds = computeWorldBounds(state, hiddenIds);
    var innerW = MINIMAP_VIEWBOX_W - MINIMAP_PAD * 2;
    var innerH = MINIMAP_VIEWBOX_H - MINIMAP_PAD * 2;
    var mapScale = Math.min(innerW / bounds.width, innerH / bounds.height);
    var drawnW = bounds.width * mapScale;
    var drawnH = bounds.height * mapScale;
    var offsetX = MINIMAP_PAD + (innerW - drawnW) / 2;
    var offsetY = MINIMAP_PAD + (innerH - drawnH) / 2;

    function toMiniX(wx) { return offsetX + (wx - bounds.minX) * mapScale; }
    function toMiniY(wy) { return offsetY + (wy - bounds.minY) * mapScale; }

    minimapEl.__sempkmMinimapState = {
      bounds: bounds,
      mapScale: mapScale,
      offsetX: offsetX,
      offsetY: offsetY,
      onPanTo: onPanTo,
    };
    bindMinimapInteractions(minimapEl);

    var svg = minimapEl.querySelector ? minimapEl.querySelector('svg.spatial-minimap-svg') : null;
    if (!svg) {
      minimapEl.innerHTML = '';
      svg = createSvgEl('svg', {
        class: 'spatial-minimap-svg',
        viewBox: '0 0 ' + MINIMAP_VIEWBOX_W + ' ' + MINIMAP_VIEWBOX_H,
        preserveAspectRatio: 'xMidYMid meet',
        role: 'img',
        'aria-label': 'Canvas minimap',
      });
      minimapEl.appendChild(svg);
    } else {
      while (svg.firstChild) {
        svg.removeChild(svg.firstChild);
      }
    }

    // 1. Smart Frames
    var frames = Array.isArray(state.frames) ? state.frames : [];
    for (var fi = 0; fi < frames.length; fi++) {
      var f = frames[fi];
      if (!f) continue;
      var fRect = createSvgEl('rect', {
        class: 'spatial-minimap-frame spatial-minimap-frame--' + (f.mode || 'group'),
        'data-frame-id': f.id || '',
        x: toMiniX(Number(f.x || 0)).toFixed(2),
        y: toMiniY(Number(f.y || 0)).toFixed(2),
        width: Math.max(4, Number(f.width || DEFAULT_FRAME_WIDTH) * mapScale).toFixed(2),
        height: Math.max(3, Number(f.height || DEFAULT_FRAME_HEIGHT) * mapScale).toFixed(2),
        rx: '2',
        fill: 'rgba(13, 148, 136, 0.08)',
        stroke: 'rgba(13, 148, 136, 0.45)',
        'stroke-width': '0.9',
      });
      svg.appendChild(fRect);
    }

    // 2. Nodes (RDF solid type-colored rects; ephemeral dashed outlines)
    var nodes = Array.isArray(state.nodes) ? state.nodes : [];
    var selectedSet = (state.selectedNodeIds && typeof state.selectedNodeIds.has === 'function')
      ? state.selectedNodeIds
      : null;

    for (var ni = 0; ni < nodes.length; ni++) {
      var n = nodes[ni];
      if (!n) continue;
      if (hiddenIds && hiddenIds.has(n.id)) continue;
      var nw = (n.width !== undefined && n.width !== null) ? Number(n.width) : DEFAULT_NODE_WIDTH;
      var nh = (n.height !== undefined && n.height !== null) ? Number(n.height) : DEFAULT_NODE_HEIGHT;
      var isEphemeral = n.storage === 'ephemeral';
      var isSelected = (state.selectedNodeId === n.id) || !!(selectedSet && selectedSet.has(n.id));
      var nodeAttrs = {
        class: 'spatial-minimap-node'
          + (isEphemeral ? ' spatial-minimap-node--ephemeral' : ' spatial-minimap-node--rdf')
          + (isSelected ? ' is-selected' : ''),
        'data-node-id': n.id || '',
        x: toMiniX(Number(n.x || 0)).toFixed(2),
        y: toMiniY(Number(n.y || 0)).toFixed(2),
        width: Math.max(3, nw * mapScale).toFixed(2),
        height: Math.max(2.5, nh * mapScale).toFixed(2),
        rx: '1.2',
      };
      if (isEphemeral) {
        nodeAttrs.fill = n.nodeType === 'sticky' ? 'rgba(245, 158, 11, 0.28)' : 'none';
        nodeAttrs.stroke = n.nodeType === 'sticky' ? '#d97706' : '#94a3b8';
        nodeAttrs['stroke-width'] = '0.9';
        nodeAttrs['stroke-dasharray'] = '2 1.5';
      } else {
        nodeAttrs.fill = n.typeColor || '#0d9488';
        nodeAttrs.opacity = isSelected ? '1' : '0.82';
        if (isSelected) {
          nodeAttrs.stroke = '#ffffff';
          nodeAttrs['stroke-width'] = '0.8';
        }
      }
      svg.appendChild(createSvgEl('rect', nodeAttrs));
    }

    // 3. Live translucent Teal viewport rectangle
    var vp = bounds.viewport;
    var vpRect = createSvgEl('rect', {
      class: 'spatial-minimap-viewport',
      x: toMiniX(vp.x).toFixed(2),
      y: toMiniY(vp.y).toFixed(2),
      width: Math.max(6, vp.width * mapScale).toFixed(2),
      height: Math.max(6, vp.height * mapScale).toFixed(2),
      rx: '1.5',
      fill: 'rgba(13, 148, 136, 0.16)',
      stroke: '#0d9488',
      'stroke-width': '1.2',
    });
    svg.appendChild(vpRect);

    return svg;
  }

  var api = {
    LOD_SCALES: LOD_SCALES,
    getLodTier: getLodTier,
    computeInvScale: computeInvScale,
    updateLod: updateLod,
    computeWorldBounds: computeWorldBounds,
    renderMinimap: renderMinimap,
  };

  root.SemPKMCanvasLod = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.lod = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
