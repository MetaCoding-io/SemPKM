/** Validation runs in its own process: a save gets a fresh report, and requests stay quick meanwhile. */
import { test, expect, BASE_URL } from '../../fixtures/auth';

test('requests stay fast while a save is being validated', async ({ ownerRequest }) => {
  test.setTimeout(60_000);
  const send = async (command: string, params: object) =>
    (await (await ownerRequest.post(`${BASE_URL}/api/commands`, { data: [{ command, params }] })).json()).results[0].iri as string;
  const latestRun = async () => (await (await ownerRequest.get(`${BASE_URL}/api/lint/status`)).json()).run_id as string | null;

  const before = await latestRun();
  const iri = await send('object.create', {
    type: 'urn:sempkm:model:basic-pkm:Note',
    properties: { 'http://purl.org/dc/terms/title': `E2E validation ${Date.now()}` },
  });
  try {
    const times: number[] = [];
    await expect(async () => {
      const start = Date.now();
      expect((await ownerRequest.get(`${BASE_URL}/api/health`)).ok()).toBeTruthy();
      times.push(Date.now() - start);
      expect(await latestRun()).not.toBe(before);
    }).toPass({ intervals: [20], timeout: 45_000 });

    times.sort((a, b) => a - b);
    // Before validation had its own process, a tenth of these took over a second.
    expect(times[Math.floor(times.length * 0.9)]).toBeLessThan(500);
  } finally {
    await send('object.delete', { iri });
  }
});
