/**
 * Workspace Shell Density & Accessibility Polish E2E Tests (GH #80)
 *
 * Verifies:
 * 1. Compact 48px icon rail default on /browser/ + Alt+Shift+\ toggle (without breaking Alt+\ Split Right)
 * 2. Admin & Developer sidebar groups hidden by default and toggled via User Menu / Settings
 * 3. Consolidated Import submenu inside Workspace nav
 * 4. Explorer header actions keep '+' visible at rest while revealing secondary buttons on hover/focus-within
 * 5. Details pane shows single consolidated empty state (with Inbox collapsed by default)
 * 6. Global :focus-visible rings and prefers-reduced-motion crossfade on .object-face*
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

test.describe('Workspace Shell Density & Accessibility Polish', () => {
  test.beforeEach(async ({ ownerRequest }) => {
    const res1 = await ownerRequest.delete(`${BASE_URL}/browser/settings/core.showAdminInSidebar`);
    const res2 = await ownerRequest.delete(`${BASE_URL}/browser/settings/core.developerMode`);
    expect(res1.ok()).toBeTruthy();
    expect(res2.ok()).toBeTruthy();
  });

  test.afterEach(async ({ ownerRequest }) => {
    await ownerRequest.delete(`${BASE_URL}/browser/settings/core.showAdminInSidebar`);
    await ownerRequest.delete(`${BASE_URL}/browser/settings/core.developerMode`);
  });

  test('48px icon rail default, Alt+Shift+\\ toggle, Admin/Debug visibility toggles, and Import submenu', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    // Clear explicit preferences to assert true default state
    await ownerPage.evaluate(() => {
      localStorage.removeItem('sempkm_sidebar_collapsed');
      localStorage.removeItem('sempkm_dev_mode');
      localStorage.removeItem('sempkm_show_admin');
    });
    await ownerPage.reload();
    await waitForWorkspace(ownerPage);

    // 1. Compact 48px icon rail default
    const layout = ownerPage.locator('.workspace-layout');
    await expect(layout).toHaveClass(/sidebar-collapsed/);
    await expect.poll(async () => {
      const box = await ownerPage.locator('#app-sidebar').boundingBox();
      return box ? Math.round(box.width) : 0;
    }).toBe(48);

    // 2. Admin and Developer groups hidden by default
    const adminGroup = ownerPage.locator('.sidebar-group[data-group="admin"]');
    const debugGroup = ownerPage.locator('.sidebar-group[data-group="debug"]');
    await expect(adminGroup).toBeHidden();
    await expect(debugGroup).toBeHidden();

    // No "coming soon" disabled link anywhere in sidebar
    const sidebarText = await ownerPage.locator('#app-sidebar').innerText();
    expect(sidebarText.toLowerCase()).not.toContain('coming soon');

    // 3. Alt+Shift+\ toggles sidebar expanded -> collapsed (and Alt+\ still splits right)
    await ownerPage.keyboard.press('Alt+Shift+Backslash');
    await expect(layout).not.toHaveClass(/sidebar-collapsed/);

    // Consolidated Import submenu expands cleanly to reveal all 3 importers
    const importToggle = ownerPage.locator('.sidebar-submenu-toggle');
    const importSubmenu = ownerPage.locator('#sidebar-import-submenu');
    await expect(importSubmenu).toBeHidden();
    await importToggle.click();
    await expect(importSubmenu).toBeVisible();
    await expect(importSubmenu.locator('a[href="/browser/import"]')).toBeVisible();
    await expect(importSubmenu.locator('a[href="/browser/notion/import"]')).toBeVisible();
    await expect(importSubmenu.locator('a[href="/browser/rdf-import"]')).toBeVisible();

    // Alt+Shift+\ collapses back to 48px rail
    await ownerPage.keyboard.press('Alt+Shift+Backslash');
    await expect(layout).toHaveClass(/sidebar-collapsed/);

    // Verify Alt+\ still splits right (does not collide)
    const groupsBefore = await ownerPage.evaluate(() => (window as any).SemPKM._dockview?.groups.length || 1);
    await ownerPage.keyboard.press('Alt+Backslash');
    await waitForIdle(ownerPage);
    const groupsAfter = await ownerPage.evaluate(() => (window as any).SemPKM._dockview?.groups.length || 1);
    expect(groupsAfter).toBeGreaterThanOrEqual(Math.max(2, groupsBefore));

    // 4. Toggle Admin & Developer groups via User Menu popover
    await ownerPage.locator('.user-area-btn').click();
    const popover = ownerPage.locator('#user-popover');
    await expect(popover).toBeVisible();
    await expect(popover.locator('a[href="/admin/"]')).toBeVisible();

    const waitAdminOn = ownerPage.waitForResponse(
      (r) => r.url().includes('/browser/settings/core.showAdminInSidebar') && r.request().method() === 'PUT'
    );
    await ownerPage.locator('#toggle-admin-nav-btn').click();
    expect((await waitAdminOn).status()).toBe(200);
    await expect(adminGroup).toBeVisible();

    const waitDevOn = ownerPage.waitForResponse(
      (r) => r.url().includes('/browser/settings/core.developerMode') && r.request().method() === 'PUT'
    );
    await ownerPage.locator('#toggle-dev-mode-btn').click();
    expect((await waitDevOn).status()).toBe(200);
    await expect(debugGroup).toBeVisible();

    // Toggle back off and await PUT responses so owner settings return to clean default
    const waitAdminOff = ownerPage.waitForResponse(
      (r) => r.url().includes('/browser/settings/core.showAdminInSidebar') && r.request().method() === 'PUT'
    );
    await ownerPage.locator('#toggle-admin-nav-btn').click();
    expect((await waitAdminOff).status()).toBe(200);
    await expect(adminGroup).toBeHidden();

    const waitDevOff = ownerPage.waitForResponse(
      (r) => r.url().includes('/browser/settings/core.developerMode') && r.request().method() === 'PUT'
    );
    await ownerPage.locator('#toggle-dev-mode-btn').click();
    expect((await waitDevOff).status()).toBe(200);
    await expect(debugGroup).toBeHidden();
  });

  test('explorer header actions keep + visible, details idle state is single, and focus-visible/reduced-motion work', async ({ ownerPage }) => {
    await ownerPage.emulateMedia({ reducedMotion: 'reduce' });
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    // 1. Explorer header actions: '+' primary button visible at rest, secondary buttons opacity 0 at rest
    const objectsPrimaryBtn = ownerPage.locator('#section-objects .explorer-action-btn--primary');
    const objectsConfigBtn = ownerPage.locator('#explorer-config-btn');
    await expect(objectsPrimaryBtn).toBeVisible();
    const restOpacity = await objectsConfigBtn.evaluate((el) => getComputedStyle(el).opacity);
    expect(Number(restOpacity)).toBe(0);

    // Hovering OBJECTS header reveals secondary buttons
    await ownerPage.locator('#section-objects .explorer-section-header').hover();
    await expect.poll(async () => {
      return Number(await objectsConfigBtn.evaluate((el) => getComputedStyle(el).opacity));
    }).toBe(1);

    // 2. Details pane has single consolidated empty state and Inbox is collapsed by default
    await expect(ownerPage.locator('#right-pane-empty')).toBeVisible();
    const inboxOpen = await ownerPage.locator('details[data-panel-name="inbox"]').getAttribute('open');
    expect(inboxOpen).toBeNull();

    // 3. :focus-visible produces a visible outline on keyboard-tabbed controls
    await ownerPage.locator('#app-sidebar .sidebar-toggle').focus();
    await ownerPage.keyboard.press('Tab');
    const focusStyles = await ownerPage.evaluate(() => {
      const el = document.activeElement as HTMLElement | null;
      if (!el || el === document.body) return null;
      const cs = getComputedStyle(el);
      return {
        matchesFocusVisible: el.matches(':focus-visible'),
        outlineStyle: cs.outlineStyle,
        outlineWidth: cs.outlineWidth,
      };
    });
    expect(focusStyles).not.toBeNull();
    expect(focusStyles!.matchesFocusVisible).toBe(true);
    expect(focusStyles!.outlineStyle).not.toBe('none');
    expect(parseFloat(focusStyles!.outlineWidth)).toBeGreaterThan(0);

    // 4. prefers-reduced-motion: reduce disables slide transitions on .properties-sheet and uses no 3D flip card
    await ownerPage.evaluate(({ iri, title }) => {
      (window as any).SemPKM.openTab(iri, title);
    }, { iri: SEED.notes.architecture.iri, title: SEED.notes.architecture.title });

    await expect(ownerPage.locator('.object-surface')).toBeVisible({ timeout: 15000 });
    const motionRule = await ownerPage.evaluate(() => {
      const surface = document.querySelector('.object-surface') as HTMLElement | null;
      const sheet = document.querySelector('.properties-sheet') as HTMLElement | null;
      const flipCount = document.querySelectorAll('.object-tab .object-flip-inner, .object-tab .object-face').length;
      return {
        flipCount,
        surfaceTransform: surface ? getComputedStyle(surface).transform : '',
        sheetTransitionDuration: sheet ? getComputedStyle(sheet).transitionDuration : '0s',
      };
    });
    expect(motionRule.flipCount).toBe(0);
    expect(motionRule.surfaceTransform).toBe('none');
    expect(parseFloat(motionRule.sheetTransitionDuration)).toBeLessThanOrEqual(0.02);

    // 5. Split-pane active object tab resolves real params.iri (not synthetic -split-<ts> id) for lint
    const lintRespPromise = ownerPage.waitForResponse(
      (r) => r.url().includes('/browser/lint/') && r.request().method() === 'GET'
    );
    await ownerPage.keyboard.press('Alt+Backslash');
    const lintResp = await lintRespPromise;
    expect(lintResp.url()).not.toContain('-split-');
    expect(decodeURIComponent(lintResp.url())).toContain(SEED.notes.architecture.iri);

    const splitLintResolution = await ownerPage.evaluate(() => {
      const dv = (window as any).SemPKM._dockview;
      return {
        activePanelId: dv && dv.activePanel ? dv.activePanel.id : null,
        resolvedLintIri: (window as any).SemPKM._resolveActiveLintTargetIri
          ? (window as any).SemPKM._resolveActiveLintTargetIri()
          : null,
      };
    });
    expect(splitLintResolution.activePanelId).toContain('-split-');
    expect(splitLintResolution.resolvedLintIri).toBe(SEED.notes.architecture.iri);
  });

  test('sidebar user menu shows platform version and links cleanly to System Health view', async ({ ownerPage, ownerRequest }) => {
    const healthResp = await ownerRequest.get(`${BASE_URL}/api/health`);
    expect(healthResp.ok()).toBeTruthy();
    const healthJson = await healthResp.json();
    expect(healthJson.version).toMatch(/^\d+\.\d+\.\d+/);
    expect(healthJson.channel).toBe('dev');
    expect(healthJson.display_version).toMatch(/^\d+\.\d+\.\d+-dev\.\d+\+[0-9a-f]{7,}/);
    const displayTag = `v${healthJson.display_version || healthJson.version}`;
    const compactTag = `v${healthJson.compact_version || healthJson.version}`;

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    // 1. Expand sidebar so the compact version pill in #sidebar-user-area is visible
    const layout = ownerPage.locator('.workspace-layout');
    if (await layout.evaluate((el) => el.classList.contains('sidebar-collapsed'))) {
      await ownerPage.keyboard.press('Alt+Shift+Backslash');
      await expect(layout).not.toHaveClass(/sidebar-collapsed/);
    }
    const sidebarVersion = ownerPage.getByTestId('sidebar-version');
    await expect(sidebarVersion).toBeVisible();
    await expect(sidebarVersion).toHaveText(compactTag);

    // 2. Collapse sidebar and verify compact pill hides cleanly while User Menu popover still shows full footer
    await ownerPage.keyboard.press('Alt+Shift+Backslash');
    await expect(layout).toHaveClass(/sidebar-collapsed/);
    await expect(sidebarVersion).toBeHidden();

    await ownerPage.locator('.user-area-btn').click();
    const popover = ownerPage.locator('#user-popover');
    await expect(popover).toBeVisible();

    const popoverVersion = popover.getByTestId('user-menu-version');
    await expect(popoverVersion).toBeVisible();
    await expect(popoverVersion).toContainText(`SemPKM ${displayTag}`);

    // 3. Clicking the footer navigates via htmx to /health/ and displays matching version in header, config table, and /api/health card
    await popoverVersion.click();
    await expect(ownerPage).toHaveURL(/\/health\/?$/);
    await expect(ownerPage.getByTestId('health-app-version')).toBeVisible({ timeout: 10000 });
    await expect(ownerPage.getByTestId('health-app-version')).toContainText(`SemPKM ${displayTag}`);
    await expect(ownerPage.getByTestId('health-config-version')).toHaveText(displayTag);

    const apiVersion = ownerPage.locator('#health-data').getByTestId('health-api-version');
    await expect(apiVersion).toBeVisible({ timeout: 10000 });
    await expect(apiVersion).toContainText(displayTag);
  });
});
