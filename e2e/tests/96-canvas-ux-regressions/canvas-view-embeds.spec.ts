/**
 * Spatial Canvas View Embeds Regression E2E Tests (Wave 20 / v2.9.2)
 *
 * Verifies real user flows for embedding views into Spatial Canvas:
 * 1. Embed Picker Views tab lists Saved/Generic/Typed/Model views including
 *    Map View & Map: Event, supports live search filtering, and places a live
 *    Leaflet map iframe with zero errors.
 * 2. Embedding Graph views (both Model ViewSpecs like People Graph and generic
 *    Graph View) lazily loads Cytoscape.js cleanly with rendered nodes and zero
 *    "cytoscape is not defined" / "cytoscape.js is not loaded" errors.
 * 3. All other view renderers (Cards, 3D Graph, Kanban, Calendar, Timeline,
 *    Map auto-type, Tree, and custom Web Component views like Zettelkasten
 *    Card Deck) return X-Embed-Mode=1, styled embed shell, live DOM, and zero
 *    console/page errors.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

async function openFreshCanvas(page: any) {
  await page.goto(`${BASE_URL}/browser/`);
  await waitForWorkspace(page);

  await page.evaluate(() => {
    if (typeof (window as any).SemPKM?.openCanvasTab === 'function') {
      (window as any).SemPKM.openCanvasTab();
    }
  });

  await page.waitForSelector('#spatial-canvas-root', { timeout: 15_000 });
  await page.waitForFunction(
    () => Boolean((window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.mounted),
    undefined,
    { timeout: 15_000 },
  );
  await page.waitForTimeout(400);

  const sessionSelect = page.locator('[data-testid="spatial-canvas-page"] [data-role="session-select"]');
  await sessionSelect.selectOption('');
  await page.waitForTimeout(200);
}

test.describe('Spatial Canvas View Embeds Regressions (v2.9.2)', () => {
  test('Embed Picker lists & filters Map: Event and People Graph, and both render live inside canvas iframes', async ({
    ownerPage,
  }) => {
    const pageErrors: string[] = [];
    const consoleErrors: string[] = [];
    ownerPage.on('pageerror', (err) => pageErrors.push(String(err)));
    ownerPage.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });

    await openFreshCanvas(ownerPage);

    // 1. Open Embed Picker -> filter for "map" -> verify "Map: Event" appears and click it
    await ownerPage.click('.canvas-embed-picker-btn');
    await ownerPage.waitForSelector('.canvas-embed-picker .canvas-embed-picker-filter', { timeout: 8_000 });

    const filterInput = ownerPage.locator('.canvas-embed-picker .canvas-embed-picker-filter');
    await filterInput.fill('map');
    const eventMapItem = ownerPage.locator('.canvas-embed-picker-item', { hasText: 'Map: Event' }).first();
    await expect(eventMapItem).toBeVisible({ timeout: 5_000 });
    await eventMapItem.click();

    // Wait for the Map embed iframe to mount and render Leaflet
    const mapIframe = ownerPage.locator('.spatial-embed-iframe[src*="/browser/views/generic/map"]').first();
    await expect(mapIframe).toBeVisible({ timeout: 8_000 });
    const mapFrame = ownerPage.frameLocator('.spatial-embed-iframe[src*="/browser/views/generic/map"]').first();
    await expect(mapFrame.locator('.leaflet-container')).toBeVisible({ timeout: 12_000 });

    // 2. Open Embed Picker again -> filter for "People Graph" -> click it
    await ownerPage.click('.canvas-embed-picker-btn');
    await ownerPage.waitForSelector('.canvas-embed-picker .canvas-embed-picker-filter', { timeout: 8_000 });
    await ownerPage.locator('.canvas-embed-picker .canvas-embed-picker-filter').fill('People Graph');

    const peopleGraphItem = ownerPage.locator('.canvas-embed-picker-item', { hasText: 'People Graph' }).first();
    await expect(peopleGraphItem).toBeVisible({ timeout: 5_000 });
    await peopleGraphItem.click();

    // Wait for the Graph embed iframe to mount, load Cytoscape lazily, and render nodes
    const graphIframe = ownerPage.locator('.spatial-embed-iframe[src*="/browser/views/graph/"]').first();
    await expect(graphIframe).toBeVisible({ timeout: 8_000 });

    const graphFrameHandle = await graphIframe.elementHandle();
    const graphFrame = await graphFrameHandle!.contentFrame();
    expect(graphFrame).not.toBeNull();

    await graphFrame!.waitForFunction(
      () =>
        typeof (window as any).cytoscape === 'function' &&
        Boolean((window as any).SemPKM?._sempkmGraph) &&
        (window as any).SemPKM._sempkmGraph.nodes().length > 0,
      undefined,
      { timeout: 15_000 },
    );

    const graphDiag = await graphFrame!.evaluate(() => ({
      hasCy: typeof (window as any).cytoscape === 'function',
      nodeCount: (window as any).SemPKM?._sempkmGraph?.nodes?.()?.length || 0,
      canvasCount: document.querySelectorAll('#cy-container canvas').length,
      bodyText: (document.body.innerText || '').trim(),
    }));
    expect(graphDiag.hasCy).toBe(true);
    expect(graphDiag.nodeCount).toBeGreaterThan(0);
    expect(graphDiag.canvasCount).toBeGreaterThan(0);
    expect(graphDiag.bodyText).not.toContain('Failed to load graph data');
    expect(graphDiag.bodyText.toLowerCase()).not.toContain('not loaded');

    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
  });

  test('all embedded view renderers return X-Embed-Mode=1 and render live DOM with zero errors', async ({
    ownerPage,
  }) => {
    const availResp = await ownerPage.request.get(`${BASE_URL}/browser/views/available?include_generic=1`);
    expect(availResp.ok()).toBeTruthy();
    const avail = await availResp.json();
    const rendererTypes = new Set(avail.map((v: any) => v.renderer_type));
    expect(rendererTypes.has('map')).toBe(true);
    expect(rendererTypes.has('graph')).toBe(true);
    expect(rendererTypes.has('calendar')).toBe(true);
    expect(rendererTypes.has('timeline')).toBe(true);
    expect(rendererTypes.has('kanban')).toBe(true);
    expect(rendererTypes.has('tree')).toBe(true);

    const zettelSpec = avail.find((v: any) => v.renderer_type === 'zettel-deck');
    expect(zettelSpec).toBeDefined();

    const cases: Array<{
      name: string;
      url: string;
      readySelector: string;
    }> = [
      { name: 'generic/graph', url: '/browser/views/generic/graph?embed=1', readySelector: '#cy-container canvas' },
      { name: 'generic/graph-3d', url: '/browser/views/generic/graph-3d?embed=1', readySelector: '#fg3d-container canvas' },
      { name: 'generic/map (auto Event)', url: '/browser/views/generic/map?embed=1', readySelector: '.leaflet-container' },
      { name: 'generic/calendar', url: '/browser/views/generic/calendar?embed=1', readySelector: '.fc' },
      { name: 'generic/timeline (auto Event)', url: '/browser/views/generic/timeline?embed=1', readySelector: 'svg.gantt, .gantt-container' },
      { name: 'generic/kanban (auto Task)', url: '/browser/views/generic/kanban?embed=1', readySelector: '.kanban-column' },
      { name: 'generic/card', url: '/browser/views/generic/card?embed=1', readySelector: '.flip-card' },
      { name: 'generic/tree', url: '/browser/views/generic/tree?embed=1', readySelector: '.zt-view-root' },
      { name: 'spec/zettel-deck', url: zettelSpec.embed_url, readySelector: 'sempkm-zettel-card-deck' },
    ];

    await ownerPage.setViewportSize({ width: 420, height: 320 });

    for (const tc of cases) {
      const pageErrors: string[] = [];
      const consoleErrors: string[] = [];
      const onPageErr = (err: Error) => pageErrors.push(String(err));
      const onConsole = (msg: any) => {
        if (msg.type() === 'error') consoleErrors.push(msg.text());
      };
      ownerPage.on('pageerror', onPageErr);
      ownerPage.on('console', onConsole);

      const resp = await ownerPage.goto(`${BASE_URL}${tc.url}`, { waitUntil: 'domcontentloaded' });
      expect(resp?.status(), `${tc.name} HTTP status`).toBe(200);
      expect(resp?.headers()['x-embed-mode'], `${tc.name} X-Embed-Mode header`).toBe('1');

      await expect(ownerPage.locator('body.sempkm-embed-body .embed-view-container'), tc.name).toBeVisible({
        timeout: 5_000,
      });
      await expect(ownerPage.locator(tc.readySelector).first(), `${tc.name} rendered DOM`).toBeVisible({
        timeout: 15_000,
      });

      if (tc.name === 'spec/zettel-deck') {
        await ownerPage.waitForFunction(
          () => Boolean(customElements.get('sempkm-zettel-card-deck')),
          undefined,
          { timeout: 10_000 },
        );
      }

      ownerPage.off('pageerror', onPageErr);
      ownerPage.off('console', onConsole);

      expect(pageErrors, `${tc.name} pageerrors`).toEqual([]);
      expect(consoleErrors, `${tc.name} console errors`).toEqual([]);
    }
  });
});
