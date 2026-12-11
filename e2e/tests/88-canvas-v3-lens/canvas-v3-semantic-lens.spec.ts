/**
 * Spatial Canvas v3.0-3 Semantic Lens, Card Fields, Edge Filters & Frame Layouts E2E Tests
 * (Wave 16 Lane 1, GH #144 / Pillar C / NG-3)
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

async function openCanvas(page: any) {
  await page.goto(`${BASE_URL}/browser/`);
  await waitForWorkspace(page);
  await page.evaluate(() => {
    if (typeof (window as any).SemPKM?.openCanvasTab === 'function') {
      (window as any).SemPKM.openCanvasTab();
    }
  });
  await page.waitForSelector('#spatial-canvas-root', { timeout: 15000 });
  await page.waitForFunction(
    () => !!(window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.mounted,
    undefined,
    { timeout: 15000 },
  );
}

test.describe('Spatial Canvas v3.0-3 Semantic Lens (NG-3)', () => {
  test('style rules, auto-legend, progress chips, edge filters, frame policies/layouts & subgraph auto-layout', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const pageErrors: string[] = [];
    ownerPage.on('pageerror', (err: Error) => {
      pageErrors.push(err.message);
    });

    // 1. Seed two RDF Notes via Command API
    const createRes = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [
        {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Note',
            properties: { 'http://purl.org/dc/terms/title': 'Lens Alpha Note' },
          },
        },
        {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Note',
            properties: { 'http://purl.org/dc/terms/title': 'Lens Beta Note' },
          },
        },
      ],
    });
    expect(createRes.ok()).toBeTruthy();
    const createJson = await createRes.json();
    const iriA: string = createJson.results[0].iri;
    const iriB: string = createJson.results[1].iri;

    // 2. Verify backend POST /api/canvas/{id}/evaluate-rules & mutating SPARQL rejection
    const evalDoc = {
      nodes: [
        {
          id: iriA,
          uri: iriA,
          title: 'Lens Alpha Note',
          typeIri: 'urn:sempkm:model:basic-pkm:Note',
          x: 48,
          y: 96,
          width: 260,
          height: 140,
          shaclChips: [{ label: 'Status', value: 'Done', path: 'status' }],
        },
        {
          id: iriB,
          uri: iriB,
          title: 'Lens Beta Note',
          typeIri: 'urn:sempkm:model:basic-pkm:Note',
          x: 432,
          y: 96,
          width: 260,
          height: 140,
          shaclChips: [{ label: 'Status', value: 'In Progress', path: 'status' }],
        },
      ],
      edges: [
        {
          id: 'e-lens-1',
          source: iriA,
          target: iriB,
          predicate: 'http://purl.org/dc/terms/references',
          label: 'references',
          edgeKind: 'rdf-asserted',
        },
      ],
      frames: [
        { id: 'f-eval', title: 'Sprint Frame', mode: 'group', x: 24, y: 48, width: 340, height: 240 },
      ],
    };

    const evalResp = await ownerRequest.post(`${BASE_URL}/api/canvas/default/evaluate-rules`, {
      data: {
        document: evalDoc,
        styleRules: [
          {
            id: 'r-frame',
            name: 'In Sprint',
            enabled: true,
            condition: { kind: 'frame_membership', frameId: 'f-eval' },
            channels: { border: '#0f766e', badge: 'Sprint' },
          },
          {
            id: 'r-deg',
            name: 'Connected',
            enabled: true,
            condition: { kind: 'degree', op: 'gte', threshold: 1 },
            channels: { fill: '#ecfeff' },
          },
          {
            id: 'r-ask',
            name: 'Has Title ASK',
            enabled: true,
            condition: { kind: 'sparql_ask', sparql: 'ASK { ?this <http://purl.org/dc/terms/title> ?t }' },
            channels: { icon: 'sparkles' },
          },
        ],
      },
    });
    expect(evalResp.ok()).toBeTruthy();
    const evalJson = await evalResp.json();
    expect(evalJson.ruleResults.find((r: any) => r.ruleId === 'r-frame')?.matchCount).toBe(1);
    expect(evalJson.ruleResults.find((r: any) => r.ruleId === 'r-deg')?.matchCount).toBe(2);
    expect(evalJson.ruleResults.find((r: any) => r.ruleId === 'r-ask')?.matchCount).toBe(2);
    expect(evalJson.legend.length).toBe(3);

    const badMutResp = await ownerRequest.post(`${BASE_URL}/api/canvas/default/evaluate-rules`, {
      data: {
        document: evalDoc,
        styleRules: [
          {
            id: 'r-bad',
            name: 'Bad Mutate',
            enabled: true,
            condition: { kind: 'sparql_ask', sparql: 'DELETE WHERE { ?s ?p ?o }' },
            channels: {},
          },
        ],
      },
    });
    expect(badMutResp.status()).toBe(400);

    const propsBatchResp = await ownerRequest.post(`${BASE_URL}/api/canvas/nodes-properties`, {
      data: { iris: [iriA, iriB] },
    });
    expect(propsBatchResp.ok()).toBeTruthy();
    const propsBatchJson = await propsBatchResp.json();
    expect(propsBatchJson.propertiesByIri[iriA]).toBeTruthy();

    // 3. Open Spatial Canvas & verify toolbar controls
    await openCanvas(ownerPage);
    await expect(ownerPage.locator('[data-role="canvas-lens-menu"]')).toBeVisible();
    await expect(ownerPage.locator('[data-role="canvas-edge-filter-btn"]')).toBeVisible();
    await expect(ownerPage.locator('[data-role="canvas-subgraph-layout-btn"]')).toBeVisible();

    // Seed board with RDF cards, progress/status chips, asserted + inferred + annotation edges, and a frame
    await ownerPage.evaluate(
      ({ a, b }) => {
        const api = (window as any).SemPKMCanvas;
        api.importState({
          nodes: [
            {
              id: a,
              uri: a,
              title: 'Lens Alpha Note',
              typeIri: 'urn:sempkm:model:basic-pkm:Note',
              typeLabel: 'Note',
              x: 48,
              y: 120,
              collapsed: false,
              shaclChips: [
                { label: 'Status', value: 'Done', path: 'status' },
                { label: 'Progress', value: '0.8', path: 'progress' },
                { label: 'Owner', value: 'Alice', path: 'owner' },
              ],
            },
            {
              id: b,
              uri: b,
              title: 'Lens Beta Note',
              typeIri: 'urn:sempkm:model:basic-pkm:Note',
              typeLabel: 'Note',
              x: 432,
              y: 120,
              collapsed: false,
              shaclChips: [
                { label: 'Status', value: 'In Progress', path: 'status' },
                { label: 'Completion', value: '45', path: 'completion' },
              ],
            },
          ],
          edges: [
            {
              id: 'e-asserted',
              source: a,
              target: b,
              predicate: 'http://purl.org/dc/terms/references',
              label: 'references',
              edgeKind: 'rdf-asserted',
            },
            {
              id: 'e-inferred',
              source: b,
              target: a,
              predicate: 'http://www.w3.org/2004/02/skos/core#related',
              label: 'related',
              edgeKind: 'rdf-inferred',
              inferred: true,
            },
            {
              id: 'e-ann',
              source: a,
              target: b,
              predicate: null,
              label: 'canvas note',
              edgeKind: 'annotation',
            },
          ],
          frames: [
            {
              id: 'f-sprint',
              title: 'Sprint Board',
              mode: 'group',
              x: 24,
              y: 48,
              width: 720,
              height: 360,
            },
          ],
          viewport: { x: 0, y: 0, zoom: 1 },
        });
      },
      { a: iriA, b: iriB },
    );

    // 4. Verify progress bar chips rendered on both cards (80% & 45%)
    const progressBars = ownerPage.locator('.spatial-shacl-chip--progress');
    await expect(progressBars).toHaveCount(2);
    await expect(ownerPage.locator(`.spatial-node[data-node-id="${iriA}"] .spatial-shacl-chip--progress`)).toContainText('80%');
    await expect(ownerPage.locator(`.spatial-node[data-node-id="${iriB}"] .spatial-shacl-chip--progress`)).toContainText('45%');

    // 5. Open Lenses popover, toggle "By Status" lens, verify Auto-Legend & card badges
    await ownerPage.locator('[data-role="canvas-lens-menu"]').click();
    const lensPopover = ownerPage.locator('.spatial-lens-popover');
    await expect(lensPopover).toBeVisible();
    await lensPopover.locator('[data-toggle-lens="By Status"]').click();

    const legend = ownerPage.locator('[data-role="canvas-legend"]');
    await expect(legend).toBeVisible();
    await expect(legend).toContainText('Status: Done');
    await expect(ownerPage.locator(`.spatial-node[data-node-id="${iriA}"] .spatial-lens-badge`)).toContainText('Done');
    await expect(ownerPage.locator(`.spatial-node[data-node-id="${iriB}"] .spatial-lens-badge`)).toContainText('In Progress');

    // Switch to Edge Filters tab & hide Inferred + Annotation edges non-destructively
    await lensPopover.locator('[data-lens-tab="edges"]').click();
    await expect(ownerPage.locator('.spatial-edge-line')).toHaveCount(3);
    await lensPopover.locator('input[data-edge-kind-toggle="showInferred"]').uncheck();
    await lensPopover.locator('input[data-edge-kind-toggle="showAnnotation"]').uncheck();
    await expect(ownerPage.locator('.spatial-edge-line')).toHaveCount(1);

    // Verify underlying graph/canvas edges were NOT deleted
    const totalPersistedEdges = await ownerPage.evaluate(
      () => (window as any).SemPKMCanvas.exportState().edges.length,
    );
    expect(totalPersistedEdges).toBe(3);
    await lensPopover.locator('.spatial-popover-close').click();

    // 6. Test Frame Layouts (Kanban & Timeline) + Subgraph Auto-Layout + Undo
    await ownerPage.evaluate(() => {
      const api = (window as any).SemPKMCanvas;
      api.applyFrameLayout('f-sprint', 'kanban', { groupByProperty: 'status' });
    });
    await expect(ownerPage.locator('.spatial-frame-kanban-cols')).toBeVisible();
    await expect(ownerPage.locator('.spatial-frame-policy-pill')).toContainText('KANBAN');

    const preAutoPos = await ownerPage.evaluate((aId) => {
      const inst = (window as any).SemPKMCanvas.getActiveInstance();
      const n = inst.state.nodes.find((x: any) => x.id === aId);
      return { x: n.x, y: n.y };
    }, iriA);

    await ownerPage.locator('[data-role="canvas-subgraph-layout-btn"]').click();
    await ownerPage.locator('.spatial-autolayout-popover [data-layout-algo="radial"]').click();

    // Single undo restores pre-layout coordinates
    await ownerPage.evaluate(() => (window as any).SemPKMCanvas.undo());
    const postUndoPos = await ownerPage.evaluate((aId) => {
      const inst = (window as any).SemPKMCanvas.getActiveInstance();
      const n = inst.state.nodes.find((x: any) => x.id === aId);
      return { x: n.x, y: n.y };
    }, iriA);
    expect(postUndoPos).toEqual(preAutoPos);

    // 7. Test Live Frame ghost-out Keep affordance
    await ownerPage.evaluate((bId) => {
      const inst = (window as any).SemPKMCanvas.getActiveInstance();
      const nB = inst.state.nodes.find((x: any) => x.id === bId);
      nB.ghostedInFrames = ['f-sprint'];
      inst.importState(inst.exportState());
    }, iriB);
    const ghostBar = ownerPage.locator(`.spatial-node[data-node-id="${iriB}"] .spatial-ghost-affordance`);
    await expect(ghostBar).toBeVisible();
    await ghostBar.locator('[data-action="keep-ghosted-card"]').click();
    await expect(ghostBar).toHaveCount(0);

    expect(pageErrors).toEqual([]);
  });
});
