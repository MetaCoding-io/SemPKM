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
  test('Embed Picker organizes Generic & collapsible Model views, embeds Map View with framed Event pins and People Graph with Cytoscape', async ({
    ownerPage,
  }) => {
    const pageErrors: string[] = [];
    const consoleErrors: string[] = [];
    ownerPage.on('pageerror', (err) => pageErrors.push(String(err)));
    ownerPage.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });

    await openFreshCanvas(ownerPage);

    // 1. Open Embed Picker -> verify Generic Views + collapsed Model Views groups -> pick Map View
    await ownerPage.click('.canvas-embed-picker-btn');
    await ownerPage.waitForSelector('.canvas-embed-picker .canvas-embed-picker-filter', { timeout: 8_000 });

    const sectionTitles = await ownerPage.locator('.canvas-embed-picker-section').allTextContents();
    expect(sectionTitles.map((s) => s.trim())).toContain('Generic Views');
    expect(sectionTitles.map((s) => s.trim())).toContain('Model Views');
    const collapsedGroups = await ownerPage.locator('.canvas-embed-picker-group:not([open])').count();
    expect(collapsedGroups).toBeGreaterThan(0);

    const filterInput = ownerPage.locator('.canvas-embed-picker .canvas-embed-picker-filter');
    await filterInput.fill('Map View');
    const mapViewItem = ownerPage.locator('.canvas-embed-picker-item', { hasText: 'Map View' }).first();
    await expect(mapViewItem).toBeVisible({ timeout: 5_000 });
    await mapViewItem.click();

    // Wait for the Map embed iframe to mount, load Leaflet, and frame Event markers inside the map container
    const mapIframe = ownerPage.locator('.spatial-embed-iframe[src*="/browser/views/generic/map"]').first();
    await expect(mapIframe).toBeVisible({ timeout: 8_000 });
    const mapFrame = ownerPage.frameLocator('.spatial-embed-iframe[src*="/browser/views/generic/map"]').first();
    await expect(mapFrame.locator('.leaflet-container')).toBeVisible({ timeout: 12_000 });
    await expect(mapFrame.locator('.map-pin-marker').first()).toBeVisible({ timeout: 12_000 });

    const mapFrameHandle = await mapIframe.elementHandle();
    const mapContentFrame = await mapFrameHandle!.contentFrame();
    const pinBoundsCheck = await mapContentFrame!.evaluate(() => {
      const mapRect = document.querySelector('.map-container')?.getBoundingClientRect();
      const pins = Array.from(document.querySelectorAll('.map-pin-marker')).map((el) => {
        const r = el.getBoundingClientRect();
        return {
          title: el.getAttribute('title') || '',
          insideMap: Boolean(
            mapRect &&
              r.left >= mapRect.left - 2 &&
              r.right <= mapRect.right + 2 &&
              r.top >= mapRect.top - 2 &&
              r.bottom <= mapRect.bottom + 2,
          ),
        };
      });
      return { pinCount: pins.length, allInside: pins.length > 0 && pins.every((p) => p.insideMap) };
    });
    expect(pinBoundsCheck.pinCount).toBeGreaterThan(0);
    expect(pinBoundsCheck.allInside).toBe(true);

    // 2. Open Embed Picker again -> filter for "People Graph" (auto-opens Basic PKM group) -> click it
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
