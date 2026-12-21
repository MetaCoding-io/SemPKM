/**
 * Stage 2–4 Screenshot Capture Suite — Workspace Home, Quick Capture & Spatial Canvas 2.1
 *
 * Captures the 7 publication-grade 1440x900 guide & marketing screenshots
 * (plus dark marketing counterparts for the light shots) into e2e/screenshots/:
 *
 *   21-workspace-home.png               (+ -dark.png)
 *   22-quick-capture.png                (+ -dark.png)
 *   23-spatial-canvas-overview.png      (+ -dark.png)
 *   24-spatial-canvas-flip-mindmap.png  (+ -dark.png)
 *   25-spatial-canvas-ai-convo.png      (+ -dark.png)
 *   26-spatial-canvas-blocks-portals.png (+ -dark.png)
 *   27-spatial-canvas-dark.png          (dark-only showcase)
 *
 * Prerequisites:
 *   - Isolated test Docker stack running on :3901 (npm run env:start)
 *   - Instance set up and owner authenticated (auth fixture handles this)
 *
 * Run with:
 *   cd e2e && npm run screenshots:canvas
 *   # or: npx playwright test tests/screenshots/canvas-v2-capture.spec.ts --project=screenshots
 *
 * Sync guide images afterwards:
 *   ./scripts/sync-guide-images.sh
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED, TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';
import type { APIRequestContext, Page } from '@playwright/test';
import path from 'path';

const SCREENSHOTS_DIR = path.resolve(__dirname, '../../screenshots');
const VIEWPORT = { width: 1440, height: 900 };

// ─────────────────────────────────────────────────────────────────────────────
// Shared Helpers
// ─────────────────────────────────────────────────────────────────────────────

/** Apply light or dark theme cleanly and let CSS variables & SVG tokens settle. */
async function setTheme(page: Page, theme: 'light' | 'dark') {
  await page.evaluate((targetTheme) => {
    localStorage.setItem('sempkm_theme', targetTheme);
    if (
      (window as any).SemPKM &&
      typeof (window as any).SemPKM.setTheme === 'function'
    ) {
      try {
        (window as any).SemPKM.setTheme(targetTheme);
      } catch {
        // Fallback below still sets attribute & dispatches event
      }
    }
    document.documentElement.setAttribute('data-theme', targetTheme);
    document.dispatchEvent(
      new CustomEvent('sempkm:theme-changed', { detail: { theme: targetTheme } }),
    );
    window.dispatchEvent(
      new CustomEvent('sempkm:theme-changed', { detail: { theme: targetTheme } }),
    );
  }, theme);
  await waitForVisualSettle(page, 350);
}

/**
 * Wait for web fonts, Lucide icons, pending animation frames, and an optional
 * settle buffer so screenshots never catch mid-transition states.
 */
async function waitForVisualSettle(page: Page, settleMs = 450) {
  await page.evaluate(async () => {
    if (document.fonts && document.fonts.ready) {
      await document.fonts.ready;
    }
    await new Promise<void>((resolve) =>
      requestAnimationFrame(() => requestAnimationFrame(() => resolve())),
    );
  });
  if (settleMs > 0) {
    await page.waitForTimeout(settleMs);
  }
}

/** Remove transient toast banners so they never photobomb documentation shots. */
async function dismissToasts(page: Page) {
  await page.evaluate(() => {
    document
      .querySelectorAll('.sempkm-toast, .toast-container, .toast')
      .forEach((el) => el.remove());
  });
}

/** Collapse a workspace side pane ('nav-pane' or 'right-pane') if currently visible. */
async function collapsePaneIfVisible(page: Page, paneId: 'nav-pane' | 'right-pane') {
  await page.evaluate((id) => {
    const el = document.getElementById(id);
    if (!el || el.style.display === 'none') return;
    if ((window as any).SemPKM && typeof (window as any).SemPKM.togglePane === 'function') {
      (window as any).SemPKM.togglePane(id);
    } else {
      el.style.display = 'none';
    }
  }, paneId);
  await page.waitForTimeout(250);
}

/** Expand all nav tree type sections in the Explorer sidebar. */
async function expandNavTree(page: Page) {
  const sections = page.locator('[data-testid="nav-section"]');
  const count = await sections.count();
  for (let i = 0; i < count; i++) {
    if (!(await sections.nth(i).isVisible())) continue;
    await sections.nth(i).click();
    await page.waitForTimeout(450);
  }
  await waitForIdle(page);
  await page.waitForTimeout(300);
}

/**
 * Open a clean Workspace at 1440x900 with zero restored Dockview tabs so the
 * Workspace Home watermark loads deterministically.
 */
async function openCleanWorkspace(page: Page, theme: 'light' | 'dark' = 'light') {
  await page.setViewportSize(VIEWPORT);
  // Ensure clean layout & desired theme before workspace boots
  await page.addInitScript((initialTheme) => {
    try {
      localStorage.setItem('sempkm_theme', initialTheme);
      localStorage.removeItem('sempkm_workspace_layout_dv');
      localStorage.removeItem('sempkm_workspace_layout');
      sessionStorage.removeItem('sempkm_workspace_layout_dv');
      document.documentElement.setAttribute('data-theme', initialTheme);
    } catch {
      // ignore storage access issues on non-origin frames
    }
  }, theme);

  await page.goto(`${BASE_URL}/browser/`);
  await waitForWorkspace(page);
  await setTheme(page, theme);
  await waitForIdle(page);
}

