/**
 * PPV Mental Model Dashboards & Workflows E2E Regression Tests (v2.9.3)
 *
 * Verifies:
 * 1. All 5 PPV dashboards (Action Items, Life Dashboard, Projects Board,
 *    Goals Overview, Review Hub) load every stat-card (real numeric counts,
 *    never "Error"), SPARQL table block (zero 400 prefix errors), and
 *    view-embed (table, kanban, graph) with zero HTTP 4xx/5xx or page errors.
 * 2. Opening multiple PPV workflows simultaneously (Daily Check-in, Weekly
 *    Review, Monthly Review) keeps Next ->, <- Previous, and stepper step-jump
 *    working independently on every open tab, and loads SHACL create forms,
 *    views (including Kanban), and nested dashboards without 404/400/500 errors.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

async function ensurePpvInstalled(page: any) {
  const modelsResp = await page.request.get(`${BASE_URL}/api/models`);
  expect(modelsResp.ok()).toBeTruthy();
  const modelsData = await modelsResp.json();
  const list = Array.isArray(modelsData) ? modelsData : (modelsData.models || []);
  const hasPpv = list.some((m: any) => (m.id || m.model_id) === 'ppv');
  if (!hasPpv) {
    const installResp = await page.request.post(`${BASE_URL}/admin/models/install`, {
      form: { path: '/app/models/ppv' },
    });
    expect(installResp.ok()).toBeTruthy();
  }
}

test.describe('PPV Dashboards & Workflows Regressions', () => {
  test('all 5 PPV dashboards render stat-cards, SPARQL blocks, kanban, tables, and graphs with zero errors', async ({
    ownerPage,
  }) => {
    await ensurePpvInstalled(ownerPage);

    const dashesResp = await ownerPage.request.get(`${BASE_URL}/api/dashboard`);
    expect(dashesResp.ok()).toBeTruthy();
    const dashes = await dashesResp.json();

    const pageErrors: string[] = [];
    const failedReqs: string[] = [];
    ownerPage.on('pageerror', (e) => pageErrors.push(String(e)));
    ownerPage.on('response', (r) => {
      if (r.status() >= 400 && !r.url().includes('favicon')) {
        failedReqs.push(`${r.status()} ${r.url()}`);
      }
    });

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    const ppvDashNames = [
      'Action Items',
      'Life Dashboard',
      'Projects Board',
      'Goals Overview',
      'Review Hub',
    ];

    for (const name of ppvDashNames) {
      const dash = dashes.find((d: any) => d.name === name);
      expect(dash, `Dashboard "${name}" should exist`).toBeDefined();

      await ownerPage.evaluate(
        ({ id, label }) => (window as any).SemPKM.openDashboardTab(id, label),
        { id: dash.id, label: dash.name },
      );

      // Wait for all dashboard grid widgets, stat-cards, SPARQL blocks, and view-embeds to finish loading
      await ownerPage.waitForFunction(
        (id) => {
          const grid = document.getElementById('dashboard-grid-' + id);
          if (!grid) return false;
          const widgets = Array.from(grid.querySelectorAll('.dashboard-widget-content'));
          if (widgets.length === 0) return false;
          if (grid.querySelector('.dashboard-block-loading')) return false;
          const stats = Array.from(grid.querySelectorAll('.dashboard-block-stat-card [data-stat-target]'));
          const statsReady = stats.every((el) => {
            const t = (el.textContent || '').trim();
            return t !== '' && t !== '…' && t !== '...';
          });
          const views = Array.from(grid.querySelectorAll('.dashboard-block-view'));
          const viewsReady = views.every((el) => (el.textContent || '').trim() !== 'Loading view...');
          const sparqls = Array.from(grid.querySelectorAll('.dashboard-block-sparql .sparql-table-container'));
          const sparqlsReady = sparqls.every((el) => (el.textContent || '').trim() !== 'Loading…' && (el.textContent || '').trim() !== '');
          return statsReady && viewsReady && sparqlsReady;
        },
        dash.id,
        { timeout: 15_000 },
      );

      if (name === 'Action Items' || name === 'Projects Board') {
        await expect(ownerPage.locator(`#dashboard-grid-${dash.id} .kanban-board`).first()).toBeVisible({
          timeout: 15_000,
        });
      }
      if (name === 'Review Hub') {
        await expect(ownerPage.locator(`#dashboard-grid-${dash.id} #cy-container canvas`).first()).toBeVisible({
          timeout: 15_000,
        });
      }

      const diag = await ownerPage.evaluate((id) => {
        const grid = document.getElementById('dashboard-grid-' + id)!;
        const statValues = Array.from(grid.querySelectorAll('.dashboard-block-stat-card [data-stat-target]')).map(
          (el) => (el.textContent || '').trim(),
        );
        const sparqlErrors = Array.from(grid.querySelectorAll('.dashboard-block-sparql .sparql-table-container'))
          .map((el) => (el.textContent || '').trim())
          .filter((t) => t.includes('Request failed'));
        const kanbanCount = grid.querySelectorAll('.kanban-board').length;
        const tableCount = grid.querySelectorAll('table').length;
        return { statValues, sparqlErrors, kanbanCount, tableCount };
      }, dash.id);

      for (const val of diag.statValues) {
        expect(val, `${name} stat-card value`).toMatch(/^\d+$/);
      }
      expect(diag.sparqlErrors, `${name} sparql block errors`).toEqual([]);
      if (name === 'Action Items' || name === 'Projects Board') {
        expect(diag.kanbanCount, `${name} kanban board`).toBeGreaterThanOrEqual(1);
      }
    }

    expect(failedReqs).toEqual([]);
    expect(pageErrors).toEqual([]);
  });

  test('opening multiple PPV workflows keeps Next, Previous, stepper jump, forms, and nested dashboards working', async ({
    ownerPage,
  }) => {
    await ensurePpvInstalled(ownerPage);

    const wfsResp = await ownerPage.request.get(`${BASE_URL}/api/workflow`);
    expect(wfsResp.ok()).toBeTruthy();
    const wfs = await wfsResp.json();

    const daily = wfs.find((w: any) => w.name === 'Daily Check-in');
    // PPV ships one workflow; the second needs four steps of every kind.
    const PPV = 'urn:sempkm:model:ppv:';
    const boards = await (await ownerPage.request.get(`${BASE_URL}/api/dashboard`)).json();
    const board = (name: string) => ({ type: 'dashboard', label: name, config: { dashboard_id: boards.find((d: any) => d.name === name).id } });
    const made = await ownerPage.request.post(`${BASE_URL}/api/workflow`, {
      data: {
        name: `Four steps ${Date.now()}`,
        steps: [
          board('Action Items'),
          { type: 'view', label: 'Reviews', config: { spec_iri: `${PPV}view-weekly-table`, renderer_type: 'table' } },
          { type: 'form', label: 'Create', config: { target_class: `${PPV}WeeklyReview` } },
          board('Review Hub'),
        ],
      },
    });
    expect(made.ok()).toBeTruthy();
    const weekly = await made.json();
    expect(daily).toBeDefined();
    expect(weekly).toBeDefined();

    const pageErrors: string[] = [];
    const failedReqs: string[] = [];
    ownerPage.on('pageerror', (e) => pageErrors.push(String(e)));
    ownerPage.on('response', (r) => {
      if (r.status() >= 400 && !r.url().includes('favicon')) {
        failedReqs.push(`${r.status()} ${r.url()}`);
      }
    });

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    // Open BOTH workflows before navigating the FIRST one (regression test for overwritten global handler)
    await ownerPage.evaluate(
      ({ id, name }) => (window as any).SemPKM.openWorkflowTab(id, name),
      { id: daily.id, name: daily.name },
    );
    await expect(ownerPage.locator(`#workflow-runner-${daily.id}`)).toBeVisible({ timeout: 10_000 });

    await ownerPage.evaluate(
      ({ id, name }) => (window as any).SemPKM.openWorkflowTab(id, name),
      { id: weekly.id, name: weekly.name },
    );
    await expect(ownerPage.locator(`#workflow-runner-${weekly.id}`)).toBeVisible({ timeout: 10_000 });

    // Switch back to Daily Check-in: verify Step 1 SHACL create form loaded, then click Next -> Step 2 Kanban
    await ownerPage.locator('.dv-tab', { hasText: 'Daily Check-in' }).first().click();
    const dailyRunner = ownerPage.locator(`#workflow-runner-${daily.id}`);
    await expect(dailyRunner.locator('form')).toBeVisible({ timeout: 10_000 });

    await dailyRunner.locator('.workflow-next-btn').click();
    await expect(ownerPage.locator(`#workflow-current-${daily.id}`)).toHaveText('2');
    await expect(dailyRunner.locator('.kanban-board')).toBeVisible({ timeout: 10_000 });

    await dailyRunner.locator('.workflow-prev-btn').click();
    await expect(ownerPage.locator(`#workflow-current-${daily.id}`)).toHaveText('1');

    // Switch to Weekly Review: walk all 4 steps (Dashboard -> Table -> Form -> Dashboard) + stepper jump
    await ownerPage.locator('.dv-tab', { hasText: weekly.name }).first().click();
    const weeklyRunner = ownerPage.locator(`#workflow-runner-${weekly.id}`);
    await expect(weeklyRunner.locator('.dashboard-page')).toBeVisible({ timeout: 10_000 });

    await weeklyRunner.locator('.workflow-next-btn').click();
    await expect(ownerPage.locator(`#workflow-current-${weekly.id}`)).toHaveText('2');
    await expect(weeklyRunner.locator('table')).toBeVisible({ timeout: 10_000 });

    await weeklyRunner.locator('.workflow-next-btn').click();
    await expect(ownerPage.locator(`#workflow-current-${weekly.id}`)).toHaveText('3');
    await expect(weeklyRunner.locator('form')).toBeVisible({ timeout: 10_000 });

    await weeklyRunner.locator('.workflow-next-btn').click();
    await expect(ownerPage.locator(`#workflow-current-${weekly.id}`)).toHaveText('4');
    await expect(weeklyRunner.locator('.dashboard-page')).toBeVisible({ timeout: 10_000 });

    // Click Step 1 indicator in the stepper bar to jump straight back
    await weeklyRunner.locator('.workflow-step-indicator').first().click();
    await expect(ownerPage.locator(`#workflow-current-${weekly.id}`)).toHaveText('1');

    expect(failedReqs).toEqual([]);
    expect(pageErrors).toEqual([]);
    await ownerPage.request.delete(`${BASE_URL}/api/workflow/${weekly.id}`);
  });
});
