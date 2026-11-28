/**
 * SemPKM Spatial Canvas — Persistent Embed Layer & 3-Tab Embed Picker
 *
 * Preserves MAX_EMBEDS = 8, persistent .spatial-canvas-embed-layer iframes,
 * 3-tab picker (Views / Dashboards / Queries), and nodeType: 'embed' contract.
 */
(function (root) {
  'use strict';

  var SVG_X = '<svg class="spatial-icon spatial-icon-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function countEmbeds(state) {
    var count = 0;
    for (var i = 0; i < state.nodes.length; i++) {
      if (state.nodes[i].nodeType === 'embed') count++;
    }
    return count;
  }

  function addEmbedNode(state, deps, embedConfig, clientX, clientY, onMutate) {
    if (!embedConfig || !embedConfig.url) return false;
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
            '<div class="spatial-embed-loading">Loading…</div>',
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
      var url = !item.target_class
        ? '/browser/views/generic/' + encodeURIComponent(renderer) + '?embed=1'
        : '/browser/views/' + encodeURIComponent(renderer) + '/' + encodeURIComponent(specIri) + '?embed=1';
      return { type: 'view', id: specIri, url: url, label: label };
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
    var pickerH = 320;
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
    body.innerHTML = '<div class="canvas-embed-picker-loading">Loading…</div>';

    var urls = {
      views: '/browser/views/available',
      dashboards: '/api/dashboard',
      queries: '/api/sparql/saved',
    };
    var url = urls[tab];
    if (!url) {
      body.innerHTML = '<div class="canvas-embed-picker-empty">Unknown tab</div>';
      return;
    }

    fetchFn(url, { silent: true })
      .then(function (r) {
        if (!r || (typeof r.ok === 'boolean' && !r.ok)) throw new Error('HTTP error');
        return r.json();
      })
      .then(function (data) {
        if (!Array.isArray(data)) data = [];
        if (data.length === 0) {
          body.innerHTML = '<div class="canvas-embed-picker-empty">No items found</div>';
          return;
        }
        var html = data.map(function (item) {
          var config = buildEmbedConfig(tab, item);
          if (!config) return '';
          return '<div class="canvas-embed-picker-item" data-config=\'' + escapeHtml(JSON.stringify(config)) + '\'>' + escapeHtml(config.label) + '</div>';
        }).join('');
        body.innerHTML = html || '<div class="canvas-embed-picker-empty">No items found</div>';
      })
      .catch(function () {
        body.innerHTML = '<div class="canvas-embed-picker-empty">Failed to load</div>';
      });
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

    if (countEmbeds(state) >= deps.state.MAX_EMBEDS) {
      if (window.SemPKM && window.SemPKM.showToast) {
        window.SemPKM.showToast('Maximum of ' + deps.state.MAX_EMBEDS + ' embeds reached');
      }
      return;
    }

    if (!state.embedPickerEl) {
      var picker = document.createElement('div');
      picker.className = 'canvas-embed-picker';
      if (typeof picker.setAttribute === 'function') {
        picker.setAttribute('role', 'dialog');
        picker.setAttribute('aria-label', 'Embed view, dashboard, or query');
      }
      picker.innerHTML = [
        '<div class="canvas-embed-picker-tabs">',
          '<button class="active" data-tab="views" type="button">Views</button>',
          '<button data-tab="dashboards" type="button">Dashboards</button>',
          '<button data-tab="queries" type="button">Queries</button>',
        '</div>',
        '<div class="canvas-embed-picker-body">',
          '<div class="canvas-embed-picker-loading">Loading…</div>',
        '</div>',
      ].join('');

      picker.querySelector('.canvas-embed-picker-tabs').addEventListener('click', function (e) {
        var btn = e.target.closest('button[data-tab]');
        if (!btn) return;
        state.embedPickerActiveTab = btn.dataset.tab;
        picker.querySelectorAll('.canvas-embed-picker-tabs button').forEach(function (b) {
          b.classList.toggle('active', b.dataset.tab === state.embedPickerActiveTab);
        });
        fetchEmbedPickerTab(state, state.embedPickerActiveTab, fetchFn);
      });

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
    state.embedPickerActiveTab = 'views';
    state.embedPickerEl.querySelectorAll('.canvas-embed-picker-tabs button').forEach(function (b) {
      b.classList.toggle('active', b.dataset.tab === 'views');
    });
    fetchEmbedPickerTab(state, 'views', fetchFn);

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
    countEmbeds: countEmbeds,
    addEmbedNode: addEmbedNode,
    syncEmbedLayer: syncEmbedLayer,
    buildEmbedConfig: buildEmbedConfig,
    positionEmbedPicker: positionEmbedPicker,
    openEmbedPicker: openEmbedPicker,
    closeEmbedPicker: closeEmbedPicker,
    destroyEmbedPicker: destroyEmbedPicker,
  };

  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.embeds = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
