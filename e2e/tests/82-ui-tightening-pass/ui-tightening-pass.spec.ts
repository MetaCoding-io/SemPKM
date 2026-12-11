import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED, TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

test.describe('GH #137: Workspace UI Tightening Pass', () => {
  test('unconfigured workspace hides inbox/collab panels, enforces offline fonts, and unifies brand mark', async ({
    ownerPage,
    page,
  }) => {
    const externalFontRequests: string[] = [];
    const federationPollRequests: string[] = [];
    const cspViolations: string[] = [];

    await page.addInitScript(() => {
      (window as any).__cspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        (window as any).__cspViolations.push(`${e.violatedDirective}:${e.blockedURI}`);
      });
    });

    await page.goto(`${BASE_URL}/login.html`);
    await expect(page.locator('.auth-brand img[src="/favicon.svg"]')).toBeVisible();
    await expect(page.locator('.auth-brand svg circle')).toHaveCount(0);

    await ownerPage.addInitScript(() => {
      (window as any).__cspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        (window as any).__cspViolations.push(`${e.violatedDirective}:${e.blockedURI}`);
      });
    });

    ownerPage.on('request', (req) => {
      const url = req.url();
      if (url.includes('fonts.googleapis.com') || url.includes('fonts.gstatic.com') || url.includes('use.typekit.net')) {
        externalFontRequests.push(url);
      }
      if (url.includes('/api/federation/inbox-partial')) {
        federationPollRequests.push(url);
      }
    });

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    // C.4: Sidebar brand uses canonical favicon.svg
    await expect(ownerPage.locator('#app-sidebar .sidebar-brand img[src="/favicon.svg"]')).toHaveCount(1);

    // B.3: Inbox & Collaboration panels are omitted on unconfigured workspace
    await expect(ownerPage.locator('[data-panel-name="inbox"]')).toHaveCount(0);
    await expect(ownerPage.locator('[data-panel-name="collaboration"]')).toHaveCount(0);
    expect(federationPollRequests).toEqual([]);

    // E.4: Offline-safe font tokens defined on :root & zero external font requests
    const fontTokens = await ownerPage.evaluate(() => {
      const cs = getComputedStyle(document.documentElement);
      return {
        sans: cs.getPropertyValue('--font-sans').trim(),
        display: cs.getPropertyValue('--font-display').trim(),
        serif: cs.getPropertyValue('--font-serif').trim(),
        mono: cs.getPropertyValue('--font-mono').trim(),
      };
    });
    expect(fontTokens.sans).toBeTruthy();
    expect(fontTokens.display).toBeTruthy();
    expect(fontTokens.serif).toBeTruthy();
    expect(fontTokens.mono).toBeTruthy();
    expect(externalFontRequests).toEqual([]);

    // B.5: Populated types show count badges; zero-count types fold into "More types (N)"
    const noteNode = ownerPage.locator(`.tree-node[data-type-iri="${TYPES.Note}"]`);
    await expect(noteNode).toBeVisible();
    const noteBadgeText = await noteNode.locator('[data-testid="type-count-badge"]').innerText();
    expect(Number(noteBadgeText.trim())).toBeGreaterThan(0);

    const moreTypes = ownerPage.locator('[data-testid="more-types-disclosure"]');
    if ((await moreTypes.count()) > 0) {
      await expect(moreTypes).not.toHaveAttribute('open', '');
      await expect(moreTypes.locator('.explorer-more-types-summary')).toContainText(/More types \(\d+\)/);
      await moreTypes.locator('.explorer-more-types-summary').click();
      await expect(moreTypes).toHaveAttribute('open', '');
    }

    // B.1: Collapsed 48px rail hover-expands as floating overlay without shifting workspace content
    await ownerPage.mouse.move(600, 300);
    const layout = ownerPage.locator('.workspace-layout');
    await expect(layout).toHaveClass(/sidebar-collapsed/);
    await expect(async () => {
      const initialSidebarBox = await ownerPage.locator('#app-sidebar').boundingBox();
      expect(initialSidebarBox?.width).toBeLessThanOrEqual(52);
    }).toPass({ timeout: 2000 });

    await ownerPage.locator('#app-sidebar').hover();
    await expect(ownerPage.locator('#app-sidebar')).toHaveClass(/is-hover-expanded/, { timeout: 2000 });
    await expect(async () => {
      const expandedBox = await ownerPage.locator('#app-sidebar').boundingBox();
      expect(expandedBox?.width).toBeGreaterThanOrEqual(200);
    }).toPass({ timeout: 2000 });

    // Clicking sidebar toggle pins sidebar open cleanly
    await ownerPage.locator('#app-sidebar .sidebar-toggle').click();
    await expect(layout).not.toHaveClass(/sidebar-collapsed/);
    await ownerPage.locator('#app-sidebar .sidebar-toggle').click();
    await expect(layout).toHaveClass(/sidebar-collapsed/);

    // A.1: Create form heading uses humanized target class label without "Shape" suffix
    await ownerPage.evaluate((typeIri) => {
      if ((window as any).SemPKM?.showCreateFormForType) {
        (window as any).SemPKM.showCreateFormForType(typeIri, 'Note');
      }
    }, TYPES.Note);
    await expect(ownerPage.locator('[data-testid="object-form"] .form-title')).toContainText('Create Note', {
      timeout: 10000,
    });
    await expect(ownerPage.locator('[data-testid="object-form"] .form-title')).not.toContainText('Shape');

    // A.2 & D.5: Relation Copy IRI button + popover dismissal on tab switch
    await ownerPage.evaluate((iri) => {
      (window as any).SemPKM?.openTab(iri, 'Architecture Decision: Event Sourcing');
    }, SEED.notes.architecture.iri);
    await expect(ownerPage.locator(`.object-tab[data-object-iri="${SEED.notes.architecture.iri}"]`)).toBeVisible({
      timeout: 10000,
    });
    await waitForIdle(ownerPage);

    const copyBtn = ownerPage.locator('[data-testid="relation-copy-iri-btn"]').first();
    if ((await copyBtn.count()) > 0) {
      await ownerPage.evaluate(() => {
        const btn = document.querySelector('[data-testid="relation-copy-iri-btn"]') as HTMLElement | null;
        if (btn) btn.click();
      });
      await expect(copyBtn).toHaveClass(/is-copied/);
    }

    // D.5: Verify #ref-pill-popover is dismissed on sempkm:tab-activated
    await ownerPage.evaluate(() => {
      let pop = document.getElementById('ref-pill-popover');
      if (!pop) {
        pop = document.createElement('div');
        pop.id = 'ref-pill-popover';
        document.body.appendChild(pop);
      }
      pop.style.display = 'block';
      document.dispatchEvent(new CustomEvent('sempkm:tab-activated', { detail: { isObjectTab: true } }));
    });
    const popDisplay = await ownerPage.evaluate(() => {
      const pop = document.getElementById('ref-pill-popover');
      return pop ? pop.style.display : 'none';
    });
    expect(popDisplay).toBe('none');

    // A.4: Event Log renders human verb badges (no raw dot-notation operation strings)
    await ownerPage.keyboard.press('Alt+j');
    await waitForIdle(ownerPage);
    const eventBadges = ownerPage.locator('.event-op-badge');
    await expect(eventBadges.first()).toBeVisible({ timeout: 10000 });
    const firstBadgeText = (await eventBadges.first().innerText()).trim();
    expect(firstBadgeText).toMatch(/^(Created|Updated|Edited body|Linked|Unlinked|Updated link|Deleted|Reverted|Installed model|Removed model|Refreshed model|Upgraded model|Seeded data)/);
    expect(firstBadgeText).not.toMatch(/^[a-z]+\.[a-z]+/);
    const rawTitle = await eventBadges.first().getAttribute('title');
    expect(rawTitle).toBeTruthy();

    const ownerViolations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
    expect([...cspViolations, ...ownerViolations]).toEqual([]);
  });

  test('admin models page replaces legacy btn-warning and btn-info classes', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/admin/models`);
    await expect(ownerPage.locator('.admin-content, #model-table')).toBeVisible({ timeout: 10000 });
    await expect(ownerPage.locator('.btn-warning')).toHaveCount(0);
    await expect(ownerPage.locator('.btn-info')).toHaveCount(0);
  });
});
