/**
 * SemPKM Research Workflow (GH #98)
 *
 * 1. DOI / arXiv / PDF Paper Auto-Import modal (Command Palette + Explorer action)
 * 2. Split-Pane Paper Reader with inline Claim & Evidence extraction for res:Paper
 *
 * Strictly CSP-compliant: zero inline handlers, routed via actions.js delegation
 * and explicit DOM event listeners.
 */
(function () {
  'use strict';

  var SemPKM = (window.SemPKM = window.SemPKM || {});
  var IMPORT_DIALOG_ID = 'sempkm-research-import-dialog';
  var _importLoadPromise = null;

  function _getApiFetch() {
    return SemPKM.apiFetch || window.apiFetch || window.fetch.bind(window);
  }

  function _refreshIcons(root) {
    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      window.lucide.createIcons({ root: root || document, attrs: { class: ['lucide'] } });
    }
  }

  function _showToast(msg, type) {
    if (typeof SemPKM.showToast === 'function') {
      SemPKM.showToast(msg, { type: type || 'info' });
    }
  }

  // -------------------------------------------------------------------------
  // 1. Import Paper (DOI / arXiv / PDF) Modal
  // -------------------------------------------------------------------------

  function _setImportError(dialog, msg) {
    var el = dialog.querySelector('#res-import-error-banner');
    if (!el) return;
    if (!msg) {
      el.textContent = '';
      el.hidden = true;
    } else {
      el.textContent = msg;
      el.hidden = false;
    }
  }

  function _setImportStatus(dialog, msg) {
    var el = dialog.querySelector('#res-import-status-banner');
    if (!el) return;
    if (!msg) {
      el.textContent = '';
      el.hidden = true;
    } else {
      el.textContent = msg;
      el.hidden = false;
    }
  }

  function _populateImportFields(dialog, meta) {
    if (!meta || typeof meta !== 'object') return;
    var map = {
      '#res-import-title': 'title',
      '#res-import-authors': 'authors',
      '#res-import-year': 'year',
      '#res-import-venue': 'venue',
      '#res-import-doi': 'doi',
      '#res-import-abstract': 'abstract',
      '#res-import-body': 'body',
      '#res-import-pdf-token': 'pdf_token'
    };
    Object.keys(map).forEach(function (sel) {
      var input = dialog.querySelector(sel);
      var key = map[sel];
      if (input && meta[key] !== undefined && meta[key] !== null) {
        input.value = String(meta[key]);
      }
    });
    var typeSel = dialog.querySelector('#res-import-paper-type');
    if (typeSel && meta.paper_type) {
      for (var i = 0; i < typeSel.options.length; i++) {
        if (typeSel.options[i].value === meta.paper_type) {
          typeSel.value = meta.paper_type;
          break;
        }
      }
    }
  }

  function _switchImportSourceTab(dialog, tabName) {
    var tabs = dialog.querySelectorAll('[data-res-source-tab]');
    var panels = dialog.querySelectorAll('[data-res-source-panel]');
    tabs.forEach(function (btn) {
      var active = btn.getAttribute('data-res-source-tab') === tabName;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    panels.forEach(function (panel) {
      var active = panel.getAttribute('data-res-source-panel') === tabName;
      panel.hidden = !active;
    });
  }

  async function _previewIdentifierLookup(dialog) {
    var idInput = dialog.querySelector('#res-import-identifier');
    var fixtureInput = dialog.querySelector('#res-import-fixture');
    var fetchBtn = dialog.querySelector('#res-import-fetch-btn');
    var identifier = idInput ? idInput.value.trim() : '';
    var fixturePayload = fixtureInput ? fixtureInput.value.trim() : '';

    _setImportError(dialog, '');
    _setImportStatus(dialog, '');

    if (!identifier && !fixturePayload) {
      _setImportError(dialog, 'Enter a DOI or arXiv ID/URL (or paste offline fixture metadata).');
      if (idInput) idInput.focus();
      return;
    }

    if (fetchBtn) fetchBtn.disabled = true;
    try {
      var fetchFn = _getApiFetch();
      var payload = { source_type: 'auto', identifier: identifier };
      if (fixturePayload) {
        payload.fixture_payload = fixturePayload;
      }
      var resp = await fetchFn('/browser/research/import/preview', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify(payload),
        silent: true
      });
      var data = await resp.json().catch(function () { return null; });
      if (!resp.ok) {
        throw new Error((data && (data.detail || data.error)) || ('Lookup failed (HTTP ' + resp.status + ')'));
      }
      if (data && data.metadata) {
        _populateImportFields(dialog, data.metadata);
      }
      if (data && data.ok) {
        _setImportStatus(dialog, 'Fetched metadata via ' + (data.source_kind || 'lookup').toUpperCase() + '. Review fields and click Import Paper.');
      } else {
        _setImportError(dialog, (data && data.error) || 'Lookup unreachable; fill metadata manually below.');
      }
    } catch (err) {
      _setImportError(dialog, (err && err.message) || 'Metadata lookup failed.');
    } finally {
      if (fetchBtn) fetchBtn.disabled = false;
    }
  }

  async function _previewPdfExtraction(dialog) {
    var fileInput = dialog.querySelector('#res-import-pdf-file');
    var extractBtn = dialog.querySelector('#res-import-extract-btn');
    var file = fileInput && fileInput.files && fileInput.files[0];

    _setImportError(dialog, '');
    _setImportStatus(dialog, '');

    if (!file) {
      _setImportError(dialog, 'Select a PDF file first.');
      if (fileInput) fileInput.focus();
      return;
    }

    if (extractBtn) extractBtn.disabled = true;
    try {
      var formData = new FormData();
      formData.append('source_type', 'pdf');
      formData.append('pdf_file', file);

      var resp = await window.fetch('/browser/research/import/preview', {
        method: 'POST',
        credentials: 'same-origin',
        body: formData
      });
      var data = await resp.json().catch(function () { return null; });
      if (!resp.ok) {
        throw new Error((data && (data.detail || data.error)) || ('PDF extraction failed (HTTP ' + resp.status + ')'));
      }
      if (data && data.metadata) {
        _populateImportFields(dialog, data.metadata);
      }
      _setImportStatus(dialog, 'Extracted bibliographic metadata and text from "' + file.name + '". Review and click Import Paper.');
    } catch (err) {
      _setImportError(dialog, (err && err.message) || 'PDF extraction failed.');
    } finally {
      if (extractBtn) extractBtn.disabled = false;
    }
  }

  async function _submitPaperImport(dialog) {
    var submitBtn = dialog.querySelector('#res-import-submit-btn');
    var titleInput = dialog.querySelector('#res-import-title');
    var title = titleInput ? titleInput.value.trim() : '';

    _setImportError(dialog, '');
    _setImportStatus(dialog, '');

    if (!title) {
      _setImportError(dialog, 'Paper title is required.');
      if (titleInput) titleInput.focus();
      return;
    }

    var payload = {
      title: title,
      authors: (dialog.querySelector('#res-import-authors') || {}).value || '',
      year: (dialog.querySelector('#res-import-year') || {}).value || '',
      venue: (dialog.querySelector('#res-import-venue') || {}).value || '',
      doi: (dialog.querySelector('#res-import-doi') || {}).value || '',
      paper_type: (dialog.querySelector('#res-import-paper-type') || {}).value || 'journal-article',
      abstract: (dialog.querySelector('#res-import-abstract') || {}).value || '',
      body: (dialog.querySelector('#res-import-body') || {}).value || '',
      pdf_token: (dialog.querySelector('#res-import-pdf-token') || {}).value || ''
    };

    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = 'Importing...';
    }
    try {
      var fetchFn = _getApiFetch();
      var resp = await fetchFn('/browser/research/import', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify(payload),
        silent: true
      });
      var data = await resp.json().catch(function () { return null; });
      if (!resp.ok) {
        throw new Error((data && (data.detail || data.error)) || ('Import failed (HTTP ' + resp.status + ')'));
      }

      if (typeof SemPKM.refreshNavTree === 'function') SemPKM.refreshNavTree();
      if (typeof SemPKM.refreshWorkspaceHome === 'function') SemPKM.refreshWorkspaceHome();
      document.dispatchEvent(new CustomEvent('sempkm:command-executed', { detail: data }));

      closePaperImport();
      _showToast('Imported Paper: ' + (data.title || title), 'success');

      if (data && data.iri && typeof SemPKM.openTab === 'function') {
        SemPKM.openTab(data.iri, data.title || title);
      }
    } catch (err) {
      _setImportError(dialog, (err && err.message) || 'Failed to import paper.');
    } finally {
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.textContent = 'Import Paper';
      }
    }
  }

  function _wireImportDialog(dialog) {
    if (dialog.dataset.resWired === '1') return;
    dialog.dataset.resWired = '1';

    var form = dialog.querySelector('#res-import-form');
    var closeBtn = dialog.querySelector('#res-import-close-btn');
    var cancelBtn = dialog.querySelector('#res-import-cancel-btn');
    var fetchBtn = dialog.querySelector('#res-import-fetch-btn');
    var extractBtn = dialog.querySelector('#res-import-extract-btn');
    var fileInput = dialog.querySelector('#res-import-pdf-file');

    dialog.querySelectorAll('[data-res-source-tab]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        _switchImportSourceTab(dialog, btn.getAttribute('data-res-source-tab'));
      });
    });

    if (fetchBtn) {
      fetchBtn.addEventListener('click', function () {
        _previewIdentifierLookup(dialog);
      });
    }

    if (extractBtn) {
      extractBtn.addEventListener('click', function () {
        _previewPdfExtraction(dialog);
      });
    }

    if (fileInput) {
      fileInput.addEventListener('change', function () {
        if (fileInput.files && fileInput.files[0]) {
          _previewPdfExtraction(dialog);
        }
      });
    }

    if (form) {
      form.addEventListener('submit', function (e) {
        e.preventDefault();
        _submitPaperImport(dialog);
      });
    }

    if (closeBtn) closeBtn.addEventListener('click', closePaperImport);
    if (cancelBtn) cancelBtn.addEventListener('click', closePaperImport);

    dialog.addEventListener('click', function (e) {
      if (e.target === dialog) closePaperImport();
    });

    _refreshIcons(dialog);
  }

  async function openPaperImport() {
    try {
      var existing = document.getElementById(IMPORT_DIALOG_ID);
      if (existing) existing.remove();

      if (!_importLoadPromise) {
        var fetchFn = _getApiFetch();
        _importLoadPromise = fetchFn('/browser/research/import', {
          method: 'GET',
          credentials: 'same-origin',
          silent: true
        }).finally(function () {
          _importLoadPromise = null;
        });
      }

      var resp = await _importLoadPromise;
      if (!resp || !resp.ok) {
        throw new Error('Could not load Import Paper dialog');
      }
      var html = await resp.text();
      var wrap = document.createElement('div');
      wrap.innerHTML = html;
      var dlg = wrap.querySelector('dialog');
      if (!dlg) throw new Error('Import Paper dialog markup missing');

      document.body.appendChild(dlg);
      _wireImportDialog(dlg);

      if (typeof dlg.showModal === 'function') dlg.showModal();
      else dlg.setAttribute('open', '');

      var idInput = dlg.querySelector('#res-import-identifier');
      if (idInput) {
        requestAnimationFrame(function () { idInput.focus(); });
      }
    } catch (err) {
      console.error('[Research] Failed to open Import Paper:', err);
      _showToast('Could not open Import Paper dialog', 'error');
    }
  }

  function closePaperImport() {
    var dlg = document.getElementById(IMPORT_DIALOG_ID);
    if (!dlg) return;
    if (dlg.open && typeof dlg.close === 'function') {
      dlg.close();
    } else {
      dlg.removeAttribute('open');
    }
  }

  async function installResearchModel(btn) {
    if (btn) btn.disabled = true;
    try {
      var fetchFn = _getApiFetch();
      var resp = await fetchFn('/api/models/install', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify({ path: '/app/models/research' }),
        silent: true
      });
      var data = await resp.json().catch(function () { return null; });
      if (!resp.ok) {
        throw new Error((data && (data.detail || data.error)) || 'Failed to install Research Workflow model');
      }
      var banner = document.getElementById('res-model-missing-banner');
      if (banner) banner.remove();
      if (typeof SemPKM.refreshNavTree === 'function') SemPKM.refreshNavTree();
      _showToast('Research Workflow model installed', 'success');
    } catch (err) {
      _showToast((err && err.message) || 'Failed to install Research Workflow model', 'error');
      if (btn) btn.disabled = false;
    }
  }

  // -------------------------------------------------------------------------
  // 2. Split-Pane Paper Reader & Inline Claim/Evidence Extraction
  // -------------------------------------------------------------------------

  function _renderReaderMarkdown(safeId) {
    var src = document.getElementById('reader-md-source-' + safeId);
    var tgt = document.getElementById('reader-md-rendered-' + safeId);
    if (!src || !tgt) return;
    if (typeof SemPKM.renderMarkdownBody === 'function') {
      var splitEl = document.getElementById('paper-reader-split-' + safeId);
      var sourceIri = splitEl ? splitEl.getAttribute('data-paper-iri') : '';
      SemPKM.renderMarkdownBody('reader-md-source-' + safeId, 'reader-md-rendered-' + safeId, {
        sourceIri: sourceIri
      });
    } else {
      tgt.textContent = src.textContent;
    }
  }

  async function _loadPaperReaderInto(safeId, paperIri) {
    var host = document.getElementById('paper-reader-host-' + safeId);
    if (!host) return false;

    host.innerHTML = '<div class="research-reader-loading">Loading Paper Reader...</div>';
    var fetchFn = _getApiFetch();
    var url = '/browser/research/reader?iri=' + encodeURIComponent(paperIri) + '&safe_id=' + encodeURIComponent(safeId);
    var resp = await fetchFn(url, {
      method: 'GET',
      credentials: 'same-origin',
      headers: { 'Accept': 'text/html' },
      silent: true
    });
    if (!resp || !resp.ok) {
      throw new Error('Could not load Paper Reader');
    }
    host.innerHTML = await resp.text();
    _refreshIcons(host);
    _renderReaderMarkdown(safeId);
    return true;
  }

  async function togglePaperReader(safeId, paperIri) {
    var host = document.getElementById('paper-reader-host-' + safeId);
    var std = document.getElementById('read-standard-' + safeId);
    var banner = document.getElementById('paper-reader-banner-' + safeId);
    var toggleBtn = document.getElementById('paper-reader-toggle-' + safeId);
    if (!host || !std) return;

    // Ensure read face is active if user clicked Paper Reader while in edit mode
    var flipContainer = document.getElementById('flip-' + safeId);
    if (flipContainer && flipContainer.getAttribute('data-mode') === 'edit') {
      if (typeof SemPKM.toggleObjectMode === 'function') {
        SemPKM.toggleObjectMode(safeId, paperIri);
      }
    }

    var isOpening = host.hidden;
    if (isOpening) {
      std.hidden = true;
      if (banner) banner.hidden = true;
      host.hidden = false;
      if (toggleBtn) {
        toggleBtn.setAttribute('aria-pressed', 'true');
        toggleBtn.classList.add('is-active');
        var lbl = toggleBtn.querySelector('.paper-reader-toggle-label');
        if (lbl) lbl.textContent = 'Standard View';
      }
      try {
        await _loadPaperReaderInto(safeId, paperIri);
      } catch (err) {
        host.innerHTML = '<div class="research-reader-error">Failed to load Paper Reader.</div>';
        _showToast((err && err.message) || 'Failed to load Paper Reader', 'error');
      }
    } else {
      host.hidden = true;
      std.hidden = false;
      if (banner) banner.hidden = false;
      if (toggleBtn) {
        toggleBtn.setAttribute('aria-pressed', 'false');
        toggleBtn.classList.remove('is-active');
        var lbl2 = toggleBtn.querySelector('.paper-reader-toggle-label');
        if (lbl2) lbl2.textContent = 'Paper Reader';
      }
    }
  }

  function openActivePaperReader() {
    var area = typeof SemPKM.getActiveEditorArea === 'function' ? SemPKM.getActiveEditorArea() : null;
    var btn = area ? area.querySelector('.paper-reader-toggle') : document.querySelector('.paper-reader-toggle');
    if (btn) {
      togglePaperReader(btn.dataset.safeId, btn.dataset.iri);
      return;
    }
    _showToast('Open a Research Paper object first to launch Paper Reader.', 'info');
  }

  function switchReaderSubview(safeId, subview) {
    var split = document.getElementById('paper-reader-split-' + safeId);
    if (!split) return;
    split.querySelectorAll('[data-action="research-reader-subview"]').forEach(function (btn) {
      btn.classList.toggle('is-active', btn.dataset.subview === subview);
    });
    var textPane = document.getElementById('reader-text-pane-' + safeId);
    var pdfPane = document.getElementById('reader-pdf-pane-' + safeId);
    if (textPane) textPane.hidden = subview !== 'text';
    if (pdfPane) pdfPane.hidden = subview !== 'pdf';
  }

  function switchExtractMode(safeId, mode) {
    var split = document.getElementById('paper-reader-split-' + safeId);
    if (!split) return;
    split.querySelectorAll('[data-action="research-extract-mode"]').forEach(function (btn) {
      var active = btn.dataset.mode === mode;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    var claimForm = document.getElementById('reader-claim-form-' + safeId);
    var evForm = document.getElementById('reader-evidence-form-' + safeId);
    var annPanel = document.getElementById('reader-annotations-panel-' + safeId);
    if (claimForm) claimForm.hidden = mode !== 'claim';
    if (evForm) evForm.hidden = mode !== 'evidence';
    if (annPanel) annPanel.hidden = mode !== 'annotations';
  }

  function useSelectionAsQuote(safeId) {
    var selText = '';
    if (window.getSelection) {
      selText = String(window.getSelection().toString() || '').trim();
    }
    if (!selText) {
      _showToast('Highlight text in the paper pane first to copy it as a quote.', 'info');
      return;
    }

    var evForm = document.getElementById('reader-evidence-form-' + safeId);
    if (evForm && !evForm.hidden) {
      var evSource = document.getElementById('ev-source-' + safeId);
      if (evSource) {
        evSource.value = selText;
        evSource.focus();
        return;
      }
    }

    var claimForm = document.getElementById('reader-claim-form-' + safeId);
    if (claimForm) {
      var details = claimForm.querySelector('.res-inline-evidence-details');
      if (details) details.open = true;
      var quoteField = document.getElementById('claim-ev-quote-' + safeId);
      if (quoteField) {
        quoteField.value = selText;
        quoteField.focus();
      }
    }
  }

  function prefillEvidenceForClaim(safeId, claimIri) {
    if (!safeId) return;
    switchExtractMode(safeId, 'evidence');
    var claimSelect = document.getElementById('ev-claim-' + safeId);
    if (claimSelect && claimIri) {
      claimSelect.value = claimIri;
    }
    var descInput = document.getElementById('ev-description-' + safeId);
    if (descInput) descInput.focus();
  }

  function _setReaderFeedback(safeId, msg, isError) {
    var el = document.getElementById('reader-feedback-' + safeId);
    if (!el) return;
    if (!msg) {
      el.textContent = '';
      el.hidden = true;
      el.classList.remove('is-error', 'is-success');
      return;
    }
    el.textContent = msg;
    el.hidden = false;
    el.classList.toggle('is-error', !!isError);
    el.classList.toggle('is-success', !isError);
  }

  async function _refreshClaimsPanel(safeId, paperIri, selectClaimIri) {
    var panelHost = document.getElementById('research-claims-panel-' + safeId);
    if (!panelHost) return;

    var fetchFn = _getApiFetch();
    var url = '/browser/research/paper-panel?iri=' + encodeURIComponent(paperIri) + '&safe_id=' + encodeURIComponent(safeId);
    var resp = await fetchFn(url, {
      method: 'GET',
      credentials: 'same-origin',
      headers: { 'Accept': 'text/html' },
      silent: true
    });
    if (!resp || !resp.ok) return;

    panelHost.innerHTML = await resp.text();
    _refreshIcons(panelHost);

    // Sync counters & target claim select dropdown in Add Evidence form
    var listEl = panelHost.querySelector('.research-claims-list');
    var countsEl = document.getElementById('reader-counts-' + safeId);
    if (listEl && countsEl) {
      var tc = Number(listEl.dataset.totalClaims || 0);
      var te = Number(listEl.dataset.totalEvidence || 0);
      countsEl.textContent = tc + ' claim' + (tc === 1 ? '' : 's') + ' · ' + te + ' evidence';
    }

    var claimSelect = document.getElementById('ev-claim-' + safeId);
    if (claimSelect) {
      var prevVal = selectClaimIri || claimSelect.value;
      var cards = panelHost.querySelectorAll('.research-claim-card');
      claimSelect.innerHTML = '';
      if (cards.length === 0) {
        var emptyOpt = document.createElement('option');
        emptyOpt.value = '';
        emptyOpt.textContent = 'Extract a claim first…';
        claimSelect.appendChild(emptyOpt);
      } else {
        cards.forEach(function (card) {
          var iri = card.getAttribute('data-claim-iri') || '';
          var stmtBtn = card.querySelector('.research-claim-statement');
          var stmt = stmtBtn ? stmtBtn.textContent.trim() : iri;
          var opt = document.createElement('option');
          opt.value = iri;
          opt.textContent = stmt.length > 90 ? stmt.slice(0, 89) + '…' : stmt;
          if (iri === prevVal) opt.selected = true;
          claimSelect.appendChild(opt);
        });
      }
    }
  }

  async function submitReaderClaim(formEl, evt) {
    if (evt && typeof evt.preventDefault === 'function') evt.preventDefault();
    if (!formEl) return;

    var paperIri = formEl.dataset.paperIri || '';
    var safeId = formEl.dataset.safeId || '';
    var stmtInput = formEl.querySelector('[name="statement"]');
    var statement = stmtInput ? stmtInput.value.trim() : '';

    _setReaderFeedback(safeId, '', false);
    if (!statement) {
      _setReaderFeedback(safeId, 'Claim statement is required.', true);
      if (stmtInput) stmtInput.focus();
      return;
    }

    var payload = {
      paper_iri: paperIri,
      statement: statement,
      confidence: (formEl.querySelector('[name="confidence"]') || {}).value || 'supported',
      rationale: (formEl.querySelector('[name="rationale"]') || {}).value || '',
      evidence_polarity: (formEl.querySelector('[name="evidence_polarity"]') || {}).value || 'supports',
      evidence_strength: (formEl.querySelector('[name="evidence_strength"]') || {}).value || 'moderate',
      evidence_quote: (formEl.querySelector('[name="evidence_quote"]') || {}).value || '',
      evidence_description: (formEl.querySelector('[name="evidence_description"]') || {}).value || ''
    };

    var submitBtn = formEl.querySelector('[type="submit"]');
    if (submitBtn) submitBtn.disabled = true;
    try {
      var fetchFn = _getApiFetch();
      var resp = await fetchFn('/browser/research/claims', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify(payload),
        silent: true
      });
      var data = await resp.json().catch(function () { return null; });
      if (!resp.ok) {
        throw new Error((data && (data.detail || data.error)) || 'Failed to extract claim');
      }

      formEl.reset();
      _setReaderFeedback(safeId, 'Claim extracted and linked to this paper.', false);
      _showToast('Claim extracted', 'success');

      await _refreshClaimsPanel(safeId, paperIri, data.claimIri);
      if (typeof SemPKM.refreshNavTree === 'function') SemPKM.refreshNavTree();
      document.dispatchEvent(new CustomEvent('sempkm:command-executed', { detail: data }));
    } catch (err) {
      _setReaderFeedback(safeId, (err && err.message) || 'Failed to extract claim.', true);
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  }

  async function submitReaderEvidence(formEl, evt) {
    if (evt && typeof evt.preventDefault === 'function') evt.preventDefault();
    if (!formEl) return;

    var paperIri = formEl.dataset.paperIri || '';
    var safeId = formEl.dataset.safeId || '';
    var claimSelect = formEl.querySelector('[name="claim_iri"]');
    var descInput = formEl.querySelector('[name="description"]');
    var claimIri = claimSelect ? claimSelect.value.trim() : '';
    var description = descInput ? descInput.value.trim() : '';

    _setReaderFeedback(safeId, '', false);
    if (!claimIri) {
      _setReaderFeedback(safeId, 'Select a target claim first (or extract a claim first).', true);
      if (claimSelect) claimSelect.focus();
      return;
    }
    if (!description) {
      _setReaderFeedback(safeId, 'Evidence description is required.', true);
      if (descInput) descInput.focus();
      return;
    }

    var payload = {
      paper_iri: paperIri,
      claim_iri: claimIri,
      polarity: (formEl.querySelector('[name="polarity"]') || {}).value || 'supports',
      strength: (formEl.querySelector('[name="strength"]') || {}).value || 'moderate',
      evidence_type: (formEl.querySelector('[name="evidence_type"]') || {}).value || 'quote',
      description: description,
      source: (formEl.querySelector('[name="source"]') || {}).value || '',
      methodology: (formEl.querySelector('[name="methodology"]') || {}).value || ''
    };

    var submitBtn = formEl.querySelector('[type="submit"]');
    if (submitBtn) submitBtn.disabled = true;
    try {
      var fetchFn = _getApiFetch();
      var resp = await fetchFn('/browser/research/evidence', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify(payload),
        silent: true
      });
      var data = await resp.json().catch(function () { return null; });
      if (!resp.ok) {
        throw new Error((data && (data.detail || data.error)) || 'Failed to add evidence');
      }

      if (descInput) descInput.value = '';
      var srcInput = formEl.querySelector('[name="source"]');
      if (srcInput) srcInput.value = '';
      var methInput = formEl.querySelector('[name="methodology"]');
      if (methInput) methInput.value = '';

      _setReaderFeedback(safeId, 'Evidence linked (' + payload.polarity + ') to claim and paper.', false);
      _showToast('Evidence added (' + payload.polarity + ')', 'success');

      await _refreshClaimsPanel(safeId, paperIri, claimIri);
      if (typeof SemPKM.refreshNavTree === 'function') SemPKM.refreshNavTree();
      document.dispatchEvent(new CustomEvent('sempkm:command-executed', { detail: data }));
    } catch (err) {
      _setReaderFeedback(safeId, (err && err.message) || 'Failed to add evidence.', true);
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  }

  // -------------------------------------------------------------------------
  // 2b. Hypothes.is Annotation Sidebar & One-Click Claim/Evidence Promotion
  // -------------------------------------------------------------------------

  async function _refreshAnnotationsPanel(safeId, paperIri) {
    var host = document.getElementById('reader-annotations-panel-' + safeId);
    if (!host) return;
    var fetchFn = _getApiFetch();
    var url =
      '/browser/hypothesis/paper-annotations?iri=' +
      encodeURIComponent(paperIri) +
      '&safe_id=' +
      encodeURIComponent(safeId);
    var resp = await fetchFn(url, {
      method: 'GET',
      credentials: 'same-origin',
      headers: { Accept: 'text/html' },
      silent: true
    });
    if (!resp || !resp.ok) return;
    host.innerHTML = await resp.text();
    _refreshIcons(host);

    var listEl = host.querySelector('.hypothesis-annotations-list');
    var tabCount = document.getElementById('reader-ann-tab-count-' + safeId);
    if (listEl && tabCount) {
      tabCount.textContent = String(Number(listEl.dataset.totalAnnotations || 0));
    }
  }

  async function syncPaperAnnotations(el) {
    if (!el) return;
    var paperIri = el.dataset.paperIri || '';
    var safeId = el.dataset.safeId || '';
    if (!safeId) {
      var split = el.closest('.research-reader-split');
      if (split) safeId = split.dataset.safeId || '';
    }
    if (!paperIri && safeId) {
      var splitEl = document.getElementById('paper-reader-split-' + safeId);
      if (splitEl) paperIri = splitEl.dataset.paperIri || '';
    }

    el.disabled = true;
    _setReaderFeedback(safeId, '', false);
    try {
      var fetchFn = _getApiFetch();
      var resp = await fetchFn('/browser/hypothesis/sync', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ paper_iri: paperIri || null }),
        silent: true
      });
      var data = await resp.json().catch(function () { return null; });
      if (!resp.ok) {
        throw new Error((data && (data.detail || data.error)) || 'Failed to sync annotations');
      }
      await _refreshAnnotationsPanel(safeId, paperIri);
      _setReaderFeedback(
        safeId,
        'Synced ' + (data.fetched || 0) + ' annotation(s) (' + (data.linked || 0) + ' linked).',
        false
      );
      _showToast('Hypothes.is sync complete', 'success');
    } catch (err) {
      _setReaderFeedback(safeId, (err && err.message) || 'Failed to sync annotations.', true);
    } finally {
      el.disabled = false;
    }
  }

  async function promoteAnnotation(el, targetType) {
    if (!el) return;
    var annotationIri = el.dataset.annotationIri || '';
    var paperIri = el.dataset.paperIri || '';
    var safeId = el.dataset.safeId || '';
    if (!safeId) {
      var split = el.closest('.research-reader-split');
      if (split) safeId = split.dataset.safeId || '';
    }
    if (!paperIri && safeId) {
      var splitEl = document.getElementById('paper-reader-split-' + safeId);
      if (splitEl) paperIri = splitEl.dataset.paperIri || '';
    }
    if (!annotationIri) return;

    var payload = {
      annotation_iri: annotationIri,
      target_type: targetType,
      paper_iri: paperIri || null
    };
    if (targetType === 'evidence') {
      var claimSelect = document.getElementById('hyp-target-claim-' + safeId);
      if (claimSelect && claimSelect.value) {
        payload.claim_iri = claimSelect.value;
      }
    }

    el.disabled = true;
    _setReaderFeedback(safeId, '', false);
    try {
      var fetchFn = _getApiFetch();
      var resp = await fetchFn('/browser/hypothesis/promote', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(payload),
        silent: true
      });
      var data = await resp.json().catch(function () { return null; });
      if (!resp.ok) {
        throw new Error((data && (data.detail || data.error)) || 'Failed to promote annotation');
      }

      var label = targetType === 'claim' ? 'Claim' : 'Evidence';
      _setReaderFeedback(safeId, 'Annotation promoted to ' + label + '.', false);
      _showToast('Promoted to ' + label, 'success');

      await _refreshClaimsPanel(safeId, paperIri, data.claim_iri || undefined);
      await _refreshAnnotationsPanel(safeId, paperIri);
      if (typeof SemPKM.refreshNavTree === 'function') SemPKM.refreshNavTree();
      document.dispatchEvent(new CustomEvent('sempkm:command-executed', { detail: data }));
    } catch (err) {
      _setReaderFeedback(safeId, (err && err.message) || 'Failed to promote annotation.', true);
    } finally {
      el.disabled = false;
    }
  }

  if (typeof SemPKM.registerAction === 'function') {
    SemPKM.registerAction('hypothesis-promote-claim', function (el) {
      promoteAnnotation(el, 'claim');
    });
    SemPKM.registerAction('hypothesis-promote-evidence', function (el) {
      promoteAnnotation(el, 'evidence');
    });
    SemPKM.registerAction('hypothesis-sync-paper', function (el) {
      syncPaperAnnotations(el);
    });
  }

  // -------------------------------------------------------------------------
  // 3. Command Palette Registration
  // -------------------------------------------------------------------------

  function registerResearchPalette(ninja) {
    var palette = ninja || document.querySelector('ninja-keys');
    if (!palette || !Array.isArray(palette.data)) return false;
    if (palette.data.some(function (d) { return d && d.id === 'research-import-paper'; })) {
      return true;
    }

    var entries = [
      {
        id: 'research-import-paper',
        title: 'Import Paper (DOI / arXiv / PDF)',
        section: 'Research',
        keywords: 'import paper doi arxiv pdf research citation crossref',
        handler: function () {
          openPaperImport();
        }
      },
      {
        id: 'research-open-paper-reader',
        title: 'Open Paper Reader',
        section: 'Research',
        keywords: 'paper reader split pane claim evidence extract',
        handler: function () {
          openActivePaperReader();
        }
      }
    ];

    palette.data = entries.concat(palette.data);
    return true;
  }

  if (typeof customElements !== 'undefined' && typeof customElements.whenDefined === 'function') {
    customElements.whenDefined('ninja-keys').then(function () {
      var attempts = 0;
      function _tryAttach() {
        var palette = document.querySelector('ninja-keys');
        if (palette && Array.isArray(palette.data) && palette.data.length > 0) {
          registerResearchPalette(palette);
          return;
        }
        if (attempts < 20) {
          attempts += 1;
          setTimeout(_tryAttach, 50);
        }
      }
      _tryAttach();
    });
  }

  SemPKM.openPaperImport = openPaperImport;
  SemPKM.closePaperImport = closePaperImport;
  SemPKM.installResearchModel = installResearchModel;
  SemPKM.togglePaperReader = togglePaperReader;
  SemPKM.openActivePaperReader = openActivePaperReader;
  SemPKM.switchReaderSubview = switchReaderSubview;
  SemPKM.switchExtractMode = switchExtractMode;
  SemPKM.useSelectionAsQuote = useSelectionAsQuote;
  SemPKM.prefillEvidenceForClaim = prefillEvidenceForClaim;
  SemPKM.submitReaderClaim = submitReaderClaim;
  SemPKM.submitReaderEvidence = submitReaderEvidence;
  SemPKM.syncPaperAnnotations = syncPaperAnnotations;
  SemPKM.promoteAnnotation = promoteAnnotation;
  SemPKM.registerResearchPalette = registerResearchPalette;
})();
