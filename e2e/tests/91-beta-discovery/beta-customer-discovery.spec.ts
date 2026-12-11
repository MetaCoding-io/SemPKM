/**
 * Beta Customer Discovery & Cohort Hub (GH #147) E2E Tests
 *
 * Covers:
 * - Complaint corpus API (/api/hypothesis/discovery/corpus) inside Docker (container fallback)
 * - Strict-CSP htmx Discovery Hub UI (/browser/hypothesis/discovery) with 0 CSP violations
 * - Participant registration, interview capture with taxonomy tag chips & evidence scoring,
 *   and stage progression (recruited/screened -> interviewed -> active_beta)
 * - Dedicated named graph isolation (urn:sempkm:beta-discovery vs urn:sempkm:current)
 * - Live cross-link to Wave 15 Docs Feedback confusion clusters (/browser/hypothesis/docs-feedback)
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';

test.describe('Beta Customer Discovery & Cohort Hub (GH #147)', () => {
  test('corpus fallback, strict-CSP discovery hub, RDF graph isolation, and docs-feedback cross-link', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const runTag = Date.now();
    const handle = `ChuckHaas_${runTag}`;
    const webid = `acct:e2e_discovery_${runTag}@hypothes.is`;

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

    // 1. Corpus endpoint (verifies embedded fallback in Docker container)
    const corpusResp = await ownerRequest.get(`${BASE_URL}/api/hypothesis/discovery/corpus`);
    expect(corpusResp.status()).toBe(200);
    const corpusJson = await corpusResp.json();
    expect(corpusJson.total_discussions).toBe(59);
    expect(corpusJson.taxonomy.length).toBe(11);

    // 2. Seed a live docs feedback annotation from our beta participant WebID
    const syncResp = await ownerRequest.post(`${BASE_URL}/api/hypothesis/sync`, {
      data: {
        docs_commit: `e2e-disc-${runTag}`,
        fixture_annotations: [
          {
            id: `e2e-disc-doc-${runTag}`,
            created: '2026-12-11T10:00:00+00:00',
            updated: '2026-12-11T10:00:00+00:00',
            user: webid,
            uri: `${BASE_URL}/guide/50-federation.md`,
            text: `E2E discovery cross-link feedback ${runTag}`,
            tags: ['beta-docs'],
            group: '__world__',
            docs_commit: `e2e-disc-${runTag}`,
            target: [
              {
                source: `${BASE_URL}/guide/50-federation.md`,
                selector: [
                  {
                    type: 'TextQuoteSelector',
                    exact: 'The INBOX panel receives four kinds of notifications:',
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

    // 3. Load strict-CSP Discovery Hub UI
    const hubResp = await ownerPage.goto(`${BASE_URL}/browser/hypothesis/discovery`);
    expect(hubResp?.status()).toBe(200);
    const hubCsp = hubResp?.headers()['content-security-policy'] || '';
    expect(hubCsp).toContain("script-src 'self' 'nonce-");
    expect(hubCsp.split('style-src')[0]).not.toContain("'unsafe-inline'");

    await expect(ownerPage.locator('[data-testid="beta-discovery-hub"]')).toBeVisible();
    await expect(ownerPage.locator('[data-testid="taxonomy-row"]')).toHaveCount(11);
    await expect(ownerPage.locator('[data-testid="discovery-docs-feedback-link"]')).toBeVisible();

    // 4. Register participant via htmx form
    const pForm = ownerPage.locator('[data-testid="discovery-participant-form"]');
    await pForm.locator('input[name="handle"]').fill(handle);
    await pForm.locator('input[name="channel"]').fill('Obsidian Forum');
    await pForm.locator('input[name="primary_tools"]').fill('Obsidian, Templates');
    await pForm.locator('input[name="doc_feedback_webid"]').fill(webid);
    await pForm.locator('label.bd-chip', { hasText: 'schema drift' }).click();

    await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/browser/hypothesis/discovery/participants') && r.request().method() === 'POST',
      ),
      pForm.locator('[data-testid="discovery-participant-submit"]').click(),
    ]);

    const pRow = ownerPage.locator(`[data-testid="discovery-participant-row"][data-handle="${handle}"]`);
    await expect(pRow).toBeVisible();
    const participantId = await pRow.getAttribute('data-participant-id');
    expect(participantId).toBeTruthy();

    // 5. Capture structured interview note with taxonomy tag chips & evidence score 5
    const iForm = ownerPage.locator('[data-testid="discovery-interview-form"]');
    await iForm.locator('select[name="participant_id"]').selectOption(participantId!);
    await iForm.locator('input[name="date"]').fill('2026-12-11');
    await iForm.locator('select[name="evidence_score"]').selectOption('5');
    await iForm.locator('input[name="message_resonance"]').fill('Schema A: immediately describes my problem');
    await iForm.locator('[data-testid="interview-pain-tag-chip"][data-tag="schema drift"]').click();
    await iForm.locator('[data-testid="interview-pain-tag-chip"][data-tag="relationship semantics"]').click();
    await iForm.locator('textarea[name="key_quotes"]').fill(`E2E quote ${runTag}: Changing a Book type should propagate.`);
    await iForm.locator('input[name="follow_up_action"]').fill('Onboard to v2.7.0+ active beta');

    await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/browser/hypothesis/discovery/interviews') && r.request().method() === 'POST',
      ),
      iForm.locator('[data-testid="discovery-interview-submit"]').click(),
    ]);

    await expect(
      ownerPage.locator('[data-testid="discovery-interview-card"]', { hasText: `E2E quote ${runTag}` }),
    ).toBeVisible();

    const schemaScoreText = await ownerPage
      .locator('[data-testid="taxonomy-row"][data-tag="schema drift"] [data-testid="taxonomy-weighted-score"]')
      .textContent();
    expect(Number((schemaScoreText || '0').trim())).toBeGreaterThanOrEqual(5);

    // 6. Transition participant stage to active_beta via htmx inline form
    const pRowAfter = ownerPage.locator(`[data-testid="discovery-participant-row"][data-participant-id="${participantId}"]`);
    await pRowAfter.locator('select[name="stage"]').selectOption('active_beta');
    await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes(`/participants/${participantId}/stage`) && r.request().method() === 'POST',
      ),
      pRowAfter.locator('[data-testid="participant-stage-submit"]').click(),
    ]);
    await expect(ownerPage.locator('[data-testid="discovery-status-banner"]')).toContainText(
      `Updated ${handle} stage to active_beta.`,
    );

    // 7. Verify summary cross-link & dedicated graph isolation via API/SPARQL
    const sumResp = await ownerRequest.get(`${BASE_URL}/api/hypothesis/discovery/summary`);
    expect(sumResp.status()).toBe(200);
    const sumJson = await sumResp.json();
    expect(sumJson.graph_iri).toBe('urn:sempkm:beta-discovery');
    expect(sumJson.docs_feedback_summary.open_cluster_count).toBeGreaterThanOrEqual(1);
    expect(sumJson.docs_feedback_summary.matched_participant_count).toBeGreaterThanOrEqual(1);

    const leakCheck = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        query: `ASK { GRAPH <urn:sempkm:current> { ?s a <urn:sempkm:vocab:BetaParticipant> . } }`,
        all_graphs: true,
      },
    });
    expect(leakCheck.status()).toBe(200);
    expect((await leakCheck.json()).boolean).toBe(false);

    const graphCheck = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        query: `ASK { GRAPH <urn:sempkm:beta-discovery> { <urn:sempkm:beta-discovery:participant:${participantId}> <urn:sempkm:vocab:stage> "active_beta" . } }`,
        all_graphs: true,
      },
    });
    expect(graphCheck.status()).toBe(200);
    expect((await graphCheck.json()).boolean).toBe(true);

    // 8. Navigate via cross-link to /browser/hypothesis/docs-feedback
    await Promise.all([
      ownerPage.waitForURL('**/browser/hypothesis/docs-feedback'),
      ownerPage.locator('[data-testid="discovery-docs-feedback-link"]').click(),
    ]);
    await expect(ownerPage.locator('[data-testid="docs-feedback-dashboard"]')).toBeVisible();

    // 9. Zero strict CSP violations
    const violations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
    expect(violations).toEqual([]);
  });
});
