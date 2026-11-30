/**
 * SHACL Create/Edit Object Form Redesign E2E Tests (GH #91 / wt-forms)
 *
 * Verifies WORKSPACE-UI-POLISH-AND-PKM-GAPS.md C.1, C.3 and TOUR #18, #21, #22:
 * - Responsive full-width input layout (no ~45-55% dead whitespace on right)
 * - Tighter .form-field, .field-help, and .form-group-content spacing
 * - Clean uppercase section headers with hairline separators (no boxed cards or left accent bars)
 * - Calm inline/collapsible Form Guide (.form-helptext-top / .form-helptext-summary)
 * - Zero stray ◁ / ▷ glyphs and clean Lucide collapse-toggle SVG
 * - Button semantics: Save = single filled primary, Cancel = ghost/secondary, Delete = destructive
 */
import { test, expect } from '../../fixtures/auth';
import { SEED, TYPES } from '../../fixtures/seed-data';
import { waitForIdle } from '../../helpers/wait-for';

const BASE_URL = process.env.TEST_BASE_URL || 'http://localhost:3901';

async function expandProperties(page: any) {
  const badge = page.locator('.properties-toggle-badge').first();
  if (await badge.count() === 0) return;
  await badge.waitFor({ state: 'visible', timeout: 5000 });
  const expanded = await page.locator('.properties-collapsible.expanded').count();
  if (expanded > 0) return;
  await badge.click();
  await page.waitForFunction(
    () => document.querySelectorAll('.properties-collapsible.expanded').length > 0,
    { timeout: 5000 },
  );
}

