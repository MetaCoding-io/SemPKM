/**
 * SemPKM Model Web Components Loader & Registration Registry
 *
 * Discovers installed Mental Model Web Component modules, stylesheets, and
 * custom renderers from GET /api/models/components, injects component CSS
 * once, dynamically imports trusted ES modules under strict CSP ('self'),
 * enforces the sempkm-* Custom Element tag prefix via
 * window.SemPKMComponents.register(tag, cls), and integrates with htmx swaps.
 */
(function () {
  'use strict';

  var TAG_RE = /^sempkm-[a-z0-9-]+$/;
  var registeredTags = new Map();
  var loadedStyles = new Set();
  var modulePromises = new Map();
  var catalog = [];
  var readyResolved = false;
  var activeLoadPromise = null;

  function validateTag(tag) {
    if (typeof tag !== 'string' || !TAG_RE.test(tag)) {
      throw new Error(
        'SemPKMComponents.register: tag must start with "sempkm-" and contain only lowercase [a-z0-9-], got: ' +
          String(tag)
      );
    }
  }

  function register(tag, cls) {
    validateTag(tag);
    if (typeof cls !== 'function') {
      throw new Error('SemPKMComponents.register: component class must be a constructor function');
    }
    if (typeof window.customElements !== 'undefined' && !window.customElements.get(tag)) {
      window.customElements.define(tag, cls);
    }
    registeredTags.set(tag, cls);
    return tag;
  }

  function injectStylesheet(url) {
    if (typeof url !== 'string' || url.indexOf('/api/models/') !== 0) {
      return;
    }
    if (loadedStyles.has(url)) {
      return;
    }
    if (document.head && document.head.querySelector('link[data-model-component-style="' + CSS.escape(url) + '"]')) {
      loadedStyles.add(url);
      return;
    }
    loadedStyles.add(url);
    if (!document.head) return;
    var link = document.createElement('link');
    link.rel = 'stylesheet';
    link.href = url;
    link.setAttribute('data-model-component-style', url);
    document.head.appendChild(link);
  }

  function importModule(url) {
    if (typeof url !== 'string' || url.indexOf('/api/models/') !== 0) {
      return Promise.resolve();
    }
    if (modulePromises.has(url)) {
      return modulePromises.get(url);
    }
    var p = import(url).catch(function (err) {
      modulePromises.delete(url);
      console.warn('SemPKMComponents: failed to import module', url, err);
    });
    modulePromises.set(url, p);
    return p;
  }

  function _findCustomElements(root) {
    if (!root || !root.querySelectorAll) return [];
    var found = [];
    if (root.tagName && root.tagName.toLowerCase().indexOf('sempkm-') === 0) {
      found.push(root);
    }
    var all = root.querySelectorAll('*');
    for (var i = 0; i < all.length; i++) {
      var el = all[i];
      if (el.tagName && el.tagName.toLowerCase().indexOf('sempkm-') === 0) {
        found.push(el);
      }
    }
    return found;
  }

  function _integrateSubtree(root) {
    var elements = _findCustomElements(root || document.body);
    for (var i = 0; i < elements.length; i++) {
      var el = elements[i];
      if (typeof el.onHtmxLoad === 'function') {
        try {
          el.onHtmxLoad(root);
        } catch (err) {
          console.warn('SemPKMComponents: onHtmxLoad error on', el.tagName, err);
        }
      }
      if (typeof window.htmx !== 'undefined' && typeof window.htmx.process === 'function') {
        try {
          window.htmx.process(el);
        } catch (_) {}
      }
      if (typeof window.lucide !== 'undefined' && typeof window.lucide.createIcons === 'function') {
        try {
          window.lucide.createIcons({ root: el });
        } catch (_) {}
      }
    }
  }

  function load(force) {
    if (activeLoadPromise && !force) {
      return activeLoadPromise;
    }
    activeLoadPromise = fetch('/api/models/components', {
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    })
      .then(function (resp) {
        if (resp.status === 401 || resp.status === 403 || !resp.ok) {
          return { components: [] };
        }
        return resp.json();
      })
      .then(function (payload) {
        var entries = (payload && Array.isArray(payload.components)) ? payload.components : [];
        catalog = entries;
        var imports = [];
        for (var i = 0; i < entries.length; i++) {
          var entry = entries[i];
          var styles = Array.isArray(entry.styles) ? entry.styles : [];
          for (var s = 0; s < styles.length; s++) {
            var styleUrl = typeof styles[s] === 'string' ? styles[s] : (styles[s] && styles[s].url);
            if (styleUrl) injectStylesheet(styleUrl);
          }
          if (entry.trust_level === 'trusted') {
            var modules = Array.isArray(entry.modules) ? entry.modules : [];
            for (var m = 0; m < modules.length; m++) {
              var modUrl = typeof modules[m] === 'string' ? modules[m] : (modules[m] && modules[m].url);
              if (modUrl) imports.push(importModule(modUrl));
            }
          }
        }
        return Promise.allSettled(imports).then(function () {
          readyResolved = true;
          if (document.body) {
            _integrateSubtree(document.body);
          }
          document.dispatchEvent(
            new CustomEvent('sempkm:components-ready', {
              detail: { tags: Array.from(registeredTags.keys()), count: entries.length },
            })
          );
          return catalog;
        });
      })
      .catch(function (err) {
        readyResolved = true;
        console.warn('SemPKMComponents: component discovery failed', err);
        return [];
      });

    return activeLoadPromise;
  }

  function _bindHtmxLifecycle() {
    if (!document.body) return;
    var handler = function (evt) {
      var target = (evt && evt.detail && (evt.detail.elt || evt.detail.target)) || evt.target;
      if (!target) return;
      if (readyResolved) {
        _integrateSubtree(target);
      } else {
        load(false).then(function () {
          _integrateSubtree(target);
        });
      }
    };
    document.body.addEventListener('htmx:load', handler);
    document.body.addEventListener('htmx:afterSettle', handler);
  }

  function _init() {
    _bindHtmxLifecycle();
    load(false);
  }

  window.SemPKMComponents = {
    register: register,
    load: load,
    reload: function () {
      return load(true);
    },
    injectStylesheet: injectStylesheet,
    importModule: importModule,
    getRegisteredTags: function () {
      return Array.from(registeredTags.keys());
    },
    getCatalog: function () {
      return catalog.slice();
    },
    isLoaded: function () {
      return readyResolved;
    },
    whenReady: function () {
      return activeLoadPromise || load(false);
    },
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', _init);
  } else {
    _init();
  }
})();
