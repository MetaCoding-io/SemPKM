/** Derived facts follow the data by themselves: an action's pillar comes from its project's goal. */
import { test, expect, BASE_URL } from '../../fixtures/auth';

const PPV = 'urn:sempkm:model:ppv:';
const TITLE = 'http://purl.org/dc/terms/title';

test('an action follows its project to another pillar without running inference', async ({ ownerRequest }) => {
  test.setTimeout(90_000);
  const models = await (await ownerRequest.get(`${BASE_URL}/api/models`)).text();
  test.skip(!models.includes('"ppv"'), 'PPV model is not installed');
  const made: string[] = [];
  const send = async (command: string, params: object) =>
    (await (await ownerRequest.post(`${BASE_URL}/api/commands`, { data: [{ command, params }] })).json()).results[0].iri as string;
  const create = async (type: string, name: string, properties: object = {}) => {
    const iri = await send('object.create', { type, properties: { [TITLE]: `E2E ${name} ${Date.now()}`, ...properties } });
    made.push(iri);
    return iri;
  };
  const pillarOf = async (iri: string) =>
    ((await (await ownerRequest.get(`${BASE_URL}/api/inference/triples`)).json()) as any[])
      .filter((t) => t.subject === iri && t.predicate === `${PPV}pillar`).map((t) => t.object);

  try {
    const goalFor = async (name: string) => {
      const pillar = await create(`${PPV}Pillar`, `pillar ${name}`);
      const value = await create(`${PPV}ValueGoal`, `value ${name}`, { [`${PPV}pillar`]: pillar });
      return { pillar, goal: await create(`${PPV}GoalOutcome`, `goal ${name}`, { [`${PPV}valueGoal`]: value }) };
    };
    const health = await goalFor('health');
    const wealth = await goalFor('wealth');
    const project = await create(`${PPV}Project`, 'project', { [`${PPV}goalOutcome`]: health.goal });
    const action = await create(`${PPV}ActionItem`, 'action', { 'urn:sempkm:model:basic-pkm:taskProject': project });
    await expect.poll(() => pillarOf(action), { timeout: 30_000 }).toEqual([health.pillar]);

    await send('object.patch', { iri: project, properties: { [`${PPV}goalOutcome`]: wealth.goal } });
    await expect.poll(() => pillarOf(action), { timeout: 30_000 }).toEqual([wealth.pillar]);
  } finally {
    for (const iri of made.reverse()) await send('object.delete', { iri });
  }
});
