/**
 * Tag Hierarchy & Autocomplete E2E Tests
 *
 * Tests that:
 * 1. `/`-delimited hierarchical tags appear in the By Tag explorer config
 *    view (`#explorer-config-btn` / `.explorer-config-dropdown`), and
 *    expanding a tag folder loads its child objects
 * 2. Tag folders show `.tree-badge` elements with accurate object counts
 * 3. Tag autocomplete input shows suggestion items when typing slowly
 *
 * Uses `ownerPage` fixture only (no `memberPage`) to stay within
 * the 5/min magic-link rate limit.
 *
 * Seed data has no hierarchical tags, so a setup step creates
 * objects with `/`-delimited tags via the command API.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEL } from '../../helpers/selectors';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

/**
 * Unique prefix to avoid collisions with other test data.
 * Creates a two-level hierarchy: e2ehier/alpha, e2ehier/beta
 */
const TAG_PREFIX = 'e2ehier';
const TAG_CHILD_A = `${TAG_PREFIX}/alpha`;
const TAG_CHILD_B = `${TAG_PREFIX}/beta`;
const TAGS_PREDICATE = 'urn:sempkm:model:basic-pkm:tags';
const CONFIG_DROPDOWN = '#section-objects .explorer-config-dropdown';

/**
 * Create test objects with hierarchical tags via the API.
 * Uses the ownerPage's request context so we share the auth session.
 * Idempotent: checks existing objects via SPARQL / best-effort create.
 */
async function ensureHierarchicalTestData(ownerPage: import('@playwright/test').Page) {
  const cookies = await ownerPage.context().cookies();
  const sessionCookie = cookies.find((c) => c.name === 'sempkm_session');
  if (!sessionCookie) throw new Error('No session cookie on ownerPage');

  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Cookie: `sempkm_session=${sessionCookie.value}`,
  };

  const objects = [
    { title: 'Hierarchy Alpha Note 1', tag: TAG_CHILD_A },
    { title: 'Hierarchy Alpha Note 2', tag: TAG_CHILD_A },
    { title: 'Hierarchy Beta Note', tag: TAG_CHILD_B },
  ];

  for (const obj of objects) {
    try {
      await ownerPage.request.post(`${BASE_URL}/api/commands`, {
        headers,
        data: {
          command: 'object.create',
          params: {
            type: 'Note',
            properties: {
              'dcterms:title': obj.title,
              [TAGS_PREDICATE]: obj.tag,
            },
          },
        },
      });
    } catch {
      // Best-effort: data may already exist from a prior run
    }
  }
}

async function waitForByTagPreset(page: import('@playwright/test').Page) {
  const configDropdown = page.locator(CONFIG_DROPDOWN);
  await expect(configDropdown).toBeVisible({ timeout: 10000 });
  await page.waitForFunction(
    (selector) => {
      const dd = document.querySelector(selector) as HTMLSelectElement | null;
      return !!dd && Array.from(dd.options).some((o) => o.textContent?.trim() === 'By Tag');
    },
    CONFIG_DROPDOWN,
    { timeout: 10000 },
  );
  return configDropdown;
}

