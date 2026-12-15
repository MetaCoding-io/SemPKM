/**
 * Spatial Canvas v3.0-4 Incremental Formalization, Narrative Trails,
 * Snapshots, Linearize, Embeds & Deep Links E2E Tests
 * (Wave 17, GH #149 / Pillars D & E / NG-4)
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

test.describe('Spatial Canvas v3.0-4 Formalize & Narrate (NG-4)', () => {
  test('Structure Lens, Tentative Membership, Batch Promote, Extract Prop, Graph Diff & Discourse Pack', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const pageErrors: string[] = [];
    ownerPage.on('pageerror', (err: Error) => {
      pageErrors.push(err.message);
    });

    // 1. Create a Discourse Synthesis Canvas via preset API
    const presetRes = await ownerRequest.post(`${BASE_URL}/api/canvas/presets/discourse`, {
      data: {
        name: 'E2E Discourse Synthesis',
        focusQuestion: 'How should SemPKM balance visual drafts and RDF rigor?',
      },
    });
    expect(presetRes.ok()).toBeTruthy();
    const presetData = await presetRes.json();
    const canvasId = presetData.session_id;
    expect(canvasId).toBeTruthy();
    expect(presetData.document.focusQuestion).toContain('SemPKM');
    expect(presetData.document.frames.some((f: any) => f.title === 'Parking Lot')).toBeTruthy();

    await openCanvas(ownerPage);

    // Switch to the Discourse canvas cleanly via public API
    await ownerPage.evaluate(async (cid: string) => {
      const api = (window as any).SemPKMCanvas;
      const inst = api.getActiveInstance();
      await api.loadSession(cid);
      return inst.state.currentSessionId;
    }, canvasId);

    await ownerPage.waitForFunction(
      (cid: string) => (window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.currentSessionId === cid,
      canvasId,
      { timeout: 10000 },
    );

    // Verify pinned Focus Question + Parking Lot frame rendered
    await expect(ownerPage.locator('.spatial-frame-title', { hasText: 'Parking Lot' })).toBeVisible();
    await expect(ownerPage.locator('.spatial-node-title', { hasText: 'Focus Question' })).toBeVisible();

    // Seed an RDF Note for Tentative Border Assertion check
    const seedRes = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: 'urn:sempkm:model:basic-pkm:Note',
          properties: { 'http://purl.org/dc/terms/title': 'Border Tentative Note' },
        },
      },
    });
    expect(seedRes.ok()).toBeTruthy();
    const seedData = await seedRes.json();
    const borderIri = seedData.iri || seedData.results?.[0]?.iri;
    expect(borderIri).toBeTruthy();

    // 2. Add 3 vertically stacked draft cards + 1 border-overlapping RDF card + 1 push frame
    await ownerPage.evaluate((bIri: string) => {
      const api = (window as any).SemPKMCanvas;
      const doc = api.exportState();
      doc.frames.push({
        id: 'f_assert_done',
        title: 'Done Assertions',
        mode: 'push',
        x: 384,
        y: 240,
        width: 360,
        height: 240,
        assertConfig: { property: 'urn:sempkm:model:basic-pkm:status', value: 'done' },
      });
      doc.nodes.push(
        { id: 'draft_s1', storage: 'ephemeral', nodeType: 'sticky', title: 'Stack Card 1', body: 'First point 2026-12-31', x: 72, y: 504, width: 260, height: 140 },
        { id: 'draft_s2', storage: 'ephemeral', nodeType: 'sticky', title: 'Stack Card 2', body: 'Second point', x: 72, y: 672, width: 260, height: 140 },
        { id: 'draft_s3', storage: 'ephemeral', nodeType: 'sticky', title: 'Stack Card 3', body: 'Third point', x: 72, y: 840, width: 260, height: 140 },
        { id: bIri, uri: bIri, title: 'Border Tentative Note', typeIri: 'urn:sempkm:model:basic-pkm:Note', x: 240, y: 264, width: 260, height: 140 },
      );
      api.importState(doc);
    }, borderIri);

    // 3. Verify Tentative Membership dashed candidate without RDF commit
    const borderCard = ownerPage.locator(`.spatial-node[data-node-id="${borderIri}"]`);
    await expect(borderCard).toHaveClass(/is-tentative-candidate/);
    await expect(borderCard.locator('.spatial-tentative-confirm-btn')).toBeVisible();

    // Confirm tentative membership -> moves cleanly inside push frame, clears tentative badge & asserts property
    await borderCard.locator('.spatial-tentative-confirm-btn').click();
    await expect(borderCard).not.toHaveClass(/is-tentative-candidate/, { timeout: 10000 });
    await expect(borderCard).toContainText('done', { timeout: 10000 });

    // 4. Toggle Structure Lens -> dashed candidate overlay appears; accept atomically
    await Promise.all([
      ownerPage.waitForResponse((r: any) => r.url().includes('/structure-lens') && r.status() === 200),
      ownerPage.locator('[data-role="canvas-structure-lens-btn"]').click(),
    ]);
    const structCand = ownerPage.locator('.spatial-structure-candidate').first();
    await expect(structCand).toBeVisible({ timeout: 10000 });
    const candBefore = await ownerPage.locator('.spatial-structure-candidate').count();
    await structCand.locator('[data-struct-action="all"]').click();
    await expect(ownerPage.locator('.spatial-structure-candidate')).toHaveCount(candBefore - 1, { timeout: 10000 });
    await ownerPage.locator('[data-role="canvas-structure-lens-btn"]').click();
    await expect(ownerPage.locator('.spatial-structure-candidate')).toHaveCount(0, { timeout: 10000 });

    // 5. Extract Property Chip onto draft_s1 without promoting it
    const extracted = await ownerPage.evaluate(async () => {
      return await (window as any).SemPKMCanvas.extractPropertyToChip({
        nodeId: 'draft_s1',
        selectedText: '2026-12-31',
        propertyPath: 'http://purl.org/dc/terms/date',
        propertyLabel: 'Date',
        datatype: 'xsd:date',
      });
    });
    expect(extracted.value).toBe('2026-12-31');
    const draftS1El = ownerPage.locator('.spatial-node[data-node-id="draft_s1"]');
    await expect(draftS1El).toContainText('2026-12-31');

    // Seed two recurring Claim + 2 Evidence motifs for Pattern Detection & Stamp test
    await ownerPage.evaluate(() => {
      const api = (window as any).SemPKMCanvas;
      const doc = api.exportState();
      doc.nodes.push(
        { id: 'pat_c1', storage: 'ephemeral', nodeType: 'shape', shape: 'rounded', discourseRole: 'claim', title: 'Pattern Claim 1', x: 960, y: 120, width: 240, height: 120 },
        { id: 'pat_e1a', storage: 'ephemeral', nodeType: 'shape', shape: 'rectangle', discourseRole: 'evidence', title: 'Ev 1A', x: 840, y: 312, width: 200, height: 100 },
        { id: 'pat_e1b', storage: 'ephemeral', nodeType: 'shape', shape: 'rectangle', discourseRole: 'evidence', title: 'Ev 1B', x: 1080, y: 312, width: 200, height: 100 },
        { id: 'pat_c2', storage: 'ephemeral', nodeType: 'shape', shape: 'rounded', discourseRole: 'claim', title: 'Pattern Claim 2', x: 960, y: 528, width: 240, height: 120 },
        { id: 'pat_e2a', storage: 'ephemeral', nodeType: 'shape', shape: 'rectangle', discourseRole: 'evidence', title: 'Ev 2A', x: 840, y: 720, width: 200, height: 100 },
        { id: 'pat_e2b', storage: 'ephemeral', nodeType: 'shape', shape: 'rectangle', discourseRole: 'evidence', title: 'Ev 2B', x: 1080, y: 720, width: 200, height: 100 },
      );
      doc.edges.push(
        { id: 'pe_1a', source: 'pat_e1a', target: 'pat_c1', edgeKind: 'annotation', label: 'supports' },
        { id: 'pe_1b', source: 'pat_e1b', target: 'pat_c1', edgeKind: 'annotation', label: 'supports' },
        { id: 'pe_2a', source: 'pat_e2a', target: 'pat_c2', edgeKind: 'annotation', label: 'supports' },
        { id: 'pe_2b', source: 'pat_e2b', target: 'pat_c2', edgeKind: 'annotation', label: 'supports' },
      );
      api.importState(doc);
    });

    // 6. Open Formalize panel -> Assert-vs-Graph Diff shows unpromoted items & Batch Promote commits cleanly
    await ownerPage.locator('[data-role="canvas-formalize-menu"]').click();
    const formalizePop = ownerPage.locator('.spatial-formalize-panel');
    await expect(formalizePop).toBeVisible();
    await expect(formalizePop.locator('.spatial-formalize-check-row').first()).toBeVisible({ timeout: 10000 });

    // Batch promote draft_s2 and draft_s3 via API / client helper
    const batchRes = await ownerPage.evaluate(async () => {
      return await (window as any).SemPKMCanvas.batchPromote({
        nodeIds: ['draft_s2', 'draft_s3'],
        typeIri: 'urn:sempkm:model:basic-pkm:Note',
        defaultProperties: { 'urn:sempkm:model:basic-pkm:status': 'active' },
      });
    });
    expect(batchRes?.promoted?.length).toBe(2);

    // 7. Discourse tab -> Stamp Recurring Pattern
    await formalizePop.locator('[data-f-tab="discourse"]').click();
    const nodesBeforeStamp = await ownerPage.evaluate(
      () => (window as any).SemPKMCanvas.getActiveInstance().state.nodes.length,
    );
    const stampBtn = formalizePop.locator('[data-stamp-pattern-idx]').first();
    await expect(stampBtn).toBeVisible();
    await stampBtn.click();
    const nodesAfterStamp = await ownerPage.evaluate(
      () => (window as any).SemPKMCanvas.getActiveInstance().state.nodes.length,
    );
    expect(nodesAfterStamp).toBeGreaterThan(nodesBeforeStamp);

    expect(pageErrors).toEqual([]);
  });

  test('Named RDF Trails, Presentation Player, Linearize, Outline-to-Tree, Snapshots, Embed & Deep Links', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const pageErrors: string[] = [];
    ownerPage.on('pageerror', (err: Error) => {
      pageErrors.push(err.message);
    });

    await openCanvas(ownerPage);

    // Create a dedicated canvas session for Pillar E checks
    const createSess = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: { name: 'E2E Pillar E Trails & Snapshots' },
    });
    expect(createSess.ok()).toBeTruthy();
    const sessData = await createSess.json();
    const canvasId = sessData.session_id;
    expect(canvasId).toBeTruthy();

    await ownerPage.evaluate(async (cid: string) => {
      await (window as any).SemPKMCanvas.loadSession(cid);
    }, canvasId);
    await ownerPage.waitForFunction(
      (cid: string) => (window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.currentSessionId === cid,
      canvasId,
      { timeout: 10000 },
    );

    // 1. Outline-to-Tree import via Formalize panel
    await ownerPage.locator('[data-role="canvas-formalize-menu"]').click();
    const pop = ownerPage.locator('.spatial-formalize-panel');
    await pop.locator('[data-f-tab="linearize"]').click();
    await pop.locator('[data-role="outline-input"]').fill('- Architecture Thesis\n  - Pillar D Formalize\n  - Pillar E Narrate');
    await pop.locator('[data-f-op="runOutline"]').click();

    await ownerPage.waitForFunction(
      () => (window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.nodes?.length >= 3,
      undefined,
      { timeout: 10000 },
    );

    const nodeIds: string[] = await ownerPage.evaluate(() =>
      (window as any).SemPKMCanvas.getActiveInstance().state.nodes.map((n: any) => n.id),
    );
    expect(nodeIds.length).toBeGreaterThanOrEqual(3);

    // 2. Capture Snapshot "Baseline v1" via Snapshots panel
    await ownerPage.locator('[data-role="canvas-snapshots-btn"]').click();
    const snapPop = ownerPage.locator('.spatial-formalize-panel');
    await snapPop.locator('input[name="snapName"]').fill('Baseline v1');
    await snapPop.locator('[data-snap-create-form] button[type="submit"]').click();
    await expect(snapPop.locator('[data-snap-restore]').first()).toBeVisible({ timeout: 10000 });
    await snapPop.locator('.spatial-popover-close').click();

    // Mutate canvas by adding a new card and verify Since-Last-Visit Diff highlights it
    await ownerPage.evaluate(async (cid: string) => {
      const api = (window as any).SemPKMCanvas;
      const inst = api.getActiveInstance();
      await inst.save();
      await fetch(`/api/canvas/${encodeURIComponent(cid)}/visit`, { method: 'POST' });
      const doc = api.exportState();
      doc.nodes.push({
        id: 'added_since_visit',
        storage: 'ephemeral',
        nodeType: 'sticky',
        title: 'Newly Added Idea',
        x: 720,
        y: 360,
        width: 260,
        height: 140,
      });
      api.importState(doc);
      await inst.save();
    }, canvasId);

    const diffRes = await ownerPage.evaluate(async () => {
      return await (window as any).SemPKMCanvas.toggleSinceLastVisit(true);
    });
    expect(diffRes.addedNodeIds).toContain('added_since_visit');
    await expect(ownerPage.locator('.spatial-node[data-node-id="added_since_visit"]')).toHaveClass(/is-diff-added/);

    // Restore Snapshot "Baseline v1" -> added_since_visit vanishes; single Undo brings it back
    await ownerPage.locator('[data-role="canvas-snapshots-btn"]').click();
    const snapPop2 = ownerPage.locator('.spatial-formalize-panel');
    await snapPop2.locator('[data-snap-restore]').first().click();
    await expect(ownerPage.locator('.spatial-node[data-node-id="added_since_visit"]')).toHaveCount(0, { timeout: 10000 });

    await ownerPage.evaluate(() => (window as any).SemPKMCanvas.undo());
    await expect(ownerPage.locator('.spatial-node[data-node-id="added_since_visit"]')).toHaveCount(1, { timeout: 10000 });

    // 3. Create Named RDF Trails with branching & test Presentation Player + per-card badges
    const trailSideRes = await ownerRequest.post(`${BASE_URL}/api/canvas/${canvasId}/trails`, {
      data: {
        id: 'trail_side',
        title: 'Branch Deep Dive',
        stops: [
          { id: 'bs1', targetNodeOrFrameId: nodeIds[2], targetType: 'node', viewport: { x: 0, y: 0, zoom: 1 }, narration: 'Deep dive detail stop' },
        ],
      },
    });
    expect(trailSideRes.ok()).toBeTruthy();

    const trailMainRes = await ownerRequest.post(`${BASE_URL}/api/canvas/${canvasId}/trails`, {
      data: {
        id: 'trail_main',
        title: 'Executive Walkthrough',
        stops: [
          { id: 'ms1', targetNodeOrFrameId: nodeIds[0], targetType: 'node', viewport: { x: 0, y: 0, zoom: 1 }, narration: 'Stop 1: Core Thesis', branchToTrailId: 'trail_side' },
          { id: 'ms2', targetNodeOrFrameId: nodeIds[1], targetType: 'node', viewport: { x: 0, y: 0, zoom: 1 }, narration: 'Stop 2: Formalization' },
        ],
      },
    });
    expect(trailMainRes.ok()).toBeTruthy();

    // Verify RDF trail triples were synced to urn:sempkm:current
    const sparqlCheck = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        query: 'SELECT ?t WHERE { ?t a <urn:sempkm:vocab:Trail> }',
      },
    });
    expect(sparqlCheck.ok()).toBeTruthy();
    const sparqlBody = await sparqlCheck.json();
    expect(JSON.stringify(sparqlBody)).toContain('trail_main');

    // Reload session so trails & per-card badges appear cleanly
    await ownerPage.evaluate(async (cid: string) => {
      await (window as any).SemPKMCanvas.loadSession(cid);
    }, canvasId);

    const firstBadge = ownerPage.locator(`.spatial-node[data-node-id="${nodeIds[0]}"] .spatial-card-trail-badge`);
    await expect(firstBadge).toContainText('Executive Walkthrough #1');

    // Play Trail via badge click -> Player appears -> ArrowRight advances -> Branch jumps -> Esc closes
    await firstBadge.click();
    const player = ownerPage.locator('.spatial-trail-player');
    await expect(player).toBeVisible();
    await expect(player).toContainText('Stop 1: Core Thesis');
    await ownerPage.keyboard.press('ArrowRight');
    await expect(player).toContainText('Stop 2: Formalization');
    await ownerPage.keyboard.press('ArrowLeft');
    await expect(player).toContainText('Stop 1: Core Thesis');
    await player.locator('.spatial-trail-branch-btn').click();
    await expect(player).toContainText('Deep dive detail stop');
    await ownerPage.keyboard.press('Escape');
    await expect(player).toHaveCount(0);

    // 4. Linearize Trail to Markdown + Save as Draft Note
    const linRes = await ownerRequest.post(`${BASE_URL}/api/canvas/${canvasId}/linearize`, {
      data: { sourceType: 'trail', trailId: 'trail_main', saveAsDraftNote: true },
    });
    expect(linRes.ok()).toBeTruthy();
    const linData = await linRes.json();
    expect(linData.markdown).toContain('Executive Walkthrough');
    expect(linData.markdown).toContain('Stop 1: Core Thesis');
    expect(linData.savedNoteIri).toBeTruthy();

    // 5. Strict CSP Canvas Embed endpoint renders cleanly
    await ownerPage.goto(`${BASE_URL}/api/canvas/${canvasId}/embed?node=${encodeURIComponent(nodeIds[0])}`);
    await expect(ownerPage.locator('[data-testid="canvas-embed-shell"]')).toBeVisible({ timeout: 15000 });
    await expect(ownerPage.locator('[data-testid="canvas-embed-shell"]')).toHaveAttribute('data-embed-mode', 'readonly');
    await expect(ownerPage.locator(`#spatial-canvas-root-embed-${canvasId}`)).toHaveAttribute('data-focus-node', nodeIds[0]);
    await expect(ownerPage.locator(`.spatial-node[data-node-id="${nodeIds[0]}"]`)).toHaveClass(/is-deep-link-focus/, {
      timeout: 15000,
    });

    // 6. Deep Link URL (?canvas=<id>&node=<nodeId>) focuses and highlights target card on open
    await ownerPage.goto(`${BASE_URL}/browser/?canvas=${encodeURIComponent(canvasId)}&node=${encodeURIComponent(nodeIds[1])}`);
    await waitForWorkspace(ownerPage);
    await ownerPage.waitForSelector(`.spatial-canvas-root[data-session-id="${canvasId}"]`, { timeout: 15000 });
    await expect(ownerPage.locator(`.spatial-node[data-node-id="${nodeIds[1]}"]`)).toHaveClass(/is-deep-link-focus/, {
      timeout: 15000,
    });

    expect(pageErrors).toEqual([]);
  });
});
