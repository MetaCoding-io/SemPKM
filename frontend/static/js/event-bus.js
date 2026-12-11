/**
 * SemPKM Unified Multiplexed SSE Event Bus (Cross-Tab Leader Election).
 *
 * Uses Web Locks (navigator.locks) + BroadcastChannel('sempkm-sse') so that
 * across N open browser tabs, only ONE leader tab holds a live EventSource
 * connection to /api/events/stream and relays incoming typed events to all
 * sibling tabs. When the leader tab closes, the Web Lock releases automatically
 * and another tab promotes seamlessly. Falls back cleanly to a standalone
 * EventSource when navigator.locks or BroadcastChannel is unavailable.
 *
 * Public API: window.SemPKM.eventBus
 *   - subscribe(eventType, cb) -> unsubscribe()
 *   - start()
 *   - stop()
 *   - getState()
 *
 * Also dispatches CustomEvents on document:
 *   - sempkm:sse:<domain>      (e.g., sempkm:sse:lint, sempkm:sse:context, sempkm:sse:graph)
 *   - sempkm:sse:<eventType>   (e.g., sempkm:sse:lint:complete, sempkm:sse:context:update)
 */
(function (root) {
  'use strict';

  var STREAM_URL = '/api/events/stream';
  var CHANNEL_NAME = 'sempkm-sse';
  var LOCK_NAME = 'sempkm-sse-leader';

  var KNOWN_EVENTS = [
    'lint:complete',
    'context:update',
    'context:stale',
    'persona:switched',
    'inference:complete',
    'graph:event',
    'federation:inbox',
  ];

  var MAX_RECONNECT_MS = 30000;
  var BASE_RECONNECT_MS = 1000;

  function _generateTabId() {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return crypto.randomUUID();
    }
    return 'tab-' + Math.random().toString(36).slice(2) + '-' + Date.now().toString(36);
  }

  function _safeParseJSON(raw) {
    if (typeof raw !== 'string') return raw;
    try {
      return JSON.parse(raw);
    } catch (_err) {
      return { raw: raw };
    }
  }

  function createEventBus(options) {
    options = options || {};
    var streamUrl = options.url || STREAM_URL;
    var channelName = options.channelName || CHANNEL_NAME;
    var lockName = options.lockName || LOCK_NAME;
    var tabId = _generateTabId();

    var subscribers = Object.create(null); // eventType -> Set<fn>
    var eventSource = null;
    var channel = null;
    var releaseLockFn = null;
    var reconnectTimer = null;
    var reconnectAttempts = 0;
    var wakeVisibilityHandler = null;
    var wakeFocusHandler = null;
    var started = false;
    var generation = 0;

    var state = {
      status: 'idle', // idle | connecting | open | reconnecting | hibernated | stopped
      role: 'none', // none | leader | follower | standalone
      connected: false,
      lastEventAt: null,
    };

    function _totalSubscribers() {
      var total = 0;
      var keys = Object.keys(subscribers);
      for (var i = 0; i < keys.length; i++) {
        total += subscribers[keys[i]].size;
      }
      return total;
    }

    function _broadcast(message) {
      if (!channel) return;
      try {
        channel.postMessage(message);
      } catch (_err) {
        // Channel may already be closed during teardown
      }
    }

    function _broadcastLeaderState() {
      if (state.role !== 'leader') return;
      _broadcast({
        type: 'leader-state',
        originTabId: tabId,
        status: state.status,
        connected: state.connected,
        timestamp: Date.now(),
      });
    }

    function _dispatchDomEvents(eventType, data, meta) {
      if (typeof document === 'undefined' || typeof CustomEvent === 'undefined') {
        return;
      }
      var detail = {
        type: eventType,
        data: data,
        relayed: Boolean(meta && meta.relayed),
        timestamp: (meta && meta.timestamp) || Date.now(),
      };

      // Dispatch exact namespaced event: sempkm:sse:lint:complete
      try {
        document.dispatchEvent(
          new CustomEvent('sempkm:sse:' + eventType, { detail: detail })
        );
      } catch (_err) {
        // Ignore DOM dispatch errors in non-browser environments
      }

      // Also dispatch domain-level event: sempkm:sse:lint, sempkm:sse:context, sempkm:sse:graph
      var colonIdx = eventType.indexOf(':');
      if (colonIdx > 0) {
        var domain = eventType.slice(0, colonIdx);
        try {
          document.dispatchEvent(
            new CustomEvent('sempkm:sse:' + domain, { detail: detail })
          );
        } catch (_err2) {
          // Ignore
        }
      }
    }

    function _invokeSet(set, eventType, data, meta) {
      if (!set || set.size === 0) return;
      set.forEach(function (cb) {
        try {
          cb(data, eventType, meta);
        } catch (err) {
          if (typeof console !== 'undefined' && console.error) {
            console.error('[SemPKM.eventBus] Subscriber error for ' + eventType + ':', err);
          }
        }
      });
    }

    function _emitEvent(eventType, data, meta) {
      var ts = (meta && meta.timestamp) || Date.now();
      state.lastEventAt = ts;
      var eventMeta = {
        relayed: Boolean(meta && meta.relayed),
        timestamp: ts,
      };

      // Exact subscribers (e.g. 'lint:complete')
      _invokeSet(subscribers[eventType], eventType, data, eventMeta);

      // Domain-level subscribers (e.g. 'lint' receives 'lint:complete')
      var colonIdx = eventType.indexOf(':');
      if (colonIdx > 0) {
        var domain = eventType.slice(0, colonIdx);
        _invokeSet(subscribers[domain], eventType, data, eventMeta);
      }

      // Wildcard subscribers
      _invokeSet(subscribers['*'], eventType, data, eventMeta);

      // DOM CustomEvents for workspace modules and <sempkm-island> components
      _dispatchDomEvents(eventType, data, eventMeta);
    }

    function _handleIncomingSSE(eventType, rawData) {
      var data = _safeParseJSON(rawData);
      var ts = Date.now();
      if (state.role === 'leader') {
        _broadcast({
          type: 'sse-event',
          originTabId: tabId,
          eventType: eventType,
          data: data,
          timestamp: ts,
        });
      }
      _emitEvent(eventType, data, { relayed: false, timestamp: ts });
    }

    function _clearReconnectTimer() {
      if (reconnectTimer !== null) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
    }

    function _clearWakeListeners() {
      if (wakeVisibilityHandler && typeof document !== 'undefined' && typeof document.removeEventListener === 'function') {
        document.removeEventListener('visibilitychange', wakeVisibilityHandler);
      }
      wakeVisibilityHandler = null;
      if (wakeFocusHandler && typeof window !== 'undefined' && typeof window.removeEventListener === 'function') {
        window.removeEventListener('focus', wakeFocusHandler);
      }
      wakeFocusHandler = null;
    }

    function _closeEventSource() {
      _clearReconnectTimer();
      if (eventSource) {
        try {
          eventSource.close();
        } catch (_err) {
          // Ignore close errors
        }
        eventSource = null;
      }
    }

    function _openEventSource(myGen) {
      if (!started || myGen !== generation) return;
      if (typeof EventSource === 'undefined') {
        state.status = 'stopped';
        state.connected = false;
        return;
      }

      _clearWakeListeners();
      _closeEventSource();
      state.status = reconnectAttempts > 0 ? 'reconnecting' : 'connecting';
      state.connected = false;
      _broadcastLeaderState();

      var es = new EventSource(streamUrl);
      var closedByIdle = false;
      eventSource = es;

      es.onopen = function () {
        if (myGen !== generation) {
          es.close();
          return;
        }
        reconnectAttempts = 0;
        state.status = 'open';
        state.connected = true;
        _broadcastLeaderState();
      };

      es.onerror = function () {
        if (myGen !== generation || closedByIdle) return;
        state.status = 'reconnecting';
        state.connected = false;
        _broadcastLeaderState();

        // If browser gave up (readyState === CLOSED === 2), schedule backoff reconnect
        if (es.readyState === 2) {
          _closeEventSource();
          reconnectAttempts += 1;
          var delay = Math.min(
            MAX_RECONNECT_MS,
            BASE_RECONNECT_MS * Math.pow(2, Math.min(reconnectAttempts - 1, 5))
          );
          reconnectTimer = setTimeout(function () {
            reconnectTimer = null;
            _openEventSource(myGen);
          }, delay);
        }
      };

      es.addEventListener('server:idle-close', function () {
        if (myGen !== generation || !started) return;
        closedByIdle = true;
        _closeEventSource();

        var isHidden = typeof document !== 'undefined' && document.visibilityState === 'hidden';
        if (isHidden) {
          state.status = 'hibernated';
          state.connected = false;
          _broadcastLeaderState();
          _clearWakeListeners();

          var _wake = function () {
            if (!started || myGen !== generation) {
              _clearWakeListeners();
              return;
            }
            if (typeof document !== 'undefined' && document.visibilityState === 'hidden') {
              return;
            }
            _clearWakeListeners();
            reconnectAttempts = 0;
            _openEventSource(myGen);
          };

          if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
            wakeVisibilityHandler = function () {
              if (document.visibilityState === 'visible') {
                _wake();
              }
            };
            document.addEventListener('visibilitychange', wakeVisibilityHandler);
          }
          if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
            wakeFocusHandler = function () {
              _wake();
            };
            window.addEventListener('focus', wakeFocusHandler);
          }
          return;
        }

        state.status = 'reconnecting';
        state.connected = false;
        _broadcastLeaderState();
        reconnectTimer = setTimeout(function () {
          reconnectTimer = null;
          _openEventSource(myGen);
        }, 15000);
      });

      // Register listeners for all known typed SSE channels
      for (var i = 0; i < KNOWN_EVENTS.length; i++) {
        (function (evName) {
          es.addEventListener(evName, function (e) {
            if (myGen !== generation) return;
            _handleIncomingSSE(evName, e.data);
          });
        })(KNOWN_EVENTS[i]);
      }

      // Generic fallback for untyped message events
      es.onmessage = function (e) {
        if (myGen !== generation) return;
        var parsed = _safeParseJSON(e.data);
        if (parsed && typeof parsed === 'object' && typeof parsed.type === 'string') {
          _handleIncomingSSE(parsed.type, parsed.data !== undefined ? parsed.data : parsed);
        } else {
          _handleIncomingSSE('graph:event', parsed);
        }
      };
    }

    function _hasMultiTabPrimitives() {
      return (
        typeof navigator !== 'undefined' &&
        navigator.locks &&
        typeof navigator.locks.request === 'function' &&
        typeof BroadcastChannel === 'function'
      );
    }

    function _setupChannel(myGen) {
      if (channel) return;
      channel = new BroadcastChannel(channelName);
      channel.onmessage = function (e) {
        if (!started || myGen !== generation) return;
        var msg = e && e.data;
        if (!msg || typeof msg !== 'object' || msg.originTabId === tabId) {
          return;
        }
        if (msg.type === 'sse-event' && typeof msg.eventType === 'string') {
          _emitEvent(msg.eventType, msg.data, {
            relayed: true,
            timestamp: msg.timestamp || Date.now(),
          });
        } else if (msg.type === 'leader-state' && state.role === 'follower') {
          state.status = msg.status || 'connecting';
          state.connected = Boolean(msg.connected);
        }
      };
    }

    function _startLeaderElection(myGen) {
      state.role = 'follower';
      state.status = 'connecting';
      state.connected = false;
      _setupChannel(myGen);

      try {
        navigator.locks
          .request(lockName, function () {
            // If stop() was called while waiting for the lock, release immediately
            if (!started || myGen !== generation) {
              return Promise.resolve();
            }
            state.role = 'leader';
            _openEventSource(myGen);

            return new Promise(function (resolve) {
              releaseLockFn = resolve;
            });
          })
          .catch(function () {
            // Web Locks rejected (e.g. opaque origin or sandbox) -> standalone fallback
            if (!started || myGen !== generation) return;
            state.role = 'standalone';
            _openEventSource(myGen);
          });
      } catch (_err) {
        state.role = 'standalone';
        _openEventSource(myGen);
      }
    }

    function subscribe(eventType, cb) {
      if (typeof eventType !== 'string' || !eventType || typeof cb !== 'function') {
        return function () {};
      }
      if (!subscribers[eventType]) {
        subscribers[eventType] = new Set();
      }
      subscribers[eventType].add(cb);

      return function unsubscribe() {
        var set = subscribers[eventType];
        if (!set) return;
        set.delete(cb);
        if (set.size === 0) {
          delete subscribers[eventType];
        }
      };
    }

    function start() {
      if (started) return;
      started = true;
      generation += 1;
      var myGen = generation;
      reconnectAttempts = 0;

      if (_hasMultiTabPrimitives()) {
        _startLeaderElection(myGen);
      } else {
        state.role = 'standalone';
        _openEventSource(myGen);
      }
    }

    function stop() {
      if (!started && state.status === 'idle') {
        state.status = 'stopped';
        return;
      }
      started = false;
      generation += 1;
      _clearWakeListeners();
      _closeEventSource();

      if (releaseLockFn) {
        var release = releaseLockFn;
        releaseLockFn = null;
        try {
          release();
        } catch (_err) {
          // Ignore
        }
      }

      if (channel) {
        try {
          channel.close();
        } catch (_err2) {
          // Ignore
        }
        channel = null;
      }

      state.role = 'none';
      state.status = 'stopped';
      state.connected = false;
    }

    function getState() {
      return {
        status: state.status,
        role: state.role,
        connected: state.connected,
        tabId: tabId,
        url: streamUrl,
        channelName: channelName,
        lockName: lockName,
        lastEventAt: state.lastEventAt,
        subscriberCount: _totalSubscribers(),
      };
    }

    return {
      subscribe: subscribe,
      start: start,
      stop: stop,
      getState: getState,
    };
  }

  var eventBus = createEventBus();

  if (typeof root !== 'undefined' && root) {
    root.SemPKM = root.SemPKM || {};
    root.SemPKM.eventBus = eventBus;
    root.SemPKM.createEventBus = createEventBus;
  }

  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener('pagehide', function () {
      eventBus.stop();
    });
  }

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { eventBus: eventBus, createEventBus: createEventBus };
  }
})(typeof window !== 'undefined' ? window : globalThis);
