/**
 * SemPKM Markdown Rendering Module
 *
 * Client-side Markdown rendering using marked.js with syntax-highlighted
 * code blocks via highlight.js and XSS sanitization via DOMPurify.
 * Provides renderMarkdownBody() for the read-only object view.
 */
(function () {
  'use strict';

  window.SemPKM = window.SemPKM || {};

  var _marked = null;
  var _wikilinkResolveCache = {};

  function _escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function _isWikilinkIri(value) {
    return /^(?:https?:\/\/|urn:)/i.test(String(value || '').trim());
  }

  /**
   * Parse the inner content of a `[[...]]` wikilink token.
   *
   * Supports:
   *   - `[[Title]]` -> { iri: '', title: 'Title', display: 'Title' }
   *   - `[[Title|Alias]]` -> { iri: '', title: 'Title', display: 'Alias' }
   *   - `[[Title#Heading]]` -> { iri: '', title: 'Title', display: 'Title#Heading' }
   *   - `[[Title#Heading|Alias]]` -> { iri: '', title: 'Title', display: 'Alias' }
   *   - `[[iri|Title]]` -> { iri: 'iri', title: 'Title', display: 'Title' }
   *   - `[[iri]]` -> { iri: 'iri', title: 'iri', display: 'iri' }
   *
   * @param {string} inner - Text between `[[` and `]]`
   * @returns {{ iri: string, title: string, display: string } | null}
   */
  function parseWikilinkToken(inner) {
    if (typeof inner !== 'string') return null;
    var trimmed = inner.trim();
    if (!trimmed || trimmed.indexOf('[') !== -1 || trimmed.indexOf(']') !== -1) {
      return null;
    }

    var pipeIdx = trimmed.indexOf('|');
    var rawTarget = (pipeIdx !== -1 ? trimmed.slice(0, pipeIdx) : trimmed).trim();
    var rawAlias = (pipeIdx !== -1 ? trimmed.slice(pipeIdx + 1) : '').trim();
    if (!rawTarget) return null;

    if (_isWikilinkIri(rawTarget)) {
      var iriDisplay = rawAlias || rawTarget;
      return {
        iri: rawTarget,
        title: iriDisplay,
        display: iriDisplay
      };
    }

    var hashIdx = rawTarget.indexOf('#');
    var targetTitle = (hashIdx !== -1 ? rawTarget.slice(0, hashIdx) : rawTarget).trim();
    if (!targetTitle) return null;

    return {
      iri: '',
      title: targetTitle,
      display: rawAlias || rawTarget
    };
  }

  /**
   * Marked inline extension converting `[[Title]]`, `[[Title|Alias]]`,
   * `[[Title#Heading]]`, and `[[iri|Title]]` into clickable `.sempkm-wikilink`
   * anchors while leaving `![[embeds]]`, inline code, and fenced code blocks untouched.
   */
  function _createWikilinkExtension() {
    return {
      name: 'sempkmWikilink',
      level: 'inline',
      start: function (src) {
        var m = src.match(/!?\[\[/);
        return m ? m.index : undefined;
      },
      tokenizer: function (src) {
        // Leave image embeds `![[...]]` untouched as plain text
        var embedMatch = src.match(/^!\[\[[^\]\n]+\]\]/);
        if (embedMatch) {
          return {
            type: 'text',
            raw: embedMatch[0],
            text: embedMatch[0]
          };
        }

        var match = src.match(/^\[\[([^\]\n]+)\]\]/);
        if (!match) return undefined;

        var parsed = parseWikilinkToken(match[1]);
        if (!parsed) return undefined;

        return {
          type: 'sempkmWikilink',
          raw: match[0],
          iri: parsed.iri,
          title: parsed.title,
          display: parsed.display
        };
      },
      renderer: function (token) {
        var displayHtml = _escapeHtml(token.display || token.title || token.iri);
        var titleAttr = _escapeHtml(token.title || token.display || token.iri);
        if (token.iri) {
          var iriAttr = _escapeHtml(token.iri);
          return '<a href="#" class="sempkm-wikilink" data-wikilink-iri="' + iriAttr +
            '" data-wikilink-title="' + titleAttr + '">' + displayHtml + '</a>';
        }
        return '<a href="#" class="sempkm-wikilink" data-wikilink-title="' + titleAttr +
          '">' + displayHtml + '</a>';
      }
    };
  }

  /**
   * Lazily initialize the Marked instance with highlight.js integration and
   * SemPKM [[wikilink]] inline support.
   * Returns null if marked is not yet loaded.
   */
  function getMarked() {
    if (_marked) return _marked;

    if (typeof globalThis.marked === 'undefined') {
      return null;
    }

    var Marked = globalThis.marked.Marked;
    if (typeof Marked !== 'function') {
      return null;
    }

    if (typeof globalThis.markedHighlight !== 'undefined' &&
        typeof globalThis.markedHighlight.markedHighlight === 'function') {
      var markedHighlight = globalThis.markedHighlight.markedHighlight;
      _marked = new Marked(
        markedHighlight({
          emptyLangClass: 'hljs',
          langPrefix: 'hljs language-',
          highlight: function (code, lang) {
            if (typeof hljs === 'undefined') return code;
            var language = hljs.getLanguage(lang) ? lang : 'plaintext';
            return hljs.highlight(code, { language: language }).value;
          }
        })
      );
    } else {
      _marked = new Marked();
    }

    _marked.use({ extensions: [_createWikilinkExtension()] });
    return _marked;
  }

  var MAX_EMBED_DEPTH = 3;
  var _IMAGE_EXT_RE = /\.(png|jpe?g|gif|webp|svg|bmp|ico)$/i;
  var _activeCreatePopover = null;
  var _activeCreateAnchor = null;

  function _sanitizeHtml(rawHtml) {
    if (typeof DOMPurify !== 'undefined' && typeof DOMPurify.sanitize === 'function') {
      return DOMPurify.sanitize(rawHtml, {
        ADD_ATTR: ['data-wikilink-iri', 'data-wikilink-title']
      });
    }
    return rawHtml;
  }

  function _sanitizeEmbedHtml(rawHtml) {
    if (typeof DOMPurify !== 'undefined' && typeof DOMPurify.sanitize === 'function') {
      return DOMPurify.sanitize(rawHtml, {
        ADD_ATTR: [
          'data-action',
          'data-iri',
          'data-label',
          'data-title',
          'data-source-iri',
          'data-embed-iri',
          'data-embed-depth',
          'data-embed-visited',
          'data-embed-guard',
          'data-embed-status',
          'data-testid',
          'data-lucide',
          'hidden'
        ]
      });
    }
    return rawHtml;
  }

  function _getSourceIri(el) {
    if (!el || typeof el.closest !== 'function') return '';
    var tab = el.closest('.object-tab');
    return tab && tab.dataset ? (tab.dataset.objectIri || '') : '';
  }

  function dismissWikilinkCreatePopover() {
    if (_activeCreatePopover && _activeCreatePopover.parentNode) {
      _activeCreatePopover.parentNode.removeChild(_activeCreatePopover);
    }
    _activeCreatePopover = null;
    _activeCreateAnchor = null;
  }

  function _showCreateNotePopover(anchorEl, title) {
    if (typeof document === 'undefined' || typeof document.createElement !== 'function' || !document.body) {
      return;
    }
    dismissWikilinkCreatePopover();

    var pop = document.createElement('div');
    pop.className = 'sempkm-wikilink-create-popover';
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Create note for unresolved wikilink');
    pop.setAttribute('data-testid', 'wikilink-create-popover');

    var msg = document.createElement('div');
    msg.className = 'sempkm-wikilink-create-msg';
    msg.textContent = 'Note "' + title + '" does not exist yet.';

    var actions = document.createElement('div');
    actions.className = 'sempkm-wikilink-create-actions';

    var createBtn = document.createElement('button');
    createBtn.type = 'button';
    createBtn.className = 'sempkm-wikilink-create-btn';
    createBtn.setAttribute('data-action', 'create-note-from-wikilink');
    createBtn.setAttribute('data-title', title);
    createBtn.setAttribute('data-source-iri', _getSourceIri(anchorEl));
    createBtn.setAttribute('data-testid', 'wikilink-create-note-btn');
    createBtn.textContent = 'Create Note';

    var dismissBtn = document.createElement('button');
    dismissBtn.type = 'button';
    dismissBtn.className = 'sempkm-wikilink-dismiss-btn';
    dismissBtn.setAttribute('data-action', 'dismiss-wikilink-create-popover');
    dismissBtn.textContent = 'Dismiss';

    actions.appendChild(createBtn);
    actions.appendChild(dismissBtn);
    pop.appendChild(msg);
    pop.appendChild(actions);
    document.body.appendChild(pop);

    _activeCreatePopover = pop;
    _activeCreateAnchor = anchorEl;

    if (typeof anchorEl.getBoundingClientRect === 'function') {
      var rect = anchorEl.getBoundingClientRect();
      var left = Math.max(8, Math.min(rect.left, (window.innerWidth || 1024) - 280));
      var top = rect.bottom + 6;
      if (top + 90 > (window.innerHeight || 768) && rect.top - 90 > 8) {
        top = rect.top - 90;
      }
      pop.style.left = Math.round(left) + 'px';
      pop.style.top = Math.round(top) + 'px';
    }
  }

  function createNoteFromWikilink(triggerEl) {
    if (!triggerEl) return Promise.resolve(null);
    var title = (triggerEl.getAttribute('data-title') || '').trim();
    var sourceIri = (triggerEl.getAttribute('data-source-iri') || '').trim() || _getSourceIri(triggerEl);
    if (!title) return Promise.resolve(null);

    var fetchFn = (window.SemPKM && window.SemPKM.apiFetch) || window.apiFetch || window.fetch;
    if (typeof fetchFn !== 'function') return Promise.resolve(null);

    triggerEl.disabled = true;
    return Promise.resolve(fetchFn('/browser/wikilinks/create-note', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: title, source_iri: sourceIri || '' }),
      silent: true
    }))
      .then(function (resp) { return resp && resp.ok ? resp.json() : null; })
      .then(function (data) {
        triggerEl.disabled = false;
        if (!data || !data.iri) return null;

        var key = title.toLowerCase();
        _wikilinkResolveCache[key] = { iri: data.iri, title: data.title || title };

        if (_activeCreateAnchor) {
          _activeCreateAnchor.setAttribute('data-wikilink-iri', data.iri);
          if (_activeCreateAnchor.classList) {
            _activeCreateAnchor.classList.remove('is-unresolved');
            _activeCreateAnchor.classList.add('is-resolved');
          }
          _activeCreateAnchor.removeAttribute('title');
        }
        if (typeof document !== 'undefined' && document.querySelectorAll) {
          document.querySelectorAll('a.sempkm-wikilink[data-wikilink-title]').forEach(function (a) {
            if ((a.getAttribute('data-wikilink-title') || '').trim().toLowerCase() === key) {
              a.setAttribute('data-wikilink-iri', data.iri);
              a.classList.remove('is-unresolved');
              a.classList.add('is-resolved');
              a.removeAttribute('title');
            }
          });
        }

        // If triggered from a missing ![[embed]] card, re-hydrate that embed card
        var missingEmbed = (typeof triggerEl.closest === 'function')
          ? triggerEl.closest('.sempkm-embed-slot')
          : null;
        if (missingEmbed) {
          missingEmbed.setAttribute('data-embed-iri', data.iri);
          _loadEmbedSlot(missingEmbed, { iri: data.iri, title: data.title || title }, {
            sourceIri: sourceIri,
            depth: 0,
            visited: sourceIri ? [sourceIri] : [],
            visitedTitles: []
          });
        }

        dismissWikilinkCreatePopover();
        if (window.SemPKM && typeof window.SemPKM.refreshNavTree === 'function') {
          window.SemPKM.refreshNavTree();
        }
        if (sourceIri && window.SemPKM && typeof window.SemPKM.refreshRightPaneSection === 'function') {
          window.SemPKM.refreshRightPaneSection(sourceIri, 'relations');
        }
        if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
          window.SemPKM.showToast((data.created ? 'Created Note: ' : 'Opened Note: ') + (data.title || title));
        }
        if (window.SemPKM && typeof window.SemPKM.openTab === 'function' && !missingEmbed) {
          window.SemPKM.openTab(data.iri, data.title || title);
        }
        return data;
      })
      .catch(function (err) {
        triggerEl.disabled = false;
        if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
          window.SemPKM.showToast('Could not create note: ' + title);
        }
        return null;
      });
  }

  function _resolveWikilinksInContainer(rootEl) {
    if (!rootEl || typeof rootEl.querySelectorAll !== 'function') return;
    var anchors = rootEl.querySelectorAll('a.sempkm-wikilink[data-wikilink-title]:not([data-wikilink-iri])');
    if (!anchors || !anchors.length) return;

    var fetchFn = (window.SemPKM && window.SemPKM.apiFetch) || window.apiFetch || window.fetch;
    if (typeof fetchFn !== 'function') return;

    var titles = [];
    var seen = {};
    anchors.forEach(function (a) {
      var title = (a.getAttribute('data-wikilink-title') || '').trim();
      if (!title) return;
      var key = title.toLowerCase();
      if (_wikilinkResolveCache[key] && _wikilinkResolveCache[key].iri) {
        a.setAttribute('data-wikilink-iri', _wikilinkResolveCache[key].iri);
        a.classList.add('is-resolved');
        return;
      }
      if (!seen[key]) {
        seen[key] = true;
        titles.push(title);
      }
    });

    if (!titles.length) return;

    Promise.resolve(fetchFn('/api/canvas/resolve-wikilinks', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ titles: titles }),
      silent: true
    }))
      .then(function (resp) { return resp && resp.ok ? resp.json() : null; })
      .catch(function () { return null; })
      .then(function (data) {
        if (!data || !data.resolved) return;
        var resolvedMap = {};
        Object.keys(data.resolved).forEach(function (k) {
          var iri = data.resolved[k];
          if (iri) {
            var low = k.trim().toLowerCase();
            _wikilinkResolveCache[low] = { iri: iri, title: k };
            resolvedMap[low] = iri;
          }
        });
        anchors.forEach(function (a) {
          var title = (a.getAttribute('data-wikilink-title') || '').trim();
          var iri = resolvedMap[title.toLowerCase()];
          if (iri) {
            a.setAttribute('data-wikilink-iri', iri);
            a.classList.remove('is-unresolved');
            a.classList.add('is-resolved');
          } else if (!a.getAttribute('data-wikilink-iri')) {
            a.classList.add('is-unresolved');
            a.setAttribute('title', 'Unresolved link "' + title + '" — click to create note');
          }
        });
      });
  }

  function _renderGuardCard(slotEl, reason, message) {
    if (!slotEl) return;
    slotEl.innerHTML = '';
    var card = document.createElement('div');
    card.className = 'sempkm-embed sempkm-embed--guarded';
    card.setAttribute('data-embed-guard', reason);
    card.setAttribute('data-testid', 'sempkm-embed-guard');
    var msg = document.createElement('div');
    msg.className = 'sempkm-embed-guard-msg';
    msg.textContent = message;
    card.appendChild(msg);
    slotEl.appendChild(card);
  }

  function _loadEmbedSlot(slotEl, parsed, state) {
    var depth = state.depth;
    var visited = state.visited;
    var visitedTitles = state.visitedTitles;

    if (depth >= MAX_EMBED_DEPTH) {
      _renderGuardCard(slotEl, 'max_depth', 'Maximum embed depth (' + MAX_EMBED_DEPTH + ') reached.');
      return;
    }

    var targetIri = (parsed.iri || '').trim();
    var targetTitle = (parsed.title || '').trim();
    var lowerTitle = targetTitle.toLowerCase();

    if ((targetIri && visited.indexOf(targetIri) !== -1) ||
        (lowerTitle && visitedTitles.indexOf(lowerTitle) !== -1)) {
      _renderGuardCard(
        slotEl,
        'cycle',
        'Circular embed blocked: ' + (targetTitle || targetIri)
      );
      return;
    }

    var fetchFn = (window.SemPKM && window.SemPKM.apiFetch) || window.apiFetch || window.fetch;
    if (typeof fetchFn !== 'function') return;

    var params = [];
    if (targetIri) params.push('iri=' + encodeURIComponent(targetIri));
    if (targetTitle) params.push('title=' + encodeURIComponent(targetTitle));
    params.push('depth=' + encodeURIComponent(String(depth)));
    if (visited.length) params.push('visited=' + encodeURIComponent(visited.join(',')));
    if (state.sourceIri) params.push('source_iri=' + encodeURIComponent(state.sourceIri));

    Promise.resolve(fetchFn('/browser/embed/note?' + params.join('&'), {
      credentials: 'same-origin',
      silent: true
    }))
      .then(function (resp) {
        if (!resp || !resp.ok) {
          throw new Error('HTTP ' + (resp ? resp.status : 'error'));
        }
        return resp.text();
      })
      .then(function (html) {
        slotEl.innerHTML = _sanitizeEmbedHtml(html);
        if (window.lucide && typeof window.lucide.createIcons === 'function') {
          window.lucide.createIcons({ root: slotEl });
        }

        var mdSrcEl = slotEl.querySelector('.sempkm-embed-md');
        var bodyEl = slotEl.querySelector('.sempkm-embed-body');
        if (mdSrcEl && bodyEl) {
          var rawMd = mdSrcEl.textContent || '';
          var safeBodyHtml = window.SemPKM.renderMarkdownToHtml(rawMd);
          if (safeBodyHtml === null) {
            bodyEl.textContent = rawMd;
          } else {
            bodyEl.innerHTML = safeBodyHtml;
            decorateCallouts(bodyEl);
            _resolveWikilinksInContainer(bodyEl);
          }

          var resolvedEl = slotEl.querySelector('.sempkm-embed--resolved');
          var nextIri = (resolvedEl && resolvedEl.getAttribute('data-embed-iri')) || targetIri;
          var nextVisited = visited.slice();
          if (nextIri && nextVisited.indexOf(nextIri) === -1) nextVisited.push(nextIri);
          var nextTitles = visitedTitles.slice();
          if (lowerTitle && nextTitles.indexOf(lowerTitle) === -1) nextTitles.push(lowerTitle);

          hydrateEmbeds(bodyEl, {
            sourceIri: nextIri,
            depth: depth + 1,
            visited: nextVisited,
            visitedTitles: nextTitles
          });
        }
      })
      .catch(function () {
        _renderGuardCard(slotEl, 'error', 'Could not load embedded note: ' + (targetTitle || targetIri));
      });
  }

  function hydrateEmbeds(rootEl, opts) {
    if (!rootEl || typeof document === 'undefined' || typeof document.createElement !== 'function') {
      return;
    }
    var options = opts || {};
    var depth = typeof options.depth === 'number' ? options.depth : 0;
    var sourceIri = options.sourceIri || _getSourceIri(rootEl) || '';
    var visited = Array.isArray(options.visited) ? options.visited.slice() : [];
    if (sourceIri && visited.indexOf(sourceIri) === -1) {
      visited.push(sourceIri);
    }
    var visitedTitles = Array.isArray(options.visitedTitles) ? options.visitedTitles.slice() : [];

    // Collect text nodes outside code/pre/links/existing embeds
    var textNodes = [];
    if (typeof document.createTreeWalker === 'function') {
      var showText = (typeof NodeFilter !== 'undefined' && NodeFilter.SHOW_TEXT) ? NodeFilter.SHOW_TEXT : 4;
      var walker = document.createTreeWalker(rootEl, showText, null);
      var node;
      while ((node = walker.nextNode())) {
        if (!node.nodeValue || node.nodeValue.indexOf('![[') === -1) continue;
        var parent = node.parentNode;
        var skip = false;
        while (parent && parent !== rootEl) {
          var tag = parent.tagName ? parent.tagName.toUpperCase() : '';
          if (tag === 'CODE' || tag === 'PRE' || tag === 'A' || tag === 'SCRIPT' || tag === 'STYLE' ||
              (parent.classList && parent.classList.contains('sempkm-embed'))) {
            skip = true;
            break;
          }
          parent = parent.parentNode;
        }
        if (!skip) textNodes.push(node);
      }
    }

    var embedPattern = /!\[\[([^\]\n]+)\]\]/g;
    textNodes.forEach(function (textNode) {
      var val = textNode.nodeValue || '';
      embedPattern.lastIndex = 0;
      var match;
      var lastIndex = 0;
      var frag = document.createDocumentFragment();
      var replaced = false;

      while ((match = embedPattern.exec(val)) !== null) {
        var inner = (match[1] || '').trim();
        var parsed = parseWikilinkToken(inner);
        if (!parsed || _IMAGE_EXT_RE.test(parsed.title || '')) {
          continue;
        }
        replaced = true;
        if (match.index > lastIndex) {
          frag.appendChild(document.createTextNode(val.slice(lastIndex, match.index)));
        }
        var slot = document.createElement('div');
        slot.className = 'sempkm-embed-slot';
        slot.setAttribute('data-embed-title', parsed.title || '');
        if (parsed.iri) slot.setAttribute('data-embed-iri', parsed.iri);
        slot.textContent = 'Loading "' + (parsed.display || parsed.title || parsed.iri) + '"…';
        frag.appendChild(slot);
        _loadEmbedSlot(slot, parsed, {
          sourceIri: sourceIri,
          depth: depth,
          visited: visited,
          visitedTitles: visitedTitles
        });
        lastIndex = match.index + match[0].length;
      }

      if (replaced && textNode.parentNode) {
        if (lastIndex < val.length) {
          frag.appendChild(document.createTextNode(val.slice(lastIndex)));
        }
        textNode.parentNode.replaceChild(frag, textNode);
      }
    });
  }

  function _resolveWikilinkTitle(title) {
    var key = String(title || '').trim().toLowerCase();
    if (!key) return Promise.resolve(null);
    if (_wikilinkResolveCache[key]) {
      return Promise.resolve(_wikilinkResolveCache[key]);
    }

    var fetchFn = (window.SemPKM && window.SemPKM.apiFetch) || window.apiFetch || window.fetch;
    if (typeof fetchFn !== 'function') {
      return Promise.resolve(null);
    }

    var suggestUrl = '/api/objects/suggest?q=' + encodeURIComponent(title) + '&limit=10';
    return Promise.resolve(fetchFn(suggestUrl, { credentials: 'same-origin', silent: true }))
      .then(function (resp) { return resp && resp.ok ? resp.json() : []; })
      .catch(function () { return []; })
      .then(function (items) {
        if (Array.isArray(items) && items.length > 0) {
          for (var i = 0; i < items.length; i++) {
            var item = items[i];
            if (item && item.iri && String(item.title || '').trim().toLowerCase() === key) {
              var found = { iri: item.iri, title: item.title || title };
              _wikilinkResolveCache[key] = found;
              return found;
            }
          }
        }
        // Fallback to exact RDF label lookup via canvas resolve-wikilinks endpoint
        return Promise.resolve(fetchFn('/api/canvas/resolve-wikilinks', {
          method: 'POST',
          credentials: 'same-origin',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ titles: [title] }),
          silent: true
        }))
          .then(function (resp) { return resp && resp.ok ? resp.json() : null; })
          .catch(function () { return null; })
          .then(function (data) {
            var iri = data && data.resolved ? data.resolved[title] : null;
            if (iri) {
              var resolved = { iri: iri, title: title };
              _wikilinkResolveCache[key] = resolved;
              return resolved;
            }
            return null;
          });
      });
  }

  function _installWikilinkClickHandler() {
    if (typeof document === 'undefined' || !document.addEventListener) return;
    if (window.SemPKM._wikilinkClickInit) return;
    window.SemPKM._wikilinkClickInit = true;

    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' && _activeCreatePopover) {
        dismissWikilinkCreatePopover();
      }
    });

    document.addEventListener('click', function (e) {
      if (!e.target || typeof e.target.closest !== 'function') return;
      if (_activeCreatePopover && !_activeCreatePopover.contains(e.target) && !e.target.closest('a.sempkm-wikilink')) {
        dismissWikilinkCreatePopover();
      }
      var link = e.target.closest('a.sempkm-wikilink');
      if (!link) return;
      e.preventDefault();

      var openTab = window.SemPKM && typeof window.SemPKM.openTab === 'function'
        ? window.SemPKM.openTab
        : null;
      var directIri = link.getAttribute('data-wikilink-iri') || '';
      var title = link.getAttribute('data-wikilink-title') || (link.textContent || '').trim();

      if (directIri) {
        dismissWikilinkCreatePopover();
        if (openTab) openTab(directIri, title || directIri);
        return;
      }

      if (!title || link.classList.contains('is-resolving')) return;
      link.classList.add('is-resolving');
      _resolveWikilinkTitle(title)
        .then(function (match) {
          link.classList.remove('is-resolving');
          if (match && match.iri) {
            link.setAttribute('data-wikilink-iri', match.iri);
            if (link.classList) {
              link.classList.remove('is-unresolved');
              link.classList.add('is-resolved');
            }
            dismissWikilinkCreatePopover();
            if (openTab) openTab(match.iri, match.title || title);
          } else {
            if (link.classList) link.classList.add('is-unresolved');
            if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
              window.SemPKM.showToast('Object not found: ' + title);
            }
            _showCreateNotePopover(link, title);
          }
        })
        .catch(function () {
          link.classList.remove('is-resolving');
          if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
            window.SemPKM.showToast('Could not open wikilink: ' + title);
          }
        });
    });
  }

  _installWikilinkClickHandler();

  window.SemPKM.parseWikilinkToken = parseWikilinkToken;
  window.SemPKM.createNoteFromWikilink = createNoteFromWikilink;
  window.SemPKM.dismissWikilinkCreatePopover = dismissWikilinkCreatePopover;
  window.SemPKM.hydrateEmbeds = hydrateEmbeds;

  // ── Callouts: blockquotes that open with a bold label become Bootstrap-style
  //    alerts. Warning/Important/Caution/Danger -> red with "!", Tip/Example ->
  //    green with a lightbulb, any other labelled quote (Note, ...) -> blue info.
  var CALLOUT_ICONS = {
    warning: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="12" y1="7" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
    tip: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 18h6"/><path d="M10 22h4"/><path d="M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.3 1 2.3h6c0-1 .4-1.8 1-2.3A7 7 0 0 0 12 2z"/></svg>',
    note: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><line x1="12" y1="11" x2="12" y2="17"/><line x1="12" y1="7" x2="12.01" y2="7"/></svg>'
  };
  function decorateCallouts(root) {
    if (!root || !root.querySelectorAll) return;
    root.querySelectorAll('blockquote').forEach(function (bq) {
      if (bq.classList.contains('callout')) return;
      var first = bq.firstElementChild;
      var strong = first && first.tagName === 'P' ? first.firstElementChild : null;
      if (!strong || strong.tagName !== 'STRONG' || strong !== first.firstChild) return;
      var label = (strong.textContent || '').trim().replace(/[:.!]$/, '');
      var kind = /^(warning|important|caution|danger)/i.test(label) ? 'warning'
               : /^(tip|example)/i.test(label) ? 'tip' : 'note';
      bq.classList.add('callout', 'callout-' + kind);
      var icon = document.createElement('span');
      icon.className = 'callout-icon';
      icon.innerHTML = CALLOUT_ICONS[kind];
      bq.insertBefore(icon, bq.firstChild);
    });
  }

  window.SemPKM.decorateCallouts = decorateCallouts;

  /**
   * Render a Markdown string into sanitized HTML (including [[wikilinks]]).
   * Returns null if marked is not yet loaded.
   *
   * @param {string} rawText - Raw Markdown text
   * @returns {string|null} Sanitized HTML string, or null if marked unavailable
   */
  window.SemPKM.renderMarkdownToHtml = function (rawText) {
    rawText = rawText || '';
    if (!rawText.trim()) return '';
    var md = getMarked();
    if (!md) return null;
    var rawHtml = md.parse(rawText);
    return _sanitizeHtml(rawHtml);
  };

  /**
   * Render a Markdown string into a target element.
   *
   * @param {string} rawText  - Raw Markdown text
   * @param {string} targetId - ID of the element to receive rendered HTML
   */
  window.SemPKM.renderMarkdownText = function (rawText, targetId, opts) {
    var target = document.getElementById(targetId);
    if (!target) return;

    rawText = rawText || '';
    if (!rawText.trim()) {
      target.innerHTML = '';
      return;
    }

    var safeHtml = window.SemPKM.renderMarkdownToHtml(rawText);
    if (safeHtml === null) {
      // Fallback: show raw text if libraries not loaded
      target.textContent = rawText;
      return;
    }

    target.innerHTML = safeHtml;
    _resolveWikilinksInContainer(target);
    hydrateEmbeds(target, opts);
  };

  /**
   * Render Markdown from a source element into a target element.
   *
   * @param {string} sourceId - ID of the element containing raw Markdown text
   *                            (e.g., a <script type="text/plain"> or <template>)
   * @param {string} targetId - ID of the element to receive rendered HTML
   * @param {Object} [opts]   - Optional rendering options ({ sourceIri, depth, visited })
   */
  window.SemPKM.renderMarkdownBody = function (sourceId, targetId, opts) {
    var source = document.getElementById(sourceId);
    var target = document.getElementById(targetId);
    if (!source || !target) return;

    window.SemPKM.renderMarkdownText(source.textContent || '', targetId, opts);
  };

  /**
   * Render Markdown carried as a JSON string in a
   * <script type="application/json"> element. Unlike text/plain sources,
   * JSON-encoded text survives HTML autoescaping byte-for-byte, so
   * code blocks containing < > & render exactly as authored.
   *
   * @param {string} sourceId - ID of the <script type="application/json"> element
   * @param {string} targetId - ID of the element to receive rendered HTML
   */
  window.SemPKM.renderMarkdownJson = function (sourceId, targetId) {
    var source = document.getElementById(sourceId);
    var target = document.getElementById(targetId);
    if (!source || !target) return;

    var rawText = '';
    try {
      rawText = JSON.parse(source.textContent || '""');
    } catch (e) {
      rawText = source.textContent || '';
    }
    if (typeof rawText !== 'string') rawText = String(rawText);
    window.SemPKM.renderMarkdownText(rawText, targetId);
    decorateCallouts(target);
  };

  /**
   * Fetch Markdown from a URL and render it into a target element.
   *
   * @param {string} url      - URL to fetch raw Markdown from (e.g. '/docs/guide/01-what-is-sempkm.md')
   * @param {string} targetId - ID of the element to receive rendered HTML
   */
  window.SemPKM.renderMarkdownFromUrl = function (url, targetId) {
    var target = document.getElementById(targetId);
    if (!target) return;

    target.innerHTML = '<p class="docs-loading">Loading...</p>';

    apiFetch(url, { silent: true })
      .then(function (response) { return response.text(); })
      .then(function (rawText) {
        var rawHtml = window.SemPKM.renderMarkdownToHtml(rawText);
        if (rawHtml === null) {
          // Fallback: show raw text if CDN not loaded
          target.textContent = rawText;
          return;
        }
        target.innerHTML = rawHtml;
        decorateCallouts(target);

        // Rebase relative image paths against the fetch URL so they resolve
        // correctly when the page URL differs (e.g. /guide/ vs /docs/guide/).
        var baseUrl = url.substring(0, url.lastIndexOf('/') + 1);
        target.querySelectorAll('img').forEach(function (img) {
          var src = img.getAttribute('src');
          if (src && !src.startsWith('/') && !src.startsWith('http')) {
            img.setAttribute('src', baseUrl + src);
          }
        });

        // Rewrite relative .md links to use the /guide/ route with htmx
        // so prev/next chapter navigation works without a full page reload.
        target.querySelectorAll('a').forEach(function (a) {
          var href = a.getAttribute('href');
          if (href && href.endsWith('.md') && !href.startsWith('/') && !href.startsWith('http')) {
            a.setAttribute('href', '/guide/' + href);
            a.setAttribute('hx-get', '/guide/' + href);
            a.setAttribute('hx-target', '#app-content');
            a.setAttribute('hx-swap', 'innerHTML');
            a.setAttribute('hx-push-url', 'true');
            htmx.process(a);
          }
        });
      })
      .catch(function () {
        target.innerHTML = '<p class="docs-error">Failed to load document.</p>';
      });
  };

})();