/** Create a named canvas session via REST API and return its session_id. */
async function createCanvasSession(
  ownerRequest: APIRequestContext,
  name: string,
  document: Record<string, any>,
): Promise<string> {
  const resp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
    data: { name, document },
  });
  expect(resp.ok(), `Failed to create canvas session "${name}": ${resp.status()}`).toBeTruthy();
  const data = await resp.json();
  expect(data.session_id).toBeTruthy();
  return data.session_id as string;
}

/** Delete temporary canvas sessions cleanly (best-effort cleanup in finally). */
async function cleanupCanvasSessions(
  ownerRequest: APIRequestContext,
  sessionIds: string[],
) {
  for (const id of sessionIds) {
    if (!id) continue;
    try {
      await ownerRequest.delete(`${BASE_URL}/api/canvas/sessions/${encodeURIComponent(id)}`);
    } catch {
      // ignore cleanup failures
    }
  }
}

/** Remove leftover timestamped E2E test sessions (e.g. "Snap Test 1795...") before Home shots. */
async function purgeLeftoverTestSessions(ownerRequest: APIRequestContext) {
  try {
    const resp = await ownerRequest.get(`${BASE_URL}/api/canvas/sessions/list`);
    if (!resp.ok()) return;
    const data = await resp.json();
    const sessions: Array<{ id?: string; name?: string }> = Array.isArray(data?.sessions)
      ? data.sessions
      : Array.isArray(data)
        ? data
        : [];
    const staleIds = sessions
      .filter((s) => s && s.id && typeof s.name === 'string' && /Test \d{10,}/i.test(s.name))
      .map((s) => s.id as string);
    if (staleIds.length > 0) {
      await cleanupCanvasSessions(ownerRequest, staleIds);
    }
  } catch {
    // ignore best-effort cleanup errors
  }
}

/**
 * Open a saved Spatial Canvas session in a clean full-stage workspace
 * (collapsing both Explorer and Details panes so the entire Spatial Canvas 2.1
 * toolbar and viewport fit cleanly with zero horizontal clipping at 1440x900).
 */
async function openCanvasSession(
  page: Page,
  sessionId: string,
  sessionName: string,
  theme: 'light' | 'dark' = 'light',
) {
  await openCleanWorkspace(page, theme);
  await collapsePaneIfVisible(page, 'right-pane');
  await collapsePaneIfVisible(page, 'nav-pane');

  await page.evaluate(
    ({ sid, sname }) => {
      if ((window as any).SemPKM && typeof (window as any).SemPKM.openCanvasTab === 'function') {
        (window as any).SemPKM.openCanvasTab(sid, sname);
      }
    },
    { sid: sessionId, sname: sessionName },
  );

  await page.waitForSelector('.spatial-canvas-root', { state: 'attached', timeout: 15000 });
  await page.waitForFunction(() => !!(window as any).SemPKMCanvas, { timeout: 10000 });
  // Wait for initial session load to complete and nodes/frames to mount
  await page.waitForFunction(
    (sid) => {
      const select = document.querySelector<HTMLSelectElement>('[data-role="session-select"]');
      const pill = document.querySelector('[data-role="autosave-pill"]');
      return (
        !!select &&
        select.value === sid &&
        !!pill &&
        pill.getAttribute('data-status') === 'saved'
      );
    },
    sessionId,
    { timeout: 15000 },
  );
  await waitForIdle(page);
}

/** Wait until all non-ephemeral RDF cards on the canvas have hydrated type metadata. */
async function waitForRdfCardsHydrated(page: Page, expectedRdfCount: number) {
  await page.waitForFunction(
    (minCount) => {
      const cards = document.querySelectorAll('.spatial-node[data-storage="rdf"]');
      if (cards.length < minCount) return false;
      let hydrated = 0;
      cards.forEach((el) => {
        if (el.classList.contains('has-type-accent') || el.querySelector('.spatial-node-type-badge')?.textContent?.trim()) {
          hydrated += 1;
        }
      });
      return hydrated >= minCount;
    },
    expectedRdfCount,
    { timeout: 12000 },
  );
}

/** Fit canvas viewport, ensure minimap is rendered, clear focus/toasts, and settle. */
async function fitAndSettleCanvas(page: Page, extraMs = 500) {
  await page.evaluate(() => {
    const canvas = (window as any).SemPKMCanvas;
    if (canvas && typeof canvas.resetView === 'function') {
      canvas.resetView();
    }
  });
  await dismissToasts(page);
  await waitForVisualSettle(page, extraMs);
}

/**
 * Capture a light-mode guide/marketing screenshot and its '-dark.png' marketing
 * counterpart (matching capture.spec.ts conventions), then reset back to light.
 */
async function screenshotLightAndDark(page: Page, filename: string) {
  const lightPath = path.join(SCREENSHOTS_DIR, filename);
  const darkPath = lightPath.replace(/\.png$/, '-dark.png');

  await setTheme(page, 'light');
  await dismissToasts(page);
  await page.screenshot({ path: lightPath, fullPage: false });

  await setTheme(page, 'dark');
  await dismissToasts(page);
  await page.screenshot({ path: darkPath, fullPage: false });

  await setTheme(page, 'light');
}

// ─────────────────────────────────────────────────────────────────────────────
// Stage 2–4 Screenshot Suite
// ─────────────────────────────────────────────────────────────────────────────

