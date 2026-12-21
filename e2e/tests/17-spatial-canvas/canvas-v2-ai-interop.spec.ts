/**
 * Spatial Canvas v2 AI Convo, Live Blocks, Portals, JSON Canvas 1.0 & RDF Backlinks E2E Tests
 *
 * Covers:
 * - AI Convo Note creation (AI Convo toolbar button & /convo slash command),
 *   + Wire context wiring + animated .spatial-edge-context-wire, live POST /api/canvas/convo/turn
 *   SSE streaming + canvas_ops spawning draft cards (works with or without configured LLM key via
 *   heuristic fallback), Branch ↗ fork, and 3D back face (Context Scope, wired sources, Promote Thread)
 * - Embed Picker all 5 tabs (Views, Dashboards, Queries, Blocks, Portals), inserting an htmx Live
 *   Block (Graph Stats Card, verifying live stats and 0 iframes), and inserting a Nested Canvas
 *   Portal card (Enter Portal →)
 * - JSON Canvas 1.0 Export (GET /api/canvas/sessions/{id}/export-jsoncanvas valid .canvas JSON) &
 *   Import (POST /api/canvas/sessions/import-jsoncanvas) + ⋯ IO popover
 * - urn:sempkm:Canvas RDF backlink sync (urn:sempkm:referencesObject triple verifiable via SPARQL
 *   API after save, and cleaned up on session delete)
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED } from '../../fixtures/seed-data';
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
}

test.describe('Spatial Canvas v2: AI Convo, Live Blocks, Portals, Interop & RDF Backlinks', () => {
  test('AI Convo Note creation, /convo, + Wire, SSE streaming + canvas_ops, Branch ↗, and 3D back face', async ({
    ownerPage,
    ownerRequest,
  }) => {
    // ========== PART 1: Direct SSE API Check (resilient with or without LLM key) ==========
    const sseResp = await ownerRequest.post(`${BASE_URL}/api/canvas/convo/turn`, {
      data: {
        prompt: 'Summarize event sourcing architecture trade-offs',
        wiredNodes: [
          {
            id: SEED.notes.architecture.iri,
            title: SEED.notes.architecture.title,
            typeLabel: 'Note',
            markdown: 'Event sourcing stores immutable domain events.',
          },
        ],
        history: [],
        contextMode: 'wired',
        spawnNodes: true,
      },
    });
    expect(sseResp.ok()).toBeTruthy();
    expect(sseResp.headers()['content-type'] || '').toContain('text/event-stream');
    const sseBody = await sseResp.text();
    expect(sseBody).toContain('event: markdown_delta');
    expect(sseBody).toContain('event: done');

    // ========== PART 2: UI AI Convo Creation (Toolbar + /convo), + Wire, SSE & Branch ↗ ==========
    await openCanvas(ownerPage);

    // Seed an RDF node on canvas so we can wire it as context
    await ownerPage.evaluate((iri) => {
      (window as any).SemPKMCanvas.importState({
        nodes: [
          {
            id: iri,
            title: 'Architecture Decision: Event Sourcing',
            uri: iri,
            x: 96,
            y: 120,
            markdown: 'Immutable event log with materialized views.',
          },
        ],
        edges: [],
        viewport: { x: 0, y: 0, zoom: 1 },
      });
    }, SEED.notes.architecture.iri);

    await ownerPage.waitForSelector(`.spatial-node[data-node-id="${SEED.notes.architecture.iri}"]`, {
      timeout: 5000,
    });

    // 1. Create AI Convo Note via toolbar button
    await ownerPage.click('[data-role="canvas-add-convo"]');
    await ownerPage.waitForSelector('.spatial-node-ai-convo', { timeout: 5000 });
    expect(await ownerPage.locator('.spatial-node-ai-convo').count()).toBe(1);

    // 2. Also create a second AI Convo Note via `/` slash palette `/convo`
    const vpBox = await ownerPage.locator('.spatial-canvas-viewport').boundingBox();
    expect(vpBox).not.toBeNull();
    await ownerPage.mouse.click(vpBox!.x + 120, vpBox!.y + 80);
    await ownerPage.keyboard.press('/');

    const slashPalette = ownerPage.locator('.spatial-slash-palette');
    await expect(slashPalette).toBeVisible({ timeout: 5000 });
    await slashPalette.locator('.spatial-popover-search').fill('convo');
    await slashPalette.locator('.spatial-popover-search').press('Enter');
    await expect(slashPalette).toHaveCount(0);
    expect(await ownerPage.locator('.spatial-node-ai-convo').count()).toBe(2);

    // Frame board so both cards are cleanly inside the viewport above the bottom HUD
    await ownerPage.evaluate(() => { (window as any).SemPKMCanvas?.resetView?.(); });
    await ownerPage.waitForTimeout(300);

    // Remove the second AI Convo card so we operate on a single focused card
    await ownerPage.locator('.spatial-node-ai-convo .spatial-node-delete').last().click();
    expect(await ownerPage.locator('.spatial-node-ai-convo').count()).toBe(1);

    // Hide minimap and frame board so bottom-right card controls are never occluded on 1280×720 viewports
    const minimapToggle = ownerPage.locator('[data-role="canvas-minimap-toggle"]');
    if ((await minimapToggle.getAttribute('aria-pressed')) === 'true') {
      await minimapToggle.click();
    }
    await ownerPage.evaluate(() => { (window as any).SemPKMCanvas?.resetView?.(); });
    await ownerPage.waitForTimeout(300);

    const convoCard = ownerPage.locator('.spatial-node-ai-convo').first();
    const convoId = await convoCard.getAttribute('data-node-id');
    expect(convoId).toBeTruthy();

    // 3. Wire the RDF card via + Wire button -> creates pill & .spatial-edge-context-wire
    await convoCard.locator('.spatial-convo-wire-btn').click();
    const wirePopover = ownerPage.locator('.spatial-convo-wire-popover');
    await expect(wirePopover).toBeVisible({ timeout: 5000 });

    const archWireOption = wirePopover
      .locator('.spatial-popover-item', { hasText: 'Architecture Decision' })
      .first();
    await expect(archWireOption).toBeVisible({ timeout: 5000 });
    await archWireOption.click();
    await expect(wirePopover).toHaveCount(0);

    // Verify context pill and animated .spatial-edge-context-wire path
    await expect(convoCard.locator('.spatial-convo-pill')).toHaveCount(1);
    await expect(convoCard.locator('.spatial-convo-scope-btn')).toContainText('Wired (1)');
    await ownerPage.waitForSelector('svg.spatial-edges path.spatial-edge-context-wire', {
      timeout: 5000,
    });

    // 4. Run a live SSE turn -> appends assistant markdown & spawns draft cards when canvas_op arrives
    const nodesBeforeTurn = await ownerPage.evaluate(
      () => (window as any).SemPKMCanvas.exportState().nodes.length,
    );

    await convoCard.locator('.spatial-convo-input').fill('Synthesize next steps for event sourcing');
    const [turnResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/api/canvas/convo/turn') && r.request().method() === 'POST',
        { timeout: 20000 },
      ),
      convoCard.locator('.spatial-convo-run-btn').click(),
    ]);
    expect(turnResp.ok()).toBeTruthy();

    // Wait for streaming to finish and turn history to record user + assistant entries
    await ownerPage.waitForFunction(
      (id) => {
        const st = (window as any).SemPKMCanvas.exportState();
        const node = st.nodes.find((n: any) => n.id === id);
        return !!(node && node.convoMeta && Array.isArray(node.convoMeta.turns) && node.convoMeta.turns.length >= 2);
      },
      convoId,
      { timeout: 25000 },
    );

    await expect(convoCard.locator('.spatial-convo-markdown')).toBeVisible();
    const turnSummary = await ownerPage.evaluate((id) => {
      const st = (window as any).SemPKMCanvas.exportState();
      const node = st.nodes.find((n: any) => n.id === id);
      const assistantTurn = node?.convoMeta?.turns?.find((t: any) => t.role === 'assistant');
      const synthEdges = st.edges.filter((e: any) => e.edgeKind === 'synthesized');
      return {
        nodeCount: st.nodes.length,
        markdownLen: (node?.markdown || '').length,
        usedModel: assistantTurn?.model || '',
        spawnedCount: assistantTurn?.spawnedCount || 0,
        synthEdgeCount: synthEdges.length,
      };
    }, convoId);

    expect(turnSummary.markdownLen).toBeGreaterThan(20);
    // In heuristic-fallback mode (no LLM configured), canvas_op deterministically spawns 2 cards
    if (turnSummary.usedModel === 'heuristic-fallback' || turnSummary.spawnedCount > 0) {
      expect(turnSummary.nodeCount).toBeGreaterThan(nodesBeforeTurn);
      expect(turnSummary.synthEdgeCount).toBeGreaterThan(0);
    }

    // 5. Branch ↗ forks a child AI Convo Note inheriting upstream wires + parent -> child wire
    await convoCard.locator('.spatial-convo-branch-btn').click();
    await ownerPage.waitForFunction(
      () => document.querySelectorAll('.spatial-node-ai-convo').length >= 2,
      undefined,
      { timeout: 5000 },
    );

    const branchInfo = await ownerPage.evaluate((parentId) => {
      const st = (window as any).SemPKMCanvas.exportState();
      const branched = st.nodes.find((n: any) => n.nodeType === 'ai-convo' && n.id !== parentId);
      const parentWire = st.edges.some(
        (e: any) => e.edgeKind === 'context-wire' && e.source === parentId && e.target === branched?.id,
      );
      return {
        exists: !!branched,
        title: branched?.title || '',
        parentWire,
      };
    }, convoId);
    expect(branchInfo.exists).toBe(true);
    expect(branchInfo.title).toContain('(Branch)');
    expect(branchInfo.parentWire).toBe(true);

    // 6. 3D back face on AI Convo Note: Context Scope, wired sources, Margin Notes, Promote Thread
    await convoCard.locator('.spatial-node-flip').click();
    await ownerPage.waitForFunction(
      (id) => {
        const el = document.querySelector(`.spatial-node[data-node-id="${id}"]`);
        const back = el?.querySelector('.card-face-back');
        return !!el?.classList.contains('is-flipped') && !!back && !back.classList.contains('face-hidden');
      },
      convoId,
      { timeout: 5000 },
    );

    await expect(convoCard.locator('.spatial-convo-scope-select')).toBeVisible();
    await expect(convoCard.locator('.spatial-convo-wired-row')).toHaveCount(1);
    await expect(convoCard.locator('.spatial-convo-promote-btn')).toBeVisible();
    await expect(convoCard.locator('.spatial-convo-promote-btn')).toContainText('Promote Thread');

    // Change Context Scope on back face -> persists into convoMeta.contextMode
    await convoCard.locator('.spatial-convo-scope-select').selectOption('canvas');
    const updatedMode = await ownerPage.evaluate((id) => {
      const node = (window as any).SemPKMCanvas.exportState().nodes.find((n: any) => n.id === id);
      return node?.convoMeta?.contextMode || '';
    }, convoId);
    expect(updatedMode).toBe('canvas');
  });

  test('Embed Picker 5 tabs, htmx Live Block (Graph Stats Card, 0 iframes), and Nested Canvas Portal', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const portalTargetName = `Portal Target Canvas ${ts}`;

    // Create a saved target canvas session, then a separate active host session so the
    // Portals tab (which excludes the currently open canvas) lists Portal Target Canvas.
    const targetResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: portalTargetName,
        document: {
          nodes: [
            { id: SEED.notes.architecture.iri, title: 'Architecture', uri: SEED.notes.architecture.iri, x: 120, y: 120 },
          ],
          edges: [],
        },
      },
    });
    expect(targetResp.ok()).toBeTruthy();
    const { session_id: portalSessionId } = await targetResp.json();

    const hostResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: `Portal Host Canvas ${ts}`,
        document: { nodes: [], edges: [] },
      },
    });
    expect(hostResp.ok()).toBeTruthy();
    const { session_id: hostSessionId } = await hostResp.json();

    try {
      await openCanvas(ownerPage);

      await ownerPage.evaluate(() => {
        (window as any).SemPKMCanvas.importState({ nodes: [], edges: [] });
      });

      // 1. Open Embed Picker and verify all 5 tabs across the two tab strips
      await ownerPage.click('.canvas-embed-picker-btn');
      const picker = ownerPage.locator('.canvas-embed-picker');
      await expect(picker).toBeVisible({ timeout: 5000 });

      const allTabLabels = await picker
        .locator('button[data-tab]')
        .evaluateAll((els) => els.map((el) => (el.textContent || '').trim()));
      expect(allTabLabels).toEqual(['Views', 'Dashboards', 'Queries', 'Blocks', 'Portals']);

      // 2. Switch to Blocks tab and insert Graph Stats Card (htmx Live Block)
      await picker.locator('button[data-tab="blocks"]').click();
      const statsOption = picker
        .locator('.canvas-embed-picker-item--block', { hasText: 'Graph Stats Card' })
        .first();
      await expect(statsOption).toBeVisible({ timeout: 5000 });
      await statsOption.click();

      const htmxCard = ownerPage.locator('.spatial-node-htmx-embed').first();
      await expect(htmxCard).toBeVisible({ timeout: 5000 });

      // Wait for /api/canvas/htmx-block?block_type=stat-card to hydrate live stats
      const statCard = htmxCard.locator('.canvas-htmx-stat-card[data-block-type="stat-card"]');
      await expect(statCard).toBeVisible({ timeout: 10000 });

      const objectsCountText = await statCard.locator('[data-metric="objects"]').textContent();
      const typesCountText = await statCard.locator('[data-metric="types"]').textContent();
      const edgesCountText = await statCard.locator('[data-metric="edges"]').textContent();
      expect(Number(objectsCountText)).toBeGreaterThan(0);
      expect(Number(typesCountText)).toBeGreaterThan(0);
      expect(Number(edgesCountText)).toBeGreaterThanOrEqual(0);

      // Live Block renders zero iframes
      expect(await htmxCard.locator('iframe').count()).toBe(0);

      // 3. Re-open Embed Picker, switch to Portals tab, and insert Nested Canvas Portal
      await ownerPage.click('.canvas-embed-picker-btn');
      await expect(picker).toBeVisible({ timeout: 5000 });
      await picker.locator('button[data-tab="portals"]').click();

      const portalOption = picker
        .locator('.canvas-embed-picker-item--portal', { hasText: portalTargetName })
        .first();
      await expect(portalOption).toBeVisible({ timeout: 10000 });
      await portalOption.click();

      const portalCard = ownerPage.locator('.spatial-node-portal').first();
      await expect(portalCard).toBeVisible({ timeout: 5000 });
      await expect(portalCard.locator('.spatial-node-title')).toHaveText(portalTargetName);

      const enterBtn = portalCard.locator('.spatial-portal-enter-btn');
      await expect(enterBtn).toBeVisible();
      await expect(enterBtn).toContainText('Enter Portal');
      await expect(enterBtn).toHaveAttribute('data-session-id', portalSessionId);
    } finally {
      await ownerRequest.delete(`${BASE_URL}/api/canvas/sessions/${hostSessionId}`);
      await ownerRequest.delete(`${BASE_URL}/api/canvas/sessions/${portalSessionId}`);
    }
  });

  test('JSON Canvas 1.0 Export/Import, ⋯ IO popover, and urn:sempkm:Canvas RDF backlink sync', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const createdSessions: string[] = [];

    try {
      // ========== PART 1: Create Session with RDF Nodes, Edges & Frame ==========
      const sourceName = `Interop Backlink Canvas ${ts}`;
      const createResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
        data: {
          name: sourceName,
          document: {
            nodes: [
              {
                id: SEED.notes.architecture.iri,
                title: SEED.notes.architecture.title,
                uri: SEED.notes.architecture.iri,
                x: 120,
                y: 120,
                markdown: 'Core architecture decision note.',
              },
              {
                id: SEED.concepts.eventSourcing.iri,
                title: SEED.concepts.eventSourcing.label,
                uri: SEED.concepts.eventSourcing.iri,
                x: 528,
                y: 120,
                markdown: 'Event sourcing pattern.',
              },
            ],
            edges: [
              {
                id: 'e-interop-1',
                source: SEED.notes.architecture.iri,
                target: SEED.concepts.eventSourcing.iri,
                label: 'isAbout',
              },
            ],
            frames: [
              {
                id: 'frame_interop_1',
                title: 'Architecture Cluster',
                mode: 'group',
                x: 72,
                y: 72,
                width: 768,
                height: 336,
              },
            ],
          },
        },
      });
      expect(createResp.ok()).toBeTruthy();
      const { session_id: sessionId } = await createResp.json();
      createdSessions.push(sessionId);

      // ========== PART 2: Verify user-scoped urn:sempkm:Canvas RDF Backlink Triples via SPARQL ==========
      const meResp = await ownerRequest.get(`${BASE_URL}/api/auth/me`);
      expect(meResp.ok()).toBeTruthy();
      const meData = await meResp.json();
      const userId = String(meData.id || meData.user_id || '').trim();
      expect(userId.length).toBeGreaterThan(0);

      const canvasIri = `urn:sempkm:canvas:${userId}:${sessionId}`;
      const backlinkAsk = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: {
          query: `ASK FROM <urn:sempkm:current> {
            <${canvasIri}> a <urn:sempkm:Canvas> ;
              <urn:sempkm:referencesObject> <${SEED.notes.architecture.iri}> ;
              <urn:sempkm:referencesObject> <${SEED.concepts.eventSourcing.iri}> .
          }`,
        },
      });
      expect(backlinkAsk.ok()).toBeTruthy();
      expect((await backlinkAsk.json()).boolean).toBe(true);

      // ========== PART 3: JSON Canvas 1.0 Export ==========
      const exportResp = await ownerRequest.get(
        `${BASE_URL}/api/canvas/sessions/${encodeURIComponent(sessionId)}/export-jsoncanvas`,
      );
      expect(exportResp.ok()).toBeTruthy();
      expect(exportResp.headers()['content-disposition'] || '').toContain('.canvas');

      const exportedJson = await exportResp.json();
      expect(Array.isArray(exportedJson.nodes)).toBe(true);
      expect(Array.isArray(exportedJson.edges)).toBe(true);
      // 1 group frame + 2 text cards = 3 JSON Canvas nodes
      expect(exportedJson.nodes.some((n: any) => n.type === 'group' && n.label === 'Architecture Cluster')).toBe(
        true,
      );
      expect(exportedJson.nodes.filter((n: any) => n.type === 'text').length).toBe(2);
      expect(exportedJson.edges.length).toBe(1);
      expect(exportedJson.edges[0].fromNode).toBe(SEED.notes.architecture.iri);
      expect(exportedJson.edges[0].toNode).toBe(SEED.concepts.eventSourcing.iri);

      // ========== PART 4: JSON Canvas 1.0 Import Round-Trip ==========
      const importedName = `Imported JSON Canvas ${ts}`;
      const importResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions/import-jsoncanvas`, {
        data: {
          name: importedName,
          jsonCanvas: exportedJson,
        },
      });
      expect(importResp.ok()).toBeTruthy();
      const importData = await importResp.json();
      expect(importData.session_id).toBeTruthy();
      expect(importData.name).toBe(importedName);
      expect(importData.node_count).toBe(2);
      expect(importData.edge_count).toBe(1);
      expect(importData.frame_count).toBe(1);
      createdSessions.push(importData.session_id);

      const loadedImport = await (await ownerRequest.get(`${BASE_URL}/api/canvas/${importData.session_id}`)).json();
      expect(loadedImport.document.nodes.length).toBe(2);
      expect(loadedImport.document.edges.length).toBe(1);
      expect(loadedImport.document.frames.length).toBe(1);

      // ========== PART 5: UI ⋯ IO Popover & Import Dialog ==========
      await openCanvas(ownerPage);

      await ownerPage.click('[data-role="canvas-io-menu"]');
      const ioPopover = ownerPage.locator('.spatial-io-popover');
      await expect(ioPopover).toBeVisible({ timeout: 5000 });
      await expect(ioPopover.locator('[data-io-action="export"]')).toBeVisible();
      await expect(ioPopover.locator('[data-io-action="import"]')).toBeVisible();
      await expect(ioPopover.locator('[data-io-action="portal"]')).toBeVisible();

      // Clicking Import .canvas… opens the import dialog
      await ioPopover.locator('[data-io-action="import"]').click();
      const importDialog = ownerPage.locator('.spatial-interop-import-popover');
      await expect(importDialog).toBeVisible({ timeout: 5000 });
      await expect(importDialog.locator('input[name="name"]')).toBeVisible();
      await expect(importDialog.locator('input[name="file"]')).toBeVisible();
      await expect(importDialog.locator('textarea[name="jsonCanvas"]')).toBeVisible();

      // Dismiss cleanly via Escape
      await ownerPage.keyboard.press('Escape');
      await expect(importDialog).toHaveCount(0);

      // ========== PART 6: Delete Session Cleans Up urn:sempkm:Canvas RDF Backlinks ==========
      const delResp = await ownerRequest.delete(`${BASE_URL}/api/canvas/sessions/${sessionId}`);
      expect(delResp.ok()).toBeTruthy();
      createdSessions.splice(createdSessions.indexOf(sessionId), 1);

      const backlinkAfterDelete = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: {
          query: `ASK FROM <urn:sempkm:current> { <${canvasIri}> a <urn:sempkm:Canvas> }`,
        },
      });
      expect(backlinkAfterDelete.ok()).toBeTruthy();
      expect((await backlinkAfterDelete.json()).boolean).toBe(false);
    } finally {
      for (const sid of createdSessions) {
        await ownerRequest.delete(`${BASE_URL}/api/canvas/sessions/${sid}`).catch(() => {});
      }
    }
  });
});
