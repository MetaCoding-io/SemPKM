/**
 * SemPKM Spatial Canvas — Infinite World-Transform SVG Edge Engine
 *
 * Replaces fixed 5000x5000 positive-only SVG with a viewport-filling <svg>
 * containing a world-transformed <g class="spatial-edges-world"> so edges at
 * negative x/y or >5000px NEVER clip.
 *
 * Also fixes zoom-scaled markdown link anchor math (dividing DOM rect deltas
 * by state.scale), styles asserted / inferred / mirrored / markdown edges,
 * renders wiki-link ghost nodes, and coalesces drag/resize updates via rAF.
 */
(function (root) {
  'use strict';

  var SVG_NS = 'http://www.w3.org/2000/svg';

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function edgePoint(fromBox, toBox) {
    var cx = fromBox.x + (fromBox.width / 2);
    var cy = fromBox.y + (fromBox.height / 2);
    var tx = toBox.x + (toBox.width / 2);
    var ty = toBox.y + (toBox.height / 2);

    var dx = tx - cx;
    var dy = ty - cy;

    if (dx === 0 && dy === 0) {
      return { x: cx, y: cy };
    }

    var scaleX = (fromBox.width / 2) / Math.max(Math.abs(dx), 0.0001);
    var scaleY = (fromBox.height / 2) / Math.max(Math.abs(dy), 0.0001);
    var scale = Math.min(scaleX, scaleY);

    return {
      x: cx + (dx * scale),
      y: cy + (dy * scale),
    };
  }

  /**
   * Ensure the infinite world-transform <svg class="spatial-edges"> exists
   * inside state.viewport with unique per-instance arrow markers.
   */
  function ensureSvgLayer(state) {
    if (!state.viewport) return null;
    if (state.svgEl && state.svgEl.parentNode === state.viewport && state.svgWorldG) {
      return state.svgEl;
    }

    // Remove any stale svg from previous mount
    var existing = state.viewport.querySelector('svg.spatial-edges');
    if (existing) existing.remove();

    var idSuffix = state.instanceId || 'default';
    var arrowId = 'spatial-edge-arrow-' + idSuffix;
    var inferredArrowId = 'spatial-edge-arrow-inferred-' + idSuffix;
    var mirroredArrowId = 'spatial-edge-arrow-mirrored-' + idSuffix;
    var wikilinkArrowId = 'spatial-edge-arrow-wikilink-' + idSuffix;
    var ephemeralArrowId = 'spatial-edge-arrow-ephemeral-' + idSuffix;
    var annotationArrowId = 'spatial-edge-arrow-annotation-' + idSuffix;
    var contextWireArrowId = 'spatial-edge-arrow-context-wire-' + idSuffix;
    var synthesizedArrowId = 'spatial-edge-arrow-synthesized-' + idSuffix;
    var previewArrowId = 'spatial-edge-arrow-preview-' + idSuffix;

    var svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('class', 'spatial-edges');
    svg.setAttribute('aria-hidden', 'true');
    // Viewport-filling infinite canvas (no fixed 5000x5000 viewBox clipping!)
    svg.setAttribute('width', '100%');
    svg.setAttribute('height', '100%');

    svg.innerHTML = [
      '<defs>',
        '<marker id="', arrowId, '" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">',
          '<path d="M0,0 L0,6 L7,3 z" class="spatial-edge-arrow-path"></path>',
        '</marker>',
        '<marker id="', inferredArrowId, '" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">',
          '<path d="M0,0 L0,6 L7,3 z" class="spatial-edge-arrow-path spatial-edge-arrow-inferred"></path>',
        '</marker>',
        '<marker id="', mirroredArrowId, '" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">',
          '<path d="M0,0 L0,6 L7,3 z" class="spatial-edge-arrow-path spatial-edge-arrow-mirrored"></path>',
        '</marker>',
        '<marker id="', wikilinkArrowId, '" markerWidth="12" markerHeight="10" refX="12" refY="5" orient="auto" markerUnits="userSpaceOnUse">',
          '<path d="M1,1 L10,5 L1,9 L3.4,5 z" class="spatial-edge-arrow-path spatial-edge-arrow-wikilink"></path>',
        '</marker>',
        '<marker id="', ephemeralArrowId, '" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">',
          '<path d="M0,0 L0,6 L7,3 z" class="spatial-edge-arrow-path spatial-edge-arrow-ephemeral"></path>',
        '</marker>',
        '<marker id="', annotationArrowId, '" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto-start-reverse">',
          '<path d="M0,0 L0,6 L7,3 z" class="spatial-edge-arrow-path spatial-edge-arrow-annotation"></path>',
        '</marker>',
        '<marker id="', contextWireArrowId, '" markerWidth="11" markerHeight="9" refX="9" refY="4.5" orient="auto" markerUnits="userSpaceOnUse">',
          '<path d="M1,1 L9.5,4.5 L1,8 L3.2,4.5 z" class="spatial-edge-arrow-path spatial-edge-arrow-context-wire"></path>',
        '</marker>',
        '<marker id="', synthesizedArrowId, '" markerWidth="9" markerHeight="8" refX="8" refY="4" orient="auto">',
          '<path d="M0,0.5 L0,7.5 L8,4 z" class="spatial-edge-arrow-path spatial-edge-arrow-synthesized"></path>',
        '</marker>',
        '<marker id="', previewArrowId, '" markerWidth="9" markerHeight="9" refX="8" refY="3.5" orient="auto">',
          '<path d="M0,0 L0,7 L8,3.5 z" class="spatial-edge-arrow-path spatial-edge-arrow-preview"></path>',
        '</marker>',
      '</defs>',
      '<g class="spatial-edges-world" transform="translate(', state.translateX, ' ', state.translateY, ') scale(', state.scale, ')">',
        '<g class="spatial-edges-lines"></g>',
        '<g class="spatial-edges-labels"></g>',
        '<g class="spatial-edges-anchors"></g>',
        '<g class="spatial-edges-preview"></g>',
      '</g>',
    ].join('');

    // Insert before node layer so edges render beneath cards (and above frames layer)
    if (state.layer && state.layer.parentNode === state.viewport) {
      state.viewport.insertBefore(svg, state.layer);
    } else {
      state.viewport.appendChild(svg);
    }

    state.svgEl = svg;
    state.svgWorldG = svg.querySelector('.spatial-edges-world');
    state.svgLinesG = svg.querySelector('.spatial-edges-lines');
    state.svgLabelsG = svg.querySelector('.spatial-edges-labels');
    state.svgAnchorsG = svg.querySelector('.spatial-edges-anchors');
    state.svgPreviewG = svg.querySelector('.spatial-edges-preview');
    state.arrowIds = {
      asserted: arrowId,
      inferred: inferredArrowId,
      mirrored: mirroredArrowId,
      wikilink: wikilinkArrowId,
      ephemeral: ephemeralArrowId,
      annotation: annotationArrowId,
      contextWire: contextWireArrowId,
      synthesized: synthesizedArrowId,
      preview: previewArrowId,
    };
    return svg;
  }

  /**
   * Collect current bounding boxes in world coordinates for every node.
   */
  function collectNodeBoxes(state) {
    var boxes = {};
    for (var i = 0; i < state.nodes.length; i++) {
      var model = state.nodes[i];
      var el = (state.nodeElements && state.nodeElements.get(model.id))
        || (state.embedElements && state.embedElements.get(model.id));
      var w = (el && el.offsetWidth) ? el.offsetWidth : (model.width || 260);
      var h = (el && el.offsetHeight) ? el.offsetHeight : (model.height || 120);
      boxes[model.id] = {
        x: model.x,
        y: model.y,
        width: w,
        height: h,
      };
    }
    return boxes;
  }

  var PARALLEL_EDGE_SPACING = 44;

  /**
   * Symmetric perpendicular offset for parallel edges sharing an unordered node pair.
   * For count=3: idx 0 -> -44, idx 1 -> 0, idx 2 -> +44.
   */
  function computeParallelOffset(idx, count, spacing) {
    var step = typeof spacing === 'number' ? spacing : PARALLEL_EDGE_SPACING;
    return (idx - (count - 1) / 2) * step;
  }

  /**
   * Exact midpoint at t = 0.5 on a quadratic Bezier curve M(x1,y1) Q(cx,cy) (x2,y2).
   */
  function computeQuadraticMidpoint(x1, y1, cx, cy, x2, y2) {
    return {
      x: 0.25 * x1 + 0.5 * cx + 0.25 * x2,
      y: 0.25 * y1 + 0.5 * cy + 0.25 * y2,
    };
  }

  function smoothstep01(t) {
    if (t <= 0) return 0;
    if (t >= 1) return 1;
    return t * t * (3 - 2 * t);
  }

  function roundCoord(v) {
    return Math.round(v * 10) / 10;
  }

  /**
   * Build a smooth, gently wavy SVG <path> d-attribute oscillating along the
   * perpendicular normal of a straight chord or curved quadratic spine.
   *
   * - Amplitude: ~4.5px organic wave
   * - Wavelength: ~28px (26-32px range)
   * - Smooth C1 cubic Bezier half-waves that taper cleanly to 0 at both
   *   start and arrow tip so marker-end orient="auto" points straight and
   *   true into the target card.
   */
  function buildWavyPath(x1, y1, x2, y2, curveOffset) {
    var offset = typeof curveOffset === 'number' && isFinite(curveOffset) ? curveOffset : 0;
    var dx = x2 - x1;
    var dy = y2 - y1;
    var dist = Math.hypot(dx, dy);

    if (dist < 12) {
      return 'M ' + roundCoord(x1) + ' ' + roundCoord(y1) + ' L ' + roundCoord(x2) + ' ' + roundCoord(y2);
    }

    var nx = -dy / dist;
    var ny = dx / dist;

    // Quadratic spine control point: midpoint + 2*offset along normal so t=0.5 sits at `offset`
    var cx = (x1 + x2) / 2 + nx * offset * 2;
    var cy = (y1 + y2) / 2 + ny * offset * 2;

    var arcLen = dist + Math.abs(offset) * 1.25;
    var wavelength = 28;
    var amplitude = Math.min(4.5, Math.max(2.2, arcLen * 0.08));

    // Reserve a crisp straight lead-out before the arrow tip so orient="auto" points dead straight
    var leadOut = Math.min(0.16, 12 / arcLen);
    var waveSpan = Math.max(0.5, 1 - leadOut);
    var waveArcLen = arcLen * waveSpan;
    var halfWaves = Math.max(3, Math.round(waveArcLen / (wavelength / 2)));

    // Taper smoothly to exact 0 at start & end of the wavy span
    var taperStart = Math.min(0.24, 14 / waveArcLen);
    var taperEnd = Math.min(0.28, 16 / waveArcLen);

    function spineAt(s) {
      var u = 1 - s;
      var bx = u * u * x1 + 2 * u * s * cx + s * s * x2;
      var by = u * u * y1 + 2 * u * s * cy + s * s * y2;
      var tx = 2 * u * (cx - x1) + 2 * s * (x2 - cx);
      var ty = 2 * u * (cy - y1) + 2 * s * (y2 - cy);
      var tLen = Math.hypot(tx, ty) || 1;
      return {
        x: bx,
        y: by,
        tx: tx,
        ty: ty,
        nx: -ty / tLen,
        ny: tx / tLen,
      };
    }

    function envelope(u) {
      if (u <= 0 || u >= 1) return 0;
      return smoothstep01(u / taperStart) * smoothstep01((1 - u) / taperEnd);
    }

    var ds = waveSpan / halfWaves;
    var segs = ['M ' + roundCoord(x1) + ' ' + roundCoord(y1)];

    for (var k = 0; k < halfWaves; k++) {
      var u0 = k / halfWaves;
      var u1 = (k + 1) / halfWaves;
      var s0 = u0 * waveSpan;
      var s1 = u1 * waveSpan;
      var p0 = spineAt(s0);
      var p1 = spineAt(s1);
      var sign = (k % 2 === 0) ? 1 : -1;
      var env0 = envelope(u0);
      var env1 = envelope(u1);

      // (4/3) * amplitude makes the cubic Bezier crest hit exact +/-amplitude at t=0.5
      // while matching incoming/outgoing slopes identically at every zero-crossing knot.
      var h0 = (4 / 3) * amplitude * env0 * sign;
      var h1 = (4 / 3) * amplitude * env1 * sign;

      var cp1x = p0.x + (ds / 3) * p0.tx + p0.nx * h0;
      var cp1y = p0.y + (ds / 3) * p0.ty + p0.ny * h0;
      var cp2x = p1.x - (ds / 3) * p1.tx + p1.nx * h1;
      var cp2y = p1.y - (ds / 3) * p1.ty + p1.ny * h1;

      segs.push(
        'C ' + roundCoord(cp1x) + ' ' + roundCoord(cp1y) + ', ' +
        roundCoord(cp2x) + ' ' + roundCoord(cp2y) + ', ' +
        roundCoord(p1.x) + ' ' + roundCoord(p1.y)
      );
    }

    // Straight tangent-aligned tail into the target card so the arrowhead points straight and true
    if (leadOut > 0.001) {
      segs.push('L ' + roundCoord(x2) + ' ' + roundCoord(y2));
    }

    return segs.join(' ');
  }

  /**
   * Compute zoom-accurate world-coordinate anchor Y for a markdown link inside a card.
   */
  function computeScaledAnchorY(sourceBox, linkRect, nodeRect, scale) {
    var safeScale = (typeof scale === 'number' && scale > 0) ? scale : 1;
    return sourceBox.y + ((linkRect.top - nodeRect.top) + (linkRect.height / 2)) / safeScale;
  }

  /**
   * Compute world coordinates and outward normal for a card magnetic port.
   */
  function getPortWorldPosition(box, portName) {
    if (!box) return { x: 0, y: 0, nx: 1, ny: 0 };
    switch (portName) {
      case 'top':
        return { x: box.x + box.width / 2, y: box.y, nx: 0, ny: -1 };
      case 'bottom':
        return { x: box.x + box.width / 2, y: box.y + box.height, nx: 0, ny: 1 };
      case 'left':
        return { x: box.x, y: box.y + box.height / 2, nx: -1, ny: 0 };
      case 'right':
      default:
        return { x: box.x + box.width, y: box.y + box.height / 2, nx: 1, ny: 0 };
    }
  }

  /**
   * Compute hidden descendant node IDs from collapsed mind-map branches (cycle-safe).
   */
  function getHiddenIds(state) {
    var mmMod = (root && root.SemPKMCanvasMindmap)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.mindmap)
      || null;
    if (mmMod && typeof mmMod.getHiddenNodeIds === 'function') {
      try {
        var res = mmMod.getHiddenNodeIds(state);
        if (res && typeof res.has === 'function') return res;
      } catch (_) {}
    }
    var hidden = new Set();
    var nodes = state.nodes || [];
    var byId = Object.create(null);
    for (var i = 0; i < nodes.length; i++) byId[nodes[i].id] = nodes[i];
    for (var j = 0; j < nodes.length; j++) {
      var cur = nodes[j];
      var visited = Object.create(null);
      var pid = cur.parentId;
      while (pid && !visited[pid]) {
        visited[pid] = true;
        var parent = byId[pid];
        if (!parent) break;
        if (parent.collapsed) {
          hidden.add(cur.id);
          break;
        }
        pid = parent.parentId;
      }
    }
    return hidden;
  }

  /**
   * Render live magnetic drag-to-connect preview wire in <g class="spatial-edges-preview">.
   */
  function renderPortPreview(state) {
    if (!state.viewport) return;
    ensureSvgLayer(state);
    if (!state.svgPreviewG) return;
    var drag = state.portDrag;
    if (!drag) {
      state.svgPreviewG.innerHTML = '';
      return;
    }
    var x1 = roundCoord(drag.startX);
    var y1 = roundCoord(drag.startY);
    var x2 = roundCoord(drag.currentX);
    var y2 = roundCoord(drag.currentY);
    var dist = Math.hypot(x2 - x1, y2 - y1);
    var tension = Math.max(40, Math.min(180, dist * 0.45));
    var nx = typeof drag.nx === 'number' ? drag.nx : 1;
    var ny = typeof drag.ny === 'number' ? drag.ny : 0;
    var cx1 = roundCoord(x1 + nx * tension);
    var cy1 = roundCoord(y1 + ny * tension);
    var cx2 = roundCoord(x2 - nx * tension * 0.5);
    var cy2 = roundCoord(y2 - ny * tension * 0.5);
    var arrowId = (state.arrowIds && state.arrowIds.preview) || 'spatial-edge-arrow-preview';
    state.svgPreviewG.innerHTML =
      '<path class="spatial-edge-preview" fill="none" d="M ' +
      x1 + ' ' + y1 + ' C ' + cx1 + ' ' + cy1 + ', ' + cx2 + ' ' + cy2 + ', ' + x2 + ' ' + y2 +
      '" marker-end="url(#' + arrowId + ')"></path>';
  }

  /**
   * Build a smooth organic cubic Bezier connector for mind-map branch edges.
   */
  function buildMindmapBranchPath(sourceBox, targetBox) {
    var scx = sourceBox.x + sourceBox.width / 2;
    var scy = sourceBox.y + sourceBox.height / 2;
    var tcx = targetBox.x + targetBox.width / 2;
    var tcy = targetBox.y + targetBox.height / 2;
    var dx = tcx - scx;
    var dy = tcy - scy;

    var x1, y1, x2, y2, cx1, cy1, cx2, cy2;
    if (Math.abs(dx) >= Math.abs(dy) * 0.55) {
      // Horizontal tree flow: parent right -> child left (or left -> right)
      if (dx >= 0) {
        x1 = sourceBox.x + sourceBox.width;
        y1 = scy;
        x2 = targetBox.x;
        y2 = tcy;
      } else {
        x1 = sourceBox.x;
        y1 = scy;
        x2 = targetBox.x + targetBox.width;
        y2 = tcy;
      }
      var hSpan = Math.max(36, Math.abs(x2 - x1) * 0.5);
      var dir = x2 >= x1 ? 1 : -1;
      cx1 = x1 + dir * hSpan;
      cy1 = y1;
      cx2 = x2 - dir * hSpan;
      cy2 = y2;
    } else {
      // Vertical flow
      if (dy >= 0) {
        x1 = scx;
        y1 = sourceBox.y + sourceBox.height;
        x2 = tcx;
        y2 = targetBox.y;
      } else {
        x1 = scx;
        y1 = sourceBox.y;
        x2 = tcx;
        y2 = targetBox.y + targetBox.height;
      }
      var vSpan = Math.max(36, Math.abs(y2 - y1) * 0.5);
      var vDir = y2 >= y1 ? 1 : -1;
      cx1 = x1;
      cy1 = y1 + vDir * vSpan;
      cx2 = x2;
      cy2 = y2 - vDir * vSpan;
    }

    return {
      d: 'M ' + roundCoord(x1) + ' ' + roundCoord(y1) +
        ' C ' + roundCoord(cx1) + ' ' + roundCoord(cy1) + ', ' +
        roundCoord(cx2) + ' ' + roundCoord(cy2) + ', ' +
        roundCoord(x2) + ' ' + roundCoord(y2),
      mx: Math.round((x1 + x2) / 2),
      my: Math.round((y1 + y2) / 2) - 8,
    };
  }

  /**
   * Render all RDF edges, markdown/wiki-link edges, mind-map branches, ephemeral
   * links, anchor dots, and ghost nodes.
   * Parallel & bidirectional edges between the same unordered node pair fan out
   * symmetrically as quadratic Bezier curves so neither curves nor labels overlap.
   */
  function renderEdges(state, deps) {
    if (!state.viewport || !state.layer) return;
    ensureSvgLayer(state);
    if (!state.svgWorldG) return;

    var stateMod = deps.state;
    var snapToGrid = stateMod.snapToGrid;
    var findNode = function (id) { return stateMod.findNode(state, id); };
    var hiddenIds = getHiddenIds(state);
    var nodeBoxes = collectNodeBoxes(state);
    var scale = state.scale || 1;

    var markdownEdges = [];
    var liveWikilinkPairs = Object.create(null);
    var anchorDotsHtml = [];
    var ghostNodes = [];

    // Scan visible front-face markdown links for anchor dots, markdown edges, and ghost nodes
    state.nodeElements.forEach(function (nodeEl, sourceId) {
      if (hiddenIds.has(sourceId)) return;
      var model = findNode(sourceId);
      if (!model || model.collapsed || model.showProperties) return;
      var sourceBox = nodeBoxes[sourceId];
      if (!sourceBox) return;

      var mdContainer = nodeEl.querySelector('.spatial-node-markdown');
      if (!mdContainer) return;
      var links = mdContainer.querySelectorAll('a');
      if (!links || links.length === 0) return;

      var nodeRect = nodeEl.getBoundingClientRect
        ? nodeEl.getBoundingClientRect()
        : { top: 0, left: 0, width: sourceBox.width, height: sourceBox.height };

      for (var li = 0; li < links.length; li++) {
        var linkEl = links[li];
        var href = linkEl.getAttribute('href') || '';
        var isWiki = (linkEl.classList && linkEl.classList.contains('sempkm-wikilink'))
          || href.indexOf('wikilink:') === 0
          || !!linkEl.getAttribute('data-wikilink-title')
          || !!linkEl.getAttribute('data-wikilink-iri');
        if (!href && !isWiki) continue;

        var linkRect = linkEl.getBoundingClientRect
          ? linkEl.getBoundingClientRect()
          : { top: nodeRect.top + 48, height: 16 };
        var anchorY = computeScaledAnchorY(sourceBox, linkRect, nodeRect, scale);
        var anchorX = sourceBox.x + sourceBox.width;
        var linkLabel = linkEl.textContent || 'link';

        if (isWiki) {
          var wikiTitle = linkEl.getAttribute('data-wikilink-title') || '';
          if (!wikiTitle && href.indexOf('wikilink:') === 0) {
            try { wikiTitle = decodeURIComponent(href.substring(9)); } catch (_) { wikiTitle = href.substring(9); }
          }
          if (!wikiTitle) wikiTitle = (linkEl.textContent || '').trim();
          var directIri = linkEl.getAttribute('data-wikilink-iri') || '';
          var resolvedIri = directIri || (wikiTitle ? state.wikiLinkTitleMap[wikiTitle.toLowerCase()] : '');
          if (resolvedIri && findNode(resolvedIri)) {
            anchorDotsHtml.push(
              '<circle class="spatial-anchor-dot spatial-anchor-dot-wikilink" cx="' +
              Math.round(anchorX) + '" cy="' + Math.round(anchorY) + '" r="3"></circle>'
            );
            liveWikilinkPairs[sourceId + '\u0000' + resolvedIri] = true;
            markdownEdges.push({
              id: 'md|' + sourceId + '|' + resolvedIri + '|' + li,
              source: sourceId,
              target: resolvedIri,
              label: linkLabel,
              wikilink: true,
              anchorX: anchorX,
              anchorY: anchorY,
            });
          } else if (wikiTitle) {
            anchorDotsHtml.push(
              '<circle class="spatial-anchor-dot spatial-anchor-dot-wikilink" cx="' +
              Math.round(anchorX) + '" cy="' + Math.round(anchorY) + '" r="3"></circle>'
            );
            ghostNodes.push({
              id: 'ghost:' + wikiTitle,
              label: wikiTitle,
              sourceId: sourceId,
              sourceBox: sourceBox,
              anchorX: anchorX,
              anchorY: anchorY,
            });
          }
          continue;
        }

        var targetNode = findNode(href);
        if (targetNode) {
          anchorDotsHtml.push(
            '<circle class="spatial-anchor-dot" cx="' +
            Math.round(anchorX) + '" cy="' + Math.round(anchorY) + '" r="3"></circle>'
          );
          liveWikilinkPairs[sourceId + '\u0000' + href] = true;
          markdownEdges.push({
            id: 'md|' + sourceId + '|' + href + '|' + li,
            source: sourceId,
            target: href,
            label: linkLabel,
            wikilink: true,
            anchorX: anchorX,
            anchorY: anchorY,
          });
        }
      }
    });

    // Combine persisted edges + live markdown/wikilink edges, skipping persisted
    // wikilink edges that already have an active visible anchor-dot edge.
    var combinedEdges = [];
    for (var sei = 0; sei < state.edges.length; sei++) {
      var persistedEdge = state.edges[sei];
      var isPersistedWiki = !!persistedEdge.wikilink || persistedEdge.id.indexOf('wikilink|') === 0;
      if (isPersistedWiki && liveWikilinkPairs[persistedEdge.source + '\u0000' + persistedEdge.target]) {
        continue;
      }
      combinedEdges.push(persistedEdge);
    }
    for (var mei = 0; mei < markdownEdges.length; mei++) {
      combinedEdges.push(markdownEdges[mei]);
    }

    var linesHtml = [];
    var labelsHtml = [];
    var arrowIds = state.arrowIds || {
      asserted: 'spatial-edge-arrow',
      inferred: 'spatial-edge-arrow-inferred',
      mirrored: 'spatial-edge-arrow-mirrored',
      wikilink: 'spatial-edge-arrow-wikilink',
    };

    // Group renderable edges by canonical unordered node pair [min(src,tgt), max(src,tgt)]
    var pairGroups = Object.create(null);
    var pairOrder = [];
    for (var ei = 0; ei < combinedEdges.length; ei++) {
      var candidate = combinedEdges[ei];
      if (hiddenIds.has(candidate.source) || hiddenIds.has(candidate.target)) continue;
      if (!nodeBoxes[candidate.source] || !nodeBoxes[candidate.target]) continue;
      var canonA = candidate.source <= candidate.target ? candidate.source : candidate.target;
      var canonB = candidate.source <= candidate.target ? candidate.target : candidate.source;
      var pairKey = canonA + '\u0000' + canonB;
      if (!pairGroups[pairKey]) {
        pairGroups[pairKey] = { canonA: canonA, canonB: canonB, edges: [] };
        pairOrder.push(pairKey);
      }
      pairGroups[pairKey].edges.push(candidate);
    }

    for (var pi = 0; pi < pairOrder.length; pi++) {
      var group = pairGroups[pairOrder[pi]];
      var groupEdges = group.edges;
      var count = groupEdges.length;
      var isSelfLoop = group.canonA === group.canonB;

      // Normalized perpendicular vector to the canonical A -> B chord
      var boxA = nodeBoxes[group.canonA];
      var boxB = nodeBoxes[group.canonB];
      var acx = boxA.x + (boxA.width / 2);
      var acy = boxA.y + (boxA.height / 2);
      var bcx = boxB.x + (boxB.width / 2);
      var bcy = boxB.y + (boxB.height / 2);
      var cdx = bcx - acx;
      var cdy = bcy - acy;
      var clen = Math.hypot(cdx, cdy);
      var nx = clen > 0.001 ? (-cdy / clen) : 0;
      var ny = clen > 0.001 ? (cdx / clen) : -1;

      for (var idx = 0; idx < count; idx++) {
        var edge = groupEdges[idx];
        var source = nodeBoxes[edge.source];
        var target = nodeBoxes[edge.target];

        var isContextWire = edge.edgeKind === 'context-wire';
        var isSynthesized = edge.edgeKind === 'synthesized';
        var isMindmapBranch = edge.edgeKind === 'mindmap-branch';
        var isEphemeralLink = edge.edgeKind === 'ephemeral-link';
        var isAnnotation = edge.edgeKind === 'annotation';
        var isMarkdown = !isContextWire && !isSynthesized && !isMindmapBranch && !isEphemeralLink && !isAnnotation
          && (edge.id.indexOf('md|') === 0 || !!edge.wikilink || edge.id.indexOf('wikilink|') === 0 || edge.edgeKind === 'wikilink');
        var lineClasses = ['spatial-edge-line'];
        var markerAttr = '';

        if (isContextWire) {
          lineClasses.push('spatial-edge-context-wire');
          markerAttr = ' marker-end="url(#' + (arrowIds.contextWire || arrowIds.asserted) + ')"';
        } else if (isSynthesized) {
          lineClasses.push('spatial-edge-synthesized');
          markerAttr = ' marker-end="url(#' + (arrowIds.synthesized || arrowIds.contextWire || arrowIds.asserted) + ')"';
        } else if (isMindmapBranch) {
          lineClasses.push('spatial-edge-mindmap');
        } else if (isEphemeralLink) {
          lineClasses.push('spatial-edge-ephemeral');
          markerAttr = ' marker-end="url(#' + (arrowIds.ephemeral || arrowIds.asserted) + ')"';
        } else if (isAnnotation) {
          lineClasses.push('spatial-edge-annotation');
          var annArrow = arrowIds.annotation || arrowIds.ephemeral || arrowIds.asserted;
          if (edge.toEnd !== 'none') {
            markerAttr += ' marker-end="url(#' + annArrow + ')"';
          }
          if (edge.fromEnd === 'arrow') {
            markerAttr += ' marker-start="url(#' + annArrow + ')"';
          }
        } else if (isMarkdown) {
          lineClasses.push('spatial-edge-line-markdown', 'spatial-edge-wikilink');
          markerAttr = ' marker-end="url(#' + (arrowIds.wikilink || arrowIds.asserted) + ')"';
        } else if (edge.inferred || edge.edgeKind === 'rdf-inferred') {
          lineClasses.push('spatial-edge-line-inferred');
          markerAttr = ' marker-end="url(#' + arrowIds.inferred + ')"';
        } else if (edge.mirrored) {
          lineClasses.push('spatial-edge-line-mirrored');
          markerAttr = ' marker-end="url(#' + arrowIds.mirrored + ')"';
        } else {
          markerAttr = ' marker-end="url(#' + arrowIds.asserted + ')"';
        }

        var edgeColorAttr = '';
        if (edge.color && stateMod && typeof stateMod.resolveCanvasColorCss === 'function') {
          var resolvedEdgeColor = stateMod.resolveCanvasColorCss(edge.color);
          if (resolvedEdgeColor) {
            edgeColorAttr = ' style="stroke:' + escapeHtml(resolvedEdgeColor) + '"';
          }
        }

        var mx;
        var my;

        if (isSelfLoop) {
          var loopSpread = 48 + idx * 32;
          var sx1 = Math.round(source.x + source.width * 0.72);
          var sy1 = Math.round(source.y);
          var sx2 = Math.round(source.x + source.width);
          var sy2 = Math.round(source.y + Math.min(source.height * 0.35, 36));
          var scx = Math.round(source.x + source.width + loopSpread);
          var scy = Math.round(source.y - loopSpread);
          var loopMid = computeQuadraticMidpoint(sx1, sy1, scx, scy, sx2, sy2);
          mx = Math.round(loopMid.x);
          my = Math.round(loopMid.y) - 6;

          var loopDashAttr = isContextWire
            ? ' stroke-dasharray="3 5"'
            : (isMarkdown ? ' stroke-dasharray="7 5"' : '');
          linesHtml.push(
            '<path class="', lineClasses.join(' '), '" fill="none"', loopDashAttr, ' d="M ',
            sx1, ' ', sy1, ' Q ', scx, ' ', scy, ' ', sx2, ' ', sy2, '"', markerAttr, '></path>'
          );
        } else if ((isContextWire || isSynthesized) && count === 1) {
          var wireCurve = buildMindmapBranchPath(source, target);
          mx = wireCurve.mx;
          my = wireCurve.my;
          var wireDashAttr = isContextWire ? ' stroke-dasharray="3 5"' : ' stroke-dasharray="5 4"';
          linesHtml.push(
            '<path class="', lineClasses.join(' '), '" fill="none"', wireDashAttr, ' d="',
            wireCurve.d, '"', markerAttr, '></path>'
          );
        } else if (isMindmapBranch && count === 1) {
          var mmCurve = buildMindmapBranchPath(source, target);
          mx = mmCurve.mx;
          my = mmCurve.my;
          linesHtml.push(
            '<path class="', lineClasses.join(' '), '" fill="none" stroke-dasharray="6 4" d="',
            mmCurve.d, '"></path>'
          );
        } else {
          var start = (typeof edge.anchorX === 'number' && typeof edge.anchorY === 'number')
            ? { x: edge.anchorX, y: edge.anchorY }
            : (edge.fromSide ? getPortWorldPosition(source, edge.fromSide) : edgePoint(source, target));
          var end = edge.toSide ? getPortWorldPosition(target, edge.toSide) : edgePoint(target, source);
          var x1 = Math.round(start.x);
          var y1 = Math.round(start.y);
          var x2 = Math.round(end.x);
          var y2 = Math.round(end.y);

          if (isMarkdown) {
            var wikiOffset = count > 1 ? computeParallelOffset(idx, count, PARALLEL_EDGE_SPACING) : 0;
            var edgeDx = x2 - x1;
            var edgeDy = y2 - y1;
            var edgeLen = Math.hypot(edgeDx, edgeDy) || 1;
            var edgeNx = -edgeDy / edgeLen;
            var edgeNy = edgeDx / edgeLen;
            var signedOffset = (nx * edgeNx + ny * edgeNy) >= 0 ? wikiOffset : -wikiOffset;
            var wavyD = buildWavyPath(x1, y1, x2, y2, signedOffset);

            var wChordMidX = (start.x + end.x) / 2;
            var wChordMidY = (start.y + end.y) / 2;
            if (count > 1) {
              var wCx = wChordMidX + edgeNx * signedOffset * 2;
              var wCy = wChordMidY + edgeNy * signedOffset * 2;
              var wMid = computeQuadraticMidpoint(x1, y1, wCx, wCy, x2, y2);
              mx = Math.round(wMid.x);
              my = Math.round(wMid.y);
            } else {
              mx = Math.round(wChordMidX);
              my = Math.round(wChordMidY) - 18;
            }

            linesHtml.push(
              '<path class="', lineClasses.join(' '), '" fill="none" stroke-dasharray="7 5" d="',
              wavyD, '"', markerAttr, '></path>'
            );
          } else if (count === 1) {
            mx = Math.round((start.x + end.x) / 2);
            my = Math.round((start.y + end.y) / 2) - 10;
            linesHtml.push(
              '<line class="', lineClasses.join(' '), '" x1="', x1, '" y1="', y1, '" x2="', x2, '" y2="', y2, '"', edgeColorAttr, markerAttr, '></line>'
            );
          } else {
            // Symmetric perpendicular fan-out across parallel & bidirectional edges.
            // Control point is placed at 2 * offset so the quadratic Bezier midpoint (t=0.5)
            // sits at exact perpendicular distance `offset` from the chord.
            var offset = computeParallelOffset(idx, count, PARALLEL_EDGE_SPACING);
            var chordMidX = (start.x + end.x) / 2;
            var chordMidY = (start.y + end.y) / 2;
            var cx = Math.round(chordMidX + nx * offset * 2);
            var cy = Math.round(chordMidY + ny * offset * 2);
            var mid = computeQuadraticMidpoint(x1, y1, cx, cy, x2, y2);
            mx = Math.round(mid.x);
            my = Math.round(mid.y);

            var parallelDashAttr = isContextWire
              ? ' stroke-dasharray="3 5"'
              : (isSynthesized ? ' stroke-dasharray="5 4"' : '');
            linesHtml.push(
              '<path class="', lineClasses.join(' '), '" fill="none"', parallelDashAttr, ' d="M ',
              x1, ' ', y1, ' Q ', cx, ' ', cy, ' ', x2, ' ', y2, '"', edgeColorAttr, markerAttr, '></path>'
            );
          }
        }

        if (isContextWire) {
          var cwPillText = 'context wire';
          var cwPillW = 72;
          var cwPillH = 16;
          var cwPillX = Math.round(mx - cwPillW / 2);
          var cwPillY = Math.round(my - cwPillH / 2);
          labelsHtml.push(
            '<g class="spatial-edge-pill spatial-edge-pill-context-wire">',
              '<rect class="spatial-edge-pill-bg spatial-edge-pill-bg-context-wire" x="', cwPillX, '" y="', cwPillY, '" width="', cwPillW, '" height="', cwPillH, '" rx="8" ry="8"></rect>',
              '<text class="spatial-edge-label spatial-edge-label-context-wire" x="', mx, '" y="', my, '">', cwPillText, '</text>',
            '</g>'
          );
        } else if (isMarkdown) {
          var pillText = '[[link]]';
          var pillW = 54;
          var pillH = 16;
          var pillX = Math.round(mx - pillW / 2);
          var pillY = Math.round(my - pillH / 2);
          labelsHtml.push(
            '<g class="spatial-edge-pill spatial-edge-pill-wikilink">',
              '<rect class="spatial-edge-pill-bg" x="', pillX, '" y="', pillY, '" width="', pillW, '" height="', pillH, '" rx="8" ry="8"></rect>',
              '<text class="spatial-edge-label spatial-edge-label-wikilink" x="', mx, '" y="', my, '">', pillText, '</text>',
            '</g>'
          );
        } else if (isSynthesized) {
          var synText = edge.label || 'synthesized';
          labelsHtml.push(
            '<text class="spatial-edge-label spatial-edge-label-synthesized" x="', mx, '" y="', my, '">', escapeHtml(synText), '</text>'
          );
        } else if (edge.label) {
          var labelClass = 'spatial-edge-label' + (edge.inferred ? ' spatial-edge-label-inferred' : (edge.mirrored ? ' spatial-edge-label-mirrored' : ''));
          labelsHtml.push(
            '<text class="', labelClass, '" x="', mx, '" y="', my, '">', escapeHtml(edge.label), '</text>'
          );
        }
      }
    }

    // Reconcile ghost nodes in state.layer (never clobbering real .spatial-node cards!)
    var existingGhosts = state.layer.querySelectorAll('.spatial-ghost-node');
    for (var rgi = 0; rgi < existingGhosts.length; rgi++) {
      existingGhosts[rgi].remove();
    }

    var ghostDedup = {};
    for (var gi = 0; gi < ghostNodes.length; gi++) {
      var g = ghostNodes[gi];
      if (ghostDedup[g.id]) continue;
      ghostDedup[g.id] = true;
      var gx = snapToGrid(g.sourceBox.x + g.sourceBox.width + 60);
      var gy = snapToGrid(g.anchorY - 16);

      var ghostEl = document.createElement('article');
      ghostEl.className = 'spatial-ghost-node';
      ghostEl.setAttribute('data-ghost-title', g.label);
      ghostEl.setAttribute('data-ghost-source', g.sourceId);
      ghostEl.setAttribute('data-ghost-x', String(gx));
      ghostEl.setAttribute('data-ghost-y', String(gy));
      ghostEl.style.transform = 'translate3d(' + gx + 'px, ' + gy + 'px, 0)';
      ghostEl.innerHTML = '<span class="spatial-ghost-label">' + escapeHtml(g.label) + '</span>';
      state.layer.appendChild(ghostEl);

      var ghostCenterX = gx + 40;
      var ghostCenterY = gy + 12;
      linesHtml.push(
        '<path class="spatial-edge-line spatial-edge-line-markdown spatial-edge-wikilink" fill="none" stroke-dasharray="7 5" d="',
        buildWavyPath(Math.round(g.anchorX), Math.round(g.anchorY), ghostCenterX, ghostCenterY, 0),
        '"></path>'
      );
    }

    if (state.svgLinesG) state.svgLinesG.innerHTML = linesHtml.join('');
    if (state.svgLabelsG) state.svgLabelsG.innerHTML = labelsHtml.join('');
    if (state.svgAnchorsG) state.svgAnchorsG.innerHTML = anchorDotsHtml.join('');
    if (state.portDrag) renderPortPreview(state);
  }

  /**
   * Coalesce high-frequency edge updates (drag / resize) to 60fps via rAF.
   * Respects Dockview visibility pause when state.visible === false.
   */
  function scheduleEdgeUpdate(state, deps) {
    if (!state.mounted || !state.visible) return;
    if (state.edgeRafId !== null) {
      state.edgeUpdatePending = true;
      return;
    }
    var raf = typeof requestAnimationFrame === 'function'
      ? requestAnimationFrame
      : function (cb) { return setTimeout(cb, 0); };

    state.edgeRafId = raf(function () {
      state.edgeRafId = null;
      state.edgeUpdatePending = false;
      if (!state.mounted) return;
      renderEdges(state, deps);
      if (state.edgeUpdatePending) {
        scheduleEdgeUpdate(state, deps);
      }
    });
  }

  function cancelEdgeUpdate(state) {
    if (state.edgeRafId !== null) {
      if (typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(state.edgeRafId);
      } else {
        clearTimeout(state.edgeRafId);
      }
      state.edgeRafId = null;
      state.edgeUpdatePending = false;
    }
  }

  var api = {
    PARALLEL_EDGE_SPACING: PARALLEL_EDGE_SPACING,
    edgePoint: edgePoint,
    getPortWorldPosition: getPortWorldPosition,
    computeParallelOffset: computeParallelOffset,
    computeQuadraticMidpoint: computeQuadraticMidpoint,
    buildWavyPath: buildWavyPath,
    buildMindmapBranchPath: buildMindmapBranchPath,
    ensureSvgLayer: ensureSvgLayer,
    collectNodeBoxes: collectNodeBoxes,
    computeScaledAnchorY: computeScaledAnchorY,
    renderPortPreview: renderPortPreview,
    renderEdges: renderEdges,
    scheduleEdgeUpdate: scheduleEdgeUpdate,
    cancelEdgeUpdate: cancelEdgeUpdate,
  };

  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.edges = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
