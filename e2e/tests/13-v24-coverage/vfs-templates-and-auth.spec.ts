/**
 * VFS Template Mounts, Read-Only Marking & WebDAV Write Auth E2E Tests
 *
 * Covers GH #23 and GH #19 against the live isolated stack:
 * 1. Settings UI -> Virtual Filesystem: template strategy creation, preview,
 *    read-only marking/badge, VFS Browser lazy-tree browsing, and editing.
 * 2. WebDAV enforcement: guest / read-only token 403 on PUT, read-only mount
 *    403 on PUT, DELETE/MKCOL/MOVE 403, path traversal rejection, and
 *    authorized owner/member PUT write-back on a template mount.
 */
import { test, expect, OWNER_EMAIL, BASE_URL } from '../../fixtures/auth';
import { request } from '@playwright/test';
import { execFileSync, execSync } from 'child_process';
import { SEL } from '../../helpers/selectors';
import { waitForWorkspace } from '../../helpers/wait-for';

const DAV_URL = `${BASE_URL}/dav`;
const GUEST_EMAIL = 'vfs-guest-e2e@example.com';

function ensureGuestUserRole(email: string) {
  const root = execSync('git rev-parse --show-toplevel', { encoding: 'utf-8' }).trim();
  const composeFile = process.env.TEST_COMPOSE_FILE || 'docker-compose.test.yml';
  const args = ['compose'];
  if (process.env.COMPOSE_PROJECT_NAME) {
    args.push('-p', process.env.COMPOSE_PROJECT_NAME);
  }
  args.push('-f', composeFile, 'exec', '-T', 'api', 'python', '-');
  const py = [
    'import sqlite3',
    "c = sqlite3.connect('/app/data/sempkm.db')",
    `c.execute("UPDATE users SET role='guest' WHERE email=?", (${JSON.stringify(email)},))`,
    'c.commit()',
  ].join('\n');
  execFileSync('docker', args, {
    cwd: root,
    input: py,
    encoding: 'utf-8',
    timeout: 10000,
  });
}

async function cleanupMountsByPrefix(ownerRequest: any, prefixes: string[]) {
  const resp = await ownerRequest.get(`${BASE_URL}/api/vfs/mounts`);
  if (!resp.ok()) return;
  const mounts = await resp.json();
  for (const m of mounts) {
    if (prefixes.includes(m.path)) {
      await ownerRequest.delete(`${BASE_URL}/api/vfs/mounts/${m.id}`);
    }
  }
}

async function openVfsSettings(page: import('@playwright/test').Page) {
  await page.goto(`${BASE_URL}/browser/settings`);
  await page.waitForSelector(SEL.settings.page, { timeout: 10000 });
  const vfsBtn = page.locator('.settings-category-btn[data-category="virtual-filesystem"]');
  await vfsBtn.click();
  await expect(vfsBtn).toHaveClass(/active/);
  await expect(page.locator('#vfs-mount-section')).toBeVisible();
}

