/**
 * SemPKM Spatial Canvas — Semantic Lens, Style Rules, Auto-Legend,
 * Configurable Card Chips/Progress Bars, Predicate Edge Filters,
 * Frame Layouts & Subgraph Auto-Layout (NG-3 / Pillar C)
 *
 * Exposes window.SemPKMCanvasLens (and __SemPKMCanvasModules.lens / module.exports).
 */
(function (root) {
  'use strict';

  var GRID = 24;
  var DEFAULT_CARD_W = 260;
  var DEFAULT_CARD_H = 140;

  var SVG_X = '<svg class="spatial-icon spatial-icon-x" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"></line><line x1="6" y1="6" x2="18" y2="18"></line></svg>';

  var BUILTIN_LENSES = [
    {
      id: 'lens_by_status',
      name: 'By Status',
      description: 'Color cards by Status property (Done, In Progress, Blocked)',
      enabled: false,
      builtIn: true,
    },
    {
      id: 'lens_stale',
      name: 'Stale',
      description: 'Dim cards not modified in 30+ days or missing modified timestamp',
      enabled: false,
      builtIn: true,
    },
    {
      id: 'lens_validation',
      name: 'Validation Alerts',
      description: 'Highlight objects with active SHACL validation alerts',
      enabled: false,
      builtIn: true,
    },
  ];

  var BUILTIN_STYLE_RULES = [
    {
      id: 'rule_status_done',
      name: 'Status: Done',
      lensName: 'By Status',
      enabled: false,
      target: 'node',
      priority: 10,
      condition: { kind: 'property_test', propertyPath: 'status', op: 'eq', value: 'Done' },
      channels: { fill: 'rgba(16, 185, 129, 0.12)', border: '#10b981', badge: 'Done', icon: 'check-circle' },
    },
    {
      id: 'rule_status_in_progress',
      name: 'Status: In Progress',
      lensName: 'By Status',
      enabled: false,
      target: 'node',
      priority: 11,
      condition: { kind: 'property_test', propertyPath: 'status', op: 'contains', value: 'Progress' },
      channels: { fill: 'rgba(59, 130, 246, 0.12)', border: '#3b82f6', badge: 'In Progress', icon: 'loader' },
    },
    {
      id: 'rule_status_blocked',
      name: 'Status: Blocked',
      lensName: 'By Status',
      enabled: false,
      target: 'node',
      priority: 12,
      condition: { kind: 'property_test', propertyPath: 'status', op: 'contains', value: 'Blocked' },
      channels: { fill: 'rgba(239, 68, 68, 0.12)', border: '#ef4444', badge: 'Blocked', icon: 'alert-octagon' },
    },
    {
      id: 'rule_stale_30d',
      name: 'Stale (30+ days)',
      lensName: 'Stale',
      enabled: false,
      target: 'node',
      priority: 20,
      condition: { kind: 'property_test', propertyPath: 'http://purl.org/dc/terms/modified', op: 'lt', value: 'NOW-30D' },
      channels: { border: '#f59e0b', badge: 'Stale', opacity: 0.65, icon: 'clock' },
    },
    {
      id: 'rule_shacl_alert',
      name: 'SHACL Violation',
      lensName: 'Validation Alerts',
      enabled: false,
      target: 'node',
      priority: 30,
      condition: { kind: 'shacl_violation', severity: 'any' },
      channels: { fill: 'rgba(239, 68, 68, 0.10)', border: '#ef4444', badge: 'Alert', icon: 'alert-triangle' },
    },
  ];

  function snap(value) {
    return Math.round(Number(value || 0) / GRID) * GRID;
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function deepClone(obj) {
    try {
      return JSON.parse(JSON.stringify(obj));
    } catch (_) {
      return obj;
    }
  }

  function getApiFetch() {
    if (typeof root.apiFetch === 'function') return root.apiFetch;
    if (typeof fetch === 'function') return fetch;
    return function () { return Promise.reject(new Error('fetch unavailable')); };
  }

  function localName(iri) {
    if (!iri) return '';
    var s = String(iri);
    var hash = s.lastIndexOf('#');
    if (hash !== -1 && hash < s.length - 1) return s.slice(hash + 1);
    var slash = s.lastIndexOf('/');
    if (slash !== -1 && slash < s.length - 1) return s.slice(slash + 1);
    var colon = s.lastIndexOf(':');
    if (colon !== -1 && colon < s.length - 1) return s.slice(colon + 1);
    return s;
  }

  function dismissActivePopover() {
    if (root.__sempkmActiveCanvasPopover && typeof root.__sempkmActiveCanvasPopover.close === 'function') {
      root.__sempkmActiveCanvasPopover.close();
    }
  }

  function registerActivePopover(el, closeFn) {
    dismissActivePopover();
    root.__sempkmActiveCanvasPopover = { el: el, close: closeFn };
  }

  function positionPopoverNearAnchor(popover, anchorEl, widthPx) {
    var w = widthPx || 360;
    var rect = (anchorEl && typeof anchorEl.getBoundingClientRect === 'function')
      ? anchorEl.getBoundingClientRect()
      : { left: 200, right: 560, top: 72, bottom: 72, width: 80 };
    var vw = (typeof window !== 'undefined' && window.innerWidth) ? window.innerWidth : 1280;
    var vh = (typeof window !== 'undefined' && window.innerHeight) ? window.innerHeight : 720;
    var estH = 440;
    var isLeftRail = (rect.width > 0 && rect.width <= 52 && rect.left < 400 && rect.top > 50);
    var left = isLeftRail
      ? Math.min(vw - w - 12, Math.round((rect.right || 64) + 10))
      : Math.max(12, Math.min(vw - w - 12, Math.round(rect.left || 200)));
    var top = isLeftRail
      ? Math.max(12, Math.min(vh - estH - 16, Math.round((rect.top || 120) - 16)))
      : (rect.top > vh * 0.62
        ? Math.max(12, Math.round(rect.top - estH - 10))
        : Math.max(12, Math.min(vh - estH - 16, Math.round((rect.bottom || 72) + 6))));
    popover.style.position = 'fixed';
    popover.style.left = left + 'px';
    popover.style.top = top + 'px';
  }

  // ------------------------------------------------------------------
  // 1. Lenses & Style Rule State Helpers + Local/Server Evaluator
  // ------------------------------------------------------------------

  function getMergedLenses(state) {
    var existing = (state && Array.isArray(state.lenses)) ? state.lenses : [];
    var byName = Object.create(null);
    var out = [];
    for (var bi = 0; bi < BUILTIN_LENSES.length; bi++) {
      var b = deepClone(BUILTIN_LENSES[bi]);
      byName[b.name] = b;
      out.push(b);
    }
    for (var ei = 0; ei < existing.length; ei++) {
      var item = existing[ei];
      if (!item || !item.name) continue;
      if (byName[item.name]) {
        byName[item.name].enabled = !!item.enabled;
        if (item.description) byName[item.name].description = item.description;
      } else {
        var copy = deepClone(item);
        byName[item.name] = copy;
        out.push(copy);
      }
    }
    // Also discover any custom lensName referenced in state.styleRules
    var rules = (state && Array.isArray(state.styleRules)) ? state.styleRules : [];
    for (var ri = 0; ri < rules.length; ri++) {
      var r = rules[ri];
      if (r && r.lensName && !byName[r.lensName]) {
        var discovered = {
          id: 'lens_' + r.lensName.toLowerCase().replace(/[^a-z0-9]+/g, '_'),
          name: r.lensName,
          enabled: !!r.enabled,
          description: 'Custom lens',
          builtIn: false,
        };
        byName[r.lensName] = discovered;
        out.push(discovered);
      }
    }
    return out;
  }

  function getMergedRules(state) {
    var existing = (state && Array.isArray(state.styleRules)) ? state.styleRules : [];
    var byId = Object.create(null);
    var out = [];
    for (var bi = 0; bi < BUILTIN_STYLE_RULES.length; bi++) {
      var b = deepClone(BUILTIN_STYLE_RULES[bi]);
      byId[b.id] = b;
      out.push(b);
    }
    for (var ei = 0; ei < existing.length; ei++) {
      var item = existing[ei];
      if (!item || !item.id) continue;
      if (byId[item.id]) {
        Object.assign(byId[item.id], deepClone(item));
      } else {
        var copy = deepClone(item);
        byId[item.id] = copy;
        out.push(copy);
      }
    }
    return out;
  }

  function materializeLensState(state) {
    if (!state) return;
    state.lenses = getMergedLenses(state);
    state.styleRules = getMergedRules(state);
  }

  function isRuleActive(rule, lensMap) {
    if (!rule) return false;
    if (rule.lensName && lensMap[rule.lensName] !== undefined) {
      return !!lensMap[rule.lensName];
    }
    return rule.enabled !== false;
  }

  function toggleLens(state, lensName, enabled, ctx) {
    if (!state || !lensName) return false;
    materializeLensState(state);
    var targetEnabled = typeof enabled === 'boolean' ? enabled : null;
    var nextVal = false;
    for (var i = 0; i < state.lenses.length; i++) {
      if (state.lenses[i].name === lensName || state.lenses[i].id === lensName) {
        nextVal = targetEnabled !== null ? targetEnabled : !state.lenses[i].enabled;
        state.lenses[i].enabled = nextVal;
        lensName = state.lenses[i].name;
        break;
      }
    }
    for (var ri = 0; ri < state.styleRules.length; ri++) {
      if (state.styleRules[ri].lensName === lensName) {
        state.styleRules[ri].enabled = nextVal;
      }
    }
    if (nextVal && (!state.legend || state.legend.visible !== false)) {
      state.legend = Object.assign({}, state.legend || {}, { visible: true });
    }
    evaluateRulesLocal(state);
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation((nextVal ? 'Enabled' : 'Disabled') + ' lens: ' + lensName);
    }
    evaluateRules(state, ctx);
    return nextVal;
  }

  function parseRelativeOrDate(raw) {
    if (raw == null || typeof raw === 'boolean') return { num: null, ts: null };
    if (typeof raw === 'number' && isFinite(raw)) return { num: raw, ts: null };
    var s = String(raw).trim();
    if (!s) return { num: null, ts: null };
    var relMatch = /^NOW\s*-\s*(\d+)\s*([DHM])$/i.exec(s);
    if (relMatch) {
      var amt = parseInt(relMatch[1], 10);
      var unit = relMatch[2].toUpperCase();
      var ms = unit === 'D' ? amt * 86400000 : (unit === 'H' ? amt * 3600000 : amt * 60000);
      return { num: null, ts: Date.now() - ms };
    }
    var n = Number(s);
    if (!isNaN(n) && s !== '') return { num: n, ts: null };
    var parsedTs = Date.parse(s);
    if (!isNaN(parsedTs)) return { num: null, ts: parsedTs };
    return { num: null, ts: null };
  }

  function compareValues(candidates, op, targetVal) {
    var normOp = String(op || 'eq').toLowerCase();
    var nonEmpty = [];
    for (var i = 0; i < candidates.length; i++) {
      if (candidates[i] != null && String(candidates[i]).trim() !== '') {
        nonEmpty.push(String(candidates[i]));
      }
    }
    if (normOp === 'missing') return nonEmpty.length === 0;
    if (nonEmpty.length === 0) return normOp === 'neq';

    var targetStr = targetVal == null ? '' : String(targetVal).trim();
    var targetLower = targetStr.toLowerCase();
    if (normOp === 'eq') {
      return nonEmpty.some(function (v) { return v.trim().toLowerCase() === targetLower; });
    }
    if (normOp === 'neq') {
      return nonEmpty.every(function (v) { return v.trim().toLowerCase() !== targetLower; });
    }
    if (normOp === 'contains') {
      return nonEmpty.some(function (v) { return v.toLowerCase().indexOf(targetLower) !== -1; });
    }
    if (normOp === 'gt' || normOp === 'lt' || normOp === 'gte' || normOp === 'lte') {
      var tgt = parseRelativeOrDate(targetVal);
      for (var ci = 0; ci < nonEmpty.length; ci++) {
        var val = parseRelativeOrDate(nonEmpty[ci]);
        if (tgt.num !== null && val.num !== null) {
          if (
            (normOp === 'gt' && val.num > tgt.num)
            || (normOp === 'lt' && val.num < tgt.num)
            || (normOp === 'gte' && val.num >= tgt.num)
            || (normOp === 'lte' && val.num <= tgt.num)
          ) return true;
        } else if (tgt.ts !== null && val.ts !== null) {
          if (
            (normOp === 'gt' && val.ts > tgt.ts)
            || (normOp === 'lt' && val.ts < tgt.ts)
            || (normOp === 'gte' && val.ts >= tgt.ts)
            || (normOp === 'lte' && val.ts <= tgt.ts)
          ) return true;
        } else {
          var vs = nonEmpty[ci].trim();
          if (
            (normOp === 'gt' && vs > targetStr)
            || (normOp === 'lt' && vs < targetStr)
            || (normOp === 'gte' && vs >= targetStr)
            || (normOp === 'lte' && vs <= targetStr)
          ) return true;
        }
      }
      return false;
    }
    return false;
  }

  function collectNodePropertyValues(state, node, propPath) {
    var vals = [];
    var targetLocal = localName(propPath).toLowerCase();
    var rawLower = String(propPath || '').trim().toLowerCase();

    var chips = Array.isArray(node.shaclChips) ? node.shaclChips : [];
    for (var ci = 0; ci < chips.length; ci++) {
      var c = chips[ci];
      if (!c) continue;
      var cp = String(c.path || '').trim().toLowerCase();
      var cl = String(c.label || '').trim().toLowerCase();
      if ((cp && (cp === rawLower || localName(cp).toLowerCase() === targetLocal))
        || (cl && (cl === targetLocal || cl === rawLower))) {
        if (c.value != null) vals.push(String(c.value));
      }
    }

    var iri = node.uri || node.id;
    var cachedProps = (state._nodePropertiesByIri && iri && state._nodePropertiesByIri[iri])
      || (state.propertyCache && state.propertyCache[node.id] && state.propertyCache[node.id].properties)
      || [];
    for (var pi = 0; pi < cachedProps.length; pi++) {
      var p = cachedProps[pi];
      if (!p) continue;
      var pp = String(p.path || '').trim().toLowerCase();
      var pl = String(p.name || p.label || '').trim().toLowerCase();
      if ((pp && (pp === rawLower || localName(pp).toLowerCase() === targetLocal))
        || (pl && (pl === targetLocal || pl === rawLower))) {
        if (p.value != null) vals.push(String(p.value));
        else if (Array.isArray(p.values)) {
          for (var vi = 0; vi < p.values.length; vi++) {
            var pv = p.values[vi];
            vals.push(typeof pv === 'object' && pv !== null ? String(pv.ref_label || pv.value || '') : String(pv));
          }
        }
      }
    }

    if (node.properties && typeof node.properties === 'object') {
      var pKeys = Object.keys(node.properties);
      for (var pki = 0; pki < pKeys.length; pki++) {
        var pk = pKeys[pki];
        if (pk.toLowerCase() === rawLower || localName(pk).toLowerCase() === targetLocal) {
          var v = node.properties[pk];
          if (Array.isArray(v)) {
            for (var avi = 0; avi < v.length; avi++) vals.push(String(v[avi]));
          } else if (v != null) {
            vals.push(String(v));
          }
        }
      }
    }

    if (targetLocal === 'title' || targetLocal === 'label') {
      if (node.title) vals.push(String(node.title));
    } else if (targetLocal === 'markdown' || targetLocal === 'body' || targetLocal === 'description') {
      if (node.markdown) vals.push(String(node.markdown));
    } else if (targetLocal === 'color' && node.color) {
      vals.push(String(node.color));
    } else if (targetLocal === 'shape' && node.shape) {
      vals.push(String(node.shape));
    }
    return vals;
  }

  function isNodeInFrame(state, node, frame) {
    if (!node || !frame) return false;
    var el = (state && state.nodeElements && state.nodeElements.get(node.id)) || null;
    var nw = node.width !== undefined ? Number(node.width) : (el && el.offsetWidth ? el.offsetWidth : DEFAULT_CARD_W);
    var nh = node.height !== undefined ? Number(node.height) : (el && el.offsetHeight ? el.offsetHeight : DEFAULT_CARD_H);
    var cx = Number(node.x || 0) + nw / 2;
    var cy = Number(node.y || 0) + nh / 2;
    var fx = Number(frame.x || 0);
    var fy = Number(frame.y || 0);
    var fw = Number(frame.width || 420);
    var fh = (frame.collapsed && typeof frame.expandedHeight === 'number')
      ? Number(frame.expandedHeight)
      : Number(frame.height || 300);
    return cx >= fx && cx <= fx + fw && cy >= fy && cy <= fy + fh;
  }

  function evaluateRulesLocal(state) {
    if (!state) return { nodeStyles: {}, edgeStyles: {}, ruleResults: [], legend: [] };
    var lenses = getMergedLenses(state);
    var lensMap = Object.create(null);
    for (var li = 0; li < lenses.length; li++) {
      lensMap[lenses[li].name] = !!lenses[li].enabled;
    }

    var rules = getMergedRules(state).slice().sort(function (a, b) {
      return Number(a.priority || 0) - Number(b.priority || 0);
    });
    var nodes = Array.isArray(state.nodes) ? state.nodes : [];
    var edges = Array.isArray(state.edges) ? state.edges : [];
    var frames = Array.isArray(state.frames) ? state.frames : [];
    var hidden = state.hiddenEdges;

    var degIn = Object.create(null);
    var degOut = Object.create(null);
    for (var ni = 0; ni < nodes.length; ni++) {
      degIn[nodes[ni].id] = 0;
      degOut[nodes[ni].id] = 0;
    }
    for (var ei = 0; ei < edges.length; ei++) {
      var e = edges[ei];
      if (!e || (hidden && typeof hidden.has === 'function' && hidden.has(e.id))) continue;
      if (degOut[e.source] !== undefined) degOut[e.source] += 1;
      if (degIn[e.target] !== undefined) degIn[e.target] += 1;
    }

    var nodeStyles = {};
    var edgeStyles = {};
    var ruleResults = [];
    var legend = [];

    for (var ri = 0; ri < rules.length; ri++) {
      var rule = rules[ri];
      var active = isRuleActive(rule, lensMap);
      if (!active) {
        ruleResults.push({
          ruleId: rule.id,
          name: rule.name,
          lensName: rule.lensName || null,
          enabled: false,
          matchCount: 0,
          matchedNodeIds: [],
          matchedEdgeIds: [],
        });
        continue;
      }

      var cond = rule.condition || {};
      var kind = String(cond.kind || '');
      var channels = rule.channels || {};
      var target = rule.target || 'node';
      var matchedNodes = [];
      var matchedEdges = [];

      if (target === 'node' || target === 'both') {
        for (var i = 0; i < nodes.length; i++) {
          var node = nodes[i];
          if (!node) continue;
          var matched = false;
          if (kind === 'type') {
            var wanted = String(cond.typeIri || cond.type || '').trim();
            if (wanted) {
              var wl = localName(wanted).toLowerCase();
              matched = (node.typeIri === wanted)
                || (node.type === wanted)
                || (node.typeIri && localName(node.typeIri).toLowerCase() === wl)
                || (node.typeLabel && String(node.typeLabel).trim().toLowerCase() === wl);
            }
          } else if (kind === 'property_test') {
            var propVals = collectNodePropertyValues(state, node, cond.propertyPath || cond.property || '');
            matched = compareValues(propVals, cond.op || 'eq', cond.value);
          } else if (kind === 'degree') {
            var dir = cond.direction || 'any';
            var deg = dir === 'in' ? (degIn[node.id] || 0) : (dir === 'out' ? (degOut[node.id] || 0) : (degIn[node.id] || 0) + (degOut[node.id] || 0));
            var thresh = Number(cond.threshold !== undefined ? cond.threshold : 1);
            var dop = String(cond.op || 'gte').toLowerCase();
            matched = dop === 'gt' ? deg > thresh
              : (dop === 'lt' ? deg < thresh
                : (dop === 'eq' ? deg === thresh
                  : (dop === 'lte' ? deg <= thresh : deg >= thresh)));
          } else if (kind === 'frame_membership') {
            for (var fi = 0; fi < frames.length; fi++) {
              var fr = frames[fi];
              if (cond.frameId && fr.id !== cond.frameId) continue;
              if (cond.frameTitle && String(fr.title || '').toLowerCase() !== String(cond.frameTitle).toLowerCase()) continue;
              if (isNodeInFrame(state, node, fr)) { matched = true; break; }
            }
          } else if (kind === 'shacl_violation') {
            if (Array.isArray(node.shaclViolations) && node.shaclViolations.length > 0) {
              matched = true;
            }
          }

          if (matched) {
            matchedNodes.push(node.id);
            var ns = nodeStyles[node.id] || { badges: [], matchedRuleIds: [] };
            ns.matchedRuleIds.push(rule.id);
            if (channels.fill) ns.fill = channels.fill;
            if (channels.border) ns.border = channels.border;
            if (channels.icon) ns.icon = channels.icon;
            if (channels.shape) ns.shape = channels.shape;
            if (channels.opacity !== undefined && channels.opacity !== null) ns.opacity = channels.opacity;
            if (channels.badge) {
              ns.badge = channels.badge;
              if (ns.badges.indexOf(channels.badge) === -1) ns.badges.push(channels.badge);
            }
            nodeStyles[node.id] = ns;
          }
        }
      }

      if (target === 'edge' || target === 'both') {
        for (var j = 0; j < edges.length; j++) {
          var edge = edges[j];
          if (!edge) continue;
          var eMatched = false;
          if (kind === 'property_test') {
            var ep = String(cond.propertyPath || '').toLowerCase();
            var eVals = [];
            if (ep === 'predicate' && edge.predicate) eVals.push(edge.predicate);
            if (ep === 'label' && edge.label) eVals.push(edge.label);
            if ((ep === 'edgekind' || ep === 'kind') && edge.edgeKind) eVals.push(edge.edgeKind);
            eMatched = compareValues(eVals, cond.op || 'eq', cond.value);
          } else if (kind === 'type') {
            var et = String(cond.typeIri || '').toLowerCase();
            eMatched = et === String(edge.edgeKind || '').toLowerCase() || et === String(edge.predicate || '').toLowerCase();
          }
          if (eMatched) {
            matchedEdges.push(edge.id);
            var es = edgeStyles[edge.id] || { matchedRuleIds: [] };
            es.matchedRuleIds.push(rule.id);
            if (channels.edgeStyle) es.edgeStyle = channels.edgeStyle;
            if (channels.border || channels.fill) es.color = channels.border || channels.fill;
            if (channels.opacity !== undefined && channels.opacity !== null) es.opacity = channels.opacity;
            edgeStyles[edge.id] = es;
          }
        }
      }

      var count = matchedNodes.length + matchedEdges.length;
      ruleResults.push({
        ruleId: rule.id,
        name: rule.name,
        lensName: rule.lensName || null,
        enabled: true,
        matchCount: count,
        matchedNodeIds: matchedNodes,
        matchedEdgeIds: matchedEdges,
      });
      legend.push({
        ruleId: rule.id,
        name: rule.name,
        lensName: rule.lensName || null,
        channels: channels,
        matchCount: count,
      });
    }

    state._lensNodeStyles = nodeStyles;
    state._lensEdgeStyles = edgeStyles;
    state._lensRuleResults = ruleResults;
    state._lensLegendEntries = legend;
    if (legend.length > 0 || (state.legend && Array.isArray(state.legend.entries))) {
      state.legend = Object.assign({ visible: true }, state.legend || {}, { entries: legend });
    }
    return { nodeStyles: nodeStyles, edgeStyles: edgeStyles, ruleResults: ruleResults, legend: legend };
  }

  function evaluateRules(state, ctx) {
    if (!state) return Promise.resolve({ nodeStyles: {}, edgeStyles: {}, ruleResults: [], legend: [] });
    var localRes = evaluateRulesLocal(state);
    renderLegendOverlay(state, ctx);
    syncLensToolbarStates(state);
    if (ctx && typeof ctx.render === 'function') {
      ctx.render();
    }

    var lenses = getMergedLenses(state);
    var activeLensNames = lenses.filter(function (l) { return !!l.enabled; }).map(function (l) { return l.name; });
    var rules = getMergedRules(state);
    var anyActive = activeLensNames.length > 0 || rules.some(function (r) { return isRuleActive(r, {}); });
    if (!anyActive) {
      return Promise.resolve(localRes);
    }

    var stateMod = (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.state) || null;
    var doc = (stateMod && typeof stateMod.getDocument === 'function') ? stateMod.getDocument(state) : {
      nodes: state.nodes || [],
      edges: state.edges || [],
      frames: state.frames || [],
      hiddenEdges: state.hiddenEdges ? Array.from(state.hiddenEdges) : [],
    };
    var canvasId = encodeURIComponent(state.canvasId || 'default');
    var payload = {
      document: doc,
      styleRules: rules,
      activeLensNames: activeLensNames,
    };

    return getApiFetch()('/api/canvas/' + canvasId + '/evaluate-rules', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      silent: true,
    })
      .then(function (r) { return (r && r.ok && r.json) ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (data) {
        if (!data || !state.mounted) return localRes;
        state._lensNodeStyles = data.nodeStyles || localRes.nodeStyles;
        state._lensEdgeStyles = data.edgeStyles || localRes.edgeStyles;
        state._lensRuleResults = Array.isArray(data.ruleResults) ? data.ruleResults : localRes.ruleResults;
        state._lensLegendEntries = Array.isArray(data.legend) ? data.legend : localRes.legend;
        if (state._lensLegendEntries.length > 0 || (state.legend && state.legend.entries)) {
          state.legend = Object.assign({ visible: true }, state.legend || {}, { entries: state._lensLegendEntries });
        }
        renderLegendOverlay(state, ctx);
        syncLensToolbarStates(state);
        if (ctx && typeof ctx.render === 'function') {
          ctx.render();
        }
        return data;
      });
  }

  // ------------------------------------------------------------------
  // 2. Auto-Generated Legend Overlay
  // ------------------------------------------------------------------

  function renderLegendOverlay(state, ctx) {
    if (!state || !state.viewport || typeof document === 'undefined') return null;
    var existing = state.viewport.querySelector('.spatial-lens-legend');
    var entries = Array.isArray(state._lensLegendEntries) && state._lensLegendEntries.length > 0
      ? state._lensLegendEntries
      : ((state.legend && Array.isArray(state.legend.entries)) ? state.legend.entries : []);

    var shouldShow = entries.length > 0 && (!state.legend || state.legend.visible !== false);
    if (!shouldShow) {
      if (existing && existing.parentNode) existing.parentNode.removeChild(existing);
      return null;
    }

    var el = existing;
    if (!el) {
      el = document.createElement('aside');
      el.className = 'spatial-lens-legend';
      el.setAttribute('aria-label', 'Canvas style rule legend');
      el.setAttribute('data-role', 'canvas-legend');
      state.viewport.appendChild(el);
      el.addEventListener('pointerdown', function (e) { e.stopPropagation(); });
      el.addEventListener('click', function (e) {
        var hideBtn = e.target && e.target.closest ? e.target.closest('[data-action="hide-legend"]') : null;
        if (hideBtn) {
          e.stopPropagation();
          state.legend = Object.assign({}, state.legend || {}, { visible: false });
          renderLegendOverlay(state, ctx);
          if (ctx && typeof ctx.commitMutation === 'function') {
            ctx.commitMutation('Hid canvas legend');
          }
        }
      });
    }

    var visibleEntries = entries.filter(function (item) {
      return Number(item && item.matchCount || 0) > 0;
    });
    var renderEntries = visibleEntries.length > 0 ? visibleEntries : entries;

    var rowsHtml = renderEntries.map(function (item) {
      var ch = item.channels || {};
      var swatchBg = ch.fill || ch.border || 'var(--color-accent-subtle)';
      var swatchBorder = ch.border || ch.fill || 'var(--color-accent)';
      var cleanName = String(item.name || item.ruleId || '').trim();
      return '<div class="spatial-legend-row" data-rule-id="' + escapeHtml(item.ruleId) + '">'
        + '<span class="spatial-legend-swatch" style="background:' + escapeHtml(swatchBg) + ';border-color:' + escapeHtml(swatchBorder) + '"></span>'
        + '<span class="spatial-legend-name">' + escapeHtml(cleanName) + '</span>'
        + '<span class="spatial-legend-count">' + Number(item.matchCount || 0) + '</span>'
        + '</div>';
    }).join('');

    el.innerHTML = [
      '<div class="spatial-legend-header">',
        '<span class="spatial-legend-title">Legend</span>',
        '<button type="button" class="spatial-legend-close" data-action="hide-legend" title="Hide legend" aria-label="Hide legend">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-legend-rows">', rowsHtml, '</div>',
    ].join('');
    return el;
  }

  // ------------------------------------------------------------------
  // 3. Configurable Card Chips & Numeric Progress Bar Chips
  // ------------------------------------------------------------------

  function computeProgressChipPercent(chip, state) {
    if (!chip) return null;
    var raw = chip.value;
    if (raw == null || raw === '') return null;
    var str = String(raw).trim().replace(/%$/, '');
    var num = Number(str);
    if (isNaN(num) || !isFinite(num)) return null;

    var keyText = ((chip.label || '') + ' ' + (chip.path || '')).toLowerCase();
    var explicitProgress = false;
    if (state && state.cardFields && Array.isArray(state.cardFields.progressProperties)) {
      for (var pi = 0; pi < state.cardFields.progressProperties.length; pi++) {
        var fp = String(state.cardFields.progressProperties[pi] || '').toLowerCase();
        if (fp && (fp === String(chip.path || '').toLowerCase() || localName(fp) === localName(keyText))) {
          explicitProgress = true;
          break;
        }
      }
    }
    var nameLooksProgress = /(progress|complet|percent|pct|ratio|done|score)/i.test(keyText);
    var hasPercentSign = typeof chip.value === 'string' && chip.value.trim().slice(-1) === '%';

    if (num >= 0 && num <= 1 && String(raw).indexOf('.') !== -1) {
      return Math.round(num * 100);
    }
    if (num >= 0 && num <= 100 && (explicitProgress || nameLooksProgress || hasPercentSign)) {
      return Math.round(num);
    }
    return null;
  }

  function getRenderableCardChips(state, node) {
    if (!node || node.storage === 'ephemeral') return [];
    var baseChips = Array.isArray(node.shaclChips) ? node.shaclChips : [];
    var iri = node.uri || node.id;
    var fetchedProps = (state && state._nodePropertiesByIri && iri && state._nodePropertiesByIri[iri]) || null;

    var pool = [];
    var seenKey = Object.create(null);
    for (var i = 0; i < baseChips.length; i++) {
      var c = baseChips[i];
      if (!c) continue;
      var k = String(c.path || c.label || '').toLowerCase();
      if (k) seenKey[k] = true;
      pool.push(c);
    }
    if (Array.isArray(fetchedProps)) {
      for (var fi = 0; fi < fetchedProps.length; fi++) {
        var fp = fetchedProps[fi];
        if (!fp) continue;
        var fk = String(fp.path || fp.label || '').toLowerCase();
        if (fk && seenKey[fk]) continue;
        if (fk) seenKey[fk] = true;
        pool.push({
          label: fp.label || localName(fp.path),
          value: fp.value,
          path: fp.path,
          datatype: fp.datatype,
        });
      }
    }

    var selectedFields = null;
    if (Array.isArray(node.chipFields) && node.chipFields.length > 0) {
      selectedFields = node.chipFields;
    } else if (state && state.cardFields) {
      if (state.cardFields.perCard && Array.isArray(state.cardFields.perCard[node.id]) && state.cardFields.perCard[node.id].length > 0) {
        selectedFields = state.cardFields.perCard[node.id];
      } else if (node.typeIri && state.cardFields.perType && Array.isArray(state.cardFields.perType[node.typeIri]) && state.cardFields.perType[node.typeIri].length > 0) {
        selectedFields = state.cardFields.perType[node.typeIri];
      }
    }

    if (!selectedFields) {
      return pool.slice(0, 4);
    }

    var ordered = [];
    for (var si = 0; si < selectedFields.length; si++) {
      var target = String(selectedFields[si] || '').trim().toLowerCase();
      var targetLocal = localName(target);
      for (var pi = 0; pi < pool.length; pi++) {
        var cand = pool[pi];
        var cp = String(cand.path || '').trim().toLowerCase();
        var cl = String(cand.label || '').trim().toLowerCase();
        if (cp === target || cl === target || (cp && localName(cp) === targetLocal) || cl === targetLocal) {
          ordered.push(cand);
          break;
        }
      }
    }
    return ordered;
  }

  function hydrateCanvasNodeProperties(state, ctx) {
    if (!state) return Promise.resolve(null);
    var iris = [];
    var seen = Object.create(null);
    var nodes = Array.isArray(state.nodes) ? state.nodes : [];
    for (var i = 0; i < nodes.length; i++) {
      var n = nodes[i];
      if (!n || n.storage === 'ephemeral' || n.nodeType === 'embed') continue;
      var iri = n.uri || n.id;
      if (!iri || seen[iri]) continue;
      if (/^(https?:\/\/|urn:)/i.test(iri)) {
        seen[iri] = true;
        iris.push(iri);
      }
    }
    if (iris.length === 0) return Promise.resolve(null);

    return getApiFetch()('/api/canvas/nodes-properties', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ iris: iris.slice(0, 200) }),
      silent: true,
    })
      .then(function (r) { return (r && r.ok && r.json) ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (data) {
        if (!data || !state.mounted) return null;
        if (data.propertiesByIri && typeof data.propertiesByIri === 'object') {
          state._nodePropertiesByIri = Object.assign({}, state._nodePropertiesByIri || {}, data.propertiesByIri);
        }
        if (data.availablePropertiesByType && typeof data.availablePropertiesByType === 'object') {
          state._availablePropertiesByType = Object.assign({}, state._availablePropertiesByType || {}, data.availablePropertiesByType);
        }
        if (ctx && typeof ctx.render === 'function') ctx.render();
        return data;
      });
  }

  // ------------------------------------------------------------------
  // 4. Non-Destructive Predicate Edge Filters
  // ------------------------------------------------------------------

  function getEdgeFilterState(state) {
    var ef = (state && state.edgeFilter && typeof state.edgeFilter === 'object') ? state.edgeFilter : {};
    return {
      hiddenPredicates: Array.isArray(ef.hiddenPredicates) ? ef.hiddenPredicates.slice() : [],
      showAsserted: ef.showAsserted !== false,
      showInferred: ef.showInferred !== false,
      showInverse: ef.showInverse !== false,
      showAnnotation: ef.showAnnotation !== false,
      showMirrored: ef.showMirrored !== false,
    };
  }

  function isEdgeFilteredOut(state, edge) {
    if (!state || !state.edgeFilter || !edge) return false;
    var ef = getEdgeFilterState(state);

    var isInferred = !!(edge.inferred || edge.edgeKind === 'rdf-inferred');
    var isInverse = !!(edge.inverse || edge.direction === 'in' || edge.edgeKind === 'rdf-inverse');
    var isAnnotation = edge.edgeKind === 'annotation';
    var isMirrored = !!edge.mirrored;
    var isAsserted = !isInferred && !isInverse && !isAnnotation && !isMirrored
      && edge.edgeKind !== 'context-wire' && edge.edgeKind !== 'synthesized'
      && edge.edgeKind !== 'mindmap-branch' && edge.edgeKind !== 'ephemeral-link'
      && !edge.wikilink;

    if (isInferred && !ef.showInferred) return true;
    if (isInverse && !ef.showInverse) return true;
    if (isAnnotation && !ef.showAnnotation) return true;
    if (isMirrored && !ef.showMirrored) return true;
    if (isAsserted && !ef.showAsserted) return true;

    if (edge.predicate && ef.hiddenPredicates.length > 0) {
      if (ef.hiddenPredicates.indexOf(edge.predicate) !== -1) return true;
    }
    return false;
  }

  function setEdgeFilter(state, patch, ctx) {
    if (!state) return;
    var next = getEdgeFilterState(state);
    Object.assign(next, patch || {});
    state.edgeFilter = next;
    syncLensToolbarStates(state);
    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Updated edge filters');
    } else if (ctx && typeof ctx.render === 'function') {
      ctx.render();
    }
  }

  function togglePredicateFilter(state, predicateIri, visible, ctx) {
    var ef = getEdgeFilterState(state);
    var idx = ef.hiddenPredicates.indexOf(predicateIri);
    if (visible === false || (visible === undefined && idx === -1)) {
      if (idx === -1) ef.hiddenPredicates.push(predicateIri);
    } else if (idx !== -1) {
      ef.hiddenPredicates.splice(idx, 1);
    }
    setEdgeFilter(state, ef, ctx);
  }

  function collectCanvasPredicates(state) {
    var map = Object.create(null);
    var edges = (state && Array.isArray(state.edges)) ? state.edges : [];
    for (var i = 0; i < edges.length; i++) {
      var e = edges[i];
      if (!e || !e.predicate) continue;
      if (!map[e.predicate]) {
        map[e.predicate] = {
          predicate: e.predicate,
          label: e.label || localName(e.predicate),
          count: 0,
        };
      }
      map[e.predicate].count += 1;
    }
    return Object.keys(map).map(function (k) { return map[k]; }).sort(function (a, b) {
      return a.label.localeCompare(b.label);
    });
  }

  // ------------------------------------------------------------------
  // 5. Frame Layouts (free, grid, kanban, table, timeline)
  // ------------------------------------------------------------------

  function getFrameNodes(state, frame) {
    var framesMod = (root && root.SemPKMCanvasFrames)
      || (root && root.__SemPKMCanvasModules && root.__SemPKMCanvasModules.frames)
      || null;
    if (framesMod && typeof framesMod.getEnclosedNodes === 'function') {
      return framesMod.getEnclosedNodes(state, frame);
    }
    var out = [];
    var nodes = (state && Array.isArray(state.nodes)) ? state.nodes : [];
    for (var i = 0; i < nodes.length; i++) {
      if (isNodeInFrame(state, nodes[i], frame)) out.push(nodes[i]);
    }
    return out;
  }

  function getPropertyStringForLayout(state, node, propPath) {
    if (!node) return '';
    if (propPath) {
      var vals = collectNodePropertyValues(state, node, propPath);
      if (vals.length > 0) return String(vals[0]);
    }
    // Fallback: look for status-like chip or modified date chip
    var chips = Array.isArray(node.shaclChips) ? node.shaclChips : [];
    for (var i = 0; i < chips.length; i++) {
      if (chips[i] && chips[i].value) return String(chips[i].value);
    }
    return '';
  }

  function applyFrameLayout(state, frame, layoutName, opts, ctx) {
    if (!state || !frame) return { layout: 'free', movedCount: 0 };
    var layout = String(layoutName || 'free').toLowerCase();
    var o = opts || {};
    frame.layout = layout;
    if (o.groupByProperty !== undefined || o.dateProperty !== undefined) {
      frame.layoutConfig = Object.assign({}, frame.layoutConfig || {}, {
        groupByProperty: o.groupByProperty !== undefined ? o.groupByProperty : (frame.layoutConfig && frame.layoutConfig.groupByProperty),
        dateProperty: o.dateProperty !== undefined ? o.dateProperty : (frame.layoutConfig && frame.layoutConfig.dateProperty),
      });
    }

    var enclosed = getFrameNodes(state, frame);
    var fx = Number(frame.x || 0);
    var fy = Number(frame.y || 0);
    var headerPad = 84;
    var sidePad = 24;
    var movedCount = 0;

    if (layout === 'free') {
      delete frame._layoutMeta;
      if (ctx && typeof ctx.commitMutation === 'function') {
        ctx.commitMutation('Set frame layout: Free');
      }
      return { layout: 'free', movedCount: 0 };
    }

    if (layout === 'grid') {
      delete frame._layoutMeta;
      var cols = Math.max(2, Math.min(4, Math.ceil(Math.sqrt(Math.max(1, enclosed.length)))));
      var colW = 288;
      var rowH = 168;
      for (var gi = 0; gi < enclosed.length; gi++) {
        var gn = enclosed[gi];
        var col = gi % cols;
        var row = Math.floor(gi / cols);
        gn.x = snap(fx + sidePad + col * colW);
        gn.y = snap(fy + headerPad + row * rowH);
        delete gn.parkedInFrameId;
        movedCount++;
      }
      var rowsCount = Math.max(1, Math.ceil(enclosed.length / cols));
      frame.width = Math.max(Number(frame.width || 580), snap(sidePad * 2 + cols * colW - 24));
      frame.height = Math.max(Number(frame.height || 384), snap(headerPad + rowsCount * rowH + 24));
    } else if (layout === 'kanban') {
      var groupProp = (frame.layoutConfig && frame.layoutConfig.groupByProperty) || 'status';
      var buckets = Object.create(null);
      var bucketOrder = [];
      for (var ki = 0; ki < enclosed.length; ki++) {
        var kn = enclosed[ki];
        var val = getPropertyStringForLayout(state, kn, groupProp) || 'Unassigned';
        if (!buckets[val]) {
          buckets[val] = [];
          bucketOrder.push(val);
        }
        buckets[val].push(kn);
      }
      if (bucketOrder.length === 0) bucketOrder.push('Unassigned');

      var kanbanColW = 288;
      var kanbanRowH = 168;
      var maxRows = 1;
      var columnsMeta = [];
      for (var bi = 0; bi < bucketOrder.length; bi++) {
        var bKey = bucketOrder[bi];
        var items = buckets[bKey];
        if (items.length > maxRows) maxRows = items.length;
        var colX = snap(fx + sidePad + bi * kanbanColW);
        columnsMeta.push({ label: bKey, x: colX - fx, width: kanbanColW - 12, count: items.length });
        for (var ii = 0; ii < items.length; ii++) {
          items[ii].x = colX;
          items[ii].y = snap(fy + headerPad + 36 + ii * kanbanRowH);
          delete items[ii].parkedInFrameId;
          movedCount++;
        }
      }
      frame._layoutMeta = { kind: 'kanban', columns: columnsMeta };
      frame.width = Math.max(Number(frame.width || 580), snap(sidePad * 2 + bucketOrder.length * kanbanColW));
      frame.height = Math.max(Number(frame.height || 384), snap(headerPad + 36 + maxRows * kanbanRowH + 24));
    } else if (layout === 'table') {
      var sortedTable = enclosed.slice().sort(function (a, b) {
        return String(a.title || '').localeCompare(String(b.title || ''));
      });
      var rowStep = 120;
      for (var ti = 0; ti < sortedTable.length; ti++) {
        var tn = sortedTable[ti];
        tn.x = snap(fx + sidePad);
        tn.y = snap(fy + headerPad + 32 + ti * rowStep);
        tn.width = Math.max(480, snap(Number(frame.width || 580) - sidePad * 2));
        delete tn.parkedInFrameId;
        movedCount++;
      }
      frame._layoutMeta = { kind: 'table', rowCount: sortedTable.length };
      frame.width = Math.max(Number(frame.width || 580), 552);
      frame.height = Math.max(Number(frame.height || 384), snap(headerPad + 32 + Math.max(1, sortedTable.length) * rowStep + 24));
    } else if (layout === 'timeline') {
      var dateProp = (frame.layoutConfig && frame.layoutConfig.dateProperty) || 'http://purl.org/dc/terms/created';
      var withDates = enclosed.map(function (n, idx) {
        var rawDate = getPropertyStringForLayout(state, n, dateProp);
        var ts = rawDate ? Date.parse(rawDate) : NaN;
        return {
          node: n,
          rawDate: rawDate || ('Item ' + (idx + 1)),
          ts: isNaN(ts) ? (Number.MAX_SAFE_INTEGER - 1000 + idx) : ts,
        };
      });
      withDates.sort(function (a, b) { return a.ts - b.ts; });
      var tlColW = 288;
      var ticksMeta = [];
      for (var tli = 0; tli < withDates.length; tli++) {
        var entry = withDates[tli];
        var tx = snap(fx + sidePad + tli * tlColW);
        var ty = snap(fy + headerPad + 48 + (tli % 2) * 168);
        entry.node.x = tx;
        entry.node.y = ty;
        delete entry.node.parkedInFrameId;
        ticksMeta.push({ label: String(entry.rawDate).slice(0, 10), x: tx - fx });
        movedCount++;
      }
      frame._layoutMeta = { kind: 'timeline', ticks: ticksMeta };
      frame.width = Math.max(Number(frame.width || 580), snap(sidePad * 2 + Math.max(1, withDates.length) * tlColW));
      frame.height = Math.max(Number(frame.height || 384), snap(headerPad + 48 + (withDates.length > 1 ? 336 : 168) + 24));
    }

    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Applied ' + layout + ' layout to ' + (frame.title || 'Frame'));
    } else if (ctx && typeof ctx.render === 'function') {
      ctx.render();
    }
    return { layout: layout, movedCount: movedCount };
  }

  // ------------------------------------------------------------------
  // 6. General Subgraph Auto-Layout (Hierarchical / Radial)
  // ------------------------------------------------------------------

  function autoLayoutSubgraph(state, opts, ctx) {
    if (!state || !Array.isArray(state.nodes)) return { algorithm: 'hierarchical', movedCount: 0 };
    var o = opts || {};
    var algorithm = String(o.algorithm || 'hierarchical').toLowerCase();

    var targetNodes = [];
    if (Array.isArray(o.nodeIds) && o.nodeIds.length > 0) {
      var wantSet = new Set(o.nodeIds);
      targetNodes = state.nodes.filter(function (n) { return n && wantSet.has(n.id); });
    } else if (o.frame) {
      targetNodes = getFrameNodes(state, o.frame);
    } else if (state.selectedNodeIds && state.selectedNodeIds.size > 1) {
      targetNodes = state.nodes.filter(function (n) { return n && state.selectedNodeIds.has(n.id); });
    } else if (state.selectedNodeId) {
      // If a single node is selected, layout its connected component (or all nodes if isolated)
      var compIds = new Set([state.selectedNodeId]);
      var queue = [state.selectedNodeId];
      var edgesAll = Array.isArray(state.edges) ? state.edges : [];
      while (queue.length > 0) {
        var cur = queue.shift();
        for (var ei = 0; ei < edgesAll.length; ei++) {
          var edge = edgesAll[ei];
          if (!edge) continue;
          if (edge.source === cur && !compIds.has(edge.target)) {
            compIds.add(edge.target);
            queue.push(edge.target);
          } else if (edge.target === cur && !compIds.has(edge.source)) {
            compIds.add(edge.source);
            queue.push(edge.source);
          }
        }
      }
      targetNodes = compIds.size > 1
        ? state.nodes.filter(function (n) { return n && compIds.has(n.id); })
        : state.nodes.slice();
    } else {
      targetNodes = state.nodes.slice();
    }

    if (targetNodes.length === 0) return { algorithm: algorithm, movedCount: 0 };

    var idSet = new Set(targetNodes.map(function (n) { return n.id; }));
    var adjOut = Object.create(null);
    var adjIn = Object.create(null);
    var adjUndir = Object.create(null);
    for (var ni = 0; ni < targetNodes.length; ni++) {
      var nid = targetNodes[ni].id;
      adjOut[nid] = [];
      adjIn[nid] = [];
      adjUndir[nid] = [];
    }

    var edges = Array.isArray(state.edges) ? state.edges : [];
    for (var ei2 = 0; ei2 < edges.length; ei2++) {
      var ed = edges[ei2];
      if (!ed || !idSet.has(ed.source) || !idSet.has(ed.target) || ed.source === ed.target) continue;
      if (isEdgeFilteredOut(state, ed)) continue;
      adjOut[ed.source].push(ed.target);
      adjIn[ed.target].push(ed.source);
      adjUndir[ed.source].push(ed.target);
      adjUndir[ed.target].push(ed.source);
    }

    var minX = Infinity;
    var minY = Infinity;
    for (var bi = 0; bi < targetNodes.length; bi++) {
      var bx = Number(targetNodes[bi].x || 0);
      var by = Number(targetNodes[bi].y || 0);
      if (bx < minX) minX = bx;
      if (by < minY) minY = by;
    }
    var originX = snap(isFinite(minX) ? minX : 48);
    var originY = snap(isFinite(minY) ? minY : 48);

    if (algorithm === 'radial') {
      // Pick root: specified rootId > selectedNodeId > highest total degree
      var rootId = (o.rootId && idSet.has(o.rootId))
        ? o.rootId
        : ((state.selectedNodeId && idSet.has(state.selectedNodeId)) ? state.selectedNodeId : null);
      if (!rootId) {
        var bestDeg = -1;
        for (var di = 0; di < targetNodes.length; di++) {
          var cand = targetNodes[di];
          var d = adjUndir[cand.id].length;
          if (d > bestDeg) { bestDeg = d; rootId = cand.id; }
        }
      }
      var levelById = Object.create(null);
      var bfsQueue = [rootId];
      levelById[rootId] = 0;
      while (bfsQueue.length > 0) {
        var u = bfsQueue.shift();
        var neighbors = adjUndir[u] || [];
        for (var ui = 0; ui < neighbors.length; ui++) {
          var v = neighbors[ui];
          if (levelById[v] === undefined) {
            levelById[v] = levelById[u] + 1;
            bfsQueue.push(v);
          }
        }
      }
      var maxRing = 0;
      for (var ri = 0; ri < targetNodes.length; ri++) {
        if (levelById[targetNodes[ri].id] === undefined) {
          levelById[targetNodes[ri].id] = 1;
        }
        if (levelById[targetNodes[ri].id] > maxRing) maxRing = levelById[targetNodes[ri].id];
      }

      var ringGroups = Object.create(null);
      for (var gi = 0; gi < targetNodes.length; gi++) {
        var ring = levelById[targetNodes[gi].id];
        if (!ringGroups[ring]) ringGroups[ring] = [];
        ringGroups[ring].push(targetNodes[gi]);
      }

      var centerX = originX + Math.max(360, maxRing * 336);
      var centerY = originY + Math.max(240, maxRing * 240);
      var ringKeys = Object.keys(ringGroups).map(Number).sort(function (a, b) { return a - b; });
      for (var rki = 0; rki < ringKeys.length; rki++) {
        var rk = ringKeys[rki];
        var ringNodes = ringGroups[rk];
        if (rk === 0 && ringNodes.length === 1) {
          ringNodes[0].x = snap(centerX);
          ringNodes[0].y = snap(centerY);
          continue;
        }
        var radius = Math.max(336, rk * 336);
        for (var rni = 0; rni < ringNodes.length; rni++) {
          var angle = (2 * Math.PI * rni) / ringNodes.length - Math.PI / 2;
          ringNodes[rni].x = snap(centerX + radius * Math.cos(angle));
          ringNodes[rni].y = snap(centerY + radius * Math.sin(angle));
        }
      }
    } else {
      // Hierarchical / Layered layout (topological BFS layering)
      var inDeg = Object.create(null);
      var layerOf = Object.create(null);
      for (var li = 0; li < targetNodes.length; li++) {
        inDeg[targetNodes[li].id] = adjIn[targetNodes[li].id].length;
        layerOf[targetNodes[li].id] = 0;
      }
      var topoQueue = [];
      for (var lq = 0; lq < targetNodes.length; lq++) {
        if (inDeg[targetNodes[lq].id] === 0) topoQueue.push(targetNodes[lq].id);
      }
      if (topoQueue.length === 0 && targetNodes.length > 0) {
        topoQueue.push(targetNodes[0].id);
      }

      var processed = new Set();
      while (topoQueue.length > 0) {
        var curId = topoQueue.shift();
        if (processed.has(curId)) continue;
        processed.add(curId);
        var outs = adjOut[curId] || [];
        for (var oi = 0; oi < outs.length; oi++) {
          var tgt = outs[oi];
          if (layerOf[tgt] <= layerOf[curId]) {
            layerOf[tgt] = layerOf[curId] + 1;
          }
          inDeg[tgt] = Math.max(0, (inDeg[tgt] || 0) - 1);
          if (inDeg[tgt] === 0 && !processed.has(tgt)) {
            topoQueue.push(tgt);
          }
        }
      }

      // Catch cyclic remaining nodes
      for (var rem = 0; rem < targetNodes.length; rem++) {
        var rn = targetNodes[rem];
        if (!processed.has(rn.id)) {
          var maxParentLayer = -1;
          var ins = adjIn[rn.id] || [];
          for (var ii = 0; ii < ins.length; ii++) {
            if (processed.has(ins[ii]) && layerOf[ins[ii]] > maxParentLayer) {
              maxParentLayer = layerOf[ins[ii]];
            }
          }
          layerOf[rn.id] = maxParentLayer + 1;
        }
      }

      var layers = Object.create(null);
      for (var ti = 0; ti < targetNodes.length; ti++) {
        var lv = layerOf[targetNodes[ti].id] || 0;
        if (!layers[lv]) layers[lv] = [];
        layers[lv].push(targetNodes[ti]);
      }

      var layerNums = Object.keys(layers).map(Number).sort(function (a, b) { return a - b; });
      var layerStepX = 336;
      var slotStepY = 192;
      for (var lni = 0; lni < layerNums.length; lni++) {
        var ln = layerNums[lni];
        var colNodes = layers[ln];
        colNodes.sort(function (a, b) { return Number(a.y || 0) - Number(b.y || 0); });
        for (var ci = 0; ci < colNodes.length; ci++) {
          colNodes[ci].x = snap(originX + lni * layerStepX);
          colNodes[ci].y = snap(originY + ci * slotStepY);
        }
      }
    }

    if (ctx && typeof ctx.commitMutation === 'function') {
      ctx.commitMutation('Auto-layout (' + algorithm + ') arranged ' + targetNodes.length + ' cards');
    } else if (ctx && typeof ctx.render === 'function') {
      ctx.render();
    }
    return { algorithm: algorithm, movedCount: targetNodes.length };
  }

  // ------------------------------------------------------------------
  // 7. Lens / Card Fields / Edge Filter / Frame Layout Popovers
  // ------------------------------------------------------------------

  function openLensPanel(state, anchorEl, ctx, initialTab) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el
      && root.__sempkmActiveCanvasPopover.el.classList
      && root.__sempkmActiveCanvasPopover.el.classList.contains('spatial-lens-popover')
      && !initialTab) {
      dismissActivePopover();
      return null;
    }
    dismissActivePopover();

    var activeTab = initialTab || 'lenses';
    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-lens-popover';
    popover.setAttribute('role', 'dialog');
    popover.setAttribute('aria-label', 'Semantic Lenses, Card Fields & Edge Filters');

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Semantic Lens &amp; Filters</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-popover-tabs" role="tablist">',
        '<button type="button" class="spatial-popover-tab' + (activeTab === 'lenses' ? ' is-active' : '') + '" data-lens-tab="lenses">Lenses</button>',
        '<button type="button" class="spatial-popover-tab' + (activeTab === 'fields' ? ' is-active' : '') + '" data-lens-tab="fields">Card Fields</button>',
        '<button type="button" class="spatial-popover-tab' + (activeTab === 'edges' ? ' is-active' : '') + '" data-lens-tab="edges">Edge Filters</button>',
      '</div>',
      '<div class="spatial-popover-body spatial-lens-popover-body"></div>',
    ].join('');

    positionPopoverNearAnchor(popover, anchorEl, 392);
    document.body.appendChild(popover);

    function close() {
      if (popover.parentNode) popover.parentNode.removeChild(popover);
      document.removeEventListener('pointerdown', onOutside, true);
      document.removeEventListener('keydown', onKeyDown, true);
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    function onOutside(e) {
      if (popover.contains && popover.contains(e.target)) return;
      if (anchorEl && anchorEl.contains && anchorEl.contains(e.target)) return;
      close();
    }
    function onKeyDown(e) {
      if (e.key === 'Escape') { e.preventDefault(); close(); }
    }
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    registerActivePopover(popover, close);

    var bodyEl = popover.querySelector('.spatial-lens-popover-body');

    function renderTabContent() {
      if (!bodyEl) return;
      if (activeTab === 'lenses') {
        renderLensesTab();
      } else if (activeTab === 'fields') {
        renderCardFieldsTab();
      } else if (activeTab === 'edges') {
        renderEdgeFiltersTab();
      }
    }

    function renderLensesTab() {
      var lenses = getMergedLenses(state);
      var rules = getMergedRules(state);
      var resById = Object.create(null);
      var results = Array.isArray(state._lensRuleResults) ? state._lensRuleResults : [];
      for (var ri = 0; ri < results.length; ri++) {
        resById[results[ri].ruleId] = results[ri];
      }

      var lensBtns = lenses.map(function (l) {
        var countSum = 0;
        for (var k = 0; k < rules.length; k++) {
          if (rules[k].lensName === l.name && resById[rules[k].id]) {
            countSum += Number(resById[rules[k].id].matchCount || 0);
          }
        }
        return '<button type="button" class="spatial-lens-pill-btn' + (l.enabled ? ' is-active' : '') + '" data-toggle-lens="' + escapeHtml(l.name) + '" aria-pressed="' + (l.enabled ? 'true' : 'false') + '">'
          + '<span>' + escapeHtml(l.name) + '</span>'
          + (l.enabled ? ('<span class="spatial-lens-count-pill">' + countSum + '</span>') : '')
          + '</button>';
      }).join('');

      var rulesRows = rules.map(function (r) {
        var rr = resById[r.id];
        var cnt = rr ? Number(rr.matchCount || 0) : 0;
        var lensMap = Object.create(null);
        for (var li = 0; li < lenses.length; li++) lensMap[lenses[li].name] = !!lenses[li].enabled;
        var active = isRuleActive(r, lensMap);
        var ch = r.channels || {};
        var swatchColor = ch.border || ch.fill || 'var(--color-accent)';
        return '<div class="spatial-rule-row' + (active ? ' is-active' : '') + '">'
          + '<label class="spatial-rule-toggle">'
            + '<input type="checkbox" data-toggle-rule="' + escapeHtml(r.id) + '"' + (active ? ' checked' : '') + '>'
            + '<span class="spatial-legend-swatch" style="background:' + escapeHtml(ch.fill || swatchColor) + ';border-color:' + escapeHtml(swatchColor) + '"></span>'
            + '<span class="spatial-rule-name">' + escapeHtml(r.name) + '</span>'
          + '</label>'
          + (r.lensName ? '<span class="spatial-popover-badge">' + escapeHtml(r.lensName) + '</span>' : '')
          + '<span class="spatial-lens-count-pill">' + cnt + '</span>'
          + '</div>';
      }).join('');

      var legendVisible = !state.legend || state.legend.visible !== false;

      bodyEl.innerHTML = [
        '<div class="spatial-lens-section">',
          '<div class="spatial-lens-section-head">',
            '<span>Named Lenses</span>',
            '<label class="spatial-lens-inline-check"><input type="checkbox" data-action="toggle-legend"' + (legendVisible ? ' checked' : '') + '> Show Legend</label>',
          '</div>',
          '<div class="spatial-lens-pill-grid">', lensBtns, '</div>',
        '</div>',
        '<div class="spatial-lens-section">',
          '<div class="spatial-lens-section-head"><span>Style Rules</span></div>',
          '<div class="spatial-rule-list">', rulesRows, '</div>',
        '</div>',
        '<details class="spatial-lens-advanced">',
          '<summary class="spatial-lens-advanced-summary">Advanced custom rule</summary>',
          '<form class="spatial-lens-rule-form">',
            '<div class="spatial-lens-form-grid">',
              '<input type="text" name="ruleName" class="spatial-popover-input" placeholder="Rule name (e.g. High Priority)" required>',
              '<input type="text" name="lensName" class="spatial-popover-input" placeholder="Lens name (optional)">',
              '<select name="condKind" class="spatial-popover-select">',
                '<option value="property_test">Property Test</option>',
                '<option value="type">Object Type</option>',
                '<option value="degree">Node Degree</option>',
                '<option value="frame_membership">Frame Membership</option>',
                '<option value="shacl_violation">SHACL Violation</option>',
                '<option value="sparql_ask">SPARQL ASK</option>',
              '</select>',
              '<select name="condOp" class="spatial-popover-select">',
                '<option value="eq">equals (eq)</option>',
                '<option value="neq">not equals (neq)</option>',
                '<option value="contains">contains</option>',
                '<option value="gt">greater than (gt)</option>',
                '<option value="lt">less than (lt)</option>',
                '<option value="missing">missing</option>',
              '</select>',
              '<input type="text" name="condField" class="spatial-popover-input" placeholder="Property path / Type IRI / Threshold">',
              '<input type="text" name="condValue" class="spatial-popover-input" placeholder="Value / SPARQL ASK {...}">',
              '<input type="text" name="chBorder" class="spatial-popover-input" placeholder="Border color (#ef4444)" value="#0f766e">',
              '<input type="text" name="chBadge" class="spatial-popover-input" placeholder="Badge label (optional)">',
            '</div>',
            '<div class="spatial-popover-actions">',
              '<button type="submit" class="spatial-popover-btn-primary">Add Rule</button>',
            '</div>',
          '</form>',
        '</details>',
      ].join('');

      var form = bodyEl.querySelector('.spatial-lens-rule-form');
      if (form) {
        form.addEventListener('keydown', function (ev) { ev.stopPropagation(); });
        form.addEventListener('submit', function (ev) {
          ev.preventDefault();
          var nameVal = (form.querySelector('input[name="ruleName"]').value || '').trim();
          if (!nameVal) return;
          var lensVal = (form.querySelector('input[name="lensName"]').value || '').trim() || null;
          var kindVal = form.querySelector('select[name="condKind"]').value;
          var opVal = form.querySelector('select[name="condOp"]').value;
          var fieldVal = (form.querySelector('input[name="condField"]').value || '').trim();
          var valVal = (form.querySelector('input[name="condValue"]').value || '').trim();
          var borderVal = (form.querySelector('input[name="chBorder"]').value || '').trim() || '#0f766e';
          var badgeVal = (form.querySelector('input[name="chBadge"]').value || '').trim() || null;

          var condObj = { kind: kindVal };
          if (kindVal === 'type') condObj.typeIri = fieldVal || valVal;
          else if (kindVal === 'property_test') { condObj.propertyPath = fieldVal || 'status'; condObj.op = opVal; condObj.value = valVal; }
          else if (kindVal === 'degree') { condObj.op = opVal === 'lt' || opVal === 'eq' ? opVal : 'gte'; condObj.threshold = parseInt(fieldVal || valVal || '1', 10) || 1; }
          else if (kindVal === 'frame_membership') { condObj.frameTitle = fieldVal || valVal; }
          else if (kindVal === 'shacl_violation') { condObj.severity = valVal || 'any'; }
          else if (kindVal === 'sparql_ask') { condObj.sparql = valVal || fieldVal; }

          materializeLensState(state);
          var newRule = {
            id: 'rule_' + Date.now().toString(36),
            name: nameVal,
            lensName: lensVal,
            enabled: true,
            target: 'node',
            priority: state.styleRules.length + 1,
            condition: condObj,
            channels: { border: borderVal, badge: badgeVal },
          };
          state.styleRules.push(newRule);
          if (lensVal) {
            var foundLens = state.lenses.some(function (l) {
              if (l.name === lensVal) { l.enabled = true; return true; }
              return false;
            });
            if (!foundLens) {
              state.lenses.push({ id: 'lens_' + Date.now().toString(36), name: lensVal, enabled: true, builtIn: false });
            }
          }
          state.legend = Object.assign({}, state.legend || {}, { visible: true });
          if (ctx && typeof ctx.commitMutation === 'function') {
            ctx.commitMutation('Added style rule: ' + nameVal);
          }
          evaluateRules(state, ctx).then(function () {
            renderTabContent();
          });
        });
      }
    }

    function renderCardFieldsTab() {
      var selectedNode = state.selectedNodeId
        ? (state.nodes || []).find(function (n) { return n && n.id === state.selectedNodeId; })
        : null;
      var typeIris = [];
      var seenT = Object.create(null);
      var nodes = state.nodes || [];
      for (var i = 0; i < nodes.length; i++) {
        if (nodes[i] && nodes[i].typeIri && !seenT[nodes[i].typeIri]) {
          seenT[nodes[i].typeIri] = true;
          typeIris.push({ iri: nodes[i].typeIri, label: nodes[i].typeLabel || localName(nodes[i].typeIri) });
        }
      }

      var scopeKey = selectedNode ? ('card:' + selectedNode.id) : (typeIris[0] ? ('type:' + typeIris[0].iri) : '');
      if (state._lastFieldsScope && (
        (state._lastFieldsScope.indexOf('card:') === 0 && selectedNode && state._lastFieldsScope === 'card:' + selectedNode.id)
        || state._lastFieldsScope.indexOf('type:') === 0
      )) {
        scopeKey = state._lastFieldsScope;
      }

      var availMap = state._availablePropertiesByType || {};
      var propPool = [];
      var seenProp = Object.create(null);

      function addPropCand(path, label, datatype) {
        if (!path && !label) return;
        var k = String(path || label).toLowerCase();
        if (seenProp[k]) return;
        seenProp[k] = true;
        propPool.push({ path: path || label, label: label || localName(path), datatype: datatype || null });
      }

      if (scopeKey.indexOf('type:') === 0) {
        var tIri = scopeKey.slice(5);
        var typeAvail = availMap[tIri] || [];
        for (var ta = 0; ta < typeAvail.length; ta++) addPropCand(typeAvail[ta].path, typeAvail[ta].label, typeAvail[ta].datatype);
        for (var ni = 0; ni < nodes.length; ni++) {
          if (nodes[ni] && nodes[ni].typeIri === tIri) {
            var ch = nodes[ni].shaclChips || [];
            for (var ci = 0; ci < ch.length; ci++) addPropCand(ch[ci].path || ch[ci].label, ch[ci].label, ch[ci].datatype);
          }
        }
      } else if (selectedNode) {
        var sIri = selectedNode.uri || selectedNode.id;
        var cached = (state._nodePropertiesByIri && state._nodePropertiesByIri[sIri]) || [];
        for (var ci2 = 0; ci2 < cached.length; ci2++) addPropCand(cached[ci2].path, cached[ci2].label, cached[ci2].datatype);
        var sCh = selectedNode.shaclChips || [];
        for (var sci = 0; sci < sCh.length; sci++) addPropCand(sCh[sci].path || sCh[sci].label, sCh[sci].label, sCh[sci].datatype);
      }

      var cf = state.cardFields || { perType: {}, perCard: {}, progressProperties: [] };
      var activeList = [];
      if (scopeKey.indexOf('card:') === 0) {
        var cid = scopeKey.slice(5);
        var cNode = nodes.find(function (n) { return n && n.id === cid; });
        activeList = (cNode && Array.isArray(cNode.chipFields)) ? cNode.chipFields : ((cf.perCard && cf.perCard[cid]) || []);
      } else if (scopeKey.indexOf('type:') === 0) {
        activeList = (cf.perType && cf.perType[scopeKey.slice(5)]) || [];
      }
      var progressList = Array.isArray(cf.progressProperties) ? cf.progressProperties : [];

      var scopeOpts = [];
      if (selectedNode) {
        scopeOpts.push('<option value="card:' + escapeHtml(selectedNode.id) + '"' + (scopeKey === 'card:' + selectedNode.id ? ' selected' : '') + '>Card: ' + escapeHtml(selectedNode.title || selectedNode.id) + '</option>');
      }
      for (var ti = 0; ti < typeIris.length; ti++) {
        var tv = 'type:' + typeIris[ti].iri;
        scopeOpts.push('<option value="' + escapeHtml(tv) + '"' + (scopeKey === tv ? ' selected' : '') + '>Type: ' + escapeHtml(typeIris[ti].label) + '</option>');
      }

      var propRows = propPool.length > 0
        ? propPool.map(function (p) {
            var checked = activeList.indexOf(p.path) !== -1 || activeList.indexOf(p.label) !== -1;
            var isProg = progressList.indexOf(p.path) !== -1 || progressList.indexOf(p.label) !== -1;
            return '<div class="spatial-field-config-row">'
              + '<label class="spatial-rule-toggle">'
                + '<input type="checkbox" data-field-toggle="' + escapeHtml(p.path) + '" data-scope="' + escapeHtml(scopeKey) + '"' + (checked ? ' checked' : '') + '>'
                + '<span>' + escapeHtml(p.label) + '</span>'
              + '</label>'
              + '<label class="spatial-lens-inline-check" title="Render numeric 0..100 or 0..1 as progress bar">'
                + '<input type="checkbox" data-progress-toggle="' + escapeHtml(p.path) + '"' + (isProg ? ' checked' : '') + '> Bar'
              + '</label>'
              + '</div>';
          }).join('')
        : '<div class="spatial-popover-empty">Select an RDF card or hydrate node properties to configure chips.</div>';

      bodyEl.innerHTML = [
        '<div class="spatial-lens-section">',
          '<label class="spatial-popover-field"><span>Target Scope</span>',
            '<select class="spatial-popover-select" data-role="card-fields-scope">',
              scopeOpts.join('') || '<option value="">No RDF cards on canvas</option>',
            '</select>',
          '</label>',
        '</div>',
        '<div class="spatial-lens-section">',
          '<div class="spatial-lens-section-head"><span>Visible Property Chips</span><button type="button" class="spatial-popover-btn" data-action="hydrate-props">Refresh Fields</button></div>',
          '<div class="spatial-rule-list">', propRows, '</div>',
        '</div>',
      ].join('');

      var scopeSel = bodyEl.querySelector('[data-role="card-fields-scope"]');
      if (scopeSel) {
        scopeSel.addEventListener('change', function () {
          state._lastFieldsScope = scopeSel.value;
          renderCardFieldsTab();
        });
      }
    }

    function renderEdgeFiltersTab() {
      var ef = getEdgeFilterState(state);
      var preds = collectCanvasPredicates(state);
      var predRows = preds.length > 0
        ? preds.map(function (p) {
            var checked = ef.hiddenPredicates.indexOf(p.predicate) === -1;
            return '<label class="spatial-rule-row spatial-rule-toggle">'
              + '<input type="checkbox" data-pred-filter="' + escapeHtml(p.predicate) + '"' + (checked ? ' checked' : '') + '>'
              + '<span class="spatial-rule-name" title="' + escapeHtml(p.predicate) + '">' + escapeHtml(p.label) + '</span>'
              + '<span class="spatial-lens-count-pill">' + p.count + '</span>'
              + '</label>';
          }).join('')
        : '<div class="spatial-popover-empty">No typed predicate edges on canvas yet.</div>';

      bodyEl.innerHTML = [
        '<div class="spatial-lens-section">',
          '<div class="spatial-lens-section-head"><span>Edge Provenance &amp; Kinds</span><button type="button" class="spatial-popover-btn" data-action="reset-edge-filters">Reset</button></div>',
          '<div class="spatial-edge-filter-toggles">',
            '<label class="spatial-lens-inline-check"><input type="checkbox" data-edge-kind-toggle="showAsserted"' + (ef.showAsserted ? ' checked' : '') + '> Asserted</label>',
            '<label class="spatial-lens-inline-check"><input type="checkbox" data-edge-kind-toggle="showInferred"' + (ef.showInferred ? ' checked' : '') + '> Inferred</label>',
            '<label class="spatial-lens-inline-check"><input type="checkbox" data-edge-kind-toggle="showInverse"' + (ef.showInverse ? ' checked' : '') + '> Inverse</label>',
            '<label class="spatial-lens-inline-check"><input type="checkbox" data-edge-kind-toggle="showAnnotation"' + (ef.showAnnotation ? ' checked' : '') + '> Annotation</label>',
            '<label class="spatial-lens-inline-check"><input type="checkbox" data-edge-kind-toggle="showMirrored"' + (ef.showMirrored ? ' checked' : '') + '> Mirrored</label>',
          '</div>',
        '</div>',
        '<div class="spatial-lens-section">',
          '<div class="spatial-lens-section-head"><span>Predicate IRIs</span></div>',
          '<div class="spatial-rule-list">', predRows, '</div>',
        '</div>',
      ].join('');
    }

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);

    popover.addEventListener('click', function (e) {
      var tabBtn = e.target && e.target.closest ? e.target.closest('[data-lens-tab]') : null;
      if (tabBtn) {
        activeTab = tabBtn.getAttribute('data-lens-tab');
        var allTabs = popover.querySelectorAll('[data-lens-tab]');
        for (var ti = 0; ti < allTabs.length; ti++) {
          allTabs[ti].classList.toggle('is-active', allTabs[ti] === tabBtn);
        }
        renderTabContent();
        if (activeTab === 'fields') {
          hydrateCanvasNodeProperties(state, ctx).then(function () {
            if (activeTab === 'fields' && popover.parentNode) renderCardFieldsTab();
          });
        }
        return;
      }

      var lensBtn = e.target && e.target.closest ? e.target.closest('[data-toggle-lens]') : null;
      if (lensBtn) {
        var lName = lensBtn.getAttribute('data-toggle-lens');
        toggleLens(state, lName, undefined, ctx);
        renderTabContent();
        return;
      }

      var hydrateBtn = e.target && e.target.closest ? e.target.closest('[data-action="hydrate-props"]') : null;
      if (hydrateBtn) {
        hydrateCanvasNodeProperties(state, ctx).then(function () { renderCardFieldsTab(); });
        return;
      }

      var resetEdgeBtn = e.target && e.target.closest ? e.target.closest('[data-action="reset-edge-filters"]') : null;
      if (resetEdgeBtn) {
        setEdgeFilter(state, {
          hiddenPredicates: [],
          showAsserted: true,
          showInferred: true,
          showInverse: true,
          showAnnotation: true,
          showMirrored: true,
        }, ctx);
        renderEdgeFiltersTab();
      }
    });

    popover.addEventListener('change', function (e) {
      var target = e.target;
      if (!target) return;

      if (target.getAttribute('data-action') === 'toggle-legend') {
        state.legend = Object.assign({}, state.legend || {}, { visible: !!target.checked });
        renderLegendOverlay(state, ctx);
        if (ctx && typeof ctx.commitMutation === 'function') ctx.commitMutation('Toggled legend');
        return;
      }

      var ruleId = target.getAttribute('data-toggle-rule');
      if (ruleId) {
        materializeLensState(state);
        for (var ri = 0; ri < state.styleRules.length; ri++) {
          if (state.styleRules[ri].id === ruleId) {
            state.styleRules[ri].enabled = !!target.checked;
            if (state.styleRules[ri].lensName) {
              var lName = state.styleRules[ri].lensName;
              for (var li = 0; li < state.lenses.length; li++) {
                if (state.lenses[li].name === lName && target.checked) {
                  state.lenses[li].enabled = true;
                }
              }
            }
          }
        }
        if (ctx && typeof ctx.commitMutation === 'function') ctx.commitMutation('Updated style rule');
        evaluateRules(state, ctx).then(function () {
          if (activeTab === 'lenses' && popover.parentNode) renderLensesTab();
        });
        return;
      }

      var fieldPath = target.getAttribute('data-field-toggle');
      if (fieldPath) {
        var scope = target.getAttribute('data-scope') || '';
        if (!state.cardFields) state.cardFields = { perType: {}, perCard: {}, progressProperties: [] };
        if (scope.indexOf('card:') === 0) {
          var nid = scope.slice(5);
          var listC = (state.cardFields.perCard[nid] || []).slice();
          var ci = listC.indexOf(fieldPath);
          if (target.checked && ci === -1) listC.push(fieldPath);
          else if (!target.checked && ci !== -1) listC.splice(ci, 1);
          state.cardFields.perCard[nid] = listC;
        } else if (scope.indexOf('type:') === 0) {
          var tIri = scope.slice(5);
          var listT = (state.cardFields.perType[tIri] || []).slice();
          var ti = listT.indexOf(fieldPath);
          if (target.checked && ti === -1) listT.push(fieldPath);
          else if (!target.checked && ti !== -1) listT.splice(ti, 1);
          state.cardFields.perType[tIri] = listT;
        }
        if (ctx && typeof ctx.commitMutation === 'function') ctx.commitMutation('Updated card fields');
        return;
      }

      var progPath = target.getAttribute('data-progress-toggle');
      if (progPath) {
        if (!state.cardFields) state.cardFields = { perType: {}, perCard: {}, progressProperties: [] };
        var pList = (state.cardFields.progressProperties || []).slice();
        var pi = pList.indexOf(progPath);
        if (target.checked && pi === -1) pList.push(progPath);
        else if (!target.checked && pi !== -1) pList.splice(pi, 1);
        state.cardFields.progressProperties = pList;
        if (ctx && typeof ctx.commitMutation === 'function') ctx.commitMutation('Updated progress bar fields');
        return;
      }

      var kindKey = target.getAttribute('data-edge-kind-toggle');
      if (kindKey) {
        var patch = {};
        patch[kindKey] = !!target.checked;
        setEdgeFilter(state, patch, ctx);
        return;
      }

      var predIri = target.getAttribute('data-pred-filter');
      if (predIri) {
        togglePredicateFilter(state, predIri, !!target.checked, ctx);
      }
    });

    renderTabContent();
    if (activeTab === 'fields') {
      hydrateCanvasNodeProperties(state, ctx).then(function () {
        if (activeTab === 'fields' && popover.parentNode) renderCardFieldsTab();
      });
    }
    return popover;
  }

  function openAutoLayoutMenu(state, anchorEl, ctx) {
    if (!state || typeof document === 'undefined' || !document.body) return null;
    if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el
      && root.__sempkmActiveCanvasPopover.el.classList
      && root.__sempkmActiveCanvasPopover.el.classList.contains('spatial-autolayout-popover')) {
      dismissActivePopover();
      return null;
    }
    dismissActivePopover();

    var popover = document.createElement('div');
    popover.className = 'spatial-popover spatial-autolayout-popover';
    popover.setAttribute('role', 'menu');
    popover.setAttribute('aria-label', 'Subgraph Auto-Layout');

    popover.innerHTML = [
      '<div class="spatial-popover-header">',
        '<span class="spatial-popover-title">Subgraph Auto-Layout</span>',
        '<button type="button" class="spatial-popover-close" aria-label="Close">', SVG_X, '</button>',
      '</div>',
      '<div class="spatial-popover-list">',
        '<button type="button" class="spatial-popover-item" data-layout-algo="hierarchical" role="menuitem"><span class="spatial-popover-item-label">Hierarchical (Layered)</span><span class="spatial-popover-item-hint">Selection / Graph</span></button>',
        '<button type="button" class="spatial-popover-item" data-layout-algo="radial" role="menuitem"><span class="spatial-popover-item-label">Radial Brain Layout</span><span class="spatial-popover-item-hint">Concentric rings</span></button>',
      '</div>',
    ].join('');

    positionPopoverNearAnchor(popover, anchorEl, 260);
    document.body.appendChild(popover);

    function close() {
      if (popover.parentNode) popover.parentNode.removeChild(popover);
      document.removeEventListener('pointerdown', onOutside, true);
      document.removeEventListener('keydown', onKeyDown, true);
      if (root.__sempkmActiveCanvasPopover && root.__sempkmActiveCanvasPopover.el === popover) {
        root.__sempkmActiveCanvasPopover = null;
      }
    }
    function onOutside(e) {
      if (popover.contains && popover.contains(e.target)) return;
      if (anchorEl && anchorEl.contains && anchorEl.contains(e.target)) return;
      close();
    }
    function onKeyDown(e) {
      if (e.key === 'Escape') { e.preventDefault(); close(); }
    }
    document.addEventListener('pointerdown', onOutside, true);
    document.addEventListener('keydown', onKeyDown, true);
    registerActivePopover(popover, close);

    popover.querySelector('.spatial-popover-close').addEventListener('click', close);
    popover.addEventListener('click', function (e) {
      var btn = e.target && e.target.closest ? e.target.closest('[data-layout-algo]') : null;
      if (!btn) return;
      var algo = btn.getAttribute('data-layout-algo');
      close();
      autoLayoutSubgraph(state, { algorithm: algo }, ctx);
    });
    return popover;
  }

  // ------------------------------------------------------------------
  // 8. Toolbar Controls Injection (Strict-CSP, no canvas_page.html edit)
  // ------------------------------------------------------------------

  function syncLensToolbarStates(state) {
    if (!state || !state.hostEl) return;
    var lensBtn = state.hostEl.querySelector('[data-role="canvas-lens-menu"]');
    var edgeBtn = state.hostEl.querySelector('[data-role="canvas-edge-filter-btn"]');
    if (lensBtn) {
      var lenses = getMergedLenses(state);
      var activeCount = lenses.filter(function (l) { return !!l.enabled; }).length;
      lensBtn.classList.toggle('is-active', activeCount > 0);
      lensBtn.setAttribute('aria-pressed', activeCount > 0 ? 'true' : 'false');
    }
    if (edgeBtn) {
      var ef = getEdgeFilterState(state);
      var filtered = ef.hiddenPredicates.length > 0 || !ef.showAsserted || !ef.showInferred || !ef.showInverse || !ef.showAnnotation || !ef.showMirrored;
      edgeBtn.classList.toggle('is-active', filtered);
      edgeBtn.setAttribute('aria-pressed', filtered ? 'true' : 'false');
    }
  }

  function ensureLensToolbarControls(state, ctx) {
    if (!state || !state.hostEl || typeof document === 'undefined') return;
    state._lensCtx = ctx;
    var dockUtilEl = state.hostEl.querySelector('[data-role="canvas-dock-utility"]');
    var actionsEl = dockUtilEl || state.hostEl.querySelector('.canvas-page-actions');
    if (!actionsEl) return;
    if (state.hostEl.querySelector('[data-role="canvas-lens-group"]')) return;

    var SVG_LENS = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="12 2 2 7 12 12 22 7 12 2"></polygon><polyline points="2 17 12 22 22 17"></polyline><polyline points="2 12 12 17 22 12"></polyline></svg>';
    var SVG_EDGES = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="6" cy="6" r="3"></circle><circle cx="18" cy="18" r="3"></circle><path d="M8.5 7.5C13 10 11 14 15.5 16.5"></path></svg>';
    var SVG_LAYOUT = '<svg class="spatial-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="3" width="6" height="6" rx="1"></rect><rect x="15" y="3" width="6" height="6" rx="1"></rect><rect x="9" y="15" width="6" height="6" rx="1"></rect><path d="M6 9v2a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V9"></path><line x1="12" y1="12" x2="12" y2="15"></line></svg>';

    var group = document.createElement('div');
    group.className = 'canvas-toolbar-group';
    group.setAttribute('role', 'group');
    group.setAttribute('aria-label', 'Semantic lens and filters');
    group.setAttribute('data-role', 'canvas-lens-group');
    group.innerHTML = [
      '<button class="canvas-tb-btn" data-role="canvas-lens-menu" type="button" title="Semantic Lenses, Style Rules &amp; Card Fields" aria-pressed="false">' + SVG_LENS + '<span class="canvas-tb-label">Lenses</span></button>',
      '<button class="canvas-tb-btn" data-role="canvas-edge-filter-btn" type="button" title="Filter edges by predicate &amp; provenance" aria-pressed="false">' + SVG_EDGES + '<span class="canvas-tb-label">Edges</span></button>',
      '<button class="canvas-tb-btn" data-role="canvas-subgraph-layout-btn" type="button" title="Auto-layout subgraph or selection" aria-haspopup="menu">' + SVG_LAYOUT + '<span class="canvas-tb-label">Layout</span></button>',
    ].join('');

    var lodPill = actionsEl.querySelector('.canvas-lod-pill');
    if (lodPill && lodPill.parentNode === actionsEl) {
      actionsEl.insertBefore(group, lodPill);
    } else {
      actionsEl.appendChild(group);
    }

    var lensBtn = group.querySelector('[data-role="canvas-lens-menu"]');
    var edgeBtn = group.querySelector('[data-role="canvas-edge-filter-btn"]');
    var layoutBtn = group.querySelector('[data-role="canvas-subgraph-layout-btn"]');

    if (lensBtn) {
      lensBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        openLensPanel(state, lensBtn, state._lensCtx || ctx, 'lenses');
      });
    }
    if (edgeBtn) {
      edgeBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        openLensPanel(state, edgeBtn, state._lensCtx || ctx, 'edges');
      });
    }
    if (layoutBtn) {
      layoutBtn.addEventListener('click', function (e) {
        e.stopPropagation();
        openAutoLayoutMenu(state, layoutBtn, state._lensCtx || ctx);
      });
    }
    syncLensToolbarStates(state);
  }

  var api = {
    BUILTIN_LENSES: BUILTIN_LENSES,
    BUILTIN_STYLE_RULES: BUILTIN_STYLE_RULES,
    getMergedLenses: getMergedLenses,
    getMergedRules: getMergedRules,
    toggleLens: toggleLens,
    evaluateRulesLocal: evaluateRulesLocal,
    evaluateRules: evaluateRules,
    renderLegendOverlay: renderLegendOverlay,
    computeProgressChipPercent: computeProgressChipPercent,
    getRenderableCardChips: getRenderableCardChips,
    hydrateCanvasNodeProperties: hydrateCanvasNodeProperties,
    getEdgeFilterState: getEdgeFilterState,
    isEdgeFilteredOut: isEdgeFilteredOut,
    setEdgeFilter: setEdgeFilter,
    togglePredicateFilter: togglePredicateFilter,
    collectCanvasPredicates: collectCanvasPredicates,
    applyFrameLayout: applyFrameLayout,
    autoLayoutSubgraph: autoLayoutSubgraph,
    openLensPanel: openLensPanel,
    openAutoLayoutMenu: openAutoLayoutMenu,
    syncLensToolbarStates: syncLensToolbarStates,
    ensureLensToolbarControls: ensureLensToolbarControls,
  };

  root.SemPKMCanvasLens = api;
  root.__SemPKMCanvasModules = root.__SemPKMCanvasModules || {};
  root.__SemPKMCanvasModules.lens = api;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = api;
  }
})(typeof window !== 'undefined' ? window : globalThis);
