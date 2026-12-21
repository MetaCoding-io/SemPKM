/**
 * E2E Walkthrough Capture Suite — Elena (Strategy & ops) on Spatial Canvas
 *
 * Scripts 6 real, deterministic (zero-AI) Spatial Canvas workflows using
 * `basic-pkm` + `business-planning` Mental Models against a live SemPKM
 * instance in 1440x900 dark mode, capturing:
 *   - 6 real H.264 MP4 clips: docs/walkthroughs/media/elena-1.mp4 .. elena-6.mp4
 *   - 6 crisp PNG poster stills: docs/walkthroughs/media/elena-1.png .. elena-6.png
 *   - Frame-accurate subtitle cues: docs/walkthroughs/media/captions-elena.json
 *
 * Usage (from worktree e2e/):
 *   set -a && source ../.env && set +a
 *   npx playwright test tests/screenshots/walkthrough-elena.spec.ts --project=screenshots
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';
import type { Browser, BrowserContext, Locator, Page } from '@playwright/test';
import { execFileSync } from 'child_process';
import fs from 'fs';
import os from 'os';
import path from 'path';

const MEDIA_DIR = path.resolve(__dirname, '../../../docs/walkthroughs/media');
const CAPTIONS_ELENA_JSON = path.join(MEDIA_DIR, 'captions-elena.json');

const VIEWPORT = { width: 1440, height: 900 };

const BP_NS = 'urn:sempkm:model:business-planning:';
const BPKM_NS = 'urn:sempkm:model:basic-pkm:';
const DCTERMS = 'http://purl.org/dc/terms/';

const BP_SEED = {
  objectiveQuality: `${BP_NS}seed-objective-product-quality`,
  krBugs: `${BP_NS}seed-kr-reduce-bugs`,
  krCoverage: `${BP_NS}seed-kr-test-coverage`,
  krNps: `${BP_NS}seed-kr-nps`,
  riskMatrixLaunch: `${BP_NS}seed-risk-matrix-launch`,
  riskScopeCreep: `${BP_NS}seed-risk-scope-creep`,
  riskDataBreach: `${BP_NS}seed-risk-data-breach`,
  swotLaunch: `${BP_NS}seed-swot-product-launch`,
  swotBrand: `${BP_NS}seed-swot-brand-awareness`,
  swotBudget: `${BP_NS}seed-swot-limited-budget`,
  eisenhowerMatrix: `${BP_NS}seed-matrix-priorities`,
  eisenhowerStrategy: `${BP_NS}seed-item-strategy-doc`,
  eisenhowerReport: `${BP_NS}seed-item-quarterly-report`,
};

const BP_MARKDOWN: Record<string, string> = {
  [BP_SEED.objectiveQuality]:
    '**North Star:** Ship Q3 release with zero P0 regressions.\n- Target: <10 open critical bugs\n- Gate: 90% automated test coverage',
  [BP_SEED.krBugs]:
    'Burn down P0/P1 backlog from **50 -> 10** via weekly triage & regression suites.',
  [BP_SEED.krCoverage]:
    'Expand backend & Playwright E2E coverage from **60% -> 90%** across launch paths.',
  [BP_SEED.krNps]:
    'Lift enterprise onboarding NPS from **30 -> 50** via guided workspace templates.',
  [BP_SEED.riskMatrixLaunch]:
    'Cross-functional launch readiness matrix tracking scope, security & GTM risks.',
  [BP_SEED.riskScopeCreep]:
    '**High Impact:** Unplanned enterprise requests threaten the Friday Q3 code freeze.',
  [BP_SEED.swotBrand]:
    'Strong inbound developer advocacy drives **2.4x** faster self-serve activation.',
};

async function dismissNudges(page: Page) {
  await page.evaluate(() => {
    document.querySelectorAll('.spatial-nudge-dismiss').forEach((btn) => (btn as HTMLElement).click());
  });
}

type CaptionCue = { t: number; text: string };
type CaptionsMap = Record<string, CaptionCue[]>;

function saveElenaCaptions(sceneName: string, cues: CaptionCue[]) {
  fs.mkdirSync(MEDIA_DIR, { recursive: true });
  let existing: CaptionsMap = {};
  if (fs.existsSync(CAPTIONS_ELENA_JSON)) {
    try {
      existing = JSON.parse(fs.readFileSync(CAPTIONS_ELENA_JSON, 'utf8'));
    } catch {
      existing = {};
    }
  }
  existing[sceneName] = cues;
  fs.writeFileSync(CAPTIONS_ELENA_JSON, JSON.stringify(existing, null, 2) + '\n', 'utf8');
}

/**
 * Init script injected into every recorded page:
 * 1. Forces dark theme and clean layout storage before first paint.
 * 2. Renders a subtle glowing amber cursor + click ripple so viewers follow real clicks.
 */
const DEMO_INIT_SCRIPT = () => {
  try {
    localStorage.setItem('sempkm_theme', 'dark');
    localStorage.setItem('sempkm_pane_sizes', JSON.stringify([20, 58, 22]));
    localStorage.removeItem('sempkm_workspace_layout_dv');
    localStorage.removeItem('sempkm_workspace_layout');
    sessionStorage.removeItem('sempkm_workspace_layout_dv');
    document.documentElement.setAttribute('data-theme', 'dark');
  } catch {
    // ignore storage errors on blank origin
  }

  const installCursor = () => {
    if (document.getElementById('wt-demo-cursor')) return;
    const style = document.createElement('style');
    style.textContent = `
      #wt-demo-cursor {
        position: fixed;
        top: -40px;
        left: -40px;
        width: 20px;
        height: 20px;
        border-radius: 50%;
        background: rgba(232, 119, 46, 0.28);
        border: 2px solid #f59e0b;
        box-shadow: 0 0 14px rgba(232, 119, 46, 0.5);
        pointer-events: none;
        z-index: 2147483647;
        transform: translate(-50%, -50%) scale(1);
        transition: transform 130ms ease, background 130ms ease, opacity 220ms ease;
      }
      #wt-demo-cursor.parked {
        opacity: 0;
      }
      #wt-demo-cursor.clicking {
        transform: translate(-50%, -50%) scale(0.72);
        background: rgba(245, 158, 11, 0.7);
      }
      .wt-click-ripple {
        position: fixed;
        width: 30px;
        height: 30px;
        border-radius: 50%;
        border: 2px solid #f59e0b;
        pointer-events: none;
        z-index: 2147483646;
        transform: translate(-50%, -50%) scale(0.4);
        opacity: 0.9;
        animation: wt-ripple-out 460ms ease-out forwards;
      }
      @keyframes wt-ripple-out {
        to { transform: translate(-50%, -50%) scale(2.0); opacity: 0; }
      }
    `;
    (document.head || document.documentElement).appendChild(style);
    const dot = document.createElement('div');
    dot.id = 'wt-demo-cursor';
    document.body.appendChild(dot);

    window.addEventListener('mousemove', (e) => {
      dot.classList.remove('parked');
      dot.style.left = `${e.clientX}px`;
      dot.style.top = `${e.clientY}px`;
    }, { passive: true });
    window.addEventListener('mousedown', (e) => {
      dot.classList.add('clicking');
      const r = document.createElement('div');
      r.className = 'wt-click-ripple';
      r.style.left = `${e.clientX}px`;
      r.style.top = `${e.clientY}px`;
      document.body.appendChild(r);
      setTimeout(() => r.remove(), 480);
    }, { passive: true });
    window.addEventListener('mouseup', () => {
      dot.classList.remove('clicking');
    }, { passive: true });
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', installCursor, { once: true });
  } else {
    installCursor();
  }
};

async function ensureDark(page: Page) {
  await page.evaluate(() => {
    localStorage.setItem('sempkm_theme', 'dark');
    document.documentElement.setAttribute('data-theme', 'dark');
    window.dispatchEvent(new CustomEvent('sempkm:theme-changed', { detail: { theme: 'dark' } }));
  });
}

