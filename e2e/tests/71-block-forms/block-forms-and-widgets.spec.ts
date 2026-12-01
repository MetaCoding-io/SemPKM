/**
 * Block-Based Custom Multi-Object SHACL Forms, Widget Library, KPI Progress,
 * Action Bar, and RDF Export/Import E2E Tests (GH #122).
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';
import { openDashboardTab } from '../../helpers/dockview';

const PROJECT_CLASS = 'urn:sempkm:model:basic-pkm:Project';
const TASK_CLASS = 'urn:sempkm:model:basic-pkm:Task';
const DCTERMS_TITLE = 'http://purl.org/dc/terms/title';
const BPKM_STATUS = 'urn:sempkm:model:basic-pkm:status';
const BPKM_TAGS = 'urn:sempkm:model:basic-pkm:tags';
const BPKM_TASK_PROJECT = 'urn:sempkm:model:basic-pkm:taskProject';
const BPKM_DUE_DATE = 'urn:sempkm:model:basic-pkm:dueDate';
const BPKM_BODY = 'urn:sempkm:model:basic-pkm:body';

test.describe('Block Forms, Widget Library & RDF Codec (GH #122)', () => {
  const createdDashboardIds: string[] = [];

  test.afterEach(async ({ ownerRequest }) => {
    while (createdDashboardIds.length > 0) {
      const id = createdDashboardIds.pop();
      if (id) {
        try {
          await ownerRequest.delete(`${BASE_URL}/api/dashboard/${id}`);
        } catch {
          // Best-effort cleanup
        }
      }
    }
  });

  test('renders kpi-progress, action-bar, and submits repeatable 1-Project + N-Tasks form-group with widgets and 0 CSP violations', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const uniqueTag = `w11-bf-${Date.now()}`;
    const projectTitle = `E2E Block Project ${uniqueTag}`;
    const task1Title = `E2E Task Alpha ${uniqueTag}`;
    const task2Title = `E2E Task Beta ${uniqueTag}`;

    // Attach strict CSP violation recorder
    await ownerPage.addInitScript(() => {
      const w = window as any;
      w.__bfCspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        w.__bfCspViolations.push({
          violatedDirective: e.violatedDirective,
          blockedURI: e.blockedURI,
          sample: e.sample || '',
        });
      });
    });

    // Create a rich dashboard via API combining action-bar + kpi-progress + curated repeatable form-group
    const createResp = await ownerRequest.post(`${BASE_URL}/api/dashboard`, {
      data: {
        name: `Block Forms Screen ${uniqueTag}`,
        description: 'Custom multi-object intake screen',
        layout: 'gridstack',
        blocks: [
          {
            type: 'action-bar',
            x: 0,
            y: 0,
            w: 8,
            h: 1,
            config: {
              title: 'Quick Actions',
              align: 'left',
              buttons: [
                {
                  label: 'Table View',
                  action: 'open-view',
                  target: 'table',
                  variant: 'secondary',
                  icon: 'table',
                },
              ],
            },
          },
          {
            type: 'kpi-progress',
            x: 8,
            y: 0,
            w: 4,
            h: 2,
            config: {
              query: 'SELECT (COUNT(*) AS ?count) WHERE { GRAPH <urn:sempkm:current> { ?s a ?type } }',
              label: 'KB Objects',
              target: 50,
              unit: 'objs',
              icon: 'gauge',
              thresholds: { warn: 20, ok: 50 },
            },
          },
          {
            type: 'form-group',
            x: 0,
            y: 2,
            w: 12,
            h: 8,
            config: {
              submit_label: 'Create Project & Tasks',
              columns: 2,
              slots: [
                {
                  name: 'project',
                  target_class: PROJECT_CLASS,
                  label: 'Project',
                  col_span: 2,
                  repeatable: false,
                  fields: [DCTERMS_TITLE, BPKM_STATUS, BPKM_TAGS],
                  widgets: {
                    [BPKM_STATUS]: 'segmented-pills',
                    [BPKM_TAGS]: 'tag-chips',
                  },
                  defaults: {
                    [BPKM_STATUS]: 'active',
                  },
                },
                {
                  name: 'tasks',
                  target_class: TASK_CLASS,
                  label: 'Tasks',
                  col_span: 2,
                  repeatable: true,
                  min_rows: 1,
                  fields: [DCTERMS_TITLE, BPKM_DUE_DATE, BPKM_BODY],
                  widgets: {
                    [BPKM_DUE_DATE]: 'date-picker',
                    [BPKM_BODY]: 'markdown',
                  },
                },
              ],
              edges: [
                {
                  source_slot: 'tasks',
                  target_slot: 'project',
                  predicate: BPKM_TASK_PROJECT,
                },
              ],
            },
          },
        ],
      },
    });
    expect(createResp.status()).toBe(201);
    const created = await createResp.json();
    createdDashboardIds.push(created.id);

    // Open workspace & dashboard tab
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await openDashboardTab(ownerPage, created.id, created.name);
    await waitForIdle(ownerPage, 15000);

    // 1. Verify action-bar rendered
    const actionBar = ownerPage.locator('.dashboard-block-action-bar');
    await expect(actionBar).toBeVisible({ timeout: 15000 });
    await expect(actionBar.locator('.action-bar-btn')).toContainText('Table View');

    // 2. Verify kpi-progress populated from live SPARQL query
    const kpiBlock = ownerPage.locator('.dashboard-block-kpi-progress');
    await expect(kpiBlock).toBeVisible({ timeout: 15000 });
    await ownerPage.waitForFunction(() => {
      const el = document.querySelector('.dashboard-block-kpi-progress [data-kpi-value]');
      if (!el) return false;
      const t = (el.textContent || '').trim();
      return t !== '' && t !== '…' && t !== '\u2026' && t !== 'Error';
    }, undefined, { timeout: 15000 });

    const kpiPct = await kpiBlock.locator('[data-kpi-pct]').textContent();
    expect(kpiPct).toMatch(/^\d+%$/);

    // 3. Wait for curated project slot & repeatable task slot row 0 to load
    const formGroup = ownerPage.locator('.form-group-block');
    await expect(formGroup).toBeVisible({ timeout: 15000 });

    const projectSlot = formGroup.locator('.form-group-slot[data-slot="project"]');
    await expect(projectSlot.locator('form.block-slot-form')).toBeVisible({ timeout: 15000 });
    await expect(projectSlot).toHaveClass(/form-group-slot--span-2/);

    const tasksSlot = formGroup.locator('.form-group-slot[data-slot="tasks"]');
    await expect(tasksSlot.locator('.form-group-slot-row[data-row-index="0"] form.block-slot-form')).toBeVisible({
      timeout: 15000,
    });

    // 4. Interact with widgets on Project slot: title, segmented-pills, tag-chips
    await projectSlot.locator(`input[name="${DCTERMS_TITLE}"]`).fill(projectTitle);
    await projectSlot.locator('.bw-pill-btn[data-value="on-hold"]').click();
    await expect(projectSlot.locator(`input[name="${BPKM_STATUS}"]`)).toHaveValue('on-hold');

    const chipInput = projectSlot.locator('.bw-chip-input');
    await chipInput.fill('wave11');
    await chipInput.press('Enter');
    await expect(projectSlot.locator('.bw-chip-text')).toContainText(['wave11']);

    // 5. Fill Task row 0 (title + date-picker Today button + markdown preview toggle)
    const row0 = tasksSlot.locator('.form-group-slot-row[data-row-index="0"]');
    await row0.locator(`input[name="${DCTERMS_TITLE}"]`).fill(task1Title);
    await row0.locator('[data-action="bw-date-today"]').click();
    const row0DateVal = await row0.locator(`input[name="${BPKM_DUE_DATE}"]`).inputValue();
    expect(row0DateVal).toMatch(/^\d{4}-\d{2}-\d{2}$/);
    await row0.locator(`textarea[name="${BPKM_BODY}"]`).fill('**Alpha** body');
    await row0.locator('.bw-md-tab[data-mode="preview"]').click();
    await expect(row0.locator('.bw-markdown-preview')).toBeVisible();
    await row0.locator('.bw-md-tab[data-mode="write"]').click();

    // 6. Click "Add Row" on repeatable Tasks slot and fill row 1
    await tasksSlot.locator('[data-action="fg-add-row"]').click();
    const row1 = tasksSlot.locator('.form-group-slot-row[data-row-index="1"]');
    await expect(row1.locator('form.block-slot-form')).toBeVisible({ timeout: 15000 });
    await row1.locator(`input[name="${DCTERMS_TITLE}"]`).fill(task2Title);

    // 7. Submit the form-group and intercept POST /api/commands
    const [cmdResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/api/commands') && r.request().method() === 'POST',
      ),
      formGroup.locator('.form-group-submit').click(),
    ]);
    expect(cmdResp.status()).toBe(200);
    const cmdJson = await cmdResp.json();
    // 1 Project + 2 Tasks + 2 Edges = 5 results
    expect(cmdJson.results).toHaveLength(5);

    await expect(formGroup.locator('.form-group-success')).toContainText('Created 5 item(s) successfully');

    // 8. Verify in triplestore via SPARQL that both Tasks link to the newly created Project via sempkm:Edge
    const sparqlResp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        query: `SELECT ?taskTitle ?projTitle WHERE {
          GRAPH <urn:sempkm:current> {
            ?p <${DCTERMS_TITLE}> ?projTitle .
            ?t <${DCTERMS_TITLE}> ?taskTitle .
            ?edge a <urn:sempkm:Edge> ;
                  <urn:sempkm:source> ?t ;
                  <urn:sempkm:target> ?p ;
                  <urn:sempkm:predicate> <${BPKM_TASK_PROJECT}> .
            FILTER(STR(?projTitle) = "${projectTitle}")
          }
        }`,
      },
    });
    expect(sparqlResp.status()).toBe(200);
    const sparqlData = await sparqlResp.json();
    const linkedTaskTitles = (sparqlData.results?.bindings || []).map((b: any) => b.taskTitle.value).sort();
    expect(linkedTaskTitles).toEqual([task1Title, task2Title].sort());

    // 9. Assert zero CSP violations
    const violations = await ownerPage.evaluate(() => (window as any).__bfCspViolations || []);
    expect(violations).toEqual([]);
  });

  test('exports and imports dashboard RDF (Turtle & JSON-LD) and opens imported dashboard in UI', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const dashName = `RDF Roundtrip Screen ${Date.now()}`;
    const createResp = await ownerRequest.post(`${BASE_URL}/api/dashboard`, {
      data: {
        name: dashName,
        description: 'Lossless RDF test',
        layout: 'gridstack',
        blocks: [
          {
            type: 'kpi-progress',
            x: 0,
            y: 0,
            w: 4,
            h: 2,
            config: {
              query: 'SELECT (COUNT(*) AS ?c) WHERE { ?s a ?t }',
              label: 'Total',
              target: 10,
              unit: 'items',
            },
          },
          {
            type: 'form-group',
            x: 0,
            y: 2,
            w: 12,
            h: 6,
            config: {
              slots: [
                {
                  name: 'project',
                  target_class: PROJECT_CLASS,
                  col_span: 2,
                  fields: [DCTERMS_TITLE, BPKM_STATUS],
                  widgets: { [BPKM_STATUS]: 'segmented-pills' },
                  defaults: { [BPKM_STATUS]: 'active' },
                },
              ],
              edges: [],
            },
          },
        ],
      },
    });
    expect(createResp.status()).toBe(201);
    const created = await createResp.json();
    createdDashboardIds.push(created.id);

    // Export Turtle
    const ttlResp = await ownerRequest.get(`${BASE_URL}/api/dashboards/${created.id}/rdf?format=turtle`);
    expect(ttlResp.status()).toBe(200);
    const ttlText = await ttlResp.text();
    expect(ttlText).toContain('sempkm:Dashboard');
    expect(ttlText).toContain('sempkm:FormSlot');

    // Export JSON-LD
    const jldResp = await ownerRequest.get(`${BASE_URL}/api/dashboards/${created.id}/rdf?format=jsonld`);
    expect(jldResp.status()).toBe(200);
    const jldText = await jldResp.text();
    expect(jldText).toContain('sempkm:Dashboard');

    // Import Turtle with override name
    const importedName = `${dashName} (Imported)`;
    const importResp = await ownerRequest.post(`${BASE_URL}/api/dashboards/import-rdf`, {
      data: {
        data: ttlText,
        format: 'turtle',
        name: importedName,
      },
    });
    expect(importResp.status()).toBe(201);
    const imported = await importResp.json();
    createdDashboardIds.push(imported.id);
    expect(imported.blocks).toHaveLength(2);
    expect(imported.blocks[1].config.slots[0].widgets[BPKM_STATUS]).toBe('segmented-pills');

    // Open imported dashboard & also check builder palette includes kpi-progress & action-bar
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await openDashboardTab(ownerPage, imported.id, imported.name);
    await waitForIdle(ownerPage, 15000);
    await expect(ownerPage.locator('.dashboard-block-kpi-progress')).toBeVisible({ timeout: 15000 });
    await expect(ownerPage.locator('.form-group-slot[data-slot="project"]')).toBeVisible({ timeout: 15000 });

    // Open builder and verify new palette items exist
    await ownerPage.evaluate(() => (window as any).SemPKM?.openDashboardBuilderTab?.());
    await expect(ownerPage.locator('.gs-palette-item[data-type="kpi-progress"]')).toBeVisible({ timeout: 15000 });
    await expect(ownerPage.locator('.gs-palette-item[data-type="action-bar"]')).toBeVisible({ timeout: 15000 });
  });
});
