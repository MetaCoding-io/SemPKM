/**
 * Spatial Canvas v2 Semantic Features E2E Tests (Stages 2-4)
 *
 * Covers:
 * - Semantic Zoom (Macro / Meso / Micro toolbar buttons updating data-lod) + Minimap + Fit
 * - Smart Frame creation (Frame toolbar button) + mode switching (group, pull [SPARQL Pull],
 *   push [Drop-to-Assert]) + read-only SPARQL guard (POST /api/canvas/smart-frame/query rejects
 *   DELETE / INSERT)
 * - Ephemeral Draft creation (Draft) + Yellow Quick Sticky (Sticky) + Mind-Map branching
 *   (Tab child, Enter sibling, Tidy auto-layout) + slash palette (/)
 * - One-click Promote (draft -> RDF via atomic @slot:prom_1 command) & 2-mode Demote popover
 * - Faceted (+) Expand API + UI (proper type color immediately, zero duplicate ghost nodes
 *   when neighbor is already on canvas)
 * - Magnetic port drag-to-connect (SHACL Predicate Picker) & drag-to-empty-canvas
 *   "Connect & Create Node" dialog
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED, TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace } from '../../helpers/wait-for';

/** Open the Spatial Canvas tab and wait until the canvas instance is mounted. */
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
  // Reset viewport pan/zoom so saved user sessions cannot push test nodes off-screen
  await page.evaluate(() => {
    (window as any).SemPKMCanvas?.importState?.({
      nodes: [],
      edges: [],
      viewport: { x: 0, y: 0, zoom: 1 },
    });
  });
}

/** Perform a pointer drag between two screen coordinates. */
async function dragPointer(
  page: any,
  from: { x: number; y: number },
  to: { x: number; y: number },
) {
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move((from.x + to.x) / 2, (from.y + to.y) / 2, { steps: 6 });
  await page.mouse.move(to.x, to.y, { steps: 6 });
  await page.mouse.up();
}

