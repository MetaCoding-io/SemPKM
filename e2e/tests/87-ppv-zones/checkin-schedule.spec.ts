/** The daily check-in saves On Schedule and Improvements, which reviews average and list. */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace } from '../../helpers/wait-for';

test('check-in keeps On schedule and Improvements', async ({ ownerPage: page }) => {
  const boards = await (await page.request.get(`${BASE_URL}/api/dashboard`)).json();
  const zone = boards.find((d: any) => d.name === 'Action Zone');
  expect(zone).toBeDefined();
  const open = async () => {
    await page.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(page);
    await page.evaluate(({ id, name }) => (window as any).SemPKM.openDashboardTab(id, name), zone);
  };
  const saved = () => page.waitForResponse((r) => r.url().includes('/api/commands') && r.ok());
  const schedule = page.getByLabel('On schedule, %');
  const improvements = page.getByLabel('Improvements', { exact: true });

  await open();
  const before = [await schedule.inputValue(), await improvements.inputValue()];
  const fill = async (values: string[]) => {
    for (const [i, field] of [schedule, improvements].entries()) {
      if ((await field.inputValue()) === values[i]) continue;
      const done = saved();
      await field.fill(values[i]);
      await field.blur();
      await done;
    }
  };
  await fill(['73', 'Start earlier\nNo phone']);
  await open();
  await expect(schedule).toHaveValue('73');
  await expect(improvements).toHaveValue('Start earlier\nNo phone');
  await fill(before);
});
