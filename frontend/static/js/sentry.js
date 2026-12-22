/**
 * Optional browser error reporting for SemPKM (Sentry protocol).
 *
 * Asks the backend whether error reporting is configured (SENTRY_DSN) and, only
 * then, loads the Sentry browser SDK bundle and initialises it. Nothing is
 * loaded or sent when the DSN is unset.
 *
 * - Events go through the same-origin tunnel (/api/monitoring/envelope), so the
 *   browser never contacts the collector directly and the CSP stays 'self'-only.
 * - Query strings, console output and element title/label text are stripped
 *   from events and breadcrumbs.
 * - Session replay is opt-in (sample rates default to 0). It masks all text,
 *   inputs and media and strips request-URL query strings unless the operator
 *   sets SENTRY_REPLAY_MASK_ALL=false, which records pages as the user saw
 *   them. Either way a replay records the address of each page it covers.
 */
(function () {
  "use strict";

  if (window.__sempkmSentryStarted) return;
  window.__sempkmSentryStarted = true;

  apiFetch("/api/monitoring/config", { silent: true })
    .then(function (res) {
      return res.json();
    })
    .then(function (config) {
      if (!config || !config.enabled || !config.dsn || !config.sdk_url) return;
      var script = document.createElement("script");
      script.src = config.sdk_url;
      script.async = true;
      script.onload = function () {
        start(config);
      };
      document.head.appendChild(script);
    })
    .catch(function () {
      // Config endpoint unavailable — error reporting stays off
    });

  function stripQuery(url) {
    if (typeof url !== "string") return url;
    return url.split("#")[0].split("?")[0];
  }

  // Click/keypress breadcrumbs describe the target as a CSS selector that can
  // include title/aria-label/alt/name values, which may hold user content.
  var CONTENT_ATTRS = /\[(?:title|aria-label|alt|name)="[^"]*"\]/g;

  function scrubBreadcrumb(crumb) {
    // Console output can contain anything the app logs, including user content
    if (crumb.category === "console") return null;
    if (crumb.data) {
      ["url", "from", "to"].forEach(function (key) {
        if (crumb.data[key]) crumb.data[key] = stripQuery(crumb.data[key]);
      });
    }
    if (typeof crumb.message === "string" && crumb.category && crumb.category.indexOf("ui.") === 0) {
      crumb.message = crumb.message.replace(CONTENT_ATTRS, "");
    }
    return crumb;
  }

  function scrubEvent(event) {
    if (event.request) {
      if (event.request.url) event.request.url = stripQuery(event.request.url);
      delete event.request.query_string;
      delete event.request.cookies;
      if (event.request.headers && event.request.headers.Referer) {
        event.request.headers.Referer = stripQuery(event.request.headers.Referer);
      }
    }
    // Frames from inline scripts use the page URL (with its query) as filename
    var values = (event.exception && event.exception.values) || [];
    values.forEach(function (value) {
      var frames = (value.stacktrace && value.stacktrace.frames) || [];
      frames.forEach(function (frame) {
        if (frame.filename) frame.filename = stripQuery(frame.filename);
        if (frame.abs_path) frame.abs_path = stripQuery(frame.abs_path);
      });
    });
    delete event.user;
    return event;
  }

  // Masked replays still carry request and navigation URLs in their custom
  // events (breadcrumbs, network spans); strip the query strings so search terms
  // and tokens stay local. The SDK only passes custom events to this hook, so
  // the page address in the recording's own metadata keeps its query string.
  var URL_KEYS = { href: 1, url: 1, description: 1, from: 1, to: 1 };

  function stripUrlFields(node, depth) {
    if (!node || typeof node !== "object" || depth > 6) return;
    Object.keys(node).forEach(function (key) {
      var value = node[key];
      if (typeof value === "string") {
        if (URL_KEYS[key]) node[key] = stripQuery(value);
      } else {
        stripUrlFields(value, depth + 1);
      }
    });
  }

  function scrubRecordingEvent(event) {
    if (event) stripUrlFields(event.data, 0);
    return event;
  }

  // Replay envelopes bypass beforeSend, so scrub their URL list in an event processor
  var replayUrlScrubber = {
    name: "SemPKMReplayUrlScrubber",
    processEvent: function (event) {
      if (event.type === "replay_event") {
        if (Array.isArray(event.urls)) event.urls = event.urls.map(stripQuery);
        if (event.request && event.request.url) {
          event.request.url = stripQuery(event.request.url);
        }
      }
      return event;
    },
  };

  function start(config) {
    var sdk = window.SemPKMSentrySDK;
    if (!sdk || typeof sdk.init !== "function") return;

    var integrations = [sdk.breadcrumbsIntegration({ console: false })];
    var replayOn =
      config.replay_session_sample_rate > 0 || config.replay_on_error_sample_rate > 0;
    if (replayOn && typeof sdk.replayIntegration === "function") {
      var mask = config.replay_mask_all !== false;
      var replayOptions = {
        maskAllText: mask,
        maskAllInputs: mask,
        blockAllMedia: mask,
      };
      if (mask) {
        replayOptions.beforeAddRecordingEvent = scrubRecordingEvent;
        integrations.push(replayUrlScrubber);
      }
      integrations.push(sdk.replayIntegration(replayOptions));
    }

    sdk.init({
      dsn: config.dsn,
      tunnel: config.tunnel || undefined,
      environment: config.environment || undefined,
      release: config.release || undefined,
      sendDefaultPii: false,
      integrations: integrations,
      replaysSessionSampleRate: replayOn ? config.replay_session_sample_rate : 0,
      replaysOnErrorSampleRate: replayOn ? config.replay_on_error_sample_rate : 0,
      beforeSend: scrubEvent,
      beforeBreadcrumb: scrubBreadcrumb,
    });
  }
})();
