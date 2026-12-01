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

  test('object.create accepts client-supplied iri and object.upsert preserves dcterms:created idempotently', async ({
    ownerRequest,
  }) => {
    const suffix = Date.now();
    const createIri = `urn:sempkm:app:e2e-test:created-${suffix}`;

    // 1. Invalid IRI on object.create is rejected with 400
    const badCreateResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          iri: 'https://example.org/bad> . DROP',
          type: 'Note',
          properties: { 'dcterms:title': 'Bad IRI' },
        },
      },
    });
    expect(badCreateResp.status()).toBe(400);

    // 2. Client-supplied deterministic IRI on object.create is honored
    const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          iri: createIri,
          type: 'Note',
          properties: { 'dcterms:title': 'Deterministic Create' },
        },
      },
    });
    expect(createResp.status()).toBe(200);
    const createJson = await createResp.json();
    expect(createJson.results[0].iri).toBe(createIri);

    // 3. First object.upsert creates object with dcterms:created & dcterms:modified
    const upsertIri = `urn:sempkm:app:e2e-test:upsert-${suffix}`;
    const upsert1 = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.upsert',
        params: {
          iri: upsertIri,
          type: 'Note',
          properties: { 'dcterms:title': 'Upsert v1' },
        },
      },
    });
    expect(upsert1.status()).toBe(200);
    const upsert1Json = await upsert1.json();
    expect(upsert1Json.results[0].command).toBe('object.upsert');
    expect(upsert1Json.results[0].iri).toBe(upsertIri);

    const queryObjectTriples = async (iri: string) => {
      const sparqlResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        form: {
          query: `SELECT ?title ?created ?modified WHERE {
            <${iri}> <http://purl.org/dc/terms/title> ?title ;
                     <http://purl.org/dc/terms/created> ?created ;
                     <http://purl.org/dc/terms/modified> ?modified .
          }`,
        },
      });
      expect(sparqlResp.status()).toBe(200);
      const data = await sparqlResp.json();
      return data.results.bindings;
    };

    const bindings1 = await queryObjectTriples(upsertIri);
    expect(bindings1.length).toBe(1);
    const originalCreated = bindings1[0].created.value;
    expect(bindings1[0].title.value).toBe('Upsert v1');

    // 4. Second object.upsert updates title & modified, preserves original dcterms:created (no duplicates)
    const upsert2 = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.upsert',
        params: {
          iri: upsertIri,
          type: 'Note',
          properties: { 'dcterms:title': 'Upsert v2' },
        },
      },
    });
    expect(upsert2.status()).toBe(200);

    const bindings2 = await queryObjectTriples(upsertIri);
    expect(bindings2.length).toBe(1);
    expect(bindings2[0].title.value).toBe('Upsert v2');
    expect(bindings2[0].created.value).toBe(originalCreated);
  });
});
