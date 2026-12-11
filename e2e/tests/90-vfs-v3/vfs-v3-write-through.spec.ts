/**
 * E2E tests for VFS v3 Write-Through, Multi-Subtree Mounts, Content-Addressed Blobs,
 * Wiki-Link/Rename Sync, Custom PROPFIND/LOCK, Mount Config Preview & VFS Inspector.
 */
import { test, expect, BASE_URL, OWNER_EMAIL } from '../../fixtures/auth';

function basicAuthHeader(email: string, token: string): string {
  return `Basic ${Buffer.from(`${email}:${token}`).toString('base64')}`;
}

test.describe('VFS v3 Write-Through & Inspector', () => {
  test('multi-subtree WebDAV write-through, blobs, wikilink rename sync, PROPFIND/LOCK & strict-CSP UI', async ({
    ownerRequest,
    ownerPage,
  }) => {
    const suffix = Date.now().toString(36);
    const mountPath = `v3e2e-${suffix}`;

    // 1. Mint API token for WebDAV Basic Auth
    const tokResp = await ownerRequest.post(`${BASE_URL}/api/auth/tokens`, {
      data: { name: `vfs-v3-e2e-${suffix}` },
    });
    expect(tokResp.status()).toBe(201);
    const { token, id: tokenId } = await tokResp.json();
    const authHeader = basicAuthHeader(OWNER_EMAIL, token);

    const davFetch = async (
      method: string,
      relPath: string,
      body?: string | Buffer,
      extraHeaders: Record<string, string> = {},
    ) => {
      return ownerRequest.fetch(`${BASE_URL}/dav/${mountPath}${relPath}`, {
        method,
        headers: {
          Authorization: authHeader,
          ...extraHeaders,
        },
        data: body,
      });
    };

    // 2. Create multi-subtree mount via REST API
    const createMountResp = await ownerRequest.post(`${BASE_URL}/api/vfs/mounts`, {
      data: {
        name: `V3 E2E Vault ${suffix}`,
        path: mountPath,
        strategy: 'multi-subtree',
        visibility: 'shared',
        write_through: true,
        subtrees: [
          {
            name: 'Tasks',
            path_pattern: '/Tasks/',
            filter: 'type=Task',
            default_type: 'Task',
            accepts: ['markdown'],
            frontmatter_mode: 'passthrough',
          },
          {
            name: 'Daily',
            path_pattern: '/Daily/{YYYY}/{MM}/',
            filter: 'type=DailyNote',
            default_type: 'DailyNote',
            accepts: ['markdown'],
            frontmatter_mode: 'strict',
          },
          {
            name: 'Notes',
            path_pattern: '/Notes/{tag}/',
            filter: 'type=Note',
            default_type: 'Note',
            accepts: ['markdown', 'blob'],
            frontmatter_mode: 'promote',
          },
          {
            name: 'Attachments',
            path_pattern: '/Attachments/{ext}/',
            filter: 'type=File',
            default_type: 'File',
            accepts: ['blob'],
            frontmatter_mode: 'passthrough',
          },
          {
            name: 'Recent',
            path_pattern: '/Views/Recent/',
            filter: 'modified within 7d',
            accepts: ['markdown'],
          },
        ],
      },
    });
    expect(createMountResp.status()).toBe(201);
    const createdMount = await createMountResp.json();
    const mountId: string = createdMount.id;
    expect(createdMount.subtrees).toHaveLength(5);

    const createdObjectIris: string[] = [];

    try {
      // 3. Satisfiability API preview
      const satPreview = await ownerRequest.post(`${BASE_URL}/api/vfs/mounts/preview-subtree`, {
        data: {
          subtree: {
            name: 'Tasks',
            path_pattern: '/Tasks/',
            filter: 'type=Task',
            default_type: 'Task',
            accepts: ['markdown'],
          },
        },
      });
      expect(satPreview.status()).toBe(200);
      const satJson = await satPreview.json();
      expect(satJson.satisfiable).toBe(true);

      const unsatPreview = await ownerRequest.post(`${BASE_URL}/api/vfs/mounts/preview-subtree`, {
        data: {
          subtree: {
            name: 'Recent',
            path_pattern: '/Views/Recent/',
            filter: 'modified within 7d',
            accepts: ['markdown'],
          },
        },
      });
      expect(unsatPreview.status()).toBe(200);
      const unsatJson = await unsatPreview.json();
      expect(unsatJson.satisfiable).toBe(false);

      // 4. WebDAV PUT create in satisfiable Tasks subtree + blocked in Recent
      const putTask = await davFetch(
        'PUT',
        '/Tasks/alpha-task.md',
        '---\ntitle: Alpha Task\ncustom_note: preserved\n---\nTask details here\n',
        { 'Content-Type': 'text/markdown' },
      );
      expect([200, 201, 204]).toContain(putTask.status());

      const getTask = await davFetch('GET', '/Tasks/alpha-task.md');
      expect(getTask.status()).toBe(200);
      const taskMd = await getTask.text();
      expect(taskMd).toContain('Alpha Task');
      expect(taskMd).toContain('custom_note: preserved');

      const putUnsat = await davFetch(
        'PUT',
        '/Views/Recent/blocked.md',
        '# Should Fail\n',
        { 'Content-Type': 'text/markdown' },
      );
      expect(putUnsat.status()).toBe(403);

      // 5. MKCOL allowed in date subtree, 403 otherwise; strict frontmatter drift -> 422
      const mkYear = await davFetch('MKCOL', '/Daily/2026');
      expect(mkYear.status()).toBe(201);
      const mkMonth = await davFetch('MKCOL', '/Daily/2026/05');
      expect(mkMonth.status()).toBe(201);

      const mkNonDate = await davFetch('MKCOL', '/Tasks/Subdir');
      expect(mkNonDate.status()).toBe(403);

      const putStrictFail = await davFetch(
        'PUT',
        '/Daily/2026/05/bad-daily.md',
        '---\ntitle: Bad Daily\nunknown_drift_key: fail\n---\nBody\n',
        { 'Content-Type': 'text/markdown' },
      );
      expect(putStrictFail.status()).toBe(422);

      // 6. Blob PUT 415 guard on markdown-only subtree + binary upload/GET on Attachments
      const pdfBytes = Buffer.from(`%PDF-1.4\nSemPKM E2E PDF ${suffix}\n`, 'utf-8');
      const blob415 = await davFetch('PUT', '/Tasks/paper.pdf', pdfBytes, {
        'Content-Type': 'application/pdf',
      });
      expect(blob415.status()).toBe(415);

      const blobPut = await davFetch('PUT', `/Attachments/pdf/e2e-${suffix}.pdf`, pdfBytes, {
        'Content-Type': 'application/pdf',
      });
      expect([200, 201, 204]).toContain(blobPut.status());

      const blobGet = await davFetch('GET', `/Attachments/pdf/e2e-${suffix}.pdf`);
      expect(blobGet.status()).toBe(200);
      const gotBytes = await blobGet.body();
      expect(gotBytes.equals(pdfBytes)).toBe(true);

      // 7. PROPFIND custom sempkm:* properties on blob & task
      const propfindXml = `<?xml version="1.0" encoding="utf-8"?>
<D:propfind xmlns:D="DAV:" xmlns:S="urn:sempkm:">
  <D:prop>
    <S:objectIri/>
    <S:type/>
    <S:appearsAt/>
    <S:backlinkCount/>
    <S:isBlob/>
    <S:promotedTypes/>
  </D:prop>
</D:propfind>`;

      const propAttach = await davFetch('PROPFIND', `/Attachments/pdf/e2e-${suffix}.pdf`, propfindXml, {
        Depth: '0',
        'Content-Type': 'application/xml',
      });
      expect(propAttach.status()).toBe(207);
      const propAttachText = await propAttach.text();
      expect(propAttachText).toContain('objectIri');
      expect(propAttachText).toContain('isBlob');
      const iriMatch = propAttachText.match(/objectIri[^>]*>([^<]+)</);
      expect(iriMatch).not.toBeNull();
      const blobIri = iriMatch![1].trim();
      createdObjectIris.push(blobIri);

      // 8. Blob promote, demote & download endpoints
      const promoteResp = await ownerRequest.post(
        `${BASE_URL}/api/vfs/blobs/${encodeURIComponent(blobIri)}/promote`,
        { data: { type_iri: 'Note' } },
      );
      expect(promoteResp.status()).toBe(200);
      const promoteData = await promoteResp.json();
      expect(promoteData.types.some((t: string) => t.endsWith(':File'))).toBe(true);
      expect(promoteData.promoted_types.some((t: string) => t.endsWith(':Note'))).toBe(true);

      const dlResp = await ownerRequest.get(
        `${BASE_URL}/api/vfs/blobs/${encodeURIComponent(blobIri)}/download`,
      );
      expect(dlResp.status()).toBe(200);
      expect((await dlResp.body()).equals(pdfBytes)).toBe(true);

      const demoteResp = await ownerRequest.post(
        `${BASE_URL}/api/vfs/blobs/${encodeURIComponent(blobIri)}/demote`,
        { data: { type_iri: 'Note' } },
      );
      expect(demoteResp.status()).toBe(200);
      const demoteData = await demoteResp.json();
      expect(demoteData.types.some((t: string) => t.endsWith(':File'))).toBe(true);
      expect(demoteData.promoted_types.some((t: string) => t.endsWith(':Note'))).toBe(false);

      // 9. LOCK / UNLOCK + MOVE (within-subtree, cross-subtree 403) + COPY 403
      const lockXml = `<?xml version="1.0" encoding="utf-8"?>
<D:lockinfo xmlns:D="DAV:">
  <D:lockscope><D:exclusive/></D:lockscope>
  <D:locktype><D:write/></D:locktype>
  <D:owner><D:href>mailto:${OWNER_EMAIL}</D:href></D:owner>
</D:lockinfo>`;
      const lockResp = await davFetch('LOCK', '/Tasks/alpha-task.md', lockXml, {
        'Content-Type': 'application/xml',
      });
      expect(lockResp.status()).toBe(200);
      const lockToken = lockResp.headers()['lock-token'] || '';
      expect(lockToken).toContain('opaquelocktoken:');

      const unlockResp = await davFetch('UNLOCK', '/Tasks/alpha-task.md', undefined, {
        'Lock-Token': lockToken,
      });
      expect(unlockResp.status()).toBe(204);

      const copyResp = await davFetch('COPY', '/Tasks/alpha-task.md', undefined, {
        Destination: `${BASE_URL}/dav/${mountPath}/Tasks/alpha-copy.md`,
      });
      expect(copyResp.status()).toBe(403);

      const crossMoveResp = await davFetch('MOVE', '/Tasks/alpha-task.md', undefined, {
        Destination: `${BASE_URL}/dav/${mountPath}/Notes/work/alpha-task.md`,
      });
      expect(crossMoveResp.status()).toBe(403);

      const renameResp = await davFetch('MOVE', '/Tasks/alpha-task.md', undefined, {
        Destination: `${BASE_URL}/dav/${mountPath}/Tasks/beta-task.md`,
      });
      expect([201, 204]).toContain(renameResp.status());

      const getBeta = await davFetch('GET', '/Tasks/beta-task.md');
      expect(getBeta.status()).toBe(200);

      // 10. Wiki-link sync + rename propagation
      const targetTitle = `Target Alpha ${suffix}`;
      const renamedTitle = `Target Beta ${suffix}`;
      const putTarget = await davFetch(
        'PUT',
        `/Notes/e2e/target-alpha-${suffix}.md`,
        `---\ntitle: ${targetTitle}\n---\nTarget body\n`,
        { 'Content-Type': 'text/markdown' },
      );
      expect([200, 201, 204]).toContain(putTarget.status());

      const putLinker = await davFetch(
        'PUT',
        `/Notes/e2e/linker-${suffix}.md`,
        `---\ntitle: Linker ${suffix}\n---\nSee [[${targetTitle}]] and ![[e2e-${suffix}.pdf]].\n`,
        { 'Content-Type': 'text/markdown' },
      );
      expect([200, 201, 204]).toContain(putLinker.status());

      const moveTarget = await davFetch(
        'MOVE',
        `/Notes/e2e/target-alpha-${suffix}.md`,
        undefined,
        {
          Destination: `${BASE_URL}/dav/${mountPath}/Notes/e2e/target-beta-${suffix}.md`,
        },
      );
      expect([201, 204]).toContain(moveTarget.status());

      const getLinkerAfter = await davFetch('GET', `/Notes/e2e/linker-${suffix}.md`);
      expect(getLinkerAfter.status()).toBe(200);
      const linkerBodyAfter = await getLinkerAfter.text();
      expect(linkerBodyAfter.toLowerCase()).toContain(`[[${renamedTitle.toLowerCase()}]]`);

      // Collect task/note IRIs for cleanup & inspector check
      for (const rel of [
        '/Tasks/beta-task.md',
        `/Notes/e2e/target-beta-${suffix}.md`,
        `/Notes/e2e/linker-${suffix}.md`,
      ]) {
        const pf = await davFetch('PROPFIND', rel, propfindXml, {
          Depth: '0',
          'Content-Type': 'application/xml',
        });
        if (pf.status() === 207) {
          const txt = await pf.text();
          const m = txt.match(/objectIri[^>]*>([^<]+)</);
          if (m) createdObjectIris.push(m[1].trim());
        }
      }

      // 11. VFS Inspector API
      const inspResp = await ownerRequest.get(
        `${BASE_URL}/api/vfs/inspector?iri=${encodeURIComponent(blobIri)}`,
      );
      expect(inspResp.status()).toBe(200);
      const inspJson = await inspResp.json();
      expect(inspJson.iri).toBe(blobIri);
      expect(inspJson.is_blob).toBe(true);
      expect(inspJson.appears_at.some((a: { vfs_path: string }) => a.vfs_path.includes(mountPath))).toBe(true);

      // 12. WebDAV DELETE removes object globally
      const delTask = await davFetch('DELETE', '/Tasks/beta-task.md');
      expect([200, 204]).toContain(delTask.status());
      const getDeleted = await davFetch('GET', '/Tasks/beta-task.md');
      expect(getDeleted.status()).toBe(404);

      // 13. Browser UI & Strict-CSP check on /browser/vfs/mount-config & /browser/vfs/inspector
      const cspViolations: string[] = [];
      await ownerPage.addInitScript(() => {
        (window as unknown as { __cspViolations: string[] }).__cspViolations = [];
        document.addEventListener('securitypolicyviolation', (ev) => {
          (window as unknown as { __cspViolations: string[] }).__cspViolations.push(
            `${ev.violatedDirective}:${ev.blockedURI}`,
          );
        });
      });

      await ownerPage.goto(`${BASE_URL}/browser/vfs/mount-config`, { waitUntil: 'networkidle' });
      await expect(ownerPage.locator('[data-testid="vfs-mount-config"]')).toBeVisible();
      await ownerPage.locator('[data-testid="subtree-filter-input"]').fill('type=Task');
      await ownerPage.locator('[data-testid="subtree-preview-submit"]').click();
      await expect(ownerPage.locator('[data-testid="subtree-satisfiability-badge"]')).toContainText(
        /Creation enabled/i,
      );

      await ownerPage.goto(
        `${BASE_URL}/browser/vfs/inspector?iri=${encodeURIComponent(blobIri)}`,
        { waitUntil: 'networkidle' },
      );
      await expect(ownerPage.locator('[data-testid="vfs-inspector-page"]')).toBeVisible();
      await expect(ownerPage.locator('[data-testid="vfs-inspector-appears-at"]')).toContainText(
        mountPath,
      );
      await expect(ownerPage.locator('[data-testid="vfs-blob-download-link"]')).toBeVisible();

      // Promote blob to Note via UI htmx form, then demote via UI button
      await ownerPage.locator('[data-testid="vfs-promote-select"]').selectOption(
        'urn:sempkm:model:basic-pkm:Note',
      );
      await ownerPage.locator('[data-testid="vfs-promote-submit"]').click();
      await expect(ownerPage.locator('[data-testid="vfs-inspector-types"]')).toContainText(
        'urn:sempkm:model:basic-pkm:Note',
      );
      await ownerPage.locator('[data-testid="vfs-demote-btn"]').first().click();
      await expect(ownerPage.locator('[data-testid="vfs-inspector-types"]')).not.toContainText(
        'urn:sempkm:model:basic-pkm:Note',
      );

      const pageViolations = await ownerPage.evaluate(
        () => (window as unknown as { __cspViolations: string[] }).__cspViolations || [],
      );
      expect(cspViolations.concat(pageViolations)).toEqual([]);
    } finally {
      // Best-effort cleanup of mount, test objects & token
      for (const rel of [
        `/Notes/e2e/target-beta-${suffix}.md`,
        `/Notes/e2e/linker-${suffix}.md`,
        `/Attachments/pdf/e2e-${suffix}.pdf`,
      ]) {
        await davFetch('DELETE', rel).catch(() => {});
      }
      await ownerRequest.delete(`${BASE_URL}/api/vfs/mounts/${mountId}`).catch(() => {});
      await ownerRequest.delete(`${BASE_URL}/api/auth/tokens/${tokenId}`).catch(() => {});
    }
  });
});
