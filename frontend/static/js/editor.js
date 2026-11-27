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
 * Apply an inline Markdown formatting action directly to a CodeMirror view.
 */
function _applyFormatting(view, action) {
  var state = view.state;
  var selection = state.selection.main;
  var selectedText = state.sliceDoc(selection.from, selection.to);

  var replacement = '';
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
    default:
      return false;
  }

  view.dispatch({
    changes: { from: selection.from, to: selection.to, insert: replacement }
  });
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
    editors[objectIri].destroy();
    delete editors[objectIri];
  }

  // Clear container content
  container.innerHTML = '';

  // Track whether content has changed from the initial state
  var savedContent = initialContent || '';

  var extensions = [
    basicSetup,
    markdown(),
    EditorView.lineWrapping,
    _getEditorTheme(EditorView),
    keymap.of([
      {
        key: 'Mod-s',
        run: function () {
          saveBody(objectIri, view);
          return true;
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
    // Update listener: track dirty state on document changes
    EditorView.updateListener.of(function (update) {
      if (update.docChanged) {
        var currentContent = update.state.doc.toString();
        if (currentContent !== savedContent) {
          if (typeof window.SemPKM.markDirty === 'function') {
            window.SemPKM.markDirty(objectIri);
          }
        }
      }
    })
  ];

  var view = new EditorView({
    state: EditorState.create({
      doc: initialContent || '',
      extensions: extensions
    }),
    parent: container
  });

  editors[objectIri] = view;

  // Register cleanup for htmx:beforeCleanupElement
  if (typeof window.SemPKM.registerCleanup === 'function') {
    window.SemPKM.registerCleanup(containerId, function() {
      if (editors[objectIri]) {
        editors[objectIri].destroy();
        delete editors[objectIri];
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
    var response = await apiFetch('/browser/objects/' + encodeURIComponent(objectIri) + '/body', {
      method: 'POST',
      headers: { 'Content-Type': 'text/plain' },
      body: content,
      silent: true
    });

    // apiFetch only returns on 2xx — success path
    view._sempkmSavedContent = content;

    if (typeof window.SemPKM.markClean === 'function') {
      window.SemPKM.markClean(objectIri);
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
