/**
 * PPV Command Center: zone links, active pillars and quick entry.
 *
 * Builds a throwaway dashboard from the model's own file, so the spec does not
 * depend on when the model was installed.
 */
import { readFileSync } from 'fs';
import { join } from 'path';
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';
import { openDashboardTab } from '../../helpers/dockview';

const PPV = 'urn:sempkm:model:ppv:';
const file = JSON.parse(readFileSync(join(__dirname, '../../../models/ppv/dashboards/ppv.json'), 'utf-8'));
const shipped = (Array.isArray(file) ? file : file.dashboards) as Array<{ name: string; layout: string; blocks: unknown[] }>;

test('Command Center opens zones and pillars and adds a task and a note', async ({ ownerPage, ownerRequest }) => {
  test.setTimeout(90_000);
  const models = await (await ownerRequest.get(`${BASE_URL}/api/models`)).text();
  test.skip(!models.includes('"ppv"'), 'PPV model is not installed');

  const made: string[] = [];
  const objects: string[] = [];
  try {
    const existing: Array<{ name: string }> = await (await ownerRequest.get(`${BASE_URL}/api/dashboard`)).json();
    const wanted = shipped.filter((d) => d.name === 'Command Center'
      || (d.name === 'Action Zone' && !existing.some((e) => e.name === d.name)));
    let centerId = '';
    for (const d of wanted) {
      const name = d.name === 'Command Center' ? 'E2E Command Center' : d.name;
      const resp = await ownerRequest.post(`${BASE_URL}/api/dashboard`, { data: { name, layout: d.layout, blocks: d.blocks } });
      expect(resp.ok()).toBe(true);
      const { id } = await resp.json();
      made.push(id);
      if (d.name === 'Command Center') centerId = id;
    }

    const page = ownerPage;
    await page.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(page);
    await openDashboardTab(page, centerId, 'E2E Command Center');
    const pillars = page.locator('.sections-block .sections-card .tasklist-title');
    await expect(pillars.first()).toBeVisible({ timeout: 20_000 });

    // Every link is reachable: a wrapped row makes the cell taller instead of being cut off.
    const bar = page.locator('.dashboard-widget-content:has(.dashboard-block-action-bar)');
    await expect.poll(() => bar.evaluate((el) => el.scrollHeight - el.clientHeight)).toBeLessThanOrEqual(0);

    // Quick entry creates the object and links to it.
    for (const [label, type] of [['Quick task', `${PPV}ActionItem`], ['Quick note', 'urn:sempkm:model:basic-pkm:Note']]) {
      const box = page.getByLabel(label, { exact: true });
      if (label === 'Quick note' && (await box.count()) === 0) continue; // Basic PKM not installed
      const title = `E2E ${label} ${Date.now()}`;
      const saved = page.waitForResponse((r) => r.url().endsWith('/api/commands'));
      await box.fill(title);
      await box.press('Enter');
      const response = await saved;
      expect(response.status()).toBe(200);
      expect(response.request().postDataJSON()[0].params.type).toBe(type);
      objects.push((await response.json()).results[0].iri);
      await expect(page.locator('.quick-entry').getByRole('button', { name: title })).toBeVisible();
      await expect(box).toHaveValue('');
    }

    // A pillar opens its own page.
    await pillars.first().click();
    await expect(page.locator('[data-testid="object-dashboard"]').first()).toBeVisible({ timeout: 30_000 });

    // A link that names a dashboard opens that dashboard, with the new task on it.
    await page.evaluate((id) => (window as any).SemPKM.openDashboardTab(id), centerId);
    await page.locator('.dashboard-block-action-bar').getByRole('button', { name: 'Action Zone' }).click();
    await expect(page.locator(`[data-task-panel="today"] [data-task-row="${objects[0]}"]`)).toBeVisible({ timeout: 30_000 });
  } finally {
    for (const iri of objects) {
      await ownerRequest.post(`${BASE_URL}/api/commands`, { data: [{ command: 'object.delete', params: { iri } }] });
    }
    for (const id of made) await ownerRequest.delete(`${BASE_URL}/api/dashboard/${id}`);
  }
});
