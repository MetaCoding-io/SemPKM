/**
 * SemPKM Island Host (<sempkm-island> Light-DOM Custom Element)
 *
 * Provides a zero-leak, multi-instance lifecycle contract for rich interactive
 * client islands (Cytoscape graphs, Spatial Canvas, GridStack dashboards,
 * CodeMirror editors, and future 2.5D canvases) embedded inside htmx partials
 * or Dockview panels.
 *
 * Usage in HTML/Jinja2:
 *   <sempkm-island island="graph" data-props='{"viewId":"..."}'></sempkm-island>
 *   <!-- or dynamic ESM URL mode: -->
 *   <sempkm-island module="{{ 'canvas-island.js' | asset_url }}" data-props='...'></sempkm-island>
 *
 * Registration API:
 *   window.SemPKM.islands.register('graph', {
 *     mount(el, props, ctx) {
 *       // ctx.signal        -> AbortSignal automatically aborted on unmount
 *       // ctx.onResize(cb)  -> ResizeObserver subscription (auto-cleaned)
 *       // ctx.onVisibility(cb) -> Dockview panel + document.visibilitychange (auto-cleaned)
 *       // ctx.emit(name, detail) -> bubbles CustomEvent from host element
 *       return { destroy() { ... } }; // or return a cleanup function
 *     }
 *   });
 */
