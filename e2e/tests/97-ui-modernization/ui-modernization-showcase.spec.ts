/**
 * UI/UX Modernization Showcase E2E Tests
 *
 * Verifies:
 * 1. Self-hosted variable WOFF2 fonts (Inter, JetBrains Mono, Newsreader) load under strict CSP
 * 2. Live 3-aesthetic switcher (studio, ide, editorial) × Light/Dark works in 1 click and persists across reload
 * 3. Explorer pane header renders without truncation and Explorer config save controls stay tucked until opened
 * 4. Generic Table/Cards views humanize IRIs & dates without clipping descenders, and Object Read mode hides Save while keeping title readable
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

test.describe('UI/UX Modernization Showcase', () => {
  test.beforeEach(async ({ ownerRequest }) => {
    await ownerRequest.delete(`${BASE_URL}/browser/settings/core.aesthetic`).catch(() => {});
  });

  test.afterEach(async ({ ownerRequest, ownerPage }) => {
    await ownerRequest.delete(`${BASE_URL}/browser/settings/core.aesthetic`).catch(() => {});
    await ownerPage.evaluate(() => {
      try {
        localStorage.removeItem('sempkm_aesthetic');
        localStorage.removeItem('sempkm_theme');
      } catch (_e) {}
    }).catch(() => {});
  });

  test('self-hosted variable WOFF2 fonts load with zero CSP violations', async ({ ownerPage, ownerRequest }) => {
    const cspViolations: string[] = [];
    const pageErrors: string[] = [];

    await ownerPage.addInitScript(() => {
      (window as any).__uiModCspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        (window as any).__uiModCspViolations.push(`${e.violatedDirective}: ${e.blockedURI}`);
      });
    });
    ownerPage.on('pageerror', (err) => pageErrors.push(err.message));

    for (const fontPath of [
      '/fonts/inter-latin-wght-normal.woff2',
      '/fonts/jetbrains-mono-latin-wght-normal.woff2',
      '/fonts/newsreader-latin-opsz-normal.woff2',
    ]) {
      const resp = await ownerRequest.get(`${BASE_URL}${fontPath}`);
      expect(resp.status(), `${fontPath} should return 200`).toBe(200);
      expect(resp.headers()['content-type'] || '').toMatch(/font\/woff2|application\/octet-stream/);
    }

    await ownerPage.goto(`${BASE_URL}/browser/`, { waitUntil: 'domcontentloaded' });
    await waitForWorkspace(ownerPage);

    const fontInfo = await ownerPage.evaluate(async () => {
      await document.fonts.ready;
      const loadedFamilies = Array.from(document.fonts)
        .filter((f) => f.status === 'loaded')
        .map((f) => f.family.replace(/['"]/g, ''));
      return {
        bodyFont: getComputedStyle(document.body).fontFamily,
        loadedFamilies,
        violations: (window as any).__uiModCspViolations || [],
      };
    });

    expect(fontInfo.bodyFont).toContain('Inter Variable');
    expect(fontInfo.loadedFamilies).toContain('Inter Variable');
    cspViolations.push(...fontInfo.violations);
    expect(cspViolations).toEqual([]);
    expect(pageErrors).toEqual([]);
  });

  test('live aesthetic switcher changes feels (studio, ide, editorial) across light/dark and persists', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`, { waitUntil: 'domcontentloaded' });
    await waitForWorkspace(ownerPage);
    await waitForIdle(ownerPage);

    await ownerPage.evaluate(() => {
      localStorage.removeItem('sempkm_aesthetic');
      localStorage.setItem('sempkm_theme', 'light');
      if ((window as any).SemPKM?.setTheme) (window as any).SemPKM.setTheme('light');
      if ((window as any).SemPKM?.setAesthetic) (window as any).SemPKM.setAesthetic('studio');
    });

    // Open Appearance & Feel popover from sidebar palette button
    await ownerPage.locator('#sidebar-style-btn').click();
    const stylePopover = ownerPage.locator('[data-testid="style-switcher-popover"]');
    await expect(stylePopover).toBeVisible();

    // Switch to Editorial Garden -> serif title font
    await ownerPage.locator('[data-testid="aesthetic-card-editorial"]').click();
    await expect(ownerPage.locator('html')).toHaveAttribute('data-aesthetic', 'editorial');
    await expect(ownerPage.locator('[data-testid="aesthetic-card-editorial"]')).toHaveAttribute('aria-pressed', 'true');

    const editorialTitleFont = await ownerPage.evaluate(async () => {
      await document.fonts.ready;
      const el = document.querySelector('.workspace-home-title') || document.body;
      return getComputedStyle(el).fontFamily;
    });
    expect(editorialTitleFont).toContain('Newsreader Variable');

    // Switch to High-Craft IDE + Dark mode -> compact 30px tabs & data-theme="dark"
    await ownerPage.locator('[data-testid="aesthetic-card-ide"]').click();
    await expect(ownerPage.locator('html')).toHaveAttribute('data-aesthetic', 'ide');

    const ideTabHeight = await ownerPage.evaluate(() =>
      getComputedStyle(document.documentElement).getPropertyValue('--tab-height').trim(),
    );
    expect(ideTabHeight).toBe('30px');

    await stylePopover.locator('[data-theme-value="dark"]').click();
    await expect(ownerPage.locator('html')).toHaveAttribute('data-theme', 'dark');
    await expect(ownerPage.locator('html')).toHaveAttribute('data-aesthetic', 'ide');

    // Reload and verify persisted state
    await ownerPage.reload({ waitUntil: 'domcontentloaded' });
    await waitForWorkspace(ownerPage);
    await expect(ownerPage.locator('html')).toHaveAttribute('data-aesthetic', 'ide');
    await expect(ownerPage.locator('html')).toHaveAttribute('data-theme', 'dark');

    // Restore Studio + Light via secondary switcher in User Menu popover
    await ownerPage.locator('#sidebar-user-area .user-area-btn').click();
    const userPopover = ownerPage.locator('#user-popover');
    await expect(userPopover).toBeVisible();
    await userPopover.locator('.aesthetic-btn[data-aesthetic-value="studio"]').click();
    await userPopover.locator('.theme-btn[data-theme-value="light"]').click();
    await expect(ownerPage.locator('html')).toHaveAttribute('data-aesthetic', 'studio');
    await expect(ownerPage.locator('html')).toHaveAttribute('data-theme', 'light');
  });

  test('explorer header is unclipped and save/delete preset controls stay tucked until opened', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`, { waitUntil: 'domcontentloaded' });
    await waitForWorkspace(ownerPage);
    await waitForIdle(ownerPage);

    const paneTitle = ownerPage.locator('#nav-pane .pane-title');
    await expect(paneTitle).toBeVisible();
    const titleMetrics = await paneTitle.evaluate((el) => ({
      scrollWidth: el.scrollWidth,
      clientWidth: el.clientWidth,
    }));
    expect(titleMetrics.scrollWidth).toBeLessThanOrEqual(titleMetrics.clientWidth + 1);

    // Preset dropdown stays visible at rest, while Save/Del builder panel starts hidden
    const dropdown = ownerPage.locator('#section-objects .explorer-config-dropdown');
    await expect(dropdown).toBeVisible();
    const configPanel = ownerPage.locator('#section-objects .explorer-config-panel');
    const saveRow = ownerPage.locator('#section-objects .explorer-config-save-row');
    await expect(configPanel).toBeHidden();
    await expect(saveRow).toBeHidden();

    // Opening config drawer via header action button reveals the builder & Save row
    await ownerPage.locator('#section-objects .explorer-section-header').hover();
    await ownerPage.locator('#explorer-config-btn').click();
    await expect(configPanel).toBeVisible();
    await expect(saveRow).toBeVisible();
  });

  test('table & cards views humanize values cleanly and object read toolbar hides save button', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`, { waitUntil: 'domcontentloaded' });
    await waitForWorkspace(ownerPage);
    await waitForIdle(ownerPage);

    // 1. Generic Table View -> humanized type pills & dates
    await ownerPage.evaluate(() => {
      (window as any).SemPKM.openGenericViewTab('table', '', 'All Objects (Table)');
    });
    await ownerPage.waitForSelector('[data-testid="table-view"]', { timeout: 15000 });
    await waitForIdle(ownerPage);

    const typePills = ownerPage.locator('[data-testid="table-view"] .table-type-pill');
    const typePillCount = await typePills.count();
    expect(typePillCount).toBeGreaterThan(0);
    const pillTexts = await typePills.allTextContents();
    for (const text of pillTexts) {
      expect(text).not.toContain('urn:sempkm:');
    }

    const dateCells = ownerPage.locator('[data-testid="table-view"] time.table-date');
    const dateCount = await dateCells.count();
    expect(dateCount).toBeGreaterThan(0);
    const firstDateText = (await dateCells.first().innerText()).trim();
    expect(firstDateText.length).toBeGreaterThan(0);
    expect(firstDateText).not.toMatch(/T\d{2}:\d{2}.*\+00:00/);

    // 2. Generic Cards View -> unclipped titles & Lucide flip SVG icon
    await ownerPage.evaluate(() => {
      (window as any).SemPKM.openGenericViewTab('card', '', 'All Objects (Cards)');
    });
    await ownerPage.waitForSelector('[data-testid="card-item"]', { timeout: 15000 });
    await waitForIdle(ownerPage);

    const firstCardTitle = ownerPage.locator('.flip-card .card-title').first();
    await expect(firstCardTitle).toBeVisible();
    const cardClip = await firstCardTitle.evaluate((el) => ({
      scrollHeight: el.scrollHeight,
      clientHeight: el.clientHeight,
    }));
    expect(cardClip.scrollHeight).toBeLessThanOrEqual(cardClip.clientHeight + 2);

    const flipSvgBox = await ownerPage.locator('.flip-card .card-btn-flip svg').first().boundingBox();
    expect(flipSvgBox).not.toBeNull();
    expect(flipSvgBox!.width).toBeGreaterThanOrEqual(12);

    // 3. Object Read tab -> Save button stays hidden, title stays readable width
    const firstTreeNode = ownerPage.locator('#explorer-tree-body .tree-node').first();
    await firstTreeNode.click();
    const firstLeaf = ownerPage.locator('#explorer-tree-body .tree-leaf').first();
    await expect(firstLeaf).toBeVisible({ timeout: 10000 });
    await firstLeaf.click();

    await ownerPage.waitForSelector('.object-tab', { timeout: 15000 });
    await waitForIdle(ownerPage);

    await expect(ownerPage.locator('.object-tab .btn-save').first()).toBeHidden();
    const titleBox = await ownerPage.locator('.object-tab .object-toolbar-title').first().boundingBox();
    expect(titleBox).not.toBeNull();
    expect(titleBox!.width).toBeGreaterThan(120);
  });
});
