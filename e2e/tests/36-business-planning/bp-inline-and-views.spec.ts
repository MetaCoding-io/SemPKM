/**
 * Business Planning Inline Renderers, Empty States & ViewSpec Routes E2E (GH #95)
 *
 * Covers TOUR #61, #62, #64:
 * - #64: Custom ViewSpec routes (/browser/views/{quadrant,bmc,okr,decision-matrix}/{spec_iri})
 *        including LeanCanvasSection (bp:leanSectionContent + 9 Lean Canvas blocks)
 * - #62: Inline visual renderers on object read view for ALL 15 BP container types
 *        plus DecisionMatrix with Criteria/Alternatives and 0 Scores
 * - #61: Clear workflow empty-state guidance on ALL 15 empty BP containers (no "No content")
 * - Strict CSP compliance (0 securitypolicyviolation events)
 */
import { test, expect } from '../../fixtures/auth';
import { waitForIdle, waitForWorkspace } from '../../helpers/wait-for';

const BASE_URL = process.env.TEST_BASE_URL || 'http://localhost:3901';
const BP = 'urn:sempkm:model:business-planning:';
const DCTERMS = 'http://purl.org/dc/terms/';

const ALL_15_CONTAINERS = [
  { type: 'EisenhowerMatrix', selector: '.bp-inline-quadrant .quadrant-board', seedId: 'seed-matrix-priorities' },
  { type: 'SWOTAnalysis', selector: '.bp-inline-quadrant .quadrant-board', seedId: 'seed-swot-product-launch' },
  { type: 'BCGMatrix', selector: '.bp-inline-quadrant .quadrant-board', seedId: 'seed-bcg-portfolio' },
  { type: 'AnsoffMatrix', selector: '.bp-inline-quadrant .quadrant-board', seedId: 'seed-ansoff-growth' },
  { type: 'StakeholderMap', selector: '.bp-inline-quadrant .quadrant-board', seedId: 'seed-stakeholder-map-project' },
  { type: 'RiskMatrix', selector: '.bp-inline-quadrant .quadrant-board', seedId: 'seed-risk-matrix-launch' },
  { type: 'BusinessModelCanvas', selector: '.bp-inline-bmc .bmc-board', seedId: 'seed-canvas-sempkm' },
  { type: 'LeanCanvas', selector: '.bp-inline-bmc .bmc-board', seedId: 'seed-lean-app' },
  { type: 'Objective', selector: '.bp-inline-okr .okr-board', seedId: 'seed-objective-product-quality' },
  { type: 'DecisionMatrix', selector: '.bp-inline-dm .dm-board', seedId: 'seed-dm-tech-selection' },
  { type: 'PorterAnalysis', selector: '.bp-inline-porter .bp-framework-grid--porter', seedId: 'seed-porter-saas' },
  { type: 'PESTLEAnalysis', selector: '.bp-inline-pestle .bp-framework-grid--pestle', seedId: 'seed-pestle-market' },
  { type: 'BalancedScorecard', selector: '.bp-inline-bsc .bp-framework-grid--bsc', seedId: 'seed-bsc-strategy' },
  { type: 'RACIMatrix', selector: '.bp-inline-raci .bp-raci-table', seedId: 'seed-raci-platform' },
  { type: 'ValueChain', selector: '.bp-inline-value-chain .bp-vc-stack', seedId: 'seed-vc-saas' },
];

