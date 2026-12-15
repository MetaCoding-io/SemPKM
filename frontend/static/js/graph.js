/**
 * SemPKM Graph Visualization
 *
 * Cytoscape.js initialization, semantic styling, interaction handlers,
 * and layout registry with registerLayout() for model-contributed layouts.
 */

(function () {
  'use strict';

  // --- Layout Registry ---
  var LAYOUT_REGISTRY = {
    'fcose': { name: 'fcose', animate: true, animationDuration: 500, quality: 'default', idealEdgeLength: 120, nodeRepulsion: 7500 },
    'dagre': { name: 'dagre', animate: true, animationDuration: 500, rankDir: 'TB' },
    'concentric': { name: 'concentric', animate: true, animationDuration: 500 },
    'argument': { name: 'argument', animate: true, animationDuration: 450 }
  };

  var _RESEARCH_NS = 'urn:sempkm:model:research:';
  var currentLayoutName = 'fcose';

  // --- Research / Argument Helpers ---

  function _localName(iri) {
    if (!iri) return '';
    var colon = iri.lastIndexOf(':');
    var slash = iri.lastIndexOf('/');
    var hash = iri.lastIndexOf('#');
    var idx = Math.max(colon, slash, hash);
    return idx >= 0 ? iri.substring(idx + 1).toLowerCase() : iri.toLowerCase();
  }

  function _classifyResearchEdge(predicate) {
    if (!predicate) return '';
    var local = _localName(predicate);
    if (local === 'supports' || local === 'supportedby' || local === 'corroborates') {
      return 'support';
    }
    if (local === 'refutes' || local === 'refutedby' || local === 'contradicts') {
      return 'refute';
    }
    if (local === 'extractedfrom' || local === 'hasclaim' || local === 'frompaper' ||
        local === 'dependson' || local === 'addresses' || local === 'hasargument' ||
        local === 'usesclaim' || local === 'usesevidence' || local === 'cites' || local === 'citedby') {
      return 'hierarchy';
    }
    return '';
  }

  function _edgeClassesForData(edge) {
    var classes = [];
    if (edge.mirrored) {
      classes.push('mirrored-edge');
    } else if (edge.inferred) {
      classes.push('inferred-edge');
    }
    var stance = _classifyResearchEdge(edge.predicate);
    if (stance === 'support') {
      classes.push('support-edge');
    } else if (stance === 'refute') {
      classes.push('refute-edge');
    } else if (stance === 'hierarchy') {
      classes.push('argument-hierarchy-edge');
    }
    return classes.join(' ');
  }

  function _annotateEvidenceStances(cy) {
    if (!cy) return;
    cy.nodes().forEach(function (node) {
      node.removeClass('evidence-support evidence-refute evidence-mixed');
      var type = node.data('type') || '';
      var isEvidence = _localName(type) === 'evidence';
      var connected = node.connectedEdges();
      var supportCount = 0;
      var refuteCount = 0;
      connected.forEach(function (edge) {
        if (edge.hasClass('support-edge')) supportCount++;
        if (edge.hasClass('refute-edge')) refuteCount++;
      });
      if (!isEvidence && supportCount === 0 && refuteCount === 0) return;
      if (supportCount > 0 && refuteCount > 0) {
        node.addClass('evidence-mixed');
        node.data('stance', 'mixed');
      } else if (supportCount > 0) {
        node.addClass('evidence-support');
        node.data('stance', 'support');
      } else if (refuteCount > 0) {
        node.addClass('evidence-refute');
        node.data('stance', 'refute');
      }
    });
  }

  function _hasArgumentStructure(cy) {
    if (!cy) return false;
    var hasResearchType = false;
    cy.nodes().forEach(function (n) {
      var t = n.data('type') || '';
      if (t.indexOf(_RESEARCH_NS) === 0) {
        var ln = _localName(t);
        if (ln === 'paper' || ln === 'claim' || ln === 'evidence' || ln === 'argument' || ln === 'researchquestion') {
          hasResearchType = true;
        }
      }
    });
    if (hasResearchType) return true;
    var hasStanceEdge = false;
    cy.edges().forEach(function (e) {
      var pred = e.data('fullPredicate') || e.data('predicate') || '';
      if (pred.indexOf(_RESEARCH_NS) === 0 && _classifyResearchEdge(pred) !== '') {
        hasStanceEdge = true;
      }
    });
    return hasStanceEdge;
  }

  function _fitGraphNicely(cy) {
    if (!cy || cy.destroyed()) return;
    var visible = cy.elements(':visible');
    if (visible.length === 0) return;
    cy.fit(visible, 36);
    if (cy.zoom() > 1.5) {
      cy.zoom(1.5);
      cy.center(visible);
    }
  }

  // --- Icon Mode State ---
  var _currentIconMode = false;  // true when icon mode is active

  function registerLayout(name, configObj) {
    LAYOUT_REGISTRY[name] = configObj;
  }

  // --- Lucide SVG Data URI Helper (memoized) ---

  var _svgUriCache = {};

  /**
   * Convert a kebab-case Lucide icon name to an SVG data URI string.
   * Uses the global lucide UMD bundle. Returns null if icon not found.
   * Results are cached per (iconName, strokeColor) pair.
   *
   * @param {string} iconName - kebab-case icon name, e.g. 'file-text'
   * @param {string} [strokeColor='#333'] - stroke color for the SVG
   * @returns {string|null} data URI or null
   */
  function _lucideSvgDataUri(iconName, strokeColor) {
    if (!iconName) return null;
    strokeColor = strokeColor || '#333';
    var cacheKey = iconName + ':' + strokeColor;
    if (_svgUriCache[cacheKey] !== undefined) return _svgUriCache[cacheKey];

    if (typeof lucide === 'undefined' || !lucide.icons) {
      console.warn('[graph] lucide UMD not loaded, cannot create icon SVG for:', iconName);
      _svgUriCache[cacheKey] = null;
      return null;
    }

    // Convert kebab-case to PascalCase: 'file-text' -> 'FileText'
    var pascalName = iconName.replace(/(^|-)([a-z])/g, function (_m, _sep, ch) {
      return ch.toUpperCase();
    });

    var iconDef = lucide.icons[pascalName];
    if (!iconDef) {
      console.warn('[graph] Lucide icon not found:', iconName, '(tried:', pascalName, ')');
      _svgUriCache[cacheKey] = null;
      return null;
    }

    try {
      var el = lucide.createElement(iconDef, {
        width: 24,
        height: 24,
        stroke: strokeColor,
        'stroke-width': 2
      });
      var svgHtml = el.outerHTML;
      var dataUri = 'data:image/svg+xml;utf8,' + encodeURIComponent(svgHtml);
      _svgUriCache[cacheKey] = dataUri;
      return dataUri;
    } catch (e) {
      console.error('[graph] Failed to create Lucide SVG for:', iconName, e);
      _svgUriCache[cacheKey] = null;
      return null;
    }
  }

  // --- Semantic Style Builder ---

  function _cssToken(name, fallback) {
    try {
      var val = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
      return val || fallback;
    } catch (_) {
      return fallback;
    }
  }

  function buildSemanticStyle(typeColors, isDark, iconMode) {
    isDark = isDark || false;
    iconMode = iconMode || false;

    var nodeColor = _cssToken('--color-text', isDark ? '#abb2bf' : '#333');
    var nodeBg = _cssToken('--color-text-muted', isDark ? '#5c6370' : '#bab0ab');
    var nodeBorder = _cssToken('--color-border', isDark ? '#3e4452' : '#999');
    var edgeLineColor = _cssToken('--color-border-strong', isDark ? '#4b5563' : '#94a3b8');
    var edgeLabelColor = _cssToken('--color-text', isDark ? '#e5e7eb' : '#334155');
    var edgeTextBg = _cssToken('--color-bg', isDark ? '#1e2127' : '#ffffff');
    var selectedBorder = _cssToken('--color-accent', isDark ? '#56b6c2' : '#0f766e');

    // Merge Explorer / graph icon colors so Cytoscape nodes match Explorer sidebar icons
    var resolvedColors = Object.assign({}, typeColors || {});
    if (window.SemPKM._sempkmIcons) {
      var iconMaps = [window.SemPKM._sempkmIcons.tree, window.SemPKM._sempkmIcons.graph];
      for (var mIdx = 0; mIdx < iconMaps.length; mIdx++) {
        var iconMap = iconMaps[mIdx];
        if (!iconMap) continue;
        var mapKeys = Object.keys(iconMap);
        for (var mk = 0; mk < mapKeys.length; mk++) {
          var mapIri = mapKeys[mk];
          var mapEntry = iconMap[mapIri];
          if (mapEntry && mapEntry.color && mapEntry.color.indexOf('var(') !== 0) {
            resolvedColors[mapIri] = mapEntry.color;
          }
        }
      }
    }

    var styles = [
      // Default node style: readable side labels with crisp text halo
      {
        selector: 'node',
        style: {
          'label': 'data(label)',
          'text-valign': 'center',
          'text-halign': 'right',
          'text-margin-x': 7,
          'font-size': '11px',
          'text-max-width': '130px',
          'text-wrap': 'ellipsis',
          'width': 28,
          'height': 28,
          'background-color': nodeBg,
          'background-image': 'none',
          'border-width': 1.5,
          'border-color': nodeBorder,
          'shape': 'ellipse',
          'color': nodeColor,
          'text-outline-color': edgeTextBg,
          'text-outline-width': 3,
          'text-background-color': edgeTextBg,
          'text-background-opacity': 0.72,
          'text-background-padding': '2px',
          'text-background-shape': 'roundrectangle'
        }
      },
      // Default edge style: hide labels at rest to eliminate rotated overlap clutter
      {
        selector: 'edge',
        style: {
          'curve-style': 'bezier',
          'target-arrow-shape': 'triangle',
          'target-arrow-color': edgeLineColor,
          'line-color': edgeLineColor,
          'width': 1.5,
          'label': '',
          'font-size': '10px',
          'text-rotation': 'none',
          'color': edgeLabelColor,
          'text-outline-color': edgeTextBg,
          'text-outline-width': 2,
          'text-background-color': edgeTextBg,
          'text-background-opacity': 0.9,
          'text-background-padding': '2px',
          'text-background-shape': 'roundrectangle'
        }
      },
      // Inferred edge style (dashed line to distinguish from user-created)
      {
        selector: 'edge.inferred-edge',
        style: {
          'line-style': 'dashed',
          'line-dash-pattern': [6, 3],
          'line-color': isDark ? '#5a6070' : '#aab',
          'target-arrow-color': isDark ? '#5a6070' : '#aab',
          'width': 1.2
        }
      },
      // Mirrored edge style (dotted teal line for federated/mirrored triples)
      {
        selector: 'edge.mirrored-edge',
        style: {
          'line-style': 'dashed',
          'line-dash-pattern': [2, 4],
          'line-color': isDark ? '#5eead4' : '#14b8a6',
          'target-arrow-color': isDark ? '#5eead4' : '#14b8a6',
          'width': 1.2
        }
      },
      // Research Argument: Support edges (solid emerald)
      {
        selector: 'edge.support-edge',
        style: {
          'line-color': isDark ? '#34d399' : '#10b981',
          'target-arrow-color': isDark ? '#34d399' : '#10b981',
          'line-style': 'solid',
          'width': 2.2
        }
      },
      // Research Argument: Refute / Contradict edges (dashed crimson)
      {
        selector: 'edge.refute-edge',
        style: {
          'line-color': isDark ? '#f87171' : '#ef4444',
          'target-arrow-color': isDark ? '#f87171' : '#ef4444',
          'line-style': 'dashed',
          'line-dash-pattern': [6, 3],
          'width': 2.2
        }
      },
      // Hide edge labels at low zoom levels unless hovered/selected
      {
        selector: 'edge.zoom-low',
        style: {
          'label': ''
        }
      },
      // Reveal edge label cleanly when hovered, selected, or incident to an active node
      {
        selector: 'edge.hovered, edge:selected, edge.edge-active',
        style: {
          'label': 'data(label)',
          'width': 2.4,
          'z-index': 15
        }
      },
      // Selected node
      {
        selector: 'node:selected',
        style: {
          'border-width': 3,
          'border-color': selectedBorder
        }
      },
      // Hovered node (via mouseover class)
      {
        selector: 'node.hovered',
        style: {
          'width': 34,
          'height': 34
        }
      },
      // Filtered-out elements (hidden by filter)
      {
        selector: '.filtered-out',
        style: {
          'opacity': 0.08,
          'events': 'no'
        }
      }
    ];

    // Per-type node colors (matching Explorer icon colors)
    if (resolvedColors) {
      var types = Object.keys(resolvedColors);
      for (var i = 0; i < types.length; i++) {
        var typeIri = types[i];
        var color = resolvedColors[typeIri];
        styles.push({
          selector: 'node[type = "' + typeIri + '"]',
          style: {
            'background-color': color,
            'border-color': _darkenColor(color, 0.2)
          }
        });
      }
    }

    // Evidence stance rings (applied after per-type colors so stance border takes precedence)
    styles.push(
      {
        selector: 'node.evidence-support',
        style: {
          'border-color': isDark ? '#34d399' : '#10b981',
          'border-width': 2.5
        }
      },
      {
        selector: 'node.evidence-refute',
        style: {
          'border-color': isDark ? '#f87171' : '#ef4444',
          'border-width': 2.5,
          'border-style': 'dashed'
        }
      },
      {
        selector: 'node.evidence-mixed',
        style: {
          'border-color': isDark ? '#fbbf24' : '#f59e0b',
          'border-width': 2.5
        }
      }
    );

    // Per-type node shapes from window._sempkmIcons (fetched from /browser/icons)
    var iconToShape = {
      'file-text': 'rectangle',
      'lightbulb': 'diamond',
      'book-open': 'round-rectangle',
      'tag': 'ellipse',
      'folder-kanban': 'round-rectangle',
      'user': 'ellipse',
      'check-square': 'round-rectangle',
      'calendar': 'round-rectangle',
      'quote': 'diamond',
      'microscope': 'hexagon',
      'help-circle': 'pentagon',
      'scale': 'octagon',
      'flask-conical': 'hexagon'
    };

    if (window.SemPKM._sempkmIcons && window.SemPKM._sempkmIcons.graph) {
      var graphIcons = window.SemPKM._sempkmIcons.graph;
      var typeIris = Object.keys(graphIcons);
      for (var k = 0; k < typeIris.length; k++) {
        var iri = typeIris[k];
        var iconInfo = graphIcons[iri];
        if (iconInfo && iconInfo.icon) {
          if (iconMode) {
            // Icon mode: render high-contrast white Lucide SVG on colored node circles
            var svgUri = _lucideSvgDataUri(iconInfo.icon, '#ffffff');
            if (svgUri) {
              styles.push({
                selector: 'node[type = "' + iri + '"]',
                style: {
                  'shape': 'ellipse',
                  'background-image': svgUri,
                  'background-fit': 'contain',
                  'background-clip': 'none',
                  'background-width': '62%',
                  'background-height': '62%'
                }
              });
            } else {
              // Fallback: still override shape to ellipse for uniformity
              styles.push({
                selector: 'node[type = "' + iri + '"]',
                style: { 'shape': 'ellipse' }
              });
            }
          } else {
            // Shape-only mode: map icon names to distinct Cytoscape shapes
            var shape = iconToShape[iconInfo.icon] || 'ellipse';
            styles.push({
              selector: 'node[type = "' + iri + '"]',
              style: { 'shape': shape }
            });
          }
        }
      }
    }

    // In icon mode, set uniform ellipse shape on all nodes (catch types without icon mapping)
    if (iconMode) {
      styles.push({
        selector: 'node',
        style: { 'shape': 'ellipse' }
      });
    }

    return styles;
  }

  function _darkenColor(hex, amount) {
    // Simple darken: reduce each channel by amount fraction
    hex = hex.replace('#', '');
    var r = parseInt(hex.substring(0, 2), 16);
    var g = parseInt(hex.substring(2, 4), 16);
    var b = parseInt(hex.substring(4, 6), 16);
    r = Math.max(0, Math.floor(r * (1 - amount)));
    g = Math.max(0, Math.floor(g * (1 - amount)));
    b = Math.max(0, Math.floor(b * (1 - amount)));
    return '#' + r.toString(16).padStart(2, '0') +
                 g.toString(16).padStart(2, '0') +
                 b.toString(16).padStart(2, '0');
  }

  // --- Graph Initialization ---

  function initGraph(containerId, specIri, typeColors, availableLayouts, customDataUrl, defaultLayout) {
    var container = document.getElementById(containerId);
    if (!container) {
      console.error('Graph container not found:', containerId);
      return;
    }

    // Register any model-contributed layouts from availableLayouts
    if (availableLayouts && availableLayouts.length > 0) {
      for (var i = 0; i < availableLayouts.length; i++) {
        var layout = availableLayouts[i];
        if (layout.config && Object.keys(layout.config).length > 0) {
          var config = Object.assign({ name: layout.name }, layout.config);
          registerLayout(layout.name, config);
        }
      }
    }

    // Show loading state
    container.innerHTML = '<div class="graph-loading">Loading graph data...</div>';

    // Ensure Cytoscape vendor bundle is loaded in parallel with graph data fetch.
    // This makes SemPKM.initGraph self-sufficient even when invoked synchronously
    // before DOMContentLoaded (e.g. inside ?embed=1 iframes or embedded dashboards).
    var cyReadyPromise;
    if (typeof window.cytoscape === 'function') {
      cyReadyPromise = Promise.resolve(window.cytoscape);
    } else if (
      window.SemPKM &&
      window.SemPKM.lazyLoad &&
      typeof window.SemPKM.lazyLoad.ensureCytoscape === 'function'
    ) {
      cyReadyPromise = window.SemPKM.lazyLoad.ensureCytoscape();
    } else {
      cyReadyPromise = Promise.reject(new Error('Cytoscape.js is not loaded'));
    }

    // Fetch graph data from the JSON endpoint
    var dataUrl = customDataUrl || ('/browser/views/graph/' + specIri + '/data');
    Promise.all([
      cyReadyPromise,
      apiFetch(dataUrl, { silent: true }).then(function (resp) { return resp.json(); })
    ])
      .then(function (results) {
        var data = results[1];
        container.innerHTML = '';  // Clear loading state
        _renderGraph(container, data, typeColors, defaultLayout || 'fcose');
      })
      .catch(function (err) {
        console.error('Failed to load graph data:', err);
        container.innerHTML = '<div class="graph-loading">Failed to load graph data.</div>';
      });
  }

  function _findLayoutPicker(container) {
    if (!container) return null;
    var viewRoot = container.closest('.view-content, .tab-content, .graph-view-container');
    if (viewRoot) {
      var localPicker = viewRoot.querySelector('.layout-picker');
      if (localPicker) return localPicker;
    }
    if (container.parentElement && container.parentElement.parentElement) {
      var siblingPicker = container.parentElement.parentElement.querySelector('.layout-picker');
      if (siblingPicker) return siblingPicker;
    }
    return document.getElementById('layout-picker');
  }

  function _ensureArgumentLayoutOption(container, activate) {
    var picker = _findLayoutPicker(container);
    if (!picker) return;
    var existing = picker.querySelector('option[value="argument"]');
    if (!existing) {
      existing = document.createElement('option');
      existing.value = 'argument';
      existing.textContent = 'Claims / Evidence Hierarchy';
      var divider = null;
      for (var i = 0; i < picker.options.length; i++) {
        if (picker.options[i].disabled) {
          divider = picker.options[i];
          break;
        }
      }
      if (divider) {
        picker.insertBefore(existing, divider);
      } else {
        picker.appendChild(existing);
      }
    }
    if (activate) {
      picker.value = 'argument';
    }
  }

  function _syncArgumentLegend(container, active) {
    if (!container || !container.parentElement) return;
    var wrapper = container.parentElement;
    var legend = wrapper.querySelector('.graph-argument-legend');
    if (!active) {
      if (legend && legend.parentNode) {
        legend.parentNode.removeChild(legend);
      }
      return;
    }
    if (!legend) {
      legend = document.createElement('div');
      legend.className = 'graph-argument-legend';
      legend.setAttribute('data-testid', 'graph-argument-legend');
      legend.innerHTML =
        '<span class="graph-legend-tier">Paper &rarr; Claim &rarr; Evidence</span>' +
        '<span class="graph-legend-item"><span class="graph-legend-swatch graph-legend-swatch--support"></span>Support</span>' +
        '<span class="graph-legend-item"><span class="graph-legend-swatch graph-legend-swatch--refute"></span>Refute</span>' +
        '<span class="graph-legend-item"><span class="graph-legend-swatch graph-legend-swatch--mixed"></span>Mixed</span>';
      wrapper.appendChild(legend);
    }
  }

  function _runArgumentLayout(cy, container, animate) {
    if (!cy || cy.destroyed()) return;
    _annotateEvidenceStances(cy);

    var paperNodes = [];
    var claimNodes = [];
    var evidenceNodes = [];
    var questionNodes = [];
    var argumentNodes = [];
    var otherNodes = [];

    cy.nodes().forEach(function (node) {
      var ln = _localName(node.data('type') || '');
      if (ln === 'researchquestion') {
        questionNodes.push(node);
      } else if (ln === 'argument') {
        argumentNodes.push(node);
      } else if (ln === 'paper') {
        paperNodes.push(node);
      } else if (ln === 'claim') {
        claimNodes.push(node);
      } else if (ln === 'evidence') {
        evidenceNodes.push(node);
      } else {
        otherNodes.push(node);
      }
    });

    function sortByLabel(a, b) {
      var la = (a.data('label') || a.id()).toLowerCase();
      var lb = (b.data('label') || b.id()).toLowerCase();
      return la < lb ? -1 : la > lb ? 1 : 0;
    }

    questionNodes.sort(sortByLabel);
    argumentNodes.sort(sortByLabel);
    paperNodes.sort(sortByLabel);
    otherNodes.sort(sortByLabel);

    var paperRank = {};
    for (var p = 0; p < paperNodes.length; p++) {
      paperRank[paperNodes[p].id()] = p;
    }

    function avgNeighborRank(node, rankMap) {
      var sum = 0;
      var count = 0;
      node.connectedEdges().forEach(function (edge) {
        var other = edge.source().id() === node.id() ? edge.target() : edge.source();
        if (rankMap[other.id()] !== undefined) {
          sum += rankMap[other.id()];
          count++;
        }
      });
      return count > 0 ? sum / count : 999999;
    }

    claimNodes.sort(function (a, b) {
      var ra = avgNeighborRank(a, paperRank);
      var rb = avgNeighborRank(b, paperRank);
      if (ra !== rb) return ra - rb;
      return sortByLabel(a, b);
    });

    var claimRank = {};
    for (var c = 0; c < claimNodes.length; c++) {
      claimRank[claimNodes[c].id()] = c;
    }

    var supportEv = [];
    var mixedEv = [];
    var refuteEv = [];
    for (var e = 0; e < evidenceNodes.length; e++) {
      var ev = evidenceNodes[e];
      if (ev.hasClass('evidence-refute')) {
        refuteEv.push(ev);
      } else if (ev.hasClass('evidence-support')) {
        supportEv.push(ev);
      } else {
        mixedEv.push(ev);
      }
    }
    var sortByClaimThenLabel = function (a, b) {
      var ra = avgNeighborRank(a, claimRank);
      var rb = avgNeighborRank(b, claimRank);
      if (ra !== rb) return ra - rb;
      return sortByLabel(a, b);
    };
    supportEv.sort(sortByClaimThenLabel);
    mixedEv.sort(sortByClaimThenLabel);
    refuteEv.sort(sortByClaimThenLabel);
    var orderedEvidence = supportEv.concat(mixedEv, refuteEv);

    var tiers = [questionNodes, argumentNodes, paperNodes, claimNodes, orderedEvidence, otherNodes].filter(function (arr) {
      return arr.length > 0;
    });

    var tierGapY = 160;
    var nodeGapX = 250;
    var positions = {};

    for (var t = 0; t < tiers.length; t++) {
      var row = tiers[t];
      var totalWidth = (row.length - 1) * nodeGapX;
      var startX = -totalWidth / 2;
      var y = t * tierGapY;
      for (var col = 0; col < row.length; col++) {
        positions[row[col].id()] = {
          x: startX + col * nodeGapX,
          y: y
        };
      }
    }

    _syncArgumentLegend(container, true);
    var layout = cy.layout({
      name: 'preset',
      positions: function (node) {
        return positions[node.id()] || { x: 0, y: 0 };
      },
      fit: false,
      animate: animate !== false,
      animationDuration: 400
    });
    cy.one('layoutstop', function () {
      _fitGraphNicely(cy);
    });
    layout.run();
  }

  function _renderGraph(container, data, initialTypeColors, defaultLayout) {
    if (!data.nodes || data.nodes.length === 0) {
      container.innerHTML = '<div class="graph-loading">No data to display in graph.</div>';
      return;
    }

    // Merge type colors from server data with any initial colors
    var typeColors = Object.assign({}, initialTypeColors || {}, data.type_colors || {});

    // Convert server data to Cytoscape elements
    var elements = [];

    for (var i = 0; i < data.nodes.length; i++) {
      var node = data.nodes[i];
      elements.push({
        group: 'nodes',
        data: {
          id: node.id,
          label: node.label || node.id,
          type: node.type || '',
          typeLabel: node.type_label || '',
          properties: node.properties || {}
        }
      });
    }

    for (var j = 0; j < data.edges.length; j++) {
      var edge = data.edges[j];
      var edgeEl = {
        group: 'edges',
        data: {
          id: edge.source + '-' + edge.predicate + '-' + edge.target,
          source: edge.source,
          target: edge.target,
          label: edge.predicate_label || '',
          fullPredicate: edge.predicate,
          predicate: edge.predicate,
          inferred: edge.inferred || false,
          mirrored: edge.mirrored || false,
          stance: _classifyResearchEdge(edge.predicate)
        }
      };
      var cls = _edgeClassesForData(edge);
      if (cls) {
        edgeEl.classes = cls;
      }
      elements.push(edgeEl);
    }

    // Determine initial layout per-graph (do not leak previous tab's 'argument' layout)
    var hasResearch = (defaultLayout === 'argument') || data.nodes.some(function (n) {
      var t = n.type || '';
      return t.indexOf(_RESEARCH_NS) === 0;
    });
    var layoutName = (defaultLayout === 'argument' || hasResearch) ? 'argument' : (defaultLayout || 'fcose');
    currentLayoutName = layoutName;

    var layoutConfig = layoutName === 'argument'
      ? { name: 'preset', fit: false }
      : (LAYOUT_REGISTRY[layoutName] || { name: layoutName });

    // Read icon mode from localStorage
    var savedIconMode = localStorage.getItem('sempkm_graph_icon_mode');
    _currentIconMode = (savedIconMode === 'icon');

    if (typeof window.cytoscape !== 'function') {
      console.error('[graph] Cytoscape.js is not loaded');
      container.innerHTML = '<div class="graph-loading">Graph engine failed to load.</div>';
      return;
    }

    var cy = window.cytoscape({
      container: container,
      elements: elements,
      style: buildSemanticStyle(typeColors, document.documentElement.getAttribute('data-theme') === 'dark', _currentIconMode),
      layout: layoutConfig,
      minZoom: 0.1,
      maxZoom: 5,
      wheelSensitivity: 0.3
    });

    // Store the cy instance globally
    window.SemPKM._sempkmGraph = cy;
    window.SemPKM._sempkmTypeColors = typeColors;

    // Annotate research evidence stances & apply hierarchy layout when research objects are in view
    _annotateEvidenceStances(cy);
    if (_hasArgumentStructure(cy) || layoutName === 'argument') {
      _ensureArgumentLayoutOption(container, layoutName === 'argument');
    }

    // Update icon toggle button to reflect loaded preference
    _updateIconToggleButton();

    // If icon map hasn't finished loading yet, fetch it on demand and refresh node styles
    if (!window.SemPKM._sempkmIcons || !window.SemPKM._sempkmIcons.graph || Object.keys(window.SemPKM._sempkmIcons.graph).length === 0) {
      _ensureIconsLoaded().then(function (loaded) {
        if (loaded && window.SemPKM._sempkmGraph === cy && !cy.destroyed()) {
          var darkNow = document.documentElement.getAttribute('data-theme') === 'dark';
          cy.style().fromJson(buildSemanticStyle(window.SemPKM._sempkmTypeColors || {}, darkNow, _currentIconMode)).update();
        }
      });
    }

    // Register cleanup for htmx:beforeCleanupElement
    if (typeof window.SemPKM.registerCleanup === 'function' && container.id) {
      window.SemPKM.registerCleanup(container.id, function() {
        if (window.SemPKM._sempkmGraph === cy) {
          window.SemPKM._sempkmGraph = null;
        }
        // Remove body-appended popovers and legend
        if (popover.parentNode) popover.parentNode.removeChild(popover);
        if (edgePopover.parentNode) edgePopover.parentNode.removeChild(edgePopover);
        _syncArgumentLegend(container, false);
        cy.destroy();
      });
    }

    // --- Event Handlers ---

    // Click to select -- load details in right pane
    cy.on('tap', 'node', function (evt) {
      var nodeId = evt.target.id();
      if (typeof window.SemPKM.refreshRightPaneSection === 'function') {
        window.SemPKM.refreshRightPaneSection(nodeId, 'relations');
        window.SemPKM.refreshRightPaneSection(nodeId, 'lint');
      }
    });

    // Double-click to expand neighbors
    cy.on('dbltap', 'node', function (evt) {
      var nodeIri = evt.target.id();
      _expandNode(cy, nodeIri);
    });

    // Hide edge labels below zoom 0.6 to keep zoomed-out graphs legible
    var _syncEdgeZoomLabels = function () {
      var low = cy.zoom() < 0.6;
      cy.edges().toggleClass('zoom-low', low);
    };
    cy.on('zoom', _syncEdgeZoomLabels);

    if (layoutName === 'argument') {
      _runArgumentLayout(cy, container, false);
      _syncEdgeZoomLabels();
    } else {
      _syncArgumentLegend(container, false);
      cy.one('layoutstop', function () {
        _fitGraphNicely(cy);
        _syncEdgeZoomLabels();
      });
    }

    // --- Popover (rich node bubble + simple edge tooltip) ---
    // Appended to document.body so they render above all chrome (dockview tabs, toolbars)
    var popover = document.createElement('div');
    popover.className = 'graph-popover';
    document.body.appendChild(popover);

    var edgePopover = document.createElement('div');
    edgePopover.className = 'graph-popover';
    document.body.appendChild(edgePopover);

    var _hoverTimer = null;
    var _edgeHoverTimer = null;
    var _popoverHovered = false;

    // Keep node popover visible when mouse enters it
    popover.addEventListener('mouseenter', function () {
      _popoverHovered = true;
      if (_hoverTimer) { clearTimeout(_hoverTimer); _hoverTimer = null; }
    });
    popover.addEventListener('mouseleave', function () {
      _popoverHovered = false;
      popover.style.display = 'none';
    });

    // Open button click handler
    popover.addEventListener('click', function (e) {
      var btn = e.target.closest('.graph-popover-open-btn');
      if (!btn) return;
      var iri = btn.getAttribute('data-node-iri');
      var label = btn.getAttribute('data-node-label');
      if (iri && typeof window.SemPKM.openTab === 'function') {
        window.SemPKM.openTab(iri, label || undefined);
      }
      popover.style.display = 'none';
    });

    // Graph node hover tooltip: shows typeLabel + label via .graph-popover-type and
    // .graph-popover-label. Verified against CONTEXT.md requirement (phase 19-02):
    // "Target locations: nav tree item hover + graph node hover".
    // typeLabel is populated from backend node.type_label (view service.py line ~920)
    // which resolves the primary type IRI via LabelService. The if (d.typeLabel) guard
    // conditionally renders the type span — no changes needed to this implementation.
    /**
     * Compute viewport coordinates for a popover from a Cytoscape rendered position.
     * When isometric transform is active, forward-transforms the position through
     * the wrapper's CSS matrix to get the correct screen position.
     *
     * @param {object} cy - Cytoscape instance
     * @param {HTMLElement} container - The #cy-container element
     * @param {{x: number, y: number}} renderedPos - Cytoscape rendered position
     * @returns {{x: number, y: number}} viewport coordinates
     */
    function _popoverViewportCoords(cy, container, renderedPos) {
      if (cy._isometricActive) {
        var wrapper = document.getElementById('cy-wrapper');
        if (wrapper) {
          // Get the wrapper's computed transform matrix
          var wrapperStyle = getComputedStyle(wrapper);
          var containerStyle = getComputedStyle(container);
          var containerMatrix = new DOMMatrix(containerStyle.transform);
          var wrapperRect = wrapper.getBoundingClientRect();

          // The rendered position is relative to the untransformed container.
          // Transform it through the CSS 3D matrix to get screen coordinates.
          // Container center = (clientWidth/2, clientHeight/2)
          var cx = container.clientWidth / 2;
          var cy2 = container.clientHeight / 2;

          // Point relative to container center
          var relX = renderedPos.x - cx;
          var relY = renderedPos.y - cy2;

          // Apply the CSS transform
          var pt = new DOMPoint(relX, relY, 0, 1);
          var transformed = containerMatrix.transformPoint(pt);

          // Map to viewport coordinates using wrapper center
          var wrapperCenterX = wrapperRect.left + wrapperRect.width / 2;
          var wrapperCenterY = wrapperRect.top + wrapperRect.height / 2;

          return {
            x: wrapperCenterX + transformed.x,
            y: wrapperCenterY + transformed.y
          };
        }
      }

      // Non-isometric: standard container-relative positioning
      var cRect = container.getBoundingClientRect();
      return {
        x: cRect.left + renderedPos.x,
        y: cRect.top + renderedPos.y
      };
    }

    function _showNodePopover(nodeEl, evt) {
      var d = nodeEl.data();
      var nodeIri = nodeEl.id();
      var html = '<div class="graph-popover-header">' +
                   '<span class="graph-popover-label">' + _esc(d.label) + '</span>';
      if (d.typeLabel) {
        html += '<span class="graph-popover-type">' + _esc(d.typeLabel) + '</span>';
      }
      html += '</div>';

      var props = d.properties || {};
      var keys = Object.keys(props);
      if (keys.length > 0) {
        html += '<div class="graph-popover-props">';
        for (var i = 0; i < keys.length; i++) {
          var val = String(props[keys[i]]);
          if (val.length > 120) val = val.substring(0, 120) + '...';
          html += '<div class="graph-popover-prop">' +
                    '<span class="graph-popover-prop-name">' + _esc(keys[i]) + '</span>' +
                    '<span class="graph-popover-prop-val">' + _esc(val) + '</span>' +
                  '</div>';
        }
        html += '</div>';
      } else {
        html += '<div class="graph-popover-empty">No additional properties</div>';
      }

      html += '<div class="graph-popover-footer">' +
                '<button class="graph-popover-open-btn" data-node-iri="' + _esc(nodeIri) + '" data-node-label="' + _esc(d.label) + '">Open</button>' +
              '</div>';

      popover.innerHTML = html;
      popover.style.display = 'block';
      _popoverHovered = false;

      // Position near the node using viewport-relative (fixed) coordinates
      var pos = evt.renderedPosition || nodeEl.renderedPosition();
      var coords = _popoverViewportCoords(cy, container, pos);
      var left = coords.x + 16;
      var top = coords.y - 12;

      popover.style.left = left + 'px';
      popover.style.top = top + 'px';

      // Adjust if overflowing viewport edges
      var pRect = popover.getBoundingClientRect();
      if (pRect.right > window.innerWidth - 8) {
        popover.style.left = Math.max(8, coords.x - pRect.width - 12) + 'px';
      }
      if (pRect.bottom > window.innerHeight - 8) {
        popover.style.top = Math.max(8, coords.y - pRect.height + 12) + 'px';
      }
      if (parseFloat(popover.style.left) < 8) popover.style.left = '8px';
      if (parseFloat(popover.style.top) < 8) popover.style.top = '8px';
    }

    function _hidePopover() {
      if (_hoverTimer) { clearTimeout(_hoverTimer); _hoverTimer = null; }
      // Delay hide to allow mouse to enter the popover
      setTimeout(function () {
        if (!_popoverHovered) {
          popover.style.display = 'none';
        }
      }, 100);
    }

    function _showEdgePopover(edgeEl, evt) {
      var d = edgeEl.data();
      var html = '<div class="graph-popover-header">' +
                   '<span class="graph-popover-label">' + _esc(d.label) + '</span>' +
                   '<span class="graph-popover-type">edge</span>' +
                 '</div>';

      // Always show full predicate IRI
      html += '<div class="graph-popover-props">';
      html += '<div class="graph-popover-prop">' +
                '<span class="graph-popover-prop-name">predicate</span>' +
                '<span class="graph-popover-prop-val graph-popover-iri">' + _esc(d.fullPredicate || d.predicate || '') + '</span>' +
              '</div>';

      // Edge properties (for future use)
      var props = d.properties || {};
      var keys = Object.keys(props);
      for (var i = 0; i < keys.length; i++) {
        var val = String(props[keys[i]]);
        if (val.length > 120) val = val.substring(0, 120) + '...';
        html += '<div class="graph-popover-prop">' +
                  '<span class="graph-popover-prop-name">' + _esc(keys[i]) + '</span>' +
                  '<span class="graph-popover-prop-val">' + _esc(val) + '</span>' +
                '</div>';
      }
      html += '</div>';

      edgePopover.innerHTML = html;
      edgePopover.style.display = 'block';

      // Position near the edge midpoint using viewport-relative (fixed) coordinates
      var pos = evt.renderedPosition || edgeEl.renderedMidpoint();
      var coords = _popoverViewportCoords(cy, container, pos);
      var left = coords.x + 16;
      var top = coords.y - 12;

      edgePopover.style.left = left + 'px';
      edgePopover.style.top = top + 'px';

      var pRect = edgePopover.getBoundingClientRect();
      if (pRect.right > window.innerWidth - 8) {
        edgePopover.style.left = Math.max(8, coords.x - pRect.width - 12) + 'px';
      }
      if (pRect.bottom > window.innerHeight - 8) {
        edgePopover.style.top = Math.max(8, coords.y - pRect.height + 12) + 'px';
      }
      if (parseFloat(edgePopover.style.left) < 8) edgePopover.style.left = '8px';
      if (parseFloat(edgePopover.style.top) < 8) edgePopover.style.top = '8px';
    }

    function _hideEdgePopover() {
      if (_edgeHoverTimer) { clearTimeout(_edgeHoverTimer); _edgeHoverTimer = null; }
      edgePopover.style.display = 'none';
    }

    function _esc(s) {
      var d = document.createElement('span');
      d.textContent = s;
      return d.innerHTML;
    }

    // Hover effects — nodes (reveal incident edge labels & show popover after short delay)
    cy.on('mouseover', 'node', function (evt) {
      evt.target.addClass('hovered');
      evt.target.connectedEdges().addClass('edge-active');
      container.style.cursor = 'pointer';
      var target = evt.target;
      var e = evt;
      _hoverTimer = setTimeout(function () {
        _showNodePopover(target, e);
      }, 250);
    });

    cy.on('mouseout', 'node', function (evt) {
      evt.target.removeClass('hovered');
      evt.target.connectedEdges().removeClass('edge-active');
      container.style.cursor = 'default';
      _hidePopover();
    });

    // Selection effects — reveal incident edge labels when a node is selected
    cy.on('select', 'node', function (evt) {
      evt.target.connectedEdges().addClass('edge-active');
    });
    cy.on('unselect', 'node', function (evt) {
      evt.target.connectedEdges().removeClass('edge-active');
    });

    // Hover effects — edges (reveal edge label & show popover after short delay)
    cy.on('mouseover', 'edge', function (evt) {
      evt.target.addClass('hovered');
      container.style.cursor = 'pointer';
      var target = evt.target;
      var e = evt;
      _edgeHoverTimer = setTimeout(function () {
        _showEdgePopover(target, e);
      }, 250);
    });

    cy.on('mouseout', 'edge', function (evt) {
      evt.target.removeClass('hovered');
      container.style.cursor = 'default';
      _hideEdgePopover();
    });
  }

  // --- Node Expansion ---

  function _expandNode(cy, nodeIri) {
    var expandUrl = '/browser/views/graph/expand/' + encodeURIComponent(nodeIri);

    apiFetch(expandUrl, { silent: true })
      .then(function (resp) { return resp.json(); })
      .then(function (data) {
        if (!data.nodes || data.nodes.length === 0) return;

        // Merge new type colors
        var newTypeColors = data.type_colors || {};
        var currentColors = window.SemPKM._sempkmTypeColors || {};
        Object.assign(currentColors, newTypeColors);
        window.SemPKM._sempkmTypeColors = currentColors;

        // Build new elements, skipping duplicates
        var newElements = [];

        for (var i = 0; i < data.nodes.length; i++) {
          var node = data.nodes[i];
          if (!cy.getElementById(node.id).length) {
            newElements.push({
              group: 'nodes',
              data: {
                id: node.id,
                label: node.label || node.id,
                type: node.type || '',
                typeLabel: node.type_label || '',
                properties: node.properties || {}
              }
            });
          }
        }

        for (var j = 0; j < data.edges.length; j++) {
          var edge = data.edges[j];
          var edgeId = edge.source + '-' + edge.predicate + '-' + edge.target;
          if (!cy.getElementById(edgeId).length) {
            var newEdge = {
              group: 'edges',
              data: {
                id: edgeId,
                source: edge.source,
                target: edge.target,
                label: edge.predicate_label || '',
                fullPredicate: edge.predicate,
                predicate: edge.predicate,
                inferred: edge.inferred || false,
                mirrored: edge.mirrored || false,
                stance: _classifyResearchEdge(edge.predicate)
              }
            };
            var edgeCls = _edgeClassesForData(edge);
            if (edgeCls) {
              newEdge.classes = edgeCls;
            }
            newElements.push(newEdge);
          }
        }

        if (newElements.length === 0) return;

        // Add new elements
        var added = cy.add(newElements);
        _annotateEvidenceStances(cy);
        if (_hasArgumentStructure(cy)) {
          _ensureArgumentLayoutOption(cy.container(), false);
        }

        // Update styles with new type colors (preserve icon mode)
        cy.style(buildSemanticStyle(currentColors, document.documentElement.getAttribute('data-theme') === 'dark', _currentIconMode));

        // Run layout on ONLY the new elements (per Research Pitfall 6)
        var newNodes = added.filter('node');
        if (newNodes.length > 0) {
          if (currentLayoutName === 'argument') {
            _runArgumentLayout(cy, cy.container(), true);
          } else {
            var layoutConfig = LAYOUT_REGISTRY[currentLayoutName] || { name: currentLayoutName };
            var expandLayout = Object.assign({}, layoutConfig, {
              animate: true,
              fit: false,
              boundingBox: _boundingBoxNear(cy, nodeIri)
            });
            newNodes.layout(expandLayout).run();
          }
        }
      })
      .catch(function (err) {
        console.error('Failed to expand node:', err);
      });
  }

  function _boundingBoxNear(cy, nodeIri) {
    // Position new nodes near the expanded node
    var node = cy.getElementById(nodeIri);
    if (node.length) {
      var pos = node.position();
      return {
        x1: pos.x - 200,
        y1: pos.y - 200,
        x2: pos.x + 200,
        y2: pos.y + 200
      };
    }
    return undefined;
  }

  // --- Isometric 2.5D Transform ---

  /**
   * Apply isometric CSS 3D perspective transform to the graph.
   * Runs fcose layout first to position nodes, then tilts the container.
   * Monkey-patches findContainerClientCoords to fix click targeting under transform.
   *
   * @param {object} cy - Cytoscape instance
   * @param {HTMLElement} container - The #cy-container element
   */
  function _applyIsometricTransform(cy, container) {
    var wrapper = document.getElementById('cy-wrapper');
    if (!wrapper) {
      console.warn('[graph] Isometric wrapper #cy-wrapper not found');
      return;
    }

    // Run fcose layout first to position nodes before tilting
    var fcoseConfig = Object.assign({}, LAYOUT_REGISTRY['fcose'] || { name: 'fcose' }, {
      animate: true,
      animationDuration: 500
    });

    var layout = cy.layout(fcoseConfig);

    layout.on('layoutstop', function () {
      // Apply the CSS 3D transform via class
      wrapper.classList.add('isometric-active');

      // Store original findContainerClientCoords for later restore
      var renderer = cy.renderer();
      if (renderer && typeof renderer.findContainerClientCoords === 'function') {
        cy._origFindCoords = renderer.findContainerClientCoords.bind(renderer);

        // Monkey-patch: return coordinates based on untransformed container dimensions
        // and the wrapper's visual center. This corrects the mismatch between
        // getBoundingClientRect() (which reports the transformed bounding box)
        // and clientWidth/clientHeight (which remain untransformed).
        renderer.findContainerClientCoords = function () {
          var wrapperRect = wrapper.getBoundingClientRect();
          var cw = container.clientWidth;
          var ch = container.clientHeight;
          return [
            wrapperRect.left + wrapperRect.width / 2 - cw / 2,
            wrapperRect.top + wrapperRect.height / 2 - ch / 2,
            cw,
            ch,
            1
          ];
        };
      }

      cy.invalidateSize();
      cy._isometricActive = true;
      SemPKM.debug('graph', 'Isometric 2.5D transform applied');
    });

    layout.run();
  }

  /**
   * Remove isometric CSS 3D perspective transform and restore normal interaction.
   *
   * @param {object} cy - Cytoscape instance
   * @param {HTMLElement} container - The #cy-container element
   */
  function _removeIsometricTransform(cy, container) {
    var wrapper = document.getElementById('cy-wrapper');
    if (!wrapper) return;

    wrapper.classList.remove('isometric-active');

    // Restore original findContainerClientCoords
    if (cy._origFindCoords) {
      var renderer = cy.renderer();
      if (renderer) {
        renderer.findContainerClientCoords = cy._origFindCoords;
      }
      delete cy._origFindCoords;
    }

    cy.invalidateSize();
    cy._isometricActive = false;
    SemPKM.debug('graph', 'Isometric 2.5D transform removed');
  }

  // --- Layout Switching ---

  function changeLayout(layoutName) {
    var cy = window.SemPKM._sempkmGraph;
    if (!cy) return;

    var container = cy.container();
    if (!container) return;

    // Remove isometric transform if currently active
    if (cy._isometricActive) {
      _removeIsometricTransform(cy, container);
    }

    currentLayoutName = layoutName;

    // Isometric is special: run fcose first, then apply CSS 3D transform
    if (layoutName === 'isometric') {
      _syncArgumentLegend(container, false);
      _applyIsometricTransform(cy, container);
      return;
    }

    // Claims / Evidence Hierarchy layout
    if (layoutName === 'argument') {
      _runArgumentLayout(cy, container, true);
      return;
    }

    _syncArgumentLegend(container, false);

    var config = LAYOUT_REGISTRY[layoutName];
    if (!config) {
      config = { name: layoutName };
    }

    var layoutConfig = Object.assign({}, config, {
      animate: true,
      animationDuration: 500
    });

    cy.one('layoutstop', function () {
      _fitGraphNicely(cy);
    });
    cy.layout(layoutConfig).run();
  }

  // --- Client-side Filter ---

  function filterGraph(text) {
    var cy = window.SemPKM._sempkmGraph;
    if (!cy) return;

    if (!text || !text.trim()) {
      // Show all
      cy.elements().removeClass('filtered-out');
      return;
    }

    var q = text.toLowerCase();
    cy.nodes().forEach(function (node) {
      var label = (node.data('label') || '').toLowerCase();
      if (label.indexOf(q) >= 0) {
        node.removeClass('filtered-out');
      } else {
        node.addClass('filtered-out');
      }
    });

    // Hide edges where either endpoint is filtered out
    cy.edges().forEach(function (edge) {
      if (edge.source().hasClass('filtered-out') || edge.target().hasClass('filtered-out')) {
        edge.addClass('filtered-out');
      } else {
        edge.removeClass('filtered-out');
      }
    });
  }

  // --- Theme Switching ---

  /**
   * Switch Cytoscape graph between dark and light styles.
   * Rebuilds the stylesheet without destroying graph state.
   *
   * @param {boolean} isDark - true for dark theme, false for light
   */
  function switchGraphTheme(isDark) {
    var cy = window.SemPKM._sempkmGraph;
    if (!cy) return;

    // Clear SVG URI cache since stroke color changes with theme
    _svgUriCache = {};

    var styles = buildSemanticStyle(window.SemPKM._sempkmTypeColors || {}, isDark, _currentIconMode);
    cy.style().fromJson(styles).update();
  }

  // Backup integration: listen for sempkm:theme-changed event AND direct data-theme mutations
  document.addEventListener('sempkm:theme-changed', function (e) {
    switchGraphTheme(e.detail.theme === 'dark');
  });
  if (typeof MutationObserver !== 'undefined') {
    var _graphThemeObserver = new MutationObserver(function (mutations) {
      for (var i = 0; i < mutations.length; i++) {
        if (mutations[i].attributeName === 'data-theme') {
          switchGraphTheme(document.documentElement.getAttribute('data-theme') === 'dark');
          break;
        }
      }
    });
    _graphThemeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
  }

  // --- Icon Mode Toggle ---

  function _ensureIconsLoaded() {
    if (window.SemPKM._sempkmIcons && window.SemPKM._sempkmIcons.graph && Object.keys(window.SemPKM._sempkmIcons.graph).length > 0) {
      return Promise.resolve(true);
    }
    var fetchFn = window.SemPKM.apiFetch || window.apiFetch;
    if (typeof fetchFn !== 'function') return Promise.resolve(false);
    return fetchFn('/browser/icons', { credentials: 'include', silent: true })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .then(function (data) {
        if (data && data.graph) {
          window.SemPKM._sempkmIcons = data;
          return true;
        }
        return false;
      })
      .catch(function () { return false; });
  }

  /**
   * Set icon mode and rebuild the graph stylesheet.
   * @param {string} mode - 'icon' or 'shape'
   */
  function _setIconMode(mode) {
    var cy = window.SemPKM._sempkmGraph;
    if (!cy) return;

    _currentIconMode = (mode === 'icon');
    try { localStorage.setItem('sempkm_graph_icon_mode', mode); } catch (_) {}

    // Clear SVG URI cache when switching modes (stroke color may differ)
    _svgUriCache = {};

    var applyStyle = function () {
      var activeCy = window.SemPKM._sempkmGraph;
      if (!activeCy || activeCy.destroyed()) return;
      var isDark = document.documentElement.getAttribute('data-theme') === 'dark';
      activeCy.style().fromJson(buildSemanticStyle(window.SemPKM._sempkmTypeColors || {}, isDark, _currentIconMode)).update();
      _updateIconToggleButton();
    };

    if (_currentIconMode && (!window.SemPKM._sempkmIcons || !window.SemPKM._sempkmIcons.graph || Object.keys(window.SemPKM._sempkmIcons.graph).length === 0)) {
      _ensureIconsLoaded().then(applyStyle);
    } else {
      applyStyle();
    }
  }

  /**
   * Toggle between icon mode and shape mode.
   */
  function _toggleGraphIcons() {
    var newMode = _currentIconMode ? 'shape' : 'icon';
    _setIconMode(newMode);
  }

  /**
   * Update all icon toggle buttons' active state and label.
   */
  function _updateIconToggleButton() {
    var btns = document.querySelectorAll('.graph-icon-toggle-btn');
    for (var i = 0; i < btns.length; i++) {
      var btn = btns[i];
      btn.setAttribute('aria-pressed', _currentIconMode ? 'true' : 'false');
      if (_currentIconMode) {
        btn.classList.add('active');
        var span = btn.querySelector('span');
        if (span) span.textContent = 'Icons On';
      } else {
        btn.classList.remove('active');
        var span2 = btn.querySelector('span');
        if (span2) span2.textContent = 'Icons';
      }
    }
  }

  // Update button state when graph initializes (deferred to allow DOM render)
  document.addEventListener('DOMContentLoaded', function () {
    // Small delay to ensure graph template has rendered
    setTimeout(_updateIconToggleButton, 100);
  });

  // --- Export Globally ---
  window.SemPKM.initGraph = initGraph;
  window.SemPKM.changeLayout = changeLayout;
  window.SemPKM.registerLayout = registerLayout;
  window.SemPKM.filterGraph = filterGraph;
  window.SemPKM.switchGraphTheme = switchGraphTheme;
  window.SemPKM._toggleGraphIcons = _toggleGraphIcons;
  window.SemPKM._setIconMode = _setIconMode;


})();
