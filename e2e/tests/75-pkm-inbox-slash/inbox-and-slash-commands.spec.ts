/**
 * PKM Capture Inbox Triage & CodeMirror 6 `/` Slash Commands Tier 1 (GH #129)
 *
 * Tests:
 * 1. Quick Capture (`Alt+N` / `+ Capture`) auto-tags `inbox`, updates Workspace Home
 *    and Explorer INBOX section/badge, and one-click **Mark Triaged** removes the
 *    `inbox` tag via the event-sourced command pipeline and persists across reloads.
 * 2. CodeMirror 6 `/` slash palette: opens on `/` at line start / after whitespace,
 *    suppresses inside fenced code blocks, inline code, HTML tags, and URLs, supports
 *    keyboard navigation, and exercises `/link`, `/type`, `/tag`, `/template`,
 *    `/callout`, and `/date` with zero CSP violations.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

/** Attach strict-CSP violation & uncaught page error collectors to a page. */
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
        () => ((window as unknown as Record<string, unknown[]>).__e2eCspEvents || []) as Array<Record<string, string>>,
      ),
  };
}

/** Undo an event IRI via POST /browser/events/{iri}/undo (best-effort cleanup). */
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

/** Read current Note body template (if any) so we can restore it in finally. */
async function readNoteTemplate(
  ownerRequest: import('@playwright/test').APIRequestContext,
): Promise<string | null> {
  const resp = await ownerRequest.get(
    `${BASE_URL}/browser/objects/body-template?type=${encodeURIComponent(TYPES.Note)}`,
  );
  if (!resp.ok()) return null;
  const data = await resp.json();
  return typeof data?.template === 'string' && data.template.length > 0 ? data.template : null;
}

