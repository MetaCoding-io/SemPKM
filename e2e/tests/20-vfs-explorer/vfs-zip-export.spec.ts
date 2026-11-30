/**
 * VFS Markdown Vault ZIP Export E2E Tests (GH #118)
 *
 * Verifies against the live isolated Slot 3 stack:
 * 1. Settings -> Virtual Filesystem "Export Vault (.zip)" UI triggers a valid
 *    .zip download with strategy selection and 0 strict-CSP violations.
 * 2. Per-mount "Export (.zip)" buttons export both system model mounts and
 *    Wave 8 custom `template` mounts while preserving template hierarchy.
 * 3. VFS Browser (`/browser/vfs`) header export button downloads vault ZIP.
 * 4. API endpoints honor session cookies and Bearer token `sparql:read` scope
 *    (401 unauthenticated, 403 insufficient scope, 200 with `sparql:read`).
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { request as pwRequest } from '@playwright/test';
import { execFileSync } from 'child_process';
import { SEL } from '../../helpers/selectors';

interface ZipInspectResult {
  names: string[];
  sampleKey: string | null;
  sampleText: string;
}

function inspectZipFile(zipPath: string): ZipInspectResult {
  const py = [
    'import json, sys, zipfile',
    'p = sys.argv[1]',
    'with zipfile.ZipFile(p, "r") as zf:',
    '    names = zf.namelist()',
    '    md_names = [n for n in names if n.endswith(".md")]',
    '    sample_key = md_names[0] if md_names else None',
    '    sample_text = zf.read(sample_key).decode("utf-8") if sample_key else ""',
    'print(json.dumps({"names": names, "sampleKey": sample_key, "sampleText": sample_text}))',
  ].join('\n');

  const out = execFileSync('python3', ['-c', py, zipPath], {
    encoding: 'utf-8',
    timeout: 10000,
  });
  return JSON.parse(out) as ZipInspectResult;
}

async function openVfsSettings(page: import('@playwright/test').Page) {
  await page.goto(`${BASE_URL}/browser/settings`);
  await page.waitForSelector(SEL.settings.page, { timeout: 10000 });
  const vfsBtn = page.locator('.settings-category-btn[data-category="virtual-filesystem"]');
  await vfsBtn.click();
  await expect(vfsBtn).toHaveClass(/active/);
  await expect(page.locator('#vfs-export-section')).toBeVisible({ timeout: 10000 });
}

test.describe('VFS Vault ZIP Export (GH #118)', () => {
  test('Settings Export Vault (.zip) downloads valid ZIP with zero CSP violations', async ({
    ownerPage,
  }) => {
    const cspViolations: string[] = [];
    await ownerPage.addInitScript(() => {
      (window as any).__exportCspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        (window as any).__exportCspViolations.push(`${e.violatedDirective}:${e.blockedURI}`);
      });
    });

    await openVfsSettings(ownerPage);

    await expect(ownerPage.locator('[data-testid="vfs-export-strategy"]')).toBeVisible();
    await expect(ownerPage.locator('[data-testid="vfs-export-include-attachments"]')).toBeVisible();
    const exportBtn = ownerPage.locator('[data-testid="vfs-export-vault-btn"]');
    await expect(exportBtn).toBeVisible();

    await ownerPage.selectOption('#vfs-export-strategy', 'by-type');

    const [download] = await Promise.all([
      ownerPage.waitForEvent('download', { timeout: 20000 }),
      exportBtn.click(),
    ]);

    expect(download.suggestedFilename()).toBe('sempkm-vault-by-type.zip');
    const dlPath = await download.path();
    expect(dlPath).toBeTruthy();

    const inspected = inspectZipFile(dlPath!);
    expect(inspected.names.length).toBeGreaterThanOrEqual(1);
    for (const name of inspected.names) {
      expect(name.startsWith('/')).toBe(false);
      expect(name.includes('..')).toBe(false);
    }
    expect(inspected.sampleKey).toBeTruthy();
    expect(inspected.sampleText).toContain('object_iri:');
    expect(inspected.sampleText).toContain('type_iri:');

    await expect(ownerPage.locator('#vfs-export-status')).toContainText('Downloaded sempkm-vault-by-type.zip');

    const recorded = await ownerPage.evaluate(() => (window as any).__exportCspViolations || []);
    cspViolations.push(...recorded);
    expect(cspViolations).toEqual([]);
  });

  test('Per-mount Export (.zip) works for custom template mount and model mount', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const mountPath = 'e2e-zip-tpl';
    const listResp = await ownerRequest.get(`${BASE_URL}/api/vfs/mounts`);
    if (listResp.ok()) {
      for (const m of await listResp.json()) {
        if (m.path === mountPath) {
          await ownerRequest.delete(`${BASE_URL}/api/vfs/mounts/${m.id}`);
        }
      }
    }

    const createResp = await ownerRequest.post(`${BASE_URL}/api/vfs/mounts`, {
      data: {
        name: 'E2E ZIP Template Mount',
        path: mountPath,
        strategy: 'template',
        path_template: '{type}/{year}/{slug}.md',
        visibility: 'shared',
        read_only: false,
      },
    });
    expect(createResp.status()).toBe(201);
    const createdMount = await createResp.json();

    try {
      await openVfsSettings(ownerPage);

      // Model mount export button should be visible
      const modelExportBtn = ownerPage.locator('[data-testid="mount-export-btn-model:basic-pkm"]');
      await expect(modelExportBtn).toBeVisible({ timeout: 10000 });

      // Custom template mount export button should be visible
      const tplExportBtn = ownerPage.locator(`[data-testid="mount-export-btn-${createdMount.id}"]`);
      await expect(tplExportBtn).toBeVisible({ timeout: 10000 });

      const [download] = await Promise.all([
        ownerPage.waitForEvent('download', { timeout: 20000 }),
        tplExportBtn.click(),
      ]);

      expect(download.suggestedFilename()).toBe(`${mountPath}.zip`);
      const dlPath = await download.path();
      expect(dlPath).toBeTruthy();

      const inspected = inspectZipFile(dlPath!);
      expect(inspected.names.length).toBeGreaterThanOrEqual(1);
      // Template `{type}/{year}/{slug}.md` produces 3-segment paths
      expect(inspected.names.some((n) => /^[^/]+\/(\d{4}|undated)\/[^/]+\.md$/.test(n))).toBe(true);
      expect(inspected.sampleText).toContain('object_iri:');
    } finally {
      await ownerRequest.delete(`${BASE_URL}/api/vfs/mounts/${createdMount.id}`);
    }
  });

  test('VFS Browser header Export (.zip) button downloads vault archive', async ({
    ownerPage,
  }) => {
    await ownerPage.goto(`${BASE_URL}/browser/vfs`);
    await expect(ownerPage.locator('[data-testid="vfs-browser"]')).toBeVisible({ timeout: 10000 });

    const headerExportBtn = ownerPage.locator('[data-testid="vfs-browser-export-btn"]');
    await expect(headerExportBtn).toBeVisible({ timeout: 10000 });

    const [download] = await Promise.all([
      ownerPage.waitForEvent('download', { timeout: 20000 }),
      headerExportBtn.click(),
    ]);

    expect(download.suggestedFilename()).toBe('sempkm-vault-by-type.zip');
    const dlPath = await download.path();
    expect(dlPath).toBeTruthy();
    const inspected = inspectZipFile(dlPath!);
    expect(inspected.names.length).toBeGreaterThanOrEqual(1);
  });

  test('API enforces auth and sparql:read Bearer token scopes', async ({
    ownerRequest,
  }) => {
    // 1. Unauthenticated request -> 401
    const anonCtx = await pwRequest.newContext({ baseURL: BASE_URL });
    try {
      const anonResp = await anonCtx.get(`${BASE_URL}/api/vfs/export`);
      expect(anonResp.status()).toBe(401);
    } finally {
      await anonCtx.dispose();
    }

    // 2. Create scoped API tokens
    const readTokResp = await ownerRequest.post(`${BASE_URL}/api/auth/tokens`, {
      data: { name: 'e2e-zip-sparql-read', scope: 'sparql:read' },
    });
    expect(readTokResp.status()).toBe(201);
    const readTok = await readTokResp.json();

    const cmdTokResp = await ownerRequest.post(`${BASE_URL}/api/auth/tokens`, {
      data: { name: 'e2e-zip-cmd-only', scope: 'commands:execute' },
    });
    expect(cmdTokResp.status()).toBe(201);
    const cmdTok = await cmdTokResp.json();

    const bearerCtx = await pwRequest.newContext({ baseURL: BASE_URL });
    try {
      // sparql:read token succeeds on /api/vfs/export and /api/vfs/mounts/model:basic-pkm/export
      const okVault = await bearerCtx.get(`${BASE_URL}/api/vfs/export?strategy=flat`, {
        headers: { Authorization: `Bearer ${readTok.token}` },
      });
      expect(okVault.status()).toBe(200);
      expect(okVault.headers()['content-type']).toContain('application/zip');
      const okBody = await okVault.body();
      expect(okBody.subarray(0, 2).toString('binary')).toBe('PK');

      const okModel = await bearerCtx.get(`${BASE_URL}/api/vfs/mounts/model:basic-pkm/export`, {
        headers: { Authorization: `Bearer ${readTok.token}` },
      });
      expect(okModel.status()).toBe(200);

      // commands:execute-only token denied with 403
      const deniedVault = await bearerCtx.get(`${BASE_URL}/api/vfs/export`, {
        headers: { Authorization: `Bearer ${cmdTok.token}` },
      });
      expect(deniedVault.status()).toBe(403);
    } finally {
      await bearerCtx.dispose();
      await ownerRequest.delete(`${BASE_URL}/api/auth/tokens/${readTok.id}`);
      await ownerRequest.delete(`${BASE_URL}/api/auth/tokens/${cmdTok.id}`);
    }
  });
});