test.describe('Business Planning Inline & ViewSpec Routes (GH #95)', () => {
  test('ViewSpec routes (#64), LeanCanvas, all 15 inline renderers (#62) & empty states (#61)', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const cspViolations: string[] = [];
    const pageErrors: string[] = [];
    ownerPage.on('securitypolicyviolation', (e) => {
      cspViolations.push(`${e.violatedDirective}: ${e.blockedURI}`);
    });
    ownerPage.on('pageerror', (err) => {
      pageErrors.push(err.message);
    });

    // Ensure business-planning model is installed and artifacts are fresh (loads LeanCanvas ViewSpec)
    const modelsResp = await ownerRequest.get(`${BASE_URL}/admin/models`);
    const modelsHtml = await modelsResp.text();
    if (!modelsHtml.includes('/admin/models/business-planning/refresh-artifacts')) {
      const installResp = await ownerRequest.post(`${BASE_URL}/admin/models/install`, {
        form: { path: '/app/models/business-planning' },
      });
      expect(installResp.ok()).toBeTruthy();
    } else {
      const refreshResp = await ownerRequest.post(`${BASE_URL}/admin/models/business-planning/refresh-artifacts`);
      expect(refreshResp.ok()).toBeTruthy();
    }

    // ------------------------------------------------------------------
    // 1. Custom ViewSpec routes (TOUR #64) + LeanCanvas ViewSpec
    // ------------------------------------------------------------------
    const availResp = await ownerRequest.get(`${BASE_URL}/browser/views/available`);
    expect(availResp.ok()).toBeTruthy();
    const specs: Array<{ spec_iri: string; renderer_type: string; label: string; target_class?: string }> =
      await availResp.json();

    const quadrantSpec = specs.find((s) => s.renderer_type === 'quadrant');
    const bmcSpec = specs.find(
      (s) => s.renderer_type === 'bmc' && (s.spec_iri.includes('bmc-canvas') || s.label.includes('Business Model')),
    );
    const leanSpec = specs.find(
      (s) => s.renderer_type === 'bmc' && (s.spec_iri.includes('leancanvas') || s.label.includes('Lean')),
    );
    const okrSpec = specs.find((s) => s.renderer_type === 'okr');
    const dmSpec = specs.find((s) => s.renderer_type === 'decision-matrix');

    expect(quadrantSpec).toBeDefined();
    expect(bmcSpec).toBeDefined();
    expect(leanSpec).toBeDefined();
    expect(okrSpec).toBeDefined();
    expect(dmSpec).toBeDefined();

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    const viewRouteChecks = [
      { renderer: 'quadrant', spec: quadrantSpec!, selector: '.quadrant-board', isLean: false },
      { renderer: 'bmc', spec: bmcSpec!, selector: '.bmc-board', isLean: false },
      { renderer: 'bmc', spec: leanSpec!, selector: '.bmc-board[data-content-predicate*="leanSectionContent"]', isLean: true },
      { renderer: 'okr', spec: okrSpec!, selector: '.okr-board', isLean: false },
      { renderer: 'decision-matrix', spec: dmSpec!, selector: '.dm-board', isLean: false },
    ];

    for (const check of viewRouteChecks) {
      const encIri = encodeURIComponent(check.spec.spec_iri);
      const routeResp = await ownerRequest.get(`${BASE_URL}/browser/views/${check.renderer}/${encIri}`);
      expect(routeResp.status(), `GET /browser/views/${check.renderer}/${check.spec.spec_iri}`).toBe(200);

      await ownerPage.evaluate(
        ({ specialType, title }) => {
          const dv = (window as any).SemPKM._dockview;
          dv.addPanel({
            id: 'bp-spec-' + Math.random().toString(36).slice(2, 8),
            component: 'special-panel',
            params: { specialType, isView: true, isSpecial: true },
            title,
          });
        },
        { specialType: `views/${check.renderer}/${encIri}`, title: check.spec.label },
      );
      await ownerPage.waitForSelector(check.selector, { timeout: 15_000 });
      const activeBoard = ownerPage.locator(check.selector).last();
      await expect(activeBoard).toBeVisible();

      if (check.isLean) {
        await expect(activeBoard).toContainText('Problem');
        await expect(activeBoard).toContainText('Solution');
        await expect(activeBoard).toContainText('Unique Value Proposition');
      }
    }

    // ------------------------------------------------------------------
    // 2. Populated inline renderers for ALL 15 BP container types (#62)
    // ------------------------------------------------------------------
    for (const c of ALL_15_CONTAINERS) {
      const seedIri = `${BP}${c.seedId}`;
      const resp = await ownerRequest.get(`${BASE_URL}/browser/object/${encodeURIComponent(seedIri)}`);
      expect(resp.status(), `Read view for ${c.type} (${seedIri})`).toBe(200);
      const html = await resp.text();
      expect(html, `${c.type} must render inline container instead of empty`).toContain('bp-inline-container');
      expect(html, `${c.type} must not render "No content"`).not.toContain('No content');
    }

    // Open representative populated containers in the live workspace DOM & verify interactive visuals
    for (const c of [
      ALL_15_CONTAINERS[0], // EisenhowerMatrix
      ALL_15_CONTAINERS[7], // LeanCanvas
      ALL_15_CONTAINERS[8], // Objective
      ALL_15_CONTAINERS[9], // DecisionMatrix
      ALL_15_CONTAINERS[10], // PorterAnalysis
      ALL_15_CONTAINERS[11], // PESTLEAnalysis
      ALL_15_CONTAINERS[12], // BalancedScorecard
      ALL_15_CONTAINERS[13], // RACIMatrix
      ALL_15_CONTAINERS[14], // ValueChain
    ]) {
      const seedIri = `${BP}${c.seedId}`;
      await ownerPage.evaluate(
        ({ iri, label }) => {
          (window as any).SemPKM.openTab(iri, label, 'read');
        },
        { iri: seedIri, label: c.type },
      );
      await ownerPage.waitForSelector(`.object-read-view ${c.selector}`, { timeout: 15_000 });
      await expect(ownerPage.locator(`.object-read-view ${c.selector}`).last()).toBeVisible();
    }

    // ------------------------------------------------------------------
    // 3. Empty-state guidance for ALL 15 container types (#61)
    //    + DecisionMatrix with Criteria+Alternatives and 0 Scores
    // ------------------------------------------------------------------
    const createdIris: string[] = [];
    try {
      const createBatch = ALL_15_CONTAINERS.map((c, idx) => ({
        command: 'object.create',
        params: {
          type: `${BP}${c.type}`,
          properties: {
            [`${DCTERMS}title`]: `E2E Empty ${c.type}`,
          },
        },
        slot: `empty_${idx}`,
      }));

      // Also create a DecisionMatrix with 1 Criterion + 1 Alternative (0 Scores)
      createBatch.push(
        {
          command: 'object.create',
          params: {
            type: `${BP}DecisionMatrix`,
            properties: { [`${DCTERMS}title`]: 'E2E Zero Score DM' },
          },
          slot: 'dm_zero',
        } as any,
        {
          command: 'object.create',
          params: {
            type: `${BP}Criterion`,
            properties: {
              [`${DCTERMS}title`]: 'Reliability',
              [`${BP}weight`]: 1.0,
            },
          },
          slot: 'crit_zero',
        } as any,
        {
          command: 'object.create',
          params: {
            type: `${BP}Alternative`,
            properties: {
              [`${DCTERMS}title`]: 'Option Alpha',
            },
          },
          slot: 'alt_zero',
        } as any,
        {
          command: 'edge.create',
          params: {
            source: '@slot:crit_zero',
            target: '@slot:dm_zero',
            predicate: `${BP}belongsToDecisionMatrix`,
          },
        } as any,
        {
          command: 'edge.create',
          params: {
            source: '@slot:alt_zero',
            target: '@slot:dm_zero',
            predicate: `${BP}belongsToDecisionMatrix`,
          },
        } as any,
      );

      const batchResp = await ownerRequest.post(`${BASE_URL}/api/commands`, { data: createBatch });
      expect(batchResp.ok()).toBeTruthy();
      const batchData = await batchResp.json();
      for (const r of batchData.results) {
        createdIris.push(r.iri);
      }

      // Verify empty-state guidance on ALL 15 empty containers
      for (let i = 0; i < ALL_15_CONTAINERS.length; i++) {
        const emptyIri = batchData.results[i].iri;
        const c = ALL_15_CONTAINERS[i];
        const htmlResp = await ownerRequest.get(`${BASE_URL}/browser/object/${encodeURIComponent(emptyIri)}`);
        expect(htmlResp.status()).toBe(200);
        const html = await htmlResp.text();
        expect(html, `Empty ${c.type} must show guidance`).toContain('bp-inline-empty-guidance');
        expect(html, `Empty ${c.type} must have CSP-safe quick-create button`).toContain('showCreateFormForType');
        expect(html, `Empty ${c.type} must not show "No content"`).not.toContain('No content');
      }

      // Open one empty container in the live DOM to verify visual empty-state guidance
      const emptyEisenIri = batchData.results[0].iri;
      await ownerPage.evaluate((iri) => {
        (window as any).SemPKM.openTab(iri, 'E2E Empty EisenhowerMatrix', 'read');
      }, emptyEisenIri);
      await ownerPage.waitForSelector('.bp-inline-empty-guidance', { timeout: 15_000 });
      await expect(ownerPage.locator('.bp-inline-empty-guidance').last()).toBeVisible();

      // Verify DecisionMatrix with Criteria+Alternatives & 0 Scores renders .dm-board (not empty guidance)
      const dmZeroIri = batchData.results[ALL_15_CONTAINERS.length].iri;
      await ownerPage.evaluate((iri) => {
        (window as any).SemPKM.openTab(iri, 'E2E Zero Score DM', 'read');
      }, dmZeroIri);
      await ownerPage.waitForSelector('.bp-inline-dm .dm-board', { timeout: 15_000 });
      await expect(ownerPage.locator('.bp-inline-dm .dm-board').last()).toContainText('Option Alpha');
      await expect(ownerPage.locator('.bp-inline-dm .dm-board').last()).toContainText('Reliability');

      await waitForIdle(ownerPage);
      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      for (const iri of createdIris) {
        await ownerRequest.post(`${BASE_URL}/api/sparql`, {
          data: { query: `DELETE WHERE { <${iri}> ?p ?o }` },
        });
        await ownerRequest.post(`${BASE_URL}/api/sparql`, {
          data: { query: `DELETE WHERE { ?s ?p <${iri}> }` },
        });
      }
    }
  });
});
