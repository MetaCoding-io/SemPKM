/**
 * Heading Outline/TOC & Editor Word Count E2E Tests (GH #109)
 *
 * Covers:
 * - Collapsible Table of Contents derived from rendered h1-h4 headings in object_read.html
 * - Hidden when < 2 headings exist
 * - Visible & collapsible when >= 2 headings exist; clicking scrolls smoothly to heading anchor
 *   under strict CSP without entering inline edit mode
 * - Live word & character count indicator in CodeMirror 6 Markdown body editor
 * - Updates live as text changes, persists after Ctrl+S / Esc round-trip
 * - Zero strict-CSP violations
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';
import { openObjectTab } from '../../helpers/dockview';

test.describe('Heading Outline/TOC & Editor Word Count (#109)', () => {
  test('hides TOC for <2 headings, renders collapsible smooth-scroll TOC for >=2 headings, and updates live editor word/char count', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const singleTitle = `Single Heading Note ${ts}`;
    const multiTitle = `Multi Heading Note ${ts}`;
    const filler = Array.from({ length: 14 }, (_, i) => `Paragraph ${i + 1} filler prose for scrolling distance.`).join('\n\n');
    const multiBody = [
      '# Overview',
      '',
      'Introductory words here.',
      '',
      '## Architecture',
      '',
      filler,
      '',
      '### Storage Layer',
      '',
      'Details about storage.',
      '',
      '#### Index Format',
      '',
      'Final section content.',
    ].join('\n');

    const cleanupIris: string[] = [];

    const createSingle = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [
        {
          command: 'object.create',
          slot: 's',
          params: {
            type: TYPES.Note,
            properties: { 'http://purl.org/dc/terms/title': singleTitle },
          },
        },
        {
          command: 'body.set',
          params: {
            iri: '@slot:s',
            body: '# Only One Heading\n\nJust one section here.',
            predicate: 'urn:sempkm:model:basic-pkm:body',
          },
        },
      ],
    });
    expect(createSingle.ok()).toBeTruthy();
    const singleIri = (await createSingle.json()).results[0].iri as string;
    cleanupIris.push(singleIri);

    const createMulti = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: [
        {
          command: 'object.create',
          slot: 'm',
          params: {
            type: TYPES.Note,
            properties: { 'http://purl.org/dc/terms/title': multiTitle },
          },
        },
        {
          command: 'body.set',
          params: {
            iri: '@slot:m',
            body: multiBody,
            predicate: 'urn:sempkm:model:basic-pkm:body',
          },
        },
      ],
    });
    expect(createMulti.ok()).toBeTruthy();
    const multiIri = (await createMulti.json()).results[0].iri as string;
    cleanupIris.push(multiIri);

    await ownerPage.addInitScript(() => {
      const w = window as any;
      w.__tocCspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        w.__tocCspViolations.push({
          directive: e.violatedDirective,
          blockedURI: e.blockedURI,
        });
      });
    });

    try {
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);

      // 1. Note with < 2 headings: TOC remains hidden
      await openObjectTab(ownerPage, singleIri, singleTitle);
      const singleTab = ownerPage.locator(`.object-tab[data-object-iri="${singleIri}"]`);
      await expect(singleTab).toBeVisible({ timeout: 15000 });
      await expect(singleTab.locator('[data-testid="object-markdown-body"] h1')).toBeVisible({ timeout: 10000 });
      await expect(singleTab.locator('[data-testid="object-toc"]')).toBeHidden();

      // 2. Note with >= 2 headings (h1-h4): TOC visible, collapsible, smooth scroll
      await openObjectTab(ownerPage, multiIri, multiTitle);
      const multiTab = ownerPage.locator(`.object-tab[data-object-iri="${multiIri}"]`);
      await expect(multiTab).toBeVisible({ timeout: 15000 });
      const mdBody = multiTab.locator('[data-testid="object-markdown-body"]');
      await expect(mdBody.locator('h4')).toBeVisible({ timeout: 10000 });

      const toc = multiTab.locator('[data-testid="object-toc"]');
      await expect(toc).toBeVisible();
      await expect(toc.locator('[data-testid="object-toc-count"]')).toHaveText('4');
      const tocLinks = toc.locator('.object-toc-link');
      await expect(tocLinks).toHaveCount(4);
      expect(await tocLinks.allInnerTexts()).toEqual([
        'Overview',
        'Architecture',
        'Storage Layer',
        'Index Format',
      ]);

      // Collapsible via <summary>
      await toc.locator('.object-toc-summary').click();
      await expect(toc.locator('.object-toc-list')).toBeHidden();
      await toc.locator('.object-toc-summary').click();
      await expect(toc.locator('.object-toc-list')).toBeVisible();

      // Clicking a TOC entry scrolls smoothly to the heading without entering edit mode
      await tocLinks.nth(3).click();
      await expect(multiTab.locator('.object-body-region')).toHaveAttribute('data-editing', 'false');
      await expect(tocLinks.nth(3)).toHaveClass(/is-active/);

      const h4TargetId = await tocLinks.nth(3).getAttribute('data-toc-target');
      expect(h4TargetId).toBeTruthy();
      expect(await mdBody.locator('h4').getAttribute('id')).toBe(h4TargetId);

      // 3. Live word & character count in CodeMirror 6 editor
      await multiTab.locator('.mode-toggle').click();
      const editorSection = multiTab.locator('[data-testid="object-body-editor"]');
      await expect(editorSection).toBeVisible({ timeout: 10000 });
      await expect(editorSection.locator('.cm-editor')).toBeVisible({ timeout: 10000 });

      const wordCountEl = editorSection.locator('[data-testid="editor-word-count"]');
      await expect(wordCountEl).toBeVisible();
      const initialCountText = (await wordCountEl.innerText()).trim();
      expect(initialCountText).toMatch(/^\d+\s+words?\s+·\s+\d+\s+chars?$/);

      const initialMatch = initialCountText.match(/^(\d+)\s+words?\s+·\s+(\d+)\s+chars?$/);
      expect(initialMatch).not.toBeNull();
      const initialWords = Number(initialMatch![1]);
      const initialChars = Number(initialMatch![2]);

      // Type two extra words into CodeMirror 6 and verify live update
      const cmContent = editorSection.locator('.cm-content');
      await cmContent.click();
      await ownerPage.keyboard.press('End');
      await ownerPage.keyboard.type(' alpha beta');

      await expect(async () => {
        const updatedText = (await wordCountEl.innerText()).trim();
        const m = updatedText.match(/^(\d+)\s+words?\s+·\s+(\d+)\s+chars?$/);
        expect(m).not.toBeNull();
        expect(Number(m![1])).toBeGreaterThan(initialWords);
        expect(Number(m![2])).toBeGreaterThan(initialChars);
      }).toPass({ timeout: 5000 });

      // Save body with Ctrl+S and exit to read mode — TOC remains intact
      const [saveResp] = await Promise.all([
        ownerPage.waitForResponse(
          (resp) => resp.url().includes('/body') && resp.request().method() === 'POST',
          { timeout: 10000 },
        ),
        ownerPage.keyboard.press('Control+s'),
      ]);
      expect(saveResp.ok()).toBe(true);
      await expect(multiTab.locator('.editor-status')).toContainText('Saved', { timeout: 5000 });
      await cmContent.click();
      await ownerPage.keyboard.press('Escape');
      await expect(multiTab.locator('[data-testid="object-toc"]')).toBeVisible({ timeout: 10000 });

      const cspViolations = await ownerPage.evaluate(() => (window as any).__tocCspViolations || []);
      expect(cspViolations).toEqual([]);
    } finally {
      if (cleanupIris.length > 0) {
        await ownerRequest.post(`${BASE_URL}/api/commands/bulk`, {
          data: {
            commands: cleanupIris.map((iri) => ({
              command: 'object.delete',
              params: { iri },
            })),
            summary: 'Clean up TOC/wordcount E2E fixtures',
          },
        }).catch(() => {});
      }
    }
  });
});
