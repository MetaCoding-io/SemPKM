/**
 * Wave 6 UI Polish E2E Tests (GH #94: D.1, D.4, D.6, TOUR #23)
 *
 * Covers:
 * - D.1: Compact Cards View (~80-95px height), type chip, 2-line excerpt,
 *        modified date, relation count, flip to back, strict CSP
 * - D.4: Read view property table wrapping without clipping pills/badges
 * - D.6: Lucide SVG icons in editor toolbar + Link-to-Object ([[) & ordered-list
 * - TOUR #23: Systemic hairline separators on tree nodes and property rows
 */
import { test, expect } from '../../fixtures/auth';
import { SEED } from '../../fixtures/seed-data';
import { SEL } from '../../helpers/selectors';
import { waitForIdle, waitForWorkspace } from '../../helpers/wait-for';
import { openGenericViewTab } from '../../helpers/dockview';

const BASE_URL = process.env.TEST_BASE_URL || 'http://localhost:3901';
const BPKM = 'urn:sempkm:model:basic-pkm:';
const DCTERMS = 'http://purl.org/dc/terms/';

test.describe('Wave 6 UI Polish (GH #94)', () => {
  test('compact cards show metadata & compact height with strict CSP', async ({ ownerPage }) => {
    const cspViolations: string[] = [];
    ownerPage.on('securitypolicyviolation', (e) => {
      cspViolations.push(`${e.violatedDirective}: ${e.blockedURI}`);
    });

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await ownerPage.evaluate(() => {
      localStorage.setItem('sempkm_generic_type_card', 'urn:sempkm:model:basic-pkm:Note');
    });

    await openGenericViewTab(ownerPage, 'card', SEL.views.card, '', '', 20_000);
    await waitForIdle(ownerPage);

    const firstCard = ownerPage.locator(SEL.views.card).first();
    await expect(firstCard).toBeVisible();

    // Compact height (~92px, well under the old 230px height)
    const box = await firstCard.boundingBox();
    expect(box).not.toBeNull();
    expect(box!.height).toBeLessThan(140);

    // Compact front metadata anatomy
    await expect(firstCard.locator('.card-type-chip')).toBeVisible();
    await expect(firstCard.locator('.card-type-chip svg.lucide')).toHaveCount(1);
    await expect(firstCard.locator('.card-title')).toBeVisible();
    await expect(firstCard.locator('.card-meta-footer')).toBeVisible();
    await expect(firstCard.locator('.card-rel-count')).toBeVisible();
    const relText = await firstCard.locator('.card-rel-count').innerText();
    expect(relText.trim()).toMatch(/^\d+$/);
    await expect(firstCard.locator('.card-rel-count')).toHaveAttribute('title', /Relations\s*\(\d+\)/);

    // Flip control remains functional
    await firstCard.locator('.card-btn-flip').first().click();
    await expect(firstCard).toHaveClass(/flipped/);

    expect(cspViolations).toEqual([]);
  });

  test('read view wraps long property values & systemic separators render cleanly', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const cspViolations: string[] = [];
    ownerPage.on('securitypolicyviolation', (e) => {
      cspViolations.push(`${e.violatedDirective}: ${e.blockedURI}`);
    });

    const longWord = 'LongUnbrokenTokenValue_' + 'X'.repeat(110);
    const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: `${BPKM}Note`,
          properties: {
            [`${DCTERMS}title`]: `Wrap Test Note ${longWord}`,
            [`${BPKM}tags`]: ['wave6-wrap-tag', 'very_long_tag_' + 'Z'.repeat(60)],
          },
        },
      },
    });
    expect(createResp.ok()).toBeTruthy();
    const createdIri: string = (await createResp.json()).results[0].iri;

    try {
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);

      // TOUR #23: Systemic separators on explorer tree nodes
      const treeBorderStyle = await ownerPage.evaluate(() => {
        const node = document.querySelector('.tree-node');
        return node ? getComputedStyle(node).borderBottomStyle : 'none';
      });
      expect(treeBorderStyle).toBe('solid');

      await ownerPage.evaluate((iri) => {
        (window as any).SemPKM.openTab(iri, 'Wrap Test Note', 'read');
      }, createdIri);
      await ownerPage.waitForSelector('.object-read-view .property-table', { timeout: 15_000 });
      await waitForIdle(ownerPage);

      // Ensure properties are expanded if collapsed
      const badge = ownerPage.locator('.properties-toggle-badge').first();
      if ((await badge.count()) > 0 && (await ownerPage.locator('.properties-collapsible.expanded').count()) === 0) {
        await badge.click();
      }

      // Property row hairline separator (border lives on .property-value/.property-label since .property-row is display:contents)
      const propRowBorder = await ownerPage.evaluate(() => {
        const valCell = document.querySelector('.property-row .property-value');
        return valCell ? getComputedStyle(valCell).borderBottomStyle : 'none';
      });
      expect(propRowBorder).toBe('solid');

      // Property values wrap cleanly without overflowing their container
      const overflowCheck = await ownerPage.evaluate(() => {
        const values = Array.from(document.querySelectorAll('.property-value'));
        return values.map((el) => ({
          scrollW: el.scrollWidth,
          clientW: el.clientWidth,
          minW: getComputedStyle(el).minWidth,
        }));
      });
      expect(overflowCheck.length).toBeGreaterThan(0);
      for (const item of overflowCheck) {
        if (item.clientW > 0) {
          expect(item.scrollW).toBeLessThanOrEqual(item.clientW + 4);
        }
      }

      expect(cspViolations).toEqual([]);
    } finally {
      await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: { query: `DELETE WHERE { <${createdIri}> ?p ?o }` },
      });
      await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: { query: `DELETE WHERE { ?s ?p <${createdIri}> }` },
      });
    }
  });

  test('editor toolbar renders Lucide icons & Link-to-Object inserts [[', async ({ ownerPage }) => {
    const cspViolations: string[] = [];
    ownerPage.on('securitypolicyviolation', (e) => {
      cspViolations.push(`${e.violatedDirective}: ${e.blockedURI}`);
    });

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await ownerPage.evaluate((iri) => {
      (window as any).SemPKM.openTab(iri, 'Architecture Note', 'edit');
    }, SEED.notes.architecture.iri);
    await ownerPage.waitForSelector('.editor-toolbar .editor-btn', { timeout: 15_000 });
    await ownerPage.waitForSelector('.cm-editor .cm-content', { timeout: 15_000 });
    await waitForIdle(ownerPage);

    // Lucide SVGs mounted inside toolbar buttons
    const lucideCount = await ownerPage.locator('.editor-toolbar .editor-btn svg.lucide').count();
    expect(lucideCount).toBeGreaterThanOrEqual(8);

    // Click ordered-list button and Link-to-Object ([[) button
    const cmContent = ownerPage.locator('.cm-editor .cm-content').first();
    await cmContent.click();

    await ownerPage.locator('.editor-toolbar button[data-editor-cmd="link-to-object"]').first().click();
    await expect(cmContent).toContainText('[[');

    await ownerPage.locator('.editor-toolbar button[data-editor-cmd="ordered-list"]').first().click();
    await expect(cmContent).toContainText('1.');

    expect(cspViolations).toEqual([]);
  });
});
