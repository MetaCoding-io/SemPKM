/**
 * Explorer Mode Switching E2E Tests
 *
 * Tests the explorer mode dropdown and mode-switching behavior:
 * - Dropdown visible with three mode options, by-type default shows nav sections
 * - Switching to hierarchy shows empty state or hierarchy nodes
 * - Switching to by-tag shows real tag folders, switching back restores by-type tree
 * - Lazy expansion works after mode round-trip
 * - Multi-select state clears on mode switch
 *
 * NOTE: Limited to 5 tests to stay within the auth rate limit (5 magic-link
 * calls per minute). Tests are combined where logically related.
 */
import { test, expect } from '../../fixtures/auth';
import { SEL } from '../../helpers/selectors';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

const BASE_URL = process.env.TEST_BASE_URL || 'http://localhost:3901';
const CONFIG_DROPDOWN = '#section-objects .explorer-config-dropdown';

async function waitForExplorerPresets(page: import('@playwright/test').Page) {
  await expect(page.locator(CONFIG_DROPDOWN)).toBeVisible({ timeout: 10000 });
  await page.waitForFunction(
    (selector) => {
      const dd = document.querySelector(selector) as HTMLSelectElement | null;
      if (!dd) return false;
      const labels = Array.from(dd.options).map((o) => o.textContent?.trim());
      return labels.includes('By Type') && labels.includes('By Tag') && labels.includes('Hierarchy');
    },
    CONFIG_DROPDOWN,
    { timeout: 10000 },
  );
}

