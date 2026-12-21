/**
 * Wave 9 GUI Screenshot Refresh & Showcase Capture Suite (GH #111)
 *
 * Captures genuine 1440x900 light & dark screenshots against the live Slot 4
 * (--seed-demo) stack after verifying real rendered DOM/canvas bounding boxes
 * and zero broken/404/empty views.
 *
 * Outputs:
 *   - Light variants -> e2e/screenshots/*.png and docs/guide/images/*.png
 *   - Dark variants  -> e2e/screenshots/*-dark.png and docs/screenshots/*-dark.png
 *     (plus 12-dark-mode-graph.png in docs/guide/images/ as well)
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED, TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle, waitForElement } from '../../helpers/wait-for';
import {
  openObjectTab,
  openViewTab,
  openGenericViewTab,
  openDashboardTab,
} from '../../helpers/dockview';
import { SEL } from '../../helpers/selectors';
import type { APIRequestContext, Page } from '@playwright/test';
import path from 'path';
import fs from 'fs';

const REPO_ROOT = path.resolve(__dirname, '../../..');
const E2E_SHOTS = path.join(REPO_ROOT, 'e2e/screenshots');
const DOCS_SHOTS = path.join(REPO_ROOT, 'docs/screenshots');
const GUIDE_IMGS = path.join(REPO_ROOT, 'docs/guide/images');

const VIEWPORT = { width: 1440, height: 900 };

const BPKM = 'urn:sempkm:model:basic-pkm:';
const CRM = 'urn:sempkm:model:crm:';
const ZK = 'urn:sempkm:model:zettelkasten:';
const RES = 'urn:sempkm:model:research:';
const BP = 'urn:sempkm:model:business-planning:';
const PPV = 'urn:sempkm:model:ppv:';
const DCTERMS = 'http://purl.org/dc/terms/';

const PAPER_TITLE = 'Semantic Knowledge Graphs for Long-Lived Research Synthesis';
const VFS_MOUNT_PATH = 'notes-by-type-year';
const VFS_MOUNT_NAME = 'Notes by Type & Year';

function buildRichResearchPdfBuffer(): Buffer {
  const lines = [
    PAPER_TITLE,
    'Authors: Hogan, A.; Blomqvist, E.; Lin, M. (2024)',
    'DOI: 10.5555/sempkm-kg-2024',
    'Abstract',
    'Event-sourced RDF knowledge graphs preserve scholarly provenance across',
    'long-running literature reviews. By linking claims directly to typed',
    'supporting and refuting evidence, researchers audit conclusions without',
    'losing source context.',
    '1. Empirical Findings',
    'Task completion time dropped by 34% when analysts extracted atomic claims',
    'inside a split-pane PDF and text reader with inline SHACL validation.',
    'Cross-model edges connect papers to Zettelkasten permanent notes and',
    'active research projects, eliminating fragmented citation spreadsheets.',
  ];
  const cmds = ['BT', '/F1 11 Tf', '64 730 Td'];
  lines.forEach((line, idx) => {
    const esc = line.replace(/\\/g, '\\\\').replace(/\(/g, '\\(').replace(/\)/g, '\\)');
    if (idx > 0) cmds.push('0 -18 Td');
    cmds.push(`(${esc}) Tj`);
  });
  cmds.push('ET');
  const streamText = cmds.join('\n');

  const objs = [
    '1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n',
    '2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n',
    '3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>\nendobj\n',
    `4 0 obj\n<< /Length ${Buffer.byteLength(streamText, 'latin1')} >>\nstream\n${streamText}\nendstream\nendobj\n`,
    `5 0 obj\n<< /Title (${PAPER_TITLE}) /Author (Hogan, A.; Blomqvist, E.; Lin, M.) /Subject (Event-sourced RDF knowledge graphs preserve scholarly provenance across long-running literature reviews.) /CreationDate (D:20240615120000Z) >>\nendobj\n`,
  ];

  let out = '%PDF-1.4\n';
  const offsets: number[] = [0];
  for (const obj of objs) {
    offsets.push(Buffer.byteLength(out, 'latin1'));
    out += obj;
  }
  const xrefPos = Buffer.byteLength(out, 'latin1');
  out += `xref\n0 ${objs.length + 1}\n0000000000 65535 f \n`;
  for (let i = 1; i < offsets.length; i++) {
    out += `${String(offsets[i]).padStart(10, '0')} 00000 n \n`;
  }
  out += `trailer\n<< /Size ${objs.length + 1} /Root 1 0 R /Info 5 0 R >>\nstartxref\n${xrefPos}\n%%EOF\n`;
  return Buffer.from(out, 'latin1');
}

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

async function dismissToasts(page: Page) {
  await page.evaluate(() => {
    document
      .querySelectorAll('.sempkm-toast, .toast-container, .toast')
      .forEach((el) => el.remove());
  });
}

async function setTheme(page: Page, theme: 'light' | 'dark') {
  await page.evaluate((targetTheme) => {
    localStorage.setItem('sempkm_theme', targetTheme);
    if ((window as any).SemPKM && typeof (window as any).SemPKM.setTheme === 'function') {
      try {
        (window as any).SemPKM.setTheme(targetTheme);
      } catch {
        // fallback below
      }
    }
    document.documentElement.setAttribute('data-theme', targetTheme);
    document.dispatchEvent(new CustomEvent('sempkm:theme-changed', { detail: { theme: targetTheme } }));
    window.dispatchEvent(new CustomEvent('sempkm:theme-changed', { detail: { theme: targetTheme } }));
  }, theme);
  await waitForVisualSettle(page, 350);
}

async function openCleanWorkspace(page: Page, theme: 'light' | 'dark' = 'light') {
  await page.setViewportSize(VIEWPORT);
  await page.addInitScript((initialTheme) => {
    try {
      localStorage.setItem('sempkm_theme', initialTheme);
      localStorage.removeItem('sempkm_workspace_layout_dv');
      localStorage.removeItem('sempkm_workspace_layout');
      sessionStorage.removeItem('sempkm_workspace_layout_dv');
      document.documentElement.setAttribute('data-theme', initialTheme);
    } catch {
      // ignore
    }
  }, theme);
  await page.goto(`${BASE_URL}/browser/`);
  await waitForWorkspace(page);
  await page.mouse.move(720, 450);
  await page.evaluate(() => {
    const sb = document.getElementById('app-sidebar');
    if (sb) {
      sb.classList.remove('is-hover-expanded');
      sb.removeAttribute('data-hover-expanded');
    }
    const layout = document.querySelector('.dashboard-layout, .workspace-layout');
    if (layout) {
      layout.classList.remove('sidebar-hover-expanded');
      layout.classList.add('sidebar-collapsed');
    }
  });
  await setTheme(page, theme);
  await waitForIdle(page);
  await waitForVisualSettle(page, 600);
}

async function expandNavTree(page: Page, maxSections = 6) {
  const sections = page.locator('[data-testid="nav-section"]');
  const count = Math.min(await sections.count(), maxSections);
  for (let i = 0; i < count; i++) {
    const sec = sections.nth(i);
    const expanded = await sec.getAttribute('aria-expanded');
    if (expanded !== 'true') {
      await sec.click();
      await page.waitForTimeout(350);
    }
  }
  await waitForIdle(page);
  await waitForVisualSettle(page, 400);
}

async function assertBox(
  page: Page,
  selector: string,
  minWidth: number,
  minHeight: number,
  label: string,
) {
  const loc = page.locator(selector).first();
  await expect(loc, `${label}: ${selector} must be visible`).toBeVisible({ timeout: 15000 });
  const box = await loc.boundingBox();
  expect(box, `${label}: ${selector} must have a boundingBox`).not.toBeNull();
  expect(box!.width, `${label}: width ${box!.width} < ${minWidth}`).toBeGreaterThanOrEqual(minWidth);
  expect(box!.height, `${label}: height ${box!.height} < ${minHeight}`).toBeGreaterThanOrEqual(minHeight);
}

async function assertNotBrokenPage(page: Page) {
  const bodyText = await page.locator('body').innerText();
  expect(bodyText).not.toContain('404 Not Found');
  expect(bodyText).not.toContain('Internal Server Error');
  expect(bodyText).not.toContain('Request failed (400)');
  const errBlocks = await page.locator('.dashboard-block-error:visible').count();
  expect(errBlocks, 'Visible .dashboard-block-error found on page').toBe(0);
  const statErrors = await page.evaluate(() => {
    return Array.from(document.querySelectorAll('.dashboard-stat-value, [data-stat-target]'))
      .filter((el) => (el.textContent || '').trim() === 'Error').length;
  });
  expect(statErrors, 'Stat card rendered Error').toBe(0);
}

function copyIfExists(src: string, dst: string) {
  fs.mkdirSync(path.dirname(dst), { recursive: true });
  fs.copyFileSync(src, dst);
}

async function capturePair(
  page: Page,
  baseName: string,
  opts: {
    verifySelector: string;
    minWidth: number;
    minHeight: number;
    saveDarkToDocs?: boolean;
    saveLightToGuide?: boolean;
    darkOnlyGuideFilename?: string;
    onlyTheme?: 'dark' | 'light';
    afterThemeSwitch?: (theme: 'light' | 'dark') => Promise<void>;
  },
) {
  fs.mkdirSync(E2E_SHOTS, { recursive: true });
  fs.mkdirSync(DOCS_SHOTS, { recursive: true });
  fs.mkdirSync(GUIDE_IMGS, { recursive: true });

  const saveDarkToDocs = opts.saveDarkToDocs !== false;
  const saveLightToGuide = opts.saveLightToGuide !== false;

  if (opts.onlyTheme !== 'dark') {
    await setTheme(page, 'light');
    if (opts.afterThemeSwitch) await opts.afterThemeSwitch('light');
    await page.mouse.move(VIEWPORT.width - 4, VIEWPORT.height - 4);
    await page.evaluate(() => {
      const sb = document.getElementById('app-sidebar');
      if (sb) {
        sb.classList.remove('is-hover-expanded');
        sb.removeAttribute('data-hover-expanded');
      }
      const layout = document.querySelector('.dashboard-layout, .workspace-layout');
      if (layout) layout.classList.remove('sidebar-hover-expanded');
    });
    await dismissToasts(page);
    await waitForVisualSettle(page, 400);
    await assertNotBrokenPage(page);
    await assertBox(page, opts.verifySelector, opts.minWidth, opts.minHeight, `${baseName} (light)`);

    const lightE2E = path.join(E2E_SHOTS, `${baseName}.png`);
    await page.screenshot({ path: lightE2E, fullPage: false });
    if (saveLightToGuide) {
      copyIfExists(lightE2E, path.join(GUIDE_IMGS, `${baseName}.png`));
    }
  }

  if (opts.onlyTheme !== 'light') {
    await setTheme(page, 'dark');
    if (opts.afterThemeSwitch) await opts.afterThemeSwitch('dark');
    await page.mouse.move(VIEWPORT.width - 4, VIEWPORT.height - 4);
    await page.evaluate(() => {
      const sb = document.getElementById('app-sidebar');
      if (sb) {
        sb.classList.remove('is-hover-expanded');
        sb.removeAttribute('data-hover-expanded');
      }
      const layout = document.querySelector('.dashboard-layout, .workspace-layout');
      if (layout) layout.classList.remove('sidebar-hover-expanded');
    });
    await dismissToasts(page);
    await waitForVisualSettle(page, 400);
    await assertNotBrokenPage(page);
    await assertBox(page, opts.verifySelector, opts.minWidth, opts.minHeight, `${baseName} (dark)`);

    const darkName = opts.darkOnlyGuideFilename || `${baseName}-dark.png`;
    const darkE2E = path.join(E2E_SHOTS, darkName);
    await page.screenshot({ path: darkE2E, fullPage: false });
    if (saveDarkToDocs) {
      copyIfExists(darkE2E, path.join(DOCS_SHOTS, darkName));
    }
    if (opts.darkOnlyGuideFilename) {
      copyIfExists(darkE2E, path.join(GUIDE_IMGS, opts.darkOnlyGuideFilename));
    }
  }
}

async function ensureModelInstalled(ownerRequest: APIRequestContext, modelId: string) {
  const modelsResp = await ownerRequest.get(`${BASE_URL}/admin/models`);
  expect(modelsResp.ok()).toBeTruthy();
  const html = await modelsResp.text();
  if (!html.includes(`/admin/models/${modelId}/refresh-artifacts`)) {
    const installResp = await ownerRequest.post(`${BASE_URL}/admin/models/install`, {
      form: { path: `/app/models/${modelId}` },
    });
    expect(installResp.ok(), `Install model ${modelId}`).toBeTruthy();
  } else {
    const refreshResp = await ownerRequest.post(`${BASE_URL}/admin/models/${modelId}/refresh-artifacts`);
    expect(refreshResp.ok(), `Refresh artifacts ${modelId}`).toBeTruthy();
  }
}

async function ensureRichResearchPaper(ownerPage: Page, ownerRequest: APIRequestContext): Promise<string> {
  const checkResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
    data: {
      query: `
        PREFIX res: <${RES}>
        SELECT ?p WHERE {
          GRAPH <urn:sempkm:current> {
            ?p a res:Paper ;
               res:title "${PAPER_TITLE}" .
          }
        } LIMIT 1
      `,
    },
  });
  if (checkResp.ok()) {
    const json = await checkResp.json();
    const existing = json.results?.bindings?.[0]?.p?.value;
    if (existing) {
      const pdfResp = await ownerRequest.get(
        `${BASE_URL}/browser/research/paper/pdf?iri=${encodeURIComponent(existing)}`,
      );
      if (pdfResp.status() === 200) return existing;
    }
  }

  // Upload rich PDF via Research Import modal for authentic PDF + text extraction
  await openCleanWorkspace(ownerPage, 'light');
  await ownerPage.keyboard.press('Alt+k');
  const cmdInput = ownerPage.locator('.sempkm-cmdp-input');
  await expect(cmdInput).toBeVisible({ timeout: 5000 });
  await cmdInput.fill('Import Paper');
  await expect(ownerPage.locator('.sempkm-cmdp-item[data-id="research-import-paper"]')).toBeVisible({ timeout: 5000 });
  await cmdInput.press('Enter');

  const dialog = ownerPage.locator('[data-testid="research-import-dialog"]');
  await expect(dialog).toBeVisible({ timeout: 10000 });
  await dialog.locator('[data-testid="res-tab-pdf"]').click();

  const pdfBuf = buildRichResearchPdfBuffer();
  const [previewResp] = await Promise.all([
    ownerPage.waitForResponse(
      (r) => r.url().includes('/browser/research/import/preview') && r.request().method() === 'POST',
      { timeout: 15000 },
    ),
    dialog.locator('[data-testid="res-import-pdf-input"]').setInputFiles({
      name: 'semantic-knowledge-graphs-2024.pdf',
      mimeType: 'application/pdf',
      buffer: pdfBuf,
    }),
  ]);
  expect(previewResp.ok()).toBeTruthy();

  const [importResp] = await Promise.all([
    ownerPage.waitForResponse(
      (r) => r.url().includes('/browser/research/import') && !r.url().includes('/preview') && r.request().method() === 'POST',
      { timeout: 15000 },
    ),
    dialog.locator('[data-testid="res-import-submit-btn"]').click(),
  ]);
  expect(importResp.status()).toBe(201);
  const importJson = await importResp.json();
  expect(importJson.hasPdf).toBe(true);
  const paperIri = importJson.iri as string;

  // Open Split-Pane Reader and extract a Claim + Supporting Evidence + Refuting Evidence
  const paperTab = ownerPage.locator(`.object-tab[data-object-iri="${paperIri}"]`);
  await expect(paperTab).toBeVisible({ timeout: 10000 });
  await paperTab.locator('[data-testid="paper-reader-toggle"]').click();
  const split = paperTab.locator('[data-testid="paper-reader-split"]');
  await expect(split).toBeVisible({ timeout: 10000 });

  await split.locator('[data-testid="claim-statement-input"]').fill(
    'Split-pane readers with typed provenance accelerate scholarly claim synthesis by 34%.',
  );
  await split.locator('[data-testid="claim-confidence-select"]').selectOption('supported');
  await split.locator('[data-testid="claim-rationale-input"]').fill(
    'Analysts retained source quotes inline while preserving full SHACL validation.',
  );
  await split.locator('.res-inline-evidence-details summary').click();
  await split.locator('[data-testid="claim-quote-input"]').fill(
    'Task completion time dropped by 34% when analysts extracted atomic claims inside a split-pane PDF and text reader.',
  );

  const [claimResp] = await Promise.all([
    ownerPage.waitForResponse(
      (r) => r.url().includes('/browser/research/claims') && r.request().method() === 'POST',
      { timeout: 10000 },
    ),
    split.locator('[data-testid="submit-claim-btn"]').click(),
  ]);
  expect(claimResp.status()).toBe(201);
  const claimJson = await claimResp.json();
  const claimIri = claimJson.claimIri as string;

  await split.locator('[data-testid="extract-tab-evidence"]').click();
  await split.locator('[data-testid="evidence-claim-select"]').selectOption(claimIri);
  await split.locator('[data-testid="evidence-polarity-select"]').selectOption('refutes');
  await split.locator('[data-testid="evidence-description-input"]').fill(
    'Requires initial SHACL model familiarity before teams reach peak extraction throughput.',
  );
  await split.locator('[data-testid="evidence-source-input"]').fill('Section 1, p. 1');

  const [evResp] = await Promise.all([
    ownerPage.waitForResponse(
      (r) => r.url().includes('/browser/research/evidence') && r.request().method() === 'POST',
      { timeout: 10000 },
    ),
    split.locator('[data-testid="submit-evidence-btn"]').click(),
  ]);
  expect(evResp.status()).toBe(201);

  return paperIri;
}

async function ensureTemplateVfsMount(ownerRequest: APIRequestContext) {
  const listResp = await ownerRequest.get(`${BASE_URL}/api/vfs/mounts`);
  expect(listResp.ok()).toBeTruthy();
  const mounts = await listResp.json();
  if (mounts.some((m: any) => m.path === VFS_MOUNT_PATH)) {
    return;
  }
  const createResp = await ownerRequest.post(`${BASE_URL}/api/vfs/mounts`, {
    data: {
      name: VFS_MOUNT_NAME,
      path: VFS_MOUNT_PATH,
      strategy: 'template',
      path_template: '{type}/{year}/{slug}.md',
      sparql_scope: 'all',
      visibility: 'shared',
    },
  });
  expect(createResp.status()).toBe(201);
}

async function ensureZettelBranch(ownerRequest: APIRequestContext) {
  const branchRootIri = 'urn:sempkm:model:zettelkasten:demo-chain-3';
  const askResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
    data: {
      query: `ASK { GRAPH <urn:sempkm:current> { <${branchRootIri}> a ?t } }`,
    },
  });
  if (askResp.ok()) {
    const json = await askResp.json();
    if (json.boolean) return;
  }

  const notes = [
    {
      iri: 'urn:sempkm:model:zettelkasten:demo-chain-3',
      title: 'Provenance in Personal Knowledge Graphs',
      seq: '3',
      body: 'Every permanent note should trace back to its source literature and empirical evidence.',
    },
    {
      iri: 'urn:sempkm:model:zettelkasten:demo-chain-3-1',
      title: 'Event Sourcing vs Mutable Triple Stores',
      seq: '3.1',
      body: 'Immutable event graphs preserve who asserted a claim, when, and under which schema version.',
    },
    {
      iri: 'urn:sempkm:model:zettelkasten:demo-chain-3-1a',
      title: 'Named Event Graphs for Auditability',
      seq: '3.1a',
      body: 'Storing each transaction in its own named graph makes diffs, provenance, and one-click undo trivial.',
    },
    {
      iri: 'urn:sempkm:model:zettelkasten:demo-chain-3-1b',
      title: 'Materialized Current-State Snapshots',
      seq: '3.1b',
      body: 'Query engines read a single materialized current graph so SPARQL views remain sub-10ms.',
    },
    {
      iri: 'urn:sempkm:model:zettelkasten:demo-chain-3-1a1',
      title: 'Time-Travel Reasoning Over Claim Revisions',
      seq: '3.1a1',
      body: 'Comparing historical snapshots shows how confidence shifts as new evidence arrives.',
      supports: `${ZK}seed-perm-emergent-structure`,
    },
  ];

  const commands = notes.map((n) => {
    const props: Record<string, string> = {
      [`${DCTERMS}title`]: n.title,
      [`${ZK}body`]: n.body,
      [`${ZK}sequenceId`]: n.seq,
    };
    if (n.supports) props[`${ZK}supports`] = n.supports;
    return {
      command: 'object.create',
      params: {
        iri: n.iri,
        type: `${ZK}PermanentNote`,
        properties: props,
      },
    };
  });

  const resp = await ownerRequest.post(`${BASE_URL}/api/commands/bulk`, {
    data: { commands, summary: 'Seed Zettel Tree showcase branch' },
  });
  expect(resp.ok()).toBeTruthy();
}

async function collapseRightPane(page: Page) {
  await page.evaluate(() => {
    const rp = document.getElementById('right-pane');
    if (rp && !rp.classList.contains('collapsed')) {
      (rp.querySelector('.pane-close-btn') as HTMLElement | null)?.click();
    }
  });
  await page.waitForTimeout(250);
}

async function collapseLeftPane(page: Page) {
  await page.evaluate(() => {
    const np = document.getElementById('nav-pane');
    if (np && np.style.display !== 'none' && !np.classList.contains('collapsed')) {
      const btn = np.querySelector('.pane-close-btn, [data-action="toggle-nav-pane"]') as HTMLElement | null;
      if (btn) btn.click();
      else if (typeof (window as any).SemPKM?.toggleNavPane === 'function') (window as any).SemPKM.toggleNavPane();
    }
  });
  await page.waitForTimeout(250);
}

async function ensureFavorites(ownerRequest: APIRequestContext) {
  const listResp = await ownerRequest.get(`${BASE_URL}/browser/favorites/list`);
  const listHtml = listResp.ok() ? await listResp.text() : '';
  for (const iri of [SEED.projects.sempkm.iri, SEED.notes.architecture.iri]) {
    if (!listHtml.includes(iri)) {
      await ownerRequest.post(`${BASE_URL}/browser/favorites/toggle`, {
        form: { object_iri: iri },
      }).catch(() => {});
    }
  }
}

async function ensureSavedCanvas(ownerRequest: APIRequestContext) {
  const listResp = await ownerRequest.get(`${BASE_URL}/api/canvas/sessions/list`);
  if (listResp.ok()) {
    const json = await listResp.json();
    const sessions: Array<{ id: string; name?: string }> = json.sessions || [];
    if (sessions.length > 1) {
      // Remove duplicate showcase canvases created during prior runs, keep first
      for (let i = 1; i < sessions.length; i++) {
        await ownerRequest.delete(`${BASE_URL}/api/canvas/sessions/${encodeURIComponent(sessions[i].id)}`).catch(() => {});
      }
    }
    if (sessions.length >= 1) return;
  }
  await ownerRequest.post(`${BASE_URL}/api/canvas/sessions`, {
    data: {
      name: 'Knowledge Graph Architecture',
      document: {
        nodes: [
          { id: 'n1', iri: SEED.projects.sempkm.iri, title: SEED.projects.sempkm.title, x: 120, y: 120, width: 260, height: 140 },
          { id: 'n2', iri: SEED.notes.architecture.iri, title: SEED.notes.architecture.title, x: 460, y: 120, width: 260, height: 140 },
        ],
        edges: [{ id: 'e1', source: 'n1', target: 'n2', label: 'hasNote' }],
      },
    },
  }).catch(() => {});
}

test.describe('Wave 9 GUI Refresh & Showcase Screenshots (1440x900)', () => {
  test.describe.configure({ mode: 'serial' });
  test.setTimeout(180_000);

  let richPaperIri = '';

  test('00 — prepare Slot 4 stack (models, PDF paper, template VFS mount, Zettel chain)', async ({
    ownerPage,
    ownerRequest,
  }) => {
    await ensureModelInstalled(ownerRequest, 'business-planning');
    await ensureModelInstalled(ownerRequest, 'ppv');
    await ensureModelInstalled(ownerRequest, 'zettelkasten');
    await ensureModelInstalled(ownerRequest, 'research');

    richPaperIri = await ensureRichResearchPaper(ownerPage, ownerRequest);
    await ensureTemplateVfsMount(ownerRequest);
    await ensureZettelBranch(ownerRequest);
    await ensureFavorites(ownerRequest);
    await ensureSavedCanvas(ownerRequest);
    expect(richPaperIri).toBeTruthy();
  });

  test('01 — workspace overview', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await expandNavTree(ownerPage, 6);
    await capturePair(ownerPage, '01-workspace-overview', {
      verifySelector: SEL.workspace.container,
      minWidth: 1350,
      minHeight: 850,
    });
  });

  test('02 — object read view (Project)', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await expandNavTree(ownerPage, 3);
    await openObjectTab(ownerPage, SEED.projects.sempkm.iri, SEED.projects.sempkm.title, 'read');
    await waitForIdle(ownerPage);

    // Expand properties table so metadata is visible in read view
    const propsBadge = ownerPage.locator('.properties-toggle-badge').first();
    if (await propsBadge.isVisible().catch(() => false)) {
      const expanded = await propsBadge.getAttribute('aria-expanded');
      if (expanded !== 'true') await propsBadge.click();
    }
    await waitForVisualSettle(ownerPage, 500);

    await capturePair(ownerPage, '02-object-read-project', {
      verifySelector: `.object-tab[data-object-iri="${SEED.projects.sempkm.iri}"]`,
      minWidth: 500,
      minHeight: 400,
    });
  });

  test('03 — object edit form (Wave 5 SHACL form + Wave 8 slide-over Properties Sheet)', async ({
    ownerPage,
  }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await expandNavTree(ownerPage, 3);
    await openObjectTab(ownerPage, SEED.projects.sempkm.iri, SEED.projects.sempkm.title, 'read');
    await waitForIdle(ownerPage);

    const tab = ownerPage.locator(`.object-tab[data-object-iri="${SEED.projects.sempkm.iri}"]`);
    await tab.locator('[data-testid="edit-properties-btn"]').click();
    await expect(tab.locator('[data-testid="properties-sheet"].is-open')).toBeVisible({ timeout: 10000 });
    await waitForVisualSettle(ownerPage, 500);

    await capturePair(ownerPage, '03-object-edit-form', {
      verifySelector: '[data-testid="properties-sheet"].is-open .object-form-container',
      minWidth: 350,
      minHeight: 400,
    });
  });

  test('04 — type picker', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await ownerPage.evaluate(() => {
      if ((window as any).SemPKM?.showTypePicker) {
        (window as any).SemPKM.showTypePicker();
      }
    });
    await waitForElement(ownerPage, '[data-testid="type-picker"]');
    await waitForVisualSettle(ownerPage, 500);

    await capturePair(ownerPage, '04-type-picker', {
      verifySelector: '[data-testid="type-picker"]',
      minWidth: 500,
      minHeight: 350,
    });
  });

  test('05 — create note form', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await ownerPage.evaluate(() => {
      if ((window as any).SemPKM?.showTypePicker) {
        (window as any).SemPKM.showTypePicker();
      }
    });
    await waitForElement(ownerPage, '[data-testid="type-picker"]');
    await ownerPage.locator('[data-testid="type-option"]:has(.type-card-label:text-is("Note"))').first().click();
    await waitForElement(ownerPage, '[data-testid="object-form"]');
    await waitForIdle(ownerPage);
    await waitForVisualSettle(ownerPage, 500);

    await capturePair(ownerPage, '05-create-note-form', {
      verifySelector: '[data-testid="object-form"]',
      minWidth: 350,
      minHeight: 350,
    });
  });

  test('06 — table view', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await collapseLeftPane(ownerPage);
    await collapseRightPane(ownerPage);
    await openGenericViewTab(ownerPage, 'table', '[data-testid="table-view"]', '', '', 20_000, 'visible');
    await waitForIdle(ownerPage);
    await waitForVisualSettle(ownerPage, 600);

    await capturePair(ownerPage, '06-table-view', {
      verifySelector: '[data-testid="table-view"] table',
      minWidth: 500,
      minHeight: 250,
    });
  });

  test('07 — cards view (compact cards)', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await collapseLeftPane(ownerPage);
    await collapseRightPane(ownerPage);
    await openGenericViewTab(ownerPage, 'card', SEL.views.card, '', '', 20_000, 'visible');
    await waitForIdle(ownerPage);
    await waitForVisualSettle(ownerPage, 600);

    // Assert compact card dimensions (< 140px height)
    const firstBox = await ownerPage.locator(SEL.views.card).first().boundingBox();
    expect(firstBox).not.toBeNull();
    expect(firstBox!.height).toBeLessThan(150);

    await capturePair(ownerPage, '07-cards-view', {
      verifySelector: '.card-grid',
      minWidth: 500,
      minHeight: 250,
    });
  });

  test('08 — graph view (Wave 7 halo labels & Explorer colors)', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await collapseLeftPane(ownerPage);
    await collapseRightPane(ownerPage);
    await openGenericViewTab(ownerPage, 'graph', '#cy-container canvas', '', '', 25_000, 'visible');
    await ownerPage.waitForFunction(() => {
      const cy = (window as any).SemPKM?._sempkmGraph;
      return Boolean(cy && cy.nodes().length > 0 && cy.edges().length > 0);
    }, undefined, { timeout: 20_000 });
    await waitForVisualSettle(ownerPage, 1000);

    // Verify Wave 7 halo labels
    const haloCheck = await ownerPage.evaluate(() => {
      const cy = (window as any).SemPKM._sempkmGraph;
      const node = cy.nodes().first();
      return {
        halign: node.style('text-halign'),
        outline: parseFloat(node.style('text-outline-width')),
      };
    });
    expect(haloCheck.halign).toBe('right');
    expect(haloCheck.outline).toBeGreaterThanOrEqual(2);

    await capturePair(ownerPage, '08-graph-view', {
      verifySelector: '#cy-container canvas',
      minWidth: 500,
      minHeight: 400,
      afterThemeSwitch: async () => {
        await ownerPage.waitForTimeout(400);
      },
    });
  });

  test('12 — dark mode graph (Claims-Evidence Argument Layout)', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'dark');
    // Collapse empty right pane so argument graph gets wide framing
    await ownerPage.evaluate(() => {
      const rp = document.getElementById('right-pane');
      if (rp && !rp.classList.contains('collapsed')) {
        (rp.querySelector('.pane-close-btn') as HTMLElement | null)?.click();
      }
    });
    await openViewTab(
      ownerPage,
      `${RES}EvidenceMapGraphView`,
      'Evidence Map',
      'graph',
      '#cy-container canvas',
      25_000,
    );
    await ownerPage.waitForFunction(() => {
      const cy = (window as any).SemPKM?._sempkmGraph;
      return Boolean(cy && cy.nodes().length >= 4 && cy.edges().length >= 3);
    }, undefined, { timeout: 20_000 });
    await expect(ownerPage.locator('[data-testid="graph-argument-legend"]')).toBeVisible({ timeout: 10_000 });
    await waitForVisualSettle(ownerPage, 1000);

    await capturePair(ownerPage, '12-dark-mode-graph', {
      verifySelector: '#cy-container canvas',
      minWidth: 600,
      minHeight: 400,
      onlyTheme: 'dark',
      darkOnlyGuideFilename: '12-dark-mode-graph.png',
    });
  });

  test('09 — command palette', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await expandNavTree(ownerPage, 3);
    await openObjectTab(ownerPage, SEED.projects.sempkm.iri, SEED.projects.sempkm.title, 'read');
    await ownerPage.keyboard.press('Alt+k');
    await expect(ownerPage.locator('.sempkm-cmdp-dialog[open]')).toBeVisible({ timeout: 5000 });
    await waitForVisualSettle(ownerPage, 400);

    await capturePair(ownerPage, '09-command-palette', {
      verifySelector: '.sempkm-cmdp-dialog[open]',
      minWidth: 400,
      minHeight: 250,
    });
  });

  test('16 — lint panel (1440x900 full workspace with SHACL validation results)', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await expandNavTree(ownerPage, 3);
    await openObjectTab(ownerPage, SEED.projects.sempkm.iri, SEED.projects.sempkm.title, 'read');
    await waitForIdle(ownerPage);

    // Collapse Relations so the Lint panel is prominently visible at the top of the Details pane
    const relDetails = ownerPage.locator('details.right-section[data-panel-name="relations"]');
    if ((await relDetails.count()) > 0) {
      const isOpen = await relDetails.evaluate((el) => el.hasAttribute('open'));
      if (isOpen) await relDetails.locator('summary.right-section-header').first().click();
    }
    const lintDetails = ownerPage.locator('details.right-section[data-panel-name="lint"]');
    if ((await lintDetails.count()) > 0) {
      const isOpen = await lintDetails.evaluate((el) => el.hasAttribute('open'));
      if (!isOpen) await lintDetails.locator('summary.right-section-header').first().click();
    }
    await waitForIdle(ownerPage);
    await expect(ownerPage.locator('[data-testid="lint-panel"]')).toBeVisible({ timeout: 10_000 });
    await waitForVisualSettle(ownerPage, 800);

    await capturePair(ownerPage, '16-lint-panel', {
      verifySelector: '[data-testid="lint-panel"]',
      minWidth: 240,
      minHeight: 60,
    });
  });

  test('17 — object read view (Person)', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await expandNavTree(ownerPage, 3);
    await openObjectTab(ownerPage, SEED.people.alice.iri, SEED.people.alice.name, 'read');
    await waitForIdle(ownerPage);

    const propsBadge = ownerPage.locator('.properties-toggle-badge').first();
    if (await propsBadge.isVisible().catch(() => false)) {
      const expanded = await propsBadge.getAttribute('aria-expanded');
      if (expanded !== 'true') await propsBadge.click();
    }
    await waitForVisualSettle(ownerPage, 500);

    await capturePair(ownerPage, '17-object-read-person', {
      verifySelector: `.object-tab[data-object-iri="${SEED.people.alice.iri}"]`,
      minWidth: 500,
      minHeight: 400,
    });
  });

  test('20 — bottom panel (Event Log)', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await expandNavTree(ownerPage, 3);
    await openObjectTab(ownerPage, SEED.projects.sempkm.iri, SEED.projects.sempkm.title, 'read');
    await waitForIdle(ownerPage);

    await ownerPage.keyboard.press('Alt+j');
    await ownerPage.waitForFunction(() => {
      const el = document.getElementById('bottom-panel');
      return !!el && el.getBoundingClientRect().height > 120;
    }, null, { timeout: 5000 });
    await waitForIdle(ownerPage);
    await waitForVisualSettle(ownerPage, 600);

    await capturePair(ownerPage, '20-bottom-panel', {
      verifySelector: '#bottom-panel',
      minWidth: 650,
      minHeight: 150,
    });
  });

  test('21 — VFS browser with custom template mount', async ({ ownerPage }) => {
    await ownerPage.setViewportSize(VIEWPORT);
    await ownerPage.goto(`${BASE_URL}/browser/vfs`);
    await expect(ownerPage.locator('[data-testid="vfs-browser"]')).toBeVisible({ timeout: 10000 });
    await waitForIdle(ownerPage);
    await ownerPage.waitForTimeout(800);

    // Open a Markdown file in the right VFS editor pane first (from basic-pkm > Note)
    const bpkmNode = ownerPage.locator('#vfs-tree-body > .vfs-tree-node', { hasText: 'basic-pkm' }).first();
    const bpkmNoteFolder = bpkmNode.locator('.vfs-tree-row', { hasText: /^Note/ }).first();
    await bpkmNoteFolder.click();
    await ownerPage.waitForTimeout(300);
    const noteFile = bpkmNode.locator('.vfs-tree-row', { hasText: 'Architecture Decision' }).first();
    await noteFile.click();
    await expect(ownerPage.locator('#vfs-editor-tabs')).toBeVisible({ timeout: 10000 });
    await waitForIdle(ownerPage);
    await ownerPage.waitForTimeout(600);

    // Collapse model roots so CUSTOM MOUNTS + template mount sit prominently at the top
    await ownerPage.evaluate(() => {
      document.querySelectorAll('#vfs-tree-body > .vfs-tree-node.expanded').forEach((node) => {
        node.classList.remove('expanded');
      });
    });
    await ownerPage.waitForTimeout(200);

    // Expand our custom template mount -> Note -> year folder -> show .md leaves
    const mountRow = ownerPage.locator('.vfs-tree-row', { hasText: VFS_MOUNT_NAME }).first();
    await expect(mountRow).toBeVisible({ timeout: 10000 });
    await mountRow.click();
    await waitForIdle(ownerPage);
    await ownerPage.waitForTimeout(800);

    const mountNode = mountRow.locator('xpath=..');
    const noteFolder = mountNode.locator('.vfs-tree-row', { hasText: /^Note$/ }).first();
    if (await noteFolder.isVisible().catch(() => false)) {
      await noteFolder.click();
      await waitForIdle(ownerPage);
      await ownerPage.waitForTimeout(700);
      const yearFolder = mountNode.locator('.vfs-tree-row', { hasText: /^202\d$/ }).first();
      if (await yearFolder.isVisible().catch(() => false)) {
        await yearFolder.click();
        await waitForIdle(ownerPage);
        await ownerPage.waitForTimeout(700);
      }
    }

    await mountRow.evaluate((el) => el.scrollIntoView({ block: 'start' }));
    await waitForVisualSettle(ownerPage, 400);

    await capturePair(ownerPage, '21-vfs-browser', {
      verifySelector: '#vfs-editor-tabs',
      minWidth: 500,
      minHeight: 400,
    });
  });

  test('21b — workspace home', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await expandNavTree(ownerPage, 3);
    await waitForVisualSettle(ownerPage, 600);

    await capturePair(ownerPage, '21-workspace-home', {
      verifySelector: '.workspace-home, [data-testid="workspace-home"]',
      minWidth: 500,
      minHeight: 400,
    });
  });

  test('22 — quick capture', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await expandNavTree(ownerPage, 3);
    await ownerPage.keyboard.press('Alt+n');
    const dialog = ownerPage.locator('#sempkm-quick-capture-dialog');
    await expect(dialog).toBeVisible({ timeout: 10000 });
    await waitForVisualSettle(ownerPage, 400);

    await capturePair(ownerPage, '22-quick-capture', {
      verifySelector: '#sempkm-quick-capture-dialog',
      minWidth: 350,
      minHeight: 250,
    });
  });

  // ───────────────────────────────────────────────────────────────────────────
  // Brand-new Showcase Shots (29 - 37)
  // ───────────────────────────────────────────────────────────────────────────

  test('29 — Click-to-Edit + slide-over Properties Sheet', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await expandNavTree(ownerPage, 3);
    await openObjectTab(ownerPage, SEED.notes.architecture.iri, SEED.notes.architecture.title, 'read');
    await waitForIdle(ownerPage);

    const tab = ownerPage.locator(`.object-tab[data-object-iri="${SEED.notes.architecture.iri}"]`);
    // Click normal prose to enter in-place Click-to-Edit CodeMirror 6 editor
    const prose = tab.locator('[data-testid="object-markdown-body"] p').first();
    await expect(prose).toBeVisible({ timeout: 10000 });
    await prose.click();
    await expect(tab.locator('[data-testid="object-body-editor"] .cm-editor')).toBeVisible({ timeout: 10000 });

    // Open slide-over Properties Sheet alongside the Click-to-Edit editor
    await tab.locator('[data-testid="edit-properties-btn"]').click();
    await expect(tab.locator('[data-testid="properties-sheet"].is-open')).toBeVisible({ timeout: 10000 });
    await waitForVisualSettle(ownerPage, 500);

    await capturePair(ownerPage, '29-properties-sheet', {
      verifySelector: '[data-testid="properties-sheet"].is-open',
      minWidth: 350,
      minHeight: 400,
    });
  });

  test('30 — Zettel Tree Viewer (Trains of Thought with .on-chain & Detail Pane)', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const availResp = await ownerRequest.get(`${BASE_URL}/browser/views/available`);
    expect(availResp.ok()).toBeTruthy();
    const specs = await availResp.json();
    const trainsSpec = specs.find(
      (s: any) => s.renderer_type === 'tree' && s.label === 'Trains of Thought',
    );
    expect(trainsSpec).toBeDefined();

    await openCleanWorkspace(ownerPage, 'light');
    await collapseLeftPane(ownerPage);
    await collapseRightPane(ownerPage);
    await ownerPage.evaluate(
      ({ specIri, label, renderer }) => (window as any).SemPKM?.openViewTab?.(specIri, label, renderer),
      { specIri: trainsSpec.spec_iri, label: trainsSpec.label, renderer: trainsSpec.renderer_type },
    );

    const treeView = ownerPage.locator('[data-testid="tree-view"]').first();
    await expect(treeView).toBeVisible({ timeout: 15_000 });
    await treeView.locator('[data-testid="zt-expand-all-btn"]').click();
    await waitForIdle(ownerPage);

    // Click leaf node 3.1a1 so .on-chain highlights 3 -> 3.1 -> 3.1a -> 3.1a1 and Detail Pane opens
    const leafCard = treeView.locator('.zt-card[data-seq-id="3.1a1"]').first();
    await expect(leafCard).toBeVisible({ timeout: 10_000 });
    await leafCard.click();
    await expect(treeView.locator('[data-testid="zt-detail-pane"]')).toBeVisible({ timeout: 10_000 });
    await expect(treeView.locator('.zt-card.on-chain').first()).toBeVisible();
    expect(await treeView.locator('.zt-card.on-chain').count()).toBeGreaterThanOrEqual(3);
    await waitForVisualSettle(ownerPage, 600);

    await capturePair(ownerPage, '30-zettel-tree', {
      verifySelector: '[data-testid="zt-detail-pane"]',
      minWidth: 250,
      minHeight: 300,
    });
  });

  test('31 — Research Split-Pane Paper Reader + inline Claim extraction', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    // Collapse both left and right panes so the split-pane Paper Reader has full breathing room
    await collapseLeftPane(ownerPage);
    await collapseRightPane(ownerPage);

    await openObjectTab(ownerPage, richPaperIri, PAPER_TITLE, 'read');
    const paperTab = ownerPage.locator(`.object-tab[data-object-iri="${richPaperIri}"]`);
    await expect(paperTab).toBeVisible({ timeout: 15_000 });

    await paperTab.locator('[data-testid="paper-reader-toggle"]').click();
    const split = paperTab.locator('[data-testid="paper-reader-split"]');
    await expect(split).toBeVisible({ timeout: 15_000 });
    await expect(split.locator('[data-testid="reader-claim-card"]').first()).toBeVisible({ timeout: 10_000 });
    await expect(split.locator('[data-testid="reader-evidence-card"]').first()).toBeVisible({ timeout: 10_000 });

    // Scroll left text pane slightly to show Abstract + Paper Content body, and scroll right pane to show extracted Claim & Evidence cards
    await split.evaluate((el) => {
      const leftScroll = el.querySelector('.research-reader-content-scroll');
      if (leftScroll) leftScroll.scrollTop = 140;
      const claimsHost = el.querySelector('.research-claims-panel-host');
      if (claimsHost) claimsHost.scrollIntoView({ block: 'end' });
    });
    await waitForVisualSettle(ownerPage, 600);

    await capturePair(ownerPage, '31-research-paper-reader', {
      verifySelector: '[data-testid="paper-reader-split"]',
      minWidth: 600,
      minHeight: 400,
    });
  });

  test('32 — Business Planning (Business Model Canvas)', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await collapseLeftPane(ownerPage);
    await collapseRightPane(ownerPage);

    const bmcIri = `${BP}seed-canvas-sempkm`;
    await openObjectTab(ownerPage, bmcIri, 'SemPKM Platform BMC', 'read');
    await expect(ownerPage.locator('.bp-inline-bmc .bmc-board').first()).toBeVisible({ timeout: 15_000 });
    await waitForVisualSettle(ownerPage, 600);

    await capturePair(ownerPage, '32-business-planning-bmc', {
      verifySelector: '.bp-inline-bmc .bmc-board',
      minWidth: 550,
      minHeight: 320,
    });
  });

  test('33 — Personal CRM (Contact view + Relations)', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'light');
    await expandNavTree(ownerPage, 5);

    const sarahIri = `${CRM}seed-contact-sarah`;
    await openObjectTab(ownerPage, sarahIri, 'Sarah Park', 'read');
    await waitForIdle(ownerPage);

    const propsBadge = ownerPage.locator('.properties-toggle-badge').first();
    if (await propsBadge.isVisible().catch(() => false)) {
      const expanded = await propsBadge.getAttribute('aria-expanded');
      if (expanded !== 'true') await propsBadge.click();
    }
    await expect(ownerPage.locator('#relations-content .relations-panel')).toBeVisible({ timeout: 10_000 });
    await waitForVisualSettle(ownerPage, 500);

    await capturePair(ownerPage, '33-personal-crm', {
      verifySelector: `.object-tab[data-object-iri="${sarahIri}"]`,
      minWidth: 500,
      minHeight: 400,
    });
  });

  test('34 — Pillars, Pipelines & Vaults (PPV Life Dashboard)', async ({ ownerPage, ownerRequest }) => {
    const dashResp = await ownerRequest.get(`${BASE_URL}/api/dashboard`);
    expect(dashResp.ok()).toBeTruthy();
    const dashboards = await dashResp.json();
    let ppvDash = dashboards.find((d: any) => d.name === 'PPV Pillars & Actions');
    if (!ppvDash) {
      const createResp = await ownerRequest.post(`${BASE_URL}/api/dashboard`, {
        data: {
          name: 'PPV Pillars & Actions',
          description: 'Life pillars, active value goals, projects, and action items.',
          layout: 'gridstack',
          blocks: [
            {
              type: 'heading',
              x: 0, y: 0, w: 12, h: 1,
              config: {
                text: 'Pillars, Pipelines & Vaults',
                level: '2',
                subtitle: 'Five-level goal alignment from Life Pillars to Action Items',
              },
            },
            {
              type: 'stat-card',
              x: 0, y: 1, w: 3, h: 2,
              config: {
                query: 'SELECT (COUNT(?s) AS ?count) WHERE { GRAPH <urn:sempkm:current> { ?s a <urn:sempkm:model:ppv:Pillar> } }',
                label: 'Life Pillars',
                icon: 'mountain',
                color: 'purple',
              },
            },
            {
              type: 'stat-card',
              x: 3, y: 1, w: 3, h: 2,
              config: {
                query: 'SELECT (COUNT(?s) AS ?count) WHERE { GRAPH <urn:sempkm:current> { ?s a <urn:sempkm:model:ppv:ValueGoal> } }',
                label: 'Value Goals',
                icon: 'compass',
                color: 'blue',
              },
            },
            {
              type: 'stat-card',
              x: 6, y: 1, w: 3, h: 2,
              config: {
                query: 'SELECT (COUNT(?s) AS ?count) WHERE { GRAPH <urn:sempkm:current> { ?s a <urn:sempkm:model:ppv:Project> } }',
                label: 'PPV Projects',
                icon: 'folder-kanban',
                color: 'green',
              },
            },
            {
              type: 'stat-card',
              x: 9, y: 1, w: 3, h: 2,
              config: {
                query: 'SELECT (COUNT(?s) AS ?count) WHERE { GRAPH <urn:sempkm:current> { ?s a <urn:sempkm:model:ppv:ActionItem> } }',
                label: 'Action Items',
                icon: 'square-check',
                color: 'amber',
              },
            },
            {
              type: 'view-embed',
              x: 0, y: 3, w: 6, h: 6,
              config: {
                spec_iri: `${PPV}view-pillar-table`,
                renderer_type: 'table',
              },
            },
            {
              type: 'view-embed',
              x: 6, y: 3, w: 6, h: 6,
              config: {
                spec_iri: `${PPV}view-action-table`,
                renderer_type: 'table',
              },
            },
          ],
        },
      });
      expect(createResp.ok()).toBeTruthy();
      ppvDash = await createResp.json();
    }

    await openCleanWorkspace(ownerPage, 'light');
    await collapseLeftPane(ownerPage);
    await collapseRightPane(ownerPage);
    await openDashboardTab(ownerPage, ppvDash.id, ppvDash.name, 30_000);
    await waitForIdle(ownerPage, 20_000);

    await ownerPage.waitForFunction(
      (sel) => {
        const vals = Array.from(document.querySelectorAll(sel));
        return vals.length >= 4 && vals.every((el) => {
          const t = (el.textContent || '').trim();
          return /^\d+$/.test(t);
        });
      },
      SEL.dashboard.statValue,
      { timeout: 20_000 },
    );
    await waitForVisualSettle(ownerPage, 800);

    await capturePair(ownerPage, '34-ppv', {
      verifySelector: '.grid-stack',
      minWidth: 550,
      minHeight: 400,
    });
  });

  test('35 — Dashboards & Workflows (dark)', async ({ ownerPage, ownerRequest }) => {
    const dashResp = await ownerRequest.get(`${BASE_URL}/api/dashboard`);
    expect(dashResp.ok()).toBeTruthy();
    const dashboards = await dashResp.json();
    let analyticsDash = dashboards.find((d: any) => d.name === 'Knowledge Graph Overview');
    if (!analyticsDash) {
      const createResp = await ownerRequest.post(`${BASE_URL}/api/dashboard`, {
        data: {
          name: 'Knowledge Graph Overview',
          description: 'Live metrics, type distribution chart, and workflow integration.',
          layout: 'gridstack',
          blocks: [
            {
              type: 'heading',
              x: 0, y: 0, w: 12, h: 1,
              config: {
                text: 'Knowledge Graph Overview',
                level: '2',
                subtitle: 'Live SPARQL stat cards, Chart.js analytics, and guided workflows',
              },
            },
            {
              type: 'stat-card',
              x: 0, y: 1, w: 4, h: 2,
              config: {
                query: 'SELECT (COUNT(DISTINCT ?s) AS ?count) WHERE { GRAPH <urn:sempkm:current> { ?s a ?type } }',
                label: 'Total Objects',
                icon: 'database',
                color: 'blue',
              },
            },
            {
              type: 'stat-card',
              x: 4, y: 1, w: 4, h: 2,
              config: {
                query: 'SELECT (COUNT(?s) AS ?count) WHERE { GRAPH <urn:sempkm:current> { ?s a <urn:sempkm:model:research:Claim> } }',
                label: 'Research Claims',
                icon: 'quote',
                color: 'purple',
              },
            },
            {
              type: 'stat-card',
              x: 8, y: 1, w: 4, h: 2,
              config: {
                query: 'SELECT (COUNT(?s) AS ?count) WHERE { GRAPH <urn:sempkm:current> { ?s a <urn:sempkm:model:zettelkasten:PermanentNote> } }',
                label: 'Permanent Notes',
                icon: 'gem',
                color: 'green',
              },
            },
            {
              type: 'chart',
              x: 0, y: 3, w: 12, h: 5,
              config: {
                query: 'SELECT ?label (COUNT(?s) AS ?value) WHERE { GRAPH <urn:sempkm:current> { ?s a ?type } BIND(REPLACE(STR(?type), "^.*[:/#]", "") AS ?label) } GROUP BY ?label ORDER BY DESC(?value) LIMIT 8',
                chart_type: 'bar',
                label: 'Top Object Types in Graph',
              },
            },
          ],
        },
      });
      expect(createResp.ok()).toBeTruthy();
      analyticsDash = await createResp.json();
    }

    const wfResp = await ownerRequest.get(`${BASE_URL}/api/workflow`);
    expect(wfResp.ok()).toBeTruthy();
    const workflows = await wfResp.json();
    let reviewWf = workflows.find((w: any) => w.name === 'Knowledge Graph Review');
    if (!reviewWf) {
      const createWfResp = await ownerRequest.post(`${BASE_URL}/api/workflow`, {
        data: {
          name: 'Knowledge Graph Review',
          description: 'Guided review: inspect active projects, review project cards, and check graph metrics.',
          steps: [
            {
              label: 'Review Projects',
              type: 'view',
              config: {
                spec_iri: 'urn:sempkm:model:basic-pkm:view-project-table',
                renderer_type: 'table',
              },
            },
            {
              label: 'Project Cards',
              type: 'view',
              config: {
                spec_iri: 'urn:sempkm:model:basic-pkm:view-project-card',
                renderer_type: 'card',
              },
            },
            {
              label: 'Graph Metrics',
              type: 'dashboard',
              config: {
                dashboard_id: analyticsDash.id,
              },
            },
          ],
        },
      });
      expect(createWfResp.ok()).toBeTruthy();
      reviewWf = await createWfResp.json();
    }

    await openCleanWorkspace(ownerPage, 'dark');
    await collapseRightPane(ownerPage);
    await openDashboardTab(ownerPage, analyticsDash.id, analyticsDash.name, 30_000);
    await waitForIdle(ownerPage, 20_000);

    // Wait for stat cards and Chart.js canvas to render
    await ownerPage.waitForFunction(
      (sel) => {
        const vals = Array.from(document.querySelectorAll(sel));
        return vals.length >= 3 && vals.every((el) => /^\d+$/.test((el.textContent || '').trim()));
      },
      SEL.dashboard.statValue,
      { timeout: 20_000 },
    );
    await ownerPage.waitForFunction(
      (sel) => {
        const c = document.querySelector(sel) as HTMLCanvasElement | null;
        return Boolean(c && c.width > 100 && c.height > 100);
      },
      SEL.dashboard.chartCanvas,
      { timeout: 20_000 },
    );

    // Open Knowledge Graph Review workflow in a right-hand Dockview split beside the Dashboard
    await ownerPage.evaluate(
      ({ id, name, dashId }) => {
        const dv = (window as any).SemPKM?._dockview;
        if (!dv) return;
        const tabKey = 'workflow:' + id;
        if (!(window as any).SemPKM._tabMeta) (window as any).SemPKM._tabMeta = {};
        (window as any).SemPKM._tabMeta[tabKey] = { label: name, dirty: false };
        const refPanel = dv.panels.find((p: any) => p.id === 'dashboard:' + dashId) || dv.activePanel;
        const addFn = dv.api && typeof dv.api.addPanel === 'function' ? dv.api.addPanel.bind(dv.api) : dv.addPanel.bind(dv);
        addFn({
          id: tabKey,
          component: 'special-panel',
          params: { specialType: 'workflow', workflowId: id, isView: false, isSpecial: true },
          title: name,
          ...(refPanel ? { position: { referencePanel: refPanel, direction: 'right' } } : {}),
        });
      },
      { id: reviewWf.id, name: reviewWf.name, dashId: analyticsDash.id },
    );
    await ownerPage.waitForSelector('.workflow-runner', { timeout: 20_000 });
    await ownerPage.waitForSelector('.workflow-runner table tbody tr', { timeout: 20_000 });
    await waitForIdle(ownerPage);
    await waitForVisualSettle(ownerPage, 800);

    await capturePair(ownerPage, '35-dashboards-workflows', {
      verifySelector: '.workflow-runner',
      minWidth: 350,
      minHeight: 350,
      onlyTheme: 'dark',
    });
  });

  test('36 — AI Copilot (dark)', async ({ ownerPage, ownerRequest }) => {
    // Configure LLM to point at Slot 4 mock-llm sidecar
    await ownerRequest.put(`${BASE_URL}/browser/llm/config`, {
      data: { field: 'api_base_url', value: 'http://mock-llm:8080' },
    });
    await ownerRequest.put(`${BASE_URL}/browser/llm/config`, {
      data: { field: 'default_model', value: 'test-model' },
    });
    await ownerRequest.put(`${BASE_URL}/browser/llm/config`, {
      data: { field: 'api_key', value: 'sk-mock-test-key' },
    });

    try {
      await openCleanWorkspace(ownerPage, 'dark');
      await openObjectTab(ownerPage, SEED.projects.sempkm.iri, SEED.projects.sempkm.title, 'read');
      await waitForIdle(ownerPage);

      // Open bottom panel and activate AI COPILOT tab
      await ownerPage.evaluate(() => {
        const panel = document.getElementById('bottom-panel');
        if (panel && panel.getBoundingClientRect().height < 180) {
          (window as any).SemPKM.toggleBottomPanel();
        }
      });
      await ownerPage.locator(SEL.copilot.tabBtn).click();
      await ownerPage.waitForSelector(SEL.copilot.container, { state: 'visible', timeout: 15_000 });
      await expect(ownerPage.locator(SEL.copilot.input)).toBeEnabled({ timeout: 10_000 });
      await waitForVisualSettle(ownerPage, 500);

      // Send a real SPARQL query prompt and approve it
      await ownerPage.locator(SEL.copilot.input).fill('How many projects do I have?');
      await ownerPage.locator(SEL.copilot.sendBtn).click();
      const approvalCard = ownerPage.locator(SEL.copilot.approvalCard).first();
      await approvalCard.waitFor({ state: 'visible', timeout: 15_000 });
      await approvalCard.locator(SEL.copilot.approveBtn).click();
      await approvalCard.locator(SEL.copilot.approvalSuccess).waitFor({ state: 'visible', timeout: 10_000 });
      await waitForVisualSettle(ownerPage, 600);

      await capturePair(ownerPage, '36-ai-copilot', {
        verifySelector: SEL.copilot.approvalSuccess,
        minWidth: 80,
        minHeight: 16,
        onlyTheme: 'dark',
      });
    } finally {
      await ownerRequest.put(`${BASE_URL}/browser/llm/config`, {
        data: { field: 'api_base_url', value: '' },
      });
      await ownerRequest.put(`${BASE_URL}/browser/llm/config`, {
        data: { field: 'default_model', value: '' },
      });
      await ownerRequest.put(`${BASE_URL}/browser/llm/config`, {
        data: { field: 'api_key', value: '' },
      });
    }
  });

  test('37 — Keyword Search (dark, Command Palette Lucene FTS results)', async ({ ownerPage }) => {
    await openCleanWorkspace(ownerPage, 'dark');
    await expandNavTree(ownerPage, 3);
    await openObjectTab(ownerPage, SEED.notes.architecture.iri, SEED.notes.architecture.title, 'read');
    await waitForIdle(ownerPage);

    await ownerPage.keyboard.press('Alt+k');
    const cmdInput = ownerPage.locator('.sempkm-cmdp-input');
    await expect(cmdInput).toBeVisible({ timeout: 5000 });
    await cmdInput.fill('knowledge');

    // Wait for FTS results from /api/search to render in the Search section
    await ownerPage.waitForFunction(() => {
      const items = document.querySelectorAll('.sempkm-cmdp-item[data-id^="fts-"]');
      return items.length >= 2;
    }, undefined, { timeout: 10_000 });
    await waitForVisualSettle(ownerPage, 500);

    await capturePair(ownerPage, '37-keyword-search', {
      verifySelector: '.sempkm-cmdp-item[data-id^="fts-"]',
      minWidth: 300,
      minHeight: 30,
      onlyTheme: 'dark',
    });
  });
});
