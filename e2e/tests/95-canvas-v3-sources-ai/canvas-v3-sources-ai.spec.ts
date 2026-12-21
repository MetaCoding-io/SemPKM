/**
 * Spatial Canvas v3.0-5 (Pillar F + NG-5 Later) E2E Tests
 *
 * Covers against a live Docker stack (Slot 1 :4010):
 * 1. Source-linked Excerpt Picker & Source Jump Badge placement
 * 2. Narrow-to-Section extraction into focused section card
 * 3. Tentative AI Ops (`propose_ops` / Lens Frame `extract_claims` + `commitThenReveal`)
 *    and one-click Accept / Dismiss batch controls
 * 4. Graph-grounded Provocateur Nudges bar & dismiss persistence
 * 5. Generated Diagrams (`shacl_class_diagram` and `brain_layout`)
 * 6. Macro-Zoom Cluster Aggregation (`"N × Type"`, bundled edges, click-to-step-back-down)
 * 7. Operation-Log Canvas Timeline Scrubber (`GET /api/canvas/{id}/timeline`)
 * 8. Opt-in Desktop-First Ink Annotation Layer (Pen / Highlighter / Eraser + SVG Export)
 * 9. Zero `pageerror`s and zero `securitypolicyviolation`s throughout.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

test.describe('Spatial Canvas v3.0-5 Sources, AI Instruments, Diagrams, Timeline & Ink', () => {
  test('full Pillar F + NG-5 workflow executes end-to-end with zero CSP or page errors', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const pageErrors: string[] = [];
    const cspViolations: string[] = [];

    ownerPage.on('pageerror', (err) => {
      pageErrors.push(String(err));
    });

    await ownerPage.addInitScript(() => {
      (window as any).__ng5CspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        (window as any).__ng5CspViolations.push(`${e.violatedDirective}:${e.blockedURI}`);
      });
    });

    // Ensure at least two Note objects exist in the graph via /api/commands so nudges & SHACL diagrams have real data
    const ts = Date.now();
    const createRes1 = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: 'urn:sempkm:model:basic-pkm:Note',
          properties: {
            'http://purl.org/dc/terms/title': `NG5 Source Note ${ts}`,
            'urn:sempkm:body': '# Overview\n\nInitial overview.\n\n## Key Findings\n\n### Metrics\n\nLatency dropped by 42%.\n\n## Next Steps\n\nReview findings.',
          },
        },
      },
    });
    expect(createRes1.ok()).toBeTruthy();

    const createRes2 = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: 'urn:sempkm:model:basic-pkm:Note',
          properties: {
            'http://purl.org/dc/terms/title': `NG5 Companion Note ${ts}`,
            'urn:sempkm:body': 'Supporting observations without opposing evidence.',
          },
        },
      },
    });
    expect(createRes2.ok()).toBeTruthy();

    // Open workspace and navigate to Spatial Canvas tab
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await ownerPage.evaluate(() => {
      if (typeof (window as any).SemPKM?.openCanvasTab === 'function') {
        (window as any).SemPKM.openCanvasTab();
      }
    });

    await ownerPage.waitForSelector('#spatial-canvas-root', { timeout: 15_000 });
    await ownerPage.waitForFunction(
      () => Boolean((window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.mounted),
      undefined,
      { timeout: 15_000 },
    );

    // Switch to a clean isolated test session at 100% zoom after initial mount load settles
    await ownerPage.waitForTimeout(300);
    await ownerPage.evaluate(async (label: string) => {
      const api = (window as any).SemPKMCanvas;
      await api.saveAs(label);
      api.importState({ nodes: [], edges: [], frames: [], inkStrokes: [], viewport: { x: 0, y: 0, zoom: 1 } });
      api.resetView();
      await api.save();
    }, `NG5 E2E ${ts}`);

    // 1. Verify NG-5 toolbar controls are mounted
    await expect(ownerPage.locator('[data-role="canvas-sources-btn"]')).toBeVisible();
    await expect(ownerPage.locator('[data-role="canvas-diagram-btn"]')).toBeVisible();
    await expect(ownerPage.locator('[data-role="canvas-macro-cluster-btn"]')).toBeVisible();
    await expect(ownerPage.locator('[data-role="canvas-timeline-btn"]')).toBeVisible();
    await expect(ownerPage.locator('[data-role="canvas-ink-btn"]')).toBeVisible();

    // 2. Open Source Excerpt Picker popover & verify GET /api/canvas/source-excerpts works,
    //    then place a source-linked excerpt card and verify its clickable jump badge.
    const excerptsApiResp = await ownerRequest.get(`${BASE_URL}/api/canvas/source-excerpts`);
    expect(excerptsApiResp.ok()).toBeTruthy();

    await ownerPage.locator('[data-role="canvas-sources-btn"]').click();
    await expect(ownerPage.locator('.spatial-sources-popover')).toBeVisible({ timeout: 10_000 });
    await ownerPage.locator('.spatial-sources-popover .spatial-popover-close').click();

    const placedExcerpt = await ownerPage.evaluate(() => {
      const api = (window as any).SemPKMCanvas;
      const node = api.placeSourceExcerpt({
        annotationIri: 'urn:sempkm:Annotation/e2e-ex-1',
        title: 'E2E Formality Excerpt',
        sourceUri: 'https://example.org/paper.pdf',
        selectorExact: 'Spatial canvases bridge informal thought and structured graphs.',
        pageNumber: 4,
      });
      return node ? node.id : null;
    });
    expect(placedExcerpt).toBeTruthy();

    const jumpBadge = ownerPage.locator('.spatial-source-jump-badge').first();
    await expect(jumpBadge).toBeVisible({ timeout: 5_000 });
    await expect(jumpBadge).toContainText('p.4');

    // 3. Narrow-to-section card extraction
    const narrowResult = await ownerPage.evaluate(async () => {
      const api = (window as any).SemPKMCanvas;
      const srcNode = api.createDraft({
        title: 'Research Memo',
        x: 48,
        y: 192,
        markdown: '# Intro\n\nContext.\n\n## Architecture\n\n### Layered Canvas\n\nCanvas uses LOD and RDF edges.\n\n## Summary\n\nDone.',
      });
      (window as any).__ng5SrcNodeId = srcNode.id;
      return await api.narrowToSection(srcNode.id, 'Architecture');
    });
    expect(narrowResult).toBeTruthy();
    expect(narrowResult.node.sectionHeading).toBe('Architecture');
    expect(narrowResult.node.markdown).toContain('Canvas uses LOD and RDF edges.');
    expect(narrowResult.node.markdown).not.toContain('Summary');

    const sectionBadge = ownerPage.locator('.spatial-source-jump-badge', { hasText: '§ Architecture' }).first();
    await expect(sectionBadge).toBeVisible();

    // 4. Lens Frame (`extract_claims` + `commitThenReveal`) -> verify tentative cards & Accept / Dismiss
    const lensOutcome = await ownerPage.evaluate(async () => {
      const api = (window as any).SemPKMCanvas;
      const srcId = (window as any).__ng5SrcNodeId;
      return await api.runLensFrame({
        lensKind: 'extract_claims',
        nodeIds: [srcId],
        commitThenReveal: true,
        userEdges: [{ source: srcId, target: 'other_id', label: 'supports' }],
      });
    });
    expect(lensOutcome).toBeTruthy();
    expect(lensOutcome.nodes.length).toBeGreaterThan(0);
    expect(lensOutcome.comparisonDiff).toBeTruthy();

    const tentativeNodeEl = ownerPage.locator('.spatial-node.is-tentative-ai').first();
    await expect(tentativeNodeEl).toBeVisible({ timeout: 5_000 });

    // Ensure tentative cards are framed inside the visible canvas viewport before clicking Accept
    await ownerPage.evaluate(() => {
      const api = (window as any).SemPKMCanvas;
      const inst = api.getActiveInstance();
      const s = inst.state;
      const vpMod = (window as any).__SemPKMCanvasModules?.viewport;
      const tentIds = s.nodes.filter((n: any) => n.tentative).map((n: any) => n.id);
      if (vpMod?.zoomToNodes && tentIds.length > 0) {
        vpMod.zoomToNodes(s, tentIds);
      }
      if (typeof s.scale === 'number' && s.scale < 0.5 && vpMod?.setZoomScale) {
        vpMod.setZoomScale(s, 0.85);
      }
    });

    // Accept the tentative batch via the UI Accept button
    const acceptBtn = ownerPage.locator('.spatial-tentative-accept-btn').first();
    await expect(acceptBtn).toBeVisible();
    await acceptBtn.click();
    await expect(ownerPage.locator('.spatial-node.is-tentative-ai')).toHaveCount(0);

    // 5. Fetch Graph-Grounded Provocateur Nudges & verify dismiss button works
    const nudgesCount = await ownerPage.evaluate(async () => {
      const api = (window as any).SemPKMCanvas;
      const items = await api.fetchNudges();
      return items.length;
    });
    expect(nudgesCount).toBeGreaterThan(0);

    // Nudges rest as a collapsed counter chip; open the list first
    await ownerPage.locator('[data-toggle-nudges]').click();
    const firstNudge = ownerPage.locator('.spatial-nudge-pill').first();
    await expect(firstNudge).toBeVisible({ timeout: 5_000 });
    const dismissedNudgeId = await firstNudge.getAttribute('data-nudge-id');
    expect(dismissedNudgeId).toBeTruthy();
    await ownerPage.locator('.spatial-nudge-dismiss').first().click();
    await expect(ownerPage.locator(`.spatial-nudge-pill[data-nudge-id="${dismissedNudgeId}"]`)).toHaveCount(0);

    // 6. Generate SHACL Class Diagram & Brain Layout
    const diagramRes = await ownerPage.evaluate(async () => {
      const api = (window as any).SemPKMCanvas;
      const srcId = (window as any).__ng5SrcNodeId;
      const shacl = await api.generateDiagram({ mode: 'shacl_class_diagram' });
      const brain = await api.generateDiagram({ mode: 'brain_layout', rootIri: srcId });
      return {
        shaclCount: (shacl?.nodes || []).length,
        brainSummary: brain?.summary || '',
      };
    });
    expect(diagramRes.shaclCount).toBeGreaterThan(0);
    expect(diagramRes.brainSummary.toLowerCase()).toContain('brain');

    // 7. Macro-Zoom Cluster Aggregation -> cluster nodes appear -> click cluster steps back down
    const clusterTypeLabel = `ClusterTopic${ts}`;
    await ownerPage.evaluate((typeLbl: string) => {
      const api = (window as any).SemPKMCanvas;
      const s = api.getActiveInstance().state;
      s.nodes.push(
        { id: `mc_n1_${typeLbl}`, title: 'Cluster Note 1', typeIri: `urn:${typeLbl}`, typeLabel: typeLbl, typeColor: '#0d9488', x: 72, y: 240, width: 240, height: 140 },
        { id: `mc_n2_${typeLbl}`, title: 'Cluster Note 2', typeIri: `urn:${typeLbl}`, typeLabel: typeLbl, typeColor: '#0d9488', x: 336, y: 240, width: 240, height: 140 },
      );
      api.resetView();
      api.toggleMacroClusters(true);
    }, clusterTypeLabel);

    const clusterCard = ownerPage.locator('.spatial-macro-cluster-node', { hasText: `2 × ${clusterTypeLabel}` });
    await expect(clusterCard).toBeVisible({ timeout: 5_000 });
    await clusterCard.click();
    await expect(ownerPage.locator('.spatial-macro-cluster-node', { hasText: `2 × ${clusterTypeLabel}` })).toHaveCount(0);

    await ownerPage.evaluate(() => {
      (window as any).SemPKMCanvas.toggleMacroClusters(false);
    });

    // 8. Save canvas & verify Operation-Log Timeline Scrubber opens and shows entries
    await ownerPage.evaluate(async () => {
      const api = (window as any).SemPKMCanvas;
      await api.save();
    });

    await ownerPage.locator('[data-role="canvas-timeline-btn"]').click();
    const timelinePop = ownerPage.locator('.spatial-timeline-popover');
    await expect(timelinePop).toBeVisible({ timeout: 10_000 });
    await expect(timelinePop.locator('.spatial-timeline-slider')).toBeVisible();
    await expect(timelinePop.locator('.spatial-timeline-row').first()).toBeVisible({ timeout: 5_000 });
    await timelinePop.locator('.spatial-popover-close').click();

    // 9. Opt-in Ink Layer: toggle Pen/Highlighter, add strokes, verify SVG overlay & SVG Export inclusion
    await ownerPage.locator('[data-role="canvas-ink-btn"]').click();
    await expect(ownerPage.locator('.spatial-ink-toolbar')).toBeVisible();
    await expect(ownerPage.locator('.spatial-ink-overlay')).toBeVisible();

    const inkExportHasPath = await ownerPage.evaluate(() => {
      const api = (window as any).SemPKMCanvas;
      api.setInkTool('highlighter');
      api.addInkStroke({
        tool: 'highlighter',
        color: '#d97706',
        points: [{ x: 40, y: 40 }, { x: 220, y: 120 }],
      });
      const vocab = (window as any).__SemPKMCanvasModules?.vocab;
      const state = api.getActiveInstance().state;
      const out = vocab ? vocab.buildCanvasSvgExport(state, { scope: 'all' }) : null;
      return Boolean(out && out.svg && out.svg.indexOf('spatial-export-ink') !== -1);
    });
    expect(inkExportHasPath).toBeTruthy();
    await expect(ownerPage.locator('.spatial-ink-stroke').first()).toBeVisible();

    // Turn ink mode back off cleanly
    await ownerPage.locator('[data-role="canvas-ink-btn"]').click();
    await expect(ownerPage.locator('.spatial-ink-toolbar')).toHaveCount(0);

    // 10. Assert zero page errors & zero CSP violations
    const recordedCsp = await ownerPage.evaluate(() => (window as any).__ng5CspViolations || []);
    cspViolations.push(...recordedCsp);
    expect(pageErrors, `Page errors occurred: ${JSON.stringify(pageErrors)}`).toEqual([]);
    expect(cspViolations, `CSP violations occurred: ${JSON.stringify(cspViolations)}`).toEqual([]);
  });
});
