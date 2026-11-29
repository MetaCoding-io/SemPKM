/**
 * Spatial Canvas v2 Editing E2E Tests (Stages 2-4)
 *
 * Covers:
 * - Delete card via Delete key and via × button (node removed + right pane selection cleared)
 * - Inline click-to-edit Markdown body + [[wikilink]] autocomplete insertion + rendered
 *   .sempkm-wikilink anchor + Alt+Click wikilink expand creating linked node & wavy dashed
 *   .spatial-edge-wikilink SVG path
 * - 3D card flip (F hotkey & flip button) toggling .is-flipped / back face + Margin Notes
 *   persistence + flip back
 * - Parallel curved quadratic Bézier edges between two nodes (distinct SVG path curves)
 * - Undo/Redo stack including edge.create Undo via UI & backend Event Log verification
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

/** Perform a pointer drag between two screen coordinates (for magnetic port drag). */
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

test.describe('Spatial Canvas v2: Editing, Wikilinks, Flip, Curves & Undo', () => {
  test('delete card via Delete key & × button clears node and right pane selection', async ({
    ownerPage,
  }) => {
    await openCanvas(ownerPage);

    // Part A: Delete key removes selected node and clears right pane when last node is deleted
    await ownerPage.evaluate((iri) => {
      const canvas = (window as any).SemPKMCanvas;
      canvas.importState({
        nodes: [{ id: iri, title: 'Architecture', uri: iri, x: 144, y: 144 }],
        edges: [],
      });
    }, SEED.notes.architecture.iri);

    const archSel = `.spatial-node[data-node-id="${SEED.notes.architecture.iri}"]`;
    await ownerPage.waitForSelector(archSel, { timeout: 5000 });

    // Click card frame padding to select the RDF card without triggering header action buttons
    await ownerPage.click(archSel, { position: { x: 5, y: 5 } });
    await expect(ownerPage.locator(archSel)).toHaveClass(/spatial-node-selected/);

    // Right pane leaves idle/empty state and finishes loading relations when an RDF card is selected
    await ownerPage.waitForFunction(() => {
      const dyn = document.getElementById('right-pane-dynamic');
      const rel = document.getElementById('relations-content');
      return !!dyn && !dyn.classList.contains('is-empty') && !!rel && rel.innerHTML.trim().length > 0 && !rel.querySelector('.htmx-indicator');
    }, undefined, { timeout: 10000 });

    // Press Delete key -> removes card and clears right pane selection
    await ownerPage.keyboard.press('Delete');

    await expect(ownerPage.locator(archSel)).toHaveCount(0);
    const afterDeleteKey = await ownerPage.evaluate(() => ({
      nodeCount: (window as any).SemPKMCanvas.exportState().nodes.length,
      rightPaneEmpty: !!document.getElementById('right-pane-dynamic')?.classList.contains('is-empty'),
      relationsEmpty: (document.getElementById('relations-content')?.innerHTML || '').trim() === '',
    }));
    expect(afterDeleteKey.nodeCount).toBe(0);
    expect(afterDeleteKey.rightPaneEmpty).toBe(true);
    expect(afterDeleteKey.relationsEmpty).toBe(true);

    // Part B: × button removes card and clears right pane selection
    await ownerPage.evaluate((iri) => {
      const canvas = (window as any).SemPKMCanvas;
      canvas.importState({
        nodes: [{ id: iri, title: 'Event Sourcing', uri: iri, x: 168, y: 168 }],
        edges: [],
      });
    }, SEED.concepts.eventSourcing.iri);

    const esSel = `.spatial-node[data-node-id="${SEED.concepts.eventSourcing.iri}"]`;
    await ownerPage.waitForSelector(esSel, { timeout: 5000 });

    await ownerPage.click(esSel, { position: { x: 5, y: 5 } });
    await ownerPage.waitForFunction(() => {
      const dyn = document.getElementById('right-pane-dynamic');
      return !!dyn && !dyn.classList.contains('is-empty');
    }, undefined, { timeout: 10000 });

    // Click × delete button on card header
    await ownerPage.click(`${esSel} .spatial-node-delete`);

    await expect(ownerPage.locator(esSel)).toHaveCount(0);
    const afterXButton = await ownerPage.evaluate(() => ({
      nodeCount: (window as any).SemPKMCanvas.exportState().nodes.length,
      rightPaneEmpty: !!document.getElementById('right-pane-dynamic')?.classList.contains('is-empty'),
    }));
    expect(afterXButton.nodeCount).toBe(0);
    expect(afterXButton.rightPaneEmpty).toBe(true);
  });

  test('inline Markdown click-to-edit, [[wikilink]] autocomplete, and Alt+Click wavy edge expand', async ({
    ownerPage,
  }) => {
    await openCanvas(ownerPage);

    // Seed a single ephemeral draft card so we never mutate seed RDF object bodies
    await ownerPage.evaluate(() => {
      const canvas = (window as any).SemPKMCanvas;
      canvas.importState({
        nodes: [
          {
            id: 'eph_wikilink_test',
            storage: 'ephemeral',
            nodeType: 'mindmap',
            title: 'Wikilink Draft',
            uri: '',
            x: 120,
            y: 144,
            markdown: 'Initial body text.',
          },
        ],
        edges: [],
      });
    });

    const draftSel = '.spatial-node[data-node-id="eph_wikilink_test"]';
    await ownerPage.waitForSelector(draftSel, { timeout: 5000 });

    // Clean click on .spatial-node-body opens inline Markdown editor
    await ownerPage.click(`${draftSel} .spatial-node-body`);
    const textarea = ownerPage.locator(`${draftSel} .spatial-node-editor`);
    await expect(textarea).toBeVisible({ timeout: 5000 });

    // Clear and type text with [[wikilink]] query to trigger autocomplete dropdown
    await textarea.fill('');
    await textarea.type('Connected to [[Event Sourc', { delay: 15 });

    // Wait for .spatial-wikilink-dropdown populated from /api/objects/suggest
    const dropdown = ownerPage.locator(`${draftSel} .spatial-wikilink-dropdown`);
    await expect(dropdown).toBeVisible({ timeout: 8000 });

    const matchItem = dropdown
      .locator('.spatial-wikilink-item', { hasText: SEED.concepts.eventSourcing.label })
      .first();
    await expect(matchItem).toBeVisible({ timeout: 8000 });

    // Select suggestion -> inserts [[Event Sourcing]] and closes dropdown
    await matchItem.click();
    await expect(dropdown).toHaveCount(0);
    await expect(textarea).toHaveValue(/\[\[Event Sourcing\]\]/);

    // Save inline Markdown edit
    await ownerPage.click(`${draftSel} .spatial-node-editor-save`);
    await expect(textarea).toBeHidden({ timeout: 5000 });

    // Rendered .sempkm-wikilink anchor appears inside .spatial-node-markdown
    const wikiAnchor = ownerPage
      .locator(`${draftSel} .spatial-node-markdown a.sempkm-wikilink`, {
        hasText: SEED.concepts.eventSourcing.label,
      })
      .first();
    await expect(wikiAnchor).toBeVisible({ timeout: 5000 });

    // Alt+Click the wikilink -> expands target node onto canvas + wavy dashed .spatial-edge-wikilink
    await wikiAnchor.click({ modifiers: ['Alt'] });

    const expandedNodeSel = `.spatial-node[data-node-id="${SEED.concepts.eventSourcing.iri}"]`;
    await ownerPage.waitForSelector(expandedNodeSel, { timeout: 10000 });

    await ownerPage.waitForFunction(() => {
      const path = document.querySelector('svg.spatial-edges path.spatial-edge-wikilink');
      return !!path && !!(path.getAttribute('d') || '').includes('C ');
    }, undefined, { timeout: 8000 });

    const edgeInfo = await ownerPage.evaluate(() => {
      const path = document.querySelector('svg.spatial-edges path.spatial-edge-wikilink');
      return {
        exists: !!path,
        dasharray: path?.getAttribute('stroke-dasharray') || '',
        d: path?.getAttribute('d') || '',
        nodeCount: (window as any).SemPKMCanvas.exportState().nodes.length,
      };
    });
    expect(edgeInfo.exists).toBe(true);
    expect(edgeInfo.dasharray).toBeTruthy();
    // Wavy path uses C1 cubic Bézier segments
    expect(edgeInfo.d).toContain('C ');
    expect(edgeInfo.nodeCount).toBe(2);
  });

  test('3D card flip (F hotkey & flip button), Margin Notes persistence, and parallel Bézier curves', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    await openCanvas(ownerPage);

    // ========== PART 1: 3D Card Flip + Margin Notes Persistence ==========
    await ownerPage.evaluate((iri) => {
      const canvas = (window as any).SemPKMCanvas;
      canvas.importState({
        nodes: [{ id: iri, title: 'Architecture', uri: iri, x: 144, y: 144 }],
        edges: [],
      });
    }, SEED.notes.architecture.iri);

    const nodeSel = `.spatial-node[data-node-id="${SEED.notes.architecture.iri}"]`;
    await ownerPage.waitForSelector(nodeSel, { timeout: 5000 });

    // Select card (click frame padding so edit button isn't triggered) and press F to flip to back face
    await ownerPage.click(nodeSel, { position: { x: 5, y: 5 } });
    await ownerPage.keyboard.press('f');

    await ownerPage.waitForFunction((iri) => {
      const el = document.querySelector(`.spatial-node[data-node-id="${iri}"]`);
      const inner = el?.querySelector('.card-flip-inner');
      const back = el?.querySelector('.card-face-back');
      return !!el?.classList.contains('is-flipped')
        && !!inner?.classList.contains('is-flipped')
        && !!back && !back.classList.contains('face-hidden');
    }, SEED.notes.architecture.iri, { timeout: 5000 });

    // Enter Margin Notes on the back face
    const marginText = `Private review annotation ${ts}`;
    const marginInput = ownerPage.locator(`${nodeSel} .spatial-node-margin-input`);
    await expect(marginInput).toBeVisible({ timeout: 5000 });
    await marginInput.fill(marginText);
    await marginInput.dispatchEvent('change');

    // Verify Margin Notes serialized in exportState()
    const exportedDoc = await ownerPage.evaluate(() => (window as any).SemPKMCanvas.exportState());
    expect(exportedDoc.nodes[0].marginNotes).toBe(marginText);
    expect(exportedDoc.nodes[0].showProperties).toBe(true);

    // Persist to a temporary session and reload via API to verify round-trip persistence
    const createResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: { name: `Margin Notes Test ${ts}`, document: exportedDoc },
    });
    expect(createResp.ok()).toBeTruthy();
    const { session_id: sessionId } = await createResp.json();

    try {
      const loaded = await (await ownerRequest.get(`${BASE_URL}/api/canvas/${sessionId}`)).json();
      expect(loaded.document.nodes[0].marginNotes).toBe(marginText);

      // Re-import the loaded document and verify Margin Notes renders in textarea
      await ownerPage.evaluate((doc) => {
        (window as any).SemPKMCanvas.importState(doc);
      }, loaded.document);
      await expect(ownerPage.locator(`${nodeSel} .spatial-node-margin-input`)).toHaveValue(marginText);

      // Flip back via flip button -> front face visible, .is-flipped removed, back face hidden
      await ownerPage.click(`${nodeSel} .spatial-node-flip`);
      await ownerPage.waitForFunction((iri) => {
        const el = document.querySelector(`.spatial-node[data-node-id="${iri}"]`);
        const front = el?.querySelector('.card-face-front');
        const back = el?.querySelector('.card-face-back');
        return !!el && !el.classList.contains('is-flipped')
          && !!front && !front.classList.contains('face-hidden')
          && !!back && back.classList.contains('face-hidden');
      }, SEED.notes.architecture.iri, { timeout: 5000 });
    } finally {
      await ownerRequest.delete(`${BASE_URL}/api/canvas/sessions/${sessionId}`);
    }

    // ========== PART 2: Parallel Curved Quadratic Bézier Edges ==========
    const parallelPaths = await ownerPage.evaluate(() => {
      const canvas = (window as any).SemPKMCanvas;
      canvas.importState({
        nodes: [
          { id: 'curve-a', title: 'Curve A', uri: 'urn:test:curve-a', x: 120, y: 192 },
          { id: 'curve-b', title: 'Curve B', uri: 'urn:test:curve-b', x: 600, y: 192 },
        ],
        edges: [
          { id: 'pe-1', source: 'curve-a', target: 'curve-b', label: 'relates' },
          { id: 'pe-2', source: 'curve-a', target: 'curve-b', label: 'cites' },
          { id: 'pe-3', source: 'curve-b', target: 'curve-a', label: 'derivedFrom' },
        ],
      });
      const paths = Array.from(
        document.querySelectorAll('svg.spatial-edges .spatial-edges-lines path.spatial-edge-line'),
      );
      return paths.map((p) => p.getAttribute('d') || '');
    });

    expect(parallelPaths.length).toBe(3);
    for (const d of parallelPaths) {
      expect(d).toContain(' Q ');
    }
    // Every parallel edge gets a distinct symmetric Bézier curve path
    expect(new Set(parallelPaths).size).toBe(3);
  });

  test('Undo/Redo stack and edge.create Undo reverting in both Canvas UI and Event Log', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const createdEventIris: string[] = [];

    // Create two isolated temporary Notes so we never pollute seed RDF edges
    const createNote = async (title: string) => {
      const resp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.create',
          params: {
            type: TYPES.Note,
            properties: { 'http://purl.org/dc/terms/title': title },
          },
        },
      });
      expect(resp.ok()).toBeTruthy();
      const data = await resp.json();
      if (data.event_iri) createdEventIris.push(data.event_iri);
      return data.results[0].iri as string;
    };

    const noteAIri = await createNote(`Undo Edge A ${ts}`);
    const noteBIri = await createNote(`Undo Edge B ${ts}`);

    try {
      await openCanvas(ownerPage);

      // ========== PART 1: Canvas Undo / Redo Stack (Node Mutation) ==========
      await ownerPage.evaluate(
        ({ a, b }) => {
          const canvas = (window as any).SemPKMCanvas;
          canvas.importState({
            nodes: [
              { id: a, title: 'Undo Edge A', uri: a, x: 120, y: 168 },
              { id: b, title: 'Undo Edge B', uri: b, x: 528, y: 168 },
            ],
            edges: [],
            viewport: { x: 0, y: 0, zoom: 1 },
          });
        },
        { a: noteAIri, b: noteBIri },
      );

      const nodeASel = `.spatial-node[data-node-id="${noteAIri}"]`;
      const nodeBSel = `.spatial-node[data-node-id="${noteBIri}"]`;
      await ownerPage.waitForSelector(nodeASel, { timeout: 5000 });
      await ownerPage.waitForSelector(nodeBSel, { timeout: 5000 });

      const undoBtn = ownerPage.locator('[data-role="canvas-undo"]');
      const redoBtn = ownerPage.locator('[data-role="canvas-redo"]');

      // Initially Undo/Redo disabled right after importState
      await expect(undoBtn).toBeDisabled();
      await expect(redoBtn).toBeDisabled();

      // Nudge Node A right by 1 grid step (24px)
      await ownerPage.click(nodeASel, { position: { x: 5, y: 5 } });
      await ownerPage.keyboard.press('ArrowRight');

      const movedX = await ownerPage.evaluate(
        (id) => (window as any).SemPKMCanvas.exportState().nodes.find((n: any) => n.id === id)?.x,
        noteAIri,
      );
      expect(movedX).toBe(144);
      await expect(undoBtn).toBeEnabled();

      // Undo via toolbar button -> position reverts to 120, Redo enabled
      await undoBtn.click();
      const undoneX = await ownerPage.evaluate(
        (id) => (window as any).SemPKMCanvas.exportState().nodes.find((n: any) => n.id === id)?.x,
        noteAIri,
      );
      expect(undoneX).toBe(120);
      await expect(redoBtn).toBeEnabled();

      // Redo via toolbar button -> position returns to 144
      await redoBtn.click();
      const redoneX = await ownerPage.evaluate(
        (id) => (window as any).SemPKMCanvas.exportState().nodes.find((n: any) => n.id === id)?.x,
        noteAIri,
      );
      expect(redoneX).toBe(144);

      // ========== PART 2: edge.create via Port Drag + Undo Reverts Triplestore ==========
      // Hover Node A so its right magnetic port is active, then drag onto Node B
      await ownerPage.hover(nodeASel);
      const portBox = await ownerPage.locator(`${nodeASel} .spatial-port-right`).boundingBox();
      const targetBox = await ownerPage.locator(nodeBSel).boundingBox();
      expect(portBox).not.toBeNull();
      expect(targetBox).not.toBeNull();

      await dragPointer(
        ownerPage,
        { x: portBox!.x + portBox!.width / 2, y: portBox!.y + portBox!.height / 2 },
        { x: targetBox!.x + targetBox!.width / 2, y: targetBox!.y + targetBox!.height / 2 },
      );

      // Predicate picker popover opens
      const predPopover = ownerPage.locator('.spatial-predicate-popover');
      await expect(predPopover).toBeVisible({ timeout: 8000 });
      const firstPredItem = predPopover.locator('.spatial-popover-item').first();
      await expect(firstPredItem).toBeVisible({ timeout: 8000 });

      // Select predicate -> fires POST /api/commands (edge.create)
      const [cmdResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/api/commands') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        firstPredItem.click(),
      ]);
      expect(cmdResp.ok()).toBeTruthy();

      // Wait for edge to appear in canvas state
      await ownerPage.waitForFunction(
        ({ a, b }) => {
          const edges = (window as any).SemPKMCanvas.exportState().edges || [];
          return edges.some((e: any) => e.source === a && e.target === b && !!e.predicate);
        },
        { a: noteAIri, b: noteBIri },
        { timeout: 8000 },
      );

      const createdEdge = await ownerPage.evaluate(
        ({ a, b }) =>
          (window as any).SemPKMCanvas.exportState().edges.find(
            (e: any) => e.source === a && e.target === b && !!e.predicate,
          ),
        { a: noteAIri, b: noteBIri },
      );
      expect(createdEdge).toBeTruthy();
      expect(createdEdge.predicate).toBeTruthy();

      // Verify the reified RDF sempkm:Edge exists in the triplestore before Undo
      const edgeAskQuery = `ASK FROM <urn:sempkm:current> {
        ?edge a <urn:sempkm:Edge> ;
          <urn:sempkm:source> <${noteAIri}> ;
          <urn:sempkm:predicate> <${createdEdge.predicate}> ;
          <urn:sempkm:target> <${noteBIri}> .
      }`;
      const askBefore = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: { query: edgeAskQuery },
      });
      expect(askBefore.ok()).toBeTruthy();
      expect((await askBefore.json()).boolean).toBe(true);

      // Click Undo button -> removes edge on canvas AND posts /browser/events/{eventIri}/undo
      const [undoApiResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/events/') && r.url().includes('/undo') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        undoBtn.click(),
      ]);
      expect(undoApiResp.ok()).toBeTruthy();

      // Verify edge is gone from canvas state
      const edgesAfterUndo = await ownerPage.evaluate(
        () => (window as any).SemPKMCanvas.exportState().edges,
      );
      expect(
        edgesAfterUndo.some(
          (e: any) => e.source === noteAIri && e.target === noteBIri && e.predicate === createdEdge.predicate,
        ),
      ).toBe(false);

      // Verify reified sempkm:Edge is reverted in triplestore
      const askAfter = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: { query: edgeAskQuery },
      });
      expect(askAfter.ok()).toBeTruthy();
      expect((await askAfter.json()).boolean).toBe(false);
    } finally {
      // Clean up temporary Notes via Event Log undo
      for (const evIri of createdEventIris.reverse()) {
        await ownerRequest.post(`${BASE_URL}/browser/events/${encodeURIComponent(evIri)}/undo`).catch(() => {});
      }
    }
  });
});
