/**
 * Wave 22 UX Polish Regression E2E Tests
 *
 * Verifies:
 * 1. /browser/views/available?include_generic=1 avoids Cartesian renderer×type bloat
 *    (returns 9 clean generic views + model views tagged with source_model_label).
 * 2. Create & Review workflow renders Step 1 (form or inline type picker that opens
 *    a live SHACL form) and Step 2 (table view) with zero .workflow-step-error banners.
 * 3. Admin -> Available Models (e.g. Semantic Agents) provides a Details link/button
 *    to /admin/models/<id> showing full description, types, shapes, views, Documentation
 *    tab, and an Install Model action with zero console/page errors.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

test.describe('Wave 22 UX Polish Regressions', () => {
  test('available views endpoint returns clean generic and model-grouped entries without Cartesian bloat', async ({
    ownerPage,
  }) => {
    const resp = await ownerPage.request.get(`${BASE_URL}/browser/views/available?include_generic=1`);
    expect(resp.ok()).toBeTruthy();
    const items = await resp.json();

    const genericItems = items.filter((it: any) => it.source === 'generic');
    expect(genericItems.length).toBe(9);
    expect(genericItems.map((it: any) => it.label)).toContain('Map View');

    const modelItems = items.filter((it: any) => it.source === 'model');
    expect(modelItems.length).toBeGreaterThan(0);
    expect(modelItems.every((it: any) => typeof it.source_model_label === 'string' && it.source_model_label.length > 0)).toBe(true);
  });

  test('Create & Review workflow loads both Create and Review steps without configuration errors', async ({
    ownerPage,
  }) => {
    const pageErrors: string[] = [];
    const consoleErrors: string[] = [];
    ownerPage.on('pageerror', (err) => pageErrors.push(String(err)));
    ownerPage.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });

    const wfResp = await ownerPage.request.get(`${BASE_URL}/api/workflow`);
    expect(wfResp.ok()).toBeTruthy();
    const workflows = await wfResp.json();
    const createReview = workflows.find((w: any) => w.name === 'Create & Review');
    expect(createReview).toBeDefined();

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await ownerPage.evaluate((wf) => {
      (window as any).SemPKM?.openWorkflowTab?.(wf.id, wf.name);
    }, createReview);

    const runner = ownerPage.locator('.workflow-runner').first();
    await expect(runner).toBeVisible({ timeout: 10_000 });
    await expect(runner.locator('.workflow-step').first()).toBeVisible({ timeout: 10_000 });
    await expect(runner.locator('.workflow-step-error')).toHaveCount(0);

    // Step 1: either direct create form or inline type picker -> clicking a type loads create form
    const picker = runner.locator('.workflow-type-picker');
    if ((await picker.count()) > 0) {
      const noteOption = picker.locator('.workflow-type-option', { hasText: 'Note' }).first();
      await expect(noteOption).toBeVisible({ timeout: 5_000 });
      await noteOption.click();
    }
    await expect(runner.locator('form.object-form, [data-testid="object-form"]').first()).toBeVisible({
      timeout: 10_000,
    });

    // Step 2: click Next -> Review step renders live table view without error
    await runner.locator('.workflow-next-btn').click();
    await expect(runner.locator('.workflow-step-error')).toHaveCount(0);
    await expect(runner.locator('.view-table-container, table.view-table, .view-toolbar').first()).toBeVisible({
      timeout: 10_000,
    });

    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
  });

  test('Admin Available Models cards link to full preview detail page with docs and install button', async ({
    ownerPage,
  }) => {
    const pageErrors: string[] = [];
    const consoleErrors: string[] = [];
    ownerPage.on('pageerror', (err) => pageErrors.push(String(err)));
    ownerPage.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text());
    });

    await ownerPage.goto(`${BASE_URL}/admin/models`);
    const agentsCard = ownerPage.locator('.available-model-card[data-model-id="agents"]');
    await expect(agentsCard).toBeVisible({ timeout: 10_000 });

    const detailsBtn = agentsCard.locator('.available-model-details');
    await expect(detailsBtn).toHaveAttribute('href', '/admin/models/agents');
    await detailsBtn.click();

    await expect(ownerPage.locator('#model-detail-root h1')).toContainText('Semantic Agents', { timeout: 10_000 });
    await expect(ownerPage.locator('.available-model-status-pill')).toContainText('Not Installed');
    await expect(ownerPage.locator('.model-detail-install-form button[type="submit"]')).toBeVisible();

    const descText = (await ownerPage.locator('.model-description').textContent()) || '';
    expect(descText.trim().length).toBeGreaterThan(100);

    // Documentation tab loads README markdown cleanly for uninstalled available models
    await ownerPage.click('.model-tab[data-tab="docs"]');
    await expect(ownerPage.locator('#docs-content .error-box')).toHaveCount(0);
    await ownerPage.waitForFunction(
      () => ((document.querySelector('#docs-content')?.textContent || '').trim().length) > 100,
      undefined,
      { timeout: 10_000 },
    );

    expect(pageErrors).toEqual([]);
    expect(consoleErrors).toEqual([]);
  });
});
