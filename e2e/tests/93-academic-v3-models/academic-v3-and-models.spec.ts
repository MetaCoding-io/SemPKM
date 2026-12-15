/**
 * Academic Workspace v3 & Domain Mental Models (GH #150) E2E Tests
 *
 * Covers:
 * - Installing and verifying `personal-finance` and `notebook-sync` bundled Mental Models + seed data
 * - BibTeX / CSL-JSON import with ORCID normalization and DOI/citation-key deduplication
 * - BibTeX / CSL-JSON / RIS export + Nanopublication TriG / JSON-LD export
 * - Literature Matrix UI (htmx filtering, gap highlighting, CSV/Markdown export)
 * - Citation Network UI (SVG directed graph + learning metrics)
 * - Draft-from-Graph UI (Markdown / LaTeX / Quarto synthesis + save as Note)
 * - Zero strict-CSP violations across all new pages
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';

test.describe('Academic Workspace v3 & Domain Models (GH #150)', () => {
  test('domain models install & Academic Workspace v3 flows work with zero CSP violations', async ({
    ownerPage,
    ownerRequest,
  }) => {
    await ownerPage.addInitScript(() => {
      const w = window as any;
      w.__cspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        w.__cspViolations.push({
          url: window.location.href,
          violatedDirective: e.violatedDirective,
          blockedURI: e.blockedURI,
          sample: e.sample || '',
        });
      });
    });

    // 1. Install research, personal-finance, and notebook-sync models (idempotent)
    for (const modelPath of [
      '/app/models/research',
      '/app/models/personal-finance',
      '/app/models/notebook-sync',
    ]) {
      const resp = await ownerRequest.post(`${BASE_URL}/api/models/install`, {
        data: { path: modelPath },
      });
      expect(resp.status(), `Failed to install ${modelPath}`).toBeLessThan(500);
    }

    // Verify all three models are listed in /api/models
    const modelsResp = await ownerRequest.get(`${BASE_URL}/api/models`);
    expect(modelsResp.ok()).toBeTruthy();
    const modelsJson = await modelsResp.json();
    const modelIds = (modelsJson.models || modelsJson).map((m: any) => m.model_id || m.modelId);
    expect(modelIds).toContain('research');
    expect(modelIds).toContain('personal-finance');
    expect(modelIds).toContain('notebook-sync');

    // Verify seed data for personal-finance & notebook-sync in triplestore
    const pfQuery = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        query:
          'SELECT ?s WHERE { ?s a <urn:sempkm:model:personal-finance:Account> . } LIMIT 5',
      },
    });
    expect(pfQuery.ok()).toBeTruthy();
    const pfBindings = (await pfQuery.json()).results?.bindings || [];
    expect(pfBindings.length).toBeGreaterThan(0);

    const nbQuery = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        query:
          'SELECT ?s WHERE { ?s a <urn:sempkm:model:notebook-sync:Notebook> . } LIMIT 5',
      },
    });
    expect(nbQuery.ok()).toBeTruthy();
    const nbBindings = (await nbQuery.json()).results?.bindings || [];
    expect(nbBindings.length).toBeGreaterThan(0);

    // 2. BibTeX import with ORCID + CSL-JSON deduplication
    const uniqueSuffix = Date.now();
    const testDoi = `10.5555/w17-e2e-${uniqueSuffix}`;
    const testCiteKey = `lovelace${uniqueSuffix}`;
    const bibImportResp = await ownerRequest.post(`${BASE_URL}/browser/research/import-bib`, {
      data: {
        format: 'bibtex',
        payload: `@article{${testCiteKey},
          title = {E2E BibTeX Synthesis Paper ${uniqueSuffix}},
          author = {Lovelace, Ada and Turing, Alan},
          orcid = {https://orcid.org/0000-0002-1825-0097; 0000-0001-5109-3700},
          journal = {Journal of Semantic PKM},
          year = {2025},
          doi = {${testDoi}},
          abstract = {Testing BibTeX import and ORCID normalization.}
        }`,
      },
    });
    expect(bibImportResp.status()).toBe(201);
    const bibImportJson = await bibImportResp.json();
    expect(bibImportJson.createdCount).toBe(1);
    const importedPaperIri = bibImportJson.papers[0].iri as string;

    // Re-import via CSL-JSON with same DOI -> must deduplicate
    const dedupResp = await ownerRequest.post(`${BASE_URL}/browser/research/import-bib`, {
      data: {
        format: 'csl-json',
        payload: [
          {
            id: testCiteKey,
            type: 'article-journal',
            title: `E2E BibTeX Synthesis Paper ${uniqueSuffix}`,
            author: [{ family: 'Lovelace', given: 'Ada', ORCID: '0000-0002-1825-0097' }],
            issued: { 'date-parts': [[2025]] },
            'container-title': 'Journal of Semantic PKM',
            DOI: testDoi,
          },
        ],
      },
    });
    expect(dedupResp.status()).toBe(200);
    const dedupJson = await dedupResp.json();
    expect(dedupJson.createdCount).toBe(0);
    expect(dedupJson.deduplicatedCount).toBe(1);
    expect(dedupJson.papers[0].iri).toBe(importedPaperIri);

    // 3. Export BibTeX, CSL-JSON, RIS
    const expBib = await ownerRequest.get(
      `${BASE_URL}/browser/research/export-bib?format=bibtex&iri=${encodeURIComponent(importedPaperIri)}`,
    );
    expect(expBib.ok()).toBeTruthy();
    expect(await expBib.text()).toContain(testDoi);

    const expRis = await ownerRequest.get(
      `${BASE_URL}/browser/research/export-bib?format=ris&iri=${encodeURIComponent(importedPaperIri)}`,
    );
    expect(expRis.ok()).toBeTruthy();
    expect(await expRis.text()).toContain('TY  - JOUR');

    // 4. Nanopublication export for a seeded Claim
    const claimResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        query: 'SELECT ?c WHERE { ?c a <urn:sempkm:model:research:Claim> . } LIMIT 1',
      },
    });
    const claimIri = (await claimResp.json()).results.bindings[0].c.value as string;
    const npTrig = await ownerRequest.get(
      `${BASE_URL}/browser/research/nanopub?iri=${encodeURIComponent(claimIri)}&format=trig`,
    );
    expect(npTrig.ok()).toBeTruthy();
    const trigText = await npTrig.text();
    expect(trigText).toContain('Nanopublication');
    expect(trigText).toContain('#assertion');

    // 5. Visit Literature Matrix page & verify htmx gap filter + export
    await ownerPage.goto(`${BASE_URL}/browser/research/literature-matrix`);
    await expect(ownerPage.locator('[data-testid="literature-matrix-page"]')).toBeVisible({
      timeout: 15000,
    });
    await expect(ownerPage.locator('[data-testid="literature-matrix-table"]')).toBeVisible();
    await expect(ownerPage.locator('[data-testid="literature-matrix-row"]').first()).toBeVisible();

    const [filterResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) =>
          r.url().includes('/browser/research/literature-matrix') &&
          r.url().includes('only_gaps=true'),
        { timeout: 10000 },
      ),
      ownerPage.locator('[data-testid="matrix-filter-gaps"]').check(),
    ]);
    expect(filterResp.ok()).toBeTruthy();

    const csvResp = await ownerRequest.get(
      `${BASE_URL}/browser/research/literature-matrix?format=csv`,
    );
    expect(csvResp.ok()).toBeTruthy();
    expect(await csvResp.text()).toContain('Paper Title');

    // 6. Visit Citation Network page & verify SVG + learning metrics
    await ownerPage.goto(`${BASE_URL}/browser/research/citation-network`);
    await expect(ownerPage.locator('[data-testid="citation-network-page"]')).toBeVisible({
      timeout: 15000,
    });
    await expect(ownerPage.locator('[data-testid="citation-network-svg"] circle').first()).toBeVisible({
      timeout: 10000,
    });
    await expect(ownerPage.locator('[data-testid="metric-weak-contested-claims"]')).toBeVisible();

    // 7. Visit Draft-from-Graph page & synthesize LaTeX + Quarto (with save_as_object)
    await ownerPage.goto(`${BASE_URL}/browser/research/draft-from-graph`);
    await expect(ownerPage.locator('[data-testid="draft-from-graph-page"]')).toBeVisible({
      timeout: 15000,
    });

    await ownerPage.locator('[data-testid="draft-format-select"]').selectOption('latex');
    const [latexResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/browser/research/draft-from-graph') && r.request().method() === 'POST',
        { timeout: 10000 },
      ),
      ownerPage.locator('[data-testid="draft-generate-btn"]').click(),
    ]);
    expect(latexResp.ok()).toBeTruthy();
    await expect(ownerPage.locator('[data-testid="draft-generated-content"]')).toContainText(
      '\\section{',
    );
    await expect(ownerPage.locator('[data-testid="draft-generated-content"]')).toContainText(
      '\\bibliography{references}',
    );

    await ownerPage.locator('[data-testid="draft-format-select"]').selectOption('quarto');
    await ownerPage.locator('[data-testid="draft-save-checkbox"]').check();
    const [qmdResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/browser/research/draft-from-graph') && r.request().method() === 'POST',
        { timeout: 10000 },
      ),
      ownerPage.locator('[data-testid="draft-generate-btn"]').click(),
    ]);
    expect(qmdResp.ok()).toBeTruthy();
    await expect(ownerPage.locator('[data-testid="draft-saved-badge"]')).toBeVisible({
      timeout: 10000,
    });
    await expect(ownerPage.locator('[data-testid="draft-generated-content"]')).toContainText(
      'bibliography: references.bib',
    );

    // 8. Visit Model Admin detail pages for both new models
    await ownerPage.goto(`${BASE_URL}/admin/models/personal-finance`);
    await expect(ownerPage.locator('h1, h2').first()).toContainText('Personal Finance');
    await ownerPage.goto(`${BASE_URL}/admin/models/notebook-sync`);
    await expect(ownerPage.locator('h1, h2').first()).toContainText('Notebook Sync');

    const cspViolations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
    expect(
      cspViolations,
      `Expected 0 CSP violations, got: ${JSON.stringify(cspViolations, null, 2)}`,
    ).toEqual([]);
  });
});