test.describe('PKM Capture Inbox Triage & CM6 Slash Commands Tier 1', () => {
  test('Quick Capture auto-tags inbox, surfaces on Home & Explorer, and Mark Triaged removes inbox tag', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const tracker = collectRuntimeViolations(ownerPage);
    await tracker.attachDomListener();

    const createdEvents: string[] = [];
    const suffix = Date.now();
    const titleHome = `E2E Inbox Home ${suffix}`;
    const titleExplorer = `E2E Inbox Explorer ${suffix}`;

    try {
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);
      await waitForIdle(ownerPage);

      // Workspace Home Inbox count & Explorer badge start non-negative
      const whCountEl = ownerPage.locator('[data-testid="wh-inbox-count"]');
      await expect(whCountEl).toBeVisible({ timeout: 10000 });
      const initialCount = parseInt((await whCountEl.textContent()) || '0', 10);

      const explorerSection = ownerPage.locator('[data-testid="explorer-inbox-section"]');
      await expect(explorerSection).toBeVisible({ timeout: 10000 });
      const explorerBadgeEl = ownerPage.locator('[data-testid="explorer-inbox-badge"]');
      await expect(explorerBadgeEl).toBeAttached({ timeout: 10000 });
      if (initialCount > 0) {
        await expect(explorerBadgeEl).toBeVisible({ timeout: 10000 });
        await expect(explorerBadgeEl).toHaveText(String(initialCount));
      } else {
        await expect(explorerBadgeEl).toBeHidden();
      }

      // Ensure Quick Capture modal opens via header button and Alt+N
      await ownerPage.locator('#quick-capture-btn').click();
      const dialog = ownerPage.locator('#sempkm-quick-capture-dialog');
      await expect(dialog).toBeVisible({ timeout: 5000 });
      await ownerPage.locator('#qc-close-btn').click();
      await expect(dialog).toBeHidden({ timeout: 5000 });

      // Capture #1 via Alt+N
      await ownerPage.keyboard.press('Alt+n');
      await expect(dialog).toBeVisible({ timeout: 5000 });

      // Wait for type options to populate and choose Note
      await ownerPage.waitForFunction(() => {
        const sel = document.getElementById('qc-type-select') as HTMLSelectElement | null;
        return !!sel && sel.options.length > 0;
      });
      await ownerPage.locator('#qc-type-select').selectOption(TYPES.Note);
      await ownerPage.locator('#qc-title-input').fill(titleHome);
      await ownerPage.locator('#qc-body-input').fill('Captured directly from Alt+N quick capture.');

      const cmdResp1Promise = ownerPage.waitForResponse(
        (res) => res.url().includes('/api/commands') && res.request().method() === 'POST',
      );
      await ownerPage.locator('#qc-submit-btn').click();
      const cmdResp1 = await cmdResp1Promise;
      expect(cmdResp1.ok()).toBeTruthy();
      const cmdData1 = await cmdResp1.json();
      if (cmdData1?.event_iri) createdEvents.push(cmdData1.event_iri);
      const iriHome = cmdData1?.results?.[0]?.iri as string;
      expect(iriHome).toBeTruthy();

      await waitForIdle(ownerPage);

      // Quick Capture stays open for rapid follow-up captures; close before inspecting workspace
      await ownerPage.locator('#qc-close-btn').click();
      await expect(dialog).toBeHidden({ timeout: 5000 });

      // Workspace Home Inbox card & list + Explorer INBOX updated
      await expect(whCountEl).toHaveText(String(initialCount + 1), { timeout: 10000 });
      await expect(ownerPage.locator('[data-testid="wh-inbox-list"]')).toContainText(titleHome, {
        timeout: 10000,
      });
      await expect(explorerBadgeEl).toBeVisible({ timeout: 10000 });
      await expect(explorerBadgeEl).toHaveText(String(initialCount + 1), { timeout: 10000 });
      await expect(ownerPage.locator('#explorer-inbox-body')).toContainText(titleHome, {
        timeout: 10000,
      });

      // Capture #2 so we can test triaging one from Workspace Home and one from Explorer
      await ownerPage.locator('#quick-capture-btn').click();
      await expect(dialog).toBeVisible({ timeout: 5000 });
      await ownerPage.locator('#qc-type-select').selectOption(TYPES.Note);
      await ownerPage.locator('#qc-title-input').fill(titleExplorer);

      const cmdResp2Promise = ownerPage.waitForResponse(
        (res) => res.url().includes('/api/commands') && res.request().method() === 'POST',
      );
      await ownerPage.locator('#qc-submit-btn').click();
      const cmdResp2 = await cmdResp2Promise;
      expect(cmdResp2.ok()).toBeTruthy();
      const cmdData2 = await cmdResp2.json();
      if (cmdData2?.event_iri) createdEvents.push(cmdData2.event_iri);
      const iriExplorer = cmdData2?.results?.[0]?.iri as string;
      expect(iriExplorer).toBeTruthy();

      await ownerPage.locator('#qc-close-btn').click();
      await expect(dialog).toBeHidden({ timeout: 5000 });

      await waitForIdle(ownerPage);
      await expect(whCountEl).toHaveText(String(initialCount + 2), { timeout: 10000 });
      await expect(explorerBadgeEl).toHaveText(String(initialCount + 2), { timeout: 10000 });

      // Triage Capture #1 via Workspace Home one-click Mark Triaged
      const triageResp1Promise = ownerPage.waitForResponse(
        (res) => res.url().includes('/browser/inbox/triage') && res.request().method() === 'POST',
      );
      await ownerPage
        .locator(`[data-testid="wh-inbox-triage-btn"][data-inbox-iri="${iriHome}"]`)
        .click();
      const triageResp1 = await triageResp1Promise;
      expect(triageResp1.ok()).toBeTruthy();
      const triageData1 = await triageResp1.json();
      expect(triageData1.removed_inbox).toBe(true);
      if (triageData1?.event_iri) createdEvents.push(triageData1.event_iri);

      await waitForIdle(ownerPage);
      await expect(whCountEl).toHaveText(String(initialCount + 1), { timeout: 10000 });
      await expect(ownerPage.locator('[data-testid="wh-inbox-list"]')).not.toContainText(titleHome);
      await expect(explorerBadgeEl).toHaveText(String(initialCount + 1), { timeout: 10000 });
      await expect(ownerPage.locator('#explorer-inbox-body')).not.toContainText(titleHome);

      // Triage Capture #2 via Explorer INBOX one-click Mark Triaged
      const triageResp2Promise = ownerPage.waitForResponse(
        (res) => res.url().includes('/browser/inbox/triage') && res.request().method() === 'POST',
      );
      await ownerPage
        .locator(`[data-testid="explorer-inbox-triage-btn"][data-inbox-iri="${iriExplorer}"]`)
        .click();
      const triageResp2 = await triageResp2Promise;
      expect(triageResp2.ok()).toBeTruthy();
      const triageData2 = await triageResp2.json();
      expect(triageData2.removed_inbox).toBe(true);
      if (triageData2?.event_iri) createdEvents.push(triageData2.event_iri);

      await waitForIdle(ownerPage);
      await expect(whCountEl).toHaveText(String(initialCount), { timeout: 10000 });
      if (initialCount > 0) {
        await expect(explorerBadgeEl).toHaveText(String(initialCount), { timeout: 10000 });
      } else {
        await expect(explorerBadgeEl).toBeHidden({ timeout: 10000 });
      }

      // Persist check across full reload
      await ownerPage.reload();
      await waitForWorkspace(ownerPage);
      await waitForIdle(ownerPage);
      await expect(ownerPage.locator('[data-testid="wh-inbox-count"]')).toHaveText(
        String(initialCount),
        { timeout: 10000 },
      );
      await expect(ownerPage.locator('[data-testid="wh-inbox-section"]')).not.toContainText(titleHome);
      await expect(ownerPage.locator('#explorer-inbox-body')).not.toContainText(titleExplorer);

      const domCsp = await tracker.readDomViolations();
      expect(domCsp).toEqual([]);
      expect(tracker.cspViolations).toEqual([]);
      expect(tracker.pageErrors).toEqual([]);
    } finally {
      await undoEventsBestEffort(ownerRequest, createdEvents);
    }
  });

  test('CodeMirror 6 slash palette supports all Tier 1 commands and suppresses inside code/URLs', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const tracker = collectRuntimeViolations(ownerPage);
    await tracker.attachDomListener();

    const createdEvents: string[] = [];
    const suffix = Date.now();
    const noteTitle = `E2E Slash Note ${suffix}`;
    const stubTitle = `E2E Slash Stub ${suffix}`;
    const slashTag = `e2e-slash-${suffix}`;
    const originalNoteTemplate = await readNoteTemplate(ownerRequest);
    const customTemplateBody = '## Slash Template Heading\n- Action item';
    let modifiedTemplate = false;

    try {
      // Seed a Note body template override so /template deterministically inserts markdown
      const tplResp = await ownerRequest.put(`${BASE_URL}/browser/objects/body-template`, {
        data: { type_iri: TYPES.Note, template: customTemplateBody },
      });
      expect(tplResp.ok()).toBeTruthy();
      modifiedTemplate = true;

      // Create disposable Note object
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

      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);
      await waitForIdle(ownerPage);

      // Open disposable Note tab and switch to Edit mode
      await ownerPage.evaluate(
        ({ iri, title }) => {
          (window as unknown as { SemPKM?: { openTab?: (i: string, t: string) => void } }).SemPKM?.openTab?.(iri, title);
        },
        { iri: noteIri, title: noteTitle },
      );

      const tabSelector = `.dv-tab:has-text("${noteTitle}")`;
      await ownerPage.waitForSelector(tabSelector, { timeout: 10000 });
      await waitForIdle(ownerPage);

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

      const palette = ownerPage.locator('[data-testid="slash-command-palette"]');

      // 1. Suppression checks: inline code, URL, HTML tag, fenced code block
      await cmContent.click();
      await ownerPage.keyboard.type('`/', { delay: 15 });
      await expect(palette).toBeHidden();

      await ownerPage.keyboard.press('Control+a');
      await ownerPage.keyboard.press('Backspace');
      await ownerPage.keyboard.type('https://example.com/', { delay: 15 });
      await expect(palette).toBeHidden();

      await ownerPage.keyboard.press('Control+a');
      await ownerPage.keyboard.press('Backspace');
      await ownerPage.keyboard.type('<div data-x="/', { delay: 15 });
      await expect(palette).toBeHidden();

      await ownerPage.keyboard.press('Control+a');
      await ownerPage.keyboard.press('Backspace');
      await ownerPage.keyboard.type('```', { delay: 15 });
      await ownerPage.keyboard.press('Enter');
      await ownerPage.keyboard.type('/', { delay: 15 });
      await expect(palette).toBeHidden();

      // Clear editor for clean slash tests
      await ownerPage.keyboard.press('Control+a');
      await ownerPage.keyboard.press('Backspace');

      // 2. Open palette with `/` & verify keyboard navigation + Escape
      await ownerPage.keyboard.type('/', { delay: 20 });
      await expect(palette).toBeVisible({ timeout: 5000 });
      await expect(ownerPage.locator('[data-testid="slash-cmd-link"]')).toBeVisible();
      await expect(ownerPage.locator('[data-testid="slash-cmd-type"]')).toBeVisible();
      await expect(ownerPage.locator('[data-testid="slash-cmd-tag"]')).toBeVisible();
      await expect(ownerPage.locator('[data-testid="slash-cmd-template"]')).toBeVisible();
      await expect(ownerPage.locator('[data-testid="slash-cmd-callout"]')).toBeVisible();
      await expect(ownerPage.locator('[data-testid="slash-cmd-date"]')).toBeVisible();

      await expect(ownerPage.locator('[data-testid="slash-cmd-link"]')).toHaveClass(/is-active/);
      await ownerPage.keyboard.press('ArrowDown');
      await expect(ownerPage.locator('[data-testid="slash-cmd-type"]')).toHaveClass(/is-active/);
      await ownerPage.keyboard.press('ArrowUp');
      await expect(ownerPage.locator('[data-testid="slash-cmd-link"]')).toHaveClass(/is-active/);
      await ownerPage.keyboard.press('Escape');
      await expect(palette).toBeHidden();

      // 3. /date (ISO date)
      await ownerPage.keyboard.press('Control+a');
      await ownerPage.keyboard.press('Backspace');
      await ownerPage.keyboard.type('/date', { delay: 20 });
      await expect(ownerPage.locator('[data-testid="slash-cmd-date"]')).toBeVisible();
      await ownerPage.keyboard.press('Enter');
      await expect(ownerPage.locator('[data-testid="slash-date-iso"]')).toBeVisible();
      await expect(ownerPage.locator('[data-testid="slash-date-daily"]')).toBeVisible();
      await ownerPage.locator('[data-testid="slash-date-iso"]').click();
      await expect(palette).toBeHidden();
      await expect(cmContent).toContainText(/\d{4}-\d{2}-\d{2}/);

      // 4. /callout (TIP)
      await ownerPage.keyboard.press('Enter');
      await ownerPage.keyboard.type('/call', { delay: 20 });
      await expect(ownerPage.locator('[data-testid="slash-cmd-callout"]')).toBeVisible();
      await ownerPage.keyboard.press('Enter');
      await expect(ownerPage.locator('[data-testid="slash-callout-tip"]')).toBeVisible();
      await ownerPage.locator('[data-testid="slash-callout-tip"]').click();
      await expect(palette).toBeHidden();
      await expect(cmContent).toContainText('> [!TIP]');

      // 5. /template
      await ownerPage.keyboard.press('Enter');
      await ownerPage.keyboard.type('/temp', { delay: 20 });
      await expect(ownerPage.locator('[data-testid="slash-cmd-template"]')).toBeVisible();
      const tplFetchPromise = ownerPage.waitForResponse((res) =>
        res.url().includes('/browser/objects/body-template'),
      );
      await ownerPage.keyboard.press('Enter');
      const tplFetch = await tplFetchPromise;
      expect(tplFetch.ok()).toBeTruthy();
      await expect(cmContent).toContainText('## Slash Template Heading');

      // 6. /tag (inserts #tag and patches bpkm:tags)
      await ownerPage.keyboard.press('Enter');
      await ownerPage.keyboard.type('/tag', { delay: 20 });
      await expect(ownerPage.locator('[data-testid="slash-cmd-tag"]')).toBeVisible();
      await ownerPage.keyboard.press('Enter');
      const subInput = ownerPage.locator('[data-testid="slash-subpicker-input"]');
      await expect(subInput).toBeVisible({ timeout: 5000 });
      await subInput.fill(slashTag);
      const tagBtn = ownerPage.locator('[data-testid="slash-tag-create"]');
      await expect(tagBtn).toBeVisible({ timeout: 5000 });
      const addTagRespPromise = ownerPage.waitForResponse(
        (res) => res.url().includes('/browser/slash/add-tag') && res.request().method() === 'POST',
      );
      await tagBtn.click();
      const addTagResp = await addTagRespPromise;
      expect(addTagResp.ok()).toBeTruthy();
      const addTagData = await addTagResp.json();
      if (addTagData?.event_iri) createdEvents.push(addTagData.event_iri);
      await expect(cmContent).toContainText(`#${slashTag}`);

      // 7. /type (picks Note, creates stub object & inserts [[StubTitle]])
      await ownerPage.keyboard.press('Enter');
      await ownerPage.keyboard.type('/type', { delay: 20 });
      await expect(ownerPage.locator('[data-testid="slash-cmd-type"]')).toBeVisible();
      await ownerPage.keyboard.press('Enter');
      const noteTypeOpt = ownerPage.locator('[data-testid="slash-type-note"]');
      await expect(noteTypeOpt).toBeVisible({ timeout: 5000 });
      await noteTypeOpt.click();

      const typeSubInput = ownerPage.locator('[data-testid="slash-subpicker-input"]');
      await expect(typeSubInput).toBeVisible({ timeout: 5000 });
      await typeSubInput.fill(stubTitle);
      const createStubBtn = ownerPage.locator('[data-testid="slash-type-create-stub"]');
      await expect(createStubBtn).toBeVisible({ timeout: 5000 });
      const stubRespPromise = ownerPage.waitForResponse(
        (res) => res.url().includes('/browser/slash/create-stub') && res.request().method() === 'POST',
      );
      await createStubBtn.click();
      const stubResp = await stubRespPromise;
      expect(stubResp.ok()).toBeTruthy();
      const stubData = await stubResp.json();
      if (stubData?.event_iri) createdEvents.push(stubData.event_iri);
      await expect(cmContent).toContainText(`[[${stubTitle}]]`);

      // 8. /link (inserts [[ and opens wikilink autocomplete menu)
      await ownerPage.keyboard.press('Enter');
      await ownerPage.keyboard.type('/link', { delay: 20 });
      await expect(ownerPage.locator('[data-testid="slash-cmd-link"]')).toBeVisible();
      await ownerPage.keyboard.press('Enter');
      await expect(cmContent).toContainText('- [[');
      await expect(ownerPage.locator('.sempkm-wikilink-popup')).toBeVisible({ timeout: 5000 });
      await ownerPage.keyboard.press('Escape');

      // Zero CSP violations or page errors
      const domCsp = await tracker.readDomViolations();
      expect(domCsp).toEqual([]);
      expect(tracker.cspViolations).toEqual([]);
      expect(tracker.pageErrors).toEqual([]);
    } finally {
      if (modifiedTemplate) {
        if (originalNoteTemplate !== null) {
          await ownerRequest
            .put(`${BASE_URL}/browser/objects/body-template`, {
              data: { type_iri: TYPES.Note, template: originalNoteTemplate },
            })
            .catch(() => {});
        } else {
          await ownerRequest
            .delete(`${BASE_URL}/browser/objects/body-template?type=${encodeURIComponent(TYPES.Note)}`)
            .catch(() => {});
        }
      }
      await undoEventsBestEffort(ownerRequest, createdEvents);
    }
  });
});