test.describe('Stage 2–4 Screenshots (Workspace Home, Quick Capture & Spatial Canvas 2.1)', () => {
  test.describe.configure({ mode: 'serial' });

  // ── 21. Workspace Home ────────────────────────────────────────────────────

  test('21 — workspace home (recent objects, favorites, saved canvases & quick actions)', async ({
    ownerPage: page,
    ownerRequest,
  }) => {
    const createdSessions: string[] = [];
    const addedFavorites: string[] = [];

    try {
      await purgeLeftoverTestSessions(ownerRequest);

      // Seed two cleanly-named Saved Spatial Canvases so the Canvases card is populated
      createdSessions.push(
        await createCanvasSession(ownerRequest, 'Knowledge Architecture Map', {
          nodes: [
            {
              id: SEED.projects.sempkm.iri,
              title: SEED.projects.sempkm.title,
              uri: SEED.projects.sempkm.iri,
              x: 96,
              y: 96,
            },
            {
              id: SEED.notes.architecture.iri,
              title: SEED.notes.architecture.title,
              uri: SEED.notes.architecture.iri,
              x: 432,
              y: 96,
            },
          ],
          edges: [],
        }),
      );
      createdSessions.push(
        await createCanvasSession(ownerRequest, 'Research Synthesis Board', {
          nodes: [
            {
              id: SEED.concepts.semanticWeb.iri,
              title: SEED.concepts.semanticWeb.label,
              uri: SEED.concepts.semanticWeb.iri,
              x: 96,
              y: 96,
            },
          ],
          edges: [],
        }),
      );

      // Ensure 2 seed objects are starred so Starred Favorites is populated (restored in finally)
      const favListResp = await ownerRequest.get(`${BASE_URL}/browser/favorites/list`);
      const favHtml = favListResp.ok() ? await favListResp.text() : '';
      for (const iri of [SEED.projects.sempkm.iri, SEED.notes.architecture.iri]) {
        if (!favHtml.includes(iri)) {
          const toggleResp = await ownerRequest.post(`${BASE_URL}/browser/favorites/toggle`, {
            form: { object_iri: iri },
          });
          if (toggleResp.ok()) {
            addedFavorites.push(iri);
          }
        }
      }

      await openCleanWorkspace(page, 'light');
      await collapsePaneIfVisible(page, 'right-pane');
      await expandNavTree(page);

      // Wait until Workspace Home has replaced all skeleton placeholders with real data
      await expect(page.locator('[data-testid="workspace-home-content"]')).toBeVisible({
        timeout: 15000,
      });
      await expect(page.locator('.workspace-home-loading')).toHaveCount(0);
      await expect(page.locator('.sempkm-skeleton')).toHaveCount(0);
      await expect(page.locator('[data-testid="workspace-home-error"]')).toHaveCount(0);

      // Confirm Recent Objects, Saved Canvases, and Quick Actions are all populated
      expect(await page.locator('[data-testid="wh-recent-objects"] .wh-object-row').count()).toBeGreaterThan(0);
      expect(await page.locator('[data-testid="wh-canvases"] .wh-canvas-card').count()).toBeGreaterThan(0);
      expect(await page.locator('.workspace-home-actions .wh-action-card').count()).toBeGreaterThanOrEqual(4);

      // Wait for Lucide SVGs inside Workspace Home to render
      await page.waitForFunction(() => {
        const home = document.querySelector('[data-testid="workspace-home-content"]');
        return !!home && home.querySelectorAll('svg').length >= 6;
      });
      await waitForVisualSettle(page, 400);

      await screenshotLightAndDark(page, '21-workspace-home.png');
    } finally {
      for (const iri of addedFavorites) {
        try {
          await ownerRequest.post(`${BASE_URL}/browser/favorites/toggle`, {
            form: { object_iri: iri },
          });
        } catch {
          // ignore cleanup failures
        }
      }
      await cleanupCanvasSessions(ownerRequest, createdSessions);
    }
  });

  // ── 22. Global Quick Capture Modal ────────────────────────────────────────

  test('22 — global quick capture modal (Alt+N populated with realistic note)', async ({
    ownerPage: page,
  }) => {
    await openCleanWorkspace(page, 'light');
    await collapsePaneIfVisible(page, 'right-pane');
    await expandNavTree(page);

    // Ensure background Workspace Home is fully loaded before opening modal
    await expect(page.locator('[data-testid="workspace-home-content"]')).toBeVisible({
      timeout: 15000,
    });
    await expect(page.locator('.sempkm-skeleton')).toHaveCount(0);

    // Open Quick Capture via Alt+N (with click fallback on + Capture)
    await page.keyboard.press('Alt+n');
    const dialog = page.locator('#sempkm-quick-capture-dialog');
    try {
      await expect(dialog).toBeVisible({ timeout: 3000 });
    } catch {
      await page.click('#quick-capture-btn');
      await expect(dialog).toBeVisible({ timeout: 5000 });
    }

    // Select Note type and populate crisp realistic documentation content
    await page.selectOption('#qc-type-select', TYPES.Note);
    await page.fill('#qc-title-input', 'Spatial Canvas 2.1 Architecture Notes');
    await page.fill(
      '#qc-body-input',
      [
        'Exploring how **Smart Frames** and **AI Convo Notes** build on [[Architecture Decision: Event Sourcing]] and [[Knowledge Management]].',
        '',
        '- Group related concepts visually before promoting drafts to RDF',
        '- Wire RDF cards directly into an AI Convo thread for synthesis',
      ].join('\n'),
    );

    // Verify zero error banners and rendered Lucide icons inside the modal
    await expect(page.locator('#qc-error-banner')).toBeHidden();
    await page.waitForFunction(() => {
      const dlg = document.getElementById('sempkm-quick-capture-dialog');
      return !!dlg && dlg.querySelectorAll('svg').length >= 2;
    });
    await waitForVisualSettle(page, 350);

    await screenshotLightAndDark(page, '22-quick-capture.png');

    // Close without submitting so no stray objects are written
    await page.click('#qc-cancel-btn');
    await expect(dialog).toBeHidden();
  });

  // ── 23. Spatial Canvas 2.1 Overview ───────────────────────────────────────

  test('23 — spatial canvas overview (RDF cards, parallel curved edges, wikilink arrow & minimap)', async ({
    ownerPage: page,
    ownerRequest,
  }) => {
    const createdSessions: string[] = [];

    try {
      const sessionId = await createCanvasSession(ownerRequest, 'Knowledge Graph Overview', {
        nodes: [
          {
            id: SEED.projects.sempkm.iri,
            title: SEED.projects.sempkm.title,
            uri: SEED.projects.sempkm.iri,
            x: 72,
            y: 72,
            width: 312,
            markdown: [
              'Core platform for **semantic personal knowledge management**.',
              '',
              'Key architecture documented in [[Architecture Decision: Event Sourcing]] and aligned with [[Event Sourcing]].',
            ].join('\n'),
            collapsed: false,
          },
          {
            id: SEED.notes.architecture.iri,
            title: SEED.notes.architecture.title,
            uri: SEED.notes.architecture.iri,
            x: 528,
            y: 72,
            width: 312,
            markdown:
              'All mutations are persisted as immutable **named-graph events**, enabling full provenance and atomic undo across workspace and canvas.',
            collapsed: false,
          },
          {
            id: SEED.people.alice.iri,
            title: SEED.people.alice.name,
            uri: SEED.people.alice.iri,
            x: 72,
            y: 360,
            width: 288,
            markdown:
              '**Lead Developer** driving the Spatial Canvas 2.1 engine, 3D card flip architecture, and RDF projection pipeline.',
            collapsed: false,
          },
          {
            id: SEED.concepts.eventSourcing.iri,
            title: SEED.concepts.eventSourcing.label,
            uri: SEED.concepts.eventSourcing.iri,
            x: 528,
            y: 360,
            width: 288,
            markdown:
              'Architectural pattern capturing every state transition as an append-only log of domain events.',
            collapsed: false,
          },
        ],
        edges: [
          // Curved parallel bidirectional pair (SemPKM <-> Alice)
          {
            id: 'ov-edge-1',
            source: SEED.projects.sempkm.iri,
            target: SEED.people.alice.iri,
            label: 'lead',
          },
          {
            id: 'ov-edge-2',
            source: SEED.people.alice.iri,
            target: SEED.projects.sempkm.iri,
            label: 'works on',
            inferred: true,
          },
          // Curved parallel pair (Architecture <-> Event Sourcing)
          {
            id: 'ov-edge-3',
            source: SEED.notes.architecture.iri,
            target: SEED.concepts.eventSourcing.iri,
            label: 'subject',
          },
          {
            id: 'ov-edge-4',
            source: SEED.concepts.eventSourcing.iri,
            target: SEED.notes.architecture.iri,
            label: 'related to',
            inferred: true,
          },
          // RDF edge paired with live [[wikilink]] wavy dashed emerald arrow (SemPKM -> Architecture)
          {
            id: 'ov-edge-5',
            source: SEED.projects.sempkm.iri,
            target: SEED.notes.architecture.iri,
            label: 'has note',
          },
        ],
      });
      createdSessions.push(sessionId);

      await openCanvasSession(page, sessionId, 'Knowledge Graph Overview', 'light');
      await waitForRdfCardsHydrated(page, 4);

      // Exercise real Alt+Click on the rendered [[wikilink]] to confirm persisted emerald wavy arrow
      const wikiLink = page
        .locator(
          `.spatial-node[data-node-id="${SEED.projects.sempkm.iri}"] a.sempkm-wikilink`,
          { hasText: SEED.notes.architecture.title },
        )
        .first();
      await expect(wikiLink).toBeVisible({ timeout: 8000 });
      await wikiLink.click({ modifiers: ['Alt'] });

      // Wait for highlight pulse (900ms) to finish and deselect cleanly
      await page.waitForTimeout(1050);
      await page.keyboard.press('Escape');

      // Verify wavy dashed emerald wikilink edge, curved parallel RDF paths, and bottom-right Minimap
      await expect(page.locator('.spatial-edge-wikilink').first()).toBeVisible({ timeout: 8000 });
      await expect(page.locator('.spatial-minimap svg')).toBeVisible({ timeout: 8000 });
      expect(await page.locator('svg.spatial-edges path.spatial-edge-line').count()).toBeGreaterThanOrEqual(4);

      await fitAndSettleCanvas(page, 450);

      await screenshotLightAndDark(page, '23-spatial-canvas-overview.png');
    } finally {
      await cleanupCanvasSessions(ownerRequest, createdSessions);
    }
  });

  // ── 24. Smart Frame + 3D Flipped Card + Mind-Map Draft Tree + Quick Sticky ─

  test('24 — spatial canvas smart frame, 3D-flipped card with margin notes & mind-map tree', async ({
    ownerPage: page,
    ownerRequest,
  }) => {
    const createdSessions: string[] = [];

    try {
      const sessionId = await createCanvasSession(ownerRequest, 'Smart Frame & Mind-Map', {
        frames: [
          {
            id: 'frame-active-projects',
            title: 'Active Projects',
            mode: 'push',
            x: 48,
            y: 48,
            width: 400,
            height: 560,
            assertConfig: {
              property: 'bpkm:status',
              propertyLabel: 'Status',
              value: 'active',
              typeLabel: 'Project',
            },
          },
        ],
        nodes: [
          // 3D-flipped RDF card inside the Smart Frame showing live SHACL properties + Margin Notes
          {
            id: SEED.projects.sempkm.iri,
            title: SEED.projects.sempkm.title,
            uri: SEED.projects.sempkm.iri,
            x: 72,
            y: 120,
            width: 352,
            showProperties: true,
            marginNotes:
              'Review Q3 event-sourcing milestones with Alice and promote top Mind-Map drafts to Notes.',
            markdown: 'Core SemPKM platform roadmap and active milestones.',
            collapsed: false,
          },
          // Ephemeral Mind-Map Draft root + 2 child branches
          {
            id: 'mm-root-launch',
            storage: 'ephemeral',
            nodeType: 'mindmap',
            title: 'Canvas 2.1 Workflows',
            uri: '',
            x: 504,
            y: 168,
            width: 264,
            markdown:
              'Sketch rough ideas freely as ephemeral drafts before promoting validated cards to the RDF store.',
            collapsed: false,
            color: 'slate',
          },
          {
            id: 'mm-child-frames',
            storage: 'ephemeral',
            nodeType: 'mindmap',
            parentId: 'mm-root-launch',
            title: 'Drop-to-Assert Frames',
            uri: '',
            x: 864,
            y: 72,
            width: 264,
            markdown:
              'Drag any card into a Push frame to assert RDF properties or promote a draft in one gesture.',
            collapsed: false,
            color: 'teal',
          },
          {
            id: 'mm-child-outliner',
            storage: 'ephemeral',
            nodeType: 'mindmap',
            parentId: 'mm-root-launch',
            title: 'Mind-Map Outliner',
            uri: '',
            x: 864,
            y: 264,
            width: 264,
            markdown:
              'Press **Tab** for child branches, **Enter** for siblings, and **Tidy** to auto-align the tree.',
            collapsed: false,
            color: 'teal',
          },
          // Yellow Quick Sticky note
          {
            id: 'sticky-reminder',
            storage: 'ephemeral',
            nodeType: 'sticky',
            title: 'Quick Sticky',
            uri: '',
            x: 504,
            y: 384,
            width: 264,
            markdown:
              '- [ ] Promote winning drafts via **↑ Promote**\n- [ ] Share board with Bob before design review',
            collapsed: false,
            color: 'amber',
          },
        ],
        edges: [
          {
            id: 'mm-edge-1',
            source: 'mm-root-launch',
            target: 'mm-child-frames',
            edgeKind: 'mindmap-branch',
            label: '',
          },
          {
            id: 'mm-edge-2',
            source: 'mm-root-launch',
            target: 'mm-child-outliner',
            edgeKind: 'mindmap-branch',
            label: '',
          },
        ],
      });
      createdSessions.push(sessionId);

      await openCanvasSession(page, sessionId, 'Smart Frame & Mind-Map', 'light');

      // Wait for the 3D-flipped RDF card's live SHACL properties to finish loading (no loading placeholder)
      const flippedCard = page.locator(`.spatial-node[data-node-id="${SEED.projects.sempkm.iri}"]`);
      await expect(flippedCard).toHaveClass(/is-flipped/, { timeout: 10000 });
      await expect(flippedCard.locator('.spatial-node-properties-loading')).toHaveCount(0, {
        timeout: 12000,
      });
      await expect(flippedCard.locator('.spatial-node-properties .prop-row').first()).toBeVisible({
        timeout: 12000,
      });
      // Ensure the two-layer 3D flip (600ms + .face-hidden) has completely settled
      await expect(flippedCard.locator('.card-face-front.face-hidden')).toHaveCount(1, {
        timeout: 5000,
      });
      await expect(flippedCard.locator('.spatial-node-margin-input')).toHaveValue(/Alice/);

      // Verify Smart Frame, Mind-Map branch connectors, and Yellow Quick Sticky
      await expect(page.locator('.spatial-frame--push')).toBeVisible();
      await expect(page.locator('.spatial-node-sticky')).toBeVisible();
      expect(await page.locator('.spatial-edge-mindmap').count()).toBeGreaterThanOrEqual(2);

      // Allow any ResizeObserver edge re-anchor + 600ms flip settle to complete
      await fitAndSettleCanvas(page, 700);

      await screenshotLightAndDark(page, '24-spatial-canvas-flip-mindmap.png');
    } finally {
      await cleanupCanvasSessions(ownerRequest, createdSessions);
    }
  });

  // ── 25. AI Convo Note with Visual Context Wiring & Synthesized Cards ──────

  test('25 — spatial canvas AI Convo note with context wires, streamed thread & synthesized cards', async ({
    ownerPage: page,
    ownerRequest,
  }) => {
    const createdSessions: string[] = [];

    try {
      const convoId = 'convo-arch-synthesis';
      const sessionId = await createCanvasSession(ownerRequest, 'AI Synthesis Workspace', {
        nodes: [
          {
            id: SEED.notes.architecture.iri,
            title: SEED.notes.architecture.title,
            uri: SEED.notes.architecture.iri,
            x: 48,
            y: 72,
            width: 272,
            markdown:
              'Immutable named-graph events give every mutation a verifiable provenance trail and atomic undo.',
            collapsed: false,
          },
          {
            id: SEED.concepts.eventSourcing.iri,
            title: SEED.concepts.eventSourcing.label,
            uri: SEED.concepts.eventSourcing.iri,
            x: 48,
            y: 312,
            width: 272,
            markdown:
              'Capture every state transition as an ordered event sequence instead of overwriting records in place.',
            collapsed: false,
          },
          {
            id: convoId,
            storage: 'ephemeral',
            nodeType: 'ai-convo',
            title: 'Architecture Synthesis',
            uri: '',
            x: 408,
            y: 72,
            width: 368,
            height: 416,
            markdown: '',
            collapsed: false,
            convoMeta: {
              contextMode: 'wired',
              model: 'gpt-4o',
              spawnNodes: true,
              turns: [],
            },
          },
        ],
        edges: [
          {
            id: 'cw-arch-convo',
            source: SEED.notes.architecture.iri,
            target: convoId,
            edgeKind: 'context-wire',
            label: 'context wire',
          },
          {
            id: 'cw-es-convo',
            source: SEED.concepts.eventSourcing.iri,
            target: convoId,
            edgeKind: 'context-wire',
            label: 'context wire',
          },
        ],
      });
      createdSessions.push(sessionId);

      // Stream a deterministic, publication-grade SSE turn through the real frontend SSE parser
      // (avoids requiring an external LLM API key in the isolated CI/test Docker stack)
      const sseBody = [
        `event: markdown_delta\ndata: ${JSON.stringify({
          delta: '### Event Sourcing Trade-offs\n\n',
        })}\n\n`,
        `event: markdown_delta\ndata: ${JSON.stringify({
          delta:
            'Wiring **Architecture Decision: Event Sourcing** with **Event Sourcing** highlights two core design advantages:\n\n',
        })}\n\n`,
        `event: markdown_delta\ndata: ${JSON.stringify({
          delta:
            '- **Auditable RDF Provenance** — Every command writes a named-graph event for replay and atomic undo.\n' +
            '- **Fast Materialized Reads** — Queries hit the current state graph while preserving full history.\n\n' +
            'Spawned two follow-up draft cards to the right for review and promotion.',
        })}\n\n`,
        `event: canvas_op\ndata: ${JSON.stringify({
          op: 'spawn_cluster',
          nodes: [
            {
              tempId: 'synth_1',
              nodeType: 'mindmap',
              title: 'Provenance & Atomic Undo',
              markdown:
                '- Named-graph event log tracks every triple diff\n- Supports one-click undo across workspace & canvas',
              suggestedRdfType: 'Note',
              color: 'teal',
            },
            {
              tempId: 'synth_2',
              nodeType: 'sticky',
              title: 'Follow-Up Actions',
              markdown:
                '- [ ] Benchmark snapshot compaction\n- [ ] Promote validated insights to RDF Notes',
              suggestedRdfType: 'Task',
              color: 'amber',
            },
          ],
          edges: [
            {
              from: 'synth_1',
              to: 'synth_2',
              edgeKind: 'mindmap-branch',
              label: 'next',
            },
          ],
        })}\n\n`,
        `event: done\ndata: ${JSON.stringify({ model: 'gpt-4o', spawnedCount: 2 })}\n\n`,
      ].join('');

      await page.route('**/api/canvas/convo/turn', async (route) => {
        await route.fulfill({
          status: 200,
          contentType: 'text/event-stream; charset=utf-8',
          headers: { 'Cache-Control': 'no-cache' },
          body: sseBody,
        });
      });

      await openCanvasSession(page, sessionId, 'AI Synthesis Workspace', 'light');
      await waitForRdfCardsHydrated(page, 2);

      // Run a live AI Convo turn via the real inline composer
      const convoCard = page.locator(`.spatial-node-ai-convo[data-node-id="${convoId}"]`);
      await expect(convoCard).toBeVisible({ timeout: 10000 });
      await expect(convoCard.locator('.spatial-convo-pill')).toHaveCount(2);

      await convoCard
        .locator('.spatial-convo-input')
        .fill('Synthesize the core trade-offs and spawn next-step cards');
      await convoCard.locator('.spatial-convo-run-btn').click();

      // Wait for SSE streaming to finish completely and synthesized cards to mount
      await expect(convoCard.locator('.spatial-convo-streaming')).toHaveCount(0, {
        timeout: 12000,
      });
      await expect(convoCard.locator('.spatial-convo-markdown')).toContainText(
        'Auditable RDF Provenance',
        { timeout: 12000 },
      );
      await expect(
        page.locator('.spatial-node-title', { hasText: 'Provenance & Atomic Undo' }),
      ).toBeVisible({ timeout: 8000 });
      await expect(
        page.locator('.spatial-node-title', { hasText: 'Follow-Up Actions' }),
      ).toBeVisible({ timeout: 8000 });

      // Confirm both violet-teal context wires and synthesized edges are rendered
      expect(await page.locator('.spatial-edge-context-wire').count()).toBeGreaterThanOrEqual(2);
      expect(await page.locator('.spatial-edge-synthesized').count()).toBeGreaterThanOrEqual(2);

      await page.unroute('**/api/canvas/convo/turn');
      await page.keyboard.press('Escape');

      // Give the two stacked synthesized cards crisp vertical breathing room
      await page.evaluate(() => {
        const canvas = (window as any).SemPKMCanvas;
        const st = canvas.exportState();
        const followUp = (st.nodes || []).find((n: any) => n.title === 'Follow-Up Actions');
        if (followUp) {
          followUp.y = (followUp.y || 0) + 48;
          canvas.importState(st);
        }
      });
      await fitAndSettleCanvas(page, 500);

      await screenshotLightAndDark(page, '25-spatial-canvas-ai-convo.png');
    } finally {
      try {
        await page.unroute('**/api/canvas/convo/turn');
      } catch {
        // ignore if already unrouted
      }
      await cleanupCanvasSessions(ownerRequest, createdSessions);
    }
  });

  // ── 26. htmx Live Blocks + Nested Canvas Portal + Embed Picker Open ───────

  test('26 — spatial canvas htmx live blocks, nested canvas portal & embed picker', async ({
    ownerPage: page,
    ownerRequest,
  }) => {
    const createdSessions: string[] = [];

    try {
      // Create two real target sessions so both the Portal card & Portals tab have real data
      const targetPortalId = await createCanvasSession(ownerRequest, 'Architecture Deep Dive', {
        nodes: [
          {
            id: SEED.notes.architecture.iri,
            title: SEED.notes.architecture.title,
            uri: SEED.notes.architecture.iri,
            x: 96,
            y: 96,
          },
          {
            id: SEED.concepts.eventSourcing.iri,
            title: SEED.concepts.eventSourcing.label,
            uri: SEED.concepts.eventSourcing.iri,
            x: 408,
            y: 96,
          },
          {
            id: SEED.projects.sempkm.iri,
            title: SEED.projects.sempkm.title,
            uri: SEED.projects.sempkm.iri,
            x: 96,
            y: 288,
          },
          {
            id: SEED.people.alice.iri,
            title: SEED.people.alice.name,
            uri: SEED.people.alice.iri,
            x: 408,
            y: 288,
          },
        ],
        edges: [],
      });
      createdSessions.push(targetPortalId);

      const secondPortalId = await createCanvasSession(ownerRequest, 'Research Synthesis Board', {
        nodes: [
          {
            id: SEED.concepts.semanticWeb.iri,
            title: SEED.concepts.semanticWeb.label,
            uri: SEED.concepts.semanticWeb.iri,
            x: 96,
            y: 96,
          },
        ],
        edges: [],
      });
      createdSessions.push(secondPortalId);

      // Host hub canvas placing Live Blocks & Portal on the left/center so the
      // open Embed Picker popover sits cleanly in the open right area without overlapping cards
      const hubSessionId = await createCanvasSession(ownerRequest, 'Executive Canvas Hub', {
        nodes: [
          {
            id: 'htmx-graph-stats',
            storage: 'ephemeral',
            nodeType: 'htmx-embed',
            title: 'Graph Stats Card',
            uri: '',
            x: 48,
            y: 72,
            width: 324,
            height: 204,
            markdown: '',
            collapsed: false,
            blockType: 'stat-card',
            blockConfig: { label: 'Graph Stats Card' },
          },
          {
            id: 'htmx-type-summary',
            storage: 'ephemeral',
            nodeType: 'htmx-embed',
            title: 'Live Type Summary',
            uri: '',
            x: 48,
            y: 312,
            width: 348,
            height: 248,
            markdown: '',
            collapsed: false,
            blockType: 'sparql-summary',
            blockConfig: { label: 'Live Type Summary' },
          },
          {
            id: 'portal-arch-dive',
            storage: 'ephemeral',
            nodeType: 'portal',
            portalSessionId: targetPortalId,
            title: 'Architecture Deep Dive',
            uri: '',
            x: 432,
            y: 216,
            width: 288,
            height: 124,
            markdown: '',
            collapsed: false,
            portalMeta: { nodeCount: 4 },
          },
          {
            id: SEED.projects.sempkm.iri,
            title: SEED.projects.sempkm.title,
            uri: SEED.projects.sempkm.iri,
            x: 432,
            y: 384,
            width: 288,
            markdown:
              'Executive hub combining live zero-iframe **htmx Graph Stats** with **Nested Canvas Portals** for drill-down exploration.',
            collapsed: false,
          },
        ],
        edges: [
          {
            id: 'hub-link-1',
            source: SEED.projects.sempkm.iri,
            target: 'portal-arch-dive',
            edgeKind: 'ephemeral-link',
            label: 'drill down',
          },
        ],
        viewport: { x: 36, y: 24, zoom: 1 },
      });
      createdSessions.push(hubSessionId);

      await openCanvasSession(page, hubSessionId, 'Executive Canvas Hub', 'light');
      await waitForRdfCardsHydrated(page, 1);

      // Wait until both htmx Live Blocks finish hydrating with live counts (no loading/error states)
      await expect(page.locator('.spatial-htmx-block-loading')).toHaveCount(0, { timeout: 12000 });
      await expect(page.locator('.spatial-htmx-block-error')).toHaveCount(0);
      await expect(
        page.locator('.canvas-htmx-stat-card [data-metric="objects"]'),
      ).toBeVisible({ timeout: 12000 });
      await expect(page.locator('.spatial-node-portal .spatial-portal-enter-btn')).toBeVisible();

      // Open the Embed Picker and activate the Blocks tab so both Blocks & Portals tabs are visible
      await page.click('.canvas-embed-picker-btn');
      const picker = page.locator('.canvas-embed-picker');
      await expect(picker).toBeVisible({ timeout: 5000 });
      await expect(picker.locator('button[data-tab="blocks"]')).toBeVisible();
      await expect(picker.locator('button[data-tab="portals"]')).toBeVisible();
      await picker.locator('button[data-tab="blocks"]').click();
      await expect(picker.locator('.canvas-embed-picker-loading')).toHaveCount(0);
      await expect(picker.locator('.canvas-embed-picker-item--block').first()).toBeVisible();

      // Confirm Embed Picker is fully inside the 1440x900 viewport (not clipped)
      const pickerBox = await picker.boundingBox();
      expect(pickerBox).not.toBeNull();
      expect(pickerBox!.x).toBeGreaterThanOrEqual(0);
      expect(pickerBox!.y).toBeGreaterThanOrEqual(0);
      expect(pickerBox!.x + pickerBox!.width).toBeLessThanOrEqual(VIEWPORT.width);
      expect(pickerBox!.y + pickerBox!.height).toBeLessThanOrEqual(VIEWPORT.height);

      await dismissToasts(page);
      await waitForVisualSettle(page, 400);

      await screenshotLightAndDark(page, '26-spatial-canvas-blocks-portals.png');
    } finally {
      await cleanupCanvasSessions(ownerRequest, createdSessions);
    }
  });

  // ── 27. Dark Mode Spatial Canvas 2.1 Showcase ─────────────────────────────

  test('27 — spatial canvas 2.1 dark mode showcase (RDF cards, Smart Frame, AI Convo & minimap)', async ({
    ownerPage: page,
    ownerRequest,
  }) => {
    const createdSessions: string[] = [];

    try {
      const convoId = 'convo-dark-showcase';
      const sessionId = await createCanvasSession(ownerRequest, 'Spatial Canvas 2.1 Showcase', {
        frames: [
          {
            id: 'frame-dark-core',
            title: 'Core Architecture',
            mode: 'pull',
            x: 48,
            y: 48,
            width: 360,
            height: 492,
            queryConfig: {
              filterTypeLabel: 'Note · Concept',
            },
          },
        ],
        nodes: [
          {
            id: SEED.notes.architecture.iri,
            title: SEED.notes.architecture.title,
            uri: SEED.notes.architecture.iri,
            x: 72,
            y: 120,
            width: 312,
            markdown:
              'Immutable **named-graph events** paired with [[Event Sourcing]] keep every graph mutation auditable and reversible.',
            collapsed: false,
          },
          {
            id: SEED.concepts.eventSourcing.iri,
            title: SEED.concepts.eventSourcing.label,
            uri: SEED.concepts.eventSourcing.iri,
            x: 72,
            y: 336,
            width: 312,
            markdown:
              'Append-only domain event log enabling timeline replay, provenance inspection, and zero-loss projections.',
            collapsed: false,
          },
          {
            id: convoId,
            storage: 'ephemeral',
            nodeType: 'ai-convo',
            title: 'AI Knowledge Synthesis',
            uri: '',
            x: 480,
            y: 72,
            width: 356,
            height: 420,
            markdown: [
              '> **Prompt:** Summarize how Event Sourcing strengthens our Spatial Canvas architecture',
              '',
              '### Key Architectural Synergies',
              '',
              '- **Provenance-First Canvas** — Promoting a draft card writes a clean named-graph event with one-click undo.',
              '- **Live SPARQL Frames** — Pull and Push frames stay continuously aligned with the materialized current graph.',
              '- **Zero-Lock-In Interop** — Export any board to standard Obsidian `.canvas` JSON Canvas 1.0.',
            ].join('\n'),
            collapsed: false,
            convoMeta: {
              contextMode: 'wired',
              model: 'gpt-4o',
              spawnNodes: true,
              turns: [
                {
                  role: 'user',
                  content:
                    'Summarize how Event Sourcing strengthens our Spatial Canvas architecture',
                },
                {
                  role: 'assistant',
                  content: 'Synthesized 3 architectural synergies and spawned follow-up cards.',
                  model: 'gpt-4o',
                  spawnedCount: 2,
                },
              ],
            },
          },
          {
            id: 'dark-synth-note',
            storage: 'ephemeral',
            nodeType: 'mindmap',
            parentId: convoId,
            title: 'Snapshot Compaction',
            uri: '',
            x: 912,
            y: 96,
            width: 264,
            markdown:
              '- Checkpoint materialized graph snapshots periodically\n- Preserve full named-graph audit trail',
            collapsed: false,
            color: 'teal',
          },
          {
            id: 'dark-sticky-checklist',
            storage: 'ephemeral',
            nodeType: 'sticky',
            parentId: 'dark-synth-note',
            title: 'Release Checklist',
            uri: '',
            x: 912,
            y: 288,
            width: 264,
            markdown:
              '- [x] Dark theme tokens & glow wires\n- [x] Interactive Minimap & LOD zoom\n- [ ] Export demo board to `.canvas`',
            collapsed: false,
            color: 'amber',
          },
        ],
        edges: [
          {
            id: 'dark-rdf-1',
            source: SEED.notes.architecture.iri,
            target: SEED.concepts.eventSourcing.iri,
            label: 'subject',
          },
          {
            id: 'dark-cw-1',
            source: SEED.notes.architecture.iri,
            target: convoId,
            edgeKind: 'context-wire',
            label: 'context wire',
          },
          {
            id: 'dark-cw-2',
            source: SEED.concepts.eventSourcing.iri,
            target: convoId,
            edgeKind: 'context-wire',
            label: 'context wire',
          },
          {
            id: 'dark-synth-edge',
            source: convoId,
            target: 'dark-synth-note',
            edgeKind: 'synthesized',
            label: 'synthesized',
          },
          {
            id: 'dark-mm-edge',
            source: 'dark-synth-note',
            target: 'dark-sticky-checklist',
            edgeKind: 'mindmap-branch',
            label: '',
          },
        ],
      });
      createdSessions.push(sessionId);

      await openCanvasSession(page, sessionId, 'Spatial Canvas 2.1 Showcase', 'dark');
      await waitForRdfCardsHydrated(page, 2);

      await expect(page.locator('.spatial-frame--pull')).toBeVisible();
      await expect(page.locator('.spatial-node-ai-convo')).toBeVisible();
      await expect(page.locator('.spatial-minimap svg')).toBeVisible({ timeout: 8000 });
      expect(await page.locator('.spatial-edge-context-wire').count()).toBeGreaterThanOrEqual(2);

      await setTheme(page, 'dark');
      await page.keyboard.press('Escape');
      await fitAndSettleCanvas(page, 500);

      // Verify crisp Dark theme is active before snapping
      const activeTheme = await page.evaluate(() =>
        document.documentElement.getAttribute('data-theme'),
      );
      expect(activeTheme).toBe('dark');

      await page.screenshot({
        path: path.join(SCREENSHOTS_DIR, '27-spatial-canvas-dark.png'),
        fullPage: false,
      });

      // Reset to light mode so subsequent tests start clean
      await setTheme(page, 'light');
    } finally {
      await cleanupCanvasSessions(ownerRequest, createdSessions);
    }
  });
});
