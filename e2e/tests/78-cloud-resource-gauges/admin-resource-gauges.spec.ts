/**
 * Cloud Resource Telemetry & Admin Performance Gauges E2E Tests
 *
 * Verifies:
 * 1. Owner can view CPU, Memory, and Storage resource gauges on /admin/performance
 *    with progress bars, source pills, status badges, and zero CSP violations.
 * 2. HTMX navigation from /admin/ to /admin/performance renders resource gauges with styles.
 * 3. GET /api/admin/resources returns 200 JSON telemetry for owner, 403 for member,
 *    and 401 for unauthenticated callers.
 */
import { request } from '@playwright/test';
import { test, expect, BASE_URL } from '../../fixtures/auth';

test.describe('Cloud Resource Gauges & Telemetry API', () => {
  test('owner views resource gauges on /admin/performance with 0 CSP violations', async ({
    ownerPage,
  }) => {
    await ownerPage.addInitScript(() => {
      const w = window as any;
      w.__cspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        w.__cspViolations.push({
          violatedDirective: e.violatedDirective,
          blockedURI: e.blockedURI,
        });
      });
    });

    const resp = await ownerPage.goto(`${BASE_URL}/admin/performance`);
    expect(resp?.status()).toBe(200);

    const container = ownerPage.locator('[data-testid="resource-gauges"]');
    await expect(container).toBeVisible({ timeout: 10000 });

    for (const key of ['cpu', 'memory', 'storage']) {
      const card = ownerPage.locator(`[data-testid="gauge-${key}"]`);
      await expect(card).toBeVisible();
      await expect(card.locator('[role="progressbar"]')).toBeVisible();
      await expect(card.locator(`[data-testid="gauge-${key}-status"]`)).toHaveText(
        /^(ok|warning|critical)$/i,
      );
      await expect(card.locator(`[data-testid="gauge-${key}-percent"]`)).toHaveText(/^\d+(\.\d+)?%$/);
    }

    await expect(ownerPage.locator('[data-testid="gauge-cpu-source"]')).toHaveText(/^(cgroup v2|host)$/);
    await expect(ownerPage.locator('[data-testid="gauge-memory-source"]')).toHaveText(/^(cgroup v2|host)$/);
    await expect(ownerPage.locator('[data-testid="gauge-storage-source"]')).toHaveText('data volume');

    const violations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
    expect(violations).toEqual([]);
  });

  test('htmx navigation from /admin/ renders /admin/performance gauges with styles', async ({
    ownerPage,
  }) => {
    const resp = await ownerPage.goto(`${BASE_URL}/admin/`);
    expect(resp?.status()).toBe(200);

    const perfLink = ownerPage.locator('a[href="/admin/performance"]');
    await expect(perfLink).toBeVisible({ timeout: 10000 });
    await perfLink.click();

    const container = ownerPage.locator('[data-testid="resource-gauges"]');
    await expect(container).toBeVisible({ timeout: 10000 });
    await expect(ownerPage.locator('[data-testid="gauge-cpu"]')).toBeVisible();
    await expect(ownerPage.locator('[data-testid="gauge-memory"]')).toBeVisible();
    await expect(ownerPage.locator('[data-testid="gauge-storage"]')).toBeVisible();

    const gridDisplay = await ownerPage
      .locator('.resource-gauges-grid')
      .evaluate((el) => getComputedStyle(el).display);
    expect(gridDisplay).toBe('grid');
  });

  test('GET /api/admin/resources enforces owner-only access and returns telemetry JSON', async ({
    ownerRequest,
    memberPage,
  }) => {
    // Owner -> 200 JSON
    const ownerResp = await ownerRequest.get(`${BASE_URL}/api/admin/resources`);
    expect(ownerResp.status()).toBe(200);
    const data = await ownerResp.json();

    expect(typeof data.cpu.percent).toBe('number');
    expect(['cgroup_v2', 'host_proc']).toContain(data.cpu.source);
    expect(['ok', 'warning', 'critical']).toContain(data.cpu.status);
    expect(data.cpu.allocated_cores).toBeGreaterThan(0);

    expect(['cgroup_v2', 'host_proc']).toContain(data.memory.source);
    expect(data.memory.limit_bytes).toBeGreaterThan(0);
    expect(['ok', 'warning', 'critical']).toContain(data.memory.status);

    expect(data.storage.total_bytes).toBeGreaterThan(0);
    expect(['ok', 'warning', 'critical']).toContain(data.storage.status);
    expect(typeof data.headroom_warning).toBe('boolean');
    expect(typeof data.collected_at).toBe('string');

    // Member -> 403
    const memberApiResp = await memberPage.request.get(`${BASE_URL}/api/admin/resources`);
    expect(memberApiResp.status()).toBe(403);

    const memberUiResp = await memberPage.goto(`${BASE_URL}/admin/performance`);
    expect(memberUiResp?.status()).toBe(403);

    // Unauthenticated -> 401
    const anonCtx = await request.newContext({ baseURL: BASE_URL });
    try {
      const anonResp = await anonCtx.get(`${BASE_URL}/api/admin/resources`);
      expect(anonResp.status()).toBe(401);
    } finally {
      await anonCtx.dispose();
    }
  });
});
