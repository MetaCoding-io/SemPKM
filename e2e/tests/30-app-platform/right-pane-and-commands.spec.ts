/**
 * Wave 4 App-SDK Lane E2E Tests
 *
 * Verifies against the live Docker stack:
 * - GH #82: GET /browser/apps/right-pane-sections renders browser/right_pane_sections.html (200 OK)
 *   both directly via API and inside the workspace right pane without CSP violations.
 * - GH #71: POST /api/commands with [] is rejected (HTTP 400) and creates zero EventStore events,
 *   while valid single commands succeed (HTTP 200).
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

test.describe('Right-Pane Sections & Command Batch Validation', () => {
  test('GET /browser/apps/right-pane-sections renders 200 OK and loads in workspace right pane', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const targetIri = SEED.notes.architecture.iri;

    // 1. Direct API check: returns 200 with platform sections
    const resp = await ownerRequest.get(
      `${BASE_URL}/browser/apps/right-pane-sections?iri=${encodeURIComponent(targetIri)}`,
    );
    expect(resp.status()).toBe(200);
    const html = await resp.text();
    expect(html).toContain('id="relations-content"');
    expect(html).toContain('id="lint-content"');
    expect(html).toContain('id="comments-content"');
    expect(html).toContain(`/browser/relations/${encodeURIComponent(targetIri)}`);
    expect(html).toContain(`/browser/lint/${encodeURIComponent(targetIri)}`);
    expect(html).toContain(`/browser/object/${encodeURIComponent(targetIri)}/comments`);

    // Invalid IRI is still rejected with 400
    const badResp = await ownerRequest.get(
      `${BASE_URL}/browser/apps/right-pane-sections?iri=${encodeURIComponent('urn:bad> . ?s ?p ?o')}`,
    );
    expect(badResp.status()).toBe(400);

    // 2. Workspace UI check: loadRightPane populates #right-pane-dynamic with 0 CSP violations
    await ownerPage.addInitScript(() => {
      (window as any).__rightPaneCspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        (window as any).__rightPaneCspViolations.push(e.violatedDirective);
      });
    });

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage, 20000);
    await waitForIdle(ownerPage);

    const [sectionResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/browser/apps/right-pane-sections') && r.status() === 200,
      ),
      ownerPage.evaluate((iri) => {
        (window as any).SemPKM?.loadRightPane?.(iri);
      }, targetIri),
    ]);
    expect(sectionResp.status()).toBe(200);

    const rightDynamic = ownerPage.locator('#right-pane-dynamic');
    await expect(rightDynamic.locator('#relations-content')).toBeVisible({ timeout: 10000 });
    await expect(rightDynamic.locator('#lint-content')).toBeVisible({ timeout: 10000 });
    await expect(rightDynamic.locator('#comments-content')).toBeVisible({ timeout: 10000 });

    const cspViolations = await ownerPage.evaluate(
      () => (window as any).__rightPaneCspViolations || [],
    );
    expect(cspViolations).toEqual([]);
  });

  test('POST /api/commands rejects empty batch [] without recording an event', async ({
    ownerRequest,
  }) => {
    const countEvents = async (): Promise<number> => {
      const sparqlResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        form: {
          query:
            'SELECT (COUNT(DISTINCT ?e) AS ?count) WHERE { GRAPH ?e { ?e a <urn:sempkm:Event> } }',
          all_graphs: 'true',
        },
      });
      expect(sparqlResp.status()).toBe(200);
      const data = await sparqlResp.json();
      return Number(data.results.bindings[0].count.value);
    };

    const beforeCount = await countEvents();

    // Empty batch must be rejected with 400 and create zero events
    const emptyResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [],
    });
    expect(emptyResp.status()).toBe(400);
    const emptyJson = await emptyResp.json();
    expect(emptyJson.error).toMatch(/empty/i);

    const afterEmptyCount = await countEvents();
    expect(afterEmptyCount).toBe(beforeCount);

    // Valid single command succeeds and records 1 event
    const validResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: 'Note',
          slug: `e2e-cmd-check-${Date.now()}`,
          properties: { 'dcterms:title': 'E2E Command Check' },
        },
      },
    });
    expect(validResp.status()).toBe(200);
    const validJson = await validResp.json();
    expect(validJson.event_iri).toBeTruthy();

    const afterValidCount = await countEvents();
    expect(afterValidCount).toBe(beforeCount + 1);
  });
});
