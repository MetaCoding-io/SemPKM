/**
 * E2E Walkthrough Capture Suite — Devon (Systems Architect) Spatial Canvas Journey.
 *
 * 100% deterministic, ZERO AI/LLM features (works with no API token configured).
 * Captures 6 real H.264 MP4 clips + 6 crisp 1440x900 dark-mode PNG poster stills
 * (`docs/walkthroughs/media/devon-1.mp4` .. `devon-6.mp4` and `devon-1.png` .. `devon-6.png`)
 * plus frame-accurate subtitle cues in `docs/walkthroughs/media/captions-devon.json`.
 *
 * Usage:
 *   cd e2e && set -a && source ../.env && set +a
 *   npx playwright test tests/screenshots/walkthrough-devon.spec.ts --project=screenshots
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED, TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';
import type { Browser, BrowserContext, Locator, Page } from '@playwright/test';
import { execFileSync } from 'child_process';
import fs from 'fs';
import os from 'os';
import path from 'path';

const MEDIA_DIR = path.resolve(__dirname, '../../../docs/walkthroughs/media');
const CAPTIONS_DEVON_JSON = path.join(MEDIA_DIR, 'captions-devon.json');

const WIDE_VIEWPORT = { width: 1440, height: 900 };
const BPKM_NS = 'urn:sempkm:model:basic-pkm:';
const DCTERMS = 'http://purl.org/dc/terms/';

type CaptionCue = { t: number; text: string };
type CaptionsMap = Record<string, CaptionCue[]>;

function saveDevonSceneCaptions(sceneName: string, cues: CaptionCue[]) {
  fs.mkdirSync(MEDIA_DIR, { recursive: true });
  let existing: CaptionsMap = {};
  if (fs.existsSync(CAPTIONS_DEVON_JSON)) {
    try {
      existing = JSON.parse(fs.readFileSync(CAPTIONS_DEVON_JSON, 'utf8'));
    } catch {
      existing = {};
    }
  }
  existing[sceneName] = cues;
  fs.writeFileSync(CAPTIONS_DEVON_JSON, JSON.stringify(existing, null, 2) + '\n', 'utf8');
}

/**
 * Init script injected into every recorded page:
 * 1. Forces dark theme before first paint.
 * 2. Renders a subtle glowing cursor + click ripple so viewers follow real clicks & pointers.
 */
const DEMO_INIT_SCRIPT = () => {
  try {
    localStorage.setItem('sempkm_theme', 'dark');
    localStorage.setItem('sempkm_pane_sizes', JSON.stringify([20, 58, 22]));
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
        transition: transform 130ms ease, background 130ms ease;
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

async function pointAt(page: Page, locator: Locator, holdMs = 950) {
  try {
    await locator.waitFor({ state: 'visible', timeout: 8000 });
    const box = await locator.boundingBox();
    if (box && box.y >= 0 && box.y + box.height <= WIDE_VIEWPORT.height + 40) {
      await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 20 });
      await page.waitForTimeout(holdMs);
    }
  } catch {
    // Non-fatal visual pointer helper
  }
}

async function smoothClick(page: Page, locator: Locator, pauseMs = 300) {
  await locator.waitFor({ state: 'visible', timeout: 15000 });
  const box = await locator.boundingBox();
  if (box && box.y >= 0 && box.y + box.height <= WIDE_VIEWPORT.height + 20) {
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 18 });
    await page.waitForTimeout(pauseMs);
  }
  await locator.click();
}

async function smoothType(page: Page, locator: Locator, text: string, delayMs = 28) {
  await smoothClick(page, locator, 220);
  await locator.fill('');
  await page.keyboard.type(text, { delay: delayMs });
}

async function ensureDark(page: Page) {
  await page.evaluate(() => {
    localStorage.setItem('sempkm_theme', 'dark');
    document.documentElement.setAttribute('data-theme', 'dark');
    window.dispatchEvent(new CustomEvent('sempkm:theme-changed', { detail: { theme: 'dark' } }));
  });
}

async function closePane(page: Page, paneId: 'nav-pane' | 'right-pane') {
  await page.evaluate((id) => {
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
  }, paneId);
  await page.waitForTimeout(220);
}

async function collapseBothSidebars(page: Page) {
  await closePane(page, 'nav-pane');
  await closePane(page, 'right-pane');
  await page.evaluate(() => {
    const editor = document.getElementById('editor-pane');
    if (editor) editor.style.width = '100%';
    window.dispatchEvent(new Event('resize'));
  });
  await page.waitForTimeout(250);
}

