/**
 * E2E Tests for GH #21: Platform-rendered app settings UI + persistence + strict CSP.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';

test.describe('Platform App Settings UI (GH #21)', () => {
  test('auto-renders manifest AppSettingDef form, persists changes, supports API & reset with 0 CSP violations', async ({
    ownerPage,
    ownerRequest,
  }) => {
    test.setTimeout(180_000);

    const cspViolations: any[] = [];
    await ownerPage.addInitScript(() => {
      const w = window as any;
      w.__cspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        w.__cspViolations.push({
          violatedDirective: e.violatedDirective,
          blockedURI: e.blockedURI,
          sample: e.sample || '',
        });
      });
    });

    // Ensure clean state: uninstall media-scheduler if leftover from a prior run
    await ownerPage.goto(`${BASE_URL}/admin/apps`);
    await ownerPage.waitForLoadState('domcontentloaded');
    const existingCard = ownerPage.locator('.app-card, .model-card').filter({ hasText: /Media Scheduler/i });
    if ((await existingCard.count()) > 0) {
      await ownerPage.request.post(`${BASE_URL}/admin/apps/media-scheduler/uninstall`);
      await ownerPage.goto(`${BASE_URL}/admin/apps`);
      await ownerPage.waitForLoadState('domcontentloaded');
    }

    // 1. Install media-scheduler app (declares maxItemsPerPoll setting in manifest.yaml)
    const installResp = await ownerPage.request.post(`${BASE_URL}/admin/apps/install`, {
      form: { app_path: '/app/apps/media-scheduler' },
    });
    expect(installResp.status()).toBeLessThan(400);

    // Wait for app status to reach running
    await expect(async () => {
      const settingsResp = await ownerRequest.get(`${BASE_URL}/api/apps/media-scheduler/settings`);
      expect(settingsResp.status()).toBe(200);
    }).toPass({ timeout: 90_000, intervals: [2000, 3000, 5000] });

    // 2. Open platform-rendered app settings UI
    const pageResp = await ownerPage.goto(`${BASE_URL}/admin/apps/media-scheduler/settings`);
    expect(pageResp?.status()).toBe(200);
    await expect(ownerPage.locator('[data-testid="app-settings-page"]')).toBeVisible({ timeout: 10000 });
    await expect(ownerPage.locator('[data-testid="app-settings-form"]')).toBeVisible();

    const input = ownerPage.locator('[data-testid="app-setting-input-maxItemsPerPoll"]');
    await expect(input).toBeVisible();
    await expect(input).toHaveValue('50');

    // 3. Submit updated setting via UI form and verify persistence across reload
    await input.fill('77');
    await ownerPage.locator('[data-testid="app-settings-save"]').click();
    await expect(ownerPage.locator('[data-testid="app-settings-saved"]')).toBeVisible({ timeout: 10000 });

    await ownerPage.reload();
    await expect(ownerPage.locator('[data-testid="app-setting-input-maxItemsPerPoll"]')).toHaveValue('77');

    // 4. Verify JSON API reflects persisted value and allows API updates
    const getApiResp = await ownerRequest.get(`${BASE_URL}/api/apps/media-scheduler/settings`);
    expect(getApiResp.status()).toBe(200);
    const getApiData = await getApiResp.json();
    expect(getApiData.values.maxItemsPerPoll).toBe('77');

    const putApiResp = await ownerRequest.put(`${BASE_URL}/api/apps/media-scheduler/settings`, {
      data: { settings: { maxItemsPerPoll: '33' } },
    });
    expect(putApiResp.status()).toBe(200);
    expect((await putApiResp.json()).values.maxItemsPerPoll).toBe('33');

    await ownerPage.reload();
    await expect(ownerPage.locator('[data-testid="app-setting-input-maxItemsPerPoll"]')).toHaveValue('33');

    // 5. Reset to defaults restores manifest default ("50")
    await ownerPage.locator('[data-testid="app-settings-reset"]').click();
    await expect(ownerPage.locator('[data-testid="app-settings-saved"]')).toBeVisible({ timeout: 10000 });
    await expect(ownerPage.locator('[data-testid="app-setting-input-maxItemsPerPoll"]')).toHaveValue('50');

    // 6. Verify 0 CSP violations
    const recorded = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
    cspViolations.push(...recorded);
    expect(cspViolations).toEqual([]);

    // 7. Cleanup: uninstall media-scheduler
    await ownerPage.request.post(`${BASE_URL}/admin/apps/media-scheduler/uninstall`);
  });
});
