// Lazy browser error-reporting bundle (errors only). Loaded by static/js/sentry.js
// only when the backend reports SENTRY_DSN is configured.
import { init, breadcrumbsIntegration, captureException } from '@sentry/browser';

window.SemPKMSentrySDK = { init, breadcrumbsIntegration, captureException };
