/**
 * Hypothes.is Web & PDF Annotation Integration (res-hyp / GH #121) E2E Tests
 *
 * Covers:
 * - Settings -> Hypothes.is configuration UI: SSRF URL rejection, encrypted token masking
 * - Offline fixture sync through Settings UI -> idempotent W3C Web Annotation RDF creation
 * - Idempotent re-sync via sempkm:hypothesisId / object.upsert (0 duplicates)
 * - Auto-linking to res:Paper via normalized DOI/URL
 * - Split-Pane Paper Reader -> Annotations sidebar tab + one-click Promote to Claim & Evidence
 * - SPARQL verification of oa:Annotation, oa:TextQuoteSelector, oa:TextPositionSelector, tags, links
 * - Zero SHACL Violations and zero strict CSP violations
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEL } from '../../helpers/selectors';
import { openObjectTab } from '../../helpers/dockview';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

test.describe('Hypothes.is Annotation Integration (GH #121)', () => {
  test('settings, SSRF guard, idempotent fixture sync, Paper Reader sidebar & Claim/Evidence promotion', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const cleanupEventIris: string[] = [];
    const runTag = Date.now();
    const paperDoi = `https://doi.org/10.5555/e2e-hyp-${runTag}`;
    const dxDoi = `http://dx.doi.org/10.5555/e2e-hyp-${runTag}`;
    const ann1Id = `e2e-hyp-ann-1-${runTag}`;
    const ann2Id = `e2e-hyp-ann-2-${runTag}`;

    // Ensure `research` Mental Model is installed and upgraded with latest oa:Annotation shapes
    await ownerRequest.post(`${BASE_URL}/api/models/install`, {
      data: { path: '/app/models/research' },
    });
    await ownerRequest.post(`${BASE_URL}/api/models/research/upgrade`);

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
      // 1. Create a res:Paper with known DOI so Hypothes.is sync can auto-link to it
      const paperResp = await ownerRequest.post(`${BASE_URL}/browser/research/import`, {
        data: {
          title: `Hypothes.is E2E Paper ${runTag}`,
          authors: 'Lovelace, Ada',
          year: '2026',
          venue: 'SemPKM Test Conf',
          doi: paperDoi,
          paper_type: 'journal-article',
          abstract: 'Paper used for testing Hypothes.is annotation sync and promotion.',
          body: '# Paper Body\n\nEvent-sourced annotations anchor directly to research claims.',
        },
      });
      expect(paperResp.status()).toBe(201);
      const paperJson = await paperResp.json();
      const paperIri = paperJson.iri as string;
      if (paperJson.eventIri) cleanupEventIris.push(paperJson.eventIri);

      // 2. Open Settings -> Hypothes.is category
      await ownerPage.evaluate(() => {
        if (typeof (window as any).SemPKM?.openSettingsTab === 'function') {
          (window as any).SemPKM.openSettingsTab();
        }
      });
      await ownerPage.waitForSelector(SEL.settings.page, { timeout: 10000 });
      const hypTabBtn = ownerPage.locator('[data-testid="settings-tab-hypothesis"]');
      await hypTabBtn.click();
      await expect(hypTabBtn).toHaveClass(/active/);

      const hypPanel = ownerPage.locator('#category-hypothesis');
      await expect(hypPanel).toBeVisible();

      // 3. Verify SSRF guard rejects loopback URL in both UI and REST API
      const apiSsrfResp = await ownerRequest.put(`${BASE_URL}/api/hypothesis/config`, {
        data: { username: 'alice', api_base_url: 'http://127.0.0.1:9999/api' },
      });
      expect(apiSsrfResp.status()).toBe(400);

      await hypPanel.locator('[data-testid="hypothesis-username-input"]').fill('alice');
      await hypPanel.locator('[data-testid="hypothesis-base-url-input"]').fill('http://127.0.0.1:9999/api');
      const [ssrfResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/hypothesis/settings') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        hypPanel.locator('[data-testid="hypothesis-save-btn"]').click(),
      ]);
      expect(ssrfResp.ok()).toBeTruthy();
      await expect(ownerPage.locator('[data-testid="hypothesis-settings-error"]')).toContainText('SSRF blocked');

      // 4. Save valid Hypothes.is config and verify token masking
      await hypPanel.locator('[data-testid="hypothesis-token-input"]').fill('e2e-secret-hyp-token');
      await hypPanel.locator('[data-testid="hypothesis-username-input"]').fill('alice');
      await hypPanel.locator('[data-testid="hypothesis-group-input"]').fill('__world__');
      await hypPanel.locator('[data-testid="hypothesis-base-url-input"]').fill('https://hypothes.is/api');

      const [saveResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/hypothesis/settings') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        hypPanel.locator('[data-testid="hypothesis-save-btn"]').click(),
      ]);
      expect(saveResp.ok()).toBeTruthy();
      await expect(ownerPage.locator('[data-testid="hypothesis-settings-status"]')).toContainText('saved');
      await expect(ownerPage.locator('[data-testid="hypothesis-token-set-badge"]')).toBeVisible();

      const cfgResp = await ownerRequest.get(`${BASE_URL}/api/hypothesis/config`);
      expect(cfgResp.ok()).toBeTruthy();
      const cfgJson = await cfgResp.json();
      expect(cfgJson.token_set).toBe(true);
      expect(JSON.stringify(cfgJson)).not.toContain('e2e-secret-hyp-token');

      // 5. Sync offline fixture payload via Settings UI & verify auto-link + idempotency
      const fixturePayload = JSON.stringify({
        rows: [
          {
            id: ann1Id,
            created: '2026-03-01T14:20:00+00:00',
            updated: '2026-03-01T14:30:00+00:00',
            user: 'acct:alice@hypothes.is',
            uri: dxDoi,
            text: 'Event-sourced annotations preserve scholarly provenance.',
            tags: ['research', 'provenance'],
            group: '__world__',
            document: { title: ['Hypothes.is E2E Paper'] },
            target: [
              {
                source: dxDoi,
                selector: [
                  {
                    type: 'TextQuoteSelector',
                    exact: 'Event-sourced annotations anchor directly to research claims.',
                    prefix: '# Paper Body\n\n',
                    suffix: '',
                  },
                  {
                    type: 'TextPositionSelector',
                    start: 14,
                    end: 75,
                  },
                ],
              },
            ],
          },
          {
            id: ann2Id,
            created: '2026-03-01T15:00:00+00:00',
            updated: '2026-03-01T15:00:00+00:00',
            user: 'acct:alice@hypothes.is',
            uri: `https://notes.example.org/unlinked-${runTag}`,
            text: 'General web highlight.',
            tags: ['web'],
            group: '__world__',
            target: [
              {
                source: `https://notes.example.org/unlinked-${runTag}`,
                selector: [
                  {
                    type: 'TextQuoteSelector',
                    exact: 'General web highlight quote.',
                    prefix: '',
                    suffix: '',
                  },
                ],
              },
            ],
          },
        ],
      });

      await ownerPage.locator('.hypothesis-fixture-details summary').click();
      await ownerPage.locator('[data-testid="hypothesis-fixture-input"]').fill(fixturePayload);

      const [sync1Resp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/hypothesis/sync') && r.request().method() === 'POST',
          { timeout: 15000 },
        ),
        ownerPage.locator('[data-testid="hypothesis-sync-now-btn"]').click(),
      ]);
      expect(sync1Resp.ok()).toBeTruthy();
      await expect(ownerPage.locator('[data-testid="hypothesis-settings-status"]')).toContainText(
        'Synced 2 annotation(s): 2 created, 0 updated, 0 unchanged, 1 auto-linked.',
      );

      // Re-sync the identical fixture payload -> verify 0 created, 2 unchanged (idempotent)
      await ownerPage.locator('.hypothesis-fixture-details summary').click();
      await ownerPage.locator('[data-testid="hypothesis-fixture-input"]').fill(fixturePayload);
      const [sync2Resp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/hypothesis/sync') && r.request().method() === 'POST',
          { timeout: 15000 },
        ),
        ownerPage.locator('[data-testid="hypothesis-sync-now-btn"]').click(),
      ]);
      expect(sync2Resp.ok()).toBeTruthy();
      await expect(ownerPage.locator('[data-testid="hypothesis-settings-status"]')).toContainText(
        'Synced 2 annotation(s): 0 created, 0 updated, 2 unchanged, 1 auto-linked.',
      );

      // 6. Return to Workspace -> Open Paper tab -> Split-Pane Paper Reader -> Annotations tab -> Promote to Claim & Evidence
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);
      await openObjectTab(ownerPage, paperIri, `Hypothes.is E2E Paper ${runTag}`);

      const paperTab = ownerPage.locator(`.object-tab[data-object-iri="${paperIri}"]`);
      await expect(paperTab).toBeVisible({ timeout: 10000 });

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

      const annTab = split.locator('[data-testid="extract-tab-annotations"]');
      await expect(annTab).toContainText('Annotations (1)');
      await annTab.click();

      const annCard = split.locator('[data-testid="hypothesis-annotation-card"]').first();
      await expect(annCard).toBeVisible();
      await expect(annCard.locator('[data-testid="hypothesis-ann-quote"]')).toContainText(
        'Event-sourced annotations anchor directly to research claims.',
      );
      await expect(annCard.locator('[data-testid="hypothesis-ann-comment"]')).toContainText(
        'Event-sourced annotations preserve scholarly provenance.',
      );

      // One-click Promote to Claim
      const [promClaimResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/hypothesis/promote') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        annCard.locator('[data-testid="promote-to-claim-btn"]').click(),
      ]);
      expect(promClaimResp.status()).toBe(201);
      const promClaimJson = await promClaimResp.json();
      if (promClaimJson.event_iri) cleanupEventIris.push(promClaimJson.event_iri);
      const promotedClaimIri = promClaimJson.claim_iri as string;
      expect(promotedClaimIri).toBeTruthy();

      await expect(split.locator('[data-testid="research-claims-list"]')).toContainText(
        'Event-sourced annotations preserve scholarly provenance.',
      );
      await expect(
        split.locator('[data-testid="hypothesis-annotation-card"]').first().locator('[data-testid="hypothesis-promoted-badges"]'),
      ).toContainText('Claim');

      // One-click Promote to Evidence (linked to the promoted Claim)
      await expect(split.locator('[data-testid="hyp-evidence-claim-select"]')).toHaveValue(promotedClaimIri);
      const [promEvResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/hypothesis/promote') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        split.locator('[data-testid="promote-to-evidence-btn"]').first().click(),
      ]);
      expect(promEvResp.status()).toBe(201);
      const promEvJson = await promEvResp.json();
      if (promEvJson.event_iri) cleanupEventIris.push(promEvJson.event_iri);
      const promotedEvIri = promEvJson.evidence_iri as string;
      expect(promotedEvIri).toBeTruthy();

      // 7. Verify W3C Web Annotation RDF triples, selectors, auto-link & promotions via SPARQL
      const sparqlResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: {
          query: `
            PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
            PREFIX oa: <http://www.w3.org/ns/oa#>
            PREFIX res: <urn:sempkm:model:research:>
            PREFIX sempkm: <urn:sempkm:>
            SELECT ?ann ?exact ?prefix ?start ?end ?linked ?claim ?ev WHERE {
              GRAPH <urn:sempkm:current> {
                ?ann a oa:Annotation ;
                     sempkm:hypothesisId "${ann1Id}" ;
                     oa:hasTarget ?spec ;
                     res:annotatedResource ?linked ;
                     res:promotedClaim ?claim ;
                     res:promotedEvidence ?ev .
                ?spec oa:hasSelector ?qSel, ?pSel .
                ?qSel a oa:TextQuoteSelector ;
                      oa:exact ?exact ;
                      oa:prefix ?prefix .
                ?pSel a oa:TextPositionSelector ;
                      oa:start ?start ;
                      oa:end ?end .
              }
            }
          `,
        },
      });
      expect(sparqlResp.ok()).toBeTruthy();
      const sparqlJson = await sparqlResp.json();
      const bindings = sparqlJson.results?.bindings || [];
      expect(bindings.length).toBeGreaterThanOrEqual(1);
      const annIri = bindings[0].ann.value as string;
      expect(bindings[0].exact.value).toBe('Event-sourced annotations anchor directly to research claims.');
      expect(bindings[0].start.value).toBe('14');
      expect(bindings[0].end.value).toBe('75');
      expect(bindings[0].linked.value).toBe(paperIri);
      expect(bindings[0].claim.value).toBe(promotedClaimIri);

      // 8. Verify zero SHACL Violations for synced Annotation, Claim, and Evidence
      await waitForIdle(ownerPage);
      for (const iri of [annIri, promotedClaimIri, promotedEvIri]) {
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
