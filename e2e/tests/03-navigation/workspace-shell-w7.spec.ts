/**
 * Wave 7 workspace-shell E2E Tests (GH #99, GH #26, GH #100)
 *
 * Verifies against the live stack:
 * 1. GH #99: HTML SHACL create_object & save_object forms persist properly typed
 *    RDF literals (xsd:boolean, xsd:integer, xsd:anyURI, xsd:string URL-text)
 *    and sh:class URIRefs in RDF4J.
 * 2. GH #26: Admin Portal & /admin/federation disambiguate "SPARQL Remote Endpoints"
 *    while Workspace Explorer & Right Pane show "SHARED GRAPHS", "COLLABORATION",
 *    and "INBOX" (LDN) with backward-compatible routes.
 * 3. GH #100: Non-dockview loadViewContent in workspace.js routes all renderer
 *    types (calendar, timeline, kanban, etc.) to /browser/views/<type>/<id>
 *    rather than falling back to /table/.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED } from '../../fixtures/seed-data';
import { SEL } from '../../helpers/selectors';
import { waitForIdle, waitForWorkspace } from '../../helpers/wait-for';

const XSD = 'http://www.w3.org/2001/XMLSchema#';
const BPKM = 'urn:sempkm:model:basic-pkm:';
const EVENT_TYPE = `${BPKM}Event`;

async function queryObjectTriples(
  ownerRequest: any,
  objectIri: string,
): Promise<Record<string, { type: string; value: string; datatype?: string }>> {
  const resp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
    data: {
      query: `
        SELECT ?p ?o WHERE {
          GRAPH <urn:sempkm:current> {
            <${objectIri}> ?p ?o .
          }
        }
      `,
    },
  });
  expect(resp.ok()).toBeTruthy();
  const data = await resp.json();
  const byPred: Record<string, { type: string; value: string; datatype?: string }> = {};
  for (const b of data.results?.bindings || []) {
    byPred[b.p.value] = b.o;
  }
  return byPred;
}

test.describe('Wave 7 Workspace Shell & SHACL Form Wiring', () => {
  test('HTML SHACL create & save forms persist typed RDF literals and sh:class IRIs (GH #99)', async ({
    ownerPage,
    ownerRequest,
  }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    // Open SHACL create form for bpkm:Event
    await ownerPage.evaluate((typeIri) => {
      const dv = (window as any).SemPKM._dockview;
      if (dv) {
        dv.addPanel({
          id: 'new-event-' + Date.now(),
          component: 'special-panel',
          params: {
            specialType: 'objects/new?type=' + encodeURIComponent(typeIri),
            isView: false,
            isSpecial: true,
          },
          title: 'New Event',
        });
      }
    }, EVENT_TYPE);

    await ownerPage.waitForSelector(SEL.editor.form, { timeout: 20000 });

    const uniqueTitle = `https://example.org/w7-event-${Date.now()}`;
    const form = ownerPage.locator('form.object-form').first();

    // Fill SHACL-typed fields in the HTML form
    await form.locator('input[name="http://purl.org/dc/terms/title"]').fill(uniqueTitle);
    await form.locator('input[name="https://schema.org/startDate"]').fill('2026-12-15T10:00');
    await form.locator(`select[name="${BPKM}allDay"]`).selectOption('true');
    await form.locator(`input[name="${BPKM}reminderMinutes"]`).fill('15');
    await form
      .locator(`input[name="${BPKM}conferenceUrl"]`)
      .fill('https://meet.example.org/w7-room');

    // Populate sh:class bpkm:Person hidden input for organizer
    await form
      .locator(`input[type="hidden"][name="${BPKM}organizer"]`)
      .evaluate((el: HTMLInputElement, val: string) => {
        el.value = val;
      }, SEED.people.alice.iri);

    // Submit create form
    const [createResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/browser/objects') && r.request().method() === 'POST',
      ),
      form.locator('button[type="submit"]').click(),
    ]);
    expect(createResp.status()).toBe(200);
    await waitForIdle(ownerPage);

    // Read created object IRI from the rendered edit form hidden input
    const createdIri = await ownerPage
      .locator('.object-tab input[name="object_iri"], form.object-form input[name="object_iri"]')
      .first()
      .inputValue();
    expect(createdIri).toBeTruthy();

    // Verify RDF4J stored SHACL-typed literals and URIRefs
    const createdTriples = await queryObjectTriples(ownerRequest, createdIri);
    expect(createdTriples['http://purl.org/dc/terms/title'].type).toBe('literal');
    expect(createdTriples['http://purl.org/dc/terms/title'].value).toBe(uniqueTitle);

    expect(createdTriples[`${BPKM}allDay`].datatype).toBe(`${XSD}boolean`);
    expect(createdTriples[`${BPKM}allDay`].value).toBe('true');

    expect(createdTriples[`${BPKM}reminderMinutes`].datatype).toBe(`${XSD}integer`);
    expect(createdTriples[`${BPKM}reminderMinutes`].value).toBe('15');

    expect(createdTriples[`${BPKM}conferenceUrl`].type).not.toBe('uri');
    expect(createdTriples[`${BPKM}conferenceUrl`].datatype).toBe(`${XSD}anyURI`);
    expect(createdTriples[`${BPKM}conferenceUrl`].value).toBe('https://meet.example.org/w7-room');

    expect(createdTriples[`${BPKM}organizer`].type).toBe('uri');
    expect(createdTriples[`${BPKM}organizer`].value).toBe(SEED.people.alice.iri);

    // Update fields via the edit form and save (exercises save_object SHACL wiring)
    const editForm = ownerPage.locator('form.object-form').first();
    await editForm.locator(`select[name="${BPKM}allDay"]`).selectOption('false');
    await editForm.locator(`input[name="${BPKM}reminderMinutes"]`).fill('30');
    await editForm
      .locator(`input[name="${BPKM}conferenceUrl"]`)
      .fill('https://meet.example.org/w7-edited');

    const [saveResp] = await Promise.all([
      ownerPage.waitForResponse(
        (r) => r.url().includes('/save') && r.request().method() === 'POST',
      ),
      ownerPage.evaluate(() => {
        const f = document.querySelector('form.object-form') as HTMLFormElement | null;
        if (f && (window as any).htmx) {
          (window as any).htmx.trigger(f, 'submit');
        }
      }),
    ]);
    expect(saveResp.status()).toBe(200);
    await waitForIdle(ownerPage);

    const savedTriples = await queryObjectTriples(ownerRequest, createdIri);
    expect(savedTriples[`${BPKM}allDay`].datatype).toBe(`${XSD}boolean`);
    expect(savedTriples[`${BPKM}allDay`].value).toBe('false');
    expect(savedTriples[`${BPKM}reminderMinutes`].datatype).toBe(`${XSD}integer`);
    expect(savedTriples[`${BPKM}reminderMinutes`].value).toBe('30');
    expect(savedTriples[`${BPKM}conferenceUrl`].type).not.toBe('uri');
    expect(savedTriples[`${BPKM}conferenceUrl`].datatype).toBe(`${XSD}anyURI`);
    expect(savedTriples[`${BPKM}conferenceUrl`].value).toBe('https://meet.example.org/w7-edited');
  });

  test('Federation label disambiguation & workspace shell loadViewContent routing (GH #26, GH #100)', async ({
    ownerPage,
  }) => {
    // 1. Admin Portal & /admin/federation show "SPARQL Remote Endpoints"
    await ownerPage.goto(`${BASE_URL}/admin/`);
    await expect(ownerPage.locator('h2', { hasText: 'SPARQL Remote Endpoints' })).toBeVisible({
      timeout: 10000,
    });
    expect(await ownerPage.locator('h2', { hasText: /^Federation$/ }).count()).toBe(0);

    await ownerPage.locator('a[href="/admin/federation"]').click();
    await expect(ownerPage.locator('h1', { hasText: 'SPARQL Remote Endpoints' })).toBeVisible({
      timeout: 10000,
    });
    expect(ownerPage.url()).toContain('/admin/federation');

    // 2. Workspace Explorer & Right Pane show SHARED GRAPHS, COLLABORATION, INBOX
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await expect(ownerPage.locator('#section-shared .explorer-section-title')).toHaveText(
      'SHARED GRAPHS',
    );
    const collabTitle = await ownerPage
      .locator('details[data-panel-name="collaboration"] > summary')
      .getAttribute('title');
    expect(collabTitle || '').toContain('Shared Graphs');

    const inboxTitle = await ownerPage
      .locator('details[data-panel-name="inbox"] > summary')
      .getAttribute('title');
    expect(inboxTitle || '').toContain('LDN');

    // 3. Non-dockview loadViewContent routes non-table renderers to /browser/views/<type>/<id>
    const requestedUrls = await ownerPage.evaluate(() => {
      const w = window as any;
      const savedDv = w.SemPKM._dockview;
      const savedGetArea = w.SemPKM.getActiveEditorArea;
      const savedAjax = w.htmx.ajax;
      const captured: string[] = [];

      const dummyArea = document.createElement('div');
      w.SemPKM._dockview = null;
      w.SemPKM.getActiveEditorArea = () => dummyArea;
      w.htmx.ajax = (_method: string, url: string) => {
        captured.push(url);
        return Promise.resolve();
      };

      try {
        w.SemPKM.openViewTab('urn:test:cal', 'Cal', 'calendar');
        w.SemPKM.openViewTab('urn:test:tl', 'Timeline', 'timeline');
        w.SemPKM.openViewTab('urn:test:kb', 'Kanban', 'kanban');
        w.SemPKM.openViewTab('urn:test:def', 'Default', '');
      } finally {
        w.SemPKM._dockview = savedDv;
        w.SemPKM.getActiveEditorArea = savedGetArea;
        w.htmx.ajax = savedAjax;
      }
      return captured;
    });

    expect(requestedUrls).toEqual([
      '/browser/views/calendar/urn%3Atest%3Acal',
      '/browser/views/timeline/urn%3Atest%3Atl',
      '/browser/views/kanban/urn%3Atest%3Akb',
      '/browser/views/table/urn%3Atest%3Adef',
    ]);
  });
});
