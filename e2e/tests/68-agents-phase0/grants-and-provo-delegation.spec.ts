/**
 * Wave 11 Agents Phase 0 E2E Tests (GH #114 & GH #115)
 *
 * Verifies against the full isolated Docker stack (nginx -> FastAPI -> RDF4J + SQLite):
 * 1. GH #114: Agent principals, server-side SHACL-constrained command grants
 *    (command type, target graph, sh:targetClass via live SPARQL current-state
 *    lookup, permitted predicates, reversible effect class, expiry, atomic
 *    SQLite budget decrement, 403 structured violations, agent privilege
 *    escalation guard, and human session backward compatibility).
 * 2. GH #115: W3C PROV-O delegated-actor provenance dual-written into immutable
 *    event named graphs and urn:sempkm:ops-log (prov:Activity,
 *    prov:wasAssociatedWith, prov:actedOnBehalfOf, prov:hadPlan) and surfaced
 *    via EventQueryService (/api/commands/grants/provenance), Event Log UI,
 *    and Admin Operations Log.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

test.describe('Agents Phase 0: SHACL Command Grants & PROV-O Delegation', () => {
  test('GH #114 & #115: constrained grants enforcement, atomic budget, and PROV-O delegation end-to-end', async ({
    ownerRequest,
    ownerPage,
    playwright,
  }) => {
    const tag = Date.now();
    const agentIri = `urn:sempkm:agent:e2e-triage-${tag}`;
    const planIri = `urn:sempkm:behavior:e2e-triage-${tag}`;

    // 0. Discover owner user IRI via /api/auth/me
    const meResp = await ownerRequest.get(`${BASE_URL}/api/auth/me`);
    expect(meResp.status()).toBe(200);
    const me = await meResp.json();
    const ownerUserIri = `urn:sempkm:user:${me.user_id || me.id}`;

    // 1. Register an agent principal as owner
    const pResp = await ownerRequest.post(`${BASE_URL}/api/commands/grants/principals`, {
      data: {
        agent_iri: agentIri,
        name: `E2E Triage Agent ${tag}`,
        principal_type: 'agent',
      },
    });
    expect(pResp.status()).toBe(201);
    const principal = await pResp.json();
    expect(principal.agent_iri).toBe(agentIri);
    expect(principal.token).toBeTruthy();
    const agentToken: string = principal.token;

    // 2. Create a SHACL-constrained command grant with budget = 2
    const gResp = await ownerRequest.post(`${BASE_URL}/api/commands/grants`, {
      data: {
        agent_iri: agentIri,
        name: `E2E Task Grant ${tag}`,
        plan_iri: planIri,
        allowed_commands: ['object.create', 'object.patch'],
        target_graph: 'urn:sempkm:current',
        allowed_target_classes: ['urn:sempkm:model:basic-pkm:Task'],
        permitted_predicates: [
          'http://purl.org/dc/terms/title',
          'urn:sempkm:model:basic-pkm:taskStatus',
        ],
        effect_class: 'reversible',
        max_budget: 2,
      },
    });
    expect(gResp.status()).toBe(201);
    const grant = await gResp.json();
    expect(grant.remaining_budget).toBe(2);
    expect(grant.shacl_shape_turtle).toContain('sh:NodeShape');

    const agentCtx = await playwright.request.newContext({
      baseURL: BASE_URL,
      extraHTTPHeaders: { Authorization: `Bearer ${agentToken}` },
    });

    try {
      // 3. Agent cannot widen or manufacture its own grants -> 403
      const escalateResp = await agentCtx.post(`${BASE_URL}/api/commands/grants`, {
        data: { agent_iri: agentIri, allowed_commands: ['*'] },
      });
      expect(escalateResp.status()).toBe(403);

      // 4. Wrong sh:targetClass (Note instead of Task) -> 403 without burning budget
      const badClassCreate = await agentCtx.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Note',
            slug: `e2e-bad-note-${tag}`,
            properties: { 'dcterms:title': 'Denied Note' },
          },
        },
      });
      expect(badClassCreate.status()).toBe(403);
      const badClassBody = await badClassCreate.json();
      expect(badClassBody.violations.some((v: any) => v.constraint === 'target_class')).toBe(true);

      // 5. Valid Task creation -> 200 (budget 2 -> 1)
      const createTaskResp = await agentCtx.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Task',
            slug: `e2e-agent-task-${tag}`,
            properties: {
              'dcterms:title': `Agent Task ${tag}`,
              'urn:sempkm:model:basic-pkm:taskStatus': 'todo',
            },
          },
        },
      });
      expect(createTaskResp.status()).toBe(200);
      expect(createTaskResp.headers()['x-sempkm-remaining-budget']).toBe('1');
      const createBody = await createTaskResp.json();
      const taskIri: string = createBody.results[0].iri;
      const createEventIri: string = createBody.event_iri;

      // 6. Owner creates a Note (human write without grant remains backward compatible)
      const humanNoteResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Note',
            slug: `e2e-human-note-${tag}`,
            properties: { 'dcterms:title': `Human Note ${tag}` },
          },
        },
      });
      expect(humanNoteResp.status()).toBe(200);
      const noteIri: string = (await humanNoteResp.json()).results[0].iri;

      // 7. Agent attempts object.patch on existing Note -> 403 via live RDF4J SPARQL rdf:type check
      const badClassPatch = await agentCtx.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.patch',
          params: {
            iri: noteIri,
            properties: { 'dcterms:title': 'Unauthorized Note Patch' },
          },
        },
      });
      expect(badClassPatch.status()).toBe(403);
      const badPatchBody = await badClassPatch.json();
      expect(badPatchBody.violations.some((v: any) => v.constraint === 'target_class')).toBe(true);

      // 8. Disallowed predicate -> 403
      const badPredResp = await agentCtx.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.patch',
          params: {
            iri: taskIri,
            properties: { 'rdfs:comment': 'Disallowed predicate' },
          },
        },
      });
      expect(badPredResp.status()).toBe(403);
      expect(
        (await badPredResp.json()).violations.some(
          (v: any) => v.constraint === 'permitted_predicates',
        ),
      ).toBe(true);

      // 9. Disallowed command type (body.set) -> 403
      const badCmdResp = await agentCtx.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'body.set',
          params: { iri: taskIri, body: 'Disallowed body.set' },
        },
      });
      expect(badCmdResp.status()).toBe(403);
      expect(
        (await badCmdResp.json()).violations.some((v: any) => v.constraint === 'command_type'),
      ).toBe(true);

      // 10. Disallowed target_graph -> 403
      const badGraphResp = await agentCtx.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.patch',
          target_graph: 'urn:sempkm:shared:unauthorized',
          params: {
            iri: taskIri,
            properties: { 'urn:sempkm:model:basic-pkm:taskStatus': 'done' },
          },
        },
      });
      expect(badGraphResp.status()).toBe(403);
      expect(
        (await badGraphResp.json()).violations.some((v: any) => v.constraint === 'target_graph'),
      ).toBe(true);

      // 11. Valid object.patch on Task -> 200 (budget 1 -> 0)
      const okPatchResp = await agentCtx.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.patch',
          params: {
            iri: taskIri,
            properties: { 'urn:sempkm:model:basic-pkm:taskStatus': 'done' },
          },
        },
      });
      expect(okPatchResp.status()).toBe(200);
      expect(okPatchResp.headers()['x-sempkm-remaining-budget']).toBe('0');

      // 12. Exhausted budget -> 403
      const exhaustedResp = await agentCtx.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Task',
            slug: `e2e-exhausted-${tag}`,
            properties: { 'dcterms:title': 'Over Budget' },
          },
        },
      });
      expect(exhaustedResp.status()).toBe(403);
      expect(
        (await exhaustedResp.json()).violations.some((v: any) => v.constraint === 'budget'),
      ).toBe(true);

      // 13. GH #115: Verify W3C PROV-O triples in RDF4J event graph
      const sparqlEventResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: {
          all_graphs: true,
          query: `PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
SELECT ?actor ?delegator ?plan ?isActivity WHERE {
  GRAPH <${createEventIri}> {
    <${createEventIri}> prov:wasAssociatedWith ?actor .
    OPTIONAL { ?actor prov:actedOnBehalfOf ?delegator }
    OPTIONAL { <${createEventIri}> prov:hadPlan ?plan }
    BIND(EXISTS { <${createEventIri}> a prov:Activity } AS ?isActivity)
  }
}`,
        },
      });
      expect(sparqlEventResp.status()).toBe(200);
      const evBindings = (await sparqlEventResp.json()).results.bindings;
      expect(evBindings.length).toBe(1);
      expect(evBindings[0].actor.value).toBe(agentIri);
      expect(evBindings[0].delegator.value).toBe(ownerUserIri);
      expect(evBindings[0].plan.value).toBe(planIri);
      expect(evBindings[0].isActivity.value).toBe('true');

      // 14. Verify PROV-O ops-log entry in urn:sempkm:ops-log
      const sparqlOpsResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: {
          all_graphs: true,
          query: `PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX sempkm: <urn:sempkm:>
SELECT ?activity ?delegator ?plan WHERE {
  GRAPH <urn:sempkm:ops-log> {
    ?activity a prov:Activity ;
              prov:wasAssociatedWith <${agentIri}> ;
              sempkm:delegatedBy ?delegator ;
              prov:hadPlan ?plan .
    <${agentIri}> prov:actedOnBehalfOf ?delegator .
  }
}`,
        },
      });
      expect(sparqlOpsResp.status()).toBe(200);
      const opsBindings = (await sparqlOpsResp.json()).results.bindings;
      expect(opsBindings.length).toBeGreaterThanOrEqual(1);
      expect(opsBindings[0].delegator.value).toBe(ownerUserIri);
      expect(opsBindings[0].plan.value).toBe(planIri);

      // 15. Verify /api/commands/grants/provenance surfaces EventQueryService metadata
      const provResp = await ownerRequest.get(
        `${BASE_URL}/api/commands/grants/provenance?actor=${encodeURIComponent(agentIri)}`,
      );
      expect(provResp.status()).toBe(200);
      const provEvents = (await provResp.json()).events;
      expect(provEvents.length).toBe(2);
      expect(
        provEvents.every(
          (e: any) =>
            e.performed_by === agentIri &&
            e.acted_on_behalf_of === ownerUserIri &&
            e.had_plan === planIri,
        ),
      ).toBe(true);

      // 16. Verify Event Log UI & Admin Ops Log render cleanly
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);
      const evLogResp = await ownerRequest.get(`${BASE_URL}/browser/events`);
      expect(evLogResp.status()).toBe(200);
      expect(await evLogResp.text()).toContain(createEventIri);

      const opsPageResp = await ownerPage.goto(`${BASE_URL}/admin/ops-log`);
      expect(opsPageResp?.status()).toBe(200);
      await expect(ownerPage.locator('[data-testid="ops-log-table"]')).toBeVisible({
        timeout: 10000,
      });
    } finally {
      await agentCtx.dispose();
      await ownerRequest.delete(`${BASE_URL}/api/commands/grants/${grant.id}`);
      await ownerRequest.delete(`${BASE_URL}/api/commands/grants/principals/${principal.id}`);
    }
  });
});