test.describe('VFS Templates & Write Auth', () => {
  test('UI template mount creation, preview, read-only badge, and VFS browser', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const mountPath = 'e2e-tpl-ui';
    await cleanupMountsByPrefix(ownerRequest, [mountPath, 'e2e-template-uie2e-tpl-ui', 'e2e-template-ui']);

    await openVfsSettings(ownerPage);

    // Model mounts should show System and Read-only badges
    const modelItem = ownerPage.locator('.mount-list-item--model').first();
    await expect(modelItem).toBeVisible({ timeout: 10000 });
    await expect(modelItem.locator('.mount-list-badge--readonly')).toHaveText('Read-only');
    await expect(modelItem.locator('.mount-list-badge--system')).toHaveText('System');

    // Fill custom template mount form (fill #mount-path before #mount-name so blur auto-slug doesn't race)
    await ownerPage.fill('#mount-path', mountPath);
    await ownerPage.fill('#mount-name', 'E2E Template UI');
    await ownerPage.selectOption('#mount-strategy', 'template');

    const tplRow = ownerPage.locator('#mount-path-template-row');
    await expect(tplRow).toBeVisible();
    await ownerPage.fill('#mount-path-template', '{type}/{year}/{slug}.md');

    // Preview button should render template directories
    await ownerPage.locator('[data-action="mount-preview"]').click();
    const previewTree = ownerPage.locator('#mount-preview-tree');
    await expect(previewTree).toBeVisible({ timeout: 10000 });
    await expect(previewTree).toContainText('Note');

    // Mark read-only and create
    await ownerPage.check('#mount-read-only');
    await ownerPage.click('#mount-submit-btn');

    // Verify new mount appears with Template + Read-only badges
    const customItem = ownerPage.locator('#mount-list-items .mount-list-item', {
      hasText: 'E2E Template UI',
    });
    await expect(customItem).toBeVisible({ timeout: 10000 });
    await expect(customItem.locator('.mount-list-badge--template')).toHaveText('Template');
    await expect(customItem.locator('.mount-list-badge--readonly')).toHaveText('Read-only');
    await expect(customItem).toContainText('{type}/{year}/{slug}.md');

    // Browse in /browser/vfs
    await ownerPage.goto(`${BASE_URL}/browser/vfs`);
    await ownerPage.waitForSelector('[data-testid="vfs-browser"]', { timeout: 10000 });
    const vfsMountRow = ownerPage.locator('.vfs-tree-row', { hasText: 'E2E Template UI' });
    await expect(vfsMountRow).toBeVisible({ timeout: 10000 });
    await expect(vfsMountRow.locator('.vfs-tree-badge')).toContainText('read-only');

    // Expand template mount -> Note folder -> year folder -> .md files
    await vfsMountRow.click();
    const noteFolder = ownerPage.locator('.vfs-tree-row', { hasText: 'Note' }).last();
    await expect(noteFolder).toBeVisible({ timeout: 10000 });

    // Edit mount in Settings to clear read_only and verify badge disappears
    await openVfsSettings(ownerPage);
    const itemToEdit = ownerPage.locator('#mount-list-items .mount-list-item', {
      hasText: 'E2E Template UI',
    });
    await expect(itemToEdit).toBeVisible({ timeout: 10000 });
    await itemToEdit.locator('[data-action="mount-edit"]').click();
    await expect(ownerPage.locator('#mount-read-only')).toBeChecked();
    await ownerPage.uncheck('#mount-read-only');
    await ownerPage.click('#mount-submit-btn');

    const updatedItem = ownerPage.locator('#mount-list-items .mount-list-item', {
      hasText: 'E2E Template UI',
    });
    await expect(updatedItem).toBeVisible({ timeout: 10000 });
    await expect(updatedItem.locator('.mount-list-badge--readonly')).toHaveCount(0);

    await cleanupMountsByPrefix(ownerRequest, [mountPath]);
  });

  test('WebDAV write authorization, read-only mount guard, and template write-back', async ({
    ownerRequest,
    ownerSessionToken,
  }) => {
    const rwPath = 'e2e-tpl-rw';
    const roPath = 'e2e-tpl-ro';
    await cleanupMountsByPrefix(ownerRequest, [rwPath, roPath, 'guest-mount']);

    // 1. Create writable & read-only template mounts via API
    const rwResp = await ownerRequest.post(`${BASE_URL}/api/vfs/mounts`, {
      data: {
        name: 'E2E Tpl RW',
        path: rwPath,
        strategy: 'template',
        path_template: '{type}/{year}/{slug}.md',
        read_only: false,
        visibility: 'shared',
      },
    });
    expect(rwResp.status()).toBe(201);
    const rwMount = await rwResp.json();

    const roResp = await ownerRequest.post(`${BASE_URL}/api/vfs/mounts`, {
      data: {
        name: 'E2E Tpl RO',
        path: roPath,
        strategy: 'template',
        path_template: '{type}/{slug}.md',
        read_only: true,
        visibility: 'shared',
      },
    });
    expect(roResp.status()).toBe(201);
    const roMount = await roResp.json();

    // Verify invalid path traversal template is rejected with 400/422
    const badTplResp = await ownerRequest.post(`${BASE_URL}/api/vfs/mounts`, {
      data: {
        name: 'Bad Traversal',
        path: 'e2e-bad-tpl',
        strategy: 'template',
        path_template: '../{type}/{slug}.md',
      },
    });
    expect([400, 422]).toContain(badTplResp.status());

    // 2. Create owner full-write token & owner read-only token
    const tokenIds: string[] = [];
    const ownerFullTokResp = await ownerRequest.post(`${BASE_URL}/api/auth/tokens`, {
      data: { name: 'e2e-owner-rw-' + Date.now(), scope: '*' },
    });
    expect(ownerFullTokResp.status()).toBe(201);
    const ownerFullTok = await ownerFullTokResp.json();
    tokenIds.push(ownerFullTok.id);
    const ownerFullAuth =
      'Basic ' + Buffer.from(`${OWNER_EMAIL}:${ownerFullTok.token}`).toString('base64');

    const ownerRoTokResp = await ownerRequest.post(`${BASE_URL}/api/auth/tokens`, {
      data: { name: 'e2e-owner-ro-' + Date.now(), scope: 'objects:read' },
    });
    expect(ownerRoTokResp.status()).toBe(201);
    const ownerRoTok = await ownerRoTokResp.json();
    tokenIds.push(ownerRoTok.id);
    const ownerRoAuth =
      'Basic ' + Buffer.from(`${OWNER_EMAIL}:${ownerRoTok.token}`).toString('base64');

    // 3. Invite & authenticate a guest user + create a guest API token
    const inviteResp = await ownerRequest.post(`${BASE_URL}/api/auth/invite`, {
      data: { email: GUEST_EMAIL, role: 'guest' },
    });
    expect([200, 201, 409]).toContain(inviteResp.status());

    const guestCtx = await request.newContext({ baseURL: BASE_URL });
    const mlResp = await guestCtx.post(`${BASE_URL}/api/auth/magic-link`, {
      data: { email: GUEST_EMAIL },
    });
    expect(mlResp.ok()).toBeTruthy();
    const mlData = await mlResp.json();
    const verifyResp = await guestCtx.post(`${BASE_URL}/api/auth/verify`, {
      data: { token: mlData.token },
    });
    expect(verifyResp.ok()).toBeTruthy();
    const guestCookieMatch = (verifyResp.headers()['set-cookie'] || '').match(
      /sempkm_session=([^;]+)/,
    );
    expect(guestCookieMatch).toBeTruthy();
    const guestSession = guestCookieMatch![1];

    // Ensure the user's DB role is 'guest' (verify_token defaults new users to 'member')
    ensureGuestUserRole(GUEST_EMAIL);
    const guestMeResp = await guestCtx.get(`${BASE_URL}/api/auth/me`, {
      headers: { Cookie: `sempkm_session=${guestSession}` },
    });
    expect(guestMeResp.ok()).toBeTruthy();
    expect((await guestMeResp.json()).role).toBe('guest');

    const guestTokResp = await guestCtx.post(`${BASE_URL}/api/auth/tokens`, {
      headers: { Cookie: `sempkm_session=${guestSession}` },
      data: { name: 'e2e-guest-' + Date.now(), scope: '*' },
    });
    expect(guestTokResp.status()).toBe(201);
    const guestTok = await guestTokResp.json();
    const guestAuth =
      'Basic ' + Buffer.from(`${GUEST_EMAIL}:${guestTok.token}`).toString('base64');

    // Guest cannot create mounts via API
    const guestMountCreate = await guestCtx.post(`${BASE_URL}/api/vfs/mounts`, {
      headers: { Cookie: `sempkm_session=${guestSession}` },
      data: { name: 'Guest Mount', path: 'guest-mount', strategy: 'flat' },
    });
    expect(guestMountCreate.status()).toBe(403);

    // 4. Discover a real .md file inside the writable template mount via PROPFIND
    const propType = await ownerRequest.fetch(`${DAV_URL}/${rwPath}/Note/`, {
      method: 'PROPFIND',
      headers: {
        Authorization: ownerFullAuth,
        'Content-Type': 'application/xml; charset=utf-8',
        Depth: '1',
      },
      data: '<?xml version="1.0" encoding="utf-8"?><propfind xmlns="DAV:"><allprop/></propfind>',
    });
    expect(propType.status()).toBe(207);
    const typeXml = await propType.text();
    const yearMatch = typeXml.match(/:href>([^<]*\/Note\/([^</]+)\/)<\//);
    expect(yearMatch).toBeTruthy();
    const yearFolderHref = yearMatch![1];
    const yearUrl = yearFolderHref.startsWith('/dav')
      ? `${BASE_URL}${yearFolderHref}`
      : `${BASE_URL}/dav${yearFolderHref}`;

    const propFiles = await ownerRequest.fetch(yearUrl, {
      method: 'PROPFIND',
      headers: {
        Authorization: ownerFullAuth,
        'Content-Type': 'application/xml; charset=utf-8',
        Depth: '1',
      },
      data: '<?xml version="1.0" encoding="utf-8"?><propfind xmlns="DAV:"><allprop/></propfind>',
    });
    expect(propFiles.status()).toBe(207);
    const filesXml = await propFiles.text();
    const mdMatch = filesXml.match(/:href>([^<]*\.md)<\//);
    expect(mdMatch).toBeTruthy();
    const rwFileHref = mdMatch![1];
    const rwFileUrl = rwFileHref.startsWith('/dav')
      ? `${BASE_URL}${rwFileHref}`
      : `${BASE_URL}/dav${rwFileHref}`;
    const filenameOnly = rwFileHref.split('/').pop()!;

    // GET original content + ETag
    const origGet = await ownerRequest.get(rwFileUrl, {
      headers: { Authorization: ownerFullAuth },
    });
    expect(origGet.ok()).toBeTruthy();
    const origText = await origGet.text();
    const etag = origGet.headers()['etag'];
    expect(etag).toBeTruthy();

    // 5. Guest PUT -> 403 Forbidden
    const guestPut = await ownerRequest.fetch(rwFileUrl, {
      method: 'PUT',
      headers: {
        Authorization: guestAuth,
        'Content-Type': 'text/markdown',
      },
      data: origText + '\n\nGuest edit attempt',
    });
    expect(guestPut.status()).toBe(403);

    // 6. Read-only token PUT -> 403 Forbidden
    const roTokPut = await ownerRequest.fetch(rwFileUrl, {
      method: 'PUT',
      headers: {
        Authorization: ownerRoAuth,
        'Content-Type': 'text/markdown',
      },
      data: origText + '\n\nRead-only token edit attempt',
    });
    expect(roTokPut.status()).toBe(403);

    // 7. Read-only mount PUT -> 403 Forbidden (even with owner full token)
    const roFileUrl = `${DAV_URL}/${roPath}/Note/${filenameOnly}`;
    const roMountGet = await ownerRequest.get(roFileUrl, {
      headers: { Authorization: ownerFullAuth },
    });
    expect(roMountGet.ok()).toBeTruthy();
    const roMountPut = await ownerRequest.fetch(roFileUrl, {
      method: 'PUT',
      headers: {
        Authorization: ownerFullAuth,
        'Content-Type': 'text/markdown',
      },
      data: origText + '\n\nRead-only mount edit attempt',
    });
    expect(roMountPut.status()).toBe(403);

    // 8. DELETE, MKCOL, MOVE -> 403 Forbidden
    const delResp = await ownerRequest.fetch(rwFileUrl, {
      method: 'DELETE',
      headers: { Authorization: ownerFullAuth },
    });
    expect(delResp.status()).toBe(403);

    const mkcolResp = await ownerRequest.fetch(`${yearUrl}new-subdir/`, {
      method: 'MKCOL',
      headers: { Authorization: ownerFullAuth },
    });
    expect(mkcolResp.status()).toBe(403);

    const moveResp = await ownerRequest.fetch(rwFileUrl, {
      method: 'MOVE',
      headers: {
        Authorization: ownerFullAuth,
        Destination: `${yearUrl}renamed-note.md`,
      },
    });
    expect(moveResp.status()).toBe(403);

    // 9. Authorized owner PUT on writable template mount -> 204 & persists body
    const marker = `E2E template writeback ${Date.now()}`;
    const updatedPayload = `${origText.trimEnd()}\n\n${marker}\n`;
    const okPut = await ownerRequest.fetch(rwFileUrl, {
      method: 'PUT',
      headers: {
        Authorization: ownerFullAuth,
        'Content-Type': 'text/markdown',
        'If-Match': etag!,
      },
      data: updatedPayload,
    });
    expect([200, 204]).toContain(okPut.status());

    const verifyGet = await ownerRequest.get(rwFileUrl, {
      headers: { Authorization: ownerFullAuth },
    });
    expect(verifyGet.ok()).toBeTruthy();
    const verifyText = await verifyGet.text();
    expect(verifyText).toContain(marker);

    // Restore original content so seed data remains clean
    const restoreEtag = verifyGet.headers()['etag'];
    await ownerRequest.fetch(rwFileUrl, {
      method: 'PUT',
      headers: {
        Authorization: ownerFullAuth,
        'Content-Type': 'text/markdown',
        ...(restoreEtag ? { 'If-Match': restoreEtag } : {}),
      },
      data: origText,
    });

    // Cleanup mounts & tokens
    await ownerRequest.delete(`${BASE_URL}/api/vfs/mounts/${rwMount.id}`);
    await ownerRequest.delete(`${BASE_URL}/api/vfs/mounts/${roMount.id}`);
    for (const tid of tokenIds) {
      await ownerRequest.delete(`${BASE_URL}/api/auth/tokens/${tid}`);
    }
    await guestCtx.delete(`${BASE_URL}/api/auth/tokens/${guestTok.id}`, {
      headers: { Cookie: `sempkm_session=${guestSession}` },
    });
    await guestCtx.dispose();
  });
});
