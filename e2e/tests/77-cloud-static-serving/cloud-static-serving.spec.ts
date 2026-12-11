/**
 * Cloud Self-Contained Static Serving & Strict CSP Parity E2E Test
 *
 * Verifies against the isolated worktree stack:
 * 1. /api/health responds 200 JSON.
 * 2. Static auth pages (/login.html, /setup.html, /invite.html) serve strict
 *    `script-src 'self'` CSP (no 'nonce-' and no 'unsafe-inline'), security
 *    headers, and render with zero securitypolicyviolation events.
 * 3. Static JS/CSS (/js/auth.js, /css/theme.css), favicons (/favicon.svg,
 *    /favicon.ico), built /assets/ bundles, and /docs/guide/ files are served
 *    with expected cache headers.
 * 4. Path traversal attempts on /assets/ and /css/ return 404.
 * 5. Authenticated /browser/ workspace serves per-request nonce CSP with 0
 *    CSP violations.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

interface CspViolationRecord {
  url: string;
  violatedDirective: string;
  effectiveDirective: string;
  blockedURI: string;
}

async function attachCspRecorder(page: import('@playwright/test').Page) {
  await page.addInitScript(() => {
    const w = window as any;
    w.__cspViolations = w.__cspViolations || [];
    document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
      w.__cspViolations.push({
        url: window.location.href,
        violatedDirective: e.violatedDirective,
        effectiveDirective: e.effectiveDirective,
        blockedURI: e.blockedURI,
      });
    });
  });
}

async function collectViolations(page: import('@playwright/test').Page): Promise<CspViolationRecord[]> {
  return page.evaluate(() => ((window as any).__cspViolations || []) as CspViolationRecord[]);
}

function assertStrictStaticAuthCsp(cspHeader: string | undefined) {
  expect(cspHeader, 'Content-Security-Policy header must be present').toBeTruthy();
  const directives = (cspHeader || '').split(';').map((d) => d.trim());
  const scriptSrc = directives.find((d) => d.startsWith('script-src'));
  expect(scriptSrc).toBe("script-src 'self'");
  expect(cspHeader).toContain("object-src 'none'");
  expect(cspHeader).toContain("frame-ancestors 'none'");
}

test.describe('Cloud Self-Contained Static Serving & CSP Parity', () => {
  test('health, static assets, favicons, docs/guide, and traversal protection', async ({ request }) => {
    const healthResp = await request.get(`${BASE_URL}/api/health`);
    expect(healthResp.status()).toBe(200);
    const healthJson = await healthResp.json();
    expect(healthJson.status).toBeTruthy();

    const cssResp = await request.get(`${BASE_URL}/css/theme.css`);
    expect(cssResp.status()).toBe(200);
    expect(cssResp.headers()['cache-control']).toContain('no-store');

    const jsResp = await request.get(`${BASE_URL}/js/auth.js`);
    expect(jsResp.status()).toBe(200);
    expect(jsResp.headers()['cache-control']).toContain('no-store');

    for (const fav of ['/favicon.svg', '/favicon.ico']) {
      const favResp = await request.get(`${BASE_URL}${fav}`);
      expect(favResp.status()).toBe(200);
      expect(favResp.headers()['cache-control']).toContain('max-age=86400');
    }

    const manifestResp = await request.get(`${BASE_URL}/assets/manifest.json`);
    expect(manifestResp.status()).toBe(200);
    expect(manifestResp.headers()['cache-control']).toContain('immutable');
    const manifest = await manifestResp.json();
    const sampleAsset = manifest['auth.js'] || Object.values(manifest)[0];
    expect(sampleAsset).toBeTruthy();

    const assetResp = await request.get(`${BASE_URL}/assets/${sampleAsset}`);
    expect(assetResp.status()).toBe(200);
    expect(assetResp.headers()['cache-control']).toContain('immutable');

    const guideResp = await request.get(`${BASE_URL}/docs/guide/21-production-deployment.md`);
    expect(guideResp.status()).toBe(200);
    const guideText = await guideResp.text();
    expect(guideText).toContain('Dockerfile.cloud');

    for (const badPath of ['/assets/%2e%2e/etc/passwd', '/css/%2e%2e/etc/passwd']) {
      const badResp = await request.get(`${BASE_URL}${badPath}`);
      expect(badResp.status()).toBe(404);
    }
  });

  test('static auth pages serve strict script-src self with 0 CSP violations', async ({ context }) => {
    for (const path of ['/login.html', '/setup.html', '/invite.html']) {
      const authPage = await context.newPage();
      try {
        await attachCspRecorder(authPage);
        const resp = await authPage.goto(`${BASE_URL}${path}`);
        expect(resp?.status()).toBe(200);
        const headers = resp?.headers() || {};
        assertStrictStaticAuthCsp(headers['content-security-policy']);
        expect(headers['x-content-type-options']).toBe('nosniff');
        expect(headers['x-frame-options']).toBe('DENY');

        // /setup.html asynchronously redirects to /login.html once setup is complete;
        // isolating each auth page in its own page and waiting for networkidle avoids
        // racing that redirect against subsequent navigations or evaluate() calls.
        await authPage.waitForLoadState('networkidle').catch(() => {});
        const violations = await collectViolations(authPage);
        expect(violations, `CSP violations on ${path}: ${JSON.stringify(violations)}`).toEqual([]);
      } finally {
        await authPage.close();
      }
    }
  });

  test('authenticated workspace preserves per-request nonce CSP with 0 violations', async ({ ownerPage }) => {
    await attachCspRecorder(ownerPage);

    const wsResp = await ownerPage.goto(`${BASE_URL}/browser/`);
    expect(wsResp?.status()).toBe(200);
    const csp = wsResp?.headers()['content-security-policy'] || '';
    expect(csp).toMatch(/script-src 'self' 'nonce-[A-Za-z0-9_-]{16,}'/);
    expect(csp).toContain("frame-ancestors 'self'");
    await waitForWorkspace(ownerPage);

    const violations = await collectViolations(ownerPage);
    expect(violations).toEqual([]);
  });
});
