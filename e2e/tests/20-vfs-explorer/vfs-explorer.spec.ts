/**
 * VFS Explorer Mode E2E Tests
 *
 * Tests that VFS mounts appear in the VFS Browser custom mounts section
 * (opened inside the workspace via `?tab=special:vfs`), type folders expand,
 * object click-through opens workspace tabs, and the Objects explorer config
 * panel (`#explorer-config-btn` / `.explorer-config-dropdown`) switches modes
 * and restores the default by-type tree.
 *
 * Setup: creates a by-type VFS mount via the API. Teardown: deletes it.
 * Limited to ≤5 tests to stay within auth magic-link rate limit.
 *
 * Mount creation/deletion uses the ownerRequest fixture passed to the
 * first/last test instead of beforeAll/afterAll to avoid extra magic-link
 * consumption. A shared module-level mountId coordinates between tests.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEL } from '../../helpers/selectors';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

let mountId: string;
const MOUNT_NAME = 'E2E Type Mount';
// Random suffix to avoid path collisions across test runs
const MOUNT_PATH = `e2e-mount-${Math.random().toString(36).slice(2, 8)}`;
const CONFIG_DROPDOWN = '#section-objects .explorer-config-dropdown';

/**
 * Ensure the test mount exists. Creates it if not already created.
 * Safe to call from any test — idempotent via module-level mountId guard.
 */
async function ensureMount(ownerRequest: import('@playwright/test').APIRequestContext) {
  if (mountId) return; // Already created

  // Clean up any stale E2E mounts from prior aborted runs
  const listResp = await ownerRequest.get(`${BASE_URL}/api/vfs/mounts`);
  if (listResp.ok()) {
    const mounts = await listResp.json();
    for (const m of mounts) {
      if (m.name === MOUNT_NAME) {
        await ownerRequest.delete(`${BASE_URL}/api/vfs/mounts/${m.id}`);
      }
    }
  }

  const resp = await ownerRequest.post(`${BASE_URL}/api/vfs/mounts`, {
    data: {
      name: MOUNT_NAME,
      path: MOUNT_PATH,
      strategy: 'by-type',
      sparql_scope: 'all',
      visibility: 'shared',
    },
  });
  expect(resp.status()).toBe(201);
  const body = await resp.json();
  mountId = body.id;
  expect(mountId).toBeTruthy();
}

/**
 * Open the workspace with the VFS Browser dockview tab (`?tab=special:vfs`)
 * and wait for the custom mount row to render in `#vfs-tree-body`.
 */
async function openVfsMountInWorkspace(ownerPage: import('@playwright/test').Page) {
  await ownerPage.goto(`${BASE_URL}/browser/?tab=special:vfs`);
  await waitForWorkspace(ownerPage);

  const vfsContainer = ownerPage.locator('[data-testid="vfs-browser"]');
  await expect(vfsContainer).toBeVisible({ timeout: 15000 });

  const vfsTreeBody = vfsContainer.locator('#vfs-tree-body');
  await expect(vfsTreeBody.locator('.vfs-tree-node').first()).toBeVisible({ timeout: 15000 });

  const mountRow = vfsTreeBody.locator('.vfs-tree-row', { hasText: MOUNT_NAME }).first();
  await expect(mountRow).toBeVisible({ timeout: 10000 });

  const mountNode = mountRow.locator('..');
  return { vfsContainer, vfsTreeBody, mountRow, mountNode };
}

