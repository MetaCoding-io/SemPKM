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
        '<marker id="', arrowId, '" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto-start-reverse">',
          '<path d="M0,0 L0,6 L7,3 z" class="spatial-edge-arrow-path"></path>',
        '</marker>',
        '<marker id="', inferredArrowId, '" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto-start-reverse">',
          '<path d="M0,0 L0,6 L7,3 z" class="spatial-edge-arrow-path spatial-edge-arrow-inferred"></path>',
        '</marker>',
        '<marker id="', mirroredArrowId, '" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto-start-reverse">',
          '<path d="M0,0 L0,6 L7,3 z" class="spatial-edge-arrow-path spatial-edge-arrow-mirrored"></path>',
        '</marker>',
        '<marker id="', wikilinkArrowId, '" markerWidth="12" markerHeight="10" refX="12" refY="5" orient="auto-start-reverse" markerUnits="userSpaceOnUse">',
          '<path d="M1,1 L10,5 L1,9 L3.4,5 z" class="spatial-edge-arrow-path spatial-edge-arrow-wikilink"></path>',
        '</marker>',
        '<marker id="', ephemeralArrowId, '" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto-start-reverse">',
          '<path d="M0,0 L0,6 L7,3 z" class="spatial-edge-arrow-path spatial-edge-arrow-ephemeral"></path>',
        '</marker>',
        '<marker id="', annotationArrowId, '" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto-start-reverse">',
          '<path d="M0,0 L0,6 L7,3 z" class="spatial-edge-arrow-path spatial-edge-arrow-annotation"></path>',
        '</marker>',
        '<marker id="', contextWireArrowId, '" markerWidth="11" markerHeight="9" refX="9" refY="4.5" orient="auto-start-reverse" markerUnits="userSpaceOnUse">',
          '<path d="M1,1 L9.5,4.5 L1,8 L3.2,4.5 z" class="spatial-edge-arrow-path spatial-edge-arrow-context-wire"></path>',
        '</marker>',
        '<marker id="', synthesizedArrowId, '" markerWidth="9" markerHeight="8" refX="8" refY="4" orient="auto-start-reverse">',
          '<path d="M0,0.5 L0,7.5 L8,4 z" class="spatial-edge-arrow-path spatial-edge-arrow-synthesized"></path>',
        '</marker>',
        '<marker id="', previewArrowId, '" markerWidth="9" markerHeight="9" refX="8" refY="3.5" orient="auto">',
          '<path d="M0,0 L0,7 L8,3.5 z" class="spatial-edge-arrow-path spatial-edge-arrow-preview"></path>',
        '</marker>',
      '</defs>',
      '<g class="spatial-edges-world" transform="translate(', state.translateX, ' ', state.translateY, ') scale(', state.scale, ')">',
        '<g class="spatial-edges-lines"></g>',
        '<g class="spatial-edges-labels"></g>',
        '<g class="spatial-edges-handles"></g>',
        '<g class="spatial-guides-world"></g>',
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
    state.svgHandlesG = svg.querySelector('.spatial-edges-handles');
    state.svgGuidesG = svg.querySelector('.spatial-guides-world');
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
    var sizeCache = state.nodeSizeCache || {};
    for (var i = 0; i < state.nodes.length; i++) {
      var model = state.nodes[i];
      var el = (state.nodeElements && state.nodeElements.get(model.id))
        || (state.embedElements && state.embedElements.get(model.id));
      var cached = sizeCache[model.id];
      var w = (el && el.offsetWidth)
        ? el.offsetWidth
        : (model.width !== undefined && model.width !== null ? Number(model.width) : (cached ? cached.w : 260));
      var h = (el && el.offsetHeight)
        ? el.offsetHeight
        : (model.height !== undefined && model.height !== null ? Number(model.height) : (cached ? cached.h : 120));
      if (el && el.offsetWidth && el.offsetHeight) {
        sizeCache[model.id] = { w: el.offsetWidth, h: el.offsetHeight };
      }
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
    // A link inside a hidden body (Macro zoom tier, collapsed face) has an
    // all-zero rect; anchoring to it sent the edge far off the board.
    if (!linkRect || (!linkRect.width && !linkRect.height && !linkRect.top && !linkRect.left)) {
      return sourceBox.y + (sourceBox.height || 0) / 2;
    }
    var y = sourceBox.y + ((linkRect.top - nodeRect.top) + (linkRect.height / 2)) / safeScale;
    if (sourceBox.height > 0) {
      y = Math.max(sourceBox.y, Math.min(sourceBox.y + sourceBox.height, y));
    }
    return y;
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
   * Compute nearest side ('top' | 'right' | 'bottom' | 'left') and clamped
   * floating anchor coordinates on a box perimeter relative to a world point.
   */
  function computeNearestSideAnchor(box, worldPoint) {
    if (!box) return { side: 'right', x: 0, y: 0, nx: 1, ny: 0 };
    var cx = box.x + box.width / 2;
    var cy = box.y + box.height / 2;
    var px = worldPoint ? Number(worldPoint.x || 0) : cx;
    var py = worldPoint ? Number(worldPoint.y || 0) : cy;
    var dx = px - cx;
    var dy = py - cy;
    var normX = Math.abs(dx) / Math.max(box.width / 2, 1);
    var normY = Math.abs(dy) / Math.max(box.height / 2, 1);

    var side;
    if (normX >= normY) {
      side = dx >= 0 ? 'right' : 'left';
    } else {
      side = dy >= 0 ? 'bottom' : 'top';
    }
    return Object.assign({ side: side }, getPortWorldPosition(box, side));
  }

  function sampleQuadraticPoint(x1, y1, cx, cy, x2, y2, t) {
    var u = 1 - t;
    return {
      x: u * u * x1 + 2 * u * t * cx + t * t * x2,
      y: u * u * y1 + 2 * u * t * cy + t * t * y2,
    };
  }

  function sampleCubicPoint(x1, y1, cx1, cy1, cx2, cy2, x2, y2, t) {
    var u = 1 - t;
    return {
      x: u * u * u * x1 + 3 * u * u * t * cx1 + 3 * u * t * t * cx2 + t * t * t * x2,
      y: u * u * u * y1 + 3 * u * u * t * cy1 + 3 * u * t * t * cy2 + t * t * t * y2,
    };
  }

  function samplePolylinePoint(pts, t) {
    if (!pts || pts.length === 0) return { x: 0, y: 0 };
    if (pts.length === 1) return { x: pts[0].x, y: pts[0].y };
    var segLens = [];
    var totalLen = 0;
    for (var i = 0; i < pts.length - 1; i++) {
      var len = Math.hypot(pts[i + 1].x - pts[i].x, pts[i + 1].y - pts[i].y);
      segLens.push(len);
      totalLen += len;
    }
    if (totalLen < 0.001) return { x: pts[0].x, y: pts[0].y };
    var target = Math.max(0, Math.min(1, t)) * totalLen;
    var acc = 0;
    for (var j = 0; j < segLens.length; j++) {
      var sl = segLens[j];
      if (acc + sl >= target || j === segLens.length - 1) {
        var frac = sl > 0.001 ? Math.max(0, Math.min(1, (target - acc) / sl)) : 0;
        return {
          x: pts[j].x + (pts[j + 1].x - pts[j].x) * frac,
          y: pts[j].y + (pts[j + 1].y - pts[j].y) * frac,
        };
      }
      acc += sl;
    }
    return { x: pts[pts.length - 1].x, y: pts[pts.length - 1].y };
  }

  function pointsToPathD(pts) {
    if (!pts || pts.length === 0) return '';
    var parts = ['M ' + roundCoord(pts[0].x) + ' ' + roundCoord(pts[0].y)];
    for (var i = 1; i < pts.length; i++) {
      parts.push('L ' + roundCoord(pts[i].x) + ' ' + roundCoord(pts[i].y));
    }
    return parts.join(' ');
  }

  function buildElbowPoints(start, end, fromSide, toSide, waypoints) {
    var x1 = roundCoord(start.x);
    var y1 = roundCoord(start.y);
    var x2 = roundCoord(end.x);
    var y2 = roundCoord(end.y);

    if (Array.isArray(waypoints) && waypoints.length > 0) {
      var all = [{ x: x1, y: y1 }].concat(waypoints).concat([{ x: x2, y: y2 }]);
      var out = [all[0]];
      for (var i = 0; i < all.length - 1; i++) {
        var a = all[i];
        var b = all[i + 1];
        if (Math.abs(a.x - b.x) > 0.5 && Math.abs(a.y - b.y) > 0.5) {
          var horizFirst = i === 0
            ? (fromSide === 'left' || fromSide === 'right' || (!fromSide && Math.abs(b.x - a.x) >= Math.abs(b.y - a.y)))
            : (Math.abs(b.x - a.x) >= Math.abs(b.y - a.y));
          if (horizFirst) {
            out.push({ x: roundCoord(b.x), y: roundCoord(a.y) });
          } else {
            out.push({ x: roundCoord(a.x), y: roundCoord(b.y) });
          }
        }
        out.push({ x: roundCoord(b.x), y: roundCoord(b.y) });
      }
      return out;
    }

    var startHoriz = fromSide ? (fromSide === 'left' || fromSide === 'right') : (Math.abs(x2 - x1) >= Math.abs(y2 - y1));
    var endHoriz = toSide ? (toSide === 'left' || toSide === 'right') : startHoriz;

    if (startHoriz && endHoriz) {
      var midX = roundCoord((x1 + x2) / 2);
      return [
        { x: x1, y: y1 },
        { x: midX, y: y1 },
        { x: midX, y: y2 },
        { x: x2, y: y2 },
      ];
    }
    if (!startHoriz && !endHoriz) {
      var midY = roundCoord((y1 + y2) / 2);
      return [
        { x: x1, y: y1 },
        { x: x1, y: midY },
        { x: x2, y: midY },
        { x: x2, y: y2 },
      ];
    }
    if (startHoriz && !endHoriz) {
      return [
        { x: x1, y: y1 },
        { x: x2, y: y1 },
        { x: x2, y: y2 },
      ];
    }
    return [
      { x: x1, y: y1 },
      { x: x1, y: y2 },
      { x: x2, y: y2 },
    ];
  }

  function buildWaypointsCurveD(x1, y1, x2, y2, waypoints) {
    if (!waypoints || waypoints.length === 0) {
      return 'M ' + roundCoord(x1) + ' ' + roundCoord(y1) + ' L ' + roundCoord(x2) + ' ' + roundCoord(y2);
    }
    if (waypoints.length === 1) {
      // Single waypoint acts as quadratic Bezier curve handle so the curve passes smoothly near it
      var wx = waypoints[0].x;
      var wy = waypoints[0].y;
      var cx = 2 * wx - 0.5 * (x1 + x2);
      var cy = 2 * wy - 0.5 * (y1 + y2);
      return 'M ' + roundCoord(x1) + ' ' + roundCoord(y1) + ' Q ' + roundCoord(cx) + ' ' + roundCoord(cy) + ' ' + roundCoord(x2) + ' ' + roundCoord(y2);
    }
    var pts = [{ x: x1, y: y1 }].concat(waypoints).concat([{ x: x2, y: y2 }]);
    var parts = ['M ' + roundCoord(pts[0].x) + ' ' + roundCoord(pts[0].y)];
    for (var i = 1; i < pts.length - 1; i++) {
      var midX = (pts[i].x + pts[i + 1].x) / 2;
      var midY = (pts[i].y + pts[i + 1].y) / 2;
      parts.push('Q ' + roundCoord(pts[i].x) + ' ' + roundCoord(pts[i].y) + ' ' + roundCoord(midX) + ' ' + roundCoord(midY));
    }
    var last = pts[pts.length - 1];
    parts.push('L ' + roundCoord(last.x) + ' ' + roundCoord(last.y));
    return parts.join(' ');
  }

  function projectPointToSegmentT(p, a, b) {
    var dx = b.x - a.x;
    var dy = b.y - a.y;
    var lenSq = dx * dx + dy * dy;
    if (lenSq < 0.0001) return 0.5;
    var t = ((p.x - a.x) * dx + (p.y - a.y) * dy) / lenSq;
    return Math.max(0.08, Math.min(0.92, t));
  }

  function projectPointToEdgeT(geom, worldPoint) {
    if (!geom || !worldPoint) return 0.5;
    if (geom.kind === 'line') {
      return projectPointToSegmentT(worldPoint, geom.p1, geom.p2);
    }
    if (geom.kind === 'polyline' && Array.isArray(geom.pts) && geom.pts.length >= 2) {
      var bestDist = Infinity;
      var bestT = 0.5;
      var segLens = [];
      var total = 0;
      for (var i = 0; i < geom.pts.length - 1; i++) {
        var len = Math.hypot(geom.pts[i + 1].x - geom.pts[i].x, geom.pts[i + 1].y - geom.pts[i].y);
        segLens.push(len);
        total += len;
      }
      if (total < 0.001) return 0.5;
      var acc = 0;
      for (var j = 0; j < segLens.length; j++) {
        var a = geom.pts[j];
        var b = geom.pts[j + 1];
        var dx = b.x - a.x;
        var dy = b.y - a.y;
        var l2 = dx * dx + dy * dy;
        var localT = l2 > 0.001 ? Math.max(0, Math.min(1, ((worldPoint.x - a.x) * dx + (worldPoint.y - a.y) * dy) / l2)) : 0;
        var px = a.x + dx * localT;
        var py = a.y + dy * localT;
        var d = Math.hypot(worldPoint.x - px, worldPoint.y - py);
        if (d < bestDist) {
          bestDist = d;
          bestT = (acc + localT * segLens[j]) / total;
        }
        acc += segLens[j];
      }
      return Math.max(0.08, Math.min(0.92, bestT));
    }
    if (geom.kind === 'quad' || geom.kind === 'cubic') {
      var bestDistQ = Infinity;
      var bestTQ = 0.5;
      var steps = 24;
      for (var s = 1; s < steps; s++) {
        var t = s / steps;
        var pt = geom.kind === 'quad'
          ? sampleQuadraticPoint(geom.x1, geom.y1, geom.cx, geom.cy, geom.x2, geom.y2, t)
          : sampleCubicPoint(geom.x1, geom.y1, geom.cx1, geom.cy1, geom.cx2, geom.cy2, geom.x2, geom.y2, t);
        var dist = Math.hypot(worldPoint.x - pt.x, worldPoint.y - pt.y);
        if (dist < bestDistQ) {
          bestDistQ = dist;
          bestTQ = t;
        }
      }
      return Math.max(0.08, Math.min(0.92, bestTQ));
    }
    return 0.5;
  }

  function sampleEdgeGeomPoint(geom, t) {
    if (!geom) return { x: 0, y: 0 };
    if (geom.kind === 'line') {
      return {
        x: geom.p1.x + (geom.p2.x - geom.p1.x) * t,
        y: geom.p1.y + (geom.p2.y - geom.p1.y) * t,
      };
    }
    if (geom.kind === 'quad') {
      return sampleQuadraticPoint(geom.x1, geom.y1, geom.cx, geom.cy, geom.x2, geom.y2, t);
    }
    if (geom.kind === 'cubic') {
      return sampleCubicPoint(geom.x1, geom.y1, geom.cx1, geom.cy1, geom.cx2, geom.cy2, geom.x2, geom.y2, t);
    }
    if (geom.kind === 'polyline') {
      return samplePolylinePoint(geom.pts, t);
    }
    return { x: 0, y: 0 };
  }

  /**
   * Compute hidden descendant node IDs from collapsed mind-map branches (cycle-safe).
   */
  function getHiddenIds(state) {
    var hidden = new Set();
    var mmMod = (root && root.SemPKMCanvasMindmap)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.mindmap)
      || null;
    if (mmMod && typeof mmMod.getHiddenNodeIds === 'function') {
      try {
        var res = mmMod.getHiddenNodeIds(state);
        if (res && typeof res.forEach === 'function') {
          res.forEach(function (id) { hidden.add(id); });
        }
      } catch (_) {}
    } else {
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
    }

    var framesMod = (root && root.SemPKMCanvasFrames)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.frames)
      || null;
    if (framesMod && typeof framesMod.getCollapsedFrameHiddenNodeIds === 'function') {
      try {
        var frameHidden = framesMod.getCollapsedFrameHiddenNodeIds(state);
        if (frameHidden && typeof frameHidden.forEach === 'function') {
          frameHidden.forEach(function (id) { hidden.add(id); });
        }
      } catch (_) {}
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
        // Measure the scale actually painted (it differs from state.scale while
        // an eased camera move is in flight) so anchors never drift mid-zoom.
        var paintedScale = (nodeEl.offsetHeight > 0 && nodeRect.height > 0)
          ? (nodeRect.height / nodeEl.offsetHeight)
          : scale;
        var anchorY = computeScaledAnchorY(sourceBox, linkRect, nodeRect, paintedScale);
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

    var lensMod = (root && root.SemPKMCanvasLens)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.lens)
      || null;

    // Combine persisted edges + live markdown/wikilink edges, skipping persisted
    // wikilink edges that already have an active visible anchor-dot edge, hidden edges,
    // or edges filtered out by active Predicate / Provenance Edge Filters.
    var combinedEdges = [];
    for (var sei = 0; sei < state.edges.length; sei++) {
      var persistedEdge = state.edges[sei];
      if (stateMod && typeof stateMod.isEdgeHidden === 'function' && stateMod.isEdgeHidden(state, persistedEdge)) {
        continue;
      }
      if (lensMod && typeof lensMod.isEdgeFilteredOut === 'function' && lensMod.isEdgeFilteredOut(state, persistedEdge)) {
        continue;
      }
      var isPersistedWiki = !!persistedEdge.wikilink || persistedEdge.id.indexOf('wikilink|') === 0;
      if (isPersistedWiki && liveWikilinkPairs[persistedEdge.source + '\u0000' + persistedEdge.target]) {
        continue;
      }
      combinedEdges.push(persistedEdge);
    }
    for (var mei = 0; mei < markdownEdges.length; mei++) {
      if (lensMod && typeof lensMod.isEdgeFilteredOut === 'function' && lensMod.isEdgeFilteredOut(state, markdownEdges[mei])) {
        continue;
      }
      combinedEdges.push(markdownEdges[mei]);
    }

    var linesHtml = [];
    var labelsHtml = [];
    var handlesHtml = [];
    var arrowIds = state.arrowIds || {
      asserted: 'spatial-edge-arrow',
      inferred: 'spatial-edge-arrow-inferred',
      mirrored: 'spatial-edge-arrow-mirrored',
      wikilink: 'spatial-edge-arrow-wikilink',
    };

    var cullingActive = (state.cullingEnabled === true)
      || (state.cullingEnabled !== false && ((state.nodes && state.nodes.length > 40) || !!state.forceCulling));
    var vpWorld = null;
    if (cullingActive && state.viewport) {
      var vpRect = state.viewport.getBoundingClientRect
        ? state.viewport.getBoundingClientRect()
        : { width: 900, height: 600 };
      var vw = vpRect.width > 0 ? vpRect.width : 900;
      var vh = vpRect.height > 0 ? vpRect.height : 600;
      var pad = Math.max(240, 240 / Math.max(0.2, scale));
      vpWorld = {
        minX: (-state.translateX / scale) - pad,
        minY: (-state.translateY / scale) - pad,
        maxX: ((-state.translateX + vw) / scale) + pad,
        maxY: ((-state.translateY + vh) / scale) + pad,
      };
    }

    function isEdgeSelected(eid) {
      return state.selectedEdgeId === eid || !!(state.selectedEdgeIds && state.selectedEdgeIds.has(eid));
    }

    function computeEdgeGeometry(edge, idx, count, isSelfLoop, nx, ny, nodeBoxes) {
      var source = nodeBoxes[edge.source];
      var target = nodeBoxes[edge.target];
      var isContextWire = edge.edgeKind === 'context-wire';
      var isSynthesized = edge.edgeKind === 'synthesized';
      var isMindmapBranch = edge.edgeKind === 'mindmap-branch';
      var isEphemeralLink = edge.edgeKind === 'ephemeral-link';
      var isAnnotation = edge.edgeKind === 'annotation';
      var isMarkdown = !isContextWire && !isSynthesized && !isMindmapBranch && !isEphemeralLink && !isAnnotation
        && (edge.id.indexOf('md|') === 0 || !!edge.wikilink || edge.id.indexOf('wikilink|') === 0 || edge.edgeKind === 'wikilink');

      var routing = edge.routing || '';
      var waypoints = Array.isArray(edge.waypoints) ? edge.waypoints : [];
      var hasWaypoints = waypoints.length > 0;

      var geom = {
        isContextWire: isContextWire,
        isSynthesized: isSynthesized,
        isMindmapBranch: isMindmapBranch,
        isEphemeralLink: isEphemeralLink,
        isAnnotation: isAnnotation,
        isMarkdown: isMarkdown,
        tag: 'path',
        d: '',
        hitD: '',
        x1: 0, y1: 0, x2: 0, y2: 0,
        mx: 0, my: 0,
        addWpX: 0, addWpY: 0,
        dashAttr: '',
        sampleGeom: null,
        bbox: null,
      };

      if (isSelfLoop) {
        var loopSpread = 48 + idx * 32;
        var sx1 = Math.round(source.x + source.width * 0.72);
        var sy1 = Math.round(source.y);
        var sx2 = Math.round(source.x + source.width);
        var sy2 = Math.round(source.y + Math.min(source.height * 0.35, 36));
        var scx = Math.round(source.x + source.width + loopSpread);
        var scy = Math.round(source.y - loopSpread);
        var loopMid = computeQuadraticMidpoint(sx1, sy1, scx, scy, sx2, sy2);
        geom.x1 = sx1; geom.y1 = sy1; geom.x2 = sx2; geom.y2 = sy2;
        geom.mx = Math.round(loopMid.x);
        geom.my = Math.round(loopMid.y) - 6;
        geom.addWpX = Math.round(loopMid.x);
        geom.addWpY = Math.round(loopMid.y);
        geom.d = 'M ' + sx1 + ' ' + sy1 + ' Q ' + scx + ' ' + scy + ' ' + sx2 + ' ' + sy2;
        geom.hitD = geom.d;
        geom.dashAttr = isContextWire ? ' stroke-dasharray="3 5"' : (isMarkdown ? ' stroke-dasharray="7 5"' : '');
        geom.sampleGeom = { kind: 'quad', x1: sx1, y1: sy1, cx: scx, cy: scy, x2: sx2, y2: sy2 };
        geom.bbox = {
          minX: Math.min(sx1, sx2, scx),
          minY: Math.min(sy1, sy2, scy),
          maxX: Math.max(sx1, sx2, scx),
          maxY: Math.max(sy1, sy2, scy),
        };
      } else {
        var start = (typeof edge.anchorX === 'number' && typeof edge.anchorY === 'number')
          ? { x: edge.anchorX, y: edge.anchorY }
          : (edge.fromSide ? getPortWorldPosition(source, edge.fromSide) : edgePoint(source, target));
        var end = edge.toSide ? getPortWorldPosition(target, edge.toSide) : edgePoint(target, source);
        var x1 = Math.round(start.x);
        var y1 = Math.round(start.y);
        var x2 = Math.round(end.x);
        var y2 = Math.round(end.y);
        geom.x1 = x1; geom.y1 = y1; geom.x2 = x2; geom.y2 = y2;

        if (routing === 'elbow') {
          var elbowPts = buildElbowPoints(start, end, edge.fromSide, edge.toSide, waypoints);
          geom.d = pointsToPathD(elbowPts);
          geom.hitD = geom.d;
          geom.sampleGeom = { kind: 'polyline', pts: elbowPts };
          var elbowMid = samplePolylinePoint(elbowPts, 0.5);
          geom.mx = Math.round(elbowMid.x);
          geom.my = Math.round(elbowMid.y) - 10;
          geom.addWpX = Math.round(elbowMid.x);
          geom.addWpY = Math.round(elbowMid.y);
          var eMinX = Infinity, eMinY = Infinity, eMaxX = -Infinity, eMaxY = -Infinity;
          for (var epi = 0; epi < elbowPts.length; epi++) {
            if (elbowPts[epi].x < eMinX) eMinX = elbowPts[epi].x;
            if (elbowPts[epi].y < eMinY) eMinY = elbowPts[epi].y;
            if (elbowPts[epi].x > eMaxX) eMaxX = elbowPts[epi].x;
            if (elbowPts[epi].y > eMaxY) eMaxY = elbowPts[epi].y;
          }
          geom.bbox = { minX: eMinX, minY: eMinY, maxX: eMaxX, maxY: eMaxY };
        } else if (routing === 'straight' && hasWaypoints) {
          var sPts = [{ x: x1, y: y1 }].concat(waypoints).concat([{ x: x2, y: y2 }]);
          geom.d = pointsToPathD(sPts);
          geom.hitD = geom.d;
          geom.sampleGeom = { kind: 'polyline', pts: sPts };
          var sMid = samplePolylinePoint(sPts, 0.5);
          geom.mx = Math.round(sMid.x);
          geom.my = Math.round(sMid.y) - 10;
          geom.addWpX = Math.round(sMid.x);
          geom.addWpY = Math.round(sMid.y);
        } else if (routing === 'straight' && !hasWaypoints) {
          geom.tag = 'line';
          geom.hitD = 'M ' + x1 + ' ' + y1 + ' L ' + x2 + ' ' + y2;
          geom.mx = Math.round((start.x + end.x) / 2);
          geom.my = Math.round((start.y + end.y) / 2) - 10;
          geom.addWpX = Math.round((start.x + end.x) / 2);
          geom.addWpY = Math.round((start.y + end.y) / 2);
          geom.sampleGeom = { kind: 'line', p1: { x: x1, y: y1 }, p2: { x: x2, y: y2 } };
        } else if (hasWaypoints) {
          geom.d = buildWaypointsCurveD(x1, y1, x2, y2, waypoints);
          geom.hitD = geom.d;
          if (waypoints.length === 1) {
            var qcx = 2 * waypoints[0].x - 0.5 * (x1 + x2);
            var qcy = 2 * waypoints[0].y - 0.5 * (y1 + y2);
            geom.sampleGeom = { kind: 'quad', x1: x1, y1: y1, cx: qcx, cy: qcy, x2: x2, y2: y2 };
            var wpMid = computeQuadraticMidpoint(x1, y1, qcx, qcy, x2, y2);
            geom.mx = Math.round(wpMid.x);
            geom.my = Math.round(wpMid.y) - 8;
            geom.addWpX = Math.round(wpMid.x);
            geom.addWpY = Math.round(wpMid.y);
          } else {
            var wPts = [{ x: x1, y: y1 }].concat(waypoints).concat([{ x: x2, y: y2 }]);
            geom.sampleGeom = { kind: 'polyline', pts: wPts };
            var wPolyMid = samplePolylinePoint(wPts, 0.5);
            geom.mx = Math.round(wPolyMid.x);
            geom.my = Math.round(wPolyMid.y) - 8;
            geom.addWpX = Math.round(wPolyMid.x);
            geom.addWpY = Math.round(wPolyMid.y);
          }
        } else if ((isContextWire || isSynthesized) && count === 1 && routing !== 'curved') {
          var wireCurve = buildMindmapBranchPath(source, target);
          geom.d = wireCurve.d;
          geom.hitD = wireCurve.d;
          geom.mx = wireCurve.mx;
          geom.my = wireCurve.my;
          geom.addWpX = wireCurve.mx;
          geom.addWpY = wireCurve.my + 8;
          geom.dashAttr = isContextWire ? ' stroke-dasharray="3 5"' : ' stroke-dasharray="5 4"';
          geom.sampleGeom = { kind: 'line', p1: { x: x1, y: y1 }, p2: { x: x2, y: y2 } };
        } else if (isMindmapBranch && count === 1 && routing !== 'curved') {
          var mmCurve = buildMindmapBranchPath(source, target);
          geom.d = mmCurve.d;
          geom.hitD = mmCurve.d;
          geom.mx = mmCurve.mx;
          geom.my = mmCurve.my;
          geom.addWpX = mmCurve.mx;
          geom.addWpY = mmCurve.my + 8;
          geom.dashAttr = ' stroke-dasharray="6 4"';
          geom.sampleGeom = { kind: 'line', p1: { x: x1, y: y1 }, p2: { x: x2, y: y2 } };
        } else if (isMarkdown) {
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
            geom.mx = Math.round(wMid.x);
            geom.my = Math.round(wMid.y);
            geom.sampleGeom = { kind: 'quad', x1: x1, y1: y1, cx: wCx, cy: wCy, x2: x2, y2: y2 };
          } else {
            geom.mx = Math.round(wChordMidX);
            geom.my = Math.round(wChordMidY) - 18;
            geom.sampleGeom = { kind: 'line', p1: { x: x1, y: y1 }, p2: { x: x2, y: y2 } };
          }
          geom.addWpX = Math.round(wChordMidX);
          geom.addWpY = Math.round(wChordMidY);
          geom.d = wavyD;
          geom.hitD = wavyD;
          geom.dashAttr = ' stroke-dasharray="7 5"';
        } else if (count === 1 && routing !== 'curved') {
          geom.tag = 'line';
          geom.hitD = 'M ' + x1 + ' ' + y1 + ' L ' + x2 + ' ' + y2;
          geom.mx = Math.round((start.x + end.x) / 2);
          geom.my = Math.round((start.y + end.y) / 2) - 10;
          geom.addWpX = Math.round((start.x + end.x) / 2);
          geom.addWpY = Math.round((start.y + end.y) / 2);
          geom.sampleGeom = { kind: 'line', p1: { x: x1, y: y1 }, p2: { x: x2, y: y2 } };
        } else {
          // Symmetric perpendicular fan-out across parallel & bidirectional edges (or single curved edge)
          var offset = count > 1 ? computeParallelOffset(idx, count, PARALLEL_EDGE_SPACING) : 36;
          var chordMidX = (start.x + end.x) / 2;
          var chordMidY = (start.y + end.y) / 2;
          var cx = Math.round(chordMidX + nx * offset * 2);
          var cy = Math.round(chordMidY + ny * offset * 2);
          var mid = computeQuadraticMidpoint(x1, y1, cx, cy, x2, y2);
          geom.mx = Math.round(mid.x);
          geom.my = Math.round(mid.y);
          geom.addWpX = Math.round(mid.x);
          geom.addWpY = Math.round(mid.y);
          geom.d = 'M ' + x1 + ' ' + y1 + ' Q ' + cx + ' ' + cy + ' ' + x2 + ' ' + y2;
          geom.hitD = geom.d;
          geom.dashAttr = isContextWire ? ' stroke-dasharray="3 5"' : (isSynthesized ? ' stroke-dasharray="5 4"' : '');
          geom.sampleGeom = { kind: 'quad', x1: x1, y1: y1, cx: cx, cy: cy, x2: x2, y2: y2 };
          geom.bbox = {
            minX: Math.min(x1, x2, cx),
            minY: Math.min(y1, y2, cy),
            maxX: Math.max(x1, x2, cx),
            maxY: Math.max(y1, y2, cy),
          };
        }

        if (!geom.bbox) {
          geom.bbox = {
            minX: Math.min(x1, x2),
            minY: Math.min(y1, y2),
            maxX: Math.max(x1, x2),
            maxY: Math.max(y1, y2),
          };
          for (var wpi = 0; wpi < waypoints.length; wpi++) {
            if (waypoints[wpi].x < geom.bbox.minX) geom.bbox.minX = waypoints[wpi].x;
            if (waypoints[wpi].y < geom.bbox.minY) geom.bbox.minY = waypoints[wpi].y;
            if (waypoints[wpi].x > geom.bbox.maxX) geom.bbox.maxX = waypoints[wpi].x;
            if (waypoints[wpi].y > geom.bbox.maxY) geom.bbox.maxY = waypoints[wpi].y;
          }
        }
      }

      // Apply custom labelOffset (0..1) along path if specified
      if (typeof edge.labelOffset === 'number' && isFinite(edge.labelOffset) && Math.abs(edge.labelOffset - 0.5) > 0.001 && geom.sampleGeom) {
        var clampedT = Math.max(0.08, Math.min(0.92, edge.labelOffset));
        var labelPt = sampleEdgeGeomPoint(geom.sampleGeom, clampedT);
        geom.mx = Math.round(labelPt.x);
        geom.my = Math.round(labelPt.y) - 8;
      }

      // Offset "+ Add waypoint" handle away from the edge midpoint label pill when labeled
      var hasVisibleLabel = !!(edge.label || (edge.predicate && !isAnnotation) || isContextWire || isMarkdown || isSynthesized);
      if (hasVisibleLabel && geom.sampleGeom) {
        var wpAnchorPt = sampleEdgeGeomPoint(geom.sampleGeom, 0.16);
        geom.addWpX = Math.round(wpAnchorPt.x);
        geom.addWpY = Math.round(wpAnchorPt.y);
      }

      if (!geom.dashAttr && edge.styleAttributes && edge.styleAttributes.path === 'dashed') {
        geom.dashAttr = ' stroke-dasharray="6 4"';
      } else if (!geom.dashAttr && isAnnotation) {
        geom.dashAttr = ' stroke-dasharray="6 4"';
      }

      return geom;
    }

    function canUpgradeAnnotationEdge(edge) {
      if (!edge || edge.edgeKind !== 'annotation') return false;
      var src = findNode(edge.source);
      var tgt = findNode(edge.target);
      return !!(src && tgt && src.uri && tgt.uri && src.storage !== 'ephemeral' && tgt.storage !== 'ephemeral');
    }

    // Group renderable edges by canonical unordered node pair [min(src,tgt), max(src,tgt)]
    var macroClustered = state._macroClusteredNodeIds || null;
    var pairGroups = Object.create(null);
    var pairOrder = [];
    for (var ei = 0; ei < combinedEdges.length; ei++) {
      var candidate = combinedEdges[ei];
      if (hiddenIds.has(candidate.source) || hiddenIds.has(candidate.target)) continue;
      if (candidate.id !== state.selectedEdgeId && macroClustered && macroClustered.has(candidate.source) && macroClustered.has(candidate.target)) continue;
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

    var renderedEdgeCount = 0;
    var culledEdgeCount = 0;
    state._lastEdgeGeom = Object.create(null);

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
        var geom = computeEdgeGeometry(edge, idx, count, isSelfLoop, nx, ny, nodeBoxes);
        state._lastEdgeGeom[edge.id] = geom;

        var selected = isEdgeSelected(edge.id);
        if (vpWorld && !selected && geom.bbox) {
          var intersectsVp = !(
            geom.bbox.maxX < vpWorld.minX ||
            geom.bbox.minX > vpWorld.maxX ||
            geom.bbox.maxY < vpWorld.minY ||
            geom.bbox.minY > vpWorld.maxY
          );
          if (!intersectsVp) {
            culledEdgeCount++;
            continue;
          }
        }
        renderedEdgeCount++;

        var lineClasses = ['spatial-edge-line'];
        if (selected) lineClasses.push('is-edge-selected');
        if (edge.tentative) lineClasses.push('spatial-edge-tentative');
        var markerArrowId = arrowIds.asserted;

        if (geom.isContextWire) {
          lineClasses.push('spatial-edge-context-wire');
          markerArrowId = arrowIds.contextWire || arrowIds.asserted;
        } else if (geom.isSynthesized) {
          lineClasses.push('spatial-edge-synthesized');
          markerArrowId = arrowIds.synthesized || arrowIds.contextWire || arrowIds.asserted;
        } else if (geom.isMindmapBranch) {
          lineClasses.push('spatial-edge-mindmap');
          markerArrowId = arrowIds.ephemeral || arrowIds.asserted;
        } else if (geom.isEphemeralLink) {
          lineClasses.push('spatial-edge-ephemeral');
          markerArrowId = arrowIds.ephemeral || arrowIds.asserted;
        } else if (geom.isAnnotation) {
          lineClasses.push('spatial-edge-annotation');
          markerArrowId = arrowIds.annotation || arrowIds.ephemeral || arrowIds.asserted;
        } else if (geom.isMarkdown) {
          lineClasses.push('spatial-edge-line-markdown', 'spatial-edge-wikilink');
          markerArrowId = arrowIds.wikilink || arrowIds.asserted;
        } else if (edge.inferred || edge.edgeKind === 'rdf-inferred') {
          lineClasses.push('spatial-edge-line-inferred');
          markerArrowId = arrowIds.inferred;
        } else if (edge.mirrored) {
          lineClasses.push('spatial-edge-line-mirrored');
          markerArrowId = arrowIds.mirrored;
        }

        var markerAttr = '';
        if (edge.arrowheads === 'none') {
          markerAttr = '';
        } else if (edge.arrowheads === 'both') {
          markerAttr = ' marker-start="url(#' + markerArrowId + ')" marker-end="url(#' + markerArrowId + ')"';
        } else if (edge.arrowheads === 'end') {
          markerAttr = ' marker-end="url(#' + markerArrowId + ')"';
        } else if (geom.isAnnotation) {
          if (edge.toEnd !== 'none') {
            markerAttr += ' marker-end="url(#' + markerArrowId + ')"';
          }
          if (edge.fromEnd === 'arrow') {
            markerAttr += ' marker-start="url(#' + markerArrowId + ')"';
          }
        } else if (!geom.isMindmapBranch) {
          markerAttr = ' marker-end="url(#' + markerArrowId + ')"';
        }

        var edgeStyleParts = [];
        if (edge.color && stateMod && typeof stateMod.resolveCanvasColorCss === 'function') {
          var resolvedEdgeColor = stateMod.resolveCanvasColorCss(edge.color);
          if (resolvedEdgeColor) {
            edgeStyleParts.push('stroke:' + resolvedEdgeColor);
          }
        }
        var lensEdgeStyle = (state._lensEdgeStyles && state._lensEdgeStyles[edge.id]) || null;
        if (lensEdgeStyle) {
          if (lensEdgeStyle.color) edgeStyleParts.push('stroke:' + lensEdgeStyle.color);
          if (typeof lensEdgeStyle.opacity === 'number') edgeStyleParts.push('opacity:' + lensEdgeStyle.opacity);
          if (lensEdgeStyle.edgeStyle === 'dashed') geom.dashAttr = ' stroke-dasharray="6 4"';
          else if (lensEdgeStyle.edgeStyle === 'dotted') geom.dashAttr = ' stroke-dasharray="2 4"';
          else if (lensEdgeStyle.edgeStyle === 'solid') geom.dashAttr = '';
          else if (lensEdgeStyle.edgeStyle === 'bold') edgeStyleParts.push('stroke-width:3px');
          else if (lensEdgeStyle.edgeStyle === 'muted') edgeStyleParts.push('opacity:0.35');
        }
        var edgeColorAttr = edgeStyleParts.length > 0 ? (' style="' + escapeHtml(edgeStyleParts.join(';')) + '"') : '';

        var safeEdgeId = escapeHtml(edge.id);
        var mx = geom.mx;
        var my = geom.my;

        // Wide transparent hit-test corridor (>= 14px, pointer-events: stroke)
        if (geom.hitD) {
          linesHtml.push(
            '<path class="spatial-edge-hit" data-edge-id="', safeEdgeId,
            '" fill="none" stroke="transparent" stroke-width="16" pointer-events="stroke" d="', geom.hitD, '"></path>'
          );
        }

        if (geom.tag === 'line') {
          linesHtml.push(
            '<line class="', lineClasses.join(' '), '" data-edge-id="', safeEdgeId,
            '"', geom.dashAttr || '', ' x1="', geom.x1, '" y1="', geom.y1, '" x2="', geom.x2, '" y2="', geom.y2, '"',
            edgeColorAttr, markerAttr, '></line>'
          );
        } else {
          linesHtml.push(
            '<path class="', lineClasses.join(' '), '" data-edge-id="', safeEdgeId,
            '" fill="none"', geom.dashAttr, ' d="', geom.d, '"',
            edgeColorAttr, markerAttr, '></path>'
          );
        }

        var humanizeEdgeLabelText = function (raw) {
          var s = String(raw || '').trim();
          if (!s) return '';
          if (/^(urn:|https?:\/\/)/i.test(s)) {
            var frag = s.split('#').pop();
            frag = frag.split('/').pop();
            frag = frag.split(':').pop();
            frag = frag.replace(/[_-]+/g, ' ').replace(/([a-z0-9])([A-Z])/g, '$1 $2').trim();
            return frag || s;
          }
          return s;
        };

        var labelSelCls = selected ? ' is-edge-selected' : '';
        var displayEdgeLabel = humanizeEdgeLabelText(edge.label || (edge.predicate && !geom.isAnnotation ? edge.predicate : ''));
        if (geom.isContextWire) {
          var cwPillText = humanizeEdgeLabelText(edge.label) || 'context wire';
          var cwPillW = Math.max(72, cwPillText.length * 6.5 + 16);
          var cwPillH = 18;
          var cwPillX = Math.round(mx - cwPillW / 2);
          var cwPillY = Math.round(my - cwPillH / 2);
          labelsHtml.push(
            '<g class="spatial-edge-pill spatial-edge-pill-context-wire', labelSelCls, '" data-edge-id="', safeEdgeId, '">',
              '<rect class="spatial-edge-pill-bg spatial-edge-pill-bg-context-wire" x="', cwPillX, '" y="', cwPillY, '" width="', cwPillW, '" height="', cwPillH, '" rx="9" ry="9"></rect>',
              '<text class="spatial-edge-label spatial-edge-label-context-wire" data-edge-id="', safeEdgeId, '" x="', mx, '" y="', my, '">', escapeHtml(cwPillText), '</text>',
            '</g>'
          );
        } else if (geom.isMarkdown) {
          var pillText = '[[link]]';
          var pillW = 56;
          var pillH = 18;
          var pillX = Math.round(mx - pillW / 2);
          var pillY = Math.round(my - pillH / 2);
          labelsHtml.push(
            '<g class="spatial-edge-pill spatial-edge-pill-wikilink', labelSelCls, '" data-edge-id="', safeEdgeId, '">',
              '<rect class="spatial-edge-pill-bg" x="', pillX, '" y="', pillY, '" width="', pillW, '" height="', pillH, '" rx="9" ry="9"></rect>',
              '<text class="spatial-edge-label spatial-edge-label-wikilink" data-edge-id="', safeEdgeId, '" x="', mx, '" y="', my, '">', pillText, '</text>',
            '</g>'
          );
        } else if (geom.isSynthesized) {
          var synText = humanizeEdgeLabelText(edge.label) || 'synthesized';
          var synW = Math.max(54, synText.length * 6.4 + 14);
          var synH = 18;
          labelsHtml.push(
            '<g class="spatial-edge-pill spatial-edge-pill-default', labelSelCls, '" data-edge-id="', safeEdgeId, '">',
              '<rect class="spatial-edge-pill-bg spatial-edge-pill-bg-default" x="', Math.round(mx - synW / 2), '" y="', Math.round(my - synH / 2), '" width="', synW, '" height="', synH, '" rx="9" ry="9"></rect>',
              '<text class="spatial-edge-label spatial-edge-label-synthesized', labelSelCls, '" data-edge-id="', safeEdgeId, '" x="', mx, '" y="', my, '">', escapeHtml(synText), '</text>',
            '</g>'
          );
        } else if (displayEdgeLabel) {
          var labelClass = 'spatial-edge-label' + (edge.inferred ? ' spatial-edge-label-inferred' : (edge.mirrored ? ' spatial-edge-label-mirrored' : (geom.isAnnotation ? ' spatial-edge-label-annotation' : ''))) + labelSelCls;
          var pillBgClass = 'spatial-edge-pill-bg spatial-edge-pill-bg-default' + (edge.inferred ? ' spatial-edge-pill-bg-inferred' : '');
          var lblW = Math.max(44, Math.min(220, displayEdgeLabel.length * 6.5 + 14));
          var lblH = 18;
          labelsHtml.push(
            '<g class="spatial-edge-pill spatial-edge-pill-default', labelSelCls, '" data-edge-id="', safeEdgeId, '">',
              '<rect class="', pillBgClass, '" x="', Math.round(mx - lblW / 2), '" y="', Math.round(my - lblH / 2), '" width="', lblW, '" height="', lblH, '" rx="9" ry="9"></rect>',
              '<text class="', labelClass, '" data-edge-id="', safeEdgeId, '" x="', mx, '" y="', my, '">', escapeHtml(displayEdgeLabel), '</text>',
            '</g>'
          );
        }

        if (selected && !geom.isMarkdown && canUpgradeAnnotationEdge(edge)) {
          var upgradeY = displayEdgeLabel ? (my + 26) : my;
          labelsHtml.push(
            '<g class="spatial-edge-upgrade-pill" data-edge-id="', safeEdgeId,
            '" data-action="upgrade-annotation" role="button" tabindex="0" transform="translate(', mx, ',', upgradeY, ')">',
              '<rect class="spatial-edge-upgrade-bg" x="-78" y="-11" width="156" height="22" rx="11" ry="11"></rect>',
              '<text class="spatial-edge-upgrade-text" x="0" y="0">Upgrade to Relationship</text>',
            '</g>'
          );
        }

        // Interactive handles for selected edges (endpoint reconnect + waypoints)
        if (selected && !geom.isMarkdown && !isSelfLoop) {
          handlesHtml.push(
            '<circle class="spatial-edge-endpoint-handle" data-edge-id="', safeEdgeId,
            '" data-end="source" cx="', geom.x1, '" cy="', geom.y1, '" r="6"></circle>',
            '<circle class="spatial-edge-endpoint-handle" data-edge-id="', safeEdgeId,
            '" data-end="target" cx="', geom.x2, '" cy="', geom.y2, '" r="6"></circle>'
          );
          var wps = Array.isArray(edge.waypoints) ? edge.waypoints : [];
          for (var wi = 0; wi < wps.length; wi++) {
            handlesHtml.push(
              '<circle class="spatial-edge-waypoint-handle" data-edge-id="', safeEdgeId,
              '" data-wp-idx="', wi, '" cx="', Math.round(wps[wi].x), '" cy="', Math.round(wps[wi].y), '" r="5.5"></circle>'
            );
          }
          handlesHtml.push(
            '<circle class="spatial-edge-add-wp-handle" data-edge-id="', safeEdgeId,
            '" data-wp-x="', geom.addWpX, '" data-wp-y="', geom.addWpY,
            '" cx="', geom.addWpX, '" cy="', geom.addWpY, '" r="4.5"></circle>'
          );
        }
      }
    }

    if (!state.cullingStats) state.cullingStats = {};
    state.cullingStats.totalEdges = combinedEdges.length;
    state.cullingStats.renderedEdges = renderedEdgeCount;
    state.cullingStats.culledEdges = culledEdgeCount;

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
    if (state.svgHandlesG) state.svgHandlesG.innerHTML = handlesHtml.join('');
    if (state.svgAnchorsG) state.svgAnchorsG.innerHTML = anchorDotsHtml.join('');
    if (state.portDrag) renderPortPreview(state);
  }

  /**
   * Incremental O(degree) SVG edge update during drag on large boards (>40 edges).
   * Updates only edges incident to the dragged node(s) in-place; falls back to
   * full renderEdges() if any incident edge isn't simple or lacks cached DOM nodes.
   */
  function updateIncidentEdgesFast(state, deps) {
    if (!state || !state.svgLinesG || !state.nodeDragId || !state._lastEdgeGeom) return false;
    var draggedIds = Object.create(null);
    draggedIds[state.nodeDragId] = true;
    if (Array.isArray(state.multiDragInitialPositions)) {
      for (var mi = 0; mi < state.multiDragInitialPositions.length; mi++) {
        draggedIds[state.multiDragInitialPositions[mi].id] = true;
      }
    }
    var boxes = collectNodeBoxes(state);
    var edges = state.edges || [];
    for (var i = 0; i < edges.length; i++) {
      var e = edges[i];
      if (!e || (!draggedIds[e.source] && !draggedIds[e.target])) continue;
      if (e.source === e.target || e.routing === 'elbow' || (Array.isArray(e.waypoints) && e.waypoints.length > 0)) {
        return false;
      }
      var src = boxes[e.source];
      var tgt = boxes[e.target];
      if (!src || !tgt) continue;
      var lineEl = null;
      var hitEl = null;
      var labelEl = null;
      var children = state.svgLinesG.children || [];
      for (var ci = 0; ci < children.length; ci++) {
        var ch = children[ci];
        if (ch.getAttribute && ch.getAttribute('data-edge-id') === e.id) {
          if (ch.classList && ch.classList.contains('spatial-edge-hit')) hitEl = ch;
          else if (ch.classList && ch.classList.contains('spatial-edge-line')) lineEl = ch;
        }
      }
      if (!lineEl || lineEl.tagName.toLowerCase() !== 'line') return false;
      var start = e.fromSide ? getPortWorldPosition(src, e.fromSide) : edgePoint(src, tgt);
      var end = e.toSide ? getPortWorldPosition(tgt, e.toSide) : edgePoint(tgt, src);
      var x1 = Math.round(start.x);
      var y1 = Math.round(start.y);
      var x2 = Math.round(end.x);
      var y2 = Math.round(end.y);
      lineEl.setAttribute('x1', String(x1));
      lineEl.setAttribute('y1', String(y1));
      lineEl.setAttribute('x2', String(x2));
      lineEl.setAttribute('y2', String(y2));
      if (hitEl) {
        hitEl.setAttribute('d', 'M ' + x1 + ' ' + y1 + ' L ' + x2 + ' ' + y2);
      }
      if (state.svgLabelsG && state.svgLabelsG.children) {
        var lChildren = state.svgLabelsG.children;
        for (var li = 0; li < lChildren.length; li++) {
          var lc = lChildren[li];
          if (lc.getAttribute && lc.getAttribute('data-edge-id') === e.id) {
            labelEl = lc;
            break;
          }
        }
        if (labelEl && labelEl.tagName.toLowerCase() === 'text') {
          var t = (typeof e.labelOffset === 'number' && isFinite(e.labelOffset)) ? Math.max(0.08, Math.min(0.92, e.labelOffset)) : 0.5;
          var mx = Math.round(x1 + (x2 - x1) * t);
          var my = Math.round(y1 + (y2 - y1) * t) - 10;
          labelEl.setAttribute('x', String(mx));
          labelEl.setAttribute('y', String(my));
        }
      }
    }
    return true;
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
      if (state.nodeDragId && state.edges && state.edges.length > 40 && updateIncidentEdgesFast(state, deps)) {
        // fast incremental update succeeded
      } else {
        renderEdges(state, deps);
      }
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

  function canUpgradeAnnotationEdgeForState(state, edge, stateMod) {
    if (!state || !edge || edge.edgeKind !== 'annotation') return false;
    var findFn = (stateMod && typeof stateMod.findNode === 'function')
      ? function (id) { return stateMod.findNode(state, id); }
      : function (id) {
        var nodes = state.nodes || [];
        for (var i = 0; i < nodes.length; i++) {
          if (nodes[i] && nodes[i].id === id) return nodes[i];
        }
        return null;
      };
    var src = findFn(edge.source);
    var tgt = findFn(edge.target);
    return !!(src && tgt && src.uri && tgt.uri && src.storage !== 'ephemeral' && tgt.storage !== 'ephemeral');
  }

  var api = {
    PARALLEL_EDGE_SPACING: PARALLEL_EDGE_SPACING,
    edgePoint: edgePoint,
    getPortWorldPosition: getPortWorldPosition,
    computeNearestSideAnchor: computeNearestSideAnchor,
    computeParallelOffset: computeParallelOffset,
    computeQuadraticMidpoint: computeQuadraticMidpoint,
    sampleQuadraticPoint: sampleQuadraticPoint,
    sampleCubicPoint: sampleCubicPoint,
    samplePolylinePoint: samplePolylinePoint,
    sampleEdgeGeomPoint: sampleEdgeGeomPoint,
    projectPointToEdgeT: projectPointToEdgeT,
    buildElbowPoints: buildElbowPoints,
    buildWavyPath: buildWavyPath,
    buildMindmapBranchPath: buildMindmapBranchPath,
    ensureSvgLayer: ensureSvgLayer,
    collectNodeBoxes: collectNodeBoxes,
    computeScaledAnchorY: computeScaledAnchorY,
    renderPortPreview: renderPortPreview,
    canUpgradeAnnotationEdge: canUpgradeAnnotationEdgeForState,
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
