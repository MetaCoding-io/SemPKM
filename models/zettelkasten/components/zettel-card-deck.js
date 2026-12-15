/**
 * <sempkm-zettel-card-deck> — Reference Light-DOM Web Component for Mental Models
 *
 * Packaged inside the Zettelkasten+ model (models/zettelkasten/components/).
 * Renders Zettelkasten notes with theme-token CSS variables, live type filter
 * pills, and light-DOM htmx click-to-open/inspect links under strict CSP.
 */

const TYPE_META = {
  'urn:sempkm:model:zettelkasten:PermanentNote': { key: 'permanent', label: 'Permanent' },
  'urn:sempkm:model:zettelkasten:LiteratureNote': { key: 'literature', label: 'Literature' },
  'urn:sempkm:model:zettelkasten:FleetingNote': { key: 'fleeting', label: 'Fleeting' },
  'urn:sempkm:model:zettelkasten:StructureNote': { key: 'structure', label: 'Structure' },
};

const FILTER_ORDER = [
  { key: 'all', label: 'All' },
  { key: 'permanent', label: 'Permanent' },
  { key: 'literature', label: 'Literature' },
  { key: 'fleeting', label: 'Fleeting' },
  { key: 'structure', label: 'Structure' },
];

let deckSeq = 0;

function escapeHtml(raw) {
  return String(raw == null ? '' : raw)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function truncateExcerpt(text, maxLen) {
  const clean = String(text || '').trim().replace(/\s+/g, ' ');
  if (!clean) return '';
  if (clean.length <= maxLen) return clean;
  return clean.slice(0, maxLen - 1).trimEnd() + '\u2026';
}

function inferTypeKey(row) {
  const rawType = row.noteType || row.type || '';
  if (TYPE_META[rawType]) return TYPE_META[rawType].key;
  const lower = rawType.toLowerCase();
  if (lower.includes('permanent')) return 'permanent';
  if (lower.includes('literature')) return 'literature';
  if (lower.includes('fleeting')) return 'fleeting';
  if (lower.includes('structure')) return 'structure';
  return 'permanent';
}

function inferTypeLabel(key) {
  const found = FILTER_ORDER.find((item) => item.key === key);
  return found ? found.label : 'Note';
}

class SempkmZettelCardDeck extends HTMLElement {
  static get observedAttributes() {
    return [
      'data-type-iri',
      'data-view-spec',
      'data-model-id',
      'data-bindings',
      'data-filter',
      'data-data-url',
    ];
  }

  constructor() {
    super();
    this._uid = ++deckSeq;
    this._activeType = 'all';
    this._rows = [];
    this._listenersBound = false;
    this._onClickBound = (evt) => this._handleClick(evt);
    this._onAfterSwapBound = (evt) => this._handleAfterSwap(evt);
  }

  connectedCallback() {
    if (!this._listenersBound) {
      this.addEventListener('click', this._onClickBound);
      this.addEventListener('htmx:afterSwap', this._onAfterSwapBound);
      this._listenersBound = true;
    }
    this._parseBindings();
    if (this._rows.length === 0 && this.getAttribute('data-data-url') && !this._fetchedUrl) {
      this._fetchRemoteBindings();
    }
    this.render();
  }

  disconnectedCallback() {
    if (this._listenersBound) {
      this.removeEventListener('click', this._onClickBound);
      this.removeEventListener('htmx:afterSwap', this._onAfterSwapBound);
      this._listenersBound = false;
    }
  }

  attributeChangedCallback(name, oldValue, newValue) {
    if (oldValue !== null && oldValue !== newValue && this.isConnected) {
      if (name === 'data-bindings') {
        this._parseBindings();
      }
      this.render();
    }
  }

  onHtmxLoad() {
    if (typeof window.htmx !== 'undefined' && typeof window.htmx.process === 'function') {
      window.htmx.process(this);
    }
  }

  _parseBindings() {
    const raw = this.getAttribute('data-bindings');
    if (!raw) {
      this._rows = [];
      return;
    }
    try {
      const parsed = JSON.parse(raw);
      this._rows = Array.isArray(parsed) ? parsed : [];
    } catch (_) {
      this._rows = [];
    }
  }

  _fetchRemoteBindings() {
    const url = this.getAttribute('data-data-url');
    if (!url) return;
    this._fetchedUrl = url;
    fetch(url, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
      .then((resp) => (resp.ok ? resp.json() : null))
      .then((data) => {
        if (data && Array.isArray(data.bindings) && this.isConnected) {
          this._rows = data.bindings;
          this.render();
        }
      })
      .catch(() => {});
  }

  _getFilteredRows() {
    const textFilter = (this.getAttribute('data-filter') || '').trim().toLowerCase();
    return this._rows.filter((row) => {
      const key = inferTypeKey(row);
      if (this._activeType !== 'all' && key !== this._activeType) {
        return false;
      }
      if (textFilter) {
        const hay = [row.title, row.body, row.sequenceId, row.s]
          .filter(Boolean)
          .join(' ')
          .toLowerCase();
        if (!hay.includes(textFilter)) {
          return false;
        }
      }
      return true;
    });
  }

  _countByType() {
    const counts = {
      all: this._rows.length,
      permanent: 0,
      literature: 0,
      fleeting: 0,
      structure: 0,
    };
    for (const row of this._rows) {
      const key = inferTypeKey(row);
      counts[key] = (counts[key] || 0) + 1;
    }
    return counts;
  }

  _handleClick(evt) {
    const pill = evt.target && evt.target.closest ? evt.target.closest('[data-zcd-filter]') : null;
    if (pill && this.contains(pill)) {
      evt.preventDefault();
      this._activeType = pill.getAttribute('data-zcd-filter') || 'all';
      this.render();
      return;
    }

    const closeBtn = evt.target && evt.target.closest ? evt.target.closest('[data-zcd-close-detail]') : null;
    if (closeBtn && this.contains(closeBtn)) {
      evt.preventDefault();
      const drawer = this.querySelector('.zcd-detail-drawer');
      if (drawer) {
        drawer.hidden = true;
      }
    }
  }

  _handleAfterSwap(evt) {
    const target = evt && evt.detail && evt.detail.target;
    if (target && target.classList && target.classList.contains('zcd-detail-body')) {
      const drawer = this.querySelector('.zcd-detail-drawer');
      if (drawer) {
        drawer.hidden = false;
      }
    }
  }

  render() {
    const counts = this._countByType();
    const visible = this._getFilteredRows();
    const detailId = `zcd-detail-body-${this._uid}`;

    const pillsHtml = FILTER_ORDER.map((item) => {
      const isActive = this._activeType === item.key;
      const count = counts[item.key] || 0;
      return `
        <button type="button"
                class="zcd-filter-pill${isActive ? ' is-active' : ''}"
                data-zcd-filter="${escapeHtml(item.key)}"
                data-testid="zcd-pill-${escapeHtml(item.key)}"
                aria-pressed="${isActive ? 'true' : 'false'}">
          <span>${escapeHtml(item.label)}</span>
          <span class="zcd-pill-count">${count}</span>
        </button>
      `;
    }).join('');

    const cardsHtml = visible.length
      ? visible
          .map((row) => {
            const iri = row.s || '';
            const title = row.title || iri || 'Untitled Note';
            const typeKey = inferTypeKey(row);
            const typeLabel = inferTypeLabel(typeKey);
            const seq = row.sequenceId ? `<span class="zcd-seq-badge">${escapeHtml(row.sequenceId)}</span>` : '';
            const excerpt = truncateExcerpt(row.body || '', 180);
            const detailUrl = `/browser/views/tree/detail?uri=${encodeURIComponent(iri)}`;
            return `
              <article class="zcd-card zcd-card--${escapeHtml(typeKey)}"
                       data-testid="zcd-card"
                       data-note-type="${escapeHtml(typeKey)}"
                       data-iri="${escapeHtml(iri)}">
                <header class="zcd-card-header">
                  <span class="zcd-type-badge zcd-type-badge--${escapeHtml(typeKey)}">${escapeHtml(typeLabel)}</span>
                  ${seq}
                </header>
                <h3 class="zcd-card-heading">
                  <a href="#"
                     class="zcd-card-title"
                     data-action="open-tab"
                     data-iri="${escapeHtml(iri)}"
                     data-label="${escapeHtml(title)}"
                     data-testid="zcd-open-link">${escapeHtml(title)}</a>
                </h3>
                ${excerpt ? `<p class="zcd-card-excerpt">${escapeHtml(excerpt)}</p>` : '<p class="zcd-card-excerpt zcd-card-excerpt--empty">No body text yet.</p>'}
                <footer class="zcd-card-footer">
                  <button type="button"
                          class="zcd-card-btn zcd-card-btn--inspect"
                          hx-get="${escapeHtml(detailUrl)}"
                          hx-target="#${detailId}"
                          hx-swap="innerHTML"
                          data-testid="zcd-htmx-inspect">Inspect</button>
                  <a href="#"
                     class="zcd-card-btn zcd-card-btn--open"
                     data-action="open-tab"
                     data-iri="${escapeHtml(iri)}"
                     data-label="${escapeHtml(title)}">Open Tab</a>
                </footer>
              </article>
            `;
          })
          .join('')
      : `<div class="zcd-empty-state" data-testid="zcd-empty">No Zettelkasten notes match the active filter.</div>`;

    this.innerHTML = `
      <section class="zcd-deck" data-testid="zettel-card-deck">
        <div class="zcd-controls">
          <div class="zcd-filter-pills" role="group" aria-label="Filter Zettelkasten notes by type">
            ${pillsHtml}
          </div>
          <span class="zcd-summary-count" data-testid="zcd-visible-count">${visible.length} of ${counts.all} notes</span>
        </div>
        <div class="zcd-layout">
          <div class="zcd-grid">${cardsHtml}</div>
          <aside class="zcd-detail-drawer" hidden data-testid="zcd-detail-drawer">
            <div class="zcd-detail-header">
              <span class="zcd-detail-title">Note Inspector</span>
              <button type="button" class="zcd-detail-close" data-zcd-close-detail="true" aria-label="Close inspector">&times;</button>
            </div>
            <div id="${detailId}" class="zcd-detail-body" data-testid="zcd-detail-body"></div>
          </aside>
        </div>
      </section>
    `;

    if (typeof window.htmx !== 'undefined' && typeof window.htmx.process === 'function') {
      window.htmx.process(this);
    }
  }
}

if (window.SemPKMComponents && typeof window.SemPKMComponents.register === 'function') {
  window.SemPKMComponents.register('sempkm-zettel-card-deck', SempkmZettelCardDeck);
} else if (typeof window.customElements !== 'undefined' && !window.customElements.get('sempkm-zettel-card-deck')) {
  window.customElements.define('sempkm-zettel-card-deck', SempkmZettelCardDeck);
}
