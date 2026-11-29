/**
 * SemPKM Lazy Asset Loader (window.SemPKM.lazyLoad)
 *
 * Promise-cached dynamic <script> and <link rel="stylesheet"> loader for heavy
 * vendor bundles split out of core-vendor.js (Cytoscape + layouts, GridStack,
 * CodeMirror Markdown, Highlight.js, Driver.js).
 *
 * - Reads production content-hashed URLs from <script id="sempkm-lazy-assets" type="application/json">
 *   rendered by base.html / base_embed.html via Jinja2 `| asset_url`.
 * - Falls back cleanly to dev-mode /js/<name> and /css/<name> paths when no config tag exists.
 * - Deduplicates concurrent loads per URL and evicts failed entries so retries succeed.
 * - Resolves immediately when the expected global is already present on window.
 */
(function () {
  'use strict';

  window.SemPKM = window.SemPKM || {};

  var _scriptPromises = Object.create(null);
  var _stylePromises = Object.create(null);
  var _assetMap = null;
  var _domContentLoaded = (typeof document !== 'undefined' && document.readyState !== 'loading');

  /**
   * Lazily parse <script id="sempkm-lazy-assets" type="application/json"> once.
   */
  function _getAssetMap() {
    if (_assetMap !== null) return _assetMap;
    _assetMap = Object.create(null);
    if (typeof document === 'undefined') return _assetMap;

    var configEl = document.getElementById('sempkm-lazy-assets');
    if (configEl && configEl.textContent) {
      try {
        var parsed = JSON.parse(configEl.textContent);
        if (parsed && typeof parsed === 'object') {
          var keys = Object.keys(parsed);
          for (var i = 0; i < keys.length; i++) {
            _assetMap[keys[i]] = parsed[keys[i]];
          }
        }
      } catch (err) {
        console.warn('[SemPKM.lazyLoad] Invalid #sempkm-lazy-assets JSON:', err);
      }
    }
    return _assetMap;
  }

  /**
   * Register or override a logical asset URL mapping at runtime.
   *
   * @param {string} logicalName - Logical asset key (e.g. 'vendor-graph.js')
   * @param {string} url         - Resolved URL path
   */
  function registerAsset(logicalName, url) {
    if (!logicalName || !url) return;
    _getAssetMap()[logicalName] = url;
  }

  /**
   * Resolve a logical asset name to its production hashed URL (from config)
   * or dev-mode fallback (/js/<name> or /css/<name>). Direct URLs starting with
   * '/', 'http://', 'https://', or './' are returned unchanged.
   *
   * @param {string} nameOrUrl
   * @returns {string}
   */
  function resolveAsset(nameOrUrl) {
    if (!nameOrUrl) return '';
    if (
      nameOrUrl.indexOf('/') === 0 ||
      nameOrUrl.indexOf('http://') === 0 ||
      nameOrUrl.indexOf('https://') === 0 ||
      nameOrUrl.indexOf('./') === 0
    ) {
      return nameOrUrl;
    }

    var map = _getAssetMap();
    if (map[nameOrUrl]) {
      return map[nameOrUrl];
    }

    if (nameOrUrl.slice(-3) === '.js') {
      return '/js/' + nameOrUrl;
    }
    if (nameOrUrl.slice(-4) === '.css') {
      return '/css/' + nameOrUrl;
    }
    return '/' + nameOrUrl;
  }

  /**
   * Dynamically load a JS script once, deduplicating concurrent requests.
   *
   * @param {string} nameOrUrl - Logical asset name or direct URL
   * @param {{ module?: boolean, attrs?: Object<string, string> }} [opts]
   * @returns {Promise<void>}
   */
  function loadScript(nameOrUrl, opts) {
    var url = resolveAsset(nameOrUrl);
    if (!url) {
      return Promise.reject(new Error('[SemPKM.lazyLoad] Missing script URL'));
    }

    if (_scriptPromises[url]) {
      return _scriptPromises[url];
    }

    // Check if a matching <script> tag is already in the DOM
    if (typeof document !== 'undefined') {
      var existing = document.querySelector('script[src="' + url.replace(/"/g, '\\"') + '"]');
      if (existing) {
        if (existing.dataset && existing.dataset.sempkmLoaded === 'true') {
          _scriptPromises[url] = Promise.resolve();
          return _scriptPromises[url];
        }
        // Existing static <script defer> tag that has not yet executed before DOMContentLoaded
        var isDeferredPending = Boolean(
          (existing.defer || (typeof existing.hasAttribute === 'function' && existing.hasAttribute('defer'))) &&
          (document.readyState === 'loading' || !_domContentLoaded)
        );
        if (isDeferredPending) {
          var deferPromise = new Promise(function (resolve, reject) {
            var settled = false;
            function cleanup() {
              if (typeof existing.removeEventListener === 'function') {
                existing.removeEventListener('load', onLoad);
                existing.removeEventListener('error', onError);
              }
              if (typeof document.removeEventListener === 'function') {
                document.removeEventListener('DOMContentLoaded', onLoad);
              }
            }
            function onLoad() {
              if (settled) return;
              settled = true;
              cleanup();
              if (existing.dataset) {
                existing.dataset.sempkmLoaded = 'true';
              }
              resolve();
            }
            function onError() {
              if (settled) return;
              settled = true;
              cleanup();
              delete _scriptPromises[url];
              reject(new Error('[SemPKM.lazyLoad] Failed to load script: ' + url));
            }
            if (typeof existing.addEventListener === 'function') {
              existing.addEventListener('load', onLoad, { once: true });
              existing.addEventListener('error', onError, { once: true });
            }
            if (typeof document.addEventListener === 'function') {
              document.addEventListener('DOMContentLoaded', onLoad, { once: true });
            }
          });
          _scriptPromises[url] = deferPromise;
          return deferPromise;
        }
        // Existing static script tag in HTML (already parsed/executed)
        if (!existing.dataset || existing.dataset.sempkmLoading !== 'true') {
          _scriptPromises[url] = Promise.resolve();
          return _scriptPromises[url];
        }
      }
    }

    var options = opts || {};
    var promise = new Promise(function (resolve, reject) {
      if (typeof document === 'undefined') {
        reject(new Error('[SemPKM.lazyLoad] document is unavailable'));
        return;
      }

      var script = document.createElement('script');
      script.src = url;
      script.async = true;
      if (options.module) {
        script.type = 'module';
      }
      if (options.attrs && typeof options.attrs === 'object') {
        var attrKeys = Object.keys(options.attrs);
        for (var i = 0; i < attrKeys.length; i++) {
          script.setAttribute(attrKeys[i], options.attrs[attrKeys[i]]);
        }
      }
      script.dataset.sempkmLoading = 'true';

      script.addEventListener('load', function () {
        delete script.dataset.sempkmLoading;
        script.dataset.sempkmLoaded = 'true';
        resolve();
      }, { once: true });

      script.addEventListener('error', function () {
        delete _scriptPromises[url];
        if (script.parentNode) {
          script.parentNode.removeChild(script);
        }
        reject(new Error('[SemPKM.lazyLoad] Failed to load script: ' + url));
      }, { once: true });

      (document.head || document.documentElement).appendChild(script);
    });

    _scriptPromises[url] = promise;
    return promise;
  }

  /**
   * Dynamically load a CSS stylesheet once, deduplicating concurrent requests.
   *
   * @param {string} nameOrUrl - Logical asset name or direct URL
   * @param {{ id?: string }} [opts]
   * @returns {Promise<void>}
   */
  function loadStyle(nameOrUrl, opts) {
    var url = resolveAsset(nameOrUrl);
    if (!url) {
      return Promise.reject(new Error('[SemPKM.lazyLoad] Missing stylesheet URL'));
    }

    if (_stylePromises[url]) {
      return _stylePromises[url];
    }

    if (typeof document !== 'undefined') {
      var existing = document.querySelector('link[rel="stylesheet"][href="' + url.replace(/"/g, '\\"') + '"]');
      if (existing) {
        _stylePromises[url] = Promise.resolve();
        return _stylePromises[url];
      }
    }

    var options = opts || {};
    var promise = new Promise(function (resolve, reject) {
      if (typeof document === 'undefined') {
        reject(new Error('[SemPKM.lazyLoad] document is unavailable'));
        return;
      }

      var link = document.createElement('link');
      link.rel = 'stylesheet';
      link.href = url;
      if (options.id) {
        link.id = options.id;
      }

      link.addEventListener('load', function () {
        resolve();
      }, { once: true });

      link.addEventListener('error', function () {
        delete _stylePromises[url];
        if (link.parentNode) {
          link.parentNode.removeChild(link);
        }
        reject(new Error('[SemPKM.lazyLoad] Failed to load stylesheet: ' + url));
      }, { once: true });

      (document.head || document.documentElement).appendChild(link);
    });

    _stylePromises[url] = promise;
    return promise;
  }

  /**
   * Ensure Cytoscape + fcose + dagre bundle is loaded.
   * @returns {Promise<Function>} window.cytoscape
   */
  function ensureCytoscape() {
    if (typeof window.cytoscape === 'function') {
      return Promise.resolve(window.cytoscape);
    }
    return loadScript('vendor-graph.js').then(function () {
      if (typeof window.cytoscape !== 'function') {
        throw new Error('[SemPKM.lazyLoad] Cytoscape global unavailable after loading vendor-graph.js');
      }
      return window.cytoscape;
    });
  }

  /**
   * Ensure 3d-force-graph + Three.js + SpriteText bundle is loaded.
   * @returns {Promise<Function>} window.ForceGraph3D
   */
  function ensureGraph3D() {
    if (typeof window.ForceGraph3D === 'function') {
      return Promise.resolve(window.ForceGraph3D);
    }
    return loadScript('vendor-graph-3d.js').then(function () {
      if (typeof window.ForceGraph3D !== 'function') {
        throw new Error('[SemPKM.lazyLoad] ForceGraph3D global unavailable after loading vendor-graph-3d.js');
      }
      return window.ForceGraph3D;
    });
  }

  /**
   * Ensure GridStack CSS + JS are loaded.
   * @returns {Promise<Object>} window.GridStack
   */
  function ensureGridStack() {
    if (typeof window.GridStack !== 'undefined') {
      return Promise.resolve(window.GridStack);
    }
    return Promise.all([
      loadStyle('gridstack.css'),
      loadScript('gridstack.js')
    ]).then(function () {
      if (typeof window.GridStack === 'undefined') {
        throw new Error('[SemPKM.lazyLoad] GridStack global unavailable after loading gridstack.js');
      }
      return window.GridStack;
    });
  }

  /**
   * Ensure shared CodeMirror 6 core (window.CM_Core) is loaded.
   * @returns {Promise<Object>} window.CM_Core
   */
  function ensureCodeMirrorCore() {
    if (typeof window.CM_Core !== 'undefined') {
      return Promise.resolve(window.CM_Core);
    }
    return loadScript('codemirror-core.js').then(function () {
      if (typeof window.CM_Core === 'undefined') {
        throw new Error('[SemPKM.lazyLoad] CM_Core global unavailable after loading codemirror-core.js');
      }
      return window.CM_Core;
    });
  }

  /**
   * Ensure CodeMirror 6 Markdown bundle (window.CM_Markdown) is loaded.
   * Automatically loads shared codemirror-core.js first when configured.
   * @returns {Promise<Object>} window.CM_Markdown
   */
  function ensureCodeMirror() {
    if (typeof window.CM_Markdown !== 'undefined') {
      return Promise.resolve(window.CM_Markdown);
    }
    var cfg = _getAssetMap();
    var corePromise = (typeof window.CM_Core === 'undefined' && cfg && cfg['codemirror-core.js'])
      ? ensureCodeMirrorCore()
      : Promise.resolve();
    return corePromise.then(function () {
      return loadScript('codemirror-markdown.js');
    }).then(function () {
      if (typeof window.CM_Markdown === 'undefined') {
        throw new Error('[SemPKM.lazyLoad] CM_Markdown global unavailable after loading codemirror-markdown.js');
      }
      return window.CM_Markdown;
    });
  }

  /**
   * Ensure CodeMirror 6 SPARQL bundle (window.CM_Sparql) is loaded.
   * Automatically loads shared codemirror-core.js first when configured.
   * @returns {Promise<Object>} window.CM_Sparql
   */
  function ensureCodeMirrorSparql() {
    if (typeof window.CM_Sparql !== 'undefined') {
      return Promise.resolve(window.CM_Sparql);
    }
    var cfg = _getAssetMap();
    var corePromise = (typeof window.CM_Core === 'undefined' && cfg && cfg['codemirror-core.js'])
      ? ensureCodeMirrorCore()
      : Promise.resolve();
    return corePromise.then(function () {
      return loadScript('codemirror-sparql.js');
    }).then(function () {
      if (typeof window.CM_Sparql === 'undefined') {
        throw new Error('[SemPKM.lazyLoad] CM_Sparql global unavailable after loading codemirror-sparql.js');
      }
      return window.CM_Sparql;
    });
  }

  /**
   * Ensure Highlight.js (window.hljs) is loaded.
   * @returns {Promise<Object>} window.hljs
   */
  function ensureHighlight() {
    if (typeof window.hljs !== 'undefined') {
      return Promise.resolve(window.hljs);
    }
    return loadScript('vendor-highlight.js').then(function () {
      if (typeof window.hljs === 'undefined') {
        throw new Error('[SemPKM.lazyLoad] hljs global unavailable after loading vendor-highlight.js');
      }
      return window.hljs;
    });
  }

  /**
   * Ensure Driver.js tour CSS + JS are loaded.
   * @returns {Promise<Function>} window.driver.js.driver
   */
  function ensureDriver() {
    var existing = window.driver && window.driver.js && window.driver.js.driver;
    if (typeof existing === 'function') {
      return Promise.resolve(existing);
    }
    return Promise.all([
      loadStyle('vendor-tour.css'),
      loadScript('vendor-tour.js')
    ]).then(function () {
      var drv = window.driver && window.driver.js && window.driver.js.driver;
      if (typeof drv !== 'function') {
        throw new Error('[SemPKM.lazyLoad] Driver.js global unavailable after loading vendor-tour.js');
      }
      return drv;
    });
  }

  /**
   * Wrap a SemPKM function so that its required vendor global is loaded on demand
   * before invoking the underlying implementation. Keeps existing synchronous
   * templates and onclick handlers 100% backward-compatible with lazy bundles.
   */
  function _wrapLazyMethod(fnName, ensureFn, isReadyFn) {
    var orig = window.SemPKM[fnName];
    if (typeof orig !== 'function' || orig._sempkmLazyWrapped) return;

    var wrapped = function () {
      var self = this;
      var args = arguments;
      if (isReadyFn()) {
        return orig.apply(self, args);
      }
      return ensureFn().then(function () {
        return orig.apply(self, args);
      }).catch(function (err) {
        console.error('[SemPKM.lazyLoad] Failed to lazy-load dependency for ' + fnName + ':', err);
      });
    };
    wrapped._sempkmLazyWrapped = true;
    window.SemPKM[fnName] = wrapped;

    // Keep sempkm-shims.js global alias in sync if present
    if (window[fnName] === orig) {
      window[fnName] = wrapped;
    }
  }

  function _installCompatWrappers() {
    var hasCy = function () { return typeof window.cytoscape === 'function'; };
    var hasGraph3D = function () { return typeof window.ForceGraph3D === 'function'; };
    var hasDriver = function () {
      return Boolean(window.driver && window.driver.js && typeof window.driver.js.driver === 'function');
    };

    _wrapLazyMethod('initGraph', ensureCytoscape, hasCy);
    _wrapLazyMethod('initTboxGraph', ensureCytoscape, hasCy);
    _wrapLazyMethod('initGraph3D', ensureGraph3D, hasGraph3D);
    _wrapLazyMethod('startWelcomeTour', ensureDriver, hasDriver);
    _wrapLazyMethod('startCreateObjectTour', ensureDriver, hasDriver);
    _wrapLazyMethod('startDemoTour', ensureDriver, hasDriver);
    _wrapLazyMethod('startWalkthrough', ensureDriver, hasDriver);
    _wrapLazyMethod('startTourById', ensureDriver, hasDriver);
  }

  /**
   * Lazily highlight fenced code blocks after htmx swaps when hljs wasn't loaded
   * during initial Markdown render.
   */
  function _highlightCodeBlocksIn(root) {
    if (!root || !root.querySelectorAll) return;
    var blocks = root.querySelectorAll('pre code[class*="language-"]');
    if (!blocks.length) return;

    ensureHighlight().then(function (hljs) {
      for (var i = 0; i < blocks.length; i++) {
        var el = blocks[i];
        if (el.dataset && el.dataset.highlighted === 'yes') continue;
        try {
          if (typeof hljs.highlightElement === 'function') {
            hljs.highlightElement(el);
          }
        } catch (_) {
          // Ignore unknown language highlighting errors
        }
      }
    }).catch(function () {
      // Syntax highlighting is progressive enhancement — ignore load failure
    });
  }

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () {
        _domContentLoaded = true;
        _installCompatWrappers();
      }, { once: true });
    } else {
      _domContentLoaded = true;
      _installCompatWrappers();
    }

    if (!window.SemPKM._lazyHighlightBound) {
      window.SemPKM._lazyHighlightBound = true;
      document.addEventListener('htmx:afterSwap', function (evt) {
        var target = evt && evt.detail && evt.detail.target;
        if (target && typeof window.hljs === 'undefined') {
          _highlightCodeBlocksIn(target);
        }
      });
    }
  }

  window.SemPKM.lazyLoad = {
    loadScript: loadScript,
    loadStyle: loadStyle,
    resolveAsset: resolveAsset,
    registerAsset: registerAsset,
    ensureCytoscape: ensureCytoscape,
    ensureGraph3D: ensureGraph3D,
    ensureGridStack: ensureGridStack,
    ensureCodeMirrorCore: ensureCodeMirrorCore,
    ensureCodeMirror: ensureCodeMirror,
    ensureCodeMirrorSparql: ensureCodeMirrorSparql,
    ensureHighlight: ensureHighlight,
    ensureDriver: ensureDriver
  };
})();
