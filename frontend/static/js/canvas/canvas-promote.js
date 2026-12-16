/**
 * SemPKM Spatial Canvas — Predicate Picker, Atomic Promote, Safe Two-Mode Demote & Faceted Expand
 *
 * Exposes window.SemPKMCanvasPromote (and __SemPKMCanvasModules.promote / module.exports):
 *   - openPredicatePicker(state, sourceNode, targetNode, screenX, screenY, callbacks)
 *   - openPromotePopover(state, draftNode, anchorEl, targetFrame, callbacks)
 *   - openDemotePopover(state, rdfNode, anchorEl, callbacks)
 *   - openFacetedExpandPopover(state, rdfNode, anchorEl, callbacks)
 */
(function (root) {
  'use strict';

  var SVG_X = '<svg class="spatial-icon spatial-icon-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

  var FALLBACK_PREDICATES = [
    { predicate: 'http://purl.org/dc/terms/references', label: 'References', qname: 'dcterms:references', source: 'common' },
    { predicate: 'http://www.w3.org/2000/01/rdf-schema#seeAlso', label: 'See Also', qname: 'rdfs:seeAlso', source: 'common' },
    { predicate: 'http://www.w3.org/2004/02/skos/core#related', label: 'Related', qname: 'skos:related', source: 'common' },
    { predicate: 'http://purl.org/dc/terms/isPartOf', label: 'Is Part Of', qname: 'dcterms:isPartOf', source: 'common' },
    { predicate: 'http://www.w3.org/ns/prov#wasDerivedFrom', label: 'Was Derived From', qname: 'prov:wasDerivedFrom', source: 'common' },
  ];

  var demoteCounter = 0;
  var connectDraftCounter = 0;

  function snapToGrid(value) {
    return Math.round(Number(value || 0) / 24) * 24;
  }

  function extractEventIri(data) {
    if (!data || typeof data !== 'object') return null;
    if (data.event_iri) return data.event_iri;
    if (Array.isArray(data.results) && data.results[0] && data.results[0].event_iri) {
      return data.results[0].event_iri;
    }
    return null;
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function looksLikeIri(value) {
    if (!value || typeof value !== 'string') return false;
    return value.indexOf('http://') === 0 || value.indexOf('https://') === 0 || value.indexOf('urn:') === 0;
  }

  function getApiFetch() {
    if (typeof root.apiFetch === 'function') return root.apiFetch;
    if (typeof fetch === 'function') return fetch;
    return function () { return Promise.reject(new Error('fetch unavailable')); };
  }

  function executeCommand(cmdOrBatch, opts) {
    if (root.SemPKM && typeof root.SemPKM.command === 'function') {
      return root.SemPKM.command(cmdOrBatch, opts || {});
    }
    return getApiFetch()('/api/commands', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(cmdOrBatch),
    }).then(function (r) {
      if (!r || !r.ok) {
        throw new Error('Command failed (' + (r ? r.status : 'network') + ')');
      }
      return r.json ? r.json() : {};
    });
  }

  function dismissActivePopover() {
    if (root.__sempkmActiveCanvasPopover && typeof root.__sempkmActiveCanvasPopover.close === 'function') {
      root.__sempkmActiveCanvasPopover.close();
    }
  }

  function registerActivePopover(el, closeFn) {
    dismissActivePopover();
    root.__sempkmActiveCanvasPopover = { el: el, close: closeFn };
  }

  function positionAtPoint(popover, x, y, widthEstimate, heightEstimate) {
    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    var rect = (popover && typeof popover.getBoundingClientRect === 'function')
      ? popover.getBoundingClientRect()
      : null;
    var w = (rect && rect.width > 0) ? rect.width : (widthEstimate || 340);
    var h = (rect && rect.height > 0) ? rect.height : (heightEstimate || 340);
    var left = Math.max(12, Math.min(vw - w - 12, Number(x || 160)));
    var top = Math.max(12, Math.min(vh - h - 12, Number(y || 120)));
    popover.style.position = 'fixed';
    popover.style.left = Math.round(left) + 'px';
    popover.style.top = Math.round(top) + 'px';
  }

  function positionNearAnchor(popover, anchorEl, widthEstimate, heightEstimate) {
    var rect = (anchorEl && typeof anchorEl.getBoundingClientRect === 'function')
      ? anchorEl.getBoundingClientRect()
      : { left: 180, bottom: 120 };
    positionAtPoint(popover, rect.left || 180, (rect.bottom || 120) + 6, widthEstimate, heightEstimate);
  }

  function attachDismissHandlers(popover, anchorEl, closeFn) {
    function onOutside(e) {
      if (popover.contains && popover.contains(e.target)) return;
      if (anchorEl && anchorEl.contains && anchorEl.contains(e.target)) return;
      closeFn();
    }
    function onKeyDown(e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        closeFn();
      }
    }
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    return function detach() {
      document.removeEventListener('pointerdown', onOutside, true);
      document.removeEventListener('keydown', onKeyDown, true);
    };
  }

  function findNodeById(state, id) {
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    for (var i = 0; i < nodes.length; i++) {
      if (nodes[i].id === id) return nodes[i];
    }
    return null;
  }

  /**
   * 1. Predicate Picker Popover (Magnetic Port Drag-to-Connect RDF -> RDF)
   */
  function openPredicatePicker(state, sourceNode, targetNode, screenX, screenY, callbacks) {
    var cb = callbacks || {};
    var edgeToUpgrade = cb.edgeToUpgrade || null;
    var hintLabel = String(cb.label !== undefined ? cb.label : (edgeToUpgrade && edgeToUpgrade.label ? edgeToUpgrade.label : '')).trim();
    dismissActivePopover();
    if (!state || !sourceNode || !targetNode) return null;

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-predicate-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', edgeToUpgrade ? 'Upgrade annotation arrow to RDF relationship' : 'Choose Relationship Predicate');

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">',
        edgeToUpgrade ? 'Upgrade Arrow: ' : 'Connect: ',
        escapeHtml(sourceNode.title || sourceNode.id), ' \u2192 ', escapeHtml(targetNode.title || targetNode.id), '</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-popover-search-wrap">',
        '<input type="text" class="spatial-popover-search" placeholder="Filter predicates…" autocomplete="off">',
      '</div>',
      '<div class="spatial-popover-list" role="listbox"><div class="spatial-popover-loading">Loading predicates\u2026</div></div>',
    ].join('');

    positionAtPoint(popover, screenX, screenY, 340, 320);
    document.body.appendChild(popover);

    var input = popover.querySelector('.spatial-popover-search');
    var listEl = popover.querySelector('.spatial-popover-list');
    var allPredicates = [];
    var filtered = [];
    var activeIndex = 0;
    var submitting = false;

    var detach = null;
    function close() {
      if (popover.parentNode) popover.parentNode.removeChild(popover);
      if (detach) detach();
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    detach = attachDismissHandlers(popover, null, close);
    registerActivePopover(popover, close);

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);

    function renderList() {
      if (filtered.length === 0) {
        listEl.innerHTML = '<div class="spatial-popover-empty">No matching predicates</div>';
        return;
      }
      if (activeIndex < 0) activeIndex = 0;
      if (activeIndex >= filtered.length) activeIndex = filtered.length - 1;

      listEl.innerHTML = filtered.map(function (item, idx) {
        var activeCls = idx === activeIndex ? ' is-active' : '';
        var shaclBadge = item.source === 'shacl'
          ? '<span class="spatial-badge-shacl">SHACL</span>'
          : '';
        var qnameEl = item.qname
          ? '<span class="spatial-popover-item-hint">' + escapeHtml(item.qname) + '</span>'
          : '';
        return '<button type="button" class="spatial-popover-item' + activeCls + '" data-idx="' + idx + '" role="option">'
          + '<span class="spatial-popover-item-label">' + escapeHtml(item.label || item.qname || item.predicate) + '</span>'
          + shaclBadge
          + qnameEl
          + '</button>';
      }).join('');
    }

    function selectPredicate(item) {
      if (!item || submitting) return;
      submitting = true;
      var cmd = {
        command: 'edge.create',
        params: {
          source: sourceNode.id,
          target: targetNode.id,
          predicate: item.predicate,
        },
      };

      return executeCommand(cmd, {
        undoLabel: 'Undo',
        successMessage: 'Created edge: ' + (item.label || item.qname || item.predicate),
      })
        .then(function (data) {
          var eventIri = extractEventIri(data);
          if (!Array.isArray(state.edges)) state.edges = [];
          var edgeObj;
          if (edgeToUpgrade) {
            edgeToUpgrade.edgeKind = 'rdf-asserted';
            edgeToUpgrade.predicate = item.predicate;
            edgeToUpgrade.label = item.label || item.qname || item.predicate;
            edgeToUpgrade.sourceIri = sourceNode.uri || sourceNode.id;
            edgeToUpgrade.targetIri = targetNode.uri || targetNode.id;
            if (eventIri) edgeToUpgrade.createdEventIri = eventIri;
            edgeObj = edgeToUpgrade;
          } else {
            var edgeId = 'edge_' + sourceNode.id + '->' + targetNode.id + ':' + item.predicate;
            var existing = null;
            for (var i = 0; i < state.edges.length; i++) {
              var e = state.edges[i];
              if (e.source === sourceNode.id && e.target === targetNode.id && e.predicate === item.predicate) {
                existing = e;
                break;
              }
            }
            edgeObj = existing || {
              id: edgeId,
              source: sourceNode.id,
              target: targetNode.id,
              predicate: item.predicate,
              label: item.label || item.qname || item.predicate,
              edgeKind: 'rdf-asserted',
            };
            if (eventIri) {
              edgeObj.createdEventIri = eventIri;
            }
            if (!existing) {
              state.edges.push(edgeObj);
            }
          }
          close();
          if (edgeToUpgrade && typeof cb.onEdgeUpgraded === 'function') {
            cb.onEdgeUpgraded(edgeObj, { eventIri: eventIri, response: data });
          } else if (typeof cb.onEdgeCreated === 'function') {
            cb.onEdgeCreated(edgeObj, { eventIri: eventIri, response: data });
          }
          return edgeObj;
        })
        .catch(function (err) {
          submitting = false;
          if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast('Failed to create edge: ' + (err && err.message ? err.message : 'error'));
          }
        });
    }

    input.addEventListener('input', function () {
      var needle = (input.value || '').trim().toLowerCase();
      filtered = allPredicates.filter(function (p) {
        if (!needle) return true;
        return String(p.label || '').toLowerCase().indexOf(needle) !== -1
          || String(p.qname || '').toLowerCase().indexOf(needle) !== -1
          || String(p.predicate || '').toLowerCase().indexOf(needle) !== -1;
      });
      activeIndex = 0;
      renderList();
    });

    input.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        if (filtered.length > 0) {
          activeIndex = (activeIndex + 1) % filtered.length;
          renderList();
        }
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        if (filtered.length > 0) {
          activeIndex = (activeIndex - 1 + filtered.length) % filtered.length;
          renderList();
        }
      } else if (e.key === 'Enter') {
        e.preventDefault();
        selectPredicate(filtered[activeIndex]);
      }
    });

    listEl.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.spatial-popover-item') : null;
      if (!btn) return;
      var idx = parseInt(btn.dataset.idx, 10);
      if (!isNaN(idx) && filtered[idx]) {
        selectPredicate(filtered[idx]);
      }
    });

    var url = '/api/canvas/suggest-predicates?source_iri=' + encodeURIComponent(sourceNode.id)
      + '&target_iri=' + encodeURIComponent(targetNode.id);
    if (hintLabel) {
      url += '&label=' + encodeURIComponent(hintLabel);
    }

    getApiFetch()(url, { silent: true })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (data) {
        var preds = (data && Array.isArray(data.predicates) && data.predicates.length > 0)
          ? data.predicates
          : FALLBACK_PREDICATES.slice();
        if (hintLabel && (!data || !Array.isArray(data.predicates) || data.predicates.length === 0)) {
          var hl = hintLabel.toLowerCase();
          preds.sort(function (a, b) {
            var al = String(a.label || a.qname || '').toLowerCase();
            var bl = String(b.label || b.qname || '').toLowerCase();
            var am = al === hl ? 0 : (al.indexOf(hl) !== -1 || hl.indexOf(al) !== -1 ? 1 : 2);
            var bm = bl === hl ? 0 : (bl.indexOf(hl) !== -1 || hl.indexOf(bl) !== -1 ? 1 : 2);
            return am - bm;
          });
        }
        allPredicates = preds;
        filtered = preds.slice();
        activeIndex = 0;
        renderList();
      });

    if (typeof input.focus === 'function') {
      try { input.focus(); } catch (_) {}
    }

    return popover;
  }

  /**
   * Build the atomic @slot:prom_1 command batch for promoting an ephemeral draft to RDF.
   */
  function buildPromoteBatch(typeIri, title, markdown, extraProps, selectedEdges) {
    var properties = { 'dcterms:title': String(title || 'Untitled').trim() };
    if (extraProps && typeof extraProps === 'object') {
      var keys = Object.keys(extraProps);
      for (var i = 0; i < keys.length; i++) {
        var k = keys[i];
        var v = extraProps[k];
        if (k && v !== undefined && v !== null && String(v).trim() !== '') {
          properties[k] = v;
        }
      }
    }

    var batch = [
      {
        command: 'object.create',
        slot: 'prom_1',
        params: {
          type: typeIri,
          properties: properties,
        },
      },
    ];

    if (typeof markdown === 'string' && markdown.trim().length > 0) {
      batch.push({
        command: 'body.set',
        params: {
          iri: '@slot:prom_1',
          body: markdown,
        },
      });
    }

    if (Array.isArray(selectedEdges)) {
      for (var ei = 0; ei < selectedEdges.length; ei++) {
        var ed = selectedEdges[ei];
        if (!ed || !ed.targetIri || !ed.predicate) continue;
        batch.push({
          command: 'edge.create',
          params: {
            source: '@slot:prom_1',
            target: ed.targetIri,
            predicate: ed.predicate,
          },
        });
      }
    }

    return batch;
  }

  /**
   * 2. Ephemeral-to-RDF Atomic Promote Popover (@slot:prom_1 batch)
   */
  function openPromotePopover(state, draftNode, anchorEl, targetFrame, callbacks) {
    var cb = callbacks || {};
    dismissActivePopover();
    if (!state || !draftNode) return null;

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-promote-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Promote Draft to RDF Store');

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Promote to RDF Store</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<form class="spatial-popover-form">',
        '<div class="spatial-popover-loading">Loading type suggestions\u2026</div>',
        '<div class="spatial-promote-fields" hidden>',
          '<label class="spatial-popover-field">',
            '<span>Title</span>',
            '<input type="text" name="title" class="spatial-popover-input" value="', escapeHtml(draftNode.title || ''), '">',
          '</label>',
          '<label class="spatial-popover-field">',
            '<span>RDF Type</span>',
            '<select name="typeIri" class="spatial-popover-select"></select>',
          '</label>',
          '<div class="spatial-promote-props"></div>',
          '<div class="spatial-promote-edges"></div>',
          '<div class="spatial-popover-error" hidden></div>',
          '<div class="spatial-popover-actions">',
            '<button type="button" class="spatial-popover-btn-secondary" data-action="cancel">Cancel</button>',
            '<button type="submit" class="spatial-popover-btn-primary">Promote</button>',
          '</div>',
        '</div>',
      '</form>',
    ].join('');

    positionNearAnchor(popover, anchorEl, 340, 420);
    document.body.appendChild(popover);

    var detach = null;
    function close() {
      if (popover.parentNode) popover.parentNode.removeChild(popover);
      if (detach) detach();
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    detach = attachDismissHandlers(popover, anchorEl, close);
    registerActivePopover(popover, close);

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);
    popover.querySelector('[data-action="cancel"]').addEventListener('click', close);

    var loadingEl = popover.querySelector('.spatial-popover-loading');
    var fieldsWrap = popover.querySelector('.spatial-promote-fields');
    var titleInput = popover.querySelector('input[name="title"]');
    var typeSelect = popover.querySelector('select[name="typeIri"]');
    var propsContainer = popover.querySelector('.spatial-promote-props');
    var edgesContainer = popover.querySelector('.spatial-promote-edges');
    var errorEl = popover.querySelector('.spatial-popover-error');
    var submitBtn = popover.querySelector('button[type="submit"]');

    var availableTypes = [];
    var suggestedProperties = [];
    var suggestedEdges = [];
    var submitting = false;

    // Collect connected RDF neighbor IRIs from canvas edges
    var connectedRdfIris = [];
    var seenNeighbor = {};
    var edges = Array.isArray(state.edges) ? state.edges : [];
    for (var ei = 0; ei < edges.length; ei++) {
      var e = edges[ei];
      var otherId = null;
      if (e.source === draftNode.id) otherId = e.target;
      else if (e.target === draftNode.id) otherId = e.source;
      if (!otherId || seenNeighbor[otherId]) continue;
      var otherNode = findNodeById(state, otherId);
      if (otherNode && otherNode.storage !== 'ephemeral' && otherNode.nodeType !== 'embed' && looksLikeIri(otherNode.id)) {
        seenNeighbor[otherId] = true;
        connectedRdfIris.push(otherNode.id);
      }
    }

    var targetFramePayload = null;
    if (targetFrame) {
      var ac = targetFrame.assertConfig || {};
      targetFramePayload = {
        id: targetFrame.id || null,
        title: targetFrame.title || null,
        mode: targetFrame.mode || null,
        typeIri: ac.typeIri || targetFrame.typeIri || null,
        property: ac.property || targetFrame.property || null,
        value: ac.value !== undefined ? ac.value : (targetFrame.value !== undefined ? targetFrame.value : null),
      };
    }

    function renderSuggestionForm(data) {
      var d = data || {};
      availableTypes = Array.isArray(d.availableTypes) && d.availableTypes.length > 0
        ? d.availableTypes
        : (d.suggestedType ? [d.suggestedType] : [{ iri: 'urn:sempkm:model:basic-pkm:Note', label: 'Note', icon: 'file-text', color: '#0d9488' }]);
      suggestedProperties = (Array.isArray(d.suggestedProperties) ? d.suggestedProperties : []).filter(function (prop) {
        if (!prop || !prop.path) return false;
        var p = String(prop.path).trim().toLowerCase();
        return p !== 'http://purl.org/dc/terms/title' && p !== 'dcterms:title';
      });
      suggestedEdges = Array.isArray(d.suggestedEdges) ? d.suggestedEdges : [];

      var defaultTypeIri = (d.suggestedType && d.suggestedType.iri) || (availableTypes[0] && availableTypes[0].iri) || '';
      typeSelect.innerHTML = availableTypes.map(function (t) {
        return '<option value="' + escapeHtml(t.iri) + '">' + escapeHtml(t.label || t.iri) + '</option>';
      }).join('');
      if (defaultTypeIri) typeSelect.value = defaultTypeIri;

      if (suggestedProperties.length > 0) {
        propsContainer.innerHTML = suggestedProperties.map(function (prop, idx) {
          var fieldHtml;
          if (Array.isArray(prop.options) && prop.options.length > 0) {
            var optHtml = '<option value="">\u2014</option>' + prop.options.map(function (opt) {
              var sel = String(opt) === String(prop.value || '') ? ' selected' : '';
              return '<option value="' + escapeHtml(opt) + '"' + sel + '>' + escapeHtml(opt) + '</option>';
            }).join('');
            fieldHtml = '<select class="spatial-popover-select spatial-promote-prop-input" data-prop-idx="' + idx + '" data-prop-path="' + escapeHtml(prop.path) + '" data-prop-label="' + escapeHtml(prop.label || prop.path) + '">' + optHtml + '</select>';
          } else {
            fieldHtml = '<input type="text" class="spatial-popover-input spatial-promote-prop-input" data-prop-idx="' + idx + '" data-prop-path="' + escapeHtml(prop.path) + '" data-prop-label="' + escapeHtml(prop.label || prop.path) + '" value="' + escapeHtml(prop.value != null ? prop.value : '') + '">';
          }
          return '<label class="spatial-popover-field"><span>' + escapeHtml(prop.label || prop.path) + '</span>' + fieldHtml + '</label>';
        }).join('');
      } else {
        propsContainer.innerHTML = '';
      }

      if (suggestedEdges.length > 0) {
        edgesContainer.innerHTML = '<div class="spatial-promote-section-label">Upgrade Connected Links</div>'
          + suggestedEdges.map(function (se, idx) {
            return '<label class="spatial-promote-edge-row">'
              + '<input type="checkbox" class="spatial-promote-edge-check" data-edge-idx="' + idx + '" checked>'
              + '<span>' + escapeHtml(se.predicateLabel || se.predicate) + ' \u2192 ' + escapeHtml(se.targetLabel || se.targetIri) + '</span>'
              + '</label>';
          }).join('');
      } else {
        edgesContainer.innerHTML = '';
      }

      loadingEl.hidden = true;
      fieldsWrap.hidden = false;
      // Re-clamp popover inside viewport now that dynamic SHACL fields have rendered
      positionNearAnchor(popover, anchorEl, 340, 520);
    }

    popover.querySelector('.spatial-popover-form').addEventListener('submit', function (e) {
      e.preventDefault();
      if (submitting) return;

      var title = (titleInput.value || '').trim() || draftNode.title || 'Untitled';
      var selectedTypeIri = typeSelect.value || '';
      if (!selectedTypeIri) {
        errorEl.textContent = 'Please select an RDF type.';
        errorEl.hidden = false;
        return;
      }

      var selectedType = null;
      for (var ti = 0; ti < availableTypes.length; ti++) {
        if (availableTypes[ti].iri === selectedTypeIri) {
          selectedType = availableTypes[ti];
          break;
        }
      }

      var extraProps = {};
      var shaclChips = [];
      var propInputs = propsContainer.querySelectorAll('.spatial-promote-prop-input');
      for (var pi = 0; pi < propInputs.length; pi++) {
        var pEl = propInputs[pi];
        var path = pEl.dataset.propPath || pEl.getAttribute('data-prop-path');
        var label = pEl.dataset.propLabel || pEl.getAttribute('data-prop-label') || path;
        var val = (pEl.value || '').trim();
        if (path && val !== '') {
          extraProps[path] = val;
          shaclChips.push({ label: label, value: val, path: path });
        }
      }

      var checkedEdges = [];
      var edgeChecks = edgesContainer.querySelectorAll('.spatial-promote-edge-check');
      for (var ci = 0; ci < edgeChecks.length; ci++) {
        if (!edgeChecks[ci].checked) continue;
        var idx = parseInt(edgeChecks[ci].dataset.edgeIdx || edgeChecks[ci].getAttribute('data-edge-idx'), 10);
        if (!isNaN(idx) && suggestedEdges[idx]) {
          checkedEdges.push(suggestedEdges[idx]);
        }
      }

      var batch = buildPromoteBatch(selectedTypeIri, title, draftNode.markdown || '', extraProps, checkedEdges);
      submitting = true;
      if (submitBtn) submitBtn.disabled = true;
      errorEl.hidden = true;

      executeCommand(batch, {
        successMessage: 'Promoted to ' + ((selectedType && selectedType.label) || 'RDF Object'),
        undoLabel: 'Undo',
      })
        .then(function (data) {
          var mintedIri = '';
          if (data && Array.isArray(data.results) && data.results.length > 0 && data.results[0].iri) {
            mintedIri = data.results[0].iri;
          } else if (data && data.iri) {
            mintedIri = data.iri;
          }
          if (!mintedIri) {
            throw new Error('Server did not return a minted IRI');
          }

          var oldId = draftNode.id;

          // Morph draftNode in-place to RDF-backed node
          draftNode.id = mintedIri;
          draftNode.uri = mintedIri;
          draftNode.title = title;
          draftNode.typeIri = selectedTypeIri;
          if (selectedType && selectedType.label) draftNode.typeLabel = selectedType.label;
          if (selectedType && selectedType.icon) draftNode.typeIcon = selectedType.icon;
          if (selectedType && selectedType.color) draftNode.typeColor = selectedType.color;
          if (shaclChips.length > 0) {
            draftNode.shaclChips = shaclChips;
          }
          delete draftNode.storage;
          delete draftNode.nodeType;
          delete draftNode.detachedFromUri;

          // Remap parentId references on child nodes
          if (Array.isArray(state.nodes)) {
            for (var ni = 0; ni < state.nodes.length; ni++) {
              if (state.nodes[ni].parentId === oldId) {
                state.nodes[ni].parentId = mintedIri;
              }
            }
          }

          // Remap selection pointers
          if (state.selectedNodeId === oldId) {
            state.selectedNodeId = mintedIri;
          }
          if (state.selectedNodeIds && typeof state.selectedNodeIds.has === 'function' && state.selectedNodeIds.has(oldId)) {
            state.selectedNodeIds.delete(oldId);
            state.selectedNodeIds.add(mintedIri);
          }

          // Remap incident edges & upgrade checked edges to rdf-asserted
          if (!Array.isArray(state.edges)) state.edges = [];
          var checkedByTarget = {};
          for (var ui = 0; ui < checkedEdges.length; ui++) {
            checkedByTarget[checkedEdges[ui].targetIri] = checkedEdges[ui];
          }
          var upgradedTargets = {};

          for (var ej = 0; ej < state.edges.length; ej++) {
            var edge = state.edges[ej];
            if (edge.source === oldId) edge.source = mintedIri;
            if (edge.target === oldId) edge.target = mintedIri;

            var neighborIri = null;
            if (edge.source === mintedIri) neighborIri = edge.target;
            else if (edge.target === mintedIri) neighborIri = edge.source;

            if (neighborIri && checkedByTarget[neighborIri]) {
              var spec = checkedByTarget[neighborIri];
              edge.source = mintedIri;
              edge.target = spec.targetIri;
              edge.predicate = spec.predicate;
              edge.label = spec.predicateLabel || spec.predicate;
              edge.edgeKind = 'rdf-asserted';
              upgradedTargets[neighborIri] = true;
            }
          }

          // Add any checked edges that did not already exist in state.edges
          for (var uk = 0; uk < checkedEdges.length; uk++) {
            var ce = checkedEdges[uk];
            if (upgradedTargets[ce.targetIri]) continue;
            state.edges.push({
              id: 'edge_' + mintedIri + '->' + ce.targetIri + ':' + ce.predicate,
              source: mintedIri,
              target: ce.targetIri,
              predicate: ce.predicate,
              label: ce.predicateLabel || ce.predicate,
              edgeKind: 'rdf-asserted',
            });
          }

          if (root.SemPKM && typeof root.SemPKM.refreshNavTree === 'function') {
            try { root.SemPKM.refreshNavTree(); } catch (_) {}
          }
          if (root.SemPKM && typeof root.SemPKM.refreshRightPane === 'function') {
            try { root.SemPKM.refreshRightPane(mintedIri); } catch (_) {}
          }

          close();
          if (typeof cb.onPromoted === 'function') {
            cb.onPromoted(draftNode, mintedIri);
          }
        })
        .catch(function (err) {
          submitting = false;
          if (submitBtn) submitBtn.disabled = false;
          errorEl.textContent = (err && err.message) ? err.message : 'Promotion failed.';
          errorEl.hidden = false;
        });
    });

    getApiFetch()('/api/canvas/suggest-promotion', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        title: draftNode.title || '',
        markdown: draftNode.markdown || '',
        shape: draftNode.shape || null,
        connectedRdfIris: connectedRdfIris,
        targetFrame: targetFramePayload,
      }),
      silent: true,
    })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (data) {
        renderSuggestionForm(data);
      });

    return popover;
  }

  /**
   * Convert an RDF node locally into an ephemeral draft copy preserving title, markdown, marginNotes.
   */
  function demoteNodeLocally(state, rdfNode) {
    demoteCounter += 1;
    var originalIri = rdfNode.id;
    var newId = 'eph_' + Date.now().toString(36) + '_' + demoteCounter + '_' + Math.random().toString(36).slice(2, 6);

    rdfNode.detachedFromUri = originalIri;
    rdfNode.id = newId;
    rdfNode.uri = '';
    rdfNode.storage = 'ephemeral';
    rdfNode.nodeType = 'mindmap';
    if (!rdfNode.color) rdfNode.color = 'slate';
    delete rdfNode.typeIri;
    delete rdfNode.typeLabel;
    delete rdfNode.typeIcon;
    delete rdfNode.typeColor;
    delete rdfNode.shaclChips;

    if (Array.isArray(state.nodes)) {
      for (var ni = 0; ni < state.nodes.length; ni++) {
        if (state.nodes[ni].parentId === originalIri) {
          state.nodes[ni].parentId = newId;
        }
      }
    }

    if (Array.isArray(state.edges)) {
      for (var ei = 0; ei < state.edges.length; ei++) {
        var edge = state.edges[ei];
        var touched = false;
        if (edge.source === originalIri) {
          edge.source = newId;
          touched = true;
        }
        if (edge.target === originalIri) {
          edge.target = newId;
          touched = true;
        }
        if (touched && (edge.edgeKind === 'rdf-asserted' || edge.edgeKind === 'rdf-inferred' || !edge.edgeKind)) {
          edge.edgeKind = 'ephemeral-link';
        }
      }
    }

    if (state.selectedNodeId === originalIri) {
      state.selectedNodeId = newId;
    }
    if (state.selectedNodeIds && typeof state.selectedNodeIds.has === 'function' && state.selectedNodeIds.has(originalIri)) {
      state.selectedNodeIds.delete(originalIri);
      state.selectedNodeIds.add(newId);
    }

    return originalIri;
  }

  /**
   * 3. Safe Two-Mode Demote Popover (Detach Local Copy vs. Detach & Archive in Store)
   */
  function openDemotePopover(state, rdfNode, anchorEl, callbacks) {
    var cb = callbacks || {};
    dismissActivePopover();
    if (!state || !rdfNode) return null;

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-demote-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Demote Card to Draft');

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Demote to Draft</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-demote-body">',
        '<button type="button" class="spatial-demote-option spatial-demote-option--safe" data-mode="detach">',
          '<strong>Detach to Local Draft Copy (Store intact)</strong>',
          '<span class="spatial-demote-desc">Keeps the RDF object untouched in the store. Converts this card to an editable local draft.</span>',
        '</button>',
        '<div class="spatial-demote-divider"></div>',
        '<button type="button" class="spatial-demote-option spatial-demote-option--archive" data-mode="archive">',
          '<div class="spatial-demote-option-top">',
            '<strong>Detach &amp; Archive in Store</strong>',
            '<span class="spatial-demote-inbound-badge">Checking links\u2026</span>',
          '</div>',
          '<span class="spatial-demote-desc">Marks the object as archived in the triplestore (undoable) and converts this card to a draft.</span>',
          '<div class="spatial-demote-samples" hidden></div>',
        '</button>',
      '</div>',
    ].join('');

    positionNearAnchor(popover, anchorEl, 340, 280);
    document.body.appendChild(popover);

    var detach = null;
    function close() {
      if (popover.parentNode) popover.parentNode.removeChild(popover);
      if (detach) detach();
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    detach = attachDismissHandlers(popover, anchorEl, close);
    registerActivePopover(popover, close);

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);

    var badgeEl = popover.querySelector('.spatial-demote-inbound-badge');
    var samplesEl = popover.querySelector('.spatial-demote-samples');
    var busy = false;

    // Mode 1: Default Safe Detach (zero triplestore mutation)
    popover.querySelector('[data-mode="detach"]').addEventListener('click', function () {
      if (busy) return;
      busy = true;
      var originalIri = demoteNodeLocally(state, rdfNode);
      close();
      if (typeof cb.onDemoted === 'function') {
        cb.onDemoted(rdfNode, { mode: 'detach', archived: false, originalIri: originalIri });
      }
    });

    // Mode 2: Explicit Detach & Archive in Store
    popover.querySelector('[data-mode="archive"]').addEventListener('click', function () {
      if (busy) return;
      busy = true;
      var originalIri = rdfNode.id;
      var cmd = {
        command: 'object.patch',
        params: {
          iri: originalIri,
          properties: {
            'urn:sempkm:archived': true,
          },
        },
      };

      executeCommand(cmd, {
        successMessage: 'Archived "' + (rdfNode.title || 'object') + '" & detached to draft',
        undoLabel: 'Undo',
      })
        .then(function () {
          demoteNodeLocally(state, rdfNode);
          if (root.SemPKM && typeof root.SemPKM.refreshNavTree === 'function') {
            try { root.SemPKM.refreshNavTree(); } catch (_) {}
          }
          close();
          if (typeof cb.onDemoted === 'function') {
            cb.onDemoted(rdfNode, { mode: 'archive', archived: true, originalIri: originalIri });
          }
        })
        .catch(function (err) {
          busy = false;
          if (root.SemPKM && typeof root.SemPKM.showToast === 'function') {
            root.SemPKM.showToast('Archive failed: ' + (err && err.message ? err.message : 'error'));
          }
        });
    });

    getApiFetch()('/api/canvas/inbound-count?iri=' + encodeURIComponent(rdfNode.id), { silent: true })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (data) {
        var count = (data && typeof data.inboundCount === 'number') ? data.inboundCount : 0;
        var sources = (data && Array.isArray(data.sampleSources)) ? data.sampleSources : [];
        if (badgeEl) {
          badgeEl.textContent = count > 0
            ? ('\u26a0 ' + count + ' inbound link' + (count === 1 ? '' : 's'))
            : '0 inbound links';
          badgeEl.classList.toggle('has-warning', count > 0);
        }
        if (samplesEl && sources.length > 0) {
          samplesEl.textContent = 'Referenced by: ' + sources.map(function (s) { return s.label || s.iri; }).join(', ');
          samplesEl.hidden = false;
        }
      });

    return popover;
  }

  /**
   * 4. Faceted Neighbor Expand Popover
   */
  function openFacetedExpandPopover(state, rdfNode, anchorEl, callbacks) {
    var cb = callbacks || {};
    dismissActivePopover();
    if (!state || !rdfNode) return null;

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-facets-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Expand Connected Relations');

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Expand: ', escapeHtml(rdfNode.title || rdfNode.id), '</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-popover-list" role="listbox"><div class="spatial-popover-loading">Loading relations\u2026</div></div>',
    ].join('');

    positionNearAnchor(popover, anchorEl, 320, 320);
    document.body.appendChild(popover);

    var detach = null;
    function close() {
      if (popover.parentNode) popover.parentNode.removeChild(popover);
      if (detach) detach();
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    detach = attachDismissHandlers(popover, anchorEl, close);
    registerActivePopover(popover, close);

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);

    var listEl = popover.querySelector('.spatial-popover-list');
    var loadedFacets = [];

    listEl.addEventListener('click', function (e) {
      var btn = e.target.closest ? e.target.closest('.spatial-popover-item') : null;
      if (!btn) return;
      var action = btn.dataset.action;
      if (action === 'expand-all') {
        var seen = {};
        var allItems = [];
        for (var fi = 0; fi < loadedFacets.length; fi++) {
          var f = loadedFacets[fi];
          var items = Array.isArray(f.items) ? f.items : [];
          for (var ii = 0; ii < items.length; ii++) {
            var it = items[ii];
            if (!it || !it.iri) continue;
            var normIri = String(it.iri).trim();
            if (normIri.length >= 2 && normIri.charAt(0) === '<' && normIri.charAt(normIri.length - 1) === '>') {
              normIri = normIri.slice(1, -1).trim();
            }
            if (!normIri || seen[normIri]) continue;
            seen[normIri] = true;
            allItems.push(Object.assign({}, it, {
              iri: normIri,
              predicate: it.predicate || f.predicate,
              predicateLabel: it.predicateLabel || f.label || f.predicate,
              direction: it.direction || f.direction,
            }));
          }
        }
        close();
        if (typeof cb.onExpandItems === 'function') {
          cb.onExpandItems(rdfNode, allItems, {
            predicate: '*',
            label: 'Expand All',
            direction: 'all',
            count: allItems.length,
            items: allItems,
          });
        }
        return;
      }

      var idx = parseInt(btn.dataset.facetIdx, 10);
      if (!isNaN(idx) && loadedFacets[idx]) {
        var facet = loadedFacets[idx];
        close();
        if (typeof cb.onExpandItems === 'function') {
          cb.onExpandItems(rdfNode, Array.isArray(facet.items) ? facet.items : [], facet);
        }
      }
    });

    getApiFetch()('/api/canvas/expand-facets?iri=' + encodeURIComponent(rdfNode.id), { silent: true })
      .then(function (r) { return r && r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (data) {
        var rawFacets = (data && Array.isArray(data.facets)) ? data.facets : [];
        // Deduplicate identical (direction, predicate) entries and humanize raw URI labels
        var dedupMap = Object.create(null);
        var dedupFacets = [];
        for (var fi = 0; fi < rawFacets.length; fi++) {
          var rf = rawFacets[fi];
          if (!rf) continue;
          var dir = rf.direction === 'in' ? 'in' : 'out';
          var pred = String(rf.predicate || '').trim();
          var key = dir + '|' + pred.toLowerCase();
          var items = Array.isArray(rf.items) ? rf.items : [];
          var labelStr = String(rf.label || pred || 'related').trim();
          if (/^(urn:|https?:\/\/)/i.test(labelStr)) {
            var frag = labelStr.split('#').pop().split('/').pop().split(':').pop();
            labelStr = frag.replace(/[_-]+/g, ' ').replace(/([a-z0-9])([A-Z])/g, '$1 $2').trim() || labelStr;
          }
          if (!dedupMap[key]) {
            var entry = {
              predicate: pred,
              label: labelStr,
              direction: dir,
              items: [],
              _seenIris: Object.create(null),
              count: 0,
            };
            dedupMap[key] = entry;
            dedupFacets.push(entry);
          }
          var bucket = dedupMap[key];
          for (var ii = 0; ii < items.length; ii++) {
            var it = items[ii];
            var iriKey = String((it && (it.iri || it.id)) || '').trim();
            if (iriKey && !bucket._seenIris[iriKey]) {
              bucket._seenIris[iriKey] = true;
              bucket.items.push(it);
            }
          }
          bucket.count = bucket.items.length > 0 ? bucket.items.length : (typeof rf.count === 'number' ? rf.count : 0);
        }

        // Hide (0)-count relations by default whenever non-zero relations exist
        var nonZero = dedupFacets.filter(function (f) { return f.count > 0; });
        var facets = nonZero.length > 0 ? nonZero : dedupFacets;
        loadedFacets = facets;
        if (facets.length === 0) {
          listEl.innerHTML = '<div class="spatial-popover-empty">No connected neighbors found</div>';
          return;
        }
        var total = facets.reduce(function (acc, f) { return acc + Number(f.count || (f.items ? f.items.length : 0)); }, 0);

        var rows = facets.map(function (facet, idx) {
          var dirArrow = facet.direction === 'in' ? '\u2190' : '\u2192';
          var count = typeof facet.count === 'number' ? facet.count : (facet.items ? facet.items.length : 0);
          return '<button type="button" class="spatial-popover-item" data-facet-idx="' + idx + '" role="option">'
            + '<span class="spatial-facet-dir">' + dirArrow + '</span>'
            + '<span class="spatial-popover-item-label">' + escapeHtml(facet.label || facet.predicate) + '</span>'
            + '<span class="spatial-popover-badge">(' + count + ')</span>'
            + '</button>';
        });

        rows.push(
          '<div class="spatial-popover-divider"></div>'
          + '<button type="button" class="spatial-popover-item spatial-facet-expand-all" data-action="expand-all" role="option">'
          + '<span class="spatial-popover-item-label">Expand All</span>'
          + '<span class="spatial-popover-badge">(' + total + ')</span>'
          + '</button>'
        );

        listEl.innerHTML = rows.join('');
      });

    return popover;
  }

  /**
   * Build the atomic @slot:new_node command batch for Connect & Create Node.
   */
  function buildConnectCreateBatch(sourceIri, predicateIri, typeIri, title) {
    return [
      {
        command: 'object.create',
        slot: 'new_node',
        params: {
          type: typeIri,
          properties: {
            'dcterms:title': String(title || 'Untitled').trim(),
          },
        },
      },
      {
        command: 'edge.create',
        params: {
          source: sourceIri,
          target: '@slot:new_node',
          predicate: predicateIri,
        },
      },
    ];
  }

  /**
   * 5. Connect & Create Node Popover (Drag Magnetic Port from RDF Card onto Empty Canvas)
   */
  function openConnectCreatePopover(state, sourceNode, screenX, screenY, worldX, worldY, callbacks) {
    var cb = callbacks || {};
    dismissActivePopover();
    if (!state || !sourceNode) return null;

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-connect-create-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Connect & Create Node');

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Connect &amp; Create Node</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-connect-create-source">From: <strong>', escapeHtml(sourceNode.title || sourceNode.id), '</strong></div>',
      '<form class="spatial-popover-form">',
        '<label class="spatial-popover-field">',
          '<span>Relationship (Predicate)</span>',
          '<input type="text" class="spatial-popover-search" data-role="cc-pred-filter" placeholder="Filter predicates\u2026" autocomplete="off">',
        '</label>',
        '<div class="spatial-connect-create-pred-list" role="listbox"><div class="spatial-popover-loading">Loading predicates\u2026</div></div>',
        '<div class="spatial-popover-field">',
          '<span>Create as</span>',
          '<div class="spatial-connect-create-mode-toggle" role="radiogroup" aria-label="Create as">',
            '<button type="button" class="spatial-connect-create-mode-btn is-active" data-create-mode="rdf" aria-pressed="true">RDF Object</button>',
            '<button type="button" class="spatial-connect-create-mode-btn" data-create-mode="draft" aria-pressed="false">Ephemeral Draft</button>',
          '</div>',
        '</div>',
        '<label class="spatial-popover-field spatial-connect-create-type-field">',
          '<span>RDF Type</span>',
          '<select name="typeIri" class="spatial-popover-select"></select>',
        '</label>',
        '<label class="spatial-popover-field">',
          '<span>Title</span>',
          '<input type="text" name="title" class="spatial-popover-input" placeholder="New node title\u2026" autocomplete="off">',
        '</label>',
        '<div class="spatial-popover-error" hidden></div>',
        '<div class="spatial-popover-actions">',
          '<button type="button" class="spatial-popover-btn-secondary" data-action="cancel">Cancel</button>',
          '<button type="submit" class="spatial-popover-btn-primary">Create &amp; Connect</button>',
        '</div>',
      '</form>',
    ].join('');

    positionAtPoint(popover, screenX, screenY, 356, 440);
    document.body.appendChild(popover);
    positionAtPoint(popover, screenX, screenY, 356, 440);

    var detach = null;
    function close() {
      if (popover.parentNode) popover.parentNode.removeChild(popover);
      if (detach) detach();
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    detach = attachDismissHandlers(popover, null, close);
    registerActivePopover(popover, close);

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);
    popover.querySelector('[data-action="cancel"]').addEventListener('click', close);

    var formEl = popover.querySelector('.spatial-popover-form');
    var predFilterInput = popover.querySelector('[data-role="cc-pred-filter"]');
    var predListEl = popover.querySelector('.spatial-connect-create-pred-list');
    var modeBtns = popover.querySelectorAll('.spatial-connect-create-mode-btn');
    var typeFieldWrap = popover.querySelector('.spatial-connect-create-type-field');
    var typeSelect = popover.querySelector('select[name="typeIri"]');
    var titleInput = popover.querySelector('input[name="title"]');
    var errorEl = popover.querySelector('.spatial-popover-error');
    var submitBtn = popover.querySelector('button[type="submit"]');

    var createMode = 'rdf';
    var allPredicates = FALLBACK_PREDICATES.slice();
    var filteredPredicates = allPredicates.slice();
    var selectedPredicate = allPredicates[0];
    var availableTypes = [
      { iri: 'urn:sempkm:model:basic-pkm:Note', label: 'Note', icon: 'file-text', color: '#0d9488' },
    ];
    var userTouchedType = false;
    var submitting = false;

    function syncTypeDropdownFromPredicate(pred, force) {
      if (!typeSelect || !availableTypes.length) return;
      if (!force && userTouchedType) return;
      var targetClass = pred && pred.targetClass ? String(pred.targetClass) : '';
      if (targetClass) {
        for (var i = 0; i < availableTypes.length; i++) {
          if (availableTypes[i].iri === targetClass) {
            typeSelect.value = targetClass;
            return;
          }
        }
      }
      if (!typeSelect.value) {
        var noteOpt = null;
        for (var j = 0; j < availableTypes.length; j++) {
          if (String(availableTypes[j].label || '').toLowerCase() === 'note') {
            noteOpt = availableTypes[j];
            break;
          }
        }
        typeSelect.value = (noteOpt ? noteOpt.iri : availableTypes[0].iri) || '';
      }
    }

    function renderTypes() {
      if (!typeSelect) return;
      var prevVal = typeSelect.value;
      typeSelect.innerHTML = availableTypes.map(function (t) {
        return '<option value="' + escapeHtml(t.iri) + '">' + escapeHtml(t.label || t.iri) + '</option>';
      }).join('');
      if (prevVal && availableTypes.some(function (t) { return t.iri === prevVal; })) {
        typeSelect.value = prevVal;
      }
      syncTypeDropdownFromPredicate(selectedPredicate, false);
    }

    function renderPredicates() {
      if (!predListEl) return;
      if (filteredPredicates.length === 0) {
        predListEl.innerHTML = '<div class="spatial-popover-empty">No matching predicates</div>';
        return;
      }
      predListEl.innerHTML = filteredPredicates.map(function (item, idx) {
        var isSel = selectedPredicate && selectedPredicate.predicate === item.predicate;
        var activeCls = isSel ? ' is-active' : '';
        var shaclBadge = item.source === 'shacl'
          ? '<span class="spatial-badge-shacl">SHACL</span>'
          : '';
        var hintText = item.targetClassLabel
          ? ('\u2192 ' + item.targetClassLabel)
          : (item.qname || '');
        var hintEl = hintText
          ? '<span class="spatial-popover-item-hint">' + escapeHtml(hintText) + '</span>'
          : '';
        return '<button type="button" class="spatial-popover-item' + activeCls + '" data-pred-idx="' + idx + '" role="option" aria-selected="' + (isSel ? 'true' : 'false') + '">'
          + '<span class="spatial-popover-item-label">' + escapeHtml(item.label || item.qname || item.predicate) + '</span>'
          + shaclBadge
          + hintEl
          + '</button>';
      }).join('');
    }

    function setCreateMode(mode) {
      createMode = mode === 'draft' ? 'draft' : 'rdf';
      for (var i = 0; i < modeBtns.length; i++) {
        var btnMode = modeBtns[i].getAttribute('data-create-mode');
        var active = btnMode === createMode;
        modeBtns[i].classList.toggle('is-active', active);
        modeBtns[i].setAttribute('aria-pressed', active ? 'true' : 'false');
      }
      if (typeFieldWrap) {
        typeFieldWrap.hidden = createMode !== 'rdf';
        if (createMode === 'rdf') typeFieldWrap.removeAttribute('hidden');
        else typeFieldWrap.setAttribute('hidden', '');
      }
      if (errorEl) errorEl.hidden = true;
    }

    for (var mi = 0; mi < modeBtns.length; mi++) {
      modeBtns[mi].addEventListener('click', function () {
        setCreateMode(this.getAttribute('data-create-mode'));
        if (titleInput && typeof titleInput.focus === 'function') {
          try { titleInput.focus(); } catch (_) {}
        }
      });
    }

    if (typeSelect) {
      typeSelect.addEventListener('change', function () {
        userTouchedType = true;
      });
    }

    if (predFilterInput) {
      predFilterInput.addEventListener('input', function () {
        var needle = (predFilterInput.value || '').trim().toLowerCase();
        filteredPredicates = allPredicates.filter(function (p) {
          if (!needle) return true;
          return String(p.label || '').toLowerCase().indexOf(needle) !== -1
            || String(p.qname || '').toLowerCase().indexOf(needle) !== -1
            || String(p.predicate || '').toLowerCase().indexOf(needle) !== -1
            || String(p.targetClassLabel || '').toLowerCase().indexOf(needle) !== -1;
        });
        if (filteredPredicates.length > 0 && (!selectedPredicate || !filteredPredicates.some(function (p) { return p.predicate === selectedPredicate.predicate; }))) {
          selectedPredicate = filteredPredicates[0];
          syncTypeDropdownFromPredicate(selectedPredicate, false);
        }
        renderPredicates();
      });
    }

    if (predListEl) {
      predListEl.addEventListener('click', function (e) {
        var btn = e.target.closest ? e.target.closest('.spatial-popover-item') : null;
        if (!btn) return;
        var idx = parseInt(btn.getAttribute('data-pred-idx') || btn.dataset.predIdx, 10);
        if (!isNaN(idx) && filteredPredicates[idx]) {
          selectedPredicate = filteredPredicates[idx];
          userTouchedType = false;
          syncTypeDropdownFromPredicate(selectedPredicate, true);
          renderPredicates();
          if (titleInput && typeof titleInput.focus === 'function') {
            try { titleInput.focus(); } catch (_) {}
          }
        }
      });
    }

    formEl.addEventListener('submit', function (e) {
      e.preventDefault();
      if (submitting) return;
      if (errorEl) errorEl.hidden = true;

      var pred = selectedPredicate || filteredPredicates[0] || FALLBACK_PREDICATES[0];
      var predLabel = (pred && (pred.label || pred.qname || pred.predicate)) || 'References';
      var rawTitle = titleInput ? (titleInput.value || '').trim() : '';

      var posX = snapToGrid(Number(worldX || 0) - 130);
      var posY = snapToGrid(Number(worldY || 0) - 44);

      if (createMode === 'draft') {
        connectDraftCounter += 1;
        var draftId = 'eph_' + Date.now().toString(36) + '_cc' + connectDraftCounter + '_' + Math.random().toString(36).slice(2, 6);
        var draftNode = {
          id: draftId,
          storage: 'ephemeral',
          nodeType: 'mindmap',
          title: rawTitle || 'New Idea',
          uri: '',
          x: posX,
          y: posY,
          markdown: '',
          parentId: null,
          collapsed: false,
          color: 'slate',
        };
        var draftEdge = {
          id: 'eph-link|' + sourceNode.id + '|' + draftId + '|' + Date.now().toString(36),
          source: sourceNode.id,
          target: draftId,
          edgeKind: 'ephemeral-link',
          label: predLabel,
        };
        if (!Array.isArray(state.nodes)) state.nodes = [];
        if (!Array.isArray(state.edges)) state.edges = [];
        state.nodes.push(draftNode);
        state.edges.push(draftEdge);
        close();
        if (typeof cb.onDraftAndEdgeCreated === 'function') {
          cb.onDraftAndEdgeCreated(draftNode, draftEdge);
        }
        return;
      }

      if (!rawTitle) {
        if (errorEl) {
          errorEl.textContent = 'Please enter a title for the new object.';
          errorEl.hidden = false;
        }
        if (titleInput && typeof titleInput.focus === 'function') {
          try { titleInput.focus(); } catch (_) {}
        }
        return;
      }

      var selectedTypeIri = typeSelect ? (typeSelect.value || '') : '';
      if (!selectedTypeIri && availableTypes.length > 0) {
        selectedTypeIri = availableTypes[0].iri;
      }
      if (!selectedTypeIri) {
        if (errorEl) {
          errorEl.textContent = 'Please select an RDF type.';
          errorEl.hidden = false;
        }
        return;
      }

      var selectedType = null;
      for (var ti = 0; ti < availableTypes.length; ti++) {
        if (availableTypes[ti].iri === selectedTypeIri) {
          selectedType = availableTypes[ti];
          break;
        }
      }

      var batch = buildConnectCreateBatch(sourceNode.id, pred.predicate, selectedTypeIri, rawTitle);
      submitting = true;
      if (submitBtn) submitBtn.disabled = true;

      executeCommand(batch, {
        undoLabel: 'Undo',
        successMessage: 'Created & connected: ' + rawTitle,
      })
        .then(function (data) {
          var mintedIri = '';
          if (data && Array.isArray(data.results) && data.results.length > 0 && data.results[0].iri) {
            mintedIri = data.results[0].iri;
          } else if (data && data.iri) {
            mintedIri = data.iri;
          }
          if (!mintedIri) {
            throw new Error('Server did not return a minted IRI');
          }
          var eventIri = extractEventIri(data);

          var newNode = {
            id: mintedIri,
            uri: mintedIri,
            title: rawTitle,
            x: posX,
            y: posY,
            markdown: '',
            collapsed: false,
            typeIri: selectedTypeIri,
          };
          if (selectedType && selectedType.label) newNode.typeLabel = selectedType.label;
          if (selectedType && selectedType.icon) newNode.typeIcon = selectedType.icon;
          if (selectedType && selectedType.color) newNode.typeColor = selectedType.color;
          if (eventIri) newNode.createdEventIri = eventIri;

          var edgeObj = {
            id: 'edge_' + sourceNode.id + '->' + mintedIri + ':' + pred.predicate,
            source: sourceNode.id,
            target: mintedIri,
            predicate: pred.predicate,
            label: predLabel,
            edgeKind: 'rdf-asserted',
          };
          if (eventIri) edgeObj.createdEventIri = eventIri;

          if (!Array.isArray(state.nodes)) state.nodes = [];
          if (!Array.isArray(state.edges)) state.edges = [];
          state.nodes.push(newNode);
          state.edges.push(edgeObj);

          if (root.SemPKM && typeof root.SemPKM.refreshNavTree === 'function') {
            try { root.SemPKM.refreshNavTree(); } catch (_) {}
          }
          if (root.SemPKM && typeof root.SemPKM.refreshRightPane === 'function') {
            try { root.SemPKM.refreshRightPane(mintedIri); } catch (_) {}
          }

          close();
          if (typeof cb.onNodeAndEdgeCreated === 'function') {
            cb.onNodeAndEdgeCreated(newNode, edgeObj, { eventIri: eventIri, response: data });
          }
        })
        .catch(function (err) {
          submitting = false;
          if (submitBtn) submitBtn.disabled = false;
          if (errorEl) {
            errorEl.textContent = (err && err.message) ? err.message : 'Failed to create & connect node.';
            errorEl.hidden = false;
          }
        });
    });

    renderTypes();
    renderPredicates();

    // Fetch SHACL-ranked predicates + installed Mental Model types in parallel
    var predUrl = '/api/canvas/suggest-predicates?source_iri=' + encodeURIComponent(sourceNode.id);
    var fetcher = getApiFetch();

    Promise.all([
      fetcher(predUrl, { silent: true })
        .then(function (r) { return r && r.ok ? r.json() : null; })
        .catch(function () { return null; }),
      fetcher('/api/canvas/smart-frame/presets', { silent: true })
        .then(function (r) { return r && r.ok ? r.json() : null; })
        .catch(function () { return null; }),
    ]).then(function (results) {
      var predData = results[0];
      var presetData = results[1];

      if (predData && Array.isArray(predData.predicates) && predData.predicates.length > 0) {
        allPredicates = predData.predicates;
        var needle = predFilterInput ? (predFilterInput.value || '').trim().toLowerCase() : '';
        filteredPredicates = allPredicates.filter(function (p) {
          if (!needle) return true;
          return String(p.label || '').toLowerCase().indexOf(needle) !== -1
            || String(p.qname || '').toLowerCase().indexOf(needle) !== -1
            || String(p.predicate || '').toLowerCase().indexOf(needle) !== -1
            || String(p.targetClassLabel || '').toLowerCase().indexOf(needle) !== -1;
        });
        if (filteredPredicates.length > 0) {
          selectedPredicate = filteredPredicates[0];
        }
      }

      if (presetData && Array.isArray(presetData.types) && presetData.types.length > 0) {
        availableTypes = presetData.types;
      }

      renderTypes();
      renderPredicates();
      positionAtPoint(popover, screenX, screenY, 356, 440);
    });

    if (titleInput && typeof titleInput.focus === 'function') {
      try { titleInput.focus(); } catch (_) {}
    }

    return popover;
  }

  var api = {
    FALLBACK_PREDICATES: FALLBACK_PREDICATES,
    buildPromoteBatch: buildPromoteBatch,
    buildConnectCreateBatch: buildConnectCreateBatch,
    demoteNodeLocally: demoteNodeLocally,
    openPredicatePicker: openPredicatePicker,
    openConnectCreatePopover: openConnectCreatePopover,
    openPromotePopover: openPromotePopover,
    openDemotePopover: openDemotePopover,
    openFacetedExpandPopover: openFacetedExpandPopover,
  };

  root.SemPKMCanvasPromote = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.promote = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
