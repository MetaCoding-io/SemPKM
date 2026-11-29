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

  function _sanitizeHtml(rawHtml) {
    if (typeof DOMPurify !== 'undefined' && typeof DOMPurify.sanitize === 'function') {
      return DOMPurify.sanitize(rawHtml, {
        ADD_ATTR: ['data-wikilink-iri', 'data-wikilink-title']
      });
    }
    return rawHtml;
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

    document.addEventListener('click', function (e) {
      if (!e.target || typeof e.target.closest !== 'function') return;
      var link = e.target.closest('a.sempkm-wikilink');
      if (!link) return;
      e.preventDefault();

      var openTab = window.SemPKM && typeof window.SemPKM.openTab === 'function'
        ? window.SemPKM.openTab
        : null;
      var directIri = link.getAttribute('data-wikilink-iri') || '';
      var title = link.getAttribute('data-wikilink-title') || (link.textContent || '').trim();

      if (directIri) {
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
            if (openTab) openTab(match.iri, match.title || title);
          } else if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
            window.SemPKM.showToast('Object not found: ' + title);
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
  window.SemPKM.renderMarkdownText = function (rawText, targetId) {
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
  };

  /**
   * Render Markdown from a source element into a target element.
   *
   * @param {string} sourceId - ID of the element containing raw Markdown text
   *                            (e.g., a <script type="text/plain"> or <template>)
   * @param {string} targetId - ID of the element to receive rendered HTML
   */
  window.SemPKM.renderMarkdownBody = function (sourceId, targetId) {
    var source = document.getElementById(sourceId);
    var target = document.getElementById(targetId);
    if (!source || !target) return;

    window.SemPKM.renderMarkdownText(source.textContent || '', targetId);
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
