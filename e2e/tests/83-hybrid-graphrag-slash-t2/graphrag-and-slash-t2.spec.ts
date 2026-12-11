/**
 * Hybrid Vector + SPARQL RRF GraphRAG, CM6 Slash Commands Tier 2 & Proactive Gardening (GH #138)
 *
 * Tests:
 * 1. Incremental Entity-Context Embeddings (`POST /api/rag/index`) and Hybrid 3-leg
 *    Vector + Lucene FTS + 1-hop SPARQL RRF (`k=60`) GraphRAG (`POST /api/rag/ask` & `POST /api/ask`).
 * 2. CodeMirror 6 `/` slash commands Tier 2 (`/ask`, `/summarize`, `/suggest-links`, `/extract`)
 *    with strict CSP (zero inline handler violations or page errors).
 * 3. Proactive Knowledge Gardening Panel (`#gardening-section` inside `#right-pane-dynamic`)
 *    mounting on `sempkm:tab-activated`, scanning, and executing Approve (`edge.create` /
 *    `object.patch`) + Dismiss with persistence.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

function collectRuntimeViolations(page: import('@playwright/test').Page) {
  const cspViolations: string[] = [];
  const pageErrors: string[] = [];

  page.on('pageerror', (err) => {
    pageErrors.push(err.message);
  });
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const text = msg.text();
      if (text.includes('Content Security Policy') || text.includes('Refused to')) {
        cspViolations.push(text);
      }
    }
  });

  return {
    cspViolations,
    pageErrors,
    attachDomListener: () =>
      page.addInitScript(() => {
        (window as unknown as Record<string, unknown[]>).__e2eCspEvents = [];
        document.addEventListener('securitypolicyviolation', (ev) => {
          ((window as unknown as Record<string, unknown[]>).__e2eCspEvents).push({
            directive: ev.violatedDirective,
            blockedURI: ev.blockedURI,
          });
        });
      }),
    readDomViolations: () =>
      page.evaluate(
        () =>
          ((window as unknown as Record<string, unknown[]>).__e2eCspEvents || []) as Array<
            Record<string, string>
          >,
      ),
  };
}

async function undoEventsBestEffort(
  ownerRequest: import('@playwright/test').APIRequestContext,
  eventIris: string[],
) {
  for (let i = eventIris.length - 1; i >= 0; i--) {
    const iri = eventIris[i];
    if (!iri) continue;
    try {
      await ownerRequest.post(`${BASE_URL}/browser/events/${encodeURIComponent(iri)}/undo`);
    } catch {
      // ignore cleanup failures
    }
  }
}

test.describe('Hybrid GraphRAG, CM6 Slash Tier 2 & Proactive Gardening', () => {
  test('POST /api/rag/index and POST /api/rag/ask + /api/ask return RRF-fused grounded citations', async ({
    ownerRequest,
  }) => {
    const idxResp = await ownerRequest.post(`${BASE_URL}/api/rag/index`, {
      data: { force: false, drain_outbox: true },
    });
    expect(idxResp.ok()).toBeTruthy();
    const idxData = await idxResp.json();
    expect(idxData.total).toBeGreaterThanOrEqual(4);
    expect(idxData.model_id).toBeTruthy();

    for (const endpoint of ['/api/rag/ask', '/api/ask']) {
      const askResp = await ownerRequest.post(`${BASE_URL}${endpoint}`, {
        data: { query: 'How does Event Sourcing work in SemPKM?', top_k: 5 },
      });
      expect(askResp.ok()).toBeTruthy();
      const askData = await askResp.json();
      expect(askData.answer).toBeTruthy();
      expect(askData.retrieval_stats.k).toBe(60);
      expect(askData.retrieval_stats.vector_hits).toBeGreaterThanOrEqual(1);
      expect(Array.isArray(askData.citations)).toBeTruthy();
      expect(askData.citations.length).toBeGreaterThanOrEqual(1);
      const firstCit = askData.citations[0];
      expect(firstCit.iri).toBeTruthy();
      expect(firstCit.rrf_score).toBeGreaterThan(0);
      expect(Array.isArray(firstCit.legs)).toBeTruthy();
      expect(firstCit.legs.length).toBeGreaterThanOrEqual(1);
      expect(Array.isArray(firstCit.triples)).toBeTruthy();
    }
  });

  test('CM6 Slash Tier 2 (/ask, /summarize, /suggest-links, /extract) & Proactive Gardening Panel work with zero CSP violations', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const tracker = collectRuntimeViolations(ownerPage);
    await tracker.attachDomListener();

    const createdEvents: string[] = [];
    const suffix = Date.now();
    const noteTitle = `E2E GraphRAG Slash T2 ${suffix}`;

    try {
      // Ensure embeddings exist for seed objects
      const idxResp = await ownerRequest.post(`${BASE_URL}/api/rag/index`, {
        data: { force: false, drain_outbox: true },
      });
      expect(idxResp.ok()).toBeTruthy();

      // Create disposable Note with semantic overlap to Event Sourcing & Knowledge Management + actionable TODO
      const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.create',
          params: {
            type: TYPES.Note,
            properties: {
              'dcterms:title': noteTitle,
            },
          },
        },
      });
      expect(createResp.ok()).toBeTruthy();
      const createData = await createResp.json();
      if (createData?.event_iri) createdEvents.push(createData.event_iri);
      const noteIri = createData.results[0].iri as string;
      expect(noteIri).toBeTruthy();

      const bodyResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'body.set',
          params: {
            iri: noteIri,
            body: [
              'Event Sourcing records immutable semantic events in RDF named graphs.',
              'Knowledge Management links projects, concepts, and architectural decisions.',
              '- [ ] Benchmark RRF recall across SemPKM notes',
            ].join('\n'),
          },
        },
      });
      expect(bodyResp.ok()).toBeTruthy();
      const bodyData = await bodyResp.json();
      if (bodyData?.event_iri) createdEvents.push(bodyData.event_iri);

      // Index newly created note immediately so Gardening & Neighbors see it right away
      await ownerRequest.post(`${BASE_URL}/api/rag/index`, {
        data: { iris: [noteIri], drain_outbox: false },
      });

      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);
      await waitForIdle(ownerPage);

      // Open disposable Note tab
      await ownerPage.evaluate(
        ({ iri, title }) => {
          (window as unknown as { SemPKM?: { openTab?: (i: string, t: string) => void } }).SemPKM?.openTab?.(
            iri,
            title,
          );
        },
        { iri: noteIri, title: noteTitle },
      );

      await ownerPage.waitForSelector(`.dv-tab:has-text("${noteTitle}")`, { timeout: 10000 });
      await waitForIdle(ownerPage);

      // --- Part A: Proactive Gardening Panel (#gardening-section in #right-pane-dynamic) ---
      const gardeningSection = ownerPage.locator('#right-pane-dynamic #gardening-section');
      await expect(gardeningSection).toBeVisible({ timeout: 10000 });
      await expect(gardeningSection).toHaveAttribute('data-panel-name', 'gardening');

      // Wait for proactive scan/list to render at least one suggestion card
      const gardeningCards = gardeningSection.locator('[data-testid="gardening-card"]');
      await expect(gardeningCards.first()).toBeVisible({ timeout: 15000 });
      const initialCardCount = await gardeningCards.count();
      expect(initialCardCount).toBeGreaterThanOrEqual(1);

      // Approve the first suggestion via event-sourced command handler
      const approveRespPromise = ownerPage.waitForResponse(
        (res) =>
          res.url().includes('/api/rag/gardening/') &&
          res.url().includes('/approve') &&
          res.request().method() === 'POST',
      );
      await gardeningCards.first().locator('[data-testid="gardening-approve-btn"]').click();
      const approveResp = await approveRespPromise;
      expect(approveResp.ok()).toBeTruthy();
      const approveData = await approveResp.json();
      expect(approveData.status).toBe('approved');
      if (approveData?.event_iri) createdEvents.push(approveData.event_iri);

      await waitForIdle(ownerPage);

      // If another suggestion remains, test Dismiss
      const remainingCount = await gardeningCards.count();
      if (remainingCount > 0) {
        const dismissRespPromise = ownerPage.waitForResponse(
          (res) =>
            res.url().includes('/api/rag/gardening/') &&
            res.url().includes('/dismiss') &&
            res.request().method() === 'POST',
        );
        await gardeningCards.first().locator('[data-testid="gardening-dismiss-btn"]').click();
        const dismissResp = await dismissRespPromise;
        expect(dismissResp.ok()).toBeTruthy();
        const dismissData = await dismissResp.json();
        expect(dismissData.status).toBe('dismissed');
      }

      // --- Part B: CM6 `/` Slash Commands Tier 2 ---
      const modeToggle = ownerPage.locator('.mode-toggle').first();
      await modeToggle.waitFor({ state: 'visible', timeout: 10000 });
      await modeToggle.click();

      const cmContent = ownerPage.locator('.cm-content').first();
      await cmContent.waitFor({ state: 'visible', timeout: 10000 });
      await ownerPage.waitForFunction(
        (iri) =>
          Boolean(
            (window as unknown as { SemPKM?: { getEditor?: (id: string) => unknown } }).SemPKM
              ?.getEditor?.(iri),
          ),
        noteIri,
        { timeout: 10000 },
      );

      // Move cursor to end of document
      await cmContent.click();
      await ownerPage.keyboard.press('Control+End');
      await ownerPage.keyboard.press('Enter');

      const palette = ownerPage.locator('[data-testid="slash-command-palette"]');

      // Verify all 4 Tier 2 commands appear in the slash palette
      await ownerPage.keyboard.type('/', { delay: 20 });
      await expect(palette).toBeVisible({ timeout: 5000 });
      await expect(ownerPage.locator('[data-testid="slash-cmd-ask"]')).toBeVisible();
      await expect(ownerPage.locator('[data-testid="slash-cmd-summarize"]')).toBeVisible();
      await expect(ownerPage.locator('[data-testid="slash-cmd-suggest-links"]')).toBeVisible();
      await expect(ownerPage.locator('[data-testid="slash-cmd-extract"]')).toBeVisible();

      // 1. /summarize
      await ownerPage.locator('[data-testid="slash-cmd-summarize"]').click();
      await expect(cmContent).toContainText('> [!NOTE] Summary', { timeout: 10000 });
      await expect(palette).toBeHidden();

      // 2. /suggest-links
      await ownerPage.keyboard.press('Enter');
      await ownerPage.keyboard.type('/suggest', { delay: 20 });
      await expect(ownerPage.locator('[data-testid="slash-cmd-suggest-links"]')).toBeVisible();
      const nbRespPromise = ownerPage.waitForResponse(
        (res) => res.url().includes('/api/rag/neighbors') && res.request().method() === 'GET',
      );
      await ownerPage.locator('[data-testid="slash-cmd-suggest-links"]').click();
      const nbResp = await nbRespPromise;
      expect(nbResp.ok()).toBeTruthy();

      const firstNeighbor = ownerPage.locator('[data-testid="slash-neighbor-item-0"]');
      await expect(firstNeighbor).toBeVisible({ timeout: 10000 });
      await firstNeighbor.click();
      await expect(palette).toBeHidden();
      await expect(cmContent).toContainText('[[', { timeout: 5000 });

      // 3. /ask
      await ownerPage.keyboard.press('Enter');
      await ownerPage.keyboard.type('/ask', { delay: 20 });
      await expect(ownerPage.locator('[data-testid="slash-cmd-ask"]')).toBeVisible();
      await ownerPage.locator('[data-testid="slash-cmd-ask"]').click();

      const askInput = ownerPage.locator('[data-testid="slash-ask-input"]');
      await expect(askInput).toBeVisible({ timeout: 5000 });
      await askInput.fill('What is Event Sourcing?');

      const askRespPromise = ownerPage.waitForResponse(
        (res) => res.url().includes('/api/rag/ask') && res.request().method() === 'POST',
      );
      await ownerPage.locator('[data-testid="slash-ask-submit"]').click();
      const askResp = await askRespPromise;
      expect(askResp.ok()).toBeTruthy();

      const askInsertBtn = ownerPage.locator('[data-testid="slash-ask-insert"]');
      await expect(askInsertBtn).toBeVisible({ timeout: 10000 });
      await askInsertBtn.click();
      await expect(palette).toBeHidden();
      await expect(cmContent).toContainText('Based on your knowledge graph', { timeout: 5000 });

      // 4. /extract (commits via POST /api/commands)
      await ownerPage.keyboard.press('Enter');
      await ownerPage.keyboard.type('/extract', { delay: 20 });
      await expect(ownerPage.locator('[data-testid="slash-cmd-extract"]')).toBeVisible();

      const extRespPromise = ownerPage.waitForResponse(
        (res) => res.url().includes('/api/rag/extract') && res.request().method() === 'POST',
      );
      await ownerPage.locator('[data-testid="slash-cmd-extract"]').click();
      const extResp = await extRespPromise;
      expect(extResp.ok()).toBeTruthy();

      const applyBtn = ownerPage.locator('[data-testid="slash-extract-apply"]');
      await expect(applyBtn).toBeVisible({ timeout: 10000 });

      const cmdExecPromise = ownerPage.waitForResponse(
        (res) => res.url().includes('/api/commands') && res.request().method() === 'POST',
      );
      await applyBtn.click();
      const cmdExecResp = await cmdExecPromise;
      expect(cmdExecResp.ok()).toBeTruthy();
      const cmdExecData = await cmdExecResp.json();
      if (cmdExecData?.event_iri) createdEvents.push(cmdExecData.event_iri);
      await expect(palette).toBeHidden();

      // Strict CSP & zero page error check
      const domCsp = await tracker.readDomViolations();
      expect(domCsp).toEqual([]);
      expect(tracker.cspViolations).toEqual([]);
      expect(tracker.pageErrors).toEqual([]);
    } finally {
      await undoEventsBestEffort(ownerRequest, createdEvents);
    }
  });
});
