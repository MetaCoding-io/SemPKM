/**
 * PKM Part 2 (Wave 4 / GH #83) E2E Tests
 *
 * Covers all 4 capabilities end-to-end against the live stack with 0 CSP violations:
 * 1. [[wikilink]] lifecycle on Object Notes:
 *    - Editor autocomplete "Create Note" option & Read View unresolved "Create Note" popover
 *    - Saved Markdown body -> typed RDF edge sync (with deduplication)
 * 2. ![[embed]] inline note transclusion with sanitized rendering + cycle/self-embed protection
 * 3. Reference tooltip ~200-char hover preview excerpts
 * 4. "Unlinked Mentions" section in Relations panel + one-click CSP-safe link action
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED, TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

test.describe('PKM Part 2: Wikilinks, Embeds, Tooltips & Unlinked Mentions', () => {
  test('wikilink create-note & edge sync, ![[embed]] cycle guard, tooltip excerpt, and unlinked mentions', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const cleanupEventIris: string[] = [];

    const mainTitle = `PKM Main Note ${ts}`;
    const embedTitle = `PKM Embed Target ${ts}`;
    const longTargetTitle = `PKM Tooltip Target ${ts}`;
    const mentionTargetTitle = `Quantum Lattice ${ts}`;
    const mentionerTitle = `Mentioner Note ${ts}`;
    const unresolvedTitle = `Created From Wikilink ${ts}`;

    const longBody =
      '# Deep Topic\n\n' +
      'This **long reference note** explains semantic knowledge graphs in plain detail. ' +
      'Extra words follow to exceed two hundred characters easily so truncation is verified cleanly across the hover preview excerpt rendering path.';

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

    // Seed test objects via Command API
    const seedResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [
        {
          command: 'object.create',
          slot: 'main',
          params: {
            type: TYPES.Note,
            properties: { 'dcterms:title': mainTitle },
          },
        },
        {
          command: 'body.set',
          params: {
            iri: '@slot:main',
            body: 'Initial draft body.',
            predicate: 'urn:sempkm:model:basic-pkm:body',
          },
        },
        {
          command: 'object.create',
          slot: 'embed',
          params: {
            type: TYPES.Note,
            properties: { 'dcterms:title': embedTitle },
          },
        },
        {
          command: 'body.set',
          params: {
            iri: '@slot:embed',
            body: `Embedded content from B.\n\nCycle back: ![[${mainTitle}]]`,
            predicate: 'urn:sempkm:model:basic-pkm:body',
          },
        },
        {
          command: 'object.create',
          slot: 'tooltip_tgt',
          params: {
            type: TYPES.Note,
            properties: { 'dcterms:title': longTargetTitle },
          },
        },
        {
          command: 'body.set',
          params: {
            iri: '@slot:tooltip_tgt',
            body: longBody,
            predicate: 'urn:sempkm:model:basic-pkm:body',
          },
        },
        {
          command: 'object.create',
          slot: 'mention_tgt',
          params: {
            type: TYPES.Note,
            properties: { 'dcterms:title': mentionTargetTitle },
          },
        },
        {
          command: 'object.create',
          slot: 'mentioner',
          params: {
            type: TYPES.Note,
            properties: { 'dcterms:title': mentionerTitle },
          },
        },
        {
          command: 'body.set',
          params: {
            iri: '@slot:mentioner',
            body: `We explored ${mentionTargetTitle} during our design review.`,
            predicate: 'urn:sempkm:model:basic-pkm:body',
          },
        },
      ],
    });
    expect(seedResp.ok()).toBeTruthy();
    const seedJson = await seedResp.json();
    if (seedJson.event_iri) cleanupEventIris.push(seedJson.event_iri);
    const mainIri = seedJson.results[0].iri as string;
    const embedIri = seedJson.results[2].iri as string;
    const longTargetIri = seedJson.results[4].iri as string;
    const mentionTargetIri = seedJson.results[6].iri as string;
    const mentionerIri = seedJson.results[7].iri as string;

    try {
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);

      // ── 1. Open main note, edit body with [[wikilinks]] & ![[embeds]], save ──
      await ownerPage.evaluate(
        ({ iri, title }) => (window as any).SemPKM?.openTab?.(iri, title),
        { iri: mainIri, title: mainTitle },
      );
      const mainTab = ownerPage.locator(`.object-tab[data-object-iri="${mainIri}"]`);
      await expect(mainTab).toBeVisible({ timeout: 15000 });

      await mainTab.locator('.mode-toggle').click();
      await ownerPage.waitForSelector(
        `.object-tab[data-object-iri="${mainIri}"] .cm-content`,
        { timeout: 10000 },
      );
      await ownerPage.waitForFunction(
        (iri) => !!(window as any).SemPKM?.getEditor?.(iri),
        mainIri,
        { timeout: 10000 },
      );

      // Type an unresolved wikilink prefix to verify autocomplete "Create Note" option
      await ownerPage.evaluate(
        (iri) => {
          const ed = (window as any).SemPKM?.getEditor?.(iri);
          if (ed) ed.focus();
        },
        mainIri,
      );
      const cmContent = mainTab.locator('.cm-content');
      await cmContent.scrollIntoViewIfNeeded();
      await cmContent.click();
      await ownerPage.keyboard.type(`\n[[Autocomplete Missing ${ts}`, { delay: 10 });
      const createOpt = ownerPage.locator('[data-testid="wikilink-autocomplete-create-note"]');
      await expect(createOpt).toBeVisible({ timeout: 8000 });
      await ownerPage.keyboard.press('Escape');

      // Set full body with:
      // - resolved [[Event Sourcing]] (Concept -> bpkm:isAbout)
      // - resolved [[longTargetTitle]] (Note -> dcterms:references)
      // - unresolved [[unresolvedTitle]]
      // - ![[embedTitle]] (mutual cycle A->B->A)
      // - ![[mainTitle]] (self-embed A->A)
      const fullMarkdown = [
        `See [[${SEED.concepts.eventSourcing.label}]] and [[${longTargetTitle}]].`,
        `Try missing [[${unresolvedTitle}]].`,
        `![[${embedTitle}]]`,
        `![[${mainTitle}]]`,
      ].join('\n\n');

      await ownerPage.evaluate(
        ({ iri, text }) => {
          const ed = (window as any).SemPKM?.getEditor?.(iri);
          if (ed) {
            ed.dispatch({
              changes: { from: 0, to: ed.state.doc.length, insert: text },
            });
          }
        },
        { iri: mainIri, text: fullMarkdown },
      );

      const [saveResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/body') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        mainTab.locator('.btn-save').click(),
      ]);
      expect(saveResp.ok()).toBeTruthy();

      // Switch back to Read Mode
      await mainTab.locator('.mode-toggle').click();
      await waitForIdle(ownerPage);

      // Verify Relations panel received synced edges from saved Markdown [[wikilinks]]
      await ownerPage.evaluate(
        (iri) => (window as any).SemPKM?.refreshRightPaneSection?.(iri, 'relations'),
        mainIri,
      );
      const relationsPanel = ownerPage.locator('#relations-content .relations-panel');
      await expect(relationsPanel).toContainText(SEED.concepts.eventSourcing.label, {
        timeout: 10000,
      });
      await expect(relationsPanel).toContainText(longTargetTitle, { timeout: 10000 });

      // ── 2. Verify ![[embed]] transclusion & cycle/self-embed guards ──
      const embedCard = mainTab.locator('[data-testid="sempkm-embed-card"]').first();
      await expect(embedCard).toBeVisible({ timeout: 10000 });
      await expect(embedCard).toContainText('Embedded content from B.');

      const guardNotices = mainTab.locator('[data-testid="sempkm-embed-guard"]');
      await expect(guardNotices.first()).toBeVisible({ timeout: 10000 });
      expect(await guardNotices.count()).toBeGreaterThanOrEqual(2);
      await expect(mainTab).toContainText('Circular embed blocked');

      // ── 3. Verify reference tooltip ~200-char hover preview excerpt ──
      const tooltipLink = mainTab
        .locator(`a.sempkm-wikilink[data-wikilink-iri="${longTargetIri}"]`)
        .first();
      await expect(tooltipLink).toBeVisible({ timeout: 10000 });
      await tooltipLink.hover();
      const popover = ownerPage.locator('#ref-pill-popover');
      await expect(popover).toBeVisible({ timeout: 10000 });
      const excerptEl = popover.locator('[data-testid="ref-tooltip-excerpt"]');
      await expect(excerptEl).toBeVisible({ timeout: 10000 });
      const excerptText = (await excerptEl.textContent()) || '';
      expect(excerptText.length).toBeGreaterThan(20);
      expect(excerptText.length).toBeLessThanOrEqual(200);
      expect(excerptText).toContain('This long reference note explains semantic knowledge graphs');
      expect(excerptText).not.toContain('**');

      // Dismiss tooltip before clicking unresolved link
      await ownerPage.keyboard.press('Escape');

      // ── 4. Click unresolved [[wikilink]] -> "Create Note" popover ──
      const unresolvedLink = mainTab
        .locator(`a.sempkm-wikilink[data-wikilink-title="${unresolvedTitle}"]`)
        .first();
      await expect(unresolvedLink).toBeVisible({ timeout: 10000 });
      await unresolvedLink.click();

      const createPopoverBtn = ownerPage.locator('[data-testid="wikilink-create-note-btn"]');
      await expect(createPopoverBtn).toBeVisible({ timeout: 8000 });

      const [createNoteResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) =>
            r.url().includes('/browser/wikilinks/create-note') &&
            r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        createPopoverBtn.click(),
      ]);
      expect(createNoteResp.ok()).toBeTruthy();
      const createNoteJson = await createNoteResp.json();
      expect(createNoteJson.created).toBe(true);
      if (createNoteJson.eventIri) cleanupEventIris.push(createNoteJson.eventIri);
      const createdTab = ownerPage.locator(
        `.object-tab[data-object-iri="${createNoteJson.iri}"]`,
      );
      await expect(createdTab).toBeVisible({ timeout: 10000 });

      // ── 5. Unlinked Mentions in Relations panel + one-click link action ──
      await ownerPage.evaluate(
        ({ iri, title }) => (window as any).SemPKM?.openTab?.(iri, title),
        { iri: mentionTargetIri, title: mentionTargetTitle },
      );
      await expect(
        ownerPage.locator(`.object-tab[data-object-iri="${mentionTargetIri}"]`),
      ).toBeVisible({ timeout: 10000 });

      await ownerPage.evaluate(
        (iri) => (window as any).SemPKM?.refreshRightPaneSection?.(iri, 'relations'),
        mentionTargetIri,
      );

      const unlinkedSection = ownerPage.locator('[data-testid="unlinked-mentions-section"]');
      await expect(unlinkedSection).toBeVisible({ timeout: 10000 });
      await expect(unlinkedSection).toContainText(mentionerTitle);

      const linkBtn = unlinkedSection
        .locator(
          `[data-testid="link-unlinked-mention-btn"][data-source-iri="${mentionerIri}"]`,
        )
        .first();
      await expect(linkBtn).toBeVisible();

      const [linkResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) =>
            r.url().includes('/browser/relations/link-mention') &&
            r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        linkBtn.click(),
      ]);
      expect(linkResp.ok()).toBeTruthy();
      const linkJson = await linkResp.json();
      expect(linkJson.linked).toBe(true);
      expect(linkJson.edgeCreated).toBe(true);
      expect(linkJson.bodyUpdated).toBe(true);
      if (linkJson.eventIri) cleanupEventIris.push(linkJson.eventIri);

      // Mention moves out of Unlinked Mentions into Inbound
      await expect(
        ownerPage.locator(
          `[data-testid="unlinked-mentions-section"] [data-source-iri="${mentionerIri}"]`,
        ),
      ).toHaveCount(0, { timeout: 10000 });
      await expect(ownerPage.locator('#relations-content .relations-panel')).toContainText(
        mentionerTitle,
        { timeout: 10000 },
      );

      // Verify mentioner body was converted to [[mentionTargetTitle]] in triplestore
      const bodyAskResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: {
          query: `SELECT ?b WHERE {
            GRAPH <urn:sempkm:current> {
              <${mentionerIri}> <urn:sempkm:model:basic-pkm:body> ?b .
            }
          }`,
        },
      });
      expect(bodyAskResp.ok()).toBeTruthy();
      const bodyJson = await bodyAskResp.json();
      const updatedBodyVal = bodyJson.results?.bindings?.[0]?.b?.value || '';
      expect(updatedBodyVal).toContain(`[[${mentionTargetTitle}]]`);

      // Zero strict-CSP violations
      const cspViolations = await ownerPage.evaluate(
        () => (window as any).__cspViolations || [],
      );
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
