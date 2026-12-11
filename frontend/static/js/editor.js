/**
 * SemPKM CodeMirror 6 Markdown Editor
 *
 * Uses the locally vendored CodeMirror bundle (window.CM_Markdown) which is
 * loaded via script tag or lazy-loaded via window.SemPKM.lazyLoad.ensureCodeMirror().
 * Configured as a clean distraction-free writing surface (hidden IDE gutters/line
 * numbers by default, line wrapping, editorial reading measure) while preserving
 * Markdown syntax highlighting, formatting shortcuts, Ctrl+S save, and dirty tracking.
 */

var _editorTheme = null;

function _getCM() {
  return window.CM_Markdown || null;
}

/**
 * Build the unified CM6 writing-surface theme lazily once CM_Markdown is available.
 * Auto-adapts to light/dark themes via CSS custom properties.
 */
function _getEditorTheme(EditorView) {
  if (_editorTheme) return _editorTheme;
  _editorTheme = EditorView.theme({
    '&': {
      backgroundColor: 'var(--color-surface)',
      color: 'var(--color-text)',
      fontFamily: 'var(--font-sans, inherit)',
      fontSize: '0.97rem',
      lineHeight: '1.7'
    },
    '.cm-scroller': {
      fontFamily: 'inherit',
      lineHeight: '1.7',
      overflow: 'auto'
    },
    '.cm-content': {
      maxWidth: '72ch',
      margin: '0 auto',
      padding: '20px 28px',
      caretColor: 'var(--color-accent)'
    },
    '.cm-line': {
      padding: '0 2px'
    },
    '.cm-cursor, .cm-dropCursor': {
      borderLeftColor: 'var(--color-accent)',
      borderLeftWidth: '2px'
    },
    // Writing surface: hide IDE line numbers and fold gutters by default.
    // Containers with .cm-show-gutters opt back into gutter display.
    '.cm-gutters': {
      display: 'none',
      backgroundColor: 'var(--color-surface-raised)',
      color: 'var(--color-text-faint)',
      borderRight: '1px solid var(--color-border-subtle, var(--color-border))'
    },
    '.cm-activeLineGutter': { backgroundColor: 'var(--color-surface-recessed)' },
    '.cm-activeLine': { backgroundColor: 'transparent' },
    '&.cm-focused .cm-selectionBackground, .cm-selectionBackground, .cm-content ::selection': {
      backgroundColor: 'var(--color-accent-subtle, var(--color-surface-hover))'
    },
    '&.cm-focused': {
      outline: 'none'
    }
  });
  return _editorTheme;
}

// Track active editor instances by object IRI
var editors = {};

/**
 * Compute live word and character counts for Markdown editor content.
 *
 * @param {string} text
 * @returns {{ words: number, chars: number }}
 */
export function computeWordAndCharCount(text) {
  var raw = typeof text === 'string' ? text : '';
  var trimmed = raw.trim();
  var words = trimmed ? trimmed.split(/\s+/).length : 0;
  return { words: words, chars: raw.length };
}

/**
 * Format word and character counts for display in the editor status bar.
 *
 * @param {string} text
 * @returns {string}
 */
export function formatWordAndCharCount(text) {
  var counts = computeWordAndCharCount(text);
  return (
    counts.words + (counts.words === 1 ? ' word' : ' words') +
    ' \u00B7 ' +
    counts.chars + (counts.chars === 1 ? ' char' : ' chars')
  );
}

// ---------------------------------------------------------------------------
// Image Drag-and-Drop & Clipboard Paste Upload Helpers (GH #119)
// ---------------------------------------------------------------------------

var _IMAGE_EXT_RE = /\.(png|jpe?g|gif|webp)$/i;
var _nextUploadId = 0;

function _nextImageUploadId() {
  _nextUploadId += 1;
  return _nextUploadId;
}

function _untrackPendingUpload(view, entry) {
  if (!view || !view._sempkmPendingUploads) return;
  var idx = view._sempkmPendingUploads.indexOf(entry);
  if (idx !== -1) {
    view._sempkmPendingUploads.splice(idx, 1);
  }
}

function _safeImageDisplayName(name, mimeType) {
  var raw = String(name || '').trim();
  if (!raw) {
    var ext = 'png';
    var mt = String(mimeType || '').toLowerCase();
    if (mt === 'image/jpeg') ext = 'jpg';
    else if (mt === 'image/gif') ext = 'gif';
    else if (mt === 'image/webp') ext = 'webp';
    raw = 'pasted-image.' + ext;
  }
  return raw.replace(/[\r\n\[\]\(\)]/g, '_');
}

/**
 * Extract image File objects from a DragEvent dataTransfer or ClipboardEvent clipboardData.
 *
 * @param {DataTransfer|null|undefined} dataTransfer
 * @returns {File[]}
 */
export function extractImageFiles(dataTransfer) {
  if (!dataTransfer) return [];
  var out = [];
  var files = dataTransfer.files;
  if (files && files.length) {
    for (var i = 0; i < files.length; i++) {
      var f = files[i];
      if (!f) continue;
      var ftype = String(f.type || '').toLowerCase();
      var fname = String(f.name || '');
      if (ftype.indexOf('image/') === 0 || _IMAGE_EXT_RE.test(fname)) {
        out.push(f);
      }
    }
  }
  // Fallback to clipboard/drag DataTransferItemList when files[] is empty
  var items = dataTransfer.items;
  if (out.length === 0 && items && items.length) {
    for (var j = 0; j < items.length; j++) {
      var item = items[j];
      if (!item || item.kind !== 'file') continue;
      var itype = String(item.type || '').toLowerCase();
      if (itype.indexOf('image/') !== 0) continue;
      var file = typeof item.getAsFile === 'function' ? item.getAsFile() : null;
      if (file) {
        out.push(file);
      }
    }
  }
  return out;
}

/**
 * Build the immediate Markdown uploading placeholder string.
 *
 * @param {string} fileName
 * @param {string} [mimeType]
 * @param {string|number} [uploadId]
 * @returns {string}
 */
export function buildUploadingPlaceholder(fileName, mimeType, uploadId) {
  var name = _safeImageDisplayName(fileName, mimeType);
  if (uploadId !== undefined && uploadId !== null && String(uploadId) !== '') {
    var safeId = String(uploadId).replace(/[\r\n\[\]\(\)]/g, '');
    if (safeId) {
      return '![Uploading ' + name + ' (#' + safeId + ')...]()';
    }
  }
  return '![Uploading ' + name + '...]()';
}

/**
 * Derive clean alt text from an image filename.
 *
 * @param {string} fileName
 * @param {string} [mimeType]
 * @returns {string}
 */
export function deriveAltText(fileName, mimeType) {
  var clean = _safeImageDisplayName(fileName, mimeType);
  var dotIdx = clean.lastIndexOf('.');
  var stem = dotIdx > 0 ? clean.slice(0, dotIdx) : clean;
  return stem.replace(/[\r\n\[\]<>"]/g, '').trim() || 'image';
}

/**
 * Build the final Markdown image link.
 *
 * @param {string} altText
 * @param {string} url
 * @returns {string}
 */
export function buildImageMarkdown(altText, url) {
  var safeAlt = String(altText || 'image').replace(/[\r\n\[\]]/g, '');
  return '![' + safeAlt + '](' + String(url || '') + ')';
}

function _findPlaceholderRange(docText, placeholder, hintPos) {
  var idx = docText.indexOf(placeholder);
  if (idx === -1) return null;
  var bestIdx = idx;
  var bestDist = Math.abs(idx - (hintPos || 0));
  while (idx !== -1) {
    var dist = Math.abs(idx - (hintPos || 0));
    if (dist < bestDist) {
      bestDist = dist;
      bestIdx = idx;
    }
    idx = docText.indexOf(placeholder, idx + placeholder.length);
  }
  return { from: bestIdx, to: bestIdx + placeholder.length };
}

function _extractUploadErrorMessage(err) {
  if (err && err.body) {
    try {
      var parsed = JSON.parse(err.body);
      if (parsed && parsed.detail) return String(parsed.detail);
    } catch (_) {}
  }
  if (err && err.message) return String(err.message);
  return 'Image upload failed';
}

async function _uploadImageAttachment(file) {
  var uploadName = _safeImageDisplayName(file && file.name, file && file.type);
  var formData = new FormData();
  formData.append('file', file, uploadName);

  var apiFetchFn = (window.SemPKM && window.SemPKM.apiFetch) || window.apiFetch;
  var resp;
  if (typeof apiFetchFn === 'function') {
    resp = await apiFetchFn('/browser/attachments/upload', {
      method: 'POST',
      credentials: 'same-origin',
      body: formData,
      silent: true
    });
  } else if (typeof window.fetch === 'function') {
    resp = await window.fetch('/browser/attachments/upload', { // raw-fetch: fallback when apiFetch is absent
      method: 'POST',
      credentials: 'same-origin',
      body: formData
    });
  } else {
    throw new Error('Fetch API unavailable');
  }

  if (!resp || !resp.ok) {
    var detail = 'Image upload failed';
    if (resp && typeof resp.json === 'function') {
      try {
        var errData = await resp.json();
        if (errData && errData.detail) detail = String(errData.detail);
      } catch (_) {}
    }
    throw new Error(detail);
  }
  return await resp.json();
}

function _handleImageFiles(view, files, fromPos, toPos) {
  if (!view || !view.state || !files || !files.length) return;

  var entries = [];
  var offset = fromPos;
  var parts = [];
  for (var i = 0; i < files.length; i++) {
    var file = files[i];
    var uploadId = _nextImageUploadId();
    var placeholder = buildUploadingPlaceholder(file.name, file.type, uploadId);
    if (i > 0) {
      offset += 1; // newline separator
    }
    entries.push({
      file: file,
      uploadId: uploadId,
      placeholder: placeholder,
      hintPos: offset
    });
    parts.push(placeholder);
    offset += placeholder.length;
  }

  var insertText = parts.join('\n');
  view.dispatch({
    changes: { from: fromPos, to: toPos, insert: insertText },
    selection: { anchor: fromPos + insertText.length }
  });

  if (!view._sempkmPendingUploads) {
    view._sempkmPendingUploads = [];
  }
  for (var k = 0; k < entries.length; k++) {
    view._sempkmPendingUploads.push(entries[k]);
  }

  entries.forEach(function (entry) {
    _uploadImageAttachment(entry.file)
      .then(function (data) {
        _untrackPendingUpload(view, entry);
        if (!view || view._sempkmDestroyed || !view.state) return;
        if (!data || !data.url) {
          throw new Error('Invalid attachment upload response');
        }
        var docText = view.state.doc.toString();
        var range = _findPlaceholderRange(docText, entry.placeholder, entry.hintPos);
        if (!range) return;
        var alt = deriveAltText(entry.file.name, entry.file.type);
        var finalMarkdown = buildImageMarkdown(alt, data.url);
        view.dispatch({
          changes: { from: range.from, to: range.to, insert: finalMarkdown }
        });
      })
      .catch(function (err) {
        _untrackPendingUpload(view, entry);
        var msg = _extractUploadErrorMessage(err);
        console.warn('Image attachment upload failed:', msg);
        if (view && !view._sempkmDestroyed && view.state) {
          var docText = view.state.doc.toString();
          var range = _findPlaceholderRange(docText, entry.placeholder, entry.hintPos);
          if (range) {
            view.dispatch({
              changes: { from: range.from, to: range.to, insert: '' }
            });
          }
        }
        if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
          window.SemPKM.showToast(msg, 5000);
        }
      });
  });
}

// ---------------------------------------------------------------------------
// [[wikilink]] Autocomplete Helpers & Floating Controller
// ---------------------------------------------------------------------------

/**
 * Inspect the current line before cursorPos for an unclosed `[[query` token.
 * Ignores image embeds (`![[`) and already-closed `[[...]]` spans.
 *
 * @param {string} docText - Full document text
 * @param {number} cursorPos - Caret offset
 * @returns {{ from: number, queryFrom: number, to: number, query: string } | null}
 */
export function findWikilinkContext(docText, cursorPos) {
  if (typeof docText !== 'string' || typeof cursorPos !== 'number' || cursorPos < 2) {
    return null;
  }
  var lineStart = docText.lastIndexOf('\n', cursorPos - 1) + 1;
  var beforeCursor = docText.slice(lineStart, cursorPos);
  var openIdx = beforeCursor.lastIndexOf('[[');
  if (openIdx === -1) return null;

  // Exclude image embeds `![[`
  if (openIdx > 0 && beforeCursor[openIdx - 1] === '!') return null;

  var afterOpen = beforeCursor.slice(openIdx + 2);
  // Abort if already closed or contains brackets/pipe
  if (afterOpen.indexOf(']]') !== -1 || afterOpen.indexOf('[') !== -1 || afterOpen.indexOf(']') !== -1) {
    return null;
  }

  return {
    from: lineStart + openIdx,
    queryFrom: lineStart + openIdx + 2,
    to: cursorPos,
    query: afterOpen
  };
}

/**
 * Build the replacement range and inserted text for a selected wikilink item.
 * Cleanly replaces from the opening `[[` through any auto-closed or leftover
 * trailing `]` / `]]` (including spaces before closing brackets or remaining
 * text inside an already-closed `[[...|...]]` link) so we never emit stray
 * `[` or `]` brackets.
 *
 * @param {string} docText
 * @param {{ from: number, to: number }} context
 * @param {{ title?: string, iri?: string }} item
 * @returns {{ from: number, to: number, insert: string, anchor: number }}
 */
export function buildWikilinkInsert(docText, context, item) {
  var title = (item && item.title) ? String(item.title).trim() : '';
  if (!title && item && item.iri) {
    title = String(item.iri).trim();
  }

  var from = context.from;
  var replaceTo = context.to;
  if (typeof docText === 'string') {
    var docLen = docText.length;
    if (from < 0) from = 0;
    if (from > docLen) from = docLen;
    if (replaceTo < from) replaceTo = from;
    if (replaceTo > docLen) replaceTo = docLen;

    var lineEnd = docText.indexOf('\n', replaceTo);
    if (lineEnd === -1) lineEnd = docLen;
    var afterCursor = docText.slice(replaceTo, lineEnd);

    if (afterCursor.slice(0, 2) === ']]') {
      // Auto-closed `[[]]` or `[[query]]`
      replaceTo += 2;
    } else if (afterCursor.charAt(0) === ']') {
      // Single auto-closed or leftover trailing `[[query]`
      replaceTo += 1;
    } else {
      // Handle whitespace before closing brackets (`[[query ]]` / `[[ ]`) or
      // cursor positioned inside an already-closed wikilink (`[[Ar|ch]]`),
      // without ever crossing an opening `[` or newline.
      var closeDouble = afterCursor.match(/^[^\[\]]*\]\]/);
      if (closeDouble) {
        replaceTo += closeDouble[0].length;
      } else {
        var closeSingleWithSpace = afterCursor.match(/^[ \t]+\]/);
        if (closeSingleWithSpace) {
          replaceTo += closeSingleWithSpace[0].length;
        }
      }
    }
  }

  var insert = '[[' + title + ']]';
  return {
    from: from,
    to: replaceTo,
    insert: insert,
    anchor: from + insert.length
  };
}

