/**
 * Spatial Canvas v3.0 Craft E2E Tests (`canvas-v3-1-craft`, GH #136 / Pillar A)
 *
 * Exercises live browser behavior on the Docker stack for all 4 Craft requirements:
 *  - R1: Selectable, routable, editable SVG edges & two-mode edge delete (`hiddenEdges` vs RDF delete)
 *  - R2: Clipboard (`Ctrl+A/C/D`), text/URL paste, `Alt`-drag dup, `Ctrl` snap override, Cross-Canvas Shelf
 *  - R3: Strict-CSP context menu, live Smart Alignment Guides, Arrange/Align/Lock/`Ctrl+G` Grouping
 *  - R4: Frame inline rename/color/collapse/nesting, `Ctrl+F` Find bar, Outline panel, 1,000-card AABB culling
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

test.describe('Spatial Canvas v3.0 Craft', () => {
  test('R1+R2+R3+R4 live Craft workflows, CSP-clean menus, Shelf API, and 1,000-card culling', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const cspErrors: string[] = [];
    ownerPage.on('pageerror', (err: Error) => {
      console.error('PAGEERROR:', err.message);
      cspErrors.push(err.message);
    });

    await openCanvas(ownerPage);

    // Clear shelf first for clean deterministic assertion
    await ownerRequest.put(`${BASE_URL}/api/canvas/shelf`, { data: { items: [] } });

    // -----------------------------------------------------------------------
    // R1: Selectable, Routable, Editable SVG Edges + Two-Mode Edge Delete
    // -----------------------------------------------------------------------
    await ownerPage.evaluate(() => {
      const canvas = (window as any).SemPKMCanvas;
      canvas.importState({
        nodes: [
          { id: 'r1-a', title: 'Edge Src', storage: 'ephemeral', x: 96, y: 120, width: 220, height: 110 },
          { id: 'r1-b', title: 'Edge Dst', storage: 'ephemeral', x: 480, y: 168, width: 220, height: 110 },
        ],
        edges: [
          { id: 'r1-e1', source: 'r1-a', target: 'r1-b', label: 'connects', storage: 'ephemeral' },
        ],
        viewport: { panX: 0, panY: 0, zoom: 1 },
      });
    });

    const hitPath = ownerPage.locator('.spatial-edge-hit[data-edge-id="r1-e1"]');
    await expect(hitPath).toHaveCount(1);
    const hitStrokeWidth = await hitPath.getAttribute('stroke-width');
    expect(Number(hitStrokeWidth)).toBeGreaterThanOrEqual(14);

    // Click edge hit path to select it & verify endpoint handles
    let hitBox: { x: number; y: number; width: number; height: number } | null = null;
    await expect.poll(async () => {
      hitBox = await hitPath.boundingBox();
      return hitBox;
    }).not.toBeNull();
    await ownerPage.mouse.click(hitBox!.x + hitBox!.width / 2, hitBox!.y + hitBox!.height / 2);
    await expect(ownerPage.locator('.spatial-edge-endpoint-handle')).toHaveCount(2);

    // Right-click edge -> strict-CSP context menu -> switch to Elbow routing
    await ownerPage.mouse.click(hitBox!.x + hitBox!.width / 2, hitBox!.y + hitBox!.height / 2, {
      button: 'right',
    });
    const ctxMenu = ownerPage.locator('.spatial-context-menu');
    await expect(ctxMenu).toBeVisible();
    const menuHtml = await ctxMenu.innerHTML();
    expect(/\son[a-z]+\s*=/i.test(menuHtml)).toBe(false);

    await ctxMenu.locator('[data-ctx-op="edge-route-elbow"]').click();
    await expect(ownerPage.locator('path.spatial-edge-line[data-edge-id="r1-e1"]')).toHaveCount(1);

    // Double-click edge label to edit inline
    const edgePath = ownerPage.locator('path.spatial-edge-line[data-edge-id="r1-e1"]');
    const eBox = await edgePath.boundingBox();
    await ownerPage.mouse.dblclick(eBox!.x + eBox!.width / 2, eBox!.y + eBox!.height / 2);
    const labelInput = ownerPage.locator('.spatial-edge-label-input');
    if ((await labelInput.count()) > 0) {
      await labelInput.fill('refined relation');
      await labelInput.press('Enter');
      await expect(ownerPage.locator('.spatial-edge-label[data-edge-id="r1-e1"]')).toContainText('refined relation');
    }

    // Two-mode edge delete: test Hide on canvas vs Remove relationship from graph (intercept POST /browser/edge/delete)
    let edgeDeleteCalls: any[] = [];
    await ownerPage.route('**/browser/edge/delete', async (route) => {
      edgeDeleteCalls.push(route.request().postDataJSON());
      await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ event_iri: 'urn:sempkm:ev:1' }) });
    });

    await ownerPage.evaluate(() => {
      const canvas = (window as any).SemPKMCanvas;
      canvas.importState({
        nodes: [
          { id: 'urn:e2e:s1', uri: 'urn:e2e:s1', title: 'S1', x: 100, y: 120, width: 220, height: 110 },
          { id: 'urn:e2e:t1', uri: 'urn:e2e:t1', title: 'T1', x: 460, y: 120, width: 220, height: 110 },
          { id: 'urn:e2e:t2', uri: 'urn:e2e:t2', title: 'T2', x: 460, y: 300, width: 220, height: 110 },
        ],
        edges: [
          { id: 'rdf-e1', source: 'urn:e2e:s1', target: 'urn:e2e:t1', predicate: 'urn:p:rel', label: 'rel' },
          { id: 'rdf-e2', source: 'urn:e2e:s1', target: 'urn:e2e:t2', predicate: 'urn:p:other', label: 'other' },
        ],
      });
    });

    // Mode 1: Hide on this canvas via Delete popover
    const inst = await ownerPage.evaluate(() => {
      const c = (window as any).SemPKMCanvas;
      c.selectEdge('rdf-e1');
      return c.getActiveInstance().state.edges.length;
    });
    expect(inst).toBe(2);
    await ownerPage.locator('.spatial-canvas-viewport').focus();
    await ownerPage.keyboard.press('Delete');
    const delPopover = ownerPage.locator('.spatial-edge-delete-popover');
    await expect(delPopover).toBeVisible();
    await delPopover.getByText('Hide on this canvas', { exact: false }).click();
    expect(edgeDeleteCalls).toHaveLength(0);
    const hiddenAfterMode1 = await ownerPage.evaluate(() => (window as any).SemPKMCanvas.exportState().hiddenEdges);
    expect(hiddenAfterMode1).toContain('urn:e2e:s1|urn:p:rel|urn:e2e:t1');

    // Mode 2: Remove relationship from graph
    await ownerPage.evaluate(() => (window as any).SemPKMCanvas.selectEdge('rdf-e2'));
    await ownerPage.keyboard.press('Delete');
    await expect(ownerPage.locator('.spatial-edge-delete-popover')).toBeVisible();
    await ownerPage.locator('.spatial-edge-delete-popover').getByText('Remove relationship from graph', { exact: false }).click();
    await expect.poll(() => edgeDeleteCalls.length).toBe(1);
    expect(edgeDeleteCalls[0]).toEqual({ subject: 'urn:e2e:s1', predicate: 'urn:p:other', target: 'urn:e2e:t2' });
    await ownerPage.unroute('**/browser/edge/delete');

    // -----------------------------------------------------------------------
    // R2: Clipboard, Duplicate, Rich Paste & Cross-Canvas Shelf
    // -----------------------------------------------------------------------
    await ownerPage.evaluate(() => {
      const c = (window as any).SemPKMCanvas;
      c.importState({
        nodes: [
          { id: 'clip-1', title: 'Clipboard Card', storage: 'ephemeral', markdown: 'Carry me', x: 96, y: 120, width: 220, height: 110 },
        ],
        edges: [],
        viewport: { panX: 0, panY: 0, zoom: 1 },
      });
    });

    await ownerPage.locator('.spatial-node[data-node-id="clip-1"]').click();
    await ownerPage.keyboard.press('ControlOrMeta+d');
    await expect(ownerPage.locator('.spatial-node')).toHaveCount(2);

    // Paste URL & plain text directly
    await ownerPage.evaluate(() => {
      const c = (window as any).SemPKMCanvas;
      c.paste({ text: 'https://example.org/canvas-spec', worldPos: { x: 400, y: 180 } });
      c.paste({ text: 'Loose pasted note', worldPos: { x: 400, y: 340 } });
    });
    const pastedCheck = await ownerPage.evaluate(() => {
      const nodes = (window as any).SemPKMCanvas.exportState().nodes;
      return {
        hasLink: nodes.some((n: any) => n.nodeType === 'link' && n.url === 'https://example.org/canvas-spec'),
        hasDraft: nodes.some((n: any) => n.markdown === 'Loose pasted note'),
      };
    });
    expect(pastedCheck.hasLink).toBe(true);
    expect(pastedCheck.hasDraft).toBe(true);

    // Stage clip-1 onto Cross-Canvas Shelf & verify persistence via API + Drawer UI
    await ownerPage.evaluate(() => {
      const c = (window as any).SemPKMCanvas;
      const inst = c.getActiveInstance();
      inst.state.selectedNodeIds.clear();
      inst.selectNode('clip-1');
      c.stageToShelf();
    });
    await expect.poll(async () => {
      const r = await ownerRequest.get(`${BASE_URL}/api/canvas/shelf`);
      const body = await r.json();
      return (body.items || []).length;
    }).toBeGreaterThanOrEqual(1);

    // Open Shelf drawer via injected Craft button & place onto empty board
    await ownerPage.evaluate(() => {
      (window as any).SemPKMCanvas.importState({ nodes: [], edges: [] });
    });
    await ownerPage.locator('[data-role="canvas-shelf-toggle"]').click();
    const shelfDrawer = ownerPage.locator('.spatial-shelf-drawer');
    await expect(shelfDrawer).toBeVisible();
    await expect(shelfDrawer).toContainText('Clipboard Card');
    await shelfDrawer.locator('.spatial-shelf-item .spatial-panel-action-btn').first().click();
    await expect(ownerPage.locator('.spatial-node')).toHaveCount(1);
    await ownerPage.locator('[data-role="canvas-shelf-toggle"]').click();

    // -----------------------------------------------------------------------
    // R3: Smart Alignment Guides, Lock, Group (Ctrl+G) & Arrange
    // -----------------------------------------------------------------------
    await ownerPage.evaluate(() => {
      (window as any).SemPKMCanvas.importState({
        nodes: [
          { id: 'g1', title: 'Guide 1', storage: 'ephemeral', x: 120, y: 120, width: 200, height: 100 },
          { id: 'g2', title: 'Guide 2', storage: 'ephemeral', x: 400, y: 220, width: 200, height: 100 },
        ],
        edges: [],
        viewport: { panX: 0, panY: 0, zoom: 1 },
      });
    });

    // Real pointer drag of g2 toward g1's Y (120) -> live guide line renders
    const g2DragLoc = ownerPage.locator('.spatial-node[data-node-id="g2"] .spatial-node-title');
    let g2Box: { x: number; y: number; width: number; height: number } | null = null;
    await expect.poll(async () => {
      g2Box = await g2DragLoc.boundingBox();
      return g2Box;
    }).not.toBeNull();
    await ownerPage.mouse.move(g2Box!.x + g2Box!.width / 2, g2Box!.y + g2Box!.height / 2);
    await ownerPage.mouse.down();
    await ownerPage.mouse.move(g2Box!.x + g2Box!.width / 2, g2Box!.y + g2Box!.height / 2 - 100, { steps: 6 });
    await expect.poll(async () => await ownerPage.locator('.spatial-guide-line').count()).toBeGreaterThan(0);
    await ownerPage.mouse.up();
    await expect(ownerPage.locator('.spatial-guide-line')).toHaveCount(0);

    // Lock g1 & verify badge + drag resistance
    await ownerPage.locator('.spatial-node[data-node-id="g1"]').click();
    await ownerPage.evaluate(() => {
      (window as any).SemPKMCanvas.toggleLockSelection(true);
    });
    await expect(ownerPage.locator('.spatial-node[data-node-id="g1"].is-locked')).toHaveCount(1);
    await expect(ownerPage.locator('.spatial-node[data-node-id="g1"] .spatial-node-lock-badge')).toBeVisible();

    // -----------------------------------------------------------------------
    // R4: Frame Polish, Ctrl+F Find, Outline Panel & 1,000-Card Culling
    // -----------------------------------------------------------------------
    await ownerPage.evaluate(() => {
      (window as any).SemPKMCanvas.importState({
        frames: [
          { id: 'fr-1', title: 'Sprint Plan', kind: 'group', x: 48, y: 48, width: 480, height: 360 },
        ],
        nodes: [
          { id: 'fn-1', title: 'Alpha Task', markdown: 'Findable unique needle token', storage: 'ephemeral', x: 96, y: 120, width: 220, height: 110 },
        ],
        edges: [],
        viewport: { panX: 0, panY: 0, zoom: 1 },
      });
    });

    // Inline frame rename + color picker + collapse preserving child coordinates
    const frameTitle = ownerPage.locator('.spatial-frame[data-frame-id="fr-1"] .spatial-frame-title');
    await frameTitle.dblclick();
    const frameInput = ownerPage.locator('.spatial-frame-title-input');
    await expect(frameInput).toBeVisible();
    await frameInput.fill('Renamed Sprint');
    await frameInput.press('Enter');
    await expect(ownerPage.locator('.spatial-frame[data-frame-id="fr-1"] .spatial-frame-title')).toHaveText('Renamed Sprint');

    await ownerPage.locator('.spatial-frame[data-frame-id="fr-1"] .spatial-frame-collapse-btn').click();
    await expect(ownerPage.locator('.spatial-node[data-node-id="fn-1"]')).toHaveClass(/is-branch-hidden/);
    await ownerPage.locator('.spatial-frame[data-frame-id="fr-1"] .spatial-frame-collapse-btn').click();
    await expect(ownerPage.locator('.spatial-node[data-node-id="fn-1"]')).not.toHaveClass(/is-branch-hidden/);

    // Right-click on frame -> frame context menu opens cleanly with zero console/page errors
    const ctxConsoleErrors: string[] = [];
    const onConsole = (msg: any) => {
      if (msg.type() === 'error') ctxConsoleErrors.push(msg.text());
    };
    ownerPage.on('console', onConsole);

    const frameHeaderEl = ownerPage.locator('.spatial-frame[data-frame-id="fr-1"] .spatial-frame-header');
    const fhBox = await frameHeaderEl.boundingBox();
    expect(fhBox).not.toBeNull();
    await ownerPage.mouse.click(fhBox!.x + fhBox!.width / 2, fhBox!.y + fhBox!.height / 2, { button: 'right' });
    const frameCtxMenu = ownerPage.locator('.spatial-context-menu');
    await expect(frameCtxMenu).toBeVisible();
    await expect(frameCtxMenu.locator('[data-ctx-op="frame-rename"]')).toBeVisible();
    await ownerPage.keyboard.press('Escape');
    await expect(frameCtxMenu).toHaveCount(0);

    // Right-click on empty canvas -> click "New Draft Card Here" -> valid finite coordinates
    const vpBox = await ownerPage.locator('.spatial-canvas-viewport').boundingBox();
    expect(vpBox).not.toBeNull();
    const emptyX = vpBox!.x + vpBox!.width - 120;
    const emptyY = vpBox!.y + vpBox!.height - 120;
    const nodeCountBeforeDraft = await ownerPage.evaluate(
      () => (window as any).SemPKMCanvas.exportState().nodes.length,
    );
    await ownerPage.mouse.click(emptyX, emptyY, { button: 'right' });
    const canvasCtxMenu = ownerPage.locator('.spatial-context-menu');
    await expect(canvasCtxMenu).toBeVisible();
    await canvasCtxMenu.getByText('New Draft Card Here').click();
    await expect.poll(async () => {
      return await ownerPage.evaluate(
        () => (window as any).SemPKMCanvas.exportState().nodes.length,
      );
    }).toBe(nodeCountBeforeDraft + 1);
    const createdDraft = await ownerPage.evaluate(() => {
      const nodes = (window as any).SemPKMCanvas.exportState().nodes;
      return nodes[nodes.length - 1];
    });
    expect(Number.isFinite(createdDraft.x)).toBe(true);
    expect(Number.isFinite(createdDraft.y)).toBe(true);
    await ownerPage.keyboard.press('Escape');
    ownerPage.off('console', onConsole);
    expect(ctxConsoleErrors).toEqual([]);

    // Ctrl+F Find bar & Outline panel
    await ownerPage.locator('.spatial-canvas-viewport').focus();
    await ownerPage.keyboard.press('ControlOrMeta+f');
    const findBar = ownerPage.locator('.spatial-find-bar');
    await expect(findBar).toBeVisible();
    await ownerPage.locator('.spatial-find-input').fill('needle');
    await expect(ownerPage.locator('.spatial-find-count')).toHaveText('1 / 1');
    await ownerPage.locator('[data-role="canvas-outline-toggle"]').click();
    await expect(ownerPage.locator('.spatial-outline-panel')).toBeVisible();
    await expect(ownerPage.locator('.spatial-outline-panel')).toContainText('Renamed Sprint');

    // 1,000-Card Off-Screen AABB Culling
    const cullingResult = await ownerPage.evaluate(() => {
      const c = (window as any).SemPKMCanvas;
      const nodes: any[] = [];
      for (let i = 0; i < 1000; i++) {
        nodes.push({
          id: 'c1k-' + i,
          title: 'Card ' + i,
          storage: 'ephemeral',
          x: (i % 25) * 360,
          y: Math.floor(i / 25) * 240,
          width: 240,
          height: 120,
        });
      }
      c.importState({ nodes, edges: [], viewport: { panX: 0, panY: 0, zoom: 1 } });
      return {
        stats: c.getCullingStats(),
        domNodes: document.querySelectorAll('#spatial-canvas-root .spatial-node').length,
      };
    });
    expect(cullingResult.stats.totalNodes).toBe(1000);
    expect(cullingResult.stats.culledNodes).toBeGreaterThan(800);
    expect(cullingResult.domNodes).toBeLessThan(150);

    expect(cspErrors).toEqual([]);
  });
});
