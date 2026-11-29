/**
 * 3D Graph View E2E Tests (WebGL / 3d-force-graph)
 *
 * Verifies:
 * 1. Opening 3D Graph View from the Explorer VIEWS section renders #fg3d-container
 *    and lazily loads the self-hosted vendor-graph-3d bundle (no external CDN).
 * 2. /browser/views/generic/graph-3d/data returns graph nodes, edges, and type_colors.
 * 3. Layout picker (#layout-picker-3d), Fit button ([data-action="graph-3d-fit"]),
 *    and toolbar filter ([data-input-action="filter-graph-3d"]) work via delegated
 *    CSP-safe handlers with ZERO securitypolicyviolation events.
 * 4. Embed endpoint (/browser/views/generic/graph-3d?embed=1) serves X-Embed-Mode: 1
 *    and renders #fg3d-container with zero CSP violations.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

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

test.describe('3D Graph View', () => {
  test('opens from Views explorer, lazy-loads local vendor-graph-3d, supports controls, and has 0 CSP violations', async ({
    ownerPage,
  }) => {
    await attachCspRecorder(ownerPage);

    const externalCdnRequests: string[] = [];
    const vendor3dRequests: string[] = [];
    ownerPage.on('request', (req) => {
      const url = req.url();
      if (url.includes('unpkg.com') || url.includes('jsdelivr.net') || url.includes('cdnjs.cloudflare.com')) {
        externalCdnRequests.push(url);
      }
      if (url.includes('vendor-graph-3d')) {
        vendor3dRequests.push(url);
      }
    });

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    // Before opening 3D Graph View, vendor-graph-3d must NOT be loaded yet (lazy-only)
    const loadedBeforeOpen = await ownerPage.evaluate(() => typeof (window as any).ForceGraph3D === 'function');
    expect(loadedBeforeOpen).toBe(false);
    expect(vendor3dRequests.length).toBe(0);

    // Expand VIEWS explorer section and click "3D Graph View"
    const viewsHeader = ownerPage.locator('#section-views .explorer-section-header');
    await viewsHeader.click();
    const graph3dEntry = ownerPage.locator('#views-tree .view-leaf[data-renderer="graph-3d"]');
    await expect(graph3dEntry).toBeVisible({ timeout: 10000 });
    await expect(graph3dEntry).toContainText('3D Graph View');
    await graph3dEntry.click();

    // Verify 3D graph container renders
    const container = ownerPage.locator('#fg3d-container[data-testid="graph-3d-view"]');
    await expect(container).toBeVisible({ timeout: 15000 });

    // Wait for lazy vendor-graph-3d bundle to finish loading and register window.ForceGraph3D
    await ownerPage.waitForFunction(
      () => typeof (window as any).ForceGraph3D === 'function',
      undefined,
      { timeout: 20000 },
    );
    expect(vendor3dRequests.length).toBeGreaterThanOrEqual(1);
    expect(externalCdnRequests).toEqual([]);

    // Verify WebGL canvas or graceful renderer fallback mounted inside #fg3d-container
    await ownerPage.waitForFunction(
      () => {
        const el = document.getElementById('fg3d-container');
        if (!el) return false;
        const hasCanvas = !!el.querySelector('canvas');
        const text = (el.textContent || '').trim();
        // Either canvas rendered or a terminal message (e.g. software WebGL unavailable)
        return hasCanvas || (text.length > 0 && !text.includes('Loading 3D graph'));
      },
      undefined,
      { timeout: 15000 },
    );

    // Verify Layout picker (#layout-picker-3d) options and change handler
    const layoutPicker = ownerPage.locator('#layout-picker-3d');
    await expect(layoutPicker).toBeVisible({ timeout: 10000 });
    const optionValues = await layoutPicker.locator('option:not([disabled])').evaluateAll((opts) =>
      opts.map((o) => (o as HTMLOptionElement).value),
    );
    expect(optionValues).toContain('d3-force-3d');
    expect(optionValues).toContain('ngraph');

    await layoutPicker.selectOption('ngraph');
    await expect(layoutPicker).toHaveValue('ngraph');
    await layoutPicker.selectOption('d3-force-3d');
    await expect(layoutPicker).toHaveValue('d3-force-3d');

    // Verify Fit button ([data-action="graph-3d-fit"]) is visible and clickable
    const fitBtn = ownerPage.locator('.graph-fit-btn[data-action="graph-3d-fit"]');
    await expect(fitBtn).toBeVisible();
    await expect(fitBtn).toContainText('Fit');
    await fitBtn.click();

    // Verify toolbar filter input ([data-input-action="filter-graph-3d"])
    const filterInput = ownerPage.locator('.view-filter-input[data-input-action="filter-graph-3d"]');
    await expect(filterInput).toBeVisible();
    await filterInput.fill('Note');
    await filterInput.fill('');

    // Zero CSP violations across the entire interaction
    const violations = await collectViolations(ownerPage);
    expect(
      violations,
      `Expected 0 CSP violations in 3D Graph View, got:\n${JSON.stringify(violations, null, 2)}`,
    ).toEqual([]);
  });

  test('generic graph-3d data endpoint returns nodes, edges, and type_colors', async ({
    ownerPage,
    ownerSessionToken,
  }) => {
    const api = ownerPage.context().request;
    const resp = await api.get(`${BASE_URL}/browser/views/generic/graph-3d/data`, {
      headers: { Cookie: `sempkm_session=${ownerSessionToken}` },
    });
    expect(resp.ok()).toBeTruthy();
    const data = await resp.json();
    expect(Array.isArray(data.nodes)).toBeTruthy();
    expect(Array.isArray(data.edges)).toBeTruthy();
    expect(typeof data.type_colors).toBe('object');
    expect(data.nodes.length).toBeGreaterThan(0);
  });

  test('embed mode renders 3D graph view cleanly with 0 CSP violations', async ({ ownerPage }) => {
    await attachCspRecorder(ownerPage);

    const resp = await ownerPage.goto(`${BASE_URL}/browser/views/generic/graph-3d?embed=1`);
    expect(resp?.status()).toBe(200);
    expect(resp?.headers()['x-embed-mode']).toBe('1');

    const container = ownerPage.locator('#fg3d-container[data-testid="graph-3d-view"]');
    await expect(container).toBeVisible({ timeout: 15000 });

    await ownerPage.waitForFunction(
      () => typeof (window as any).ForceGraph3D === 'function',
      undefined,
      { timeout: 20000 },
    );

    const violations = await collectViolations(ownerPage);
    expect(
      violations,
      `Expected 0 CSP violations in 3D Graph embed mode, got:\n${JSON.stringify(violations, null, 2)}`,
    ).toEqual([]);
  });
});
