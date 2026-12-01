/*
 * NOTE: Infrastructure constraint — tests 1-6 require a FRESH Docker stack.
 *
 * The setup wizard can only run once (setup_mode=true). After the wizard completes,
 * subsequent test runs leave the stack in setup_complete=true state, causing these
 * tests to skip because the setup form is no longer shown.
 *
 * - On first run from a fresh stack (`down -v && up --wait`):
 *   all tests PASS end-to-end (covering GH #68 and GH #69).
 * - On subsequent runs against a seeded stack: fresh-only tests SKIP, and
 *   post-setup invariant tests ALWAYS run.
 */

/**
 * Setup Wizard E2E Tests (GH #68 & GH #69)
 *
 * Tests the full two-step first-run setup flow:
 * 1. Fresh instance reports setup_mode=true, setup_complete=false, instance_configured=false,
 *    and urn:sempkm:current contains NO basic-pkm seed objects yet (GH #69).
 * 2. Navigating to / redirects to /setup.html showing Step 1 (deployment mode).
 * 3. Selecting Custom Domain in Step 1 succeeds without sentinel 409 conflict (GH #68)
 *    and transitions to Step 2 (#setupForm + #setup-include-seed checked).
 * 4. Submitting an invalid setup token shows an error.
 * 5. Submitting the valid setup token completes setup, redirects to /, materializes
 *    deferred basic-pkm seed data (GH #69), and mints new objects under the
 *    configured custom domain BASE_NAMESPACE.
 * 6. Post-setup invariants: auth status reports setup_complete=true, second setup
 *    and configure-instance calls are rejected.
 */
import { test, expect } from '@playwright/test';
import { execSync } from 'child_process';

const BASE_URL = process.env.TEST_BASE_URL || 'http://localhost:3901';
const TEST_COMPOSE_FILE = process.env.TEST_COMPOSE_FILE || 'docker-compose.test.yml';
const TEST_COMPOSE_PROJECT = process.env.COMPOSE_PROJECT_NAME || '';
const OWNER_EMAIL = process.env.TEST_OWNER_EMAIL || 'owner@test.local';

function composePrefix(): string {
  const projectFlag = TEST_COMPOSE_PROJECT ? `-p ${TEST_COMPOSE_PROJECT} ` : '';
  return `docker compose ${projectFlag}-f ${TEST_COMPOSE_FILE}`;
}

/** Read the setup token from the Docker API container */
function readSetupToken(): string {
  const root = execSync('git rev-parse --show-toplevel', { encoding: 'utf-8' }).trim();
  const prefix = composePrefix();
  try {
    return execSync(
      `${prefix} exec -T api cat /app/data/.setup-token`,
      { cwd: root, encoding: 'utf-8', timeout: 10000 },
    ).trim();
  } catch {
    const logs = execSync(
      `${prefix} logs api 2>&1`,
      { cwd: root, encoding: 'utf-8', timeout: 10000 },
    );
    const match = logs.match(/Setup token:\s+(\S+)/);
    if (!match) throw new Error('Could not extract setup token from container');
    return match[1];
  }
}

/** Query the triplestore inside the API container to verify pre-setup seed state */
function countBasicPkmSeedSubjectsBeforeSetup(): number {
  const root = execSync('git rev-parse --show-toplevel', { encoding: 'utf-8' }).trim();
  const prefix = composePrefix();
  const py = [
    'import asyncio',
    'from app.config import settings',
    'from app.triplestore.client import TriplestoreClient',
    'async def _q():',
    '    c = TriplestoreClient(settings.triplestore_url, settings.repository_id)',
    '    r = await c.query(\'SELECT (COUNT(DISTINCT ?s) AS ?cnt) WHERE { GRAPH <urn:sempkm:current> { ?s a ?t . FILTER(STRSTARTS(STR(?s), "urn:sempkm:model:basic-pkm:seed-")) } }\')',
    '    await c.close()',
    '    print(r["results"]["bindings"][0]["cnt"]["value"])',
    'asyncio.run(_q())',
  ].join('\n');
  const out = execSync(
    `${prefix} exec -T api python -`,
    { cwd: root, input: py, encoding: 'utf-8', timeout: 15000 },
  ).trim();
  return Number.parseInt(out.split(/\s+/).pop() || '0', 10);
}

