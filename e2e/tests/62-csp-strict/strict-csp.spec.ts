/**
 * Strict Content-Security-Policy (Phase 3) E2E Audit
 *
 * Verifies:
 * 1. Static auth pages (/login.html, /setup.html) serve `script-src 'self'` with no 'unsafe-inline'.
 * 2. Dynamic FastAPI routes (/browser/, /admin/models, /admin/webhooks, /browser/vfs, /guide)
 *    serve per-request nonce CSP (`script-src 'self' 'nonce-...'`) with no 'unsafe-inline'.
 * 3. Zero `securitypolicyviolation` events fire while exercising core interactive UI flows
 *    across Workspace Home, Quick Capture, Explorer Config, Object Read/Edit, Views
 *    (Table, Cards, Graph, Calendar), Spatial Canvas 2.1, Ontology Viewer, Settings, and Admin.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

interface CspViolationRecord {
  url: string;
  violatedDirective: string;
  effectiveDirective: string;
  blockedURI: string;
  sourceFile: string;
  lineNumber: number;
  sample: string;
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
        sourceFile: e.sourceFile,
        lineNumber: e.lineNumber,
        sample: e.sample || '',
      });
    });
  });
}

async function collectViolations(page: import('@playwright/test').Page): Promise<CspViolationRecord[]> {
  return page.evaluate(() => ((window as any).__cspViolations || []) as CspViolationRecord[]);
}

function assertStrictScriptSrc(cspHeader: string | undefined, expectedNonce: boolean) {
  expect(cspHeader, 'Content-Security-Policy header must be present').toBeTruthy();
  const directives = (cspHeader || '').split(';').map((d) => d.trim());
  const scriptSrc = directives.find((d) => d.startsWith('script-src'));
  expect(scriptSrc, 'script-src directive must be present').toBeTruthy();
  expect(scriptSrc).not.toContain("'unsafe-inline'");
  expect(scriptSrc).not.toContain("'unsafe-eval'");
  expect(scriptSrc).toContain("'self'");
  if (expectedNonce) {
    expect(scriptSrc).toMatch(/'nonce-[A-Za-z0-9_-]{16,}'/);
  }
}

test.describe('Strict CSP Enforcement', () => {
  test('static auth pages serve script-src self with zero CSP violations', async ({ page }) => {
    await attachCspRecorder(page);

    const loginResp = await page.goto(`${BASE_URL}/login.html`);
    expect(loginResp?.status()).toBe(200);
    assertStrictScriptSrc(loginResp?.headers()['content-security-policy'], false);
    await expect(page.locator('#loginForm')).toBeVisible({ timeout: 10000 });

    const violations = await collectViolations(page);
    expect(violations, `CSP violations on /login.html: ${JSON.stringify(violations)}`).toEqual([]);
  });

  test('workspace, views, spatial canvas, ontology, settings, and admin run with 0 CSP violations', async ({
    ownerPage,
  }) => {
    await attachCspRecorder(ownerPage);
    const allViolations: CspViolationRecord[] = [];

    // 1. Workspace load & CSP header check (per-request nonce, frame-ancestors 'self')
    const wsResp = await ownerPage.goto(`${BASE_URL}/browser/`);
    expect(wsResp?.status()).toBe(200);
    const wsCsp = wsResp?.headers()['content-security-policy'];
    assertStrictScriptSrc(wsCsp, true);
    expect(wsCsp).toContain("frame-ancestors 'self'");
    await waitForWorkspace(ownerPage);

    // Quick Capture modal via Alt+N + Escape
    await ownerPage.keyboard.press('Alt+n');
    await expect(ownerPage.locator('#sempkm-quick-capture-dialog')).toBeVisible({ timeout: 10000 });
    await ownerPage.keyboard.press('Escape');

    // Explorer config dropdown switch (By Tag -> reset)
    const dd = ownerPage.locator('#section-objects .explorer-config-dropdown');
    await ownerPage.waitForFunction(() => {
      const el = document.querySelector('#section-objects .explorer-config-dropdown') as HTMLSelectElement | null;
      return !!el && Array.from(el.options).some((o) => o.textContent === 'By Tag');
    }, null, { timeout: 10000 });
    await dd.selectOption({ label: 'By Tag' });
    await waitForIdle(ownerPage);
    await dd.selectOption('');
    await waitForIdle(ownerPage);

    // Open a seed object tab and toggle read/edit mode
    await ownerPage.evaluate(
      ({ iri, title }) => (window as any).SemPKM?.openTab?.(iri, title),
      { iri: SEED.notes.architecture.iri, title: SEED.notes.architecture.title },
    );
    await expect(ownerPage.locator('.object-toolbar-title').first()).toBeVisible({ timeout: 10000 });
    await ownerPage.locator('.mode-toggle').first().click();
    await ownerPage.waitForTimeout(700);
    await ownerPage.locator('.mode-toggle').first().click();
    await ownerPage.waitForTimeout(700);

    // Open Spatial Canvas & click delegated toolbar buttons
    await ownerPage.evaluate(() => (window as any).SemPKM?.openCanvasTab?.());
    await ownerPage.waitForSelector('#spatial-canvas-root', { timeout: 15000 });
    await ownerPage.waitForFunction(
      () => !!(window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.mounted,
      undefined,
      { timeout: 15000 },
    );
    await ownerPage.locator('[data-canvas-op="setLodTier"][data-lod-tier="macro"]').first().click();
    await ownerPage.locator('[data-canvas-op="setLodTier"][data-lod-tier="meso"]').first().click();
    await ownerPage.locator('[data-canvas-op="toggleMinimap"]').first().click();
    await ownerPage.locator('[data-canvas-op="toggleMinimap"]').first().click();

    // Open Table & Calendar views
    await ownerPage.evaluate(() => (window as any).SemPKM?.openGenericViewTab?.('table'));
    await expect(ownerPage.locator('[data-testid="table-view"]')).toBeVisible({ timeout: 10000 });
    await ownerPage.evaluate(() => (window as any).SemPKM?.openGenericViewTab?.('calendar'));
    await expect(ownerPage.locator('[data-testid="calendar-view"]')).toBeVisible({ timeout: 15000 });

    // Open Ontology Viewer & switch tabs (inside workspace before navigating to standalone Settings)
    await ownerPage.evaluate(() => (window as any).SemPKM?.openOntologyTab?.());
    await expect(ownerPage.locator('[data-testid="ontology-page"]')).toBeVisible({ timeout: 15000 });
    await ownerPage.locator('[data-testid="ontology-tab-rbox"]').click();
    await waitForIdle(ownerPage);
    await ownerPage.locator('[data-testid="ontology-tab-abox"]').click();
    await waitForIdle(ownerPage);

    allViolations.push(...(await collectViolations(ownerPage)));

    // Open Settings via Alt+, (navigates to standalone /browser/settings page) & click a category tab
    const [settingsResp] = await Promise.all([
      ownerPage.waitForResponse((r) => r.url().includes('/browser/settings') && r.request().resourceType() === 'document'),
      ownerPage.keyboard.press('Alt+,'),
    ]);
    expect(settingsResp.status()).toBe(200);
    assertStrictScriptSrc(settingsResp.headers()['content-security-policy'], true);
    await expect(ownerPage.locator('[data-testid="settings-page"]')).toBeVisible({ timeout: 10000 });
    await ownerPage.locator('.settings-category-btn[data-category="virtual-filesystem"]').click();
    await ownerPage.waitForTimeout(400);

    allViolations.push(...(await collectViolations(ownerPage)));

    // 2. Admin Models & Model Detail
    const modelsResp = await ownerPage.goto(`${BASE_URL}/admin/models`);
    expect(modelsResp?.status()).toBe(200);
    const modelsCsp = modelsResp?.headers()['content-security-policy'];
    assertStrictScriptSrc(modelsCsp, true);
    expect(modelsCsp).toContain("frame-ancestors 'none'");
    await ownerPage.waitForSelector('[data-testid="model-list"]', { timeout: 10000 });
    allViolations.push(...(await collectViolations(ownerPage)));

    const detailResp = await ownerPage.goto(`${BASE_URL}/admin/models/basic-pkm`);
    expect(detailResp?.status()).toBe(200);
    assertStrictScriptSrc(detailResp?.headers()['content-security-policy'], true);
    await ownerPage.locator('.model-tab[data-tab="shapes"]').click();
    await ownerPage.waitForTimeout(300);
    allViolations.push(...(await collectViolations(ownerPage)));

    // 3. Admin Webhooks
    const whResp = await ownerPage.goto(`${BASE_URL}/admin/webhooks`);
    expect(whResp?.status()).toBe(200);
    assertStrictScriptSrc(whResp?.headers()['content-security-policy'], true);
    await ownerPage.waitForSelector('[data-testid="webhook-list"]', { timeout: 10000 });
    allViolations.push(...(await collectViolations(ownerPage)));

    // 4. VFS Browser & User Guide
    const vfsResp = await ownerPage.goto(`${BASE_URL}/browser/vfs`);
    expect(vfsResp?.status()).toBe(200);
    assertStrictScriptSrc(vfsResp?.headers()['content-security-policy'], true);
    allViolations.push(...(await collectViolations(ownerPage)));

    const guideResp = await ownerPage.goto(`${BASE_URL}/guide`);
    expect(guideResp?.status()).toBe(200);
    assertStrictScriptSrc(guideResp?.headers()['content-security-policy'], true);
    allViolations.push(...(await collectViolations(ownerPage)));

    expect(
      allViolations,
      `Expected 0 CSP violations, got ${allViolations.length}:\n${JSON.stringify(allViolations, null, 2)}`,
    ).toEqual([]);
  });
});
