// Lazy browser error-reporting bundle with session replay. Loaded instead of
// vendor-sentry.js only when a replay sample rate is configured.
import {
  init,
  breadcrumbsIntegration,
  captureException,
  replayIntegration,
} from '@sentry/browser';

window.SemPKMSentrySDK = { init, breadcrumbsIntegration, captureException, replayIntegration };
