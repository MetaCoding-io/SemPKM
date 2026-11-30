/**
 * GH #14 App State / Settings & Clean Uninstall E2E Tests
 *
 * Verifies end-to-end against a real running rss-reader subprocess on Slot 1:
 * - Unauthenticated requests to /api/apps/rss-reader/state are rejected with 401
 * - GET /app/rss-reader/_fragments/settings loads defaults via StateClient/SettingsClient
 * - POST /app/rss-reader/_fragments/settings persists values to urn:sempkm:app:rss-reader:state
 * - Subsequent GET returns persisted settings across requests
 * - Uninstall with clean_data=true clears urn:sempkm:app:rss-reader:state
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';

test.describe('RSS Reader StateClient & Settings Persistence (GH #14)', () => {
  test.setTimeout(180_000);

  test('persists settings via /api/apps/rss-reader/state and cleans state graph on uninstall', async ({
    ownerPage,
    ownerRequest,
    request,
  }) => {
    // ── Pre-cleanup for idempotency ──
    try {
      const check = await ownerRequest.get(`${BASE_URL}/admin/apps/rss-reader`);
      if (check.status() === 200) {
        await ownerRequest.post(`${BASE_URL}/admin/apps/rss-reader/stop`);
        await ownerPage.waitForTimeout(1000);
        await ownerRequest.post(`${BASE_URL}/admin/apps/rss-reader/uninstall`, {
          form: { clean_data: 'true' },
        });
        await ownerPage.waitForTimeout(1000);
      }
    } catch {
      // Ignore if not installed
    }
    try {
      await ownerRequest.delete(`${BASE_URL}/admin/models/rss-feeds`);
      await ownerPage.waitForTimeout(500);
    } catch {
      // Ignore if not installed
    }

    // ── Auth guard on dedicated state endpoint ──
    const unauthGet = await request.get(`${BASE_URL}/api/apps/rss-reader/state?key=settings:articlesPerPage`);
    expect(unauthGet.status()).toBe(401);

    const unauthPut = await request.put(`${BASE_URL}/api/apps/rss-reader/state`, {
      data: { key: 'settings:articlesPerPage', value: '99' },
    });
    expect(unauthPut.status()).toBe(401);

    // ── Install rss-feeds model and rss-reader app ──
    const modelResp = await ownerRequest.post(`${BASE_URL}/admin/models/install`, {
      form: { path: '/app/models/rss-feeds' },
    });
    expect(modelResp.status()).toBeLessThan(400);

    const installResp = await ownerRequest.post(`${BASE_URL}/admin/apps/install`, {
      form: { app_path: '/app/apps/rss-reader' },
    });
    expect(installResp.status()).toBeLessThan(400);

    // Poll until rss-reader is running
    await expect(async () => {
      const detailResp = await ownerRequest.get(`${BASE_URL}/admin/apps/rss-reader`);
      expect(detailResp.status()).toBe(200);
      const html = await detailResp.text();
      expect(html).toMatch(/status-running/);
    }).toPass({ timeout: 90_000, intervals: [2000, 3000, 5000] });

    // ── Settings GET returns defaults initially ──
    const initialResp = await ownerRequest.get(`${BASE_URL}/app/rss-reader/_fragments/settings`);
    expect(initialResp.status()).toBe(200);
    const initialHtml = await initialResp.text();
    expect(initialHtml).toContain('class="rss-settings"');
    expect(initialHtml).toContain('name="articlesPerPage"');
    expect(initialHtml).toContain('value="50"');
    expect(initialHtml).not.toContain('Failed to load settings');

    // ── Settings POST writes through SettingsClient -> StateClient -> PUT /api/apps/rss-reader/state ──
    const saveResp = await ownerRequest.post(`${BASE_URL}/app/rss-reader/_fragments/settings`, {
      form: { articlesPerPage: '25' }, // markReadOnOpen unchecked -> "false"
    });
    expect(saveResp.status()).toBe(200);
    const saveHtml = await saveResp.text();
    expect(saveHtml).toContain('Settings saved');

    // ── Subsequent GET reads persisted value from urn:sempkm:app:rss-reader:state ──
    const persistedResp = await ownerRequest.get(`${BASE_URL}/app/rss-reader/_fragments/settings`);
    expect(persistedResp.status()).toBe(200);
    const persistedHtml = await persistedResp.text();
    expect(persistedHtml).toContain('value="25"');
    expect(persistedHtml).not.toContain('Failed to load settings');

    // Verify triple exists in urn:sempkm:app:rss-reader:state via SPARQL all_graphs=true
    const sparqlBeforeUninstall = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      form: {
        query:
          'SELECT ?v WHERE { GRAPH <urn:sempkm:app:rss-reader:state> { <urn:sempkm:state:settings:articlesPerPage> <urn:sempkm:state:value> ?v } }',
        all_graphs: 'true',
      },
    });
    expect(sparqlBeforeUninstall.status()).toBe(200);
    const beforeData = await sparqlBeforeUninstall.json();
    expect(beforeData.results.bindings.length).toBe(1);
    expect(beforeData.results.bindings[0].v.value).toBe('25');

    // ── Uninstall with clean_data=true clears urn:sempkm:app:rss-reader:state ──
    const uninstallResp = await ownerRequest.post(`${BASE_URL}/admin/apps/rss-reader/uninstall`, {
      form: { clean_data: 'true' },
    });
    expect(uninstallResp.status()).toBeLessThan(400);

    const sparqlAfterUninstall = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      form: {
        query:
          'SELECT ?v WHERE { GRAPH <urn:sempkm:app:rss-reader:state> { ?s ?p ?v } }',
        all_graphs: 'true',
      },
    });
    expect(sparqlAfterUninstall.status()).toBe(200);
    const afterData = await sparqlAfterUninstall.json();
    expect(afterData.results.bindings.length).toBe(0);

    // Clean up model
    await ownerRequest.delete(`${BASE_URL}/admin/models/rss-feeds`);
  });
});
