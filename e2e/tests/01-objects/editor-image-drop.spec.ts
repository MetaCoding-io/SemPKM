/**
 * Markdown Editor Image Drag-and-Drop & Clipboard Paste Upload E2E Tests (GH #119)
 *
 * Verifies against the live stack (nginx + FastAPI):
 * - Dropping a valid PNG image into CodeMirror 6 uploads to POST /browser/attachments/upload
 *   and inserts `![<alt>](/browser/attachments/<id>/<filename>)` in place
 * - Pasting an image via ClipboardEvent uploads and inserts the Markdown image link
 * - Dropping an SVG script vector is rejected with HTTP 400 and cleans up the placeholder
 * - Saving and switching to read mode renders `<img>` elements that load cleanly with
 *   `X-Content-Type-Options: nosniff` and `Cache-Control` headers
 * - Unauthenticated access to `/browser/attachments/...` is denied
 * - Zero strict-CSP violations occur throughout
 */
import { request as pwRequest } from '@playwright/test';
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';
import { openObjectTab } from '../../helpers/dockview';

// Minimal valid 1x1 red PNG
const VALID_PNG_BASE64 =
  'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';

test.describe('Markdown Editor Image Drag-and-Drop & Paste (#119)', () => {
  test('drop & paste upload raster images, reject SVG, and render embedded images in read mode', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const noteTitle = `Image Drop Note ${ts}`;
    const cleanupIris: string[] = [];

    const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: TYPES.Note,
          properties: {
            'http://purl.org/dc/terms/title': noteTitle,
            'urn:sempkm:model:basic-pkm:body': 'Initial prose before image drop.\n\n',
          },
        },
      },
    });
    expect(createResp.ok()).toBeTruthy();
    const created = await createResp.json();
    const noteIri = created.results[0].iri as string;
    cleanupIris.push(noteIri);

    await ownerPage.addInitScript(() => {
      const w = window as any;
      w.__cspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        w.__cspViolations.push({
          violatedDirective: e.violatedDirective,
          blockedURI: e.blockedURI,
          sample: e.sample || '',
        });
      });
    });

    try {
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);

      await openObjectTab(ownerPage, noteIri, noteTitle);
      const tab = ownerPage.locator(`.object-tab[data-object-iri="${noteIri}"]`);
      await expect(tab).toBeVisible({ timeout: 15000 });
      await waitForIdle(ownerPage);

      // Enter inline edit mode
      await tab.locator('.mode-toggle').click();
      const bodyEditor = tab.locator('[data-testid="object-body-editor"]');
      await expect(bodyEditor).toBeVisible({ timeout: 10000 });
      await expect(bodyEditor.locator('.cm-editor')).toBeVisible({ timeout: 10000 });

      await ownerPage.waitForFunction(
        (iri) => !!(window as any).SemPKM?.getEditor?.(iri),
        noteIri,
        { timeout: 10000 },
      );

      // Move cursor to end of document
      await ownerPage.evaluate((iri) => {
        const ed = (window as any).SemPKM.getEditor(iri);
        if (ed) {
          const end = ed.state.doc.length;
          ed.dispatch({ selection: { anchor: end } });
          ed.focus();
        }
      }, noteIri);

      // 1. Drag-and-drop a valid PNG image onto .cm-content
      const [dropUploadResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/attachments/upload') && r.request().method() === 'POST',
          { timeout: 15000 },
        ),
        ownerPage.evaluate(
          ({ iri, pngB64 }) => {
            const ed = (window as any).SemPKM.getEditor(iri);
            const target = ed.contentDOM as HTMLElement;
            const bin = atob(pngB64);
            const bytes = new Uint8Array(bin.length);
            for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
            const file = new File([bytes], 'diagram.png', { type: 'image/png' });
            const dt = new DataTransfer();
            dt.items.add(file);

            const rect = target.getBoundingClientRect();
            const dragOverEv = new DragEvent('dragover', {
              bubbles: true,
              cancelable: true,
              dataTransfer: dt,
              clientX: rect.left + 20,
              clientY: rect.top + 20,
            });
            target.dispatchEvent(dragOverEv);

            const dropEv = new DragEvent('drop', {
              bubbles: true,
              cancelable: true,
              dataTransfer: dt,
              clientX: rect.left + 20,
              clientY: rect.top + 20,
            });
            target.dispatchEvent(dropEv);
          },
          { iri: noteIri, pngB64: VALID_PNG_BASE64 },
        ),
      ]);

      expect(dropUploadResp.status()).toBe(201);
      const dropJson = await dropUploadResp.json();
      expect(dropJson.url).toMatch(/^\/browser\/attachments\/[0-9a-f]{32}\/diagram\.png$/);

      await ownerPage.waitForFunction(
        ({ iri, expectedUrl }) => {
          const ed = (window as any).SemPKM.getEditor(iri);
          return ed && ed.state.doc.toString().includes(`![diagram](${expectedUrl})`);
        },
        { iri: noteIri, expectedUrl: dropJson.url },
        { timeout: 10000 },
      );

      // Move cursor to end and add a newline before pasting second image
      await ownerPage.evaluate((iri) => {
        const ed = (window as any).SemPKM.getEditor(iri);
        const cur = ed.state.doc.toString();
        ed.dispatch({
          changes: { from: cur.length, to: cur.length, insert: '\n\n' },
          selection: { anchor: cur.length + 2 },
        });
      }, noteIri);

      // 2. Clipboard paste a valid PNG image onto .cm-content
      const [pasteUploadResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/attachments/upload') && r.request().method() === 'POST',
          { timeout: 15000 },
        ),
        ownerPage.evaluate(
          ({ iri, pngB64 }) => {
            const ed = (window as any).SemPKM.getEditor(iri);
            const target = ed.contentDOM as HTMLElement;
            const bin = atob(pngB64);
            const bytes = new Uint8Array(bin.length);
            for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
            const file = new File([bytes], 'pasted-shot.png', { type: 'image/png' });
            const dt = new DataTransfer();
            dt.items.add(file);

            const pasteEv = new ClipboardEvent('paste', {
              bubbles: true,
              cancelable: true,
              clipboardData: dt,
            });
            target.dispatchEvent(pasteEv);
          },
          { iri: noteIri, pngB64: VALID_PNG_BASE64 },
        ),
      ]);

      expect(pasteUploadResp.status()).toBe(201);
      const pasteJson = await pasteUploadResp.json();
      expect(pasteJson.url).toMatch(/^\/browser\/attachments\/[0-9a-f]{32}\/pasted-shot\.png$/);

      await ownerPage.waitForFunction(
        ({ iri, expectedUrl }) => {
          const ed = (window as any).SemPKM.getEditor(iri);
          return ed && ed.state.doc.toString().includes(`![pasted-shot](${expectedUrl})`);
        },
        { iri: noteIri, expectedUrl: pasteJson.url },
        { timeout: 10000 },
      );

      // 3. Drop an SVG script vector -> server rejects with 400 and placeholder is removed
      const [svgResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/attachments/upload') && r.request().method() === 'POST',
          { timeout: 15000 },
        ),
        ownerPage.evaluate((iri) => {
          const ed = (window as any).SemPKM.getEditor(iri);
          const target = ed.contentDOM as HTMLElement;
          const svg = '<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>';
          const file = new File([svg], 'evil.svg', { type: 'image/svg+xml' });
          const dt = new DataTransfer();
          dt.items.add(file);
          target.dispatchEvent(
            new DragEvent('drop', { bubbles: true, cancelable: true, dataTransfer: dt }),
          );
        }, noteIri),
      ]);
      expect(svgResp.status()).toBe(400);

      await ownerPage.waitForFunction(
        (iri) => {
          const ed = (window as any).SemPKM.getEditor(iri);
          const text = ed ? ed.state.doc.toString() : '';
          return !text.includes('![Uploading') && !text.includes('evil.svg');
        },
        noteIri,
        { timeout: 10000 },
      );

      // 4. Save body via Ctrl+S and exit edit mode -> verify read view renders both <img> tags cleanly
      await bodyEditor.locator('.cm-content').focus();
      const [saveResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/body') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        ownerPage.keyboard.press('Control+s'),
      ]);
      expect(saveResp.ok()).toBeTruthy();
      await expect(tab.locator('.editor-status')).toContainText('Saved', { timeout: 5000 });

      await bodyEditor.locator('.cm-content').focus();
      await ownerPage.keyboard.press('Escape');
      const readBody = tab.locator('[data-testid="object-markdown-body"]');
      await expect(readBody).toBeVisible({ timeout: 10000 });

      // Wait for both uploaded images to render and load in the DOM
      await ownerPage.waitForFunction(
        ({ iri, url1, url2 }) => {
          const tabEl = document.querySelector(`.object-tab[data-object-iri="${iri}"]`);
          if (!tabEl) return false;
          const imgs = Array.from(tabEl.querySelectorAll('.markdown-body img')) as HTMLImageElement[];
          const srcs = imgs.map((img) => img.getAttribute('src') || '');
          if (!srcs.includes(url1) || !srcs.includes(url2)) return false;
          return imgs.every((img) => img.complete && img.naturalWidth > 0);
        },
        { iri: noteIri, url1: dropJson.url, url2: pasteJson.url },
        { timeout: 15000 },
      );

      // 5. Verify serving headers directly & unauthenticated denial
      const attGet = await ownerRequest.get(`${BASE_URL}${dropJson.url}`);
      expect(attGet.status()).toBe(200);
      expect(attGet.headers()['x-content-type-options']).toBe('nosniff');
      expect(attGet.headers()['content-type']).toContain('image/png');
      expect(attGet.headers()['cache-control']).toContain('private');

      const anonCtx = await pwRequest.newContext({ baseURL: BASE_URL });
      try {
        const anonGet = await anonCtx.get(`${BASE_URL}${dropJson.url}`, { maxRedirects: 0 });
        expect([302, 401]).toContain(anonGet.status());
      } finally {
        await anonCtx.dispose();
      }

      const cspViolations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
      expect(cspViolations).toEqual([]);
    } finally {
      await ownerRequest.post(`${BASE_URL}/browser/objects/delete`, {
        data: { iris: cleanupIris },
      });
    }
  });

  test('concurrent unnamed pastes survive prefix edits, out-of-order completion, and 413 failure without collision', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const ts = Date.now();
    const noteTitle = `Concurrent Image Paste ${ts}`;
    const cleanupIris: string[] = [];

    const createResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: TYPES.Note,
          properties: {
            'http://purl.org/dc/terms/title': noteTitle,
            'urn:sempkm:model:basic-pkm:body': '\nSECOND:',
          },
        },
      },
    });
    expect(createResp.ok()).toBeTruthy();
    const created = await createResp.json();
    const noteIri = created.results[0].iri as string;
    cleanupIris.push(noteIri);

    let reqIndex = 0;
    let releaseReq1!: () => void;
    const req1Gate = new Promise<void>((r) => {
      releaseReq1 = r;
    });
    let releaseReq3!: () => void;
    const req3Gate = new Promise<void>((r) => {
      releaseReq3 = r;
    });

    await ownerPage.route('**/browser/attachments/upload', async (route) => {
      reqIndex += 1;
      const idx = reqIndex;
      if (idx === 1) {
        await req1Gate;
        await route.fulfill({
          status: 201,
          contentType: 'application/json',
          body: JSON.stringify({
            id: '11111111111111111111111111111111',
            filename: 'pasted-image.png',
            url: '/browser/attachments/11111111111111111111111111111111/pasted-image.png',
            content_type: 'image/png',
            size: 68,
          }),
        });
      } else if (idx === 2) {
        await route.fulfill({
          status: 413,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Image exceeds maximum allowed size of 10 MB.' }),
        });
      } else if (idx === 3) {
        await req3Gate;
        await route.fulfill({
          status: 201,
          contentType: 'application/json',
          body: JSON.stringify({
            id: '33333333333333333333333333333333',
            filename: 'pasted-image.png',
            url: '/browser/attachments/33333333333333333333333333333333/pasted-image.png',
            content_type: 'image/png',
            size: 68,
          }),
        });
      } else {
        await route.fulfill({
          status: 201,
          contentType: 'application/json',
          body: JSON.stringify({
            id: '44444444444444444444444444444444',
            filename: 'pasted-image.png',
            url: '/browser/attachments/44444444444444444444444444444444/pasted-image.png',
            content_type: 'image/png',
            size: 68,
          }),
        });
      }
    });

    try {
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);

      await openObjectTab(ownerPage, noteIri, noteTitle);
      const tab = ownerPage.locator(`.object-tab[data-object-iri="${noteIri}"]`);
      await expect(tab).toBeVisible({ timeout: 15000 });
      await waitForIdle(ownerPage);

      await tab.locator('.mode-toggle').click();
      await ownerPage.waitForFunction(
        (iri) => !!(window as any).SemPKM?.getEditor?.(iri),
        noteIri,
        { timeout: 10000 },
      );

      // Paste two unnamed PNGs (one at offset 0, one after SECOND:), then insert >=64 chars at offset 0
      await ownerPage.evaluate(
        ({ iri, pngB64 }) => {
          const ed = (window as any).SemPKM.getEditor(iri);
          const target = ed.contentDOM as HTMLElement;
          const bin = atob(pngB64);
          const bytes = new Uint8Array(bin.length);
          for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);

          const pasteUnnamed = () => {
            const file = new File([bytes], '', { type: 'image/png' });
            const dt = new DataTransfer();
            dt.items.add(file);
            target.dispatchEvent(
              new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: dt }),
            );
          };

          ed.dispatch({ selection: { anchor: 0 } });
          pasteUnnamed();

          const end = ed.state.doc.length;
          ed.dispatch({ selection: { anchor: end } });
          pasteUnnamed();

          ed.dispatch({
            changes: { from: 0, to: 0, insert: 'FIRST_SECTION_' + 'A'.repeat(64) + '\n' },
          });
        },
        { iri: noteIri, pngB64: VALID_PNG_BASE64 },
      );

      // Upload #2 (413) should remove ONLY placeholder #2, leaving placeholder #1 intact
      await ownerPage.waitForFunction(
        (iri) => {
          const ed = (window as any).SemPKM.getEditor(iri);
          const text = ed ? ed.state.doc.toString() : '';
          return (
            text.includes('![Uploading pasted-image.png (#') &&
            text.endsWith('\nSECOND:')
          );
        },
        noteIri,
        { timeout: 10000 },
      );

      releaseReq1();

      await ownerPage.waitForFunction(
        (iri) => {
          const ed = (window as any).SemPKM.getEditor(iri);
          const text = ed ? ed.state.doc.toString() : '';
          return (
            text ===
            'FIRST_SECTION_' +
              'A'.repeat(64) +
              '\n![pasted-image](/browser/attachments/11111111111111111111111111111111/pasted-image.png)\nSECOND:'
          );
        },
        noteIri,
        { timeout: 10000 },
      );

      // Now paste two more unnamed PNGs concurrently, insert >=64 chars above them, and resolve #4 BEFORE #3
      await ownerPage.evaluate(
        ({ iri, pngB64 }) => {
          const ed = (window as any).SemPKM.getEditor(iri);
          const target = ed.contentDOM as HTMLElement;
          const bin = atob(pngB64);
          const bytes = new Uint8Array(bin.length);
          for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);

          const pasteUnnamed = () => {
            const file = new File([bytes], '', { type: 'image/png' });
            const dt = new DataTransfer();
            dt.items.add(file);
            target.dispatchEvent(
              new ClipboardEvent('paste', { bubbles: true, cancelable: true, clipboardData: dt }),
            );
          };

          const end = ed.state.doc.length;
          ed.dispatch({
            changes: { from: end, to: end, insert: '\nTHIRD:' },
            selection: { anchor: end + 7 },
          });
          pasteUnnamed();

          const end2 = ed.state.doc.length;
          ed.dispatch({
            changes: { from: end2, to: end2, insert: '\nFOURTH:' },
            selection: { anchor: end2 + 8 },
          });
          pasteUnnamed();

          ed.dispatch({
            changes: { from: 0, to: 0, insert: 'TOP_' + 'B'.repeat(70) + '\n' },
          });
        },
        { iri: noteIri, pngB64: VALID_PNG_BASE64 },
      );

      // Wait for #4 to settle at FOURTH: while #3 is still uploading at THIRD:
      await ownerPage.waitForFunction(
        (iri) => {
          const ed = (window as any).SemPKM.getEditor(iri);
          const text = ed ? ed.state.doc.toString() : '';
          return (
            text.includes('THIRD:![Uploading pasted-image.png (#') &&
            text.includes(
              'FOURTH:![pasted-image](/browser/attachments/44444444444444444444444444444444/pasted-image.png)',
            )
          );
        },
        noteIri,
        { timeout: 10000 },
      );

      releaseReq3();

      await ownerPage.waitForFunction(
        (iri) => {
          const ed = (window as any).SemPKM.getEditor(iri);
          const text = ed ? ed.state.doc.toString() : '';
          return (
            text.includes(
              'THIRD:![pasted-image](/browser/attachments/33333333333333333333333333333333/pasted-image.png)',
            ) &&
            text.includes(
              'FOURTH:![pasted-image](/browser/attachments/44444444444444444444444444444444/pasted-image.png)',
            )
          );
        },
        noteIri,
        { timeout: 10000 },
      );
    } finally {
      releaseReq1();
      releaseReq3();
      await ownerPage.unroute('**/browser/attachments/upload');
      await ownerRequest.post(`${BASE_URL}/browser/objects/delete`, {
        data: { iris: cleanupIris },
      });
    }
  });
});
