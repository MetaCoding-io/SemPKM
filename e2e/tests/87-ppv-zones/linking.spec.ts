/** PPV built on Basic PKM: linked items, inherited status, and the two zone dashboards. */
import { readFileSync } from 'fs';
import { join } from 'path';
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';
import { openDashboardTab, openObjectTab } from '../../helpers/dockview';

const PPV = 'urn:sempkm:model:ppv:';
const BPKM = 'urn:sempkm:model:basic-pkm:';
const TITLE = 'http://purl.org/dc/terms/title';
const shipped = JSON.parse(readFileSync(join(__dirname, '../../../models/ppv/dashboards/ppv.json'), 'utf-8'))
  .dashboards as Array<{ name: string; layout: string; blocks: unknown[] }>;

const today = () => new Date().toLocaleDateString('en-CA');

async function setup(api: any) {
  const models = await (await api.get(`${BASE_URL}/api/models`)).text();
  test.skip(!models.includes('"ppv"') || !models.includes('"basic-pkm"'), 'Needs PPV and Basic PKM');
  const made: string[] = [];
  const command = async (name: string, params: object) => {
    const resp = await api.post(`${BASE_URL}/api/commands`, { data: [{ command: name, params }] });
    expect(resp.status(), await resp.text()).toBe(200);
    const iri = (await resp.json()).results[0].iri as string;
    if (name === 'object.create') made.push(iri);
    return iri;
  };
  const value = async (iri: string, prop: string) => {
    const resp = await api.post(`${BASE_URL}/api/sparql`, { data: { query: `SELECT ?v WHERE { <${iri}> <${prop}> ?v }` } });
    return (await resp.json()).results.bindings.map((b: any) => b.v.value);
  };
  const cleanup = async () => {
    for (const iri of made.reverse()) {
      await api.post(`${BASE_URL}/api/commands`, { data: [{ command: 'object.delete', params: { iri } }] });
    }
  };
  return { made, command, value, cleanup };
}

test('a project lists linked notes and people, and adds a note', async ({ ownerPage: page, ownerRequest }) => {
  test.setTimeout(90_000);
  const { made, command, value, cleanup } = await setup(ownerRequest);
  try {
    const stamp = Date.now();
    const person = await command('object.create', { type: `${BPKM}Person`, properties: { 'http://xmlns.com/foaf/0.1/name': `E2E Person ${stamp}` } });
    const project = await command('object.create', { type: `${PPV}Project`, properties: { [TITLE]: `E2E Project ${stamp}`, [`${BPKM}status`]: 'active', [`${BPKM}hasParticipant`]: person } });
    const note = await command('object.create', { type: `${BPKM}Note`, properties: { [TITLE]: `E2E Wikilink ${stamp}` } });
    // Wikilinks are stored as edge records, not direct properties.
    await command('edge.create', { source: note, target: project, predicate: 'http://purl.org/dc/terms/references' });

    // A Basic PKM Project field accepts the PPV Project.
    const picker = await ownerRequest.get(`${BASE_URL}/browser/search`, { params: { type: `${BPKM}Project`, q: `E2E Project ${stamp}` } });
    expect(await picker.text()).toContain(project);

    await page.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(page);
    await openObjectTab(page, project, `E2E Project ${stamp}`);
    const board = page.locator('[data-testid="object-dashboard"]').first();
    await expect(board.getByRole('button', { name: `E2E Wikilink ${stamp}` })).toBeVisible({ timeout: 30_000 });
    await board.getByRole('tab', { name: 'People' }).click();
    await expect(board.getByRole('button', { name: `E2E Person ${stamp}` })).toBeVisible({ timeout: 15_000 });

    const saved = page.waitForResponse((r) => r.url().endsWith('/api/commands'));
    const box = board.getByLabel('Note', { exact: true });
    await box.fill(`E2E Added ${stamp}`);
    await box.press('Enter');
    const added = (await (await saved).json()).results[0].iri;
    made.push(added);
    expect(await value(added, `${BPKM}relatedProject`)).toEqual([project]);
  } finally {
    await cleanup();
  }
});

