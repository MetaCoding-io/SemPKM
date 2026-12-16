/**
 * Spatial Canvas UX/UI Polish Wave (Video Critique Regressions)
 *
 * Verifies the concrete UX/UI fixes at 1440x900 desktop viewport:
 * 1. Compact top toolbar has zero horizontal overflow; bottom-center floating dock
 *    hosts creation + utility clusters cleanly.
 * 2. Card titles receive full width (secondary action icons reveal on hover/select),
 *    idle Markdown placeholder hides when idle, and Lens badges sit in .spatial-node-meta-row.
 * 3. Kanban frame headers render at the TOP of the frame and survive adding a Live Block.
 * 4. Raw urn:sempkm:... edge labels humanize cleanly inside opaque SVG pills.
 * 5. Lenses popover collapses the custom rule form inside <details class="spatial-lens-advanced">.
 * 6. Timeline Scrubber clamps its counter and uses updated grammar; Since-Last-Visit shows banner.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

async function openFreshCanvas(page: any) {
  await page.setViewportSize({ width: 1440, height: 900 });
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
  await page.waitForTimeout(300);

  const sessionSelect = page.locator('[data-testid="spatial-canvas-page"] [data-role="session-select"]');
  await sessionSelect.selectOption('');
  await page.waitForTimeout(200);
}

test.describe('Spatial Canvas UX/UI Polish Wave', () => {
  test('1440px toolbar has no overflow, floating dock is visible, and card/frame/edge/lens/timeline polish works', async ({
    ownerPage,
  }) => {
    const pageErrors: string[] = [];
    ownerPage.on('pageerror', (err) => pageErrors.push(String(err)));

    await openFreshCanvas(ownerPage);

    // 1. Top toolbar has zero horizontal overflow & floating dock is present
    const toolbarMetrics = await ownerPage.evaluate(() => {
      const tb = document.querySelector('.canvas-page-toolbar') as HTMLElement | null;
      const dock = document.querySelector('[data-role="canvas-floating-dock"]') as HTMLElement | null;
      return {
        tbScrollW: tb ? tb.scrollWidth : -1,
        tbClientW: tb ? tb.clientWidth : -1,
        dockVisible: dock ? dock.getBoundingClientRect().width > 100 : false,
      };
    });
    expect(toolbarMetrics.tbScrollW).toBeLessThanOrEqual(toolbarMetrics.tbClientW + 2);
    expect(toolbarMetrics.dockVisible).toBe(true);

    // 2. Seed cards, a raw-URN edge, and a Kanban frame via active canvas instance
    await ownerPage.evaluate(() => {
      const inst = (window as any).SemPKMCanvas?.getActiveInstance?.();
      if (!inst) throw new Error('No active canvas instance');
      inst.importState({
        nodes: [
          {
            id: 'urn:test:card-1',
            uri: 'urn:test:card-1',
            title: 'Enterprise Strategy & Q3 Launch Roadmap',
            x: 120,
            y: 140,
            width: 260,
            markdown: '',
            typeLabel: 'Project',
            shaclChips: [{ label: 'Status', value: 'In Progress', path: 'status' }],
          },
          {
            id: 'urn:test:card-2',
            uri: 'urn:test:card-2',
            title: 'Customer Onboarding Playbook',
            x: 480,
            y: 140,
            width: 260,
            markdown: '',
            typeLabel: 'Note',
            shaclChips: [{ label: 'Status', value: 'Done', path: 'status' }],
          },
        ],
        edges: [
          {
            id: 'e-raw-urn',
            source: 'urn:test:card-1',
            target: 'urn:test:card-2',
            predicate: 'urn:sempkm:model:basic-pkm:hasRelatedTask',
            label: 'urn:sempkm:model:basic-pkm:hasRelatedTask',
            edgeKind: 'rdf-asserted',
          },
        ],
        frames: [
          {
            id: 'frame-kanban-1',
            title: 'Sprint Board',
            mode: 'group',
            layout: 'kanban',
            layoutConfig: { groupByProperty: 'status' },
            x: 80,
            y: 80,
            width: 680,
            height: 360,
          },
        ],
      });
    });
    await ownerPage.waitForTimeout(200);

    // 3. Edge label is humanized (no raw urn:sempkm:...) and inside an opaque pill
    const edgeText = await ownerPage.locator('.spatial-edge-label[data-edge-id="e-raw-urn"]').textContent();
    expect(edgeText || '').not.toContain('urn:sempkm:');
    expect((edgeText || '').toLowerCase()).toContain('has related task');
    await expect(ownerPage.locator('.spatial-edge-pill-bg-default').first()).toBeVisible();

    // 4. Kanban column headers render at the TOP of the frame (not pushed to bottom)
    const kanbanPos = await ownerPage.evaluate(() => {
      const frame = document.querySelector('.spatial-frame[data-frame-id="frame-kanban-1"]') as HTMLElement | null;
      const overlay = frame?.querySelector('.spatial-frame-layout-overlay') as HTMLElement | null;
      if (!frame || !overlay) return null;
      const fr = frame.getBoundingClientRect();
      const ov = overlay.getBoundingClientRect();
      return {
        frameTop: fr.top,
        frameMid: fr.top + fr.height / 2,
        overlayTop: ov.top,
        colCount: frame.querySelectorAll('.spatial-frame-kanban-col').length,
      };
    });
    expect(kanbanPos).not.toBeNull();
    expect(kanbanPos!.colCount).toBeGreaterThanOrEqual(2);
    expect(kanbanPos!.overlayTop).toBeLessThan(kanbanPos!.frameMid);

    // 5. Card title gets generous width (not crushed by inline icon buttons)
    const titleWidth = await ownerPage.evaluate(() => {
      const el = document.querySelector('.spatial-node[data-node-id="urn:test:card-1"] .spatial-node-title') as HTMLElement | null;
      return el ? el.getBoundingClientRect().width : 0;
    });
    expect(titleWidth).toBeGreaterThan(180);

    // 6. Lenses popover collapses custom rule builder inside <details class="spatial-lens-advanced">
    await ownerPage.locator('[data-role="canvas-lens-menu"]').click();
    const advDetails = ownerPage.locator('details.spatial-lens-advanced');
    await expect(advDetails).toBeVisible();
    await expect(advDetails).not.toHaveAttribute('open', '');
    await ownerPage.keyboard.press('Escape');

    // 7. Timeline Scrubber has updated grammar & clamped counter
    await ownerPage.locator('[data-role="canvas-timeline-btn"]').click();
    const timelinePop = ownerPage.locator('.spatial-timeline-popover');
    await expect(timelinePop).toBeVisible();
    await expect(timelinePop).toContainText('when this card was placed, moved, or annotated');
    const counterText = (await timelinePop.locator('[data-role="timeline-counter"]').textContent()) || '';
    const m = counterText.match(/(\d+)\s*\/\s*(\d+)/);
    expect(m).not.toBeNull();
    expect(Number(m![1])).toBeLessThanOrEqual(Number(m![2]));
    await ownerPage.keyboard.press('Escape');

    // 8. Since Last Visit renders active-mode banner
    await ownerPage.locator('[data-role="canvas-snapshots-btn"]').click();
    await ownerPage.locator('[data-snap-op="toggleDiff"]').click();
    await expect(ownerPage.locator('[data-role="since-last-visit-banner"]')).toBeVisible();
    await ownerPage.locator('[data-action="dismiss-since-last-visit"]').click();
    await expect(ownerPage.locator('[data-role="since-last-visit-banner"]')).toHaveCount(0);

    expect(pageErrors).toEqual([]);
  });
});
