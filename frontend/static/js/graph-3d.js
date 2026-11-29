/**
 * SemPKM 3D Graph Visualization
 *
 * Wraps the 3d-force-graph (Three.js / WebGL) library. The data endpoint
 * returns the same {nodes, edges, type_colors} shape that the 2D Cytoscape
 * view consumes — this module renames `edges` → `links` before handing off
 * to ForceGraph3D. RDF label precedence, type colors, and inferred/mirrored
 * edge semantics are resolved server-side in _parse_graph_results().
 *
 * The bundled 3d-force-graph + three-spritetext + Three.js vendor chunk
 * (`vendor-graph-3d.js`) is loaded lazily on demand via
 * `window.SemPKM.lazyLoad.ensureGraph3D()` — it is NOT loaded on initial
 * workspace boot, so users who never open a 3D view pay no cost.
 */

(function () {
  'use strict';

  window.SemPKM = window.SemPKM || {};

  var currentLayoutName = 'd3-force-3d';
  var _typeColors = {};
  var _allNodes = [];
  var _allLinks = [];
  var _isDark = false;

  // --- Deterministic fallback color for types without a declared nodeColor ---

  var _FALLBACK_PALETTE = [
    '#4e79a7', '#f28e2c', '#e15759', '#76b7b2', '#59a14f',
    '#edc949', '#af7aa1', '#ff9da7', '#9c755f', '#bab0ab'
  ];

  function _colorForType(typeIri) {
    if (!typeIri) return _FALLBACK_PALETTE[0];
    var h = 0;
    for (var i = 0; i < typeIri.length; i++) {
      h = ((h << 5) - h) + typeIri.charCodeAt(i);
      h |= 0;
    }
    return _FALLBACK_PALETTE[Math.abs(h) % _FALLBACK_PALETTE.length];
  }

  function _nodeColor(node) {
    var t = node.type || (node.types && node.types[0]) || '';
    return _typeColors[t] || _colorForType(t);
  }

  // --- Graph Initialization ---

  function initGraph3D(containerId, specIri, typeColors, availableLayouts, customDataUrl) {
    var container = document.getElementById(containerId);
    if (!container) {
      console.error('[graph-3d] container not found:', containerId);
      return;
    }

    if (typeof window.ForceGraph3D !== 'function') {
      if (window.SemPKM && window.SemPKM.lazyLoad && typeof window.SemPKM.lazyLoad.ensureGraph3D === 'function') {
        container.innerHTML = '<div class="graph-loading">Loading 3D graph renderer...</div>';
        return window.SemPKM.lazyLoad.ensureGraph3D().then(function () {
          return initGraph3D(containerId, specIri, typeColors, availableLayouts, customDataUrl);
        }).catch(function (err) {
          console.error('[graph-3d] failed to lazy-load vendor-graph-3d:', err);
          container.innerHTML = '<div class="graph-loading">3D graph library failed to load.</div>';
        });
      }
      console.error('[graph-3d] ForceGraph3D global missing — vendor-graph-3d bundle not loaded');
      container.innerHTML = '<div class="graph-loading">3D graph library failed to load.</div>';
      return;
    }

    _typeColors = typeColors || {};

    container.innerHTML = '<div class="graph-loading">Loading 3D graph data...</div>';

    var dataUrl = customDataUrl || ('/browser/views/graph-3d/' + specIri + '/data');
    return fetch(dataUrl, { credentials: 'include' })
      .then(function (resp) {
        if (!resp.ok) throw new Error('HTTP ' + resp.status);
        return resp.json();
      })
      .then(function (data) {
        container.innerHTML = '';
        _renderGraph3D(container, data);
      })
      .catch(function (err) {
        console.error('[graph-3d] failed to load graph data:', err);
        container.innerHTML = '<div class="graph-loading">Failed to load 3D graph data.</div>';
      });
  }

  function _renderGraph3D(container, data) {
    if (!data.nodes || data.nodes.length === 0) {
      container.innerHTML = '<div class="graph-loading">No data to display.</div>';
      return;
    }

    // Merge server-provided type_colors with any caller-provided ones
    _typeColors = Object.assign({}, _typeColors, data.type_colors || {});

    // 3d-force-graph expects {nodes, links} — our server returns {nodes, edges}
    _allNodes = data.nodes.slice();
    _allLinks = (data.edges || []).map(function (e) {
      return {
        source: e.source,
        target: e.target,
        predicate: e.predicate,
        predicate_label: e.predicate_label || '',
        inferred: !!e.inferred,
        mirrored: !!e.mirrored
      };
    });

    _isDark = document.documentElement.getAttribute('data-theme') === 'dark';
    var bgColor = _isDark ? '#1e2127' : '#f5f5f5';

    // Support both v1.79+ class constructor (`new ForceGraph3D(container)`) and
    // older factory form (`ForceGraph3D()(container)`).
    var fg;
    try {
      fg = new window.ForceGraph3D(container);
    } catch (e) {
      try {
        fg = window.ForceGraph3D()(container);
      } catch (e2) {
        console.error('[graph-3d] failed to instantiate ForceGraph3D:', e, e2);
        container.innerHTML = '<div class="graph-loading">Could not initialize 3D renderer.</div>';
        return;
      }
    }

    if (container.clientWidth > 0 && container.clientHeight > 0) {
      fg.width(container.clientWidth).height(container.clientHeight);
    }

    fg
      .graphData({ nodes: _allNodes, links: _allLinks })
      .backgroundColor(bgColor)
      .nodeId('id')
      .nodeLabel(function (n) {
        // Hover tooltip — HTML allowed
        var label = n.label || n.id;
        var typeLabel = n.type_label || n.type || '';
        return '<div style="padding:4px 8px;font-family:sans-serif;font-size:12px;">'
          + '<strong>' + _escape(label) + '</strong>'
          + (typeLabel ? '<br/><span style="opacity:.7">' + _escape(typeLabel) + '</span>' : '')
          + '</div>';
      })
      .nodeColor(_nodeColor)
      .nodeOpacity(0.92)
      .nodeRelSize(5)
      .nodeThreeObjectExtend(true)
      .nodeThreeObject(function (n) {
        // Persistent in-scene text label via three-spritetext (bundled with vendor-graph-3d)
        if (typeof window.SpriteText === 'undefined') return null;
        var sprite = new window.SpriteText(n.label || n.id);
        sprite.color = _isDark ? '#e6e6e6' : '#222';
        sprite.textHeight = 3;
        sprite.position.y = 7;
        return sprite;
      })
      .linkColor(function (l) {
        if (l.mirrored) return _isDark ? '#56b6c2' : '#2a9d8f';
        if (l.inferred) return _isDark ? '#7d8799' : '#aaa';
        return _isDark ? '#4a4f57' : '#bbb';
      })
      .linkOpacity(0.55)
      .linkWidth(function (l) { return l.mirrored ? 1.5 : 1.0; })
      .linkDirectionalArrowLength(3)
      .linkDirectionalArrowRelPos(1)
      .linkDirectionalParticles(function (l) { return l.mirrored ? 2 : 0; })
      .linkDirectionalParticleSpeed(0.004)
      .onNodeClick(function (n) {
        if (window.SemPKM && typeof window.SemPKM.loadRightPane === 'function') {
          window.SemPKM.loadRightPane(n.id);
        }
      })
      .onNodeRightClick(function (n) {
        _expandNode3D(n.id);
      });

    _applyLayoutPhysics(fg, currentLayoutName);

    window.SemPKM._sempkmGraph3D = fg;
    window._sempkmGraph3D = fg;
    window._sempkmTypeColors3D = _typeColors;

    // Resize observer so the canvas follows its container
    if (typeof ResizeObserver !== 'undefined') {
      var ro = new ResizeObserver(function () {
        if (container.clientWidth > 0 && container.clientHeight > 0) {
          fg.width(container.clientWidth).height(container.clientHeight);
        }
      });
      ro.observe(container);
      fg._sempkmResizeObserver = ro;
    }

    var registerCleanupFn = (window.SemPKM && window.SemPKM.registerCleanup) || window.registerCleanup;
    if (typeof registerCleanupFn === 'function' && container.id) {
      registerCleanupFn(container.id, function () {
        if (fg._sempkmResizeObserver) fg._sempkmResizeObserver.disconnect();
        if (window.SemPKM && window.SemPKM._sempkmGraph3D === fg) window.SemPKM._sempkmGraph3D = null;
        if (window._sempkmGraph3D === fg) window._sempkmGraph3D = null;
        try { fg._destructor && fg._destructor(); } catch (e) { /* noop */ }
      });
    }
  }

  function _expandNode3D(nodeIri) {
    var fg = (window.SemPKM && window.SemPKM._sempkmGraph3D) || window._sempkmGraph3D;
    if (!fg) return;
    fetch('/browser/views/graph/expand/' + encodeURIComponent(nodeIri), { credentials: 'include' })
      .then(function (r) { return r.json(); })
      .then(function (data) {
        if (!data || !data.nodes) return;
        var known = {};
        _allNodes.forEach(function (n) { known[n.id] = true; });
        data.nodes.forEach(function (n) {
          if (!known[n.id]) {
            _allNodes.push(n);
            known[n.id] = true;
          }
        });
        (data.edges || []).forEach(function (e) {
          _allLinks.push({
            source: e.source,
            target: e.target,
            predicate: e.predicate,
            predicate_label: e.predicate_label || '',
            inferred: !!e.inferred,
            mirrored: !!e.mirrored
          });
        });
        _typeColors = Object.assign({}, _typeColors, data.type_colors || {});
        fg.graphData({ nodes: _allNodes, links: _allLinks });
      })
      .catch(function (err) {
        console.warn('[graph-3d] expand failed:', err);
      });
  }

  // --- Layout / Physics Switching ---

  function _applyLayoutPhysics(fg, layoutName) {
    // 3d-force-graph supports two built-in engines: d3 (default) and ngraph.
    // The library doesn't allow engine swap after instantiation, so "ngraph"
    // tunes d3 forces to produce a tighter, less spread layout instead of a
    // full engine swap.
    if (layoutName === 'ngraph') {
      if (fg.d3Force) {
        if (fg.d3Force('charge')) fg.d3Force('charge').strength(-40);
        if (fg.d3Force('link')) fg.d3Force('link').distance(30);
      }
    } else {
      if (fg.d3Force) {
        if (fg.d3Force('charge')) fg.d3Force('charge').strength(-90);
        if (fg.d3Force('link')) fg.d3Force('link').distance(60);
      }
    }
    if (fg.d3ReheatSimulation) fg.d3ReheatSimulation();
  }

  function changeLayout3D(layoutName) {
    var fg = (window.SemPKM && window.SemPKM._sempkmGraph3D) || window._sempkmGraph3D;
    if (!fg) return;
    currentLayoutName = layoutName;
    _applyLayoutPhysics(fg, layoutName);
  }

  // --- Client-side Filter ---

  function filterGraph3D(text) {
    var fg = (window.SemPKM && window.SemPKM._sempkmGraph3D) || window._sempkmGraph3D;
    if (!fg) return;
    var q = (text || '').trim().toLowerCase();

    if (!q) {
      fg.nodeVisibility(function () { return true; });
      fg.linkVisibility(function () { return true; });
      return;
    }

    var matching = {};
    _allNodes.forEach(function (n) {
      var label = (n.label || n.id || '').toLowerCase();
      if (label.indexOf(q) >= 0) matching[n.id] = true;
    });

    fg.nodeVisibility(function (n) { return !!matching[n.id]; });
    fg.linkVisibility(function (l) {
      var src = (typeof l.source === 'object') ? l.source.id : l.source;
      var tgt = (typeof l.target === 'object') ? l.target.id : l.target;
      return !!matching[src] && !!matching[tgt];
    });
  }

  // --- Theme Switching ---

  function switchGraph3DTheme(isDark) {
    _isDark = !!isDark;
    var fg = (window.SemPKM && window.SemPKM._sempkmGraph3D) || window._sempkmGraph3D;
    if (!fg) return;
    fg.backgroundColor(_isDark ? '#1e2127' : '#f5f5f5');
    // Re-evaluate link colors and sprite label colors with updated _isDark
    fg.linkColor(fg.linkColor());
    if (typeof fg.nodeThreeObject === 'function') {
      fg.nodeThreeObject(fg.nodeThreeObject());
    }
  }

  document.addEventListener('sempkm:theme-changed', function (e) {
    switchGraph3DTheme(e.detail && e.detail.theme === 'dark');
  });

  // --- Utilities ---

  function _escape(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  // --- Export on SemPKM namespace + window aliases ---
  window.SemPKM.initGraph3D = initGraph3D;
  window.SemPKM.changeLayout3D = changeLayout3D;
  window.SemPKM.filterGraph3D = filterGraph3D;
  window.SemPKM.switchGraph3DTheme = switchGraph3DTheme;

  window.initGraph3D = initGraph3D;
  window.changeLayout3D = changeLayout3D;
  window.filterGraph3D = filterGraph3D;
  window.switchGraph3DTheme = switchGraph3DTheme;
})();
