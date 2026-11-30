/**
 * Click-to-Edit Object View E2E Tests (GH #105 / WORKSPACE-UI-POLISH D.7)
 *
 * Verifies:
 * - Zero 3D flip-card compositing (.object-flip-container / .object-face* absent)
 * - Clicking normal Markdown prose transitions in place to CodeMirror 6 editor
 * - Clicking interactive elements inside body (wikilinks, embeds, text drag selection)
 *   does NOT hijack navigation/interaction into edit mode
 * - Ctrl+S saves body in place; Escape / Cancel exits cleanly (with dirty confirmation)
 * - Alt+E toggles inline body edit mode
 * - Empty-body placeholder clicks into inline editor
 * - Explicit "Edit Properties" slide-over sheet with Save (primary) / Cancel (ghost),
 *   dirty discard guard, and immediate read-view refresh on Save
 * - Zero strict-CSP violations throughout
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED, TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';
import { openObjectTab } from '../../helpers/dockview';

test.describe('Click-to-Edit Object View (#105)', () => {
  test('inline body click-to-edit, interactive-click exclusion, Ctrl+S, Escape, and Edit Properties sheet', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const noteTitle = `Click Edit Note ${ts}`;
    const updatedTitle = `Click Edit Updated ${ts}`;
    const initialBody = [
      `Normal prose paragraph for click editing ${ts}.`,
      '',
      `Link to [[${SEED.concepts.eventSourcing.label}]] and [External](https://example.com).`,
      '',
      `![[${SEED.notes.architecture.title}]]`,
    ].join('\n');

    const cleanupIris: string[] = [];

    const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [
        {
          command: 'object.create',
          slot: 'note',
          params: {
            type: TYPES.Note,
            properties: {
              'http://purl.org/dc/terms/title': noteTitle,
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

    // Also create an empty-body note
    const emptyResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: TYPES.Note,
          properties: {
            'http://purl.org/dc/terms/title': `Empty Click Note ${ts}`,
          },
        },
      },
    });
    expect(emptyResp.ok()).toBeTruthy();
    const emptyJson = await emptyResp.json();
    const emptyIri = emptyJson.results[0].iri as string;
    cleanupIris.push(emptyIri);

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

      await openObjectTab(ownerPage, noteIri, noteTitle);
      const tab = ownerPage.locator(`.object-tab[data-object-iri="${noteIri}"]`);
      await expect(tab).toBeVisible({ timeout: 15000 });
      await waitForIdle(ownerPage);

      // 1. Verify zero 3D flip-card compositing DOM exists
      expect(await tab.locator('.object-flip-container, .object-flip-inner, .object-face').count()).toBe(0);
      await expect(tab.locator('.object-surface')).toBeVisible();

      const mdBody = tab.locator('[data-testid="object-markdown-body"]');
      await expect(mdBody).toBeVisible({ timeout: 10000 });
      await expect(mdBody).toContainText(`Normal prose paragraph for click editing ${ts}.`);

      // Wait for ![[embed]] to hydrate
      await expect(tab.locator('[data-testid="sempkm-embed-card"]').first()).toBeVisible({ timeout: 10000 });

      // 2. Clicking a [[wikilink]] inside body navigates without entering edit mode
      const wikilink = mdBody.locator('a.sempkm-wikilink').first();
      await expect(wikilink).toBeVisible({ timeout: 5000 });
      await wikilink.click();
      await waitForIdle(ownerPage);
      // Event Sourcing tab opened; original note must still be in read mode
      await openObjectTab(ownerPage, noteIri, noteTitle);
      await expect(tab.locator('[data-testid="object-body-read"]')).toBeVisible();
      await expect(tab.locator('[data-testid="object-body-editor"]')).toBeHidden();

      // 3. Clicking inside an ![[embed]] card header button navigates without entering edit mode
      const embedTitleBtn = tab.locator('.sempkm-embed-title').first();
      await embedTitleBtn.click();
      await waitForIdle(ownerPage);
      await openObjectTab(ownerPage, noteIri, noteTitle);
      await expect(tab.locator('[data-testid="object-body-read"]')).toBeVisible();
      await expect(tab.locator('[data-testid="object-body-editor"]')).toBeHidden();

      // 4. Dragging to select prose does NOT enter edit mode
      const paraBox = await mdBody.locator('p').first().boundingBox();
      expect(paraBox).not.toBeNull();
      await ownerPage.mouse.move(paraBox!.x + 8, paraBox!.y + paraBox!.height / 2);
      await ownerPage.mouse.down();
      await ownerPage.mouse.move(paraBox!.x + 120, paraBox!.y + paraBox!.height / 2, { steps: 5 });
      await ownerPage.mouse.up();
      await expect(tab.locator('[data-testid="object-body-read"]')).toBeVisible();
      await expect(tab.locator('[data-testid="object-body-editor"]')).toBeHidden();

      // Clear selection before clicking prose
      await ownerPage.evaluate(() => window.getSelection()?.removeAllRanges());

      // 5. Clicking normal Markdown prose enters in-place CM6 editor
      await mdBody.locator('p').first().click();
      const bodyEditor = tab.locator('[data-testid="object-body-editor"]');
      await expect(bodyEditor).toBeVisible({ timeout: 10000 });
      await expect(tab.locator('[data-testid="object-body-read"]')).toBeHidden();
      await expect(tab.locator('.mode-toggle')).toHaveText('Cancel');
      await expect(tab.locator('.btn-save')).toBeVisible();
      await expect(bodyEditor.locator('.cm-editor')).toBeVisible({ timeout: 10000 });

      // 6. Append text in CM6 and save via Ctrl+S
      await ownerPage.waitForFunction(
        (iri) => !!(window as any).SemPKM?.getEditor?.(iri),
        noteIri,
        { timeout: 10000 },
      );
      await bodyEditor.locator('.cm-content').click();
      const appendedLine = `Appended via click-to-edit ${ts}.`;
      await ownerPage.evaluate(
        ({ iri, line }) => {
          const ed = (window as any).SemPKM.getEditor(iri);
          if (ed) {
            const cur = ed.state.doc.toString();
            ed.dispatch({
              changes: { from: 0, to: cur.length, insert: cur + '\n\n' + line },
              selection: { anchor: cur.length + 2 + line.length },
            });
            ed.focus();
          }
        },
        { iri: noteIri, line: appendedLine },
      );

      const [saveResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/body') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        ownerPage.keyboard.press('Control+s'),
      ]);
      expect(saveResp.ok()).toBeTruthy();
      await expect(tab.locator('.editor-status')).toContainText('Saved', { timeout: 5000 });

      // 7. Press Escape (when clean) -> returns to read view with updated Markdown
      await bodyEditor.locator('.cm-content').focus();
      await ownerPage.keyboard.press('Escape');
      await expect(tab.locator('[data-testid="object-body-read"]')).toBeVisible({ timeout: 10000 });
      await expect(bodyEditor).toBeHidden();
      await expect(tab.locator('.mode-toggle')).toHaveText('Edit');
      await expect(tab.locator('[data-testid="object-markdown-body"]')).toContainText(appendedLine, { timeout: 10000 });

      // 8. Alt+E enters edit mode; dirty Escape triggers discard confirmation dialog
      await ownerPage.keyboard.press('Alt+e');
      await expect(bodyEditor).toBeVisible({ timeout: 10000 });
      await bodyEditor.locator('.cm-content').click();
      await ownerPage.keyboard.type('\nUnsaved transient line');
      await ownerPage.keyboard.press('Escape');

      const discardDialog = ownerPage.locator('dialog.sempkm-dialog[open]');
      await expect(discardDialog).toBeVisible({ timeout: 5000 });
      await discardDialog.getByRole('button', { name: 'Discard' }).click();
      await expect(tab.locator('[data-testid="object-body-read"]')).toBeVisible({ timeout: 10000 });
      await expect(tab.locator('[data-testid="object-markdown-body"]')).not.toContainText('Unsaved transient line');

      // 9. Explicit "Edit Properties" slide-over sheet: Cancel discard guard + Save primary
      const editPropsBtn = tab.locator('[data-testid="edit-properties-btn"]');
      await expect(editPropsBtn).toBeVisible();
      await editPropsBtn.click();

      const sheet = tab.locator('[data-testid="properties-sheet"].is-open');
      await expect(sheet).toBeVisible({ timeout: 10000 });
      const sheetSave = sheet.locator('[data-testid="properties-save-btn"]');
      const sheetCancel = sheet.locator('[data-testid="properties-cancel-btn"]');
      await expect(sheetSave).toHaveClass(/btn-primary/);
      await expect(sheetCancel).toHaveClass(/btn-ghost/);

      const titleInput = sheet.locator('input[name="http://purl.org/dc/terms/title"]').first();
      await titleInput.fill('Transient Cancelled Title');
      await sheetCancel.click();
      const propsDiscardDialog = ownerPage.locator('dialog.sempkm-dialog[open]');
      await expect(propsDiscardDialog).toBeVisible({ timeout: 5000 });
      await propsDiscardDialog.getByRole('button', { name: 'Discard' }).click();
      await expect(sheet).toBeHidden({ timeout: 5000 });
      await expect(tab.locator('.object-toolbar-title')).toHaveText(noteTitle);

      // Re-open Edit Properties, update Title, and click Save -> sheet closes & toolbar/read props update
      await editPropsBtn.click();
      await expect(sheet).toBeVisible({ timeout: 10000 });
      await sheet.locator('input[name="http://purl.org/dc/terms/title"]').first().fill(updatedTitle);
      const [propSaveResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/save') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        sheetSave.click(),
      ]);
      expect(propSaveResp.ok()).toBeTruthy();
      await expect(sheet).toBeHidden({ timeout: 10000 });
      await expect(tab.locator('.object-toolbar-title')).toHaveText(updatedTitle, { timeout: 10000 });

      // 10. Empty-body placeholder click-to-edit
      await openObjectTab(ownerPage, emptyIri, `Empty Click Note ${ts}`);
      const emptyTab = ownerPage.locator(`.object-tab[data-object-iri="${emptyIri}"]`);
      const placeholder = emptyTab.locator('[data-testid="object-body-placeholder"]');
      await expect(placeholder).toBeVisible({ timeout: 10000 });
      await placeholder.click();
      await expect(emptyTab.locator('[data-testid="object-body-editor"]')).toBeVisible({ timeout: 10000 });
      await expect(emptyTab.locator('.cm-editor')).toBeVisible({ timeout: 10000 });

      const cspViolations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
      expect(cspViolations).toEqual([]);
    } finally {
      await ownerRequest.post(`${BASE_URL}/browser/objects/delete`, {
        data: { iris: cleanupIris },
      });
    }
  });
});
