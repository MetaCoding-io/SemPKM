/**
 * Wave 10 Agents Phase 0 E2E Tests (GH #112 & GH #113)
 *
 * Verifies against the full isolated Docker stack (nginx -> FastAPI -> RDF4J + SQLite):
 * 1. GH #112: Monotonic sempkm:sequence persisted in RDF4J event graphs, Event Log
 *    UI rendering without errors, and SQLite outbox poll / lease / ack / nack /
 *    drop-and-rebuild losslessness via /api/events/outbox/*.
 * 2. GH #113: Optional Idempotency-Key header & JSON body idempotency_key
 *    deduplication on POST /api/commands (200 replay with idempotent_replay=true,
 *    409 Conflict on payload mismatch, and per-principal key isolation).
 */
import { test, expect, BASE_URL, OWNER_EMAIL, MEMBER_EMAIL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

test.describe('Agents Phase 0: Event Sequence, Outbox & Command Idempotency', () => {
  test('GH #112: monotonic sequence, outbox poll/lease/ack/nack, and drop-rebuild losslessness', async ({
    ownerRequest,
    ownerPage,
  }) => {
    const uniqueTag = Date.now();

    // 1. Commit three sequential commands
    const createdIris: string[] = [];
    const createdEventIris: string[] = [];
    for (let i = 1; i <= 3; i++) {
      const resp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Note',
            slug: `w10-seq-note-${uniqueTag}-${i}`,
            properties: {
              'dcterms:title': `W10 Sequence Note ${uniqueTag}-${i}`,
            },
          },
        },
      });
      expect(resp.status()).toBe(200);
      const body = await resp.json();
      expect(body.idempotent_replay).toBe(false);
      createdIris.push(body.results[0].iri);
      createdEventIris.push(body.event_iri);
    }

    // 2. Verify sempkm:sequence is persisted as strictly increasing integers in RDF4J
    const sparqlResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        all_graphs: true,
        query: `PREFIX sempkm: <urn:sempkm:>
SELECT ?event ?seq WHERE {
  VALUES ?event { ${createdEventIris.map((e) => `<${e}>`).join(' ')} }
  GRAPH ?event { ?event sempkm:sequence ?seq . }
}
ORDER BY ASC(?seq)`,
      },
    });
    expect(sparqlResp.status()).toBe(200);
    const sparqlData = await sparqlResp.json();
    const seqRows = sparqlData.results.bindings;
    expect(seqRows.length).toBe(3);
    const seqs = seqRows.map((r: any) => Number(r.seq.value));
    expect(seqs[0]).toBeGreaterThan(0);
    expect(seqs[1]).toBe(seqs[0] + 1);
    expect(seqs[2]).toBe(seqs[1] + 1);
    expect(seqRows.map((r: any) => r.event.value)).toEqual(createdEventIris);

    // 3. Register an outbox subscription filtered to our test events via object.create
    const subName = `e2e-outbox-${uniqueTag}`;
    const subResp = await ownerRequest.post(`${BASE_URL}/api/events/outbox/subscriptions`, {
      data: {
        name: subName,
        consumer_type: 'agent',
        max_retries: 2,
        lease_seconds: 60,
      },
    });
    expect(subResp.status()).toBe(201);
    const sub = await subResp.json();
    expect(sub.name).toBe(subName);

    try {
      // 4. Poll RDF4J ledger into SQLite outbox deliveries
      const pollResp = await ownerRequest.post(`${BASE_URL}/api/events/outbox/poll`, {
        data: { subscription_id: sub.id, batch_size: 500 },
      });
      expect(pollResp.status()).toBe(200);
      const pollData = await pollResp.json();
      expect(pollData.recorded).toBeGreaterThanOrEqual(3);

      // List deliveries and verify strictly ascending sequence order containing our 3 events
      const listResp1 = await ownerRequest.get(
        `${BASE_URL}/api/events/outbox/deliveries?subscription_id=${encodeURIComponent(sub.id)}&limit=500`,
      );
      expect(listResp1.status()).toBe(200);
      const deliveriesBefore = (await listResp1.json()).deliveries as Array<{
        id: number;
        sequence: number;
        event_iri: string;
        status: string;
      }>;
      const beforeSeqs = deliveriesBefore.map((d) => d.sequence);
      for (let i = 1; i < beforeSeqs.length; i++) {
        expect(beforeSeqs[i]).toBeGreaterThan(beforeSeqs[i - 1]);
      }
      for (const evIri of createdEventIris) {
        expect(deliveriesBefore.some((d) => d.event_iri === evIri)).toBe(true);
      }

      // 5. Lease, Ack, and Nack to dead-letter
      const leaseResp = await ownerRequest.post(
        `${BASE_URL}/api/events/outbox/subscriptions/${encodeURIComponent(sub.id)}/lease`,
        { data: { lease_owner: 'e2e-worker', limit: 2 } },
      );
      expect(leaseResp.status()).toBe(200);
      const leased = (await leaseResp.json()).deliveries;
      expect(leased.length).toBe(2);

      const ackResp = await ownerRequest.post(
        `${BASE_URL}/api/events/outbox/deliveries/${leased[0].id}/ack`,
      );
      expect(ackResp.status()).toBe(200);
      expect((await ackResp.json()).status).toBe('acked');

      const nack1 = await ownerRequest.post(
        `${BASE_URL}/api/events/outbox/deliveries/${leased[1].id}/nack`,
        { data: { error: 'attempt-1' } },
      );
      expect(nack1.status()).toBe(200);
      expect((await nack1.json()).status).toBe('pending');

      const nack2 = await ownerRequest.post(
        `${BASE_URL}/api/events/outbox/deliveries/${leased[1].id}/nack`,
        { data: { error: 'attempt-2' } },
      );
      expect(nack2.status()).toBe(200);
      expect((await nack2.json()).status).toBe('dead_letter');

      // 6. Drop-and-rebuild from RDF4J ledger and prove zero loss and zero reordering
      const rebuildResp = await ownerRequest.post(`${BASE_URL}/api/events/outbox/rebuild`, {
        data: { from_sequence: 0, subscription_id: sub.id, reset: true },
      });
      expect(rebuildResp.status()).toBe(200);
      const rebuildBody = await rebuildResp.json();
      expect(rebuildBody.rebuilt_deliveries).toBe(deliveriesBefore.length);

      const listResp2 = await ownerRequest.get(
        `${BASE_URL}/api/events/outbox/deliveries?subscription_id=${encodeURIComponent(sub.id)}&limit=500`,
      );
      expect(listResp2.status()).toBe(200);
      const deliveriesAfter = (await listResp2.json()).deliveries as Array<{
        sequence: number;
        event_iri: string;
        status: string;
      }>;
      expect(deliveriesAfter.map((d) => [d.sequence, d.event_iri])).toEqual(
        deliveriesBefore.map((d) => [d.sequence, d.event_iri]),
      );

      // Status endpoint reports current_sequence >= seqs[2]
      const statusResp = await ownerRequest.get(`${BASE_URL}/api/events/outbox/status`);
      expect(statusResp.status()).toBe(200);
      const statusData = await statusResp.json();
      expect(statusData.current_sequence).toBeGreaterThanOrEqual(seqs[2]);
    } finally {
      await ownerRequest.delete(
        `${BASE_URL}/api/events/outbox/subscriptions/${encodeURIComponent(sub.id)}`,
      );
    }

    // 7. Verify Event Log partial renders cleanly with our new events
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    const evLogResp = await ownerRequest.get(`${BASE_URL}/browser/events`);
    expect(evLogResp.status()).toBe(200);
    const evLogHtml = await evLogResp.text();
    expect(evLogHtml).toContain(createdEventIris[2]);
  });

  test('GH #113: idempotency_key header/body replay (200), payload mismatch (409), and principal isolation', async ({
    ownerRequest,
    playwright,
  }) => {
    const uniqueTag = Date.now();
    const idemKey = `e2e-idem-${uniqueTag}`;
    const noteSlug = `w10-idem-note-${uniqueTag}`;

    const createPayload = {
      command: 'object.create',
      params: {
        type: 'urn:sempkm:model:basic-pkm:Note',
        slug: noteSlug,
        properties: {
          'dcterms:title': `Idempotent Note ${uniqueTag}`,
        },
      },
    };

    // 1. Initial execution with Idempotency-Key header
    const r1 = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: createPayload,
      headers: { 'Idempotency-Key': idemKey },
    });
    expect(r1.status()).toBe(200);
    const d1 = await r1.json();
    expect(d1.idempotent_replay).toBe(false);
    expect(d1.event_iri).toMatch(/^urn:sempkm:event:/);

    // 2. Replay same payload with same key (even passed in JSON body instead of header) -> 200 replay
    const r2 = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: { ...createPayload, idempotency_key: idemKey },
    });
    expect(r2.status()).toBe(200);
    const d2 = await r2.json();
    expect(d2.idempotent_replay).toBe(true);
    expect(d2.event_iri).toBe(d1.event_iri);
    expect(d2.timestamp).toBe(d1.timestamp);
    expect(d2.results).toEqual(d1.results);

    // 3. Same key with DIFFERENT payload by same owner -> 409 Conflict
    const rConflict = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: 'urn:sempkm:model:basic-pkm:Note',
          slug: `${noteSlug}-different`,
          properties: { 'dcterms:title': 'Different Payload' },
        },
      },
      headers: { 'Idempotency-Key': idemKey },
    });
    expect(rConflict.status()).toBe(409);
    const conflictBody = await rConflict.json();
    expect(conflictBody.idempotency_key).toBe(idemKey);
    expect(conflictBody.event_iri).toBe(d1.event_iri);

    // 4. Principal isolation: different user (member) with the SAME idempotency_key succeeds independently
    const inviteResp = await ownerRequest.post(`${BASE_URL}/api/auth/invite`, {
      data: { email: MEMBER_EMAIL, role: 'member' },
    });
    expect([200, 201, 409]).toContain(inviteResp.status());

    const anonCtx = await playwright.request.newContext({ baseURL: BASE_URL });
    try {
      const mlResp = await anonCtx.post(`${BASE_URL}/api/auth/magic-link`, {
        data: { email: MEMBER_EMAIL },
      });
      expect(mlResp.status()).toBe(200);
      const mlData = await mlResp.json();
      const verifyResp = await anonCtx.post(`${BASE_URL}/api/auth/verify`, {
        data: { token: mlData.token },
      });
      expect(verifyResp.status()).toBe(200);
      const setCookie = verifyResp.headers()['set-cookie'] || '';
      const match = setCookie.match(/sempkm_session=([^;]+)/);
      expect(match).toBeTruthy();

      const memberReq = await playwright.request.newContext({
        baseURL: BASE_URL,
        extraHTTPHeaders: { Cookie: `sempkm_session=${match![1]}` },
      });
      try {
        const rMember = await memberReq.post(`${BASE_URL}/api/commands`, {
          data: {
            command: 'object.create',
            params: {
              type: 'urn:sempkm:model:basic-pkm:Note',
              slug: `${noteSlug}-member`,
              properties: { 'dcterms:title': `Member Note ${uniqueTag}` },
            },
          },
          headers: { 'Idempotency-Key': idemKey },
        });
        expect(rMember.status()).toBe(200);
        const dMember = await rMember.json();
        expect(dMember.idempotent_replay).toBe(false);
        expect(dMember.event_iri).not.toBe(d1.event_iri);
      } finally {
        await memberReq.dispose();
      }
    } finally {
      await anonCtx.dispose();
    }
  });
});
