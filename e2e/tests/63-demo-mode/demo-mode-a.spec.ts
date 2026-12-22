import { test, expect } from '@playwright/test';

const BASE_URL = process.env.TEST_BASE_URL || 'http://localhost:4030';

test.describe('Mode A Hosted Demo (DEMO_MODE=true)', () => {
  test('loads workspace anonymously with demo tour and CTA elements', async ({ page }) => {
    await page.goto(`${BASE_URL}/browser/`, { waitUntil: 'domcontentloaded' });
    await expect(page).toHaveURL(/\/browser\//);
    await expect(page.locator('#demo-tour-restart-btn')).toBeVisible({ timeout: 15000 });
    await expect(page.locator('#demo-cta-banner')).toBeAttached();
  });

  test('allows read-only SPARQL POST and blocks mutating POST/PUT/DELETE with 403', async ({ request }) => {
    const sparqlResp = await request.post(`${BASE_URL}/api/sparql`, {
      data: { query: 'SELECT (COUNT(DISTINCT ?s) AS ?c) WHERE { ?s a ?t }' },
    });
    expect(sparqlResp.status()).toBe(200);
    const sparqlJson = await sparqlResp.json();
    const count = Number(sparqlJson.results.bindings[0].c.value);
    expect(count).toBeGreaterThanOrEqual(150);

    const cmdResp = await request.post(`${BASE_URL}/api/commands`, {
      data: { command: 'object.create', params: { type: 'Note' } },
    });
    expect(cmdResp.status()).toBe(403);
    expect(await cmdResp.json()).toEqual({ error: 'Demo instance is read-only' });

    const approveResp = await request.post(`${BASE_URL}/api/copilot/approve`, {
      data: { query: 'SELECT * WHERE { ?s ?p ?o }' },
    });
    expect(approveResp.status()).toBe(403);

    const putResp = await request.put(`${BASE_URL}/api/canvas/default`, {
      data: { document: { nodes: [], edges: [] } },
    });
    expect(putResp.status()).toBe(403);
  });

  test('exposes seeded Spatial Canvases and all 11 Mental Models', async ({ request }) => {
    const modelsResp = await request.get(`${BASE_URL}/api/models`);
    expect(modelsResp.status()).toBe(200);
    const modelsData = await modelsResp.json();
    const modelsList = Array.isArray(modelsData) ? modelsData : modelsData.models || [];
    expect(modelsList.length).toBeGreaterThanOrEqual(11);

    const sessionsResp = await request.get(`${BASE_URL}/api/canvas/sessions/list`);
    expect(sessionsResp.status()).toBe(200);
    const sessionsData = await sessionsResp.json();
    const sessions = Array.isArray(sessionsData) ? sessionsData : sessionsData.sessions || [];
    expect(sessions.length).toBeGreaterThanOrEqual(2);
  });

  test('renders seeded Demo Dashboard blocks with real objects (not empty views)', async ({ request }) => {
    const block0 = await request.get(`${BASE_URL}/browser/dashboard/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/block/0`);
    expect(block0.status()).toBe(200);
    const block0Html = await block0.text();
    expect(block0Html).toContain('/browser/views/generic/table?dashboard_mode=1');

    const tableView = await request.get(`${BASE_URL}/browser/views/generic/table?dashboard_mode=1`);
    expect(tableView.status()).toBe(200);
    const tableHtml = await tableView.text();
    expect(tableHtml).toContain('data-testid="table-row"');
    expect(tableHtml).not.toContain('No objects found for this view.');

    const block1 = await request.get(`${BASE_URL}/browser/dashboard/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/block/1`);
    expect(block1.status()).toBe(200);
    expect(await block1.text()).toContain('/browser/views/generic/graph?dashboard_mode=1');
  });
});
