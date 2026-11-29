import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';
import path from 'path';
import fs from 'fs';

const REPO_ROOT = path.resolve(__dirname, '../../..');
const DOCS_SHOTS = path.join(REPO_ROOT, 'docs/screenshots');
const GUIDE_IMGS = path.join(REPO_ROOT, 'docs/guide/images');
const E2E_SHOTS = path.join(REPO_ROOT, 'e2e/screenshots');

test.use({
  viewport: { width: 1440, height: 900 },
  colorScheme: 'dark',
  launchOptions: {
    args: [
      '--use-gl=angle',
      '--use-angle=swiftshader',
      '--enable-unsafe-swiftshader',
      '--ignore-gpu-blocklist',
    ],
  },
});

test.describe('3D Graph & Safe Model Migrations screenshots', () => {

  test('capture 3D WebGL Graph and Admin Model Migrations screenshots', async ({
    ownerPage,
    ownerRequest,
  }) => {
    await ownerRequest.put(`${BASE_URL}/browser/settings/core.theme`, {
      data: { value: 'dark' },
    });

    // ── 1. 3D WebGL Graph View (74 multi-model objects, 1440x900 dark) ──
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await ownerPage.evaluate(() => {
      localStorage.setItem('sempkm_theme', 'dark');
      document.documentElement.setAttribute('data-theme', 'dark');
      // Collapse empty right pane so the 3D WebGL canvas gets wide framing
      const rightPane = document.getElementById('right-pane');
      if (rightPane && !rightPane.classList.contains('collapsed')) {
        const closeBtn = rightPane.querySelector('.pane-close-btn') as HTMLElement | null;
        if (closeBtn) closeBtn.click();
      }
      // Expand VIEWS section
      const viewsSec = document.getElementById('section-views');
      if (viewsSec && !viewsSec.classList.contains('expanded')) {
        viewsSec.classList.add('expanded');
      }
    });
    await ownerPage.waitForTimeout(300);

    // Open generic 3D Graph view via SemPKM API (or Explorer link)
    await ownerPage.evaluate(() => {
      const S = (window as any).SemPKM;
      if (S && typeof S.openGenericViewTab === 'function') {
        S.openGenericViewTab('graph-3d');
      }
    });
    await ownerPage.waitForSelector('#fg3d-container canvas', { timeout: 20000 });
    await waitForIdle(ownerPage);

    // Wait for force layout to spread cleanly, then frame the main connected cluster
    // from a dramatic angled 3D perspective so nodes, edges, and labels fill the canvas
    await ownerPage.waitForTimeout(3000);
    await ownerPage.evaluate(() => {
      const g = (window as any)._sempkmGraph3D;
      if (!g || typeof g.graphData !== 'function') return;
      const data = g.graphData();
      const nodes = (data && data.nodes) || [];
      const links = (data && data.links) || [];
      const connectedIds = new Set<string>();
      for (const l of links) {
        const s = typeof l.source === 'object' ? l.source.id : l.source;
        const t = typeof l.target === 'object' ? l.target.id : l.target;
        if (s) connectedIds.add(String(s));
        if (t) connectedIds.add(String(t));
      }
      const focus = nodes.filter((n: any) => connectedIds.has(String(n.id)));
      const pts = focus.length >= 3 ? focus : nodes;
      if (!pts.length) return;
      let cx = 0, cy = 0, cz = 0;
      for (const n of pts) {
        cx += n.x || 0;
        cy += n.y || 0;
        cz += n.z || 0;
      }
      cx /= pts.length;
      cy /= pts.length;
      cz /= pts.length;
      let maxR = 40;
      for (const n of pts) {
        const dx = (n.x || 0) - cx;
        const dy = (n.y || 0) - cy;
        const dz = (n.z || 0) - cz;
        const r = Math.sqrt(dx * dx + dy * dy + dz * dz);
        if (r > maxR) maxR = r;
      }
      const dist = Math.max(130, maxR * 1.95);
      if (typeof g.cameraPosition === 'function') {
        g.cameraPosition(
          { x: cx + dist * 0.55, y: cy + dist * 0.32, z: cz + dist * 0.78 },
          { x: cx, y: cy, z: cz },
          0,
        );
      }
    });
    await ownerPage.waitForTimeout(700);

    // Verify canvas exists and has dimensions
    const box = await ownerPage.locator('#fg3d-container canvas').first().boundingBox();
    expect(box && box.width > 500 && box.height > 400).toBeTruthy();

    fs.mkdirSync(DOCS_SHOTS, { recursive: true });
    fs.mkdirSync(GUIDE_IMGS, { recursive: true });
    fs.mkdirSync(E2E_SHOTS, { recursive: true });

    const g3dPath = path.join(DOCS_SHOTS, '28-graph-3d-dark.png');
    await ownerPage.screenshot({ path: g3dPath, fullPage: false });
    fs.copyFileSync(g3dPath, path.join(GUIDE_IMGS, '28-graph-3d-dark.png'));
    fs.copyFileSync(g3dPath, path.join(E2E_SHOTS, '28-graph-3d-dark.png'));
  });

  test('verify docs/index.html displays 3D Graph tab, screenshot, and Safe Model Migrations', async ({
    page,
  }) => {
    const errors: string[] = [];
    page.on('pageerror', (err) => errors.push(err.message));

    await page.goto(`file://${path.join(REPO_ROOT, 'docs/index.html')}`);

    // Verify Safe schema evolution row in comparison table
    await expect(page.locator('td', { hasText: 'Safe schema evolution' })).toBeVisible();
    await expect(page.locator('td', { hasText: 'versioned migrations + rollback' })).toBeVisible();

    // Click 3D Graph View tab and verify real screenshot loads
    await page.locator('#ft-3d-graph').click();
    const g3dPane = page.locator('#fp-3d-graph');
    await expect(g3dPane).toBeVisible();
    const imgWidth = await g3dPane.locator('img').evaluate((img: HTMLImageElement) => {
      return img.complete ? img.naturalWidth : 0;
    });
    expect(imgWidth).toBe(1440);

    // Click Full History & Undo tab and verify Safe Model Migrations copy
    await page.locator('#ft-full-history-and-undo').click();
    await expect(page.locator('#fp-full-history-and-undo')).toContainText('Safe Model Migrations');

    expect(errors).toEqual([]);
  });
});
