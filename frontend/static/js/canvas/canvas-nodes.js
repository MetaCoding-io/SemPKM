/**
 * SemPKM Spatial Canvas — Incremental Node Renderer & 3D Flippable Cards
 *
 * Key engineering invariants:
 * - Incremental DOM Map<id, HTMLElement> with GPU-composited translate3d(x, y, 0)
 *   (zero full innerHTML rebuild during drag/resize!).
 * - Semantic card polish: IconService type accent bar + Lucide icon + humanized
 *   typeLabel badge; raw IRI moved to copyable pill on the 3D back face.
 * - Two-layer CSS 3D Card Flip (AGENTS.md & KI-001 safe):
 *   1. Incoming face unhidden BEFORE toggling .is-flipped
 *   2. Outgoing face gets .face-hidden (display: none) on transitionend OR 620ms
 *      safety timer (instant when prefers-reduced-motion: reduce)
 *   3. Rapid re-clicks cleanly cancel pending timers & transitionend listeners
 *      so both faces are NEVER left hidden!
 * - Back face preserves .spatial-node-properties (mounted when showProperties=true,
 *   unmounted when flipped back to front for canvas-property-flip.spec.ts:148),
 *   adds ✦ OWL badge on inferred rows, editable User Margin Annotations textarea
 *   (marginNotes), and copyable IRI pill.
 */
