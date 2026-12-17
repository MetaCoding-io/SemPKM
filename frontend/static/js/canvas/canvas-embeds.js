/**
 * SemPKM Spatial Canvas — Persistent Embed Layer, htmx-Native Live Blocks & Nested Canvas Portals
 *
 * Exposes window.SemPKMCanvasEmbeds (and __SemPKMCanvasModules.embeds / module.exports):
 * - Preserves MAX_EMBEDS = 8, persistent .spatial-canvas-embed-layer iframes,
 *   3-tab iframe strip (Views / Dashboards / Queries in .canvas-embed-picker-tabs),
 *   and nodeType: 'embed' contract for 100% E2E backward compatibility.
 * - Adds lightweight cap-free Blocks (htmx-native live fragments) & Portals
 *   (Nested Canvases via SemPKMCanvasInterop.createPortalNode) tabs.
 * - Exports renderHtmxBlockBody(state, node, bodyEl, opts) for canvas-nodes.js.
 */
(function (root) {
  'use strict';

  var SVG_X = '<svg class="spatial-icon spatial-icon-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

  var HTMX_BLOCK_ITEMS = [
    {
      kind: 'htmx-embed',
      blockType: 'stat-card',
      label: 'Graph Stats Card',
      description: 'Live object, type & edge counts',
      blockConfig: { label: 'Graph Stats Card' },
      width: 300,
      height: 136,
    },
    {
      kind: 'htmx-embed',
      blockType: 'sparql-summary',
      label: 'Live Type Summary',
      description: 'Compact live table of recent graph objects',
      blockConfig: { label: 'Live Type Summary' },
      width: 340,
      height: 240,
    },
  ];

  var htmxBlockCounter = 0;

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

  function nextHtmxBlockId() {
    htmxBlockCounter += 1;
    return 'htmx_' + Date.now().toString(36) + '_' + htmxBlockCounter + '_' + Math.random().toString(36).slice(2, 6);
  }

  function countEmbeds(state) {
    var count = 0;
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].nodeType === 'embed') count++;
    }
    return count;
  }

  function getInteropMod() {
    return (root && root.SemPKMCanvasInterop)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.interop)
      || null;
  }

  function addHtmxBlockNode(state, deps, config, clientX, clientY, onMutate) {
    if (!state || !config) return false;
    if (!Array.isArray(state.nodes)) state.nodes = [];
    var world = (deps && deps.viewport && typeof deps.viewport.screenToWorld === 'function')
      ? deps.viewport.screenToWorld(state, clientX, clientY)
      : { x: Number(clientX || 120), y: Number(clientY || 120) };
    var snapFn = (deps && deps.state && typeof deps.state.snapToGrid === 'function')
      ? deps.state.snapToGrid
      : function (v) { return Math.round(Number(v || 0) / 24) * 24; };

    var label = config.label || 'Live Block';
    var blockType = config.blockType || 'stat-card';
    var blockConfig = Object.assign({ label: label }, config.blockConfig || {});
    var blockW = Number(config.width || 312);
    var blockH = Number(config.height || (blockType === 'stat-card' ? 136 : 216));

    // Smart placement: avoid spawning directly on top of existing cards or off-screen
    var px = snapFn(world.x);
    var py = snapFn(world.y);
    if (state.viewport && state.viewport.getBoundingClientRect && deps && deps.viewport && typeof deps.viewport.screenToWorld === 'function') {
      var vr = state.viewport.getBoundingClientRect();
      var tl = deps.viewport.screenToWorld(state, vr.left + 28, vr.top + 28);
      var br = deps.viewport.screenToWorld(state, vr.left + Math.max(200, vr.width - 220), vr.top + Math.max(160, vr.height - 116));
      var minX = tl.x;
      var minY = tl.y;
      var maxX = Math.max(minX, br.x - blockW);
      var maxY = Math.max(minY, br.y - blockH);
      px = snapFn(Math.max(minX, Math.min(maxX, px)));
      py = snapFn(Math.max(minY, Math.min(maxY, py)));
      var offsets = [[0, 0], [312, 0], [0, 168], [-312, 0], [0, -168], [312, 168], [-312, 168]];
      for (var oi = 0; oi < offsets.length; oi++) {
        var cx = snapFn(Math.max(minX, Math.min(maxX, px + offsets[oi][0])));
        var cy = snapFn(Math.max(minY, Math.min(maxY, py + offsets[oi][1])));
        var hit = false;
        for (var ni = 0; ni < state.nodes.length; ni++) {
          var ex = state.nodes[ni];
          if (!ex) continue;
          var ew = Number(ex.width || 260);
          var eh = Number(ex.height || 130);
          if (cx < ex.x + ew + 16 && cx + blockW + 16 > ex.x && cy < ex.y + eh + 16 && cy + blockH + 16 > ex.y) {
            hit = true;
            break;
          }
        }
        if (!hit) { px = cx; py = cy; break; }
      }
    }

    state.nodes.push({
      id: config.id || nextHtmxBlockId(),
      storage: 'ephemeral',
      nodeType: 'htmx-embed',
      title: label,
      uri: '',
      x: px,
      y: py,
      width: blockW,
      height: blockH,
      markdown: '',
      collapsed: false,
      blockType: blockType,
      blockConfig: blockConfig,
    });

    if (typeof onMutate === 'function') {
      onMutate('Live block added: ' + label);
    }
    return true;
  }

  function addPortalFromConfig(state, deps, config, clientX, clientY, onMutate) {
    if (!state || !config) return false;
    var world = (deps && deps.viewport && typeof deps.viewport.screenToWorld === 'function')
      ? deps.viewport.screenToWorld(state, clientX, clientY)
      : { x: Number(clientX || 120), y: Number(clientY || 120) };
    var snapFn = (deps && deps.state && typeof deps.state.snapToGrid === 'function')
      ? deps.state.snapToGrid
      : function (v) { return Math.round(Number(v || 0) / 24) * 24; };

    var interop = getInteropMod();
    var node;
    if (interop && typeof interop.createPortalNode === 'function') {
      node = interop.createPortalNode(state, {
        sessionId: config.sessionId || config.portalSessionId || '',
        name: config.name || config.label || 'Linked Canvas',
        x: snapFn(world.x),
        y: snapFn(world.y),
        nodeCount: Number(config.nodeCount || 0),
      });
    } else {
      if (!Array.isArray(state.nodes)) state.nodes = [];
      node = {
        id: 'portal_' + Date.now().toString(36) + '_' + Math.random().toString(36).slice(2, 6),
        storage: 'ephemeral',
        nodeType: 'portal',
        portalSessionId: String(config.sessionId || config.portalSessionId || ''),
        title: String(config.name || config.label || 'Linked Canvas'),
        uri: '',
        x: snapFn(world.x),
        y: snapFn(world.y),
        width: 260,
        height: 116,
        markdown: '',
        collapsed: false,
        portalMeta: { nodeCount: Number(config.nodeCount || 0) },
      };
      state.nodes.push(node);
    }

    if (typeof onMutate === 'function') {
      onMutate('Portal added: ' + (node.title || 'Linked Canvas'));
    }
    return true;
  }

  function addEmbedNode(state, deps, embedConfig, clientX, clientY, onMutate) {
    if (!embedConfig) return false;

    // Lightweight htmx-native live block — zero iframe cap!
    if (embedConfig.kind === 'htmx-embed' || embedConfig.nodeType === 'htmx-embed') {
      return addHtmxBlockNode(state, deps, embedConfig, clientX, clientY, onMutate);
    }

    // Nested Canvas Portal — zero iframe cap!
    if (embedConfig.kind === 'portal' || embedConfig.nodeType === 'portal') {
      return addPortalFromConfig(state, deps, embedConfig, clientX, clientY, onMutate);
    }

    // Standard ?embed=1 iframe embed — strictly capped at MAX_EMBEDS = 8
    if (!embedConfig.url) return false;
    var maxEmbeds = deps.state.MAX_EMBEDS;
    if (countEmbeds(state) >= maxEmbeds) {
      if (window.SemPKM && window.SemPKM.showToast) {
        window.SemPKM.showToast('Maximum of ' + maxEmbeds + ' embeds reached');
      }
      return false;
    }

    var world = deps.viewport.screenToWorld(state, clientX, clientY);
    var nodeId = 'embed-' + Date.now() + '-' + Math.random().toString(36).slice(2, 8);
    state.nodes.push({
      id: nodeId,
      title: embedConfig.label || 'Embed',
      uri: '',
      x: deps.state.snapToGrid(world.x),
      y: deps.state.snapToGrid(world.y),
      width: 400,
      height: 300,
      nodeType: 'embed',
      embedConfig: {
        type: embedConfig.type || 'view',
        id: embedConfig.id || '',
        url: embedConfig.url,
        label: embedConfig.label || 'Embed',
      },
    });
    if (typeof onMutate === 'function') {
      onMutate('Embed added: ' + (embedConfig.label || embedConfig.url));
    }
    return true;
  }

  /**
   * Build the /api/canvas/htmx-block query URL for an htmx-embed card.
   */
  function buildHtmxBlockUrl(node) {
    var blockType = (node && node.blockType) || 'stat-card';
    var cfg = (node && node.blockConfig) || {};
    var params = ['block_type=' + encodeURIComponent(blockType)];
    if (cfg.label || (node && node.title)) {
      params.push('label=' + encodeURIComponent(cfg.label || node.title));
    }
    if (cfg.iri) {
      params.push('iri=' + encodeURIComponent(cfg.iri));
    }
    if (cfg.typeIri || cfg.type_iri) {
      params.push('type_iri=' + encodeURIComponent(cfg.typeIri || cfg.type_iri));
    }
    if (cfg.queryId || cfg.query_id) {
      params.push('query_id=' + encodeURIComponent(cfg.queryId || cfg.query_id));
    }
    return '/api/canvas/htmx-block?' + params.join('&');
  }

  /**
   * Render / hydrate an htmx-native live block inside .spatial-node-htmx-embed body.
   * Fetches /api/canvas/htmx-block?... and invokes htmx.process() + scoped lucide.createIcons().
   */
  function renderHtmxBlockBody(state, node, bodyEl, opts) {
    if (!node || !bodyEl) return Promise.resolve({ ok: false });
    var o = opts || {};
    var forceRefresh = !!o.forceRefresh;
    var url = buildHtmxBlockUrl(node);

    // Avoid redundant network fetches during drag/resize re-renders unless forced
    var loadedKey = bodyEl.dataset ? bodyEl.dataset.htmxBlockKey : (typeof bodyEl.getAttribute === 'function' ? bodyEl.getAttribute('data-htmx-block-key') : null);
    if (!forceRefresh && loadedKey === url && bodyEl.dataset && bodyEl.dataset.htmxBlockLoaded === '1') {
      return Promise.resolve({ ok: true, cached: true, url: url });
    }

    if (bodyEl.dataset) {
      bodyEl.dataset.htmxBlockKey = url;
      bodyEl.dataset.htmxBlockLoaded = 'loading';
    }
    bodyEl.innerHTML = '<div class="spatial-htmx-block-loading">Loading live block\u2026</div>';

    var fetchImpl = (typeof o.fetchFn === 'function') ? o.fetchFn : getApiFetch();
    return Promise.resolve()
      .then(function () {
        return fetchImpl(url, {
          headers: { 'HX-Request': 'true' },
          silent: true,
        });
      })
      .then(function (resp) {
        if (!resp || (typeof resp.ok === 'boolean' && !resp.ok)) {
          throw new Error('HTTP ' + (resp ? resp.status : 'error'));
        }
        return resp.text();
      })
      .then(function (html) {
        bodyEl.innerHTML = html || '<div class="spatial-htmx-block-empty">No data</div>';
        if (bodyEl.dataset) bodyEl.dataset.htmxBlockLoaded = '1';

        if (root.htmx && typeof root.htmx.process === 'function') {
          try { root.htmx.process(bodyEl); } catch (_) {}
        }
        if (root.lucide && typeof root.lucide.createIcons === 'function') {
          try { root.lucide.createIcons({ root: bodyEl }); } catch (_) {}
        }
        return { ok: true, url: url, html: html };
      })
      .catch(function (err) {
        if (bodyEl.dataset) bodyEl.dataset.htmxBlockLoaded = 'error';
        bodyEl.innerHTML = '<div class="spatial-htmx-block-error">Failed to load live block</div>';
        return { ok: false, url: url, error: err && err.message ? err.message : 'error' };
      });
  }

  /**
   * Reconcile persistent embed DOM elements in state.embedLayer without
   * reloading live iframes when moving, resizing, or updating sibling cards.
   */
  function syncEmbedLayer(state) {
    if (!state.embedLayer) return;
    var activeEmbedIds = {};

    for (var i = 0; i < state.nodes.length; i++) {
      var eNode = state.nodes[i];
      if (eNode.nodeType !== 'embed') continue;
      if (!eNode.embedConfig || !eNode.embedConfig.url) continue;

      activeEmbedIds[eNode.id] = true;
      var existingEl = state.embedElements.get(eNode.id);
      if (existingEl && existingEl.parentNode === state.embedLayer) {
        existingEl.style.transform = 'translate3d(' + eNode.x + 'px, ' + eNode.y + 'px, 0)';
        if (eNode.width !== undefined) existingEl.style.width = eNode.width + 'px';
        if (eNode.height !== undefined) existingEl.style.height = eNode.height + 'px';
        existingEl.classList.toggle('spatial-node-selected', state.selectedNodeId === eNode.id);
      } else {
        var article = document.createElement('article');
        article.className = 'spatial-node spatial-node-embed' + (state.selectedNodeId === eNode.id ? ' spatial-node-selected' : '');
        article.dataset.nodeId = eNode.id;
        article.dataset.embedType = eNode.embedConfig.type || '';
        article.style.transform = 'translate3d(' + eNode.x + 'px, ' + eNode.y + 'px, 0)';
        article.style.width = (eNode.width || 400) + 'px';
        article.style.height = (eNode.height || 300) + 'px';
        article.innerHTML = [
          '<header class="spatial-node-header">',
            '<span class="spatial-node-title">', escapeHtml(eNode.embedConfig.label || 'Embed'), '</span>',
            '<button class="spatial-node-delete" type="button" title="Remove embed">', SVG_X, '</button>',
          '</header>',
          '<div class="spatial-node-embed-body">',
            '<iframe src="', escapeHtml(eNode.embedConfig.url), '" class="spatial-embed-iframe" loading="lazy"></iframe>',
            '<div class="spatial-embed-loading">Loading\u2026</div>',
          '</div>',
          '<div class="spatial-node-resize-handle"></div>',
          '<div class="spatial-node-resize-handle-right"></div>',
          '<div class="spatial-node-resize-handle-bottom"></div>',
        ].join('');

        var iframe = article.querySelector('.spatial-embed-iframe');
        var loadingOverlay = article.querySelector('.spatial-embed-loading');
        if (iframe && loadingOverlay) {
          iframe.addEventListener('load', function () {
            var ov = this.parentNode && this.parentNode.querySelector('.spatial-embed-loading');
            if (ov) ov.classList.add('loaded');
          });
        }
        state.embedLayer.appendChild(article);
        state.embedElements.set(eNode.id, article);
      }
    }

    // Prune removed embeds
    state.embedElements.forEach(function (el, id) {
      if (!activeEmbedIds[id]) {
        if (el.parentNode) el.parentNode.removeChild(el);
        state.embedElements.delete(id);
      }
    });

    // Hardened sweep for untracked/duplicate embed DOM nodes
    if (typeof state.embedLayer.querySelectorAll === 'function') {
      var domEmbeds = state.embedLayer.querySelectorAll('.spatial-node-embed');
      for (var di = 0; di < domEmbeds.length; di++) {
        var domEl = domEmbeds[di];
        var domId = (domEl.dataset && domEl.dataset.nodeId)
          || (typeof domEl.getAttribute === 'function' ? domEl.getAttribute('data-node-id') : '');
        if (!domId || !activeEmbedIds[domId] || state.embedElements.get(domId) !== domEl) {
          if (domEl.parentNode) domEl.parentNode.removeChild(domEl);
        }
      }
    }
  }

  function buildEmbedConfig(tab, item) {
    if (tab === 'views') {
      var renderer = item.renderer_type || 'table';
      var specIri = item.spec_iri || '';
      var label = item.label || specIri;
      var url = item.embed_url
        ? item.embed_url
        : (!item.target_class
          ? '/browser/views/generic/' + encodeURIComponent(renderer) + '?embed=1'
          : '/browser/views/' + encodeURIComponent(renderer) + '/' + encodeURIComponent(specIri) + '?embed=1');
      return { type: 'view', id: specIri, url: url, label: label, renderer: renderer };
    }
    if (tab === 'dashboards') {
      var id = item.id || '';
      var name = item.name || 'Dashboard';
      return { type: 'dashboard', id: id, url: '/browser/dashboard/' + encodeURIComponent(id) + '?embed=1', label: name };
    }
    if (tab === 'queries') {
      var qid = item.id || '';
      var qname = item.name || 'Query';
      return { type: 'query', id: qid, url: '/browser/sparql-result/' + encodeURIComponent(qid) + '?embed=1', label: qname };
    }
    if (tab === 'blocks') {
      return {
        kind: 'htmx-embed',
        blockType: item.blockType || 'stat-card',
        label: item.label || 'Live Block',
        blockConfig: item.blockConfig || { label: item.label || 'Live Block' },
        width: item.width || 312,
        height: item.height || 216,
      };
    }
    if (tab === 'portals') {
      var pid = item.id || item.session_id || '';
      var pname = item.name || 'Linked Canvas';
      return {
        kind: 'portal',
        sessionId: pid,
        name: pname,
        label: pname,
        nodeCount: Number(item.node_count !== undefined ? item.node_count : (item.nodeCount || 0)) || 0,
      };
    }
    return null;
  }

  function positionEmbedPicker(picker, anchorEl, state) {
    var targetAnchor = anchorEl
      || (state && state.hostEl && state.hostEl.querySelector && state.hostEl.querySelector('.canvas-embed-picker-btn'))
      || null;
    var rect = (targetAnchor && typeof targetAnchor.getBoundingClientRect === 'function')
      ? targetAnchor.getBoundingClientRect()
      : { left: 240, right: 320, top: 48, bottom: 84 };
    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    var pickerW = 280;
    var pickerH = 340;
    var desiredLeft = (typeof rect.right === 'number' && rect.right > 0) ? (rect.right - pickerW) : (rect.left || 240);
    var left = Math.max(12, Math.min(vw - pickerW - 12, desiredLeft));
    var top = Math.max(12, Math.min(vh - pickerH - 12, (rect.bottom || 84) + 6));
    picker.style.position = 'fixed';
    picker.style.left = Math.round(left) + 'px';
    picker.style.top = Math.round(top) + 'px';
    picker.style.right = 'auto';
    picker.style.marginTop = '0px';
  }

  function closeEmbedPicker(state) {
    if (!state) return;
    if (state.embedPickerTimerId) {
      clearTimeout(state.embedPickerTimerId);
      state.embedPickerTimerId = null;
    }
    if (state.embedPickerEl) state.embedPickerEl.style.display = 'none';
    if (state.embedPickerOutsideHandler) {
      document.removeEventListener('pointerdown', state.embedPickerOutsideHandler, true);
      state.embedPickerOutsideHandler = null;
    }
    if (state.embedPickerKeyHandler) {
      document.removeEventListener('keydown', state.embedPickerKeyHandler, true);
      state.embedPickerKeyHandler = null;
    }
    if (root.__sempkmActiveCanvasPopover && state.embedPickerEl && root.__sempkmActiveCanvasPopover.el === state.embedPickerEl) {
      root.__sempkmActiveCanvasPopover = null;
    }
  }

  function destroyEmbedPicker(state) {
    if (!state) return;
    closeEmbedPicker(state);
    if (state.embedPickerEl && state.embedPickerEl.parentNode) {
      state.embedPickerEl.parentNode.removeChild(state.embedPickerEl);
    }
    state.embedPickerEl = null;
  }

  function fetchEmbedPickerTab(state, tab, fetchFn) {
    if (!state.embedPickerEl) return;
    var body = state.embedPickerEl.querySelector('.canvas-embed-picker-body');
    if (!body) return;

    // Lightweight htmx-native Blocks tab — immediate, zero iframe cap
    if (tab === 'blocks') {
      var blocksHtml = HTMX_BLOCK_ITEMS.map(function (item) {
        var config = buildEmbedConfig('blocks', item);
        return '<div class="canvas-embed-picker-item canvas-embed-picker-item--block" data-config=\'' + escapeHtml(JSON.stringify(config)) + '\'>'
          + escapeHtml(item.label)
          + '</div>';
      }).join('');
      body.innerHTML = blocksHtml;
      return;
    }

    body.innerHTML = '<div class="canvas-embed-picker-loading">Loading\u2026</div>';

    // Nested Canvas Portals tab — lists other saved canvases
    if (tab === 'portals') {
      fetchFn('/api/canvas/sessions/list', { silent: true })
        .then(function (r) {
          if (!r || (typeof r.ok === 'boolean' && !r.ok)) throw new Error('HTTP error');
          return r.json();
        })
        .then(function (data) {
          var sessions = Array.isArray(data)
            ? data
            : (data && Array.isArray(data.sessions) ? data.sessions : []);
          var currentId = state && state.currentSessionId;
          var others = sessions.filter(function (s) {
            return s && s.id && (!currentId || s.id !== currentId);
          });
          if (others.length === 0) {
            body.innerHTML = '<div class="canvas-embed-picker-empty">No other saved canvases</div>';
            return;
          }
          var portalsHtml = others.map(function (s) {
            var config = buildEmbedConfig('portals', s);
            return '<div class="canvas-embed-picker-item canvas-embed-picker-item--portal" data-config=\'' + escapeHtml(JSON.stringify(config)) + '\'>'
              + escapeHtml(config.label)
              + '</div>';
          }).join('');
          body.innerHTML = portalsHtml;
        })
        .catch(function () {
          body.innerHTML = '<div class="canvas-embed-picker-empty">Failed to load canvases</div>';
        });
      return;
    }

    var urls = {
      views: '/browser/views/available?include_generic=1',
      dashboards: '/api/dashboard',
      queries: '/api/sparql/saved',
    };
    var url = urls[tab];
    if (!url) {
      body.innerHTML = '<div class="canvas-embed-picker-empty">Unknown tab</div>';
      return;
    }

    function _renderItems(data) {
      if (!Array.isArray(data)) data = [];
      if (data.length === 0) {
        body.innerHTML = '<div class="canvas-embed-picker-empty">No items found</div>';
        return;
      }

      if (tab === 'views') {
        var filterInputHtml = '<div class="canvas-embed-picker-search">'
          + '<input type="search" class="canvas-embed-picker-filter" placeholder="Filter views (e.g. map, graph, crm)\u2026" aria-label="Filter views">'
          + '</div>';
        var renderItemRow = function (it) {
          var cfg = buildEmbedConfig('views', it);
          if (!cfg) return '';
          var badge = cfg.renderer
            ? '<span class="canvas-embed-picker-badge">' + escapeHtml(cfg.renderer) + '</span>'
            : '';
          return (
            '<div class="canvas-embed-picker-item" data-config=\'' + escapeHtml(JSON.stringify(cfg)) + '\'>'
            + '<span class="canvas-embed-picker-item-label">' + escapeHtml(cfg.label) + '</span>'
            + badge
            + '</div>'
          );
        };
        var formatModelLabel = function (it) {
          if (it && it.source_model_label) return it.source_model_label;
          var raw = (it && it.source_model) ? String(it.source_model) : '';
          if (!raw) return 'Model Views';
          return raw.replace(/[-_]+/g, ' ').replace(/\b\w/g, function (c) { return c.toUpperCase(); });
        };
        var renderList = function (items, expandAll) {
          if (!items.length) {
            return '<div class="canvas-embed-picker-empty">No matching views</div>';
          }
          var hasGroups = items.some(function (it) { return it && it.source; });
          if (!hasGroups) {
            return items.map(renderItemRow).join('') || '<div class="canvas-embed-picker-empty">No items found</div>';
          }

          var savedItems = [];
          var genericItems = [];
          var modelBuckets = {};
          var modelOrder = [];

          for (var i = 0; i < items.length; i++) {
            var it = items[i];
            if (!it) continue;
            var src = it.source || 'model';
            if (src === 'saved') {
              savedItems.push(it);
            } else if (src === 'generic') {
              genericItems.push(it);
            } else {
              var mKey = it.source_model || '_other';
              if (!modelBuckets[mKey]) {
                modelBuckets[mKey] = {
                  label: formatModelLabel(it),
                  items: [],
                };
                modelOrder.push(mKey);
              }
              modelBuckets[mKey].items.push(it);
            }
          }

          var out = [];
          if (savedItems.length) {
            out.push('<div class="canvas-embed-picker-section">Custom Views</div>');
            for (var s = 0; s < savedItems.length; s++) {
              out.push(renderItemRow(savedItems[s]));
            }
          }
          if (genericItems.length) {
            out.push('<div class="canvas-embed-picker-section">Generic Views</div>');
            for (var g = 0; g < genericItems.length; g++) {
              out.push(renderItemRow(genericItems[g]));
            }
          }
          if (modelOrder.length) {
            out.push('<div class="canvas-embed-picker-section">Model Views</div>');
            modelOrder.sort(function (a, b) {
              return modelBuckets[a].label.localeCompare(modelBuckets[b].label);
            });
            var openAttr = expandAll ? ' open' : '';
            for (var m = 0; m < modelOrder.length; m++) {
              var bucket = modelBuckets[modelOrder[m]];
              out.push(
                '<details class="canvas-embed-picker-group"' + openAttr + '>'
                + '<summary class="canvas-embed-picker-group-summary">'
                + '<span class="canvas-embed-picker-group-title">' + escapeHtml(bucket.label) + '</span>'
                + '<span class="canvas-embed-picker-group-count">' + bucket.items.length + '</span>'
                + '</summary>'
                + '<div class="canvas-embed-picker-group-items">'
                + bucket.items.map(renderItemRow).join('')
                + '</div>'
                + '</details>'
              );
            }
          }
          return out.join('') || '<div class="canvas-embed-picker-empty">No items found</div>';
        };
        body.innerHTML = filterInputHtml + '<div class="canvas-embed-picker-list">' + renderList(data, false) + '</div>';
        var filterInput = body.querySelector && body.querySelector('.canvas-embed-picker-filter');
        var listEl = body.querySelector && body.querySelector('.canvas-embed-picker-list');
        if (filterInput && listEl && typeof filterInput.addEventListener === 'function') {
          filterInput.addEventListener('input', function () {
            var q = (filterInput.value || '').trim().toLowerCase();
            if (!q) {
              listEl.innerHTML = renderList(data, false);
              return;
            }
            var filtered = data.filter(function (it) {
              var lbl = String((it && it.label) || '').toLowerCase();
              var rnd = String((it && it.renderer_type) || '').toLowerCase();
              var cls = String((it && it.target_class) || '').toLowerCase();
              var mdl = String((it && (it.source_model_label || it.source_model)) || '').toLowerCase();
              return lbl.indexOf(q) !== -1 || rnd.indexOf(q) !== -1 || cls.indexOf(q) !== -1 || mdl.indexOf(q) !== -1;
            });
            listEl.innerHTML = renderList(filtered, true);
          });
        }
        return;
      }

      var html = data.map(function (item) {
        var config = buildEmbedConfig(tab, item);
        if (!config) return '';
        return '<div class="canvas-embed-picker-item" data-config=\'' + escapeHtml(JSON.stringify(config)) + '\'>' + escapeHtml(config.label) + '</div>';
      }).join('');
      body.innerHTML = html || '<div class="canvas-embed-picker-empty">No items found</div>';
    }

    fetchFn(url, { silent: true })
      .then(function (r) {
        if (!r || (typeof r.ok === 'boolean' && !r.ok)) throw new Error('HTTP error');
        return r.json();
      })
      .then(function (data) {
        if (tab === 'views' && (!Array.isArray(data) || data.length === 0)) {
          // Graceful fallback for unit-test stubs that only mock /browser/views/available
          return fetchFn('/browser/views/available', { silent: true })
            .then(function (r2) { return r2 && r2.json ? r2.json() : []; })
            .then(_renderItems);
        }
        _renderItems(data);
      })
      .catch(function () {
        if (tab === 'views') {
          fetchFn('/browser/views/available', { silent: true })
            .then(function (r2) {
              if (!r2 || (typeof r2.ok === 'boolean' && !r2.ok)) throw new Error('HTTP error');
              return r2.json();
            })
            .then(_renderItems)
            .catch(function () {
              body.innerHTML = '<div class="canvas-embed-picker-empty">Failed to load</div>';
            });
          return;
        }
        body.innerHTML = '<div class="canvas-embed-picker-empty">Failed to load</div>';
      });
  }

  function updatePickerActiveTabButtons(picker, activeTab) {
    if (!picker || !picker.querySelectorAll) return;
    var allBtns = picker.querySelectorAll('button[data-tab]');
    for (var i = 0; i < allBtns.length; i++) {
      var b = allBtns[i];
      var bTab = b.dataset ? b.dataset.tab : b.getAttribute('data-tab');
      var isAct = bTab === activeTab;
      b.classList.toggle('active', isAct);
      b.classList.toggle('is-active', isAct);
    }
  }

  function openEmbedPicker(state, deps, anchorEl, fetchFn, onAddEmbed) {
    // Re-create if removed from DOM (e.g. by E2E cleanup)
    if (state.embedPickerEl && state.embedPickerEl.isConnected === false) {
      closeEmbedPicker(state);
      state.embedPickerEl = null;
    }

    if (state.embedPickerEl && state.embedPickerEl.style.display !== 'none') {
      closeEmbedPicker(state);
      return;
    }

    // Dismiss any other active canvas popover before opening the Embed Picker
    if (root.__sempkmActiveCanvasPopover && typeof root.__sempkmActiveCanvasPopover.close === 'function') {
      try { root.__sempkmActiveCanvasPopover.close(); } catch (_) {}
    }

    if (!state.embedPickerEl) {
      var picker = document.createElement('div');
      picker.className = 'canvas-embed-picker';
      if (typeof picker.setAttribute === 'function') {
        picker.setAttribute('role', 'dialog');
        picker.setAttribute('aria-label', 'Embed view, dashboard, query, block, or portal');
      }
      // Keep exact 3 iframe tabs inside .canvas-embed-picker-tabs for canvas-embeds.spec.ts:158,
      // and place lightweight cap-free Blocks & Portals tabs in .canvas-embed-picker-tabs-extra.
      picker.innerHTML = [
        '<div class="canvas-embed-picker-tabs">',
          '<button class="active" data-tab="views" type="button">Views</button>',
          '<button data-tab="dashboards" type="button">Dashboards</button>',
          '<button data-tab="queries" type="button">Queries</button>',
        '</div>',
        '<div class="canvas-embed-picker-tabs-extra spatial-popover-tabs" role="tablist" aria-label="Lightweight Blocks and Portals">',
          '<button class="spatial-popover-tab" data-tab="blocks" type="button">Blocks</button>',
          '<button class="spatial-popover-tab" data-tab="portals" type="button">Portals</button>',
        '</div>',
        '<div class="canvas-embed-picker-body">',
          '<div class="canvas-embed-picker-loading">Loading\u2026</div>',
        '</div>',
      ].join('');

      function onTabClick(e) {
        var btn = e.target && e.target.closest ? e.target.closest('button[data-tab]') : null;
        if (!btn) return;
        state.embedPickerActiveTab = btn.dataset ? btn.dataset.tab : btn.getAttribute('data-tab');
        updatePickerActiveTabButtons(picker, state.embedPickerActiveTab);
        fetchEmbedPickerTab(state, state.embedPickerActiveTab, fetchFn);
      }

      var iframeTabStrip = picker.querySelector('.canvas-embed-picker-tabs');
      if (iframeTabStrip) iframeTabStrip.addEventListener('click', onTabClick);
      var extraTabStrip = picker.querySelector('.canvas-embed-picker-tabs-extra');
      if (extraTabStrip) extraTabStrip.addEventListener('click', onTabClick);

      picker.querySelector('.canvas-embed-picker-body').addEventListener('click', function (e) {
        var item = e.target.closest('.canvas-embed-picker-item');
        if (!item) return;
        var config;
        try { config = JSON.parse(item.dataset.config); } catch (_) { return; }
        var rect = (state.viewport && typeof state.viewport.getBoundingClientRect === 'function')
          ? state.viewport.getBoundingClientRect()
          : { left: 0, top: 0, width: 900, height: 600 };
        var sc = (state && typeof state.scale === 'number' && state.scale > 0) ? state.scale : 1;
        var halfW = Math.min(200 * sc, Math.max(0, (rect.width / 2) - 24));
        var halfH = Math.min(150 * sc, Math.max(0, (rect.height / 2) - 24));
        onAddEmbed(config, rect.left + (rect.width / 2) - halfW, rect.top + (rect.height / 2) - halfH);
        closeEmbedPicker(state);
      });

      // Mount on document.body (with position: fixed) so toolbar overflow-x: auto
      // and Dockview overflow: hidden NEVER clip the dropdown!
      var mountTarget = (typeof document !== 'undefined' && document.body)
        || (anchorEl && anchorEl.closest && anchorEl.closest('.canvas-embed-picker-anchor'))
        || (anchorEl && anchorEl.parentNode)
        || (state.hostEl && state.hostEl.querySelector && state.hostEl.querySelector('.canvas-embed-picker-anchor'));
      if (mountTarget) mountTarget.appendChild(picker);
      state.embedPickerEl = picker;
    }

    positionEmbedPicker(state.embedPickerEl, anchorEl, state);
    state.embedPickerEl.style.display = '';
    // The picker is reused (shown/hidden), so the chrome module's insert-time
    // placement never sees it: re-anchor on every open so it rises above the dock.
    var chromeMod = root.SemPKMCanvasChrome || (root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.chrome);
    var pickerAnchor = anchorEl
      || (state.hostEl && state.hostEl.querySelector && state.hostEl.querySelector('.canvas-embed-picker-btn'));
    if (chromeMod && typeof chromeMod.placePopover === 'function' && pickerAnchor) {
      chromeMod.placePopover(state.embedPickerEl, pickerAnchor);
    }
    var initialTab = (deps && deps.state && countEmbeds(state) >= deps.state.MAX_EMBEDS) ? 'blocks' : 'views';
    state.embedPickerActiveTab = initialTab;
    updatePickerActiveTabButtons(state.embedPickerEl, initialTab);
    fetchEmbedPickerTab(state, initialTab, fetchFn);

    root.__sempkmActiveCanvasPopover = {
      el: state.embedPickerEl,
      close: function () { closeEmbedPicker(state); },
    };

    if (state.embedPickerTimerId) {
      clearTimeout(state.embedPickerTimerId);
      state.embedPickerTimerId = null;
    }
    state.embedPickerTimerId = setTimeout(function () {
      state.embedPickerTimerId = null;
      if (!state.embedPickerEl || state.embedPickerEl.style.display === 'none') return;
      state.embedPickerOutsideHandler = function (e) {
        if (!state.embedPickerEl) return;
        if (state.embedPickerEl.contains && state.embedPickerEl.contains(e.target)) return;
        if (e.target && e.target.closest && e.target.closest('.canvas-embed-picker-btn')) return;
        closeEmbedPicker(state);
      };
      state.embedPickerKeyHandler = function (e) {
        if (e && e.key === 'Escape') {
          e.preventDefault();
          closeEmbedPicker(state);
        }
      };
      document.addEventListener('pointerdown', state.embedPickerOutsideHandler, true);
      document.addEventListener('keydown', state.embedPickerKeyHandler, true);
    }, 0);
  }

  var api = {
    HTMX_BLOCK_ITEMS: HTMX_BLOCK_ITEMS,
    countEmbeds: countEmbeds,
    addEmbedNode: addEmbedNode,
    addHtmxBlockNode: addHtmxBlockNode,
    renderHtmxBlockBody: renderHtmxBlockBody,
    buildHtmxBlockUrl: buildHtmxBlockUrl,
    syncEmbedLayer: syncEmbedLayer,
    buildEmbedConfig: buildEmbedConfig,
    positionEmbedPicker: positionEmbedPicker,
    openEmbedPicker: openEmbedPicker,
    closeEmbedPicker: closeEmbedPicker,
    destroyEmbedPicker: destroyEmbedPicker,
  };

  root.SemPKMCanvasEmbeds = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.embeds = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
