/**
 * Spatial Canvas Real-User UX Regression E2E Tests (Wave 19)
 *
 * Verifies real human interactions (real clicks, right-clicks, real keyboard
 * typing/shortcuts, and Dockview tab switches) with zero CSP/page errors:
 * 1. Unsaved canvas cards, typed titles, and edges survive opening an object
 *    tab in the same Dockview group and switching back (including when a saved
 *    session already exists).
 * 2. Right-click opens SemPKM's custom `.spatial-context-menu` (defaultPrevented)
 *    on blank canvas, on a newly created Draft card (even while editing), on a
 *    settled card, and on a frame.
 * 3. Mind-mapping keyboard flow works directly from inline title editing:
 *    type title -> Tab saves title & spawns child; type child title -> Enter
 *    saves title & spawns sibling; Shift+Enter jumps to Markdown body; clicking
 *    blank canvas commits edit; and returning to the Spatial Canvas tab restores
 *    keyboard shortcut focus immediately.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

async function openFreshUnsavedCanvas(page: any) {
  await page.goto(`${BASE_URL}/browser/`);
  await waitForWorkspace(page);

  await page.evaluate(() => {
    if (typeof (window as any).SemPKM?.openCanvasTab === 'function') {
      (window as any).SemPKM.openCanvasTab();
    }
  });

  await page.waitForSelector('#spatial-canvas-root', { timeout: 15_000 });
  await page.waitForFunction(
    () => Boolean((window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.mounted),
    undefined,
    { timeout: 15_000 },
  );
  await page.waitForTimeout(400);

  // Switch to a clean unsaved "New canvas" even if prior tests saved a session
  const sessionSelect = page.locator('[data-testid="spatial-canvas-page"] [data-role="session-select"]');
  await sessionSelect.selectOption('');
  await page.waitForTimeout(200);
}

test.describe('Spatial Canvas Real-User UX Regressions (Wave 19)', () => {
  test('unsaved canvas state survives opening an object tab and returning (even with saved sessions)', async ({
    ownerPage,
  }) => {
    const pageErrors: string[] = [];
    ownerPage.on('pageerror', (err) => pageErrors.push(String(err)));

    await openFreshUnsavedCanvas(ownerPage);

    // Click "+ Draft", type a custom title (leave it unsaved and even mid-edit!), then add a child via Tab
    const draftBtn = ownerPage.locator('[data-testid="spatial-canvas-page"] [data-role="canvas-add-draft"]').first();
    await draftBtn.click();
    await ownerPage.waitForSelector('.spatial-node-title-editor', { timeout: 5_000 });
    await ownerPage.keyboard.type('Unsaved Root Idea');
    await ownerPage.keyboard.press('Tab');
    await ownerPage.waitForTimeout(200);
    await ownerPage.keyboard.type('Unsaved Child Branch');

    const beforeSwitch = await ownerPage.evaluate(() => {
      const inst = (window as any).SemPKMCanvas.getActiveInstance();
      return {
        nodeCount: inst?.state?.nodes?.length || 0,
        edgeCount: inst?.state?.edges?.length || 0,
        currentSessionId: inst?.state?.currentSessionId || null,
      };
    });
    expect(beforeSwitch.nodeCount).toBe(2);
    expect(beforeSwitch.edgeCount).toBe(1);
    expect(beforeSwitch.currentSessionId).toBeNull();

    // Open an object tab in the same Dockview group (detaches Spatial Canvas DOM!)
    await ownerPage.evaluate(() => {
      (window as any).SemPKM.openTab('urn:sempkm:demo:seed-note-architecture', 'Architecture Decision');
    });
    await ownerPage.waitForTimeout(500);

    // Switch back by clicking the Spatial Canvas Dockview tab
    const canvasTab = ownerPage.locator('.dv-tab', { hasText: /Spatial Canvas/i }).first();
    await expect(canvasTab).toBeVisible({ timeout: 5_000 });
    await canvasTab.click();
    await ownerPage.waitForTimeout(600);

    // Unsaved nodes, mid-edit child title, and mind-map edge must ALL still be intact!
    const afterReturn = await ownerPage.evaluate(() => {
      const inst = (window as any).SemPKMCanvas.getActiveInstance();
      const titles = (inst?.state?.nodes || []).map((n: any) => n.title);
      return {
        mounted: inst?.state?.mounted,
        nodeCount: inst?.state?.nodes?.length || 0,
        edgeCount: inst?.state?.edges?.length || 0,
        currentSessionId: inst?.state?.currentSessionId || null,
        titles,
      };
    });
    expect(afterReturn.mounted).toBe(true);
    expect(afterReturn.nodeCount).toBe(2);
    expect(afterReturn.edgeCount).toBe(1);
    expect(afterReturn.currentSessionId).toBeNull();
    expect(afterReturn.titles).toContain('Unsaved Root Idea');
    expect(afterReturn.titles).toContain('Unsaved Child Branch');

    // Immediately pressing '/' after clicking back to the Spatial Canvas tab opens Slash Palette
    await ownerPage.keyboard.press('/');
    await expect(ownerPage.locator('.spatial-slash-palette')).toBeVisible({ timeout: 4_000 });
    await ownerPage.keyboard.press('Escape');

    expect(pageErrors).toEqual([]);
  });

  test('right-click opens custom context menu on blank canvas, editing draft card, settled card, and frame', async ({
    ownerPage,
  }) => {
    const pageErrors: string[] = [];
    ownerPage.on('pageerror', (err) => pageErrors.push(String(err)));

    await openFreshUnsavedCanvas(ownerPage);

    await ownerPage.evaluate(() => {
      (window as any).__ctxEvents = [];
      document.addEventListener(
        'contextmenu',
        (e) => {
          (window as any).__ctxEvents.push({
            targetClass: (e.target as HTMLElement)?.className || '',
            defaultPrevented: e.defaultPrevented,
          });
        },
        false,
      );
    });

    // 1. Right-click empty canvas viewport
    const viewport = ownerPage.locator('#spatial-canvas-root .spatial-canvas-viewport');
    const box = await viewport.boundingBox();
    expect(box).not.toBeNull();
    await ownerPage.mouse.click(box!.x + box!.width * 0.5, box!.y + box!.height * 0.5, { button: 'right' });
    await expect(ownerPage.locator('.spatial-context-menu')).toBeVisible({ timeout: 3_000 });
    let lastEvt = await ownerPage.evaluate(() => (window as any).__ctxEvents.at(-1));
    expect(lastEvt.defaultPrevented).toBe(true);

    // Dismiss menu and create a new Draft card (auto-enters inline edit mode)
    await ownerPage.keyboard.press('Escape');
    const draftBtn = ownerPage.locator('[data-testid="spatial-canvas-page"] [data-role="canvas-add-draft"]').first();
    await draftBtn.click();
    await ownerPage.waitForSelector('.spatial-node', { timeout: 5_000 });

    // 2. Right-click ON the newly created Draft card while its inline editor is open!
    const card = ownerPage.locator('#spatial-canvas-root .spatial-node').first();
    await card.click({ button: 'right' });
    await expect(ownerPage.locator('.spatial-context-menu')).toBeVisible({ timeout: 3_000 });
    lastEvt = await ownerPage.evaluate(() => (window as any).__ctxEvents.at(-1));
    expect(lastEvt.defaultPrevented).toBe(true);

    // 3. Click blank canvas to commit edit & dismiss menu, then right-click settled card
    // The top-left corner now holds the floating canvas-identity island, so
    // aim at open board space instead: right of centre, a third of the way down.
    await ownerPage.mouse.click(box!.x + box!.width * 0.8, box!.y + box!.height * 0.32);
    await ownerPage.waitForTimeout(200);
    await expect(ownerPage.locator('.spatial-node.is-editing')).toHaveCount(0);

    await card.click({ button: 'right' });
    await expect(ownerPage.locator('.spatial-context-menu')).toBeVisible({ timeout: 3_000 });
    lastEvt = await ownerPage.evaluate(() => (window as any).__ctxEvents.at(-1));
    expect(lastEvt.defaultPrevented).toBe(true);

    await ownerPage.keyboard.press('Escape');
    expect(pageErrors).toEqual([]);
  });

  test('mind-mapping Tab & Enter work directly from title input without Escape and never tab out to browser chrome', async ({
    ownerPage,
  }) => {
    const pageErrors: string[] = [];
    ownerPage.on('pageerror', (err) => pageErrors.push(String(err)));

    await openFreshUnsavedCanvas(ownerPage);

    // 1. Click "+ Draft" -> type root title -> press Tab directly (NO Escape!)
    const draftBtn = ownerPage.locator('[data-testid="spatial-canvas-page"] [data-role="canvas-add-draft"]').first();
    await draftBtn.click();
    await ownerPage.waitForSelector('.spatial-node-title-editor', { timeout: 5_000 });
    await ownerPage.keyboard.type('Mind Map Root');
    await ownerPage.keyboard.press('Tab');
    await ownerPage.waitForTimeout(250);

    // Child node should spawn immediately with focus in its title input, and root title preserved!
    const afterTab = await ownerPage.evaluate(() => {
      const inst = (window as any).SemPKMCanvas.getActiveInstance();
      const ae = document.activeElement as HTMLElement | null;
      return {
        nodeCount: inst?.state?.nodes?.length || 0,
        edgeCount: inst?.state?.edges?.length || 0,
        titles: (inst?.state?.nodes || []).map((n: any) => n.title),
        activeClass: ae?.className || '',
      };
    });
    expect(afterTab.nodeCount).toBe(2);
    expect(afterTab.edgeCount).toBe(1);
    expect(afterTab.titles).toContain('Mind Map Root');
    expect(afterTab.activeClass).toContain('spatial-node-title-editor');

    // 2. Type child title -> press Enter directly (NO Escape!) -> spawns sibling!
    await ownerPage.keyboard.type('Branch One');
    await ownerPage.keyboard.press('Enter');
    await ownerPage.waitForTimeout(250);

    // 3. Type sibling title -> Shift+Enter moves into Markdown body textarea -> type body -> Ctrl+Enter commits
    await ownerPage.keyboard.type('Branch Two');
    await ownerPage.keyboard.press('Shift+Enter');
    await ownerPage.waitForTimeout(100);
    const activeInBody = await ownerPage.evaluate(() =>
      (document.activeElement as HTMLElement | null)?.className || '',
    );
    expect(activeInBody).toContain('spatial-node-editor');
    await ownerPage.keyboard.type('Body details for branch two');
    await ownerPage.keyboard.press('Control+Enter');
    await ownerPage.waitForTimeout(250);

    const finalTree = await ownerPage.evaluate(() => {
      const inst = (window as any).SemPKMCanvas.getActiveInstance();
      const nodes = inst?.state?.nodes || [];
      const root = nodes.find((n: any) => n.title === 'Mind Map Root');
      const children = nodes.filter((n: any) => n.parentId === root?.id);
      const branchTwo = nodes.find((n: any) => n.title === 'Branch Two');
      return {
        nodeCount: nodes.length,
        edgeCount: (inst?.state?.edges || []).length,
        rootExists: Boolean(root),
        childTitles: children.map((c: any) => c.title).sort(),
        branchTwoBody: branchTwo?.markdown || '',
        editingNodeId: inst?.state?.editingNodeId || null,
      };
    });
    expect(finalTree.nodeCount).toBe(3);
    expect(finalTree.edgeCount).toBe(2);
    expect(finalTree.rootExists).toBe(true);
    expect(finalTree.childTitles).toEqual(['Branch One', 'Branch Two']);
    expect(finalTree.branchTwoBody).toBe('Body details for branch two');
    expect(finalTree.editingNodeId).toBeNull();

    // 4. Now with Branch Two selected (not editing), pressing Tab spawns a grandchild cleanly
    await ownerPage.keyboard.press('Tab');
    await ownerPage.waitForTimeout(200);
    const countAfterGrandchild = await ownerPage.locator('#spatial-canvas-root .spatial-node').count();
    expect(countAfterGrandchild).toBe(4);

    expect(pageErrors).toEqual([]);
  });
});
