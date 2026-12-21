/**
 * SemPKM Spatial Canvas — Viewport Camera, Pan/Zoom & True Zoom-to-Fit
 *
 * Keeps DOM layers (.spatial-canvas-layer, .spatial-canvas-embed-layer) AND
 * the infinite world-transform SVG (<g class="spatial-edges-world">) in lockstep.
 */
(function (root) {
  'use strict';

  var DEFAULT_NODE_WIDTH = 260;
  var DEFAULT_NODE_HEIGHT = 140;
  var FIT_PADDING = 64;
  var FIT_MAX_SCALE = 1.2;
  var LOD_TIER_SCALES = {
    macro: 0.42,
    meso: 0.75,
    micro: 1.05,
  };

  function getLodMod() {
    return (root && root.SemPKMCanvasLod)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.lod)
      || null;
  }

  function updateLodAndMinimap(state) {
    var lodMod = getLodMod();
    if (lodMod && typeof lodMod.updateLod === 'function' && state.rootEl) {
      lodMod.updateLod(state, state.rootEl);
    } else if (state.rootEl) {
      var tier = state.scale < 0.5 ? 'macro' : (state.scale < 0.9 ? 'meso' : 'micro');
      state.lod = tier;
      if (state.rootEl.dataset) state.rootEl.dataset.lod = tier;
      if (state.rootEl.setAttribute) state.rootEl.setAttribute('data-lod', tier);
      if (state.rootEl.style && typeof state.rootEl.style.setProperty === 'function') {
        var inv = Math.min(2.6, Math.max(0.75, 1 / Math.max(0.2, state.scale)));
        state.rootEl.style.setProperty('--canvas-scale', String(state.scale));
        state.rootEl.style.setProperty('--inv-scale', String(inv));
      }
      var host = state.hostEl || (typeof document !== 'undefined' ? document : null);
      if (host && host.querySelectorAll) {
        var btns = host.querySelectorAll('.canvas-lod-pill [data-lod-tier]');
        for (var i = 0; i < btns.length; i++) {
          btns[i].classList.toggle('is-active', btns[i].getAttribute('data-lod-tier') === tier);
        }
      }
    }

    if (lodMod && typeof lodMod.renderMinimap === 'function' && state.minimapEl && state.minimapVisible !== false) {
      if (state._minimapRenderedOnce && typeof root.requestAnimationFrame === 'function') {
        if (!state._minimapRafPending) {
          state._minimapRafPending = true;
          root.requestAnimationFrame(function () {
            state._minimapRafPending = false;
            if (state.minimapEl && state.minimapVisible !== false) {
              lodMod.renderMinimap(state, state.minimapEl, function (worldX, worldY) {
                panToWorld(state, worldX, worldY);
              });
            }
          });
        }
      } else {
        state._minimapRenderedOnce = true;
        lodMod.renderMinimap(state, state.minimapEl, function (worldX, worldY) {
          panToWorld(state, worldX, worldY);
        });
      }
    }
  }

  // ------------------------------------------------------------------
  // Eased camera moves (button zoom, Fit, semantic-zoom tiers, zoom-to-selection)
  //
  // `state.scale / translateX / translateY` always hold the *destination* camera
  // synchronously, so saving, LOD, culling and tests see the final value at once.
  // While a move is in flight `state._cameraAnim` carries the interpolated camera
  // that paintCamera() renders. Any direct manipulation (wheel, drag-pan,
  // minimap scrub) changes the destination, dropping the animation immediately.
  // ------------------------------------------------------------------
  var CAMERA_ANIM_MS = 240;

  function cameraAnimationAllowed(state) {
    if (!state || state.animateCamera === false) return false;
    if (typeof requestAnimationFrame !== 'function') return false;
    if (typeof performance === 'undefined' || typeof performance.now !== 'function') return false;
    if (!state.viewport || typeof state.viewport.getBoundingClientRect !== 'function') return false;
    if (typeof HTMLElement === 'undefined' || !(state.viewport instanceof HTMLElement)) return false;
    if (state.viewport.isConnected === false) return false;
    if (typeof document !== 'undefined' && document.hidden) return false;
    try {
      if (typeof window !== 'undefined' && typeof window.matchMedia === 'function'
        && window.matchMedia('(prefers-reduced-motion: reduce)').matches) return false;
    } catch (_) {}
    return true;
  }

  function withCameraAnimation(state, mutate) {
    if (!cameraAnimationAllowed(state)) {
      if (state) state._cameraAnim = null;
      mutate();
      return;
    }
    var prev = state._cameraAnim;
    var from = prev
      ? { scale: prev.scale, x: prev.x, y: prev.y }
      : { scale: state.scale, x: state.translateX, y: state.translateY };
    var anim = { arming: true, scale: from.scale, x: from.x, y: from.y };
    state._cameraAnim = anim;
    mutate();
    anim.arming = false;
    anim.toScale = state.scale;
    anim.toX = state.translateX;
    anim.toY = state.translateY;
    if (Math.abs(anim.toScale - from.scale) < 0.0005
      && Math.abs(anim.toX - from.x) < 0.5
      && Math.abs(anim.toY - from.y) < 0.5) {
      state._cameraAnim = null;
      paintCamera(state, state.scale, state.translateX, state.translateY);
      return;
    }
    var rect = state.viewport.getBoundingClientRect();
    var halfW = (rect.width > 0 ? rect.width : 900) / 2;
    var halfH = (rect.height > 0 ? rect.height : 600) / 2;
    var fromWx = (halfW - from.x) / from.scale;
    var fromWy = (halfH - from.y) / from.scale;
    var toWx = (halfW - anim.toX) / anim.toScale;
    var toWy = (halfH - anim.toY) / anim.toScale;
    var logFrom = Math.log(from.scale);
    var logTo = Math.log(anim.toScale);
    var start = performance.now();

    function frame(now) {
      if (state._cameraAnim !== anim) return;
      var ts = (typeof now === 'number' && isFinite(now)) ? now : performance.now();
      var t = Math.min(1, Math.max(0, (ts - start) / CAMERA_ANIM_MS));
      var e = 1 - Math.pow(1 - t, 3);
      if (t >= 1) {
        state._cameraAnim = null;
        applyTransform(state);
        return;
      }
      anim.scale = Math.exp(logFrom + (logTo - logFrom) * e);
      anim.x = halfW - (fromWx + (toWx - fromWx) * e) * anim.scale;
      anim.y = halfH - (fromWy + (toWy - fromWy) * e) * anim.scale;
      paintCamera(state, anim.scale, anim.x, anim.y);
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  }

  function paintCamera(state, scale, tx, ty) {
    var t = 'translate(' + tx + 'px, ' + ty + 'px) scale(' + scale + ')';
    if (state.framesLayer) state.framesLayer.style.transform = t;
    if (state.layer) state.layer.style.transform = t;
    if (state.embedLayer) state.embedLayer.style.transform = t;
    if (state.structureLayer) state.structureLayer.style.transform = t;
    if (state.macroClustersLayer) state.macroClustersLayer.style.transform = t;
    if (state.svgWorldG) {
      state.svgWorldG.setAttribute(
        'transform',
        'translate(' + tx + ' ' + ty + ') scale(' + scale + ')'
      );
    }
    if (state.inkWorldG) {
      state.inkWorldG.setAttribute(
        'transform',
        'translate(' + tx + ' ' + ty + ') scale(' + scale + ')'
      );
    }
    // Sync dual-scale adaptive dot-matrix background with pan/zoom
    if (state.viewport && state.viewport.style) {
      var minorPx = Math.max(6, 24 * scale);
      var majorPx = minorPx * 4;
      var minorOpacity = scale <= 0.42
        ? 0.12
        : (scale >= 0.75 ? 1 : (0.12 + ((scale - 0.42) / 0.33) * 0.88));
      state.viewport.style.backgroundSize = '100% 100%, ' + majorPx + 'px ' + majorPx + 'px, ' + minorPx + 'px ' + minorPx + 'px';
      state.viewport.style.backgroundPosition = '0 0, ' + tx + 'px ' + ty + 'px, ' + tx + 'px ' + ty + 'px';
      if (typeof state.viewport.style.setProperty === 'function') {
        state.viewport.style.setProperty('--canvas-minor-dot-opacity', minorOpacity.toFixed(2));
      }
    }
  }

  function applyTransform(state) {
    var anim = state._cameraAnim;
    if (anim && !anim.arming
      && (anim.toScale !== state.scale || anim.toX !== state.translateX || anim.toY !== state.translateY)) {
      state._cameraAnim = null;
      anim = null;
    }
    if (anim) {
      paintCamera(state, anim.scale, anim.x, anim.y);
    } else {
      paintCamera(state, state.scale, state.translateX, state.translateY);
    }
    updateLodAndMinimap(state);
    var nodesMod = (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.nodes) || null;
    if (nodesMod && typeof nodesMod.scheduleViewportCulling === 'function') {
      nodesMod.scheduleViewportCulling(state, root.__SemPKMCanvasModules || {});
    }
  }

  function panBy(state, dx, dy) {
    if (!state) return;
    state.translateX += Number(dx || 0);
    state.translateY += Number(dy || 0);
    applyTransform(state);
  }

  function panToWorld(state, worldX, worldY) {
    var rect = state.viewport && state.viewport.getBoundingClientRect
      ? state.viewport.getBoundingClientRect()
      : { width: 900, height: 600 };
    var vw = rect.width > 0 ? rect.width : 900;
    var vh = rect.height > 0 ? rect.height : 600;
    state.translateX = Math.round(vw / 2 - worldX * state.scale);
    state.translateY = Math.round(vh / 2 - worldY * state.scale);
    applyTransform(state);
  }

  function setZoomScale(state, targetScale) {
    var rect = state.viewport && state.viewport.getBoundingClientRect
      ? state.viewport.getBoundingClientRect()
      : { left: 0, top: 0, width: 900, height: 600 };
    var clamped = Math.max(state.minScale, Math.min(state.maxScale, targetScale));
    var factor = clamped / (state.scale || 1);
    withCameraAnimation(state, function () {
      zoomAtPoint(state, rect.left + rect.width / 2, rect.top + rect.height / 2, factor);
    });
  }

  function zoomToTier(state, tier) {
    var targetScale = LOD_TIER_SCALES[tier];
    if (typeof targetScale !== 'number') return;
    setZoomScale(state, targetScale);
  }

  function updateZoomLabel(state) {
    var host = state.hostEl || document;
    var label = host.querySelector('[data-role="canvas-zoom"]') || host.querySelector('.canvas-page-zoom');
    if (!label) return;
    label.textContent = Math.round(state.scale * 100) + '%';
  }

  function screenToWorld(state, clientX, clientY) {
    var rect = state.viewport && state.viewport.getBoundingClientRect
      ? state.viewport.getBoundingClientRect()
      : { left: 0, top: 0, width: 900, height: 600 };
    var sx = clientX - rect.left;
    var sy = clientY - rect.top;
    return {
      x: (sx - state.translateX) / state.scale,
      y: (sy - state.translateY) / state.scale,
    };
  }

  function zoomAtPoint(state, clientX, clientY, factor) {
    var rect = state.viewport && state.viewport.getBoundingClientRect
      ? state.viewport.getBoundingClientRect()
      : { left: 0, top: 0, width: 900, height: 600 };
    var cx = clientX - rect.left;
    var cy = clientY - rect.top;
    var worldX = (cx - state.translateX) / state.scale;
    var worldY = (cy - state.translateY) / state.scale;
    var next = Math.max(state.minScale, Math.min(state.maxScale, state.scale * factor));
    state.scale = next;
    state.translateX = cx - worldX * state.scale;
    state.translateY = cy - worldY * state.scale;
    applyTransform(state);
    updateZoomLabel(state);
  }

  function zoomIn(state) {
    var rect = state.viewport && state.viewport.getBoundingClientRect
      ? state.viewport.getBoundingClientRect()
      : { left: 0, top: 0, width: 900, height: 600 };
    withCameraAnimation(state, function () {
      zoomAtPoint(state, rect.left + rect.width / 2, rect.top + rect.height / 2, 1.2);
    });
  }

  function zoomOut(state) {
    var rect = state.viewport && state.viewport.getBoundingClientRect
      ? state.viewport.getBoundingClientRect()
      : { left: 0, top: 0, width: 900, height: 600 };
    withCameraAnimation(state, function () {
      zoomAtPoint(state, rect.left + rect.width / 2, rect.top + rect.height / 2, 1 / 1.2);
    });
  }

  /**
   * Compute chrome-aware viewport insets so Fit frames content inside the
   * open area left free by the floating Studio HUD (inspector rail, dock).
   */
  function getFitInsets(state) {
    var uniform = { top: FIT_PADDING, right: FIT_PADDING, bottom: FIT_PADDING, left: FIT_PADDING };
    if (typeof window === 'undefined' || !state || !state.rootEl || !state.viewport) return uniform;
    if (typeof state.viewport.getBoundingClientRect !== 'function') return uniform;
    var vp = state.viewport.getBoundingClientRect();
    if (!(vp.width > 0 && vp.height > 0)) return uniform;
    var gap = 18;
    var out = { top: gap + 6, right: gap + 6, bottom: gap + 6, left: gap + 6 };

    function visibleRect(sel) {
      var el = state.rootEl.querySelector ? state.rootEl.querySelector(sel) : null;
      if (!el || typeof el.getBoundingClientRect !== 'function') return null;
      try {
        var cs = window.getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden' || cs.opacity === '0') return null;
      } catch (_) {}
      var r = el.getBoundingClientRect();
      return (r.width > 0 && r.height > 0) ? r : null;
    }

    var rail = visibleRect('.canvas-inspector-rail');
    var dock = visibleRect('.canvas-floating-dock');
    var proto = visibleRect('.spatial-proto-proposal-banner');
    var nudges = visibleRect('.spatial-nudges-bar');
    if (rail) out.left = Math.max(out.left, Math.round(rail.right - vp.left + gap));
    if (dock) out.bottom = Math.max(out.bottom, Math.round(vp.bottom - dock.top + gap));
    if (proto) out.top = Math.max(out.top, Math.round(proto.bottom - vp.top + gap));
    if (nudges) out.top = Math.max(out.top, Math.round(nudges.bottom - vp.top + gap));
    if (out.left + out.right > vp.width * 0.5) { out.left = gap; out.right = gap; }
    if (out.top + out.bottom > vp.height * 0.5) { out.top = gap; out.bottom = gap; }
    return out;
  }

  /**
   * True Zoom-to-Fit: computes exact bounding box of all nodes (accounting for
   * actual widths/heights and negative coordinates) and frames them with padding.
   * Falls back to scale=1, translate=(0,0) when the canvas is empty.
   */
  function fitView(state) {
    withCameraAnimation(state, function () { fitViewNow(state); });
  }

  function fitViewNow(state) {
    var hasNodes = state.nodes && state.nodes.length > 0;
    var hasFrames = state.frames && state.frames.length > 0;
    if (!hasNodes && !hasFrames) {
      state.scale = 1;
      state.translateX = 0;
      state.translateY = 0;
      applyTransform(state);
      updateZoomLabel(state);
      return;
    }

    var minX = Infinity;
    var minY = Infinity;
    var maxX = -Infinity;
    var maxY = -Infinity;

    for (var i = 0; i < (state.nodes || []).length; i++) {
      var n = state.nodes[i];
      var el = (state.nodeElements && state.nodeElements.get(n.id))
        || (state.embedElements && state.embedElements.get(n.id));
      var w = n.width !== undefined ? n.width : (el && el.offsetWidth ? el.offsetWidth : DEFAULT_NODE_WIDTH);
      var h = n.height !== undefined ? n.height : (el && el.offsetHeight ? el.offsetHeight : DEFAULT_NODE_HEIGHT);
      if (n.x < minX) minX = n.x;
      if (n.y < minY) minY = n.y;
      if (n.x + w > maxX) maxX = n.x + w;
      if (n.y + h > maxY) maxY = n.y + h;
    }

    for (var fi = 0; fi < (state.frames || []).length; fi++) {
      var f = state.frames[fi];
      var fw = f.width || 420;
      var fh = f.height || 300;
      if (f.x < minX) minX = f.x;
      if (f.y < minY) minY = f.y;
      if (f.x + fw > maxX) maxX = f.x + fw;
      if (f.y + fh > maxY) maxY = f.y + fh;
    }

    var rect = state.viewport && state.viewport.getBoundingClientRect
      ? state.viewport.getBoundingClientRect()
      : { width: 900, height: 600 };
    var vw = rect.width > 0 ? rect.width : 900;
    var vh = rect.height > 0 ? rect.height : 600;

    var contentW = Math.max(maxX - minX, 1);
    var contentH = Math.max(maxY - minY, 1);
    var insets = getFitInsets(state);
    var availW = Math.max(vw - insets.left - insets.right, 100);
    var availH = Math.max(vh - insets.top - insets.bottom, 100);

    var rawScale = Math.min(availW / contentW, availH / contentH);
    state.scale = Math.max(state.minScale, Math.min(FIT_MAX_SCALE, rawScale));

    var cx = (minX + maxX) / 2;
    var cy = (minY + maxY) / 2;
    state.translateX = Math.round(insets.left + availW / 2 - cx * state.scale);
    state.translateY = Math.round(insets.top + availH / 2 - cy * state.scale);

    applyTransform(state);
    updateZoomLabel(state);
  }

  var api = {
    DEFAULT_NODE_WIDTH: DEFAULT_NODE_WIDTH,
    DEFAULT_NODE_HEIGHT: DEFAULT_NODE_HEIGHT,
    FIT_PADDING: FIT_PADDING,
    FIT_MAX_SCALE: FIT_MAX_SCALE,
    LOD_TIER_SCALES: LOD_TIER_SCALES,
    updateLodAndMinimap: updateLodAndMinimap,
    applyTransform: applyTransform,
    updateZoomLabel: updateZoomLabel,
    screenToWorld: screenToWorld,
    panBy: panBy,
    panToWorld: panToWorld,
    setZoomScale: setZoomScale,
    zoomToTier: zoomToTier,
    zoomAtPoint: zoomAtPoint,
    zoomIn: zoomIn,
    zoomOut: zoomOut,
    fitView: fitView,
    resetView: fitView,
    fitViewNow: fitViewNow,
    withCameraAnimation: withCameraAnimation,
    zoomToNodes: function (state, nodeIds) {
      if (!state || !Array.isArray(nodeIds) || nodeIds.length === 0) return;
      withCameraAnimation(state, function () { api.zoomToNodesNow(state, nodeIds); });
    },
    zoomToNodesNow: function (state, nodeIds) {
      if (!state || !Array.isArray(nodeIds) || nodeIds.length === 0) return;
      var idSet = new Set(nodeIds);
      var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (var i = 0; i < (state.nodes || []).length; i++) {
        var n = state.nodes[i];
        if (!n || !idSet.has(n.id)) continue;
        var el = (state.nodeElements && state.nodeElements.get(n.id)) || (state.embedElements && state.embedElements.get(n.id));
        var w = n.width !== undefined ? n.width : (el && el.offsetWidth ? el.offsetWidth : DEFAULT_NODE_WIDTH);
        var h = n.height !== undefined ? n.height : (el && el.offsetHeight ? el.offsetHeight : DEFAULT_NODE_HEIGHT);
        if (n.x < minX) minX = n.x;
        if (n.y < minY) minY = n.y;
        if (n.x + w > maxX) maxX = n.x + w;
        if (n.y + h > maxY) maxY = n.y + h;
      }
      if (!isFinite(minX)) return;
      var rect = state.viewport && state.viewport.getBoundingClientRect ? state.viewport.getBoundingClientRect() : { width: 900, height: 600 };
      var vw = rect.width > 0 ? rect.width : 900;
      var vh = rect.height > 0 ? rect.height : 600;
      var cw = Math.max(maxX - minX, 1);
      var ch = Math.max(maxY - minY, 1);
      var insets = getFitInsets(state);
      var availW = Math.max(vw - insets.left - insets.right, 100);
      var availH = Math.max(vh - insets.top - insets.bottom, 100);
      var raw = Math.min(availW / cw, availH / ch);
      state.scale = Math.max(state.minScale, Math.min(FIT_MAX_SCALE, raw));
      state.translateX = Math.round(insets.left + availW / 2 - ((minX + maxX) / 2) * state.scale);
      state.translateY = Math.round(insets.top + availH / 2 - ((minY + maxY) / 2) * state.scale);
      applyTransform(state);
      updateZoomLabel(state);
    },
  };

  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.viewport = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
