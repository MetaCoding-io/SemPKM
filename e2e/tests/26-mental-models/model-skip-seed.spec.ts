/**
 * Mental Model Install skip_seed E2E Tests (GH #72)
 *
 * Verifies:
 * 1. Installing a Mental Model via Admin UI with "Skip sample data" checked
 *    installs the model without materializing seed instances into urn:sempkm:current
 *    (so immediate uninstall succeeds without needing to delete seed objects).
 * 2. Installing via POST /api/models/install with skip_seed=true skips seed data.
 * 3. Installing via POST /api/models/install with omitted skip_seed (default)
 *    materializes seed data into urn:sempkm:current.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEL } from '../../helpers/selectors';
import { waitForIdle } from '../../helpers/wait-for';

async function countModelInstances(ownerRequest: any, modelPrefix: string): Promise<number> {
  const query = `
    SELECT (COUNT(DISTINCT ?s) AS ?cnt) WHERE {
      GRAPH <urn:sempkm:current> {
        ?s a ?type .
        FILTER(STRSTARTS(STR(?type), "${modelPrefix}"))
      }
    }
  `;
  const resp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
    data: { query },
  });
  expect(resp.status()).toBe(200);
  const data = await resp.json();
  const val = data?.results?.bindings?.[0]?.cnt?.value ?? '0';
  return Number.parseInt(val, 10);
}

async function cleanupPpv(ownerRequest: any): Promise<void> {
  const instanceQuery = `
    SELECT DISTINCT ?s WHERE {
      GRAPH <urn:sempkm:current> {
        ?s a ?type .
        FILTER(STRSTARTS(STR(?type), "urn:sempkm:model:ppv:"))
      }
    }
  `;
  const resp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
    data: { query: instanceQuery },
  });
  if (resp.status() === 200) {
    const data = await resp.json();
    const iris: string[] = (data?.results?.bindings || [])
      .map((b: any) => b.s?.value)
      .filter(Boolean);
    if (iris.length > 0) {
      await ownerRequest.post(`${BASE_URL}/browser/objects/delete`, {
        data: { iris },
      });
    }
  }
  await ownerRequest.delete(`${BASE_URL}/api/models/ppv`);
}

test.describe('Mental Model skip_seed (GH #72)', () => {
  test.setTimeout(90_000);

  test('Admin UI skip_seed checkbox and API skip_seed vs default seed', async ({
    ownerPage,
    ownerRequest,
  }) => {
    ownerPage.on('dialog', (dialog) => dialog.accept());

    // Pre-clean PPV if left over from an earlier run
    await cleanupPpv(ownerRequest);
    expect(await countModelInstances(ownerRequest, 'urn:sempkm:model:ppv:')).toBe(0);

    // 1. Admin UI: install PPV via "Install from path..." with Skip sample data checked
    await ownerPage.goto(`${BASE_URL}/admin/models`);
    await ownerPage.waitForSelector(SEL.admin.modelList, { timeout: 15_000 });

    await ownerPage.locator('details.install-path-details summary').click();
    await ownerPage.locator('#model-path').fill('/app/models/ppv');
    const skipSeedCheckbox = ownerPage.locator('#install-path-skip-seed');
    await expect(skipSeedCheckbox).not.toBeChecked();
    await skipSeedCheckbox.check();
    await expect(skipSeedCheckbox).toBeChecked();

    await ownerPage.locator('.install-path-form button[type="submit"]').click();
    await expect(ownerPage.locator('#admin-messages')).toContainText('Seed data skipped', {
      timeout: 20_000,
    });
    await waitForIdle(ownerPage);

    // Verify PPV is listed AND zero PPV seed instances exist in urn:sempkm:current
    await expect(ownerPage.locator(SEL.admin.modelList)).toContainText(/Pillars|PPV/i);
    expect(await countModelInstances(ownerRequest, 'urn:sempkm:model:ppv:')).toBe(0);

    // Because no seed objects were created, uninstall succeeds immediately with 0 instance deletions
    const delAfterUiResp = await ownerRequest.delete(`${BASE_URL}/api/models/ppv`);
    expect(delAfterUiResp.status()).toBe(200);

    // 2. API: skip_seed=true skips seed data
    const apiSkipResp = await ownerRequest.post(`${BASE_URL}/api/models/install`, {
      data: { path: '/app/models/ppv', skip_seed: true },
    });
    expect(apiSkipResp.status()).toBe(201);
    expect(await countModelInstances(ownerRequest, 'urn:sempkm:model:ppv:')).toBe(0);

    const delAfterApiSkipResp = await ownerRequest.delete(`${BASE_URL}/api/models/ppv`);
    expect(delAfterApiSkipResp.status()).toBe(200);

    // 3. API: omitted skip_seed (default) materializes seed data
    const apiDefaultResp = await ownerRequest.post(`${BASE_URL}/api/models/install`, {
      data: { path: '/app/models/ppv' },
    });
    expect(apiDefaultResp.status()).toBe(201);
    const seededCount = await countModelInstances(ownerRequest, 'urn:sempkm:model:ppv:');
    expect(seededCount).toBeGreaterThan(0);

    // Cleanup PPV instances + model
    await cleanupPpv(ownerRequest);
  });
});
