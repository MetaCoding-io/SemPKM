/**
 * SemPKM Native <dialog> Command Palette (replaces ninja-keys@1.2.2).
 *
 * Registers the <ninja-keys> custom element in Light DOM backed by a native
 * <dialog> top-layer modal with ARIA combobox/listbox semantics, keyboard
 * navigation, section grouping, parent/child drill-down, hotkey chips, and
 * live 'change' CustomEvent ({ detail: { search } }) for full-text search.
 */
(function () {
  'use strict';

  function _formatHotkey(hotkey) {
    if (!hotkey) return [];
    var parts = String(hotkey).split(',')[0].trim().split('+');
    var isMac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent || '');
    return parts.map(function (p) {
      var k = p.trim().toLowerCase();
      if (k === 'cmd' || k === 'meta') return isMac ? '⌘' : 'Ctrl';
      if (k === 'ctrl') return 'Ctrl';
      if (k === 'alt') return isMac ? '⌥' : 'Alt';
      if (k === 'shift') return isMac ? '⇧' : 'Shift';
      if (k === 'enter') return '↵';
      if (k === 'escape' || k === 'esc') return 'Esc';
      return k.length === 1 ? k.toUpperCase() : p.trim();
    });
  }

  class SemPKMCommandPalette extends HTMLElement {
    constructor() {
      super();
      this._data = [];
      this._currentParent = null;
      this._search = '';
      this._activeIndex = 0;
      this._visibleItems = [];
      this._built = false;
      this._dialog = null;
      this._input = null;
      this._list = null;
      this._breadcrumb = null;
      this._empty = null;
    }

    connectedCallback() {
      this._ensureDOM();
    }

    get data() {
      return this._data;
    }

    set data(val) {
      this._data = Array.isArray(val) ? val : [];
      if (this._dialog && this._dialog.open) {
        this._renderList();
      }
    }

    _ensureDOM() {
      if (this._built) return;
      this._built = true;

      var dialog = document.createElement('dialog');
      dialog.className = 'sempkm-cmdp-dialog';
      dialog.setAttribute('aria-label', 'Command palette');

      var header = document.createElement('div');
      header.className = 'sempkm-cmdp-header';

      var breadcrumb = document.createElement('button');
      breadcrumb.type = 'button';
      breadcrumb.className = 'sempkm-cmdp-crumb';
      breadcrumb.style.display = 'none';
      breadcrumb.title = 'Back to all commands (Backspace)';
      breadcrumb.addEventListener('click', () => {
        this._currentParent = null;
        this._activeIndex = 0;
        this._renderList();
        if (this._input) this._input.focus();
      });

      var searchRow = document.createElement('div');
      searchRow.className = 'sempkm-cmdp-search-row';

      var searchIcon = document.createElement('span');
      searchIcon.className = 'sempkm-cmdp-search-icon';
      searchIcon.setAttribute('aria-hidden', 'true');
      searchIcon.innerHTML = '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>';

      var input = document.createElement('input');
      input.type = 'search';
      input.className = 'sempkm-cmdp-input';
      input.placeholder = this.getAttribute('placeholder') || 'Type a command or search\u2026';
      input.setAttribute('role', 'combobox');
      input.setAttribute('aria-autocomplete', 'list');
      input.setAttribute('aria-expanded', 'true');
      input.setAttribute('aria-controls', 'sempkm-cmdp-listbox');
      input.setAttribute('aria-label', 'Search commands and objects');
      input.autocomplete = 'off';
      input.spellcheck = false;

      var escHint = document.createElement('kbd');
      escHint.className = 'sempkm-cmdp-kbd';
      escHint.textContent = 'Esc';

      searchRow.append(searchIcon, breadcrumb, input, escHint);
      header.appendChild(searchRow);

      var list = document.createElement('div');
      list.id = 'sempkm-cmdp-listbox';
      list.className = 'sempkm-cmdp-list';
      list.setAttribute('role', 'listbox');
      list.setAttribute('aria-label', 'Command results');

      var footer = document.createElement('div');
      footer.className = 'sempkm-cmdp-footer';
      footer.innerHTML =
        '<span><kbd class="sempkm-cmdp-kbd">↑↓</kbd> Navigate</span>' +
        '<span><kbd class="sempkm-cmdp-kbd">↵</kbd> Select</span>' +
        '<span><kbd class="sempkm-cmdp-kbd">Esc</kbd> Close</span>';

      dialog.append(header, list, footer);
      this.appendChild(dialog);

      this._dialog = dialog;
      this._input = input;
      this._list = list;
      this._breadcrumb = breadcrumb;

      // Backdrop click closes dialog
      dialog.addEventListener('click', (e) => {
        if (e.target === dialog) {
          this.close();
        }
      });

      // Native Escape / cancel syncs opened attribute
      dialog.addEventListener('close', () => {
        this.removeAttribute('opened');
        this._currentParent = null;
        this._search = '';
        if (this._input) this._input.value = '';
      });

      input.addEventListener('input', () => {
        this._search = input.value;
        this._activeIndex = 0;
        this._renderList();
        this.dispatchEvent(new CustomEvent('change', {
          detail: { search: this._search },
          bubbles: true,
        }));
      });

      input.addEventListener('keydown', (e) => {
        if (e.key === 'ArrowDown') {
          e.preventDefault();
          if (this._visibleItems.length > 0) {
            this._activeIndex = (this._activeIndex + 1) % this._visibleItems.length;
            this._syncActiveOption();
          }
        } else if (e.key === 'ArrowUp') {
          e.preventDefault();
          if (this._visibleItems.length > 0) {
            this._activeIndex = (this._activeIndex - 1 + this._visibleItems.length) % this._visibleItems.length;
            this._syncActiveOption();
          }
        } else if (e.key === 'Home') {
          if (this._visibleItems.length > 0 && !this._search) {
            e.preventDefault();
            this._activeIndex = 0;
            this._syncActiveOption();
          }
        } else if (e.key === 'End') {
          if (this._visibleItems.length > 0 && !this._search) {
            e.preventDefault();
            this._activeIndex = this._visibleItems.length - 1;
            this._syncActiveOption();
          }
        } else if (e.key === 'Enter') {
          e.preventDefault();
          var item = this._visibleItems[this._activeIndex];
          if (item) this._activateItem(item);
        } else if (e.key === 'Backspace' && !this._search && this._currentParent) {
          e.preventDefault();
          var parentItem = this._data.find((d) => d.id === this._currentParent);
          this._currentParent = parentItem && parentItem.parent ? parentItem.parent : null;
          this._activeIndex = 0;
          this._renderList();
        } else if (e.key === 'Escape') {
          e.preventDefault();
          this.close();
        }
      });

      list.addEventListener('click', (e) => {
        var row = e.target.closest('.sempkm-cmdp-item');
        if (!row) return;
        var idx = parseInt(row.getAttribute('data-idx'), 10);
        if (!isNaN(idx) && this._visibleItems[idx]) {
          this._activateItem(this._visibleItems[idx]);
        }
      });

      list.addEventListener('pointermove', (e) => {
        var row = e.target.closest('.sempkm-cmdp-item');
        if (!row) return;
        var idx = parseInt(row.getAttribute('data-idx'), 10);
        if (!isNaN(idx) && idx !== this._activeIndex) {
          this._activeIndex = idx;
          this._syncActiveOption(false);
        }
      });
    }

    open(options) {
      this._ensureDOM();
      this._currentParent = (options && options.parent) ? options.parent : null;
      this._search = (options && options.search) ? String(options.search) : '';
      this._activeIndex = 0;
      if (this._input) this._input.value = this._search;
      this._renderList();

      if (!this._dialog.open) {
        if (typeof this._dialog.showModal === 'function') {
          this._dialog.showModal();
        } else {
          this._dialog.setAttribute('open', '');
        }
      }
      this.setAttribute('opened', '');

      requestAnimationFrame(() => {
        if (this._input) {
          this._input.focus();
          this._input.select();
        }
      });
    }

    close() {
      if (this._dialog && this._dialog.open) {
        if (typeof this._dialog.close === 'function') {
          this._dialog.close();
        } else {
          this._dialog.removeAttribute('open');
        }
      }
      this.removeAttribute('opened');
    }

    _getFilteredItems() {
      var q = this._search.trim().toLowerCase();
      var parentId = this._currentParent;

      var pool;
      if (parentId) {
        pool = this._data.filter(function (item) {
          return item && item.parent === parentId;
        });
      } else if (q) {
        // When searching from root, search across all items (including children + FTS results)
        pool = this._data.filter(function (item) { return Boolean(item); });
      } else {
        // Root view without search: show top-level items (no parent)
        pool = this._data.filter(function (item) {
          return item && !item.parent;
        });
      }

      if (!q) return pool;

      var terms = q.split(/\s+/).filter(Boolean);
      return pool.filter(function (item) {
        // Always retain live FTS results returned by /api/search
        if (item.id && String(item.id).indexOf('fts-') === 0) return true;
        var hay = [
          item.title || '',
          item.section || '',
          item.keywords || '',
          item.id || ''
        ].join(' ').toLowerCase();
        for (var i = 0; i < terms.length; i++) {
          if (hay.indexOf(terms[i]) === -1) return false;
        }
        return true;
      });
    }

    _renderList() {
      if (!this._list) return;

      // Update parent breadcrumb
      if (this._breadcrumb) {
        if (this._currentParent) {
          var parentObj = this._data.find((d) => d && d.id === this._currentParent);
          this._breadcrumb.textContent = '← ' + (parentObj ? parentObj.title : this._currentParent);
          this._breadcrumb.style.display = '';
        } else {
          this._breadcrumb.style.display = 'none';
        }
      }

      var items = this._getFilteredItems();
      this._visibleItems = items;
      if (this._activeIndex >= items.length) {
        this._activeIndex = Math.max(0, items.length - 1);
      }

      this._list.innerHTML = '';

      if (items.length === 0) {
        var empty = document.createElement('div');
        empty.className = 'sempkm-cmdp-empty';
        empty.textContent = this._search
          ? 'No matching commands or objects'
          : 'No commands available';
        this._list.appendChild(empty);
        if (this._input) this._input.removeAttribute('aria-activedescendant');
        return;
      }

      // Group by section while preserving first-seen section order
      var groups = [];
      var groupMap = {};
      for (var i = 0; i < items.length; i++) {
        var item = items[i];
        var sec = item.section || 'Commands';
        if (!groupMap[sec]) {
          groupMap[sec] = { name: sec, entries: [] };
          groups.push(groupMap[sec]);
        }
        groupMap[sec].entries.push(item);
      }

      var flatOrdered = [];
      var frag = document.createDocumentFragment();

      for (var g = 0; g < groups.length; g++) {
        var grp = groups[g];
        var secEl = document.createElement('div');
        secEl.className = 'sempkm-cmdp-section';
        secEl.setAttribute('role', 'presentation');
        secEl.textContent = grp.name;
        frag.appendChild(secEl);

        for (var j = 0; j < grp.entries.length; j++) {
          var entry = grp.entries[j];
          var idx = flatOrdered.length;
          flatOrdered.push(entry);

          var row = document.createElement('div');
          row.className = 'sempkm-cmdp-item';
          row.id = 'sempkm-cmdp-opt-' + idx;
          row.setAttribute('role', 'option');
          row.setAttribute('data-idx', String(idx));
          row.setAttribute('data-id', entry.id || '');
          row.setAttribute('aria-selected', idx === this._activeIndex ? 'true' : 'false');
          if (idx === this._activeIndex) row.classList.add('is-active');

          if (entry.icon) {
            var iconEl = document.createElement('span');
            iconEl.className = 'sempkm-cmdp-item-icon';
            iconEl.setAttribute('aria-hidden', 'true');
            if (window.DOMPurify && typeof window.DOMPurify.sanitize === 'function') {
              iconEl.innerHTML = window.DOMPurify.sanitize(entry.icon, { USE_PROFILES: { svg: true, svgFilters: true } });
            } else {
              iconEl.innerHTML = entry.icon;
            }
            row.appendChild(iconEl);
          }

          var titleEl = document.createElement('span');
          titleEl.className = 'sempkm-cmdp-item-title';
          titleEl.textContent = entry.title || '';
          row.appendChild(titleEl);

          var metaEl = document.createElement('span');
          metaEl.className = 'sempkm-cmdp-item-meta';

          var hasChildren = Array.isArray(entry.children) && entry.children.length > 0;
          if (entry.hotkey) {
            var keys = _formatHotkey(entry.hotkey);
            for (var k = 0; k < keys.length; k++) {
              var kbd = document.createElement('kbd');
              kbd.className = 'sempkm-cmdp-kbd';
              kbd.textContent = keys[k];
              metaEl.appendChild(kbd);
            }
          }
          if (hasChildren) {
            var chev = document.createElement('span');
            chev.className = 'sempkm-cmdp-chevron';
            chev.setAttribute('aria-hidden', 'true');
            chev.textContent = '›';
            metaEl.appendChild(chev);
          }

          if (metaEl.childNodes.length > 0) {
            row.appendChild(metaEl);
          }
          frag.appendChild(row);
        }
      }

      this._visibleItems = flatOrdered;
      this._list.appendChild(frag);
      this._syncActiveOption(false);
    }

    _syncActiveOption(shouldScroll) {
      if (!this._list) return;
      var rows = this._list.querySelectorAll('.sempkm-cmdp-item');
      for (var i = 0; i < rows.length; i++) {
        var active = (i === this._activeIndex);
        rows[i].classList.toggle('is-active', active);
        rows[i].setAttribute('aria-selected', active ? 'true' : 'false');
        if (active) {
          if (this._input) {
            this._input.setAttribute('aria-activedescendant', rows[i].id);
          }
          if (shouldScroll !== false && typeof rows[i].scrollIntoView === 'function') {
            rows[i].scrollIntoView({ block: 'nearest' });
          }
        }
      }
    }

    _activateItem(item) {
      var hasChildren = Array.isArray(item.children) && item.children.length > 0;
      if (hasChildren && typeof item.handler !== 'function') {
        this._currentParent = item.id;
        this._search = '';
        this._activeIndex = 0;
        if (this._input) this._input.value = '';
        this._renderList();
        return;
      }

      var result;
      if (typeof item.handler === 'function') {
        result = item.handler(item);
      }

      if (result && result.keepOpen) {
        this._renderList();
        return;
      }

      if (hasChildren) {
        this._currentParent = item.id;
        this._search = '';
        this._activeIndex = 0;
        if (this._input) this._input.value = '';
        this._renderList();
        return;
      }

      this.close();
    }
  }

  if (typeof customElements !== 'undefined' && !customElements.get('ninja-keys')) {
    customElements.define('ninja-keys', SemPKMCommandPalette);
  }

  window.SemPKM = window.SemPKM || {};
  window.SemPKM.CommandPalette = SemPKMCommandPalette;
})();