test.describe('VFS Explorer Modes', () => {
  test('mount appears in VFS browser custom mounts after page load', async ({ ownerPage, ownerRequest }) => {
    await ensureMount(ownerRequest);

    const { vfsTreeBody, mountRow } = await openVfsMountInWorkspace(ownerPage);

    // Custom mounts separator should be visible
    await expect(
      vfsTreeBody.locator('.vfs-tree-separator-label', { hasText: 'CUSTOM MOUNTS' }),
    ).toBeVisible();

    // Verify mount row shows expected name and strategy badge
    await expect(mountRow.locator('.vfs-tree-label')).toHaveText(MOUNT_NAME);
    await expect(mountRow.locator('.vfs-tree-badge')).toContainText('by-type');
  });

  test('expanding mount loads tree with folder nodes', async ({ ownerPage, ownerRequest }) => {
    await ensureMount(ownerRequest);

    const { mountRow, mountNode } = await openVfsMountInWorkspace(ownerPage);

    // Expand the custom mount node (triggers /browser/explorer/tree?mode=mount:<id>)
    await mountRow.click();

    const folders = mountNode.locator('> .vfs-tree-children > .vfs-tree-node');
    await expect(folders.first()).toBeVisible({ timeout: 10000 });
    await waitForIdle(ownerPage);

    const folderCount = await folders.count();
    expect(folderCount).toBeGreaterThanOrEqual(1);
    await expect(folders.first().locator('> .vfs-tree-row > .vfs-tree-label')).toBeVisible();
  });

  test('expanding a folder shows object leaves', async ({ ownerPage, ownerRequest }) => {
    await ensureMount(ownerRequest);

    const { mountRow, mountNode } = await openVfsMountInWorkspace(ownerPage);

    await mountRow.click();
    const folders = mountNode.locator('> .vfs-tree-children > .vfs-tree-node');
    await expect(folders.first()).toBeVisible({ timeout: 10000 });
    await waitForIdle(ownerPage);

    // Click the first type folder to lazy-load its object leaves
    const firstFolder = folders.first();
    await firstFolder.locator('> .vfs-tree-row').click();

    const objects = firstFolder.locator('> .vfs-tree-children > .vfs-tree-node');
    await expect(objects.first()).toBeVisible({ timeout: 10000 });
    await waitForIdle(ownerPage);

    const objectCount = await objects.count();
    expect(objectCount).toBeGreaterThanOrEqual(1);
    const firstObj = objects.first();
    await expect(firstObj.locator('.vfs-tree-icon--file')).toBeVisible();
    await expect(firstObj.locator('.vfs-tree-label')).toBeVisible();
  });

  test('clicking an object leaf opens object tab (EXP-05)', async ({ ownerPage, ownerRequest }) => {
    await ensureMount(ownerRequest);

    const { mountRow, mountNode } = await openVfsMountInWorkspace(ownerPage);

    await mountRow.click();
    const folders = mountNode.locator('> .vfs-tree-children > .vfs-tree-node');
    await expect(folders.first()).toBeVisible({ timeout: 10000 });
    await waitForIdle(ownerPage);

    // Expand first folder with objects (prefer Note if present, else first folder)
    const noteFolder = mountNode
      .locator('> .vfs-tree-children > .vfs-tree-node', { hasText: 'Note' })
      .first();
    const targetFolder = (await noteFolder.count()) > 0 ? noteFolder : folders.first();
    await targetFolder.locator('> .vfs-tree-row').click();

    const objects = targetFolder.locator('> .vfs-tree-children > .vfs-tree-node');
    await expect(objects.first()).toBeVisible({ timeout: 10000 });
    await waitForIdle(ownerPage);

    const firstObjRow = objects.first().locator('> .vfs-tree-row');
    const objectLabel = (await firstObjRow.locator('.vfs-tree-label').innerText()).trim();

    // Click the object leaf — opens a workspace tab via SemPKM.openTab
    await firstObjRow.click();
    await waitForIdle(ownerPage);

    const tabs = ownerPage.locator('.dv-tab');
    expect(await tabs.count()).toBeGreaterThanOrEqual(2);

    const matchingTab = ownerPage.locator('.dv-tab', { hasText: objectLabel });
    await expect(matchingTab.first()).toBeVisible({ timeout: 10000 });
  });

  test('explorer config button and preset reset restore normal by-type tree', async ({ ownerPage, ownerRequest }) => {
    await ensureMount(ownerRequest);

    await openVfsMountInWorkspace(ownerPage);

    // Verify explorer config button opens the config builder panel
    const configBtn = ownerPage.locator(SEL.explorer.configBtn);
    await expect(configBtn).toBeVisible({ timeout: 10000 });
    await configBtn.click();
    const configPanel = ownerPage.locator(SEL.explorer.configPanel);
    await expect(configPanel).toHaveClass(/open/, { timeout: 5000 });

    // Switch OBJECTS explorer to By Tag preset via config dropdown
    const dropdown = ownerPage.locator(CONFIG_DROPDOWN);
    await ownerPage.waitForFunction(
      (selector) => {
        const dd = document.querySelector(selector) as HTMLSelectElement | null;
        return !!dd && Array.from(dd.options).some((o) => o.textContent?.trim() === 'By Tag');
      },
      CONFIG_DROPDOWN,
      { timeout: 10000 },
    );
    await dropdown.selectOption({ label: 'By Tag' });
    await waitForIdle(ownerPage);

    const treeBody = ownerPage.locator(SEL.explorer.treeBody);
    const navSections = treeBody.locator(SEL.nav.section);
    await expect(navSections).toHaveCount(0);

    // Reset back to default by-type tree
    await dropdown.selectOption('');
    await waitForIdle(ownerPage);

    await expect(navSections.first()).toBeVisible({ timeout: 10000 });
    expect(await navSections.count()).toBeGreaterThanOrEqual(1);

    // Cleanup: delete the test mount after the last test
    if (mountId) {
      const resp = await ownerRequest.delete(`${BASE_URL}/api/vfs/mounts/${mountId}`);
      expect([204, 404]).toContain(resp.status());
    }
  });
});
