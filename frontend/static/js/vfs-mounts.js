/**
 * SemPKM VFS Custom Mounts UI Controller
 *
 * Manages the Custom Mounts section in Settings -> Virtual Filesystem:
 * - Strategy selection (enum strategies, multi-level chains, and custom path templates)
 * - Read-only mount toggle and metadata badges
 * - Live directory preview, mount CRUD, and type/scope/property dropdown population
 *
 * CSP-safe: relies on actions.js delegated attributes and addEventListener.
 */
(function () {
  'use strict';

  var SemPKM = window.SemPKM = window.SemPKM || {};
  var _mountsCache = [];
  var _chainLevelCount = 0;

  function $id(id) { return document.getElementById(id); }

  function escapeHtml(str) {
    if (!str) return '';
    var div = document.createElement('div');
    div.appendChild(document.createTextNode(String(str)));
    return div.innerHTML;
  }

  function escapeAttr(str) {
    if (!str) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/'/g, '&#39;')
      .replace(/"/g, '&quot;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;');
  }

  function slugify(text) {
    return String(text || '')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .substring(0, 64);
  }

  function extractErrorMessage(err, fallback) {
    if (err && err.body) {
      try {
        var parsed = JSON.parse(err.body);
        if (parsed && parsed.detail) {
          return typeof parsed.detail === 'string' ? parsed.detail : JSON.stringify(parsed.detail);
        }
      } catch (_) {}
    }
    return (err && err.message) ? err.message : fallback;
  }

  function populatePropertySelect(selectId, properties) {
    var sel = $id(selectId);
    if (!sel) return;
    sel.innerHTML = '';
    var emptyOpt = document.createElement('option');
    emptyOpt.value = '';
    emptyOpt.textContent = '-- Select property --';
    sel.appendChild(emptyOpt);
    properties.forEach(function (prop) {
      var opt = document.createElement('option');
      opt.value = prop.iri;
      var label = prop.name;
      if (prop.types && prop.types.length > 0) {
        label += ' (' + prop.types.join(', ') + ')';
      }
      opt.textContent = label;
      sel.appendChild(opt);
    });
  }

  function initMountForm() {
    var section = $id('vfs-mount-section');
    if (!section) return;

    var nameInput = $id('mount-name');
    var pathInput = $id('mount-path');
    if (nameInput && pathInput && !section.dataset.vfsMountsBound) {
      section.dataset.vfsMountsBound = 'true';
      nameInput.addEventListener('blur', function () {
        if (pathInput.value.trim() === '' && nameInput.value.trim() !== '') {
          pathInput.value = slugify(nameInput.value);
        }
      });
    }

    apiFetch('/api/vfs/mounts/properties', { silent: true })
      .then(function (r) { return r.json(); })
      .catch(function () { return { properties: [] }; })
      .then(function (data) {
        var props = data.properties || [];
        populatePropertySelect('mount-group-property', props);
        populatePropertySelect('mount-date-property', props);
      });

    apiFetch('/api/sparql/saved?include_shared=true', { silent: true })
      .then(function (r) { return r.json(); })
      .catch(function () { return {}; })
      .then(function (data) {
        var scopeSelect = $id('mount-scope');
        if (!scopeSelect) return;
        while (scopeSelect.options.length > 1) {
          scopeSelect.remove(1);
        }

        function addOptgroup(label, queries, valuePrefix) {
          if (!queries || queries.length === 0) return;
          var group = document.createElement('optgroup');
          group.label = label;
          queries.forEach(function (q) {
            var opt = document.createElement('option');
            opt.value = valuePrefix ? valuePrefix + q.id : 'query:' + q.id;
            var text = q.name || q.query_name || q.id;
            if (q.source) text += ' [' + q.source + ']';
            opt.textContent = text;
            group.appendChild(opt);
          });
          scopeSelect.appendChild(group);
        }

        addOptgroup('My Queries', data.my_queries, 'query:');
        addOptgroup('Model Queries', data.model_queries, 'query:');
        addOptgroup('Shared With Me', data.shared_with_me, 'query:');

        var customOpt = document.createElement('option');
        customOpt.value = 'custom';
        customOpt.textContent = 'Custom SPARQL...';
        scopeSelect.appendChild(customOpt);
      });

    apiFetch('/browser/views/type-pills', { silent: true })
      .then(function (r) { return r.json(); })
      .catch(function () { return { types: [] }; })
      .then(function (data) {
        var container = $id('mount-type-filter');
        if (!container) return;
        var types = data.types || [];
        if (types.length === 0) {
          container.innerHTML = '<span class="mount-type-filter-loading">No types available</span>';
          return;
        }
        container.innerHTML = '';
        types.forEach(function (t) {
          var label = document.createElement('label');
          var cb = document.createElement('input');
          cb.type = 'checkbox';
          cb.name = 'mount-type-filter-cb';
          cb.value = t.iri;
          label.appendChild(cb);
          label.appendChild(document.createTextNode(t.label));
          container.appendChild(label);
        });
      });

    loadMountList();
    var stratEl = $id('mount-strategy');
    mountStrategyChanged(stratEl ? stratEl.value : 'flat');
  }

  function updateAddChainButton() {
    var btn = $id('add-chain-level-btn');
    if (!btn) return;
    var firstSel = $id('mount-strategy');
    var firstStrategy = firstSel ? firstSel.value : 'flat';
    var isTemplate = firstStrategy === 'template' || firstStrategy.indexOf('template:') === 0;
    var maxReached = (_chainLevelCount + 1) >= 3;
    btn.style.display = (firstStrategy === 'flat' || isTemplate || maxReached) ? 'none' : '';
  }

  function mountStrategyChanged(strategy) {
    var isTemplate = strategy === 'template' || (strategy && strategy.indexOf('template:') === 0);
    if (isTemplate) {
      clearChainLevels();
    }

    var allStrategies = [strategy];
    var chainRows = document.querySelectorAll('#strategy-chain-container .chain-level-row select');
    chainRows.forEach(function (sel) { allStrategies.push(sel.value); });

    var fields = document.querySelectorAll('#mount-strategy-fields .mount-form-row');
    fields.forEach(function (el) { el.style.display = 'none'; });

    var needsTag = allStrategies.some(function (s) { return s === 'by-tag'; });
    var needsProp = allStrategies.some(function (s) { return s === 'by-property'; });
    var needsDate = allStrategies.some(function (s) { return s === 'by-date'; });

    if (needsTag || needsProp) {
      document.querySelectorAll('.mount-field-by-tag, .mount-field-by-property').forEach(function (el) {
        el.style.display = '';
      });
    }
    if (needsDate || isTemplate) {
      document.querySelectorAll('.mount-field-by-date').forEach(function (el) {
        el.style.display = '';
      });
    }

    var pathTplRow = $id('mount-path-template-row');
    if (pathTplRow) pathTplRow.style.display = isTemplate ? '' : 'none';

    var presetsRow = $id('chain-presets-row');
    if (presetsRow) presetsRow.style.display = isTemplate ? 'none' : '';

    var filenameRow = $id('mount-filename-template-row');
    if (filenameRow) filenameRow.style.display = isTemplate ? 'none' : '';

    updateAddChainButton();
  }

  function applyTemplatePreset(pattern) {
    var sel = $id('mount-strategy');
    if (sel) sel.value = 'template';
    mountStrategyChanged('template');
    var tplInput = $id('mount-path-template');
    if (tplInput) {
      tplInput.value = pattern || '';
      tplInput.focus();
    }
  }

  function mountScopeChanged(value) {
    var sparqlRow = $id('mount-sparql-row');
    if (sparqlRow) {
      sparqlRow.style.display = value === 'custom' ? '' : 'none';
    }
  }

  function showMountError(msg) {
    var el = $id('mount-form-error');
    if (el) el.textContent = msg;
  }

  function clearMountError() {
    var el = $id('mount-form-error');
    if (el) el.textContent = '';
  }

  function addChainLevel(strategyValue) {
    if ((_chainLevelCount + 1) >= 3) return null;
    _chainLevelCount++;
    var idx = _chainLevelCount;

    var row = document.createElement('div');
    row.className = 'chain-level-row';
    row.setAttribute('data-chain-index', idx);

    var sel = document.createElement('select');
    sel.id = 'chain-strategy-' + idx;
    sel.className = 'settings-select';
    sel.innerHTML =
      '<option value="by-type">By Type</option>' +
      '<option value="by-date">By Date</option>' +
      '<option value="by-tag">By Tag</option>' +
      '<option value="by-property">By Property</option>';
    sel.addEventListener('change', function () {
      var firstSel = $id('mount-strategy');
      mountStrategyChanged(firstSel ? firstSel.value : 'flat');
    });

    if (strategyValue) sel.value = strategyValue;

    var removeBtn = document.createElement('button');
    removeBtn.type = 'button';
    removeBtn.className = 'chain-level-remove';
    removeBtn.title = 'Remove this level';
    removeBtn.textContent = '×';
    removeBtn.addEventListener('click', function () {
      removeChainLevel(row);
    });

    row.appendChild(sel);
    row.appendChild(removeBtn);

    var container = $id('strategy-chain-container');
    if (container) container.appendChild(row);

    updateAddChainButton();
    var firstSel = $id('mount-strategy');
    mountStrategyChanged(firstSel ? firstSel.value : 'flat');
    return sel;
  }

  function removeChainLevel(rowOrIndex) {
    var row;
    if (typeof rowOrIndex === 'number' || typeof rowOrIndex === 'string') {
      row = document.querySelector('.chain-level-row[data-chain-index="' + rowOrIndex + '"]');
    } else {
      row = rowOrIndex;
    }
    if (!row) return;
    row.remove();
    _chainLevelCount--;

    var rows = document.querySelectorAll('#strategy-chain-container .chain-level-row');
    rows.forEach(function (r, i) {
      r.setAttribute('data-chain-index', i + 1);
      var sel = r.querySelector('select');
      if (sel) sel.id = 'chain-strategy-' + (i + 1);
    });

    updateAddChainButton();
    var firstSel = $id('mount-strategy');
    mountStrategyChanged(firstSel ? firstSel.value : 'flat');
  }

  function applyChainPreset(strategies) {
    if (!strategies || strategies.length < 2) return;
    clearChainLevels();
    var firstSel = $id('mount-strategy');
    if (firstSel) firstSel.value = strategies[0];
    for (var i = 1; i < strategies.length && i < 3; i++) {
      addChainLevel(strategies[i]);
    }
  }

  function clearChainLevels() {
    var container = $id('strategy-chain-container');
    if (container) container.innerHTML = '';
    _chainLevelCount = 0;
    updateAddChainButton();
  }

  function collectFormData() {
    var strategy = ($id('mount-strategy') || {}).value || 'flat';
    var scopeSelect = $id('mount-scope');
    var scopeVal = scopeSelect ? scopeSelect.value : 'all';
    var isTemplate = strategy === 'template' || strategy.indexOf('template:') === 0;

    var chainSelects = document.querySelectorAll('#strategy-chain-container .chain-level-row select');
    var strategyValue;
    if (chainSelects.length > 0 && !isTemplate) {
      strategyValue = [strategy];
      chainSelects.forEach(function (sel) {
        strategyValue.push(sel.value);
      });
    } else {
      strategyValue = strategy;
    }

    var readOnlyCb = $id('mount-read-only');
    var data = {
      name: (($id('mount-name') || {}).value || '').trim(),
      path: (($id('mount-path') || {}).value || '').trim(),
      strategy: strategyValue,
      visibility: ($id('mount-visibility') || {}).value || 'personal',
      read_only: !!(readOnlyCb && readOnlyCb.checked)
    };

    if (isTemplate) {
      var pathTplEl = $id('mount-path-template');
      data.path_template = pathTplEl ? pathTplEl.value.trim() : '';
    } else {
      var templateInput = $id('mount-filename-template');
      if (templateInput && templateInput.value.trim()) {
        data.filename_template = templateInput.value.trim();
      }
    }

    var allStrategies = Array.isArray(strategyValue) ? strategyValue : [strategyValue];
    var needsGroupProp = allStrategies.some(function (s) { return s === 'by-tag' || s === 'by-property'; });
    var needsDateProp = isTemplate || allStrategies.some(function (s) { return s === 'by-date'; });

    if (needsGroupProp) {
      var groupProp = $id('mount-group-property');
      if (groupProp && groupProp.value) {
        data.group_by_property = groupProp.value;
      }
    }
    if (needsDateProp) {
      var dateProp = $id('mount-date-property');
      if (dateProp && dateProp.value) {
        data.date_property = dateProp.value;
      }
    }

    if (scopeVal === 'custom') {
      var sparqlEl = $id('mount-sparql');
      if (sparqlEl && sparqlEl.value.trim()) {
        data.sparql_scope = sparqlEl.value.trim();
      }
    } else if (scopeVal.indexOf('query:') === 0) {
      data.scope_query = 'urn:sempkm:query:' + scopeVal.replace('query:', '');
    }

    var typeCheckboxes = document.querySelectorAll('input[name="mount-type-filter-cb"]:checked');
    if (typeCheckboxes.length > 0) {
      data.type_filter = [];
      typeCheckboxes.forEach(function (cb) {
        data.type_filter.push(cb.value);
      });
    }

    return data;
  }

  function mountSubmitForm(event) {
    if (event && typeof event.preventDefault === 'function') event.preventDefault();
    clearMountError();

    var data = collectFormData();
    var editId = ($id('mount-edit-id') || {}).value || '';
    var isEdit = editId.length > 0;

    var url = isEdit ? '/api/vfs/mounts/' + editId : '/api/vfs/mounts';
    var method = isEdit ? 'PUT' : 'POST';

    apiFetch(url, {
      method: method,
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
      silent: true
    })
      .then(function (r) { return r.json(); })
      .then(function () {
        resetMountForm();
        loadMountList();
      })
      .catch(function (err) {
        showMountError(extractErrorMessage(err, 'Failed to save mount'));
      });

    return false;
  }

  function mountPreview() {
    clearMountError();

    var data = collectFormData();
    var previewEl = $id('mount-preview');
    var treeEl = $id('mount-preview-tree');
    if (!previewEl || !treeEl) return;

    treeEl.innerHTML = 'Loading preview...';
    previewEl.style.display = '';

    apiFetch('/api/vfs/mounts/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
      silent: true
    })
      .then(function (r) { return r.json(); })
      .then(function (result) {
        renderPreviewTree(treeEl, result.directories || []);
      })
      .catch(function (err) {
        treeEl.innerHTML = '<span class="mount-preview-error">' +
          escapeHtml(extractErrorMessage(err, 'Preview failed')) + '</span>';
      });
  }

  function renderPreviewTree(container, directories) {
    if (!directories || directories.length === 0) {
      container.innerHTML = '<span class="mount-list-empty">No directories to preview</span>';
      return;
    }
    var html = '';
    directories.forEach(function (dir) {
      html += renderPreviewDir(dir, 0);
    });
    container.innerHTML = html;
  }

  function renderPreviewDir(dir, depth) {
    var html = '<div class="mount-preview-folder" data-depth="' + depth + '">';
    if (depth > 0) {
      html += '&nbsp;'.repeat(depth * 2) + '↳ ';
    }
    html += escapeHtml(dir.name);
    if (typeof dir.file_count === 'number') {
      html += ' <span class="mount-preview-count">(' + dir.file_count + ' files)</span>';
    }
    html += '</div>';
    if (dir.children && dir.children.length > 0) {
      dir.children.forEach(function (child) {
        html += renderPreviewDir(child, depth + 1);
      });
    }
    return html;
  }

  function loadMountList() {
    apiFetch('/api/vfs/mounts', { silent: true })
      .then(function (r) { return r.json(); })
      .catch(function () { return []; })
      .then(function (mounts) {
        _mountsCache = mounts;
        renderMountList(mounts);
      })
      .catch(function () {
        renderMountList([]);
      });
  }

  function renderMountList(mounts) {
    var container = $id('mount-list-items');
    if (!container) return;

    if (!mounts || mounts.length === 0) {
      container.innerHTML = '<p class="mount-list-empty">No mounts configured.</p>';
      return;
    }

    var modelMounts = mounts.filter(function (m) { return m.source === 'model'; });
    var customMounts = mounts.filter(function (m) { return m.source !== 'model'; });

    var html = '';

    if (modelMounts.length > 0) {
      html += '<div class="mount-list-group">';
      html += '<span class="mount-list-group-label">Mental Models</span>';
      modelMounts.forEach(function (m) {
        html += '<div class="mount-list-item mount-list-item--model">';
        html += '  <div class="mount-list-item-info">';
        html += '    <span class="mount-list-item-name">' + escapeHtml(m.name) + '</span>';
        html += '    <span class="mount-list-item-meta">/dav/' + escapeHtml(m.path) +
                '/ &middot; ' + escapeHtml(m.strategy) +
                ' &middot; read-only</span>';
        html += '  </div>';
        html += '  <div class="mount-list-item-actions">';
        html += '    <span class="mount-list-badge mount-list-badge--readonly">Read-only</span>';
        html += '    <span class="mount-list-badge mount-list-badge--system">System</span>';
        html += '    <button type="button" class="btn-secondary-sm" data-action="mount-export" data-mount-id="' +
                escapeAttr(m.id) + '" data-mount-path="' + escapeAttr(m.path) +
                '" data-testid="mount-export-btn-' + escapeAttr(m.id) + '">Export (.zip)</button>';
        html += '  </div>';
        html += '</div>';
      });
      html += '</div>';
    }

    if (customMounts.length > 0) {
      html += '<div class="mount-list-group">';
      html += '<span class="mount-list-group-label">Custom Mounts</span>';
      customMounts.forEach(function (m) {
        var stratMeta = escapeHtml(m.strategy);
        if (m.path_template) {
          stratMeta += ' (<code>' + escapeHtml(m.path_template) + '</code>)';
        }
        html += '<div class="mount-list-item" id="mount-item-' + escapeHtml(m.id) + '" data-mount-id="' + escapeAttr(m.id) + '">';
        html += '  <div class="mount-list-item-info">';
        html += '    <span class="mount-list-item-name">' + escapeHtml(m.name) + '</span>';
        html += '    <span class="mount-list-item-meta">/dav/' + escapeHtml(m.path) +
                '/ &middot; ' + stratMeta +
                ' &middot; ' + escapeHtml(m.visibility);
        if (m.read_only) {
          html += ' &middot; read-only';
        }
        if (m.type_filter && m.type_filter.length > 0) {
          html += ' &middot; ' + m.type_filter.length + ' type' + (m.type_filter.length !== 1 ? 's' : '');
        }
        html += '</span>';
        html += '  </div>';
        html += '  <div class="mount-list-item-actions">';
        if (m.path_template) {
          html += '    <span class="mount-list-badge mount-list-badge--template">Template</span>';
        }
        if (m.read_only) {
          html += '    <span class="mount-list-badge mount-list-badge--readonly">Read-only</span>';
        }
        html += '    <button type="button" class="btn-secondary-sm" data-action="mount-export" data-mount-id="' +
                escapeAttr(m.id) + '" data-mount-path="' + escapeAttr(m.path) +
                '" data-testid="mount-export-btn-' + escapeAttr(m.id) + '">Export (.zip)</button>';
        html += '    <button type="button" class="btn-secondary-sm" data-action="mount-edit" data-mount-id="' +
                escapeAttr(m.id) + '">Edit</button>';
        html += '    <button type="button" class="btn-danger-sm" data-action="mount-delete" data-mount-id="' +
                escapeAttr(m.id) + '" data-mount-name="' + escapeAttr(m.name) + '">Delete</button>';
        html += '  </div>';
        html += '</div>';
      });
      html += '</div>';
    } else if (modelMounts.length > 0) {
      html += '<div class="mount-list-group">';
      html += '<span class="mount-list-group-label">Custom Mounts</span>';
      html += '<p class="mount-list-empty">No custom mounts yet. Use the form above to create one.</p>';
      html += '</div>';
    }

    container.innerHTML = html;
  }

  function mountEdit(id) {
    var mount = _mountsCache.find(function (m) { return m.id === id; });
    if (!mount) {
      apiFetch('/api/vfs/mounts', { silent: true })
        .then(function (r) { return r.json(); })
        .catch(function () { return []; })
        .then(function (mounts) {
          _mountsCache = mounts;
          var m = mounts.find(function (x) { return x.id === id; });
          if (m) populateEditForm(m);
        });
      return;
    }
    populateEditForm(mount);
  }

  function populateEditForm(mount) {
    $id('mount-edit-id').value = mount.id;
    $id('mount-name').value = mount.name || '';
    $id('mount-path').value = mount.path || '';
    $id('mount-visibility').value = mount.visibility || 'personal';

    var readOnlyCb = $id('mount-read-only');
    if (readOnlyCb) readOnlyCb.checked = !!mount.read_only;

    var chain = mount.strategy_chain || [];
    clearChainLevels();

    var isTpl = mount.strategy === 'template' || (mount.strategy && mount.strategy.indexOf('template:') === 0);
    if (isTpl) {
      $id('mount-strategy').value = 'template';
    } else if (chain.length > 1) {
      $id('mount-strategy').value = chain[0];
      for (var i = 1; i < chain.length; i++) {
        addChainLevel(chain[i]);
      }
    } else {
      var singleStrategy = chain.length === 1 ? chain[0] : (mount.strategy || 'flat');
      $id('mount-strategy').value = singleStrategy;
    }

    mountStrategyChanged($id('mount-strategy').value);

    var pathTplInput = $id('mount-path-template');
    if (pathTplInput) {
      pathTplInput.value = mount.path_template || '';
    }

    if (mount.group_by_property) {
      var groupProp = $id('mount-group-property');
      if (groupProp) groupProp.value = mount.group_by_property;
    }
    if (mount.date_property) {
      var dateProp = $id('mount-date-property');
      if (dateProp) dateProp.value = mount.date_property;
    }

    var templateInput = $id('mount-filename-template');
    if (templateInput) {
      templateInput.value = mount.filename_template || '';
    }

    var scopeSelect = $id('mount-scope');
    if (scopeSelect) {
      if (mount.scope_query) {
        var queryUuid = mount.scope_query;
        if (queryUuid.indexOf('urn:sempkm:query:') === 0) {
          queryUuid = queryUuid.replace('urn:sempkm:query:', '');
        }
        scopeSelect.value = 'query:' + queryUuid;
      } else if (mount.sparql_scope && mount.sparql_scope !== 'all') {
        scopeSelect.value = 'custom';
        mountScopeChanged('custom');
        var sparqlEl = $id('mount-sparql');
        if (sparqlEl) sparqlEl.value = mount.sparql_scope;
      } else {
        scopeSelect.value = 'all';
      }
    }

    var savedTypes = mount.type_filter || [];
    var typeCheckboxes = document.querySelectorAll('input[name="mount-type-filter-cb"]');
    typeCheckboxes.forEach(function (cb) {
      cb.checked = savedTypes.indexOf(cb.value) !== -1;
    });

    var submitBtn = $id('mount-submit-btn');
    if (submitBtn) submitBtn.textContent = 'Update Mount';
    var cancelBtn = $id('mount-cancel-btn');
    if (cancelBtn) cancelBtn.style.display = '';

    clearMountError();

    var section = $id('vfs-mount-section');
    if (section) section.scrollIntoView({ behavior: 'smooth' });
  }

  function mountCancelEdit() {
    resetMountForm();
  }

  function resetMountForm() {
    $id('mount-edit-id').value = '';
    $id('mount-name').value = '';
    $id('mount-path').value = '';
    $id('mount-strategy').value = 'flat';
    $id('mount-visibility').value = 'personal';

    var readOnlyCb = $id('mount-read-only');
    if (readOnlyCb) readOnlyCb.checked = false;

    clearChainLevels();

    var pathTplInput = $id('mount-path-template');
    if (pathTplInput) pathTplInput.value = '';

    var templateInput = $id('mount-filename-template');
    if (templateInput) templateInput.value = '';

    var scopeSelect = $id('mount-scope');
    if (scopeSelect) scopeSelect.value = 'all';
    mountScopeChanged('all');

    var typeCheckboxes = document.querySelectorAll('input[name="mount-type-filter-cb"]');
    typeCheckboxes.forEach(function (cb) { cb.checked = false; });

    mountStrategyChanged('flat');

    var previewEl = $id('mount-preview');
    if (previewEl) previewEl.style.display = 'none';

    var submitBtn = $id('mount-submit-btn');
    if (submitBtn) submitBtn.textContent = 'Create Mount';
    var cancelBtn = $id('mount-cancel-btn');
    if (cancelBtn) cancelBtn.style.display = 'none';

    clearMountError();
  }

  function mountDelete(id, name) {
    if (!confirm('Are you sure you want to delete the mount "' + name + '"? The directory will no longer appear in WebDAV.')) {
      return;
    }
    apiFetch('/api/vfs/mounts/' + id, { method: 'DELETE', silent: true })
      .then(function () {
        var row = $id('mount-item-' + id);
        if (row) row.remove();
        _mountsCache = _mountsCache.filter(function (m) { return m.id !== id; });
        var container = $id('mount-list-items');
        if (container && container.querySelectorAll('.mount-list-item').length === 0) {
          loadMountList();
        }
      })
      .catch(function (err) {
        showMountError(extractErrorMessage(err, 'Failed to delete mount'));
      });
  }

  function _parseContentDispositionFilename(header, fallback) {
    if (!header) return fallback;
    var match = header.match(/filename\*?=(?:UTF-8''|")?([^";\r\n]+)"?/i);
    return (match && match[1]) ? match[1].trim() : fallback;
  }

  function triggerZipDownload(url, fallbackFilename, triggerBtn, statusEl) {
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.setAttribute('aria-busy', 'true');
    }
    if (statusEl) {
      statusEl.textContent = 'Preparing ZIP archive...';
      statusEl.className = 'vfs-export-status';
    }

    return apiFetch(url, { credentials: 'include', silent: true })
      .then(function (resp) {
        if (!resp) return;
        var cd = resp.headers ? resp.headers.get('Content-Disposition') : '';
        var filename = _parseContentDispositionFilename(cd, fallbackFilename || 'sempkm-export.zip');
        return resp.blob().then(function (blob) {
          var blobUrl = URL.createObjectURL(blob);
          var link = document.createElement('a');
          link.href = blobUrl;
          link.download = filename;
          link.style.display = 'none';
          document.body.appendChild(link);
          link.click();
          setTimeout(function () {
            link.remove();
            URL.revokeObjectURL(blobUrl);
          }, 1000);
          if (statusEl) {
            statusEl.textContent = 'Downloaded ' + filename;
            statusEl.className = 'vfs-export-status vfs-export-status--success';
          }
          if (typeof SemPKM.showToast === 'function') {
            SemPKM.showToast('Exported ' + filename, 3000);
          }
        });
      })
      .catch(function (err) {
        var msg = extractErrorMessage(err, 'ZIP export failed');
        if (statusEl) {
          statusEl.textContent = msg;
          statusEl.className = 'vfs-export-status vfs-export-status--error';
        } else {
          showMountError(msg);
        }
      })
      .finally(function () {
        if (triggerBtn) {
          triggerBtn.disabled = false;
          triggerBtn.removeAttribute('aria-busy');
        }
      });
  }

  function vfsExportVault(triggerBtn) {
    var stratEl = $id('vfs-export-strategy');
    var attEl = $id('vfs-export-include-attachments');
    var statusEl = $id('vfs-export-status');
    var strategy = stratEl ? stratEl.value : 'by-type';
    var includeAtt = !!(attEl && attEl.checked);
    var url = '/api/vfs/export?strategy=' + encodeURIComponent(strategy) +
      '&include_attachments=' + (includeAtt ? 'true' : 'false');
    return triggerZipDownload(url, 'sempkm-vault-' + strategy + '.zip', triggerBtn, statusEl);
  }

  function mountExport(mountId, mountPath, triggerBtn) {
    if (!mountId) return;
    var attEl = $id('vfs-export-include-attachments');
    var includeAtt = !!(attEl && attEl.checked);
    var url = '/api/vfs/mounts/' + encodeURIComponent(mountId) + '/export' +
      '?include_attachments=' + (includeAtt ? 'true' : 'false');
    var fallback = (mountPath || 'sempkm-mount').replace(/[^a-z0-9-]+/gi, '-') + '.zip';
    return triggerZipDownload(url, fallback, triggerBtn, null);
  }

  SemPKM.initMountForm = initMountForm;
  SemPKM.mountStrategyChanged = mountStrategyChanged;
  SemPKM.mountScopeChanged = mountScopeChanged;
  SemPKM.mountSubmitForm = mountSubmitForm;
  SemPKM.mountPreview = mountPreview;
  SemPKM.mountEdit = mountEdit;
  SemPKM.mountCancelEdit = mountCancelEdit;
  SemPKM.mountDelete = mountDelete;
  SemPKM.mountExport = mountExport;
  SemPKM.vfsExportVault = vfsExportVault;
  SemPKM.loadMountList = loadMountList;
  SemPKM.renderMountList = renderMountList;
  SemPKM.addChainLevel = addChainLevel;
  SemPKM.removeChainLevel = removeChainLevel;
  SemPKM.applyChainPreset = applyChainPreset;
  SemPKM.applyTemplatePreset = applyTemplatePreset;

  if (typeof SemPKM.registerAction === 'function') {
    SemPKM.registerAction('vfs-export-vault', function (el) {
      vfsExportVault(el);
    });
    SemPKM.registerAction('mount-export', function (el) {
      mountExport(el.dataset.mountId, el.dataset.mountPath, el);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initMountForm);
  } else {
    initMountForm();
  }

  document.addEventListener('htmx:afterSettle', function () {
    if ($id('vfs-mount-section')) {
      initMountForm();
    }
  });
})();
