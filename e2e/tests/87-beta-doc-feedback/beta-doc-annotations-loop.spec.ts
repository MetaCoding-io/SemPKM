/**
 * Beta Docs Annotation Feedback Loop (GH #142) E2E Tests
 *
 * Covers:
 * - Numberless canonical guide route (/guide/spatial-canvas -> 28-spatial-canvas.md) + <head> metadata
 * - Legacy chapter 301 redirect (/guide/27-spatial-canvas -> /guide/28-spatial-canvas.md)
 * - Static viewer (/docs/guide/index.html) dynamic <link rel="canonical"> + data-doc-uri updates
 * - Offline Hypothes.is fixture sync normalizing guide URLs to urn:sempkm:doc:<slug> + docsCommit
 * - Opt-in share isolation: rejects non-doc/private PKM objects, copies only urn:sempkm:doc:* triples
 * - Strict-CSP maintainer triage UI (/browser/hypothesis/docs-feedback): ranked clusters,
 *   "Passage Rewritten — Verify & Close" badge, oa:replying reply, and Verify & Close transition
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';

test.describe('Beta Docs Annotation Feedback Loop (GH #142)', () => {
  test('canonical guide metadata, opt-in shared graph isolation, clustered triage, reply & close with 0 CSP violations', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const runTag = Date.now();
    const docAnn1Id = `e2e-doc-ann-1-${runTag}`;
    const docAnn2Id = `e2e-doc-ann-2-${runTag}`;
    const docRewrittenId = `e2e-doc-rewritten-${runTag}`;
    const privatePaperAnnId = `e2e-paper-private-${runTag}`;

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

    // 1. Canonical slug resolution + <head> metadata on /guide/spatial-canvas
    const slugResp = await ownerPage.goto(`${BASE_URL}/guide/spatial-canvas`);
    expect(slugResp?.status()).toBe(200);
    await expect(ownerPage.locator('link[rel="canonical"]')).toHaveAttribute(
      'href',
      'https://docs.sempkm.metacoding.io/guide/spatial-canvas',
    );
    await expect(ownerPage.locator('meta[name="sempkm-doc-uri"]')).toHaveAttribute(
      'content',
      'urn:sempkm:doc:spatial-canvas',
    );
    const docsCommit = await ownerPage.locator('meta[name="sempkm-docs-commit"]').getAttribute('content');
    expect(docsCommit).toBeTruthy();

    // Legacy chapter redirect check
    const legResp = await ownerRequest.get(`${BASE_URL}/guide/27-spatial-canvas`, {
      maxRedirects: 0,
    });
    expect(legResp.status()).toBe(301);
    expect(legResp.headers()['location']).toBe('/guide/28-spatial-canvas.md');

    // Static guide viewer dynamic canonical + data-doc-uri update
    await ownerPage.goto(`${BASE_URL}/docs/guide/index.html#50-federation`);
    await ownerPage.waitForFunction(
      () =>
        document.documentElement.getAttribute('data-doc-uri') === 'urn:sempkm:doc:federation' &&
        document.querySelector('link[rel="canonical"]')?.getAttribute('href') ===
          'https://docs.sempkm.metacoding.io/guide/federation',
      undefined,
      { timeout: 10000 },
    );

    // 2. Sync fixture doc annotations + 1 rewritten-commit annotation + 1 non-doc annotation
    const syncResp = await ownerRequest.post(`${BASE_URL}/api/hypothesis/sync`, {
      data: {
        docs_commit: docsCommit || 'e2e-live-commit',
        fixture_annotations: [
          {
            id: docAnn1Id,
            created: '2026-06-01T10:00:00+00:00',
            updated: '2026-06-01T10:00:00+00:00',
            user: 'acct:beta_alice@hypothes.is',
            uri: `${BASE_URL}/guide/51-federation.md`,
            text: `E2E confusion ${runTag}: does pull sync fetch tombstones?`,
            tags: ['beta-docs'],
            group: '__world__',
            docs_commit: docsCommit || 'e2e-live-commit',
            target: [
              {
                source: `${BASE_URL}/guide/51-federation.md`,
                selector: [
                  {
                    type: 'TextQuoteSelector',
                    exact: "Sync is a pull: your instance asks a remote member's instance for everything that changed in the shared graph since your last sync.",
                    prefix: '',
                    suffix: '',
                  },
                ],
              },
            ],
          },
          {
            id: docAnn2Id,
            created: '2026-06-01T10:05:00+00:00',
            updated: '2026-06-01T10:05:00+00:00',
            user: 'acct:beta_bob@hypothes.is',
            uri: 'https://docs.sempkm.metacoding.io/guide/federation',
            text: `E2E confusion ${runTag}: clarify pull sync interval.`,
            tags: ['beta-docs'],
            group: '__world__',
            docs_commit: docsCommit || 'e2e-live-commit',
            target: [
              {
                source: 'https://docs.sempkm.metacoding.io/guide/federation',
                selector: [
                  {
                    type: 'TextQuoteSelector',
                    exact: "your instance asks a remote member's instance for everything that changed in the shared graph",
                    prefix: '',
                    suffix: '',
                  },
                ],
              },
            ],
          },
          {
            id: docRewrittenId,
            created: '2026-06-01T10:10:00+00:00',
            updated: '2026-06-01T10:10:00+00:00',
            user: 'acct:beta_carol@hypothes.is',
            uri: `${BASE_URL}/docs/guide/index.html#27-spatial-canvas`,
            text: `Old canvas passage ${runTag} no longer exists.`,
            tags: ['beta-docs'],
            group: '__world__',
            docs_commit: 'ancient-e2e-commit-000',
            target: [
              {
                source: `${BASE_URL}/docs/guide/index.html#27-spatial-canvas`,
                selector: [
                  {
                    type: 'TextQuoteSelector',
                    exact: 'Completely obsolete paragraph removed in spatial canvas rewrite with zero overlap.',
                    prefix: '',
                    suffix: '',
                  },
                ],
              },
            ],
          },
          {
            id: privatePaperAnnId,
            created: '2026-06-01T10:15:00+00:00',
            updated: '2026-06-01T10:15:00+00:00',
            user: 'acct:beta_alice@hypothes.is',
            uri: `https://doi.org/10.5555/private-${runTag}`,
            text: 'Private paper highlight that must never be shared as docs feedback.',
            tags: ['private'],
            group: '__world__',
            target: [
              {
                source: `https://doi.org/10.5555/private-${runTag}`,
                selector: [
                  {
                    type: 'TextQuoteSelector',
                    exact: 'Confidential paper quote.',
                    prefix: '',
                    suffix: '',
                  },
                ],
              },
            ],
          },
        ],
      },
    });
    expect(syncResp.status()).toBe(200);

    // Look up synced annotation IRIs
    const listResp = await ownerRequest.get(`${BASE_URL}/api/hypothesis/annotations`);
    expect(listResp.status()).toBe(200);
    const listJson = await listResp.json();
    const byHid = new Map<string, any>();
    for (const a of listJson.annotations) {
      byHid.set(a.hypothesis_id, a);
    }

    const ann1Iri = byHid.get(docAnn1Id)?.iri;
    const ann2Iri = byHid.get(docAnn2Id)?.iri;
    const rewrittenIri = byHid.get(docRewrittenId)?.iri;
    const privateAnnIri = byHid.get(privatePaperAnnId)?.iri;
    expect(ann1Iri).toBeTruthy();
    expect(ann2Iri).toBeTruthy();
    expect(rewrittenIri).toBeTruthy();
    expect(privateAnnIri).toBeTruthy();
    expect(byHid.get(docAnn1Id)?.doc_uri).toBe('urn:sempkm:doc:federation');

    // 3. Reject sharing non-doc annotation, then opt-in share ONLY doc annotations
    const badShare = await ownerRequest.post(`${BASE_URL}/api/hypothesis/docs-feedback/share`, {
      data: { annotation_iris: [privateAnnIri] },
    });
    expect(badShare.status()).toBe(400);

    const shareResp = await ownerRequest.post(`${BASE_URL}/api/hypothesis/docs-feedback/share`, {
      data: {
        annotation_iris: [ann1Iri, ann2Iri, rewrittenIri],
      },
    });
    expect(shareResp.status()).toBe(200);
    const shareJson = await shareResp.json();
    expect(shareJson.shared_count).toBe(3);
    expect(shareJson.shared_graph_iri).toMatch(/^urn:sempkm:shared:docs-feedback-/);

    // Verify private annotation did NOT leak into the shared graph via SPARQL
    const sparqlCheck = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        query: `ASK { GRAPH <${shareJson.shared_graph_iri}> { <${privateAnnIri}> ?p ?o . } }`,
      },
    });
    expect(sparqlCheck.status()).toBe(200);
    const sparqlJson = await sparqlCheck.json();
    expect(sparqlJson.boolean).toBe(false);

    // 4. Open strict-CSP maintainer triage dashboard
    const dashResp = await ownerPage.goto(`${BASE_URL}/browser/hypothesis/docs-feedback`);
    expect(dashResp?.status()).toBe(200);
    await expect(ownerPage.locator('[data-testid="docs-feedback-dashboard"]')).toBeVisible();

    const fedCard = ownerPage
      .locator('[data-testid="docs-feedback-cluster-card"][data-doc-slug="federation"]')
      .first();
    await expect(fedCard).toBeVisible();
    await expect(fedCard.locator('[data-testid="cluster-reporter-count"]')).toContainText('2 reporters');
    await expect(fedCard.locator('[data-testid="cluster-shared-badge"]')).toBeVisible();

    const rewrittenCard = ownerPage
      .locator('[data-testid="docs-feedback-cluster-card"][data-doc-slug="spatial-canvas"]')
      .first();
    await expect(rewrittenCard).toBeVisible();
    await expect(rewrittenCard.locator('[data-testid="cluster-anchor-badge"]')).toContainText(
      'Passage Rewritten — Verify & Close',
    );

    // 5. Maintainer replies on federation cluster -> oa:replying reply renders & status = responded
    await fedCard.locator('textarea[name="body"]').fill(`Maintainer reply ${runTag}: tombstones sync cleanly.`);
    await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/respond') && r.request().method() === 'POST',
      ),
      fedCard.locator('[data-testid="cluster-reply-submit"]').click(),
    ]);
    await expect(
      ownerPage
        .locator('[data-testid="docs-feedback-cluster-card"][data-doc-slug="federation"]')
        .first()
        .locator('[data-testid="cluster-reply-item"]'),
    ).toContainText(`Maintainer reply ${runTag}: tombstones sync cleanly.`);
    await expect(
      ownerPage
        .locator('[data-testid="docs-feedback-cluster-card"][data-doc-slug="federation"]')
        .first()
        .locator('[data-testid="cluster-status-badge"]'),
    ).toContainText('responded');

    // 6. Verify & Close on rewritten spatial-canvas cluster -> status = closed
    const rewrittenCardAfter = ownerPage
      .locator('[data-testid="docs-feedback-cluster-card"][data-doc-slug="spatial-canvas"]')
      .first();
    await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/status') && r.request().method() === 'POST',
      ),
      rewrittenCardAfter.locator('[data-testid="cluster-verify-close-btn"]').click(),
    ]);
    await expect(
      ownerPage
        .locator('[data-testid="docs-feedback-cluster-card"][data-doc-slug="spatial-canvas"]')
        .first()
        .locator('[data-testid="cluster-status-badge"]'),
    ).toContainText('closed');

    // 7. Zero strict CSP violations across the entire flow
    const violations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
    expect(violations).toEqual([]);
  });
});