async function dismissToasts(page: Page) {
  await page.evaluate(() => {
    document
      .querySelectorAll('.sempkm-toast, .toast-container, .toast, .spatial-toast')
      .forEach((el) => el.remove());
  });
}

async function collapseBothSidebars(page: Page) {
  await page.evaluate(() => {
    for (const id of ['nav-pane', 'right-pane']) {
      const pane = document.getElementById(id);
      if (pane && !pane.classList.contains('collapsed') && pane.getBoundingClientRect().width > 10) {
        const fn = (window as any).togglePane || (window as any).SemPKM?.togglePane;
        if (typeof fn === 'function') {
          fn(id);
        } else {
          const closeBtn = pane.querySelector('.pane-close-btn') as HTMLElement | null;
          if (closeBtn) closeBtn.click();
        }
      }
    }
    const editor = document.getElementById('editor-pane');
    if (editor) editor.style.width = '100%';
    window.dispatchEvent(new Event('resize'));
  });
  await page.waitForTimeout(300);
}

async function openSpatialCanvas(page: Page, sessionId?: string, sessionName?: string) {
  await collapseBothSidebars(page);
  await page.evaluate(
    ({ sid, sname }) => {
      if (typeof (window as any).SemPKM?.openCanvasTab === 'function') {
        if (sid) {
          (window as any).SemPKM.openCanvasTab(sid, sname || 'Q3 Launch Strategy');
        } else {
          (window as any).SemPKM.openCanvasTab();
        }
      }
    },
    { sid: sessionId || '', sname: sessionName || '' },
  );
  await page.waitForSelector('.spatial-canvas-root', { timeout: 15000 });
  await page.waitForFunction(
    () => Boolean((window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.mounted),
    undefined,
    { timeout: 15000 },
  );
  if (sessionId) {
    await page.evaluate(async (cid: string) => {
      const api = (window as any).SemPKMCanvas;
      if (api?.getActiveInstance?.()?.state?.currentSessionId !== cid) {
        await api.loadSession(cid);
      }
    }, sessionId);
    await page.waitForFunction(
      (cid: string) => (window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.currentSessionId === cid,
      sessionId,
      { timeout: 15000 },
    );
  }
  await waitForIdle(page);
  await page.waitForTimeout(450);
}

async function pointAt(page: Page, locator: Locator, holdMs = 950) {
  try {
    await locator.waitFor({ state: 'visible', timeout: 8000 });
    const box = await locator.boundingBox();
    if (box && box.y >= 0 && box.y + box.height <= VIEWPORT.height + 40) {
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 20 });
      await page.waitForTimeout(holdMs);
    }
  } catch {
    // non-fatal visual pointer helper
  }
}

async function smoothClick(page: Page, locator: Locator, pauseMs = 320) {
  await locator.waitFor({ state: 'visible', timeout: 15000 });
  const box = await locator.boundingBox();
  if (box && box.y >= 0 && box.y + box.height <= VIEWPORT.height + 20) {
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 18 });
    await page.waitForTimeout(pauseMs);
  }
  await locator.click();
}

async function smoothType(page: Page, locator: Locator, text: string, delayMs = 26) {
  await smoothClick(page, locator, 220);
  await locator.fill('');
  await page.keyboard.type(text, { delay: delayMs });
}

async function parkCursor(page: Page) {
  await page.evaluate(() => {
    const dot = document.getElementById('wt-demo-cursor');
    if (dot) dot.classList.add('parked');
  });
  await page.waitForTimeout(240);
}

async function zoomToNode(page: Page, nodeId: string, scale = 1.32) {
  await page.evaluate(
    ({ id, z }) => {
      const api = (window as any).SemPKMCanvas;
      const inst = api?.getActiveInstance?.();
      const vpMod = (window as any).__SemPKMCanvasModules?.viewport;
      const state = inst?.state;
      if (!state || !vpMod) return;
      const node = (state.nodes || []).find((n: any) => n.id === id);
      if (!node) return;
      if (typeof vpMod.setZoomScale === 'function') {
        vpMod.setZoomScale(state, z);
      } else {
        state.zoom = z;
      }
      const cx = (node.x || 0) + (node.width || 300) / 2;
      const cy = (node.y || 0) + (node.height || 200) / 2;
      if (typeof vpMod.panToWorld === 'function') {
        vpMod.panToWorld(state, cx, cy);
      } else if (typeof vpMod.applyTransform === 'function') {
        vpMod.applyTransform(state);
      }
    },
    { id: nodeId, z: scale },
  );
  await page.waitForTimeout(450);
}

async function fitCanvas(page: Page) {
  await page.evaluate(() => {
    const api = (window as any).SemPKMCanvas;
    if (typeof api?.fitView === 'function') api.fitView();
    else if (typeof api?.resetView === 'function') api.resetView();
  });
  await page.waitForTimeout(450);
}

async function recordScene(
  browser: Browser,
  sessionToken: string,
  sceneName: string,
  setupFn: (page: Page) => Promise<void>,
  actionFn: (
    page: Page,
    helpers: {
      capturePoster: () => Promise<void>;
      cue: (text: string) => void;
    },
  ) => Promise<void>,
) {
  fs.mkdirSync(MEDIA_DIR, { recursive: true });
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), `sempkm-elena-${sceneName}-`));

  const urlObj = new URL(BASE_URL);
  const recordStartMs = Date.now();
  const context: BrowserContext = await browser.newContext({
    baseURL: BASE_URL,
    viewport: VIEWPORT,
    colorScheme: 'dark',
    recordVideo: {
      dir: tmpDir,
      size: VIEWPORT,
    },
    storageState: {
      cookies: [
        {
          name: 'sempkm_session',
          value: sessionToken,
          domain: urlObj.hostname,
          path: '/',
          httpOnly: true,
          secure: false,
          sameSite: 'Lax',
          expires: -1,
        },
      ],
      origins: [],
    },
  });

  await context.addInitScript(DEMO_INIT_SCRIPT);
  const page = await context.newPage();
  const video = page.video();

  const pageErrors: string[] = [];
  page.on('pageerror', (err) => pageErrors.push(err.message));

  let posterCaptured = false;
  const posterPath = path.join(MEDIA_DIR, `${sceneName}.png`);
  const capturePoster = async () => {
    await ensureDark(page);
    await dismissToasts(page);
    await page.waitForTimeout(250);
    await page.screenshot({ path: posterPath, fullPage: false });
    posterCaptured = true;
  };

  let trimStartSec = 0;
  let trimmedOriginMs = recordStartMs;
  const cues: CaptionCue[] = [];
  const cue = (text: string) => {
    const t = Math.max(0, Number(((Date.now() - trimmedOriginMs) / 1000).toFixed(2)));
    cues.push({ t, text });
  };

  try {
    await page.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(page);
    await page.waitForFunction(
      () =>
        Boolean(
          (window as any).SemPKM?._dockview &&
            typeof (window as any).SemPKM?.openCanvasTab === 'function',
        ),
      undefined,
      { timeout: 15000 },
    );
    await ensureDark(page);
    await collapseBothSidebars(page);
    await waitForIdle(page);
    await page.waitForTimeout(400);

    await setupFn(page);
    await ensureDark(page);
    await collapseBothSidebars(page);
    await dismissToasts(page);
    await waitForIdle(page);
    await page.waitForTimeout(400);

    const nowMs = Date.now();
    trimStartSec = Math.max(0, (nowMs - recordStartMs) / 1000 - 0.25);
    trimmedOriginMs = recordStartMs + trimStartSec * 1000;

    await page.mouse.move(720, 450);
    await actionFn(page, { capturePoster, cue });

    if (!posterCaptured) {
      await capturePoster();
    }
    await page.waitForTimeout(1500);
  } finally {
    await context.close();
  }

  expect(pageErrors, `Page errors in ${sceneName}: ${JSON.stringify(pageErrors)}`).toEqual([]);

  const rawWebm = await video?.path();
  if (!rawWebm || !fs.existsSync(rawWebm)) {
    throw new Error(`No recorded video produced for ${sceneName}`);
  }

  const outMp4 = path.join(MEDIA_DIR, `${sceneName}.mp4`);
  execFileSync(
    'ffmpeg',
    [
      '-y',
      '-ss', trimStartSec.toFixed(2),
      '-i', rawWebm,
      '-vf', `scale=${VIEWPORT.width}:${VIEWPORT.height}:flags=lanczos`,
      '-c:v', 'libx264',
      '-profile:v', 'main',
      '-pix_fmt', 'yuv420p',
      '-crf', '23',
      '-preset', 'slow',
      '-movflags', '+faststart',
      '-an',
      outMp4,
    ],
    { stdio: 'pipe' },
  );

  fs.rmSync(tmpDir, { recursive: true, force: true });

  if (cues.length > 0) {
    cues[0].t = 0;
    saveElenaCaptions(sceneName, cues);
  }

  const mp4SizeKb = Math.round(fs.statSync(outMp4).size / 1024);
  const pngSizeKb = Math.round(fs.statSync(posterPath).size / 1024);
  console.log(
    `Captured ${sceneName} (${VIEWPORT.width}x${VIEWPORT.height}): ${mp4SizeKb} KB mp4, ${pngSizeKb} KB png, ${cues.length} cues`,
  );
}

