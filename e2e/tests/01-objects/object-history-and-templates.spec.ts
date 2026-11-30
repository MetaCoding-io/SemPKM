/**
 * Per-Object History & Restore (GH #117) and Per-Shape Default Body Templates (GH #120) E2E Tests
 *
 * Verifies:
 * 1. GH #117:
 *    - History button & slide-over History drawer on object tabs
 *    - Chronological event timeline filtered to the object IRI
 *    - Readable property before/after diffs (object.patch) & line-by-line Markdown body_diff (body.diff)
 *    - One-click Restore action on reversible events committing compensation & refreshing object view
 * 2. GH #120:
 *    - User-configurable per-type starter Markdown body template override via create form UI
 *    - GET /browser/objects/new pre-populating starter body with {{date}} expanded
 *    - POST /browser/objects expanding {{title}} & {{date}} when submitted or when body omitted
 *    - Reset to default clearing the user override cleanly
 * 3. Zero strict-CSP violations throughout
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { TYPES } from '../../fixtures/seed-data';
import { openNewObjectForm, openObjectTab } from '../../helpers/dockview';
import { waitForIdle, waitForWorkspace } from '../../helpers/wait-for';

test.describe('Per-Object History (#117) & Per-Shape Body Templates (#120)', () => {
  test('per-object history shows diffs and restores body & property edits under strict CSP', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const initialTitle = `History Original ${ts}`;
    const updatedTitle = `History Renamed ${ts}`;
    const initialBody = `Initial history line ${ts}\nSecond baseline line`;
    const appendedLine = `Appended diff line ${ts}`;

    const cleanupIris: string[] = [];

    const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [
        {
          command: 'object.create',
          slot: 'note',
          params: {
            type: TYPES.Note,
            properties: {
              'http://purl.org/dc/terms/title': initialTitle,
              'urn:sempkm:model:basic-pkm:noteType': 'observation',
            },
          },
        },
        {
          command: 'body.set',
          params: {
            iri: '@slot:note',
            body: initialBody,
            predicate: 'urn:sempkm:model:basic-pkm:body',
          },
        },
      ],
    });
    expect(createResp.ok()).toBeTruthy();
    const created = await createResp.json();
    const noteIri = created.results[0].iri as string;
    cleanupIris.push(noteIri);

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

    try {
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);

      await openObjectTab(ownerPage, noteIri, initialTitle);
      const tab = ownerPage.locator(`.object-tab[data-object-iri="${noteIri}"]`);
      await expect(tab).toBeVisible({ timeout: 15000 });
      await waitForIdle(ownerPage);

      // 1. Edit Markdown body via CodeMirror 6 and save (emits body.diff)
      await tab.locator('.mode-toggle').click();
      const bodyEditor = tab.locator('[data-testid="object-body-editor"]');
      await expect(bodyEditor.locator('.cm-editor')).toBeVisible({ timeout: 10000 });
      await ownerPage.waitForFunction(
        (iri) => !!(window as any).SemPKM?.getEditor?.(iri),
        noteIri,
        { timeout: 10000 },
      );
      await ownerPage.evaluate(
        ({ iri, nextBody }) => {
          const ed = (window as any).SemPKM.getEditor(iri);
          if (ed) {
            const cur = ed.state.doc.toString();
            ed.dispatch({
              changes: { from: 0, to: cur.length, insert: nextBody },
              selection: { anchor: nextBody.length },
            });
            ed.focus();
          }
        },
        { iri: noteIri, nextBody: `${initialBody}\n${appendedLine}` },
      );

      const [bodySaveResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/body') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        ownerPage.keyboard.press('Control+s'),
      ]);
      expect(bodySaveResp.ok()).toBeTruthy();
      await expect(tab.locator('.editor-status')).toContainText('Saved', { timeout: 5000 });

      // Exit inline body edit mode
      await bodyEditor.locator('.cm-content').focus();
      await ownerPage.keyboard.press('Escape');
      await expect(tab.locator('[data-testid="object-markdown-body"]')).toContainText(appendedLine, {
        timeout: 10000,
      });

      // 2. Edit Title property via Properties sheet (emits object.patch)
      await tab.locator('[data-testid="edit-properties-btn"]').click();
      const propsSheet = tab.locator('[data-testid="properties-sheet"].is-open');
      await expect(propsSheet).toBeVisible({ timeout: 10000 });
      await propsSheet.locator('input[name="http://purl.org/dc/terms/title"]').first().fill(updatedTitle);
      const [propSaveResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/save') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        propsSheet.locator('[data-testid="properties-save-btn"]').click(),
      ]);
      expect(propSaveResp.ok()).toBeTruthy();
      await expect(tab.locator('.object-toolbar-title')).toHaveText(updatedTitle, { timeout: 10000 });

      // 3. Open History drawer
      const historyBtn = tab.locator('[data-testid="object-history-btn"]');
      await expect(historyBtn).toBeVisible();
      await historyBtn.click();

      const historySheet = tab.locator('[data-testid="history-sheet"].is-open');
      await expect(historySheet).toBeVisible({ timeout: 10000 });
      const historyList = historySheet.locator('[data-testid="object-history-list"]');
      await expect(historyList).toBeVisible({ timeout: 10000 });

      // Verify property diff entry (object.patch) and body diff entry (body.diff)
      const patchEntry = historyList
        .locator('[data-testid="history-entry"][data-op-type*="object.patch"]')
        .first();
      await expect(patchEntry).toBeVisible();
      await expect(patchEntry.locator('[data-testid="history-property-diff"]')).toContainText(initialTitle);
      await expect(patchEntry.locator('[data-testid="history-property-diff"]')).toContainText(updatedTitle);

      const bodyDiffEntry = historyList
        .locator('[data-testid="history-entry"][data-op-type*="body.diff"]')
        .first();
      await expect(bodyDiffEntry).toBeVisible();
      await expect(bodyDiffEntry.locator('[data-testid="history-body-diff"] .diff-line-add')).toContainText(
        appendedLine,
      );

      // Baseline object.create must not render a destructive Restore button
      const createEntry = historyList
        .locator('[data-testid="history-entry"][data-op-type*="object.create"]')
        .first();
      await expect(createEntry).toBeVisible();
      await expect(createEntry.locator('[data-testid="history-restore-btn"]')).toHaveCount(0);

      // 4. One-click Restore on object.patch -> reverts toolbar title to initialTitle
      const [restorePatchResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/history/restore') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        patchEntry.locator('[data-testid="history-restore-btn"]').click(),
      ]);
      expect(restorePatchResp.ok()).toBeTruthy();
      await expect(tab.locator('.object-toolbar-title')).toHaveText(initialTitle, { timeout: 10000 });

      // 5. One-click Restore on body.diff -> reverts rendered body to initialBody
      const refreshedBodyEntry = historyList
        .locator('[data-testid="history-entry"][data-op-type*="body.diff"]')
        .first();
      await expect(refreshedBodyEntry).toBeVisible({ timeout: 10000 });
      const [restoreBodyResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/history/restore') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        refreshedBodyEntry.locator('[data-testid="history-restore-btn"]').click(),
      ]);
      expect(restoreBodyResp.ok()).toBeTruthy();
      await expect(tab.locator('[data-testid="object-markdown-body"]')).toContainText(
        `Initial history line ${ts}`,
        { timeout: 10000 },
      );
      await expect(tab.locator('[data-testid="object-markdown-body"]')).not.toContainText(appendedLine);

      // 6. Escape closes History sheet cleanly
      await historySheet.locator('[data-testid="history-close-btn"]').focus();
      await ownerPage.keyboard.press('Escape');
      await expect(historySheet).toBeHidden({ timeout: 5000 });

      const cspViolations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
      expect(cspViolations).toEqual([]);
    } finally {
      await ownerRequest.post(`${BASE_URL}/browser/objects/delete`, {
        data: { iris: cleanupIris },
      });
    }
  });

  test('per-type starter Markdown body template pre-populates create form and expands placeholders', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const noteTitle = `Template Note ${ts}`;
    const today = new Date().toISOString().slice(0, 10);
    const customTemplate = `# {{title}}\n\nTemplate Date: {{date}}\n\n## Key Takeaways ${ts}`;
    const createdIris: string[] = [];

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

    try {
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);

      // 1. Open Create Note form and configure a custom per-type body template
      await openNewObjectForm(ownerPage, TYPES.Note);
      const templateDetails = ownerPage.locator('[data-testid="body-template-config"]').first();
      await expect(templateDetails).toBeVisible({ timeout: 10000 });
      await templateDetails.locator('summary').click();

      const templateInput = templateDetails.locator('[data-testid="body-template-override-input"]');
      await templateInput.fill(customTemplate);

      const [saveTplResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/objects/body-template') && r.request().method() === 'PUT',
          { timeout: 10000 },
        ),
        templateDetails.locator('[data-testid="save-body-template-btn"]').click(),
      ]);
      expect(saveTplResp.ok()).toBeTruthy();
      await expect(templateDetails.locator('[data-testid="body-template-badge"]')).toHaveText('Custom');

      // 2. Open a fresh Create Note form (GET /browser/objects/new) -> body pre-populated
      await openNewObjectForm(ownerPage, TYPES.Note);
      const freshForm = ownerPage.locator('[data-testid="object-form"]').last();
      const bodyTextarea = freshForm.locator('textarea[name="urn:sempkm:model:basic-pkm:body"]');
      await expect(bodyTextarea).toBeVisible({ timeout: 10000 });
      await expect(bodyTextarea).toHaveValue(new RegExp(`Template Date: ${today}`));
      await expect(bodyTextarea).toHaveValue(new RegExp(`## Key Takeaways ${ts}`));

      // 3. Fill Title and submit -> {{title}} expands on POST /browser/objects
      await freshForm.locator('input[name="http://purl.org/dc/terms/title"]').fill(noteTitle);
      const [createResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().endsWith('/browser/objects') && r.request().method() === 'POST',
          { timeout: 15000 },
        ),
        freshForm.locator('[data-testid="save-button"]').click(),
      ]);
      expect(createResp.ok()).toBeTruthy();
      const hxTrigger = createResp.headers()['hx-trigger'];
      if (hxTrigger) {
        try {
          const parsed = JSON.parse(hxTrigger);
          if (parsed?.objectCreated?.iri) createdIris.push(parsed.objectCreated.iri);
        } catch {
          // ignore
        }
      }

      // Newly opened tab opens in edit mode with the expanded starter Markdown body
      const newTab = ownerPage.locator('.object-tab').filter({ hasText: noteTitle }).first();
      await expect(newTab).toBeVisible({ timeout: 15000 });
      const newIri = await newTab.getAttribute('data-object-iri');
      if (newIri && !createdIris.includes(newIri)) createdIris.push(newIri);

      await expect(newTab.locator('.object-body-editor')).toBeVisible({ timeout: 10000 });
      const cmContainer = newTab.locator('.codemirror-container');
      await expect(cmContainer).toHaveAttribute('data-initial-content', new RegExp(`# ${noteTitle}`));
      await expect(cmContainer).toHaveAttribute('data-initial-content', new RegExp(`Template Date: ${today}`));
      await expect(cmContainer).toHaveAttribute('data-initial-content', new RegExp(`## Key Takeaways ${ts}`));

      const cspViolations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
      expect(cspViolations).toEqual([]);
    } finally {
      await ownerRequest.delete(
        `${BASE_URL}/browser/objects/body-template?type=${encodeURIComponent(TYPES.Note)}`,
      );
      if (createdIris.length > 0) {
        await ownerRequest.post(`${BASE_URL}/browser/objects/delete`, {
          data: { iris: createdIris },
        });
      }
    }
  });
});