(function () {
  'use strict';

  window.SemPKM = window.SemPKM || {};

  var _registry = Object.create(null);
  var _waitingByName = Object.create(null);

  /**
   * Normalize a registered island definition into { mount(el, props, ctx) }.
   */
  function _normalizeDefinition(name, definition) {
    if (typeof definition === 'function') {
      return { mount: definition };
    }
    if (definition && typeof definition.mount === 'function') {
      return definition;
    }
    throw new Error('[SemPKM.islands] Island "' + name + '" must provide a mount(el, props, ctx) function');
  }

  /**
   * Register an island handler by name. Any connected <sempkm-island> elements
   * waiting for this island name are mounted immediately.
   *
   * @param {string} name
   * @param {{ mount: Function } | Function} definition
   */
  function register(name, definition) {
    if (!name || typeof name !== 'string') {
      throw new Error('[SemPKM.islands] Island name must be a non-empty string');
    }
    var normalized = _normalizeDefinition(name, definition);
    _registry[name] = normalized;

    var waiters = _waitingByName[name];
    if (waiters && waiters.length) {
      delete _waitingByName[name];
      for (var i = 0; i < waiters.length; i++) {
        var el = waiters[i];
        if (el && el.isConnected && typeof el._mountWithDefinition === 'function') {
          el._mountWithDefinition(normalized);
        }
      }
    }
    return normalized;
  }

  /**
   * Unregister an island definition by name.
   * @param {string} name
   */
  function unregister(name) {
    delete _registry[name];
  }

  /**
   * Retrieve a registered island definition.
   * @param {string} name
   */
  function get(name) {
    return _registry[name] || null;
  }

  /**
   * Check whether an island name is registered.
   * @param {string} name
   * @returns {boolean}
   */
  function has(name) {
    return Boolean(_registry[name]);
  }

  /**
   * List all registered island names.
   * @returns {string[]}
   */
  function list() {
    return Object.keys(_registry);
  }

  /**
   * Find the Dockview panel API that owns the given DOM element, if any.
   */
  function _findDockviewPanelApi(el) {
    var dv = window.SemPKM && window.SemPKM._dockview;
    if (!dv || !Array.isArray(dv.panels)) return null;

    for (var i = 0; i < dv.panels.length; i++) {
      var panel = dv.panels[i];
      var panelEl =
        (panel && panel.view && panel.view.element) ||
        (panel && panel.view && panel.view._element) ||
        (panel && panel.group && panel.group.element);
      if (panelEl && typeof panelEl.contains === 'function' && panelEl.contains(el)) {
        return panel.api || null;
      }
    }
    return null;
  }

  /**
   * Safely invoke a mount return value's teardown hook.
   */
  function _teardownInstance(instance) {
    if (!instance) return;
    try {
      if (typeof instance === 'function') {
        instance();
      } else if (typeof instance.destroy === 'function') {
        instance.destroy();
      } else if (typeof instance.unmount === 'function') {
        instance.unmount();
      }
    } catch (err) {
      console.warn('[SemPKM.islands] Error during island teardown:', err);
    }
  }

  /**
   * Parse props from data-props / props attribute or a child <script type="application/json">.
   */
  function _readProps(el) {
    var raw = el.getAttribute('data-props');
    if (raw === null) {
      raw = el.getAttribute('props');
    }
    if (raw === null) {
      var scriptEl = el.querySelector(':scope > script[type="application/json"]');
      if (scriptEl) {
        raw = scriptEl.textContent;
      }
    }
    if (!raw || !raw.trim()) {
      return {};
    }
    try {
      var parsed = JSON.parse(raw);
      return parsed !== null && typeof parsed === 'object' ? parsed : { value: parsed };
    } catch (err) {
      console.warn('[SemPKM.islands] Invalid JSON in data-props for island:', el.getAttribute('island') || el.getAttribute('module'), err);
      return {};
    }
  }

  /**
   * Build the lifecycle context object passed to mount(el, props, ctx).
   */
  function _createContext(el, signal, panelApi) {
    function onResize(cb) {
      if (typeof cb !== 'function') return function () {};
      if (signal.aborted || typeof ResizeObserver === 'undefined') {
        return function () {};
      }
      var ro = new ResizeObserver(function (entries) {
        if (signal.aborted) return;
        for (var i = 0; i < entries.length; i++) {
          cb(entries[i].contentRect, entries[i]);
        }
      });
      ro.observe(el);

      var cleanup = function () {
        try { ro.disconnect(); } catch (_) {}
      };
      signal.addEventListener('abort', cleanup, { once: true });
      return cleanup;
    }

    function onVisibility(cb) {
      if (typeof cb !== 'function') return function () {};
      if (signal.aborted) return function () {};

      var docVisible = typeof document !== 'undefined' ? !document.hidden : true;
      var panelVisible = panelApi && typeof panelApi.isVisible === 'boolean'
        ? panelApi.isVisible
        : true;
      var intersecting = true;
      var lastNotified = null;

      function evaluate() {
        if (signal.aborted) return;
        var visible = Boolean(docVisible && panelVisible && intersecting);
        if (visible !== lastNotified) {
          lastNotified = visible;
          try {
            cb(visible);
          } catch (err) {
            console.warn('[SemPKM.islands] onVisibility callback error:', err);
          }
        }
      }

      var disposables = [];

      // 1. Browser tab visibility (document.visibilitychange)
      if (typeof document !== 'undefined') {
        var onDocVis = function () {
          docVisible = !document.hidden;
          evaluate();
        };
        document.addEventListener('visibilitychange', onDocVis, { signal: signal });
        disposables.push(function () {
          document.removeEventListener('visibilitychange', onDocVis);
        });
      }

      // 2. Dockview panel visibility (pause hidden tabs / rAF loops!)
      if (panelApi && typeof panelApi.onDidVisibilityChange === 'function') {
        var dvDisposable = panelApi.onDidVisibilityChange(function (evt) {
          panelVisible = Boolean(evt && typeof evt.isVisible === 'boolean' ? evt.isVisible : evt);
          evaluate();
        });
        if (dvDisposable && typeof dvDisposable.dispose === 'function') {
          disposables.push(function () { dvDisposable.dispose(); });
        }
      } else if (typeof IntersectionObserver !== 'undefined') {
        // 3. IntersectionObserver fallback when outside Dockview
        var io = new IntersectionObserver(function (entries) {
          if (entries && entries.length) {
            intersecting = entries[entries.length - 1].isIntersecting;
            evaluate();
          }
        }, { threshold: 0 });
        io.observe(el);
        disposables.push(function () {
          try { io.disconnect(); } catch (_) {}
        });
      }

      var disposed = false;
      function unsubscribe() {
        if (disposed) return;
        disposed = true;
        for (var i = 0; i < disposables.length; i++) {
          try { disposables[i](); } catch (_) {}
        }
        disposables.length = 0;
      }

      signal.addEventListener('abort', unsubscribe, { once: true });

      // Emit initial visibility state synchronously so callers can bootstrap cleanly
      evaluate();

      return unsubscribe;
    }

    function emit(eventName, detail) {
      if (!eventName) return false;
      return el.dispatchEvent(new CustomEvent(eventName, {
        detail: detail,
        bubbles: true,
        composed: true
      }));
    }

    return {
      signal: signal,
      panelApi: panelApi,
      onResize: onResize,
      onVisibility: onVisibility,
      emit: emit,
      lazyLoad: window.SemPKM.lazyLoad,
      command: function (cmdOrBatch, opts) {
        if (typeof window.SemPKM.command === 'function') {
          return window.SemPKM.command(cmdOrBatch, opts);
        }
        return Promise.reject(new Error('[SemPKM.islands] SemPKM.command is not loaded'));
      }
    };
  }

  if (typeof HTMLElement !== 'undefined' && typeof customElements !== 'undefined') {
    class SempkmIsland extends HTMLElement {
      constructor() {
        super();
        this._mounted = false;
        this._ac = null;
        this._instance = null;
        this._waitingName = null;
      }

      connectedCallback() {
        if (this._mounted) return;

        var islandName = this.getAttribute('island');
        var moduleUrl = this.getAttribute('module');

        if (islandName) {
          var def = _registry[islandName];
          if (def) {
            this._mountWithDefinition(def);
          } else {
            this._waitingName = islandName;
            if (!_waitingByName[islandName]) {
              _waitingByName[islandName] = [];
            }
            if (_waitingByName[islandName].indexOf(this) === -1) {
              _waitingByName[islandName].push(this);
            }
          }
          return;
        }

        if (moduleUrl) {
          this._mountFromModuleUrl(moduleUrl);
        }
      }

      _mountFromModuleUrl(moduleUrl) {
        var self = this;
        this._mounted = true;
        this._ac = new AbortController();
        var signal = this._ac.signal;

        var resolvedUrl = (window.SemPKM.lazyLoad && typeof window.SemPKM.lazyLoad.resolveAsset === 'function')
          ? window.SemPKM.lazyLoad.resolveAsset(moduleUrl)
          : moduleUrl;

        import(resolvedUrl).then(function (mod) {
          if (signal.aborted || !self.isConnected) return;
          var def = (mod && typeof mod.mount === 'function')
            ? mod
            : (mod && mod.default && typeof mod.default.mount === 'function' ? mod.default : null);
          if (!def) {
            throw new Error('Island module "' + resolvedUrl + '" does not export mount(el, props, ctx)');
          }
          self._runMount(def, signal);
        }).catch(function (err) {
          if (!signal.aborted) {
            console.error('[SemPKM.islands] Failed to load island module:', resolvedUrl, err);
          }
        });
      }

      _mountWithDefinition(definition) {
        if (this._mounted) return;
        this._mounted = true;
        this._waitingName = null;
        this._ac = new AbortController();
        this._runMount(definition, this._ac.signal);
      }

      _runMount(definition, signal) {
        var self = this;
        var props = _readProps(this);
        var panelApi = _findDockviewPanelApi(this);
        var ctx = _createContext(this, signal, panelApi);

        try {
          var result = definition.mount(this, props, ctx);
          if (result && typeof result.then === 'function') {
            result.then(function (resolved) {
              if (signal.aborted || !self.isConnected) {
                _teardownInstance(resolved);
                return;
              }
              self._instance = resolved || null;
              self.setAttribute('data-island-mounted', 'true');
            }).catch(function (err) {
              if (!signal.aborted) {
                console.error('[SemPKM.islands] Async mount failed:', err);
              }
            });
          } else {
            if (signal.aborted) {
              _teardownInstance(result);
              return;
            }
            this._instance = result || null;
            this.setAttribute('data-island-mounted', 'true');
          }
        } catch (err) {
          console.error('[SemPKM.islands] Mount failed:', err);
        }
      }

      disconnectedCallback() {
        // Remove from waiting queue if never mounted
        if (this._waitingName && _waitingByName[this._waitingName]) {
          var listForName = _waitingByName[this._waitingName];
          var idx = listForName.indexOf(this);
          if (idx !== -1) listForName.splice(idx, 1);
          if (!listForName.length) delete _waitingByName[this._waitingName];
          this._waitingName = null;
        }

        if (!this._mounted) return;
        this._mounted = false;

        if (this._ac) {
          try { this._ac.abort(); } catch (_) {}
          this._ac = null;
        }

        var inst = this._instance;
        this._instance = null;
        _teardownInstance(inst);
        this.removeAttribute('data-island-mounted');
      }
    }

    if (!customElements.get('sempkm-island')) {
      customElements.define('sempkm-island', SempkmIsland);
    }
  }

  window.SemPKM.islands = {
    register: register,
    unregister: unregister,
    get: get,
    has: has,
    list: list
  };
})();
