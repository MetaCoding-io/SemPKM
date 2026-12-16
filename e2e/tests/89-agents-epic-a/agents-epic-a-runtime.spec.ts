/**
 * Semantic Agents Epic A Runtime E2E Tests (GH #145):
 * - BehaviorIRCompiler rejections (blank nodes, Parallel)
 * - Shadow-mode gate & would_have_executed inspection
 * - Epistemic quarantine (urn:sempkm:agent:{id}:hypotheses hidden from urn:sempkm:current until promoted)
 * - bpkm:Task vertical slice: reversible autonomous effect + 1-click Undo + approval-gated high-impact edit
 * - Agent Studio Home (/browser/agents) 4 legibility questions, strict CSP, and global Kill Switch
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';

const BPKM_TASK = 'urn:sempkm:model:basic-pkm:Task';
const BPKM_PRIORITY = 'urn:sempkm:model:basic-pkm:priority';
const BPKM_STATUS = 'urn:sempkm:model:basic-pkm:taskStatus';
const BPKM_TAGS = 'urn:sempkm:model:basic-pkm:tags';
const DCTERMS_TITLE = 'http://purl.org/dc/terms/title';

test.describe('Semantic Agents Epic A Runtime & Agent Studio (GH #145)', () => {
  test('compiler rejects blank nodes and Parallel, enforces shadow gate, quarantine, undo, and kill switch', async ({
    ownerRequest,
    ownerPage,
  }) => {
    const suffix = `${Date.now()}`;

    // Ensure kill switch is released at start
    await ownerRequest.post(`${BASE_URL}/api/agents/control`, {
      data: { kill_switch_active: false, pause_all: false, reason: 'E2E start' },
    });

    // 1. Seed a target bpkm:Task via Command API
    const taskTitle = `Urgent Epic A Triage Task ${suffix}`;
    const createTaskResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: BPKM_TASK,
          slug: `epic-a-task-${suffix}`,
          properties: {
            [DCTERMS_TITLE]: taskTitle,
            [BPKM_STATUS]: 'todo',
            [BPKM_PRIORITY]: 'low',
          },
        },
      },
    });
    expect(createTaskResp.status()).toBe(200);
    const taskIri: string = (await createTaskResp.json()).results[0].iri;

    // 2. Verify compiler rejects blank nodes and Parallel in v1
    const blankNodeResp = await ownerRequest.post(`${BASE_URL}/api/agents/behaviors`, {
      data: {
        behavior_iri: `urn:sempkm:behavior:bad-bnode-${suffix}`,
        version: '1.0.0',
        agent_iri: `urn:sempkm:agent:e2e-bot-${suffix}`,
        name: 'Bad BNode Behavior',
        tree: {
          node_iri: '_:b0',
          node_type: 'SparqlSelect',
          params: { query: 'SELECT ?s WHERE { ?s ?p ?o }' },
        },
      },
    });
    expect(blankNodeResp.status()).toBe(422);

    const parallelResp = await ownerRequest.post(`${BASE_URL}/api/agents/behaviors`, {
      data: {
        behavior_iri: `urn:sempkm:behavior:bad-parallel-${suffix}`,
        version: '1.0.0',
        agent_iri: `urn:sempkm:agent:e2e-bot-${suffix}`,
        name: 'Bad Parallel Behavior',
        tree: {
          node_iri: `urn:sempkm:behavior:bad-parallel-${suffix}/node/root`,
          node_type: 'Parallel',
          children: [
            {
              node_iri: `urn:sempkm:behavior:bad-parallel-${suffix}/node/c1`,
              node_type: 'SparqlSelect',
              params: { query: 'SELECT ?s WHERE { ?s ?p ?o }' },
            },
          ],
        },
      },
    });
    expect(parallelResp.status()).toBe(422);

    // 3. Deploy bpkm:Task vertical slice behavior
    const behaviorIri = `urn:sempkm:behavior:task-triage-${suffix}`;
    const agentIri = `urn:sempkm:agent:task-triage-assistant`;
    const deployResp = await ownerRequest.post(`${BASE_URL}/api/agents/behaviors`, {
      data: {
        behavior_iri: behaviorIri,
        version: '1.0.0',
        agent_iri: agentIri,
        name: `Task Triage ${suffix}`,
        preset: 'task_triage',
        task_iri: taskIri,
        autonomy_level: 'act-reversible',
      },
    });
    expect(deployResp.status()).toBe(201);
    const deployment = await deployResp.json();
    expect(deployment.shadow_verified).toBe(false);

    // 4. Shadow-mode gate blocks live run before shadow verification
    const blockedLiveResp = await ownerRequest.post(
      `${BASE_URL}/api/agents/behaviors/${deployment.id}/run`,
      { data: { shadow: false } },
    );
    expect(blockedLiveResp.status()).toBe(409);

    // 5. Shadow run succeeds and records would_have_executed without mutating graph
    const shadowRunResp = await ownerRequest.post(
      `${BASE_URL}/api/agents/behaviors/${deployment.id}/run`,
      { data: { shadow: true, initial_memory: { triage_enabled: true, budget: 5 } } },
    );
    expect(shadowRunResp.status()).toBe(200);
    const shadowRun = await shadowRunResp.json();
    expect(shadowRun.state).toBe('completed');
    expect(shadowRun.is_shadow).toBe(true);
    expect(shadowRun.would_have_executed.map((x: any) => x.kind)).toEqual([
      'WriteHypothesis',
      'SemPKMCommand',
      'RequestApproval',
    ]);

    // 6. Live run executes reversible tag + quarantined hypothesis, then suspends at approval gate
    const liveRunResp = await ownerRequest.post(
      `${BASE_URL}/api/agents/behaviors/${deployment.id}/run`,
      { data: { shadow: false, initial_memory: { triage_enabled: true, budget: 5 } } },
    );
    expect(liveRunResp.status()).toBe(200);
    const liveRun = await liveRunResp.json();
    expect(liveRun.state).toBe('suspended');
    expect(liveRun.approval_id).toBeTruthy();

    // Verify quarantined hypothesis is NOT visible in scoped current-graph SPARQL queries
    const scopedHypResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        query:
          'SELECT ?h WHERE { ?h a <urn:sempkm:model:agents:Hypothesis> ; <urn:sempkm:model:agents:subjectIri> <' +
          taskIri +
          '> }',
      },
    });
    expect(scopedHypResp.status()).toBe(200);
    const scopedHypData = await scopedHypResp.json();
    expect(scopedHypData.results.bindings).toEqual([]);

    // 7. Visit Agent Studio Home (/browser/agents) with strict CSP check & exercise UI controls
    await ownerPage.addInitScript(() => {
      const w = window as any;
      w.__cspViolations = w.__cspViolations || [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        w.__cspViolations.push({
          violatedDirective: e.violatedDirective,
          blockedURI: e.blockedURI,
        });
      });
    });

    const studioResp = await ownerPage.goto(`${BASE_URL}/browser/agents`);
    expect(studioResp?.status()).toBe(200);
    const studioCsp = studioResp?.headers()['content-security-policy'] || '';
    expect(studioCsp).toContain("script-src 'self' 'nonce-");
    expect(studioCsp.split('style-src')[0]).not.toContain("'unsafe-inline'");

    await expect(ownerPage.locator('[data-testid="agent-studio-page"]')).toBeVisible({
      timeout: 10000,
    });
    await expect(ownerPage.locator('[data-testid="sidebar-agent-studio-link"]')).toBeVisible();
    await expect(ownerPage.locator('[data-testid="studio-section-waiting"]')).toBeVisible();
    await expect(ownerPage.locator('[data-testid="studio-section-recent"]')).toBeVisible();
    await expect(ownerPage.locator('[data-testid="studio-section-next"]')).toBeVisible();
    await expect(ownerPage.locator('[data-testid="studio-section-needs"]')).toBeVisible();

    // Verify top-row card ordering (Needs & Deployed above Recent & Waiting) and no raw Python dicts
    const needsBox = await ownerPage.locator('[data-testid="studio-section-needs"]').boundingBox();
    const nextBox = await ownerPage.locator('[data-testid="studio-section-next"]').boundingBox();
    const recentBox = await ownerPage.locator('[data-testid="studio-section-recent"]').boundingBox();
    expect(needsBox && nextBox && recentBox).toBeTruthy();
    expect(needsBox!.y).toBeLessThan(recentBox!.y);
    expect(nextBox!.y).toBeLessThan(recentBox!.y);
    const studioText = await ownerPage.locator('[data-testid="agent-studio-page"]').innerText();
    expect(studioText).not.toContain("{'kind':");
    expect(studioText).not.toContain("[{'command':");
    await expect(ownerPage.locator('[data-testid="shadow-proposal-summary"]').first()).toBeVisible();
    await expect(ownerPage.locator('[data-testid="undoable-effect-summary"]').first()).toContainText(
      taskTitle,
    );

    // Approve & Resume the specific suspended run via Agent Studio UI
    const approvalCard = ownerPage.locator(
      `[data-testid="pending-approval-item"][data-approval-id="${liveRun.approval_id}"]`,
    );
    await expect(approvalCard).toBeVisible({ timeout: 10000 });
    await expect(approvalCard.locator('[data-testid="approval-command-summary"]')).toContainText(
      taskTitle,
    );
    await approvalCard.locator('[data-testid="approve-resume-btn"]').click();
    await expect(ownerPage.locator('[data-testid="agent-status-banner"]')).toContainText(
      'Approved and resumed',
      { timeout: 10000 },
    );

    // Verify bpkm:priority became "high" in urn:sempkm:current
    const prioSparqlResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        query: `SELECT ?prio ?tag WHERE { <${taskIri}> <${BPKM_PRIORITY}> ?prio . OPTIONAL { <${taskIri}> <${BPKM_TAGS}> ?tag } }`,
      },
    });
    expect(prioSparqlResp.status()).toBe(200);
    const prioBindings = (await prioSparqlResp.json()).results.bindings;
    expect(prioBindings[0].prio.value).toBe('high');
    expect(prioBindings[0].tag.value).toBe('triaged');

    // Click 1-click Undo Effect on the reversible tagging action
    const undoBtn = ownerPage
      .locator(`[data-testid="undoable-effect-item"] [data-testid="undo-effect-btn"]`)
      .first();
    await expect(undoBtn).toBeVisible({ timeout: 10000 });
    await undoBtn.click();
    await expect(ownerPage.locator('[data-testid="agent-status-banner"]')).toContainText(
      'Undid effect',
      { timeout: 10000 },
    );

    // Verify tag was removed by compensation event
    const afterUndoResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        query: `SELECT ?tag WHERE { <${taskIri}> <${BPKM_TAGS}> ?tag }`,
      },
    });
    expect(afterUndoResp.status()).toBe(200);
    expect((await afterUndoResp.json()).results.bindings).toEqual([]);

    // 8. Start another live run (suspends) and test Global Kill Switch cancelling it immediately
    const liveRun2Resp = await ownerRequest.post(
      `${BASE_URL}/api/agents/behaviors/${deployment.id}/run`,
      { data: { shadow: false, initial_memory: { triage_enabled: true, budget: 5 } } },
    );
    expect(liveRun2Resp.status()).toBe(200);
    const liveRun2 = await liveRun2Resp.json();
    expect(liveRun2.state).toBe('suspended');

    await ownerPage.locator('[data-testid="kill-switch-activate-btn"]').click();
    await expect(ownerPage.locator('[data-testid="kill-switch-status"]')).toContainText(
      'Kill Switch ACTIVE',
      { timeout: 10000 },
    );

    const run2AfterKill = await (
      await ownerRequest.get(`${BASE_URL}/api/agents/runs/${liveRun2.id}`)
    ).json();
    expect(run2AfterKill.state).toBe('cancelled');
    expect(run2AfterKill.kill_switch_triggered).toBe(true);

    // Release Kill Switch cleanly
    await ownerPage.locator('[data-testid="kill-switch-release-btn"]').click();
    await expect(ownerPage.locator('[data-testid="kill-switch-status"]')).toContainText(
      'Runtime Active',
      { timeout: 10000 },
    );

    // 9. Verify PROV-O delegation badge & detail provenance in Event Log (/browser/events)
    const eventLogResp = await ownerRequest.get(`${BASE_URL}/browser/events?obj=${encodeURIComponent(taskIri)}`);
    expect(eventLogResp.status()).toBe(200);
    const eventLogHtml = await eventLogResp.text();
    expect(eventLogHtml).toContain('data-testid="event-delegation-badge"');
    expect(eventLogHtml).toContain('on behalf of');

    // Zero CSP violations across the entire Studio interaction
    const cspViolations = await ownerPage.evaluate(
      () => ((window as any).__cspViolations || []) as any[],
    );
    expect(cspViolations).toEqual([]);
  });
});
