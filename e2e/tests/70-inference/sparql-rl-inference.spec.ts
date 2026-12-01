/**
 * Experimental SPARQL-RL Inference Support E2E Tests (GH #38)
 *
 * Verifies against live RDF4J + SQLite + FastAPI + nginx stack:
 * 1. Engine selector (owlrl default, sparql-rl experimental) & Benchmark button render
 *    in the Inference panel under strict CSP (0 violations).
 * 2. POST /api/inference/run?engine=sparql-rl materializes inverse triples directly
 *    in RDF4J and returns fixpoint step telemetry.
 * 3. Dismiss state in SQLite is preserved across owlrl <-> sparql-rl runs.
 * 4. POST /api/inference/benchmark performs a dry-run parity & latency comparison.
 * 5. htmx UI controls trigger SPARQL-RL inference and Benchmark rendering cleanly.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';
import { Page } from '@playwright/test';

async function openBottomPanelTab(page: Page, tabName: string) {
  await page.evaluate(() => {
    const panel = document.getElementById('bottom-panel');
    if (!panel) return;
    const h = panel.style.height;
    if (!h || h === '0px' || h === '0') {
      if (typeof (window as any).SemPKM?.toggleBottomPanel === 'function') {
        (window as any).SemPKM.toggleBottomPanel();
      }
    }
  });
  await page.waitForTimeout(400);
  await page.click(`.panel-tab[data-panel="${tabName}"]`);
  await waitForIdle(page);
}

test.describe('SPARQL-RL Inference (GH #38)', () => {
  test('inference panel exposes engine selector and benchmark button with 0 CSP violations', async ({
    ownerPage,
  }) => {
    await ownerPage.addInitScript(() => {
      (window as any).__cspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        (window as any).__cspViolations.push({
          violatedDirective: e.violatedDirective,
          blockedURI: e.blockedURI,
        });
      });
    });

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await openBottomPanelTab(ownerPage, 'inference');
    await expect(ownerPage.locator('.inference-panel')).toBeVisible({ timeout: 10000 });

    const engineSelect = ownerPage.locator('#inference-engine-select');
    await expect(engineSelect).toBeVisible();
    await expect(engineSelect).toHaveValue('owlrl');

    const options = await engineSelect.locator('option').allInnerTexts();
    expect(options.some((t) => t.includes('owlrl'))).toBeTruthy();
    expect(options.some((t) => t.includes('SPARQL-RL'))).toBeTruthy();

    const benchmarkBtn = ownerPage.locator('.inference-benchmark-btn');
    await expect(benchmarkBtn).toBeVisible();
    expect(await benchmarkBtn.getAttribute('hx-post')).toBe('/api/inference/benchmark');

    const refreshBtn = ownerPage.locator('.inference-refresh-btn').first();
    expect(await refreshBtn.getAttribute('hx-include')).toBe('#inference-engine-select');

    const violations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
    expect(violations).toEqual([]);
  });

  test('sparql-rl materializes inverse triple, preserves dismiss state, and passes dry-run benchmark parity', async ({
    ownerPage,
    ownerSessionToken,
  }) => {
    const api = ownerPage.context().request;
    const headers = { Cookie: `sempkm_session=${ownerSessionToken}` };

    // 1. Create fresh Project + Person + one-sided hasParticipant link
    const createResp = await api.post(`${BASE_URL}/api/commands`, {
      headers,
      data: [
        {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Project',
            properties: { 'http://purl.org/dc/terms/title': 'SPARQL-RL Test Project' },
          },
        },
        {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Person',
            properties: { 'http://xmlns.com/foaf/0.1/name': 'SPARQL-RL Test Person' },
          },
        },
      ],
    });
    expect(createResp.ok()).toBeTruthy();
    const created = await createResp.json();
    const projectIri = created.results[0].iri;
    const personIri = created.results[1].iri;

    const patchResp = await api.post(`${BASE_URL}/api/commands`, {
      headers,
      data: {
        command: 'object.patch',
        params: {
          iri: projectIri,
          properties: { 'urn:sempkm:model:basic-pkm:hasParticipant': personIri },
        },
      },
    });
    expect(patchResp.ok()).toBeTruthy();

    // 2. Run inference with engine=sparql-rl
    const srlResp = await api.post(`${BASE_URL}/api/inference/run?engine=sparql-rl`, {
      headers,
    });
    expect(srlResp.ok()).toBeTruthy();
    const srlData = await srlResp.json();
    expect(srlData.engine).toBe('sparql-rl');
    expect(srlData.total_inferred).toBeGreaterThan(0);
    expect(srlData.iterations).toBeGreaterThanOrEqual(1);
    expect(Array.isArray(srlData.step_telemetry)).toBeTruthy();
    expect(srlData.duration_ms).toBeGreaterThanOrEqual(0);

    // 3. Verify inverse triple exists
    const triplesResp = await api.get(`${BASE_URL}/api/inference/triples`, { headers });
    expect(triplesResp.ok()).toBeTruthy();
    const triples = await triplesResp.json();
    const inverseTriple = triples.find(
      (t: any) =>
        t.subject === personIri &&
        t.predicate.includes('participatesIn') &&
        t.object === projectIri,
    );
    expect(inverseTriple).toBeTruthy();

    // 4. Dry-run benchmark compares owlrl vs sparql-rl with exact parity
    const benchResp = await api.post(`${BASE_URL}/api/inference/benchmark`, { headers });
    expect(benchResp.ok()).toBeTruthy();
    const bench = await benchResp.json();
    expect(bench.dry_run).toBe(true);
    expect(bench.parity.exact_match).toBe(true);
    expect(bench.parity.jaccard_similarity).toBe(1);
    expect(bench.owlrl.total_triples).toBe(bench.sparql_rl.total_triples);
    expect(bench.sparql_rl.converged).toBe(true);
    expect(bench.sparql_rl.rules_compiled).toBeGreaterThan(0);

    // 5. Dismiss the triple and re-run with sparql-rl -> dismissed state preserved
    const dismissResp = await api.post(
      `${BASE_URL}/api/inference/triples/${inverseTriple.triple_hash}/dismiss`,
      { headers },
    );
    expect(dismissResp.ok()).toBeTruthy();

    const rerunResp = await api.post(`${BASE_URL}/api/inference/run`, {
      headers,
      data: { engine: 'sparql-rl' },
    });
    expect(rerunResp.ok()).toBeTruthy();
    const rerunData = await rerunResp.json();
    expect(rerunData.preserved_dismissed).toBeGreaterThanOrEqual(1);

    // Confirm triple remains dismissed
    const afterTriples = await (
      await api.get(`${BASE_URL}/api/inference/triples`, { headers })
    ).json();
    const stillDismissed = afterTriples.find(
      (t: any) => t.triple_hash === inverseTriple.triple_hash,
    );
    expect(stillDismissed.status).toBe('dismissed');
  });

  test('UI engine selector and benchmark button update inference results via htmx', async ({
    ownerPage,
  }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await openBottomPanelTab(ownerPage, 'inference');
    await expect(ownerPage.locator('.inference-panel')).toBeVisible({ timeout: 10000 });

    // Switch engine to sparql-rl and click Refresh
    await ownerPage.locator('#inference-engine-select').selectOption('sparql-rl');
    const [runResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/api/inference/run') && r.request().method() === 'POST',
      ),
      ownerPage.locator('.inference-refresh-btn').first().click(),
    ]);
    expect(runResp.status()).toBe(200);
    await waitForIdle(ownerPage);
    await expect(ownerPage.locator('#inference-results .inference-summary')).toContainText(
      'sparql-rl',
    );

    // Click Benchmark button and verify dry-run comparison renders
    const [benchResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/api/inference/benchmark') && r.request().method() === 'POST',
      ),
      ownerPage.locator('.inference-benchmark-btn').click(),
    ]);
    expect(benchResp.status()).toBe(200);
    await waitForIdle(ownerPage);
    await expect(ownerPage.locator('#inference-benchmark-summary')).toContainText(
      'Engine Benchmark (Dry Run)',
    );
    await expect(ownerPage.locator('#inference-results')).toContainText('Exact Match');
  });
});
