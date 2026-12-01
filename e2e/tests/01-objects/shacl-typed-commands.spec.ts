/**
 * SHACL-Aware Command Write Path E2E Tests (GH #93 / tour-76)
 *
 * Verifies against the live stack that POST /api/commands threads SHACL
 * PropertyShape datatypes and sh:class / sh:nodeKind constraints into
 * object.create, object.upsert, and object.patch (including @slot: batches),
 * stores properly typed RDF literals/URIRefs in RDF4J, and passes SHACL lint
 * with zero datatype violations.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED, TYPES } from '../../fixtures/seed-data';

const XSD = 'http://www.w3.org/2001/XMLSchema#';
const BPKM = 'urn:sempkm:model:basic-pkm:';
const EVENT_TYPE = `${BPKM}Event`;

async function queryObjectTriples(
  ownerRequest: any,
  objectIri: string,
): Promise<Record<string, { type: string; value: string; datatype?: string }>> {
  const resp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
    data: {
      query: `
        SELECT ?p ?o WHERE {
          GRAPH <urn:sempkm:current> {
            <${objectIri}> ?p ?o .
          }
        }
      `,
    },
  });
  expect(resp.ok()).toBeTruthy();
  const data = await resp.json();
  const byPred: Record<string, { type: string; value: string; datatype?: string }> = {};
  for (const b of data.results?.bindings || []) {
    byPred[b.p.value] = b.o;
  }
  return byPred;
}

test.describe('SHACL-aware command write typing (GH #93)', () => {
  test('object.create, object.patch, object.upsert, and @slot: batch emit typed RDF terms and pass SHACL lint', async ({
    ownerRequest,
  }) => {
    // 1. object.create an Event with SHACL-typed fields sent as form-like strings
    const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: EVENT_TYPE,
          properties: {
            'http://purl.org/dc/terms/title': 'https://example.org/event-literal-url',
            'https://schema.org/startDate': '2026-12-01T10:00:00',
            [`${BPKM}allDay`]: 'true',
            [`${BPKM}reminderMinutes`]: '15',
            [`${BPKM}conferenceUrl`]: 'https://meet.example.org/room-42',
            [`${BPKM}lastSyncedAt`]: '2026-11-30T10:30',
            [`${BPKM}organizer`]: SEED.people.alice.iri,
          },
        },
      },
    });
    expect(createResp.ok()).toBeTruthy();
    const createBody = await createResp.json();
    const eventIri: string = createBody.results[0].iri;

    const triples = await queryObjectTriples(ownerRequest, eventIri);

    // xsd:string keeps URL-like text as literal (never URI)
    const titleObj = triples['http://purl.org/dc/terms/title'];
    expect(titleObj.type).toBe('literal');
    expect(titleObj.value).toBe('https://example.org/event-literal-url');

    // xsd:boolean from string "true"
    const allDayObj = triples[`${BPKM}allDay`];
    expect(allDayObj.datatype).toBe(`${XSD}boolean`);
    expect(allDayObj.value).toBe('true');

    // xsd:integer from string "15"
    const reminderObj = triples[`${BPKM}reminderMinutes`];
    expect(reminderObj.datatype).toBe(`${XSD}integer`);
    expect(reminderObj.value).toBe('15');

    // xsd:anyURI stored as typed literal (NOT uri, per pyshacl)
    const confObj = triples[`${BPKM}conferenceUrl`];
    expect(confObj.type).not.toBe('uri');
    expect(confObj.datatype).toBe(`${XSD}anyURI`);
    expect(confObj.value).toBe('https://meet.example.org/room-42');

    // xsd:dateTime from 16-char datetime-local string normalized with :00
    const syncedObj = triples[`${BPKM}lastSyncedAt`];
    expect(syncedObj.datatype).toBe(`${XSD}dateTime`);
    expect(syncedObj.value).toContain('2026-11-30T10:30:00');

    // sh:class bpkm:Person stored as URI
    const orgObj = triples[`${BPKM}organizer`];
    expect(orgObj.type).toBe('uri');
    expect(orgObj.value).toBe(SEED.people.alice.iri);

    // 2. object.patch existing Event via triplestore rdf:type lookup
    const patchResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.patch',
        params: {
          iri: eventIri,
          properties: {
            [`${BPKM}allDay`]: 'false',
            [`${BPKM}reminderMinutes`]: '30',
          },
        },
      },
    });
    expect(patchResp.ok()).toBeTruthy();

    const patchedTriples = await queryObjectTriples(ownerRequest, eventIri);
    expect(patchedTriples[`${BPKM}allDay`].datatype).toBe(`${XSD}boolean`);
    expect(patchedTriples[`${BPKM}allDay`].value).toBe('false');
    expect(patchedTriples[`${BPKM}reminderMinutes`].datatype).toBe(`${XSD}integer`);
    expect(patchedTriples[`${BPKM}reminderMinutes`].value).toBe('30');

    // 3. Batch @slot: create + patch AND object.upsert on Task (xsd:date)
    const upsertIri = `https://example.org/data/Task/shacl-e2e-${Date.now()}`;
    const batchResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [
        {
          command: 'object.create',
          slot: 'ev1',
          params: {
            type: EVENT_TYPE,
            properties: {
              'http://purl.org/dc/terms/title': 'Batch Slot Typed Event',
              'https://schema.org/startDate': '2026-12-02T09:00:00',
              [`${BPKM}allDay`]: 'true',
            },
          },
        },
        {
          command: 'object.patch',
          params: {
            iri: '@slot:ev1',
            properties: {
              [`${BPKM}reminderMinutes`]: '45',
              [`${BPKM}conferenceUrl`]: 'https://meet.example.org/slot-room',
              [`${BPKM}lastSyncedAt`]: '2026-11-30T11:45',
            },
          },
        },
        {
          command: 'object.upsert',
          params: {
            iri: upsertIri,
            type: TYPES.Task,
            properties: {
              'http://purl.org/dc/terms/title': 'Upsert Typed Task',
              [`${BPKM}dueDate`]: '2026-12-20',
            },
          },
        },
      ],
    });
    expect(batchResp.ok()).toBeTruthy();
    const batchBody = await batchResp.json();
    const slotEventIri: string = batchBody.results[0].iri;

    const slotTriples = await queryObjectTriples(ownerRequest, slotEventIri);
    expect(slotTriples[`${BPKM}allDay`].datatype).toBe(`${XSD}boolean`);
    expect(slotTriples[`${BPKM}allDay`].value).toBe('true');
    expect(slotTriples[`${BPKM}reminderMinutes`].datatype).toBe(`${XSD}integer`);
    expect(slotTriples[`${BPKM}reminderMinutes`].value).toBe('45');
    expect(slotTriples[`${BPKM}conferenceUrl`].datatype).toBe(`${XSD}anyURI`);
    expect(slotTriples[`${BPKM}conferenceUrl`].value).toBe('https://meet.example.org/slot-room');
    expect(slotTriples[`${BPKM}lastSyncedAt`].datatype).toBe(`${XSD}dateTime`);
    expect(slotTriples[`${BPKM}lastSyncedAt`].value).toContain('2026-11-30T11:45:00');

    const taskTriples = await queryObjectTriples(ownerRequest, upsertIri);
    expect(taskTriples[`${BPKM}dueDate`].datatype).toBe(`${XSD}date`);
    expect(taskTriples[`${BPKM}dueDate`].value).toBe('2026-12-20');

    // 4. Wait for async SHACL validation and confirm zero violations on our valid Event
    let eventViolations: any[] = [];
    for (let attempt = 0; attempt < 10; attempt++) {
      await new Promise((r) => setTimeout(r, 1000));
      const lintResp = await ownerRequest.get(
        `${BASE_URL}/api/lint/results?per_page=100`,
      );
      if (lintResp.ok()) {
        const lintData = await lintResp.json();
        eventViolations = (lintData.results || []).filter(
          (r: any) =>
            r.focus_node === eventIri &&
            r.severity?.toLowerCase().includes('violation'),
        );
        if (lintData.run_id) break;
      }
    }
    expect(eventViolations).toHaveLength(0);
  });
});
