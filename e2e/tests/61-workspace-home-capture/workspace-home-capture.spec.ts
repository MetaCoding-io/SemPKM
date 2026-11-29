/**
 * Workspace Home & Global Quick Capture E2E Tests
 *
 * Covers:
 * - GET /browser/home partial returns actionable Workspace Home markup
 * - Workspace Home in /browser/ watermark loads without stuck skeletons or errors,
 *   showing Quick Actions, Recent Objects, and Saved Spatial Canvases
 * - Global Quick Capture via Explorer `+ Capture` button (#quick-capture-btn) and
 *   via `Alt+N` keyboard shortcut: opens native <dialog>, creates an object via atomic
 *   @slot:qc_1 command, verifies persistence in triplestore, and closes cleanly
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED, TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace } from '../../helpers/wait-for';

test.describe('Workspace Home & Global Quick Capture', () => {
  test('Workspace Home loads without stuck skeletons and displays Quick Actions, Recent Objects & Saved Canvases', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const canvasName = `Home Watermark Canvas ${ts}`;

    // Seed a saved canvas session so Saved Spatial Canvases renders at least one entry
    const createCanvasResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: canvasName,
        document: {
          nodes: [
            {
              id: SEED.notes.architecture.iri,
              title: SEED.notes.architecture.title,
              uri: SEED.notes.architecture.iri,
              x: 120,
              y: 120,
            },
          ],
          edges: [],
        },
      },
    });
    expect(createCanvasResp.ok()).toBeTruthy();
    const { session_id: sessionId } = await createCanvasResp.json();

    try {
      // 1. Direct HTML partial check on GET /browser/home
      const homeApiResp = await ownerRequest.get(`${BASE_URL}/browser/home`, {
        headers: { 'HX-Request': 'true' },
      });
      expect(homeApiResp.ok()).toBeTruthy();
      const homeHtml = await homeApiResp.text();
      expect(homeHtml).toContain('data-testid="workspace-home-content"');
      expect(homeHtml).toContain('Workspace Home');
      expect(homeHtml).toContain('Recent Objects');
      expect(homeHtml).toContain('Saved Spatial Canvases');

      // 2. Navigate to /browser/ with fresh empty storage -> Dockview watermark loads Workspace Home
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);

      const homeContent = ownerPage.locator('[data-testid="workspace-home-content"]');
      await expect(homeContent).toBeVisible({ timeout: 15000 });

      // Must NOT have stuck loading skeletons or error fallback state
      await expect(ownerPage.locator('.workspace-home-loading')).toHaveCount(0);
      await expect(ownerPage.locator('[data-testid="workspace-home-error"]')).toHaveCount(0);

      // Quick Actions strip is visible and populated
      await expect(homeContent.locator('[data-testid="wh-action-quick-capture"]')).toBeVisible();
      await expect(homeContent.locator('[data-testid="wh-action-new-note"]')).toBeVisible();
      await expect(homeContent.locator('[data-testid="wh-action-open-canvas"]')).toBeVisible();

      // Recent Objects section shows seed/existing objects
      const recentSection = homeContent.locator('[data-testid="wh-recent-objects"]');
      await expect(recentSection).toBeVisible();
      expect(await recentSection.locator('.wh-object-row').count()).toBeGreaterThan(0);

      // Saved Spatial Canvases section lists our seeded canvas
      const canvasesSection = homeContent.locator('[data-testid="wh-canvases"]');
      await expect(canvasesSection).toBeVisible();
      await expect(
        canvasesSection.locator('.wh-canvas-card', { hasText: canvasName }).first(),
      ).toBeVisible();
    } finally {
      await ownerRequest.delete(`${BASE_URL}/api/canvas/sessions/${sessionId}`).catch(() => {});
    }
  });

  test('Global Quick Capture via + Capture button and Alt+N creates objects and closes cleanly', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const cleanupEventIris: string[] = [];

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await expect(ownerPage.locator('[data-testid="workspace-home-content"]')).toBeVisible({
      timeout: 15000,
    });

    const dialog = ownerPage.locator('#sempkm-quick-capture-dialog');

    try {
      // ========== PART 1: Open via Explorer `+ Capture` button ==========
      const captureBtn = ownerPage.locator('#quick-capture-btn');
      await expect(captureBtn).toBeVisible();
      await captureBtn.click();

      await expect(dialog).toBeVisible({ timeout: 8000 });
      const isOpen1 = await dialog.evaluate((el: HTMLDialogElement) => el.open);
      expect(isOpen1).toBe(true);

      const title1 = `Quick Capture Button ${ts}`;
      await dialog.locator('#qc-type-select').selectOption(TYPES.Note);
      await dialog.locator('#qc-title-input').fill(title1);
      await dialog.locator('#qc-body-input').fill('Captured via + Capture button with [[Event Sourcing]].');

      const [cmdResp1] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/api/commands') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        dialog.locator('#qc-submit-btn').click(),
      ]);
      expect(cmdResp1.ok()).toBeTruthy();
      const cmdJson1 = await cmdResp1.json();
      if (cmdJson1.event_iri) cleanupEventIris.push(cmdJson1.event_iri);
      const createdIri1 = cmdJson1.results?.[0]?.iri;
      expect(createdIri1).toMatch(/^(urn:|https?:\/\/)/);

      // Created banner appears for rapid capture workflow
      await expect(dialog.locator('#qc-created-banner')).toBeVisible({ timeout: 5000 });
      await expect(dialog.locator('#qc-created-msg')).toContainText(title1);

      // Close cleanly via close button
      await dialog.locator('#qc-close-btn').click();
      await expect(dialog).toBeHidden({ timeout: 5000 });
      const isOpenAfterClose = await dialog.evaluate((el: HTMLDialogElement) => el.open);
      expect(isOpenAfterClose).toBe(false);

      // Verify object persisted in triplestore
      const ask1 = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: { query: `ASK FROM <urn:sempkm:current> { <${createdIri1}> a <${TYPES.Note}> }` },
      });
      expect(ask1.ok()).toBeTruthy();
      expect((await ask1.json()).boolean).toBe(true);

      // ========== PART 2: Open via `Alt+N` Global Shortcut & Create + Close ==========
      // Click neutral non-editable header so Alt+N is not swallowed by an input
      await ownerPage.locator('.workspace-home-title').click();
      await ownerPage.keyboard.press('Alt+n');

      await expect(dialog).toBeVisible({ timeout: 8000 });
      const isOpen2 = await dialog.evaluate((el: HTMLDialogElement) => el.open);
      expect(isOpen2).toBe(true);

      const title2 = `Quick Capture AltN ${ts}`;
      await dialog.locator('#qc-type-select').selectOption(TYPES.Note);
      await dialog.locator('#qc-title-input').fill(title2);
      await dialog.locator('#qc-body-input').fill('Captured via Alt+N global shortcut.');

      // Create & Open submits the atomic command and closes the modal automatically
      const [cmdResp2] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/api/commands') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        dialog.locator('#qc-create-open-btn').click(),
      ]);
      expect(cmdResp2.ok()).toBeTruthy();
      const cmdJson2 = await cmdResp2.json();
      if (cmdJson2.event_iri) cleanupEventIris.push(cmdJson2.event_iri);
      const createdIri2 = cmdJson2.results?.[0]?.iri;
      expect(createdIri2).toMatch(/^(urn:|https?:\/\/)/);

      // Dialog closes cleanly after Create & Open
      await expect(dialog).toBeHidden({ timeout: 5000 });
      const isOpenAfterCreateOpen = await dialog.evaluate((el: HTMLDialogElement) => el.open);
      expect(isOpenAfterCreateOpen).toBe(false);

      // Verify second object persisted in triplestore
      const ask2 = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: { query: `ASK FROM <urn:sempkm:current> { <${createdIri2}> a <${TYPES.Note}> }` },
      });
      expect(ask2.ok()).toBeTruthy();
      expect((await ask2.json()).boolean).toBe(true);
    } finally {
      for (const evIri of cleanupEventIris.reverse()) {
        await ownerRequest
          .post(`${BASE_URL}/browser/events/${encodeURIComponent(evIri)}/undo`)
          .catch(() => {});
      }
    }
  });
});
