/**
 * Research Workflow (GH #98) E2E Tests
 *
 * Covers:
 * - Command Palette ("Import Paper (DOI / arXiv / PDF)") & Explorer quick-access entry
 * - Deterministic offline PDF upload -> metadata & text extraction -> event-sourced res:Paper creation
 * - Fixture-backed arXiv Atom XML lookup -> preview -> event-sourced res:Paper creation
 * - Split-Pane Paper Reader on res:Paper (Text + PDF subviews, inline Extract Claim & Add Evidence)
 * - Claim extraction (`res:extractedFrom`) and Supporting vs Refuting Evidence (`res:supports`, `res:refutes`, `res:fromPaper`)
 * - SPARQL persistence verification (including SHACL-typed xsd:gYear & xsd:anyURI), zero SHACL Violations, zero CSP violations
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

function buildTestPdfBuffer(): Buffer {
  const lines = [
    'Deterministic E2E Research Paper',
    'Abstract',
    'Event-sourced RDF graphs preserve full scholarly provenance. DOI: 10.5555/e2e-research-2025.',
    '1. Introduction',
    'Task time dropped by 32% when researchers extracted claims inside a split-pane reader.',
  ];
  const cmds = ['BT', '/F1 12 Tf', '72 720 Td'];
  lines.forEach((line, idx) => {
    const esc = line.replace(/\\/g, '\\\\').replace(/\(/g, '\\(').replace(/\)/g, '\\)');
    if (idx > 0) cmds.push('0 -18 Td');
    cmds.push(`(${esc}) Tj`);
  });
  cmds.push('ET');
  const streamText = cmds.join('\n');

  const objs = [
    '1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n',
    '2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n',
    '3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>\nendobj\n',
    `4 0 obj\n<< /Length ${Buffer.byteLength(streamText, 'latin1')} >>\nstream\n${streamText}\nendstream\nendobj\n`,
    '5 0 obj\n<< /Title (Deterministic E2E Research Paper) /Author (Lovelace, Ada; Turing, Alan) /Subject (Event-sourced RDF graphs preserve full scholarly provenance.) /CreationDate (D:20250501120000Z) >>\nendobj\n',
  ];

  let out = '%PDF-1.4\n';
  const offsets: number[] = [0];
  for (const obj of objs) {
    offsets.push(Buffer.byteLength(out, 'latin1'));
    out += obj;
  }
  const xrefPos = Buffer.byteLength(out, 'latin1');
  out += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n`;
  for (let i = 1; i < offsets.length; i++) {
    out += `${String(offsets[i]).padStart(10, '0')} 00000 n \n`;
  }
  out += `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R /Info 5 0 R >>\nstartxref\n${xrefPos}\n%%EOF\n`;
  return Buffer.from(out, 'latin1');
}

test.describe('Research Workflow (GH #98)', () => {
  test('DOI/arXiv/PDF paper auto-import and split-pane reader claim/evidence extraction', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const cleanupEventIris: string[] = [];

    // Ensure `research` Mental Model is installed (idempotent if already installed)
    await ownerRequest.post(`${BASE_URL}/api/models/install`, {
      data: { path: '/app/models/research' },
    });

    await ownerPage.addInitScript(() => {
      const w = window as any;
      w.__cspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        w.__cspViolations.push({
          violatedDirective: e.violatedDirective,
          blockedURI: e.blockedURI,
          sample: e.sample || '',
        });
      });
    });

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    try {
      // 1. Open Import Paper modal from Command Palette
      await ownerPage.keyboard.press('Alt+k');
      const cmdInput = ownerPage.locator('.sempkm-cmdp-input');
      await expect(cmdInput).toBeVisible({ timeout: 5000 });
      await cmdInput.fill('Import Paper');
      const cmdItem = ownerPage.locator('.sempkm-cmdp-item[data-id="research-import-paper"]');
      await expect(cmdItem).toBeVisible({ timeout: 5000 });
      await cmdInput.press('Enter');

      const dialog = ownerPage.locator('[data-testid="research-import-dialog"]');
      await expect(dialog).toBeVisible({ timeout: 10000 });

      // 2. Test fixture-backed arXiv Atom XML lookup & Paper import
      await dialog.locator('[data-testid="res-import-identifier-input"]').fill('2301.07041');
      await dialog.locator('.res-fixture-summary').click();
      await dialog.locator('[data-testid="res-import-fixture-input"]').fill(
        `<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
          <entry>
            <id>http://arxiv.org/abs/2301.07041</id>
            <published>2023-01-17T00:00:00Z</published>
            <title>Fixture arXiv Preprint on Semantic Claims</title>
            <summary>Offline deterministic arXiv summary for E2E verification.</summary>
            <author><name>Maya Lin</name></author>
            <arxiv:primary_category term="cs.DL"/>
          </entry>
        </feed>`,
      );

      const [previewArxivResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/research/import/preview') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        dialog.locator('[data-testid="res-import-fetch-btn"]').click(),
      ]);
      expect(previewArxivResp.ok()).toBeTruthy();
      await expect(dialog.locator('[data-testid="res-import-title-input"]')).toHaveValue(
        'Fixture arXiv Preprint on Semantic Claims',
      );
      await expect(dialog.locator('[data-testid="res-import-authors-input"]')).toHaveValue('Maya Lin');
      await expect(dialog.locator('[data-testid="res-import-year-input"]')).toHaveValue('2023');

      const [importArxivResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/research/import') && !r.url().includes('/preview') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        dialog.locator('[data-testid="res-import-submit-btn"]').click(),
      ]);
      expect(importArxivResp.status()).toBe(201);
      const arxivImportJson = await importArxivResp.json();
      if (arxivImportJson.eventIri) cleanupEventIris.push(arxivImportJson.eventIri);
      await expect(ownerPage.locator(`.object-tab[data-object-iri="${arxivImportJson.iri}"]`)).toBeVisible({
        timeout: 10000,
      });

      // 3. Open Import Paper modal from Explorer header button & test deterministic PDF upload
      await ownerPage.locator('[data-testid="explorer-import-paper-btn"]').click();
      await expect(dialog).toBeVisible({ timeout: 10000 });
      await dialog.locator('[data-testid="res-tab-pdf"]').click();

      const pdfBuf = buildTestPdfBuffer();
      const [previewPdfResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/research/import/preview') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        dialog.locator('[data-testid="res-import-pdf-input"]').setInputFiles({
          name: 'deterministic-paper.pdf',
          mimeType: 'application/pdf',
          buffer: pdfBuf,
        }),
      ]);
      expect(previewPdfResp.ok()).toBeTruthy();
      await expect(dialog.locator('[data-testid="res-import-title-input"]')).toHaveValue(
        'Deterministic E2E Research Paper',
      );
      await expect(dialog.locator('[data-testid="res-import-authors-input"]')).toHaveValue(
        'Lovelace, Ada; Turing, Alan',
      );
      await expect(dialog.locator('[data-testid="res-import-year-input"]')).toHaveValue('2025');
      await expect(dialog.locator('[data-testid="res-import-doi-input"]')).toHaveValue(
        'https://doi.org/10.5555/e2e-research-2025',
      );

      const [importPdfResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/research/import') && !r.url().includes('/preview') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        dialog.locator('[data-testid="res-import-submit-btn"]').click(),
      ]);
      expect(importPdfResp.status()).toBe(201);
      const pdfImportJson = await importPdfResp.json();
      expect(pdfImportJson.hasPdf).toBe(true);
      if (pdfImportJson.eventIri) cleanupEventIris.push(pdfImportJson.eventIri);

      const paperIri = pdfImportJson.iri as string;
      const paperTab = ownerPage.locator(`.object-tab[data-object-iri="${paperIri}"]`);
      await expect(paperTab).toBeVisible({ timeout: 10000 });

      // 4. Open Split-Pane Paper Reader on the imported res:Paper
      const [readerResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/research/reader') && r.request().method() === 'GET',
          { timeout: 10000 },
        ),
        paperTab.locator('[data-testid="paper-reader-toggle"]').click(),
      ]);
      expect(readerResp.ok()).toBeTruthy();

      const split = paperTab.locator('[data-testid="paper-reader-split"]');
      await expect(split).toBeVisible({ timeout: 10000 });
      await expect(split.locator('[data-testid="reader-paper-title"]')).toHaveText(
        'Deterministic E2E Research Paper',
      );
      await expect(split.locator('[data-testid="reader-paper-abstract"]')).toContainText(
        'Event-sourced RDF graphs preserve full scholarly provenance.',
      );
      await expect(split.locator('[data-testid="reader-paper-body"]')).toContainText(
        'Task time dropped by 32%',
      );

      // Verify PDF preview tab toggles cleanly
      await split.locator('[data-testid="reader-subview-pdf"]').click();
      await expect(split.locator('[data-testid="reader-pdf-frame"]')).toBeVisible();
      await split.locator('[data-testid="reader-subview-text"]').click();
      await expect(split.locator('[data-testid="reader-paper-body"]')).toBeVisible();

      // 5. Extract Claim + inline Supporting Evidence
      await split.locator('[data-testid="claim-statement-input"]').fill(
        'Split-pane readers accelerate claim synthesis.',
      );
      await split.locator('[data-testid="claim-confidence-select"]').selectOption('supported');
      await split.locator('[data-testid="claim-rationale-input"]').fill(
        'Measured 32% faster extraction in controlled evaluation.',
      );
      await split.locator('.res-inline-evidence-details summary').click();
      await split.locator('[data-testid="claim-quote-input"]').fill(
        'Task time dropped by 32% when researchers extracted claims inside a split-pane reader.',
      );

      const [claimResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/research/claims') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        split.locator('[data-testid="submit-claim-btn"]').click(),
      ]);
      expect(claimResp.status()).toBe(201);
      const claimJson = await claimResp.json();
      if (claimJson.eventIri) cleanupEventIris.push(claimJson.eventIri);
      const claimIri = claimJson.claimIri as string;
      const supportEvIri = claimJson.evidenceIri as string;
      expect(claimIri).toBeTruthy();
      expect(supportEvIri).toBeTruthy();

      await expect(split.locator('[data-testid="reader-claim-card"]').first()).toContainText(
        'Split-pane readers accelerate claim synthesis.',
      );
      await expect(split.locator('[data-testid="reader-evidence-card"]').first()).toContainText('supports');

      // 6. Add Refuting Evidence to the extracted Claim
      await split.locator('[data-testid="extract-tab-evidence"]').click();
      await split.locator('[data-testid="evidence-claim-select"]').selectOption(claimIri);
      await split.locator('[data-testid="evidence-polarity-select"]').selectOption('refutes');
      await split.locator('[data-testid="evidence-description-input"]').fill(
        'Dense tables require horizontal scrolling on narrow viewports.',
      );
      await split.locator('[data-testid="evidence-source-input"]').fill('Section 4.2, p. 7');

      const [evResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/research/evidence') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        split.locator('[data-testid="submit-evidence-btn"]').click(),
      ]);
      expect(evResp.status()).toBe(201);
      const evJson = await evResp.json();
      if (evJson.eventIri) cleanupEventIris.push(evJson.eventIri);
      const refuteEvIri = evJson.evidenceIri as string;

      await expect(split.locator('[data-testid="research-claims-list"]')).toContainText('refutes');
      await expect(split.locator('[data-testid="research-claims-list"]')).toContainText('Section 4.2, p. 7');

      // 7. Verify RDF triples & datatypes in triplestore via SPARQL
      const sparqlResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: {
          query: `
            PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
            PREFIX res: <urn:sempkm:model:research:>
            SELECT ?year (DATATYPE(?year) AS ?yearDt) ?doi (DATATYPE(?doi) AS ?doiDt) ?claim ?supEv ?refEv WHERE {
              GRAPH <urn:sempkm:current> {
                <${paperIri}> rdf:type res:Paper ;
                              res:year ?year ;
                              res:doi ?doi .
                ?claim rdf:type res:Claim ;
                       res:extractedFrom <${paperIri}> .
                ?supEv rdf:type res:Evidence ;
                       res:supports ?claim ;
                       res:fromPaper <${paperIri}> .
                ?refEv rdf:type res:Evidence ;
                       res:refutes ?claim ;
                       res:fromPaper <${paperIri}> .
              }
            }
          `,
        },
      });
      expect(sparqlResp.ok()).toBeTruthy();
      const sparqlJson = await sparqlResp.json();
      const rows = sparqlJson.results?.bindings || [];
      expect(rows.length).toBe(1);
      expect(rows[0].year.value).toBe('2025');
      expect(rows[0].yearDt.value).toBe('http://www.w3.org/2001/XMLSchema#gYear');
      expect(rows[0].doi.value).toBe('https://doi.org/10.5555/e2e-research-2025');
      expect(rows[0].doiDt.value).toBe('http://www.w3.org/2001/XMLSchema#anyURI');
      expect(rows[0].claim.value).toBe(claimIri);
      expect(rows[0].supEv.value).toBe(supportEvIri);
      expect(rows[0].refEv.value).toBe(refuteEvIri);

      // 8. Verify zero SHACL Violations on the imported Paper, Claim, and Evidence
      await waitForIdle(ownerPage);
      for (const iri of [paperIri, claimIri, supportEvIri, refuteEvIri]) {
        const lintResp = await ownerRequest.get(
          `${BASE_URL}/api/lint/results?severity=Violation&search=${encodeURIComponent(iri)}`,
        );
        expect(lintResp.ok()).toBeTruthy();
        const lintJson = await lintResp.json();
        const violations = (lintJson.results || []).filter(
          (r: any) => r.object_iri === iri && r.severity === 'Violation',
        );
        expect(violations, `Unexpected SHACL violations for ${iri}`).toEqual([]);
      }

      // 9. Zero strict CSP violations
      const cspViolations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
      expect(cspViolations).toEqual([]);
    } finally {
      for (const evIri of cleanupEventIris.reverse()) {
        await ownerRequest
          .post(`${BASE_URL}/browser/events/${encodeURIComponent(evIri)}/undo`)
          .catch(() => {});
      }
    }
  });
});