test.describe('SHACL Form Redesign (GH #91)', () => {
  test('Create form has responsive inputs, compact spacing, uppercase sections, calm Form Guide, and primary Create button', async ({ ownerPage }) => {
    await ownerPage.setViewportSize({ width: 1440, height: 900 });
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await ownerPage.waitForSelector('[data-testid="workspace"]', { timeout: 15000 });

    // Open Create Note form via dockview panel
    await ownerPage.evaluate((typeIri) => {
      const dv = (window as any).SemPKM._dockview;
      if (dv) {
        dv.addPanel({
          id: 'new-note-redesign-' + Date.now(),
          component: 'special-panel',
          params: { specialType: 'objects/new?type=' + encodeURIComponent(typeIri), isView: false, isSpecial: true },
          title: 'New Note',
        });
      }
    }, TYPES.Note);

    const formContainer = ownerPage.locator('[data-testid="object-form"]').first();
    await expect(formContainer).toBeVisible({ timeout: 20000 });
    await waitForIdle(ownerPage);

    // 1. Zero stray ◁ / ▷ glyphs and clean Lucide collapse toggle
    const containerText = await formContainer.innerText();
    expect(containerText).not.toContain('◁');
    expect(containerText).not.toContain('▷');

    const collapseIcon = formContainer.locator('.collapse-toggle svg');
    await expect(collapseIcon).toBeVisible();
    const collapseBox = await collapseIcon.boundingBox();
    expect(collapseBox).not.toBeNull();
    expect(collapseBox!.width).toBeGreaterThan(8);
    expect(collapseBox!.height).toBeGreaterThan(8);

    // 2. Responsive input layout (TOUR #21): container is un-capped and inputs fill panel width
    const layoutMetrics = await formContainer.evaluate((container) => {
      const cs = getComputedStyle(container);
      const cRect = container.getBoundingClientRect();
      const padLeft = parseFloat(cs.paddingLeft);
      const padRight = parseFloat(cs.paddingRight);
      const innerWidth = cRect.width - padLeft - padRight;
      const titleInput = container.querySelector('input[type="text"]') as HTMLInputElement | null;
      const inputRect = titleInput ? titleInput.getBoundingClientRect() : null;
      return {
        maxWidth: cs.maxWidth,
        containerWidth: cRect.width,
        innerWidth,
        inputWidth: inputRect ? inputRect.width : 0,
        scrollWidth: container.scrollWidth,
        clientWidth: container.clientWidth,
      };
    });
    expect(layoutMetrics.maxWidth).toBe('none');
    expect(layoutMetrics.containerWidth).toBeGreaterThan(600);
    expect(layoutMetrics.inputWidth / layoutMetrics.innerWidth).toBeGreaterThan(0.85);
    expect(layoutMetrics.scrollWidth).toBeLessThanOrEqual(layoutMetrics.clientWidth + 2);

    // 3. Tighter helptext & field spacing (TOUR #18)
    const spacingMetrics = await formContainer.evaluate((container) => {
      const field = container.querySelector('.form-field') as HTMLElement | null;
      const help = container.querySelector('.field-help') as HTMLElement | null;
      const groupContent = container.querySelector('.form-group-content') as HTMLElement | null;
      return {
        fieldMarginBottom: field ? parseFloat(getComputedStyle(field).marginBottom) : -1,
        helpMarginBottom: help ? parseFloat(getComputedStyle(help).marginBottom) : -1,
        groupPaddingTop: groupContent ? parseFloat(getComputedStyle(groupContent).paddingTop) : -1,
      };
    });
    expect(spacingMetrics.fieldMarginBottom).toBeLessThanOrEqual(12);
    expect(spacingMetrics.helpMarginBottom).toBeLessThanOrEqual(6);
    expect(spacingMetrics.groupPaddingTop).toBeLessThanOrEqual(12);

    // 4. Clean uppercase section headers with hairline separators (TOUR #22, C.3)
    const groupStyles = await formContainer.evaluate((container) => {
      const group = container.querySelector('details.form-group') as HTMLElement | null;
      const summary = container.querySelector('.form-group-summary') as HTMLElement | null;
      if (!group || !summary) return null;
      const gStyle = getComputedStyle(group);
      const sStyle = getComputedStyle(summary);
      return {
        groupBorderTopStyle: gStyle.borderTopStyle,
        groupBorderRadius: gStyle.borderRadius,
        groupBg: gStyle.backgroundColor,
        groupOverflow: gStyle.overflow,
        summaryTextTransform: sStyle.textTransform,
        summaryBorderLeftWidth: sStyle.borderLeftWidth,
        summaryBorderBottomWidth: sStyle.borderBottomWidth,
        summaryBorderBottomStyle: sStyle.borderBottomStyle,
      };
    });
    expect(groupStyles).not.toBeNull();
    expect(groupStyles!.groupBorderTopStyle).toBe('none');
    expect(groupStyles!.groupBorderRadius).toBe('0px');
    expect(groupStyles!.groupBg).toBe('rgba(0, 0, 0, 0)');
    expect(groupStyles!.groupOverflow).toBe('visible');
    expect(groupStyles!.summaryTextTransform).toBe('uppercase');
    expect(groupStyles!.summaryBorderLeftWidth).toBe('0px');
    expect(groupStyles!.summaryBorderBottomWidth).toBe('1px');
    expect(groupStyles!.summaryBorderBottomStyle).toBe('solid');

    // Collapsible <details>/<summary> behavior still works
    const firstGroup = formContainer.locator('details.form-group').first();
    await expect(firstGroup).toHaveAttribute('open', '');
    await firstGroup.locator('.form-group-summary').click();
    await expect(firstGroup).not.toHaveAttribute('open');
    await firstGroup.locator('.form-group-summary').click();
    await expect(firstGroup).toHaveAttribute('open', '');

    // 5. Calm inline/collapsible Form Guide (C.3)
    const formGuide = formContainer.locator('.form-helptext-top');
    await expect(formGuide).toBeVisible();
    const guideStyles = await formGuide.evaluate((el) => {
      const cs = getComputedStyle(el);
      return {
        borderTopStyle: cs.borderTopStyle,
        backgroundColor: cs.backgroundColor,
      };
    });
    expect(guideStyles.borderTopStyle).toBe('none');
    expect(guideStyles.backgroundColor).toBe('rgba(0, 0, 0, 0)');

    await expect(formGuide).not.toHaveAttribute('open');
    await formContainer.locator('.form-helptext-summary').click();
    await expect(formGuide).toHaveAttribute('open', '');
    await expect(formContainer.locator('#helptext-form-rendered')).toBeVisible();

    // 6. Primary Create button semantics (C.1)
    const submitBtn = formContainer.locator('[data-testid="save-button"]');
    await expect(submitBtn).toHaveClass(/btn-primary/);
    const submitBg = await submitBtn.evaluate((el) => getComputedStyle(el).backgroundColor);
    expect(submitBg).not.toBe('rgba(0, 0, 0, 0)');
    expect(submitBg).not.toBe('transparent');
  });

  test('Edit form and toolbar verify full-width responsiveness, clean headers, and Save/Cancel/Delete button semantics', async ({ ownerPage }) => {
    await ownerPage.setViewportSize({ width: 1440, height: 900 });
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await ownerPage.waitForSelector('[data-testid="workspace"]', { timeout: 15000 });

    await ownerPage.evaluate(
      ({ iri, label }) => {
        if (typeof (window as any).SemPKM.openTab === 'function') {
          (window as any).SemPKM.openTab(iri, label, 'read');
        }
      },
      { iri: SEED.notes.architecture.iri, label: SEED.notes.architecture.title },
    );
    await ownerPage.waitForSelector('.object-tab', { timeout: 15000 });
    await waitForIdle(ownerPage);

    const objectTab = ownerPage.locator('.object-tab').first();
    const tabText = await objectTab.innerText();
    expect(tabText).not.toContain('◁');
    expect(tabText).not.toContain('▷');

    // Open Edit Properties slide-over sheet
    const editPropsBtn = objectTab.locator('[data-testid="edit-properties-btn"]').first();
    const saveBtn = objectTab.locator('[data-testid="properties-save-btn"]').first();
    const cancelBtn = objectTab.locator('[data-testid="properties-cancel-btn"]').first();
    const deleteBtn = objectTab.locator('.delete-btn').first();

    await editPropsBtn.click();
    await expect(objectTab.locator('[data-testid="properties-sheet"].is-open')).toBeVisible({ timeout: 10000 });
    await waitForIdle(ownerPage);

    // Edit form responsive width check (TOUR #21): inputs span Properties Sheet width without dead right half
    const editMetrics = await objectTab.evaluate((tab) => {
      const sheetBody = tab.querySelector('.properties-sheet-body') as HTMLElement | null;
      const container = tab.querySelector('.properties-sheet .object-form-container') as HTMLElement | null;
      const titleInput = container?.querySelector('input[type="text"]') as HTMLInputElement | null;
      if (!sheetBody || !container || !titleInput) return null;
      const sbRect = sheetBody.getBoundingClientRect();
      const cRect = container.getBoundingClientRect();
      const inRect = titleInput.getBoundingClientRect();
      return {
        sheetBodyWidth: sbRect.width,
        containerWidth: cRect.width,
        containerMaxWidth: getComputedStyle(container).maxWidth,
        inputWidth: inRect.width,
      };
    });
    expect(editMetrics).not.toBeNull();
    expect(editMetrics!.containerMaxWidth).toBe('none');
    expect(editMetrics!.containerWidth / editMetrics!.sheetBodyWidth).toBeGreaterThan(0.9);
    expect(editMetrics!.inputWidth / editMetrics!.sheetBodyWidth).toBeGreaterThan(0.8);

    // Button semantics (C.1):
    // Save = single filled primary button (teal accent, non-transparent)
    await expect(saveBtn).toBeVisible();
    await expect(saveBtn).toHaveClass(/btn-primary/);
    const saveStyles = await saveBtn.evaluate((el) => {
      const cs = getComputedStyle(el);
      return { bg: cs.backgroundColor, color: cs.color };
    });
    expect(saveStyles.bg).not.toBe('rgba(0, 0, 0, 0)');
    // Verify Save is NOT red (R should not dominate G+B)
    const saveRgb = saveStyles.bg.match(/\d+/g)?.map(Number) || [0, 0, 0];
    expect(saveRgb[1]).toBeGreaterThan(saveRgb[0]); // Teal has G > R

    // Cancel = ghost/secondary button (transparent background, bordered)
    await expect(cancelBtn).toBeVisible();
    await expect(cancelBtn).toHaveText('Cancel');
    const cancelStyles = await cancelBtn.evaluate((el) => {
      const cs = getComputedStyle(el);
      return { bg: cs.backgroundColor, borderWidth: cs.borderTopWidth };
    });
    expect(cancelStyles.bg).toBe('rgba(0, 0, 0, 0)');
    expect(cancelStyles.borderWidth).toBe('1px');

    // Delete = destructive red reserved strictly for Delete on hover
    await expect(deleteBtn).toBeVisible();
    await deleteBtn.hover();
    await expect.poll(async () => {
      const color = await deleteBtn.evaluate((el) => getComputedStyle(el).color);
      const rgb = color.match(/\d+/g)?.map(Number) || [0, 0, 0];
      return rgb[0] > rgb[1] && rgb[0] > rgb[2];
    }, { timeout: 2000 }).toBe(true);
  });
});
