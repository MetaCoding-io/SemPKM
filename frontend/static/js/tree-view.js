/**
 * tree-view.js — Zettel Tree Viewer (Folgezettel branching tree) interaction module.
 *
 * Vanilla IIFE on window.SemPKM, strict-CSP safe (zero inline handlers).
 * Handles:
 *  - Card selection + .on-chain / .dimmed / .selected highlighting
 *  - URL ?selected=<uri> persistence & reload restoration
 *  - Detail pane loading (/browser/views/tree/detail) + Chain/See/Linked-from re-selection
 *  - Train focus mode toggle + clickable ancestor breadcrumb
 *  - Expand / Collapse branch & Expand All / Collapse All & Density toggle
 *  - Section / StructureNote selector scoping
 *  - WAI-ARIA TreeView keyboard navigation (ArrowUp/Down/Left/Right, Enter, T, Esc)
 */
(function () {
  'use strict';

  var SemPKM = (window.SemPKM = window.SemPKM || {});
  var ZK_NS = 'urn:sempkm:model:zettelkasten:';
  var ZK_SEQUENCE_ID = ZK_NS + 'sequenceId';
  var ZK_FOLLOWS_FROM = ZK_NS + 'followsFrom';
  var ZK_PERMANENT_NOTE = ZK_NS + 'PermanentNote';
  var _RUN_RE = /\d+|[a-zA-Z]+/g;

  function parseSequenceRuns(seqId) {
    var cleaned = String(seqId || '').trim();
    if (!cleaned) return [];
    return cleaned.match(_RUN_RE) || [];
  }

  function deriveParentId(seqId) {
    var cleaned = String(seqId || '').trim();
    if (!cleaned) return null;
    var re = /\d+|[a-zA-Z]+/g;
    var matches = [];
    var m;
    while ((m = re.exec(cleaned)) !== null) {
      matches.push({ index: m.index, end: m.index + m[0].length, text: m[0] });
    }
    if (matches.length <= 1) return null;
    return cleaned.slice(0, matches[matches.length - 2].end);
  }

  function incrementAlpha(run) {
    var chars = String(run || '').trim().toLowerCase().split('');
    if (!chars.length || !chars.every(function (c) { return c >= 'a' && c <= 'z'; })) {
      return 'a';
    }
    for (var i = chars.length - 1; i >= 0; i--) {
      if (chars[i] !== 'z') {
        chars[i] = String.fromCharCode(chars[i].charCodeAt(0) + 1);
        return chars.join('');
      }
      chars[i] = 'a';
    }
    return 'a' + chars.join('');
  }

  function _maxAlpha(runs) {
    return runs.reduce(function (best, cur) {
      var low = cur.toLowerCase();
      if (!best) return low;
      if (low.length !== best.length) return low.length > best.length ? low : best;
      return low > best ? low : best;
    }, '');
  }

  function nextChildSequenceId(parentSeqId, existingSeqIds) {
    var parentClean = String(parentSeqId || '').trim();
    if (!parentClean) return '';
    var runs = parseSequenceRuns(parentClean);
    if (!runs.length) return '';

    var existingList = Array.isArray(existingSeqIds)
      ? existingSeqIds
      : Array.from(existingSeqIds || []);
    var existingLower = {};
    existingList.forEach(function (s) {
      var c = String(s || '').trim().toLowerCase();
      if (c) existingLower[c] = true;
    });
    var parentLower = parentClean.toLowerCase();

    var isSectionRoot = runs.length === 1 && /^\d+$/.test(runs[0]) && parentClean.indexOf('.') === -1;
    var expectDigit = isSectionRoot || !/^\d+$/.test(runs[runs.length - 1]);
    var sep = isSectionRoot ? '.' : '';

    var childRuns = [];
    existingList.forEach(function (s) {
      var c = String(s || '').trim();
      if (!c) return;
      var dp = deriveParentId(c);
      if (dp && dp.toLowerCase() === parentLower) {
        var sRuns = parseSequenceRuns(c);
        if (sRuns.length) {
          var last = sRuns[sRuns.length - 1];
          var lastIsDigit = /^\d+$/.test(last);
          if ((expectDigit && lastIsDigit) || (!expectDigit && !lastIsDigit)) {
            childRuns.push(last);
          }
        }
      }
    });

    if (expectDigit) {
      var maxNum = childRuns.reduce(function (mx, r) {
        var v = parseInt(r, 10);
        return v > mx ? v : mx;
      }, 0);
      var nextNum = maxNum + 1;
      var candidate = parentClean + sep + nextNum;
      while (existingLower[candidate.toLowerCase()]) {
        nextNum += 1;
        candidate = parentClean + sep + nextNum;
      }
      return candidate;
    }

    var nextAlpha = childRuns.length ? incrementAlpha(_maxAlpha(childRuns)) : 'a';
    var alphaCandidate = parentClean + sep + nextAlpha;
    while (existingLower[alphaCandidate.toLowerCase()]) {
      nextAlpha = incrementAlpha(nextAlpha);
      alphaCandidate = parentClean + sep + nextAlpha;
    }
    return alphaCandidate;
  }

  function nextSiblingSequenceId(seqId, existingSeqIds) {
    var clean = String(seqId || '').trim();
    if (!clean) return '';
    var runs = parseSequenceRuns(clean);
    if (!runs.length) return '';

    var existingList = Array.isArray(existingSeqIds)
      ? existingSeqIds
      : Array.from(existingSeqIds || []);
    var existingLower = {};
    existingList.forEach(function (s) {
      var c = String(s || '').trim().toLowerCase();
      if (c) existingLower[c] = true;
    });

    var parentId = deriveParentId(clean);
    var lastIsDigit = /^\d+$/.test(runs[runs.length - 1]);

    if (parentId === null) {
      var rootNums = lastIsDigit ? [parseInt(runs[0], 10)] : [];
      existingList.forEach(function (s) {
        var c = String(s || '').trim();
        if (c && deriveParentId(c) === null) {
          var sRuns = parseSequenceRuns(c);
          if (sRuns.length === 1 && /^\d+$/.test(sRuns[0])) {
            rootNums.push(parseInt(sRuns[0], 10));
          }
        }
      });
      var maxRoot = rootNums.reduce(function (mx, v) { return v > mx ? v : mx; }, 0);
      var nextRoot = maxRoot + 1;
      var rootCand = String(nextRoot);
      while (existingLower[rootCand.toLowerCase()]) {
        nextRoot += 1;
        rootCand = String(nextRoot);
      }
      return rootCand;
    }

    var re = /\d+|[a-zA-Z]+/g;
    var matches = [];
    var m;
    while ((m = re.exec(clean)) !== null) {
      matches.push({ index: m.index, end: m.index + m[0].length });
    }
    var sep = matches.length >= 2 ? clean.slice(matches[matches.length - 2].end, matches[matches.length - 1].index) : '';
    var parentLower = parentId.toLowerCase();

    var siblingRuns = [runs[runs.length - 1]];
    existingList.forEach(function (s) {
      var c = String(s || '').trim();
      if (!c) return;
      var dp = deriveParentId(c);
      if (dp && dp.toLowerCase() === parentLower) {
        var sRuns = parseSequenceRuns(c);
        if (sRuns.length) {
          var last = sRuns[sRuns.length - 1];
          var isDig = /^\d+$/.test(last);
          if ((lastIsDigit && isDig) || (!lastIsDigit && !isDig)) {
            siblingRuns.push(last);
          }
        }
      }
    });

    if (lastIsDigit) {
      var maxSib = siblingRuns.reduce(function (mx, r) {
        var v = parseInt(r, 10);
        return v > mx ? v : mx;
      }, 0);
      var nextSib = maxSib + 1;
      var sibCand = parentId + sep + nextSib;
      while (existingLower[sibCand.toLowerCase()]) {
        nextSib += 1;
        sibCand = parentId + sep + nextSib;
      }
      return sibCand;
    }

    var nextSibAlpha = incrementAlpha(_maxAlpha(siblingRuns));
    var sibAlphaCand = parentId + sep + nextSibAlpha;
    while (existingLower[sibAlphaCand.toLowerCase()]) {
      nextSibAlpha = incrementAlpha(nextSibAlpha);
      sibAlphaCand = parentId + sep + nextSibAlpha;
    }
    return sibAlphaCand;
  }

  SemPKM.folgezettel = {
    parseSequenceRuns: parseSequenceRuns,
    deriveParentId: deriveParentId,
    incrementAlpha: incrementAlpha,
    nextChildSequenceId: nextChildSequenceId,
    nextSiblingSequenceId: nextSiblingSequenceId,
  };

  function _cssEscape(val) {
    if (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') {
      return CSS.escape(val);
    }
    return String(val).replace(/["\\]/g, '\\$&');
  }

  function _refreshIcons(root) {
    if (typeof window.lucide !== 'undefined' && typeof window.lucide.createIcons === 'function') {
      try {
        window.lucide.createIcons({ root: root || document });
      } catch (_) {}
    }
  }

  function _getDirectChildren(nodeEl) {
    var list = null;
    for (var i = 0; i < nodeEl.children.length; i++) {
      if (nodeEl.children[i].classList && nodeEl.children[i].classList.contains('zt-children')) {
        list = nodeEl.children[i];
        break;
      }
    }
    if (!list) return [];
    var out = [];
    for (var j = 0; j < list.children.length; j++) {
      if (list.children[j].classList && list.children[j].classList.contains('zt-node')) {
        out.push(list.children[j]);
      }
    }
    return out;
  }

  function _getParentNode(nodeEl) {
    var parentUl = nodeEl.parentElement;
    if (!parentUl || !parentUl.classList.contains('zt-children')) return null;
    var parentLi = parentUl.parentElement;
    return parentLi && parentLi.classList.contains('zt-node') ? parentLi : null;
  }

  function _getSiblings(nodeEl) {
    var parentUl = nodeEl.parentElement;
    if (!parentUl) return [];
    var out = [];
    for (var i = 0; i < parentUl.children.length; i++) {
      if (parentUl.children[i].classList && parentUl.children[i].classList.contains('zt-node')) {
        out.push(parentUl.children[i]);
      }
    }
    return out;
  }

  function _setNodeExpanded(nodeEl, expanded) {
    if (!nodeEl) return;
    var hasChildren = _getDirectChildren(nodeEl).length > 0;
    if (!hasChildren) return;
    if (expanded) {
      nodeEl.classList.remove('is-collapsed');
      nodeEl.setAttribute('aria-expanded', 'true');
    } else {
      nodeEl.classList.add('is-collapsed');
      nodeEl.setAttribute('aria-expanded', 'false');
    }
  }

  function _expandAncestors(nodeEl) {
    var curr = _getParentNode(nodeEl);
    while (curr) {
      _setNodeExpanded(curr, true);
      curr = _getParentNode(curr);
    }
  }

  function _expandSubtree(nodeEl) {
    _setNodeExpanded(nodeEl, true);
    _getDirectChildren(nodeEl).forEach(_expandSubtree);
  }

  function _updateSelectedUrl(uri) {
    try {
      var url = new URL(window.location.href);
      if (uri) {
        url.searchParams.set('selected', uri);
      } else {
        url.searchParams.delete('selected');
      }
      window.history.replaceState(null, '', url.pathname + url.search + url.hash);
    } catch (_) {}
  }

  function initTreeView(rootEl) {
    if (!rootEl || rootEl.dataset.ztInitialized === 'true') {
      return;
    }
    rootEl.dataset.ztInitialized = 'true';

    var state = {
      selectedIri: '',
      trainMode: false,
      detailRequestToken: 0,
    };

    var canvasEl = rootEl.querySelector('.zt-canvas');
    var detailPane = rootEl.querySelector('.zt-detail-pane');
    var trainBtn = rootEl.querySelector('[data-testid="zt-train-btn"]');
    var densityBtn = rootEl.querySelector('[data-testid="zt-density-btn"]');
    var undoBtn = rootEl.querySelector('[data-testid="zt-undo-btn"]');
    var breadcrumbEl = rootEl.querySelector('[data-testid="zt-train-breadcrumb"]');
    var sectionSelect = rootEl.querySelector('[data-tree-control="section"]');

    var undoStacks = (SemPKM._treeUndoStacks = SemPKM._treeUndoStacks || {});
    var treeKey = (rootEl.dataset.treeBaseUrl || '') + '|' + (rootEl.dataset.typeIri || '');
    if (!Array.isArray(undoStacks[treeKey])) {
      undoStacks[treeKey] = [];
    }

    function _syncUndoButton() {
      if (undoBtn) {
        undoBtn.disabled = undoStacks[treeKey].length === 0;
      }
    }
    _syncUndoButton();

    _refreshIcons(rootEl);

    function _findNodeByIri(iri) {
      if (!iri) return null;
      return rootEl.querySelector('.zt-node[data-node-iri="' + _cssEscape(iri) + '"]');
    }

    function _allNodes() {
      return Array.prototype.slice.call(rootEl.querySelectorAll('.zt-node'));
    }

    function _setRovingFocus(nodeEl) {
      _allNodes().forEach(function (n) {
        n.setAttribute('tabindex', n === nodeEl ? '0' : '-1');
      });
      if (nodeEl && typeof nodeEl.focus === 'function') {
        try {
          nodeEl.focus({ preventScroll: false });
        } catch (_) {
          nodeEl.focus();
        }
      }
    }

    function _clearChainClasses() {
      rootEl.querySelectorAll('.zt-node').forEach(function (n) {
        n.classList.remove('zt-node--on-chain', 'zt-node--selected');
        n.setAttribute('aria-selected', 'false');
      });
      rootEl.querySelectorAll('.zt-card').forEach(function (c) {
        c.classList.remove('on-chain', 'selected', 'dimmed');
      });
    }

    function _applyChainHighlight(nodeEl) {
      _clearChainClasses();
      if (!nodeEl) return;

      var chainNodes = new Set();

      // Selected + ancestors
      var curr = nodeEl;
      while (curr) {
        chainNodes.add(curr);
        curr = _getParentNode(curr);
      }

      // Descendants
      function _addDesc(n) {
        _getDirectChildren(n).forEach(function (child) {
          chainNodes.add(child);
          _addDesc(child);
        });
      }
      _addDesc(nodeEl);

      _allNodes().forEach(function (n) {
        var card = n.querySelector(':scope > .zt-card');
        if (chainNodes.has(n)) {
          n.classList.add('zt-node--on-chain');
          if (card) card.classList.add('on-chain');
        } else {
          if (card) card.classList.add('dimmed');
        }
      });

      nodeEl.classList.add('zt-node--selected');
      nodeEl.setAttribute('aria-selected', 'true');
      var selCard = nodeEl.querySelector(':scope > .zt-card');
      if (selCard) selCard.classList.add('selected');
    }

    function _loadDetailPane(iri) {
      if (!detailPane) return;
      if (!iri) {
        detailPane.classList.add('is-empty');
        detailPane.innerHTML = '<div class="zt-detail-placeholder">Select a note to inspect its chain and links.</div>';
        return;
      }

      var baseUrl = rootEl.dataset.detailUrl || '/browser/views/tree/detail';
      var params = new URLSearchParams();
      params.set('uri', iri);
      if (rootEl.dataset.typeIri) params.set('type', rootEl.dataset.typeIri);
      if (rootEl.dataset.section) params.set('section', rootEl.dataset.section);

      var token = ++state.detailRequestToken;
      detailPane.classList.remove('is-empty');
      detailPane.innerHTML = '<div class="zt-detail-placeholder">Loading note details...</div>';

      fetch(baseUrl + '?' + params.toString(), {
        credentials: 'same-origin',
        headers: { 'HX-Request': 'true' },
      })
        .then(function (resp) {
          if (!resp.ok) throw new Error('HTTP ' + resp.status);
          return resp.text();
        })
        .then(function (html) {
          if (token !== state.detailRequestToken) return;
          detailPane.innerHTML = html;
          _refreshIcons(detailPane);
        })
        .catch(function (err) {
          if (token !== state.detailRequestToken) return;
          detailPane.innerHTML = '<div class="zt-detail-placeholder">Could not load note details.</div>';
          if (SemPKM.debug) SemPKM.debug('tree-view', 'detail load failed:', err);
        });
    }

    function _renderTrainBreadcrumb(nodeEl) {
      if (!breadcrumbEl) return;
      breadcrumbEl.innerHTML = '';
      if (!state.trainMode || !nodeEl) {
        breadcrumbEl.hidden = true;
        return;
      }

      var trail = [];
      var curr = nodeEl;
      while (curr) {
        if (curr.dataset.synthetic !== 'true') {
          trail.unshift(curr);
        }
        curr = _getParentNode(curr);
      }

      var labelSpan = document.createElement('span');
      labelSpan.className = 'zt-train-label';
      labelSpan.textContent = 'Train:';
      breadcrumbEl.appendChild(labelSpan);

      trail.forEach(function (n, idx) {
        if (idx > 0) {
          var sep = document.createElement('span');
          sep.className = 'zt-crumb-sep';
          sep.textContent = '\u203A';
          sep.setAttribute('aria-hidden', 'true');
          breadcrumbEl.appendChild(sep);
        }
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'zt-crumb-btn' + (n === nodeEl ? ' is-current' : '');
        btn.textContent = n.dataset.seqId || n.dataset.label || n.dataset.nodeIri;
        btn.dataset.treeCrumbIri = n.dataset.nodeIri || '';
        btn.title = n.dataset.label || '';
        breadcrumbEl.appendChild(btn);
      });

      var exitBtn = document.createElement('button');
      exitBtn.type = 'button';
      exitBtn.className = 'zt-train-exit-btn';
      exitBtn.dataset.treeAction = 'exit-train';
      exitBtn.textContent = 'Exit Train';
      breadcrumbEl.appendChild(exitBtn);

      breadcrumbEl.hidden = false;
    }

    function _applyTrainMode() {
      if (!canvasEl) return;
      canvasEl.classList.remove('is-train-mode');
      rootEl.querySelectorAll('.zt-section').forEach(function (s) {
        s.classList.remove('zt-has-train-root');
      });
      rootEl.querySelectorAll('.zt-node').forEach(function (n) {
        n.classList.remove('zt-in-train', 'zt-train-ancestor', 'zt-train-root');
      });

      var selNode = _findNodeByIri(state.selectedIri);
      if (!state.trainMode || !selNode) {
        state.trainMode = false;
        if (trainBtn) {
          trainBtn.classList.remove('is-active');
          trainBtn.setAttribute('aria-pressed', 'false');
        }
        _renderTrainBreadcrumb(null);
        return;
      }

      canvasEl.classList.add('is-train-mode');
      var sec = selNode.closest('.zt-section');
      if (sec) sec.classList.add('zt-has-train-root');

      // Mark ancestors (collapse their own cards, show child chain)
      var anc = _getParentNode(selNode);
      while (anc) {
        anc.classList.add('zt-train-ancestor');
        _setNodeExpanded(anc, true);
        anc = _getParentNode(anc);
      }

      // Mark selected root & all descendants expanded
      selNode.classList.add('zt-train-root', 'zt-in-train');
      function _markTrainDesc(n) {
        _setNodeExpanded(n, true);
        _getDirectChildren(n).forEach(function (ch) {
          ch.classList.add('zt-in-train');
          _markTrainDesc(ch);
        });
      }
      _markTrainDesc(selNode);

      if (trainBtn) {
        trainBtn.classList.add('is-active');
        trainBtn.setAttribute('aria-pressed', 'true');
      }
      _renderTrainBreadcrumb(selNode);
    }

    function selectNode(iri, opts) {
      opts = opts || {};
      var nodeEl = _findNodeByIri(iri);
      if (!nodeEl || nodeEl.dataset.synthetic === 'true') {
        return;
      }

      state.selectedIri = iri;
      _expandAncestors(nodeEl);
      _applyChainHighlight(nodeEl);

      if (trainBtn) {
        trainBtn.disabled = false;
      }

      if (opts.updateUrl !== false) {
        _updateSelectedUrl(iri);
      }
      if (opts.focus) {
        _setRovingFocus(nodeEl);
      }
      if (state.trainMode) {
        _applyTrainMode();
      }
      _loadDetailPane(iri);

      if (opts.scroll) {
        var card = nodeEl.querySelector(':scope > .zt-card');
        if (card && typeof card.scrollIntoView === 'function') {
          card.scrollIntoView({ block: 'center', inline: 'center', behavior: 'smooth' });
        }
      }
    }

    function clearSelection() {
      state.selectedIri = '';
      if (state.trainMode) {
        state.trainMode = false;
        _applyTrainMode();
      }
      _clearChainClasses();
      if (trainBtn) {
        trainBtn.disabled = true;
        trainBtn.classList.remove('is-active');
        trainBtn.setAttribute('aria-pressed', 'false');
      }
      _updateSelectedUrl('');
      _loadDetailPane('');
    }

    function toggleTrain(forceState) {
      if (!state.selectedIri) return;
      state.trainMode = typeof forceState === 'boolean' ? forceState : !state.trainMode;
      _applyTrainMode();
    }

    function openSelectedTab(nodeEl) {
      var targetNode = nodeEl || _findNodeByIri(state.selectedIri);
      if (!targetNode || targetNode.dataset.synthetic === 'true') return;
      var iri = targetNode.dataset.nodeIri;
      var label = targetNode.dataset.label || iri;
      if (iri && typeof window.SemPKM.openTab === 'function') {
        window.SemPKM.openTab(iri, label);
      }
    }

    function _collectAllSeqIds(excludeSet) {
      var out = [];
      _allNodes().forEach(function (n) {
        if (n.dataset.synthetic === 'true') return;
        var iri = n.dataset.nodeIri || '';
        if (excludeSet && excludeSet.has(iri)) return;
        var s = (n.dataset.seqId || '').trim();
        if (s) out.push(s);
      });
      return out;
    }

    function _computeReparentBatch(draggedNode, targetNode) {
      var subtreeNodes = [];
      var subtreeSet = new Set();
      (function _walk(n) {
        if (!n || n.dataset.synthetic === 'true') return;
        subtreeNodes.push(n);
        if (n.dataset.nodeIri) subtreeSet.add(n.dataset.nodeIri);
        _getDirectChildren(n).forEach(_walk);
      })(draggedNode);

      var usedSeqIds = new Set(_collectAllSeqIds(subtreeSet));
      var usedLower = new Set();
      usedSeqIds.forEach(function (s) { usedLower.add(s.toLowerCase()); });

      var draggedIri = draggedNode.dataset.nodeIri || '';
      var targetIri = targetNode.dataset.nodeIri || '';
      var oldRootSeq = (draggedNode.dataset.seqId || '').trim();
      var targetSeq = (targetNode.dataset.seqId || '').trim();
      var newRootSeq = nextChildSequenceId(targetSeq, usedSeqIds);
      usedSeqIds.add(newRootSeq);
      usedLower.add(newRootSeq.toLowerCase());

      var oldFollowsRaw = (draggedNode.dataset.followsFrom || '').trim();
      var oldFollowsList = oldFollowsRaw ? oldFollowsRaw.split(/\s+/).filter(Boolean) : [];

      var commands = [];
      var reverseCommands = [];

      var fwdRootProps = {};
      fwdRootProps[ZK_SEQUENCE_ID] = newRootSeq;
      fwdRootProps[ZK_FOLLOWS_FROM] = targetIri;
      commands.push({
        command: 'object.patch',
        params: { iri: draggedIri, properties: fwdRootProps },
      });

      var revRootProps = {};
      revRootProps[ZK_SEQUENCE_ID] = oldRootSeq ? oldRootSeq : [];
      if (oldFollowsList.length === 0) {
        revRootProps[ZK_FOLLOWS_FROM] = [];
      } else if (oldFollowsList.length === 1) {
        revRootProps[ZK_FOLLOWS_FROM] = oldFollowsList[0];
      } else {
        revRootProps[ZK_FOLLOWS_FROM] = oldFollowsList;
      }
      reverseCommands.push({
        command: 'object.patch',
        params: { iri: draggedIri, properties: revRootProps },
      });

      function _assignChildren(parentEl, newParentSeq) {
        _getDirectChildren(parentEl).forEach(function (childEl) {
          if (childEl.dataset.synthetic === 'true') return;
          var childSeq = (childEl.dataset.seqId || '').trim();
          var childIri = childEl.dataset.nodeIri || '';
          if (!childSeq) {
            _assignChildren(childEl, newParentSeq);
            return;
          }

          var oldParentSeq = (parentEl.dataset.seqId || '').trim();
          var oldPRuns = parseSequenceRuns(oldParentSeq);
          var newPRuns = parseSequenceRuns(newParentSeq);
          var oldCRuns = parseSequenceRuns(childSeq);

          var sameParity = (
            oldPRuns.length > 0 &&
            newPRuns.length > 0 &&
            (/^\d+$/.test(oldPRuns[oldPRuns.length - 1]) === /^\d+$/.test(newPRuns[newPRuns.length - 1])) &&
            !(oldPRuns.length === 1 && oldParentSeq.indexOf('.') === -1) &&
            !(newPRuns.length === 1 && newParentSeq.indexOf('.') === -1)
          );

          var newChildSeq = '';
          if (sameParity && oldCRuns.length && childSeq.indexOf(oldParentSeq) === 0) {
            var suffix = childSeq.slice(oldParentSeq.length);
            var cand = newParentSeq + suffix;
            if (!usedLower.has(cand.toLowerCase())) {
              newChildSeq = cand;
            }
          }
          if (!newChildSeq) {
            newChildSeq = nextChildSequenceId(newParentSeq, usedSeqIds);
          }
          usedSeqIds.add(newChildSeq);
          usedLower.add(newChildSeq.toLowerCase());

          var fwdProps = {};
          fwdProps[ZK_SEQUENCE_ID] = newChildSeq;
          commands.push({
            command: 'object.patch',
            params: { iri: childIri, properties: fwdProps },
          });

          var revProps = {};
          revProps[ZK_SEQUENCE_ID] = childSeq;
          reverseCommands.push({
            command: 'object.patch',
            params: { iri: childIri, properties: revProps },
          });

          _assignChildren(childEl, newChildSeq);
        });
      }

      if (oldRootSeq) {
        _assignChildren(draggedNode, newRootSeq);
      }

      return {
        draggedIri: draggedIri,
        targetIri: targetIri,
        oldRootSeq: oldRootSeq,
        newRootSeq: newRootSeq,
        commands: commands,
        reverseCommands: reverseCommands,
      };
    }

    function _reloadTreeView(opts) {
      opts = opts || {};
      var baseUrl = rootEl.dataset.treeBaseUrl || '/browser/views/generic/tree';
      var params = new URLSearchParams();
      if (sectionSelect && sectionSelect.value) params.set('section', sectionSelect.value);
      if (rootEl.dataset.typeIri && baseUrl.indexOf('/generic/') !== -1) {
        params.set('type', rootEl.dataset.typeIri);
      }
      var toolbar = rootEl.querySelector('.view-toolbar');
      if (toolbar) {
        var filterInput = toolbar.querySelector('.view-filter-input');
        if (filterInput && filterInput.value.trim()) {
          params.set('filter', filterInput.value.trim());
        }
        var scopeSel = toolbar.querySelector('.view-scope-select');
        if (scopeSel && scopeSel.value) {
          params.set('scope_query', scopeSel.value);
        }
      }
      if (rootEl.classList.contains('is-density-excerpt')) {
        params.set('density', 'excerpt');
      }
      var nextSelected = opts.selectedIri !== undefined ? opts.selectedIri : state.selectedIri;
      if (nextSelected) {
        params.set('selected', nextSelected);
      }

      var expandedIris = [];
      _allNodes().forEach(function (n) {
        if (!n.classList.contains('is-collapsed') && n.dataset.nodeIri) {
          expandedIris.push(n.dataset.nodeIri);
        }
      });
      if (Array.isArray(opts.extraExpandIris)) {
        opts.extraExpandIris.forEach(function (iri) {
          if (iri && expandedIris.indexOf(iri) === -1) expandedIris.push(iri);
        });
      }

      var qs = params.toString();
      var url = baseUrl + (qs ? '?' + qs : '');
      var target = rootEl.closest('.group-editor-area') || rootEl.parentElement;
      if (!target || typeof window.htmx === 'undefined') {
        return Promise.resolve();
      }
      return Promise.resolve(window.htmx.ajax('GET', url, { target: target, swap: 'innerHTML' })).then(function () {
        var freshRoot = target.querySelector('.zt-view-root');
        if (!freshRoot) return;
        expandedIris.forEach(function (iri) {
          var n = freshRoot.querySelector('.zt-node[data-node-iri="' + _cssEscape(iri) + '"]');
          if (n) {
            _expandAncestors(n);
            _setNodeExpanded(n, true);
          }
        });
      });
    }

    function _executeCommandsBatch(commands) {
      var fetchFn = (window.SemPKM && window.SemPKM.apiFetch) || window.apiFetch || window.fetch;
      return Promise.resolve(fetchFn('/api/commands', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(commands),
      }))
        .then(function (resp) {
          if (resp && typeof resp.ok === 'boolean' && !resp.ok) {
            throw new Error('HTTP ' + resp.status);
          }
          return resp && typeof resp.json === 'function' ? resp.json() : {};
        })
        .then(function (data) {
          document.dispatchEvent(new CustomEvent('sempkm:command-executed', {
            detail: { source: 'tree-view', eventIri: data && data.event_iri ? data.event_iri : '' },
          }));
          return data;
        });
    }

    function _performUndoReparent() {
      var stack = undoStacks[treeKey];
      if (!stack || stack.length === 0) return Promise.resolve();
      var entry = stack.pop();
      _syncUndoButton();
      return _executeCommandsBatch(entry.reverseCommands)
        .then(function () {
          return _reloadTreeView({
            selectedIri: entry.draggedIri,
            extraExpandIris: [entry.targetIri, entry.draggedIri],
          });
        })
        .then(function () {
          if (typeof SemPKM.showToast === 'function') {
            SemPKM.showToast('Restored ' + entry.label, { type: 'info' });
          }
        })
        .catch(function (err) {
          stack.push(entry);
          _syncUndoButton();
          if (typeof SemPKM.showToast === 'function') {
            SemPKM.showToast('Undo failed: ' + (err && err.message ? err.message : 'error'), { type: 'error' });
          }
        });
    }

    // ── Click delegation inside tree view root ──
    rootEl.addEventListener('click', function (evt) {
      var target = evt.target;
      if (!target || typeof target.closest !== 'function') return;

      // 1. Expand/collapse chevron pill inside card
      var togglePill = target.closest('[data-tree-toggle="true"]');
      if (togglePill) {
        evt.stopPropagation();
        var parentNode = togglePill.closest('.zt-node');
        if (parentNode) {
          var isCollapsed = parentNode.classList.contains('is-collapsed');
          _setNodeExpanded(parentNode, isCollapsed);
        }
        return;
      }

      // 2. Train breadcrumb click
      var crumbBtn = target.closest('[data-tree-crumb-iri]');
      if (crumbBtn) {
        var crumbIri = crumbBtn.dataset.treeCrumbIri;
        if (crumbIri) {
          selectNode(crumbIri, { focus: true });
        }
        return;
      }

      // 3. Detail pane select link (Chain / See / Linked from)
      var detailSel = target.closest('[data-tree-select]');
      if (detailSel) {
        var selIri = detailSel.dataset.treeSelect;
        if (selIri) {
          selectNode(selIri, { focus: true, scroll: true });
        }
        return;
      }

      // 4. Toolbar / Detail pane tree actions
      var actionEl = target.closest('[data-tree-action]');
      if (actionEl) {
        var action = actionEl.dataset.treeAction;
        if (action === 'toggle-train') {
          toggleTrain();
        } else if (action === 'exit-train') {
          toggleTrain(false);
        } else if (action === 'expand-all') {
          _allNodes().forEach(function (n) {
            _setNodeExpanded(n, true);
          });
        } else if (action === 'collapse-all') {
          _allNodes().forEach(function (n) {
            var level = parseInt(n.getAttribute('aria-level') || '1', 10);
            if (level >= 2) _setNodeExpanded(n, false);
          });
        } else if (action === 'toggle-density') {
          var active = rootEl.classList.toggle('is-density-excerpt');
          if (densityBtn) {
            densityBtn.classList.toggle('is-active', active);
            densityBtn.setAttribute('aria-pressed', active ? 'true' : 'false');
          }
        } else if (action === 'close-detail') {
          clearSelection();
        } else if (action === 'undo-reparent') {
          evt.stopPropagation();
          _performUndoReparent();
        } else if (action === 'quick-create-child' || action === 'quick-create-sibling') {
          evt.stopPropagation();
          var qNode = actionEl.closest('.zt-node');
          if (qNode && qNode.dataset.synthetic !== 'true') {
            var qSeq = (qNode.dataset.seqId || '').trim();
            var qIri = qNode.dataset.nodeIri || '';
            var allSeqs = _collectAllSeqIds(null);
            var prefill = {};
            if (action === 'quick-create-child') {
              if (qSeq) prefill[ZK_SEQUENCE_ID] = nextChildSequenceId(qSeq, allSeqs);
              if (qIri) prefill[ZK_FOLLOWS_FROM] = qIri;
            } else {
              if (qSeq) prefill[ZK_SEQUENCE_ID] = nextSiblingSequenceId(qSeq, allSeqs);
              var pNode = _getParentNode(qNode);
              if (pNode && pNode.dataset.synthetic !== 'true' && pNode.dataset.nodeIri) {
                prefill[ZK_FOLLOWS_FROM] = pNode.dataset.nodeIri;
              }
            }
            var targetTypeIri = rootEl.dataset.typeIri || ZK_PERMANENT_NOTE;
            if (typeof SemPKM.showCreateFormForType === 'function') {
              SemPKM.showCreateFormForType(targetTypeIri, 'Permanent Note', prefill);
            }
          }
        } else if (action === 'zoom-selected') {
          var cur = _findNodeByIri(state.selectedIri);
          if (cur) {
            var c = cur.querySelector(':scope > .zt-card');
            if (c && typeof c.scrollIntoView === 'function') {
              c.scrollIntoView({ block: 'center', inline: 'center', behavior: 'smooth' });
            }
          }
        }
        return;
      }

      // 5. Card click -> select node
      var cardEl = target.closest('.zt-card');
      if (cardEl) {
        var node = cardEl.closest('.zt-node');
        if (node && node.dataset.synthetic !== 'true') {
          selectNode(node.dataset.nodeIri, { focus: true });
        }
      }
    });

    // ── Double-click on card opens object tab ──
    rootEl.addEventListener('dblclick', function (evt) {
      var cardEl = evt.target && evt.target.closest ? evt.target.closest('.zt-card') : null;
      if (!cardEl) return;
      var node = cardEl.closest('.zt-node');
      if (node && node.dataset.synthetic !== 'true') {
        openSelectedTab(node);
      }
    });

    // ── Section selector reload via htmx ──
    if (sectionSelect) {
      sectionSelect.addEventListener('change', function () {
        _reloadTreeView();
      });
    }

    // ── Drag-to-reparent (ZT-13, delegated, zero inline handlers) ──
    var dragState = { draggedIri: '', draggedNode: null };

    function _clearDragVisuals() {
      rootEl.querySelectorAll('.zt-card.is-dragging, .zt-card.is-drop-target, .zt-card.is-drop-invalid').forEach(function (c) {
        c.classList.remove('is-dragging', 'is-drop-target', 'is-drop-invalid');
      });
    }

    function _isValidDropTarget(draggedNode, targetNode) {
      if (!draggedNode || !targetNode) return false;
      if (draggedNode === targetNode) return false;
      if (targetNode.dataset.synthetic === 'true') return false;
      if (!(targetNode.dataset.seqId || '').trim()) return false;
      if (draggedNode.contains(targetNode)) return false;
      return true;
    }

    rootEl.addEventListener('dragstart', function (evt) {
      var target = evt.target;
      if (!target || typeof target.closest !== 'function') return;
      if (target.closest('.zt-quick-btn, [data-tree-toggle="true"]')) {
        evt.preventDefault();
        return;
      }
      var card = target.closest('.zt-card');
      if (!card) return;
      var node = card.closest('.zt-node');
      if (!node || node.dataset.synthetic === 'true') {
        evt.preventDefault();
        return;
      }
      evt.stopPropagation();
      dragState.draggedIri = node.dataset.nodeIri || '';
      dragState.draggedNode = node;
      if (evt.dataTransfer) {
        evt.dataTransfer.effectAllowed = 'move';
        try {
          evt.dataTransfer.setData('text/plain', dragState.draggedIri);
        } catch (_) {}
      }
      card.classList.add('is-dragging');
    });

    rootEl.addEventListener('dragover', function (evt) {
      var target = evt.target;
      if (!target || typeof target.closest !== 'function') return;
      var card = target.closest('.zt-card');
      rootEl.querySelectorAll('.zt-card.is-drop-target, .zt-card.is-drop-invalid').forEach(function (c) {
        if (c !== card) c.classList.remove('is-drop-target', 'is-drop-invalid');
      });
      if (!card) return;
      var targetNode = card.closest('.zt-node');
      var draggedNode = dragState.draggedNode;
      if (!draggedNode && evt.dataTransfer) {
        try {
          var dtIri = evt.dataTransfer.getData('text/plain');
          if (dtIri) draggedNode = _findNodeByIri(dtIri);
        } catch (_) {}
      }
      if (_isValidDropTarget(draggedNode, targetNode)) {
        evt.preventDefault();
        evt.stopPropagation();
        if (evt.dataTransfer) evt.dataTransfer.dropEffect = 'move';
        card.classList.add('is-drop-target');
        card.classList.remove('is-drop-invalid');
      } else if (draggedNode && targetNode && targetNode !== draggedNode) {
        evt.stopPropagation();
        card.classList.add('is-drop-invalid');
        card.classList.remove('is-drop-target');
      }
    });

    rootEl.addEventListener('dragleave', function (evt) {
      var target = evt.target;
      if (!target || typeof target.closest !== 'function') return;
      var card = target.closest('.zt-card');
      if (card) evt.stopPropagation();
      if (card && !card.contains(evt.relatedTarget)) {
        card.classList.remove('is-drop-target', 'is-drop-invalid');
      }
    });

    rootEl.addEventListener('drop', function (evt) {
      var target = evt.target;
      var card = target && target.closest ? target.closest('.zt-card') : null;
      var targetNode = card ? card.closest('.zt-node') : null;
      var draggedNode = dragState.draggedNode;
      if (!draggedNode && evt.dataTransfer) {
        try {
          var dtIri = evt.dataTransfer.getData('text/plain');
          if (dtIri) draggedNode = _findNodeByIri(dtIri);
        } catch (_) {}
      }
      _clearDragVisuals();
      dragState.draggedIri = '';
      dragState.draggedNode = null;

      if (!_isValidDropTarget(draggedNode, targetNode)) {
        return;
      }
      evt.preventDefault();
      evt.stopPropagation();

      var plan = _computeReparentBatch(draggedNode, targetNode);
      _executeCommandsBatch(plan.commands)
        .then(function () {
          undoStacks[treeKey].push({
            reverseCommands: plan.reverseCommands,
            label: (plan.oldRootSeq || 'note') + ' \u2192 ' + plan.newRootSeq,
            draggedIri: plan.draggedIri,
            targetIri: plan.targetIri,
          });
          _syncUndoButton();
          return _reloadTreeView({
            selectedIri: plan.draggedIri,
            extraExpandIris: [plan.targetIri, plan.draggedIri],
          });
        })
        .then(function () {
          if (typeof SemPKM.showToast === 'function') {
            SemPKM.showToast(
              'Moved ' + (plan.oldRootSeq || 'note') + ' \u2192 ' + plan.newRootSeq,
              {
                type: 'success',
                duration: 6000,
                undoLabel: 'Undo',
                undoAction: _performUndoReparent,
              }
            );
          }
        })
        .catch(function (err) {
          if (typeof SemPKM.showToast === 'function') {
            SemPKM.showToast(
              'Reparent failed: ' + (err && err.message ? err.message : 'error'),
              { type: 'error' }
            );
          }
        });
    });

    rootEl.addEventListener('dragend', function (evt) {
      if (evt && typeof evt.stopPropagation === 'function') evt.stopPropagation();
      _clearDragVisuals();
      dragState.draggedIri = '';
      dragState.draggedNode = null;
    });

    // ── WAI-ARIA Keyboard Navigation (ZT-11) ──
    rootEl.addEventListener('keydown', function (evt) {
      var activeEl = document.activeElement;
      if (activeEl) {
        var tag = activeEl.tagName;
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
      }

      var focusedNode = activeEl && activeEl.closest ? activeEl.closest('.zt-node') : null;
      if (!focusedNode && state.selectedIri) {
        focusedNode = _findNodeByIri(state.selectedIri);
      }

      if (evt.key === 'Escape') {
        if (state.selectedIri || state.trainMode) {
          evt.preventDefault();
          clearSelection();
        }
        return;
      }

      if (evt.key === 't' || evt.key === 'T') {
        if (state.selectedIri) {
          evt.preventDefault();
          toggleTrain();
        }
        return;
      }

      if (!focusedNode) return;

      if (evt.key === 'Enter') {
        evt.preventDefault();
        openSelectedTab(focusedNode);
        return;
      }

      if (evt.key === 'ArrowDown') {
        evt.preventDefault();
        var children = _getDirectChildren(focusedNode);
        if (children.length > 0) {
          _setNodeExpanded(focusedNode, true);
          selectNode(children[0].dataset.nodeIri, { focus: true });
        }
        return;
      }

      if (evt.key === 'ArrowUp') {
        evt.preventDefault();
        var parent = _getParentNode(focusedNode);
        if (parent) {
          if (parent.dataset.synthetic === 'true') {
            _setRovingFocus(parent);
          } else {
            selectNode(parent.dataset.nodeIri, { focus: true });
          }
        }
        return;
      }

      if (evt.key === 'ArrowRight') {
        evt.preventDefault();
        var siblingsR = _getSiblings(focusedNode);
        var idxR = siblingsR.indexOf(focusedNode);
        if (idxR !== -1 && idxR + 1 < siblingsR.length) {
          var nextSib = siblingsR[idxR + 1];
          if (nextSib.dataset.synthetic === 'true') {
            _setRovingFocus(nextSib);
          } else {
            selectNode(nextSib.dataset.nodeIri, { focus: true });
          }
        }
        return;
      }

      if (evt.key === 'ArrowLeft') {
        evt.preventDefault();
        var siblingsL = _getSiblings(focusedNode);
        var idxL = siblingsL.indexOf(focusedNode);
        if (idxL > 0) {
          var prevSib = siblingsL[idxL - 1];
          if (prevSib.dataset.synthetic === 'true') {
            _setRovingFocus(prevSib);
          } else {
            selectNode(prevSib.dataset.nodeIri, { focus: true });
          }
        }
        return;
      }
    });

    // ── Restore ?selected=<uri> on load (ZT-07) ──
    var initialSelected = rootEl.dataset.initialSelected || '';
    if (!initialSelected) {
      try {
        var curParams = new URLSearchParams(window.location.search);
        initialSelected = curParams.get('selected') || '';
      } catch (_) {}
    }
    if (initialSelected && _findNodeByIri(initialSelected)) {
      selectNode(initialSelected, { updateUrl: false });
    }
  }

  SemPKM.initTreeView = initTreeView;
})();
