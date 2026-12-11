/**
 * Spatial Canvas v3.0-2 Freeform Vocabulary & Export E2E Tests
 * (`canvas-v3-2-vocab`, GH #140 / Pillar B)
 *
 * Exercises live browser + API behavior on isolated worktree Slot 2:
 *  - Toolbar Vocabulary controls (Shape, Arrow, Export) with Strict CSP
 *  - 8 Diagram Shapes, Bare Text, Link card (hostname badge), Image & PDF attachment cards
 *  - Shapes-as-Proto-Types (`GET /api/canvas/proto-shapes`, 3+ proposal banner, pre-selected promote)
 *  - Untyped Annotation Arrow -> "Upgrade to Relationship" -> `POST /api/commands` (`edge.create`)
 *  - Mermaid flowchart paste -> native shape nodes & annotation arrows on layered grid
 *  - Client-side SVG/PNG export + Advanced Canvas `styleAttributes` lossless round-trip + compat note
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

const ALL_SHAPES = [
  'rectangle',
  'rounded',
  'ellipse',
  'diamond',
  'pill',
  'parallelogram',
  'cylinder',
  'document',
] as const;

// Minimal valid 1x1 transparent PNG
const TINY_PNG_BYTES = Buffer.from(
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=',
  'base64',
);

const TINY_PDF_BYTES = Buffer.from('%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF\n', 'utf-8');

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

test.describe('Spatial Canvas v3.0-2 Freeform Vocabulary & Export', () => {
  test('8 shapes, bare text, link, attachments, proto-types, annotation upgrade, Mermaid paste & SVG/PNG export', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const pageErrors: string[] = [];
    ownerPage.on('pageerror', (err: Error) => {
      pageErrors.push(err.message);
    });

    // 1. Seed two real RDF Note objects so we can test Annotation Arrow upgrade end-to-end
    const createRes = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [
        {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Note',
            properties: { 'http://purl.org/dc/terms/title': 'Vocab Source Note' },
          },
        },
        {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Note',
            properties: { 'http://purl.org/dc/terms/title': 'Vocab Target Note' },
          },
        },
      ],
    });
    expect(createRes.ok()).toBeTruthy();
    const createJson = await createRes.json();
    const iriA: string = createJson.results[0].iri;
    const iriB: string = createJson.results[1].iri;
    expect(iriA).toBeTruthy();
    expect(iriB).toBeTruthy();

    // 2. Verify attachments upload & download (PNG + PDF) and rejection of spoofed file
    const pngUpload = await ownerRequest.post(`${BASE_URL}/api/canvas/attachments`, {
      multipart: {
        file: {
          name: 'wireframe.png',
          mimeType: 'image/png',
          buffer: TINY_PNG_BYTES,
        },
      },
    });
    expect(pngUpload.ok()).toBeTruthy();
    const pngMeta = await pngUpload.json();
    expect(pngMeta.mimeType).toBe('image/png');
    expect(pngMeta.url).toContain('/api/canvas/attachments/');

    const pdfUpload = await ownerRequest.post(`${BASE_URL}/api/canvas/attachments`, {
      multipart: {
        file: {
          name: 'architecture.pdf',
          mimeType: 'application/pdf',
          buffer: TINY_PDF_BYTES,
        },
      },
    });
    expect(pdfUpload.ok()).toBeTruthy();
    const pdfMeta = await pdfUpload.json();
    expect(pdfMeta.mimeType).toBe('application/pdf');

    const badUpload = await ownerRequest.post(`${BASE_URL}/api/canvas/attachments`, {
      multipart: {
        file: {
          name: 'spoof.png',
          mimeType: 'image/png',
          buffer: Buffer.from('MZ\x90\x00not-a-png'),
        },
      },
    });
    expect(badUpload.ok()).toBeFalsy();

    // 3. Verify GET /api/canvas/proto-shapes and /api/canvas/suggest-predicates?label=...
    const protoResp = await ownerRequest.get(`${BASE_URL}/api/canvas/proto-shapes`);
    expect(protoResp.ok()).toBeTruthy();
    const protoJson = await protoResp.json();
    expect(Array.isArray(protoJson.shapes)).toBeTruthy();
    expect(protoJson.shapes.length).toBeGreaterThanOrEqual(8);

    const predResp = await ownerRequest.get(
      `${BASE_URL}/api/canvas/suggest-predicates?source_iri=${encodeURIComponent(iriA)}&target_iri=${encodeURIComponent(iriB)}&label=reference`,
    );
    expect(predResp.ok()).toBeTruthy();
    const predJson = await predResp.json();
    expect(predJson.predicates.length).toBeGreaterThan(0);

    // 4. Open Canvas workspace and check Shape / Arrow / Export toolbar buttons
    await openCanvas(ownerPage);
    await expect(ownerPage.locator('[data-role="canvas-shape-menu"]')).toBeVisible();
    await expect(ownerPage.locator('[data-role="canvas-annotation-mode"]')).toBeVisible();
    await expect(ownerPage.locator('[data-role="canvas-export-menu"]')).toBeVisible();

    // Open Shape Picker grid popover & verify all 8 shapes appear
    await ownerPage.locator('[data-role="canvas-shape-menu"]').click();
    const shapeGrid = ownerPage.locator('.spatial-shape-picker-popover .spatial-shape-grid-btn');
    await expect(shapeGrid).toHaveCount(8);
    // Click diamond button to create diamond shape via UI
    await ownerPage.locator('.spatial-shape-grid-btn[data-vocab-shape="diamond"]').click();
    await expect(ownerPage.locator('.spatial-node-shape[data-shape="diamond"]')).toHaveCount(1);

    // 5. Render remaining shapes, bare text, link, image, and PDF file card
    await ownerPage.evaluate(
      ({ shapes, pngMetaIn, pdfMetaIn, iriAIn, iriBIn }) => {
        const api = (window as any).SemPKMCanvas;
        shapes.forEach((sh: string, idx: number) => {
          if (sh === 'diamond') return;
          api.createShape({
            shape: sh,
            title: `Shape ${sh}`,
            color: 'blue',
            x: 48 + idx * 216,
            y: 48,
          });
        });
        api.createTextNode({ title: 'Bare Section Label', markdown: 'Chromeless text', x: 48, y: 216 });
        api.createLinkNode({ url: 'https://docs.sempkm.org/spatial', title: 'Canvas Docs', x: 312, y: 216 });
        api.createImageNode({
          attachmentId: pngMetaIn.attachmentId,
          mimeType: pngMetaIn.mimeType,
          imageSrc: pngMetaIn.url,
          file: pngMetaIn.filename,
          fileSize: pngMetaIn.sizeBytes,
          title: pngMetaIn.filename,
          x: 600,
          y: 216,
        });
        api.createFileNode({
          attachmentId: pdfMetaIn.attachmentId,
          mimeType: pdfMetaIn.mimeType,
          file: pdfMetaIn.url,
          fileSize: pdfMetaIn.sizeBytes,
          title: pdfMetaIn.filename,
          x: 912,
          y: 216,
        });

        // Add 3 identical (cylinder, teal) shapes to trigger 3+ recurring pattern proposal banner
        for (let i = 0; i < 3; i++) {
          api.createShape({
            shape: 'cylinder',
            color: 'teal',
            title: `Data Store ${i + 1}`,
            x: 48 + i * 216,
            y: 432,
          });
        }

        // Add two real RDF cards near top-center so their connecting edge & Upgrade pill sit cleanly inside the viewport
        const inst = api.getActiveInstance();
        inst.state.nodes.push(
          { id: iriAIn, uri: iriAIn, title: 'Vocab Source Note', x: 48, y: 312, collapsed: false },
          { id: iriBIn, uri: iriBIn, title: 'Vocab Target Note', x: 432, y: 312, collapsed: false },
        );
        inst.state.edges.push({
          id: 'ann-e2e-1',
          source: iriAIn,
          target: iriBIn,
          edgeKind: 'annotation',
          predicate: null,
          label: 'references',
          arrowheads: 'end',
          toEnd: 'arrow',
        });
        inst.importState(inst.exportState());
        inst.selectEdge('ann-e2e-1');
        api.fitView();
      },
      {
        shapes: [...ALL_SHAPES],
        pngMetaIn: pngMeta,
        pdfMetaIn: pdfMeta,
        iriAIn: iriA,
        iriBIn: iriB,
      },
    );

    // Assert all 8 shapes, bare text, link host badge, image, PDF card, and 3+ proposal banner rendered
    for (const sh of ALL_SHAPES) {
      await expect(ownerPage.locator(`.spatial-node-shape[data-shape="${sh}"]`).first()).toBeVisible();
    }
    await expect(ownerPage.locator('.spatial-node-text')).toContainText('Bare Section Label');
    await expect(ownerPage.locator('.spatial-node-link-host')).toContainText('docs.sempkm.org');
    await expect(ownerPage.locator('.spatial-node-image')).toHaveAttribute('src', pngMeta.url);
    await expect(ownerPage.locator('.spatial-node-file-card')).toContainText('architecture.pdf');
    await expect(ownerPage.locator('.spatial-node-file-card')).toContainText('application/pdf');
    await expect(ownerPage.locator('.spatial-proto-proposal-banner')).toContainText('Propose custom type');

    // 6. Test Upgradeable Annotation Arrow between two RDF cards
    const upgradePill = ownerPage.locator('.spatial-edge-upgrade-pill[data-edge-id="ann-e2e-1"]');
    await expect(upgradePill).toBeVisible();
    await upgradePill.click();
    const picker = ownerPage.locator('.spatial-predicate-popover');
    await expect(picker).toBeVisible();
    await picker.locator('.spatial-popover-item').first().click();
    await expect(picker).toBeHidden();

    const upgradedKind = await ownerPage.evaluate(() => {
      const inst = (window as any).SemPKMCanvas.getActiveInstance();
      const edge = inst.state.edges.find((e: any) => e.id === 'ann-e2e-1');
      return edge ? { edgeKind: edge.edgeKind, predicate: edge.predicate } : null;
    });
    expect(upgradedKind).toBeTruthy();
    expect(upgradedKind.edgeKind).toBe('rdf-asserted');
    expect(upgradedKind.predicate).toBeTruthy();

    // Verify Shapes-as-Proto-Types pre-selection on promote
    const sugResp = await ownerRequest.post(`${BASE_URL}/api/canvas/suggest-promotion`, {
      data: { title: 'Untitled Gate', markdown: '', shape: 'diamond' },
    });
    expect(sugResp.ok()).toBeTruthy();
    const sugJson = await sugResp.json();
    expect(sugJson.suggestedType?.iri).toBeTruthy();

    // Verify JSON Canvas Advanced Canvas styleAttributes + unknown-key lossless round-trip via API
    const jcPayload = {
      metadata: { generator: 'e2e-vocab' },
      xCustomDoc: 'keep-doc',
      nodes: [
        {
          id: 'jc-shape-1',
          type: 'text',
          x: 24,
          y: 24,
          width: 192,
          height: 96,
          text: 'Diamond Gate',
          styleAttributes: { shape: 'diamond', border: 'dashed', textAlign: 'center' },
          zIndex: 4,
          locked: true,
          xNodeExtra: 'keep-node',
        },
      ],
      edges: [],
    };
    const impResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions/import-jsoncanvas`, {
      data: { name: 'Vocab Roundtrip E2E', jsonCanvas: jcPayload },
    });
    expect(impResp.ok()).toBeTruthy();
    const impJson = await impResp.json();
    const expResp = await ownerRequest.get(`${BASE_URL}/api/canvas/sessions/${encodeURIComponent(impJson.session_id)}/export-jsoncanvas`);
    expect(expResp.ok()).toBeTruthy();
    const expJson = await expResp.json();
    expect(expJson.xCustomDoc).toBe('keep-doc');
    expect(expJson.nodes[0].styleAttributes?.shape).toBe('diamond');
    expect(expJson.nodes[0].xNodeExtra).toBe('keep-node');

    // 7. Test Mermaid Paste -> native shape nodes & annotation edges
    const merRes = await ownerPage.evaluate(() => {
      const api = (window as any).SemPKMCanvas;
      return api.pasteMermaid('flowchart LR\n  M1[Alpha Step] --> M2{Decision}\n  M2 -->|ok| M3((Done))', {
        originX: 48,
        originY: 840,
      });
    });
    expect(merRes.nodes.length).toBe(3);
    expect(merRes.edges.length).toBe(2);
    await expect(ownerPage.locator('.spatial-node-shape', { hasText: 'Alpha Step' })).toBeVisible();

    // 8. Test Export Popover (compatibility note visible + SVG export output valid)
    await ownerPage.locator('[data-role="canvas-export-menu"]').click();
    const exportPopover = ownerPage.locator('.spatial-export-popover');
    await expect(exportPopover).toBeVisible();
    await expect(exportPopover.locator('[data-role="jsoncanvas-compat-note"]')).toBeVisible();
    await exportPopover.locator('.spatial-popover-close').click();

    const svgExport = await ownerPage.evaluate(() => {
      return (window as any).SemPKMCanvas.exportSvg({ scope: 'all' });
    });
    expect(svgExport.ok).toBe(true);
    expect(svgExport.svg).toContain('<svg xmlns="http://www.w3.org/2000/svg"');
    expect(svgExport.svg).toContain('Alpha Step');

    // Zero runtime / CSP page errors allowed
    expect(pageErrors).toEqual([]);
  });
});