test.describe('Explorer Mode Switching', () => {
  test('dropdown visible with preset options and default tree shows nav sections', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await waitForExplorerPresets(ownerPage);

    // --- Dropdown visibility and preset options ---
    const dropdown = ownerPage.locator(CONFIG_DROPDOWN);
    await expect(dropdown).toBeVisible();

    const optionLabels = (await dropdown.locator('option').allTextContents()).map((t) => t.trim());
    expect(optionLabels).toContain('By Type');
    expect(optionLabels).toContain('By Tag');
    expect(optionLabels).toContain('Hierarchy');

    // --- Default config ('') renders by-type nav sections ---
    await expect(dropdown).toHaveValue('');

    const treeBody = ownerPage.locator(SEL.explorer.treeBody);
    const sections = treeBody.locator(SEL.nav.section);
    const count = await sections.count();
    expect(count).toBeGreaterThanOrEqual(1);

    // Placeholder should NOT be present in default mode
    const placeholder = treeBody.locator(SEL.explorer.placeholder);
    await expect(placeholder).toHaveCount(0);
  });

  test('switching to hierarchy shows empty state or hierarchy nodes', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await waitForExplorerPresets(ownerPage);

    // Switch to hierarchy mode
    await ownerPage.locator(CONFIG_DROPDOWN).selectOption({ label: 'Hierarchy' });
    await waitForIdle(ownerPage);

    const treeBody = ownerPage.locator(SEL.explorer.treeBody);

    // Placeholder (data-testid="explorer-placeholder") should NOT be present —
    // hierarchy now returns real content or a descriptive empty state
    const placeholder = treeBody.locator(SEL.explorer.placeholder);
    await expect(placeholder).toHaveCount(0);

    // Hierarchy mode should show either hierarchy nodes OR an empty-state message
    const hierarchyNodes = treeBody.locator('[data-testid="hierarchy-node"]');
    const emptyState = treeBody.locator('.tree-empty');
    await expect(hierarchyNodes.first().or(emptyState.first())).toBeVisible({ timeout: 10000 });

    const nodeCount = await hierarchyNodes.count();
    const emptyCount = await emptyState.count();
    expect(nodeCount + emptyCount).toBeGreaterThanOrEqual(1);

    // If empty state is shown, it should mention "hierarchy" (case-insensitive)
    if (emptyCount > 0) {
      const text = await emptyState.innerText();
      expect(text.toLowerCase()).toContain('hierarchy');
    }

    // Nav sections from default tree should NOT be present
    const sections = treeBody.locator(SEL.nav.section);
    await expect(sections).toHaveCount(0);
  });

  test('switching to by-tag shows tag folders and resetting restores default tree', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await waitForExplorerPresets(ownerPage);

    // --- Switch to By Tag preset ---
    await ownerPage.locator(CONFIG_DROPDOWN).selectOption({ label: 'By Tag' });
    await waitForIdle(ownerPage);

    const treeBody = ownerPage.locator(SEL.explorer.treeBody);

    // By Tag shows config-driven tag folders (not a placeholder)
    const tagFolders = treeBody.locator('[data-testid="config-folder"], [data-testid="tag-folder"]');
    await expect(tagFolders.first()).toBeVisible({ timeout: 10000 });
    const folderCount = await tagFolders.count();
    expect(folderCount).toBeGreaterThanOrEqual(1);

    // Placeholder should NOT be present
    const placeholder = treeBody.locator(SEL.explorer.placeholder);
    await expect(placeholder).toHaveCount(0);

    // Nav sections from default tree should NOT be present
    const sections = treeBody.locator(SEL.nav.section);
    await expect(sections).toHaveCount(0);

    // --- Reset back to default by-type tree ---
    await ownerPage.locator(CONFIG_DROPDOWN).selectOption('');
    await waitForIdle(ownerPage);

    // Wait for nav sections to reappear
    await expect(sections.first()).toBeVisible({ timeout: 10000 });
    const count = await sections.count();
    expect(count).toBeGreaterThanOrEqual(1);

    // Tag folders should be gone
    await expect(tagFolders).toHaveCount(0);
  });

  test('lazy expansion works after mode round-trip', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await waitForExplorerPresets(ownerPage);

    // Switch to hierarchy then back to default by-type tree
    await ownerPage.locator(CONFIG_DROPDOWN).selectOption({ label: 'Hierarchy' });
    await waitForIdle(ownerPage);
    // Hierarchy shows real content or empty state (not placeholder)
    const treeBody2 = ownerPage.locator(SEL.explorer.treeBody);
    const hierarchyContent = treeBody2.locator('[data-testid="hierarchy-node"], .tree-empty');
    await expect(hierarchyContent.first()).toBeVisible({ timeout: 10000 });

    await ownerPage.locator(CONFIG_DROPDOWN).selectOption('');
    await waitForIdle(ownerPage);

    // Wait for type nodes to load
    const treeBody = ownerPage.locator(SEL.explorer.treeBody);
    const typeNodes = treeBody.locator(SEL.nav.section);
    await expect(typeNodes.first()).toBeVisible({ timeout: 10000 });

    // Click the first type node to trigger lazy expansion
    await typeNodes.first().click();
    await ownerPage.waitForTimeout(2000);
    await waitForIdle(ownerPage);

    // The tree-children container should have content loaded
    const childrenContainer = treeBody.locator('.tree-children').first();
    const content = await childrenContainer.innerHTML();
    expect(content.length).toBeGreaterThan(0);
  });

  test('multi-select clears on mode switch', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await waitForExplorerPresets(ownerPage);

    // First expand a type node to get tree-leaf items
    const typeNodes = ownerPage.locator(SEL.explorer.treeBody).locator(SEL.nav.section);
    await expect(typeNodes.first()).toBeVisible({ timeout: 5000 });
    await typeNodes.first().click();
    await ownerPage.waitForTimeout(2000);
    await waitForIdle(ownerPage);

    // Look for tree-leaf items (objects in the expanded type)
    const leafItems = ownerPage.locator('#section-objects .tree-leaf[data-iri]');
    const leafCount = await leafItems.count();

    if (leafCount >= 1) {
      // Ctrl+click to create a selection
      await leafItems.nth(0).click({ modifiers: ['ControlOrMeta'] });

      if (leafCount >= 2) {
        await leafItems.nth(1).click({ modifiers: ['ControlOrMeta'] });
      }

      // Selection badge should be visible
      const badge = ownerPage.locator('#selection-badge');
      await expect(badge).toBeVisible();

      // Switch mode — selection should clear
      await ownerPage.locator(CONFIG_DROPDOWN).selectOption({ label: 'Hierarchy' });
      await waitForIdle(ownerPage);

      // Selection badge should be hidden
      await expect(badge).not.toBeVisible();
    } else {
      // No items to select — skip the selection part but verify mode switch works
      test.skip(true, 'No tree-leaf items available for multi-select test');
    }
  });
});
