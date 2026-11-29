/**
 * Admin Mental Model Migrations & Rollback E2E Tests
 *
 * Verifies:
 * 1. /admin/models and /admin/models/basic-pkm render cleanly under strict CSP
 *    with zero `securitypolicyviolation` events and zero console/page errors.
 * 2. Model detail page exposes all six tabs (including Shapes and Migrations)
 *    wired via delegated `data-action` handlers (zero inline `onclick=`).
 * 3. Clicking the Migrations tab loads the HTMX partial into `#migrations-content`,
 *    updates `aria-selected`, and renders the migration ledger / empty state.
 * 4. Migration REST API endpoints (`/api/models/{id}/migrations`,
 *    `/api/models/{id}/upgrade-plan`, `/api/models/{id}/migrations/{v}/rollback`)
 *    and HTMX admin endpoints (`/admin/models/{id}/upgrade-preview`,
 *    `/admin/models/{id}/migrations/{v}/rollback`) return expected responses
 *    and handle non-applicable upgrade/rollback requests cleanly.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEL } from '../../helpers/selectors';

interface CspViolationRecord {
  url: string;
  violatedDirective: string;
  effectiveDirective: string;
  blockedURI: string;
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
        sample: e.sample || '',
      });
    });
  });
}

async function collectViolations(page: import('@playwright/test').Page): Promise<CspViolationRecord[]> {
  return page.evaluate(() => ((window as any).__cspViolations || []) as CspViolationRecord[]);
}

test.describe('Admin Mental Model Migrations', () => {
  test('migrations tab, upgrade preview, rollback guard, and API endpoints work with 0 CSP/console errors', async ({
    ownerPage,
    ownerRequest,
  }) => {
    await attachCspRecorder(ownerPage);
    const consoleErrors: string[] = [];
    const pageErrors: string[] = [];
    const allViolations: CspViolationRecord[] = [];

    ownerPage.on('console', (msg) => {
      if (msg.type() === 'error') {
        consoleErrors.push(msg.text());
      }
    });
    ownerPage.on('pageerror', (err) => {
      pageErrors.push(String(err));
    });

    // 1. Admin Models list page
    const modelsResp = await ownerPage.goto(`${BASE_URL}/admin/models`);
    expect(modelsResp?.status()).toBe(200);
    const modelsCsp = modelsResp?.headers()['content-security-policy'] || '';
    expect(modelsCsp).toContain("script-src 'self' 'nonce-");
    expect(modelsCsp.split('style-src')[0]).not.toContain("'unsafe-inline'");

    await ownerPage.waitForSelector(SEL.admin.modelList, { timeout: 15000 });
    await expect(ownerPage.locator(SEL.admin.modelList)).toContainText('Basic PKM');
    allViolations.push(...(await collectViolations(ownerPage)));

    // 2. Model Detail page — verify all 6 tabs and strict-CSP tab attributes
    const detailResp = await ownerPage.goto(`${BASE_URL}/admin/models/basic-pkm`);
    expect(detailResp?.status()).toBe(200);
    const detailCsp = detailResp?.headers()['content-security-policy'] || '';
    expect(detailCsp).toContain("script-src 'self' 'nonce-");

    await ownerPage.waitForSelector('.model-detail-tabs', { timeout: 15000 });
    const tabs = ownerPage.locator('.model-detail-tabs .model-tab');
    await expect(tabs).toHaveCount(6);

    const expectedTabs = ['schema', 'shapes', 'docs', 'relationships', 'migrations', 'inference'];
    for (const tabName of expectedTabs) {
      const tab = ownerPage.locator(`.model-tab[data-tab="${tabName}"]`);
      await expect(tab).toBeVisible();
      await expect(tab).toHaveAttribute('role', 'tab');
      await expect(tab).toHaveAttribute('data-action', 'call');
      await expect(tab).toHaveAttribute('data-fn', 'switchModelTab');
      await expect(tab).toHaveAttribute('data-arg0', tabName);
      // Must not have legacy inline onclick handler
      expect(await tab.getAttribute('onclick')).toBeNull();
    }

    // 3. Click Migrations tab and verify HTMX partial loads cleanly
    const migrationsTab = ownerPage.locator('.model-tab[data-tab="migrations"]');
    const [migrationsPartialResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/admin/models/basic-pkm/migrations') && r.request().method() === 'GET',
      ),
      migrationsTab.click(),
    ]);
    expect(migrationsPartialResp.status()).toBe(200);

    await expect(migrationsTab).toHaveAttribute('aria-selected', 'true');
    await expect(ownerPage.locator('#migrations-panel')).toBeVisible();
    await expect(ownerPage.locator('#migrations-content-inner')).toBeVisible({ timeout: 10000 });
    await expect(ownerPage.locator('#migrations-content-inner')).toContainText(/No migrations recorded|Every migration applied/i);

    // Switch to Shapes and back to Migrations to verify tab toggling works cleanly
    const shapesTab = ownerPage.locator('.model-tab[data-tab="shapes"]');
    await shapesTab.click();
    await expect(shapesTab).toHaveAttribute('aria-selected', 'true');
    await expect(migrationsTab).toHaveAttribute('aria-selected', 'false');
    await expect(ownerPage.locator('#shapes-panel')).toBeVisible();
    await expect(ownerPage.locator('#migrations-panel')).toBeHidden();

    await migrationsTab.click();
    await expect(migrationsTab).toHaveAttribute('aria-selected', 'true');
    await expect(ownerPage.locator('#migrations-panel')).toBeVisible();
    allViolations.push(...(await collectViolations(ownerPage)));

    // 4. REST API verification: migrations ledger, upgrade-plan, and rollback guard
    const ledgerResp = await ownerRequest.get(`${BASE_URL}/api/models/basic-pkm/migrations`);
    expect(ledgerResp.status()).toBe(200);
    const ledgerJson = await ledgerResp.json();
    expect(ledgerJson.model_id).toBe('basic-pkm');
    expect(Array.isArray(ledgerJson.migrations)).toBe(true);

    const missingLedgerResp = await ownerRequest.get(`${BASE_URL}/api/models/nonexistent-model-xyz/migrations`);
    expect(missingLedgerResp.status()).toBe(404);

    // Upgrade plan is a read-only GET endpoint; when already at on-disk version it returns 200 with a warning
    const planResp = await ownerRequest.get(`${BASE_URL}/api/models/basic-pkm/upgrade-plan`);
    expect(planResp.status()).toBe(200);
    const planJson = await planResp.json();
    expect(planJson.model_id).toBe('basic-pkm');
    expect(planJson.from_version).toBe(planJson.to_version);
    expect(planJson.delete_count).toBe(0);
    expect(planJson.insert_count).toBe(0);
    expect(planJson.warnings.some((w: string) => /already at version/i.test(w))).toBe(true);

    // Upgrade plan for a nonexistent model returns structured 400
    const missingPlanResp = await ownerRequest.get(`${BASE_URL}/api/models/nonexistent-model-xyz/upgrade-plan`);
    expect(missingPlanResp.status()).toBe(400);
    const missingPlanJson = await missingPlanResp.json();
    expect(missingPlanJson.detail).toBeTruthy();

    // Rollback of an unapplied migration version returns structured 400
    const rollbackApiResp = await ownerRequest.post(
      `${BASE_URL}/api/models/basic-pkm/migrations/9.9.9/rollback`,
    );
    expect(rollbackApiResp.status()).toBe(400);
    const rollbackApiJson = await rollbackApiResp.json();
    expect(rollbackApiJson.detail).toBeTruthy();

    // 5. Admin HTMX endpoints: upgrade-preview renders #upgrade-preview cleanly, and rollback guard returns error box
    const previewHtmlResp = await ownerRequest.post(`${BASE_URL}/admin/models/basic-pkm/upgrade-preview`);
    expect(previewHtmlResp.status()).toBe(200);
    const previewHtml = await previewHtmlResp.text();
    expect(previewHtml).toContain('id="model-table"');
    expect(previewHtml).toContain('id="upgrade-preview"');
    expect(previewHtml).toContain('Apply upgrade');
    expect(previewHtml).toContain('Dismiss');
    expect(previewHtml).toContain('already at version');
    expect(previewHtml).not.toMatch(/\bonclick\s*=/i);

    const rollbackHtmlResp = await ownerRequest.post(
      `${BASE_URL}/admin/models/basic-pkm/migrations/9.9.9/rollback`,
    );
    expect(rollbackHtmlResp.status()).toBe(200);
    const rollbackHtml = await rollbackHtmlResp.text();
    expect(rollbackHtml).toContain('id="migrations-content-inner"');
    expect(rollbackHtml).toContain('class="error-box"');
    expect(rollbackHtml).not.toMatch(/\bonclick\s*=/i);

    // 6. Assert zero CSP violations and zero JS/console errors
    expect(
      allViolations,
      `Expected 0 CSP violations, got ${allViolations.length}: ${JSON.stringify(allViolations, null, 2)}`,
    ).toEqual([]);
    expect(
      pageErrors,
      `Expected 0 uncaught page errors, got: ${JSON.stringify(pageErrors)}`,
    ).toEqual([]);
    expect(
      consoleErrors,
      `Expected 0 console errors, got: ${JSON.stringify(consoleErrors)}`,
    ).toEqual([]);
  });
});
