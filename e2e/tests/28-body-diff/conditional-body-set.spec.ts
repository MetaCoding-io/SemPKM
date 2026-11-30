/**
 * E2E Tests for GH #20 (Conditional body.set + server-side body hash)
 * and GH #103 (Same-batch @slot: object.delete + Event Log Undo gating).
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

test.describe('Conditional body.set (GH #20) and object.delete polish (GH #103)', () => {
  test('body-hash endpoint + conditional body.set returns 409 on stale hash and 200 on match', async ({
    ownerRequest,
  }) => {
    // 1. Create a Note
    const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: TYPES.Note,
          properties: { 'http://purl.org/dc/terms/title': 'Conditional Body E2E Note' },
        },
      },
    });
    expect(createResp.ok()).toBeTruthy();
    const createJson = await createResp.json();
    const noteIri: string = createJson.results[0].iri;

    // 2. Before any body is set, body-hash reports exists=false
    const emptyHashResp = await ownerRequest.get(
      `${BASE_URL}/api/commands/body-hash?iri=${encodeURIComponent(noteIri)}`,
    );
    expect(emptyHashResp.status()).toBe(200);
    const emptyHashData = await emptyHashResp.json();
    expect(emptyHashData.exists).toBe(false);
    expect(emptyHashData.body_hash).toBeNull();

    // 3. Unconditional body.set succeeds and returns X-SemPKM-Body-Hash
    const v1Resp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'body.set',
        params: { iri: noteIri, body: '# Version 1\n\nInitial text.' },
      },
    });
    expect(v1Resp.status()).toBe(200);
    const h1 = v1Resp.headers()['x-sempkm-body-hash'];
    expect(h1).toMatch(/^[a-f0-9]{64}$/);

    // 4. GET /api/commands/body-hash returns matching h1 + X-SemPKM-Body-Hash
    const hashResp = await ownerRequest.get(
      `${BASE_URL}/api/commands/body-hash?iri=${encodeURIComponent(noteIri)}`,
    );
    expect(hashResp.status()).toBe(200);
    const hashData = await hashResp.json();
    expect(hashData.exists).toBe(true);
    expect(hashData.body_hash).toBe(h1);
    expect(hashResp.headers()['x-sempkm-body-hash']).toBe(h1);

    // 5. Conditional body.set with stale expected_hash returns 409 Conflict
    const staleResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'body.set',
        params: {
          iri: noteIri,
          body: '# Conflicting write',
          expected_hash: '0'.repeat(64),
        },
      },
    });
    expect(staleResp.status()).toBe(409);
    const staleBody = await staleResp.json();
    expect(staleBody.current_hash).toBe(h1);

    // 6. Conditional body.set with matching expected_hash succeeds (200 OK)
    const v2Resp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'body.set',
        params: {
          iri: noteIri,
          body: '# Version 2\n\nOptimistic update.',
          expected_hash: h1,
        },
      },
    });
    expect(v2Resp.status()).toBe(200);
    const h2 = v2Resp.headers()['x-sempkm-body-hash'];
    expect(h2).toMatch(/^[a-f0-9]{64}$/);
    expect(h2).not.toBe(h1);

    // 7. Conditional body.set with quoted ETag-style if_match succeeds (200 OK)
    const v3Resp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'body.set',
        params: {
          iri: noteIri,
          body: '# Version 3',
          if_match: `"${h2}"`,
        },
      },
    });
    expect(v3Resp.status()).toBe(200);
  });

  test('same-batch @slot: object.delete prunes created object and event log enables Undo on object.delete', async ({
    ownerPage,
    ownerRequest,
  }) => {
    // 1. Same-batch create(@slot:tmp) -> object.delete(@slot:tmp) commits cleanly and leaves no object
    const batchResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [
        {
          command: 'object.create',
          slot: 'tmp',
          params: {
            type: TYPES.Note,
            properties: { 'http://purl.org/dc/terms/title': 'Ephemeral Batch Note' },
          },
        },
        {
          command: 'object.delete',
          params: { iri: '@slot:tmp' },
        },
      ],
    });
    expect(batchResp.status()).toBe(200);
    const batchJson = await batchResp.json();
    const tmpIri = batchJson.results[0].iri;
    expect(batchJson.results[1].iri).toBe(tmpIri);

    // Confirm tmpIri has 0 triples in urn:sempkm:current
    const askResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: { query: `ASK { <${tmpIri}> ?p ?o }` },
    });
    expect(askResp.status()).toBe(200);
    expect((await askResp.json()).boolean).toBe(false);

    // 2. Create and delete an object to verify Event Log Undo button gating
    const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: TYPES.Note,
          properties: { 'http://purl.org/dc/terms/title': 'Undo Delete E2E Note' },
        },
      },
    });
    expect(createResp.status()).toBe(200);
    const targetIri = (await createResp.json()).results[0].iri;

    const delResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.delete',
        params: { iri: targetIri },
      },
    });
    expect(delResp.status()).toBe(200);
    const delEventIri: string = (await delResp.json()).event_iri;

    // 3. Open Event Log in browser and verify object.delete Undo button is enabled
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await waitForIdle(ownerPage);

    await ownerPage.evaluate(() => (window as any).SemPKM.toggleBottomPanel());
    await waitForIdle(ownerPage);
    await ownerPage.locator('.panel-tab[data-panel="event-log"]').click({ force: true });
    await waitForIdle(ownerPage);

    const delRow = ownerPage.locator(`.event-row-wrapper[data-event-iri="${delEventIri}"]`);
    await expect(delRow).toBeVisible({ timeout: 10000 });
    const undoBtn = delRow.locator('.event-btn-undo');
    await expect(undoBtn).toBeVisible();
    await expect(undoBtn).toBeEnabled();
  });
});
