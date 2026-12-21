/**
 * SemPKM Spatial Canvas — Sources, Narrow-to-Section, Tentative AI Ops,
 * Lens Frames, Provocateur Nudges, Generated Diagrams, Macro Cluster Aggregation,
 * Operation-Log Timeline Scrubber & Desktop-First Ink Annotation Layer
 * (v3.0-5 Pillar F + NG-5 Later)
 *
 * Exposes window.SemPKMCanvasSourcesAi (and __SemPKMCanvasModules.sourcesAi / module.exports).
 */
(function (root) {
  'use strict';

  var GRID = 24;
  var SVG_NS = 'http://www.w3.org/2000/svg';
  var MACRO_CLUSTER_THRESHOLD = 0.35;
  var DEFAULT_CARD_W = 260;
  var DEFAULT_CARD_H = 140;

  var SVG_X = '<svg class="spatial-icon spatial-icon-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

  var INK_COLORS = [
    { key: '#0d9488', label: 'Teal' },
    { key: '#2563eb', label: 'Blue' },
    { key: '#d97706', label: 'Amber' },
    { key: '#dc2626', label: 'Red' },
    { key: '#7c3aed', label: 'Violet' },
    { key: '#1e293b', label: 'Ink' },
  ];

  function snap(v) {
    return Math.round(Number(v || 0) / GRID) * GRID;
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

  function makeOpId() {
    return 'op_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 7);
  }

  function recordLocalOp(state, kind, targetIds, summary, actor) {
    if (!state) return null;
    if (!Array.isArray(state.opLog)) state.opLog = [];
    var entry = {
      opId: makeOpId(),
      timestamp: new Date().toISOString(),
      actor: actor || 'user',
      kind: kind || 'placed',
      targetIds: Array.isArray(targetIds) ? targetIds.slice(0, 32).map(String) : [],
      summary: String(summary || '').slice(0, 160),
    };
    state.opLog.push(entry);
    if (state.opLog.length > 200) {
      state.opLog = state.opLog.slice(-200);
    }
    return entry;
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
    var w = widthPx || 400;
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

  function getViewportCenter(state, ctx) {
    if (ctx && typeof ctx.getViewportCenterWorld === 'function') {
      return ctx.getViewportCenterWorld();
    }
    var scale = (state && state.scale > 0) ? state.scale : 1;
    var tx = (state && typeof state.translateX === 'number') ? state.translateX : 0;
    var ty = (state && typeof state.translateY === 'number') ? state.translateY : 0;
    return {
      x: Math.round((450 - tx) / scale),
      y: Math.round((300 - ty) / scale),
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
      inkStrokes: state.inkStrokes || [],
      opLog: state.opLog || [],
    };
  }

  function looksLikeIri(val) {
    return typeof val === 'string' && (
      val.indexOf('http://') === 0 || val.indexOf('https://') === 0 || val.indexOf('urn:') === 0
    );
  }

  function isSafeHref(url) {
    if (!url || typeof url !== 'string') return false;
    var t = url.trim();
    return /^https?:\/\//i.test(t) || /^\/(?!\/)/.test(t);
  }

  // ------------------------------------------------------------------
  // 1. Source-Linked Excerpts & Narrow-to-Section
  // ------------------------------------------------------------------

  function fetchSourceExcerpts(query, sourceUri) {
    var params = [];
    if (query && String(query).trim()) params.push('q=' + encodeURIComponent(String(query).trim()));
    if (sourceUri && String(sourceUri).trim()) params.push('source_uri=' + encodeURIComponent(String(sourceUri).trim()));
    var qs = params.length > 0 ? ('?' + params.join('&')) : '';
    return getApiFetch()('/api/canvas/source-excerpts' + qs, { silent: true })
      .then(function (r) { return (r && r.ok && r.json) ? r.json() : { excerpts: [], total: 0 }; })
      .catch(function () { return { excerpts: [], total: 0 }; });
  }

  function placeSourceExcerpt(state, excerpt, opts, ctx) {
    if (!state || !excerpt) return null;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    var o = opts || {};
    var center = getViewportCenter(state, ctx);
    var nx = snap(typeof o.x === 'number' ? o.x : (center.x - 130));
    var ny = snap(typeof o.y === 'number' ? o.y : (center.y - 70));

    var exact = String(excerpt.selectorExact || excerpt.comment || excerpt.title || '').trim();
    var mdLines = [];
    if (exact) {
      mdLines.push('> ' + exact.replace(/\n/g, '\n> '));
    }
    if (excerpt.comment && excerpt.comment.trim() && excerpt.comment.trim() !== exact) {
      mdLines.push('', excerpt.comment.trim());
    }

    var nid = o.id || ('excerpt_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6));
    var ptr = {
      sourceUri: String(excerpt.sourceUri || ''),
      selectorExact: String(excerpt.selectorExact || ''),
      selectorPrefix: String(excerpt.selectorPrefix || ''),
      selectorSuffix: String(excerpt.selectorSuffix || ''),
      annotationIri: String(excerpt.annotationIri || ''),
    };
    if (typeof excerpt.pageNumber === 'number') {
      ptr.pageNumber = excerpt.pageNumber;
    }

    var node = {
      id: nid,
      title: String(excerpt.title || 'Source Excerpt').slice(0, 120),
      uri: '',
      x: nx,
      y: ny,
      width: 260,
      height: 160,
      markdown: mdLines.join('\n'),
      collapsed: false,
      storage: 'ephemeral',
      nodeType: 'draft',
      provenance: 'source-excerpt',
      sourcePointer: ptr,
    };
    state.nodes.push(node);
    recordLocalOp(state, 'placed', [nid], 'Placed source excerpt: ' + node.title, 'user');
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Placed source excerpt');
    } else if (ctx && typeof ctx.render === 'function') {
      ctx.render();
    }
    return node;
  }

  function jumpToSourcePointer(state, node) {
    if (!node || !node.sourcePointer) return false;
    var ptr = node.sourcePointer;
    var srcUri = String(ptr.sourceUri || '').trim();
    if (!srcUri) {
      showToast('No source URI recorded on this excerpt');
      return false;
    }
    // If sourceUri is an internal canvas node or SemPKM object IRI, focus or open tab
    var stMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.state;
    if (state && stMod && typeof stMod.findNodeByIri === 'function') {
      var localTarget = stMod.findNodeByIri(state, srcUri);
      if (localTarget) {
        var vpMod = root.__SemPKMCanvasModules.viewport;
        if (vpMod && typeof vpMod.panToWorld === 'function') {
          vpMod.panToWorld(state, Number(localTarget.x || 0) + 130, Number(localTarget.y || 0) + 70);
        }
        showToast('Jumped to source card: ' + (localTarget.title || srcUri));
        return true;
      }
    }
    if ((srcUri.indexOf('urn:') === 0) && root.SemPKM && typeof root.SemPKM.openTab === 'function') {
      root.SemPKM.openTab(srcUri, node.title || srcUri);
      return true;
    }
    if (/^https?:\/\//i.test(srcUri)) {
      if (typeof window !== 'undefined' && typeof window.open === 'function') {
        window.open(srcUri, '_blank', 'noopener,noreferrer');
      }
      return true;
    }
    if (root.SemPKM && typeof root.SemPKM.openTab === 'function') {
      root.SemPKM.openTab(srcUri, node.title || srcUri);
      return true;
    }
    return false;
  }

  function listMarkdownHeadingsLocal(markdown) {
    var lines = String(markdown || '').splitlines ? String(markdown || '').splitlines() : String(markdown || '').split(/\r?\n/);
    var out = [];
    var inFence = false;
    for (var i = 0; i < lines.length; i++) {
      var line = lines[i];
      var trimmed = line.trim();
      if (trimmed.indexOf('```') === 0 || trimmed.indexOf('~~~') === 0) {
        inFence = !inFence;
        continue;
      }
      if (inFence) continue;
      var m = /^(#{1,6})\s+(.+?)\s*#*\s*$/.exec(line);
      if (m) {
        out.push({ level: m[1].length, text: m[2].trim(), line: i });
      }
    }
    return out;
  }

  function extractMarkdownSectionLocal(markdown, headingQuery) {
    var lines = String(markdown || '').split(/\r?\n/);
    var headings = listMarkdownHeadingsLocal(markdown);
    var q = String(headingQuery || '').replace(/^#+\s*/, '').trim().toLowerCase();
    var chosen = null;
    for (var i = 0; i < headings.length; i++) {
      if (headings[i].text.toLowerCase() === q) { chosen = headings[i]; break; }
    }
    if (!chosen) {
      for (var j = 0; j < headings.length; j++) {
        if (headings[j].text.toLowerCase().indexOf(q) !== -1) { chosen = headings[j]; break; }
      }
    }
    if (!chosen) return null;
    var endLine = lines.length;
    for (var k = 0; k < headings.length; k++) {
      if (headings[k].line > chosen.line && headings[k].level <= chosen.level) {
        endLine = headings[k].line;
        break;
      }
    }
    return {
      heading: chosen.text,
      body: lines.slice(chosen.line, endLine).join('\n').trim(),
      availableHeadings: headings.map(function (h) { return h.text; }),
    };
  }

  function narrowCardToSection(state, nodeId, heading, ctx) {
    if (!state || !nodeId || !heading) return Promise.resolve(null);
    var nodes = Array.isArray(state.nodes) ? state.nodes : [];
    var srcNode = null;
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i] && nodes[i].id === nodeId) { srcNode = nodes[i]; break; }
    }
    var payload = {
      nodeId: nodeId,
      sourceUri: (srcNode && (srcNode.uri || srcNode.id)) || '',
      heading: String(heading).trim(),
      markdown: srcNode ? (srcNode.markdown || '') : '',
      document: serializeDoc(state),
    };
    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/narrow-to-section', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      silent: true,
    })
      .then(function (r) { return (r && r.ok && r.json) ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (res) {
        var outNode = res && res.node ? res.node : null;
        var outEdge = res && res.edge ? res.edge : null;
        if (!outNode && srcNode && srcNode.markdown) {
          var localSec = extractMarkdownSectionLocal(srcNode.markdown, heading);
          if (localSec) {
            var newId = 'sec_' + Date.now().toString(36);
            outNode = {
              id: newId,
              title: (srcNode.title || srcNode.id) + ' § ' + localSec.heading,
              uri: '',
              x: snap(Number(srcNode.x || 120) + Number(srcNode.width || 260) + 72),
              y: snap(Number(srcNode.y || 120)),
              width: 260,
              height: 160,
              markdown: localSec.body,
              collapsed: false,
              storage: 'ephemeral',
              nodeType: 'draft',
              sectionHeading: localSec.heading,
              provenance: 'narrow-to-section',
              sourcePointer: {
                sourceUri: String(srcNode.uri || srcNode.id),
                selectorExact: localSec.body.slice(0, 200),
              },
            };
            outEdge = {
              id: 'sec_e_' + srcNode.id + '->' + newId,
              source: srcNode.id,
              target: newId,
              label: '§ ' + localSec.heading.slice(0, 28),
              predicate: null,
              edgeKind: 'annotation',
            };
          }
        }
        if (!outNode) {
          showToast('Heading not found in card');
          return null;
        }
        if (!Array.isArray(state.nodes)) state.nodes = [];
        if (!Array.isArray(state.edges)) state.edges = [];
        state.nodes.push(outNode);
        if (outEdge) state.edges.push(outEdge);
        recordLocalOp(state, 'placed', [outNode.id], 'Narrowed to § ' + (outNode.sectionHeading || heading), 'user');
        if (ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation('Narrowed to section: § ' + (outNode.sectionHeading || heading));
        } else if (ctx && typeof ctx.render === 'function') {
          ctx.render();
        }
        return { node: outNode, edge: outEdge };
      });
  }

  function openNarrowToSectionDialog(state, node, anchorEl, ctx) {
    if (!state || !node || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();

    var headings = listMarkdownHeadingsLocal(node.markdown || '');
    var pop = document.createElement('div');
    pop.className = 'spatial-popover spatial-sources-popover';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Narrow Card to Heading Section');

    var listHtml = headings.length > 0
      ? headings.map(function (h) {
        return '<button type="button" class="spatial-popover-item" data-narrow-heading="' + escapeHtml(h.text) + '">'
          + '<span class="spatial-popover-item-title">' + escapeHtml('#'.repeat(h.level) + ' ' + h.text) + '</span>'
          + '<span class="spatial-popover-badge">Extract §</span>'
          + '</button>';
      }).join('')
      : '<div class="spatial-popover-empty">No Markdown headings found in this card yet — enter a heading name below.</div>';

    pop.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Narrow to Section: ', escapeHtml(node.title || node.id), '</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-popover-list">', listHtml, '</div>',
      '<form class="spatial-popover-form spatial-narrow-custom-form">',
        '<div class="spatial-formalize-inline-row">',
          '<input type="text" class="spatial-popover-input" name="heading" placeholder="Heading title..." required>',
          '<button type="submit" class="spatial-popover-btn-primary">Extract</button>',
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

    pop.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('[data-narrow-heading]') : null;
      if (!btn) return;
      var h = btn.getAttribute('data-narrow-heading');
      narrowCardToSection(state, node.id, h, ctx).then(close);
    });
    pop.querySelector('.spatial-narrow-custom-form').addEventListener('submit', function (e) {
      e.preventDefault();
      var h = String(pop.querySelector('input[name="heading"]').value || '').trim();
      if (!h) return;
      narrowCardToSection(state, node.id, h, ctx).then(close);
    });
    return pop;
  }

  function openSourceExcerptPicker(state, anchorEl, ctx) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();

    var pop = document.createElement('div');
    pop.className = 'spatial-popover spatial-sources-popover';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Source-Linked Excerpts');

    var selectedNode = null;
    if (state.selectedNodeId && Array.isArray(state.nodes)) {
      for (var ni = 0; ni < state.nodes.length; ni++) {
        if (state.nodes[ni] && state.nodes[ni].id === state.selectedNodeId) {
          selectedNode = state.nodes[ni];
          break;
        }
      }
    }

    pop.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Source Excerpts &amp; Sections</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-sources-toolbar-row">',
        '<input type="search" class="spatial-popover-input" data-role="excerpt-search" placeholder="Filter highlights by quote, source, or tag…">',
        (selectedNode
          ? '<button type="button" class="spatial-popover-btn-secondary" data-role="open-narrow-selected">Narrow Selected §</button>'
          : ''),
      '</div>',
      '<div class="spatial-popover-list spatial-excerpts-list"><div class="spatial-popover-loading">Loading Web &amp; PDF highlights…</div></div>',
    ].join('');

    positionPopover(pop, anchorEl, 430);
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

    var listEl = pop.querySelector('.spatial-excerpts-list');
    var loadedExcerpts = [];

    function renderExcerptsList(items) {
      loadedExcerpts = Array.isArray(items) ? items : [];
      if (loadedExcerpts.length === 0) {
        listEl.innerHTML = '<div class="spatial-popover-empty">No Web/PDF oa:Annotation highlights found in the graph yet. Sync Hypothes.is or document annotations to place excerpts here.</div>';
        return;
      }
      listEl.innerHTML = loadedExcerpts.map(function (ex, idx) {
        var metaParts = [];
        if (ex.sourceUri) metaParts.push(ex.sourceUri);
        if (typeof ex.pageNumber === 'number') metaParts.push('p.' + ex.pageNumber);
        var quoteText = ex.selectorExact || ex.comment || '';
        return '<div class="spatial-excerpt-item" data-excerpt-idx="' + idx + '" draggable="true">'
          + '<div class="spatial-excerpt-head">'
            + '<strong class="spatial-excerpt-title">' + escapeHtml(ex.title || 'Highlight') + '</strong>'
            + '<button type="button" class="spatial-popover-btn-secondary" data-place-excerpt-idx="' + idx + '">Place</button>'
          + '</div>'
          + (quoteText ? ('<blockquote class="spatial-excerpt-quote">' + escapeHtml(quoteText.slice(0, 220)) + '</blockquote>') : '')
          + (metaParts.length > 0 ? ('<div class="spatial-excerpt-source">' + escapeHtml(metaParts.join(' · ')) + '</div>') : '')
          + '</div>';
      }).join('');
    }

    function load(q) {
      listEl.innerHTML = '<div class="spatial-popover-loading">Loading Web &amp; PDF highlights…</div>';
      fetchSourceExcerpts(q).then(function (data) {
        renderExcerptsList(data && data.excerpts ? data.excerpts : []);
      });
    }

    var searchInput = pop.querySelector('[data-role="excerpt-search"]');
    var searchTimer = null;
    if (searchInput) {
      searchInput.addEventListener('input', function () {
        if (searchTimer) clearTimeout(searchTimer);
        searchTimer = setTimeout(function () {
          load(searchInput.value);
        }, 160);
      });
    }

    var narrowBtn = pop.querySelector('[data-role="open-narrow-selected"]');
    if (narrowBtn && selectedNode) {
      narrowBtn.addEventListener('click', function () {
        openNarrowToSectionDialog(state, selectedNode, anchorEl, ctx);
      });
    }

    listEl.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('[data-place-excerpt-idx]') : null;
      if (!btn) return;
      var idx = parseInt(btn.getAttribute('data-place-excerpt-idx'), 10);
      var item = loadedExcerpts[idx];
      if (!item) return;
      placeSourceExcerpt(state, item, {}, ctx);
      close();
    });

    listEl.addEventListener('dragstart', function (e) {
      var card = e.target.closest ? e.target.closest('.spatial-excerpt-item[data-excerpt-idx]') : null;
      if (!card) return;
      var idx = parseInt(card.getAttribute('data-excerpt-idx'), 10);
      var item = loadedExcerpts[idx];
      if (!item) return;
      if (root.SemPKM) {
        root.SemPKM.__canvasDragPayload = { type: 'source-excerpt', excerpt: item };
      }
      if (e.dataTransfer && typeof e.dataTransfer.setData === 'function') {
        try {
          e.dataTransfer.effectAllowed = 'copy';
          e.dataTransfer.setData('application/x-sempkm-excerpt', JSON.stringify(item));
          e.dataTransfer.setData('text/plain', item.selectorExact || item.title || 'Source excerpt');
        } catch (_) {}
      }
    });

    load('');
    return pop;
  }

  // ------------------------------------------------------------------
  // 2. Wider Tentative <canvas_ops> + Batch Accept / Dismiss
  // ------------------------------------------------------------------

  function findNodeById(state, id) {
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i] && nodes[i].id === id) return nodes[i];
    }
    return null;
  }

  function applyTentativeCanvasOp(state, convoNode, op, ctx) {
    if (!state || !op || typeof op !== 'object') {
      return { nodes: [], edges: [], frames: [], arranged: [] };
    }
    if (!Array.isArray(state.nodes)) state.nodes = [];
    if (!Array.isArray(state.edges)) state.edges = [];
    if (!Array.isArray(state.frames)) state.frames = [];
    if (!state._tentativeArrangements || typeof state._tentativeArrangements !== 'object') {
      state._tentativeArrangements = {};
    }

    var batchId = String(op.batchId || ('ai_batch_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6)));
    var baseX = convoNode
      ? snap(Number(convoNode.x || 0) + Number(convoNode.width || 340) + 96)
      : snap(getViewportCenter(state, ctx).x);
    var cursorY = convoNode
      ? snap(Number(convoNode.y || 0))
      : snap(getViewportCenter(state, ctx).y - 120);

    var tempToReal = Object.create(null);
    var spawnedNodes = [];
    var spawnedEdges = [];
    var spawnedFrames = [];
    var arranged = [];
    var targetIds = [];

    var rawNodes = Array.isArray(op.nodes) ? op.nodes : [];
    for (var i = 0; i < rawNodes.length; i++) {
      var spec = rawNodes[i];
      if (!spec || typeof spec !== 'object') continue;
      var nType = spec.nodeType === 'sticky' ? 'sticky' : (spec.nodeType === 'shape' ? 'shape' : 'mindmap');
      var createdId = spec.id || ('ai_' + batchId + '_n' + (i + 1));
      var created = {
        id: createdId,
        storage: 'ephemeral',
        nodeType: nType,
        x: snap(typeof spec.x === 'number' ? spec.x : baseX),
        y: snap(typeof spec.y === 'number' ? spec.y : cursorY),
        title: String(spec.title || 'AI Suggestion'),
        markdown: String(spec.markdown || ''),
        uri: '',
        collapsed: false,
        color: spec.color || (nType === 'sticky' ? 'amber' : 'teal'),
        tentative: true,
        provenance: 'ai',
        tentativeBatchId: batchId,
      };
      if (convoNode && convoNode.id) created.parentId = convoNode.id;
      if (spec.shape) created.shape = String(spec.shape);
      if (spec.discourseRole) created.discourseRole = String(spec.discourseRole);
      if (spec.suggestedRdfType) created.suggestedRdfType = String(spec.suggestedRdfType);

      state.nodes.push(created);
      spawnedNodes.push(created);
      targetIds.push(created.id);
      if (spec.tempId) tempToReal[spec.tempId] = created.id;
      cursorY += 168;

      if (convoNode && convoNode.id) {
        var synthEdge = {
          id: 'synth_' + convoNode.id + '->' + created.id,
          source: convoNode.id,
          target: created.id,
          edgeKind: 'synthesized',
          label: 'synthesized',
          tentative: true,
          provenance: 'ai',
          batchId: batchId,
        };
        state.edges.push(synthEdge);
        spawnedEdges.push(synthEdge);
      }
    }

    var rawEdges = Array.isArray(op.edges) ? op.edges : [];
    for (var ei = 0; ei < rawEdges.length; ei++) {
      var es = rawEdges[ei];
      if (!es) continue;
      var rawFrom = String(es.from || es.source || '').trim();
      var rawTo = String(es.to || es.target || '').trim();
      var rawFromLower = rawFrom.toLowerCase();
      var fromId = (rawFromLower === 'root' || rawFromLower === 'convo')
        ? (convoNode ? convoNode.id : '')
        : (tempToReal[rawFrom] || rawFrom);
      var toId = tempToReal[rawTo] || rawTo;
      if (!fromId || !toId || fromId === toId) continue;

      var existingEdge = null;
      for (var exi = 0; exi < state.edges.length; exi++) {
        if (state.edges[exi].source === fromId && state.edges[exi].target === toId && !es.edgeKind) {
          existingEdge = state.edges[exi];
          break;
        }
      }
      if (existingEdge) {
        if (es.label) existingEdge.label = String(es.label);
        if (es.edgeKind) existingEdge.edgeKind = es.edgeKind;
        existingEdge.tentative = true;
        existingEdge.provenance = 'ai';
        existingEdge.batchId = batchId;
        continue;
      }

      var extraEdge = {
        id: 'ai_e_' + batchId + '_' + ei,
        source: fromId,
        target: toId,
        edgeKind: es.edgeKind || 'annotation',
        label: String(es.label || 'related'),
        tentative: true,
        provenance: 'ai',
        batchId: batchId,
      };
      state.edges.push(extraEdge);
      spawnedEdges.push(extraEdge);
      targetIds.push(extraEdge.id);
    }

    var rawFrames = Array.isArray(op.frames) ? op.frames : [];
    for (var fi = 0; fi < rawFrames.length; fi++) {
      var frSpec = rawFrames[fi];
      if (!frSpec || !frSpec.title) continue;
      var memberIds = (Array.isArray(frSpec.nodeIds) ? frSpec.nodeIds : [])
        .map(function (id) { return tempToReal[id] || id; });
      var fx = typeof frSpec.x === 'number' ? frSpec.x : baseX - 24;
      var fy = typeof frSpec.y === 'number' ? frSpec.y : (convoNode ? Number(convoNode.y || 0) - 48 : 96);
      var fw = typeof frSpec.width === 'number' ? frSpec.width : 360;
      var fh = typeof frSpec.height === 'number' ? frSpec.height : Math.max(240, spawnedNodes.length * 168 + 72);
      if (memberIds.length > 0 && typeof frSpec.x !== 'number') {
        var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
        for (var mi = 0; mi < memberIds.length; mi++) {
          var mn = findNodeById(state, memberIds[mi]);
          if (!mn) continue;
          var mw = Number(mn.width || DEFAULT_CARD_W);
          var mh = Number(mn.height || DEFAULT_CARD_H);
          if (mn.x < minX) minX = mn.x;
          if (mn.y < minY) minY = mn.y;
          if (mn.x + mw > maxX) maxX = mn.x + mw;
          if (mn.y + mh > maxY) maxY = mn.y + mh;
        }
        if (isFinite(minX)) {
          fx = snap(minX - 24);
          fy = snap(minY - 56);
          fw = snap((maxX - minX) + 48);
          fh = snap((maxY - minY) + 80);
        }
      }
      var newFrame = {
        id: 'ai_frame_' + batchId + '_' + fi,
        title: String(frSpec.title),
        mode: frSpec.mode || 'group',
        x: fx,
        y: fy,
        width: fw,
        height: fh,
        color: frSpec.color || '5',
        tentative: true,
        provenance: 'ai',
      };
      state.frames.push(newFrame);
      spawnedFrames.push(newFrame);
      targetIds.push(newFrame.id);
    }

    var rawArr = Array.isArray(op.arrangements) ? op.arrangements : [];
    if (rawArr.length > 0) {
      var prevMap = [];
      for (var ai = 0; ai < rawArr.length; ai++) {
        var arr = rawArr[ai];
        if (!arr || !arr.nodeId) continue;
        var targetId = tempToReal[arr.nodeId] || arr.nodeId;
        var targetNode = findNodeById(state, targetId);
        if (!targetNode) continue;
        prevMap.push({ nodeId: targetId, x: targetNode.x, y: targetNode.y });
        if (typeof arr.x === 'number') targetNode.x = snap(arr.x);
        else if (typeof arr.dx === 'number') targetNode.x = snap(Number(targetNode.x || 0) + arr.dx);
        if (typeof arr.y === 'number') targetNode.y = snap(arr.y);
        else if (typeof arr.dy === 'number') targetNode.y = snap(Number(targetNode.y || 0) + arr.dy);
        arranged.push(targetId);
        targetIds.push(targetId);
      }
      if (prevMap.length > 0) {
        state._tentativeArrangements[batchId] = prevMap;
      }
    }

    if (targetIds.length > 0) {
      recordLocalOp(state, 'ai_batch', targetIds, 'AI proposed tentative batch (' + spawnedNodes.length + ' cards, ' + spawnedEdges.length + ' edges)', 'ai');
    }
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('AI proposed tentative batch (' + spawnedNodes.length + ' cards)');
    } else if (ctx && typeof ctx.render === 'function') {
      ctx.render();
    }

    return {
      batchId: batchId,
      nodes: spawnedNodes,
      edges: spawnedEdges,
      frames: spawnedFrames,
      arranged: arranged,
    };
  }

  function _resolveBatchIdFromTarget(state, batchIdOrNodeId) {
    if (!state || !batchIdOrNodeId) return '';
    var target = String(batchIdOrNodeId);
    var nodes = Array.isArray(state.nodes) ? state.nodes : [];
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i] && nodes[i].id === target && nodes[i].tentativeBatchId) {
        return String(nodes[i].tentativeBatchId);
      }
    }
    var edges = Array.isArray(state.edges) ? state.edges : [];
    for (var j = 0; j < edges.length; j++) {
      if (edges[j] && edges[j].id === target && edges[j].batchId) {
        return String(edges[j].batchId);
      }
    }
    return target;
  }

  function acceptTentativeBatch(state, batchIdOrNodeId, ctx) {
    if (!state) return 0;
    var resolvedBatch = _resolveBatchIdFromTarget(state, batchIdOrNodeId);
    var count = 0;
    var nodes = Array.isArray(state.nodes) ? state.nodes : [];
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!n || !n.tentative) continue;
      if (n.tentativeBatchId === resolvedBatch || n.id === batchIdOrNodeId) {
        delete n.tentative;
        delete n.tentativeBatchId;
        if (n.provenance === 'ai') n.provenance = 'ai-accepted';
        count++;
      }
    }
    var edges = Array.isArray(state.edges) ? state.edges : [];
    for (var j = 0; j < edges.length; j++) {
      var e = edges[j];
      if (!e || !e.tentative) continue;
      if (e.batchId === resolvedBatch || e.id === batchIdOrNodeId) {
        delete e.tentative;
        delete e.batchId;
        if (e.provenance === 'ai') e.provenance = 'ai-accepted';
        count++;
      }
    }
    var frames = Array.isArray(state.frames) ? state.frames : [];
    for (var k = 0; k < frames.length; k++) {
      var f = frames[k];
      if (!f || !f.tentative) continue;
      if (String(f.id || '').indexOf(resolvedBatch) !== -1 || f.id === batchIdOrNodeId) {
        delete f.tentative;
        if (f.provenance === 'ai') f.provenance = 'ai-accepted';
        count++;
      }
    }
    if (state._tentativeArrangements) {
      delete state._tentativeArrangements[resolvedBatch];
    }
    if (count > 0) {
      if (ctx && typeof ctx.commitMutation === 'function') {
        ctx.commitMutation('Accepted AI tentative suggestions (' + count + ')');
      } else if (ctx && typeof ctx.render === 'function') {
        ctx.render();
      }
    }
    return count;
  }

  function dismissTentativeBatch(state, batchIdOrNodeId, ctx) {
    if (!state) return 0;
    var resolvedBatch = _resolveBatchIdFromTarget(state, batchIdOrNodeId);
    var removedNodeIds = new Set();
    var count = 0;

    if (Array.isArray(state.nodes)) {
      state.nodes = state.nodes.filter(function (n) {
        if (n && n.tentative && (n.tentativeBatchId === resolvedBatch || n.id === batchIdOrNodeId)) {
          removedNodeIds.add(n.id);
          count++;
          return false;
        }
        return true;
      });
    }
    if (Array.isArray(state.edges)) {
      state.edges = state.edges.filter(function (e) {
        if (!e) return false;
        if (removedNodeIds.has(e.source) || removedNodeIds.has(e.target)) {
          count++;
          return false;
        }
        if (e.tentative && (e.batchId === resolvedBatch || e.id === batchIdOrNodeId)) {
          count++;
          return false;
        }
        return true;
      });
    }
    if (Array.isArray(state.frames)) {
      state.frames = state.frames.filter(function (f) {
        if (f && f.tentative && (String(f.id || '').indexOf(resolvedBatch) !== -1 || f.id === batchIdOrNodeId)) {
          count++;
          return false;
        }
        return true;
      });
    }
    if (state._tentativeArrangements && Array.isArray(state._tentativeArrangements[resolvedBatch])) {
      var prevs = state._tentativeArrangements[resolvedBatch];
      for (var pi = 0; pi < prevs.length; pi++) {
        var tn = findNodeById(state, prevs[pi].nodeId);
        if (tn) {
          tn.x = prevs[pi].x;
          tn.y = prevs[pi].y;
          count++;
        }
      }
      delete state._tentativeArrangements[resolvedBatch];
    }

    if (count > 0) {
      if (ctx && typeof ctx.commitMutation === 'function') {
        ctx.commitMutation('Dismissed AI tentative suggestions');
      } else if (ctx && typeof ctx.render === 'function') {
        ctx.render();
      }
    }
    return count;
  }

  // ------------------------------------------------------------------
  // 3. Lens Frames (Extract Claims, Find Counter-Evidence, Commit-Then-Reveal)
  // ------------------------------------------------------------------

  function runLensFrame(state, opts, ctx) {
    if (!state) return Promise.resolve(null);
    var o = opts || {};
    var lensKind = o.lensKind === 'find_counter_evidence' ? 'find_counter_evidence' : 'extract_claims';
    var commitThenReveal = !!(o.commitThenReveal || o.commit_then_reveal);
    var userEdges = Array.isArray(o.userEdges) ? o.userEdges : [];
    var payload = {
      frameId: o.frameId || null,
      lensKind: lensKind,
      nodeIds: Array.isArray(o.nodeIds) ? o.nodeIds : [],
      commit_then_reveal: commitThenReveal,
      userEdges: userEdges,
      document: serializeDoc(state),
    };

    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/lens-frames/run', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      silent: true,
    })
      .then(function (r) {
        if (!r || !r.ok) throw new Error('Lens frame request failed');
        return r.json();
      })
      .then(function (res) {
        if (!res) return null;
        var applied = applyTentativeCanvasOp(state, null, {
          op: 'propose_ops',
          batchId: res.batchId,
          nodes: res.nodes || [],
          edges: (res.edges || []).map(function (e) {
            return {
              from: e.source,
              to: e.target,
              edgeKind: e.edgeKind || 'annotation',
              label: e.label || '',
            };
          }),
        }, ctx);
        state._lastLensComparisonDiff = res.comparisonDiff || null;
        if (commitThenReveal && res.comparisonDiff) {
          var d = res.comparisonDiff;
          showToast('Commit-then-reveal: ' + (d.matched ? d.matched.length : 0) + ' matched, ' + (d.aiOnly ? d.aiOnly.length : 0) + ' AI-only suggestions');
        }
        return Object.assign({}, res, { applied: applied });
      });
  }

  function openLensFrameDialog(state, frameOrNode, anchorEl, ctx) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();

    var isFrame = frameOrNode && frameOrNode.mode !== undefined;
    var pop = document.createElement('div');
    pop.className = 'spatial-popover spatial-lens-frame-popover';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Run AI Lens Frame');

    pop.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Lens Frame Instrument</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<form class="spatial-popover-form">',
        '<label class="spatial-popover-field">',
          '<span>Lens Mode</span>',
          '<select class="spatial-popover-select" name="lensKind">',
            '<option value="extract_claims">Extract Claims</option>',
            '<option value="find_counter_evidence">Find Counter-Evidence</option>',
          '</select>',
        '</label>',
        '<label class="spatial-formalize-check-row">',
          '<input type="checkbox" name="commitThenReveal" value="1">',
          '<span>Commit, then reveal (compare my edges against AI suggestions)</span>',
        '</label>',
        '<div class="spatial-lens-diff-result" hidden></div>',
        '<div class="spatial-popover-actions">',
          '<button type="button" class="spatial-popover-btn-secondary" data-action="cancel">Close</button>',
          '<button type="submit" class="spatial-popover-btn-primary">Run Lens</button>',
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
    pop.querySelector('[data-action="cancel"]').addEventListener('click', close);

    pop.querySelector('.spatial-popover-form').addEventListener('submit', function (e) {
      e.preventDefault();
      var lensKind = pop.querySelector('select[name="lensKind"]').value;
      var commitRev = !!pop.querySelector('input[name="commitThenReveal"]').checked;
      var nodeIds = [];
      if (!isFrame && frameOrNode && frameOrNode.id) {
        nodeIds.push(frameOrNode.id);
      } else if (state.selectedNodeId) {
        nodeIds.push(state.selectedNodeId);
      }
      var runBtn = pop.querySelector('button[type="submit"]');
      if (runBtn) { runBtn.disabled = true; runBtn.textContent = 'Running…'; }
      runLensFrame(state, {
        frameId: isFrame ? frameOrNode.id : null,
        lensKind: lensKind,
        nodeIds: nodeIds,
        commitThenReveal: commitRev,
      }, ctx).then(function (res) {
        if (commitRev && res && res.comparisonDiff) {
          var diffEl = pop.querySelector('.spatial-lens-diff-result');
          var d = res.comparisonDiff;
          diffEl.hidden = false;
          diffEl.innerHTML = [
            '<div><strong>Commit-Then-Reveal Comparison</strong></div>',
            '<div>Matched: ', (d.matched ? d.matched.length : 0),
              ' · Yours only: ', (d.userOnly ? d.userOnly.length : 0),
              ' · AI only: ', (d.aiOnly ? d.aiOnly.length : 0),
              ' (Agreement ', Math.round((d.agreementRatio || 0) * 100), '%)</div>',
          ].join('');
          if (runBtn) { runBtn.disabled = false; runBtn.textContent = 'Run Lens'; }
        } else {
          close();
        }
      }).catch(function () {
        if (runBtn) { runBtn.disabled = false; runBtn.textContent = 'Run Lens'; }
        showToast('Lens frame failed');
      });
    });

    return pop;
  }

  // ------------------------------------------------------------------
  // 4. Graph-Grounded Provocateur Nudges
  // ------------------------------------------------------------------

  function computeNudgesLocal(state) {
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    var edges = (state && Array.isArray(state.edges)) ? state.edges : [];
    var dismissed = new Set(Array.isArray(state && state.dismissedNudges) ? state.dismissedNudges : []);
    var nudges = [];

    var opposing = ['oppose', 'opposes', 'contradict', 'contradicts', 'refute', 'refutes', 'counter'];
    var incident = Object.create(null);
    for (var i = 0; i < nodes.length; i++) incident[nodes[i].id] = [];
    for (var ei = 0; ei < edges.length; ei++) {
      var ed = edges[ei];
      if (incident[ed.source]) incident[ed.source].push(ed);
      if (incident[ed.target]) incident[ed.target].push(ed);
    }
    for (var ni = 0; ni < nodes.length; ni++) {
      var n = nodes[ni];
      if (!n) continue;
      var role = String(n.discourseRole || '').toLowerCase();
      var tl = String(n.typeLabel || '').toLowerCase();
      if (role === 'claim' || tl.indexOf('claim') !== -1) {
        var inc = incident[n.id] || [];
        var hasCounter = inc.some(function (e) {
          var l = String(e.label || e.predicate || '').toLowerCase();
          return opposing.some(function (w) { return l.indexOf(w) !== -1; });
        });
        var nid = 'nudge_no_counter_' + n.id;
        if (!hasCounter && !dismissed.has(nid)) {
          nudges.push({
            id: nid,
            kind: 'claim_no_opposing_evidence',
            title: 'Claim lacks opposing evidence: ' + String(n.title || n.id).slice(0, 44),
            detail: 'Consider linking counter-evidence or running Find Counter-Evidence.',
            targetNodeIds: [n.id],
            suggestedAction: 'find_counter_evidence',
          });
        }
      }
    }
    return nudges.slice(0, 6);
  }

  function fetchNudges(state, ctx) {
    if (!state) return Promise.resolve([]);
    var dismissedParam = (Array.isArray(state.dismissedNudges) && state.dismissedNudges.length > 0)
      ? ('?dismissed=' + encodeURIComponent(state.dismissedNudges.join(',')))
      : '';
    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/nudges' + dismissedParam, { silent: true })
      .then(function (r) { return (r && r.ok && r.json) ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (res) {
        var dismissed = new Set(Array.isArray(state.dismissedNudges) ? state.dismissedNudges : []);
        var serverNudges = (res && Array.isArray(res.nudges)) ? res.nudges : [];
        var localNudges = computeNudgesLocal(state);
        var byId = Object.create(null);
        var merged = [];
        var all = serverNudges.concat(localNudges);
        for (var i = 0; i < all.length; i++) {
          var item = all[i];
          if (!item || !item.id || dismissed.has(item.id) || byId[item.id]) continue;
          byId[item.id] = true;
          merged.push(item);
        }
        state.nudgesList = merged;
        renderNudgesOverlay(state, ctx);
        return merged;
      });
  }

  function dismissNudge(state, nudgeId, ctx) {
    if (!state || !nudgeId) return false;
    if (!Array.isArray(state.dismissedNudges)) state.dismissedNudges = [];
    if (state.dismissedNudges.indexOf(nudgeId) === -1) {
      state.dismissedNudges.push(String(nudgeId));
    }
    state.nudgesList = (Array.isArray(state.nudgesList) ? state.nudgesList : []).filter(function (n) {
      return n && n.id !== nudgeId;
    });
    renderNudgesOverlay(state, ctx);
    if (ctx && typeof ctx.scheduleAutoSave === 'function') {
      ctx.scheduleAutoSave();
    }
    return true;
  }

  function renderNudgesOverlay(state, ctx) {
    if (!state || !state.viewport || typeof document === 'undefined') return;
    if (state.embedMode === 'readonly') return;
    var bar = state.viewport.querySelector('.spatial-nudges-bar');
    var dismissed = new Set(Array.isArray(state.dismissedNudges) ? state.dismissedNudges : []);
    var items = (Array.isArray(state.nudgesList) && state.nudgesList.length > 0)
      ? state.nudgesList
      : computeNudgesLocal(state);
    items = items.filter(function (n) { return n && !dismissed.has(n.id); });

    if (items.length === 0) {
      if (bar && bar.parentNode) bar.parentNode.removeChild(bar);
      return;
    }

    if (!bar) {
      bar = document.createElement('div');
      bar.className = 'spatial-nudges-bar';
      bar.setAttribute('data-role', 'canvas-nudges-bar');
      bar.setAttribute('aria-label', 'Graph-grounded provocateur nudges');
      state.viewport.appendChild(bar);
      bar.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
      bar.addEventListener('click', function (e) {
        e.stopPropagation();
        var toggleBtn = e.target.closest ? e.target.closest('[data-toggle-nudges]') : null;
        if (toggleBtn) {
          state.nudgesOpen = !state.nudgesOpen;
          renderNudgesOverlay(state, ctx);
          return;
        }
        var disBtn = e.target.closest ? e.target.closest('[data-dismiss-nudge]') : null;
        if (disBtn) {
          dismissNudge(state, disBtn.getAttribute('data-dismiss-nudge'), ctx);
          return;
        }
        var focusBtn = e.target.closest ? e.target.closest('[data-focus-nudge]') : null;
        if (focusBtn) {
          var nid = focusBtn.getAttribute('data-focus-nudge');
          var targetNudge = (state.nudgesList || computeNudgesLocal(state)).find(function (x) { return x && x.id === nid; });
          if (targetNudge && Array.isArray(targetNudge.targetNodeIds) && targetNudge.targetNodeIds.length > 0) {
            var vpMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.viewport;
            if (vpMod && typeof vpMod.zoomToNodes === 'function') {
              vpMod.zoomToNodes(state, targetNudge.targetNodeIds);
            }
            if (ctx && typeof ctx.selectNode === 'function') {
              ctx.selectNode(targetNudge.targetNodeIds[0]);
            }
          }
        }
      });
    }

    // Nudges rest as one compact counter chip and open on demand so they never cover cards/frames.
    var shown = items.slice(0, 3);
    var isOpen = !!state.nudgesOpen;
    bar.classList.toggle('is-open', isOpen);
    var pillsHtml = shown.map(function (n) {
      return '<div class="spatial-nudge-pill" data-nudge-id="' + escapeHtml(n.id) + '" title="' + escapeHtml(n.detail || '') + '">'
        + '<button type="button" class="spatial-nudge-focus" data-focus-nudge="' + escapeHtml(n.id) + '">'
          + '<span class="spatial-nudge-dot" aria-hidden="true"></span>'
          + '<span class="spatial-nudge-text">' + escapeHtml(n.title) + '</span>'
        + '</button>'
        + '<button type="button" class="spatial-nudge-dismiss" data-dismiss-nudge="' + escapeHtml(n.id) + '" aria-label="Dismiss nudge">\u00d7</button>'
        + '</div>';
    }).join('');
    bar.innerHTML = '<button type="button" class="spatial-nudges-toggle" data-toggle-nudges="1" aria-expanded="' + (isOpen ? 'true' : 'false') + '"'
      + ' title="Suggestions grounded in this board and your graph">'
      + '<span class="spatial-nudge-dot" aria-hidden="true"></span>'
      + '<span class="spatial-nudges-count">' + shown.length + (shown.length === 1 ? ' suggestion' : ' suggestions') + '</span>'
      + '</button>'
      + '<div class="spatial-nudges-list"' + (isOpen ? '' : ' hidden') + '>' + pillsHtml + '</div>';
  }

  // ------------------------------------------------------------------
  // 5. Generated Diagrams (Transitive Tree, SHACL Class Diagram, Brain Layout)
  // ------------------------------------------------------------------

  function generateDiagram(state, opts, ctx) {
    if (!state) return Promise.resolve(null);
    var o = opts || {};
    var center = getViewportCenter(state, ctx);
    var mode = o.mode || 'shacl_class_diagram';
    var payload = {
      mode: mode,
      rootIri: o.rootIri || state.selectedNodeId || null,
      predicateIri: o.predicateIri || null,
      depth: typeof o.depth === 'number' ? o.depth : 3,
      originX: typeof o.originX === 'number' ? o.originX : snap(center.x - 160),
      originY: typeof o.originY === 'number' ? o.originY : snap(center.y - 120),
      document: serializeDoc(state),
    };

    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/generate-diagram', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      silent: true,
    })
      .then(function (r) {
        if (!r || !r.ok) {
          return r && r.json ? r.json().then(function (err) {
            throw new Error((err && err.detail) || 'Generate diagram failed');
          }) : Promise.reject(new Error('Generate diagram failed'));
        }
        return r.json();
      })
      .then(function (res) {
        if (!res) return null;
        if (!Array.isArray(state.nodes)) state.nodes = [];
        if (!Array.isArray(state.edges)) state.edges = [];

        var existingById = Object.create(null);
        for (var i = 0; i < state.nodes.length; i++) {
          existingById[state.nodes[i].id] = state.nodes[i];
        }
        var existingEdgeIds = Object.create(null);
        for (var j = 0; j < state.edges.length; j++) {
          existingEdgeIds[state.edges[j].id] = true;
        }

        var addedIds = [];
        var movedIds = [];
        if (Array.isArray(res.nodes)) {
          for (var ni = 0; ni < res.nodes.length; ni++) {
            var gn = res.nodes[ni];
            if (!gn || !gn.id) continue;
            if (existingById[gn.id]) {
              existingById[gn.id].x = gn.x;
              existingById[gn.id].y = gn.y;
              movedIds.push(gn.id);
            } else {
              state.nodes.push(gn);
              existingById[gn.id] = gn;
              addedIds.push(gn.id);
            }
          }
        }
        if (res.nodePositions && typeof res.nodePositions === 'object') {
          var posKeys = Object.keys(res.nodePositions);
          for (var pk = 0; pk < posKeys.length; pk++) {
            var idKey = posKeys[pk];
            var target = existingById[idKey];
            if (target && res.nodePositions[idKey]) {
              target.x = res.nodePositions[idKey].x;
              target.y = res.nodePositions[idKey].y;
              if (addedIds.indexOf(idKey) === -1) movedIds.push(idKey);
            }
          }
        }
        if (Array.isArray(res.edges)) {
          for (var ei = 0; ei < res.edges.length; ei++) {
            var ge = res.edges[ei];
            if (ge && ge.id && !existingEdgeIds[ge.id]) {
              state.edges.push(ge);
              existingEdgeIds[ge.id] = true;
            }
          }
        }

        if (addedIds.length > 0) recordLocalOp(state, 'placed', addedIds, res.summary || ('Generated ' + mode));
        if (movedIds.length > 0) recordLocalOp(state, 'moved', movedIds, res.summary || ('Layout ' + mode));

        if (ctx && typeof ctx.commitMutation === 'function') {
          ctx.commitMutation(res.summary || ('Generated ' + mode + ' diagram'));
        } else if (ctx && typeof ctx.render === 'function') {
          ctx.render();
        }
        return res;
      });
  }

  function openGenerateDiagramDialog(state, anchorEl, ctx) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();

    var selectedNode = state.selectedNodeId ? findNodeById(state, state.selectedNodeId) : null;
    var defaultRoot = (selectedNode && (selectedNode.uri || selectedNode.id)) || '';

    var pop = document.createElement('div');
    pop.className = 'spatial-popover spatial-diagram-popover';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Generate Diagram');

    pop.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Generate Diagram</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<form class="spatial-popover-form">',
        '<label class="spatial-popover-field">',
          '<span>Diagram Mode</span>',
          '<select class="spatial-popover-select" name="mode">',
            '<option value="shacl_class_diagram">SHACL Class Diagram (Mental Models)</option>',
            '<option value="transitive_tree">Transitive Predicate Tree</option>',
            '<option value="brain_layout">Brain Layout (Compass N/S/E/W)</option>',
          '</select>',
        '</label>',
        '<div class="spatial-diagram-tree-fields" hidden>',
          '<label class="spatial-popover-field">',
            '<span>Root Object IRI</span>',
            '<input type="text" class="spatial-popover-input" name="rootIri" value="', escapeHtml(defaultRoot), '" placeholder="urn:sempkm:...">',
          '</label>',
          '<label class="spatial-popover-field">',
            '<span>Predicate IRI</span>',
            '<input type="text" class="spatial-popover-input" name="predicateIri" value="http://www.w3.org/2004/02/skos/core#broader" placeholder="http://... or urn:...">',
          '</label>',
        '</div>',
        '<div class="spatial-popover-error" hidden></div>',
        '<div class="spatial-popover-actions">',
          '<button type="button" class="spatial-popover-btn-secondary" data-action="macro-toggle">',
            (isMacroClusterActive(state) ? 'Show Cards' : 'Macro Clusters'),
          '</button>',
          '<button type="submit" class="spatial-popover-btn-primary">Generate</button>',
        '</div>',
      '</form>',
    ].join('');

    positionPopover(pop, anchorEl, 390);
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

    var modeSelect = pop.querySelector('select[name="mode"]');
    var treeFields = pop.querySelector('.spatial-diagram-tree-fields');
    modeSelect.addEventListener('change', function () {
      var m = modeSelect.value;
      treeFields.hidden = (m === 'shacl_class_diagram');
    });

    pop.querySelector('[data-action="macro-toggle"]').addEventListener('click', function () {
      toggleMacroClusters(state, undefined, ctx);
      close();
    });

    pop.querySelector('.spatial-popover-form').addEventListener('submit', function (e) {
      e.preventDefault();
      var errEl = pop.querySelector('.spatial-popover-error');
      errEl.hidden = true;
      var m = modeSelect.value;
      var rIri = String(pop.querySelector('input[name="rootIri"]').value || '').trim();
      var pIri = String(pop.querySelector('input[name="predicateIri"]').value || '').trim();
      generateDiagram(state, {
        mode: m,
        rootIri: rIri || defaultRoot || null,
        predicateIri: m === 'transitive_tree' ? pIri : null,
      }, ctx).then(function () {
        close();
      }).catch(function (err) {
        errEl.textContent = (err && err.message) ? err.message : 'Diagram generation failed';
        errEl.hidden = false;
      });
    });

    return pop;
  }

  // ------------------------------------------------------------------
  // 6. Macro-Zoom Cluster Aggregation (< 0.35 zoom or Macro toggle)
  // ------------------------------------------------------------------

  function isMacroClusterActive(state) {
    if (!state || !Array.isArray(state.nodes)) return false;
    if (state.macroClusterForce === false) return false;
    if (state.macroClusterForce === true) return state.nodes.length >= 2;
    if (state.selectedEdgeId) return false;
    return typeof state.scale === 'number' && state.scale < MACRO_CLUSTER_THRESHOLD && state.nodes.length >= 2;
  }

  function getNodeClusterType(node) {
    if (!node) return { key: 'card', label: 'Card', color: '#0d9488' };
    if (node.typeLabel) {
      return {
        key: String(node.typeIri || node.typeLabel),
        label: String(node.typeLabel),
        color: String(node.typeColor || '#0d9488'),
      };
    }
    if (node.nodeType === 'sticky') return { key: 'sticky', label: 'Sticky', color: '#d97706' };
    if (node.nodeType === 'shape') return { key: 'shape', label: 'Shape', color: '#2563eb' };
    if (node.storage === 'ephemeral') return { key: 'draft', label: 'Draft', color: '#64748b' };
    return { key: 'object', label: 'Object', color: '#0d9488' };
  }

  function computeMacroClusters(state) {
    if (
      state
      && state.macroClusterForce !== true
      && typeof state.scale === 'number'
      && state.scale >= MACRO_CLUSTER_THRESHOLD
      && state.macroClusterExpandedTypes
      && typeof state.macroClusterExpandedTypes.clear === 'function'
      && state.macroClusterExpandedTypes.size > 0
    ) {
      state.macroClusterExpandedTypes.clear();
    }
    if (!isMacroClusterActive(state)) {
      return { active: false, clusters: [], bundledEdges: [], clusteredNodeIds: new Set() };
    }
    var nodes = Array.isArray(state.nodes) ? state.nodes : [];
    var edges = Array.isArray(state.edges) ? state.edges : [];
    var expanded = (state.macroClusterExpandedTypes && typeof state.macroClusterExpandedTypes.has === 'function')
      ? state.macroClusterExpandedTypes
      : new Set();

    var byType = Object.create(null);
    var order = [];
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!n || n.nodeType === 'embed') continue;
      var info = getNodeClusterType(n);
      if (expanded.has(info.key)) continue;
      if (!byType[info.key]) {
        byType[info.key] = {
          clusterKey: info.key,
          typeLabel: info.label,
          typeColor: info.color,
          nodes: [],
        };
        order.push(info.key);
      }
      byType[info.key].nodes.push(n);
    }

    var clusters = [];
    var nodeToCluster = Object.create(null);
    var clusteredNodeIds = new Set();

    for (var ci = 0; ci < order.length; ci++) {
      var g = byType[order[ci]];
      if (g.nodes.length < 2) continue;
      var minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      var ids = [];
      for (var ni = 0; ni < g.nodes.length; ni++) {
        var cn = g.nodes[ni];
        ids.push(cn.id);
        nodeToCluster[cn.id] = g.clusterKey;
        clusteredNodeIds.add(cn.id);
        var nw = Number(cn.width || DEFAULT_CARD_W);
        var nh = Number(cn.height || DEFAULT_CARD_H);
        if (cn.x < minX) minX = cn.x;
        if (cn.y < minY) minY = cn.y;
        if (cn.x + nw > maxX) maxX = cn.x + nw;
        if (cn.y + nh > maxY) maxY = cn.y + nh;
      }
      var cx = Math.round((minX + maxX) / 2 - 140);
      var cy = Math.round((minY + maxY) / 2 - 70);
      clusters.push({
        clusterKey: g.clusterKey,
        typeLabel: g.typeLabel,
        typeColor: g.typeColor,
        count: g.nodes.length,
        label: g.nodes.length + ' \u00d7 ' + g.typeLabel,
        nodeIds: ids,
        x: cx,
        y: cy,
        width: 280,
        height: 140,
      });
    }

    var edgeBundlesMap = Object.create(null);
    var bundledEdges = [];
    for (var ei = 0; ei < edges.length; ei++) {
      var e = edges[ei];
      if (!e) continue;
      var sc = nodeToCluster[e.source];
      var tc = nodeToCluster[e.target];
      if (!sc || !tc || sc === tc) continue;
      var bKey = sc + '->' + tc;
      if (!edgeBundlesMap[bKey]) {
        edgeBundlesMap[bKey] = { sourceCluster: sc, targetCluster: tc, count: 0 };
        bundledEdges.push(edgeBundlesMap[bKey]);
      }
      edgeBundlesMap[bKey].count += 1;
    }

    return {
      active: clusters.length > 0,
      clusters: clusters,
      bundledEdges: bundledEdges,
      clusteredNodeIds: clusteredNodeIds,
    };
  }

  function stepDownMacroCluster(state, clusterKey, ctx) {
    if (!state || !clusterKey) return false;
    if (!state.macroClusterExpandedTypes || typeof state.macroClusterExpandedTypes.add !== 'function') {
      state.macroClusterExpandedTypes = new Set();
    }
    state.macroClusterExpandedTypes.add(String(clusterKey));
    var targetNodes = [];
    for (var i = 0; i < (state.nodes || []).length; i++) {
      if (getNodeClusterType(state.nodes[i]).key === clusterKey) {
        targetNodes.push(state.nodes[i].id);
      }
    }
    var vpMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.viewport;
    if (state.scale < MACRO_CLUSTER_THRESHOLD && vpMod && typeof vpMod.setZoomScale === 'function') {
      vpMod.setZoomScale(state, 0.75);
    }
    if (targetNodes.length > 0 && vpMod && typeof vpMod.zoomToNodes === 'function') {
      vpMod.zoomToNodes(state, targetNodes);
    }
    if (ctx && typeof ctx.render === 'function') ctx.render();
    else renderMacroClustersOverlay(state, ctx);
    return true;
  }

  function toggleMacroClusters(state, forceVal, ctx) {
    if (!state) return false;
    if (typeof forceVal === 'boolean' || forceVal === null) {
      state.macroClusterForce = forceVal;
    } else {
      state.macroClusterForce = isMacroClusterActive(state) ? false : true;
    }
    if (state.macroClusterExpandedTypes && typeof state.macroClusterExpandedTypes.clear === 'function') {
      state.macroClusterExpandedTypes.clear();
    }
    if (ctx && typeof ctx.render === 'function') ctx.render();
    else renderMacroClustersOverlay(state, ctx);
    syncSourcesAiToolbarStates(state);
    return isMacroClusterActive(state);
  }

  function renderMacroClustersOverlay(state, ctx) {
    if (!state || !state.viewport || typeof document === 'undefined') return;
    if (ctx) state._sourcesAiCtx = ctx;
    var computed = computeMacroClusters(state);
    state._macroClusteredNodeIds = computed.clusteredNodeIds;

    if (state.rootEl && state.rootEl.setAttribute) {
      state.rootEl.setAttribute('data-macro-clusters', computed.active ? 'true' : 'false');
    }

    // Apply .is-macro-clustered directly to mounted node DOM elements for instant responsiveness
    if (state.nodeElements && typeof state.nodeElements.forEach === 'function') {
      state.nodeElements.forEach(function (el, nid) {
        if (el && el.classList) {
          el.classList.toggle('is-macro-clustered', computed.clusteredNodeIds.has(nid));
        }
      });
    }

    var layer = state.macroClustersLayer;
    if (!computed.active) {
      if (layer && layer.parentNode) layer.parentNode.removeChild(layer);
      state.macroClustersLayer = null;
      return;
    }

    if (!layer) {
      layer = document.createElement('div');
      layer.className = 'spatial-macro-clusters-layer';
      state.viewport.appendChild(layer);
      state.macroClustersLayer = layer;
      layer.addEventListener('click', function (e) {
        var card = e.target.closest ? e.target.closest('.spatial-macro-cluster-node') : null;
        if (!card) return;
        e.stopPropagation();
        var key = card.getAttribute('data-cluster-key');
        var activeCtx = ctx || (state && state._sourcesAiCtx) || null;
        if (key) stepDownMacroCluster(state, key, activeCtx);
      });
    }
    layer.style.transform = 'translate(' + state.translateX + 'px, ' + state.translateY + 'px) scale(' + state.scale + ')';

    var clusterByKey = Object.create(null);
    for (var i = 0; i < computed.clusters.length; i++) {
      clusterByKey[computed.clusters[i].clusterKey] = computed.clusters[i];
    }

    var htmlParts = [];
    if (computed.bundledEdges.length > 0) {
      htmlParts.push('<svg class="spatial-macro-cluster-edges" width="1" height="1" overflow="visible">');
      for (var ei = 0; ei < computed.bundledEdges.length; ei++) {
        var be = computed.bundledEdges[ei];
        var sc = clusterByKey[be.sourceCluster];
        var tc = clusterByKey[be.targetCluster];
        if (!sc || !tc) continue;
        var x1 = sc.x + sc.width / 2;
        var y1 = sc.y + sc.height / 2;
        var x2 = tc.x + tc.width / 2;
        var y2 = tc.y + tc.height / 2;
        var mx = Math.round((x1 + x2) / 2);
        var my = Math.round((y1 + y2) / 2);
        htmlParts.push(
          '<line x1="', x1, '" y1="', y1, '" x2="', x2, '" y2="', y2, '" class="spatial-macro-bundle-line"></line>',
          '<g transform="translate(', mx, ',', my, ')">',
            '<rect x="-24" y="-12" width="48" height="24" rx="12" class="spatial-macro-bundle-pill"></rect>',
            '<text x="0" y="4" text-anchor="middle" class="spatial-macro-bundle-text">', be.count, ' edges</text>',
          '</g>'
        );
      }
      htmlParts.push('</svg>');
    }

    for (var ci = 0; ci < computed.clusters.length; ci++) {
      var c = computed.clusters[ci];
      htmlParts.push(
        '<button type="button" class="spatial-macro-cluster-node" data-cluster-key="', escapeHtml(c.clusterKey),
        '" style="transform:translate3d(', c.x, 'px,', c.y, 'px,0);width:', c.width, 'px;height:', c.height, 'px;--cluster-color:', escapeHtml(c.typeColor), '">',
          '<span class="spatial-macro-cluster-count">', escapeHtml(c.label), '</span>',
          '<span class="spatial-macro-cluster-sub">Click to step down into ', c.count, ' cards</span>',
        '</button>'
      );
    }

    layer.innerHTML = htmlParts.join('');
  }

  // ------------------------------------------------------------------
  // 7. Operation-Log Canvas Timeline Scrubber
  // ------------------------------------------------------------------

  function fetchTimeline(state, nodeId) {
    if (!state) return Promise.resolve({ totalOps: 0, entries: [], nodeHistory: {} });
    var qs = nodeId ? ('?node_id=' + encodeURIComponent(nodeId)) : '';
    return getApiFetch()('/api/canvas/' + encodeURIComponent(getCanvasId(state)) + '/timeline' + qs, { silent: true })
      .then(function (r) { return (r && r.ok && r.json) ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (res) {
        var serverEntries = (res && Array.isArray(res.entries)) ? res.entries : [];
        var localEntries = Array.isArray(state.opLog) ? state.opLog : [];
        var byOpId = Object.create(null);
        var merged = [];
        serverEntries.concat(localEntries).forEach(function (entry) {
          if (!entry || !entry.opId || byOpId[entry.opId]) return;
          if (nodeId && (!Array.isArray(entry.targetIds) || entry.targetIds.indexOf(nodeId) === -1)) return;
          byOpId[entry.opId] = true;
          merged.push(entry);
        });
        return {
          totalOps: merged.length,
          entries: merged,
          nodeHistory: (res && res.nodeHistory) || {},
        };
      });
  }

  function applyTimelineHighlight(state, entry, allEntries, stepIdx) {
    if (!state) return;
    if (!entry) {
      state._timelineHighlightIds = null;
      state._timelineFutureIds = null;
      if (state.nodeElements && typeof state.nodeElements.forEach === 'function') {
        state.nodeElements.forEach(function (el) {
          if (el && el.classList) {
            el.classList.remove('is-timeline-highlight');
            el.classList.remove('is-timeline-future');
          }
        });
      }
      if (state.viewport) {
        var inkPathsReset = state.viewport.querySelectorAll('.spatial-ink-layer path');
        for (var ir = 0; ir < inkPathsReset.length; ir++) {
          inkPathsReset[ir].classList.remove('is-timeline-future-stroke');
        }
      }
      return;
    }

    var activeIds = new Set(Array.isArray(entry.targetIds) ? entry.targetIds.map(String) : []);
    state._timelineHighlightIds = activeIds;

    // Identify cards whose first recorded appearance in the timeline is strictly AFTER stepIdx
    var seenUpToStep = new Set();
    var futureOnlyIds = new Set();
    if (Array.isArray(allEntries) && typeof stepIdx === 'number') {
      for (var ei = 0; ei < allEntries.length; ei++) {
        var eItem = allEntries[ei];
        var tIds = (eItem && Array.isArray(eItem.targetIds)) ? eItem.targetIds : [];
        for (var ti = 0; ti < tIds.length; ti++) {
          var sid = String(tIds[ti]);
          if (ei <= stepIdx) {
            seenUpToStep.add(sid);
          } else if (!seenUpToStep.has(sid)) {
            futureOnlyIds.add(sid);
          }
        }
      }
    }
    state._timelineFutureIds = futureOnlyIds;

    if (state.nodeElements && typeof state.nodeElements.forEach === 'function') {
      state.nodeElements.forEach(function (el, nid) {
        if (el && el.classList) {
          el.classList.toggle('is-timeline-highlight', activeIds.has(nid));
          el.classList.toggle('is-timeline-future', futureOnlyIds.has(nid) && !activeIds.has(nid));
        }
      });
    }

    // Dim/hide ink strokes created after the scrubbed timestamp
    if (state.viewport && entry.timestamp) {
      var cutoffMs = Date.parse(String(entry.timestamp));
      if (!isNaN(cutoffMs)) {
        var strokes = Array.isArray(state.inkStrokes) ? state.inkStrokes : [];
        var inkPaths = state.viewport.querySelectorAll('.spatial-ink-layer path');
        for (var si = 0; si < inkPaths.length; si++) {
          var strokeObj = strokes[si];
          var sTs = strokeObj && (strokeObj.createdAt || strokeObj.timestamp);
          var sMs = sTs ? Date.parse(String(sTs)) : NaN;
          var isFutureStroke = !isNaN(sMs) && sMs > cutoffMs;
          inkPaths[si].classList.toggle('is-timeline-future-stroke', isFutureStroke);
        }
      }
    }
  }

  function openTimelineScrubber(state, anchorEl, ctx) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    dismissActivePopover();

    var pop = document.createElement('div');
    pop.className = 'spatial-popover spatial-timeline-popover';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Canvas Timeline Scrubber');

    var nodeOptions = ['<option value="">All Board Operations</option>'];
    (state.nodes || []).forEach(function (n) {
      if (!n || !n.id) return;
      var sel = state.selectedNodeId === n.id ? ' selected' : '';
      nodeOptions.push('<option value="' + escapeHtml(n.id) + '"' + sel + '>' + escapeHtml(n.title || n.id) + '</option>');
    });

    pop.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Canvas Timeline Scrubber</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-timeline-controls">',
        '<label class="spatial-popover-field">',
          '<span>Filter by card (when this card was placed, moved, or annotated)</span>',
          '<select class="spatial-popover-select" data-role="timeline-node-filter">', nodeOptions.join(''), '</select>',
        '</label>',
        '<div class="spatial-timeline-scrubber-row">',
          '<input type="range" class="spatial-timeline-slider" data-role="timeline-slider" min="0" max="0" value="0" disabled>',
          '<span class="spatial-timeline-counter" data-role="timeline-counter">0 / 0</span>',
        '</div>',
        '<div class="spatial-timeline-active-readout" data-role="timeline-readout">No recorded operations yet. Save changes to build timeline history.</div>',
      '</div>',
      '<div class="spatial-popover-list spatial-timeline-list"></div>',
    ].join('');

    positionPopover(pop, anchorEl, 430);
    document.body.appendChild(pop);

    var detach = null;
    function close() {
      applyTimelineHighlight(state, null);
      state.timelinePreviewIndex = null;
      if (pop.parentNode) pop.parentNode.removeChild(pop);
      if (detach) detach();
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === pop) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    detach = attachModalDismiss(pop, anchorEl, close);
    registerActivePopover(pop, close);
    pop.querySelector('.spatial-popover-close').addEventListener('click', close);

    var filterEl = pop.querySelector('[data-role="timeline-node-filter"]');
    var sliderEl = pop.querySelector('[data-role="timeline-slider"]');
    var counterEl = pop.querySelector('[data-role="timeline-counter"]');
    var readoutEl = pop.querySelector('[data-role="timeline-readout"]');
    var listEl = pop.querySelector('.spatial-timeline-list');
    var entries = [];

    function selectStep(idx) {
      if (!entries.length) {
        applyTimelineHighlight(state, null);
        sliderEl.max = '0';
        sliderEl.value = '0';
        counterEl.textContent = '0 / 0';
        readoutEl.textContent = 'No matching operations recorded yet.';
        return;
      }
      var total = entries.length;
      var parsed = parseInt(idx, 10);
      if (isNaN(parsed)) parsed = 0;
      var clamped = Math.max(0, Math.min(total - 1, parsed));
      state.timelinePreviewIndex = clamped;
      sliderEl.max = String(total - 1);
      sliderEl.value = String(clamped);
      counterEl.textContent = (clamped + 1) + ' / ' + total;
      var entry = entries[clamped];
      applyTimelineHighlight(state, entry, entries, clamped);
      readoutEl.innerHTML = '<strong>' + escapeHtml(entry.kind) + '</strong> · '
        + escapeHtml(entry.summary || '')
        + ' <small>(' + escapeHtml(String(entry.timestamp || '').slice(0, 19).replace('T', ' ')) + ')</small>';
      var rows = listEl.querySelectorAll('.spatial-timeline-row');
      for (var ri = 0; ri < rows.length; ri++) {
        rows[ri].classList.toggle('is-active', ri === clamped);
      }
    }

    function refresh(nodeId) {
      fetchTimeline(state, nodeId || '').then(function (data) {
        entries = (data && Array.isArray(data.entries)) ? data.entries : [];
        if (entries.length === 0) {
          sliderEl.disabled = true;
          sliderEl.max = '0';
          sliderEl.value = '0';
          listEl.innerHTML = '<div class="spatial-popover-empty">No operations recorded for this selection yet.</div>';
          selectStep(0);
          return;
        }
        sliderEl.disabled = false;
        sliderEl.min = '0';
        sliderEl.max = String(entries.length - 1);
        listEl.innerHTML = entries.map(function (entry, idx) {
          return '<button type="button" class="spatial-popover-item spatial-timeline-row" data-timeline-idx="' + idx + '">'
            + '<span class="spatial-timeline-kind">' + escapeHtml(entry.kind) + '</span>'
            + '<span class="spatial-popover-item-title">' + escapeHtml(entry.summary || entry.opId) + '</span>'
            + '<span class="spatial-popover-badge">' + escapeHtml(String(entry.timestamp || '').slice(11, 19)) + '</span>'
            + '</button>';
        }).join('');
        selectStep(entries.length - 1);
      });
    }

    filterEl.addEventListener('change', function () {
      refresh(filterEl.value);
    });
    sliderEl.addEventListener('input', function () {
      selectStep(parseInt(sliderEl.value, 10) || 0);
    });
    listEl.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('[data-timeline-idx]') : null;
      if (!btn) return;
      selectStep(parseInt(btn.getAttribute('data-timeline-idx'), 10) || 0);
    });

    refresh(filterEl.value);
    return pop;
  }

  // ------------------------------------------------------------------
  // 8. Desktop-First Ink Annotation Layer (Pen, Highlighter, Eraser)
  // ------------------------------------------------------------------

  function buildStrokePathD(points) {
    if (!Array.isArray(points) || points.length === 0) return '';
    var validPts = [];
    for (var vi = 0; vi < points.length; vi++) {
      var pt = points[vi];
      if (!pt || typeof pt !== 'object') continue;
      var px = Number(pt.x);
      var py = Number(pt.y);
      if (!Number.isFinite(px) || !Number.isFinite(py)) continue;
      validPts.push({ x: px, y: py });
    }
    if (validPts.length === 0) return '';
    if (validPts.length === 1) {
      var p = validPts[0];
      return 'M ' + Math.round(p.x * 10) / 10 + ' ' + Math.round(p.y * 10) / 10 + ' l 0.1 0.1';
    }
    var parts = ['M ' + (Math.round(validPts[0].x * 10) / 10) + ' ' + (Math.round(validPts[0].y * 10) / 10)];
    for (var i = 1; i < validPts.length - 1; i++) {
      var midX = (validPts[i].x + validPts[i + 1].x) / 2;
      var midY = (validPts[i].y + validPts[i + 1].y) / 2;
      parts.push(
        'Q ' + (Math.round(validPts[i].x * 10) / 10) + ' ' + (Math.round(validPts[i].y * 10) / 10)
        + ' ' + (Math.round(midX * 10) / 10) + ' ' + (Math.round(midY * 10) / 10)
      );
    }
    var last = validPts[validPts.length - 1];
    parts.push('L ' + (Math.round(last.x * 10) / 10) + ' ' + (Math.round(last.y * 10) / 10));
    return parts.join(' ');
  }

  function sanitizeInkWidth(val, isHl) {
    var w = Number(val);
    if (!Number.isFinite(w) || w <= 0) return isHl ? 14 : 2.5;
    return Math.min(80, w);
  }

  function sanitizeInkOpacity(val, isHl) {
    var op = Number(val);
    if (!Number.isFinite(op) || op < 0 || op > 1) return isHl ? 0.38 : 0.92;
    return op;
  }

  function buildInkSvgExportMarkup(state) {
    var strokes = (state && Array.isArray(state.inkStrokes)) ? state.inkStrokes : [];
    if (strokes.length === 0) return '';
    var inner = [];
    for (var i = 0; i < strokes.length; i++) {
      var s = strokes[i];
      if (!s || !Array.isArray(s.points) || s.points.length === 0) continue;
      var d = buildStrokePathD(s.points);
      if (!d) continue;
      var isHl = s.tool === 'highlighter';
      var strokeWidth = sanitizeInkWidth(s.width, isHl);
      var opacity = sanitizeInkOpacity(s.opacity, isHl);
      inner.push(
        '<path d="', escapeHtml(d), '" fill="none" stroke="', escapeHtml(String(s.color || '#0d9488')),
        '" stroke-width="', strokeWidth, '" stroke-opacity="', opacity,
        '" stroke-linecap="round" stroke-linejoin="round"></path>'
      );
    }
    if (inner.length === 0) return '';
    return '<g class="spatial-export-ink">' + inner.join('') + '</g>';
  }

  function ensureInkLayer(state, ctx) {
    if (!state || !state.viewport || typeof document === 'undefined') return null;
    if (state.inkLayer && state.inkLayer.parentNode === state.viewport && state.inkWorldG) {
      return state.inkLayer;
    }
    var existing = state.viewport.querySelector('svg.spatial-ink-overlay');
    if (existing) existing.remove();

    var svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('class', 'spatial-ink-overlay');
    svg.setAttribute('width', '100%');
    svg.setAttribute('height', '100%');
    svg.setAttribute('aria-label', 'Canvas ink annotation layer');

    var worldG = document.createElementNS(SVG_NS, 'g');
    worldG.setAttribute('class', 'spatial-ink-world');
    worldG.setAttribute(
      'transform',
      'translate(' + (state.translateX || 0) + ' ' + (state.translateY || 0) + ') scale(' + (state.scale || 1) + ')'
    );
    svg.appendChild(worldG);
    state.viewport.appendChild(svg);

    state.inkLayer = svg;
    state.inkWorldG = worldG;
    bindInkPointerEvents(state, svg, ctx);
    return svg;
  }

  function renderInkStrokes(state, ctx) {
    if (!state || !state.viewport) return;
    var strokes = Array.isArray(state.inkStrokes) ? state.inkStrokes : [];
    if (strokes.length === 0 && !state.inkMode) {
      if (state.inkLayer && state.inkLayer.parentNode) {
        state.inkLayer.parentNode.removeChild(state.inkLayer);
      }
      state.inkLayer = null;
      state.inkWorldG = null;
      return;
    }
    var svg = ensureInkLayer(state, ctx);
    if (!svg || !state.inkWorldG) return;
    svg.classList.toggle('is-ink-active', !!state.inkMode);

    var parts = [];
    for (var i = 0; i < strokes.length; i++) {
      var s = strokes[i];
      if (!s || !Array.isArray(s.points) || s.points.length === 0) continue;
      var d = buildStrokePathD(s.points);
      if (!d) continue;
      var isHl = s.tool === 'highlighter';
      var w = sanitizeInkWidth(s.width, isHl);
      var op = sanitizeInkOpacity(s.opacity, isHl);
      parts.push(
        '<path class="spatial-ink-stroke" data-stroke-id="', escapeHtml(s.id || ('stroke_' + i)),
        '" fill="none" stroke="', escapeHtml(String(s.color || '#0d9488')),
        '" stroke-width="', w, '" stroke-opacity="', op,
        '" stroke-linecap="round" stroke-linejoin="round" d="', escapeHtml(d), '"></path>'
      );
    }
    if (state._activeInkStroke && Array.isArray(state._activeInkStroke.points)) {
      var act = state._activeInkStroke;
      var ad = buildStrokePathD(act.points);
      if (ad) {
        var actHl = act.tool === 'highlighter';
        parts.push(
          '<path class="spatial-ink-stroke spatial-ink-stroke--live" fill="none" stroke="', escapeHtml(String(act.color || '#0d9488')),
          '" stroke-width="', sanitizeInkWidth(act.width, actHl), '" stroke-opacity="', sanitizeInkOpacity(act.opacity, actHl),
          '" stroke-linecap="round" stroke-linejoin="round" d="', escapeHtml(ad), '"></path>'
        );
      }
    }
    state.inkWorldG.innerHTML = parts.join('');
  }

  function addInkStroke(state, stroke, ctx) {
    if (!state || !stroke || !Array.isArray(stroke.points) || stroke.points.length === 0) return null;
    if (!Array.isArray(state.inkStrokes)) state.inkStrokes = [];
    var isHl = stroke.tool === 'highlighter';
    var entry = {
      id: stroke.id || ('ink_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6)),
      tool: isHl ? 'highlighter' : 'pen',
      color: String(stroke.color || state.inkColor || '#0d9488'),
      width: typeof stroke.width === 'number' ? stroke.width : (isHl ? 14 : (state.inkWidth || 2.5)),
      opacity: typeof stroke.opacity === 'number' ? stroke.opacity : (isHl ? 0.38 : 0.92),
      points: stroke.points.map(function (pt) {
        return { x: Math.round(Number(pt.x || 0) * 10) / 10, y: Math.round(Number(pt.y || 0) * 10) / 10 };
      }),
    };
    state.inkStrokes.push(entry);
    recordLocalOp(state, 'ink', [entry.id], 'Added ' + entry.tool + ' stroke', 'user');
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Added ink annotation');
    } else {
      renderInkStrokes(state, ctx);
    }
    return entry;
  }

  function eraseInkNearPoint(state, wx, wy, radius, ctx) {
    if (!state || !Array.isArray(state.inkStrokes) || state.inkStrokes.length === 0) return 0;
    var r = typeof radius === 'number' ? radius : 18;
    var rSq = r * r;
    var removedIds = [];
    state.inkStrokes = state.inkStrokes.filter(function (s) {
      if (!s || !Array.isArray(s.points)) return false;
      var hit = s.points.some(function (pt) {
        var dx = pt.x - wx;
        var dy = pt.y - wy;
        return (dx * dx + dy * dy) <= rSq;
      });
      if (hit) {
        removedIds.push(s.id || 'ink');
        return false;
      }
      return true;
    });
    if (removedIds.length > 0) {
      recordLocalOp(state, 'ink', removedIds, 'Erased ' + removedIds.length + ' ink stroke(s)', 'user');
      if (ctx && typeof ctx.commitMutation === 'function') {
        ctx.commitMutation('Erased ink stroke');
      } else {
        renderInkStrokes(state, ctx);
      }
    }
    return removedIds.length;
  }

  function bindInkPointerEvents(state, svgEl, ctx) {
    if (!svgEl || svgEl.__sempkmInkBound) return;
    svgEl.__sempkmInkBound = true;
    var drawing = false;

    function toWorld(e) {
      var vpMod = root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.viewport;
      if (vpMod && typeof vpMod.screenToWorld === 'function') {
        return vpMod.screenToWorld(state, e.clientX || 0, e.clientY || 0);
      }
      var rect = state.viewport && state.viewport.getBoundingClientRect ? state.viewport.getBoundingClientRect() : { left: 0, top: 0 };
      return {
        x: ((e.clientX || 0) - rect.left - (state.translateX || 0)) / (state.scale || 1),
        y: ((e.clientY || 0) - rect.top - (state.translateY || 0)) / (state.scale || 1),
      };
    }

    svgEl.addEventListener('pointerdown', function (e) {
      if (!state.inkMode || (e.button !== undefined && e.button !== 0)) return;
      e.preventDefault();
      e.stopPropagation();
      drawing = true;
      if (typeof svgEl.setPointerCapture === 'function' && e.pointerId !== undefined) {
        try { svgEl.setPointerCapture(e.pointerId); } catch (_) {}
      }
      var pt = toWorld(e);
      if (state.inkTool === 'eraser') {
        eraseInkNearPoint(state, pt.x, pt.y, 18 / Math.max(0.3, state.scale || 1), ctx);
        return;
      }
      var isHl = state.inkTool === 'highlighter';
      state._activeInkStroke = {
        tool: isHl ? 'highlighter' : 'pen',
        color: state.inkColor || '#0d9488',
        width: isHl ? 14 : (state.inkWidth || 2.5),
        opacity: isHl ? 0.38 : 0.92,
        points: [pt],
      };
      renderInkStrokes(state, ctx);
    });

    svgEl.addEventListener('pointermove', function (e) {
      if (!drawing || !state.inkMode) return;
      e.stopPropagation();
      var pt = toWorld(e);
      if (state.inkTool === 'eraser') {
        eraseInkNearPoint(state, pt.x, pt.y, 18 / Math.max(0.3, state.scale || 1), ctx);
        return;
      }
      if (state._activeInkStroke) {
        var pts = state._activeInkStroke.points;
        var prev = pts[pts.length - 1];
        if (!prev || Math.hypot(pt.x - prev.x, pt.y - prev.y) >= 3) {
          pts.push(pt);
          renderInkStrokes(state, ctx);
        }
      }
    });

    function finishStroke(e) {
      if (!drawing) return;
      drawing = false;
      if (typeof svgEl.releasePointerCapture === 'function' && e && e.pointerId !== undefined) {
        try { svgEl.releasePointerCapture(e.pointerId); } catch (_) {}
      }
      if (state._activeInkStroke) {
        var finished = state._activeInkStroke;
        state._activeInkStroke = null;
        addInkStroke(state, finished, ctx);
      }
    }

    svgEl.addEventListener('pointerup', finishStroke);
    svgEl.addEventListener('pointercancel', finishStroke);
  }

  function renderInkSubbar(state, ctx) {
    if (!state || !state.viewport || typeof document === 'undefined') return;
    var subbar = state.viewport.querySelector('.spatial-ink-toolbar');
    if (!state.inkMode) {
      if (subbar && subbar.parentNode) subbar.parentNode.removeChild(subbar);
      return;
    }
    if (!subbar) {
      subbar = document.createElement('div');
      subbar.className = 'spatial-ink-toolbar';
      subbar.setAttribute('role', 'toolbar');
      subbar.setAttribute('aria-label', 'Ink annotation tools');
      state.viewport.appendChild(subbar);
      subbar.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
      subbar.addEventListener('click', function (e) {
        e.stopPropagation();
        var toolBtn = e.target.closest ? e.target.closest('[data-ink-tool]') : null;
        if (toolBtn) {
          setInkTool(state, toolBtn.getAttribute('data-ink-tool'), ctx);
          return;
        }
        var colBtn = e.target.closest ? e.target.closest('[data-ink-color]') : null;
        if (colBtn) {
          setInkColor(state, colBtn.getAttribute('data-ink-color'), ctx);
          return;
        }
        var actBtn = e.target.closest ? e.target.closest('[data-ink-op]') : null;
        if (actBtn) {
          var op = actBtn.getAttribute('data-ink-op');
          if (op === 'clear') clearInkStrokes(state, ctx);
          else if (op === 'done') toggleInkMode(state, false, ctx);
        }
      });
    }

    var swatches = INK_COLORS.map(function (c) {
      var active = (state.inkColor === c.key) ? ' is-active' : '';
      return '<button type="button" class="spatial-ink-swatch' + active + '" data-ink-color="' + escapeHtml(c.key)
        + '" style="background:' + escapeHtml(c.key) + '" title="' + escapeHtml(c.label) + '" aria-label="Ink color ' + escapeHtml(c.label) + '"></button>';
    }).join('');

    subbar.innerHTML = [
      '<button type="button" class="spatial-ink-btn', (state.inkTool === 'pen' ? ' is-active' : ''), '" data-ink-tool="pen">Pen</button>',
      '<button type="button" class="spatial-ink-btn', (state.inkTool === 'highlighter' ? ' is-active' : ''), '" data-ink-tool="highlighter">Highlighter</button>',
      '<button type="button" class="spatial-ink-btn', (state.inkTool === 'eraser' ? ' is-active' : ''), '" data-ink-tool="eraser">Eraser</button>',
      '<span class="spatial-ink-sep" aria-hidden="true"></span>',
      swatches,
      '<span class="spatial-ink-sep" aria-hidden="true"></span>',
      '<button type="button" class="spatial-ink-btn" data-ink-op="clear">Clear</button>',
      '<button type="button" class="spatial-ink-btn spatial-ink-btn--done" data-ink-op="done">Done</button>',
    ].join('');
  }

  function setInkTool(state, tool, ctx) {
    if (!state) return;
    if (tool === 'pen' || tool === 'highlighter' || tool === 'eraser') {
      state.inkTool = tool;
    }
    renderInkSubbar(state, ctx);
  }

  function setInkColor(state, color, ctx) {
    if (!state || !color) return;
    state.inkColor = String(color);
    renderInkSubbar(state, ctx);
  }

  function clearInkStrokes(state, ctx) {
    if (!state || !Array.isArray(state.inkStrokes) || state.inkStrokes.length === 0) return false;
    state.inkStrokes = [];
    recordLocalOp(state, 'ink', ['ink_layer'], 'Cleared ink annotation layer', 'user');
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Cleared ink strokes');
    } else {
      renderInkStrokes(state, ctx);
    }
    return true;
  }

  function toggleInkMode(state, enabled, ctx) {
    if (!state) return false;
    state.inkMode = (typeof enabled === 'boolean') ? enabled : !state.inkMode;
    if (state.rootEl && state.rootEl.setAttribute) {
      state.rootEl.setAttribute('data-ink-mode', state.inkMode ? 'true' : 'false');
    }
    renderInkStrokes(state, ctx);
    renderInkSubbar(state, ctx);
    syncSourcesAiToolbarStates(state);
    return state.inkMode;
  }

  // ------------------------------------------------------------------
  // 9. Per-Card Visual Helpers & Toolbar Injection (Strict-CSP)
  // ------------------------------------------------------------------

  function applySourcesAiNodeVisuals(state, article, node) {
    if (!state || !article || !node) return;
    var frontFace = (article.querySelector && article.querySelector('.card-face-front')) || article;

    // 1. Source Jump Badge (for source-excerpt / narrow-to-section cards)
    var ptr = node.sourcePointer && typeof node.sourcePointer === 'object' ? node.sourcePointer : null;
    var srcRow = frontFace.querySelector('.spatial-source-jump-row');
    if (ptr && (ptr.sourceUri || node.sectionHeading) && typeof document !== 'undefined') {
      if (!srcRow) {
        srcRow = document.createElement('div');
        srcRow.className = 'spatial-source-jump-row';
        frontFace.appendChild(srcRow);
      }
      var labelParts = [];
      if (node.sectionHeading) labelParts.push('§ ' + node.sectionHeading);
      if (ptr.pageNumber) labelParts.push('p.' + ptr.pageNumber);
      if (ptr.sourceUri) {
        var shortSrc = String(ptr.sourceUri).replace(/^https?:\/\//i, '').slice(0, 32);
        labelParts.push(shortSrc);
      }
      var nextSig = labelParts.join(' · ');
      if (srcRow._sig !== nextSig) {
        srcRow._sig = nextSig;
        srcRow.innerHTML = '<button type="button" class="spatial-source-jump-badge" data-action="jump-source-pointer" data-node-id="' + escapeHtml(node.id)
          + '" title="Open linked source (' + escapeHtml(ptr.sourceUri || '') + ')">↗ ' + escapeHtml(nextSig || 'Source') + '</button>';
      }
    } else if (srcRow && srcRow.parentNode) {
      srcRow.parentNode.removeChild(srcRow);
    }

    // 2. AI Tentative Batch Accept / Dismiss bar
    var isTentativeAi = !!(node.tentative && (node.provenance === 'ai' || node.tentativeBatchId));
    article.classList.toggle('is-tentative-ai', isTentativeAi);
    var aiBar = frontFace.querySelector('.spatial-tentative-ai-bar');
    if (isTentativeAi && typeof document !== 'undefined') {
      if (!aiBar) {
        aiBar = document.createElement('div');
        aiBar.className = 'spatial-tentative-ai-bar';
        aiBar.innerHTML = [
          '<span class="spatial-tentative-ai-label">✦ AI Tentative</span>',
          '<div class="spatial-tentative-ai-actions">',
            '<button type="button" class="spatial-tentative-accept-btn" data-action="accept-tentative-ai" data-node-id="', escapeHtml(node.id), '">Accept</button>',
            '<button type="button" class="spatial-tentative-dismiss-btn" data-action="dismiss-tentative-ai" data-node-id="', escapeHtml(node.id), '">Dismiss</button>',
          '</div>',
        ].join('');
        frontFace.insertBefore(aiBar, frontFace.firstChild);
      }
    } else if (aiBar && aiBar.parentNode) {
      aiBar.parentNode.removeChild(aiBar);
    }

    // 3. Macro-cluster dimming + Timeline highlight
    var clustered = !!(state._macroClusteredNodeIds && state._macroClusteredNodeIds.has(node.id));
    article.classList.toggle('is-macro-clustered', clustered);
    var tlHit = !!(state._timelineHighlightIds && state._timelineHighlightIds.has(node.id));
    article.classList.toggle('is-timeline-highlight', tlHit);
  }

  function syncSourcesAiToolbarStates(state) {
    if (!state || !state.hostEl) return;
    var inkBtn = state.hostEl.querySelector('[data-role="canvas-ink-btn"]');
    if (inkBtn) {
      inkBtn.classList.toggle('is-active', !!state.inkMode);
      inkBtn.setAttribute('aria-pressed', state.inkMode ? 'true' : 'false');
    }
    var macroBtn = state.hostEl.querySelector('[data-role="canvas-macro-cluster-btn"]');
    if (macroBtn) {
      var active = isMacroClusterActive(state);
      macroBtn.classList.toggle('is-active', active);
      macroBtn.setAttribute('aria-pressed', active ? 'true' : 'false');
    }
  }

  function ensureSourcesAiToolbarControls(state, ctx) {
    if (!state || !state.hostEl || typeof document === 'undefined') return;
    state._sourcesAiCtx = ctx;
    if (state.embedMode === 'readonly') return;
    var dockCreateEl = state.hostEl.querySelector('[data-role="canvas-dock-create"]');
    var dockUtilEl = state.hostEl.querySelector('[data-role="canvas-dock-utility"]');
    var actionsEl = dockUtilEl || state.hostEl.querySelector('.canvas-page-actions');
    if (!actionsEl) return;
    if (state.hostEl.querySelector('[data-role="canvas-sources-ai-group"]')) return;

    var SVG_SOURCES = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"></path><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"></path></svg>';
    var SVG_DIAGRAM = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="18" r="3"></circle><circle cx="6" cy="6" r="3"></circle><path d="M13 6h3a2 2 0 0 1 2 2v7"></path><line x1="6" y1="9" x2="6" y2="21"></line></svg>';
    var SVG_CLUSTERS = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="9"></circle><circle cx="9.5" cy="10" r="2"></circle><circle cx="15" cy="10.5" r="1.5"></circle><circle cx="12" cy="15" r="2"></circle></svg>';
    var SVG_TIMELINE = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="10"></circle><polyline points="12 6 12 12 16 14"></polyline></svg>';
    var SVG_INK = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19l7-7 3 3-7 7-3-3z"></path><path d="M18 13l-1.5-7.5L2 2l3.5 14.5L13 18l5-5z"></path><path d="M2 2l7.586 7.586"></path><circle cx="11" cy="11" r="2"></circle></svg>';

    var group = document.createElement('div');
    group.className = 'canvas-toolbar-group';
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', 'Sources, Diagrams, Timeline and Ink');
    group.setAttribute('data-role', 'canvas-sources-ai-group');
    var utilButtons = [
      '<button class="canvas-tb-btn" data-role="canvas-sources-btn" type="button" title="Source Excerpts &amp; Narrow to Section" aria-haspopup="dialog">' + SVG_SOURCES + '<span class="canvas-tb-label">Sources</span></button>',
      '<button class="canvas-tb-btn" data-role="canvas-diagram-btn" type="button" title="Generate Diagram (SHACL, Transitive Tree, Brain Layout)" aria-haspopup="dialog">' + SVG_DIAGRAM + '<span class="canvas-tb-label">Diagram</span></button>',
      '<button class="canvas-tb-btn" data-role="canvas-macro-cluster-btn" type="button" title="Toggle Macro Zoom Cluster Aggregation" aria-pressed="false">' + SVG_CLUSTERS + '<span class="canvas-tb-label">Clusters</span></button>',
      '<button class="canvas-tb-btn" data-role="canvas-timeline-btn" type="button" title="Canvas Operation-Log Timeline Scrubber" aria-haspopup="dialog">' + SVG_TIMELINE + '<span class="canvas-tb-label">Timeline</span></button>',
    ];
    if (!dockCreateEl) {
      utilButtons.push('<button class="canvas-tb-btn" data-role="canvas-ink-btn" type="button" title="Toggle Desktop Ink Annotation Layer (Pen / Highlighter / Eraser)" aria-pressed="false">' + SVG_INK + '<span class="canvas-tb-label">Ink</span></button>');
    }
    group.innerHTML = utilButtons.join('');

    var lodPill = actionsEl.querySelector('.canvas-lod-pill');
    if (lodPill && lodPill.parentNode === actionsEl) {
      actionsEl.insertBefore(group, lodPill);
    } else {
      actionsEl.appendChild(group);
    }

    var inkBtn = null;
    if (dockCreateEl && !state.hostEl.querySelector('[data-role="canvas-ink-btn"]')) {
      inkBtn = document.createElement('button');
      inkBtn.className = 'canvas-tb-btn';
      inkBtn.setAttribute('data-role', 'canvas-ink-btn');
      inkBtn.type = 'button';
      inkBtn.title = 'Toggle Desktop Ink Annotation Layer (Pen / Highlighter / Eraser)';
      inkBtn.setAttribute('aria-pressed', 'false');
      inkBtn.innerHTML = SVG_INK + '<span class="canvas-tb-label">Ink</span>';
      var dockSep = dockCreateEl.querySelector('.canvas-dock-sep');
      if (dockSep && dockSep.parentNode === dockCreateEl) {
        dockCreateEl.insertBefore(inkBtn, dockSep);
      } else {
        dockCreateEl.appendChild(inkBtn);
      }
    } else {
      inkBtn = group.querySelector('[data-role="canvas-ink-btn"]');
    }

    group.querySelector('[data-role="canvas-sources-btn"]').addEventListener('click', function (e) {
      e.stopPropagation();
      openSourceExcerptPicker(state, e.currentTarget, state._sourcesAiCtx || ctx);
    });
    group.querySelector('[data-role="canvas-diagram-btn"]').addEventListener('click', function (e) {
      e.stopPropagation();
      openGenerateDiagramDialog(state, e.currentTarget, state._sourcesAiCtx || ctx);
    });
    group.querySelector('[data-role="canvas-macro-cluster-btn"]').addEventListener('click', function (e) {
      e.stopPropagation();
      toggleMacroClusters(state, undefined, state._sourcesAiCtx || ctx);
    });
    group.querySelector('[data-role="canvas-timeline-btn"]').addEventListener('click', function (e) {
      e.stopPropagation();
      openTimelineScrubber(state, e.currentTarget, state._sourcesAiCtx || ctx);
    });
    if (inkBtn) {
      inkBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        toggleInkMode(state, undefined, state._sourcesAiCtx || ctx);
      });
    }

    syncSourcesAiToolbarStates(state);
  }

  var api = {
    MACRO_CLUSTER_THRESHOLD: MACRO_CLUSTER_THRESHOLD,
    recordLocalOp: recordLocalOp,
    fetchSourceExcerpts: fetchSourceExcerpts,
    placeSourceExcerpt: placeSourceExcerpt,
    jumpToSourcePointer: jumpToSourcePointer,
    listMarkdownHeadingsLocal: listMarkdownHeadingsLocal,
    extractMarkdownSectionLocal: extractMarkdownSectionLocal,
    narrowCardToSection: narrowCardToSection,
    openNarrowToSectionDialog: openNarrowToSectionDialog,
    openSourceExcerptPicker: openSourceExcerptPicker,
    applyTentativeCanvasOp: applyTentativeCanvasOp,
    acceptTentativeBatch: acceptTentativeBatch,
    dismissTentativeBatch: dismissTentativeBatch,
    runLensFrame: runLensFrame,
    openLensFrameDialog: openLensFrameDialog,
    computeNudgesLocal: computeNudgesLocal,
    fetchNudges: fetchNudges,
    dismissNudge: dismissNudge,
    renderNudgesOverlay: renderNudgesOverlay,
    generateDiagram: generateDiagram,
    openGenerateDiagramDialog: openGenerateDiagramDialog,
    isMacroClusterActive: isMacroClusterActive,
    computeMacroClusters: computeMacroClusters,
    stepDownMacroCluster: stepDownMacroCluster,
    toggleMacroClusters: toggleMacroClusters,
    renderMacroClustersOverlay: renderMacroClustersOverlay,
    fetchTimeline: fetchTimeline,
    openTimelineScrubber: openTimelineScrubber,
    buildStrokePathD: buildStrokePathD,
    buildInkSvgExportMarkup: buildInkSvgExportMarkup,
    ensureInkLayer: ensureInkLayer,
    renderInkStrokes: renderInkStrokes,
    addInkStroke: addInkStroke,
    eraseInkNearPoint: eraseInkNearPoint,
    setInkTool: setInkTool,
    setInkColor: setInkColor,
    clearInkStrokes: clearInkStrokes,
    toggleInkMode: toggleInkMode,
    applySourcesAiNodeVisuals: applySourcesAiNodeVisuals,
    syncSourcesAiToolbarStates: syncSourcesAiToolbarStates,
    ensureSourcesAiToolbarControls: ensureSourcesAiToolbarControls,
  };

  root.SemPKMCanvasSourcesAi = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.sourcesAi = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