// ---------------------------------------------------------------------------
// `/` Slash Commands Tier 1 Helpers & Floating Palette Controller
// ---------------------------------------------------------------------------

var SLASH_COMMANDS = [
  {
    id: 'link',
    label: '/link',
    title: 'Link to Object',
    description: 'Insert [[ and open object autocomplete',
    icon: 'link-2',
    keywords: 'wikilink link reference object'
  },
  {
    id: 'type',
    label: '/type',
    title: 'Typed Object Link',
    description: 'Pick a type to link or create a stub',
    icon: 'shapes',
    keywords: 'type stub create object'
  },
  {
    id: 'tag',
    label: '/tag',
    title: 'Add Tag',
    description: 'Insert #tag and patch object tags',
    icon: 'tag',
    keywords: 'tag label keyword'
  },
  {
    id: 'template',
    label: '/template',
    title: 'Body Template',
    description: 'Insert starter body template for this type',
    icon: 'file-code',
    keywords: 'template starter body shape'
  },
  {
    id: 'callout',
    label: '/callout',
    title: 'Callout Block',
    description: 'Insert NOTE, TIP, or WARNING callout',
    icon: 'message-square-warning',
    keywords: 'callout note tip warning alert admonition'
  },
  {
    id: 'date',
    label: '/date',
    title: 'Date / Daily Note',
    description: "Insert today's ISO date or Daily Note link",
    icon: 'calendar-days',
    keywords: 'date today daily note journal'
  }
];

var SLASH_COMMANDS_TIER2 = [
  {
    id: 'ask',
    label: '/ask',
    title: 'Ask Knowledge Graph',
    description: 'Query Hybrid GraphRAG & insert grounded answer + citations',
    icon: 'sparkles',
    keywords: 'ai ask rag search graph question answer'
  },
  {
    id: 'summarize',
    label: '/summarize',
    title: 'Summarize Note',
    description: 'Summarize current note or selection into a Summary callout',
    icon: 'file-text',
    keywords: 'ai summarize summary tldr callout'
  },
  {
    id: 'suggest-links',
    label: '/suggest-links',
    title: 'Suggest Semantic Links',
    description: 'Find top semantic neighbors & insert [[wikilinks]]',
    icon: 'git-branch',
    keywords: 'ai suggest links semantic neighbors wikilink'
  },
  {
    id: 'extract',
    label: '/extract',
    title: 'Extract Claims, Tasks & Links',
    description: 'Extract reviewable proposals & apply via Commands API',
    icon: 'list-checks',
    keywords: 'ai extract claims tasks links proposals'
  }
];

var ALL_SLASH_COMMANDS = SLASH_COMMANDS.concat(SLASH_COMMANDS_TIER2);

