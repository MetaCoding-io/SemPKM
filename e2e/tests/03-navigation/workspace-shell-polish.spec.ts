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

    // 4. prefers-reduced-motion: reduce applies crossfade without 3D transform on .object-face*
    await ownerPage.evaluate(({ iri, title }) => {
      (window as any).SemPKM.openTab(iri, title);
    }, { iri: SEED.notes.architecture.iri, title: SEED.notes.architecture.title });

    await expect(ownerPage.locator('.object-flip-inner')).toBeVisible({ timeout: 15000 });
    const motionRule = await ownerPage.evaluate(() => {
      const inner = document.querySelector('.object-flip-inner') as HTMLElement | null;
      const face = document.querySelector('.object-face') as HTMLElement | null;
      return {
        innerTransform: inner ? getComputedStyle(inner).transform : '',
        faceTransitionDuration: face ? getComputedStyle(face).transitionDuration : '',
      };
    });
    expect(motionRule.innerTransform).toBe('none');
    // Under prefers-reduced-motion: reduce, transition duration is reduced to <= 0.01s
    expect(parseFloat(motionRule.faceTransitionDuration)).toBeLessThanOrEqual(0.02);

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
});
