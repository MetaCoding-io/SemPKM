/**
 * Wave 13 — Cloud SSO (opt-in 404 when unconfigured), Owner Zero-Peek Toggle & Strict CSP E2E
 *
 * Verifies:
 * 1. GET /api/auth/cloud-sso returns 404 when CLOUD_SSO_PUBLIC_KEY is unset (self-hosted default).
 * 2. Owner sees "Cloud & Zero-Peek" settings tab ([data-testid="settings-tab-cloud-security"]),
 *    can toggle [data-testid="cloud-zero-peek-toggle"], and state persists across reloads.
 * 3. Non-owner (memberPage) does not see the Cloud & Zero-Peek tab and receives 403 on
 *    GET/POST /api/auth/cloud-sso/settings.
 * 4. Zero Content-Security-Policy violations fire during Settings interactions.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';

test.describe('Cloud SSO & Owner Zero-Peek Toggle', () => {
  test('cloud-sso returns 404 when unconfigured, owner toggles zero-peek with persistence, member receives 403, zero CSP violations', async ({
    ownerPage,
    ownerRequest,
    memberPage,
  }) => {
    const violations: Array<{ violatedDirective: string; sample: string }> = [];
    await ownerPage.addInitScript(() => {
      const w = window as any;
      w.__cspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        w.__cspViolations.push({
          violatedDirective: e.violatedDirective,
          sample: e.sample || '',
        });
      });
    });

    // 1. Self-hosted default: /api/auth/cloud-sso returns 404 when CLOUD_SSO_PUBLIC_KEY is unset
    const ssoDisabledResp = await ownerRequest.get(`${BASE_URL}/api/auth/cloud-sso`);
    expect(ssoDisabledResp.status()).toBe(404);

    // 2. Owner loads /browser/settings and opens Cloud & Zero-Peek tab
    const settingsResp = await ownerPage.goto(`${BASE_URL}/browser/settings`);
    expect(settingsResp?.status()).toBe(200);
    await expect(ownerPage.locator('[data-testid="settings-page"]')).toBeVisible({ timeout: 10000 });

    const tabBtn = ownerPage.locator('[data-testid="settings-tab-cloud-security"]');
    await expect(tabBtn).toBeVisible();
    await tabBtn.click();

    const toggleInput = ownerPage.locator('[data-testid="cloud-zero-peek-toggle"]');
    const toggleLabel = ownerPage.locator('label.settings-toggle:has([data-testid="cloud-zero-peek-toggle"])');
    await expect(toggleLabel).toBeVisible();

    const initialChecked = await toggleInput.isChecked();
    const targetState = !initialChecked;

    // Toggle and wait for POST /api/auth/cloud-sso/settings
    const [postResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/api/auth/cloud-sso/settings') && r.request().method() === 'POST',
      ),
      toggleLabel.click(),
    ]);
    expect(postResp.status()).toBe(200);
    const postBody = await postResp.json();
    expect(postBody.zero_peek_disabled).toBe(targetState);
    if (targetState) {
      await expect(toggleInput).toBeChecked();
    } else {
      await expect(toggleInput).not.toBeChecked();
    }

    // Reload and verify persisted state in UI + API
    await ownerPage.reload();
    await expect(ownerPage.locator('[data-testid="settings-page"]')).toBeVisible({ timeout: 10000 });
    await ownerPage.locator('[data-testid="settings-tab-cloud-security"]').click();
    if (targetState) {
      await expect(toggleInput).toBeChecked();
    } else {
      await expect(toggleInput).not.toBeChecked();
    }

    const apiGetResp = await ownerRequest.get(`${BASE_URL}/api/auth/cloud-sso/settings`);
    expect(apiGetResp.status()).toBe(200);
    expect((await apiGetResp.json()).zero_peek_disabled).toBe(targetState);

    // Restore initial state so environment stays clean
    const [restoreResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/api/auth/cloud-sso/settings') && r.request().method() === 'POST',
      ),
      toggleLabel.click(),
    ]);
    expect(restoreResp.status()).toBe(200);
    expect((await restoreResp.json()).zero_peek_disabled).toBe(initialChecked);

    const recorded = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
    violations.push(...recorded);
    expect(violations, `CSP violations detected: ${JSON.stringify(violations)}`).toEqual([]);

    // 3. Non-owner (member) cannot see the tab or call /api/auth/cloud-sso/settings
    const memberSettingsResp = await memberPage.goto(`${BASE_URL}/browser/settings`);
    expect(memberSettingsResp?.status()).toBe(200);
    await expect(memberPage.locator('[data-testid="settings-page"]')).toBeVisible({ timeout: 10000 });
    await expect(memberPage.locator('[data-testid="settings-tab-cloud-security"]')).toHaveCount(0);

    const memberGet = await memberPage.request.get(`${BASE_URL}/api/auth/cloud-sso/settings`);
    expect(memberGet.status()).toBe(403);

    const memberPost = await memberPage.request.post(`${BASE_URL}/api/auth/cloud-sso/settings`, {
      data: { zero_peek_disabled: true },
    });
    expect(memberPost.status()).toBe(403);
  });
});
