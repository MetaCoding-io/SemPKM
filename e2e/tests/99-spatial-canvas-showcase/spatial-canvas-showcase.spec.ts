/**
 * Spatial Canvas Modernization Showcase & Visual Regression Spec
 *
 * Captures 1440x900 live-browser screenshots across before/after phases into:
 *   docs/spatial-canvas-showcase/{before,after}/*.png
 *
 * Run against the isolated seeded worktree stack:
 *   CAPTURE_PHASE=before npx playwright test tests/99-spatial-canvas-showcase/spatial-canvas-showcase.spec.ts --project=chromium --retries=0
 *   CAPTURE_PHASE=after  npx playwright test tests/99-spatial-canvas-showcase/spatial-canvas-showcase.spec.ts --project=chromium --retries=0
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';
import type { APIRequestContext, Page } from '@playwright/test';
import fs from 'fs';
import path from 'path';

const PHASE = process.env.CAPTURE_PHASE === 'before' ? 'before' : 'after';
const SHOWCASE_DIR = path.resolve(__dirname, `../../../docs/spatial-canvas-showcase/${PHASE}`);
const VIEWPORT = { width: 1440, height: 900 };

function ensureDir(dir: string) {
  fs.mkdirSync(dir, { recursive: true });
}

async function waitForVisualSettle(page: Page, settleMs = 400) {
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

async function dismissToasts(page: Page) {
  await page.evaluate(() => {
    document
      .querySelectorAll('.sempkm-toast, .toast-container, .toast')
      .forEach((el) => el.remove());
  });
}

async function setThemeAndAesthetic(
  page: Page,
  theme: 'light' | 'dark',
  aesthetic: 'studio' | 'ide' | 'editorial' = 'studio',
) {
  await page.evaluate(
    ({ targetTheme, targetAesthetic }) => {
      try {
        localStorage.setItem('sempkm_theme', targetTheme);
        localStorage.setItem('sempkm_aesthetic', targetAesthetic);
      } catch {
        // ignore
      }
      if ((window as any).SemPKM?.setAesthetic) {
        try {
          (window as any).SemPKM.setAesthetic(targetAesthetic);
        } catch {
          // fallback
        }
      }
      if ((window as any).SemPKM?.setTheme) {
        try {
          (window as any).SemPKM.setTheme(targetTheme);
        } catch {
          // fallback
        }
      }
      document.documentElement.setAttribute('data-theme', targetTheme);
      document.documentElement.setAttribute('data-aesthetic', targetAesthetic);
      document.dispatchEvent(
        new CustomEvent('sempkm:theme-changed', { detail: { theme: targetTheme } }),
      );
      document.dispatchEvent(
        new CustomEvent('sempkm:aesthetic-changed', { detail: { aesthetic: targetAesthetic } }),
      );
    },
    { targetTheme: theme, targetAesthetic: aesthetic },
  );
  await waitForVisualSettle(page, 300);
}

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
  await page.waitForTimeout(200);
}

async function openFreshShowcaseCanvas(
  page: Page,
  theme: 'light' | 'dark' = 'dark',
  aesthetic: 'studio' | 'ide' | 'editorial' = 'studio',
) {
  await page.setViewportSize(VIEWPORT);
  await page.addInitScript(
    ({ t, a }) => {
      try {
        localStorage.setItem('sempkm_theme', t);
        localStorage.setItem('sempkm_aesthetic', a);
        localStorage.removeItem('sempkm_workspace_layout_dv');
        localStorage.removeItem('sempkm_workspace_layout');
        sessionStorage.removeItem('sempkm_workspace_layout_dv');
        document.documentElement.setAttribute('data-theme', t);
        document.documentElement.setAttribute('data-aesthetic', a);
      } catch {
        // ignore
      }
    },
    { t: theme, a: aesthetic },
  );

  await page.goto(`${BASE_URL}/browser/`);
  await waitForWorkspace(page);
  await setThemeAndAesthetic(page, theme, aesthetic);
  await collapsePaneIfVisible(page, 'right-pane');
  await collapsePaneIfVisible(page, 'nav-pane');

  await page.evaluate(() => {
    if (typeof (window as any).SemPKM?.openCanvasTab === 'function') {
      (window as any).SemPKM.openCanvasTab();
    }
  });
  await page.waitForSelector('#spatial-canvas-root', { timeout: 15_000 });
  await page.waitForFunction(
    () => Boolean((window as any).SemPKMCanvas?.getActiveInstance?.()?.state?.mounted),
    undefined,
    { timeout: 15_000 },
  );
  await waitForIdle(page);
  await waitForVisualSettle(page, 250);
}

async function createCanvasSession(
  ownerRequest: APIRequestContext,
  name: string,
  documentData: Record<string, any>,
): Promise<string> {
  const resp = await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
    data: { name, document: documentData },
  });
  expect(resp.ok(), `Failed to create canvas session "${name}": ${resp.status()}`).toBeTruthy();
  const data = await resp.json();
  expect(data.session_id).toBeTruthy();
  return data.session_id as string;
}

async function cleanupCanvasSessions(ownerRequest: APIRequestContext, sessionIds: string[]) {
  for (const id of sessionIds) {
    if (!id) continue;
    try {
      await ownerRequest.delete(`${BASE_URL}/api/canvas/sessions/${encodeURIComponent(id)}`);
    } catch {
      // ignore
    }
  }
}

async function waitForRdfCardsHydrated(page: Page, minCount: number) {
  await page.waitForFunction(
    (needed) => {
      const cards = document.querySelectorAll('.spatial-node[data-storage="rdf"]');
      if (cards.length < needed) return false;
      let ready = 0;
      cards.forEach((el) => {
        if (
          el.classList.contains('has-type-accent') ||
          el.querySelector('.spatial-node-type-badge')?.textContent?.trim()
        ) {
          ready += 1;
        }
      });
      return ready >= needed;
    },
    minCount,
    { timeout: 15_000 },
  );
}

async function snap(page: Page, filename: string) {
  ensureDir(SHOWCASE_DIR);
  await dismissToasts(page);
  await waitForVisualSettle(page, 350);
  await page.screenshot({
    path: path.join(SHOWCASE_DIR, filename),
    fullPage: false,
  });
}

test.describe(`Spatial Canvas Showcase (${PHASE})`, () => {
  test('capture all Spatial Canvas showcase scenes with zero runtime errors', async ({
    ownerPage: page,
    ownerRequest,
  }) => {
    test.setTimeout(180_000);
    const pageErrors: string[] = [];
    page.on('pageerror', (err) => pageErrors.push(String(err)));

    const createdSessions: string[] = [];

    try {
      // ── Scene 1: Empty Canvas Shell (Dark & Light) ──────────────────────────
      await openFreshShowcaseCanvas(page, 'dark', 'studio');
      await snap(page, '01-empty-canvas-dark.png');
      await setThemeAndAesthetic(page, 'light', 'studio');
      await snap(page, '01-empty-canvas-light.png');

      // ── Scene 2: Mind-Map, Colored Stickies, Vector Shapes & Annotation Arrows
      const mindmapSessionId = await createCanvasSession(ownerRequest, 'Q3 Architecture & Launch Plan', {
        nodes: [
          {
            id: 'mm_root',
            storage: 'ephemeral',
            nodeType: 'mindmap',
            title: 'Spatial Canvas v3.0 Vision',
            markdown: 'Unify frictionless visual brainstorming with formal **RDF knowledge graphs**.',
            x: 96,
            y: 216,
            width: 260,
            color: '5',
          },
          {
            id: 'mm_c1',
            storage: 'ephemeral',
            nodeType: 'mindmap',
            parentId: 'mm_root',
            title: 'Zero-Friction Sketching',
            markdown: 'Branch thoughts with `Tab` / `Enter` and snap clean with **Tidy**.',
            x: 432,
            y: 72,
            width: 260,
          },
          {
            id: 'mm_c2',
            storage: 'ephemeral',
            nodeType: 'mindmap',
            parentId: 'mm_root',
            title: 'Dual-State Promotion',
            markdown: 'Promote validated drafts into typed **SHACL** objects with one click.',
            x: 432,
            y: 216,
            width: 260,
          },
          {
            id: 'mm_c3',
            storage: 'ephemeral',
            nodeType: 'mindmap',
            parentId: 'mm_root',
            title: 'Live Semantic Lenses',
            markdown: 'Color & badge cards dynamically by status, priority, or SPARQL rule.',
            x: 432,
            y: 360,
            width: 260,
          },
          {
            id: 'sticky_1',
            storage: 'ephemeral',
            nodeType: 'sticky',
            title: 'Design Critique',
            markdown: '- [x] Declutter floating docks\n- [x] Fix shape SVG fills\n- [ ] Ship v3.0 showcase',
            x: 768,
            y: 72,
            width: 260,
            color: '3',
          },
          {
            id: 'shape_diamond',
            storage: 'ephemeral',
            nodeType: 'shape',
            shape: 'diamond',
            title: 'Ready to Formalize?',
            markdown: 'Decision gate',
            x: 768,
            y: 264,
            width: 216,
            height: 144,
            color: '3',
          },
          {
            id: 'shape_ellipse',
            storage: 'ephemeral',
            nodeType: 'shape',
            shape: 'ellipse',
            title: 'Knowledge Core',
            markdown: 'Shared RDF Store',
            x: 1032,
            y: 276,
            width: 204,
            height: 120,
            color: '5',
          },
        ],
        edges: [
          { id: 'mm_e1', source: 'mm_root', target: 'mm_c1', edgeKind: 'mindmap-branch' },
          { id: 'mm_e2', source: 'mm_root', target: 'mm_c2', edgeKind: 'mindmap-branch' },
          { id: 'mm_e3', source: 'mm_root', target: 'mm_c3', edgeKind: 'mindmap-branch' },
          {
            id: 'ann_1',
            source: 'mm_c1',
            target: 'sticky_1',
            edgeKind: 'annotation',
            label: 'informs',
            arrowheads: 'end',
            toEnd: 'arrow',
          },
          {
            id: 'ann_2',
            source: 'mm_c2',
            target: 'shape_diamond',
            edgeKind: 'annotation',
            label: 'needs gate',
            arrowheads: 'end',
            toEnd: 'arrow',
          },
          {
            id: 'ann_3',
            source: 'shape_diamond',
            target: 'shape_ellipse',
            edgeKind: 'annotation',
            label: 'commits',
            arrowheads: 'end',
            toEnd: 'arrow',
          },
        ],
      });
      createdSessions.push(mindmapSessionId);

      // Open Scene 2 session cleanly
      await setThemeAndAesthetic(page, 'dark', 'studio');
      await page.evaluate(
        async ({ sid, sname }) => {
          const select = document.querySelector<HTMLSelectElement>('[data-role="session-select"]');
          if (select && !Array.from(select.options).some((o) => o.value === sid)) {
            const opt = document.createElement('option');
            opt.value = sid;
            opt.textContent = sname;
            select.appendChild(opt);
          }
          await (window as any).SemPKMCanvas.loadSession(sid);
          (window as any).SemPKMCanvas.getActiveInstance()?.resetView?.();
        },
        { sid: mindmapSessionId, sname: 'Q3 Architecture & Launch Plan' },
      );
      await waitForVisualSettle(page, 450);
      await snap(page, '02-mindmap-shapes-stickies-dark.png');

      await setThemeAndAesthetic(page, 'light', 'studio');
      await snap(page, '02-mindmap-shapes-stickies-light.png');

      // ── Scene 3: Smart Frames (Kanban + Push), Semantic Lens, Edges & Live Block
      const framesSessionId = await createCanvasSession(ownerRequest, 'Q3 Architecture — Lenses & Live Board', {
        frames: [
          {
            id: 'frame_kanban',
            title: 'Q3 Architecture Deliverables',
            mode: 'group',
            layout: 'kanban',
            layoutConfig: { groupByProperty: 'status' },
            x: 48,
            y: 72,
            width: 672,
            height: 456,
          },
          {
            id: 'frame_push',
            title: 'Ready for Sign-Off',
            mode: 'push',
            assertConfig: {
              property: 'urn:sempkm:model:basic-pkm:status',
              value: 'active',
            },
            x: 768,
            y: 288,
            width: 336,
            height: 240,
            color: '5',
          },
        ],
        nodes: [
          {
            id: SEED.projects.sempkm.iri,
            uri: SEED.projects.sempkm.iri,
            title: SEED.projects.sempkm.title,
            x: 72,
            y: 156,
            width: 280,
            markdown: 'Release milestone tracking across **Spatial Canvas v3.0** and EventStore undo.',
            shaclChips: [
              { label: 'Status', value: 'In Progress', path: 'status' },
              { label: 'Progress', value: '75%', path: 'progress', isProgress: true, progressPct: 75 },
            ],
          },
          {
            id: SEED.notes.architecture.iri,
            uri: SEED.notes.architecture.iri,
            title: SEED.notes.architecture.title,
            x: 408,
            y: 156,
            width: 280,
            markdown: 'Named-graph event sourcing with atomic undo compensation and provenance.',
            shaclChips: [
              { label: 'Status', value: 'Done', path: 'status' },
              { label: 'Progress', value: '100%', path: 'progress', isProgress: true, progressPct: 100 },
            ],
          },
          {
            id: SEED.notes.graphViz.iri,
            uri: SEED.notes.graphViz.iri,
            title: SEED.notes.graphViz.title,
            x: 72,
            y: 348,
            width: 280,
            markdown: 'Semantic zoom, cluster aggregation, and curved parallel Bézier edges.',
            shaclChips: [
              { label: 'Status', value: 'In Progress', path: 'status' },
              { label: 'Progress', value: '60%', path: 'progress', isProgress: true, progressPct: 60 },
            ],
          },
          {
            id: SEED.notes.kickoff.iri,
            uri: SEED.notes.kickoff.iri,
            title: SEED.notes.kickoff.title,
            x: 408,
            y: 348,
            width: 280,
            markdown: 'Q3 scope alignment with **Alice Chen** and **Bob Martinez**.',
            shaclChips: [
              { label: 'Status', value: 'Done', path: 'status' },
              { label: 'Progress', value: '100%', path: 'progress', isProgress: true, progressPct: 100 },
            ],
          },
          {
            id: 'htmx_stats_demo',
            storage: 'ephemeral',
            nodeType: 'htmx-embed',
            title: 'Graph Stats Card',
            uri: '',
            x: 768,
            y: 72,
            width: 336,
            height: 184,
            blockType: 'stat-card',
            blockConfig: { label: 'Graph Stats Card' },
          },
        ],
        edges: [
          {
            id: 'e_p1',
            source: SEED.projects.sempkm.iri,
            target: SEED.notes.architecture.iri,
            predicate: 'urn:sempkm:model:basic-pkm:hasRelatedNote',
            label: 'urn:sempkm:model:basic-pkm:hasRelatedNote',
            edgeKind: 'rdf-asserted',
          },
          {
            id: 'e_p2',
            source: SEED.projects.sempkm.iri,
            target: SEED.notes.graphViz.iri,
            predicate: 'http://purl.org/dc/terms/references',
            label: 'references',
            edgeKind: 'rdf-asserted',
          },
        ],
      });
      createdSessions.push(framesSessionId);

      await setThemeAndAesthetic(page, 'dark', 'studio');
      await page.evaluate(
        async ({ sid, sname }) => {
          const select = document.querySelector<HTMLSelectElement>('[data-role="session-select"]');
          if (select && !Array.from(select.options).some((o) => o.value === sid)) {
            const opt = document.createElement('option');
            opt.value = sid;
            opt.textContent = sname;
            select.appendChild(opt);
          }
          const inst = (window as any).SemPKMCanvas.getActiveInstance();
          if (inst?.state) inst.state.nodeMetaRequested = {};
          await (window as any).SemPKMCanvas.loadSession(sid);
        },
        { sid: framesSessionId, sname: 'Q3 Architecture — Lenses & Live Board' },
      );
      await waitForRdfCardsHydrated(page, 4);
      await expect(page.locator('.canvas-htmx-stat-card [data-metric="objects"]')).toBeVisible({
        timeout: 12_000,
      });

      // Enable "By Status" Semantic Lens so Auto-Legend & lens rules show cleanly
      await page.locator('[data-role="canvas-lens-menu"]').click();
      const statusLensBtn = page.locator('.spatial-lens-popover .spatial-lens-pill-btn', { hasText: /Status/i });
      if ((await statusLensBtn.count()) > 0) {
        await statusLensBtn.first().click();
      }
      await page.keyboard.press('Escape');

      // Select edge e_p1 and fit viewport cleanly
      await page.evaluate(() => {
        const inst = (window as any).SemPKMCanvas.getActiveInstance();
        if (inst) {
          inst.selectEdge('e_p1');
          inst.resetView();
        }
      });
      await waitForVisualSettle(page, 450);
      await snap(page, '03-smart-frames-lenses-kanban-dark.png');

      await setThemeAndAesthetic(page, 'light', 'studio');
      await snap(page, '03-smart-frames-lenses-kanban-light.png');

      // Extra After-only Aesthetic Feel comparisons on Scene 3
      if (PHASE === 'after') {
        await setThemeAndAesthetic(page, 'dark', 'studio');
        await snap(page, '06-feel-studio-dark.png');
        await setThemeAndAesthetic(page, 'light', 'studio');
        await snap(page, '06-feel-studio-light.png');

        await setThemeAndAesthetic(page, 'dark', 'ide');
        await snap(page, '07-feel-ide-dark.png');
        await setThemeAndAesthetic(page, 'light', 'ide');
        await snap(page, '07-feel-ide-light.png');

        await setThemeAndAesthetic(page, 'dark', 'editorial');
        await snap(page, '08-feel-editorial-dark.png');
        await setThemeAndAesthetic(page, 'light', 'editorial');
        await snap(page, '08-feel-editorial-light.png');

        // Interactive Inspector Rail + Lenses Popover + Selected Card Capsule showcase
        await setThemeAndAesthetic(page, 'dark', 'studio');
        await page.evaluate(() => {
          const inst = (window as any).SemPKMCanvas.getActiveInstance();
          if (inst) {
            inst.selectEdge(null);
            inst.selectNode('urn:sempkm:model:basic-pkm:seed-project-sempkm');
          }
        });
        await page.locator('[data-role="canvas-lens-menu"]').click();
        await waitForVisualSettle(page, 300);
        await snap(page, '09-inspector-rail-and-lenses-popover.png');
        await page.keyboard.press('Escape');
      }

      // Disable By Status lens and legend before Scene 4 so model type accents shine
      await page.mouse.move(720, 48);
      await page.evaluate(() => {
        (document.activeElement as HTMLElement | null)?.blur?.();
        const inst = (window as any).SemPKMCanvas.getActiveInstance();
        if (inst?.toggleLens) inst.toggleLens('By Status', false);
        document.querySelector('.spatial-lens-legend')?.remove();
      });

      // ── Scene 4: 3D-Flipped Card + AI Convo Context Wires + Portal ───────────
      const portalTargetId = await createCanvasSession(ownerRequest, 'Architecture Deep Dive', {
        nodes: [
          { id: SEED.notes.architecture.iri, uri: SEED.notes.architecture.iri, title: SEED.notes.architecture.title, x: 96, y: 96 },
          { id: SEED.concepts.eventSourcing.iri, uri: SEED.concepts.eventSourcing.iri, title: SEED.concepts.eventSourcing.label, x: 384, y: 96 },
        ],
        edges: [],
      });
      createdSessions.push(portalTargetId);

      const aiPortalSessionId = await createCanvasSession(ownerRequest, 'AI Synthesis & Portals', {
        nodes: [
          {
            id: SEED.projects.sempkm.iri,
            uri: SEED.projects.sempkm.iri,
            title: SEED.projects.sempkm.title,
            x: 48,
            y: 96,
            width: 280,
            height: 360,
            showProperties: true,
            marginNotes: 'Review Q3 event-sourcing milestones with Alice and promote top Mind-Map drafts to Notes.',
          },
          {
            id: SEED.concepts.eventSourcing.iri,
            uri: SEED.concepts.eventSourcing.iri,
            title: SEED.concepts.eventSourcing.label,
            x: 48,
            y: 492,
            width: 280,
            markdown: 'Append-only domain event log enabling timeline replay and atomic undo.',
          },
          {
            id: 'ai_convo_demo',
            storage: 'ephemeral',
            nodeType: 'ai-convo',
            title: 'AI Knowledge Synthesis',
            x: 408,
            y: 96,
            width: 348,
            height: 444,
            markdown:
              '> **Prompt:** Summarize how Event Sourcing strengthens Spatial Canvas\n\n### Key Synergies\n- **Provenance-First Canvas** — Promoting a draft writes a clean named-graph event with one-click undo.\n- **Live SPARQL Frames** — Pull and Push frames stay continuously aligned with materialized state.\n- **Zero Lock-In** — Export any board to standard Obsidian `.canvas` JSON Canvas 1.0.',
            convoMeta: { scope: 'wired' },
          },
          {
            id: 'synth_draft',
            storage: 'ephemeral',
            nodeType: 'draft',
            title: 'Snapshot Compaction RFC',
            markdown: '- Checkpoint materialized graph snapshots periodically\n- Preserve full named-graph audit trail',
            x: 840,
            y: 96,
            width: 260,
          },
          {
            id: 'portal_demo',
            storage: 'ephemeral',
            nodeType: 'portal',
            portalSessionId: portalTargetId,
            title: 'Architecture Deep Dive',
            x: 840,
            y: 336,
            width: 260,
            height: 124,
            portalMeta: { nodeCount: 2 },
          },
        ],
        edges: [
          {
            id: 'cw_1',
            source: SEED.projects.sempkm.iri,
            target: 'ai_convo_demo',
            edgeKind: 'context-wire',
            label: 'context wire',
          },
          {
            id: 'cw_2',
            source: SEED.concepts.eventSourcing.iri,
            target: 'ai_convo_demo',
            edgeKind: 'context-wire',
            label: 'context wire',
          },
          {
            id: 'syn_1',
            source: 'ai_convo_demo',
            target: 'synth_draft',
            edgeKind: 'synthesized',
            label: 'synthesized',
          },
          {
            id: 'link_portal',
            source: 'synth_draft',
            target: 'portal_demo',
            edgeKind: 'ephemeral-link',
            label: 'drill down',
          },
        ],
      });
      createdSessions.push(aiPortalSessionId);

      await setThemeAndAesthetic(page, 'dark', 'studio');
      await page.evaluate(
        async ({ sid, sname }) => {
          const select = document.querySelector<HTMLSelectElement>('[data-role="session-select"]');
          if (select && !Array.from(select.options).some((o) => o.value === sid)) {
            const opt = document.createElement('option');
            opt.value = sid;
            opt.textContent = sname;
            select.appendChild(opt);
          }
          const inst = (window as any).SemPKMCanvas.getActiveInstance();
          if (inst?.state) inst.state.nodeMetaRequested = {};
          await (window as any).SemPKMCanvas.loadSession(sid);
        },
        { sid: aiPortalSessionId, sname: 'AI Synthesis & Portals' },
      );
      await waitForRdfCardsHydrated(page, 2);
      // Wait for back-face SHACL properties to load on flipped card
      await page.waitForSelector('.spatial-node.is-flipped .prop-row', { timeout: 12_000 });
      await page.evaluate(() => {
        (window as any).SemPKMCanvas.getActiveInstance()?.resetView?.();
      });
      await waitForVisualSettle(page, 500);
      await snap(page, '04-card-flip-ai-portals-dark.png');

      // ── Scene 5: Narrative Trail Presentation Player ────────────────────────
      const trailSessionId = await createCanvasSession(ownerRequest, 'Architecture Sign-Off Trail', {
        frames: [
          {
            id: 'frame_trail',
            title: 'Q3 Architecture Sign-Off',
            mode: 'group',
            x: 72,
            y: 96,
            width: 960,
            height: 360,
          },
        ],
        nodes: [
          {
            id: SEED.projects.sempkm.iri,
            uri: SEED.projects.sempkm.iri,
            title: SEED.projects.sempkm.title,
            x: 96,
            y: 168,
            width: 260,
            markdown: 'Q3 release delivery anchoring Spatial Canvas v3.0 and EventStore undo.',
          },
          {
            id: SEED.notes.architecture.iri,
            uri: SEED.notes.architecture.iri,
            title: SEED.notes.architecture.title,
            x: 420,
            y: 168,
            width: 260,
            markdown: 'Event-sourced named graphs make every promotion and edge upgrade 1-click undoable.',
          },
          {
            id: SEED.notes.graphViz.iri,
            uri: SEED.notes.graphViz.iri,
            title: SEED.notes.graphViz.title,
            x: 744,
            y: 168,
            width: 260,
            markdown: 'Live Lenses, Kanban frames, and 1,000-card culling keep boards responsive at scale.',
          },
        ],
        edges: [
          {
            id: 'tr_e1',
            source: SEED.projects.sempkm.iri,
            target: SEED.notes.architecture.iri,
            predicate: 'http://purl.org/dc/terms/references',
            label: 'references',
            edgeKind: 'rdf-asserted',
          },
          {
            id: 'tr_e2',
            source: SEED.notes.architecture.iri,
            target: SEED.notes.graphViz.iri,
            predicate: 'urn:sempkm:model:basic-pkm:buildsOn',
            label: 'buildsOn',
            edgeKind: 'rdf-asserted',
          },
        ],
      });
      createdSessions.push(trailSessionId);

      const trailCreateRes = await ownerRequest.post(`${BASE_URL}/api/canvas/${trailSessionId}/trails`, {
        data: {
          id: 'trail_signoff',
          title: 'Architecture Sign-Off',
          stops: [
            {
              id: 's1',
              targetNodeOrFrameId: SEED.projects.sempkm.iri,
              targetType: 'node',
              viewport: { x: 0, y: 0, zoom: 1 },
              narration: 'Stop 1: Core Spatial Canvas v3.0 milestone delivery.',
            },
            {
              id: 's2',
              targetNodeOrFrameId: SEED.notes.architecture.iri,
              targetType: 'node',
              viewport: { x: 0, y: 0, zoom: 1 },
              narration: 'Stop 2: Event-sourced undo guarantees every promotion and edge upgrade is reversible.',
            },
            {
              id: 's3',
              targetNodeOrFrameId: SEED.notes.graphViz.iri,
              targetType: 'node',
              viewport: { x: 0, y: 0, zoom: 1 },
              narration: 'Stop 3: Live Lenses and AABB culling keep large boards silky smooth.',
            },
          ],
        },
      });
      expect(trailCreateRes.ok()).toBeTruthy();

      await setThemeAndAesthetic(page, 'dark', 'studio');
      await page.evaluate(
        async ({ sid, sname }) => {
          const select = document.querySelector<HTMLSelectElement>('[data-role="session-select"]');
          if (select && !Array.from(select.options).some((o) => o.value === sid)) {
            const opt = document.createElement('option');
            opt.value = sid;
            opt.textContent = sname;
            select.appendChild(opt);
          }
          const inst = (window as any).SemPKMCanvas.getActiveInstance();
          if (inst?.state) inst.state.nodeMetaRequested = {};
          await (window as any).SemPKMCanvas.loadSession(sid);
        },
        { sid: trailSessionId, sname: 'Architecture Sign-Off Trail' },
      );
      await waitForRdfCardsHydrated(page, 3);
      const firstTrailBadge = page.locator(
        `.spatial-node[data-node-id="${SEED.projects.sempkm.iri}"] .spatial-card-trail-badge`,
      );
      await expect(firstTrailBadge).toBeVisible({ timeout: 10_000 });
      await firstTrailBadge.click();
      await expect(page.locator('.spatial-trail-player')).toBeVisible({ timeout: 5_000 });
      await page.keyboard.press('ArrowRight');
      await expect(page.locator('.spatial-trail-player')).toContainText('Stop 2');
      await page.evaluate(() => {
        (window as any).SemPKMCanvas.getActiveInstance()?.resetView?.();
      });
      await waitForVisualSettle(page, 400);
      await snap(page, '05-trail-presentation-player-dark.png');
      await page.keyboard.press('Escape');

      expect(pageErrors).toEqual([]);
    } finally {
      await cleanupCanvasSessions(ownerRequest, createdSessions);
    }
  });
});
