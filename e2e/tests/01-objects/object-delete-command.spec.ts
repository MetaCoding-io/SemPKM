/**
 * Command API object.delete E2E Tests (GH #18)
 *
 * Verifies against the live isolated stack that:
 * 1. POST /api/commands executes `object.delete`, removes outbound/inbound
 *    triples and referencing sempkm:Edge resources from urn:sempkm:current,
 *    and returns 404 when targeting a non-existent or already-deleted IRI.
 * 2. POST /browser/events/{event_iri}/undo reverses an `object.delete` event,
 *    restoring the deleted object's triples and edges into urn:sempkm:current.
 * 3. POST /api/commands/bulk executes multiple `object.delete` operations
 *    atomically with compact bulk event metadata.
 * 4. Atomic batch failure rolls back cleanly without deleting earlier items.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { TYPES } from '../../fixtures/seed-data';

async function sparqlAsk(ownerRequest: any, whereClause: string): Promise<boolean> {
  const resp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
    data: {
      query: `ASK FROM <urn:sempkm:current> { ${whereClause} }`,
    },
  });
  expect(resp.ok()).toBeTruthy();
  const body = await resp.json();
  return Boolean(body.boolean);
}

test.describe('Command API object.delete (GH #18)', () => {
  test('single object.delete removes object + edges, returns 404 on repeat, and reverses via undo', async ({
    ownerRequest,
  }) => {
    const suffix = Date.now();

    // 1. Create Person, Note, and connecting Edge atomically
    const setupResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [
        {
          command: 'object.create',
          slot: 'person',
          params: {
            type: TYPES.Person,
            slug: `del-person-${suffix}`,
            properties: {
              'http://xmlns.com/foaf/0.1/name': 'Delete E2E Person',
            },
          },
        },
        {
          command: 'object.create',
          slot: 'note',
          params: {
            type: TYPES.Note,
            slug: `del-note-${suffix}`,
            properties: {
              'http://purl.org/dc/terms/title': 'Delete E2E Note',
            },
          },
        },
        {
          command: 'edge.create',
          params: {
            source: '@slot:note',
            target: '@slot:person',
            predicate: 'http://purl.org/dc/terms/references',
          },
        },
      ],
    });
    expect(setupResp.ok()).toBeTruthy();
    const setupData = await setupResp.json();
    const personIri: string = setupData.results[0].iri;
    const noteIri: string = setupData.results[1].iri;
    const edgeIri: string = setupData.results[2].iri;

    expect(await sparqlAsk(ownerRequest, `<${noteIri}> ?p ?o`)).toBe(true);
    expect(await sparqlAsk(ownerRequest, `<${personIri}> ?p ?o`)).toBe(true);
    expect(await sparqlAsk(ownerRequest, `<${edgeIri}> ?p ?o`)).toBe(true);

    // 2. Delete the Note via POST /api/commands
    const delResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.delete',
        params: { iri: noteIri },
      },
    });
    expect(delResp.ok()).toBeTruthy();
    const delData = await delResp.json();
    expect(delData.results).toEqual([
      {
        iri: noteIri,
        event_iri: delData.event_iri,
        command: 'object.delete',
      },
    ]);

    // Note and its referencing Edge are removed; Person stays intact
    expect(await sparqlAsk(ownerRequest, `<${noteIri}> ?p ?o`)).toBe(false);
    expect(await sparqlAsk(ownerRequest, `<${edgeIri}> ?p ?o`)).toBe(false);
    expect(await sparqlAsk(ownerRequest, `<${personIri}> ?p ?o`)).toBe(true);

    // 3. Deleting the already-deleted object returns 404
    const repeatResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.delete',
        params: { iri: noteIri },
      },
    });
    expect(repeatResp.status()).toBe(404);
    const repeatBody = await repeatResp.json();
    expect(repeatBody.error).toContain('Object not found');

    // 4. Undo the object.delete event via POST /browser/events/{event_iri}/undo
    const undoResp = await ownerRequest.post(
      `${BASE_URL}/browser/events/${encodeURIComponent(delData.event_iri)}/undo`,
    );
    expect(undoResp.ok()).toBeTruthy();
    const undoBody = await undoResp.json();
    expect(undoBody.status).toBe('ok');
    expect(undoBody.undone_event_iri).toBe(delData.event_iri);
    expect(undoBody.undo_event_iri).toContain('urn:sempkm:event:');

    // Note and Edge are restored in urn:sempkm:current
    expect(
      await sparqlAsk(
        ownerRequest,
        `<${noteIri}> <http://purl.org/dc/terms/title> "Delete E2E Note"`,
      ),
    ).toBe(true);
    expect(await sparqlAsk(ownerRequest, `<${edgeIri}> ?p ?o`)).toBe(true);

    // Cleanup via bulk delete
    const cleanupResp = await ownerRequest.post(`${BASE_URL}/api/commands/bulk`, {
      data: {
        summary: 'E2E cleanup',
        source: 'e2e',
        commands: [
          { command: 'object.delete', params: { iri: noteIri } },
          { command: 'object.delete', params: { iri: personIri } },
        ],
      },
    });
    expect(cleanupResp.ok()).toBeTruthy();
  });

  test('bulk object.delete removes multiple objects and partial-failure batch rolls back atomically', async ({
    ownerRequest,
  }) => {
    const suffix = Date.now();
    const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [
        {
          command: 'object.create',
          params: {
            type: TYPES.Note,
            slug: `bulk-del-a-${suffix}`,
            properties: { 'http://purl.org/dc/terms/title': 'Bulk Delete A' },
          },
        },
        {
          command: 'object.create',
          params: {
            type: TYPES.Note,
            slug: `bulk-del-b-${suffix}`,
            properties: { 'http://purl.org/dc/terms/title': 'Bulk Delete B' },
          },
        },
      ],
    });
    expect(createResp.ok()).toBeTruthy();
    const created = await createResp.json();
    const iriA: string = created.results[0].iri;
    const iriB: string = created.results[1].iri;

    // Atomic rollback check: valid delete + missing delete in one batch -> 404, iriA stays
    const badBatchResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [
        { command: 'object.delete', params: { iri: iriA } },
        {
          command: 'object.delete',
          params: { iri: `https://example.org/data/Note/nonexistent-${suffix}` },
        },
      ],
    });
    expect(badBatchResp.status()).toBe(404);
    expect(await sparqlAsk(ownerRequest, `<${iriA}> ?p ?o`)).toBe(true);

    // Bulk delete both objects via POST /api/commands/bulk
    const bulkResp = await ownerRequest.post(`${BASE_URL}/api/commands/bulk`, {
      data: {
        summary: 'Delete batch notes',
        source: 'e2e-bulk-delete',
        commands: [
          { command: 'object.delete', params: { iri: iriA } },
          { command: 'object.delete', params: { iri: iriB } },
        ],
      },
    });
    expect(bulkResp.ok()).toBeTruthy();
    const bulkData = await bulkResp.json();
    expect(bulkData.event_iri).toContain('urn:sempkm:event:');
    expect(bulkData.operation_count).toBe(2);
    expect(bulkData.affected_count).toBe(2);

    expect(await sparqlAsk(ownerRequest, `<${iriA}> ?p ?o`)).toBe(false);
    expect(await sparqlAsk(ownerRequest, `<${iriB}> ?p ?o`)).toBe(false);
  });
});