test.describe('Setup Wizard', () => {
  async function isSetupComplete(request: any): Promise<boolean> {
    try {
      const resp = await request.get(`${BASE_URL}/api/auth/status`);
      if (!resp.ok()) return false;
      const data = await resp.json();
      return data.setup_complete === true;
    } catch {
      return false;
    }
  }

  test('fresh instance reports setup_mode=true and defers starter seed data (GH #69)', async ({ request }) => {
    test.skip(await isSetupComplete(request), 'Setup already completed — requires fresh stack');

    const resp = await request.get(`${BASE_URL}/api/auth/status`);
    expect(resp.ok()).toBeTruthy();

    const data = await resp.json();
    expect(data.setup_mode).toBe(true);
    expect(data.setup_complete).toBe(false);
    expect(data.instance_configured).toBe(false);

    // Before setup wizard completes, no basic-pkm seed objects should be in urn:sempkm:current
    expect(countBasicPkmSeedSubjectsBeforeSetup()).toBe(0);
  });

  test('navigating to root redirects to setup page Step 1', async ({ page, request }) => {
    test.skip(await isSetupComplete(request), 'Setup already completed — requires fresh stack');

    await page.goto(BASE_URL);
    await page.waitForURL('**/setup.html', { timeout: 10000 });
    expect(page.url()).toContain('/setup.html');
    await expect(page.locator('#setup-step-1')).toBeVisible();
    await expect(page.locator('#step-indicator')).toContainText('Step 1 of 2');
  });

  test('Step 1 configures custom domain and HTTP/HTTPS namespace paths (GH #68, GH #70)', async ({ page, request }) => {
    test.skip(await isSetupComplete(request), 'Setup already completed — requires fresh stack');

    await page.goto(`${BASE_URL}/setup.html`);
    await expect(page.locator('#setup-step-1')).toBeVisible();

    await page.click('label[for="mode-domain"]');
    await expect(page.locator('#domain-input')).toBeVisible();

    // 1. Invalid URI scheme is rejected in UI without advancing
    await page.fill('#domain-input', 'ftp://example.org/kb/');
    await page.click('#setup-next-btn');
    await expect(page.locator('#setup-message')).toContainText(/valid domain|namespace URI/i);
    await expect(page.locator('#setup-step-1')).toBeVisible();

    // 2. Bare hostname preserves legacy https://<host>/data/ behavior
    await page.fill('#domain-input', 'kb.example.test');
    const [bareResp] = await Promise.all([
      page.waitForResponse(r => r.url().includes('/api/setup/configure-instance')),
      page.click('#setup-next-btn'),
    ]);
    expect(bareResp.status()).toBe(200);
    const bareData = await bareResp.json();
    expect(bareData.base_namespace).toBe('https://kb.example.test/data/');
    expect(bareData.app_base_url).toBe('https://kb.example.test');
    await expect(page.locator('#setup-step-2')).toBeVisible({ timeout: 5000 });

    // 3. Go back and test HTTP URI with path via API & HTTPS URI with path in UI
    await page.click('#setup-back-btn');
    await expect(page.locator('#setup-step-1')).toBeVisible();

    const httpResp = await request.post(`${BASE_URL}/api/setup/configure-instance`, {
      data: { mode: 'domain', domain: 'http://example.org/kb/' },
    });
    expect(httpResp.status()).toBe(200);
    const httpData = await httpResp.json();
    expect(httpData.base_namespace).toBe('http://example.org/kb/');
    expect(httpData.app_base_url).toBe('http://example.org');

    // Invalid query/fragment rejected by backend API with 400
    const badApiResp = await request.post(`${BASE_URL}/api/setup/configure-instance`, {
      data: { mode: 'domain', domain: 'https://example.org/kb/?q=1' },
    });
    expect(badApiResp.status()).toBe(400);

    // 4. Enter HTTPS URI without trailing slash -> normalized to https://example.org/kb/ and advances to Step 2
    await page.fill('#domain-input', 'https://example.org/kb');
    const [httpsResp] = await Promise.all([
      page.waitForResponse(r => r.url().includes('/api/setup/configure-instance')),
      page.click('#setup-next-btn'),
    ]);
    expect(httpsResp.status()).toBe(200);
    const httpsData = await httpsResp.json();
    expect(httpsData.base_namespace).toBe('https://example.org/kb/');
    expect(httpsData.app_base_url).toBe('https://example.org');
    await expect(page.locator('#domain-input')).toHaveValue('https://example.org/kb/');

    // Should advance to Step 2 (no sentinel 409 error)
    await expect(page.locator('#setup-step-2')).toBeVisible({ timeout: 5000 });
    await expect(page.locator('#step-indicator')).toContainText('Step 2 of 2');
    await expect(page.locator('#setupForm')).toBeVisible();
    await expect(page.locator('#setup-token')).toBeVisible();
    await expect(page.locator('#setup-email')).toBeVisible();
    await expect(page.locator('#setup-include-seed')).toBeChecked();
  });

  test('submitting invalid token in Step 2 shows error', async ({ page, request }) => {
    test.skip(await isSetupComplete(request), 'Setup already completed — requires fresh stack');

    await page.goto(`${BASE_URL}/setup.html`);
    // If instance_configured=true from previous test, Step 2 loads directly
    await expect(page.locator('#setupForm')).toBeVisible({ timeout: 5000 });

    await page.fill('#setup-token', 'invalid-token-12345');
    await page.click('#setupForm button[type="submit"]');

    await expect(page.locator('#setup-message')).toContainText('Invalid setup token', { timeout: 5000 });
  });

  test('completing setup materializes starter seed data and applies configured BASE_NAMESPACE (GH #69)', async ({ page, request }) => {
    test.skip(await isSetupComplete(request), 'Setup already completed — requires fresh stack');

    const token = readSetupToken();

    await page.goto(`${BASE_URL}/setup.html`);
    await expect(page.locator('#setupForm')).toBeVisible({ timeout: 5000 });

    await page.fill('#setup-token', token);
    await page.fill('#setup-email', OWNER_EMAIL);
    await expect(page.locator('#setup-include-seed')).toBeChecked();
    await page.click('#setupForm button[type="submit"]');

    await expect(page.locator('#setup-message')).toContainText('Instance claimed successfully', { timeout: 10000 });
    await page.waitForURL(url => !url.toString().includes('setup.html'), { timeout: 10000 });

    // Extract session cookie from browser context to verify SPARQL seed data & object creation
    const cookies = await page.context().cookies();
    const sessionCookie = cookies.find(c => c.name === 'sempkm_session');
    expect(sessionCookie).toBeTruthy();

    // Verify basic-pkm seed data was materialized after setup completed
    const sparqlResp = await request.post(`${BASE_URL}/api/sparql`, {
      headers: { Cookie: `sempkm_session=${sessionCookie!.value}` },
      data: {
        query: 'ASK { <urn:sempkm:model:basic-pkm:seed-project-sempkm> a <urn:sempkm:model:basic-pkm:Project> }',
      },
    });
    expect(sparqlResp.ok()).toBeTruthy();
    const sparqlData = await sparqlResp.json();
    expect(sparqlData.boolean).toBe(true);

    // Verify new objects created after setup mint IRIs under the configured domain BASE_NAMESPACE
    const cmdResp = await request.post(`${BASE_URL}/api/commands`, {
      headers: { Cookie: `sempkm_session=${sessionCookie!.value}` },
      data: {
        command: 'object.create',
        params: {
          type: 'urn:sempkm:model:basic-pkm:Note',
          properties: { 'http://purl.org/dc/terms/title': 'Post-Setup Domain Note' },
        },
      },
    });
    expect(cmdResp.ok()).toBeTruthy();
    const cmdData = await cmdResp.json();
    expect(cmdData.results[0].iri).toMatch(/^https:\/\/example\.org\/kb\/Note\//);
  });

  test('after setup, auth status reports setup_complete=true', async ({ request }) => {
    const resp = await request.get(`${BASE_URL}/api/auth/status`);
    expect(resp.ok()).toBeTruthy();

    const data = await resp.json();
    expect(data.setup_complete).toBe(true);
    expect(data.setup_mode).toBe(false);
    expect(data.instance_configured).toBe(true);
  });

  test('second setup attempt returns error', async ({ request }) => {
    const resp = await request.post(`${BASE_URL}/api/auth/setup`, {
      data: { token: 'any-token', email: 'hacker@evil.com' },
    });
    expect(resp.status()).toBe(400);

    const data = await resp.json();
    expect(data.detail).toContain('Setup already completed');
  });

  test('configure-instance returns 403 after setup completes', async ({ request }) => {
    const resp = await request.post(`${BASE_URL}/api/setup/configure-instance`, {
      data: { mode: 'local' },
    });
    expect(resp.status()).toBe(403);
  });
});