function _isInsideFencedCodeBlock(docText, lineStart) {
  var beforeText = docText.slice(0, lineStart);
  var lines = beforeText ? beforeText.split('\n') : [];
  // If lineStart > 0, beforeText ends with '\n', creating a trailing empty element representing current line start
  if (lines.length > 0 && beforeText.charAt(beforeText.length - 1) === '\n') {
    lines.pop();
  }
  var fenceChar = '';
  var fenceLen = 0;
  for (var i = 0; i < lines.length; i++) {
    var line = lines[i];
    var m = line.match(/^[ \t]{0,3}(`{3,}|~{3,})(.*)$/);
    if (!m) continue;
    var marker = m[1];
    var rest = m[2] || '';
    if (!fenceChar) {
      if (marker.charAt(0) === '`' && rest.indexOf('`') !== -1) {
        continue;
      }
      fenceChar = marker.charAt(0);
      fenceLen = marker.length;
    } else if (marker.charAt(0) === fenceChar && marker.length >= fenceLen && /^\s*$/.test(rest)) {
      fenceChar = '';
      fenceLen = 0;
    }
  }
  return fenceChar !== '';
}

function _isInsideInlineCodeSpan(prefixOnLine) {
  var openLen = 0;
  var i = 0;
  while (i < prefixOnLine.length) {
    var ch = prefixOnLine.charAt(i);
    if (openLen === 0 && ch === '\\' && i + 1 < prefixOnLine.length && prefixOnLine.charAt(i + 1) === '`') {
      i += 2;
      continue;
    }
    if (ch === '`') {
      var runLen = 1;
      while (i + runLen < prefixOnLine.length && prefixOnLine.charAt(i + runLen) === '`') {
        runLen += 1;
      }
      if (openLen === 0) {
        openLen = runLen;
      } else if (runLen === openLen) {
        openLen = 0;
      }
      i += runLen;
      continue;
    }
    i += 1;
  }
  return openLen > 0;
}

function _isInsideHtmlTagOrUrl(prefixOnLine) {
  var lastLt = prefixOnLine.lastIndexOf('<');
  var lastGt = prefixOnLine.lastIndexOf('>');
  if (lastLt > lastGt) {
    var afterLt = prefixOnLine.slice(lastLt + 1);
    if (/^[a-zA-Z!\/]|^(?:https?|ftp|mailto):/i.test(afterLt)) {
      return true;
    }
  }
  var lastLinkOpen = prefixOnLine.lastIndexOf('](');
  if (lastLinkOpen !== -1) {
    var afterLinkOpen = prefixOnLine.slice(lastLinkOpen + 2);
    if (afterLinkOpen.indexOf(')') === -1) {
      return true;
    }
  }
  return false;
}

/**
 * Inspect the document before cursorPos for a `/` slash command trigger.
 * Triggers only at line start or immediately after whitespace, and suppresses
 * triggers inside fenced code blocks, inline code spans, HTML tags, URLs,
 * and active [[wikilink]] spans.
 *
 * @param {string} docText
 * @param {number} cursorPos
 * @returns {{ from: number, queryFrom: number, to: number, query: string } | null}
 */
export function findSlashCommandContext(docText, cursorPos) {
  if (typeof docText !== 'string' || typeof cursorPos !== 'number' || cursorPos < 1 || cursorPos > docText.length) {
    return null;
  }
  if (findWikilinkContext(docText, cursorPos)) {
    return null;
  }
  var lineStart = docText.lastIndexOf('\n', cursorPos - 1) + 1;
  var beforeCursor = docText.slice(lineStart, cursorPos);
  var slashIdx = beforeCursor.lastIndexOf('/');
  if (slashIdx === -1) return null;

  // Must be at line start or immediately after whitespace
  if (slashIdx > 0 && !/\s/.test(beforeCursor.charAt(slashIdx - 1))) {
    return null;
  }

  var afterSlash = beforeCursor.slice(slashIdx + 1);
  if (/\s/.test(afterSlash) || afterSlash.indexOf('/') !== -1) {
    return null;
  }

  var prefixOnLine = beforeCursor.slice(0, slashIdx);
  if (/^[ \t]{0,3}(?:`{3,}|~{3,})/.test(prefixOnLine)) {
    return null;
  }
  if (_isInsideFencedCodeBlock(docText, lineStart)) {
    return null;
  }
  if (_isInsideInlineCodeSpan(prefixOnLine)) {
    return null;
  }
  if (_isInsideHtmlTagOrUrl(prefixOnLine)) {
    return null;
  }

  return {
    from: lineStart + slashIdx,
    queryFrom: lineStart + slashIdx + 1,
    to: cursorPos,
    query: afterSlash
  };
}

/**
 * Filter slash commands by query string (case-insensitive).
 *
 * @param {string} query
 * @param {Array<Object>} [commands]
 * @returns {Array<Object>}
 */
export function filterSlashCommands(query, commands) {
  var list = Array.isArray(commands) ? commands : SLASH_COMMANDS;
  var q = String(query || '').trim().toLowerCase();
  if (!q) return list.slice();
  var prefix = [];
  var substring = [];
  for (var i = 0; i < list.length; i++) {
    var cmd = list[i];
    if (!cmd) continue;
    var id = String(cmd.id || '').toLowerCase();
    var title = String(cmd.title || '').toLowerCase();
    var kw = String(cmd.keywords || '').toLowerCase();
    if (id.indexOf(q) === 0) {
      prefix.push(cmd);
    } else if (id.indexOf(q) !== -1 || title.indexOf(q) !== -1 || kw.indexOf(q) !== -1) {
      substring.push(cmd);
    }
  }
  return prefix.concat(substring);
}

/**
 * Format a Date as local YYYY-MM-DD.
 * @param {Date} [dt]
 * @returns {string}
 */
export function formatIsoDateLocal(dt) {
  var d = dt instanceof Date ? dt : new Date();
  var y = String(d.getFullYear());
  while (y.length < 4) y = '0' + y;
  var m = d.getMonth() + 1;
  var day = d.getDate();
  return y + '-' + (m < 10 ? '0' + m : String(m)) + '-' + (day < 10 ? '0' + day : String(day));
}

/**
 * Build callout Markdown snippet and cursor offset for NOTE, TIP, or WARNING.
 * @param {'note'|'tip'|'warning'} variant
 * @returns {{ text: string, cursorOffset: number }}
 */
export function buildSlashCalloutText(variant) {
  var norm = String(variant || 'note').trim().toUpperCase();
  if (norm !== 'TIP' && norm !== 'WARNING') norm = 'NOTE';
  var text = '> [!' + norm + ']\n> ';
  return { text: text, cursorOffset: text.length };
}

/**
 * Build date or Daily Note wikilink insertion text.
 * @param {'iso'|'daily-link'} kind
 * @param {Date} [dt]
 * @returns {string}
 */
export function buildSlashDateInsert(kind, dt) {
  var iso = formatIsoDateLocal(dt);
  if (kind === 'daily-link') {
    return '[[Daily Note \u2014 ' + iso + ']]';
  }
  return iso;
}

/**
 * Format a GraphRAG `/ask` response into Markdown with `[[iri|label]]` citations.
 * @param {string} answer
 * @param {Array<{iri?: string, label?: string}>} [citations]
 * @returns {string}
 */
export function formatAskAnswerInsert(answer, citations) {
  var text = String(answer || '').trim();
  var list = Array.isArray(citations) ? citations : [];
  var missingLinks = [];
  for (var i = 0; i < list.length; i++) {
    var c = list[i];
    if (!c || !c.iri) continue;
    var lbl = String(c.label || c.iri).trim();
    var token = '[[' + c.iri + '|' + lbl + ']]';
    if (text.indexOf(c.iri) === -1 && text.indexOf(token) === -1) {
      missingLinks.push(token);
    }
  }
  if (missingLinks.length > 0) {
    text = (text ? text + '\n\n' : '') + 'Sources: ' + missingLinks.join(', ');
  }
  return text;
}

/**
 * Build a `> [!NOTE] Summary` callout block from an API response or plain summary text.
 * @param {{callout_markdown?: string, summary?: string}|string} payload
 * @returns {string}
 */
export function buildSummaryCallout(payload) {
  if (payload && typeof payload === 'object' && payload.callout_markdown) {
    return String(payload.callout_markdown).trim();
  }
  var summary = payload && typeof payload === 'object' ? payload.summary : payload;
  var clean = String(summary || '').trim();
  if (!clean) {
    return '> [!NOTE] Summary\n> No content available to summarize.';
  }
  var quoted = clean.split('\n').map(function (ln) {
    return ln.trim() ? '> ' + ln : '>';
  }).join('\n');
  return '> [!NOTE] Summary\n' + quoted;
}

/**
 * Format a semantic neighbor item as a SemPKM `[[iri|title]]` wikilink.
 * @param {{iri?: string, title?: string, label?: string}} item
 * @returns {string}
 */
export function formatNeighborWikilink(item) {
  if (!item) return '';
  var title = String(item.title || item.label || item.iri || '').trim();
  var iri = String(item.iri || '').trim();
  if (iri && title && iri !== title) {
    return '[[' + iri + '|' + title + ']]';
  }
  return '[[' + (title || iri) + ']]';
}

/**
 * Convert accepted `/extract` proposals into `POST /api/commands` command objects.
 * @param {Array<Object>} proposals
 * @param {string} [sourceIri]
 * @returns {Array<Object>}
 */
export function buildExtractCommands(proposals, sourceIri) {
  var list = Array.isArray(proposals) ? proposals : [];
  var cmds = [];
  for (var i = 0; i < list.length; i++) {
    var p = list[i];
    if (!p) continue;
    if (p.kind === 'link') {
      if (sourceIri && p.target_iri) {
        cmds.push({
          command: 'edge.create',
          params: {
            source: sourceIri,
            target: p.target_iri,
            predicate: p.predicate_iri || 'http://purl.org/dc/terms/relation'
          }
        });
      }
    } else if (p.kind === 'claim') {
      var claimProps = Object.assign({}, p.properties || {});
      if (!claimProps['dcterms:title'] && p.title) {
        claimProps['dcterms:title'] = String(p.title).slice(0, 120);
      }
      if (!claimProps['urn:sempkm:model:research:statement'] && p.title) {
        claimProps['urn:sempkm:model:research:statement'] = p.title;
      }
      cmds.push({
        command: 'object.create',
        params: {
          type: p.type_iri || 'urn:sempkm:model:research:Claim',
          properties: claimProps
        }
      });
    } else if (p.kind === 'task') {
      var taskProps = Object.assign({}, p.properties || {});
      if (!taskProps['dcterms:title'] && p.title) {
        taskProps['dcterms:title'] = String(p.title);
      }
      cmds.push({
        command: 'object.create',
        params: {
          type: p.type_iri || 'urn:sempkm:model:basic-pkm:Task',
          properties: taskProps
        }
      });
    }
  }
  return cmds;
}

function _createSlashController(wikilinkCtrl, objectIri) {
  var popup = null;
  var isOpen = false;
  var mode = 'commands'; // 'commands' | 'callout' | 'date' | 'type-select' | 'type-object' | 'tag'
  var items = [];
  var activeIndex = 0;
  var activeContext = null;
  var currentView = null;
  var selectedType = null;
  var filterValue = '';
  var subDebounceTimer = null;
  var subAbort = null;
  var cachedTypes = null;
  var teardownCallbacks = [];
  var _suppressedFrom = -1;
  var lastMouseX = -1;
  var lastMouseY = -1;

  function _getFetch() {
    return (window.SemPKM && window.SemPKM.apiFetch) || window.apiFetch || window.fetch;
  }

  function _ensurePopup() {
    if (popup && popup.isConnected) return popup;
    popup = document.createElement('div');
    popup.className = 'sempkm-slash-popup';
    popup.setAttribute('role', 'listbox');
    popup.setAttribute('aria-label', 'Slash commands');
    popup.setAttribute('data-testid', 'slash-command-palette');
    popup.hidden = true;
    if (typeof popup.addEventListener === 'function') {
      popup.addEventListener('mousedown', function (e) {
        if (typeof e.clientX === 'number' && typeof e.clientY === 'number') {
          lastMouseX = e.clientX;
          lastMouseY = e.clientY;
        }
        if (e.target && e.target.tagName) {
          var tag = e.target.tagName.toUpperCase();
          if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'LABEL') {
            return;
          }
        }
        e.preventDefault();
      });
    }
    if (typeof popup.showPopover === 'function') {
      try {
        popup.setAttribute('popover', 'manual');
      } catch (_) {}
    }
    document.body.appendChild(popup);
    return popup;
  }

  function _showPopup() {
    var el = _ensurePopup();
    el.hidden = false;
    isOpen = true;
    if (typeof el.showPopover === 'function' && el.hasAttribute('popover')) {
      try {
        if (!el.matches(':popover-open')) el.showPopover();
      } catch (_) {}
    }
  }

  function close(opts) {
    var suppress = opts && opts.suppressCurrentSlash;
    if (suppress && activeContext) {
      _suppressedFrom = activeContext.from;
    }
    isOpen = false;
    mode = 'commands';
    items = [];
    activeIndex = 0;
    activeContext = null;
    selectedType = null;
    filterValue = '';
    if (subDebounceTimer) {
      clearTimeout(subDebounceTimer);
      subDebounceTimer = null;
    }
    if (subAbort) {
      subAbort.abort();
      subAbort = null;
    }
    if (popup) {
      if (typeof popup.hidePopover === 'function' && popup.hasAttribute('popover')) {
        try {
          if (popup.matches(':popover-open')) popup.hidePopover();
        } catch (_) {}
      }
      popup.hidden = true;
      popup.innerHTML = '';
    }
  }

  function containsNode(node) {
    return Boolean(popup && node && (popup === node || (typeof popup.contains === 'function' && popup.contains(node))));
  }

  function hasFocus() {
    if (typeof document === 'undefined') return false;
    return containsNode(document.activeElement);
  }

  function _positionPopup(view, ctx) {
    if (!popup || !view || !ctx) return;
    var coords = view.coordsAtPos(ctx.from) || view.coordsAtPos(ctx.to);
    if (!coords) return;
    var margin = 8;
    var popupWidth = popup.offsetWidth || 300;
    var popupHeight = popup.offsetHeight || 260;
    var left = Math.min(Math.max(margin, coords.left), Math.max(margin, window.innerWidth - popupWidth - margin));
    var top = coords.bottom + 4;
    if (top + popupHeight > window.innerHeight - margin && coords.top - popupHeight - 4 > margin) {
      top = coords.top - popupHeight - 4;
    }
    popup.style.left = Math.round(left) + 'px';
    popup.style.top = Math.round(top) + 'px';
  }

  function _liveSlashRange() {
    if (!currentView) return activeContext;
    var docText = currentView.state.doc.toString();
    var sel = currentView.state.selection.main;
    return findSlashCommandContext(docText, sel.head) || activeContext;
  }

  function _replaceSlashWith(text, cursorDeltaFromStart) {
    if (!currentView) return;
    var ctx = _liveSlashRange();
    if (!ctx) return;
    var anchor = ctx.from + (typeof cursorDeltaFromStart === 'number' ? cursorDeltaFromStart : text.length);
    var viewRef = currentView;
    close();
    viewRef.dispatch({
      changes: { from: ctx.from, to: ctx.to, insert: text },
      selection: { anchor: anchor }
    });
    viewRef.focus();
  }

  function _updateActiveClass() {
    if (!popup) return;
    var opts = popup.querySelectorAll('.sempkm-slash-option');
    opts.forEach(function (opt, i) {
      var active = i === activeIndex;
      opt.classList.toggle('is-active', active);
      opt.setAttribute('aria-selected', active ? 'true' : 'false');
      if (active && typeof opt.scrollIntoView === 'function') {
        opt.scrollIntoView({ block: 'nearest' });
      }
    });
  }

  function _renderOptionsList(container, emptyText) {
    if (!items.length) {
      var empty = document.createElement('div');
      empty.className = 'sempkm-slash-empty';
      empty.textContent = emptyText || 'No matching commands';
      container.appendChild(empty);
      return;
    }

    items.forEach(function (item, idx) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sempkm-slash-option' + (idx === activeIndex ? ' is-active' : '');
      btn.setAttribute('role', 'option');
      btn.setAttribute('aria-selected', idx === activeIndex ? 'true' : 'false');
      if (item.testId) btn.setAttribute('data-testid', item.testId);

      var iconSpan = document.createElement('span');
      iconSpan.className = 'sempkm-slash-option-icon';
      if (item.iconColor) iconSpan.style.setProperty('--type-color', item.iconColor);
      var ico = document.createElement('i');
      ico.setAttribute('data-lucide', item.icon || 'terminal');
      iconSpan.appendChild(ico);

      var textWrap = document.createElement('span');
      textWrap.className = 'sempkm-slash-option-text';
      var titleEl = document.createElement('span');
      titleEl.className = 'sempkm-slash-option-title';
      titleEl.textContent = item.title || item.label;
      textWrap.appendChild(titleEl);
      if (item.description) {
        var descEl = document.createElement('span');
        descEl.className = 'sempkm-slash-option-desc';
        descEl.textContent = item.description;
        textWrap.appendChild(descEl);
      }

      btn.appendChild(iconSpan);
      btn.appendChild(textWrap);

      if (item.badge) {
        var badgeEl = document.createElement('span');
        badgeEl.className = 'sempkm-slash-option-badge';
        badgeEl.textContent = item.badge;
        btn.appendChild(badgeEl);
      }

      btn.addEventListener('mousedown', function (e) {
        e.preventDefault();
        e.stopPropagation();
        _accept(idx);
      });
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        if (isOpen) _accept(idx);
      });
      btn.addEventListener('mousemove', function (e) {
        if (e && typeof e.clientX === 'number' && typeof e.clientY === 'number') {
          if (e.clientX === lastMouseX && e.clientY === lastMouseY) return;
          lastMouseX = e.clientX;
          lastMouseY = e.clientY;
        }
        if (activeIndex !== idx) {
          activeIndex = idx;
          _updateActiveClass();
        }
      });

      container.appendChild(btn);
    });
  }

  function _renderSubHeader(el, title, showBack) {
    var header = document.createElement('div');
    header.className = 'sempkm-slash-subheader';
    if (showBack) {
      var backBtn = document.createElement('button');
      backBtn.type = 'button';
      backBtn.className = 'sempkm-slash-back';
      backBtn.setAttribute('aria-label', 'Back to slash commands');
      backBtn.textContent = '\u2190';
      backBtn.addEventListener('mousedown', function (e) {
        e.preventDefault();
        e.stopPropagation();
        _openCommandsMenu();
        if (currentView) currentView.focus();
      });
      header.appendChild(backBtn);
    }
    var titleSpan = document.createElement('span');
    titleSpan.className = 'sempkm-slash-subheader-title';
    titleSpan.textContent = title;
    header.appendChild(titleSpan);
    var hintSpan = document.createElement('span');
    hintSpan.className = 'sempkm-slash-subheader-hint';
    hintSpan.textContent = 'Esc';
    header.appendChild(hintSpan);
    el.appendChild(header);
  }

  function _attachFilterInput(el, placeholder, initialVal, onInputChange, onBack) {
    var input = document.createElement('input');
    input.type = 'text';
    input.className = 'sempkm-slash-filter';
    input.placeholder = placeholder;
    input.value = initialVal || '';
    input.setAttribute('data-testid', 'slash-subpicker-input');
    input.addEventListener('input', function () {
      filterValue = input.value;
      onInputChange(filterValue);
    });
    input.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        if (typeof onBack === 'function') {
          onBack();
        } else {
          close({ suppressCurrentSlash: true });
          if (currentView) currentView.focus();
        }
        return;
      }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter' || e.key === 'Tab') {
        onKeydown(e);
      }
    });
    el.appendChild(input);
    requestAnimationFrame(function () {
      if (isOpen && input.isConnected) input.focus();
    });
    return input;
  }

  function _render(opts) {
    var el = _ensurePopup();
    var preserveInput = opts && opts.preserveInput;
    var existingList = preserveInput ? el.querySelector('.sempkm-slash-options') : null;
    if (preserveInput && existingList) {
      existingList.innerHTML = '';
      _renderOptionsList(existingList, opts.emptyText);
      if (window.lucide && typeof window.lucide.createIcons === 'function') {
        window.lucide.createIcons({ root: existingList });
      }
      _showPopup();
      _positionPopup(currentView, activeContext);
      return;
    }

    el.innerHTML = '';
    if (mode === 'callout') {
      _renderSubHeader(el, 'Insert Callout', true);
    } else if (mode === 'date') {
      _renderSubHeader(el, 'Insert Date', true);
    } else if (mode === 'type-select') {
      _renderSubHeader(el, 'Choose Object Type', true);
      _attachFilterInput(el, 'Filter types...', filterValue, function (val) {
        _refreshTypeSelectItems(val);
        _render({ preserveInput: true, emptyText: 'No matching types' });
      }, function () {
        _openCommandsMenu();
        if (currentView) currentView.focus();
      });
    } else if (mode === 'type-object') {
      var tLabel = selectedType ? selectedType.label : 'Object';
      _renderSubHeader(el, 'Link or Create ' + tLabel, true);
      _attachFilterInput(el, 'Search ' + tLabel + ' or enter new title...', filterValue, function (val) {
        _scheduleTypeObjectFetch(val);
      }, function () {
        _openTypeSelectMenu();
      });
    } else if (mode === 'tag') {
      _renderSubHeader(el, 'Add Tag', true);
      _attachFilterInput(el, 'Type tag name...', filterValue, function (val) {
        _scheduleTagFetch(val);
      }, function () {
        _openCommandsMenu();
        if (currentView) currentView.focus();
      });
    } else if (mode === 'ai-suggest-links') {
      _renderSubHeader(el, 'Suggest Semantic Links', true);
      _attachFilterInput(el, 'Filter semantic neighbors...', filterValue, function (val) {
        _scheduleNeighborsFetch(val);
      }, function () {
        _openCommandsMenu();
        if (currentView) currentView.focus();
      });
    } else if (mode === 'ai-ask') {
      _renderAiAskPanel(el);
      return;
    } else if (mode === 'ai-extract') {
      _renderAiExtractPanel(el);
      return;
    } else if (mode === 'ai-loading') {
      _renderSubHeader(el, filterValue || 'Working...', true);
      var loadingDiv = document.createElement('div');
      loadingDiv.className = 'sempkm-slash-empty';
      loadingDiv.textContent = 'Running AI request...';
      el.appendChild(loadingDiv);
      _showPopup();
      _positionPopup(currentView, activeContext);
      return;
    }

    var listContainer = document.createElement('div');
    listContainer.className = 'sempkm-slash-options';
    _renderOptionsList(listContainer, opts && opts.emptyText);
    el.appendChild(listContainer);

    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons({ root: el });
    }
    _showPopup();
    _positionPopup(currentView, activeContext);
  }

  function _openCommandsMenu() {
    mode = 'commands';
    filterValue = '';
    selectedType = null;
    var q = activeContext ? activeContext.query : '';
    var filtered = filterSlashCommands(q, ALL_SLASH_COMMANDS);
    items = filtered.map(function (c) {
      return {
        kind: 'command',
        id: c.id,
        title: c.title,
        description: c.description,
        badge: c.label,
        icon: c.icon,
        testId: 'slash-cmd-' + c.id
      };
    });
    activeIndex = 0;
    _render({ emptyText: 'No matching slash commands' });
  }

  function _openCalloutMenu() {
    mode = 'callout';
    items = [
      {
        kind: 'callout',
        variant: 'note',
        title: 'Note Callout',
        description: '> [!NOTE]',
        badge: 'NOTE',
        icon: 'info',
        testId: 'slash-callout-note'
      },
      {
        kind: 'callout',
        variant: 'tip',
        title: 'Tip Callout',
        description: '> [!TIP]',
        badge: 'TIP',
        icon: 'lightbulb',
        testId: 'slash-callout-tip'
      },
      {
        kind: 'callout',
        variant: 'warning',
        title: 'Warning Callout',
        description: '> [!WARNING]',
        badge: 'WARNING',
        icon: 'alert-triangle',
        testId: 'slash-callout-warning'
      }
    ];
    activeIndex = 0;
    _render();
  }

  function _openDateMenu() {
    mode = 'date';
    var todayIso = formatIsoDateLocal();
    var dailyLink = buildSlashDateInsert('daily-link');
    items = [
      {
        kind: 'date',
        dateKind: 'iso',
        title: "Today's ISO Date",
        description: todayIso,
        badge: 'ISO',
        icon: 'calendar',
        testId: 'slash-date-iso'
      },
      {
        kind: 'date',
        dateKind: 'daily-link',
        title: 'Daily Note Wikilink',
        description: dailyLink,
        badge: 'Daily',
        icon: 'calendar-days',
        testId: 'slash-date-daily'
      }
    ];
    activeIndex = 0;
    _render();
  }

  function _refreshTypeSelectItems(query) {
    var q = String(query || '').trim().toLowerCase();
    var types = Array.isArray(cachedTypes) ? cachedTypes : [];
    var filtered = q
      ? types.filter(function (t) {
          return String(t.label || '').toLowerCase().indexOf(q) !== -1 ||
                 String(t.iri || '').toLowerCase().indexOf(q) !== -1;
        })
      : types;
    items = filtered.map(function (t) {
      return {
        kind: 'type',
        typeIri: t.iri,
        label: t.label,
        title: t.label,
        description: t.model_name || '',
        icon: t.icon || 'shapes',
        iconColor: t.icon_color || '',
        testId: 'slash-type-' + String(t.label || '').toLowerCase().replace(/[^a-z0-9]+/g, '-')
      };
    });
    activeIndex = 0;
  }

  function _openTypeSelectMenu() {
    mode = 'type-select';
    filterValue = '';
    selectedType = null;
    if (Array.isArray(cachedTypes)) {
      _refreshTypeSelectItems('');
      _render({ emptyText: 'No types installed' });
      return;
    }
    items = [];
    _render({ emptyText: 'Loading types...' });
    var fetchFn = _getFetch();
    if (typeof fetchFn !== 'function') return;
    Promise.resolve(fetchFn('/api/types', { credentials: 'same-origin', silent: true }))
      .then(function (resp) { return resp && resp.ok ? resp.json() : { types: [] }; })
      .then(function (data) {
        if (!isOpen || mode !== 'type-select') return;
        cachedTypes = Array.isArray(data && data.types) ? data.types : [];
        _refreshTypeSelectItems(filterValue);
        _render({ preserveInput: true, emptyText: 'No types installed' });
      })
      .catch(function () {
        if (!isOpen || mode !== 'type-select') return;
        items = [];
        _render({ preserveInput: true, emptyText: 'Could not load types' });
      });
  }

  function _buildTypeObjectItems(objects, query) {
    var list = [];
    var q = String(query || '').trim();
    var tLabel = selectedType ? selectedType.label : 'Object';
    var exactFound = false;
    (objects || []).forEach(function (obj) {
      if (q && String(obj.title || '').trim().toLowerCase() === q.toLowerCase()) {
        exactFound = true;
      }
      list.push({
        kind: 'type-existing',
        iri: obj.iri,
        title: obj.title || obj.iri,
        description: 'Link existing ' + tLabel,
        badge: tLabel,
        icon: obj.typeIcon || (selectedType && selectedType.icon) || 'file',
        iconColor: obj.typeColor || ''
      });
    });
    if (q && !exactFound) {
      list.push({
        kind: 'type-create-stub',
        stubTitle: q,
        title: 'Create ' + tLabel + ' "' + q + '"',
        description: 'Create new ' + tLabel + ' stub & insert [[' + q + ']]',
        badge: 'New',
        icon: 'file-plus',
        testId: 'slash-type-create-stub'
      });
    } else if (!q) {
      var defaultTitle = 'New ' + tLabel;
      list.push({
        kind: 'type-create-stub',
        stubTitle: defaultTitle,
        title: 'Create ' + tLabel + ' stub ("' + defaultTitle + '")',
        description: 'Or type a title above',
        badge: 'Stub',
        icon: 'file-plus',
        testId: 'slash-type-create-stub'
      });
    }
    return list;
  }

  function _fetchTypeObjects(query) {
    if (!selectedType) return;
    if (subAbort) subAbort.abort();
    subAbort = new AbortController();
    var controller = subAbort;
    var fetchFn = _getFetch();
    if (typeof fetchFn !== 'function') return;
    var url = '/api/objects/suggest?type=' + encodeURIComponent(selectedType.iri) +
              '&q=' + encodeURIComponent(query || '') + '&limit=8';
    Promise.resolve(fetchFn(url, { signal: controller.signal, credentials: 'same-origin', silent: true }))
      .then(function (resp) { return resp && resp.ok ? resp.json() : []; })
      .then(function (data) {
        if (controller.signal.aborted || !isOpen || mode !== 'type-object') return;
        items = _buildTypeObjectItems(Array.isArray(data) ? data : [], query);
        activeIndex = 0;
        _render({ preserveInput: true, emptyText: 'Type a title to create stub' });
      })
      .catch(function (err) {
        if (err && err.name === 'AbortError') return;
        if (!isOpen || mode !== 'type-object') return;
        items = _buildTypeObjectItems([], query);
        activeIndex = 0;
        _render({ preserveInput: true });
      });
  }

  function _scheduleTypeObjectFetch(query) {
    if (subDebounceTimer) clearTimeout(subDebounceTimer);
    items = _buildTypeObjectItems([], query);
    activeIndex = 0;
    _render({ preserveInput: true, emptyText: 'Type a title to create stub' });
    subDebounceTimer = setTimeout(function () {
      subDebounceTimer = null;
      _fetchTypeObjects(query);
    }, 80);
  }

  function _openTypeObjectMenu(typeInfo) {
    mode = 'type-object';
    selectedType = typeInfo;
    filterValue = '';
    items = _buildTypeObjectItems([], '');
    activeIndex = 0;
    _render({ emptyText: 'Loading...' });
    _fetchTypeObjects('');
  }

  function _buildTagItems(tagResults, query) {
    var cleanQ = String(query || '').trim().replace(/^#/, '');
    var list = [];
    var exact = false;
    (tagResults || []).forEach(function (entry) {
      var val = String(entry.value || '').trim();
      if (!val) return;
      if (cleanQ && val.toLowerCase() === cleanQ.toLowerCase()) exact = true;
      list.push({
        kind: 'tag-apply',
        tag: val,
        title: '#' + val,
        description: entry.count ? (entry.count + ' object' + (entry.count === 1 ? '' : 's')) : 'Existing tag',
        badge: 'Tag',
        icon: 'tag'
      });
    });
    if (cleanQ && !exact) {
      list.unshift({
        kind: 'tag-apply',
        tag: cleanQ,
        title: 'Add tag #' + cleanQ,
        description: 'Apply tag to this object & insert #' + cleanQ,
        badge: 'New',
        icon: 'plus-circle',
        testId: 'slash-tag-create'
      });
    }
    return list;
  }

  function _fetchTags(query) {
    if (subAbort) subAbort.abort();
    subAbort = new AbortController();
    var controller = subAbort;
    var fetchFn = _getFetch();
    if (typeof fetchFn !== 'function') return;
    var cleanQ = String(query || '').trim().replace(/^#/, '');
    var url = '/api/tags/suggest?q=' + encodeURIComponent(cleanQ);
    Promise.resolve(fetchFn(url, { signal: controller.signal, credentials: 'same-origin', silent: true }))
      .then(function (resp) { return resp && resp.ok ? resp.json() : []; })
      .then(function (data) {
        if (controller.signal.aborted || !isOpen || mode !== 'tag') return;
        items = _buildTagItems(Array.isArray(data) ? data : [], query);
        activeIndex = 0;
        _render({ preserveInput: true, emptyText: 'Type a tag name and press Enter' });
      })
      .catch(function (err) {
        if (err && err.name === 'AbortError') return;
        if (!isOpen || mode !== 'tag') return;
        items = _buildTagItems([], query);
        activeIndex = 0;
        _render({ preserveInput: true, emptyText: 'Type a tag name and press Enter' });
      });
  }

  function _scheduleTagFetch(query) {
    if (subDebounceTimer) clearTimeout(subDebounceTimer);
    items = _buildTagItems([], query);
    activeIndex = 0;
    _render({ preserveInput: true, emptyText: 'Type a tag name and press Enter' });
    subDebounceTimer = setTimeout(function () {
      subDebounceTimer = null;
      _fetchTags(query);
    }, 80);
  }

  function _openTagMenu() {
    mode = 'tag';
    filterValue = '';
    items = [];
    activeIndex = 0;
    _render({ emptyText: 'Loading tags...' });
    _fetchTags('');
  }

  // --- Tier 2 AI Slash Commands State & Helpers ---
  var _askState = { query: '', loading: false, error: '', result: null };
  var _extractState = { loading: false, error: '', proposals: [], checked: {} };

  function _getNoteContextText(ctx) {
    if (!currentView || !currentView.state) return { text: '', title: '' };
    var docText = currentView.state.doc.toString();
    var textWithoutSlash = ctx
      ? (docText.slice(0, ctx.from) + docText.slice(ctx.to)).trim()
      : docText.trim();
    var tabEl = (currentView.dom && typeof currentView.dom.closest === 'function')
      ? currentView.dom.closest('.object-tab')
      : null;
    var titleEl = tabEl ? tabEl.querySelector('.object-toolbar-title') : null;
    var objTitle = titleEl ? (titleEl.textContent || '').trim() : '';
    return { text: textWithoutSlash || docText.trim(), title: objTitle };
  }

  function _openAiAskMenu() {
    mode = 'ai-ask';
    _askState = { query: '', loading: false, error: '', result: null };
    _render();
  }

  function _runAiAskQuery(query) {
    var cleanQ = String(query || '').trim();
    if (!cleanQ) {
      _askState.error = 'Enter a question first.';
      _render();
      return;
    }
    _askState.query = cleanQ;
    _askState.loading = true;
    _askState.error = '';
    _askState.result = null;
    _render();

    var fetchFn = _getFetch();
    if (typeof fetchFn !== 'function') {
      _askState.loading = false;
      _askState.error = 'Fetch unavailable';
      _render();
      return;
    }

    Promise.resolve(fetchFn('/api/rag/ask', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ query: cleanQ, object_iri: objectIri || null, top_k: 6 }),
      silent: true
    }))
      .then(function (resp) {
        if (!resp || !resp.ok) throw new Error('Ask request failed');
        return resp.json();
      })
      .then(function (data) {
        if (!isOpen || mode !== 'ai-ask') return;
        _askState.loading = false;
        _askState.result = data;
        _render();
      })
      .catch(function (err) {
        if (!isOpen || mode !== 'ai-ask') return;
        _askState.loading = false;
        _askState.error = (err && err.message) || 'Ask query failed';
        _render();
      });
  }

  function _renderAiAskPanel(el) {
    el.innerHTML = '';
    _renderSubHeader(el, 'Ask Knowledge Graph', true);

    var wrap = document.createElement('div');
    wrap.className = 'sempkm-slash-ai-panel';
    wrap.setAttribute('data-testid', 'slash-ask-panel');

    var row = document.createElement('div');
    row.className = 'sempkm-slash-ai-row';

    var input = document.createElement('input');
    input.type = 'text';
    input.className = 'sempkm-slash-filter';
    input.placeholder = 'Ask a question about your graph...';
    input.value = _askState.query || '';
    input.setAttribute('data-testid', 'slash-ask-input');

    var runBtn = document.createElement('button');
    runBtn.type = 'button';
    runBtn.className = 'sempkm-slash-ai-btn';
    runBtn.textContent = _askState.loading ? 'Asking...' : 'Ask';
    runBtn.disabled = !!_askState.loading;
    runBtn.setAttribute('data-testid', 'slash-ask-submit');

    input.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        _openCommandsMenu();
        if (currentView) currentView.focus();
        return;
      }
      if (e.key === 'Enter') {
        e.preventDefault();
        e.stopPropagation();
        _runAiAskQuery(input.value);
      }
    });
    runBtn.addEventListener('click', function (e) {
      e.preventDefault();
      e.stopPropagation();
      _runAiAskQuery(input.value);
    });

    row.appendChild(input);
    row.appendChild(runBtn);
    wrap.appendChild(row);

    if (_askState.error) {
      var errEl = document.createElement('div');
      errEl.className = 'sempkm-slash-ai-error';
      errEl.textContent = _askState.error;
      wrap.appendChild(errEl);
    }

    if (_askState.result) {
      var preview = document.createElement('div');
      preview.className = 'sempkm-slash-ai-preview';
      preview.setAttribute('data-testid', 'slash-ask-preview');
      preview.textContent = _askState.result.answer || '';
      wrap.appendChild(preview);

      var actions = document.createElement('div');
      actions.className = 'sempkm-slash-ai-actions';
      var insertBtn = document.createElement('button');
      insertBtn.type = 'button';
      insertBtn.className = 'sempkm-slash-ai-btn sempkm-slash-ai-btn--primary';
      insertBtn.textContent = 'Insert at Cursor';
      insertBtn.setAttribute('data-testid', 'slash-ask-insert');
      insertBtn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        var md = formatAskAnswerInsert(_askState.result.answer, _askState.result.citations);
        _replaceSlashWith(md, md.length);
      });
      actions.appendChild(insertBtn);
      wrap.appendChild(actions);
    }

    el.appendChild(wrap);
    _showPopup();
    _positionPopup(currentView, activeContext);
    requestAnimationFrame(function () {
      if (!isOpen) return;
      var targetFocus = _askState.result ? el.querySelector('[data-testid="slash-ask-insert"]') : input;
      if (targetFocus && targetFocus.isConnected) targetFocus.focus();
    });
  }

  function _executeSummarizeCommand() {
    var viewRef = currentView;
    var ctx = _liveSlashRange();
    if (!viewRef || !ctx) { close(); return; }
    var noteCtx = _getNoteContextText(ctx);
    if (!noteCtx.text) {
      _replaceSlashWith('> [!NOTE] Summary\n> Empty note.');
      return;
    }

    mode = 'ai-loading';
    filterValue = 'Summarizing Note';
    _render();

    var fetchFn = _getFetch();
    if (typeof fetchFn !== 'function') { close(); return; }

    Promise.resolve(fetchFn('/api/rag/summarize', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({
        text: noteCtx.text,
        title: noteCtx.title,
        object_iri: objectIri || null
      }),
      silent: true
    }))
      .then(function (resp) {
        if (!resp || !resp.ok) throw new Error('Summarize failed');
        return resp.json();
      })
      .then(function (data) {
        if (!viewRef || viewRef._sempkmDestroyed || !viewRef.state) return;
        var block = buildSummaryCallout(data);
        var docText = viewRef.state.doc.toString();
        var liveCtx = findSlashCommandContext(docText, viewRef.state.selection.main.head) || ctx;
        close();
        viewRef.dispatch({
          changes: { from: liveCtx.from, to: liveCtx.to, insert: block },
          selection: { anchor: liveCtx.from + block.length }
        });
        viewRef.focus();
      })
      .catch(function (err) {
        close();
        if (viewRef && !viewRef._sempkmDestroyed) viewRef.focus();
        if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
          window.SemPKM.showToast((err && err.message) || 'Summarize failed', { type: 'error' });
        }
      });
  }

  function _fetchNeighbors(query) {
    if (subAbort) subAbort.abort();
    subAbort = new AbortController();
    var controller = subAbort;
    var fetchFn = _getFetch();
    if (typeof fetchFn !== 'function') return;

    var qParam = String(query || '').trim();
    if (!qParam && currentView && currentView.state) {
      var noteCtx = _getNoteContextText(activeContext);
      qParam = (noteCtx.title || noteCtx.text || '').slice(0, 160);
    }
    var url = '/api/rag/neighbors?limit=8'
      + (objectIri ? '&iri=' + encodeURIComponent(objectIri) : '')
      + (qParam ? '&q=' + encodeURIComponent(qParam) : '');

    Promise.resolve(fetchFn(url, { signal: controller.signal, credentials: 'same-origin', silent: true }))
      .then(function (resp) { return resp && resp.ok ? resp.json() : { neighbors: [] }; })
      .then(function (data) {
        if (controller.signal.aborted || !isOpen || mode !== 'ai-suggest-links') return;
        var list = Array.isArray(data && data.neighbors) ? data.neighbors : [];
        items = list.map(function (n, idx) {
          return {
            kind: 'ai-neighbor',
            iri: n.iri,
            title: n.title || n.label || n.iri,
            description: n.rationale || 'Semantic neighbor',
            badge: n.score ? ('RRF ' + Number(n.score).toFixed(3)) : 'Link',
            icon: 'link-2',
            testId: 'slash-neighbor-item-' + idx
          };
        });
        activeIndex = 0;
        _render({ preserveInput: true, emptyText: 'No semantic neighbors found' });
      })
      .catch(function (err) {
        if (err && err.name === 'AbortError') return;
        if (!isOpen || mode !== 'ai-suggest-links') return;
        items = [];
        _render({ preserveInput: true, emptyText: 'Could not load semantic neighbors' });
      });
  }

  function _scheduleNeighborsFetch(query) {
    if (subDebounceTimer) clearTimeout(subDebounceTimer);
    subDebounceTimer = setTimeout(function () {
      subDebounceTimer = null;
      _fetchNeighbors(query);
    }, 100);
  }

  function _openSuggestLinksMenu() {
    mode = 'ai-suggest-links';
    filterValue = '';
    items = [];
    activeIndex = 0;
    _render({ emptyText: 'Searching semantic neighbors...' });
    _fetchNeighbors('');
  }

  function _openExtractMenu() {
    mode = 'ai-extract';
    var ctx = _liveSlashRange();
    var noteCtx = _getNoteContextText(ctx);
    _extractState = { loading: true, error: '', proposals: [], checked: {} };
    _render();

    var fetchFn = _getFetch();
    if (typeof fetchFn !== 'function') {
      _extractState.loading = false;
      _extractState.error = 'Fetch unavailable';
      _render();
      return;
    }

    Promise.resolve(fetchFn('/api/rag/extract', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({
        text: noteCtx.text || 'Empty note',
        object_iri: objectIri || null,
        title: noteCtx.title
      }),
      silent: true
    }))
      .then(function (resp) {
        if (!resp || !resp.ok) throw new Error('Extraction failed');
        return resp.json();
      })
      .then(function (data) {
        if (!isOpen || mode !== 'ai-extract') return;
        var props = Array.isArray(data && data.proposals) ? data.proposals : [];
        var checked = {};
        props.forEach(function (p) { if (p && p.id) checked[p.id] = true; });
        _extractState.loading = false;
        _extractState.proposals = props;
        _extractState.checked = checked;
        _render();
      })
      .catch(function (err) {
        if (!isOpen || mode !== 'ai-extract') return;
        _extractState.loading = false;
        _extractState.error = (err && err.message) || 'Extraction failed';
        _render();
      });
  }

  function _applyExtractedProposals() {
    var selected = _extractState.proposals.filter(function (p) {
      return p && _extractState.checked[p.id];
    });
    var cmds = buildExtractCommands(selected, objectIri);
    if (!cmds.length) {
      _replaceSlashWith('', 0);
      return;
    }
    var fetchFn = _getFetch();
    if (typeof fetchFn !== 'function') return;

    _extractState.loading = true;
    _render();

    Promise.resolve(fetchFn('/api/commands', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(cmds),
      silent: true
    }))
      .then(function (resp) {
        if (!resp || !resp.ok) throw new Error('Command execution failed');
        return resp.json();
      })
      .then(function (data) {
        var results = Array.isArray(data && data.results) ? data.results : [];
        var lines = [];
        for (var i = 0; i < selected.length; i++) {
          var p = selected[i];
          var resItem = results[i];
          if (p.kind === 'link' && p.target_iri) {
            lines.push('- [[' + p.target_iri + '|' + p.title.replace(/^Link to\s+/i, '') + ']]');
          } else if (resItem && resItem.iri) {
            lines.push('- [[' + resItem.iri + '|' + p.title + ']]');
          }
        }
        var insertStr = lines.join('\n');
        _replaceSlashWith(insertStr, insertStr.length);
        if (window.SemPKM && typeof window.SemPKM.refreshNavTree === 'function') {
          window.SemPKM.refreshNavTree();
        }
        if (objectIri && window.SemPKM && typeof window.SemPKM.refreshRightPaneSection === 'function') {
          window.SemPKM.refreshRightPaneSection(objectIri, 'relations');
        }
        if (typeof document !== 'undefined' && typeof CustomEvent === 'function') {
          document.dispatchEvent(new CustomEvent('sempkm:command-executed', { detail: data }));
        }
        if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
          window.SemPKM.showToast('Applied ' + cmds.length + ' extracted item(s)', { type: 'success' });
        }
      })
      .catch(function (err) {
        if (!isOpen || mode !== 'ai-extract') return;
        _extractState.loading = false;
        _extractState.error = (err && err.message) || 'Failed to apply proposals';
        _render();
      });
  }

  function _renderAiExtractPanel(el) {
    el.innerHTML = '';
    _renderSubHeader(el, 'Extract Proposals', true);

    var wrap = document.createElement('div');
    wrap.className = 'sempkm-slash-ai-panel';
    wrap.setAttribute('data-testid', 'slash-extract-panel');

    if (_extractState.loading) {
      var loading = document.createElement('div');
      loading.className = 'sempkm-slash-empty';
      loading.textContent = 'Analyzing note for claims, tasks, and links...';
      wrap.appendChild(loading);
    } else if (_extractState.error) {
      var errEl = document.createElement('div');
      errEl.className = 'sempkm-slash-ai-error';
      errEl.textContent = _extractState.error;
      wrap.appendChild(errEl);
    } else if (!_extractState.proposals.length) {
      var empty = document.createElement('div');
      empty.className = 'sempkm-slash-empty';
      empty.textContent = 'No extractable claims, tasks, or links found.';
      wrap.appendChild(empty);
    } else {
      var list = document.createElement('div');
      list.className = 'sempkm-slash-extract-list';
      _extractState.proposals.forEach(function (p) {
        var rowLabel = document.createElement('label');
        rowLabel.className = 'sempkm-slash-extract-item';
        rowLabel.setAttribute('data-testid', 'slash-extract-item');

        var cb = document.createElement('input');
        cb.type = 'checkbox';
        cb.checked = !!_extractState.checked[p.id];
        cb.addEventListener('change', function () {
          _extractState.checked[p.id] = cb.checked;
        });

        var meta = document.createElement('span');
        meta.className = 'sempkm-slash-extract-meta';
        var badge = document.createElement('span');
        badge.className = 'sempkm-slash-option-badge';
        badge.textContent = String(p.kind || 'item').toUpperCase();
        var titleSpan = document.createElement('span');
        titleSpan.className = 'sempkm-slash-option-title';
        titleSpan.textContent = p.title || '';
        meta.appendChild(badge);
        meta.appendChild(titleSpan);

        rowLabel.appendChild(cb);
        rowLabel.appendChild(meta);
        list.appendChild(rowLabel);
      });
      wrap.appendChild(list);

      var actions = document.createElement('div');
      actions.className = 'sempkm-slash-ai-actions';
      var applyBtn = document.createElement('button');
      applyBtn.type = 'button';
      applyBtn.className = 'sempkm-slash-ai-btn sempkm-slash-ai-btn--primary';
      applyBtn.textContent = 'Apply Selected';
      applyBtn.setAttribute('data-testid', 'slash-extract-apply');
      applyBtn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        _applyExtractedProposals();
      });
      actions.appendChild(applyBtn);
      wrap.appendChild(actions);
    }

    el.appendChild(wrap);
    _showPopup();
    _positionPopup(currentView, activeContext);
  }

  function _executeTemplateCommand() {
    var viewRef = currentView;
    var ctx = _liveSlashRange();
    if (!viewRef || !ctx) { close(); return; }
    var tabEl = (viewRef.dom && typeof viewRef.dom.closest === 'function')
      ? viewRef.dom.closest('.object-tab')
      : null;
    var typeInput = tabEl ? tabEl.querySelector('input[name="type_iri"]') : null;
    var typeIri = (typeInput && typeInput.value) ? typeInput.value : 'urn:sempkm:model:basic-pkm:Note';
    var titleEl = tabEl ? tabEl.querySelector('.object-toolbar-title') : null;
    var objTitle = titleEl ? (titleEl.textContent || '').trim() : '';

    var fetchFn = _getFetch();
    if (typeof fetchFn !== 'function') {
      close();
      return;
    }

    var url = '/browser/objects/body-template?type=' + encodeURIComponent(typeIri);
    close();
    Promise.resolve(fetchFn(url, { credentials: 'same-origin', silent: true }))
      .then(function (resp) { return resp && resp.ok ? resp.json() : null; })
      .then(function (data) {
        if (!viewRef || viewRef._sempkmDestroyed || !viewRef.state) return;
        var tmpl = (data && (data.expanded || data.template)) ? String(data.expanded || data.template) : '';
        if (objTitle && tmpl.indexOf('{{title}}') !== -1) {
          tmpl = tmpl.replace(/\{\{title\}\}/g, objTitle);
        }
        var docText = viewRef.state.doc.toString();
        var liveCtx = findSlashCommandContext(docText, viewRef.state.selection.main.head) || ctx;
        if (!tmpl) {
          viewRef.dispatch({
            changes: { from: liveCtx.from, to: liveCtx.to, insert: '' },
            selection: { anchor: liveCtx.from }
          });
          viewRef.focus();
          if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
            window.SemPKM.showToast('No body template configured for this type', { type: 'info' });
          }
          return;
        }
        viewRef.dispatch({
          changes: { from: liveCtx.from, to: liveCtx.to, insert: tmpl },
          selection: { anchor: liveCtx.from + tmpl.length }
        });
        viewRef.focus();
      })
      .catch(function () {
        if (viewRef && !viewRef._sempkmDestroyed) viewRef.focus();
      });
  }

  function _executeCreateTypedStub(stubTitle) {
    if (!selectedType || !stubTitle) return;
    var typeIri = selectedType.iri;
    var viewRef = currentView;
    var ctx = _liveSlashRange();
    close();

    if (viewRef && ctx) {
      var linkText = '[[' + stubTitle + ']]';
      viewRef.dispatch({
        changes: { from: ctx.from, to: ctx.to, insert: linkText },
        selection: { anchor: ctx.from + linkText.length }
      });
      viewRef.focus();
    }

    var fetchFn = _getFetch();
    if (typeof fetchFn !== 'function') return;
    Promise.resolve(fetchFn('/browser/slash/create-stub', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ type_iri: typeIri, title: stubTitle }),
      silent: true
    }))
      .then(function (resp) { return resp && resp.ok ? resp.json() : null; })
      .then(function (data) {
        if (!data || !data.iri) return;
        if (window.SemPKM && typeof window.SemPKM.refreshNavTree === 'function') {
          window.SemPKM.refreshNavTree();
        }
        if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
          window.SemPKM.showToast('Created ' + (data.typeLabel || 'Object') + ': ' + (data.title || stubTitle), { type: 'success' });
        }
      })
      .catch(function (err) {
        console.warn('Create typed stub failed:', err);
      });
  }

  function _executeApplyTag(tagVal) {
    var cleanTag = String(tagVal || '').trim().replace(/^#/, '').trim();
    if (!cleanTag) return;
    var viewRef = currentView;
    var ctx = _liveSlashRange();
    close();

    if (viewRef && ctx) {
      var tagInsert = '#' + cleanTag + ' ';
      viewRef.dispatch({
        changes: { from: ctx.from, to: ctx.to, insert: tagInsert },
        selection: { anchor: ctx.from + tagInsert.length }
      });
      viewRef.focus();
    }

    var fetchFn = _getFetch();
    if (!objectIri || typeof fetchFn !== 'function') return;
    Promise.resolve(fetchFn('/browser/slash/add-tag', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ iri: objectIri, tag: cleanTag }),
      silent: true
    }))
      .then(function (resp) { return resp && resp.ok ? resp.json() : null; })
      .then(function (data) {
        if (!data) return;
        if (typeof document !== 'undefined' && typeof CustomEvent === 'function') {
          document.dispatchEvent(new CustomEvent('sempkm:inbox-updated', { detail: { iri: objectIri } }));
        }
        if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
          window.SemPKM.showToast('Tagged #' + cleanTag, { type: 'success' });
        }
      })
      .catch(function (err) {
        console.warn('Add tag via slash command failed:', err);
      });
  }

  function _accept(index) {
    var chosen = items[index];
    if (!chosen) return false;

    if (chosen.kind === 'command') {
      if (chosen.id === 'link') {
        _replaceSlashWith('[[', 2);
        return true;
      }
      if (chosen.id === 'type') {
        _openTypeSelectMenu();
        return true;
      }
      if (chosen.id === 'tag') {
        _openTagMenu();
        return true;
      }
      if (chosen.id === 'template') {
        _executeTemplateCommand();
        return true;
      }
      if (chosen.id === 'callout') {
        _openCalloutMenu();
        return true;
      }
      if (chosen.id === 'date') {
        _openDateMenu();
        return true;
      }
      if (chosen.id === 'ask') {
        _openAiAskMenu();
        return true;
      }
      if (chosen.id === 'summarize') {
        _executeSummarizeCommand();
        return true;
      }
      if (chosen.id === 'suggest-links') {
        _openSuggestLinksMenu();
        return true;
      }
      if (chosen.id === 'extract') {
        _openExtractMenu();
        return true;
      }
      return false;
    }

    if (chosen.kind === 'ai-neighbor') {
      var linkText = formatNeighborWikilink(chosen);
      _replaceSlashWith(linkText, linkText.length);
      return true;
    }

    if (chosen.kind === 'callout') {
      var spec = buildSlashCalloutText(chosen.variant);
      _replaceSlashWith(spec.text, spec.cursorOffset);
      return true;
    }

    if (chosen.kind === 'date') {
      var dateText = buildSlashDateInsert(chosen.dateKind);
      _replaceSlashWith(dateText, dateText.length);
      return true;
    }

    if (chosen.kind === 'type') {
      _openTypeObjectMenu({ iri: chosen.typeIri, label: chosen.label, icon: chosen.icon });
      return true;
    }

    if (chosen.kind === 'type-existing') {
      _replaceSlashWith('[[' + chosen.title + ']]');
      return true;
    }

    if (chosen.kind === 'type-create-stub') {
      _executeCreateTypedStub(chosen.stubTitle);
      return true;
    }

    if (chosen.kind === 'tag-apply') {
      _executeApplyTag(chosen.tag);
      return true;
    }

    return false;
  }

  function onUpdate(update) {
    if (!update.docChanged && !update.selectionSet) return;
    currentView = update.view;
    if (mode !== 'commands' && isOpen) {
      return;
    }
    var sel = update.state.selection.main;
    if (!sel.empty) {
      if (isOpen) close();
      _suppressedFrom = -1;
      return;
    }
    var ctx = findSlashCommandContext(update.state.doc.toString(), sel.head);
    if (!ctx) {
      _suppressedFrom = -1;
      if (isOpen) close();
      return;
    }
    if (_suppressedFrom !== -1 && ctx.from === _suppressedFrom) {
      return;
    }
    _suppressedFrom = -1;
    activeContext = ctx;
    _openCommandsMenu();
  }

  function onKeydown(event) {
    if (!isOpen) return false;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      event.stopPropagation();
      if (typeof event.stopImmediatePropagation === 'function') event.stopImmediatePropagation();
      if (items.length > 0) {
        activeIndex = (activeIndex + 1) % items.length;
        _updateActiveClass();
      }
      return true;
    }
    if (event.key === 'ArrowUp') {
      event.preventDefault();
      event.stopPropagation();
      if (typeof event.stopImmediatePropagation === 'function') event.stopImmediatePropagation();
      if (items.length > 0) {
        activeIndex = (activeIndex - 1 + items.length) % items.length;
        _updateActiveClass();
      }
      return true;
    }
    if (event.key === 'Enter' || event.key === 'Tab') {
      if (items.length > 0) {
        event.preventDefault();
        event.stopPropagation();
        if (typeof event.stopImmediatePropagation === 'function') event.stopImmediatePropagation();
        return _accept(activeIndex);
      }
      close({ suppressCurrentSlash: true });
      return false;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      if (typeof event.stopImmediatePropagation === 'function') event.stopImmediatePropagation();
      if (mode === 'type-object') {
        _openTypeSelectMenu();
        return true;
      }
      if (mode !== 'commands') {
        _openCommandsMenu();
        if (currentView) currentView.focus();
        return true;
      }
      close({ suppressCurrentSlash: true });
      return true;
    }
    return false;
  }

  function registerTeardown(fn) {
    if (typeof fn === 'function') teardownCallbacks.push(fn);
  }

  function destroy() {
    while (teardownCallbacks.length > 0) {
      var fn = teardownCallbacks.pop();
      try { fn(); } catch (_) {}
    }
    close();
    if (popup && popup.parentNode) {
      popup.parentNode.removeChild(popup);
    }
    popup = null;
    currentView = null;
  }

  return {
    get isOpen() { return isOpen; },
    onUpdate: onUpdate,
    onKeydown: onKeydown,
    containsNode: containsNode,
    hasFocus: hasFocus,
    registerTeardown: registerTeardown,
    close: close,
    destroy: destroy
  };
}

/**
 * Attach a lightweight floating [[wikilink]] autocomplete popup to a CodeMirror 6 view.
 * Fetches GET /api/objects/suggest?q=<query>&limit=10 with 120ms debounce.
 */
function _createWikilinkController() {
  var DEBOUNCE_MS = 120;
  var popup = null;
  var items = [];
  var activeIndex = 0;
  var activeContext = null;
  var debounceTimer = null;
  var activeAbort = null;
  var currentView = null;
  var isOpen = false;
  var teardownCallbacks = [];

  function _ensurePopup() {
    if (popup && popup.isConnected) return popup;
    popup = document.createElement('div');
    popup.className = 'sempkm-wikilink-popup';
    popup.setAttribute('role', 'listbox');
    popup.setAttribute('aria-label', 'Wikilink object suggestions');
    popup.hidden = true;
    if (typeof popup.addEventListener === 'function') {
      popup.addEventListener('mousedown', function (e) {
        e.preventDefault();
      });
    }
    if (typeof popup.showPopover === 'function') {
      try {
        popup.setAttribute('popover', 'manual');
      } catch (_) {}
    }
    document.body.appendChild(popup);
    return popup;
  }

  function _showPopup() {
    var el = _ensurePopup();
    el.hidden = false;
    isOpen = true;
    if (typeof el.showPopover === 'function' && el.hasAttribute('popover')) {
      try {
        if (!el.matches(':popover-open')) el.showPopover();
      } catch (_) {}
    }
  }

  function close() {
    isOpen = false;
    activeContext = null;
    items = [];
    activeIndex = 0;
    if (debounceTimer) {
      clearTimeout(debounceTimer);
      debounceTimer = null;
    }
    if (activeAbort) {
      activeAbort.abort();
      activeAbort = null;
    }
    if (popup) {
      if (typeof popup.hidePopover === 'function' && popup.hasAttribute('popover')) {
        try {
          if (popup.matches(':popover-open')) popup.hidePopover();
        } catch (_) {}
      }
      popup.hidden = true;
      popup.innerHTML = '';
    }
  }

  function _positionPopup(view, ctx) {
    if (!popup || !view || !ctx) return;
    var coords = view.coordsAtPos(ctx.queryFrom) || view.coordsAtPos(ctx.to);
    if (!coords) return;

    var margin = 8;
    var popupWidth = popup.offsetWidth || 280;
    var popupHeight = popup.offsetHeight || 200;
    var left = Math.min(Math.max(margin, coords.left), Math.max(margin, window.innerWidth - popupWidth - margin));
    var top = coords.bottom + 4;
    if (top + popupHeight > window.innerHeight - margin && coords.top - popupHeight - 4 > margin) {
      top = coords.top - popupHeight - 4;
    }
    popup.style.left = Math.round(left) + 'px';
    popup.style.top = Math.round(top) + 'px';
  }

  function _hasExactMatch(list, query) {
    var clean = String(query || '').trim().toLowerCase();
    if (!clean) return true;
    for (var i = 0; i < list.length; i++) {
      var item = list[i];
      if (item && String(item.title || '').trim().toLowerCase() === clean) {
        return true;
      }
    }
    return false;
  }

  function _createNoteForWikilink(title, sourceIri) {
    var fetchFn = (window.SemPKM && window.SemPKM.apiFetch) || window.apiFetch || window.fetch;
    if (typeof fetchFn !== 'function') return;
    Promise.resolve(fetchFn('/browser/wikilinks/create-note', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: title, source_iri: sourceIri || '' }),
      silent: true
    }))
      .then(function (resp) { return resp && resp.ok ? resp.json() : null; })
      .then(function (data) {
        if (!data || !data.iri) return;
        if (window.SemPKM && typeof window.SemPKM.refreshNavTree === 'function') {
          window.SemPKM.refreshNavTree();
        }
        if (sourceIri && window.SemPKM && typeof window.SemPKM.refreshRightPaneSection === 'function') {
          window.SemPKM.refreshRightPaneSection(sourceIri, 'relations');
        }
        if (window.SemPKM && typeof window.SemPKM.showToast === 'function') {
          window.SemPKM.showToast((data.created ? 'Created Note: ' : 'Linked Note: ') + (data.title || title));
        }
      })
      .catch(function (err) {
        console.warn('Create note from wikilink autocomplete failed:', err);
      });
  }

  function _accept(index) {
    if (!currentView || !activeContext || !items.length) return false;
    var chosen = items[index];
    if (!chosen) return false;

    var docText = currentView.state.doc.toString();
    var sel = currentView.state.selection.main;
    var liveCtx = findWikilinkContext(docText, sel.head) || activeContext;
    var spec = buildWikilinkInsert(docText, liveCtx, chosen);
    currentView.dispatch({
      changes: { from: spec.from, to: spec.to, insert: spec.insert },
      selection: { anchor: spec.anchor }
    });
    if (chosen.isCreate && chosen.title) {
      var tabEl = (currentView.dom && typeof currentView.dom.closest === 'function')
        ? currentView.dom.closest('.object-tab')
        : null;
      var sourceIri = tabEl && tabEl.dataset ? (tabEl.dataset.objectIri || '') : '';
      _createNoteForWikilink(chosen.title, sourceIri);
    }
    close();
    currentView.focus();
    return true;
  }

  function _render() {
    var el = _ensurePopup();
    el.innerHTML = '';

    var queryTitle = activeContext && activeContext.query ? activeContext.query.trim() : '';
    if (queryTitle && !_hasExactMatch(items, queryTitle)) {
      var alreadyHasCreate = items.some(function (it) { return it && it.isCreate; });
      if (!alreadyHasCreate) {
        items = items.concat([{
          iri: '',
          title: queryTitle,
          typeLabel: 'Create Note',
          typeIcon: 'file-plus',
          isCreate: true
        }]);
      }
    }

    if (!items.length) {
      var empty = document.createElement('div');
      empty.className = 'sempkm-wikilink-empty';
      empty.textContent = 'No matching objects';
      el.appendChild(empty);
      _showPopup();
      _positionPopup(currentView, activeContext);
      return;
    }

    items.forEach(function (item, idx) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'sempkm-wikilink-option'
        + (item.isCreate ? ' sempkm-wikilink-create-option' : '')
        + (idx === activeIndex ? ' is-active' : '');
      btn.setAttribute('role', 'option');
      btn.setAttribute('aria-selected', idx === activeIndex ? 'true' : 'false');
      if (item.isCreate) {
        btn.setAttribute('data-testid', 'wikilink-autocomplete-create-note');
      }

      var iconSpan = document.createElement('span');
      iconSpan.className = 'sempkm-wikilink-icon';
      if (item.typeColor) iconSpan.style.setProperty('--type-color', item.typeColor);
      var ico = document.createElement('i');
      ico.setAttribute('data-lucide', item.typeIcon || 'circle');
      iconSpan.appendChild(ico);

      var titleSpan = document.createElement('span');
      titleSpan.className = 'sempkm-wikilink-title';
      titleSpan.textContent = item.isCreate
        ? ('Create Note "' + (item.title || '') + '"')
        : (item.title || item.iri);

      var typeSpan = document.createElement('span');
      typeSpan.className = 'sempkm-wikilink-type';
      typeSpan.textContent = item.typeLabel || 'Object';

      btn.appendChild(iconSpan);
      btn.appendChild(titleSpan);
      btn.appendChild(typeSpan);

      btn.addEventListener('mousedown', function (e) {
        e.preventDefault();
        e.stopPropagation();
        _accept(idx);
      });
      btn.addEventListener('click', function (e) {
        e.preventDefault();
        e.stopPropagation();
        if (isOpen) {
          _accept(idx);
        }
      });
      btn.addEventListener('mouseenter', function () {
        activeIndex = idx;
        _updateActiveClass();
      });
      el.appendChild(btn);
    });

    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons({ root: el });
    }
    _showPopup();
    _positionPopup(currentView, activeContext);
  }

  function _updateActiveClass() {
    if (!popup) return;
    var opts = popup.querySelectorAll('.sempkm-wikilink-option');
    opts.forEach(function (opt, i) {
      var active = i === activeIndex;
      opt.classList.toggle('is-active', active);
      opt.setAttribute('aria-selected', active ? 'true' : 'false');
      if (active && typeof opt.scrollIntoView === 'function') {
        opt.scrollIntoView({ block: 'nearest' });
      }
    });
  }

  function _fetchSuggestions(query, view, ctx) {
    if (activeAbort) {
      activeAbort.abort();
      activeAbort = null;
    }
    var controller = new AbortController();
    activeAbort = controller;
    var url = '/api/objects/suggest?q=' + encodeURIComponent(query) + '&limit=10';
    var fetchFn = (window.SemPKM && window.SemPKM.apiFetch) || window.apiFetch;
    var reqPromise = typeof fetchFn === 'function'
      ? fetchFn(url, { signal: controller.signal, credentials: 'same-origin', silent: true })
      : fetch(url, { signal: controller.signal, credentials: 'same-origin' });

    reqPromise
      .then(function (resp) {
        if (!resp || !resp.ok) return [];
        return resp.json();
      })
      .then(function (data) {
        if (controller.signal.aborted) return;
        // Re-verify cursor is still inside the same wikilink context
        if (!view || !view.state) return;
        var sel = view.state.selection.main;
        if (!sel.empty) { close(); return; }
        var latestCtx = findWikilinkContext(view.state.doc.toString(), sel.head);
        if (!latestCtx || latestCtx.from !== ctx.from) {
          close();
          return;
        }
        activeContext = latestCtx;
        currentView = view;
        items = Array.isArray(data) ? data : [];
        activeIndex = 0;
        _render();
      })
      .catch(function (err) {
        if (err && err.name === 'AbortError') return;
        close();
      });
  }

  function onUpdate(update) {
    if (!update.docChanged && !update.selectionSet) return;
    currentView = update.view;
    var sel = update.state.selection.main;
    if (!sel.empty) {
      if (isOpen) close();
      return;
    }
    var ctx = findWikilinkContext(update.state.doc.toString(), sel.head);
    if (!ctx) {
      if (isOpen || debounceTimer || activeAbort) close();
      return;
    }
    activeContext = ctx;
    if (debounceTimer) clearTimeout(debounceTimer);
    debounceTimer = setTimeout(function () {
      debounceTimer = null;
      _fetchSuggestions(ctx.query, update.view, ctx);
    }, DEBOUNCE_MS);
  }

  function onKeydown(event) {
    if (!isOpen) return false;
    if (event.key === 'ArrowDown') {
      event.preventDefault();
      event.stopPropagation();
      if (typeof event.stopImmediatePropagation === 'function') {
        event.stopImmediatePropagation();
      }
      if (items.length > 0) {
        activeIndex = (activeIndex + 1) % items.length;
        _updateActiveClass();
      }
      return true;
    }
    if (event.key === 'ArrowUp') {
      event.preventDefault();
      event.stopPropagation();
      if (typeof event.stopImmediatePropagation === 'function') {
        event.stopImmediatePropagation();
      }
      if (items.length > 0) {
        activeIndex = (activeIndex - 1 + items.length) % items.length;
        _updateActiveClass();
      }
      return true;
    }
    if (event.key === 'Enter' || event.key === 'Tab') {
      if (items.length > 0) {
        event.preventDefault();
        event.stopPropagation();
        if (typeof event.stopImmediatePropagation === 'function') {
          event.stopImmediatePropagation();
        }
        return _accept(activeIndex);
      }
      close();
      return false;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      if (typeof event.stopImmediatePropagation === 'function') {
        event.stopImmediatePropagation();
      }
      close();
      return true;
    }
    return false;
  }

  function registerTeardown(fn) {
    if (typeof fn === 'function') {
      teardownCallbacks.push(fn);
    }
  }

  function destroy() {
    while (teardownCallbacks.length > 0) {
      var fn = teardownCallbacks.pop();
      try { fn(); } catch (_) {}
    }
    close();
    if (popup && popup.parentNode) {
      popup.parentNode.removeChild(popup);
    }
    popup = null;
    currentView = null;
  }

  return {
    get isOpen() { return isOpen; },
    onUpdate: onUpdate,
    onKeydown: onKeydown,
    registerTeardown: registerTeardown,
    close: close,
    destroy: destroy
  };
}

/**
 * Apply an inline Markdown formatting action directly to a CodeMirror view.
 */
function _applyFormatting(view, action) {
  var state = view.state;
  var selection = state.selection.main;
  var selectedText = state.sliceDoc(selection.from, selection.to);

  var replacement = '';
  var nextAnchor = null;
  switch (action) {
    case 'bold':
      replacement = '**' + (selectedText || 'bold text') + '**';
      break;
    case 'italic':
      replacement = '_' + (selectedText || 'italic text') + '_';
      break;
    case 'heading':
      replacement = '## ' + (selectedText || 'Heading');
      break;
    case 'list':
      replacement = selectedText
        ? selectedText.split('\n').map(function (line) { return '- ' + line; }).join('\n')
        : '- list item';
      break;
    case 'ordered-list':
      replacement = selectedText
        ? selectedText.split('\n').map(function (line, i) { return (i + 1) + '. ' + line; }).join('\n')
        : '1. list item';
      break;
    case 'quote':
      replacement = selectedText
        ? selectedText.split('\n').map(function (line) { return '> ' + line; }).join('\n')
        : '> quote';
      break;
    case 'code':
      replacement = '`' + (selectedText || 'code') + '`';
      break;
    case 'link':
      replacement = '[' + (selectedText || 'link text') + '](url)';
      break;
    case 'link-to-object':
      if (selectedText) {
        replacement = '[[' + selectedText + ']]';
        nextAnchor = selection.from + 2 + selectedText.length;
      } else {
        replacement = '[[';
        nextAnchor = selection.from + 2;
      }
      break;
    default:
      return false;
  }

  var tx = {
    changes: { from: selection.from, to: selection.to, insert: replacement }
  };
  if (nextAnchor !== null) {
    tx.selection = { anchor: nextAnchor };
  }
  view.dispatch(tx);
  view.focus();
  return true;
}

/**
 * Initialize a CodeMirror 6 editor in the specified container.
 *
 * @param {string} containerId - DOM element ID for the editor container
 * @param {string} initialContent - Initial Markdown text content
 * @param {string} objectIri - Object IRI for save targeting and dirty tracking
 * @returns {EditorView|null} The created editor view instance
 */
export function initEditor(containerId, initialContent, objectIri) {
  var cm = _getCM();
  if (!cm || !cm.EditorView || !cm.EditorState) {
    console.warn('CodeMirror Markdown bundle not loaded yet');
    return null;
  }

  var EditorView = cm.EditorView;
  var keymap = cm.keymap;
  var EditorState = cm.EditorState;
  var basicSetup = cm.basicSetup;
  var markdown = cm.markdown;

  var container = document.getElementById(containerId);
  if (!container) {
    console.warn('Editor container not found:', containerId);
    return null;
  }

  // Destroy existing editor for this object if present
  if (editors[objectIri]) {
    destroyEditor(objectIri);
  }

  // Clear container content
  container.innerHTML = '';

  // Track whether content has changed from the initial state
  var savedContent = initialContent || '';
  var wikilinkCtrl = _createWikilinkController();
  var slashCtrl = _createSlashController(wikilinkCtrl, objectIri);

  var editorSection = container.closest ? container.closest('.object-body-editor') : null;
  var wordCountEl = editorSection ? editorSection.querySelector('.editor-word-count') : null;
  function _updateWordCount(text) {
    if (!wordCountEl) {
      var sec = container.closest ? container.closest('.object-body-editor') : null;
      wordCountEl = sec ? sec.querySelector('.editor-word-count') : null;
    }
    if (wordCountEl) {
      wordCountEl.textContent = formatWordAndCharCount(text);
    }
  }
  _updateWordCount(savedContent);

  var extensions = [
    basicSetup,
    markdown(),
    EditorView.lineWrapping,
    _getEditorTheme(EditorView),
    EditorView.domEventHandlers({
      blur: function (event) {
        wikilinkCtrl.close();
        var nextTarget = event && event.relatedTarget ? event.relatedTarget : null;
        if (!slashCtrl.containsNode(nextTarget)) {
          setTimeout(function () {
            if (!slashCtrl.hasFocus()) {
              slashCtrl.close();
            }
          }, 100);
        }
        return false;
      },
      dragover: function (event) {
        var dt = event && event.dataTransfer;
        var types = dt && dt.types ? Array.prototype.slice.call(dt.types) : [];
        if (types.indexOf('Files') !== -1) {
          event.preventDefault();
          if (dt) {
            try { dt.dropEffect = 'copy'; } catch (_) {}
          }
          return true;
        }
        return false;
      },
      drop: function (event, view) {
        var files = extractImageFiles(event && event.dataTransfer);
        if (!files.length) return false;
        event.preventDefault();
        event.stopPropagation();
        var pos = null;
        if (view && typeof view.posAtCoords === 'function' && event) {
          pos = view.posAtCoords({ x: event.clientX, y: event.clientY });
        }
        var sel = view.state.selection.main;
        var from = (typeof pos === 'number' && pos >= 0) ? pos : sel.from;
        var to = (typeof pos === 'number' && pos >= 0) ? pos : sel.to;
        _handleImageFiles(view, files, from, to);
        return true;
      },
      paste: function (event, view) {
        var files = extractImageFiles(event && event.clipboardData);
        if (!files.length) return false;
        event.preventDefault();
        event.stopPropagation();
        var sel = view.state.selection.main;
        _handleImageFiles(view, files, sel.from, sel.to);
        return true;
      }
    }),
    keymap.of([
      {
        key: 'Mod-s',
        run: function () {
          saveBody(objectIri, view);
          return true;
        }
      },
      {
        key: 'Escape',
        run: function () {
          var tabEl = (view && view.dom && typeof view.dom.closest === 'function')
            ? view.dom.closest('.object-tab')
            : null;
          if (tabEl && window.SemPKM && typeof window.SemPKM.exitBodyEdit === 'function') {
            var bodyRegion = tabEl.querySelector('.object-body-region');
            var safeId = (bodyRegion && bodyRegion.dataset && bodyRegion.dataset.safeId)
              ? bodyRegion.dataset.safeId
              : encodeURIComponent(objectIri).replace(/%/g, '_');
            window.SemPKM.exitBodyEdit(safeId, objectIri);
            return true;
          }
          return false;
        }
      },
      {
        key: 'Mod-b',
        run: function () {
          return _applyFormatting(view, 'bold');
        }
      },
      {
        key: 'Mod-i',
        run: function () {
          return _applyFormatting(view, 'italic');
        }
      }
    ]),
    // Update listener: track dirty state, live word/char count + trigger [[wikilink]] autocomplete
    EditorView.updateListener.of(function (update) {
      if (update.docChanged) {
        var targetView = (update && update.view) || view;
        if (
          targetView &&
          targetView._sempkmPendingUploads &&
          targetView._sempkmPendingUploads.length &&
          update.changes &&
          typeof update.changes.mapPos === 'function'
        ) {
          for (var u = 0; u < targetView._sempkmPendingUploads.length; u++) {
            targetView._sempkmPendingUploads[u].hintPos = update.changes.mapPos(
              targetView._sempkmPendingUploads[u].hintPos,
              1
            );
          }
        }
        var currentContent = update.state.doc.toString();
        _updateWordCount(currentContent);
        if (currentContent !== view._sempkmSavedContent) {
          if (typeof window.SemPKM.markDirty === 'function') {
            window.SemPKM.markDirty(objectIri, 'body');
          }
        } else {
          if (typeof window.SemPKM.markClean === 'function') {
            window.SemPKM.markClean(objectIri, 'body');
          }
        }
      }
      wikilinkCtrl.onUpdate(update);
      slashCtrl.onUpdate(update);
    })
  ];

  var view = new EditorView({
    state: EditorState.create({
      doc: initialContent || '',
      extensions: extensions
    }),
    parent: container
  });

  // Intercept navigation/accept keys in the capture phase on view.contentDOM so
  // CodeMirror's basicSetup/markdown() bubble-phase keymaps never steal Enter,
  // Tab, ArrowUp, ArrowDown, or Escape while the wikilink or slash popup is open.
  var onCaptureKeydown = function (e) {
    var key = e.key;
    if (slashCtrl.isOpen) {
      if (
        key === 'ArrowDown' ||
        key === 'ArrowUp' ||
        key === 'Enter' ||
        key === 'Tab' ||
        key === 'Escape'
      ) {
        if (slashCtrl.onKeydown(e)) {
          e.preventDefault();
          e.stopPropagation();
          if (typeof e.stopImmediatePropagation === 'function') {
            e.stopImmediatePropagation();
          }
        }
      }
      return;
    }
    if (!wikilinkCtrl.isOpen) {
      if (key === 'Escape' && !e.defaultPrevented) {
        if (view.dom && view.dom.querySelector('.cm-search')) return;
        if (typeof document !== 'undefined' && document.querySelector('dialog[open]')) return;
        var tabEl = (view && view.dom && typeof view.dom.closest === 'function')
          ? view.dom.closest('.object-tab')
          : null;
        if (tabEl && window.SemPKM && typeof window.SemPKM.exitBodyEdit === 'function') {
          e.preventDefault();
          e.stopPropagation();
          if (typeof e.stopImmediatePropagation === 'function') {
            e.stopImmediatePropagation();
          }
          var bodyRegion = tabEl.querySelector('.object-body-region');
          var safeId = (bodyRegion && bodyRegion.dataset && bodyRegion.dataset.safeId)
            ? bodyRegion.dataset.safeId
            : encodeURIComponent(objectIri).replace(/%/g, '_');
          window.SemPKM.exitBodyEdit(safeId, objectIri);
        }
      }
      return;
    }
    if (
      key === 'ArrowDown' ||
      key === 'ArrowUp' ||
      key === 'Enter' ||
      key === 'Tab' ||
      key === 'Escape'
    ) {
      e.preventDefault();
      e.stopPropagation();
      if (typeof e.stopImmediatePropagation === 'function') {
        e.stopImmediatePropagation();
      }
      wikilinkCtrl.onKeydown(e);
    }
  };
  if (view.contentDOM && typeof view.contentDOM.addEventListener === 'function') {
    view.contentDOM.addEventListener('keydown', onCaptureKeydown, true);
    wikilinkCtrl.registerTeardown(function () {
      if (view.contentDOM && typeof view.contentDOM.removeEventListener === 'function') {
        view.contentDOM.removeEventListener('keydown', onCaptureKeydown, true);
      }
    });
  }

  var onDocMousedown = function (e) {
    if (!slashCtrl.isOpen) return;
    var tgt = e && e.target;
    if (slashCtrl.containsNode(tgt)) return;
    if (view.dom && typeof view.dom.contains === 'function' && view.dom.contains(tgt)) return;
    slashCtrl.close();
  };
  if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
    document.addEventListener('mousedown', onDocMousedown);
    slashCtrl.registerTeardown(function () {
      if (typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
        document.removeEventListener('mousedown', onDocMousedown);
      }
    });
  }

  view._sempkmWikilinkCtrl = wikilinkCtrl;
  view._sempkmSlashCtrl = slashCtrl;
  editors[objectIri] = view;

  // Register cleanup for htmx:beforeCleanupElement
  if (typeof window.SemPKM.registerCleanup === 'function') {
    window.SemPKM.registerCleanup(containerId, function() {
      if (editors[objectIri] === view) {
        destroyEditor(objectIri);
      } else {
        if (view && view._sempkmWikilinkCtrl) {
          view._sempkmWikilinkCtrl.destroy();
          view._sempkmWikilinkCtrl = null;
        }
        if (view && view._sempkmSlashCtrl) {
          view._sempkmSlashCtrl.destroy();
          view._sempkmSlashCtrl = null;
        }
      }
    });
  }

  // Store savedContent reference on the view for access during save
  view._sempkmSavedContent = savedContent;

  return view;
}

/**
 * Save the editor body content to the server.
 *
 * POSTs to /browser/objects/{objectIri}/body via fetch.
 * On success, marks the tab clean and updates the saved content reference.
 *
 * @param {string} objectIri - The object IRI to save body for
 * @param {EditorView} view - The CodeMirror view instance
 */
async function saveBody(objectIri, view) {
  var content = view.state.doc.toString();
  var tabEl = (view && view.dom && typeof view.dom.closest === 'function')
    ? view.dom.closest('.object-tab')
    : null;
  var statusEl = tabEl ? tabEl.querySelector('.editor-status') : null;
  if (!statusEl && window.SemPKM && typeof window.SemPKM.getActiveEditorArea === 'function') {
    var activeArea = window.SemPKM.getActiveEditorArea();
    statusEl = activeArea ? activeArea.querySelector('.editor-status') : null;
  }
  if (!statusEl) {
    statusEl = document.getElementById('editor-status') || document.querySelector('.editor-status');
  }

  if (statusEl) {
    statusEl.textContent = 'Saving...';
    statusEl.className = 'editor-status saving';
  }

  try {
    var bodyContainer = tabEl ? tabEl.querySelector('.codemirror-container') : null;
    var bodyPredicate = bodyContainer && bodyContainer.dataset.bodyPredicate ? bodyContainer.dataset.bodyPredicate : '';
    var bodyUrl = '/browser/objects/' + encodeURIComponent(objectIri) + '/body';
    if (bodyPredicate) bodyUrl += '?predicate=' + encodeURIComponent(bodyPredicate);
    var response = await apiFetch(bodyUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'text/plain' },
      body: content,
      silent: true
    });

    // apiFetch only returns on 2xx — success path
    view._sempkmSavedContent = content;
    if (bodyContainer) {
      bodyContainer.dataset.initialContent = content;
    }
    var mdSrc = tabEl ? tabEl.querySelector('script[id^="md-source-"]') : null;
    if (mdSrc) {
      mdSrc.textContent = content;
    }

    if (typeof window.SemPKM.markClean === 'function') {
      window.SemPKM.markClean(objectIri, 'body');
    }
    if (typeof window.SemPKM.invalidateTooltipCache === 'function') {
      window.SemPKM.invalidateTooltipCache(objectIri);
    }
    if (typeof window.SemPKM.refreshRightPaneSection === 'function') {
      window.SemPKM.refreshRightPaneSection(objectIri, 'relations');
    }

    if (statusEl) {
      statusEl.textContent = 'Saved';
      statusEl.className = 'editor-status saved';
      setTimeout(function () {
        statusEl.textContent = '';
        statusEl.className = 'editor-status';
      }, 2000);
    }
  } catch (err) {
    console.error('Body save error:', err);
    if (statusEl) {
      statusEl.textContent = 'Save failed';
      statusEl.className = 'editor-status error';
    }
  }
}

/**
 * Execute a toolbar formatting action on the active editor.
 *
 * @param {string} action - The action name (bold, italic, heading, link)
 */
export function editorAction(action, triggerEl) {
  // Resolve target tab: clicked toolbar button's tab -> active Dockview pane -> single-tab fallback
  var tab = (triggerEl && typeof triggerEl.closest === 'function')
    ? triggerEl.closest('.object-tab')
    : null;
  if (!tab && window.SemPKM && typeof window.SemPKM.getActiveEditorArea === 'function') {
    var activeArea = window.SemPKM.getActiveEditorArea();
    if (activeArea) {
      tab = activeArea.querySelector('.object-tab');
    }
  }
  if (!tab) {
    tab = document.querySelector('.object-tab');
  }
  if (!tab) return;

  var iri = tab.dataset.objectIri;
  var view = editors[iri];
  if (!view) return;

  _applyFormatting(view, action);
}

/**
 * Get the editor view for a given object IRI.
 *
 * @param {string} objectIri - The object IRI
 * @returns {EditorView|null} The editor view or null
 */
export function getEditor(objectIri) {
  return editors[objectIri] || null;
}

/**
 * Destroy the editor for a given object IRI.
 *
 * @param {string} objectIri - The object IRI
 */
export function destroyEditor(objectIri) {
  if (editors[objectIri]) {
    editors[objectIri]._sempkmDestroyed = true;
    if (editors[objectIri]._sempkmPendingUploads) {
      editors[objectIri]._sempkmPendingUploads.length = 0;
    }
    if (editors[objectIri]._sempkmWikilinkCtrl) {
      editors[objectIri]._sempkmWikilinkCtrl.destroy();
      editors[objectIri]._sempkmWikilinkCtrl = null;
    }
    if (editors[objectIri]._sempkmSlashCtrl) {
      editors[objectIri]._sempkmSlashCtrl.destroy();
      editors[objectIri]._sempkmSlashCtrl = null;
    }
    editors[objectIri].destroy();
    delete editors[objectIri];
  }
}

// No-op: CSS custom properties auto-adapt to theme changes, no reconfigure needed
window.SemPKM.switchEditorThemes = function() {};

// Expose functions globally for use from non-module scripts and onclick handlers
window.SemPKM.initEditor = initEditor;
window.SemPKM.editorAction = editorAction;
window.SemPKM.getEditor = getEditor;
window.SemPKM.destroyEditor = destroyEditor;
window.SemPKM.findWikilinkContext = findWikilinkContext;
window.SemPKM.buildWikilinkInsert = buildWikilinkInsert;
window.SemPKM.computeWordAndCharCount = computeWordAndCharCount;
window.SemPKM.formatWordAndCharCount = formatWordAndCharCount;
window.SemPKM.extractImageFiles = extractImageFiles;
window.SemPKM.buildUploadingPlaceholder = buildUploadingPlaceholder;
window.SemPKM.deriveAltText = deriveAltText;
window.SemPKM.buildImageMarkdown = buildImageMarkdown;
window.SemPKM.SLASH_COMMANDS = SLASH_COMMANDS;
window.SemPKM.SLASH_COMMANDS_TIER2 = SLASH_COMMANDS_TIER2;
window.SemPKM.ALL_SLASH_COMMANDS = ALL_SLASH_COMMANDS;
window.SemPKM.findSlashCommandContext = findSlashCommandContext;
window.SemPKM.filterSlashCommands = filterSlashCommands;
window.SemPKM.formatIsoDateLocal = formatIsoDateLocal;
window.SemPKM.buildSlashCalloutText = buildSlashCalloutText;
window.SemPKM.buildSlashDateInsert = buildSlashDateInsert;
window.SemPKM.formatAskAnswerInsert = formatAskAnswerInsert;
window.SemPKM.buildSummaryCallout = buildSummaryCallout;
window.SemPKM.formatNeighborWikilink = formatNeighborWikilink;
window.SemPKM.buildExtractCommands = buildExtractCommands;
