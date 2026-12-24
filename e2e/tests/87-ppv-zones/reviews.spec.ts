/** PPV weekly review page: checklist, reflection and linked wins are saved and survive a reload. */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';
import { openObjectTab } from '../../helpers/dockview';

const PPV = 'urn:sempkm:model:ppv:';

test('weekly review saves steps, reflections and an accomplishment', async ({ ownerPage: page, ownerRequest }) => {
  test.setTimeout(90_000);
  const models = await (await ownerRequest.get(`${BASE_URL}/api/models`)).text();
  test.skip(!models.includes('"ppv"'), 'PPV model is not installed');
  const send = async (command: string, params: object) =>
    (await (await ownerRequest.post(`${BASE_URL}/api/commands`, { data: [{ command, params }] })).json()).results[0].iri as string;

  const title = `E2E week ${Date.now()}`;
  const week = await send('object.create', {
    type: `${PPV}WeeklyReview`,
    properties: {
      'http://purl.org/dc/terms/title': title, [`${PPV}cycle`]: 'weekly',
      'https://schema.org/startDate': '2031-03-03', 'https://schema.org/endDate': '2031-03-09',
    },
  });
  const made = [week];
  const saved = () => page.waitForResponse((r) => r.url().endsWith('/api/commands') && r.status() === 200);
  try {
    const open = async () => {
      await page.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(page);
      await openObjectTab(page, week, title);
      await expect(page.getByLabel('Skim my guiding principles')).toBeVisible({ timeout: 30_000 });
    };
    await open();
    // Two quick ticks in different groups share one property; neither may be lost.
    await Promise.all([saved(), page.getByLabel('Skim my guiding principles').check()]);
    await Promise.all([saved(), page.getByLabel('Clear the email inbox').check()]);
    await page.getByLabel('Focus for this week').fill('Ship it');
    await Promise.all([saved(), page.getByLabel('Focus for this week').blur()]);
    await Promise.all([saved(), page.getByLabel('4', { exact: true }).check()]);

    const box = page.getByLabel('Accomplishment', { exact: true });
    await box.fill('E2E win');
    const [created] = await Promise.all([saved(), box.press('Enter')]);
    made.push((await created.json()).results[0].iri);
    await expect(page.locator('.sections-table').getByRole('button', { name: 'E2E win' })).toBeVisible({ timeout: 15_000 });

    await open();
    await expect(page.getByLabel('Skim my guiding principles')).toBeChecked();
    await expect(page.getByLabel('Clear the email inbox')).toBeChecked();
    await expect(page.getByLabel('Focus for this week')).toHaveValue('Ship it');
    await expect(page.getByLabel('4', { exact: true })).toBeChecked();
  } finally {
    for (const iri of made) await send('object.delete', { iri });
  }
});
