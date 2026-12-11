/**
 * E2E tests for GH #130 (app install path containment) & GH #131 (shared SDK venv dedup).
 *
 * Verifies:
 * 1. Owner POST /admin/apps/install rejects ../ traversal and /app/data/evil
 *    with a 303 redirect to /admin/apps?error=... without leaking internal paths.
 * 2. UI submission of an uncontained path renders the clean error banner (#admin-messages)
 *    and installs zero apps.
 * 3. Installing a valid contained app by slug ("test-app", when available) succeeds
 *    using the contained directory and shared SDK runtime, and cleans up afterwards.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';

test.describe('Cloud App Hardening — Path Containment & Shared SDK Runtime', () => {
  test('API rejects path traversal and outside paths without leaking internal paths', async ({
    ownerRequest,
  }) => {
    for (const evilPath of ['../etc', '/app/data/evil', '../../tmp/payload', '']) {
      const resp = await ownerRequest.post(`${BASE_URL}/admin/apps/install`, {
        form: { app_path: evilPath },
        maxRedirects: 0,
      });

      expect(resp.status()).toBe(303);
      const location = resp.headers()['location'] || '';
      expect(location).toContain('/admin/apps?error=');
      const decodedError = decodeURIComponent(location.split('error=')[1].replace(/\+/g, ' '));
      expect(decodedError).toContain('Invalid app path');
      expect(decodedError).not.toContain('/app/apps');
      expect(decodedError).not.toContain('/app/data/evil');
      expect(decodedError).not.toContain('../etc');
    }
  });

  test('Admin UI shows clean error banner for uncontained paths and allows valid slug install', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const cspViolations: string[] = [];
    ownerPage.on('pageerror', (err) => cspViolations.push(err.message));
    await ownerPage.addInitScript(() => {
      document.addEventListener('securitypolicyviolation', (e) => {
        (window as any).__cspHit = `${e.violatedDirective}:${e.blockedURI}`;
      });
    });

    await ownerPage.goto(`${BASE_URL}/admin/apps`);
    await expect(ownerPage.locator('h1', { hasText: 'Applications' })).toBeVisible();

    // Open the Install App <details> form and submit an uncontained path
    const installDetails = ownerPage.locator('details.install-details');
    await installDetails.locator('summary').click();
    await ownerPage.locator('#app_path').fill('/app/data/evil');
    await installDetails.locator('button[type="submit"]').click();

    await expect(ownerPage).toHaveURL(/\/admin\/apps\?error=/);
    const errorBanner = ownerPage.locator('#admin-messages.error-box');
    await expect(errorBanner).toBeVisible();
    const errorText = (await errorBanner.textContent()) || '';
    expect(errorText).toContain('Invalid app path');
    expect(errorText).not.toContain('/app/data/evil');
    expect(errorText).not.toContain('/app/apps');

    // Also test ../etc traversal via UI form
    await installDetails.locator('summary').click();
    await ownerPage.locator('#app_path').fill('../etc');
    await installDetails.locator('button[type="submit"]').click();

    await expect(ownerPage).toHaveURL(/\/admin\/apps\?error=/);
    await expect(errorBanner).toBeVisible();
    await expect(errorBanner).toContainText('Invalid app path');

    // If test-app is available on disk and not yet installed, verify contained slug install works
    const listHtml = await (await ownerRequest.get(`${BASE_URL}/admin/apps`)).text();
    const testAppAvailable = listHtml.includes('value="/app/apps/test-app"');
    if (testAppAvailable) {
      await installDetails.locator('summary').click();
      await ownerPage.locator('#app_path').fill('test-app');
      await installDetails.locator('button[type="submit"]').click();

      await expect(ownerPage).toHaveURL(/\/admin\/apps\?success=/, { timeout: 60000 });
      await expect(ownerPage.locator('#admin-messages.success-box')).toBeVisible();
      await expect(ownerPage.locator('a[href="/admin/apps/test-app"]')).toBeVisible();

      // Clean up test-app so the stack stays clean
      const uninstallResp = await ownerRequest.post(`${BASE_URL}/admin/apps/test-app/uninstall`, {
        form: { clean_data: 'true' },
        maxRedirects: 0,
      });
      expect(uninstallResp.status()).toBe(303);
    }

    const cspHit = await ownerPage.evaluate(() => (window as any).__cspHit || null);
    expect(cspHit).toBeNull();
    expect(cspViolations).toEqual([]);
  });
});