test.describe('Tag Hierarchy & Autocomplete', () => {
  test('explorer config By Tag shows /-delimited tag folders and expands child objects', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await ensureHierarchicalTestData(ownerPage);

    // Open explorer config builder via #explorer-config-btn and group by tag
    const configBtn = ownerPage.locator(SEL.explorer.configBtn);
    await expect(configBtn).toBeVisible({ timeout: 10000 });
    await configBtn.click();

    const configPanel = ownerPage.locator(SEL.explorer.configPanel);
    await expect(configPanel).toHaveClass(/open/, { timeout: 5000 });

    const groupSelect = ownerPage.locator(SEL.explorer.configGroup);
    await groupSelect.selectOption('tag');
    await configPanel.locator('[data-action="config-apply"]').click();
    await waitForIdle(ownerPage);

    const treeBody = ownerPage.locator(SEL.explorer.treeBody);
    const tagFolders = treeBody.locator('[data-testid="config-folder"], [data-testid="tag-folder"]');
    await expect(tagFolders.first()).toBeVisible({ timeout: 10000 });

    // Both e2ehier/alpha and e2ehier/beta folders should appear
    const alphaFolder = tagFolders.filter({
      has: ownerPage.locator('.tree-label', { hasText: TAG_CHILD_A }),
    }).first();
    const betaFolder = tagFolders.filter({
      has: ownerPage.locator('.tree-label', { hasText: TAG_CHILD_B }),
    }).first();

    await expect(alphaFolder).toBeVisible({ timeout: 10000 });
    await expect(betaFolder).toBeVisible({ timeout: 10000 });

    // Expand e2ehier/alpha folder to load tagged child objects
    await alphaFolder.click();
    await waitForIdle(ownerPage);

    const alphaChildren = alphaFolder.locator('+ .tree-children [data-testid="config-child"]');
    await expect(alphaChildren.first()).toBeVisible({ timeout: 10000 });
    expect(await alphaChildren.count()).toBeGreaterThanOrEqual(2);
    await expect(alphaFolder.locator('+ .tree-children')).toContainText('Hierarchy Alpha Note 1');
  });

  test('tag folders show count badges with correct totals', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    // Switch to By Tag preset via explorer config dropdown
    const configDropdown = await waitForByTagPreset(ownerPage);
    await configDropdown.selectOption({ label: 'By Tag' });
    await waitForIdle(ownerPage);

    const treeBody = ownerPage.locator(SEL.explorer.treeBody);
    const tagFolders = treeBody.locator('[data-testid="config-folder"], [data-testid="tag-folder"]');
    await expect(tagFolders.first()).toBeVisible({ timeout: 10000 });

    const alphaFolder = tagFolders.filter({
      has: ownerPage.locator('.tree-label', { hasText: TAG_CHILD_A }),
    }).first();
    const betaFolder = tagFolders.filter({
      has: ownerPage.locator('.tree-label', { hasText: TAG_CHILD_B }),
    }).first();

    await expect(alphaFolder).toBeVisible({ timeout: 10000 });
    await expect(betaFolder).toBeVisible({ timeout: 10000 });

    // Verify count badges: >= 2 for e2ehier/alpha, >= 1 for e2ehier/beta
    const alphaBadge = alphaFolder.locator('.tree-badge, .tree-count-badge');
    await expect(alphaBadge).toBeVisible();
    expect(parseInt(await alphaBadge.innerText(), 10)).toBeGreaterThanOrEqual(2);

    const betaBadge = betaFolder.locator('.tree-badge, .tree-count-badge');
    await expect(betaBadge).toBeVisible();
    expect(parseInt(await betaBadge.innerText(), 10)).toBeGreaterThanOrEqual(1);

    // Expand e2ehier/beta and verify its tagged note loads
    await betaFolder.click();
    await waitForIdle(ownerPage);

    const betaChildren = betaFolder.locator('+ .tree-children [data-testid="config-child"]');
    await expect(betaChildren.first()).toBeVisible({ timeout: 10000 });
    expect(await betaChildren.count()).toBeGreaterThanOrEqual(1);
    await expect(betaFolder.locator('+ .tree-children')).toContainText('Hierarchy Beta Note');
  });

  test('tag autocomplete shows suggestions when typing in edit form', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    const treeBody = ownerPage.locator(SEL.explorer.treeBody);

    // Reset explorer config to default by-type tree if a prior test persisted By Tag
    const configDropdown = await waitForByTagPreset(ownerPage);
    if ((await configDropdown.inputValue()) !== '') {
      await configDropdown.selectOption('');
      await waitForIdle(ownerPage);
    }

    // By-type is default — expand a type section to find an object
    const sections = treeBody.locator(SEL.nav.section);
    await expect(sections.first()).toBeVisible({ timeout: 10000 });

    // Click through type sections to find one with objects
    const sectionCount = await sections.count();
    let objectOpened = false;

    for (let i = 0; i < Math.min(sectionCount, 8) && !objectOpened; i++) {
      const section = sections.nth(i);
      await section.click();
      await ownerPage.waitForTimeout(1500);
      await waitForIdle(ownerPage);

      const leaves = section.locator('+ .tree-children .tree-leaf[data-iri]');
      const leafCount = await leaves.count();
      if (leafCount === 0) continue;

      // Click the first object to open it in a tab
      await leaves.first().click();
      await ownerPage.waitForTimeout(2000);
      await waitForIdle(ownerPage);
      objectOpened = true;
    }

    expect(objectOpened).toBe(true);

    // Open Edit Properties sheet — click the "Edit Properties" button
    const editPropsBtn = ownerPage.locator('[data-testid="edit-properties-btn"]').first();
    await expect(editPropsBtn).toBeVisible({ timeout: 5000 });
    await editPropsBtn.click();
    const sheet = ownerPage.locator('[data-testid="properties-sheet"].is-open').first();
    await expect(sheet).toBeVisible({ timeout: 10000 });
    await waitForIdle(ownerPage);

    // Find the tag autocomplete input inside the Properties Sheet
    const tagInput = sheet.locator(SEL.tagHierarchy.autocompleteInput).first();
    await expect(tagInput).toBeVisible({ timeout: 10000 });

    // Clear any existing value first, then type slowly to trigger the
    // debounced htmx fetch (delay:200ms).
    // Use a search term that matches existing tags (e.g. "arch" -> "architecture").
    await tagInput.click();
    await tagInput.fill('');
    await ownerPage.waitForTimeout(300);

    // Now type slowly character-by-character
    await tagInput.pressSequentially('arch', { delay: 150 });

    // Wait for the filtered suggestions to appear — the htmx fetch has a
    // 200ms debounce plus network time, so allow generous timeout.
    const matchingSuggestion = ownerPage.locator(
      `${SEL.tagHierarchy.suggestionItem}:has-text("arch")`,
    );
    await expect(matchingSuggestion.first()).toBeVisible({ timeout: 8000 });

    // Assert at least one suggestion containing "arch" is visible
    const suggestionCount = await matchingSuggestion.count();
    expect(suggestionCount).toBeGreaterThanOrEqual(1);

    // The suggestion should contain the typed text (case-insensitive match)
    const firstText = await matchingSuggestion.first().innerText();
    expect(firstText.toLowerCase()).toContain('arch');
  });
});