test('Action Zone ticks an action off and keeps the task status in step', async ({ ownerPage: page, ownerRequest }) => {
  test.setTimeout(90_000);
  const { command, value, cleanup } = await setup(ownerRequest);
  const zone = shipped.find((d) => d.name === 'Action Zone')!;
  const made = await (await ownerRequest.post(`${BASE_URL}/api/dashboard`, { data: { ...zone, name: 'E2E Action Zone' } })).json();
  try {
    const action = await command('object.create', { type: `${PPV}ActionItem`, properties: { [TITLE]: `E2E Action ${Date.now()}`, [`${PPV}status`]: 'Active', [`${PPV}doDate`]: today() } });
    expect(await value(action, `${BPKM}taskStatus`)).toEqual(['in-progress']);
    await page.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(page);
    await openDashboardTab(page, made.id, 'E2E Action Zone');
    const row = page.locator(`[data-task-panel="today"] [data-task-row="${action}"]`);
    await expect(row).toBeVisible({ timeout: 30_000 });
    await row.getByRole('checkbox').click();
    await expect.poll(() => value(action, `${BPKM}taskStatus`), { timeout: 20_000 }).toEqual(['done']);
    expect(await value(action, `${BPKM}completedDate`)).toEqual([today()]);
  } finally {
    await ownerRequest.delete(`${BASE_URL}/api/dashboard/${made.id}`);
    await cleanup();
  }
});

test('Alignment Zone shows projects by readable status', async ({ ownerPage: page, ownerRequest }) => {
  test.setTimeout(90_000);
  const { command, cleanup } = await setup(ownerRequest);
  const zone = shipped.find((d) => d.name === 'Alignment Zone')!;
  const made = await (await ownerRequest.post(`${BASE_URL}/api/dashboard`, { data: { ...zone, name: 'E2E Alignment Zone' } })).json();
  try {
    const title = `E2E Held ${Date.now()}`;
    await command('object.create', { type: `${PPV}Project`, properties: { [TITLE]: title, [`${BPKM}status`]: 'on-hold' } });
    await page.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(page);
    await openDashboardTab(page, made.id, 'E2E Alignment Zone');
    const lane = page.locator('.sections-lane', { hasText: title });
    await expect(lane).toBeVisible({ timeout: 30_000 });
    await expect(lane.locator('h4')).toContainText('On Hold');
  } finally {
    await ownerRequest.delete(`${BASE_URL}/api/dashboard/${made.id}`);
    await cleanup();
  }
});

for (const [type, start, end] of [['MonthlyReview', '2031-03-01', '2031-03-31'], ['QuarterlyReview', '2031-01-01', '2031-03-31']]) {
  test(`${type} page loads every section`, async ({ ownerPage: page, ownerRequest }) => {
    test.setTimeout(90_000);
    const { command, cleanup } = await setup(ownerRequest);
    try {
      const title = `E2E ${type} ${Date.now()}`;
      const review = await command('object.create', { type: PPV + type, properties: { [TITLE]: title, 'https://schema.org/startDate': start, 'https://schema.org/endDate': end } });
      const failed: string[] = [];
      page.on('response', (r) => { if (r.url().includes('/object-dashboard/') && r.status() >= 400) failed.push(r.url()); });
      await page.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(page);
      await openObjectTab(page, review, title);
      const board = page.locator('[data-testid="object-dashboard"]').first();
      await expect(board).toBeVisible({ timeout: 30_000 });
      await expect(board.locator('.dashboard-block-loading:visible')).toHaveCount(0, { timeout: 40_000 });
      expect(failed).toEqual([]);
      await page.screenshot({ path: test.info().outputPath(`${type}.png`) });
    } finally {
      await cleanup();
    }
  });
}