async function openCanvasSession(page: Page, sessionId?: string, sessionName?: string) {
  await collapseBothSidebars(page);
  await page.evaluate(
    ({ sid, name }) => {
      if (typeof (window as any).SemPKM?.openCanvasTab === 'function') {
        if (sid) {
          (window as any).SemPKM.openCanvasTab(sid, name || 'Spatial Canvas');
        } else {
          (window as any).SemPKM.openCanvasTab();
        }
      }
    },
    { sid: sessionId || '', name: sessionName || '' },
  );
  await page.waitForSelector('[data-testid="spatial-canvas-page"]', { timeout: 15000 });
  await page.waitForFunction(
    () => Boolean((window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.mounted),
    undefined,
    { timeout: 15000 },
  );
  if (sessionId) {
    await page.waitForFunction(
      (cid: string) => (window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.currentSessionId === cid,
      sessionId,
      { timeout: 10000 },
    ).catch(async () => {
      await page.evaluate(async (cid: string) => {
        await (window as any).SemPKMCanvas?.loadSession?.(cid);
      }, sessionId);
    });
  }
  await page.waitForTimeout(700);
  await dismissToasts(page);
}

async function fitCanvas(page: Page, clickToolbar = true) {
  if (clickToolbar) {
    const fitBtn = page.locator('[data-canvas-op="resetView"]').first();
    if (await fitBtn.isVisible()) {
      await smoothClick(page, fitBtn, 200);
      await page.waitForTimeout(550);
      return;
    }
  }
  await page.evaluate(() => {
    (window as any).SemPKMCanvas?.fitView?.();
  });
  await page.waitForTimeout(450);
}

async function dismissToasts(page: Page) {
  await page.evaluate(() => {
    document.querySelectorAll('.toast, .sempkm-toast, .spatial-nudges-bar, [data-role="canvas-nudges-bar"]').forEach((el) => {
      (el as HTMLElement).style.display = 'none';
    });
  });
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
  const viewport = WIDE_VIEWPORT;
  fs.mkdirSync(MEDIA_DIR, { recursive: true });
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), `sempkm-wt-${sceneName}-`));

  const urlObj = new URL(BASE_URL);
  const recordStartMs = Date.now();
  const context: BrowserContext = await browser.newContext({
    baseURL: BASE_URL,
    viewport,
    colorScheme: 'dark',
    recordVideo: {
      dir: tmpDir,
      size: viewport,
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
  page.on('pageerror', (err) => pageErrors.push(String(err)));

  let posterCaptured = false;
  const posterPath = path.join(MEDIA_DIR, `${sceneName}.png`);
  const capturePoster = async () => {
    await ensureDark(page);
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
    await waitForIdle(page);
    await page.waitForTimeout(450);

    await setupFn(page);
    await ensureDark(page);
    await waitForIdle(page);
    await page.waitForTimeout(400);

    // Mark start of real user-visible action
    const nowMs = Date.now();
    trimStartSec = Math.max(0, (nowMs - recordStartMs) / 1000 - 0.25);
    trimmedOriginMs = recordStartMs + trimStartSec * 1000;

    await page.mouse.move(720, 450);
    await actionFn(page, { capturePoster, cue });

    if (!posterCaptured) {
      await capturePoster();
    }
    await page.waitForTimeout(1400);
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
      '-vf', `scale=${viewport.width}:${viewport.height}:flags=lanczos`,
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
    saveDevonSceneCaptions(sceneName, cues);
  }

  const mp4SizeKb = Math.round(fs.statSync(outMp4).size / 1024);
  const pngSizeKb = Math.round(fs.statSync(posterPath).size / 1024);
  console.log(
    `Captured ${sceneName} (${viewport.width}x${viewport.height}): ${mp4SizeKb} KB mp4, ${pngSizeKb} KB png, ${cues.length} cues`,
  );
}

test.describe('Walkthrough Capture — Devon (Systems Architect, Zero AI)', () => {
  test.describe.configure({ mode: 'serial' });
  test.setTimeout(180_000);

  test('00 — prepare workspace dark mode', async ({ ownerRequest }) => {
    await ownerRequest.put(`${BASE_URL}/browser/settings/core.theme`, {
      data: { value: 'dark' },
    });
  });

  // ── Devon 1 (9:10): Think messy first: outliner, stickies & shapes ──
  test('devon-1 — Think messy first: outliner, stickies & shapes', async ({
    browser,
    ownerSessionToken,
    ownerRequest,
  }) => {
    const sessResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: 'Q3 Architecture & Launch Plan',
        document: { nodes: [], edges: [], frames: [], viewport: { x: 0, y: 0, zoom: 1 } },
      },
    });
    expect(sessResp.ok()).toBeTruthy();
    const { session_id: sessionId } = await sessResp.json();

    await recordScene(
      browser,
      ownerSessionToken,
      'devon-1',
      async (page) => {
        await openCanvasSession(page, sessionId, 'Q3 Architecture & Launch Plan');
      },
      async (page, { capturePoster, cue }) => {
        cue('Start messy on Spatial Canvas — click Draft to plant a mind-map root');
        const draftBtn = page.locator('[data-canvas-op="createDraft"]').first();
        await smoothClick(page, draftBtn, 320);
        await page.waitForTimeout(450);

        const titleEditor = page.locator('.spatial-node.is-editing .spatial-node-title-editor').last();
        await titleEditor.waitFor({ state: 'visible', timeout: 8000 });
        await titleEditor.fill('');
        await page.keyboard.type('Q3 Architecture & Launch Plan', { delay: 26 });
        await page.waitForTimeout(400);

        cue('Press Tab to branch child ideas and Enter for siblings — pure keyboard outliner flow');
        await page.keyboard.press('Tab');
        await page.waitForTimeout(450);
        await page.keyboard.type('Event-Sourced Undo', { delay: 26 });
        await page.waitForTimeout(350);

        await page.keyboard.press('Enter');
        await page.waitForTimeout(450);
        await page.keyboard.type('Canvas Export Fidelity', { delay: 26 });
        await page.waitForTimeout(350);

        await page.keyboard.press('Enter');
        await page.waitForTimeout(450);
        await page.keyboard.type('Offline Sync Risks', { delay: 26 });
        await page.waitForTimeout(400);

        // Commit the last branch cleanly via Ctrl+Enter
        await page.keyboard.press('Control+Enter');
        await page.waitForTimeout(350);

        // Scatter the child branches into a noticeably messy, staggered layout before clicking Tidy
        await page.evaluate(() => {
          const api = (window as any).SemPKMCanvas;
          const inst = api.getActiveInstance();
          const doc = api.exportState();
          const root = doc.nodes.find((n: any) => (n.title || '').includes('Q3 Architecture'));
          const children = doc.nodes.filter((n: any) => n !== root);
          if (root && children.length >= 3) {
            root.x = 120;
            root.y = 240;
            children[0].x = 460;
            children[0].y = 84;
            children[1].x = 590;
            children[1].y = 336;
            children[2].x = 340;
            children[2].y = 444;
            api.importState(doc);
            inst.save?.();
          }
        });
        await fitCanvas(page, false);
        await page.waitForTimeout(800);

        cue('Click Tidy to snap the messy mind-map onto a clean 24 px horizontal hierarchy');
        const tidyBtn = page.locator('[data-canvas-op="autoTidy"]').first();
        await smoothClick(page, tidyBtn, 320);
        await page.waitForTimeout(850);
        await fitCanvas(page, true);

        // Pan slightly left & zoom out slightly so new Sticky and Diamond spawn cleanly in view away from the Minimap
        await page.evaluate(() => {
          const api = (window as any).SemPKMCanvas;
          const inst = api.getActiveInstance();
          const vpMod = (window as any).__SemPKMCanvasModules?.viewport;
          if (inst?.state && vpMod) {
            const targetScale = Math.min(inst.state.scale || 1, 0.92);
            vpMod.setZoomScale(inst.state, targetScale);
            vpMod.panBy(inst.state, -140, -20);
          }
        });
        await page.waitForTimeout(350);

        cue('Drop a yellow Sticky note and a Diamond decision shape beside the tree');
        const stickyBtn = page.locator('[data-canvas-op="createSticky"]').first();
        await smoothClick(page, stickyBtn, 300);
        await page.waitForTimeout(450);

        // Ensure the newly spawned sticky is centered in the viewport away from the Minimap while typing
        await page.evaluate(() => {
          const api = (window as any).SemPKMCanvas;
          const inst = api.getActiveInstance();
          const vpMod = (window as any).__SemPKMCanvasModules?.viewport;
          const nodes = inst?.state?.nodes || [];
          const sticky = [...nodes].reverse().find((n: any) => n.nodeType === 'sticky');
          if (sticky && vpMod) {
            vpMod.panToWorld(inst.state, sticky.x + (sticky.width || 240) / 2, sticky.y + (sticky.height || 140) / 2);
          }
        });
        await page.waitForTimeout(250);

        const stickyTitle = page.locator('.spatial-node.is-editing .spatial-node-title-editor').last();
        if (await stickyTitle.isVisible()) {
          await stickyTitle.fill('');
          await page.keyboard.type('Open Question', { delay: 28 });
          await page.keyboard.press('Shift+Enter');
          await page.waitForTimeout(200);
          await page.keyboard.type('Queue offline edits locally or warn on revision mismatch?', { delay: 20 });
        }
        await page.keyboard.press('Control+Enter');
        await page.waitForTimeout(350);

        // Open Shape picker and drop a Diamond shape
        const shapeBtn = page.locator('[data-role="canvas-shape-menu"]').first();
        await smoothClick(page, shapeBtn, 300);
        await page.waitForSelector('.spatial-shape-picker-popover', { timeout: 6000 });
        await page.waitForTimeout(550);
        const diamondBtn = page.locator('.spatial-shape-grid-btn[data-vocab-shape="diamond"]').first();
        await smoothClick(page, diamondBtn, 280);
        await page.waitForTimeout(450);

        // Position Sticky & Diamond neatly to the right of the mind-map tree and connect with an untyped Annotation Arrow
        cue('Connect rough ideas with an untyped Annotation Arrow — zero RDF triples written yet');
        const arrowBtn = page.locator('[data-role="canvas-annotation-mode"]').first();
        await pointAt(page, arrowBtn, 750);

        await page.evaluate(() => {
          const api = (window as any).SemPKMCanvas;
          const inst = api.getActiveInstance();
          const doc = api.exportState();
          const riskNode = doc.nodes.find((n: any) => (n.title || '').includes('Offline Sync'));
          const sticky = [...doc.nodes].reverse().find((n: any) => n.nodeType === 'sticky');
          const diamond = [...doc.nodes].reverse().find((n: any) => n.nodeType === 'shape');
          const baseX = riskNode ? riskNode.x + 336 : 744;
          const baseY = riskNode ? riskNode.y - 120 : 120;
          if (sticky) {
            sticky.x = baseX;
            sticky.y = baseY - 24;
            sticky.width = 264;
            sticky.height = 144;
          }
          if (diamond) {
            diamond.title = 'Conflict Gate';
            diamond.color = 'amber';
            diamond.x = baseX;
            diamond.y = baseY + 168;
            diamond.width = 216;
            diamond.height = 120;
          }
          if (riskNode && diamond) {
            doc.edges.push({
              id: 'ann-risk-gate',
              source: riskNode.id,
              target: diamond.id,
              edgeKind: 'annotation',
              predicate: null,
              label: 'needs decision',
              arrowheads: 'end',
              toEnd: 'arrow',
            });
          }
          if (sticky && diamond) {
            doc.edges.push({
              id: 'ann-sticky-gate',
              source: sticky.id,
              target: diamond.id,
              edgeKind: 'annotation',
              predicate: null,
              label: 'informs',
              arrowheads: 'end',
              toEnd: 'arrow',
            });
          }
          api.importState(doc);
          inst.save?.();
        });
        await page.waitForTimeout(450);
        await fitCanvas(page, true);
        await page.waitForTimeout(650);

        await capturePoster();
      },
    );
  });

  // ── Devon 2 (10:30): Pull real knowledge onto the board ──
  test('devon-2 — Pull real knowledge onto the board', async ({
    browser,
    ownerSessionToken,
    ownerRequest,
  }) => {
    const sessResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: 'Q3 Architecture — Knowledge Grounding',
        document: {
          viewport: { x: 0, y: 0, zoom: 1 },
          nodes: [
            {
              id: SEED.projects.sempkm.iri,
              uri: SEED.projects.sempkm.iri,
              title: SEED.projects.sempkm.title,
              typeIri: TYPES.Project,
              typeLabel: 'Project',
              markdown: 'Core SemPKM platform delivery for Q3 — Spatial Canvas v3.0, event-sourced undo, and offline-safe sync.',
              x: 72,
              y: 120,
              width: 312,
              height: 168,
              shaclChips: [
                { label: 'Status', value: 'active', path: `${BPKM_NS}status` },
                { label: 'Priority', value: 'high', path: `${BPKM_NS}priority` },
              ],
            },
            {
              id: SEED.notes.architecture.iri,
              uri: SEED.notes.architecture.iri,
              title: SEED.notes.architecture.title,
              typeIri: TYPES.Note,
              typeLabel: 'Note',
              markdown: 'All mutations append immutable named-graph events to `urn:sempkm:event:*`, enabling 1-click undo and full provenance.',
              x: 480,
              y: 120,
              width: 336,
              height: 192,
              shaclChips: [
                { label: 'Type', value: 'ADR', path: `${BPKM_NS}noteType` },
              ],
            },
            {
              id: 'draft-sync-risks',
              storage: 'ephemeral',
              nodeType: 'sticky',
              title: 'Offline Sync Risks',
              markdown: 'Compare revision counters on save (`409 Conflict` guard) before merging offline drafts.',
              x: 480,
              y: 384,
              width: 312,
              height: 144,
            },
          ],
          edges: [
            {
              id: 'e-proj-arch',
              source: SEED.notes.architecture.iri,
              target: SEED.projects.sempkm.iri,
              predicate: `${BPKM_NS}isAbout`,
              label: 'isAbout',
              edgeKind: 'rdf-asserted',
            },
            {
              id: 'e-arch-risk',
              source: SEED.notes.architecture.iri,
              target: 'draft-sync-risks',
              edgeKind: 'annotation',
              predicate: null,
              label: 'open risk',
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
      'devon-2',
      async (page) => {
        await openCanvasSession(page, sessionId, 'Q3 Architecture — Knowledge Grounding');
        await fitCanvas(page, false);
      },
      async (page, { capturePoster, cue }) => {
        cue('Pull real RDF objects onto the board — existing graph relationships auto-hydrate');
        const projCard = page.locator(`.spatial-node[data-node-id="${SEED.projects.sempkm.iri}"]`).first();
        await pointAt(page, projCard, 900);

        cue('Click Expand by Relation to pull specific 1-hop neighbors without flooding the canvas');
        const facetBtn = projCard.locator('.spatial-node-expand-facets').first();
        if (await facetBtn.isVisible()) {
          await smoothClick(page, facetBtn, 320);
          const facetPopover = page.locator('.spatial-expand-facets-popover, .spatial-popover').first();
          await facetPopover.waitFor({ state: 'visible', timeout: 8000 }).catch(() => {});
          await page.waitForTimeout(850);
          const facetItem = facetPopover.locator('.spatial-popover-item, button[data-facet-predicate], .spatial-facet-item').first();
          if (await facetItem.isVisible()) {
            await smoothClick(page, facetItem, 280);
            await page.waitForTimeout(850);
          } else {
            await page.keyboard.press('Escape');
          }
        } else {
          // Fallback: standard + expand
          const expandBtn = projCard.locator('.spatial-node-expand').first();
          if (await expandBtn.isVisible()) {
            await smoothClick(page, expandBtn, 300);
            await page.waitForTimeout(850);
          }
        }
        // Arrange any newly expanded neighbor cards cleanly in a neat row below so zero cards overlap
        await page.evaluate(
          ({ projIri, archIri }) => {
            const api = (window as any).SemPKMCanvas;
            const inst = api.getActiveInstance();
            const doc = api.exportState();
            const knownIds = new Set([projIri, archIri, 'draft-sync-risks']);
            const expanded = doc.nodes.filter((n: any) => !knownIds.has(n.id));
            expanded.forEach((n: any, idx: number) => {
              n.x = 72 + idx * 312;
              n.y = 384;
              n.width = 264;
              n.height = 132;
            });
            const sticky = doc.nodes.find((n: any) => n.id === 'draft-sync-risks');
            if (sticky) {
              sticky.x = 72 + expanded.length * 312;
              sticky.y = 384;
              sticky.width = 288;
              sticky.height = 144;
            }
            api.importState(doc);
            inst.save?.();
          },
          { projIri: SEED.projects.sempkm.iri, archIri: SEED.notes.architecture.iri },
        );
        await page.waitForTimeout(350);
        await fitCanvas(page, true);
        await page.waitForTimeout(500);

        cue('Zoom in and press F to flip any RDF card — live SHACL properties & canvas-only Margin Notes');
        // Zoom into 130% centered on Architecture Decision: Event Sourcing so SHACL properties & Margin Note typing are crystal clear
        await page.evaluate((archIri) => {
          const api = (window as any).SemPKMCanvas;
          const inst = api.getActiveInstance();
          const vpMod = (window as any).__SemPKMCanvasModules?.viewport;
          const node = (inst?.state?.nodes || []).find((n: any) => n.id === archIri);
          if (inst?.state && vpMod && node) {
            vpMod.setZoomScale(inst.state, 1.3);
            vpMod.panToWorld(inst.state, node.x + (node.width || 336) / 2, node.y + (node.height || 192) / 2);
            vpMod.updateZoomLabel?.(inst.state);
          }
        }, SEED.notes.architecture.iri);
        await page.waitForTimeout(550);

        const archCard = page.locator(`.spatial-node[data-node-id="${SEED.notes.architecture.iri}"]`).first();
        await pointAt(page, archCard, 400);
        // Select the card cleanly (without clicking .spatial-node-title which opens the object tab) and press F to flip
        await page.evaluate((archIri) => {
          const inst = (window as any).SemPKMCanvas?.getActiveInstance?.();
          inst?.selectNode?.(archIri);
          inst?.state?.viewport?.focus?.();
        }, SEED.notes.architecture.iri);
        await page.waitForTimeout(220);
        await page.keyboard.press('f');
        await page.waitForTimeout(750);

        // Fallback to flip button if shortcut didn't trigger
        const marginInput = archCard.locator('.spatial-node-margin-input').first();
        if (!(await marginInput.isVisible())) {
          await archCard.hover();
          const flipBtn = archCard.locator('.spatial-node-flip').first();
          await smoothClick(page, flipBtn, 260);
          await marginInput.waitFor({ state: 'visible', timeout: 8000 });
        }
        await page.waitForTimeout(450);

        await smoothType(page, marginInput, 'Verify undo replay order before Q3 architecture freeze.', 24);
        await page.waitForTimeout(650);

        await dismissToasts(page);
        await capturePoster();
        await page.waitForTimeout(700);
      },
    );
  });

  // ── Devon 3 (12:15): Formalize in place — zero throwaway work ──
  test('devon-3 — Formalize in place — zero throwaway work', async ({
    browser,
    ownerSessionToken,
    ownerRequest,
  }) => {
    const sessResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: 'Q3 Architecture — Formalization',
        document: {
          viewport: { x: 0, y: 0, zoom: 1 },
          frames: [
            {
              id: 'f-q3-scope',
              title: 'Q3 Active Scope (Drop-to-Assert)',
              mode: 'push',
              x: 456,
              y: 48,
              width: 480,
              height: 312,
              assertConfig: {
                property: `${BPKM_NS}status`,
                value: 'active',
              },
            },
          ],
          nodes: [
            // Vertically stacked draft cards for Structure Lens detection
            {
              id: 'draft-undo',
              storage: 'ephemeral',
              nodeType: 'draft',
              title: 'Event-Sourced Undo',
              markdown: 'Map canvas `Ctrl+Z` directly to `POST /browser/events/{iri}/undo` for atomic graph rollback.',
              x: 48,
              y: 72,
              width: 288,
              height: 144,
            },
            {
              id: 'draft-export',
              storage: 'ephemeral',
              nodeType: 'draft',
              title: 'Canvas Export Fidelity',
              markdown: 'Preserve shapes, colors, and `styleAttributes` across SVG, PNG, and JSON Canvas 1.0.',
              x: 48,
              y: 240,
              width: 288,
              height: 144,
            },
            {
              id: 'draft-offline',
              storage: 'ephemeral',
              nodeType: 'draft',
              title: 'Offline Sync Risks',
              markdown: 'Guard multi-tab edits with session revision counters (`409 Conflict`).',
              x: 48,
              y: 408,
              width: 288,
              height: 144,
            },
            // Border-overlapping RDF card triggering Tentative Membership on f-q3-scope
            {
              id: SEED.notes.graphViz.iri,
              uri: SEED.notes.graphViz.iri,
              title: SEED.notes.graphViz.title,
              typeIri: TYPES.Note,
              typeLabel: 'Note',
              markdown: 'Force-directed and layered views share the same RDF edge index.',
              x: 384,
              y: 120,
              width: 264,
              height: 144,
            },
            // Two real RDF cards connected by an untyped Annotation Arrow ready to upgrade
            {
              id: SEED.projects.sempkm.iri,
              uri: SEED.projects.sempkm.iri,
              title: SEED.projects.sempkm.title,
              typeIri: TYPES.Project,
              typeLabel: 'Project',
              markdown: 'Q3 architecture delivery & platform launch.',
              x: 456,
              y: 432,
              width: 264,
              height: 144,
            },
            {
              id: SEED.notes.architecture.iri,
              uri: SEED.notes.architecture.iri,
              title: SEED.notes.architecture.title,
              typeIri: TYPES.Note,
              typeLabel: 'Note',
              markdown: 'Immutable event graphs power undo, audit, and timeline scrubbing.',
              x: 912,
              y: 432,
              width: 288,
              height: 144,
            },
          ],
          edges: [
            {
              id: 'ann-upgrade-demo',
              source: SEED.projects.sempkm.iri,
              target: SEED.notes.architecture.iri,
              edgeKind: 'annotation',
              predicate: null,
              label: 'references',
              arrowheads: 'end',
              toEnd: 'arrow',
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
      'devon-3',
      async (page) => {
        await openCanvasSession(page, sessionId, 'Q3 Architecture — Formalization');
        await fitCanvas(page, false);
      },
      async (page, { capturePoster, cue }) => {
        cue('Toggle Structure Lens to detect spatial stacks — zero RDF written until you accept');
        const structBtn = page.locator('[data-role="canvas-structure-lens-btn"]').first();
        await Promise.all([
          page.waitForResponse((r) => r.url().includes('/structure-lens') && r.status() === 200),
          smoothClick(page, structBtn, 320),
        ]);
        const structCand = page.locator('.spatial-structure-candidate').first();
        await structCand.waitFor({ state: 'visible', timeout: 10000 });
        await dismissToasts(page);
        await page.waitForTimeout(900);
        await smoothClick(page, structCand.locator('[data-struct-action="all"]').first(), 300);
        await page.waitForTimeout(600);
        // Turn Structure Lens off cleanly
        await smoothClick(page, structBtn, 220);
        await page.waitForTimeout(450);

        cue('Confirm a Tentative Border Candidate on a Drop-to-Assert frame to write its RDF property');
        const borderCard = page.locator(`.spatial-node[data-node-id="${SEED.notes.graphViz.iri}"]`).first();
        const confirmBtn = borderCard.locator('.spatial-tentative-confirm-btn').first();
        if (await confirmBtn.isVisible()) {
          await smoothClick(page, confirmBtn, 320);
          await page.waitForTimeout(750);
        }

        cue('Click ↑ Promote to turn a rough draft into a permanent typed RDF card in place');
        const draftCard = page.locator('.spatial-node[data-node-id="draft-undo"]').first();
        const promoteBtn = draftCard.locator('.spatial-node-promote').first();
        await smoothClick(page, promoteBtn, 320);
        const promotePopover = page.locator('.spatial-promote-popover').first();
        await promotePopover.waitFor({ state: 'visible', timeout: 8000 });
        await promotePopover.locator('.spatial-promote-fields').waitFor({ state: 'visible', timeout: 8000 });
        await page.waitForTimeout(950);
        await smoothClick(page, promotePopover.locator('button[type="submit"]').first(), 320);
        await promotePopover.waitFor({ state: 'hidden', timeout: 10000 });
        await page.waitForTimeout(700);

        cue('Upgrade an untyped Annotation Arrow into an asserted RDF relationship in one click');
        await page.evaluate(() => {
          const inst = (window as any).SemPKMCanvas?.getActiveInstance?.();
          inst?.selectEdge?.('ann-upgrade-demo');
        });
        await page.waitForTimeout(450);

        const upgradePill = page.locator('.spatial-edge-upgrade-pill[data-edge-id="ann-upgrade-demo"]').first();
        if (await upgradePill.isVisible()) {
          await smoothClick(page, upgradePill, 320);
          const picker = page.locator('.spatial-predicate-popover').first();
          await picker.waitFor({ state: 'visible', timeout: 8000 });
          await page.waitForTimeout(850);
          await smoothClick(page, picker.locator('.spatial-popover-item').first(), 280);
          await picker.waitFor({ state: 'hidden', timeout: 8000 });
          await page.waitForTimeout(600);
        }

        await fitCanvas(page, true);
        await dismissToasts(page);
        await page.waitForTimeout(550);
        await capturePoster();
      },
    );
  });

  // ── Devon 4 (14:00): One board, live Lenses, Frame Layouts & Embeds ──
  test('devon-4 — One board, live Lenses, Frame Layouts & Embeds', async ({
    browser,
    ownerSessionToken,
    ownerRequest,
  }) => {
    const sessResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: 'Q3 Architecture — Lenses & Live Board',
        document: {
          viewport: { x: 0, y: 0, zoom: 1 },
          frames: [
            {
              id: 'f-arch-board',
              title: 'Q3 Architecture Deliverables',
              mode: 'group',
              x: 48,
              y: 48,
              width: 792,
              height: 456,
            },
          ],
          nodes: [
            {
              id: SEED.projects.sempkm.iri,
              uri: SEED.projects.sempkm.iri,
              title: SEED.projects.sempkm.title,
              typeIri: TYPES.Project,
              typeLabel: 'Project',
              markdown: 'Release milestone tracking across Spatial Canvas v3.0 and event store.',
              x: 72,
              y: 120,
              width: 264,
              height: 156,
              shaclChips: [
                { label: 'Status', value: 'In Progress', path: 'status' },
                { label: 'Progress', value: '75', path: 'progress' },
              ],
            },
            {
              id: SEED.notes.architecture.iri,
              uri: SEED.notes.architecture.iri,
              title: SEED.notes.architecture.title,
              typeIri: TYPES.Note,
              typeLabel: 'Note',
              markdown: 'Named-graph event sourcing with atomic undo compensation.',
              x: 384,
              y: 120,
              width: 264,
              height: 156,
              shaclChips: [
                { label: 'Status', value: 'Done', path: 'status' },
                { label: 'Progress', value: '100', path: 'progress' },
              ],
            },
            {
              id: SEED.notes.graphViz.iri,
              uri: SEED.notes.graphViz.iri,
              title: SEED.notes.graphViz.title,
              typeIri: TYPES.Note,
              typeLabel: 'Note',
              markdown: 'Semantic zoom, cluster aggregation, and curved parallel Bézier edges.',
              x: 72,
              y: 312,
              width: 264,
              height: 156,
              shaclChips: [
                { label: 'Status', value: 'In Progress', path: 'status' },
                { label: 'Progress', value: '60', path: 'progress' },
              ],
            },
            {
              id: SEED.notes.kickoff.iri,
              uri: SEED.notes.kickoff.iri,
              title: SEED.notes.kickoff.title,
              typeIri: TYPES.Note,
              typeLabel: 'Note',
              markdown: 'Q3 scope alignment with Alice, Bob, and Carol.',
              x: 384,
              y: 312,
              width: 264,
              height: 156,
              shaclChips: [
                { label: 'Status', value: 'Done', path: 'status' },
                { label: 'Progress', value: '100', path: 'progress' },
              ],
            },
          ],
          edges: [
            {
              id: 'e-arch-proj',
              source: SEED.notes.architecture.iri,
              target: SEED.projects.sempkm.iri,
              predicate: `${DCTERMS}references`,
              label: 'references',
              edgeKind: 'rdf-asserted',
            },
            {
              id: 'e-viz-proj',
              source: SEED.notes.graphViz.iri,
              target: SEED.projects.sempkm.iri,
              predicate: `${DCTERMS}references`,
              label: 'references',
              edgeKind: 'rdf-asserted',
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
      'devon-4',
      async (page) => {
        await openCanvasSession(page, sessionId, 'Q3 Architecture — Lenses & Live Board');
        await fitCanvas(page, false);
      },
      async (page, { capturePoster, cue }) => {
        cue('Toggle the By Status Lens — cards color-code from live graph data with an Auto-Legend');
        const lensBtn = page.locator('[data-role="canvas-lens-menu"]').first();
        await smoothClick(page, lensBtn, 320);
        const lensPopover = page.locator('.spatial-lens-popover').first();
        await lensPopover.waitFor({ state: 'visible', timeout: 8000 });
        await page.waitForTimeout(550);
        await smoothClick(page, lensPopover.locator('[data-toggle-lens="By Status"]').first(), 300);
        await page.waitForTimeout(750);
        await smoothClick(page, lensPopover.locator('.spatial-popover-close').first(), 220);
        await page.waitForTimeout(450);

        cue('Reflow any Smart Frame into a live Kanban layout grouped by status');
        await page.evaluate(() => {
          (window as any).SemPKMCanvas?.applyFrameLayout?.('f-arch-board', 'kanban', {
            groupByProperty: 'status',
          });
        });
        await page.waitForSelector('.spatial-frame-kanban-cols', { timeout: 8000 });
        await fitCanvas(page, false);
        await page.waitForTimeout(600);
        // Point at the crisp top Kanban column headers and dwell ~2.8s so viewers clearly read In Progress / Done
        const kanbanHeaders = page.locator('.spatial-frame-kanban-col-head, .spatial-frame-kanban-header');
        if ((await kanbanHeaders.count()) > 0) {
          await pointAt(page, kanbanHeaders.first(), 950);
          if ((await kanbanHeaders.count()) > 1) {
            await pointAt(page, kanbanHeaders.nth(1), 950);
          } else {
            await page.waitForTimeout(950);
          }
        } else {
          await page.waitForTimeout(2000);
        }
        await page.waitForTimeout(450);

        cue('Embed a cap-free htmx Graph Stats Live Block right beside your Kanban frame');
        const embedBtn = page.locator('.canvas-embed-picker-btn').first();
        await smoothClick(page, embedBtn, 320);
        await page.waitForSelector('.canvas-embed-picker', { timeout: 8000 });
        await page.waitForTimeout(450);

        const blocksTab = page.locator('.canvas-embed-picker-tabs-extra button', { hasText: /Blocks/i }).first();
        if (await blocksTab.isVisible()) {
          await smoothClick(page, blocksTab, 280);
          await page.waitForTimeout(550);
          const statCardItem = page.locator('.canvas-embed-picker .canvas-embed-picker-item, .canvas-embed-picker button', { hasText: /Graph Stats/i }).first();
          if (await statCardItem.isVisible()) {
            await smoothClick(page, statCardItem, 280);
            await page.waitForTimeout(750);
          } else {
            await page.keyboard.press('Escape');
          }
        } else {
          await page.keyboard.press('Escape');
        }

        // Position the compact Graph Stats Card cleanly to the right of the Kanban frame (fully inside viewport)
        await page.evaluate(() => {
          const api = (window as any).SemPKMCanvas;
          const inst = api.getActiveInstance();
          const doc = api.exportState();
          const frame = doc.frames.find((f: any) => f.id === 'f-arch-board');
          const block = [...doc.nodes].reverse().find((n: any) => n.nodeType === 'htmx-block' || n.blockType === 'stat-card');
          if (frame && block) {
            block.x = frame.x + frame.width + 36;
            block.y = frame.y;
            block.width = 276;
            block.height = 228;
            api.importState(doc);
            inst.save?.();
          }
        });
        await page.waitForTimeout(450);
        await fitCanvas(page, true);
        // Slightly zoom out (92% of fit) and nudge left so Graph Stats Card is 100% unclipped inside the viewport
        await page.evaluate(() => {
          const api = (window as any).SemPKMCanvas;
          const inst = api.getActiveInstance();
          const vpMod = (window as any).__SemPKMCanvasModules?.viewport;
          if (inst?.state && vpMod) {
            vpMod.setZoomScale(inst.state, (inst.state.scale || 1) * 0.92);
            vpMod.panBy(inst.state, -16, -12);
            vpMod.updateZoomLabel?.(inst.state);
          }
        });
        await dismissToasts(page);
        await page.waitForTimeout(700);

        await capturePoster();

        cue('Switch across Macro, Clusters, and Micro semantic zoom — then pan diagonally via the Minimap');
        const macroBtn = page.locator('[data-canvas-op="setLodTier"][data-lod-tier="macro"]').first();
        await smoothClick(page, macroBtn, 280);
        await page.waitForTimeout(950);

        const clustersBtn = page.locator('[data-role="canvas-macro-cluster-btn"]').first();
        if (await clustersBtn.isVisible()) {
          await smoothClick(page, clustersBtn, 280);
          await page.waitForTimeout(1050);
          await smoothClick(page, clustersBtn, 250);
          await page.waitForTimeout(450);
        }

        const microBtn = page.locator('[data-canvas-op="setLodTier"][data-lod-tier="micro"]').first();
        await smoothClick(page, microBtn, 280);
        await page.waitForTimeout(650);

        // Perform a clear visible diagonal pan across the Minimap
        const minimap = page.locator('.spatial-minimap').first();
        if (await minimap.isVisible()) {
          const mbox = await minimap.boundingBox();
          if (mbox) {
            const x1 = mbox.x + mbox.width * 0.25;
            const y1 = mbox.y + mbox.height * 0.28;
            const x2 = mbox.x + mbox.width * 0.78;
            const y2 = mbox.y + mbox.height * 0.72;
            await page.mouse.move(x1, y1, { steps: 14 });
            await page.mouse.down();
            await page.waitForTimeout(180);
            await page.mouse.move(x2, y2, { steps: 24 });
            await page.waitForTimeout(220);
            await page.mouse.up();
            await page.waitForTimeout(650);
          }
        }
        await fitCanvas(page, true);
      },
    );
  });

  // ── Devon 5 (15:45): Review & trace changes with Ink, Snapshots & Timeline ──
  test('devon-5 — Review & trace changes with Ink, Snapshots & Timeline', async ({
    browser,
    ownerSessionToken,
    ownerRequest,
  }) => {
    const sessResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: 'Q3 Architecture Review',
        document: {
          viewport: { x: 0, y: 0, zoom: 1 },
          frames: [
            {
              id: 'f-review',
              title: 'Architecture Review Scope',
              mode: 'group',
              x: 48,
              y: 48,
              width: 792,
              height: 432,
            },
          ],
          nodes: [
            {
              id: SEED.projects.sempkm.iri,
              uri: SEED.projects.sempkm.iri,
              title: SEED.projects.sempkm.title,
              typeIri: TYPES.Project,
              typeLabel: 'Project',
              markdown: 'Q3 release scope with Spatial Canvas v3.0 and EventStore undo.',
              x: 72,
              y: 120,
              width: 288,
              height: 144,
              shaclChips: [{ label: 'Status', value: 'active', path: 'status' }],
            },
            {
              id: SEED.notes.architecture.iri,
              uri: SEED.notes.architecture.iri,
              title: SEED.notes.architecture.title,
              typeIri: TYPES.Note,
              typeLabel: 'Note',
              markdown: 'Immutable named-graph events guarantee safe rollback and auditability.',
              x: 456,
              y: 120,
              width: 312,
              height: 144,
            },
            {
              id: SEED.notes.graphViz.iri,
              uri: SEED.notes.graphViz.iri,
              title: SEED.notes.graphViz.title,
              typeIri: TYPES.Note,
              typeLabel: 'Note',
              markdown: '1,000-card AABB culling and Macro cluster aggregation.',
              x: 72,
              y: 312,
              width: 288,
              height: 144,
            },
            {
              id: SEED.notes.kickoff.iri,
              uri: SEED.notes.kickoff.iri,
              title: SEED.notes.kickoff.title,
              typeIri: TYPES.Note,
              typeLabel: 'Note',
              markdown: 'Sign-off milestones for Q3 engineering review.',
              x: 456,
              y: 312,
              width: 312,
              height: 144,
            },
          ],
          edges: [
            {
              id: 'e-rev-1',
              source: SEED.notes.architecture.iri,
              target: SEED.projects.sempkm.iri,
              predicate: `${DCTERMS}references`,
              label: 'references',
              edgeKind: 'rdf-asserted',
            },
            {
              id: 'e-rev-2',
              source: SEED.notes.graphViz.iri,
              target: SEED.projects.sempkm.iri,
              predicate: `${DCTERMS}references`,
              label: 'references',
              edgeKind: 'rdf-asserted',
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
      'devon-5',
      async (page) => {
        await openCanvasSession(page, sessionId, 'Q3 Architecture Review');
        await fitCanvas(page, false);
        // Save once and record baseline visit so opLog & Since-Last-Visit diff are primed
        await page.evaluate(async (cid: string) => {
          await (window as any).SemPKMCanvas?.save?.();
          await fetch(`/api/canvas/${encodeURIComponent(cid)}/visit`, { method: 'POST' });
        }, sessionId);
        await page.waitForTimeout(350);
      },
      async (page, { capturePoster, cue }) => {
        cue('Capture a named Snapshot before design review — one-click reversible at any time');
        const snapBtn = page.locator('[data-role="canvas-snapshots-btn"]').first();
        await smoothClick(page, snapBtn, 320);
        const snapPop = page.locator('.spatial-formalize-panel').first();
        await snapPop.waitFor({ state: 'visible', timeout: 8000 });
        await smoothType(page, snapPop.locator('input[name="snapName"]').first(), 'Pre-Review Baseline', 26);
        await smoothClick(page, snapPop.locator('[data-snap-create-form] button[type="submit"]').first(), 280);
        await snapPop.locator('[data-snap-restore]').first().waitFor({ state: 'visible', timeout: 10000 });
        await page.waitForTimeout(750);
        await smoothClick(page, snapPop.locator('.spatial-popover-close').first(), 220);
        await page.waitForTimeout(350);

        cue('Toggle the opt-in Ink layer to mark up key review items with Highlighter & Pen');
        const inkBtn = page.locator('[data-role="canvas-ink-btn"]').first();
        await smoothClick(page, inkBtn, 320);
        await page.waitForSelector('.spatial-ink-toolbar', { timeout: 8000 });
        await page.waitForTimeout(500);

        // Draw crisp amber highlighter underline + callout arc around Architecture Decision card
        await page.evaluate(() => {
          const api = (window as any).SemPKMCanvas;
          api.setInkTool('highlighter');
          api.addInkStroke({
            tool: 'highlighter',
            color: '#f59e0b',
            points: [
              { x: 446, y: 112 },
              { x: 612, y: 106 },
              { x: 778, y: 112 },
              { x: 782, y: 268 },
              { x: 612, y: 274 },
              { x: 446, y: 268 },
              { x: 446, y: 116 },
            ],
          });
          api.setInkTool('pen');
          api.addInkStroke({
            tool: 'pen',
            color: '#2dd4bf',
            points: [
              { x: 788, y: 192 },
              { x: 836, y: 176 },
              { x: 882, y: 172 },
            ],
          });
        });
        await page.waitForTimeout(850);
        // Exit ink mode cleanly
        await smoothClick(page, inkBtn, 260);
        await page.waitForTimeout(350);

        cue('Add a review action card and toggle Highlight Since Last Visit to spot every change');
        await page.evaluate(async () => {
          const api = (window as any).SemPKMCanvas;
          const doc = api.exportState();
          doc.nodes.push({
            id: 'review-followup-1',
            storage: 'ephemeral',
            nodeType: 'sticky',
            title: 'Action: Benchmark 1k-Card Export',
            markdown: 'Run SVG/PNG export timing check before cutting Q3 release tag.',
            x: 888,
            y: 120,
            width: 288,
            height: 156,
          });
          api.importState(doc);
          await api.save();
          await api.toggleSinceLastVisit(true);
        });
        await page.waitForSelector('.spatial-node[data-node-id="review-followup-1"].is-diff-added', {
          timeout: 8000,
        });
        await fitCanvas(page, true);
        await dismissToasts(page);
        // Linger visibly on the NEW chip + Since-Last-Visit top banner
        const newCard = page.locator('.spatial-node[data-node-id="review-followup-1"]').first();
        await pointAt(page, newCard, 1200);
        const slvBanner = page.locator('.spatial-slv-banner, .spatial-since-last-visit-banner').first();
        if (await slvBanner.isVisible()) {
          await pointAt(page, slvBanner, 900);
        } else {
          await page.waitForTimeout(700);
        }

        await capturePoster();

        cue('Open the Operation-Log Timeline scrubber to watch future cards and ink dim & restore');
        const timelineBtn = page.locator('[data-role="canvas-timeline-btn"]').first();
        await smoothClick(page, timelineBtn, 320);
        const timelinePop = page.locator('.spatial-timeline-popover').first();
        await timelinePop.waitFor({ state: 'visible', timeout: 8000 });
        await page.waitForTimeout(650);

        const slider = timelinePop.locator('.spatial-timeline-slider').first();
        if (await slider.isVisible()) {
          const maxVal = Number((await slider.getAttribute('max')) || '0');
          if (maxVal > 0) {
            // Scrub to earliest operation so future card + ink strokes visibly dim
            await slider.fill('0');
            await slider.dispatchEvent('input');
            await page.waitForTimeout(1350);
            if (maxVal > 1) {
              await slider.fill(String(Math.floor(maxVal / 2)));
              await slider.dispatchEvent('input');
              await page.waitForTimeout(900);
            }
            // Scrub forward to latest operation so everything restores crisply
            await slider.fill(String(maxVal));
            await slider.dispatchEvent('input');
            await page.waitForTimeout(1150);
          }
        }
        await page.waitForTimeout(550);
      },
    );
  });

  // ── Devon 6 (17:00): Present with Narrative Trails & export anywhere ──
  test('devon-6 — Present with Narrative Trails & export anywhere', async ({
    browser,
    ownerSessionToken,
    ownerRequest,
  }) => {
    const sessResp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
      data: {
        name: 'Q3 Architecture Sign-Off',
        document: {
          viewport: { x: 0, y: 0, zoom: 1 },
          frames: [
            {
              id: 'f-signoff',
              title: 'Q3 Architecture Sign-Off',
              mode: 'group',
              x: 48,
              y: 48,
              width: 1128,
              height: 432,
            },
          ],
          nodes: [
            {
              id: SEED.projects.sempkm.iri,
              uri: SEED.projects.sempkm.iri,
              title: SEED.projects.sempkm.title,
              typeIri: TYPES.Project,
              typeLabel: 'Project',
              markdown: 'Q3 architecture delivery anchoring Spatial Canvas v3.0, Lenses, and Narrative Trails.',
              x: 72,
              y: 120,
              width: 312,
              height: 168,
              shaclChips: [{ label: 'Status', value: 'active', path: 'status' }],
            },
            {
              id: SEED.notes.architecture.iri,
              uri: SEED.notes.architecture.iri,
              title: SEED.notes.architecture.title,
              typeIri: TYPES.Note,
              typeLabel: 'Note',
              markdown: 'Event-sourced named graphs make every promotion, edge, and snapshot 1-click undoable.',
              x: 456,
              y: 120,
              width: 312,
              height: 168,
            },
            {
              id: SEED.notes.graphViz.iri,
              uri: SEED.notes.graphViz.iri,
              title: SEED.notes.graphViz.title,
              typeIri: TYPES.Note,
              typeLabel: 'Note',
              markdown: 'Live Lenses, Kanban frames, and 1,000-card culling keep boards responsive at scale.',
              x: 840,
              y: 120,
              width: 312,
              height: 168,
            },
            {
              id: 'node-sync-branch',
              storage: 'ephemeral',
              nodeType: 'sticky',
              title: 'Offline Sync Conflict Gate',
              markdown: 'Optimistic revision check (`409 Conflict`) prevents silent overwrites across tabs.',
              x: 456,
              y: 336,
              width: 312,
              height: 120,
            },
          ],
          edges: [
            {
              id: 'e-sign-1',
              source: SEED.notes.architecture.iri,
              target: SEED.projects.sempkm.iri,
              predicate: `${DCTERMS}references`,
              label: 'references',
              edgeKind: 'rdf-asserted',
            },
            {
              id: 'e-sign-2',
              source: SEED.notes.graphViz.iri,
              target: SEED.notes.architecture.iri,
              predicate: `${DCTERMS}references`,
              label: 'builds on',
              edgeKind: 'rdf-asserted',
            },
            {
              id: 'e-sign-3',
              source: 'node-sync-branch',
              target: SEED.notes.architecture.iri,
              edgeKind: 'annotation',
              predicate: null,
              label: 'guardrail',
            },
          ],
        },
      },
    });
    expect(sessResp.ok()).toBeTruthy();
    const { session_id: sessionId } = await sessResp.json();

    // Seed Branch Trail + Main Narrative Trail via RDF Trails API
    const branchRes = await ownerRequest.post(`${BASE_URL}/api/canvas/${sessionId}/trails`, {
      data: {
        id: 'trail_sync_deep_dive',
        title: 'Sync Risk Deep Dive',
        stops: [
          {
            id: 'bs1',
            targetNodeOrFrameId: 'node-sync-branch',
            targetType: 'node',
            viewport: { x: 0, y: 0, zoom: 0.92 },
            narration: 'Branch: Revision counters guard multi-tab edits so offline changes never overwrite newer saves.',
          },
        ],
      },
    });
    expect(branchRes.ok()).toBeTruthy();

    const mainRes = await ownerRequest.post(`${BASE_URL}/api/canvas/${sessionId}/trails`, {
      data: {
        id: 'trail_signoff',
        title: 'Architecture Sign-Off',
        stops: [
          {
            id: 'ms1',
            targetNodeOrFrameId: SEED.projects.sempkm.iri,
            targetType: 'node',
            viewport: { x: 0, y: 0, zoom: 0.92 },
            narration: 'Stop 1: Q3 scope anchors on SemPKM Development — rough drafts and live RDF cards share one board.',
            branchToTrailId: 'trail_sync_deep_dive',
          },
          {
            id: 'ms2',
            targetNodeOrFrameId: SEED.notes.architecture.iri,
            targetType: 'node',
            viewport: { x: 0, y: 0, zoom: 0.92 },
            narration: 'Stop 2: Event-sourced undo guarantees every promotion and edge upgrade is reversible.',
          },
          {
            id: 'ms3',
            targetNodeOrFrameId: SEED.notes.graphViz.iri,
            targetType: 'node',
            viewport: { x: 0, y: 0, zoom: 0.92 },
            narration: 'Stop 3: Semantic Lenses and Kanban frames keep engineering boards synced with live graph data.',
          },
        ],
      },
    });
    expect(mainRes.ok()).toBeTruthy();

    await recordScene(
      browser,
      ownerSessionToken,
      'devon-6',
      async (page) => {
        await openCanvasSession(page, sessionId, 'Q3 Architecture Sign-Off');
        await fitCanvas(page, false);
        await page.waitForSelector('.spatial-card-trail-badge', { timeout: 10000 });
      },
      async (page, { capturePoster, cue }) => {
        cue('Click any card’s Trail Badge to launch the interactive Narrative Presentation Player');
        const firstBadge = page
          .locator(`.spatial-node[data-node-id="${SEED.projects.sempkm.iri}"] .spatial-card-trail-badge`)
          .first();
        await smoothClick(page, firstBadge, 340);
        const player = page.locator('.spatial-trail-player').first();
        await player.waitFor({ state: 'visible', timeout: 8000 });
        await page.waitForTimeout(950);

        cue('Step through stops with arrow keys or jump into a branching deep-dive trail');
        await page.keyboard.press('ArrowRight');
        await page.waitForTimeout(1050);

        // Capture poster on Stop 2 (centered card) so all 3 main cards + sticky + Presentation Player are cleanly framed
        await dismissToasts(page);
        await capturePoster();

        await page.keyboard.press('ArrowRight');
        await page.waitForTimeout(1050);
        await page.keyboard.press('ArrowLeft');
        await page.waitForTimeout(550);
        await page.keyboard.press('ArrowLeft');
        await page.waitForTimeout(600);

        const branchBtn = player.locator('.spatial-trail-branch-btn').first();
        if (await branchBtn.isVisible()) {
          await smoothClick(page, branchBtn, 300);
          await page.waitForTimeout(1150);
        }
        await page.keyboard.press('Escape');
        await page.waitForTimeout(450);

        cue('Linearize the Architecture Sign-Off trail into structured Markdown with [[wikilinks]]');
        const formalizeBtn = page.locator('[data-role="canvas-formalize-menu"]').first();
        await smoothClick(page, formalizeBtn, 300);
        const formalizePop = page.locator('.spatial-formalize-panel').first();
        await formalizePop.waitFor({ state: 'visible', timeout: 8000 });
        await smoothClick(page, formalizePop.locator('[data-f-tab="linearize"]').first(), 280);
        await page.waitForTimeout(400);
        // Explicitly select the Architecture Sign-Off trail (NOT Entire Canvas) before clicking Generate
        const linearizeSource = formalizePop.locator('[data-role="linearize-source"]').first();
        await linearizeSource.waitFor({ state: 'visible', timeout: 6000 });
        await linearizeSource.selectOption('trail:trail_signoff');
        await page.waitForTimeout(350);
        const genBtn = formalizePop.locator('[data-f-op="runLinearize"]').first();
        if (await genBtn.isVisible()) {
          await smoothClick(page, genBtn, 280);
          await page.waitForFunction(
            () => {
              const out = document.querySelector('[data-role="linearize-output"]') as HTMLTextAreaElement | null;
              return Boolean(out && out.value && out.value.includes('[['));
            },
            undefined,
            { timeout: 8000 },
          ).catch(() => {});
          await page.waitForTimeout(1650);
        }
        await smoothClick(page, formalizePop.locator('.spatial-popover-close').first(), 220);
        await page.waitForTimeout(400);

        cue('Export anywhere — standalone SVG, 2x PNG, or lossless Obsidian JSON Canvas (.canvas)');
        const exportBtn = page.locator('[data-role="canvas-export-menu"]').first();
        await smoothClick(page, exportBtn, 300);
        const exportPop = page.locator('.spatial-export-popover').first();
        await exportPop.waitFor({ state: 'visible', timeout: 8000 });
        await pointAt(page, exportPop.locator('[data-export-op="svg"]').first(), 500);
        await pointAt(page, exportPop.locator('[data-export-op="png"]').first(), 450);
        // Click Export JSON Canvas (.canvas) so the confirmation toast is clearly captured
        const jsonCanvasBtn = exportPop.locator('[data-export-op="jsoncanvas"]').first();
        await smoothClick(page, jsonCanvasBtn, 320);
        await page.waitForTimeout(1300);
      },
    );
  });
});
