/**
 * Wave 7 Views & Graph E2E Tests (GH #96, GH #97)
 *
 * Covers:
 * - GH #96 / TOUR #43: Graph View legibility (side labels with text halos,
 *   Explorer-matching node colors, hover/select edge labels, auto-fit on load)
 *   and aligned two-column node hover popover with hairline row dividers.
 * - GH #96: Claims / Evidence Argument Layout mode (Paper -> Claim -> Support /
 *   Refute Evidence layered hierarchy + distinct support vs refute styling).
 * - GH #97 / TOUR #56: Clicking a Timeline/Gantt bar opens the object tab and
 *   refreshes the right Details pane.
 * - GH #97 / TOUR #60: Map View renders real pins out of the box for basic-pkm
 *   Event seed coordinates (wgs84:lat / wgs84:long).
 */
import { test, expect } from '../../fixtures/auth';
import { waitForIdle, waitForWorkspace } from '../../helpers/wait-for';
import { openGenericViewTab, openViewTab } from '../../helpers/dockview';

const BASE_URL = process.env.TEST_BASE_URL || 'http://localhost:4020';
const BPKM = 'urn:sempkm:model:basic-pkm:';
const RES = 'urn:sempkm:model:research:';

test.describe('Wave 7 Views & Graph Polish (GH #96, GH #97)', () => {
  test('Graph legibility, Explorer colors, hover edge labels, auto-fit & #43 popover alignment', async ({
    ownerPage,
  }) => {
    const cspViolations: string[] = [];
    ownerPage.on('securitypolicyviolation', (e) => {
      cspViolations.push(`${e.violatedDirective}: ${e.blockedURI}`);
    });

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await openGenericViewTab(ownerPage, 'graph', '#cy-container', '', '', 25_000, 'visible');

    // Wait for Cytoscape instance and initial layout/fit to settle
    await ownerPage.waitForFunction(() => {
      const cy = (window as any).SemPKM?._sempkmGraph;
      return Boolean(cy && cy.nodes().length > 0 && cy.edges().length > 0);
    }, undefined, { timeout: 20_000 });
    await ownerPage.waitForTimeout(700);

    // 1. Check legibility styles: side labels + halos, hidden resting edge labels, Explorer colors, auto-fit
    const graphMetrics = await ownerPage.evaluate(() => {
      const cy = (window as any).SemPKM._sempkmGraph;
      const icons = (window as any).SemPKM._sempkmIcons || {};
      const node = cy.nodes().first();
      const edge = cy.edges().first();

      // Find a node whose type exists in icons.tree or icons.graph with non-var color
      let colorMatchOk = true;
      let checkedColorCount = 0;
      cy.nodes().forEach((n: any) => {
        const t = n.data('type');
        const entry = icons.graph?.[t] || icons.tree?.[t];
        if (entry && entry.color && !String(entry.color).startsWith('var(')) {
          checkedColorCount++;
          const expected = entry.color.toLowerCase();
          const actual = String(n.style('background-color')).toLowerCase();
          // Cytoscape normalizes hex to rgb(...) in computed style; convert expected hex -> rgb
          if (expected.startsWith('#') && expected.length === 7) {
            const r = parseInt(expected.slice(1, 3), 16);
            const g = parseInt(expected.slice(3, 5), 16);
            const b = parseInt(expected.slice(5, 7), 16);
            const expectedRgb = `rgb(${r},${g},${b})`;
            if (actual.replace(/\s+/g, '') !== expectedRgb) {
              colorMatchOk = false;
            }
          }
        }
      });

      const restEdgeLabel = edge.style('label');
      edge.addClass('hovered');
      const hoverEdgeLabel = edge.style('label');
      const hoverTextRot = edge.style('text-rotation');
      edge.removeClass('hovered');

      const bb = cy.elements(':visible').renderedBoundingBox();
      const container = cy.container();
      const cw = container.clientWidth;
      const ch = container.clientHeight;

      return {
        nodeTextValign: node.style('text-valign'),
        nodeTextHalign: node.style('text-halign'),
        nodeOutlineWidth: parseFloat(node.style('text-outline-width')),
        nodeBgOpacity: parseFloat(node.style('text-background-opacity')),
        checkedColorCount,
        colorMatchOk,
        restEdgeLabel,
        hoverEdgeLabel,
        hoverEdgeDataLabel: edge.data('label'),
        hoverTextRot,
        zoom: cy.zoom(),
        fitsViewport: bb.w > 0 && bb.h > 0 && bb.x2 > 0 && bb.x1 < cw && bb.y2 > 0 && bb.y1 < ch,
      };
    });

    expect(graphMetrics.nodeTextValign).toBe('center');
    expect(graphMetrics.nodeTextHalign).toBe('right');
    expect(graphMetrics.nodeOutlineWidth).toBeGreaterThanOrEqual(2);
    expect(graphMetrics.nodeBgOpacity).toBeGreaterThan(0.5);
    expect(graphMetrics.checkedColorCount).toBeGreaterThan(0);
    expect(graphMetrics.colorMatchOk).toBe(true);
    expect(graphMetrics.restEdgeLabel).toBe('');
    expect(graphMetrics.hoverEdgeLabel).toBe(graphMetrics.hoverEdgeDataLabel);
    expect(graphMetrics.hoverTextRot).toBe('none');
    expect(graphMetrics.zoom).toBeLessThanOrEqual(1.55);
    expect(graphMetrics.fitsViewport).toBe(true);

    // 2. Trigger node hover on a node with properties and check TOUR #43 popover alignment + dividers
    const hoveredOk = await ownerPage.evaluate(() => {
      const cy = (window as any).SemPKM._sempkmGraph;
      const nodes = cy.nodes().toArray();
      const richNode =
        nodes.find((n: any) => Object.keys(n.data('properties') || {}).length >= 2) ||
        nodes.find((n: any) => Object.keys(n.data('properties') || {}).length >= 1);
      if (!richNode) return false;
      const rp = richNode.renderedPosition();
      richNode.emit('mouseover', { renderedPosition: rp });
      return true;
    });
    expect(hoveredOk).toBe(true);

    const popover = ownerPage.locator('.graph-popover:visible').first();
    await expect(popover).toBeVisible({ timeout: 5_000 });

    const propCount = await popover.locator('.graph-popover-prop').count();
    expect(propCount).toBeGreaterThanOrEqual(1);

    const popoverLayout = await popover.evaluate((el) => {
      const rows = Array.from(el.querySelectorAll('.graph-popover-prop'));
      const firstRowStyle = getComputedStyle(rows[0]);
      const valLefts = rows.map((r) => {
        const v = r.querySelector('.graph-popover-prop-val') as HTMLElement;
        return Math.round(v.getBoundingClientRect().left);
      });
      const nameLefts = rows.map((r) => {
        const n = r.querySelector('.graph-popover-prop-name') as HTMLElement;
        return Math.round(n.getBoundingClientRect().left);
      });
      return {
        display: firstRowStyle.display,
        borderBottomStyle: firstRowStyle.borderBottomStyle,
        valLefts,
        nameLefts,
      };
    });

    expect(popoverLayout.display).toBe('grid');
    expect(popoverLayout.borderBottomStyle).toBe('solid');
    if (popoverLayout.valLefts.length >= 2) {
      expect(new Set(popoverLayout.nameLefts).size).toBe(1);
      expect(new Set(popoverLayout.valLefts).size).toBe(1);
    }

    expect(cspViolations).toEqual([]);
  });

  test('Claims / Evidence Argument Layout arranges Paper -> Claim -> Support/Refute Evidence', async ({
    ownerPage,
  }) => {
    const cspViolations: string[] = [];
    ownerPage.on('securitypolicyviolation', (e) => {
      cspViolations.push(`${e.violatedDirective}: ${e.blockedURI}`);
    });

    const paperIri = `${RES}seed-paper-pkm-tools`;
    const claimIri = `${RES}seed-claim-pkm-failure`;
    const suppIri = `${RES}seed-evidence-survey`;
    const refIri = `${RES}seed-evidence-longitudinal`;

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await openViewTab(
      ownerPage,
      `${RES}EvidenceMapGraphView`,
      'Evidence Map',
      'graph',
      '#cy-container',
      25_000,
    );

    await ownerPage.waitForFunction(
      ({ pIri, cIri, sIri, rIri }) => {
        const cy = (window as any).SemPKM?._sempkmGraph;
        if (!cy) return false;
        return (
          cy.getElementById(pIri).length > 0 &&
          cy.getElementById(cIri).length > 0 &&
          cy.getElementById(sIri).length > 0 &&
          cy.getElementById(rIri).length > 0
        );
      },
      { pIri: paperIri, cIri: claimIri, sIri: suppIri, rIri: refIri },
      { timeout: 20_000 },
    );
    await ownerPage.waitForTimeout(600);

    // Argument layout picker option + legend active automatically
    await expect(ownerPage.locator('#layout-picker')).toHaveValue('argument');
    await expect(ownerPage.locator('[data-testid="graph-argument-legend"]')).toBeVisible();

    const hierarchy = await ownerPage.evaluate(
      ({ pIri, cIri, sIri, rIri }) => {
        const cy = (window as any).SemPKM._sempkmGraph;
        const pPos = cy.getElementById(pIri).position();
        const cPos = cy.getElementById(cIri).position();
        const sNode = cy.getElementById(sIri);
        const rNode = cy.getElementById(rIri);
        const suppEdge = cy.edges('.support-edge').first();
        const refEdge = cy.edges('.refute-edge').first();
        return {
          paperY: pPos.y,
          claimY: cPos.y,
          suppY: sNode.position().y,
          refY: rNode.position().y,
          suppX: sNode.position().x,
          refX: rNode.position().x,
          suppEvidenceClasses: sNode.classes(),
          refEvidenceClasses: rNode.classes(),
          suppEdgeColor: suppEdge ? suppEdge.style('line-color') : '',
          suppEdgeStyle: suppEdge ? suppEdge.style('line-style') : '',
          refEdgeColor: refEdge ? refEdge.style('line-color') : '',
          refEdgeStyle: refEdge ? refEdge.style('line-style') : '',
        };
      },
      { pIri: paperIri, cIri: claimIri, sIri: suppIri, rIri: refIri },
    );

    // Layered Paper -> Claim -> Evidence vertical hierarchy + Support left / Refute right
    expect(hierarchy.paperY).toBeLessThan(hierarchy.claimY);
    expect(hierarchy.claimY).toBeLessThan(hierarchy.suppY);
    expect(hierarchy.claimY).toBeLessThan(hierarchy.refY);
    expect(hierarchy.suppX).toBeLessThan(hierarchy.refX);

    expect(hierarchy.suppEvidenceClasses).toContain('evidence-support');
    expect(hierarchy.refEvidenceClasses).toContain('evidence-refute');
    expect(hierarchy.suppEdgeStyle).toBe('solid');
    expect(hierarchy.refEdgeStyle).toBe('dashed');
    expect(hierarchy.suppEdgeColor).not.toBe(hierarchy.refEdgeColor);

    expect(cspViolations).toEqual([]);
  });

  test('Timeline bar click opens object tab and refreshes right Details pane (TOUR #56)', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const cspViolations: string[] = [];
    ownerPage.on('securitypolicyviolation', (e) => {
      cspViolations.push(`${e.violatedDirective}: ${e.blockedURI}`);
    });

    // Ensure at least one bpkm:Task with scheduledStart/scheduledEnd exists for Timeline
    const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: `${BPKM}Task`,
          properties: {
            'http://purl.org/dc/terms/title': 'Wave7 Timeline Bar Click Task',
            [`${BPKM}scheduledStart`]: '2026-11-10',
            [`${BPKM}scheduledEnd`]: '2026-11-14',
            [`${BPKM}taskStatus`]: 'in-progress',
          },
        },
      },
    });
    expect(createResp.ok()).toBeTruthy();
    const createdTaskIri: string = (await createResp.json()).results[0].iri;

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await ownerPage.evaluate((taskType) => {
      localStorage.setItem('sempkm_generic_type_timeline', taskType);
    }, `${BPKM}Task`);

    await openGenericViewTab(
      ownerPage,
      'timeline',
      '.timeline-container',
      '',
      '',
      20_000,
      'visible',
      `${BPKM}Task`,
    );
    await waitForIdle(ownerPage);

    const targetBar = ownerPage.locator(`.timeline-container .bar-wrapper[data-id="${createdTaskIri}"]`).first();
    await expect(targetBar).toBeVisible({ timeout: 15_000 });

    await targetBar.click();
    await waitForIdle(ownerPage);

    // Verify object tab opened for the clicked bar
    await expect(ownerPage.locator('.object-tab')).toBeVisible({ timeout: 10_000 });
    const openedIri = await ownerPage.evaluate(() => {
      const dv = (window as any).SemPKM?._dockview;
      return dv?.activePanel?.id || '';
    });
    expect(openedIri).toBe(createdTaskIri);

    // Verify right Details pane refreshed (Relations section is active, not empty placeholder)
    await expect(ownerPage.locator('#relations-content')).not.toBeEmpty({ timeout: 10_000 });
    expect(cspViolations).toEqual([]);
  });

  test('Map View renders basic-pkm Event geo pins and opens object tab on marker click (TOUR #60)', async ({
    ownerPage,
  }) => {
    const cspViolations: string[] = [];
    const failedAssets: string[] = [];
    ownerPage.on('securitypolicyviolation', (e) => {
      cspViolations.push(`${e.violatedDirective}: ${e.blockedURI}`);
    });
    ownerPage.on('response', (resp) => {
      if (resp.status() >= 400 && resp.url().includes('marker-icon')) {
        failedAssets.push(`${resp.status()} ${resp.url()}`);
      }
    });

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await ownerPage.evaluate((eventType) => {
      localStorage.setItem('sempkm_generic_type_map', eventType);
    }, `${BPKM}Event`);

    await openGenericViewTab(
      ownerPage,
      'map',
      '.map-container',
      '',
      '',
      20_000,
      'visible',
      `${BPKM}Event`,
    );
    await waitForIdle(ownerPage);

    const pins = ownerPage.locator('.map-container .map-pin-marker');
    await expect(pins.first()).toBeVisible({ timeout: 15_000 });
    expect(await pins.count()).toBeGreaterThanOrEqual(2);

    // Clicking a pin opens its popup and object tab
    await pins.first().click({ force: true });
    await waitForIdle(ownerPage);
    await expect(ownerPage.locator('.object-tab')).toBeVisible({ timeout: 10_000 });

    expect(failedAssets).toEqual([]);
    expect(cspViolations).toEqual([]);
  });
});