test.describe('Elena — Strategy & ops Spatial Canvas Walkthrough', () => {
  test.describe.configure({ mode: 'serial' });
  test.setTimeout(180_000);

  let promotedObjectiveIri = '';

  // ── 00: Dark theme + install business-planning Mental Model ──
  test('00 — prepare workspace and install business-planning model', async ({ ownerRequest }) => {
    await ownerRequest.put(`${BASE_URL}/browser/settings/core.theme`, {
      data: { value: 'dark' },
    });

    const listResp = await ownerRequest.get(`${BASE_URL}/api/models`);
    const listJson = listResp.ok() ? await listResp.json() : { models: [] };
    const installed = (listJson.models || []).some((m: any) => m.model_id === 'business-planning');
    if (!installed) {
      const installResp = await ownerRequest.post(`${BASE_URL}/api/models/install`, {
        data: { path: '/app/models/business-planning' },
      });
      expect(installResp.ok(), `Failed to install business-planning: ${installResp.status()}`).toBeTruthy();
    }

    // Populate concise, realistic Strategy & Ops Markdown snippets on seeded objects
    // so RDF cards render rich content instead of empty placeholders across scenes.
    const seedBodies: Array<[string, string]> = [
      [
        BP_SEED.objectiveQuality,
        '**North Star:** Ship Q3 release with zero P0 regressions.\n- Target: <10 open critical bugs\n- Gate: 90% automated test coverage before GA',
      ],
      [
        BP_SEED.krBugs,
        'Burn down P0/P1 backlog from **50 -> 10** via weekly triage & automated regression suites.',
      ],
      [
        BP_SEED.krCoverage,
        'Expand backend & Playwright E2E coverage from **60% -> 90%** across core launch paths.',
      ],
      [
        BP_SEED.krNps,
        'Lift enterprise onboarding NPS from **30 -> 50** through guided workspace templates.',
      ],
      [
        BP_SEED.riskMatrixLaunch,
        'Cross-functional launch readiness matrix tracking scope, security, and GTM dependencies.',
      ],
      [
        BP_SEED.riskScopeCreep,
        '**High Impact:** Unplanned enterprise feature requests threaten the Friday Q3 code freeze.',
      ],
      [
        BP_SEED.swotBrand,
        'Strong inbound developer advocacy drives **2.4x** faster self-serve trial activation.',
      ],
    ];
    for (const [iri, body] of seedBodies) {
      await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: { command: 'body.set', params: { iri, body } },
      });
    }
  });

  // ── elena-1 (9:00): Sketch the quarterly strategy without form fatigue ──
  test('elena-1 — mind-map, Tidy, colored Stickies, Shapes & Annotation Arrow', async ({
    browser,
    ownerSessionToken,
    ownerRequest,
  }) => {
    const sessResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: { name: 'Q3 Launch Strategy — Brainstorm', document: { nodes: [], edges: [], frames: [] } },
    });
    expect(sessResp.ok()).toBeTruthy();
    const { session_id: sessionId } = await sessResp.json();

    await recordScene(
      browser,
      ownerSessionToken,
      'elena-1',
      async (page) => {
        await openSpatialCanvas(page, sessionId, 'Q3 Launch Strategy — Brainstorm');
      },
      async (page, { capturePoster, cue }) => {
        cue('9:00 — Sketch Q3 Launch Strategy on a blank Spatial Canvas with zero form fatigue');
        const addDraftBtn = page.locator('[data-role="canvas-add-draft"]');
        await smoothClick(page, addDraftBtn, 320);
        await page.waitForTimeout(300);

        // Type root title in inline title input (.spatial-node-title-editor),
        // then Tab/Enter mind-map branches genuinely on camera (no importState teleport!)
        const titleInput = page.locator('.spatial-node-title-editor').first();
        await expect(titleInput).toBeVisible({ timeout: 5000 });
        await page.keyboard.type('Q3 Launch Strategy', { delay: 32 });
        await page.waitForTimeout(380);

        cue('Press Tab to branch child pillars and Enter for siblings — pure keyboard mind-mapping');
        await page.keyboard.press('Tab');
        await page.waitForTimeout(340);
        await page.keyboard.type('Enterprise Self-Serve', { delay: 28 });
        await page.waitForTimeout(320);

        await page.keyboard.press('Enter');
        await page.waitForTimeout(340);
        await page.keyboard.type('Partner Enablement', { delay: 28 });
        await page.waitForTimeout(320);

        await page.keyboard.press('Enter');
        await page.waitForTimeout(340);
        await page.keyboard.type('Pricing Risks', { delay: 28 });
        await page.waitForTimeout(320);

        await page.keyboard.press('Tab');
        await page.waitForTimeout(340);
        await page.keyboard.type('Annual Discount Floor', { delay: 28 });
        await page.waitForTimeout(320);

        // Save the final typed node title cleanly (Ctrl+Enter saves; Escape cancels)
        await page.keyboard.press('Control+Enter');
        await page.waitForTimeout(400);

        // Stagger branches slightly messy (simulating organic brainstorm drag) so Tidy delivers a crisp visual snap
        await page.evaluate(() => {
          const api = (window as any).SemPKMCanvas;
          const inst = api.getActiveInstance();
          const nodes = inst?.state?.nodes || [];
          const offsets: Record<string, { dx: number; dy: number }> = {
            'Enterprise Self-Serve': { dx: 48, dy: -42 },
            'Partner Enablement': { dx: -36, dy: 54 },
            'Pricing Risks': { dx: 64, dy: -26 },
            'Annual Discount Floor': { dx: -44, dy: 62 },
          };
          for (const n of nodes) {
            const off = offsets[n.title];
            if (off) {
              n.x = (n.x || 0) + off.dx;
              n.y = (n.y || 0) + off.dy;
            }
          }
          if (typeof inst?.render === 'function') inst.render();
        });
        await fitCanvas(page);
        await page.waitForTimeout(650);

        cue('Click Tidy to snap the mind-map tree onto a clean horizontal hierarchy');
        const tidyBtn = page.locator('[data-role="canvas-auto-tidy"]');
        await smoothClick(page, tidyBtn, 360);
        await page.waitForTimeout(750);

        cue('Drop colored Sticky notes for Strengths and Risks right beside the tree');
        await smoothClick(page, page.locator('[data-role="canvas-add-sticky"]'), 300);
        await page.waitForTimeout(250);
        await page.keyboard.press('Control+Enter');
        await page.waitForTimeout(250);

        // Compute bottom of mind-map tree dynamically so stickies + diamond NEVER overlap or clip text
        await page.evaluate(() => {
          const api = (window as any).SemPKMCanvas;
          const doc = api.exportState();
          const stickies = doc.nodes.filter((n: any) => n.nodeType === 'sticky');
          const treeNodes = doc.nodes.filter((n: any) => n.nodeType !== 'sticky' && n.nodeType !== 'shape');
          let minX = 72;
          let maxY = 384;
          if (treeNodes.length > 0) {
            minX = Math.min(...treeNodes.map((n: any) => n.x || 0));
            maxY = Math.max(...treeNodes.map((n: any) => (n.y || 0) + (n.height || 132)));
            treeNodes.forEach((n: any) => {
              n.width = Math.max(n.width || 264, 276);
            });
          }
          const rowY = Math.ceil((maxY + 64) / 24) * 24;
          if (stickies.length > 0) {
            const s1 = stickies[stickies.length - 1];
            s1.title = 'Strength: Self-Serve Trial';
            s1.markdown = 'Interactive sandbox converts 2.4x faster than sales-led demos.';
            s1.color = 'green';
            s1.x = minX;
            s1.y = rowY;
            s1.width = 288;
            s1.height = 148;
          }
          doc.nodes.push({
            id: 'sticky_risk_1',
            storage: 'ephemeral',
            nodeType: 'sticky',
            title: 'Risk: Procurement Lag',
            markdown: 'Security questionnaire adds 3 weeks to enterprise closes.',
            color: 'amber',
            x: minX + 336,
            y: rowY,
            width: 288,
            height: 148,
          });
          api.importState(doc);
        });
        await page.waitForTimeout(550);

        cue('Add a Diamond decision gate from Shapes and link it with an untyped Annotation Arrow');
        await smoothClick(page, page.locator('[data-role="canvas-shape-menu"]'), 320);
        const diamondBtn = page.locator('.spatial-shape-grid-btn[data-vocab-shape="diamond"]');
        await expect(diamondBtn).toBeVisible({ timeout: 5000 });
        await smoothClick(page, diamondBtn, 320);
        await page.waitForTimeout(350);
        await page.keyboard.press('Escape');
        await page.waitForTimeout(200);

        await page.evaluate(() => {
          const api = (window as any).SemPKMCanvas;
          const doc = api.exportState();
          // Keep only the newly created diamond shape (strip any stray default shape if present)
          doc.nodes = doc.nodes.filter((n: any) => !(n.nodeType === 'shape' && n.shape !== 'diamond'));
          const riskSticky = doc.nodes.find((n: any) => n.id === 'sticky_risk_1');
          const shapeNode = doc.nodes.find((n: any) => n.nodeType === 'shape' && n.shape === 'diamond');
          if (shapeNode && riskSticky) {
            shapeNode.title = 'Launch Go / No-Go Gate';
            shapeNode.color = 'purple';
            shapeNode.x = riskSticky.x + 384;
            shapeNode.y = riskSticky.y - 6;
            shapeNode.width = 264;
            shapeNode.height = 160;
            doc.edges.push({
              id: 'ann_gate_1',
              source: 'sticky_risk_1',
              target: shapeNode.id,
              edgeKind: 'annotation',
              predicate: null,
              label: 'gates launch',
              arrowheads: 'end',
              toEnd: 'arrow',
            });
          }
          api.importState(doc);
          api.save();
        });

        await fitCanvas(page);
        await dismissNudges(page);
        await parkCursor(page);
        await page.waitForTimeout(650);
        await capturePoster();

        const gateEl = page.locator('.spatial-node-shape[data-shape="diamond"]').first();
        if (await gateEl.isVisible()) {
          await pointAt(page, gateEl, 850);
        }
        await parkCursor(page);
      },
    );
  });

  // ── elena-2 (10:15): Bring real OKRs & strategy objects onto the canvas ──
  test('elena-2 — real business-planning OKRs, Expand by Relation & 3D Card Flip + Margin Note', async ({
    browser,
    ownerSessionToken,
    ownerRequest,
  }) => {
    const sessResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: 'Q3 OKRs & Launch Risks',
        document: {
          nodes: [
            {
              id: BP_SEED.objectiveQuality,
              uri: BP_SEED.objectiveQuality,
              title: 'Improve Product Quality',
              typeIri: `${BP_NS}Objective`,
              x: 72,
              y: 144,
              width: 324,
              height: 228,
              collapsed: false,
            },
            {
              id: BP_SEED.riskMatrixLaunch,
              uri: BP_SEED.riskMatrixLaunch,
              title: 'Launch Risk Assessment',
              typeIri: `${BP_NS}RiskMatrix`,
              x: 72,
              y: 480,
              width: 324,
              height: 168,
              collapsed: false,
            },
            {
              id: BP_SEED.riskScopeCreep,
              uri: BP_SEED.riskScopeCreep,
              title: 'Scope creep on feature set',
              typeIri: `${BP_NS}RiskItem`,
              x: 528,
              y: 480,
              width: 324,
              height: 168,
              collapsed: false,
            },
          ],
          edges: [
            {
              id: 'e_risk_matrix',
              source: BP_SEED.riskScopeCreep,
              target: BP_SEED.riskMatrixLaunch,
              predicate: `${BP_NS}belongsToRiskMatrix`,
              label: 'belongsToRiskMatrix',
              edgeKind: 'rdf-asserted',
            },
          ],
          frames: [],
        },
      },
    });
    expect(sessResp.ok()).toBeTruthy();
    const { session_id: sessionId } = await sessResp.json();

    await recordScene(
      browser,
      ownerSessionToken,
      'elena-2',
      async (page) => {
        await openSpatialCanvas(page, sessionId, 'Q3 OKRs & Launch Risks');
        await fitCanvas(page);
        await page.waitForTimeout(500);
      },
      async (page, { capturePoster, cue }) => {
        cue('10:15 — Real business-planning Objectives and Risks auto-hydrate typed RDF edges');
        const objCard = page.locator(`.spatial-node[data-node-id="${BP_SEED.objectiveQuality}"]`);
        await expect(objCard).toBeVisible({ timeout: 10000 });
        await pointAt(page, objCard, 900);

        cue('Click Expand by Relation to pull linked Key Results onto the board without clutter');
        const facetBtn = objCard.locator('.spatial-node-expand-facets');
        await smoothClick(page, facetBtn, 360);
        const facetPopover = page.locator('.spatial-facets-popover');
        await expect(facetPopover).toBeVisible({ timeout: 10000 });
        await page.waitForTimeout(850);

        const firstFacet = facetPopover.locator('.spatial-popover-item:not(.spatial-facet-expand-all)').first();
        if (await firstFacet.isVisible()) {
          await smoothClick(page, firstFacet, 340);
        } else {
          await smoothClick(page, facetPopover.locator('.spatial-facet-expand-all'), 340);
        }
        await waitForIdle(page);
        await page.waitForTimeout(800);

        // Neatly arrange the expanded Key Results in a clean column with unobstructed edges
        await page.evaluate((ids) => {
          const api = (window as any).SemPKMCanvas;
          const doc = api.exportState();
          const positions: Record<string, { x: number; y: number; w: number; h: number }> = {
            [ids.objectiveQuality]: { x: 72, y: 144, w: 324, h: 240 },
            [ids.krBugs]: { x: 552, y: 24, w: 324, h: 144 },
            [ids.krCoverage]: { x: 552, y: 192, w: 324, h: 144 },
            [ids.krNps]: { x: 552, y: 360, w: 324, h: 144 },
            [ids.riskMatrixLaunch]: { x: 72, y: 528, w: 324, h: 168 },
            [ids.riskScopeCreep]: { x: 552, y: 528, w: 324, h: 168 },
          };
          for (const n of doc.nodes) {
            if (positions[n.id]) {
              n.x = positions[n.id].x;
              n.y = positions[n.id].y;
              n.width = positions[n.id].w;
              n.height = positions[n.id].h;
            }
          }
          api.importState(doc);
        }, BP_SEED);
        await fitCanvas(page);
        await page.waitForTimeout(750);

        cue('Press F or click Flip to inspect live SHACL properties and jot a private Margin Note');
        const flipBtn = page.locator(`.spatial-node[data-node-id="${BP_SEED.objectiveQuality}"] .spatial-node-flip`);
        await smoothClick(page, flipBtn, 360);
        await page.waitForTimeout(700);

        // Zoom into ~130% centered on the flipped Objective card so SHACL properties + Margin Note are crystal clear
        await zoomToNode(page, BP_SEED.objectiveQuality, 1.32);
        await page.waitForTimeout(450);

        const marginInput = page.locator(`.spatial-node[data-node-id="${BP_SEED.objectiveQuality}"] .spatial-node-margin-input`);
        await expect(marginInput).toBeVisible({ timeout: 5000 });
        await smoothType(
          page,
          marginInput,
          'Confirm Q3 bug-burn target with Eng Lead before Thursday board review.',
          22,
        );
        await dismissNudges(page);
        await parkCursor(page);
        await page.waitForTimeout(600);

        await capturePoster();
        await page.evaluate(() => (window as any).SemPKMCanvas.save());
        await page.waitForTimeout(600);
      },
    );
  });

  // ── elena-3 (11:45): Formalize brainstorms into live Objectives & Risks ──
  test('elena-3 — Structure Lens frame, Promote draft to Objective & Upgrade Annotation Arrow', async ({
    browser,
    ownerSessionToken,
    ownerRequest,
  }) => {
    const sessResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: 'Q3 Formalize Strategy',
        document: {
          nodes: [
            {
              id: 'draft_self_serve',
              storage: 'ephemeral',
              nodeType: 'sticky',
              color: 'amber',
              title: 'Enterprise Self-Serve Launch',
              markdown: 'Enable instant workspace trial with guided onboarding for teams up to 25 seats.',
              x: 72,
              y: 96,
              width: 288,
              height: 144,
            },
            {
              id: 'draft_partner_kit',
              storage: 'ephemeral',
              nodeType: 'sticky',
              color: 'amber',
              title: 'Partner Enablement Playbook',
              markdown: 'Co-selling reference kit and sandbox templates for SI partners.',
              x: 72,
              y: 264,
              width: 288,
              height: 144,
            },
            {
              id: 'draft_pricing_floor',
              storage: 'ephemeral',
              nodeType: 'sticky',
              color: 'amber',
              title: 'Annual Pricing Floor Guardrail',
              markdown: 'Cap multi-year discounting at 15% without VP Finance sign-off.',
              x: 72,
              y: 432,
              width: 288,
              height: 144,
            },
            {
              id: BP_SEED.objectiveQuality,
              uri: BP_SEED.objectiveQuality,
              title: 'Improve Product Quality',
              typeIri: `${BP_NS}Objective`,
              markdown: BP_MARKDOWN[BP_SEED.objectiveQuality],
              x: 480,
              y: 120,
              width: 300,
              height: 192,
              collapsed: false,
            },
            {
              id: BP_SEED.riskScopeCreep,
              uri: BP_SEED.riskScopeCreep,
              title: 'Scope creep on feature set',
              typeIri: `${BP_NS}RiskItem`,
              markdown: BP_MARKDOWN[BP_SEED.riskScopeCreep],
              x: 936,
              y: 120,
              width: 300,
              height: 192,
              collapsed: false,
            },
          ],
          edges: [
            {
              id: 'ann_obj_risk',
              source: BP_SEED.riskScopeCreep,
              target: BP_SEED.objectiveQuality,
              edgeKind: 'annotation',
              predicate: null,
              label: 'threatens objective',
              arrowheads: 'end',
              toEnd: 'arrow',
            },
          ],
          frames: [],
        },
      },
    });
    expect(sessResp.ok()).toBeTruthy();
    const { session_id: sessionId } = await sessResp.json();

    await recordScene(
      browser,
      ownerSessionToken,
      'elena-3',
      async (page) => {
        await openSpatialCanvas(page, sessionId, 'Q3 Formalize Strategy');
        await fitCanvas(page);
        // Dismiss any provocateur nudge pills so they never block Structure Lens buttons
        await page.evaluate(() => {
          document.querySelectorAll('.spatial-nudge-dismiss').forEach((btn) => (btn as HTMLElement).click());
        });
        await page.waitForTimeout(450);
      },
      async (page, { capturePoster, cue }) => {
        cue('11:45 — Toggle Structure Lens to detect aligned brainstorm stacks automatically');
        const structBtn = page.locator('[data-role="canvas-structure-lens-btn"]');
        await Promise.all([
          page.waitForResponse((r) => r.url().includes('/structure-lens') && r.status() === 200),
          smoothClick(page, structBtn, 360),
        ]);
        const structCand = page.locator('.spatial-structure-candidate').first();
        await expect(structCand).toBeVisible({ timeout: 10000 });
        await pointAt(page, structCand, 1000);

        cue('Accept the detected stack to wrap loose stickies into a Smart Frame in one click');
        await page.evaluate(() => {
          document.querySelectorAll('.spatial-nudge-dismiss').forEach((btn) => (btn as HTMLElement).click());
        });
        await page.waitForTimeout(200);
        const acceptBtn = structCand.locator('[data-struct-action="all"]');
        await smoothClick(page, acceptBtn, 340);
        await page.waitForTimeout(600);
        await smoothClick(page, structBtn, 260);
        await page.waitForTimeout(450);

        cue('Promote a brainstorm sticky in place into a live business-planning Objective');
        const draftCard = page.locator('.spatial-node[data-node-id="draft_self_serve"]');
        const promoteBtn = draftCard.locator('.spatial-node-promote');
        await smoothClick(page, promoteBtn, 340);

        const promotePop = page.locator('.spatial-promote-popover');
        await expect(promotePop).toBeVisible({ timeout: 10000 });
        await page.waitForTimeout(700);

        // Select business-planning Objective in the type dropdown if available
        const typeSelect = promotePop.locator('select').first();
        if (await typeSelect.isVisible()) {
          const hasObjective = await typeSelect.evaluate(
            (sel: HTMLSelectElement, iri: string) =>
              Array.from(sel.options).some((o) => o.value === iri),
            `${BP_NS}Objective`,
          );
          if (hasObjective) {
            await typeSelect.selectOption(`${BP_NS}Objective`);
            await page.waitForTimeout(450);
          }
        }
        const submitPromote = promotePop.locator('button[type="submit"], .spatial-popover-btn-primary').first();
        await smoothClick(page, submitPromote, 360);
        await expect(promotePop).toBeHidden({ timeout: 12000 });
        await waitForIdle(page);
        await page.waitForTimeout(650);

        // Record promoted IRI if present
        promotedObjectiveIri = await page.evaluate(() => {
          const nodes = (window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.nodes || [];
          const found = nodes.find((n: any) => n.title === 'Enterprise Self-Serve Launch' && n.uri);
          return found ? found.uri : '';
        });

        cue('Select an untyped Annotation Arrow between RDF cards and Upgrade it to a typed RDF edge');
        await page.evaluate(() => {
          const inst = (window as any).SemPKMCanvas.getActiveInstance();
          inst.selectEdge('ann_obj_risk');
        });
        await page.waitForTimeout(550);

        const upgradePill = page.locator('.spatial-edge-upgrade-pill[data-edge-id="ann_obj_risk"]');
        await expect(upgradePill).toBeVisible({ timeout: 8000 });
        await pointAt(page, upgradePill, 750);
        await smoothClick(page, upgradePill, 320);

        const predPicker = page.locator('.spatial-predicate-popover');
        await expect(predPicker).toBeVisible({ timeout: 8000 });
        await page.waitForTimeout(650);
        await smoothClick(page, predPicker.locator('.spatial-popover-item').first(), 320);
        await expect(predPicker).toBeHidden({ timeout: 8000 });
        await waitForIdle(page);
        await page.waitForTimeout(650);

        await fitCanvas(page);
        await parkCursor(page);
        await page.waitForTimeout(450);
        await capturePoster();
        await page.evaluate(() => (window as any).SemPKMCanvas.save());
      },
    );
  });

  // ── elena-4 (13:30): Live Lenses, Kanban frames & embedded strategy matrices ──
  test('elena-4 — By Status Lens + Auto-Legend, Kanban Frame, Live Embed & Macro Clusters', async ({
    browser,
    ownerSessionToken,
    ownerRequest,
  }) => {
    const sessResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: 'Q3 Ops Cockpit',
        document: {
          nodes: [
            {
              id: BP_SEED.krBugs,
              uri: BP_SEED.krBugs,
              title: 'Reduce bugs from 50 to 10',
              typeIri: `${BP_NS}KeyResult`,
              typeLabel: 'KeyResult',
              markdown: BP_MARKDOWN[BP_SEED.krBugs],
              x: 48,
              y: 120,
              width: 264,
              height: 152,
              collapsed: false,
              shaclChips: [
                { label: 'Status', value: 'Done', path: 'status' },
                { label: 'Progress', value: '80', path: 'progress' },
              ],
            },
            {
              id: BP_SEED.krCoverage,
              uri: BP_SEED.krCoverage,
              title: 'Test coverage 60% -> 90%',
              typeIri: `${BP_NS}KeyResult`,
              typeLabel: 'KeyResult',
              markdown: BP_MARKDOWN[BP_SEED.krCoverage],
              x: 336,
              y: 120,
              width: 264,
              height: 152,
              collapsed: false,
              shaclChips: [
                { label: 'Status', value: 'In Progress', path: 'status' },
                { label: 'Progress', value: '45', path: 'progress' },
              ],
            },
            {
              id: BP_SEED.krNps,
              uri: BP_SEED.krNps,
              title: 'Raise NPS from 30 to 50',
              typeIri: `${BP_NS}KeyResult`,
              typeLabel: 'KeyResult',
              markdown: BP_MARKDOWN[BP_SEED.krNps],
              x: 336,
              y: 312,
              width: 264,
              height: 152,
              collapsed: false,
              shaclChips: [
                { label: 'Status', value: 'In Progress', path: 'status' },
                { label: 'Progress', value: '20', path: 'progress' },
              ],
            },
            {
              id: BP_SEED.riskScopeCreep,
              uri: BP_SEED.riskScopeCreep,
              title: 'Scope creep on feature set',
              typeIri: `${BP_NS}RiskItem`,
              typeLabel: 'RiskItem',
              markdown: BP_MARKDOWN[BP_SEED.riskScopeCreep],
              x: 48,
              y: 312,
              width: 264,
              height: 152,
              collapsed: false,
              shaclChips: [
                { label: 'Status', value: 'Blocked', path: 'status' },
                { label: 'Impact', value: 'High', path: 'impact' },
              ],
            },
          ],
          edges: [
            {
              id: 'e_ops_1',
              source: BP_SEED.riskScopeCreep,
              target: BP_SEED.krCoverage,
              predicate: `${DCTERMS}references`,
              label: 'affects',
              edgeKind: 'rdf-asserted',
            },
          ],
          frames: [
            {
              id: 'f_q3_exec',
              title: 'Q3 Execution Board',
              mode: 'group',
              color: 'teal',
              x: 24,
              y: 48,
              width: 720,
              height: 468,
            },
          ],
        },
      },
    });
    expect(sessResp.ok()).toBeTruthy();
    const { session_id: sessionId } = await sessResp.json();

    await recordScene(
      browser,
      ownerSessionToken,
      'elena-4',
      async (page) => {
        await openSpatialCanvas(page, sessionId, 'Q3 Ops Cockpit');
        await fitCanvas(page);
        await page.waitForTimeout(450);
      },
      async (page, { capturePoster, cue }) => {
        cue('13:30 — Toggle the By Status Lens to highlight live progress and generate an Auto-Legend');
        await smoothClick(page, page.locator('[data-role="canvas-lens-menu"]'), 340);
        const lensPop = page.locator('.spatial-lens-popover');
        await expect(lensPop).toBeVisible({ timeout: 8000 });
        await smoothClick(page, lensPop.locator('[data-toggle-lens="By Status"]'), 360);
        await expect(page.locator('[data-role="canvas-legend"]')).toBeVisible({ timeout: 8000 });
        await page.waitForTimeout(700);
        await smoothClick(page, lensPop.locator('.spatial-popover-close'), 260);

        cue('Switch the Q3 Execution Board frame to Kanban layout grouped by live Status');
        const frameLayoutBtn = page.locator('.spatial-frame[data-frame-id="f_q3_exec"] .spatial-frame-layout-btn');
        await smoothClick(page, frameLayoutBtn, 360);
        const layoutPop = page.locator('.spatial-frame-layout-popover');
        await expect(layoutPop).toBeVisible({ timeout: 8000 });
        await page.waitForTimeout(450);
        await layoutPop.locator('select[name="layout"]').selectOption('kanban');
        await page.waitForTimeout(450);
        await smoothClick(page, layoutPop.locator('button[type="submit"]'), 340);
        await expect(page.locator('.spatial-frame-kanban-cols')).toBeVisible({ timeout: 8000 });
        await page.waitForTimeout(800);

        cue('Embed a compact live Graph Stats Card right beside the Kanban board');
        await smoothClick(page, page.locator('.canvas-embed-picker-btn'), 340);
        const picker = page.locator('.canvas-embed-picker');
        await expect(picker).toBeVisible({ timeout: 8000 });
        const blocksTab = picker.locator('.canvas-embed-picker-tabs-extra button', { hasText: /Blocks/i }).first();
        await smoothClick(page, blocksTab, 320);
        await smoothClick(page, picker.locator('.canvas-embed-picker-item--block').first(), 340);
        await waitForIdle(page);
        await page.waitForTimeout(800);

        // Place the compact Graph Stats Card cleanly to the right of the Kanban frame
        await page.evaluate(() => {
          const api = (window as any).SemPKMCanvas;
          const doc = api.exportState();
          const frame = doc.frames.find((f: any) => f.id === 'f_q3_exec');
          const rightEdge = frame ? frame.x + frame.width + 48 : 888;
          const embedNode = doc.nodes.find((n: any) => n.nodeType === 'embed' || n.embedConfig || n.blockType);
          if (embedNode) {
            embedNode.x = rightEdge;
            embedNode.y = frame ? frame.y : 48;
            embedNode.width = 348;
            embedNode.height = 176;
          }
          api.importState(doc);
          const inst = api.getActiveInstance?.();
          if (inst && typeof inst.selectNode === 'function') inst.selectNode(null);
          api.save();
        });
        await fitCanvas(page);
        await dismissNudges(page);
        await parkCursor(page);
        await page.waitForTimeout(850);

        // Capture the signature Ops Cockpit poster frame (Lens + Legend + Kanban + Graph Stats + Minimap)
        await capturePoster();

        cue('Zoom to Macro Clusters to roll up dense cards by type, then return to full detail');
        await smoothClick(page, page.locator('[data-role="canvas-macro-cluster-btn"]'), 340);
        await parkCursor(page);
        await page.waitForTimeout(1300);
        await smoothClick(page, page.locator('[data-role="canvas-macro-cluster-btn"]'), 300);
        await fitCanvas(page);
        await parkCursor(page);
        await page.waitForTimeout(600);
      },
    );
  });

  // ── elena-5 (15:15): Executive review with Ink, Snapshots & Timeline ──
  test('elena-5 — Ink Highlighter, Named Snapshot, Since-Last-Visit Diff & Timeline Scrubber', async ({
    browser,
    ownerSessionToken,
    ownerRequest,
  }) => {
    const sessResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: 'Q3 Exec Review',
        document: {
          nodes: [
            {
              id: BP_SEED.objectiveQuality,
              uri: BP_SEED.objectiveQuality,
              title: 'Improve Product Quality',
              typeIri: `${BP_NS}Objective`,
              markdown: BP_MARKDOWN[BP_SEED.objectiveQuality],
              x: 72,
              y: 96,
              width: 300,
              height: 180,
              collapsed: false,
            },
            {
              id: BP_SEED.krBugs,
              uri: BP_SEED.krBugs,
              title: 'Reduce bugs from 50 to 10',
              typeIri: `${BP_NS}KeyResult`,
              markdown: BP_MARKDOWN[BP_SEED.krBugs],
              x: 504,
              y: 48,
              width: 300,
              height: 156,
              collapsed: false,
            },
            {
              id: BP_SEED.riskScopeCreep,
              uri: BP_SEED.riskScopeCreep,
              title: 'Scope creep on feature set',
              typeIri: `${BP_NS}RiskItem`,
              markdown: BP_MARKDOWN[BP_SEED.riskScopeCreep],
              x: 504,
              y: 252,
              width: 300,
              height: 168,
              collapsed: false,
            },
            {
              id: BP_SEED.swotBrand,
              uri: BP_SEED.swotBrand,
              title: 'Strong brand awareness',
              typeIri: `${BP_NS}SWOTItem`,
              markdown: BP_MARKDOWN[BP_SEED.swotBrand],
              x: 72,
              y: 324,
              width: 300,
              height: 156,
              collapsed: false,
            },
          ],
          edges: [
            {
              id: 'e_exec_1',
              source: BP_SEED.krBugs,
              target: BP_SEED.objectiveQuality,
              predicate: `${BP_NS}belongsToObjective`,
              label: 'Belongs to Objective',
              edgeKind: 'rdf-asserted',
            },
            {
              id: 'e_exec_2',
              source: BP_SEED.riskScopeCreep,
              target: BP_SEED.objectiveQuality,
              predicate: `${DCTERMS}references`,
              label: 'threatens',
              edgeKind: 'rdf-asserted',
            },
          ],
          frames: [],
        },
      },
    });
    expect(sessResp.ok()).toBeTruthy();
    const { session_id: sessionId } = await sessResp.json();

    await recordScene(
      browser,
      ownerSessionToken,
      'elena-5',
      async (page) => {
        await openSpatialCanvas(page, sessionId, 'Q3 Exec Review');
        await fitCanvas(page);
        // Record an initial visit baseline so Since-Last-Visit has a clean diff later
        await page.evaluate(async (cid: string) => {
          const api = (window as any).SemPKMCanvas;
          await api.save();
          await fetch(`/api/canvas/${encodeURIComponent(cid)}/visit`, { method: 'POST' });
        }, sessionId);
        await page.waitForTimeout(450);
      },
      async (page, { capturePoster, cue }) => {
        cue('15:15 — Toggle opt-in Ink to circle critical launch risks for executive review');
        await smoothClick(page, page.locator('[data-role="canvas-ink-btn"]'), 340);
        await expect(page.locator('.spatial-ink-toolbar')).toBeVisible({ timeout: 8000 });
        await page.waitForTimeout(450);

        // Draw crisp highlighter & pen callout strokes around Scope creep and under Objective
        await page.evaluate(() => {
          const api = (window as any).SemPKMCanvas;
          api.setInkTool('highlighter');
          // Amber highlighter underline beneath Improve Product Quality
          api.addInkStroke({
            tool: 'highlighter',
            color: '#f59e0b',
            points: [
              { x: 76, y: 288 },
              { x: 170, y: 292 },
              { x: 270, y: 287 },
              { x: 370, y: 290 },
            ],
          });
          // Coral-red circle highlight around Scope creep on feature set
          api.setInkTool('pen');
          api.addInkStroke({
            tool: 'pen',
            color: '#ef4444',
            points: [
              { x: 492, y: 244 },
              { x: 654, y: 236 },
              { x: 816, y: 248 },
              { x: 820, y: 336 },
              { x: 812, y: 430 },
              { x: 654, y: 438 },
              { x: 492, y: 428 },
              { x: 486, y: 336 },
              { x: 494, y: 246 },
            ],
          });
        });
        await page.waitForTimeout(750);

        // Close ink toolbar (strokes stay persisted on the board) and persist an op-log checkpoint
        await smoothClick(page, page.locator('[data-role="canvas-ink-btn"]'), 300);
        await page.evaluate(async () => {
          await (window as any).SemPKMCanvas.save();
        });
        await page.waitForTimeout(450);

        cue('Save a named Snapshot ("Exec Review v1") before adding post-meeting action items');
        await smoothClick(page, page.locator('[data-role="canvas-snapshots-btn"]'), 340);
        const snapPop = page.locator('.spatial-formalize-panel');
        await expect(snapPop).toBeVisible({ timeout: 8000 });
        await smoothType(page, snapPop.locator('input[name="snapName"]'), 'Exec Review v1', 32);
        await smoothClick(page, snapPop.locator('[data-snap-create-form] button[type="submit"]'), 320);
        await expect(snapPop.locator('[data-snap-restore]').first()).toBeVisible({ timeout: 10000 });
        await page.waitForTimeout(650);
        await smoothClick(page, snapPop.locator('.spatial-popover-close'), 260);

        cue('Add an executive follow-up card and toggle Highlight Since Last Visit to see what changed');
        await page.evaluate(async () => {
          const api = (window as any).SemPKMCanvas;
          const doc = api.exportState();
          doc.nodes.push({
            id: 'exec_action_1',
            storage: 'ephemeral',
            nodeType: 'sticky',
            color: 'teal',
            title: 'Exec Action: Freeze Q3 Scope',
            markdown: 'Engineering & Product sign off scope lock by Friday 17:00.',
            x: 864,
            y: 48,
            width: 288,
            height: 156,
          });
          api.importState(doc);
          await api.save();
          await api.toggleSinceLastVisit(true);
        });
        await fitCanvas(page);
        await dismissNudges(page);
        await parkCursor(page);
        // Dwell 2.8s on the NEW badge + Since Last Visit diff banner so viewers clearly read it
        await page.waitForTimeout(2800);

        cue('Open the Operation-Log Timeline to scrub how the strategy board evolved');
        await smoothClick(page, page.locator('[data-role="canvas-timeline-btn"]'), 340);
        const timelinePop = page.locator('.spatial-timeline-popover');
        await expect(timelinePop).toBeVisible({ timeout: 10000 });
        const slider = timelinePop.locator('.spatial-timeline-slider');
        await expect(slider).toBeEnabled({ timeout: 8000 });
        await parkCursor(page);
        await page.waitForTimeout(700);

        await capturePoster();

        // Scrub Timeline backwards step-by-step so future cards/ink visibly dim, then restore to present
        const maxStep = await slider.evaluate((el: HTMLInputElement) => Number(el.max || 0));
        if (maxStep > 0) {
          await pointAt(page, slider, 450);
          for (let step = maxStep - 1; step >= 0; step--) {
            await slider.evaluate((el: HTMLInputElement, val: number) => {
              el.value = String(val);
              el.dispatchEvent(new Event('input', { bubbles: true }));
            }, step);
            await page.waitForTimeout(600);
          }
          await parkCursor(page);
          await page.waitForTimeout(1100);
          for (let step = 1; step <= maxStep; step++) {
            await slider.evaluate((el: HTMLInputElement, val: number) => {
              el.value = String(val);
              el.dispatchEvent(new Event('input', { bubbles: true }));
            }, step);
            await page.waitForTimeout(550);
          }
          await parkCursor(page);
          await page.waitForTimeout(700);
        }
      },
    );
  });

  // ── elena-6 (16:45): Present the strategy trail & publish the brief ──
  test('elena-6 — Narrative Trail Presentation Player, Linearize to Markdown & Export', async ({
    browser,
    ownerSessionToken,
    ownerRequest,
  }) => {
    const thirdNodeId = promotedObjectiveIri || BP_SEED.swotBrand;
    const thirdTitle = promotedObjectiveIri ? 'Enterprise Self-Serve Launch' : 'Strong brand awareness';
    const thirdType = promotedObjectiveIri ? `${BP_NS}Objective` : `${BP_NS}SWOTItem`;

    const sessResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: 'Q3 Launch Review',
        document: {
          nodes: [
            {
              id: BP_SEED.objectiveQuality,
              uri: BP_SEED.objectiveQuality,
              title: 'Improve Product Quality',
              typeIri: `${BP_NS}Objective`,
              markdown: BP_MARKDOWN[BP_SEED.objectiveQuality],
              x: 72,
              y: 120,
              width: 300,
              height: 180,
              collapsed: false,
            },
            {
              id: BP_SEED.riskScopeCreep,
              uri: BP_SEED.riskScopeCreep,
              title: 'Scope creep on feature set',
              typeIri: `${BP_NS}RiskItem`,
              markdown: BP_MARKDOWN[BP_SEED.riskScopeCreep],
              x: 468,
              y: 120,
              width: 300,
              height: 180,
              collapsed: false,
            },
            {
              id: thirdNodeId,
              uri: thirdNodeId,
              title: thirdTitle,
              typeIri: thirdType,
              markdown:
                BP_MARKDOWN[thirdNodeId] ||
                'Enable instant workspace trial with guided onboarding for teams up to 25 seats.',
              x: 864,
              y: 120,
              width: 300,
              height: 180,
              collapsed: false,
            },
            {
              id: BP_SEED.krBugs,
              uri: BP_SEED.krBugs,
              title: 'Reduce bugs from 50 to 10',
              typeIri: `${BP_NS}KeyResult`,
              markdown: BP_MARKDOWN[BP_SEED.krBugs],
              x: 264,
              y: 360,
              width: 300,
              height: 156,
              collapsed: false,
            },
            {
              id: BP_SEED.krCoverage,
              uri: BP_SEED.krCoverage,
              title: 'Test coverage 60% -> 90%',
              typeIri: `${BP_NS}KeyResult`,
              markdown: BP_MARKDOWN[BP_SEED.krCoverage],
              x: 660,
              y: 360,
              width: 300,
              height: 156,
              collapsed: false,
            },
          ],
          edges: [
            {
              id: 'e_tr_1',
              source: BP_SEED.krBugs,
              target: BP_SEED.objectiveQuality,
              predicate: `${BP_NS}belongsToObjective`,
              label: 'Belongs to Objective',
              edgeKind: 'rdf-asserted',
            },
            {
              id: 'e_tr_2',
              source: BP_SEED.krCoverage,
              target: BP_SEED.objectiveQuality,
              predicate: `${BP_NS}belongsToObjective`,
              label: 'Belongs to Objective',
              edgeKind: 'rdf-asserted',
            },
            {
              id: 'e_tr_3',
              source: BP_SEED.riskScopeCreep,
              target: BP_SEED.objectiveQuality,
              predicate: `${DCTERMS}references`,
              label: 'threatens',
              edgeKind: 'rdf-asserted',
            },
          ],
          frames: [],
        },
      },
    });
    expect(sessResp.ok()).toBeTruthy();
    const { session_id: sessionId } = await sessResp.json();

    // Create the 3-stop Narrative Trail synced as RDF
    const trailResp = await ownerRequest.post(`${BASE_URL}/api/canvas/${sessionId}/trails`, {
      data: {
        id: 'trail_q3_launch',
        title: 'Q3 Launch Review',
        stops: [
          {
            id: 'stop_1',
            targetNodeOrFrameId: BP_SEED.objectiveQuality,
            targetType: 'node',
            viewport: { x: 0, y: 0, zoom: 1 },
            narration: '1. North Star — Improve Product Quality with measurable bug-burn and test-coverage Key Results.',
          },
          {
            id: 'stop_2',
            targetNodeOrFrameId: BP_SEED.riskScopeCreep,
            targetType: 'node',
            viewport: { x: 0, y: 0, zoom: 1 },
            narration: '2. Top Launch Risk — Guard against scope creep by locking Q3 feature freeze by Friday.',
          },
          {
            id: 'stop_3',
            targetNodeOrFrameId: thirdNodeId,
            targetType: 'node',
            viewport: { x: 0, y: 0, zoom: 1 },
            narration: '3. Strategic Advantage — Pair self-serve adoption with strong brand awareness.',
          },
        ],
      },
    });
    expect(trailResp.ok()).toBeTruthy();

    await recordScene(
      browser,
      ownerSessionToken,
      'elena-6',
      async (page) => {
        await openSpatialCanvas(page, sessionId, 'Q3 Launch Review');
        await fitCanvas(page);
        await page.waitForTimeout(550);
      },
      async (page, { capturePoster, cue }) => {
        cue('16:45 — Click a Trail Badge to launch the Narrative Presentation Player');
        const firstBadge = page.locator(`.spatial-node[data-node-id="${BP_SEED.objectiveQuality}"] .spatial-card-trail-badge`);
        await expect(firstBadge).toBeVisible({ timeout: 10000 });
        await smoothClick(page, firstBadge, 360);

        const player = page.locator('.spatial-trail-player');
        await expect(player).toBeVisible({ timeout: 8000 });
        await parkCursor(page);
        await page.waitForTimeout(1300);

        cue('Step through the Q3 Launch Review with Arrow keys — smooth pan and narration');
        await page.keyboard.press('ArrowRight');
        await page.waitForTimeout(1300);
        await page.keyboard.press('ArrowRight');
        await page.waitForTimeout(1300);
        await page.keyboard.press('Escape');
        await expect(player).toHaveCount(0);
        await fitCanvas(page);
        await page.waitForTimeout(450);

        cue('Open Formalize -> Linearize to turn the Trail into clean [[Display Label]] Markdown');
        await smoothClick(page, page.locator('[data-role="canvas-formalize-menu"]'), 340);
        const pop = page.locator('.spatial-formalize-panel');
        await expect(pop).toBeVisible({ timeout: 8000 });
        await smoothClick(page, pop.locator('[data-f-tab="linearize"]'), 320);
        await page.waitForTimeout(350);

        // Select the Q3 Launch Review trail in the Linearize source selector if present
        const srcSelect = pop.locator('[data-role="linearize-source"]');
        if (await srcSelect.isVisible()) {
          const trailOptVal = await srcSelect.evaluate((sel: HTMLSelectElement) => {
            const opt = Array.from(sel.options).find((o) => o.value.includes('trail_q3_launch') || /Q3 Launch Review/i.test(o.text));
            return opt ? opt.value : '';
          });
          if (trailOptVal) {
            await srcSelect.selectOption(trailOptVal);
          }
        }
        await smoothClick(page, pop.locator('[data-f-op="runLinearize"]'), 340);
        await page.waitForFunction(
          () => {
            const ta = document.querySelector('[data-role="linearize-output"]') as HTMLTextAreaElement | null;
            return Boolean(ta && ta.value && ta.value.length > 20);
          },
          undefined,
          { timeout: 10000 },
        );
        const linearizedMd = await pop.locator('[data-role="linearize-output"]').inputValue();
        expect(linearizedMd).toContain('[[');
        expect(linearizedMd).not.toContain('urn:sempkm:');
        await page.evaluate(() => {
          const inst = (window as any).SemPKMCanvas?.getActiveInstance?.();
          if (inst && typeof inst.selectNode === 'function') inst.selectNode(null);
        });
        await dismissNudges(page);
        await parkCursor(page);
        await page.waitForTimeout(750);

        await capturePoster();

        cue('Save the linearized brief as a Draft Note, or export as SVG, PNG, or .canvas');
        await smoothClick(page, pop.locator('[data-f-op="saveLinearizeNote"]'), 340);
        await page.waitForTimeout(950);
        await smoothClick(page, pop.locator('.spatial-popover-close'), 260);
        await page.waitForTimeout(350);

        await smoothClick(page, page.locator('[data-role="canvas-export-menu"]'), 340);
        const exportPop = page.locator('.spatial-export-popover');
        await expect(exportPop).toBeVisible({ timeout: 8000 });
        await page.waitForTimeout(650);
        await smoothClick(page, exportPop.locator('[data-export-op="svg"]'), 320);
        await parkCursor(page);
        await page.waitForTimeout(1100);
      },
    );
  });
});
