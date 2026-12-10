/**
 * Spatial Canvas v3.0 Hardening E2E Tests (`canvas-v3-0-hardening`)
 *
 * Verifies live browser & API behavior for:
 * - Two-tab 409 Conflict guard & autosave pill `Conflict` state
 * - JSON Canvas 1.0 import/export fidelity (file/image/link, colors, annotation edges)
 * - Node & frame color rendering (presets "1"-"6" & #RRGGBB hex)
 * - Input ergonomics: two-finger wheel-pan vs Ctrl+wheel zoom, right-click pan guard,
 *   and multi-select arrow-key nudging (Arrow=24, Shift+Arrow=120, Alt+Arrow=1)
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

test.describe('Spatial Canvas v3.0 Hardening', () => {
  test('409 conflict guard, color/rich-node rendering, JSON Canvas round-trip, and input ergonomics', async ({
    ownerPage,
    ownerRequest,
  }) => {
    await openCanvas(ownerPage);

    // -------------------------------------------------------------------------
    // 1. Two-Tab Optimistic Concurrency (409 Conflict Guard)
    // -------------------------------------------------------------------------
    const createResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: { name: 'E2E Revision Guard Session' },
    });
    expect(createResp.status()).toBe(200);
    const createdSession = await createResp.json();
    expect(createdSession.revision).toBe(1);
    const revSessionId: string = createdSession.session_id;

    // Tab A (ownerPage) loads the session at revision 1
    await ownerPage.evaluate(async (sid: string) => {
      await (window as any).SemPKMCanvas.loadSession(sid);
    }, revSessionId);

    const revLoaded = await ownerPage.evaluate(
      () => (window as any).SemPKMCanvas.getActiveInstance().state.revision,
    );
    expect(revLoaded).toBe(1);

    // Simulate Tab B saving concurrently with revision 1 -> succeeds at revision 2
    const tabBSave = await ownerRequest.put(`${BASE_URL}/api/canvas/${revSessionId}`, {
      data: {
        revision: 1,
        document: {
          nodes: [{ id: 'tab-b-node', title: 'From Tab B', nodeType: 'draft', x: 120, y: 120 }],
          edges: [],
        },
      },
    });
    expect(tabBSave.status()).toBe(200);
    const tabBBody = await tabBSave.json();
    expect(tabBBody.revision).toBe(2);

    // Now Tab A edits locally (still holding revision 1) and saves -> must hit 409 Conflict
    await ownerPage.evaluate(async () => {
      const canvas = (window as any).SemPKMCanvas;
      canvas.importState({
        nodes: [{ id: 'tab-a-node', title: 'From Tab A', nodeType: 'draft', x: 240, y: 120 }],
        edges: [],
      });
      await canvas.save();
    });

    const conflictPill = ownerPage.locator('[data-role="autosave-pill"]');
    await expect(conflictPill).toHaveAttribute('data-status', 'conflict');
    await expect(conflictPill).toHaveText('Conflict');

    // Verify server still preserves Tab B's state at revision 2 (no silent overwrite)
    const verifyServerResp = await ownerRequest.get(`${BASE_URL}/api/canvas/${revSessionId}`);
    expect(verifyServerResp.status()).toBe(200);
    const verifyServer = await verifyServerResp.json();
    expect(verifyServer.revision).toBe(2);
    expect(verifyServer.document.nodes[0].id).toBe('tab-b-node');

    // Cleanup revision test session
    await ownerRequest.delete(`${BASE_URL}/api/canvas/sessions/${revSessionId}`);

    // -------------------------------------------------------------------------
    // 2. JSON Canvas 1.0 Import/Export Fidelity + Node & Frame Color Rendering
    // -------------------------------------------------------------------------
    const importResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions/import-jsoncanvas`, {
      data: {
        name: 'E2E JSON Canvas Fidelity',
        jsonCanvas: {
          nodes: [
            {
              id: 'jc-group',
              type: 'group',
              label: 'Color Frame',
              x: 0,
              y: 0,
              width: 900,
              height: 420,
              color: '#2266aa',
            },
            {
              id: 'jc-preset',
              type: 'text',
              text: 'Preset Color Card',
              x: 48,
              y: 48,
              width: 220,
              height: 120,
              color: '1',
            },
            {
              id: 'jc-file',
              type: 'file',
              file: 'notes/design.md',
              subpath: '#intro',
              x: 312,
              y: 48,
              width: 240,
              height: 120,
            },
            {
              id: 'jc-img',
              type: 'file',
              file: '/static/img/logo.png',
              x: 48,
              y: 216,
              width: 240,
              height: 140,
            },
            {
              id: 'jc-link',
              type: 'link',
              url: 'https://sempkm.org/guide',
              x: 312,
              y: 216,
              width: 240,
              height: 120,
            },
          ],
          edges: [
            {
              id: 'jc-edge-1',
              fromNode: 'jc-preset',
              toNode: 'jc-file',
              fromSide: 'right',
              toSide: 'left',
              fromEnd: 'none',
              toEnd: 'arrow',
              color: '4',
              label: 'documents',
            },
          ],
        },
      },
    });
    expect(importResp.status()).toBe(200);
    const importedSession = await importResp.json();
    const jcSessionId: string = importedSession.session_id;

    await ownerPage.evaluate(async (sid: string) => {
      await (window as any).SemPKMCanvas.loadSession(sid);
    }, jcSessionId);

    const presetNode = ownerPage.locator('.spatial-node[data-node-id="jc-preset"]');
    await expect(presetNode).toHaveClass(/has-node-color/);
    await expect(presetNode).toHaveAttribute('data-node-color', '1');
    const presetNodeVar = await presetNode.evaluate((el) => el.style.getPropertyValue('--node-color'));
    expect(presetNodeVar).toBe('var(--canvas-color-1)');

    const colorFrame = ownerPage.locator('.spatial-frame[data-frame-id="jc-group"]');
    await expect(colorFrame).toHaveClass(/has-frame-color/);
    const frameVar = await colorFrame.evaluate((el) => el.style.getPropertyValue('--frame-color'));
    expect(frameVar).toBe('#2266aa');

    await expect(ownerPage.locator('.spatial-node[data-node-id="jc-file"] .spatial-node-file-pill')).toBeVisible();
    await expect(ownerPage.locator('.spatial-node[data-node-id="jc-img"] .spatial-node-image')).toBeVisible();
    await expect(ownerPage.locator('.spatial-node[data-node-id="jc-link"] a[href="https://sempkm.org/guide"]')).toBeVisible();
    await expect(ownerPage.locator('.spatial-edge-line.spatial-edge-annotation')).toHaveCount(1);

    // Export back from server and confirm lossless metadata + strict color normalization
    const exportResp = await ownerRequest.get(
      `${BASE_URL}/api/canvas/sessions/${jcSessionId}/export-jsoncanvas`,
    );
    expect(exportResp.status()).toBe(200);
    const exportedJc = await exportResp.json();
    const expById = Object.fromEntries(exportedJc.nodes.map((n: any) => [n.id, n]));
    expect(expById['jc-preset'].color).toBe('1');
    expect(expById['jc-group'].color).toBe('#2266aa');
    expect(expById['jc-file'].type).toBe('file');
    expect(expById['jc-file'].file).toBe('notes/design.md');
    expect(expById['jc-file'].subpath).toBe('#intro');
    expect(expById['jc-link'].type).toBe('link');
    expect(expById['jc-link'].url).toBe('https://sempkm.org/guide');
    expect(exportedJc.edges[0].fromSide).toBe('right');
    expect(exportedJc.edges[0].toSide).toBe('left');
    expect(exportedJc.edges[0].color).toBe('4');

    await ownerRequest.delete(`${BASE_URL}/api/canvas/sessions/${jcSessionId}`);

    // -------------------------------------------------------------------------
    // 3. Input Ergonomics: Wheel-Pan vs Ctrl+Zoom, Right-Click Guard, Multi-Select Nudge
    // -------------------------------------------------------------------------
    await ownerPage.evaluate(() => {
      (window as any).SemPKMCanvas.importState({
        nodes: [
          { id: 'erg-1', title: 'Card 1', nodeType: 'draft', x: 120, y: 120 },
          { id: 'erg-2', title: 'Card 2', nodeType: 'draft', x: 408, y: 120 },
        ],
        edges: [],
        viewport: { x: 0, y: 0, zoom: 1 },
      });
    });

    const viewportBox = await ownerPage.locator('.spatial-canvas-viewport').boundingBox();
    expect(viewportBox).not.toBeNull();
    const emptyX = viewportBox!.x + viewportBox!.width - 40;
    const emptyY = viewportBox!.y + viewportBox!.height - 40;

    // Two-finger wheel pans without zooming
    await ownerPage.mouse.move(emptyX, emptyY);
    const beforeWheel = await ownerPage.evaluate(() => {
      const s = (window as any).SemPKMCanvas.getActiveInstance().state;
      return { tx: s.translateX, ty: s.translateY, scale: s.scale };
    });
    await ownerPage.mouse.wheel(40, 30);
    const afterWheelPan = await ownerPage.evaluate(() => {
      const s = (window as any).SemPKMCanvas.getActiveInstance().state;
      return { tx: s.translateX, ty: s.translateY, scale: s.scale };
    });
    expect(afterWheelPan.tx).toBeLessThan(beforeWheel.tx);
    expect(afterWheelPan.ty).toBeLessThan(beforeWheel.ty);
    expect(afterWheelPan.scale).toBe(beforeWheel.scale);

    // Ctrl + wheel zooms
    await ownerPage.keyboard.down('Control');
    await ownerPage.mouse.wheel(0, -120);
    await ownerPage.keyboard.up('Control');
    const afterCtrlZoom = await ownerPage.evaluate(() => {
      const s = (window as any).SemPKMCanvas.getActiveInstance().state;
      return { scale: s.scale };
    });
    expect(afterCtrlZoom.scale).toBeGreaterThan(afterWheelPan.scale);

    // Right-click pointerdown does NOT start panning
    await ownerPage.mouse.move(emptyX, emptyY);
    await ownerPage.mouse.down({ button: 'right' });
    const rightClickState = await ownerPage.evaluate(() => {
      const s = (window as any).SemPKMCanvas.getActiveInstance().state;
      const vp = document.querySelector('.spatial-canvas-viewport');
      return {
        isPanning: s.isPanning,
        hasPanningClass: vp ? vp.classList.contains('is-panning') : false,
      };
    });
    await ownerPage.mouse.up({ button: 'right' });
    expect(rightClickState.isPanning).toBe(false);
    expect(rightClickState.hasPanningClass).toBe(false);

    // Multi-select arrow-key nudging moves all selected cards together
    await ownerPage.evaluate(() => {
      const s = (window as any).SemPKMCanvas.getActiveInstance().state;
      s.selectedNodeId = 'erg-1';
      s.selectedNodeIds.clear();
      s.selectedNodeIds.add('erg-1');
      s.selectedNodeIds.add('erg-2');
      (document.querySelector('.spatial-canvas-viewport') as HTMLElement)?.focus();
    });

    await ownerPage.keyboard.press('ArrowRight');
    await ownerPage.keyboard.press('Shift+ArrowDown');
    await ownerPage.keyboard.press('Alt+ArrowLeft');

    const nudgedPositions = await ownerPage.evaluate(() => {
      const exported = (window as any).SemPKMCanvas.exportState();
      const byId = Object.fromEntries(exported.nodes.map((n: any) => [n.id, n]));
      return {
        erg1: { x: byId['erg-1'].x, y: byId['erg-1'].y },
        erg2: { x: byId['erg-2'].x, y: byId['erg-2'].y },
      };
    });
    expect(nudgedPositions.erg1).toEqual({ x: 143, y: 240 });
    expect(nudgedPositions.erg2).toEqual({ x: 431, y: 240 });
  });
});
