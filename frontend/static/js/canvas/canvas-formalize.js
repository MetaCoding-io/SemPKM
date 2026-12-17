/**
 * SemPKM Spatial Canvas — Incremental Formalization, Narrative Trails,
 * Snapshots, Linearize, Outline-to-Tree & Discourse Pack (NG-4 / Pillars D & E)
 *
 * Exposes window.SemPKMCanvasFormalize (and __SemPKMCanvasModules.formalize / module.exports).
 */
(function (root) {
  'use strict';

  var GRID = 24;
  var DEFAULT_CARD_W = 260;
  var DEFAULT_CARD_H = 140;

  var SVG_X = '<svg class="spatial-icon spatial-icon-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

  var DISCOURSE_PROTO_SHAPES = [
    { role: 'question', label: 'Question', shape: 'ellipse', color: '6', typeIri: 'urn:sempkm:vocab:Question' },
    { role: 'claim', label: 'Claim', shape: 'rounded', color: '5', typeIri: 'urn:sempkm:vocab:Claim' },
    { role: 'evidence', label: 'Evidence', shape: 'rectangle', color: '4', typeIri: 'urn:sempkm:vocab:Evidence' },
    { role: 'source', label: 'Source', shape: 'document', color: '2', typeIri: 'urn:sempkm:vocab:Source' },
  ];

  var DISCOURSE_ARROW_PRESETS = [
    { id: 'supports', label: 'supports', color: '#10b981', predicate: 'urn:sempkm:vocab:supports' },
    { id: 'opposes', label: 'opposes', color: '#ef4444', predicate: 'urn:sempkm:vocab:opposes' },
    { id: 'informs', label: 'informs', color: '#3b82f6', predicate: 'urn:sempkm:vocab:informs' },
  ];

  var EXTRACT_PROPERTY_PRESETS = [
    { path: 'http://purl.org/dc/terms/description', label: 'Description', datatype: 'xsd:string' },
    { path: 'urn:sempkm:model:basic-pkm:status', label: 'Status', datatype: 'xsd:string' },
    { path: 'http://purl.org/dc/terms/date', label: 'Date', datatype: 'xsd:date' },
    { path: 'urn:sempkm:model:basic-pkm:tags', label: 'Tags', datatype: 'xsd:string' },
    { path: 'http://purl.org/dc/terms/source', label: 'Source', datatype: 'xsd:anyURI' },
    { path: 'urn:sempkm:model:basic-pkm:priority', label: 'Priority', datatype: 'xsd:string' },
  ];

  function snap(val) {
    return Math.round(Number(val || 0) / GRID) * GRID;
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function deepClone(obj) {
    try {
      return JSON.parse(JSON.stringify(obj));
    } catch (_) {
      return obj;
    }
  }

  function getApiFetch() {
    if (typeof root.apiFetch === 'function') return root.apiFetch;
    if (typeof fetch === 'function') return fetch;
    return function () { return Promise.reject(new Error('fetch unavailable')); };
  }

  function showToast(msg, opts) {
    if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
      try { root.SemPKM.showToast(msg, opts); } catch (_) {}
    }
  }

  function getCanvasId(state) {
    return (state && (state.currentSessionId || state.canvasId)) || 'default';
  }

  function isEphemeralNode(node) {
    if (!node) return false;
    var s = String(node.storage || '').toLowerCase();
    var nt = String(node.nodeType || '').toLowerCase();
    if (s === 'ephemeral') return true;
    if (nt === 'shape' || nt === 'text' || nt === 'sticky' || nt === 'mindmap' || nt === 'file' || nt === 'link' || nt === 'image') {
      return !node.uri;
    }
    return !node.uri && !(String(node.id || '').indexOf('urn:') === 0 || String(node.id || '').indexOf('http://') === 0 || String(node.id || '').indexOf('https://') === 0);
  }

  function dismissActivePopover() {
    if (root.__sempkmActiveCanvasPopover && typeof root.__sempkmActiveCanvasPopover.close === 'function') {
      try { root.__sempkmActiveCanvasPopover.close(); } catch (_) {}
    }
  }

  function registerActivePopover(el, closeFn) {
    dismissActivePopover();
    root.__sempkmActiveCanvasPopover = { el: el, close: closeFn };
  }

  function positionPopover(popover, anchorEl, widthPx) {
    var w = widthPx || 380;
    var rect = (anchorEl && typeof anchorEl.getBoundingClientRect === 'function')
      ? anchorEl.getBoundingClientRect()
      : { left: 200, right: 280, top: 72, bottom: 72, width: 80 };
    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    var estH = 460;
    var isLeftRail = (rect.width > 0 && rect.width <= 52 && rect.left < 400 && rect.top > 50);
    var left = isLeftRail
      ? Math.min(vw - w - 12, Math.round((rect.right || 64) + 10))
      : Math.max(12, Math.min(vw - w - 12, Math.round(rect.left || 200)));
    var top = isLeftRail
      ? Math.max(12, Math.min(vh - estH - 16, Math.round((rect.top || 120) - 16)))
      : (rect.top > vh * 0.62
        ? Math.max(12, Math.round(rect.top - estH - 10))
        : Math.max(12, Math.min(vh - estH - 16, Math.round((rect.bottom || 72) + 6))));
    popover.style.position = 'fixed';
    popover.style.left = left + 'px';
    popover.style.top = top + 'px';
  }

  function attachModalDismiss(popover, anchorEl, closeFn) {
    function onOutside(e) {
      if (popover.contains && popover.contains(e.target)) return;
      if (anchorEl && anchorEl.contains && anchorEl.contains(e.target)) return;
      closeFn();
    }
    function onKey(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        closeFn();
      }
    }
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKey, true);
    return function () {
      document.removeEventListener('pointerdown', onOutside, true);
      document.removeEventListener('keydown', onKey, true);
    };
  }

  function serializeDoc(state) {
    var stMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.state;
    if (stMod && typeof stMod.getDocument === 'function') {
      return stMod.getDocument(state);
    }
    return {
      nodes: state.nodes || [],
      edges: state.edges || [],
      frames: state.frames || [],
      trails: state.trails || [],
    };
  }

  function getSelectedOrFrameDraftNodes(state, frameId) {
    var nodes = Array.isArray(state.nodes) ? state.nodes : [];
    var framesMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.frames;
    if (frameId && framesMod && typeof framesMod.getEnclosedNodes === 'function') {
      var fr = null;
      for (var fi = 0; fi < (state.frames || []).length; fi++) {
        if (state.frames[fi].id === frameId) { fr = state.frames[fi]; break; }
      }
      if (fr) {
        return framesMod.getEnclosedNodes(state, fr).filter(function (n) { return isEphemeralNode(n); });
      }
    }
    var selectedIds = new Set();
    if (state.selectedNodeId) selectedIds.add(state.selectedNodeId);
    if (state.selectedNodeIds && typeof state.selectedNodeIds.forEach === 'function') {
      state.selectedNodeIds.forEach(function (id) { selectedIds.add(id); });
    }
    if (selectedIds.size > 0) {
      return nodes.filter(function (n) { return selectedIds.has(n.id) && isEphemeralNode(n); });
    }
    return nodes.filter(function (n) { return isEphemeralNode(n); });
  }

  // ------------------------------------------------------------------
  // 1. Structure Lens (Pillar D)
  // ------------------------------------------------------------------

  function detectStructuresLocal(state) {
    var nodes = (state && Array.isArray(state.nodes))
      ? state.nodes.filter(function (n) { return n && n.id && !n.pinned; })
      : [];
    if (nodes.length < 2) return [];
    var edges = (state && Array.isArray(state.edges)) ? state.edges : [];
    var pairSet = Object.create(null);
    for (var ei = 0; ei < edges.length; ei++) {
      pairSet[edges[ei].source + '->' + edges[ei].target] = true;
      pairSet[edges[ei].target + '->' + edges[ei].source] = true;
    }
    var byId = Object.create(null);
    for (var ni = 0; ni < nodes.length; ni++) byId[nodes[ni].id] = nodes[ni];

    function bbox(n) {
      return {
        x: Number(n.x || 0),
        y: Number(n.y || 0),
        w: Number(n.width || DEFAULT_CARD_W),
        h: Number(n.height || DEFAULT_CARD_H),
      };
    }

    function boundsOf(list) {
      var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      for (var i = 0; i < list.length; i++) {
        var b = bbox(list[i]);
        if (b.x < minX) minX = b.x;
        if (b.y < minY) minY = b.y;
        if (b.x + b.w > maxX) maxX = b.x + b.w;
        if (b.y + b.h > maxY) maxY = b.y + b.h;
      }
      return {
        x: snap(minX - 24),
        y: snap(minY - 48),
        width: snap((maxX - minX) + 48),
        height: snap((maxY - minY) + 72),
      };
    }

    function buildProposedEdges(ids) {
      var out = [];
      for (var i = 0; i < ids.length - 1; i++) {
        var s = ids[i], t = ids[i + 1];
        if (pairSet[s + '->' + t]) continue;
        var bothRdf = !isEphemeralNode(byId[s]) && !isEphemeralNode(byId[t]);
        out.push({
          source: s,
          target: t,
          predicate: bothRdf ? 'http://purl.org/dc/terms/references' : null,
          label: bothRdf ? 'references' : 'next',
          edgeKind: bothRdf ? 'rdf-asserted' : 'annotation',
        });
      }
      return out;
    }

    var candidates = [];
    var used = Object.create(null);
    var sortedX = nodes.slice().sort(function (a, b) {
      return (a.x - b.x) || (a.y - b.y);
    });
    var vIdx = 0;
    for (var ai = 0; ai < sortedX.length; ai++) {
      var anchor = sortedX[ai];
      if (used[anchor.id]) continue;
      var ab = bbox(anchor);
      var acx = ab.x + ab.w / 2;
      var col = [anchor];
      for (var oi = 0; oi < sortedX.length; oi++) {
        var other = sortedX[oi];
        if (other.id === anchor.id || used[other.id]) continue;
        var ob = bbox(other);
        var ocx = ob.x + ob.w / 2;
        if (Math.abs(ob.x - ab.x) <= 48 || Math.abs(ocx - acx) <= 48) {
          col.push(other);
        }
      }
      col.sort(function (a, b) { return a.y - b.y; });
      var run = [col[0]];
      for (var ri = 1; ri < col.length; ri++) {
        var prevB = bbox(run[run.length - 1]);
        var curB = bbox(col[ri]);
        var gap = curB.y - (prevB.y + prevB.h);
        if (gap >= -24 && gap <= 120) {
          run.push(col[ri]);
        } else {
          if (run.length >= 3) {
            vIdx++;
            var ids = run.map(function (n) { return n.id; });
            ids.forEach(function (id) { used[id] = true; });
            candidates.push({
              id: 'struct_v_' + vIdx,
              kind: run.length >= 4 ? 'spatial_list' : 'vertical_stack',
              label: (run.length >= 4 ? 'Spatial List' : 'Vertical Stack') + ' (' + run.length + ' cards)',
              nodeIds: ids,
              bounds: boundsOf(run),
              suggestedFrameTitle: 'List Group ' + vIdx,
              suggestedPredicate: 'http://purl.org/dc/terms/references',
              proposedEdges: buildProposedEdges(ids),
              suggestedActions: ['frame', 'ordering', 'edge.create'],
            });
          }
          run = [col[ri]];
        }
      }
      if (run.length >= 3) {
        vIdx++;
        var idsLast = run.map(function (n) { return n.id; });
        idsLast.forEach(function (id) { used[id] = true; });
        candidates.push({
          id: 'struct_v_' + vIdx,
          kind: run.length >= 4 ? 'spatial_list' : 'vertical_stack',
          label: (run.length >= 4 ? 'Spatial List' : 'Vertical Stack') + ' (' + run.length + ' cards)',
          nodeIds: idsLast,
          bounds: boundsOf(run),
          suggestedFrameTitle: 'List Group ' + vIdx,
          suggestedPredicate: 'http://purl.org/dc/terms/references',
          proposedEdges: buildProposedEdges(idsLast),
          suggestedActions: ['frame', 'ordering', 'edge.create'],
        });
      }
    }

    // Horizontal stacks
    var sortedY = nodes.slice().sort(function (a, b) {
      return (a.y - b.y) || (a.x - b.x);
    });
    var hIdx = 0;
    for (var hai = 0; hai < sortedY.length; hai++) {
      var hAnchor = sortedY[hai];
      if (used[hAnchor.id]) continue;
      var hab = bbox(hAnchor);
      var hacy = hab.y + hab.h / 2;
      var row = [hAnchor];
      for (var hoi = 0; hoi < sortedY.length; hoi++) {
        var hOther = sortedY[hoi];
        if (hOther.id === hAnchor.id || used[hOther.id]) continue;
        var hob = bbox(hOther);
        var hocy = hob.y + hob.h / 2;
        if (Math.abs(hob.y - hab.y) <= 48 || Math.abs(hocy - hacy) <= 48) {
          row.push(hOther);
        }
      }
      row.sort(function (a, b) { return a.x - b.x; });
      var hRun = [row[0]];
      for (var hri = 1; hri < row.length; hri++) {
        var hp = bbox(hRun[hRun.length - 1]);
        var hc = bbox(row[hri]);
        var hGap = hc.x - (hp.x + hp.w);
        if (hGap >= -24 && hGap <= 144) {
          hRun.push(row[hri]);
        } else {
          if (hRun.length >= 3) {
            hIdx++;
            var hIds = hRun.map(function (n) { return n.id; });
            hIds.forEach(function (id) { used[id] = true; });
            candidates.push({
              id: 'struct_h_' + hIdx,
              kind: 'horizontal_stack',
              label: 'Horizontal Stack (' + hRun.length + ' cards)',
              nodeIds: hIds,
              bounds: boundsOf(hRun),
              suggestedFrameTitle: 'Row Stack ' + hIdx,
              suggestedPredicate: 'http://purl.org/dc/terms/references',
              proposedEdges: buildProposedEdges(hIds),
              suggestedActions: ['frame', 'ordering', 'edge.create'],
            });
          }
          hRun = [row[hri]];
        }
      }
      if (hRun.length >= 3) {
        hIdx++;
        var hIdsLast = hRun.map(function (n) { return n.id; });
        hIdsLast.forEach(function (id) { used[id] = true; });
        candidates.push({
          id: 'struct_h_' + hIdx,
          kind: 'horizontal_stack',
          label: 'Horizontal Stack (' + hRun.length + ' cards)',
          nodeIds: hIdsLast,
          bounds: boundsOf(hRun),
          suggestedFrameTitle: 'Row Stack ' + hIdx,
          suggestedPredicate: 'http://purl.org/dc/terms/references',
          proposedEdges: buildProposedEdges(hIdsLast),
          suggestedActions: ['frame', 'ordering', 'edge.create'],
        });
      }
    }

    // Proximity clusters
    var rem = nodes.filter(function (n) { return !used[n.id]; });
    var vis = Object.create(null);
    var cIdx = 0;
    function boxGap(a, b) {
      var ba = bbox(a), bb = bbox(b);
      var dx = Math.max(0, Math.max(ba.x - (bb.x + bb.w), bb.x - (ba.x + ba.w)));
      var dy = Math.max(0, Math.max(ba.y - (bb.y + bb.h), bb.y - (ba.y + ba.h)));
      return Math.sqrt(dx * dx + dy * dy);
    }
    for (var ci = 0; ci < rem.length; ci++) {
      var seed = rem[ci];
      if (vis[seed.id]) continue;
      var comp = [];
      var q = [seed];
      vis[seed.id] = true;
      while (q.length > 0) {
        var cur = q.shift();
        comp.push(cur);
        for (var cj = 0; cj < rem.length; cj++) {
          var cand = rem[cj];
          if (!vis[cand.id] && boxGap(cur, cand) <= 144) {
            vis[cand.id] = true;
            q.push(cand);
          }
        }
      }
      if (comp.length >= 2) {
        cIdx++;
        comp.sort(function (a, b) { return (a.y - b.y) || (a.x - b.x); });
        var cIds = comp.map(function (n) { return n.id; });
        candidates.push({
          id: 'struct_cluster_' + cIdx,
          kind: 'proximity_cluster',
          label: 'Proximity Cluster (' + comp.length + ' cards)',
          nodeIds: cIds,
          bounds: boundsOf(comp),
          suggestedFrameTitle: 'Cluster ' + cIdx,
          suggestedPredicate: 'http://www.w3.org/2004/02/skos/core#related',
          proposedEdges: buildProposedEdges(cIds),
          suggestedActions: ['frame', 'edge.create'],
        });
      }
    }
    return candidates;
  }

  function renderStructureOverlay(state, ctx) {
    var hostLayer = (state && state.viewport) || (state && state.framesLayer);
    if (!state || !hostLayer || typeof document === 'undefined') return;
    var existingLayer = hostLayer.querySelector('.spatial-structure-overlay-layer');
    if (!state.structureLensActive) {
      if (existingLayer && existingLayer.parentNode) {
        existingLayer.parentNode.removeChild(existingLayer);
      }
      state.structureLayer = null;
      return;
    }

    if (!existingLayer) {
      existingLayer = document.createElement('div');
      existingLayer.className = 'spatial-structure-overlay-layer';
      hostLayer.appendChild(existingLayer);
    }
    state.structureLayer = existingLayer;
    if (state.viewport && hostLayer === state.viewport && state.framesLayer && state.framesLayer.style && existingLayer.style) {
      existingLayer.style.transform = state.framesLayer.style.transform || ('translate(' + Number(state.translateX || 0) + 'px, ' + Number(state.translateY || 0) + 'px) scale(' + Number(state.scale || 1) + ')');
    }
    var candidates = Array.isArray(state.structureCandidates) ? state.structureCandidates : [];
    if (candidates.length === 0) {
      existingLayer.innerHTML = '';
      return;
    }

    existingLayer.innerHTML = candidates.map(function (c) {
      var b = c.bounds || { x: 0, y: 0, width: 320, height: 240 };
      var hasEdges = Array.isArray(c.proposedEdges) && c.proposedEdges.length > 0;
      return [
        '<div class="spatial-structure-candidate" data-candidate-id="', escapeHtml(c.id), '" ',
          'style="transform:translate3d(', Number(b.x || 0), 'px,', Number(b.y || 0), 'px,0);width:', Number(b.width || 320), 'px;height:', Number(b.height || 240), 'px">',
          '<div class="spatial-structure-candidate-bar">',
            '<span class="spatial-structure-candidate-label">', escapeHtml(c.label || c.kind), '</span>',
            '<button type="button" class="spatial-structure-accept-btn" data-struct-action="frame" data-candidate-id="', escapeHtml(c.id), '" title="Convert to Frame">+ Frame</button>',
            hasEdges
              ? ('<button type="button" class="spatial-structure-accept-btn spatial-structure-accept-btn--primary" data-struct-action="all" data-candidate-id="' + escapeHtml(c.id) + '" title="Commit Frame + Edges atomically">Accept All</button>')
              : '',
            '<button type="button" class="spatial-structure-dismiss-btn" data-struct-action="dismiss" data-candidate-id="', escapeHtml(c.id), '" aria-label="Dismiss candidate">\u00d7</button>',
          '</div>',
        '</div>',
      ].join('');
    }).join('');

    if (!existingLayer._boundStructClick) {
      existingLayer._boundStructClick = true;
      existingLayer.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
      existingLayer.addEventListener('click', function (e) {
        var btn = e.target.closest ? e.target.closest('[data-struct-action]') : null;
        if (!btn) return;
        e.stopPropagation();
        var action = btn.getAttribute('data-struct-action');
        var cid = btn.getAttribute('data-candidate-id');
        if (action === 'dismiss') {
          state.structureCandidates = (state.structureCandidates || []).filter(function (c) { return c.id !== cid; });
          renderStructureOverlay(state, ctx);
          return;
        }
        acceptStructureCandidate(state, cid, action, ctx);
      });
    }
  }

  function toggleStructureLens(state, enabled, ctx) {
    if (!state) return Promise.resolve([]);
    var next = typeof enabled === 'boolean' ? enabled : !state.structureLensActive;
    state.structureLensActive = next;
    syncFormalizeToolbarStates(state);
    if (!next) {
      state.structureCandidates = [];
      renderStructureOverlay(state, ctx);
      if (ctx && typeof ctx.setStatus === 'function') ctx.setStatus('Structure Lens off');
      return Promise.resolve([]);
    }

    var local = detectStructuresLocal(state);
    state.structureCandidates = local;
    renderStructureOverlay(state, ctx);

    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/structure-lens', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ document: serializeDoc(state) }),
      silent: true,
    })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (data) {
        if (state.structureLensActive && data && Array.isArray(data.candidates)) {
          state.structureCandidates = data.candidates;
          renderStructureOverlay(state, ctx);
        }
        var count = (state.structureCandidates || []).length;
        if (ctx && typeof ctx.setStatus === 'function') {
          ctx.setStatus(count > 0 ? ('Structure Lens: ' + count + ' candidate(s) detected') : 'Structure Lens: no clusters detected');
        }
        return state.structureCandidates || [];
      });
  }

  function acceptStructureCandidate(state, candidateId, action, ctx) {
    if (!state) return Promise.resolve(null);
    var cand = null;
    var list = Array.isArray(state.structureCandidates) ? state.structureCandidates : [];
    for (var i = 0; i < list.length; i++) {
      if (list[i].id === candidateId) { cand = list[i]; break; }
    }
    if (!cand) return Promise.resolve(null);

    var act = action || 'all';
    var payload = {
      candidateId: cand.id,
      action: act,
      nodeIds: cand.nodeIds || [],
      bounds: cand.bounds || null,
      frameTitle: cand.suggestedFrameTitle || cand.label || 'Structure Frame',
      predicate: cand.suggestedPredicate || 'http://purl.org/dc/terms/references',
      edges: cand.proposedEdges || [],
      document: serializeDoc(state),
    };

    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/structure-lens/accept', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      silent: true,
    })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (res) {
        if (!res) {
          // Offline/unit-test deterministic fallback
          res = {
            frame: (act === 'frame' || act === 'all') && cand.bounds
              ? {
                id: 'frame_' + Date.now().toString(36),
                title: payload.frameTitle,
                mode: 'group',
                x: cand.bounds.x,
                y: cand.bounds.y,
                width: cand.bounds.width,
                height: cand.bounds.height,
              }
              : null,
            createdEdges: (act === 'ordering' || act === 'edge.create' || act === 'all')
              ? (cand.proposedEdges || []).map(function (pe, idx) {
                return Object.assign({ id: 'struct_edge_' + Date.now().toString(36) + '_' + idx }, pe);
              })
              : [],
            event_iri: null,
          };
        }
        if (res.frame) {
          if (!Array.isArray(state.frames)) state.frames = [];
          state.frames.push(res.frame);
        }
        if (Array.isArray(res.createdEdges) && res.createdEdges.length > 0) {
          if (!Array.isArray(state.edges)) state.edges = [];
          for (var ei = 0; ei < res.createdEdges.length; ei++) {
            var ce = res.createdEdges[ei];
            var dup = state.edges.some(function (ex) {
              return ex.source === ce.source && ex.target === ce.target && ex.predicate === ce.predicate;
            });
            if (!dup) state.edges.push(ce);
          }
        }
        state.structureCandidates = (state.structureCandidates || []).filter(function (c) { return c.id !== candidateId; });
        if (ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation('Accepted structure: ' + (cand.label || cand.id), res.event_iri ? { eventIri: res.event_iri } : undefined);
        }
        renderStructureOverlay(state, ctx);
        showToast('Accepted ' + (cand.label || 'structure'));
        return res;
      });
  }

  // ------------------------------------------------------------------
  // 2. Tentative Membership Confirmation (Pillar D)
  // ------------------------------------------------------------------

  function confirmTentativeAssert(state, nodeId, ctx) {
    if (!state || !nodeId) return Promise.resolve(false);
    var node = null;
    for (var i = 0; i < (state.nodes || []).length; i++) {
      if (state.nodes[i].id === nodeId) { node = state.nodes[i]; break; }
    }
    if (!node || !Array.isArray(node.tentativeFrameIds) || node.tentativeFrameIds.length === 0) {
      return Promise.resolve(false);
    }
    var fid = node.tentativeFrameIds[0];
    var frame = null;
    for (var fi = 0; fi < (state.frames || []).length; fi++) {
      if (state.frames[fi].id === fid) { frame = state.frames[fi]; break; }
    }
    if (!frame) return Promise.resolve(false);

    // Move node inside frame bounds cleanly and trigger handleDropIntoFrame
    var nw = Number(node.width || DEFAULT_CARD_W);
    var nh = Number(node.height || DEFAULT_CARD_H);
    var fx = Number(frame.x || 0), fy = Number(frame.y || 0);
    var fw = Number(frame.width || 420), fh = Number(frame.height || 300);
    node.x = snap(Math.max(fx + 24, Math.min(fx + fw - nw - 24, node.x)));
    node.y = snap(Math.max(fy + 56, Math.min(fy + fh - nh - 24, node.y)));
    delete node.tentativeFrameIds;
    if (ctx && typeof ctx.render === 'function') {
      ctx.render();
    }

    var framesMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.frames;
    if (framesMod && typeof framesMod.handleDropIntoFrame === 'function') {
      return Promise.resolve(
        framesMod.handleDropIntoFrame(state, frame, node, ctx && ctx.frameCallbacks ? ctx.frameCallbacks : {
          onMutated: ctx && ctx.commitMutation,
          onDropToPromote: ctx && ctx.onDropToPromote,
        })
      ).then(function (res) {
        if ((!res || res.action !== 'assert') && ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation('Confirmed tentative membership');
        }
        return res || true;
      });
    }
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Confirmed tentative membership');
    }
    return Promise.resolve(true);
  }

  // ------------------------------------------------------------------
  // 3. Batch Promote & Extract Property (Pillar D)
  // ------------------------------------------------------------------

  function applyPromotedBatchToState(state, promotedEntries, typeIri, typeLabel, defaultProps) {
    if (!state || !Array.isArray(promotedEntries)) return;
    var idMap = Object.create(null);
    for (var pi = 0; pi < promotedEntries.length; pi++) {
      var entry = promotedEntries[pi];
      if (entry && entry.nodeId && entry.iri) {
        idMap[entry.nodeId] = entry.iri;
      }
    }
    for (var ni = 0; ni < (state.nodes || []).length; ni++) {
      var n = state.nodes[ni];
      if (!n || !idMap[n.id]) continue;
      var oldId = n.id;
      var newIri = idMap[oldId];
      n.promotedFromId = oldId;
      n.id = newIri;
      n.uri = newIri;
      delete n.storage;
      delete n.parentId;
      delete n.tentativeFrameIds;
      if (n.nodeType === 'sticky' || n.nodeType === 'draft') {
        delete n.nodeType;
      }
      n.typeIri = typeIri;
      if (typeLabel) n.typeLabel = typeLabel;
      var chips = Array.isArray(n.shaclChips) ? n.shaclChips.slice() : [];
      if (Array.isArray(n.extractedProperties)) {
        for (var epi = 0; epi < n.extractedProperties.length; epi++) {
          var ep = n.extractedProperties[epi];
          if (ep && ep.label && ep.value) {
            chips.push({ label: ep.label, value: ep.value, path: ep.path });
          }
        }
        delete n.extractedProperties;
      }
      if (defaultProps && typeof defaultProps === 'object') {
        var keys = Object.keys(defaultProps);
        for (var ki = 0; ki < keys.length; ki++) {
          var k = keys[ki];
          if (defaultProps[k]) chips.push({ label: k.split(/[:/#]/).pop(), value: String(defaultProps[k]), path: k });
        }
      }
      if (chips.length > 0) n.shaclChips = chips;
    }
    for (var ei = 0; ei < (state.edges || []).length; ei++) {
      var e = state.edges[ei];
      if (!e) continue;
      if (idMap[e.source]) e.source = idMap[e.source];
      if (idMap[e.target]) e.target = idMap[e.target];
      if ((idMap[e.source] || idMap[e.target]) && e.edgeKind === 'annotation') {
        e.edgeKind = 'rdf-asserted';
        if (!e.predicate) e.predicate = 'http://purl.org/dc/terms/references';
      }
    }
  }

  function batchPromote(state, opts, ctx) {
    var o = opts || {};
    var targets = Array.isArray(o.nodeIds) && o.nodeIds.length > 0
      ? o.nodeIds
      : getSelectedOrFrameDraftNodes(state, o.frameId).map(function (n) { return n.id; });
    if (!targets || targets.length === 0) {
      showToast('No draft/shape cards selected for batch promote');
      return Promise.resolve(null);
    }
    var typeIri = o.typeIri || 'urn:sempkm:model:basic-pkm:Note';
    var typeLabel = o.typeLabel || typeIri.split(/[:/#]/).pop() || 'Note';
    var defaultProps = o.defaultProperties || {};

    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/batch-promote', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        nodeIds: o.frameId ? null : targets,
        frameId: o.frameId || null,
        typeIri: typeIri,
        defaultProperties: defaultProps,
        upgradeEdges: o.upgradeEdges !== false,
        document: serializeDoc(state),
      }),
      silent: true,
    })
      .then(function (r) {
        if (!r || !r.ok) throw new Error('Batch promote failed');
        return r.json();
      })
      .then(function (res) {
        if (res && Array.isArray(res.promoted) && res.promoted.length > 0) {
          applyPromotedBatchToState(state, res.promoted, typeIri, typeLabel, defaultProps);
          if (ctx && typeof ctx.commitMutation === 'function') {
            ctx.commitMutation(
              'Batch promoted ' + res.promoted.length + ' card(s)',
              res.event_iri ? { eventIri: res.event_iri } : undefined
            );
          }
          showToast('Promoted ' + res.promoted.length + ' card(s) to RDF');
        }
        return res;
      });
  }

  function openBatchPromoteDialog(state, anchorEl, ctx, frameId) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();
    var drafts = getSelectedOrFrameDraftNodes(state, frameId);

    var pop = document.createElement('div');
    pop.className = 'spatial-popover spatial-formalize-popover';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Batch Promote to RDF');

    var listHtml = drafts.length === 0
      ? '<div class="spatial-popover-empty">No draft or shape cards found to promote.</div>'
      : drafts.map(function (n) {
        return '<label class="spatial-formalize-check-row">'
          + '<input type="checkbox" class="spatial-batch-node-check" value="' + escapeHtml(n.id) + '" checked>'
          + '<span>' + escapeHtml(n.title || n.id) + '</span>'
          + '</label>';
      }).join('');

    pop.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Batch Promote (', drafts.length, ')</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<form class="spatial-popover-form spatial-formalize-body">',
        '<label class="spatial-popover-field"><span>Shared RDF Type</span>',
          '<select class="spatial-popover-select" name="typeIri">',
            '<option value="urn:sempkm:model:basic-pkm:Note">Note</option>',
            '<option value="urn:sempkm:model:basic-pkm:Concept">Concept</option>',
            '<option value="urn:sempkm:model:basic-pkm:Task">Task</option>',
            '<option value="urn:sempkm:model:basic-pkm:Project">Project</option>',
            '<option value="urn:sempkm:vocab:Claim">Claim (Discourse)</option>',
            '<option value="urn:sempkm:vocab:Evidence">Evidence (Discourse)</option>',
            '<option value="urn:sempkm:vocab:Question">Question (Discourse)</option>',
            '<option value="urn:sempkm:vocab:Source">Source (Discourse)</option>',
          '</select>',
        '</label>',
        '<label class="spatial-popover-field"><span>Default Status / Tag (optional)</span>',
          '<input type="text" class="spatial-popover-input" name="defaultStatus" placeholder="e.g. Active">',
        '</label>',
        '<div class="spatial-formalize-checklist">', listHtml, '</div>',
        '<div class="spatial-popover-actions">',
          '<button type="button" class="spatial-popover-btn-secondary" data-formalize-cancel>Cancel</button>',
          '<button type="submit" class="spatial-popover-btn-primary"', (drafts.length === 0 ? ' disabled' : ''), '>Promote Batch</button>',
        '</div>',
      '</form>',
    ].join('');

    positionPopover(pop, anchorEl, 380);
    document.body.appendChild(pop);

    var detach = null;
    function close() {
      if (pop.parentNode) pop.parentNode.removeChild(pop);
      if (detach) detach();
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === pop) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    detach = attachModalDismiss(pop, anchorEl, close);
    registerActivePopover(pop, close);

    pop.querySelector('.spatial-popover-close').addEventListener('click', close);
    pop.querySelector('[data-formalize-cancel]').addEventListener('click', close);

    // Hydrate installed Mental Model types asynchronously
    var typeSel = pop.querySelector('select[name="typeIri"]');
    getApiFetch()('/api/canvas/smart-frame/presets', { silent: true })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (data) {
        if (!data || !Array.isArray(data.types) || data.types.length === 0) return;
        var seen = Object.create(null);
        var optsHtml = data.types.map(function (t) {
          seen[t.iri] = true;
          return '<option value="' + escapeHtml(t.iri) + '">' + escapeHtml(t.label || t.iri) + '</option>';
        });
        DISCOURSE_PROTO_SHAPES.forEach(function (dp) {
          if (!seen[dp.typeIri]) {
            optsHtml.push('<option value="' + escapeHtml(dp.typeIri) + '">' + escapeHtml(dp.label) + ' (Discourse)</option>');
          }
        });
        typeSel.innerHTML = optsHtml.join('');
      });

    pop.querySelector('form').addEventListener('submit', function (e) {
      e.preventDefault();
      var checked = [];
      var boxes = pop.querySelectorAll('.spatial-batch-node-check:checked');
      for (var bi = 0; bi < boxes.length; bi++) checked.push(boxes[bi].value);
      if (checked.length === 0) return;
      var tIri = typeSel.value;
      var tLabel = typeSel.options[typeSel.selectedIndex] ? typeSel.options[typeSel.selectedIndex].textContent : '';
      var defStatus = (pop.querySelector('input[name="defaultStatus"]').value || '').trim();
      var defaultProps = {};
      if (defStatus) defaultProps['urn:sempkm:model:basic-pkm:status'] = defStatus;
      batchPromote(state, {
        nodeIds: checked,
        typeIri: tIri,
        typeLabel: tLabel,
        defaultProperties: defaultProps,
      }, ctx).finally(close);
    });
    return pop;
  }

  function extractPropertyToChip(state, opts, ctx) {
    var o = opts || {};
    var node = null;
    for (var i = 0; i < (state.nodes || []).length; i++) {
      if (state.nodes[i].id === o.nodeId) { node = state.nodes[i]; break; }
    }
    if (!node) return Promise.resolve(null);
    var selectedText = String(o.selectedText || node.title || '').trim();
    if (!selectedText) return Promise.resolve(null);
    var propPath = String(o.propertyPath || 'http://purl.org/dc/terms/description').trim();
    var propLabel = String(o.propertyLabel || propPath.split(/[:/#]/).pop() || 'Property').trim();
    var datatype = String(o.datatype || 'xsd:string').trim();
    var value = String(o.value !== undefined ? o.value : selectedText).trim();

    function applyLocal(chip) {
      var list = Array.isArray(node.extractedProperties) ? node.extractedProperties.filter(function (c) { return c.path !== chip.path; }) : [];
      list.push(chip);
      node.extractedProperties = list;
      if (ctx && typeof ctx.commitMutation === 'function') {
        ctx.commitMutation('Extracted property chip: ' + chip.label);
      }
      return chip;
    }

    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/extract-property', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        nodeId: node.id,
        selectedText: selectedText,
        propertyPath: propPath,
        propertyLabel: propLabel,
        datatype: datatype,
        value: value,
      }),
      silent: true,
    })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (res) {
        var chip = (res && res.chip) ? res.chip : {
          path: propPath,
          label: propLabel,
          value: value,
          datatype: datatype,
          extractedFromText: selectedText,
        };
        return applyLocal(chip);
      });
  }

  function openExtractPropertyDialog(state, node, preselectedText, anchorEl, ctx) {
    if (!state || !node || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();

    var textSeed = String(preselectedText || '').trim();
    if (!textSeed && typeof window !== 'undefined' && window.getSelection) {
      try {
        var sel = String(window.getSelection().toString() || '').trim();
        if (sel) textSeed = sel;
      } catch (_) {}
    }
    if (!textSeed) {
      textSeed = String(node.markdown || node.title || '').split('\n')[0].trim();
    }

    var pop = document.createElement('div');
    pop.className = 'spatial-popover spatial-formalize-popover';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Extract Property Chip');

    var propOpts = EXTRACT_PROPERTY_PRESETS.map(function (p) {
      return '<option value="' + escapeHtml(p.path) + '" data-dt="' + escapeHtml(p.datatype) + '">' + escapeHtml(p.label) + '</option>';
    }).join('');

    pop.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Extract Property Chip (Keep Draft)</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<form class="spatial-popover-form spatial-formalize-body">',
        '<label class="spatial-popover-field"><span>Selected Text / Value</span>',
          '<input type="text" class="spatial-popover-input" name="selectedText" value="', escapeHtml(textSeed), '" required>',
        '</label>',
        '<label class="spatial-popover-field"><span>Property</span>',
          '<select class="spatial-popover-select" name="propertyPath">', propOpts, '</select>',
        '</label>',
        '<label class="spatial-popover-field"><span>Datatype</span>',
          '<select class="spatial-popover-select" name="datatype">',
            '<option value="xsd:string">Text (xsd:string)</option>',
            '<option value="xsd:date">Date (xsd:date)</option>',
            '<option value="xsd:integer">Number (xsd:integer)</option>',
            '<option value="xsd:anyURI">URL / IRI (xsd:anyURI)</option>',
          '</select>',
        '</label>',
        '<div class="spatial-popover-actions">',
          '<button type="button" class="spatial-popover-btn-secondary" data-formalize-cancel>Cancel</button>',
          '<button type="submit" class="spatial-popover-btn-primary">Extract Chip</button>',
        '</div>',
      '</form>',
    ].join('');

    positionPopover(pop, anchorEl, 360);
    document.body.appendChild(pop);

    var detach = null;
    function close() {
      if (pop.parentNode) pop.parentNode.removeChild(pop);
      if (detach) detach();
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === pop) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    detach = attachModalDismiss(pop, anchorEl, close);
    registerActivePopover(pop, close);

    pop.querySelector('.spatial-popover-close').addEventListener('click', close);
    pop.querySelector('[data-formalize-cancel]').addEventListener('click', close);

    var propSel = pop.querySelector('select[name="propertyPath"]');
    var dtSel = pop.querySelector('select[name="datatype"]');
    propSel.addEventListener('change', function () {
      var opt = propSel.options[propSel.selectedIndex];
      if (opt && opt.getAttribute('data-dt')) dtSel.value = opt.getAttribute('data-dt');
    });

    pop.querySelector('form').addEventListener('submit', function (e) {
      e.preventDefault();
      var txt = (pop.querySelector('input[name="selectedText"]').value || '').trim();
      var path = propSel.value;
      var lbl = propSel.options[propSel.selectedIndex] ? propSel.options[propSel.selectedIndex].textContent : path;
      var dt = dtSel.value;
      if (!txt) return;
      extractPropertyToChip(state, {
        nodeId: node.id,
        selectedText: txt,
        propertyPath: path,
        propertyLabel: lbl,
        datatype: dt,
        value: txt,
      }, ctx).finally(close);
    });
    return pop;
  }

  // ------------------------------------------------------------------
  // 4. Assert-vs-Graph Diff (Pillar D)
  // ------------------------------------------------------------------

  function fetchGraphDiff(state) {
    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/graph-diff', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ document: serializeDoc(state) }),
      silent: true,
    })
      .then(function (r) {
        if (!r || !r.ok) throw new Error('Graph diff failed');
        return r.json();
      });
  }

  function commitGraphDiff(state, itemIds, ctx) {
    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/graph-diff/commit', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        itemIds: itemIds,
        document: serializeDoc(state),
      }),
      silent: true,
    })
      .then(function (r) {
        if (!r || !r.ok) throw new Error('Graph diff commit failed');
        return r.json();
      })
      .then(function (res) {
        if (res && Array.isArray(res.promoted) && res.promoted.length > 0) {
          applyPromotedBatchToState(state, res.promoted, 'urn:sempkm:model:basic-pkm:Note', 'Note', {});
        }
        if (res && Array.isArray(res.upgradedEdgeIds) && res.upgradedEdgeIds.length > 0) {
          var edgeSet = new Set(res.upgradedEdgeIds);
          for (var ei = 0; ei < (state.edges || []).length; ei++) {
            var e = state.edges[ei];
            if (e && edgeSet.has(e.id)) {
              e.edgeKind = 'rdf-asserted';
              if (!e.predicate) e.predicate = 'http://purl.org/dc/terms/references';
            }
          }
        }
        if (res && Array.isArray(res.assertedMembers)) {
          for (var ai = 0; ai < res.assertedMembers.length; ai++) {
            var am = res.assertedMembers[ai];
            for (var ni = 0; ni < (state.nodes || []).length; ni++) {
              if (state.nodes[ni].id === am.nodeId) {
                delete state.nodes[ni].tentativeFrameIds;
              }
            }
          }
        }
        if (ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation(
            'Committed ' + (res.committedCount || 0) + ' graph diff item(s)',
            res.event_iri ? { eventIri: res.event_iri } : undefined
          );
        }
        return res;
      });
  }

  // ------------------------------------------------------------------
  // 5. Discourse Pack & Stamp Recurring Pattern (Pillar D)
  // ------------------------------------------------------------------

  function createDiscourseCanvas(opts, ctx) {
    var o = opts || {};
    var name = (o.name || 'Discourse Synthesis').trim();
    var focusQuestion = (o.focusQuestion || 'What is the core question this synthesis addresses?').trim();
    return getApiFetch()('/api/canvas/presets/discourse', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name, focusQuestion: focusQuestion }),
      silent: true,
    })
      .then(function (r) {
        if (!r || !r.ok) throw new Error('Failed to create Discourse Synthesis Canvas');
        return r.json();
      })
      .then(function (res) {
        if (typeof document !== 'undefined' && document.body) {
          document.body.dispatchEvent(new CustomEvent('sempkm:canvas-saved', { bubbles: true }));
        }
        if (res && res.session_id && root.SemPKM && typeof root.SemPKM.openCanvasTab === 'function') {
          root.SemPKM.openCanvasTab(res.session_id, res.name || name);
        } else if (ctx && typeof ctx.loadSession === 'function' && res && res.session_id) {
          ctx.loadSession(res.session_id);
        }
        showToast('Created Discourse Synthesis Canvas');
        return res;
      });
  }

  function spawnDiscourseProtoNode(state, role, ctx) {
    var spec = null;
    for (var i = 0; i < DISCOURSE_PROTO_SHAPES.length; i++) {
      if (DISCOURSE_PROTO_SHAPES[i].role === role) { spec = DISCOURSE_PROTO_SHAPES[i]; break; }
    }
    if (!spec) spec = DISCOURSE_PROTO_SHAPES[0];
    var center = (ctx && typeof ctx.getViewportCenterWorld === 'function')
      ? ctx.getViewportCenterWorld()
      : { x: 240, y: 240 };
    var n = {
      id: 'disc_' + spec.role + '_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6),
      title: 'New ' + spec.label,
      uri: '',
      x: snap(center.x - 120),
      y: snap(center.y - 60),
      width: 240,
      height: 120,
      markdown: '',
      collapsed: false,
      storage: 'ephemeral',
      nodeType: 'shape',
      shape: spec.shape,
      color: spec.color,
      discourseRole: spec.role,
    };
    if (!Array.isArray(state.nodes)) state.nodes = [];
    state.nodes.push(n);
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Added Discourse ' + spec.label);
    }
    return n;
  }

  function detectPatternsLocal(state) {
    var nodes = Array.isArray(state.nodes) ? state.nodes : [];
    var edges = Array.isArray(state.edges) ? state.edges : [];
    var byId = Object.create(null);
    nodes.forEach(function (n) { if (n && n.id) byId[n.id] = n; });

    function sig(n) {
      if (n.discourseRole) return String(n.discourseRole).toLowerCase();
      return String(n.typeLabel || n.shape || n.nodeType || 'card').toLowerCase();
    }
    var incident = Object.create(null);
    nodes.forEach(function (n) { if (n && n.id) incident[n.id] = []; });
    edges.forEach(function (e) {
      if (!e || !byId[e.source] || !byId[e.target]) return;
      var lbl = String(e.label || 'link').toLowerCase();
      incident[e.target].push({ dir: 'in', lbl: lbl, other: e.source });
      incident[e.source].push({ dir: 'out', lbl: lbl, other: e.target });
    });

    var groups = Object.create(null);
    Object.keys(incident).forEach(function (hubId) {
      var rels = incident[hubId];
      if (rels.length < 2) return;
      var hub = byId[hubId];
      var hSig = sig(hub);
      var satSigs = rels.map(function (r) { return r.dir + ':' + r.lbl + ':' + sig(byId[r.other]); }).sort().join('|');
      var key = hSig + '=>' + satSigs;
      if (!groups[key]) groups[key] = [];
      groups[key].push({ hub: hub, rels: rels });
    });

    var patterns = [];
    var idx = 0;
    Object.keys(groups).forEach(function (k) {
      var occs = groups[k];
      if (occs.length < 2) return;
      idx++;
      var sample = occs[0];
      var hx = Number(sample.hub.x || 0), hy = Number(sample.hub.y || 0);
      var hSig = sig(sample.hub);
      var tNodes = [{
        ref: 'hub',
        title: 'New ' + hSig.charAt(0).toUpperCase() + hSig.slice(1),
        dx: 0,
        dy: 0,
        shape: sample.hub.shape,
        color: sample.hub.color,
        nodeType: sample.hub.nodeType || 'draft',
        discourseRole: sample.hub.discourseRole,
      }];
      var tEdges = [];
      sample.rels.forEach(function (r, si) {
        var o = byId[r.other];
        var oSig = sig(o);
        var ref = 'sat_' + (si + 1);
        tNodes.push({
          ref: ref,
          title: oSig.charAt(0).toUpperCase() + oSig.slice(1) + ' ' + (si + 1),
          dx: snap(Number(o.x || 0) - hx),
          dy: snap(Number(o.y || 0) - hy),
          shape: o.shape,
          color: o.color,
          nodeType: o.nodeType || 'draft',
          discourseRole: o.discourseRole,
        });
        tEdges.push({
          sourceRef: r.dir === 'in' ? ref : 'hub',
          targetRef: r.dir === 'in' ? 'hub' : ref,
          label: r.lbl,
        });
      });
      patterns.push({
        id: 'pattern_' + idx,
        name: hSig.charAt(0).toUpperCase() + hSig.slice(1) + ' (' + sample.rels.length + ' linked)',
        occurrences: occs.length,
        nodes: tNodes,
        edges: tEdges,
      });
    });

    if (Array.isArray(state.patterns)) {
      state.patterns.forEach(function (sp) { if (sp && sp.id) patterns.push(sp); });
    }
    return patterns;
  }

  function stampPattern(state, pattern, origin, ctx) {
    if (!state || !pattern || !Array.isArray(pattern.nodes)) return [];
    var center = origin || (ctx && typeof ctx.getViewportCenterWorld === 'function' ? ctx.getViewportCenterWorld() : { x: 240, y: 240 });
    var ox = snap(center.x);
    var oy = snap(center.y);
    var refToId = Object.create(null);
    var stampUid = Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6);
    var created = [];

    if (!Array.isArray(state.nodes)) state.nodes = [];
    if (!Array.isArray(state.edges)) state.edges = [];

    for (var i = 0; i < pattern.nodes.length; i++) {
      var tn = pattern.nodes[i];
      var nid = 'stamp_' + stampUid + '_' + i;
      refToId[tn.ref || ('n_' + i)] = nid;
      var newNode = {
        id: nid,
        title: tn.title || 'Stamped Card',
        uri: '',
        x: snap(ox + Number(tn.dx || 0)),
        y: snap(oy + Number(tn.dy || 0)),
        markdown: '',
        collapsed: false,
        storage: 'ephemeral',
        nodeType: tn.nodeType || (tn.shape ? 'shape' : 'draft'),
      };
      if (tn.shape) newNode.shape = tn.shape;
      if (tn.color) newNode.color = tn.color;
      if (tn.discourseRole) newNode.discourseRole = tn.discourseRole;
      state.nodes.push(newNode);
      created.push(newNode);
    }
    if (Array.isArray(pattern.edges)) {
      for (var ei = 0; ei < pattern.edges.length; ei++) {
        var te = pattern.edges[ei];
        var sid = refToId[te.sourceRef];
        var tid = refToId[te.targetRef];
        if (!sid || !tid) continue;
        state.edges.push({
          id: 'stamp_e_' + stampUid + '_' + ei,
          source: sid,
          target: tid,
          label: te.label || '',
          predicate: null,
          edgeKind: 'annotation',
        });
      }
    }
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Stamped pattern: ' + (pattern.name || 'Pattern'));
    }
    return created;
  }

  // ------------------------------------------------------------------
  // 6. Named RDF Trails & Presentation Player (Pillar E)
  // ------------------------------------------------------------------

  function getTrailsForNode(state, nodeId) {
    var trails = (state && Array.isArray(state.trails)) ? state.trails : [];
    var hits = [];
    for (var ti = 0; ti < trails.length; ti++) {
      var t = trails[ti];
      if (!t || !Array.isArray(t.stops)) continue;
      for (var si = 0; si < t.stops.length; si++) {
        if (t.stops[si] && t.stops[si].targetNodeOrFrameId === nodeId) {
          hits.push({ trail: t, stopIndex: si, stop: t.stops[si] });
          break;
        }
      }
    }
    return hits;
  }

  function findTargetWorldCenter(state, targetId) {
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    for (var ni = 0; ni < nodes.length; ni++) {
      if (nodes[ni].id === targetId) {
        var n = nodes[ni];
        return {
          x: Number(n.x || 0) + Number(n.width || DEFAULT_CARD_W) / 2,
          y: Number(n.y || 0) + Number(n.height || DEFAULT_CARD_H) / 2,
          type: 'node',
          title: n.title || n.id,
        };
      }
    }
    var frames = (state && Array.isArray(state.frames)) ? state.frames : [];
    for (var fi = 0; fi < frames.length; fi++) {
      if (frames[fi].id === targetId) {
        var f = frames[fi];
        return {
          x: Number(f.x || 0) + Number(f.width || 420) / 2,
          y: Number(f.y || 0) + Number(f.height || 300) / 2,
          type: 'frame',
          title: f.title || f.id,
        };
      }
    }
    return null;
  }

  function navigateViewportToStop(state, stop, ctx) {
    var vpMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.viewport;
    var target = findTargetWorldCenter(state, stop.targetNodeOrFrameId);
    if (stop.viewport && typeof stop.viewport.zoom === 'number' && stop.viewport.zoom > 0
      && (stop.viewport.x !== 0 || stop.viewport.y !== 0 || !target)) {
      state.translateX = Number(stop.viewport.x || 0);
      state.translateY = Number(stop.viewport.y || 0);
      state.scale = Math.max(0.3, Math.min(2.5, Number(stop.viewport.zoom || 1)));
      if (vpMod && typeof vpMod.applyTransform === 'function') vpMod.applyTransform(state);
      if (vpMod && typeof vpMod.updateZoomLabel === 'function') vpMod.updateZoomLabel(state);
    } else if (target) {
      if (stop.viewport && typeof stop.viewport.zoom === 'number' && stop.viewport.zoom > 0) {
        state.scale = Math.max(0.3, Math.min(2.5, Number(stop.viewport.zoom)));
      }
      if (vpMod && typeof vpMod.panToWorld === 'function') {
        vpMod.panToWorld(state, target.x, target.y);
      } else {
        state.translateX = Math.round(450 - target.x * state.scale);
        state.translateY = Math.round(300 - target.y * state.scale);
        if (vpMod && typeof vpMod.applyTransform === 'function') vpMod.applyTransform(state);
      }
      if (vpMod && typeof vpMod.updateZoomLabel === 'function') vpMod.updateZoomLabel(state);
    }
    if (ctx && typeof ctx.render === 'function') ctx.render();
  }

  function renderTrailPlayerBar(state, ctx) {
    if (!state || !state.viewport || typeof document === 'undefined') return;
    var existing = state.viewport.querySelector('.spatial-trail-player');
    if (!state.activeTrailId) {
      if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
      return;
    }
    var trail = null;
    for (var ti = 0; ti < (state.trails || []).length; ti++) {
      if (state.trails[ti].id === state.activeTrailId) { trail = state.trails[ti]; break; }
    }
    if (!trail || !Array.isArray(trail.stops) || trail.stops.length === 0) {
      state.activeTrailId = null;
      if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
      return;
    }
    var idx = Math.max(0, Math.min(trail.stops.length - 1, state.activeTrailStopIndex || 0));
    state.activeTrailStopIndex = idx;
    var stop = trail.stops[idx];
    var targetInfo = findTargetWorldCenter(state, stop.targetNodeOrFrameId);

    if (!existing) {
      existing = document.createElement('div');
      existing.className = 'spatial-trail-player';
      existing.setAttribute('role', 'region');
      existing.setAttribute('aria-label', 'Trail Presentation Player');
      state.viewport.appendChild(existing);
    }

    var branchHtml = '';
    if (stop.branchToTrailId) {
      var bTitle = stop.branchLabel || 'Branch Trail';
      for (var bi = 0; bi < (state.trails || []).length; bi++) {
        if (state.trails[bi].id === stop.branchToTrailId && !stop.branchLabel) {
          bTitle = 'Branch \u2192 ' + (state.trails[bi].title || stop.branchToTrailId);
          break;
        }
      }
      branchHtml = '<button type="button" class="spatial-trail-branch-btn" data-trail-player-op="branch" data-branch-trail-id="'
        + escapeHtml(stop.branchToTrailId) + '">' + escapeHtml(bTitle) + '</button>';
    }

    var backBranchHtml = (Array.isArray(state.trailBranchStack) && state.trailBranchStack.length > 0)
      ? '<button type="button" class="spatial-trail-nav-btn" data-trail-player-op="backBranch" title="Return to parent trail">\u21a9 Return</button>'
      : '';

    var SVG_PREV = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 18 9 12 15 6"></polyline></svg>';
    var SVG_NEXT = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="9 18 15 12 9 6"></polyline></svg>';
    var SVG_CLOSE = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

    existing.innerHTML = [
      '<div class="spatial-trail-player-top">',
        '<span class="spatial-trail-player-title">', escapeHtml(trail.title || 'Trail'), '</span>',
        '<span class="spatial-trail-player-counter">Stop ', (idx + 1), ' of ', trail.stops.length, '</span>',
        targetInfo ? ('<span class="spatial-trail-player-target">' + escapeHtml(targetInfo.title) + '</span>') : '',
        '<div class="spatial-trail-player-controls">',
          backBranchHtml,
          '<button type="button" class="spatial-trail-nav-btn" data-trail-player-op="prev"', (idx === 0 ? ' disabled' : ''), ' aria-label="Previous stop">', SVG_PREV, '</button>',
          '<button type="button" class="spatial-trail-nav-btn" data-trail-player-op="next"', (idx >= trail.stops.length - 1 ? ' disabled' : ''), ' aria-label="Next stop">', SVG_NEXT, '</button>',
          branchHtml,
          '<button type="button" class="spatial-trail-close-btn" data-trail-player-op="stop" aria-label="Exit presentation">', SVG_CLOSE, '</button>',
        '</div>',
      '</div>',
      stop.narration
        ? ('<div class="spatial-trail-player-narration">' + escapeHtml(stop.narration) + '</div>')
        : '',
    ].join('');

    if (!existing._boundPlayerClick) {
      existing._boundPlayerClick = true;
      existing.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
      existing.addEventListener('click', function (e) {
        var btn = e.target.closest ? e.target.closest('[data-trail-player-op]') : null;
        if (!btn) return;
        e.stopPropagation();
        var op = btn.getAttribute('data-trail-player-op');
        if (op === 'prev') stepTrail(state, -1, ctx);
        else if (op === 'next') stepTrail(state, 1, ctx);
        else if (op === 'stop') stopTrailPlayer(state, ctx);
        else if (op === 'branch') {
          var bId = btn.getAttribute('data-branch-trail-id');
          if (bId) {
            if (!Array.isArray(state.trailBranchStack)) state.trailBranchStack = [];
            state.trailBranchStack.push({ trailId: state.activeTrailId, stopIndex: state.activeTrailStopIndex });
            playTrail(state, bId, 0, ctx);
          }
        } else if (op === 'backBranch') {
          if (Array.isArray(state.trailBranchStack) && state.trailBranchStack.length > 0) {
            var prev = state.trailBranchStack.pop();
            playTrail(state, prev.trailId, prev.stopIndex, ctx);
          }
        }
      });
    }
  }

  function playTrail(state, trailId, startIndex, ctx) {
    if (!state) return false;
    var trail = null;
    for (var i = 0; i < (state.trails || []).length; i++) {
      if (state.trails[i].id === trailId) { trail = state.trails[i]; break; }
    }
    if (!trail || !Array.isArray(trail.stops) || trail.stops.length === 0) return false;
    state.activeTrailId = trail.id;
    state.activeTrailStopIndex = Math.max(0, Math.min(trail.stops.length - 1, Number(startIndex || 0)));
    navigateViewportToStop(state, trail.stops[state.activeTrailStopIndex], ctx);
    renderTrailPlayerBar(state, ctx);
    return true;
  }

  function stepTrail(state, delta, ctx) {
    if (!state || !state.activeTrailId) return false;
    var trail = null;
    for (var i = 0; i < (state.trails || []).length; i++) {
      if (state.trails[i].id === state.activeTrailId) { trail = state.trails[i]; break; }
    }
    if (!trail || !Array.isArray(trail.stops) || trail.stops.length === 0) return false;
    var nextIdx = Math.max(0, Math.min(trail.stops.length - 1, (state.activeTrailStopIndex || 0) + delta));
    state.activeTrailStopIndex = nextIdx;
    navigateViewportToStop(state, trail.stops[nextIdx], ctx);
    renderTrailPlayerBar(state, ctx);
    return true;
  }

  function stopTrailPlayer(state, ctx) {
    if (!state) return false;
    state.activeTrailId = null;
    state.activeTrailStopIndex = 0;
    state.trailBranchStack = [];
    renderTrailPlayerBar(state, ctx);
    if (ctx && typeof ctx.render === 'function') ctx.render();
    return true;
  }

  function saveTrail(state, trailPayload, ctx) {
    var payload = trailPayload || {};
    var tid = payload.id || ('trail_' + Date.now().toString(36));
    var method = payload.id ? 'PATCH' : 'POST';
    var url = '/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/trails' + (payload.id ? ('/' + encodeURIComponent(payload.id)) : '');

    return getApiFetch()(url, {
      method: method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        id: tid,
        title: payload.title || 'Untitled Trail',
        description: payload.description || '',
        stops: payload.stops || [],
      }),
      silent: true,
    })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (res) {
        if (res && Array.isArray(res.trails)) {
          state.trails = res.trails;
          if (typeof res.revision === 'number') state.revision = res.revision;
        } else {
          if (!Array.isArray(state.trails)) state.trails = [];
          var localTrail = {
            id: tid,
            title: payload.title || 'Untitled Trail',
            description: payload.description || '',
            stops: payload.stops || [],
          };
          state.trails = state.trails.filter(function (t) { return t.id !== tid; });
          state.trails.push(localTrail);
        }
        if (ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation('Saved trail: ' + (payload.title || tid));
        }
        return state.trails;
      });
  }

  function deleteTrail(state, trailId, ctx) {
    if (!state || !trailId) return Promise.resolve(false);
    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/trails/' + encodeURIComponent(trailId), {
      method: 'DELETE',
      silent: true,
    })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (res) {
        if (res && Array.isArray(res.trails)) {
          state.trails = res.trails;
        } else {
          state.trails = (state.trails || []).filter(function (t) { return t.id !== trailId; });
        }
        if (state.activeTrailId === trailId) stopTrailPlayer(state, ctx);
        if (ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation('Deleted trail');
        }
        return true;
      });
  }

  // ------------------------------------------------------------------
  // 7. Linearize & Outline-to-Tree (Pillar E)
  // ------------------------------------------------------------------

  function linearizeToMarkdown(state, opts) {
    var o = opts || {};
    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/linearize', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        sourceType: o.sourceType || 'canvas',
        trailId: o.trailId || null,
        frameId: o.frameId || null,
        nodeIds: o.nodeIds || null,
        title: o.title || null,
        saveAsDraftNote: !!o.saveAsDraftNote,
        document: serializeDoc(state),
      }),
      silent: true,
    })
      .then(function (r) {
        if (!r || !r.ok) throw new Error('Linearize failed');
        return r.json();
      });
  }

  function parseOutlineToTreeLocal(markdown, originX, originY) {
    var lines = String(markdown || '').split('\n').map(function (l) { return l.replace(/\s+$/, ''); }).filter(function (l) { return l.trim().length > 0; });
    var items = [];
    for (var i = 0; i < lines.length; i++) {
      var hm = /^(#{1,6})\s+(.+)$/.exec(lines[i]);
      if (hm) {
        items.push({ level: hm[1].length - 1, title: hm[2].trim() });
        continue;
      }
      var lm = /^(\s*)(?:[-*+]|\d+[.)])\s+(.+)$/.exec(lines[i]);
      if (lm) {
        var indent = lm[1].replace(/\t/g, '  ').length;
        items.push({ level: Math.floor(indent / 2), title: lm[2].trim() });
        continue;
      }
      items.push({ level: 0, title: lines[i].trim() });
    }
    var nodes = [], edges = [], rootIds = [], stack = [], childrenById = Object.create(null);
    var uid = Date.now().toString(36);
    var ox = Number(originX || 96), oy = Number(originY || 96);
    for (var j = 0; j < items.length; j++) {
      var it = items[j];
      while (stack.length > 0 && stack[stack.length - 1].level >= it.level) stack.pop();
      var parent = stack.length > 0 ? stack[stack.length - 1].node : null;
      var depth = stack.length;
      var nid = 'outline_' + uid + '_' + (j + 1);
      var n = {
        id: nid,
        title: it.title,
        uri: '',
        x: snap(ox + depth * 312),
        y: snap(oy),
        markdown: '',
        collapsed: false,
        storage: 'ephemeral',
        nodeType: 'draft',
      };
      if (parent) {
        n.parentId = parent.id;
        childrenById[parent.id].push(n);
        edges.push({
          id: 'outline_e_' + uid + '_' + (j + 1),
          source: parent.id,
          target: nid,
          label: '',
          predicate: null,
          edgeKind: 'annotation',
        });
      } else {
        rootIds.push(nid);
      }
      childrenById[nid] = [];
      nodes.push(n);
      stack.push({ level: it.level, node: n });
    }
    var rowY = oy;
    var byId = Object.create(null);
    nodes.forEach(function (n) { byId[n.id] = n; });
    function placeY(n) {
      var ch = childrenById[n.id] || [];
      if (ch.length === 0) {
        n.y = snap(rowY);
        rowY += 168;
        return n.y;
      }
      var ys = ch.map(placeY);
      n.y = snap((ys[0] + ys[ys.length - 1]) / 2);
      return n.y;
    }
    rootIds.forEach(function (rid) { placeY(byId[rid]); });
    return { nodes: nodes, edges: edges, rootIds: rootIds };
  }

  function importOutlineToTree(state, markdown, opts, ctx) {
    var o = opts || {};
    var center = (ctx && typeof ctx.getViewportCenterWorld === 'function')
      ? ctx.getViewportCenterWorld()
      : { x: 240, y: 240 };
    var ox = typeof o.originX === 'number' ? o.originX : snap(Math.max(48, center.x - 168));
    var oy = typeof o.originY === 'number' ? o.originY : snap(Math.max(48, center.y - 120));

    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/outline-to-tree', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        markdown: String(markdown || ''),
        originX: ox,
        originY: oy,
        edgeKind: o.edgeKind || 'annotation',
      }),
      silent: true,
    })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (res) {
        var tree = (res && Array.isArray(res.nodes)) ? res : parseOutlineToTreeLocal(markdown, ox, oy);
        if (!Array.isArray(state.nodes)) state.nodes = [];
        if (!Array.isArray(state.edges)) state.edges = [];
        tree.nodes.forEach(function (n) { state.nodes.push(n); });
        tree.edges.forEach(function (e) { state.edges.push(e); });
        if (ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation('Imported outline tree (' + tree.nodes.length + ' cards)');
        }
        return tree;
      });
  }

  // ------------------------------------------------------------------
  // 8. Named Snapshots & Since-Last-Visit Diff (Pillar E)
  // ------------------------------------------------------------------

  function createSnapshot(state, name) {
    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/snapshots', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name: name || 'Snapshot', document: serializeDoc(state) }),
      silent: true,
    })
      .then(function (r) {
        if (!r || !r.ok) throw new Error('Failed to save snapshot');
        return r.json();
      });
  }

  function listSnapshots(state) {
    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/snapshots', { silent: true })
      .then(function (r) { return r && r.ok ? r.json() : { snapshots: [] }; })
      .catch(function () { return { snapshots: [] }; });
  }

  function restoreSnapshot(state, snapId, ctx) {
    var preRestoreDoc = deepClone(serializeDoc(state));
    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/snapshots/' + encodeURIComponent(snapId) + '/restore', {
      method: 'POST',
      silent: true,
    })
      .then(function (r) {
        if (!r || !r.ok) throw new Error('Snapshot restore failed');
        return r.json();
      })
      .then(function (res) {
        var stMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.state;
        if (stMod && typeof stMod.normalizeDocument === 'function' && res && res.document) {
          // Ensure pre-restore state is at the top of undoStack so a single Ctrl+Z reverts!
          if (!Array.isArray(state.undoStack) || state.undoStack.length === 0) {
            state.undoStack = [JSON.stringify(preRestoreDoc)];
            state.undoMeta = [null];
          }
          stMod.normalizeDocument(state, res.document);
          if (typeof res.revision === 'number') state.revision = res.revision;
          if (ctx && typeof ctx.commitMutation === 'function') {
            ctx.commitMutation('Restored snapshot: ' + (res.snapshot && res.snapshot.name ? res.snapshot.name : snapId));
          } else if (ctx && typeof ctx.render === 'function') {
            ctx.render();
          }
        }
        return res;
      });
  }

  function syncSinceLastVisitBanner(state, ctx) {
    if (!state || !state.viewport || typeof document === 'undefined') return;
    var banner = state.viewport.querySelector('.spatial-diff-banner');
    if (!state.sinceLastVisitActive) {
      if (banner && banner.parentNode) banner.parentNode.removeChild(banner);
      return;
    }
    var diff = state.sinceLastVisitDiff || {};
    var addedCount = Array.isArray(diff.addedNodeIds) ? diff.addedNodeIds.length : 0;
    var promotedCount = Array.isArray(diff.promotedNodeIds) ? diff.promotedNodeIds.length : 0;
    var movedCount = Array.isArray(diff.movedNodes) ? diff.movedNodes.length : 0;
    var totalChanged = addedCount + promotedCount + movedCount;
    if (!banner) {
      banner = document.createElement('div');
      banner.className = 'spatial-diff-banner';
      banner.setAttribute('role', 'status');
      banner.setAttribute('data-role', 'since-last-visit-banner');
      state.viewport.appendChild(banner);
      banner.addEventListener('click', function (ev) {
        if (ev.target && ev.target.closest && ev.target.closest('[data-action="dismiss-since-last-visit"]')) {
          ev.stopPropagation();
          toggleSinceLastVisit(state, false, state._formalizeCtx || ctx);
        }
      });
    }
    var summaryText = totalChanged > 0
      ? ('Since Last Visit: ' + addedCount + ' new · ' + promotedCount + ' promoted · ' + movedCount + ' moved')
      : 'Since Last Visit: No changes since last visit';
    banner.innerHTML = '<span class="spatial-diff-banner-dot"></span>'
      + '<span class="spatial-diff-banner-text">' + escapeHtml(summaryText) + '</span>'
      + '<button type="button" class="spatial-diff-banner-dismiss" data-action="dismiss-since-last-visit" aria-label="Dismiss diff highlight">Dismiss</button>';
  }

  function toggleSinceLastVisit(state, enabled, ctx) {
    var next = typeof enabled === 'boolean' ? enabled : !state.sinceLastVisitActive;
    state.sinceLastVisitActive = next;
    syncFormalizeToolbarStates(state);
    if (!next) {
      state.sinceLastVisitDiff = null;
      syncSinceLastVisitBanner(state, ctx);
      if (ctx && typeof ctx.render === 'function') ctx.render();
      return Promise.resolve(null);
    }
    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/since-last-visit', { silent: true })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (diff) {
        state.sinceLastVisitDiff = diff;
        syncSinceLastVisitBanner(state, ctx);
        if (ctx && typeof ctx.render === 'function') ctx.render();
        return diff;
      });
  }

  // ------------------------------------------------------------------
  // 9. Deep-Link Target Focus & Highlight (Pillar E)
  // ------------------------------------------------------------------

  function focusDeepLinkTarget(state, target, ctx) {
    if (!state || !target) return false;
    var nodeId = target.nodeId ? String(target.nodeId) : '';
    var frameId = target.frameId ? String(target.frameId) : '';
    var trailId = target.trailId ? String(target.trailId) : '';
    if (trailId) {
      return playTrail(state, trailId, 0, ctx);
    }
    var targetId = nodeId || frameId;
    if (!targetId) return false;
    var info = findTargetWorldCenter(state, targetId);
    if (!info) return false;

    state.deepLinkHighlightId = targetId;
    if (info.type === 'node' && ctx && typeof ctx.selectNode === 'function') {
      ctx.selectNode(targetId);
    }
    var vpMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.viewport;
    if (vpMod && typeof vpMod.panToWorld === 'function') {
      vpMod.panToWorld(state, info.x, info.y);
    }
    if (ctx && typeof ctx.render === 'function') ctx.render();
    return true;
  }

  // ------------------------------------------------------------------
  // 10. Per-Card Visual Hooks & Trail Badges
  // ------------------------------------------------------------------

  function applyFormalizeNodeVisuals(state, article, node) {
    if (!state || !article || !node) return;
    var isTentative = Array.isArray(node.tentativeFrameIds) && node.tentativeFrameIds.length > 0;
    article.classList.toggle('is-tentative-candidate', isTentative);

    var isTrailStop = false;
    if (state.activeTrailId && Array.isArray(state.trails)) {
      for (var ti = 0; ti < state.trails.length; ti++) {
        var tr = state.trails[ti];
        if (tr && tr.id === state.activeTrailId && Array.isArray(tr.stops)) {
          var st = tr.stops[state.activeTrailStopIndex || 0];
          if (st && st.targetNodeOrFrameId === node.id) {
            isTrailStop = true;
            break;
          }
        }
      }
    }
    article.classList.toggle('is-trail-active-stop', isTrailStop);
    article.classList.toggle('is-deep-link-focus', state.deepLinkHighlightId === node.id);

    // Since-Last-Visit diff classes & unmistakable NEW / UPDATED badge chips
    var diff = state.sinceLastVisitActive ? state.sinceLastVisitDiff : null;
    var isAdded = !!(diff && Array.isArray(diff.addedNodeIds) && diff.addedNodeIds.indexOf(node.id) !== -1);
    var isPromoted = !!(diff && Array.isArray(diff.promotedNodeIds) && diff.promotedNodeIds.indexOf(node.id) !== -1);
    var isMoved = !!(diff && Array.isArray(diff.movedNodes) && diff.movedNodes.some(function (m) { return m.id === node.id; }));
    article.classList.toggle('is-diff-added', isAdded);
    article.classList.toggle('is-diff-moved', isMoved);
    article.classList.toggle('is-diff-promoted', isPromoted);

    var diffChip = article.querySelector ? article.querySelector('.spatial-diff-chip') : null;
    if (isAdded || isPromoted || isMoved) {
      var chipLabel = isAdded ? 'NEW' : (isPromoted ? 'UPDATED' : 'MOVED');
      var chipKind = isAdded ? 'new' : (isPromoted ? 'updated' : 'moved');
      if (!diffChip && typeof document !== 'undefined') {
        diffChip = document.createElement('span');
        diffChip.className = 'spatial-diff-chip';
        article.appendChild(diffChip);
      }
      if (diffChip) {
        diffChip.textContent = chipLabel;
        diffChip.setAttribute('data-diff-kind', chipKind);
      }
    } else if (diffChip && diffChip.parentNode) {
      diffChip.parentNode.removeChild(diffChip);
    }

    // Tentative Candidate badge & Confirm Assert button
    var bodyContainer = (article.querySelector && article.querySelector('.card-face-front')) || article;
    var tentBadge = bodyContainer.querySelector('.spatial-tentative-badge');
    if (isTentative) {
      if (!tentBadge && typeof document !== 'undefined') {
        tentBadge = document.createElement('div');
        tentBadge.className = 'spatial-tentative-badge';
        tentBadge.innerHTML = '<span>Tentative Border Candidate</span><button type="button" class="spatial-tentative-confirm-btn" data-action="confirm-tentative-assert" data-node-id="' + escapeHtml(node.id) + '">Confirm Assert</button>';
        bodyContainer.appendChild(tentBadge);
      }
    } else if (tentBadge && tentBadge.parentNode) {
      tentBadge.parentNode.removeChild(tentBadge);
    }

    // Per-card Trail Badges
    var trailHits = getTrailsForNode(state, node.id);
    var trailRow = bodyContainer.querySelector('.spatial-card-trail-badges');
    if (trailHits.length > 0 && typeof document !== 'undefined') {
      if (!trailRow) {
        trailRow = document.createElement('div');
        trailRow.className = 'spatial-card-trail-badges';
        trailRow.setAttribute('data-role', 'card-trail-badges');
        bodyContainer.appendChild(trailRow);
      }
      var sig = trailHits.map(function (h) { return h.trail.id + ':' + h.stopIndex; }).join('|');
      if (trailRow._sig !== sig) {
        trailRow._sig = sig;
        trailRow.innerHTML = trailHits.map(function (h) {
          return '<button type="button" class="spatial-card-trail-badge" data-play-trail-id="' + escapeHtml(h.trail.id)
            + '" data-play-stop-idx="' + h.stopIndex + '" title="Play Trail: ' + escapeHtml(h.trail.title) + '">'
            + escapeHtml(h.trail.title || 'Trail') + ' #' + (h.stopIndex + 1) + '</button>';
        }).join('');
      }
    } else if (trailRow && trailRow.parentNode) {
      trailRow.parentNode.removeChild(trailRow);
    }
  }

  // ------------------------------------------------------------------
  // 11. Formalize, Trails & Snapshots Popovers + Dialogs
  // ------------------------------------------------------------------

  function openFormalizePanel(state, anchorEl, ctx, initialTab) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();

    var tab = initialTab || 'diff';
    var pop = document.createElement('div');
    pop.className = 'spatial-popover spatial-formalize-panel';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Formalize, Discourse & Narrative');

    pop.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Formalize &amp; Discourse</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-formalize-tabs" role="tablist">',
        '<button type="button" class="spatial-formalize-tab" data-f-tab="diff">Graph Diff</button>',
        '<button type="button" class="spatial-formalize-tab" data-f-tab="discourse">Discourse Pack</button>',
        '<button type="button" class="spatial-formalize-tab" data-f-tab="linearize">Linearize / Outline</button>',
      '</div>',
      '<div class="spatial-formalize-panel-body"></div>',
    ].join('');

    positionPopover(pop, anchorEl, 420);
    document.body.appendChild(pop);

    var detach = null;
    function close() {
      if (pop.parentNode) pop.parentNode.removeChild(pop);
      if (detach) detach();
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === pop) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    detach = attachModalDismiss(pop, anchorEl, close);
    registerActivePopover(pop, close);
    pop.querySelector('.spatial-popover-close').addEventListener('click', close);

    var bodyEl = pop.querySelector('.spatial-formalize-panel-body');

    function renderTab(activeTab) {
      tab = activeTab;
      var btns = pop.querySelectorAll('[data-f-tab]');
      for (var i = 0; i < btns.length; i++) {
        btns[i].classList.toggle('is-active', btns[i].getAttribute('data-f-tab') === tab);
      }

      if (tab === 'diff') {
        bodyEl.innerHTML = '<div class="spatial-popover-loading">Computing Assert-vs-Graph diff\u2026</div>';
        fetchGraphDiff(state)
          .then(function (diff) {
            var items = (diff && Array.isArray(diff.items)) ? diff.items : [];
            if (items.length === 0) {
              bodyEl.innerHTML = '<div class="spatial-popover-empty">Canvas and knowledge graph are in sync (0 pending diffs).</div>'
                + '<div class="spatial-formalize-action-row">'
                + '<button type="button" class="spatial-popover-btn-secondary" data-f-op="batchPromote">Batch Promote\u2026</button>'
                + '</div>';
              return;
            }
            bodyEl.innerHTML = [
              '<div class="spatial-formalize-diff-summary">',
                '<span>', items.length, ' implied item(s) not yet in graph</span>',
                '<button type="button" class="spatial-popover-btn-secondary" data-f-op="batchPromote">Batch Promote\u2026</button>',
              '</div>',
              '<div class="spatial-formalize-checklist">',
                items.map(function (it) {
                  return '<label class="spatial-formalize-check-row">'
                    + '<input type="checkbox" class="spatial-diff-check" value="' + escapeHtml(it.id) + '" checked>'
                    + '<span class="spatial-formalize-diff-item">'
                      + '<strong>' + escapeHtml(it.title) + '</strong>'
                      + '<small>' + escapeHtml(it.detail) + '</small>'
                    + '</span>'
                    + '</label>';
                }).join(''),
              '</div>',
              '<div class="spatial-popover-actions">',
                '<button type="button" class="spatial-popover-btn-primary" data-f-op="commitDiff">Commit Selected</button>',
              '</div>',
            ].join('');
          })
          .catch(function () {
            bodyEl.innerHTML = '<div class="spatial-popover-empty">Could not load graph diff.</div>';
          });
      } else if (tab === 'discourse') {
        var patterns = detectPatternsLocal(state);
        bodyEl.innerHTML = [
          '<div class="spatial-formalize-section">',
            '<div class="spatial-lens-section-head"><span>Starter Canvas</span></div>',
            '<div class="spatial-formalize-inline-row">',
              '<input type="text" class="spatial-popover-input" data-role="discourse-fq-input" placeholder="Focus Question..." value="What is the core question this synthesis addresses?">',
              '<button type="button" class="spatial-popover-btn-primary" data-f-op="newDiscourse">New Discourse Canvas</button>',
            '</div>',
          '</div>',
          '<div class="spatial-formalize-section">',
            '<div class="spatial-lens-section-head"><span>Discourse Proto-Types</span></div>',
            '<div class="spatial-lens-pill-grid">',
              DISCOURSE_PROTO_SHAPES.map(function (dp) {
                return '<button type="button" class="spatial-lens-pill-btn" data-spawn-discourse="' + escapeHtml(dp.role) + '">+ ' + escapeHtml(dp.label) + '</button>';
              }).join(''),
            '</div>',
          '</div>',
          '<div class="spatial-formalize-section">',
            '<div class="spatial-lens-section-head"><span>Stamp Recurring Pattern</span></div>',
            patterns.length === 0
              ? '<div class="spatial-popover-empty">Repeat a Question/Claim/Evidence arrangement twice to auto-detect a reusable pattern.</div>'
              : patterns.map(function (p, idx) {
                return '<div class="spatial-rule-row">'
                  + '<span>' + escapeHtml(p.name) + ' (' + (p.occurrences || 1) + '\u00d7)</span>'
                  + '<button type="button" class="spatial-popover-btn-secondary" data-stamp-pattern-idx="' + idx + '">Stamp</button>'
                  + '</div>';
              }).join(''),
          '</div>',
        ].join('');
      } else if (tab === 'linearize') {
        var frameOpts = (state.frames || []).map(function (f) {
          return '<option value="frame:' + escapeHtml(f.id) + '">Frame: ' + escapeHtml(f.title || f.id) + '</option>';
        }).join('');
        var trailOpts = (state.trails || []).map(function (t) {
          return '<option value="trail:' + escapeHtml(t.id) + '">Trail: ' + escapeHtml(t.title || t.id) + '</option>';
        }).join('');
        bodyEl.innerHTML = [
          '<div class="spatial-formalize-section">',
            '<div class="spatial-lens-section-head"><span>Linearize to Markdown</span></div>',
            '<div class="spatial-formalize-inline-row">',
              '<select class="spatial-popover-select" data-role="linearize-source">',
                '<option value="canvas">Entire Canvas</option>',
                '<option value="selection">Selected Cards</option>',
                trailOpts,
                frameOpts,
              '</select>',
              '<button type="button" class="spatial-popover-btn-secondary" data-f-op="runLinearize">Generate</button>',
              '<button type="button" class="spatial-popover-btn-primary" data-f-op="saveLinearizeNote">Save Note</button>',
            '</div>',
            '<textarea class="spatial-popover-textarea spatial-formalize-preview" data-role="linearize-output" rows="5" placeholder="Generated Markdown with [[wikilinks]] and IRI back-references..."></textarea>',
          '</div>',
          '<div class="spatial-formalize-section">',
            '<div class="spatial-lens-section-head"><span>Outline to Mind-Map Tree</span></div>',
            '<textarea class="spatial-popover-textarea" data-role="outline-input" rows="4" placeholder="- Main Topic&#10;  - Subtopic A&#10;    - Leaf Detail&#10;  - Subtopic B"></textarea>',
            '<div class="spatial-popover-actions">',
              '<button type="button" class="spatial-popover-btn-primary" data-f-op="runOutline">Generate Tree</button>',
            '</div>',
          '</div>',
        ].join('');
      }
    }

    pop.addEventListener('click', function (e) {
      var tabBtn = e.target.closest ? e.target.closest('[data-f-tab]') : null;
      if (tabBtn) { renderTab(tabBtn.getAttribute('data-f-tab')); return; }

      var spawnBtn = e.target.closest ? e.target.closest('[data-spawn-discourse]') : null;
      if (spawnBtn) {
        spawnDiscourseProtoNode(state, spawnBtn.getAttribute('data-spawn-discourse'), ctx);
        return;
      }

      var stampBtn = e.target.closest ? e.target.closest('[data-stamp-pattern-idx]') : null;
      if (stampBtn) {
        var pIdx = parseInt(stampBtn.getAttribute('data-stamp-pattern-idx'), 10);
        var pats = detectPatternsLocal(state);
        if (pats[pIdx]) {
          stampPattern(state, pats[pIdx], null, ctx);
          close();
        }
        return;
      }

      var opBtn = e.target.closest ? e.target.closest('[data-f-op]') : null;
      if (!opBtn) return;
      var op = opBtn.getAttribute('data-f-op');
      if (op === 'batchPromote') {
        openBatchPromoteDialog(state, anchorEl, ctx);
      } else if (op === 'commitDiff') {
        var checks = pop.querySelectorAll('.spatial-diff-check:checked');
        var ids = [];
        for (var ci = 0; ci < checks.length; ci++) ids.push(checks[ci].value);
        if (ids.length === 0) return;
        opBtn.disabled = true;
        commitGraphDiff(state, ids, ctx).then(function () { renderTab('diff'); });
      } else if (op === 'newDiscourse') {
        var fq = (pop.querySelector('[data-role="discourse-fq-input"]').value || '').trim();
        createDiscourseCanvas({ focusQuestion: fq }, ctx).finally(close);
      } else if (op === 'runLinearize' || op === 'saveLinearizeNote') {
        var srcVal = pop.querySelector('[data-role="linearize-source"]').value || 'canvas';
        var linOpts = { saveAsDraftNote: op === 'saveLinearizeNote' };
        if (srcVal.indexOf('trail:') === 0) { linOpts.sourceType = 'trail'; linOpts.trailId = srcVal.slice(6); }
        else if (srcVal.indexOf('frame:') === 0) { linOpts.sourceType = 'frame'; linOpts.frameId = srcVal.slice(6); }
        else if (srcVal === 'selection') {
          linOpts.sourceType = 'selection';
          var sel = [];
          if (state.selectedNodeId) sel.push(state.selectedNodeId);
          if (state.selectedNodeIds) state.selectedNodeIds.forEach(function (id) { if (sel.indexOf(id) === -1) sel.push(id); });
          linOpts.nodeIds = sel;
        } else {
          linOpts.sourceType = 'canvas';
        }
        linearizeToMarkdown(state, linOpts).then(function (res) {
          var out = pop.querySelector('[data-role="linearize-output"]');
          if (out && res && res.markdown) out.value = res.markdown;
          if (res && res.savedNoteIri) showToast('Saved linearized Draft Note');
        });
      } else if (op === 'runOutline') {
        var md = (pop.querySelector('[data-role="outline-input"]').value || '').trim();
        if (!md) return;
        importOutlineToTree(state, md, {}, ctx).finally(close);
      }
    });

    renderTab(tab);
    return pop;
  }

  function openTrailsPanel(state, anchorEl, ctx) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();

    var pop = document.createElement('div');
    pop.className = 'spatial-popover spatial-formalize-panel';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Narrative Trails');

    function renderBody() {
      var trails = Array.isArray(state.trails) ? state.trails : [];
      var selectedTarget = state.selectedNodeId || (state.nodes && state.nodes[0] ? state.nodes[0].id : '');
      var listHtml = trails.length === 0
        ? '<div class="spatial-popover-empty">No Narrative Trails yet. Create a trail to guide presentations across cards and frames.</div>'
        : trails.map(function (t) {
          var stopCount = Array.isArray(t.stops) ? t.stops.length : 0;
          return '<div class="spatial-rule-row" data-trail-id="' + escapeHtml(t.id) + '">'
            + '<span class="spatial-rule-name"><strong>' + escapeHtml(t.title || t.id) + '</strong> (' + stopCount + ' stops)</span>'
            + '<span class="spatial-trail-row-actions">'
              + '<button type="button" class="spatial-popover-btn-primary" data-trail-op="play" data-trail-id="' + escapeHtml(t.id) + '">Play</button>'
              + '<button type="button" class="spatial-popover-btn-secondary" data-trail-op="addStop" data-trail-id="' + escapeHtml(t.id) + '">+ Stop</button>'
              + '<button type="button" class="spatial-popover-btn-secondary" data-trail-op="delete" data-trail-id="' + escapeHtml(t.id) + '">\u00d7</button>'
            + '</span>'
            + '</div>';
        }).join('');

      pop.innerHTML = [
        '<div class="spatial-popover-header">',
          '<span class="spatial-popover-title">Narrative Trails (RDF)</span>',
          '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
        '</div>',
        '<div class="spatial-formalize-panel-body">',
          '<form class="spatial-formalize-inline-row" data-trail-create-form>',
            '<input type="text" class="spatial-popover-input" name="trailTitle" placeholder="New trail title..." required>',
            '<button type="submit" class="spatial-popover-btn-primary">Create Trail</button>',
          '</form>',
          '<div class="spatial-formalize-section">',
            '<label class="spatial-popover-field"><span>Next Stop Narration (for + Stop on ', escapeHtml(selectedTarget || 'first card'), ')</span>',
              '<input type="text" class="spatial-popover-input" data-role="trail-stop-narration" placeholder="Optional narration for this stop...">',
            '</label>',
          '</div>',
          '<div class="spatial-rule-list">', listHtml, '</div>',
        '</div>',
      ].join('');
    }

    renderBody();
    positionPopover(pop, anchorEl, 420);
    document.body.appendChild(pop);

    var detach = null;
    function close() {
      if (pop.parentNode) pop.parentNode.removeChild(pop);
      if (detach) detach();
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === pop) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    detach = attachModalDismiss(pop, anchorEl, close);
    registerActivePopover(pop, close);

    pop.addEventListener('submit', function (e) {
      if (!e.target || !e.target.hasAttribute('data-trail-create-form')) return;
      e.preventDefault();
      var titleInput = pop.querySelector('input[name="trailTitle"]');
      var title = (titleInput && titleInput.value ? titleInput.value : '').trim();
      if (!title) return;
      var stops = [];
      if (state.selectedNodeId) {
        stops.push({
          id: 'stop_' + Date.now().toString(36),
          targetNodeOrFrameId: state.selectedNodeId,
          targetType: 'node',
          viewport: { x: state.translateX, y: state.translateY, zoom: state.scale },
          narration: (pop.querySelector('[data-role="trail-stop-narration"]').value || '').trim(),
        });
      }
      saveTrail(state, { title: title, stops: stops }, ctx).then(renderBody);
    });

    pop.addEventListener('click', function (e) {
      if (e.target.closest && e.target.closest('.spatial-popover-close')) { close(); return; }
      var btn = e.target.closest ? e.target.closest('[data-trail-op]') : null;
      if (!btn) return;
      var op = btn.getAttribute('data-trail-op');
      var tid = btn.getAttribute('data-trail-id');
      if (op === 'play') {
        playTrail(state, tid, 0, ctx);
        close();
      } else if (op === 'delete') {
        deleteTrail(state, tid, ctx).then(renderBody);
      } else if (op === 'addStop') {
        var targetId = state.selectedNodeId || (state.nodes && state.nodes[0] ? state.nodes[0].id : '');
        if (!targetId) { showToast('Select a card to add as a stop'); return; }
        var trail = (state.trails || []).filter(function (t) { return t.id === tid; })[0];
        if (!trail) return;
        var nextStops = (trail.stops || []).slice();
        nextStops.push({
          id: 'stop_' + Date.now().toString(36) + '_' + (nextStops.length + 1),
          targetNodeOrFrameId: targetId,
          targetType: 'node',
          viewport: { x: state.translateX, y: state.translateY, zoom: state.scale },
          narration: (pop.querySelector('[data-role="trail-stop-narration"]').value || '').trim(),
        });
        saveTrail(state, { id: trail.id, title: trail.title, description: trail.description || '', stops: nextStops }, ctx).then(renderBody);
      }
    });
    return pop;
  }

  function openSnapshotsPanel(state, anchorEl, ctx) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();

    var pop = document.createElement('div');
    pop.className = 'spatial-popover spatial-formalize-panel';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Snapshots & Since Last Visit');

    pop.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Snapshots &amp; History Diff</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-formalize-panel-body">',
        '<form class="spatial-formalize-inline-row" data-snap-create-form>',
          '<input type="text" class="spatial-popover-input" name="snapName" placeholder="Snapshot name..." required>',
          '<button type="submit" class="spatial-popover-btn-primary">Capture</button>',
        '</form>',
        '<div class="spatial-formalize-inline-row">',
          '<button type="button" class="spatial-popover-btn-secondary" data-snap-op="toggleDiff">',
            (state.sinceLastVisitActive ? 'Hide Since-Last-Visit Diff' : 'Highlight Since Last Visit'),
          '</button>',
          '<button type="button" class="spatial-popover-btn-secondary" data-snap-op="markVisit">Mark Visit Seen</button>',
        '</div>',
        '<div class="spatial-rule-list" data-role="snap-list"><div class="spatial-popover-loading">Loading snapshots\u2026</div></div>',
      '</div>',
    ].join('');

    positionPopover(pop, anchorEl, 400);
    document.body.appendChild(pop);

    var detach = null;
    function close() {
      if (pop.parentNode) pop.parentNode.removeChild(pop);
      if (detach) detach();
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === pop) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    detach = attachModalDismiss(pop, anchorEl, close);
    registerActivePopover(pop, close);

    function refreshList() {
      var listEl = pop.querySelector('[data-role="snap-list"]');
      listSnapshots(state).then(function (data) {
        var snaps = (data && Array.isArray(data.snapshots)) ? data.snapshots : [];
        if (snaps.length === 0) {
          listEl.innerHTML = '<div class="spatial-popover-empty">No named snapshots captured yet.</div>';
          return;
        }
        listEl.innerHTML = snaps.map(function (s) {
          return '<div class="spatial-rule-row">'
            + '<span class="spatial-rule-name"><strong>' + escapeHtml(s.name) + '</strong> (' + s.node_count + ' cards)</span>'
            + '<button type="button" class="spatial-popover-btn-secondary" data-snap-restore="' + escapeHtml(s.id) + '">Restore</button>'
            + '</div>';
        }).join('');
      });
    }

    pop.addEventListener('submit', function (e) {
      if (!e.target || !e.target.hasAttribute('data-snap-create-form')) return;
      e.preventDefault();
      var inp = pop.querySelector('input[name="snapName"]');
      var name = (inp && inp.value ? inp.value : '').trim();
      if (!name) return;
      createSnapshot(state, name).then(function () {
        inp.value = '';
        refreshList();
        showToast('Captured snapshot: ' + name);
      });
    });

    pop.addEventListener('click', function (e) {
      if (e.target.closest && e.target.closest('.spatial-popover-close')) { close(); return; }
      var opBtn = e.target.closest ? e.target.closest('[data-snap-op]') : null;
      if (opBtn) {
        var op = opBtn.getAttribute('data-snap-op');
        if (op === 'toggleDiff') {
          toggleSinceLastVisit(state, undefined, ctx).then(function () {
            opBtn.textContent = state.sinceLastVisitActive ? 'Hide Since-Last-Visit Diff' : 'Highlight Since Last Visit';
          });
        } else if (op === 'markVisit') {
          getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/visit', { method: 'POST', silent: true })
            .then(function () { showToast('Updated visit baseline'); });
        }
        return;
      }
      var resBtn = e.target.closest ? e.target.closest('[data-snap-restore]') : null;
      if (resBtn) {
        var sid = resBtn.getAttribute('data-snap-restore');
        restoreSnapshot(state, sid, ctx).then(close);
      }
    });

    refreshList();
    return pop;
  }

  // ------------------------------------------------------------------
  // 12. Toolbar Controls Injection (Strict-CSP)
  // ------------------------------------------------------------------

  function syncFormalizeToolbarStates(state) {
    if (!state || !state.hostEl) return;
    var structBtn = state.hostEl.querySelector('[data-role="canvas-structure-lens-btn"]');
    if (structBtn) {
      structBtn.classList.toggle('is-active', !!state.structureLensActive);
      structBtn.setAttribute('aria-pressed', state.structureLensActive ? 'true' : 'false');
    }
    var embedPlayBtn = state.hostEl.querySelector('[data-role="canvas-embed-play-trail"]');
    if (embedPlayBtn) {
      embedPlayBtn.hidden = !(Array.isArray(state.trails) && state.trails.length > 0);
    }
  }

  function ensureFormalizeToolbarControls(state, ctx) {
    if (!state || !state.hostEl || typeof document === 'undefined') return;
    state._formalizeCtx = ctx;
    if (state.embedMode === 'readonly') {
      syncFormalizeToolbarStates(state);
      return;
    }
    var dockUtilEl = state.hostEl.querySelector('[data-role="canvas-dock-utility"]');
    var actionsEl = dockUtilEl || state.hostEl.querySelector('.canvas-page-actions');
    if (!actionsEl) return;
    if (state.hostEl.querySelector('[data-role="canvas-formalize-group"]')) return;

    var SVG_STRUCT = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 7V5a2 2 0 0 1 2-2h2"></path><path d="M17 3h2a2 2 0 0 1 2 2v2"></path><path d="M21 17v2a2 2 0 0 1-2 2h-2"></path><path d="M7 21H5a2 2 0 0 1-2-2v-2"></path><rect x="7" y="7" width="10" height="10" rx="1"></rect></svg>';
    var SVG_FORMALIZE = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l1.912 5.813a2 2 0 0 0 1.275 1.275L21 12l-5.813 1.912a2 2 0 0 0-1.275 1.275L12 21l-1.912-5.813a2 2 0 0 0-1.275-1.275L3 12l5.813-1.912a2 2 0 0 0 1.275-1.275L12 3Z"></path></svg>';
    var SVG_TRAILS = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="19" r="3"></circle><path d="M9 19h8.5a3.5 3.5 0 0 0 0-7h-11a3.5 3.5 0 0 1 0-7H15"></path><circle cx="18" cy="5" r="3"></circle></svg>';
    var SVG_SNAPSHOTS = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"></path><path d="M3 3v5h5"></path><path d="M12 7v5l4 2"></path></svg>';

    var group = document.createElement('div');
    group.className = 'canvas-toolbar-group';
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', 'Formalize, Trails and Snapshots');
    group.setAttribute('data-role', 'canvas-formalize-group');
    group.innerHTML = [
      '<button class="canvas-tb-btn" data-role="canvas-structure-lens-btn" type="button" title="Toggle Structure Lens (detect stacks &amp; clusters)" aria-pressed="false">' + SVG_STRUCT + '<span class="canvas-tb-label">Structure</span></button>',
      '<button class="canvas-tb-btn" data-role="canvas-formalize-menu" type="button" title="Graph Diff, Batch Promote, Discourse Pack &amp; Linearize" aria-haspopup="dialog">' + SVG_FORMALIZE + '<span class="canvas-tb-label">Formalize</span></button>',
      '<button class="canvas-tb-btn" data-role="canvas-trails-btn" type="button" title="Narrative Trails &amp; Presentation Player" aria-haspopup="dialog">' + SVG_TRAILS + '<span class="canvas-tb-label">Trails</span></button>',
      '<button class="canvas-tb-btn" data-role="canvas-snapshots-btn" type="button" title="Named Snapshots &amp; Since-Last-Visit Diff" aria-haspopup="dialog">' + SVG_SNAPSHOTS + '<span class="canvas-tb-label">Snapshots</span></button>',
    ].join('');

    var lodPill = actionsEl.querySelector('.canvas-lod-pill');
    if (lodPill && lodPill.parentNode === actionsEl) {
      actionsEl.insertBefore(group, lodPill);
    } else {
      actionsEl.appendChild(group);
    }

    var structBtn = group.querySelector('[data-role="canvas-structure-lens-btn"]');
    var formBtn = group.querySelector('[data-role="canvas-formalize-menu"]');
    var trailsBtn = group.querySelector('[data-role="canvas-trails-btn"]');
    var snapsBtn = group.querySelector('[data-role="canvas-snapshots-btn"]');

    if (structBtn) {
      structBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        toggleStructureLens(state, undefined, state._formalizeCtx || ctx);
      });
    }
    if (formBtn) {
      formBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        openFormalizePanel(state, formBtn, state._formalizeCtx || ctx, 'diff');
      });
    }
    if (trailsBtn) {
      trailsBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        openTrailsPanel(state, trailsBtn, state._formalizeCtx || ctx);
      });
    }
    if (snapsBtn) {
      snapsBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        openSnapshotsPanel(state, snapsBtn, state._formalizeCtx || ctx);
      });
    }
    syncFormalizeToolbarStates(state);
  }

  var api = {
    DISCOURSE_PROTO_SHAPES: DISCOURSE_PROTO_SHAPES,
    DISCOURSE_ARROW_PRESETS: DISCOURSE_ARROW_PRESETS,
    detectStructuresLocal: detectStructuresLocal,
    renderStructureOverlay: renderStructureOverlay,
    toggleStructureLens: toggleStructureLens,
    acceptStructureCandidate: acceptStructureCandidate,
    confirmTentativeAssert: confirmTentativeAssert,
    batchPromote: batchPromote,
    openBatchPromoteDialog: openBatchPromoteDialog,
    extractPropertyToChip: extractPropertyToChip,
    openExtractPropertyDialog: openExtractPropertyDialog,
    fetchGraphDiff: fetchGraphDiff,
    commitGraphDiff: commitGraphDiff,
    createDiscourseCanvas: createDiscourseCanvas,
    spawnDiscourseProtoNode: spawnDiscourseProtoNode,
    detectPatternsLocal: detectPatternsLocal,
    stampPattern: stampPattern,
    getTrailsForNode: getTrailsForNode,
    playTrail: playTrail,
    stepTrail: stepTrail,
    stopTrailPlayer: stopTrailPlayer,
    saveTrail: saveTrail,
    deleteTrail: deleteTrail,
    renderTrailPlayerBar: renderTrailPlayerBar,
    linearizeToMarkdown: linearizeToMarkdown,
    parseOutlineToTreeLocal: parseOutlineToTreeLocal,
    importOutlineToTree: importOutlineToTree,
    createSnapshot: createSnapshot,
    listSnapshots: listSnapshots,
    restoreSnapshot: restoreSnapshot,
    toggleSinceLastVisit: toggleSinceLastVisit,
    focusDeepLinkTarget: focusDeepLinkTarget,
    applyFormalizeNodeVisuals: applyFormalizeNodeVisuals,
    openFormalizePanel: openFormalizePanel,
    openTrailsPanel: openTrailsPanel,
    openSnapshotsPanel: openSnapshotsPanel,
    syncFormalizeToolbarStates: syncFormalizeToolbarStates,
    ensureFormalizeToolbarControls: ensureFormalizeToolbarControls,
  };

  root.SemPKMCanvasFormalize = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.formalize = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