(function (root) {
  'use strict';

  var SVG_CHEVRON = '<svg class="spatial-icon spatial-icon-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="9 18 15 12 9 6"></polyline></svg>';
  var SVG_PLUS = '<svg class="spatial-icon spatial-icon-plus" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="12" y1="5" x2="12" y2="19"></line><line x1="5" y1="12" x2="19" y2="12"></line></svg>';
  var SVG_X = '<svg class="spatial-icon spatial-icon-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';
  var SVG_FLIP = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="17 1 21 5 17 9"></polyline><path d="M3 11V9a4 4 0 0 1 4-4h14"></path><polyline points="7 23 3 19 7 15"></polyline><path d="M21 13v2a4 4 0 0 1-4 4H3"></path></svg>';
  var SVG_COPY = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path></svg>';

  // Wiki-link regex — matches [[target]], [[target|alias]], [[target#heading|alias]]
  var WIKILINK_RE = /(?<!!)\[\[([^\]\|#]+)(?:#[^\]\|]*)?\s*(?:\|([^\]]*))?\]\]/g;

  var FLIP_SAFETY_MS = 620;

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function prefersReducedMotion() {
    return typeof window !== 'undefined'
      && typeof window.matchMedia === 'function'
      && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  }

  function renderMarkdown(state, markdownText) {
    if (!markdownText) return '';

    var wikiMap = state.wikiLinkTitleMap || {};
    var preprocessed = markdownText.replace(WIKILINK_RE, function (match, target, alias) {
      var displayText = alias || target;
      var lowerTarget = target.trim().toLowerCase();
      var resolvedIri = wikiMap[lowerTarget];
      if (resolvedIri) {
        return '[' + displayText + '](' + resolvedIri + ')';
      }
      return '[' + displayText + '](wikilink:' + encodeURIComponent(target.trim()) + ')';
    });

    if (typeof globalThis.marked !== 'undefined') {
      try {
        var rendered = globalThis.marked.parse(preprocessed);
        if (typeof DOMPurify !== 'undefined') {
          rendered = DOMPurify.sanitize(rendered, { ADD_URI_SAFE_PROTOCOLS: ['wikilink'] });
        }
        return rendered;
      } catch (_) {
        // fall through to escaped plaintext
      }
    }

    return escapeHtml(preprocessed).replace(/\n/g, '<br>');
  }

  /**
   * Build SHACL property table HTML (with ✦ OWL badge on inferred properties).
   */
  function buildPropertyTable(data) {
    var html = ['<div class="spatial-node-properties">'];
    if (data && data.type_label) {
      html.push('<div class="prop-type-header">', escapeHtml(data.type_label), '</div>');
    }
    var props = (data && data.properties) ? data.properties : [];
    for (var i = 0; i < props.length; i++) {
      var prop = props[i];
      var isInferred = prop.source === 'inferred';
      var rowClass = isInferred ? ' prop-inferred' : '';
      html.push('<div class="prop-row', rowClass, '">');
      html.push('<span class="prop-label">', escapeHtml(prop.name || ''));
      if (isInferred) {
        html.push(' <span class="prop-owl-badge" title="OWL 2 RL Inferred">✦ OWL</span>');
      }
      html.push('</span>');
      html.push('<span class="prop-value">');
      var vals = prop.values || (prop.value != null ? [prop.value] : []);
      for (var j = 0; j < vals.length; j++) {
        var v = vals[j];
        var display = '';
        if (typeof v === 'object' && v !== null) {
          display = v.ref_label || v.value || String(v);
        } else if (typeof v === 'boolean') {
          display = v ? '✓' : '✗';
        } else {
          display = String(v);
        }
        if (prop.datatype === 'tag' || (display.length > 0 && display.charAt(0) === '#') || vals.length > 1) {
          html.push('<span class="prop-pill">', escapeHtml(display), '</span>');
        } else {
          html.push(escapeHtml(display));
        }
      }
      if (vals.length === 0) {
        html.push('<span class="prop-empty">—</span>');
      }
      html.push('</span></div>');
    }
    if (props.length === 0) {
      html.push('<div class="prop-row"><span class="prop-label prop-label-empty">No properties</span></div>');
    }
    html.push('</div>');
    return html.join('');
  }

  /**
   * Cancel any in-flight 3D flip cleanup timer & transitionend listener for a node.
   */
  function cancelFlipPending(state, nodeId) {
    if (!state.flipTimers) return;
    var pending = state.flipTimers.get(nodeId);
    if (!pending) return;
    if (pending.timerId) clearTimeout(pending.timerId);
    if (pending.inner && pending.handler) {
      pending.inner.removeEventListener('transitionend', pending.handler);
    }
    state.flipTimers.delete(nodeId);
  }

  /**
   * Apply two-layer CSS 3D flip sequencing (AGENTS.md & KI-001 safe).
   * - If `animate === false` or `prefers-reduced-motion: reduce`, switches immediately.
   * - Rapid re-clicks cancel previous pending timers/listeners before unhiding
   *   the incoming face, guaranteeing both faces are NEVER hidden simultaneously.
   */
  function applyCardFlipState(state, nodeEl, nodeId, toBack, animate) {
    var inner = nodeEl.querySelector('.card-flip-inner');
    var frontFace = nodeEl.querySelector('.card-face-front');
    var backFace = nodeEl.querySelector('.card-face-back');
    var flipBtn = nodeEl.querySelector('.spatial-node-flip');
    if (!inner || !frontFace || !backFace) return;

    cancelFlipPending(state, nodeId);

    var currentlyFlipped = inner.classList.contains('is-flipped');
    if (flipBtn) flipBtn.classList.toggle('is-flipped', !!toBack);
    nodeEl.classList.toggle('is-flipped', !!toBack);

    var incomingFace = toBack ? backFace : frontFace;
    var outgoingFace = toBack ? frontFace : backFace;

    // Layer 1: Ensure incoming face is visible BEFORE starting rotation
    incomingFace.style.display = '';
    incomingFace.classList.remove('face-hidden');

    if (!animate || prefersReducedMotion() || currentlyFlipped === !!toBack) {
      inner.classList.toggle('is-flipped', !!toBack);
      outgoingFace.classList.add('face-hidden');
      return;
    }

    // Trigger CSS 3D rotation
    inner.classList.toggle('is-flipped', !!toBack);

    var settled = false;
    function finishFlip() {
      if (settled) return;
      settled = true;
      cancelFlipPending(state, nodeId);
      // Verify direction wasn't reversed while waiting
      var stillTarget = inner.classList.contains('is-flipped') === !!toBack;
      if (stillTarget) {
        outgoingFace.classList.add('face-hidden');
      }
    }

    var onTransitionEnd = function (e) {
      if (e && e.target !== inner) return;
      if (e && e.propertyName && e.propertyName !== 'transform') return;
      finishFlip();
    };

    inner.addEventListener('transitionend', onTransitionEnd);
    var timerId = setTimeout(finishFlip, FLIP_SAFETY_MS);
    state.flipTimers.set(nodeId, {
      timerId: timerId,
      inner: inner,
      handler: onTransitionEnd,
    });
  }

  /**
   * Create a brand-new DOM <article class="spatial-node"> for a regular RDF node.
   */
  function createNodeElement(state, node) {
    var article = document.createElement('article');
    article.className = 'spatial-node';
    article.dataset.nodeId = node.id;

    article.innerHTML = [
      '<header class="spatial-node-header">',
        '<button class="spatial-node-chevron" type="button" title="Toggle body">', SVG_CHEVRON, '</button>',
        '<span class="spatial-node-type-icon" style="display:none"></span>',
        '<span class="spatial-node-title" role="button" tabindex="0"></span>',
        '<button class="spatial-node-expand" type="button" title="Expand neighbors">', SVG_PLUS, '</button>',
        '<button class="spatial-node-flip" type="button" title="Flip card (F)">', SVG_FLIP, '</button>',
        '<button class="spatial-node-delete" type="button" title="Remove from canvas">', SVG_X, '</button>',
      '</header>',
      '<div class="card-flip-inner">',
        '<div class="card-face card-face-front">',
          '<div class="spatial-node-meta-row" style="display:none">',
            '<span class="spatial-node-type-badge"></span>',
          '</div>',
          '<div class="spatial-node-markdown"></div>',
        '</div>',
        '<div class="card-face card-face-back face-hidden">',
          '<div class="spatial-node-properties-slot"></div>',
          '<div class="spatial-node-margin-notes">',
            '<label class="margin-notes-label">Margin Notes</label>',
            '<textarea class="spatial-node-margin-input" rows="3" placeholder="Add personal notes for this card…"></textarea>',
          '</div>',
          '<div class="spatial-node-iri-row">',
            '<button type="button" class="spatial-node-iri-pill" title="Copy IRI">',
              SVG_COPY,
              '<span class="spatial-node-iri-text"></span>',
            '</button>',
          '</div>',
        '</div>',
      '</div>',
      '<div class="spatial-node-resize-handle"></div>',
      '<div class="spatial-node-resize-handle-right"></div>',
      '<div class="spatial-node-resize-handle-bottom"></div>',
    ].join('');

    return article;
  }

  /**
   * Update a single node DOM element in place without destroying sibling cards
   * or breaking focus / active CSS transitions.
   */
  function updateNodeElement(state, article, node, options) {
    var opts = options || {};
    var isExpanded = !!(state.expandProvenance && state.expandProvenance[node.id]);
    var isOpen = !node.collapsed;
    var isSelected = state.selectedNodeId === node.id;

    // GPU-composited position (zero layout thrash)
    article.style.transform = 'translate3d(' + node.x + 'px, ' + node.y + 'px, 0)';
    if (node.width !== undefined) {
      article.style.width = node.width + 'px';
    } else {
      article.style.width = '';
    }
    if (node.height !== undefined) {
      article.style.height = node.height + 'px';
    } else {
      article.style.height = '';
    }

    // Type accent color custom property
    if (node.typeColor) {
      article.style.setProperty('--node-type-color', node.typeColor);
      article.classList.add('has-type-accent');
    } else {
      article.style.removeProperty('--node-type-color');
      article.classList.remove('has-type-accent');
    }

    article.classList.toggle('is-collapsed', !!node.collapsed);
    article.classList.toggle('is-expanded', isExpanded);
    article.classList.toggle('spatial-node-selected', isSelected);

    var chevronBtn = article.querySelector('.spatial-node-chevron');
    if (chevronBtn) chevronBtn.classList.toggle('is-open', isOpen);

    // Title & tooltip (raw IRI tucked cleanly in tooltip, not cluttering front!)
    var titleEl = article.querySelector('.spatial-node-title');
    if (titleEl) {
      if (titleEl.textContent !== node.title) {
        titleEl.textContent = node.title;
      }
      var titleTip = node.uri ? (node.title + ' — Click to open (' + node.uri + ')') : node.title;
      if (titleEl.getAttribute('title') !== titleTip) {
        titleEl.setAttribute('title', titleTip);
      }
    }

    // Type icon & humanized typeLabel badge
    var iconWrap = article.querySelector('.spatial-node-type-icon');
    if (iconWrap) {
      var prevIcon = iconWrap.getAttribute('data-icon-name') || '';
      if (node.typeIcon) {
        iconWrap.style.display = '';
        if (prevIcon !== node.typeIcon) {
          iconWrap.setAttribute('data-icon-name', node.typeIcon);
          iconWrap.innerHTML = '<i data-lucide="' + escapeHtml(node.typeIcon) + '"></i>';
          if (typeof window !== 'undefined' && window.lucide && typeof window.lucide.createIcons === 'function') {
            try { window.lucide.createIcons({ nodes: [iconWrap] }); } catch (_) {}
          }
        }
      } else {
        iconWrap.style.display = 'none';
        if (prevIcon) {
          iconWrap.removeAttribute('data-icon-name');
          iconWrap.innerHTML = '';
        }
      }
    }

    var metaRow = article.querySelector('.spatial-node-meta-row');
    var typeBadge = article.querySelector('.spatial-node-type-badge');
    if (metaRow && typeBadge) {
      if (node.typeLabel) {
        metaRow.style.display = '';
        if (typeBadge.textContent !== node.typeLabel) {
          typeBadge.textContent = node.typeLabel;
        }
      } else {
        metaRow.style.display = 'none';
      }
    }

    // Markdown body (re-render only if markdown or wikilink map changed)
    var mdEl = article.querySelector('.spatial-node-markdown');
    if (mdEl) {
      var mdSig = (node.markdown || '') + '||' + (state._wikiMapVersion || 0);
      if (article._renderedMdSig !== mdSig) {
        mdEl.innerHTML = renderMarkdown(state, node.markdown || '');
        article._renderedMdSig = mdSig;
      }
    }

    // Back face: properties slot (mounted ONLY when showProperties is true so
    // canvas-property-flip.spec.ts:148 sees !querySelector('.spatial-node-properties') when unflipped!)
    var propSlot = article.querySelector('.spatial-node-properties-slot');
    if (propSlot) {
      if (node.showProperties) {
        var propData = state.propertyCache[node.id];
        if (propData) {
          var propSig = JSON.stringify(propData);
          if (article._renderedPropSig !== propSig) {
            propSlot.innerHTML = buildPropertyTable(propData);
            article._renderedPropSig = propSig;
          }
        } else if (!propSlot.querySelector('.spatial-node-properties-loading')) {
          propSlot.innerHTML = '<div class="spatial-node-properties-loading">Loading properties…</div>';
          article._renderedPropSig = '__loading__';
        }
      } else if (propSlot.innerHTML !== '') {
        propSlot.innerHTML = '';
        article._renderedPropSig = '';
      }
    }

    // Back face: editable Margin Notes (don't overwrite while user is typing inside it)
    var notesInput = article.querySelector('.spatial-node-margin-input');
    if (notesInput && document.activeElement !== notesInput) {
      var expectedNotes = node.marginNotes || '';
      if (notesInput.value !== expectedNotes) {
        notesInput.value = expectedNotes;
      }
    }

    // Back face: copyable IRI pill
    var iriText = article.querySelector('.spatial-node-iri-text');
    var iriPill = article.querySelector('.spatial-node-iri-pill');
    if (iriText && iriPill) {
      var iriVal = node.uri || node.id || '';
      if (iriText.textContent !== iriVal) {
        iriText.textContent = iriVal;
        iriPill.setAttribute('data-iri', iriVal);
      }
    }

    // Apply 3D flip face state
    applyCardFlipState(state, article, node.id, !!node.showProperties, !!opts.animateFlip);
  }

  /**
   * Fast-path position update during pointer drag (60fps, zero DOM rebuild!).
   */
  function updateNodePositionFast(state, nodeId, x, y) {
    var el = (state.nodeElements && state.nodeElements.get(nodeId))
      || (state.embedElements && state.embedElements.get(nodeId));
    if (el) {
      el.style.transform = 'translate3d(' + x + 'px, ' + y + 'px, 0)';
    }
  }

  /**
   * Fast-path size update during resize handle drag.
   */
  function updateNodeSizeFast(state, nodeId, width, height) {
    var el = (state.nodeElements && state.nodeElements.get(nodeId))
      || (state.embedElements && state.embedElements.get(nodeId));
    if (!el) return;
    if (width !== undefined) el.style.width = width + 'px';
    if (height !== undefined) el.style.height = height + 'px';
  }

  /**
   * Incremental DOM reconciliation for all nodes (regular + embeds) + edges.
   */
  function renderAll(state, deps, options) {
    if (!state.layer) return;

    // Rebuild wiki-link title map and bump version only if titles changed
    var nextWikiMap = {};
    var keys = [];
    for (var ti = 0; ti < state.nodes.length; ti++) {
      var tn = state.nodes[ti];
      if (tn.title) {
        var lower = tn.title.toLowerCase();
        nextWikiMap[lower] = tn.id;
        keys.push(lower + '=' + tn.id);
      }
    }
    var wikiSig = keys.sort().join('|');
    if (state._wikiMapSig !== wikiSig) {
      state._wikiMapSig = wikiSig;
      state._wikiMapVersion = (state._wikiMapVersion || 0) + 1;
    }
    state.wikiLinkTitleMap = nextWikiMap;

    // Track active regular node IDs for orphan pruning
    var activeRegularIds = {};
    for (var i = 0; i < state.nodes.length; i++) {
      var node = state.nodes[i];
      if (node.nodeType === 'embed') continue;
      activeRegularIds[node.id] = true;

      var existingEl = state.nodeElements.get(node.id);
      var isNew = false;
      if (!existingEl || existingEl.parentNode !== state.layer) {
        existingEl = createNodeElement(state, node);
        state.nodeElements.set(node.id, existingEl);
        state.layer.appendChild(existingEl);
        isNew = true;
      }
      var animateThis = !isNew && options && options.animateFlipNodeId === node.id;
      updateNodeElement(state, existingEl, node, { animateFlip: animateThis });
    }

    // Remove orphaned regular node DOM elements
    state.nodeElements.forEach(function (el, id) {
      if (!activeRegularIds[id]) {
        cancelFlipPending(state, id);
        if (el.parentNode) el.parentNode.removeChild(el);
        state.nodeElements.delete(id);
      }
    });

    // Reconcile persistent embed layer
    if (deps.embeds && typeof deps.embeds.syncEmbedLayer === 'function') {
      deps.embeds.syncEmbedLayer(state);
    }

    // Render infinite SVG edges + ghost nodes
    if (deps.edges && typeof deps.edges.renderEdges === 'function') {
      deps.edges.renderEdges(state, deps);
    }

    // Toggle empty-canvas hint visibility (scoped to this instance's hostEl!)
    var host = state.hostEl || document;
    var hint = host.querySelector('[data-role="canvas-hint"]') || host.querySelector('.spatial-canvas-hint');
    if (hint) {
      hint.style.display = state.nodes.length > 0 ? 'none' : '';
    }
  }

  var api = {
    WIKILINK_RE: WIKILINK_RE,
    FLIP_SAFETY_MS: FLIP_SAFETY_MS,
    SVG_X: SVG_X,
    escapeHtml: escapeHtml,
    renderMarkdown: renderMarkdown,
    buildPropertyTable: buildPropertyTable,
    cancelFlipPending: cancelFlipPending,
    applyCardFlipState: applyCardFlipState,
    createNodeElement: createNodeElement,
    updateNodeElement: updateNodeElement,
    updateNodePositionFast: updateNodePositionFast,
    updateNodeSizeFast: updateNodeSizeFast,
    renderAll: renderAll,
  };

  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.nodes = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
