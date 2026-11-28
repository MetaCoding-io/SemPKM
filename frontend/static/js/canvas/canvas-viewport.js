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

  function applyTransform(state) {
    var t = 'translate(' + state.translateX + 'px, ' + state.translateY + 'px) scale(' + state.scale + ')';
    if (state.layer) state.layer.style.transform = t;
    if (state.embedLayer) state.embedLayer.style.transform = t;
    if (state.svgWorldG) {
      state.svgWorldG.setAttribute(
        'transform',
        'translate(' + state.translateX + ' ' + state.translateY + ') scale(' + state.scale + ')'
      );
    }
    // Sync subtle dot/grid background with pan/zoom for tactile spatial continuity
    if (state.viewport && state.viewport.style) {
      var gridPx = Math.max(8, 24 * state.scale);
      state.viewport.style.backgroundSize = gridPx + 'px ' + gridPx + 'px';
      state.viewport.style.backgroundPosition = state.translateX + 'px ' + state.translateY + 'px';
    }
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
    zoomAtPoint(state, rect.left + rect.width / 2, rect.top + rect.height / 2, 1.15);
  }

  function zoomOut(state) {
    var rect = state.viewport && state.viewport.getBoundingClientRect
      ? state.viewport.getBoundingClientRect()
      : { left: 0, top: 0, width: 900, height: 600 };
    zoomAtPoint(state, rect.left + rect.width / 2, rect.top + rect.height / 2, 0.87);
  }

  /**
   * True Zoom-to-Fit: computes exact bounding box of all nodes (accounting for
   * actual widths/heights and negative coordinates) and frames them with padding.
   * Falls back to scale=1, translate=(0,0) when the canvas is empty.
   */
  function fitView(state) {
    if (!state.nodes || state.nodes.length === 0) {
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

    for (var i = 0; i < state.nodes.length; i++) {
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

    var rect = state.viewport && state.viewport.getBoundingClientRect
      ? state.viewport.getBoundingClientRect()
      : { width: 900, height: 600 };
    var vw = rect.width > 0 ? rect.width : 900;
    var vh = rect.height > 0 ? rect.height : 600;

    var contentW = Math.max(maxX - minX, 1);
    var contentH = Math.max(maxY - minY, 1);
    var availW = Math.max(vw - FIT_PADDING * 2, 100);
    var availH = Math.max(vh - FIT_PADDING * 2, 100);

    var rawScale = Math.min(availW / contentW, availH / contentH);
    state.scale = Math.max(state.minScale, Math.min(FIT_MAX_SCALE, rawScale));

    var cx = (minX + maxX) / 2;
    var cy = (minY + maxY) / 2;
    state.translateX = Math.round(vw / 2 - cx * state.scale);
    state.translateY = Math.round(vh / 2 - cy * state.scale);

    applyTransform(state);
    updateZoomLabel(state);
  }

  var api = {
    DEFAULT_NODE_WIDTH: DEFAULT_NODE_WIDTH,
    DEFAULT_NODE_HEIGHT: DEFAULT_NODE_HEIGHT,
    FIT_PADDING: FIT_PADDING,
    FIT_MAX_SCALE: FIT_MAX_SCALE,
    applyTransform: applyTransform,
    updateZoomLabel: updateZoomLabel,
    screenToWorld: screenToWorld,
    zoomAtPoint: zoomAtPoint,
    zoomIn: zoomIn,
    zoomOut: zoomOut,
    fitView: fitView,
    resetView: fitView,
  };

  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.viewport = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
