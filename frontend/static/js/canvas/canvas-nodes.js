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
  var SVG_FACETS = '<svg class="spatial-icon spatial-icon-facets" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="9"></circle><line x1="12" y1="8" x2="12" y2="16"></line><line x1="8" y1="12" x2="16" y2="12"></line></svg>';
  var SVG_X = '<svg class="spatial-icon spatial-icon-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';
  var SVG_FLIP = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="17 1 21 5 17 9"></polyline><path d="M3 11V9a4 4 0 0 1 4-4h14"></path><polyline points="7 23 3 19 7 15"></polyline><path d="M21 13v2a4 4 0 0 1-4 4H3"></path></svg>';
  var SVG_PENCIL = '<svg class="spatial-icon spatial-icon-edit" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 3a2.828 2.828 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z"></path></svg>';
  var SVG_COPY = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="9" y="9" width="13" height="13" rx="2" ry="2"></rect><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"></path></svg>';
  var SVG_SPARKLES = '<svg class="spatial-icon spatial-icon-convo" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 3l1.9 5.8a2 2 0 0 0 1.3 1.3L21 12l-5.8 1.9a2 2 0 0 0-1.3 1.3L12 21l-1.9-5.8a2 2 0 0 0-1.3-1.3L3 12l5.8-1.9a2 2 0 0 0 1.3-1.3L12 3z"></path></svg>';
  var SVG_PORTAL = '<svg class="spatial-icon spatial-icon-portal" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="3 6 9 3 15 6 21 3 21 18 15 21 9 18 3 21"></polygon><line x1="9" y1="3" x2="9" y2="18"></line><line x1="15" y1="6" x2="15" y2="21"></line></svg>';
  var SVG_BLOCKS = '<svg class="spatial-icon spatial-icon-htmx" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="3" y="3" width="7" height="7" rx="1"></rect><rect x="14" y="3" width="7" height="7" rx="1"></rect><rect x="14" y="14" width="7" height="7" rx="1"></rect><rect x="3" y="14" width="7" height="7" rx="1"></rect></svg>';
  var SVG_REFRESH = '<svg class="spatial-icon spatial-icon-refresh" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="23 4 23 10 17 10"></polyline><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"></path></svg>';

  var FALLBACK_COLOR_MAP = {
    '1': 'var(--canvas-color-1)',
    '2': 'var(--canvas-color-2)',
    '3': 'var(--canvas-color-3)',
    '4': 'var(--canvas-color-4)',
    '5': 'var(--canvas-color-5)',
    '6': 'var(--canvas-color-6)',
    red: 'var(--canvas-color-1)',
    rose: 'var(--canvas-color-1)',
    crimson: 'var(--canvas-color-1)',
    orange: 'var(--canvas-color-2)',
    amber: 'var(--canvas-color-3)',
    yellow: 'var(--canvas-color-3)',
    gold: 'var(--canvas-color-3)',
    green: 'var(--canvas-color-4)',
    emerald: 'var(--canvas-color-4)',
    teal: 'var(--canvas-color-5)',
    cyan: 'var(--canvas-color-5)',
    aqua: 'var(--canvas-color-5)',
    blue: 'var(--canvas-color-blue)',
    sky: 'var(--canvas-color-blue)',
    violet: 'var(--canvas-color-6)',
    purple: 'var(--canvas-color-6)',
    indigo: 'var(--canvas-color-6)',
    magenta: 'var(--canvas-color-6)',
  };

  function resolveNodeColorCss(rawColor, deps) {
    var stateMod = (deps && deps.state)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.state)
      || null;
    if (stateMod && typeof stateMod.resolveCanvasColorCss === 'function') {
      return stateMod.resolveCanvasColorCss(rawColor);
    }
    if (!rawColor || typeof rawColor !== 'string') return '';
    var trimmed = rawColor.trim();
    if (!trimmed) return '';
    if (/^#(?:[0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.test(trimmed)) return trimmed;
    var lower = trimmed.toLowerCase();
    if (lower === 'slate' || lower === 'gray' || lower === 'grey' || lower === 'neutral') return '';
    return FALLBACK_COLOR_MAP[lower] || '';
  }

  function applyNodeColorStyling(article, node, deps) {
    if (!article || !node) return;
    var rawColor = node.color ? String(node.color).trim() : '';
    if (rawColor) {
      if (article.dataset) article.dataset.nodeColor = rawColor;
      else if (article.setAttribute) article.setAttribute('data-node-color', rawColor);
    } else {
      if (article.dataset) delete article.dataset.nodeColor;
      if (article.removeAttribute) article.removeAttribute('data-node-color');
    }

    var resolved = resolveNodeColorCss(rawColor, deps);
    if (resolved) {
      if (article.style && typeof article.style.setProperty === 'function') {
        article.style.setProperty('--node-color', resolved);
      }
      if (article.classList) article.classList.add('has-node-color');
    } else {
      if (article.style && typeof article.style.removeProperty === 'function') {
        article.style.removeProperty('--node-color');
      }
      if (article.classList) article.classList.remove('has-node-color');
    }
  }

  function applyCraftNodeState(article, node) {
    if (!article || !node) return;
    if (article.style) {
      if (typeof node.zIndex === 'number' && isFinite(node.zIndex) && node.zIndex !== 0) {
        article.style.zIndex = String(Math.round(node.zIndex));
      } else {
        article.style.zIndex = '';
      }
    }
    if (article.classList) {
      article.classList.toggle('is-locked', !!node.locked);
      article.classList.toggle('is-grouped', !!node.groupId);
    }
    if (article.setAttribute && article.removeAttribute) {
      if (node.locked) article.setAttribute('data-locked', 'true');
      else article.removeAttribute('data-locked');
      if (node.groupId) article.setAttribute('data-group-id', String(node.groupId));
      else article.removeAttribute('data-group-id');
    }
    var header = article.querySelector ? article.querySelector('.spatial-node-header') : null;
    if (header) {
      var lockBadge = header.querySelector('.spatial-node-lock-badge');
      if (node.locked) {
        if (!lockBadge) {
          lockBadge = document.createElement('span');
          lockBadge.className = 'spatial-node-lock-badge';
          lockBadge.setAttribute('title', 'Locked');
          lockBadge.textContent = '\ud83d\udd12';
          var titleEl = header.querySelector('.spatial-node-title');
          if (titleEl && titleEl.nextSibling) {
            header.insertBefore(lockBadge, titleEl.nextSibling);
          } else {
            header.appendChild(lockBadge);
          }
        }
      } else if (lockBadge && lockBadge.parentNode) {
        lockBadge.parentNode.removeChild(lockBadge);
      }
    }
  }

  function getVocabMod() {
    return (root && root.SemPKMCanvasVocab)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.vocab)
      || null;
  }

  function getLensMod() {
    return (root && root.SemPKMCanvasLens)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.lens)
      || null;
  }

  function getFormalizeMod() {
    return (root && root.SemPKMCanvasFormalize)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.formalize)
      || null;
  }

  function applyLensNodeVisuals(state, article, node) {
    if (!article || !node) return;
    var lensStyles = (state && state._lensNodeStyles && state._lensNodeStyles[node.id]) || null;

    if (lensStyles && lensStyles.fill) {
      article.style.setProperty('--lens-fill', String(lensStyles.fill));
      article.classList.add('has-lens-fill');
    } else {
      article.style.removeProperty('--lens-fill');
      article.classList.remove('has-lens-fill');
    }

    if (lensStyles && lensStyles.border) {
      article.style.setProperty('--lens-border', String(lensStyles.border));
      article.classList.add('has-lens-border');
    } else {
      article.style.removeProperty('--lens-border');
      article.classList.remove('has-lens-border');
    }

    if (lensStyles && typeof lensStyles.opacity === 'number' && isFinite(lensStyles.opacity)) {
      article.style.opacity = String(lensStyles.opacity);
    } else {
      article.style.opacity = '';
    }

    if (lensStyles && lensStyles.shape) {
      article.setAttribute('data-lens-shape', String(lensStyles.shape));
    } else {
      article.removeAttribute('data-lens-shape');
    }

    // Lens status badge: place in dedicated .spatial-node-meta-row so it never crushes the card title
    var metaRow = article.querySelector ? article.querySelector('.spatial-node-meta-row') : null;
    var header = article.querySelector ? article.querySelector('.spatial-node-header') : null;
    var badgeHost = metaRow || header;
    if (badgeHost) {
      // Remove any stale badge from header if metaRow exists
      if (metaRow && header) {
        var staleHeaderBadge = header.querySelector('.spatial-lens-badge');
        if (staleHeaderBadge && staleHeaderBadge.parentNode) {
          staleHeaderBadge.parentNode.removeChild(staleHeaderBadge);
        }
      }
      var badgeEl = badgeHost.querySelector('.spatial-lens-badge');
      var badges = (lensStyles && Array.isArray(lensStyles.badges) && lensStyles.badges.length > 0)
        ? lensStyles.badges
        : (lensStyles && lensStyles.badge ? [lensStyles.badge] : []);
      if (badges.length > 0) {
        if (!badgeEl) {
          badgeEl = document.createElement('span');
          badgeEl.className = 'spatial-lens-badge';
          if (badgeHost === header) {
            var delBtn = header.querySelector('.spatial-node-delete');
            if (delBtn && delBtn.parentNode === header) {
              header.insertBefore(badgeEl, delBtn);
            } else {
              header.appendChild(badgeEl);
            }
          } else {
            var promoteEl = metaRow.querySelector('.spatial-node-promote');
            if (promoteEl && promoteEl.parentNode === metaRow) {
              metaRow.insertBefore(badgeEl, promoteEl);
            } else {
              metaRow.appendChild(badgeEl);
            }
          }
        }
        badgeEl.textContent = badges.join(' · ');
        if (lensStyles.border) {
          badgeEl.style.borderColor = String(lensStyles.border);
          badgeEl.style.color = String(lensStyles.border);
        } else {
          badgeEl.style.borderColor = '';
          badgeEl.style.color = '';
        }
        if (metaRow) metaRow.style.display = '';
      } else if (badgeEl && badgeEl.parentNode) {
        badgeEl.parentNode.removeChild(badgeEl);
      }
    }
    if (header) {

      var iconEl = header.querySelector('.spatial-lens-icon');
      if (lensStyles && lensStyles.icon) {
        if (!iconEl) {
          iconEl = document.createElement('span');
          iconEl.className = 'spatial-lens-icon';
          var titleEl = header.querySelector('.spatial-node-title');
          if (titleEl && titleEl.parentNode === header) {
            header.insertBefore(iconEl, titleEl);
          } else {
            header.appendChild(iconEl);
          }
        }
        var iconName = String(lensStyles.icon);
        if (iconEl.getAttribute('data-lens-icon') !== iconName) {
          iconEl.setAttribute('data-lens-icon', iconName);
          iconEl.innerHTML = '<i data-lucide="' + escapeHtml(iconName) + '"></i>';
          if (typeof window !== 'undefined' && window.lucide && typeof window.lucide.createIcons === 'function') {
            try { window.lucide.createIcons({ root: iconEl }); } catch (_) {}
          }
        }
      } else if (iconEl && iconEl.parentNode) {
        iconEl.parentNode.removeChild(iconEl);
      }
    }

    // Live frame parking strip & ghost-out affordances
    var isParked = !!node.parkedInFrameId;
    var isGhosted = Array.isArray(node.ghostedInFrames) && node.ghostedInFrames.length > 0;
    article.classList.toggle('is-parked-card', isParked);
    article.classList.toggle('is-frame-ghosted', isGhosted);
    if (isParked) article.setAttribute('data-parked-frame-id', String(node.parkedInFrameId));
    else article.removeAttribute('data-parked-frame-id');

    var frontFace = article.querySelector ? article.querySelector('.card-face-front') : null;
    if (frontFace) {
      var ghostBar = frontFace.querySelector('.spatial-ghost-affordance');
      if (isGhosted) {
        if (!ghostBar) {
          ghostBar = document.createElement('div');
          ghostBar.className = 'spatial-ghost-affordance';
          ghostBar.innerHTML = [
            '<span class="spatial-ghost-text">No longer matches frame query</span>',
            '<div class="spatial-ghost-actions">',
              '<button type="button" class="spatial-ghost-btn" data-action="keep-ghosted-card" data-node-id="', escapeHtml(node.id), '">Keep</button>',
              '<button type="button" class="spatial-ghost-btn spatial-ghost-btn--dismiss" data-action="dismiss-ghosted-card" data-node-id="', escapeHtml(node.id), '">Dismiss</button>',
            '</div>',
          ].join('');
          frontFace.insertBefore(ghostBar, frontFace.firstChild);
        }
      } else if (ghostBar && ghostBar.parentNode) {
        ghostBar.parentNode.removeChild(ghostBar);
      }

      var parkedBar = frontFace.querySelector('.spatial-parked-pill');
      if (isParked && !isGhosted) {
        if (!parkedBar) {
          parkedBar = document.createElement('div');
          parkedBar.className = 'spatial-parked-pill';
          parkedBar.innerHTML = '<span>New match (Parking Strip)</span><button type="button" class="spatial-parked-place-btn" data-action="unpark-card" data-node-id="' + escapeHtml(node.id) + '">Place</button>';
          frontFace.insertBefore(parkedBar, frontFace.firstChild);
        }
      } else if (parkedBar && parkedBar.parentNode) {
        parkedBar.parentNode.removeChild(parkedBar);
      }
    }

    var formalizeMod = getFormalizeMod();
    if (formalizeMod && typeof formalizeMod.applyFormalizeNodeVisuals === 'function') {
      formalizeMod.applyFormalizeNodeVisuals(state, article, node);
    }
    var srcAiMod = (root && root.SemPKMCanvasSourcesAi)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.sourcesAi)
      || null;
    if (srcAiMod && typeof srcAiMod.applySourcesAiNodeVisuals === 'function') {
      srcAiMod.applySourcesAiNodeVisuals(state, article, node);
    }
  }

  function isSafeHrefUrl(url) {
    if (!url || typeof url !== 'string') return false;
    var trimmed = url.trim();
    return /^https?:\/\//i.test(trimmed) || /^\/(?!\/)/.test(trimmed);
  }

  function isSafeMediaUrl(url) {
    if (!url || typeof url !== 'string') return false;
    var trimmed = url.trim();
    return /^https?:\/\//i.test(trimmed)
      || /^\/(?!\/)/.test(trimmed)
      || /^data:image\/(?:png|jpeg|jpg|gif|webp|avif|svg\+xml);base64,/i.test(trimmed);
  }

  function renderRichNodeMediaHtml(state, node) {
    var mediaParts = [];
    var vocabMod = getVocabMod();
    var attachmentHref = node.attachmentId
      ? ('/api/canvas/attachments/' + encodeURIComponent(String(node.attachmentId)))
      : '';

    if (node.nodeType === 'image' || ((node.imageSrc || (node.mimeType && String(node.mimeType).indexOf('image/') === 0)) && !node.uri)) {
      var imgSrc = String(node.imageSrc || attachmentHref || node.file || '').trim();
      if (isSafeMediaUrl(imgSrc)) {
        mediaParts.push(
          '<div class="spatial-node-image-wrap"><img class="spatial-node-image" src="',
          escapeHtml(imgSrc),
          '" alt="',
          escapeHtml(node.title || 'Image'),
          '" loading="lazy"></div>'
        );
      } else if (imgSrc) {
        mediaParts.push('<div class="spatial-node-file-pill">', escapeHtml(imgSrc), '</div>');
      }
    } else if (node.nodeType === 'file' && (node.file || node.attachmentId || node.url)) {
      var rawFileLabel = (node.attachmentId && node.title)
        ? String(node.title)
        : String(node.file || node.title || 'Attachment');
      var label = rawFileLabel + (node.subpath ? String(node.subpath) : '');
      var mime = node.mimeType ? String(node.mimeType) : '';
      var isPdf = mime === 'application/pdf' || /\.pdf$/i.test(label);
      var sizeLabel = (vocabMod && typeof vocabMod.formatBytes === 'function' && node.fileSize)
        ? vocabMod.formatBytes(node.fileSize)
        : '';
      var metaBits = [];
      if (mime) metaBits.push(mime);
      if (sizeLabel) metaBits.push(sizeLabel);
      var openUrl = '';
      if (attachmentHref && isSafeHrefUrl(attachmentHref)) openUrl = attachmentHref;
      else if (node.url && isSafeHrefUrl(node.url)) openUrl = String(node.url).trim();
      mediaParts.push('<div class="spatial-node-file-card">');
      mediaParts.push('<div class="spatial-node-file-head">');
      mediaParts.push('<span class="spatial-node-file-icon" aria-hidden="true">', isPdf ? 'PDF' : 'FILE', '</span>');
      mediaParts.push('<span class="spatial-node-file-name">', escapeHtml(label), '</span>');
      mediaParts.push('</div>');
      if (metaBits.length > 0 || openUrl) {
        mediaParts.push('<div class="spatial-node-file-meta">');
        if (metaBits.length > 0) {
          mediaParts.push('<span class="spatial-node-file-pill">', escapeHtml(metaBits.join(' · ')), '</span>');
        }
        if (openUrl) {
          mediaParts.push(
            '<a class="spatial-node-file-open" href="',
            escapeHtml(openUrl),
            '" target="_blank" rel="noopener noreferrer">Open</a>'
          );
        }
        mediaParts.push('</div>');
      }
      mediaParts.push('</div>');
    } else if (node.nodeType === 'link' && node.url) {
      var safeLink = String(node.url).trim();
      var host = (vocabMod && typeof vocabMod.deriveHostname === 'function')
        ? vocabMod.deriveHostname(safeLink)
        : '';
      if (isSafeHrefUrl(safeLink)) {
        mediaParts.push('<div class="spatial-node-link-card">');
        if (host) {
          mediaParts.push('<span class="spatial-node-link-host">', escapeHtml(host), '</span>');
        }
        mediaParts.push(
          '<div class="spatial-node-link-pill"><a href="',
          escapeHtml(safeLink),
          '" target="_blank" rel="noopener noreferrer">',
          escapeHtml(safeLink),
          '</a></div></div>'
        );
      } else {
        mediaParts.push('<div class="spatial-node-file-pill">', escapeHtml(safeLink), '</div>');
      }
    }
    var mdHtml = renderMarkdown(state, node.markdown || '');
    if (node.nodeType === 'link' && node.url && mediaParts.length > 0 && mdHtml && mdHtml.indexOf(node.url) !== -1) {
      return mediaParts.join('');
    }
    return mediaParts.join('') + mdHtml;
  }

  function getConvoMod() {
    return (root && root.SemPKMCanvasConvo)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.convo)
      || null;
  }

  function getInteropMod() {
    return (root && root.SemPKMCanvasInterop)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.interop)
      || null;
  }

  function getEmbedsMod(deps) {
    return (root && root.SemPKMCanvasEmbeds)
      || (deps && deps.embeds)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.embeds)
      || null;
  }

  function getNodeRenderKind(node) {
    if (!node) return 'standard';
    if (node.nodeType === 'ai-convo') return 'ai-convo';
    if (node.nodeType === 'portal') return 'portal';
    if (node.nodeType === 'htmx-embed') return 'htmx-embed';
    if (node.nodeType === 'shape') return 'shape';
    if (node.nodeType === 'text') return 'text';
    return 'standard';
  }

  function getMindmapMod() {
    return (root && root.SemPKMCanvasMindmap)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.mindmap)
      || null;
  }

  function getHiddenNodeIdsSafe(state) {
    var hidden = new Set();
    var mmMod = getMindmapMod();
    if (mmMod && typeof mmMod.getHiddenNodeIds === 'function') {
      try {
        var set = mmMod.getHiddenNodeIds(state);
        if (set && typeof set.forEach === 'function') {
          set.forEach(function (id) { hidden.add(id); });
        }
      } catch (_) {}
    } else {
      var nodes = state.nodes || [];
      var byId = Object.create(null);
      for (var i = 0; i < nodes.length; i++) byId[nodes[i].id] = nodes[i];
      for (var j = 0; j < nodes.length; j++) {
        var cur = nodes[j];
        var seen = Object.create(null);
        var pid = cur.parentId;
        while (pid && !seen[pid]) {
          seen[pid] = true;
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
        var fSet = framesMod.getCollapsedFrameHiddenNodeIds(state);
        if (fSet && typeof fSet.forEach === 'function') {
          fSet.forEach(function (id) { hidden.add(id); });
        }
      } catch (_) {}
    }
    return hidden;
  }

  function getDescendantCountSafe(state, nodeId) {
    var mmMod = getMindmapMod();
    if (mmMod && typeof mmMod.getDescendantCount === 'function') {
      try {
        return Number(mmMod.getDescendantCount(state, nodeId)) || 0;
      } catch (_) {}
    }
    var nodes = state.nodes || [];
    var queue = [nodeId];
    var visited = Object.create(null);
    visited[nodeId] = true;
    var count = 0;
    while (queue.length > 0) {
      var curId = queue.shift();
      for (var i = 0; i < nodes.length; i++) {
        var cand = nodes[i];
        if (cand.parentId === curId && !visited[cand.id]) {
          visited[cand.id] = true;
          count++;
          queue.push(cand.id);
        }
      }
    }
    return count;
  }

  // Wiki-link regex — matches [[target]], [[target|alias]], [[target#heading|alias]], [[iri|Title]]
  var WIKILINK_RE = /(?<!!)\[\[([^\]\|#]+)(?:#[^\]\|]*)?\s*(?:\|([^\]]*))?\]\]/g;

  var FLIP_SAFETY_MS = 620;

  function looksLikeIri(value) {
    if (!value || typeof value !== 'string') return false;
    return value.indexOf('http://') === 0 || value.indexOf('https://') === 0 || value.indexOf('urn:') === 0;
  }

  /**
   * Inspect the current line before cursorPos for an unclosed `[[query` token.
   * Ignores image embeds (`![[`) and already-closed `[[...]]` spans.
   */
  function findWikilinkContext(docText, cursorPos) {
    if (typeof docText !== 'string' || typeof cursorPos !== 'number' || cursorPos < 2) {
      return null;
    }
    var lineStart = docText.lastIndexOf('\n', cursorPos - 1) + 1;
    var beforeCursor = docText.slice(lineStart, cursorPos);
    var openIdx = beforeCursor.lastIndexOf('[[');
    if (openIdx === -1) return null;

    // Exclude image embeds `![[`
    if (openIdx > 0 && beforeCursor.charAt(openIdx - 1) === '!') return null;

    var afterOpen = beforeCursor.slice(openIdx + 2);
    if (afterOpen.indexOf(']]') !== -1 || afterOpen.indexOf('[') !== -1 || afterOpen.indexOf(']') !== -1) {
      return null;
    }

    return {
      from: lineStart + openIdx,
      queryFrom: lineStart + openIdx + 2,
      to: cursorPos,
      query: afterOpen,
    };
  }

  /**
   * Build the clean replacement range & text for a selected wikilink suggestion.
   * Consumes any immediately trailing `]` or `]]` after the cursor so selecting
   * a suggestion never leaves stray bracket characters.
   */
  function buildWikilinkInsert(docText, context, item) {
    var title = (item && item.title) ? String(item.title) : ((item && item.iri) ? String(item.iri) : '');
    var replaceTo = context.to;
    if (typeof docText === 'string') {
      if (docText.slice(replaceTo, replaceTo + 2) === ']]') {
        replaceTo += 2;
      } else if (docText.charAt(replaceTo) === ']') {
        replaceTo += 1;
      }
    }
    var insert = '[[' + title + ']]';
    return {
      from: context.from,
      to: replaceTo,
      insert: insert,
      anchor: context.from + insert.length,
    };
  }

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

  function buildWikilinkAnchorHtml(target, alias, wikiMap, includeResolvedHref) {
    var trimmedTarget = (target || '').trim();
    var displayText = (alias && alias.trim()) ? alias.trim() : trimmedTarget;
    var iri = '';
    var titleAttr = trimmedTarget;

    if (looksLikeIri(trimmedTarget)) {
      iri = trimmedTarget;
      titleAttr = displayText;
    } else {
      var hashIdx = trimmedTarget.indexOf('#');
      var baseTitle = (hashIdx !== -1 ? trimmedTarget.slice(0, hashIdx) : trimmedTarget).trim();
      titleAttr = baseTitle || trimmedTarget;
      var lowerTarget = titleAttr.toLowerCase();
      if (wikiMap && wikiMap[lowerTarget]) {
        iri = wikiMap[lowerTarget];
      }
    }

    var hrefAttr = (includeResolvedHref && iri) ? escapeHtml(iri) : '#';
    var attrs = 'href="' + hrefAttr + '" class="sempkm-wikilink"';
    if (iri) {
      attrs += ' data-wikilink-iri="' + escapeHtml(iri) + '"';
    }
    attrs += ' data-wikilink-title="' + escapeHtml(titleAttr) + '"';
    attrs += ' title="Click to open · Alt+Click to expand on canvas"';
    return '<a ' + attrs + '>' + escapeHtml(displayText) + '</a>';
  }

  function renderMarkdown(state, markdownText) {
    if (!markdownText) return '';

    var wikiMap = (state && state.wikiLinkTitleMap) ? state.wikiLinkTitleMap : {};

    // Prefer SemPKM's shared marked + wikilink + DOMPurify renderer when available
    // (protects inline code, fenced code blocks, and ![[embeds]] automatically).
    if (root.SemPKM && typeof root.SemPKM.renderMarkdownToHtml === 'function') {
      try {
        var sharedHtml = root.SemPKM.renderMarkdownToHtml(markdownText);
        if (sharedHtml !== null) {
          return sharedHtml;
        }
      } catch (_) {
        // fall through to marked / fallback path
      }
    }

    if (typeof globalThis.marked !== 'undefined') {
      try {
        var preprocessed = markdownText.replace(WIKILINK_RE, function (match, target, alias) {
          return buildWikilinkAnchorHtml(target, alias, wikiMap, false);
        });
        var rendered = globalThis.marked.parse(preprocessed);
        if (typeof DOMPurify !== 'undefined' && typeof DOMPurify.sanitize === 'function') {
          rendered = DOMPurify.sanitize(rendered, {
            ADD_ATTR: ['data-wikilink-iri', 'data-wikilink-title', 'target', 'rel'],
          });
        }
        return rendered;
      } catch (_) {
        // fall through to escaped plaintext
      }
    }

    // Safe fallback renderer when marked is not loaded: replace [[wikilinks]]
    // with sentinel tokens, HTML-escape remaining text, turn safe [label](url)
    // links into <a>, and restore wikilink anchors.
    var wikiPlaceholders = [];
    var withSentinels = markdownText.replace(WIKILINK_RE, function (match, target, alias) {
      var token = '@@SEMPKM_WL_' + wikiPlaceholders.length + '@@';
      wikiPlaceholders.push(buildWikilinkAnchorHtml(target, alias, wikiMap, true));
      return token;
    });

    var escaped = escapeHtml(withSentinels);
    escaped = escaped.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, function (m, label, url) {
      var safeUrl = url;
      if (safeUrl.indexOf('http://') === 0 || safeUrl.indexOf('https://') === 0) {
        return '<a href="' + safeUrl + '" target="_blank" rel="noopener noreferrer">' + label + '</a>';
      }
      if (
        safeUrl.indexOf('urn:') === 0 ||
        /^\/(?!\/)/.test(safeUrl) ||
        safeUrl.indexOf('#') === 0
      ) {
        return '<a href="' + safeUrl + '">' + label + '</a>';
      }
      return m;
    });

    for (var pi = 0; pi < wikiPlaceholders.length; pi++) {
      escaped = escaped.replace('@@SEMPKM_WL_' + pi + '@@', wikiPlaceholders[pi]);
    }
    return escaped.replace(/\n/g, '<br>');
  }

  /**
   * Post-process rendered Markdown anchors inside a Spatial Canvas card:
   * - Enrich .sempkm-wikilink anchors with resolved data-wikilink-iri from
   *   state.wikiLinkTitleMap so clicks & edges work immediately.
   * - Ensure external http(s):// Markdown links open safely in a new tab
   *   (target="_blank" rel="noopener noreferrer").
   */
  function enhanceRenderedLinks(state, mdEl) {
    if (!mdEl || !mdEl.querySelectorAll) return;
    var wikiMap = (state && state.wikiLinkTitleMap) ? state.wikiLinkTitleMap : {};
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    var links = mdEl.querySelectorAll('a');
    for (var i = 0; i < links.length; i++) {
      var a = links[i];
      var isWiki = (a.classList && a.classList.contains('sempkm-wikilink'));
      var href = a.getAttribute('href') || '';

      if (isWiki || href.indexOf('wikilink:') === 0) {
        if (a.classList) a.classList.add('sempkm-wikilink');
        var title = a.getAttribute('data-wikilink-title') || '';
        if (!title && href.indexOf('wikilink:') === 0) {
          try { title = decodeURIComponent(href.substring(9)); } catch (_) { title = href.substring(9); }
          a.setAttribute('data-wikilink-title', title);
        }
        if (!title) {
          title = (a.textContent || '').trim();
          if (title) a.setAttribute('data-wikilink-title', title);
        }
        var iri = a.getAttribute('data-wikilink-iri') || '';
        if (!iri && title) {
          var mapped = wikiMap[title.toLowerCase()];
          if (mapped) {
            iri = mapped;
            a.setAttribute('data-wikilink-iri', iri);
          }
        }
        if (!href || href.indexOf('wikilink:') === 0) {
          a.setAttribute('href', '#');
        }
        a.setAttribute('title', 'Click to open · Alt+Click to expand on canvas');
        continue;
      }

      if (/^https?:\/\//i.test(href)) {
        var matchesCanvasNode = false;
        for (var ni = 0; ni < nodes.length; ni++) {
          if (nodes[ni].id === href) { matchesCanvasNode = true; break; }
        }
        if (!matchesCanvasNode) {
          a.setAttribute('target', '_blank');
          a.setAttribute('rel', 'noopener noreferrer');
        }
      }
    }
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
   * - Invokes optional `onFlipSettled()` after `.face-hidden` settles so incident
   *   SVG edges re-anchor to the card's post-flip height.
   */
  function applyCardFlipState(state, nodeEl, nodeId, toBack, animate, onFlipSettled) {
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
      if (currentlyFlipped !== !!toBack && typeof onFlipSettled === 'function') {
        onFlipSettled(nodeId);
      }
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
      if (typeof onFlipSettled === 'function') {
        onFlipSettled(nodeId);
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
   * Lazily create a per-canvas ResizeObserver so any card height/width change
   * (3D flip settle, async property table/body hydration, inline Markdown edit)
   * automatically re-anchors incident SVG edges via rAF coalescing.
   */
  function ensureNodeResizeObserver(state, deps) {
    if (!state || !deps || !deps.edges || typeof deps.edges.scheduleEdgeUpdate !== 'function') {
      return null;
    }
    if (state.nodeResizeObserver) return state.nodeResizeObserver;
    var RO = (typeof ResizeObserver === 'function')
      ? ResizeObserver
      : (root && typeof root.ResizeObserver === 'function' ? root.ResizeObserver : null);
    if (!RO) return null;
    try {
      state.nodeResizeObserver = new RO(function () {
        if (!state.mounted || !state.visible) return;
        deps.edges.scheduleEdgeUpdate(state, deps);
      });
    } catch (_) {
      state.nodeResizeObserver = null;
    }
    return state.nodeResizeObserver;
  }

  function unobserveNodeElement(state, el) {
    if (!state || !state.nodeResizeObserver || !el) return;
    if (typeof state.nodeResizeObserver.unobserve === 'function') {
      try { state.nodeResizeObserver.unobserve(el); } catch (_) {}
    }
  }

  function disconnectNodeResizeObserver(state) {
    if (!state || !state.nodeResizeObserver) return;
    if (typeof state.nodeResizeObserver.disconnect === 'function') {
      try { state.nodeResizeObserver.disconnect(); } catch (_) {}
    }
    state.nodeResizeObserver = null;
  }

  /**
   * Create a brand-new DOM <article class="spatial-node"> dispatched by node.nodeType:
   *   - ai-convo   -> .spatial-node-ai-convo (3D flippable AI Convo Note)
   *   - portal     -> .spatial-node-portal (Nested Canvas Portal)
   *   - htmx-embed -> .spatial-node-htmx-embed (Lightweight htmx Live Block)
   *   - default    -> Regular RDF / Ephemeral Draft / Sticky card
   */
  function createAiConvoElement(state, node) {
    var article = document.createElement('article');
    article.className = 'spatial-node spatial-node-ai-convo';
    article.dataset.nodeId = node.id;
    article.dataset.renderKind = 'ai-convo';

    article.innerHTML = [
      '<header class="spatial-node-header">',
        '<span class="spatial-convo-icon" aria-hidden="true">', SVG_SPARKLES, '</span>',
        '<span class="spatial-node-title" role="button" tabindex="0"></span>',
        '<span class="spatial-convo-badge">AI Convo · MD</span>',
        '<button class="spatial-node-promote" type="button" title="Promote AI Convo thread to RDF Store">↑ Promote</button>',
        '<button class="spatial-node-flip" type="button" title="Flip card (F)">', SVG_FLIP, '</button>',
        '<button class="spatial-node-delete" type="button" title="Remove from canvas" aria-label="Remove from canvas">', SVG_X, '</button>',
      '</header>',
      '<div class="card-flip-inner">',
        '<div class="card-face card-face-front">',
          '<div class="spatial-convo-front-slot"></div>',
        '</div>',
        '<div class="card-face card-face-back face-hidden">',
          '<div class="spatial-convo-back-slot"></div>',
        '</div>',
      '</div>',
      '<div class="spatial-port spatial-port-top" data-port="top" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-right" data-port="right" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-bottom" data-port="bottom" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-left" data-port="left" title="Drag to connect"></div>',
      '<div class="spatial-node-resize-handle"></div>',
      '<div class="spatial-node-resize-handle-right"></div>',
      '<div class="spatial-node-resize-handle-bottom"></div>',
    ].join('');

    return article;
  }

  function createPortalElement(state, node) {
    var article = document.createElement('article');
    article.className = 'spatial-node spatial-node-portal';
    article.dataset.nodeId = node.id;
    article.dataset.renderKind = 'portal';

    article.innerHTML = [
      '<header class="spatial-node-header">',
        '<span class="spatial-portal-icon" aria-hidden="true">', SVG_PORTAL, '</span>',
        '<span class="spatial-node-title" role="button" tabindex="0"></span>',
        '<span class="spatial-portal-badge">Portal</span>',
        '<button class="spatial-node-delete" type="button" title="Remove portal" aria-label="Remove portal">', SVG_X, '</button>',
      '</header>',
      '<div class="spatial-portal-body"></div>',
      '<div class="spatial-port spatial-port-top" data-port="top" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-right" data-port="right" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-bottom" data-port="bottom" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-left" data-port="left" title="Drag to connect"></div>',
      '<div class="spatial-node-resize-handle"></div>',
      '<div class="spatial-node-resize-handle-right"></div>',
      '<div class="spatial-node-resize-handle-bottom"></div>',
    ].join('');

    return article;
  }

  function createHtmxEmbedElement(state, node) {
    var article = document.createElement('article');
    article.className = 'spatial-node spatial-node-htmx-embed';
    article.dataset.nodeId = node.id;
    article.dataset.renderKind = 'htmx-embed';

    article.innerHTML = [
      '<header class="spatial-node-header">',
        '<span class="spatial-htmx-icon" aria-hidden="true">', SVG_BLOCKS, '</span>',
        '<span class="spatial-node-title" role="button" tabindex="0"></span>',
        '<span class="spatial-htmx-badge">Live Block</span>',
        '<button class="spatial-htmx-refresh" type="button" title="Refresh live block" aria-label="Refresh live block">', SVG_REFRESH, '</button>',
        '<button class="spatial-node-delete" type="button" title="Remove block" aria-label="Remove block">', SVG_X, '</button>',
      '</header>',
      '<div class="spatial-htmx-embed-body"></div>',
      '<div class="spatial-port spatial-port-top" data-port="top" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-right" data-port="right" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-bottom" data-port="bottom" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-left" data-port="left" title="Drag to connect"></div>',
      '<div class="spatial-node-resize-handle"></div>',
      '<div class="spatial-node-resize-handle-right"></div>',
      '<div class="spatial-node-resize-handle-bottom"></div>',
    ].join('');

    return article;
  }

  function createShapeElement(state, node) {
    var article = document.createElement('article');
    article.className = 'spatial-node spatial-node-ephemeral spatial-node-shape';
    article.dataset.nodeId = node.id;
    article.dataset.renderKind = 'shape';
    article.dataset.nodeType = 'shape';
    article.dataset.shape = (node.shape || 'rounded');

    article.innerHTML = [
      '<div class="spatial-shape-svg-host" aria-hidden="true"></div>',
      '<div class="spatial-shape-hover-bar">',
        '<span class="spatial-shape-kind-badge"></span>',
        '<button class="spatial-node-edit" type="button" title="Edit text" aria-label="Edit text">', SVG_PENCIL, '</button>',
        '<button class="spatial-node-promote" type="button" title="Promote shape to RDF Store">↑ Promote</button>',
        '<button class="spatial-node-delete" type="button" title="Remove shape" aria-label="Remove shape">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-shape-content">',
        '<div class="spatial-shape-text-block">',
          '<div class="spatial-node-title spatial-shape-title" role="button" tabindex="0"></div>',
          '<div class="spatial-node-markdown spatial-shape-markdown"></div>',
        '</div>',
        '<div class="spatial-node-editor-wrap" style="display:none">',
          '<input type="text" class="spatial-node-title-editor" placeholder="Shape label…" />',
          '<textarea class="spatial-node-editor" rows="3" placeholder="Optional notes…"></textarea>',
          '<div class="spatial-node-editor-footer">',
            '<span class="spatial-node-editor-hint">⌘/Ctrl+Enter Save</span>',
            '<div class="spatial-node-editor-actions">',
              '<button type="button" class="spatial-node-editor-cancel">Cancel</button>',
              '<button type="button" class="spatial-node-editor-save">Save</button>',
            '</div>',
          '</div>',
        '</div>',
      '</div>',
      '<div class="spatial-port spatial-port-top" data-port="top" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-right" data-port="right" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-bottom" data-port="bottom" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-left" data-port="left" title="Drag to connect"></div>',
      '<div class="spatial-node-resize-handle"></div>',
      '<div class="spatial-node-resize-handle-right"></div>',
      '<div class="spatial-node-resize-handle-bottom"></div>',
    ].join('');

    return article;
  }

  function updateShapeElement(state, article, node, opts) {
    var vocabMod = getVocabMod();
    var shapeName = (vocabMod && typeof vocabMod.normalizeShapeName === 'function')
      ? vocabMod.normalizeShapeName(node.shape)
      : (node.shape || 'rounded');
    var width = Number(node.width) || 192;
    var height = Number(node.height) || 96;
    var isSelected = state.selectedNodeId === node.id;
    var isMultiSelected = !!(state.selectedNodeIds && state.selectedNodeIds.has(node.id));
    var isEditing = state.editingNodeId === node.id && !node.showProperties;
    var isBranchHidden = !!(opts && opts.hiddenIds && opts.hiddenIds.has(node.id));
    var styleObj = (node.style && typeof node.style === 'object') ? node.style : {};

    article.style.transform = 'translate3d(' + node.x + 'px, ' + node.y + 'px, 0)';
    article.style.width = width + 'px';
    article.style.height = height + 'px';

    article.classList.toggle('spatial-node-selected', isSelected);
    article.classList.toggle('is-multi-selected', isMultiSelected);
    article.classList.toggle('is-editing', isEditing);
    article.classList.toggle('is-branch-hidden', isBranchHidden);
    if (article.setAttribute) {
      article.setAttribute('data-storage', 'ephemeral');
      article.setAttribute('data-node-type', 'shape');
      article.setAttribute('data-shape', shapeName);
    }

    applyNodeColorStyling(article, node, opts && opts.deps);
    applyCraftNodeState(article, node);
    applyLensNodeVisuals(state, article, node);

    var svgHost = article.querySelector('.spatial-shape-svg-host');
    if (svgHost) {
      var resolvedStroke = styleObj.border || styleObj.stroke || resolveNodeColorCss(node.color, opts && opts.deps) || '';
      var fillVal = styleObj.fill || '';
      var borderStyle = styleObj.borderStyle || '';
      var svgSig = shapeName + '|' + width + '|' + height + '|' + fillVal + '|' + resolvedStroke + '|' + borderStyle;
      if (article._renderedShapeSig !== svgSig) {
        if (vocabMod && typeof vocabMod.buildShapeSvgMarkup === 'function') {
          svgHost.innerHTML = vocabMod.buildShapeSvgMarkup(shapeName, width, height, {
            fill: fillVal || undefined,
            border: resolvedStroke || undefined,
            borderStyle: borderStyle || undefined,
          });
        }
        article._renderedShapeSig = svgSig;
      }
    }

    var badge = article.querySelector('.spatial-shape-kind-badge');
    if (badge && badge.textContent !== shapeName) {
      badge.textContent = shapeName;
    }

    var contentEl = article.querySelector('.spatial-shape-content');
    if (contentEl) {
      contentEl.style.textAlign = styleObj.textAlign || 'center';
      if (styleObj.textColor) contentEl.style.color = styleObj.textColor;
      else contentEl.style.color = '';
      if (styleObj.fontSize) contentEl.style.fontSize = Number(styleObj.fontSize) + 'px';
      else contentEl.style.fontSize = '';
    }

    var textBlock = article.querySelector('.spatial-shape-text-block');
    var titleEl = article.querySelector('.spatial-shape-title');
    if (titleEl) {
      var titleText = node.title || '';
      if (titleEl.textContent !== titleText) titleEl.textContent = titleText;
      titleEl.style.display = titleText ? '' : 'none';
    }
    var mdEl = article.querySelector('.spatial-shape-markdown');
    if (mdEl) {
      var mdSig = (node.markdown || '') + '||' + (state._wikiMapVersion || 0);
      if (article._renderedMdSig !== mdSig) {
        mdEl.innerHTML = node.markdown ? renderMarkdown(state, node.markdown) : '';
        enhanceRenderedLinks(state, mdEl);
        article._renderedMdSig = mdSig;
      }
      mdEl.style.display = (node.markdown && !isEditing) ? '' : 'none';
    }
    if (textBlock) textBlock.style.display = isEditing ? 'none' : '';

    var editorWrap = article.querySelector('.spatial-node-editor-wrap');
    if (editorWrap) editorWrap.style.display = isEditing ? '' : 'none';
  }

  function createTextElement(state, node) {
    var article = document.createElement('article');
    article.className = 'spatial-node spatial-node-ephemeral spatial-node-text';
    article.dataset.nodeId = node.id;
    article.dataset.renderKind = 'text';
    article.dataset.nodeType = 'text';

    article.innerHTML = [
      '<div class="spatial-text-hover-bar">',
        '<button class="spatial-node-edit" type="button" title="Edit text" aria-label="Edit text">', SVG_PENCIL, '</button>',
        '<button class="spatial-node-promote" type="button" title="Promote text to RDF Store">↑ Promote</button>',
        '<button class="spatial-node-delete" type="button" title="Remove text" aria-label="Remove text">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-text-body">',
        '<div class="spatial-node-title spatial-text-title" role="button" tabindex="0"></div>',
        '<div class="spatial-node-markdown spatial-text-markdown"></div>',
        '<div class="spatial-node-editor-wrap" style="display:none">',
          '<input type="text" class="spatial-node-title-editor" placeholder="Heading (optional)…" />',
          '<textarea class="spatial-node-editor" rows="3" placeholder="Write freeform text…"></textarea>',
          '<div class="spatial-node-editor-footer">',
            '<span class="spatial-node-editor-hint">⌘/Ctrl+Enter Save</span>',
            '<div class="spatial-node-editor-actions">',
              '<button type="button" class="spatial-node-editor-cancel">Cancel</button>',
              '<button type="button" class="spatial-node-editor-save">Save</button>',
            '</div>',
          '</div>',
        '</div>',
      '</div>',
      '<div class="spatial-port spatial-port-top" data-port="top" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-right" data-port="right" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-bottom" data-port="bottom" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-left" data-port="left" title="Drag to connect"></div>',
      '<div class="spatial-node-resize-handle"></div>',
      '<div class="spatial-node-resize-handle-right"></div>',
      '<div class="spatial-node-resize-handle-bottom"></div>',
    ].join('');

    return article;
  }

  function updateTextElement(state, article, node, opts) {
    var isSelected = state.selectedNodeId === node.id;
    var isMultiSelected = !!(state.selectedNodeIds && state.selectedNodeIds.has(node.id));
    var isEditing = state.editingNodeId === node.id && !node.showProperties;
    var isBranchHidden = !!(opts && opts.hiddenIds && opts.hiddenIds.has(node.id));
    var styleObj = (node.style && typeof node.style === 'object') ? node.style : {};

    article.style.transform = 'translate3d(' + node.x + 'px, ' + node.y + 'px, 0)';
    article.style.width = (node.width !== undefined ? node.width : 220) + 'px';
    article.style.height = (node.height !== undefined ? node.height + 'px' : '');

    article.classList.toggle('spatial-node-selected', isSelected);
    article.classList.toggle('is-multi-selected', isMultiSelected);
    article.classList.toggle('is-editing', isEditing);
    article.classList.toggle('is-branch-hidden', isBranchHidden);
    if (article.setAttribute) {
      article.setAttribute('data-storage', 'ephemeral');
      article.setAttribute('data-node-type', 'text');
    }

    applyNodeColorStyling(article, node, opts && opts.deps);
    applyCraftNodeState(article, node);
    applyLensNodeVisuals(state, article, node);

    var textBody = article.querySelector('.spatial-text-body');
    if (textBody) {
      textBody.style.textAlign = styleObj.textAlign || '';
      textBody.style.color = styleObj.textColor || '';
      textBody.style.fontSize = styleObj.fontSize ? (Number(styleObj.fontSize) + 'px') : '';
    }

    var titleEl = article.querySelector('.spatial-text-title');
    if (titleEl) {
      var hasSeparateBody = !!(node.markdown && node.markdown.trim());
      var displayTitle = node.title || (!hasSeparateBody ? 'Text' : '');
      if (titleEl.textContent !== displayTitle) titleEl.textContent = displayTitle;
      titleEl.style.display = (!isEditing && displayTitle) ? '' : 'none';
    }
    var mdEl = article.querySelector('.spatial-text-markdown');
    if (mdEl) {
      var mdSig = (node.markdown || '') + '||' + (state._wikiMapVersion || 0);
      if (article._renderedMdSig !== mdSig) {
        mdEl.innerHTML = node.markdown ? renderMarkdown(state, node.markdown) : '';
        enhanceRenderedLinks(state, mdEl);
        article._renderedMdSig = mdSig;
      }
      mdEl.style.display = (!isEditing && node.markdown) ? '' : 'none';
    }

    var editorWrap = article.querySelector('.spatial-node-editor-wrap');
    if (editorWrap) editorWrap.style.display = isEditing ? '' : 'none';
  }

  function createNodeElement(state, node) {
    var kind = getNodeRenderKind(node);
    if (kind === 'ai-convo') return createAiConvoElement(state, node);
    if (kind === 'portal') return createPortalElement(state, node);
    if (kind === 'htmx-embed') return createHtmxEmbedElement(state, node);
    if (kind === 'shape') return createShapeElement(state, node);
    if (kind === 'text') return createTextElement(state, node);

    var article = document.createElement('article');
    article.className = 'spatial-node';
    article.dataset.nodeId = node.id;
    article.dataset.renderKind = 'standard';

    article.innerHTML = [
      '<header class="spatial-node-header">',
        '<button class="spatial-node-chevron" type="button" title="Toggle body">', SVG_CHEVRON, '</button>',
        '<span class="spatial-node-type-icon" style="display:none"></span>',
        '<span class="spatial-node-title" role="button" tabindex="0"></span>',
        '<button class="spatial-branch-toggle" type="button" title="Toggle branch children" style="display:none"></button>',
        '<div class="spatial-node-actions">',
          '<button class="spatial-node-edit" type="button" title="Edit Markdown body" aria-label="Edit Markdown body">', SVG_PENCIL, '</button>',
          '<button class="spatial-node-expand-facets" type="button" title="Expand by relation" aria-label="Expand by relation">', SVG_FACETS, '</button>',
          '<button class="spatial-node-expand" type="button" title="Expand neighbors">', SVG_PLUS, '</button>',
          '<button class="spatial-node-flip" type="button" title="Flip card (F)">', SVG_FLIP, '</button>',
          '<button class="spatial-node-delete" type="button" title="Remove from canvas" aria-label="Remove from canvas">', SVG_X, '</button>',
        '</div>',
      '</header>',
      '<div class="card-flip-inner">',
        '<div class="card-face card-face-front">',
          '<div class="spatial-node-meta-row" style="display:none">',
            '<span class="spatial-node-type-badge" style="display:none"></span>',
            '<span class="spatial-draft-badge" style="display:none">Draft</span>',
            '<button class="spatial-node-promote" type="button" title="Promote draft to RDF Store" style="display:none">↑ Promote</button>',
          '</div>',
          '<div class="spatial-shacl-chips" style="display:none"></div>',
          '<div class="spatial-node-body">',
            '<div class="spatial-node-markdown"></div>',
            '<div class="spatial-node-editor-wrap" style="display:none">',
              '<input type="text" class="spatial-node-title-editor" placeholder="Draft title…" style="display:none" />',
              '<textarea class="spatial-node-editor" rows="5" placeholder="Write Markdown… Type [[ to link objects"></textarea>',
              '<div class="spatial-node-editor-footer">',
                '<span class="spatial-node-editor-hint">⌘/Ctrl+Enter Save · Esc Cancel</span>',
                '<div class="spatial-node-editor-actions">',
                  '<button type="button" class="spatial-node-editor-cancel">Cancel</button>',
                  '<button type="button" class="spatial-node-editor-save">Save</button>',
                '</div>',
              '</div>',
            '</div>',
          '</div>',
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
          '<div class="spatial-node-back-actions">',
            '<button type="button" class="spatial-node-demote" title="Detach card to local draft">↓ Demote to Draft</button>',
            '<button type="button" class="spatial-node-promote-cta" title="Promote draft to RDF Store" style="display:none">↑ Promote to RDF Store</button>',
          '</div>',
        '</div>',
      '</div>',
      '<div class="spatial-port spatial-port-top" data-port="top" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-right" data-port="right" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-bottom" data-port="bottom" title="Drag to connect"></div>',
      '<div class="spatial-port spatial-port-left" data-port="left" title="Drag to connect"></div>',
      '<div class="spatial-node-resize-handle"></div>',
      '<div class="spatial-node-resize-handle-right"></div>',
      '<div class="spatial-node-resize-handle-bottom"></div>',
    ].join('');

    return article;
  }

  function buildWiredSignature(state, nodeId) {
    var edges = (state && Array.isArray(state.edges)) ? state.edges : [];
    var parts = [];
    for (var i = 0; i < edges.length; i++) {
      var e = edges[i];
      if (e && e.edgeKind === 'context-wire' && e.target === nodeId) {
        parts.push(e.source);
      }
    }
    return parts.sort().join(',');
  }

  function updateAiConvoElement(state, article, node, opts) {
    var isSelected = state.selectedNodeId === node.id;
    var isMultiSelected = !!(state.selectedNodeIds && state.selectedNodeIds.has(node.id));
    var isBranchHidden = !!(opts.hiddenIds && opts.hiddenIds.has(node.id));
    var isStreaming = !!(state.streamingConvoIds && state.streamingConvoIds[node.id]);

    article.style.transform = 'translate3d(' + node.x + 'px, ' + node.y + 'px, 0)';
    article.style.width = (node.width !== undefined ? node.width : 340) + 'px';
    if (node.height !== undefined) {
      article.style.height = node.height + 'px';
    } else {
      article.style.height = '';
    }

    article.classList.add('spatial-node-ai-convo');
    article.classList.toggle('is-branch-hidden', isBranchHidden);
    article.classList.toggle('spatial-node-selected', isSelected);
    article.classList.toggle('is-multi-selected', isMultiSelected);
    article.classList.toggle('spatial-convo-streaming', isStreaming);
    applyNodeColorStyling(article, node, opts.deps);
    applyCraftNodeState(article, node);
    if (article.setAttribute) {
      article.setAttribute('data-node-type', 'ai-convo');
      article.setAttribute('data-storage', 'ephemeral');
    }

    var titleEl = article.querySelector('.spatial-node-title');
    if (titleEl) {
      var titleText = node.title || 'AI Convo Note';
      if (titleEl.textContent !== titleText) titleEl.textContent = titleText;
      titleEl.setAttribute('title', titleText + ' — AI Convo Note');
    }

    var convoMod = getConvoMod();
    var convoCallbacks = opts.convoCallbacks || {};
    var wiredSig = buildWiredSignature(state, node.id);
    var metaSig = '';
    try { metaSig = JSON.stringify(node.convoMeta || {}); } catch (_) {}

    var frontSlot = article.querySelector('.spatial-convo-front-slot');
    if (frontSlot) {
      var frontSig = wiredSig + '|' + (node.markdown || '') + '|' + metaSig + '|' + (isStreaming ? '1' : '0') + '|' + (convoMod ? '1' : '0');
      if (article._renderedConvoFrontSig !== frontSig || frontSlot.children.length === 0) {
        if (convoMod && typeof convoMod.renderConvoFront === 'function') {
          convoMod.renderConvoFront(state, node, frontSlot, convoCallbacks);
        } else {
          var wiredCount = wiredSig ? wiredSig.split(',').length : 0;
          frontSlot.innerHTML = [
            '<div class="spatial-convo-context-bar">',
              '<span class="spatial-convo-scope-btn">Wired (', wiredCount, ')</span>',
            '</div>',
            '<div class="spatial-convo-thread">',
              node.markdown ? renderMarkdown(state, node.markdown) : '<p class="spatial-convo-empty">Ask a question or wire cards for context…</p>',
            '</div>',
          ].join('');
        }
        article._renderedConvoFrontSig = frontSig;
      }
    }

    var backSlot = article.querySelector('.spatial-convo-back-slot');
    if (backSlot) {
      if (node.showProperties) {
        var backSig = wiredSig + '|' + metaSig + '|' + (node.marginNotes || '') + '|' + (convoMod ? '1' : '0');
        if (article._renderedConvoBackSig !== backSig || backSlot.children.length === 0) {
          if (convoMod && typeof convoMod.renderConvoBack === 'function') {
            convoMod.renderConvoBack(state, node, backSlot, convoCallbacks);
          } else {
            backSlot.innerHTML = [
              '<div class="spatial-node-margin-notes">',
                '<label class="margin-notes-label">Margin Notes</label>',
                '<textarea class="spatial-node-margin-input" rows="3" placeholder="Add personal notes for this conversation…">', escapeHtml(node.marginNotes || ''), '</textarea>',
              '</div>',
            ].join('');
          }
          article._renderedConvoBackSig = backSig;
        }
      }
    }

    applyCardFlipState(state, article, node.id, !!node.showProperties, !!opts.animateFlip, opts.onFlipSettled);
  }

  function updatePortalElement(state, article, node, opts) {
    var isSelected = state.selectedNodeId === node.id;
    var isMultiSelected = !!(state.selectedNodeIds && state.selectedNodeIds.has(node.id));
    var isBranchHidden = !!(opts.hiddenIds && opts.hiddenIds.has(node.id));

    article.style.transform = 'translate3d(' + node.x + 'px, ' + node.y + 'px, 0)';
    article.style.width = (node.width !== undefined ? node.width : 260) + 'px';
    if (node.height !== undefined) {
      article.style.height = node.height + 'px';
    } else {
      article.style.height = '';
    }

    article.classList.add('spatial-node-portal');
    article.classList.toggle('is-branch-hidden', isBranchHidden);
    article.classList.toggle('spatial-node-selected', isSelected);
    article.classList.toggle('is-multi-selected', isMultiSelected);
    applyNodeColorStyling(article, node, opts.deps);
    applyCraftNodeState(article, node);
    if (article.setAttribute) {
      article.setAttribute('data-node-type', 'portal');
      article.setAttribute('data-storage', 'ephemeral');
      if (node.portalSessionId) {
        article.setAttribute('data-portal-session-id', node.portalSessionId);
      }
    }

    var titleEl = article.querySelector('.spatial-node-title');
    if (titleEl) {
      var titleText = node.title || 'Linked Canvas';
      if (titleEl.textContent !== titleText) titleEl.textContent = titleText;
      titleEl.setAttribute('title', titleText + ' — Canvas Portal');
    }

    var bodyEl = article.querySelector('.spatial-portal-body');
    if (bodyEl) {
      var interopMod = getInteropMod();
      var portalCallbacks = opts.portalCallbacks || {};
      var portalSig = (node.portalSessionId || '') + '|' + (node.title || '') + '|' + JSON.stringify(node.portalMeta || {}) + '|' + (interopMod ? '1' : '0');
      if (article._renderedPortalSig !== portalSig || bodyEl.children.length === 0) {
        if (interopMod && typeof interopMod.renderPortalBody === 'function') {
          interopMod.renderPortalBody(state, node, bodyEl, portalCallbacks);
        } else {
          var nodeCount = (node.portalMeta && typeof node.portalMeta.nodeCount === 'number') ? node.portalMeta.nodeCount : 0;
          bodyEl.innerHTML = [
            '<div class="spatial-portal-meta">',
              '<span class="spatial-portal-count">', nodeCount, (nodeCount === 1 ? ' card' : ' cards'), '</span>',
            '</div>',
            '<button type="button" class="spatial-portal-enter-btn" data-portal-session-id="', escapeHtml(node.portalSessionId || ''), '">Enter Portal →</button>',
          ].join('');
        }
        article._renderedPortalSig = portalSig;
      }
    }
  }

  function updateHtmxEmbedElement(state, article, node, opts) {
    var isSelected = state.selectedNodeId === node.id;
    var isMultiSelected = !!(state.selectedNodeIds && state.selectedNodeIds.has(node.id));
    var isBranchHidden = !!(opts.hiddenIds && opts.hiddenIds.has(node.id));

    article.style.transform = 'translate3d(' + node.x + 'px, ' + node.y + 'px, 0)';
    article.style.width = (node.width !== undefined ? node.width : 300) + 'px';
    if (node.height !== undefined) {
      article.style.height = node.height + 'px';
    } else {
      article.style.height = '';
    }

    article.classList.add('spatial-node-htmx-embed');
    article.classList.toggle('is-branch-hidden', isBranchHidden);
    article.classList.toggle('spatial-node-selected', isSelected);
    article.classList.toggle('is-multi-selected', isMultiSelected);
    applyNodeColorStyling(article, node, opts.deps);
    applyCraftNodeState(article, node);
    if (article.setAttribute) {
      article.setAttribute('data-node-type', 'htmx-embed');
      article.setAttribute('data-storage', node.storage || 'ephemeral');
      if (node.blockType) article.setAttribute('data-block-type', node.blockType);
    }

    var titleEl = article.querySelector('.spatial-node-title');
    if (titleEl) {
      var titleText = node.title || 'Live Block';
      if (titleEl.textContent !== titleText) titleEl.textContent = titleText;
      titleEl.setAttribute('title', titleText + ' — htmx Live Block');
    }

    var bodyEl = article.querySelector('.spatial-htmx-embed-body');
    if (bodyEl) {
      var embedsMod = getEmbedsMod(opts.deps);
      var hasRenderer = !!(embedsMod && typeof embedsMod.renderHtmxBlockBody === 'function');
      var htmxSig = (node.blockType || '') + '|' + JSON.stringify(node.blockConfig || {}) + '|' + (node._htmxRefreshSeq || 0) + '|' + (hasRenderer ? '1' : '0');
      if (article._renderedHtmxSig !== htmxSig || bodyEl.children.length === 0) {
        if (hasRenderer) {
          embedsMod.renderHtmxBlockBody(state, node, bodyEl);
        } else {
          bodyEl.innerHTML = '<div class="spatial-htmx-block-loading">Live Block: ' + escapeHtml(node.blockType || 'block') + '</div>';
        }
        article._renderedHtmxSig = htmxSig;
      }
    }
  }

  /**
   * Update a single node DOM element in place without destroying sibling cards
   * or breaking focus / active CSS transitions.
   */
  function updateNodeElement(state, article, node, options) {
    var opts = options || {};
    var kind = getNodeRenderKind(node);
    if (kind === 'ai-convo') {
      updateAiConvoElement(state, article, node, opts);
      return;
    }
    if (kind === 'portal') {
      updatePortalElement(state, article, node, opts);
      return;
    }
    if (kind === 'htmx-embed') {
      updateHtmxEmbedElement(state, article, node, opts);
      return;
    }
    if (kind === 'shape') {
      updateShapeElement(state, article, node, opts);
      return;
    }
    if (kind === 'text') {
      updateTextElement(state, article, node, opts);
      return;
    }

    var isEphemeral = node.storage === 'ephemeral';
    var isSticky = isEphemeral && node.nodeType === 'sticky';
    var isExpanded = !!(state.expandProvenance && state.expandProvenance[node.id]);
    var isOpen = !node.collapsed;
    var isSelected = state.selectedNodeId === node.id;
    var isMultiSelected = !!(state.selectedNodeIds && state.selectedNodeIds.has(node.id));
    var isEditing = state.editingNodeId === node.id && !node.showProperties;
    var isBranchHidden = !!(opts.hiddenIds && opts.hiddenIds.has(node.id));
    var descendantCount = getDescendantCountSafe(state, node.id);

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

    // Type accent color custom properties (RDF cards) — update in-place whenever
    // typeColor arrives or changes (e.g. via (+) expand or async hydrateNodesMeta).
    if (!isEphemeral && node.typeColor) {
      article.style.setProperty('--node-type-color', node.typeColor);
      article.style.setProperty('--type-color', node.typeColor);
      article.classList.add('has-type-accent');
    } else {
      article.style.removeProperty('--node-type-color');
      article.style.removeProperty('--type-color');
      article.classList.remove('has-type-accent');
    }
    if (article.setAttribute && article.removeAttribute) {
      if (!isEphemeral && node.typeIri) {
        article.setAttribute('data-type-iri', node.typeIri);
      } else {
        article.removeAttribute('data-type-iri');
      }
    }

    article.classList.toggle('spatial-node-ephemeral', isEphemeral);
    article.classList.toggle('spatial-node-sticky', isSticky);
    article.classList.toggle('is-branch-hidden', isBranchHidden);
    article.classList.toggle('is-collapsed', !!node.collapsed && descendantCount === 0);
    article.classList.toggle('is-branch-collapsed', !!node.collapsed && descendantCount > 0);
    article.classList.toggle('is-expanded', isExpanded);
    article.classList.toggle('spatial-node-selected', isSelected);
    article.classList.toggle('is-multi-selected', isMultiSelected);
    article.classList.toggle('is-editing', isEditing);
    if (article.setAttribute) {
      article.setAttribute('data-storage', isEphemeral ? 'ephemeral' : 'rdf');
      if (node.nodeType) {
        article.setAttribute('data-node-type', node.nodeType);
      } else if (article.removeAttribute) {
        article.removeAttribute('data-node-type');
      }
    }
    applyNodeColorStyling(article, node, opts.deps);
    applyCraftNodeState(article, node);
    applyLensNodeVisuals(state, article, node);

    var chevronBtn = article.querySelector('.spatial-node-chevron');
    if (chevronBtn) chevronBtn.classList.toggle('is-open', isOpen);
    var editBtn = article.querySelector('.spatial-node-edit');
    if (editBtn) editBtn.classList.toggle('is-active', isEditing);

    // RDF-only expand buttons hidden on ephemeral drafts
    var expandBtn = article.querySelector('.spatial-node-expand');
    if (expandBtn) expandBtn.style.display = isEphemeral ? 'none' : '';
    var facetExpandBtn = article.querySelector('.spatial-node-expand-facets');
    if (facetExpandBtn) facetExpandBtn.style.display = isEphemeral ? 'none' : '';

    // Collapsible Mind-Map Branch Chevron (N ▾ / N ▸)
    var branchBtn = article.querySelector('.spatial-branch-toggle');
    if (branchBtn) {
      if (descendantCount > 0) {
        branchBtn.style.display = '';
        var branchLabel = '(' + descendantCount + ' ' + (node.collapsed ? '▸' : '▾') + ')';
        if (branchBtn.textContent !== branchLabel) {
          branchBtn.textContent = branchLabel;
        }
        branchBtn.classList.toggle('is-collapsed', !!node.collapsed);
      } else {
        branchBtn.style.display = 'none';
      }
    }

    // Title & tooltip (raw IRI tucked cleanly in tooltip, not cluttering front!)
    var titleEl = article.querySelector('.spatial-node-title');
    if (titleEl) {
      if (titleEl.textContent !== node.title) {
        titleEl.textContent = node.title;
      }
      var titleTip = isEphemeral
        ? (node.title + ' — Ephemeral Draft (click to edit)')
        : (node.uri ? (node.title + ' — Click to open (' + node.uri + ')') : node.title);
      if (titleEl.getAttribute('title') !== titleTip) {
        titleEl.setAttribute('title', titleTip);
      }
    }

    // Type icon & humanized typeLabel badge / Draft badge + Promote CTA
    var iconWrap = article.querySelector('.spatial-node-type-icon');
    if (iconWrap) {
      var prevIcon = iconWrap.getAttribute('data-icon-name') || '';
      if (!isEphemeral && node.typeIcon) {
        iconWrap.style.display = '';
        if (prevIcon !== node.typeIcon) {
          iconWrap.setAttribute('data-icon-name', node.typeIcon);
          iconWrap.innerHTML = '<i data-lucide="' + escapeHtml(node.typeIcon) + '"></i>';
          if (typeof window !== 'undefined' && window.lucide && typeof window.lucide.createIcons === 'function') {
            try { window.lucide.createIcons({ root: iconWrap }); } catch (_) {}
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
    var draftBadge = article.querySelector('.spatial-draft-badge');
    var promoteBtn = article.querySelector('.spatial-node-promote');
    if (metaRow) {
      if (isEphemeral) {
        metaRow.style.display = '';
        if (typeBadge) typeBadge.style.display = 'none';
        if (draftBadge) {
          draftBadge.style.display = '';
          var badgeName = isSticky ? 'Sticky'
            : (node.nodeType === 'image' ? 'Image'
              : (node.nodeType === 'file' ? 'File'
                : (node.nodeType === 'link' ? 'Link' : 'Draft')));
          draftBadge.textContent = badgeName;
        }
        if (promoteBtn) promoteBtn.style.display = '';
      } else if (node.typeLabel) {
        metaRow.style.display = '';
        if (typeBadge) {
          typeBadge.style.display = '';
          if (typeBadge.textContent !== node.typeLabel) {
            typeBadge.textContent = node.typeLabel;
          }
        }
        if (draftBadge) draftBadge.style.display = 'none';
        if (promoteBtn) promoteBtn.style.display = 'none';
      } else {
        var hasLensBadge = !!metaRow.querySelector('.spatial-lens-badge');
        if (typeBadge) typeBadge.style.display = 'none';
        if (draftBadge) draftBadge.style.display = 'none';
        if (promoteBtn) promoteBtn.style.display = 'none';
        metaRow.style.display = hasLensBadge ? '' : 'none';
      }
    }

    // Compact SHACL property chips (Meso & Micro view on RDF cards)
    // Supports configurable per-type/per-card fields & numeric 0..100 / 0..1 progress bars
    var chipsEl = article.querySelector('.spatial-shacl-chips');
    if (chipsEl) {
      var lensMod = getLensMod();
      var chips = [];
      if (!isEphemeral) {
        if (lensMod && typeof lensMod.getRenderableCardChips === 'function') {
          chips = lensMod.getRenderableCardChips(state, node);
        } else if (Array.isArray(node.shaclChips)) {
          chips = node.shaclChips;
        }
      } else if (Array.isArray(node.extractedProperties) && node.extractedProperties.length > 0) {
        chips = node.extractedProperties.map(function (ep) {
          return {
            label: ep.label || 'Property',
            value: ep.value || '',
            path: ep.path || '',
            extracted: true,
          };
        });
      }
      if (chips.length > 0) {
        chipsEl.style.display = '';
        var progKeySig = (state.cardFields && Array.isArray(state.cardFields.progressProperties))
          ? state.cardFields.progressProperties.join(',')
          : '';
        var chipsSig = JSON.stringify(chips) + '|' + progKeySig;
        if (article._renderedChipsSig !== chipsSig) {
          var chipHtml = [];
          var limit = Math.min(chips.length, 6);
          for (var ci = 0; ci < limit; ci++) {
            var c = chips[ci];
            if (!c) continue;
            var cLabel = c.label || c.name || '';
            var cVal = c.value != null ? String(c.value) : '';
            if (!cLabel && !cVal) continue;
            var pct = (lensMod && typeof lensMod.computeProgressChipPercent === 'function')
              ? lensMod.computeProgressChipPercent(c, state)
              : null;
            if (pct !== null && typeof pct === 'number') {
              chipHtml.push(
                '<span class="spatial-shacl-chip spatial-shacl-chip--progress" title="', escapeHtml(cLabel + ': ' + pct + '%'), '">',
                  cLabel ? ('<span class="spatial-shacl-chip-key">' + escapeHtml(cLabel) + '</span>') : '',
                  '<span class="spatial-chip-progress-track" role="progressbar" aria-valuenow="', pct, '" aria-valuemin="0" aria-valuemax="100">',
                    '<span class="spatial-chip-progress-fill" style="width:', pct, '%"></span>',
                  '</span>',
                  '<span class="spatial-shacl-chip-val">', pct, '%</span>',
                '</span>'
              );
            } else {
              chipHtml.push(
                '<span class="spatial-shacl-chip" title="', escapeHtml(cLabel + (cVal ? ': ' + cVal : '')), '">',
                  cLabel ? ('<span class="spatial-shacl-chip-key">' + escapeHtml(cLabel) + '</span>') : '',
                  cVal ? ('<span class="spatial-shacl-chip-val">' + escapeHtml(cVal) + '</span>') : '',
                '</span>'
              );
            }
          }
          chipsEl.innerHTML = chipHtml.join('');
          article._renderedChipsSig = chipsSig;
        }
      } else {
        chipsEl.style.display = 'none';
        if (article._renderedChipsSig) {
          chipsEl.innerHTML = '';
          article._renderedChipsSig = '';
        }
      }
    }

    // Markdown body & inline Markdown editor toggle
    var mdEl = article.querySelector('.spatial-node-markdown');
    var editorWrap = article.querySelector('.spatial-node-editor-wrap');
    var titleEditor = article.querySelector('.spatial-node-title-editor');
    if (mdEl) {
      var mdSig = (node.markdown || '')
        + '||' + (node.nodeType || '')
        + '||' + (node.file || '')
        + '||' + (node.subpath || '')
        + '||' + (node.url || '')
        + '||' + (node.imageSrc || '')
        + '||' + (node.mimeType || '')
        + '||' + (node.attachmentId || '')
        + '||' + (node.fileSize || 0)
        + '||' + (state._wikiMapVersion || 0);
      if (article._renderedMdSig !== mdSig) {
        mdEl.innerHTML = renderRichNodeMediaHtml(state, node);
        enhanceRenderedLinks(state, mdEl);
        article._renderedMdSig = mdSig;
      }
      mdEl.style.display = isEditing ? 'none' : '';
    }
    if (editorWrap) {
      editorWrap.style.display = isEditing ? '' : 'none';
    }
    if (titleEditor) {
      titleEditor.style.display = (isEditing && isEphemeral) ? '' : 'none';
    }

    // Back face: properties slot (mounted ONLY when showProperties is true on RDF cards so
    // canvas-property-flip.spec.ts:148 sees !querySelector('.spatial-node-properties') when unflipped!)
    var propSlot = article.querySelector('.spatial-node-properties-slot');
    if (propSlot) {
      if (isEphemeral) {
        propSlot.style.display = 'none';
        if (propSlot.innerHTML !== '') {
          propSlot.innerHTML = '';
          article._renderedPropSig = '';
        }
      } else {
        propSlot.style.display = '';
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
    }

    // Back face: editable Margin Notes (don't overwrite while user is typing inside it)
    var notesInput = article.querySelector('.spatial-node-margin-input');
    if (notesInput && document.activeElement !== notesInput) {
      var expectedNotes = node.marginNotes || '';
      if (notesInput.value !== expectedNotes) {
        notesInput.value = expectedNotes;
      }
    }

    // Back face: copyable IRI pill (RDF cards only) & Promote/Demote CTAs
    var iriRow = article.querySelector('.spatial-node-iri-row');
    var iriText = article.querySelector('.spatial-node-iri-text');
    var iriPill = article.querySelector('.spatial-node-iri-pill');
    if (iriRow) {
      iriRow.style.display = isEphemeral ? 'none' : '';
    }
    if (!isEphemeral && iriText && iriPill) {
      var iriVal = node.uri || node.id || '';
      if (iriText.textContent !== iriVal) {
        iriText.textContent = iriVal;
        iriPill.setAttribute('data-iri', iriVal);
      }
    }

    var demoteBtn = article.querySelector('.spatial-node-demote');
    var promoteCta = article.querySelector('.spatial-node-promote-cta');
    if (demoteBtn) demoteBtn.style.display = isEphemeral ? 'none' : '';
    if (promoteCta) promoteCta.style.display = isEphemeral ? '' : 'none';

    // Apply 3D flip face state
    applyCardFlipState(state, article, node.id, !!node.showProperties, !!opts.animateFlip, opts.onFlipSettled);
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
    if (el.dataset && el.dataset.renderKind === 'shape' && state && typeof state.getNode === 'function') {
      var node = state.getNode(nodeId);
      var svgHost = el.querySelector('.spatial-shape-svg-host');
      var vocabMod = getVocabMod();
      if (node && svgHost && vocabMod && typeof vocabMod.buildShapeSvgMarkup === 'function') {
        var styleObj = (node.style && typeof node.style === 'object') ? node.style : {};
        var shapeName = vocabMod.normalizeShapeName(node.shape);
        var w = width !== undefined ? width : (Number(node.width) || 192);
        var h = height !== undefined ? height : (Number(node.height) || 96);
        svgHost.innerHTML = vocabMod.buildShapeSvgMarkup(shapeName, w, h, {
          fill: styleObj.fill || undefined,
          border: styleObj.border || styleObj.stroke || resolveNodeColorCss(node.color, null) || undefined,
          borderStyle: styleObj.borderStyle || undefined,
        });
        el._renderedShapeSig = '';
      }
    }
  }

  /** Play the one-shot card entrance and always clean the class up afterwards. */
  function markNodeEntering(el) {
    el.classList.add('is-entering');
    var done = false;
    function clear() {
      if (done) return;
      done = true;
      el.classList.remove('is-entering');
      if (typeof el.removeEventListener === 'function') el.removeEventListener('animationend', onEnd);
    }
    function onEnd(e) {
      if (!e || e.target === el) clear();
    }
    el.addEventListener('animationend', onEnd);
    // Reduced-motion (no animation, so no animationend) and safety net.
    setTimeout(clear, 420);
  }

  /**
   * Incremental DOM reconciliation for all nodes (regular + embeds) + edges.
   */
  function renderAll(state, deps, options) {
    if (!state.layer) return;

    // Rebuild wiki-link title map (resolved server wikilinks + live canvas node titles)
    var nextWikiMap = {};
    var resolved = state.resolvedWikiLinks || {};
    var resolvedKeys = Object.keys(resolved);
    for (var ri = 0; ri < resolvedKeys.length; ri++) {
      var rk = resolvedKeys[ri];
      if (resolved[rk]) nextWikiMap[rk] = resolved[rk];
    }
    for (var ti = 0; ti < state.nodes.length; ti++) {
      var tn = state.nodes[ti];
      if (tn.title) {
        var lower = tn.title.toLowerCase();
        nextWikiMap[lower] = tn.id;
      }
    }
    var keys = Object.keys(nextWikiMap).map(function (k) { return k + '=' + nextWikiMap[k]; });
    var wikiSig = keys.sort().join('|');
    if (state._wikiMapSig !== wikiSig) {
      state._wikiMapSig = wikiSig;
      state._wikiMapVersion = (state._wikiMapVersion || 0) + 1;
    }
    state.wikiLinkTitleMap = nextWikiMap;

    // Compute collapsed branch descendants + collapsed frame children to hide cleanly
    var hiddenIds = getHiddenNodeIdsSafe(state);
    var resizeObserver = ensureNodeResizeObserver(state, deps);
    var onFlipSettled = (deps && deps.edges && typeof deps.edges.scheduleEdgeUpdate === 'function')
      ? function () {
        if (!state.mounted) return;
        deps.edges.scheduleEdgeUpdate(state, deps);
      }
      : null;

    var CULL_NODE_THRESHOLD = 40;
    var cullingActive = (state.cullingEnabled === true)
      || (state.cullingEnabled !== false && ((state.nodes && state.nodes.length > CULL_NODE_THRESHOLD) || !!state.forceCulling));
    var vpWorld = null;
    if (cullingActive && state.viewport) {
      var scale = (typeof state.scale === 'number' && state.scale > 0) ? state.scale : 1;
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

    function isNodeMustMount(n) {
      if (!n) return false;
      if (state.selectedNodeId === n.id || state.editingNodeId === n.id || state.nodeDragId === n.id || state.resizingNodeId === n.id) {
        return true;
      }
      if (state.selectedNodeIds && state.selectedNodeIds.has(n.id)) return true;
      if (!vpWorld) return true;
      var sizeCache = state.nodeSizeCache || {};
      var cached = sizeCache[n.id];
      var nw = (n.width !== undefined && n.width !== null) ? Number(n.width) : (cached ? cached.w : 260);
      var nh = (n.height !== undefined && n.height !== null) ? Number(n.height) : (cached ? cached.h : 160);
      var nx = Number(n.x || 0);
      var ny = Number(n.y || 0);
      return !(nx + nw < vpWorld.minX || nx > vpWorld.maxX || ny + nh < vpWorld.minY || ny > vpWorld.maxY);
    }

    // Cards that were not part of the board on the previous render get a short
    // entrance (see .spatial-node.is-entering). Tracked by id across the whole
    // document rather than by DOM presence, so cards re-mounted by off-screen
    // culling while panning never re-animate.
    var knownIds = state._knownNodeIds || null;
    var enteringBudget = 48;

    // Track active visible regular node IDs for orphan + off-screen culling
    var activeRegularIds = {};
    var totalRegularCount = 0;
    var mountedRegularCount = 0;
    var culledRegularCount = 0;
    if (!state.nodeSizeCache) state.nodeSizeCache = {};

    for (var i = 0; i < state.nodes.length; i++) {
      var node = state.nodes[i];
      if (node.nodeType === 'embed') continue;
      totalRegularCount++;

      var existingEl = state.nodeElements.get(node.id);
      if (cullingActive && !isNodeMustMount(node)) {
        culledRegularCount++;
        if (existingEl) {
          if (existingEl.offsetWidth && existingEl.offsetHeight) {
            state.nodeSizeCache[node.id] = { w: existingEl.offsetWidth, h: existingEl.offsetHeight };
          }
          cancelFlipPending(state, node.id);
          unobserveNodeElement(state, existingEl);
          if (existingEl.parentNode) existingEl.parentNode.removeChild(existingEl);
          state.nodeElements.delete(node.id);
        }
        continue;
      }

      activeRegularIds[node.id] = true;
      mountedRegularCount++;

      var desiredKind = getNodeRenderKind(node);
      var isNew = false;
      if (!existingEl || existingEl.parentNode !== state.layer || (existingEl.dataset && existingEl.dataset.renderKind && existingEl.dataset.renderKind !== desiredKind)) {
        if (existingEl) {
          cancelFlipPending(state, node.id);
          unobserveNodeElement(state, existingEl);
          if (existingEl.parentNode) existingEl.parentNode.removeChild(existingEl);
        }
        existingEl = createNodeElement(state, node);
        state.nodeElements.set(node.id, existingEl);
        state.layer.appendChild(existingEl);
        if (resizeObserver && typeof resizeObserver.observe === 'function') {
          try { resizeObserver.observe(existingEl); } catch (_) {}
        }
        isNew = true;
        if (knownIds && !knownIds.has(node.id) && enteringBudget > 0
          && existingEl.classList && typeof existingEl.addEventListener === 'function') {
          enteringBudget -= 1;
          markNodeEntering(existingEl);
        }
      }
      var animateThis = !isNew && options && options.animateFlipNodeId === node.id;
      updateNodeElement(state, existingEl, node, {
        animateFlip: animateThis,
        hiddenIds: hiddenIds,
        onFlipSettled: onFlipSettled,
        deps: deps,
        convoCallbacks: options && options.convoCallbacks ? options.convoCallbacks : null,
        portalCallbacks: options && options.portalCallbacks ? options.portalCallbacks : null,
      });
      if (existingEl.offsetWidth && existingEl.offsetHeight) {
        state.nodeSizeCache[node.id] = { w: existingEl.offsetWidth, h: existingEl.offsetHeight };
      }
    }

    if (!state.cullingStats) state.cullingStats = {};
    state.cullingStats.enabled = cullingActive;
    state.cullingStats.totalNodes = totalRegularCount;
    state.cullingStats.mountedNodes = mountedRegularCount;
    state.cullingStats.visibleNodes = mountedRegularCount;
    state.cullingStats.culledNodes = culledRegularCount;

    if (typeof Set === 'function') {
      var nextKnown = new Set();
      for (var ki = 0; ki < state.nodes.length; ki++) nextKnown.add(state.nodes[ki].id);
      state._knownNodeIds = nextKnown;
    }

    // Remove orphaned or culled regular node DOM elements tracked in nodeElements
    state.nodeElements.forEach(function (el, id) {
      if (!activeRegularIds[id]) {
        cancelFlipPending(state, id);
        unobserveNodeElement(state, el);
        if (el.parentNode) el.parentNode.removeChild(el);
        state.nodeElements.delete(id);
      }
    });

    // Hardened DOM sweep: remove any untracked or duplicate .spatial-node elements
    // in state.layer so undeletable ghost cards are structurally impossible.
    if (typeof state.layer.querySelectorAll === 'function') {
      var domNodes = state.layer.querySelectorAll('.spatial-node');
      for (var di = 0; di < domNodes.length; di++) {
        var domEl = domNodes[di];
        var domId = (domEl.dataset && domEl.dataset.nodeId)
          || (typeof domEl.getAttribute === 'function' ? domEl.getAttribute('data-node-id') : '');
        if (!domId || !activeRegularIds[domId] || state.nodeElements.get(domId) !== domEl) {
          unobserveNodeElement(state, domEl);
          if (domEl.parentNode) domEl.parentNode.removeChild(domEl);
        }
      }
    }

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
      var hasContent = state.nodes.length > 0 || (Array.isArray(state.frames) && state.frames.length > 0);
      hint.style.display = hasContent ? 'none' : '';
    }
  }

  function scheduleViewportCulling(state, deps) {
    if (!state || !state.mounted) return;
    var CULL_NODE_THRESHOLD = 40;
    var cullingActive = (state.cullingEnabled === true)
      || (state.cullingEnabled !== false && ((state.nodes && state.nodes.length > CULL_NODE_THRESHOLD) || !!state.forceCulling));
    if (!cullingActive) return;
    if (state.cullingRafId !== null) return;
    var raf = typeof requestAnimationFrame === 'function'
      ? requestAnimationFrame
      : function (cb) { return setTimeout(cb, 0); };
    state.cullingRafId = raf(function () {
      state.cullingRafId = null;
      if (!state.mounted) return;
      renderAll(state, deps, state._lastRenderOpts || {});
    });
  }

  var api = {
    WIKILINK_RE: WIKILINK_RE,
    FLIP_SAFETY_MS: FLIP_SAFETY_MS,
    SVG_X: SVG_X,
    SVG_PENCIL: SVG_PENCIL,
    escapeHtml: escapeHtml,
    findWikilinkContext: findWikilinkContext,
    buildWikilinkInsert: buildWikilinkInsert,
    renderMarkdown: renderMarkdown,
    enhanceRenderedLinks: enhanceRenderedLinks,
    buildPropertyTable: buildPropertyTable,
    cancelFlipPending: cancelFlipPending,
    applyCardFlipState: applyCardFlipState,
    ensureNodeResizeObserver: ensureNodeResizeObserver,
    unobserveNodeElement: unobserveNodeElement,
    disconnectNodeResizeObserver: disconnectNodeResizeObserver,
    createNodeElement: createNodeElement,
    updateNodeElement: updateNodeElement,
    updateNodePositionFast: updateNodePositionFast,
    updateNodeSizeFast: updateNodeSizeFast,
    renderAll: renderAll,
    scheduleViewportCulling: scheduleViewportCulling,
  };

  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.nodes = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
