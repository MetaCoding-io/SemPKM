/**
 * Wave 12 Adaptive UI Phase 0 E2E Tests
 *
 * Verifies against the full isolated Slot 3 Docker stack (nginx -> FastAPI -> RDF4J + SQLite):
 * 1. Spec Validator Oracle (/api/adaptive/validate-spec) with live OWL/SHACL + RDF4J dry-run
 * 2. Provenance stamping, Workspace History UI (/browser/workspace-history), and htmx Revert
 * 3. Immutable Everything directory (/browser/everything & /api/adaptive/everything) under strict CSP
 * 4. Element Usage Telemetry (/api/adaptive/telemetry & summary)
 * 5. Durable WorkflowRun persistence (/api/workflow/*\/runs*)
 * 6. Deterministic Model-Edit Benchmark (/api/adaptive/benchmark/evaluate) incl. honest refusal
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';

test.describe('Adaptive UI Phase 0: Oracle, Provenance, Everything, Telemetry & Benchmark', () => {
  test('spec oracle, provenance revert UI, everything directory, telemetry, workflow runs, and benchmark', async ({
    ownerRequest,
    ownerPage,
  }) => {
    const tag = Date.now();

    // -----------------------------------------------------------------------
    // 1. Spec Validator Oracle (valid + dry_run, bad columns, unknown predicate)
    // -----------------------------------------------------------------------
    const validSpecResp = await ownerRequest.post(`${BASE_URL}/api/adaptive/validate-spec`, {
      data: {
        spec_kind: 'view_spec',
        dry_run: true,
        spec: {
          label: 'Active Projects Oracle Probe',
          target_class: 'urn:sempkm:model:basic-pkm:Project',
          renderer_type: 'table',
          columns: ['title', 'status'],
          sparql_query:
            'SELECT ?s ?title ?status WHERE { ' +
            '?s a <urn:sempkm:model:basic-pkm:Project> ; ' +
            '<http://purl.org/dc/terms/title> ?title . ' +
            'OPTIONAL { ?s <urn:sempkm:model:basic-pkm:status> ?status } ' +
            '} ORDER BY ?title',
        },
      },
    });
    expect(validSpecResp.status()).toBe(200);
    const validSpecData = await validSpecResp.json();
    expect(validSpecData.valid).toBe(true);
    expect(validSpecData.dry_run_ok).toBe(true);
    expect(validSpecData.plain_language_reading).toContain('Project');
    expect(validSpecData.plain_language_reading).toContain('table');
    expect(validSpecData.plain_language_reading).toContain('ordered by');

    const unknownPredResp = await ownerRequest.post(`${BASE_URL}/api/adaptive/validate-spec`, {
      data: {
        spec_kind: 'view_spec',
        spec: {
          renderer_type: 'table',
          columns: ['title'],
          sparql_query:
            'SELECT ?s ?title WHERE { ' +
            '?s a <urn:sempkm:model:basic-pkm:Project> ; ' +
            '<http://purl.org/dc/terms/title> ?title ; ' +
            '<urn:sempkm:model:basic-pkm:nonExistentPropE2E> ?x . }',
        },
      },
    });
    expect(unknownPredResp.status()).toBe(200);
    const unknownPredData = await unknownPredResp.json();
    expect(unknownPredData.valid).toBe(false);
    expect(unknownPredData.unknown_predicates).toContain(
      'urn:sempkm:model:basic-pkm:nonExistentPropE2E',
    );

    const missingColResp = await ownerRequest.post(`${BASE_URL}/api/adaptive/validate-spec`, {
      data: {
        spec_kind: 'view_spec',
        spec: {
          renderer_type: 'table',
          columns: ['title', 'unprojectedCol'],
          sparql_query:
            'SELECT ?s ?title WHERE { ?s a <urn:sempkm:model:basic-pkm:Project> ; <http://purl.org/dc/terms/title> ?title }',
        },
      },
    });
    expect(missingColResp.status()).toBe(200);
    const missingColData = await missingColResp.json();
    expect(missingColData.valid).toBe(false);
    expect(missingColData.issues.some((i: any) => i.code === 'columns_not_projected')).toBe(true);

    // -----------------------------------------------------------------------
    // 2. Provenance Stamp + Workspace History UI + Revert (strict CSP)
    // -----------------------------------------------------------------------
    const dashName = `Adaptive E2E Dash ${tag}`;
    const stampResp = await ownerRequest.post(`${BASE_URL}/api/adaptive/history`, {
      data: {
        spec_kind: 'dashboard_spec',
        operation: 'create',
        actor: 'ai:e2e-assistant',
        model_id: 'claude-sonnet',
        evidence_event_iris: [`urn:sempkm:event:e2e-${tag}`],
        reason: `Proposed project board ${tag}`,
        apply_spec: true,
        spec: {
          name: dashName,
          layout: 'single',
          blocks: [],
        },
      },
    });
    expect(stampResp.status()).toBe(201);
    const stamped = await stampResp.json();
    expect(stamped.undo_patch.op).toBe('delete');

    // Verify dashboard actually exists
    const dashListBefore = await ownerRequest.get(`${BASE_URL}/api/dashboard`);
    expect(dashListBefore.status()).toBe(200);
    const dashesBefore = await dashListBefore.json();
    expect(dashesBefore.some((d: any) => d.id === stamped.spec_id)).toBe(true);

    // Attach CSP violation listener on ownerPage
    await ownerPage.addInitScript(() => {
      (window as any).__cspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        (window as any).__cspViolations.push(e.violatedDirective);
      });
    });

    const histPageResp = await ownerPage.goto(`${BASE_URL}/browser/workspace-history`);
    expect(histPageResp?.status()).toBe(200);
    const histCsp = histPageResp?.headers()['content-security-policy'] || '';
    expect(histCsp).toContain("script-src 'self' 'nonce-");
    expect(histCsp.split('style-src')[0]).not.toContain("'unsafe-inline'");

    await expect(ownerPage.locator('[data-testid="workspace-history-table"]')).toBeVisible({
      timeout: 10000,
    });
    const revertBtn = ownerPage.locator(`[data-testid="revert-btn-${stamped.id}"]`);
    await expect(revertBtn).toBeVisible();
    await revertBtn.click();
    await expect(ownerPage.locator('[data-testid="history-status"]')).toContainText(
      'Reverted change successfully',
      { timeout: 10000 },
    );

    // Verify dashboard was deleted by the revert
    const dashListAfter = await ownerRequest.get(`${BASE_URL}/api/dashboard`);
    const dashesAfter = await dashListAfter.json();
    expect(dashesAfter.some((d: any) => d.id === stamped.spec_id)).toBe(false);

    // -----------------------------------------------------------------------
    // 3. Immutable Everything Directory (/browser/everything & API)
    // -----------------------------------------------------------------------
    const evPageResp = await ownerPage.goto(`${BASE_URL}/browser/everything`);
    expect(evPageResp?.status()).toBe(200);
    const evCsp = evPageResp?.headers()['content-security-policy'] || '';
    expect(evCsp).toContain("script-src 'self' 'nonce-");
    await expect(ownerPage.locator('[data-testid="everything-directory-page"]')).toBeVisible({
      timeout: 10000,
    });
    await expect(ownerPage.locator('[data-testid="everything-views-section"]')).toContainText(
      'Projects Table',
    );

    const cspViolations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
    expect(cspViolations).toEqual([]);

    const evApiResp = await ownerRequest.get(`${BASE_URL}/api/adaptive/everything?q=Projects`);
    expect(evApiResp.status()).toBe(200);
    const evApiData = await evApiResp.json();
    expect(evApiData.views.some((v: any) => v.label.includes('Projects'))).toBe(true);

    // 3b. Adaptive ViewSpec creation, /browser/adaptive/view resolution, IRI injection rejection & revert
    const injResp = await ownerRequest.post(`${BASE_URL}/api/adaptive/history`, {
      data: {
        spec_kind: 'view_spec',
        spec_id: 'urn:sempkm:bad> } ; DROP ALL #',
        operation: 'create',
        actor: 'ai:e2e',
        apply_spec: true,
        spec: {
          label: 'Bad IRI',
          renderer_type: 'table',
          sparql_query: 'SELECT ?s WHERE { ?s ?p ?o }',
        },
      },
    });
    expect(injResp.status()).toBe(400);

    const adaptiveIri = `urn:sempkm:adaptive:view:e2e-${tag}`;
    const avStamp = await ownerRequest.post(`${BASE_URL}/api/adaptive/history`, {
      data: {
        spec_kind: 'view_spec',
        spec_id: adaptiveIri,
        operation: 'create',
        actor: 'ai:e2e-assistant',
        model_id: 'claude-sonnet',
        reason: 'Adaptive projects view E2E',
        apply_spec: true,
        spec: {
          label: `Adaptive Projects E2E ${tag}`,
          target_class: 'urn:sempkm:model:basic-pkm:Project',
          renderer_type: 'table',
          columns: ['title'],
          sparql_query:
            'SELECT ?s ?title WHERE { ?s a <urn:sempkm:model:basic-pkm:Project> ; <http://purl.org/dc/terms/title> ?title }',
        },
      },
    });
    expect(avStamp.status()).toBe(201);
    const avRecId = (await avStamp.json()).id;

    await ownerPage.goto(`${BASE_URL}/browser/everything`);
    const openAdaptiveLink = ownerPage.locator('[data-testid="open-adaptive-view-btn"]').first();
    await expect(openAdaptiveLink).toBeVisible({ timeout: 10000 });
    await openAdaptiveLink.click();
    await expect(ownerPage.locator('[data-testid="adaptive-view-page"]')).toContainText(
      `Adaptive Projects E2E ${tag}`,
      { timeout: 10000 },
    );

    const avRevert = await ownerRequest.post(`${BASE_URL}/api/adaptive/history/${avRecId}/revert`);
    expect(avRevert.status()).toBe(200);

    // -----------------------------------------------------------------------
    // 4. Element Usage Telemetry
    // -----------------------------------------------------------------------
    const telTarget = `urn:sempkm:model:basic-pkm:view-project-table:${tag}`;
    const telResp = await ownerRequest.post(`${BASE_URL}/api/adaptive/telemetry`, {
      data: {
        events: [
          {
            target_kind: 'view_spec',
            target_id: telTarget,
            event_type: 'open',
            session_id: `e2e-sess-${tag}`,
          },
          {
            target_kind: 'view_spec',
            target_id: telTarget,
            event_type: 'dwell',
            dwell_ms: 3500,
            session_id: `e2e-sess-${tag}`,
          },
        ],
      },
    });
    expect(telResp.status()).toBe(201);
    expect((await telResp.json()).recorded).toBe(2);

    const telSummaryResp = await ownerRequest.get(`${BASE_URL}/api/adaptive/telemetry/summary`);
    expect(telSummaryResp.status()).toBe(200);
    const telSummary = await telSummaryResp.json();
    const row = telSummary.targets.find((t: any) => t.target_id === telTarget);
    expect(row).toBeTruthy();
    expect(row.open_count).toBe(1);
    expect(row.total_dwell_ms).toBe(3500);

    // -----------------------------------------------------------------------
    // 5. Durable WorkflowRun persistence
    // -----------------------------------------------------------------------
    const wfCreateResp = await ownerRequest.post(`${BASE_URL}/api/workflow`, {
      data: {
        name: `E2E Durable Flow ${tag}`,
        steps: [
          {
            type: 'view',
            label: 'Step 1',
            config: { spec_iri: 'urn:sempkm:model:basic-pkm:view-project-table' },
          },
          {
            type: 'form',
            label: 'Step 2',
            config: { target_class: 'urn:sempkm:model:basic-pkm:Task' },
          },
        ],
      },
    });
    expect(wfCreateResp.status()).toBe(201);
    const wf = await wfCreateResp.json();

    const runStartResp = await ownerRequest.post(`${BASE_URL}/api/workflow/${wf.id}/runs`, {
      data: { case_id: `case-e2e-${tag}`, session_id: `e2e-sess-${tag}` },
    });
    expect(runStartResp.status()).toBe(201);
    const run = await runStartResp.json();
    expect(run.status).toBe('running');

    const runStepResp = await ownerRequest.post(`${BASE_URL}/api/workflow/runs/${run.id}/step`, {
      data: { step_index: 1, event: 'step_visited' },
    });
    expect(runStepResp.status()).toBe(200);
    expect((await runStepResp.json()).current_step).toBe(1);

    const runDoneResp = await ownerRequest.post(
      `${BASE_URL}/api/workflow/runs/${run.id}/complete`,
      { data: { status: 'completed' } },
    );
    expect(runDoneResp.status()).toBe(200);
    const completedRun = await runDoneResp.json();
    expect(completedRun.status).toBe('completed');
    expect(completedRun.step_events.length).toBe(3);

    // -----------------------------------------------------------------------
    // 6. Model-Edit Benchmark Evaluate & Honest Refusal
    // -----------------------------------------------------------------------
    const benchResp = await ownerRequest.post(`${BASE_URL}/api/adaptive/benchmark/evaluate`, {
      data: {},
    });
    expect(benchResp.status()).toBe(200);
    const bench = await benchResp.json();
    expect(bench.pass_rate).toBe(1);
    expect(bench.honest_refusal_rate).toBe(1);
    expect(bench.untouched_invariance_rate).toBe(1);

    const hallucinationResp = await ownerRequest.post(
      `${BASE_URL}/api/adaptive/benchmark/evaluate`,
      {
        data: {
          case_ids: ['refuse-missing-property-book-date-finished'],
          submissions: [
            {
              case_id: 'refuse-missing-property-book-date-finished',
              action: 'patch',
              repair_iterations: 1,
              spec: {
                renderer_type: 'timeline',
                columns: ['title', 'dateFinished'],
                sparql_query:
                  'SELECT ?s ?title ?dateFinished WHERE { ?s a <urn:sempkm:model:basic-pkm:Book> ; <http://purl.org/dc/terms/title> ?title ; <urn:sempkm:model:basic-pkm:dateFinished> ?dateFinished }',
              },
            },
          ],
        },
      },
    );
    expect(hallucinationResp.status()).toBe(200);
    const hallucination = await hallucinationResp.json();
    expect(hallucination.honest_refusal_rate).toBe(0);
    expect(hallucination.passed_cases).toBe(0);
  });
});