test.describe('Spatial Canvas v2: Semantic Zoom, Smart Frames, Mind-Map, Promote & Connect', () => {
  test('Semantic Zoom (Macro/Meso/Micro data-lod), Minimap visibility & toggle, and Fit', async ({
    ownerPage,
  }) => {
    await openCanvas(ownerPage);

    await ownerPage.evaluate((data) => {
      const canvas = (window as any).SemPKMCanvas;
      canvas.importState({
        nodes: [
          { id: data.n1, title: 'Architecture', uri: data.n1, x: 120, y: 120 },
          { id: data.n2, title: 'Event Sourcing', uri: data.n2, x: 528, y: 240 },
        ],
        edges: [],
      });
    }, { n1: SEED.notes.architecture.iri, n2: SEED.concepts.eventSourcing.iri });

    await ownerPage.waitForSelector('.spatial-node', { timeout: 5000 });

    const rootEl = ownerPage.locator('#spatial-canvas-root');
    const macroBtn = ownerPage.locator('.canvas-lod-pill button[data-lod-tier="macro"]');
    const mesoBtn = ownerPage.locator('.canvas-lod-pill button[data-lod-tier="meso"]');
    const microBtn = ownerPage.locator('.canvas-lod-pill button[data-lod-tier="micro"]');

    // Macro tier -> data-lod="macro" (42%)
    await macroBtn.click();
    await expect(rootEl).toHaveAttribute('data-lod', 'macro');
    await expect(macroBtn).toHaveClass(/is-active/);

    // Meso tier -> data-lod="meso" (75%)
    await mesoBtn.click();
    await expect(rootEl).toHaveAttribute('data-lod', 'meso');
    await expect(mesoBtn).toHaveClass(/is-active/);

    // Micro tier -> data-lod="micro" (105%)
    await microBtn.click();
    await expect(rootEl).toHaveAttribute('data-lod', 'micro');
    await expect(microBtn).toHaveClass(/is-active/);

    // Minimap renders SVG with node rects & viewport rect
    const minimap = ownerPage.locator('[data-role="canvas-minimap"]');
    await expect(minimap).toBeVisible();
    await expect(minimap.locator('svg.spatial-minimap-svg')).toBeVisible();
    expect(await minimap.locator('.spatial-minimap-node').count()).toBeGreaterThanOrEqual(2);
    await expect(minimap.locator('.spatial-minimap-viewport')).toHaveCount(1);

    // Toggle minimap off then back on
    const minimapToggle = ownerPage.locator('[data-role="canvas-minimap-toggle"]');
    await minimapToggle.click();
    await expect(minimap).toBeHidden();
    await expect(minimapToggle).toHaveAttribute('aria-pressed', 'false');

    await minimapToggle.click();
    await expect(minimap).toBeVisible();
    await expect(minimapToggle).toHaveAttribute('aria-pressed', 'true');

    // Fit button frames all cards cleanly
    const fitBtn = ownerPage.locator('button[title="Zoom to fit all cards"]');
    await macroBtn.click();
    const zoomBeforeFit = await ownerPage.locator('[data-role="canvas-zoom"]').textContent();
    await fitBtn.click();
    const zoomAfterFit = await ownerPage.locator('[data-role="canvas-zoom"]').textContent();
    expect(zoomBeforeFit).toBe('42%');
    expect(zoomAfterFit).not.toBe('42%');
  });

  test('Smart Frame creation, mode switching (group/pull/push), and read-only SPARQL guard', async ({
    ownerPage,
    ownerRequest,
  }) => {
    // ========== API: Read-only SPARQL Guard ==========
    const deleteResp = await ownerRequest.post(`${BASE_URL}/api/canvas/smart-frame/query`, {
      data: { sparql: 'DELETE WHERE { ?s ?p ?o }' },
    });
    expect(deleteResp.status()).toBe(400);

    const insertResp = await ownerRequest.post(`${BASE_URL}/api/canvas/smart-frame/query`, {
      data: { sparql: 'INSERT DATA { <urn:test:a> <urn:test:b> <urn:test:c> }' },
    });
    expect(insertResp.status()).toBe(400);

    // Valid read-only SELECT succeeds and returns enriched Note nodes
    const selectResp = await ownerRequest.post(`${BASE_URL}/api/canvas/smart-frame/query`, {
      data: {
        sparql: `SELECT ?s WHERE { ?s a <${TYPES.Note}> } LIMIT 5`,
      },
    });
    expect(selectResp.ok()).toBeTruthy();
    const selectData = await selectResp.json();
    expect(Array.isArray(selectData.nodes)).toBe(true);
    expect(selectData.nodes.length).toBeGreaterThan(0);

    // ========== UI: Smart Frame Popover Mode Switching & Creation ==========
    await openCanvas(ownerPage);

    await ownerPage.evaluate(() => {
      (window as any).SemPKMCanvas.importState({ nodes: [], edges: [], frames: [] });
    });

    const addFrameBtn = ownerPage.locator('[data-role="canvas-add-frame"]');
    await addFrameBtn.click();

    const popover = ownerPage.locator('.spatial-frame-popover');
    await expect(popover).toBeVisible({ timeout: 5000 });

    const groupTab = popover.locator('.spatial-popover-tab[data-mode="group"]');
    const pullTab = popover.locator('.spatial-popover-tab[data-mode="pull"]');
    const pushTab = popover.locator('.spatial-popover-tab[data-mode="push"]');
    const semanticSection = popover.locator('[data-section="semantic"]');
    const sparqlSection = popover.locator('[data-section="sparql"]');

    // Default mode is Group (semantic & sparql sections hidden)
    await expect(groupTab).toHaveClass(/is-active/);
    await expect(semanticSection).toBeHidden();
    await expect(sparqlSection).toBeHidden();

    // Switch to SPARQL Pull -> both semantic and custom SPARQL sections visible
    await pullTab.click();
    await expect(pullTab).toHaveClass(/is-active/);
    await expect(semanticSection).toBeVisible();
    await expect(sparqlSection).toBeVisible();

    // Switch to Drop-to-Assert (push) -> semantic visible, custom SPARQL hidden
    await pushTab.click();
    await expect(pushTab).toHaveClass(/is-active/);
    await expect(semanticSection).toBeVisible();
    await expect(sparqlSection).toBeHidden();

    // Create a Group frame first
    await groupTab.click();
    await popover.locator('input[name="title"]').fill('Design Group');
    await popover.locator('button[type="submit"]').click();
    await expect(popover).toHaveCount(0);

    await expect(ownerPage.locator('.spatial-frame.spatial-frame--group')).toHaveCount(1);
    await expect(ownerPage.locator('.spatial-frame--group .spatial-frame-badge')).toHaveText('GROUP');

    // Create a SPARQL Pull frame pulling Notes
    await addFrameBtn.click();
    await expect(popover).toBeVisible({ timeout: 5000 });
    await popover.locator('.spatial-popover-tab[data-mode="pull"]').click();
    await popover.locator('input[name="title"]').fill('Pulled Notes');
    await popover.locator('textarea[name="sparql"]').fill(`SELECT ?s WHERE { ?s a <${TYPES.Note}> } LIMIT 3`);
    await popover.locator('button[type="submit"]').click();

    await expect(ownerPage.locator('.spatial-frame.spatial-frame--pull')).toHaveCount(1);
    await expect(ownerPage.locator('.spatial-frame--pull .spatial-frame-badge')).toHaveText('SPARQL PULL');

    // Wait for SPARQL Pull to populate Note cards on the canvas
    await ownerPage.waitForFunction(
      () => (window as any).SemPKMCanvas.exportState().nodes.length > 0,
      undefined,
      { timeout: 10000 },
    );

    // Create a Drop-to-Assert (push) frame
    await addFrameBtn.click();
    await expect(popover).toBeVisible({ timeout: 5000 });
    await popover.locator('.spatial-popover-tab[data-mode="push"]').click();
    await popover.locator('input[name="title"]').fill('Assert Zone');
    await popover.locator('button[type="submit"]').click();

    await expect(ownerPage.locator('.spatial-frame.spatial-frame--push')).toHaveCount(1);
    await expect(ownerPage.locator('.spatial-frame--push .spatial-frame-badge')).toHaveText('DROP-TO-ASSERT');
  });

  test('Ephemeral Draft, Yellow Sticky, Mind-Map branching (Tab/Enter/Tidy), and Slash Palette (/)', async ({
    ownerPage,
  }) => {
    await openCanvas(ownerPage);

    // Start with a fixed RDF card to verify Tidy NEVER moves RDF objects
    await ownerPage.evaluate((iri) => {
      (window as any).SemPKMCanvas.importState({
        nodes: [{ id: iri, title: 'Fixed RDF Card', uri: iri, x: 48, y: 48 }],
        edges: [],
        viewport: { x: 0, y: 0, zoom: 1 },
      });
    }, SEED.notes.architecture.iri);

    // 1. Create Ephemeral Draft via toolbar button
    await ownerPage.click('[data-role="canvas-add-draft"]');
    await ownerPage.waitForSelector('.spatial-node.spatial-node-ephemeral', { timeout: 5000 });

    // Exit auto-opened inline edit via Escape so canvas hotkeys are active
    await ownerPage.keyboard.press('Escape');

    const rootDraftId = await ownerPage.evaluate(() => {
      const nodes = (window as any).SemPKMCanvas.exportState().nodes;
      return nodes.find((n: any) => n.storage === 'ephemeral' && n.nodeType === 'mindmap')?.id || null;
    });
    expect(rootDraftId).toBeTruthy();

    // 2. Press Tab on selected ephemeral draft -> spawns child mind-map branch
    await ownerPage.click(`.spatial-node[data-node-id="${rootDraftId}"]`, { position: { x: 5, y: 5 } });
    await ownerPage.keyboard.press('Tab');

    // Exit auto-opened inline edit on the new child
    await ownerPage.keyboard.press('Escape');

    const afterChild = await ownerPage.evaluate((parentId) => {
      const state = (window as any).SemPKMCanvas.exportState();
      const child = state.nodes.find((n: any) => n.parentId === parentId);
      const branchEdge = state.edges.find(
        (e: any) => e.source === parentId && e.target === child?.id && e.edgeKind === 'mindmap-branch',
      );
      return { childId: child?.id || null, hasBranchEdge: !!branchEdge };
    }, rootDraftId);
    expect(afterChild.childId).toBeTruthy();
    expect(afterChild.hasBranchEdge).toBe(true);

    // 3. Press Enter on the child -> spawns sibling sharing parentId
    await ownerPage.click(`.spatial-node[data-node-id="${afterChild.childId}"]`, { position: { x: 5, y: 5 } });
    await ownerPage.keyboard.press('Enter');
    await ownerPage.keyboard.press('Escape');

    const siblingCount = await ownerPage.evaluate((parentId) => {
      const state = (window as any).SemPKMCanvas.exportState();
      return state.nodes.filter((n: any) => n.parentId === parentId).length;
    }, rootDraftId);
    expect(siblingCount).toBe(2);

    // 4. Click Tidy -> snaps mind-map tree onto 24px grid without moving RDF card
    await ownerPage.click('[data-role="canvas-auto-tidy"]');
    const afterTidy = await ownerPage.evaluate((rdfIri) => {
      const state = (window as any).SemPKMCanvas.exportState();
      const rdfNode = state.nodes.find((n: any) => n.id === rdfIri);
      const drafts = state.nodes.filter((n: any) => n.storage === 'ephemeral' && n.nodeType === 'mindmap');
      return {
        rdfX: rdfNode?.x,
        rdfY: rdfNode?.y,
        allSnapped: drafts.every((d: any) => d.x % 24 === 0 && d.y % 24 === 0),
        draftCount: drafts.length,
      };
    }, SEED.notes.architecture.iri);
    expect(afterTidy.rdfX).toBe(48);
    expect(afterTidy.rdfY).toBe(48);
    expect(afterTidy.allSnapped).toBe(true);
    expect(afterTidy.draftCount).toBe(3);

    // 5. Create Yellow Quick Sticky via toolbar button
    await ownerPage.click('[data-role="canvas-add-sticky"]');
    await ownerPage.keyboard.press('Escape');
    const stickyInfo = await ownerPage.evaluate(() => {
      const sticky = (window as any).SemPKMCanvas.exportState().nodes.find(
        (n: any) => n.storage === 'ephemeral' && n.nodeType === 'sticky',
      );
      return {
        exists: !!sticky,
        color: sticky?.color,
        hasStickyDom: !!document.querySelector('.spatial-node.spatial-node-sticky'),
      };
    });
    expect(stickyInfo.exists).toBe(true);
    expect(stickyInfo.color).toBe('amber');
    expect(stickyInfo.hasStickyDom).toBe(true);

    // 6. Press '/' on canvas viewport -> Slash Palette opens, execute /sticky command
    const vpBox = await ownerPage.locator('.spatial-canvas-viewport').boundingBox();
    expect(vpBox).not.toBeNull();
    await ownerPage.mouse.click(vpBox!.x + 30, vpBox!.y + vpBox!.height - 30);
    await ownerPage.keyboard.press('/');

    const slashPalette = ownerPage.locator('.spatial-slash-palette');
    await expect(slashPalette).toBeVisible({ timeout: 5000 });
    expect(await slashPalette.locator('.spatial-popover-item').count()).toBeGreaterThanOrEqual(5);

    const slashInput = slashPalette.locator('.spatial-popover-search');
    await slashInput.fill('sticky');
    await slashInput.press('Enter');
    await expect(slashPalette).toHaveCount(0);

    // Exit auto-edit on the newly created sticky
    await ownerPage.keyboard.press('Escape');
    const stickyCount = await ownerPage.evaluate(
      () => (window as any).SemPKMCanvas.exportState().nodes.filter((n: any) => n.nodeType === 'sticky').length,
    );
    expect(stickyCount).toBe(2);
  });

  test('One-click Promote (draft -> RDF via @slot) and 2-mode Demote popover', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const draftTitle = `Promoted Canvas Draft ${ts}`;
    let promoteEventIri: string | null = null;

    await openCanvas(ownerPage);

    await ownerPage.evaluate((title) => {
      (window as any).SemPKMCanvas.importState({
        nodes: [
          {
            id: 'eph_promote_me',
            storage: 'ephemeral',
            nodeType: 'mindmap',
            title,
            uri: '',
            x: 144,
            y: 144,
            markdown: 'Draft insight ready for promotion to RDF store.',
          },
        ],
        edges: [],
      });
    }, draftTitle);

    const draftSel = '.spatial-node[data-node-id="eph_promote_me"]';
    await ownerPage.waitForSelector(draftSel, { timeout: 5000 });

    // Click ↑ Promote button on card front face
    await ownerPage.click(`${draftSel} .spatial-node-promote`);
    const promotePopover = ownerPage.locator('.spatial-promote-popover');
    await expect(promotePopover).toBeVisible({ timeout: 5000 });

    // Wait for /api/canvas/suggest-promotion to hydrate fields
    await expect(promotePopover.locator('.spatial-promote-fields')).toBeVisible({ timeout: 10000 });
    await promotePopover.locator('select[name="typeIri"]').selectOption(TYPES.Note);

    // Submit atomic @slot:prom_1 command batch
    const [cmdResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/api/commands') && r.request().method() === 'POST',
        { timeout: 10000 },
      ),
      promotePopover.locator('button[type="submit"]').click(),
    ]);
    expect(cmdResp.ok()).toBeTruthy();
    const cmdJson = await cmdResp.json();
    promoteEventIri = cmdJson.event_iri || cmdJson.results?.[0]?.event_iri || null;

    try {
      // Wait for card to morph in-place from eph_promote_me to minted RDF IRI
      await ownerPage.waitForFunction(() => {
        const nodes = (window as any).SemPKMCanvas.exportState().nodes;
        const id = String(nodes[0]?.id || '');
        return nodes.length === 1 && !nodes[0].storage && /^(urn:|https?:\/\/)/.test(id);
      }, undefined, { timeout: 10000 });

      const promotedNode = await ownerPage.evaluate(
        () => (window as any).SemPKMCanvas.exportState().nodes[0],
      );
      expect(promotedNode.id).toMatch(/^(urn:|https?:\/\/)/);
      expect(promotedNode.uri).toBe(promotedNode.id);
      expect(promotedNode.title).toBe(draftTitle);
      expect(promotedNode.storage).toBeUndefined();

      // Verify promoted object exists in triplestore
      const askResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: { query: `ASK FROM <urn:sempkm:current> { <${promotedNode.id}> a <${TYPES.Note}> }` },
      });
      expect(askResp.ok()).toBeTruthy();
      expect((await askResp.json()).boolean).toBe(true);

      // Flip the promoted RDF card to expose ↓ Demote to Draft on the back face
      const promotedSel = `.spatial-node[data-node-id="${promotedNode.id}"]`;
      await ownerPage.click(`${promotedSel} .spatial-node-flip`);
      await expect(ownerPage.locator(`${promotedSel} .spatial-node-demote`)).toBeVisible({
        timeout: 5000,
      });

      // Open 2-mode Demote popover
      await ownerPage.click(`${promotedSel} .spatial-node-demote`);
      const demotePopover = ownerPage.locator('.spatial-demote-popover');
      await expect(demotePopover).toBeVisible({ timeout: 5000 });

      // Both modes must be present: Safe Detach and Detach & Archive with inbound links badge
      const detachBtn = demotePopover.locator('[data-mode="detach"]');
      const archiveBtn = demotePopover.locator('[data-mode="archive"]');
      await expect(detachBtn).toBeVisible();
      await expect(archiveBtn).toBeVisible();
      await expect(demotePopover.locator('.spatial-demote-inbound-badge')).toContainText(/inbound link/i, {
        timeout: 8000,
      });

      // Click Mode 1 (Safe Detach) -> converts back to local draft while keeping RDF object intact
      await detachBtn.click();
      await expect(demotePopover).toHaveCount(0);

      const demotedNode = await ownerPage.evaluate(
        () => (window as any).SemPKMCanvas.exportState().nodes[0],
      );
      expect(demotedNode.storage).toBe('ephemeral');
      expect(demotedNode.detachedFromUri).toBe(promotedNode.id);
      expect(demotedNode.title).toBe(draftTitle);

      // RDF object stays intact in the store after safe detach
      const stillInStore = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: { query: `ASK FROM <urn:sempkm:current> { <${promotedNode.id}> a <${TYPES.Note}> }` },
      });
      expect((await stillInStore.json()).boolean).toBe(true);
    } finally {
      if (promoteEventIri) {
        await ownerRequest
          .post(`${BASE_URL}/browser/events/${encodeURIComponent(promoteEventIri)}/undo`)
          .catch(() => {});
      }
    }
  });

  test('Faceted (+) Expand API & UI (immediate type colors, zero duplicate nodes) and Connect & Create Node', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const cleanupEventIris: string[] = [];

    // ========== PART 1: Faceted Expand API ==========
    const facetsResp = await ownerRequest.get(
      `${BASE_URL}/api/canvas/expand-facets?iri=${encodeURIComponent(SEED.notes.architecture.iri)}`,
    );
    expect(facetsResp.ok()).toBeTruthy();
    const facetsData = await facetsResp.json();
    expect(facetsData.iri).toBe(SEED.notes.architecture.iri);
    expect(facetsData.total).toBeGreaterThan(0);
    expect(Array.isArray(facetsData.facets)).toBe(true);
    expect(facetsData.facets.length).toBeGreaterThan(0);
    // Neighbor items carry typeColor metadata immediately
    const allItems = facetsData.facets.flatMap((f: any) => f.items || []);
    expect(allItems.some((it: any) => !!it.typeColor)).toBe(true);

    // ========== PART 2: Faceted Expand UI (No Duplicate Ghost Nodes + Immediate Type Color) ==========
    await openCanvas(ownerPage);

    // Pre-place Architecture AND one of its existing neighbors (Event Sourcing)
    await ownerPage.evaluate((data) => {
      (window as any).SemPKMCanvas.importState({
        nodes: [
          { id: data.arch, title: 'Architecture', uri: data.arch, x: 120, y: 144 },
          { id: data.es, title: 'Event Sourcing', uri: data.es, x: 120, y: 384 },
        ],
        edges: [],
        viewport: { x: 0, y: 0, zoom: 1 },
      });
    }, { arch: SEED.notes.architecture.iri, es: SEED.concepts.eventSourcing.iri });

    const archSel = `.spatial-node[data-node-id="${SEED.notes.architecture.iri}"]`;
    await ownerPage.waitForSelector(archSel, { timeout: 5000 });

    // Click Faceted Expand button on Architecture card
    await ownerPage.click(`${archSel} .spatial-node-expand-facets`);
    const facetsPopover = ownerPage.locator('.spatial-facets-popover');
    await expect(facetsPopover).toBeVisible({ timeout: 5000 });

    const expandAllBtn = facetsPopover.locator('.spatial-facet-expand-all');
    await expect(expandAllBtn).toBeVisible({ timeout: 8000 });
    await expandAllBtn.click();
    await expect(facetsPopover).toHaveCount(0);

    // Wait for SemPKM Development project neighbor to be added
    const projSel = `.spatial-node[data-node-id="${SEED.projects.sempkm.iri}"]`;
    await ownerPage.waitForSelector(projSel, { timeout: 8000 });

    const expandResult = await ownerPage.evaluate(
      ({ esIri, projIri }) => {
        const state = (window as any).SemPKMCanvas.exportState();
        const esNodes = state.nodes.filter((n: any) => n.id === esIri);
        const esDomCount = document.querySelectorAll(`.spatial-node[data-node-id="${esIri}"]`).length;
        const projEl = document.querySelector(`.spatial-node[data-node-id="${projIri}"]`) as HTMLElement | null;
        const projNode = state.nodes.find((n: any) => n.id === projIri);
        return {
          esStateCount: esNodes.length,
          esDomCount,
          projHasAccent: !!projEl?.classList.contains('has-type-accent'),
          projColorVar: projEl?.style.getPropertyValue('--node-type-color') || '',
          projTypeColor: projNode?.typeColor || '',
        };
      },
      { esIri: SEED.concepts.eventSourcing.iri, projIri: SEED.projects.sempkm.iri },
    );
    // Zero duplicates for the neighbor already on canvas
    expect(expandResult.esStateCount).toBe(1);
    expect(expandResult.esDomCount).toBe(1);
    // Newly expanded neighbor immediately receives type color accent
    expect(expandResult.projHasAccent).toBe(true);
    expect(expandResult.projColorVar || expandResult.projTypeColor).toBeTruthy();

    // ========== PART 3: Magnetic Port Drag-to-Connect (SHACL Predicate Picker) & Drag-to-Empty ("Connect & Create Node") ==========
    // Create two isolated Notes so new edges + created nodes can be cleanly undone
    const srcResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: TYPES.Note,
          properties: { 'http://purl.org/dc/terms/title': `Connect Source ${ts}` },
        },
      },
    });
    expect(srcResp.ok()).toBeTruthy();
    const srcJson = await srcResp.json();
    const srcIri = srcJson.results[0].iri as string;
    if (srcJson.event_iri) cleanupEventIris.push(srcJson.event_iri);

    const peerResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: TYPES.Concept,
          properties: { 'http://purl.org/dc/terms/title': `Connect Peer Concept ${ts}` },
        },
      },
    });
    expect(peerResp.ok()).toBeTruthy();
    const peerJson = await peerResp.json();
    const peerIri = peerJson.results[0].iri as string;
    if (peerJson.event_iri) cleanupEventIris.push(peerJson.event_iri);

    try {
      await ownerPage.evaluate(
        ({ sIri, sTitle, pIri, pTitle }) => {
          (window as any).SemPKMCanvas.importState({
            nodes: [
              { id: sIri, title: sTitle, uri: sIri, x: 120, y: 120 },
              { id: pIri, title: pTitle, uri: pIri, x: 528, y: 120 },
            ],
            edges: [],
            viewport: { x: 0, y: 0, zoom: 1 },
          });
        },
        {
          sIri: srcIri,
          sTitle: `Connect Source ${ts}`,
          pIri: peerIri,
          pTitle: `Connect Peer Concept ${ts}`,
        },
      );

      const srcSel = `.spatial-node[data-node-id="${srcIri}"]`;
      const peerSel = `.spatial-node[data-node-id="${peerIri}"]`;
      await ownerPage.waitForSelector(srcSel, { timeout: 5000 });
      await ownerPage.waitForSelector(peerSel, { timeout: 5000 });

      // 3A. Drag magnetic right port from Note -> Concept -> SHACL Predicate Picker opens
      await ownerPage.hover(srcSel);
      const rightPortBox = await ownerPage.locator(`${srcSel} .spatial-port-right`).boundingBox();
      const peerBox = await ownerPage.locator(peerSel).boundingBox();
      expect(rightPortBox).not.toBeNull();
      expect(peerBox).not.toBeNull();

      await dragPointer(
        ownerPage,
        { x: rightPortBox!.x + rightPortBox!.width / 2, y: rightPortBox!.y + rightPortBox!.height / 2 },
        { x: peerBox!.x + peerBox!.width / 2, y: peerBox!.y + peerBox!.height / 2 },
      );

      const predPopover = ownerPage.locator('.spatial-predicate-popover');
      await expect(predPopover).toBeVisible({ timeout: 8000 });
      const firstPred = predPopover.locator('.spatial-popover-item').first();
      await expect(firstPred).toBeVisible({ timeout: 8000 });

      const [edgeCmdResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/api/commands') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        firstPred.click(),
      ]);
      expect(edgeCmdResp.ok()).toBeTruthy();
      const edgeCmdJson = await edgeCmdResp.json();
      if (edgeCmdJson.event_iri) cleanupEventIris.push(edgeCmdJson.event_iri);
      await expect(predPopover).toHaveCount(0);

      const connectedToPeer = await ownerPage.evaluate(
        ({ s, p }) => (window as any).SemPKMCanvas.exportState().edges.some(
          (e: any) => e.source === s && e.target === p && !!e.predicate,
        ),
        { s: srcIri, p: peerIri },
      );
      expect(connectedToPeer).toBe(true);

      // 3B. Drag magnetic bottom port onto empty canvas space -> "Connect & Create Node" dialog
      await ownerPage.hover(srcSel);
      const bottomPortBox = await ownerPage.locator(`${srcSel} .spatial-port-bottom`).boundingBox();
      expect(bottomPortBox).not.toBeNull();

      await dragPointer(
        ownerPage,
        { x: bottomPortBox!.x + bottomPortBox!.width / 2, y: bottomPortBox!.y + bottomPortBox!.height / 2 },
        { x: bottomPortBox!.x + 40, y: bottomPortBox!.y + 180 },
      );

      const ccPopover = ownerPage.locator('.spatial-connect-create-popover');
      await expect(ccPopover).toBeVisible({ timeout: 8000 });
      await expect(ccPopover.locator('.spatial-popover-title')).toContainText('Connect & Create Node');

      // Verify both RDF Object and Ephemeral Draft creation modes exist
      await expect(ccPopover.locator('[data-create-mode="rdf"]')).toBeVisible();
      await expect(ccPopover.locator('[data-create-mode="draft"]')).toBeVisible();

      // Create & Connect a new RDF Note via atomic @slot:new_node batch
      const newTitle = `Connected Target ${ts}`;
      await ccPopover.locator('input[name="title"]').fill(newTitle);

      const [ccCmdResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/api/commands') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        ccPopover.locator('button[type="submit"]').click(),
      ]);
      expect(ccCmdResp.ok()).toBeTruthy();
      const ccCmdJson = await ccCmdResp.json();
      if (ccCmdJson.event_iri) cleanupEventIris.push(ccCmdJson.event_iri);
      const mintedTargetIri = ccCmdJson.results?.[0]?.iri;
      expect(mintedTargetIri).toMatch(/^(urn:|https?:\/\/)/);

      await expect(ccPopover).toHaveCount(0);

      // Verify new node & asserted RDF edge appear on canvas
      const ccState = await ownerPage.evaluate(
        ({ src, tgt }) => {
          const st = (window as any).SemPKMCanvas.exportState();
          return {
            hasTargetNode: st.nodes.some((n: any) => n.id === tgt),
            hasEdge: st.edges.some((e: any) => e.source === src && e.target === tgt),
          };
        },
        { src: srcIri, tgt: mintedTargetIri },
      );
      expect(ccState.hasTargetNode).toBe(true);
      expect(ccState.hasEdge).toBe(true);
    } finally {
      for (const evIri of cleanupEventIris.reverse()) {
        await ownerRequest.post(`${BASE_URL}/browser/events/${encodeURIComponent(evIri)}/undo`).catch(() => {});
      }
    }
  });
});
