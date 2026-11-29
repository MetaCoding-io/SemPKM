/**
 * Daily Notes (`Alt+D`) E2E Tests
 *
 * Covers:
 * - `Alt+D`, Workspace Home "Today's Note" card, Explorer quick-access button,
 *   and Command Palette ("Open Today's Daily Note") opening/creating today's Daily Note
 * - Idempotent per-date lookup (repeating `Alt+D` / quick access opens same IRI, no duplicates)
 * - Previous / Next day navigation buttons on Daily Note object tabs
 * - Clean RDF metadata (`bpkm:Note`, `bpkm:noteType = "journal"`, typed `dcterms:date` `^^xsd:date`)
 *   and zero SHACL lint violations
 * - Zero strict-CSP violations throughout the flow
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { TYPES } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

function localIsoDate(d: Date = new Date()): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function shiftIsoDate(dateStr: string, deltaDays: number): string {
  const [y, m, d] = dateStr.split('-').map((n) => parseInt(n, 10));
  const dt = new Date(Date.UTC(y, m - 1, d + deltaDays));
  const yy = dt.getUTCFullYear();
  const mm = String(dt.getUTCMonth() + 1).padStart(2, '0');
  const dd = String(dt.getUTCDate()).padStart(2, '0');
  return `${yy}-${mm}-${dd}`;
}

test.describe('Daily Notes (Alt+D)', () => {
  test('Alt+D, command palette, quick access, idempotent lookup, prev/next nav, and clean RDF', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const cleanupEventIris: string[] = [];
    const today = localIsoDate();
    const yesterday = shiftIsoDate(today, -1);
    const tomorrow = shiftIsoDate(today, 1);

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

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await expect(ownerPage.locator('[data-testid="workspace-home-content"]')).toBeVisible({
      timeout: 15000,
    });

    try {
      // 1. Trigger Alt+D from Workspace Home to open/create today's Daily Note
      await ownerPage.locator('.workspace-home-title').click();
      const [todayResp1] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/daily-notes/today') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        ownerPage.keyboard.press('Alt+d'),
      ]);
      expect(todayResp1.ok()).toBeTruthy();
      const todayJson1 = await todayResp1.json();
      expect(todayJson1.date).toBe(today);
      expect(todayJson1.noteType).toBe('journal');
      expect(todayJson1.iri).toBeTruthy();
      if (todayJson1.eventIri) cleanupEventIris.push(todayJson1.eventIri);
      const todayIri = todayJson1.iri as string;

      // Active object tab displays Daily Note title and prev/next navigation bar
      const activeNav = ownerPage.locator('.object-tab [data-testid="daily-note-nav"]').first();
      await expect(activeNav).toBeVisible({ timeout: 10000 });
      await expect(activeNav.locator('[data-testid="daily-note-date"]')).toHaveText(today);
      await expect(ownerPage.locator('.object-toolbar-title').first()).toContainText(today);

      // 2. Press Alt+D again — must be idempotent (created: false, identical IRI)
      await ownerPage.locator('.object-toolbar-title').first().click();
      const [todayResp2] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/daily-notes/today') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        ownerPage.keyboard.press('Alt+d'),
      ]);
      expect(todayResp2.ok()).toBeTruthy();
      const todayJson2 = await todayResp2.json();
      expect(todayJson2.created).toBe(false);
      expect(todayJson2.iri).toBe(todayIri);

      // 3. Test Explorer quick-access button -> idempotent same IRI
      const explorerDailyBtn = ownerPage.locator('[data-testid="explorer-daily-note-btn"]');
      await expect(explorerDailyBtn).toBeVisible();
      const [todayResp3] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/daily-notes/today') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        explorerDailyBtn.click(),
      ]);
      expect(todayResp3.ok()).toBeTruthy();
      const todayJson3 = await todayResp3.json();
      expect(todayJson3.created).toBe(false);
      expect(todayJson3.iri).toBe(todayIri);

      // 4. Close tab and verify Workspace Home "Today's Note" card opens same IRI
      await ownerPage.keyboard.press('Alt+w');
      await expect(ownerPage.locator('[data-testid="wh-action-daily-note"]')).toBeVisible({
        timeout: 10000,
      });
      const [todayResp4] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/daily-notes/today') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        ownerPage.locator('[data-testid="wh-action-daily-note"]').click(),
      ]);
      expect(todayResp4.ok()).toBeTruthy();
      expect((await todayResp4.json()).iri).toBe(todayIri);
      await expect(ownerPage.locator(`.object-tab[data-object-iri="${todayIri}"]`)).toBeVisible({
        timeout: 10000,
      });

      // 5. Command Palette ("Open Today's Daily Note") entry exists and works
      await ownerPage.keyboard.press('Alt+k');
      const cmdInput = ownerPage.locator('.sempkm-cmdp-input');
      await expect(cmdInput).toBeVisible({ timeout: 5000 });
      await cmdInput.fill("Open Today's Daily Note");
      const paletteOption = ownerPage.locator('.sempkm-cmdp-item[data-id="daily-note-today"]');
      await expect(paletteOption).toBeVisible({ timeout: 5000 });
      const [todayResp5] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/daily-notes/today') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        cmdInput.press('Enter'),
      ]);
      expect(todayResp5.ok()).toBeTruthy();
      expect((await todayResp5.json()).iri).toBe(todayIri);

      // 6. Prev / Next day navigation on Daily Note object tab
      const todayTab = ownerPage.locator(`.object-tab[data-object-iri="${todayIri}"]`);
      const [prevResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/daily-notes/navigate') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        todayTab.locator('[data-testid="daily-note-prev"]').click(),
      ]);
      expect(prevResp.ok()).toBeTruthy();
      const prevJson = await prevResp.json();
      expect(prevJson.date).toBe(yesterday);
      expect(prevJson.direction).toBe('prev');
      if (prevJson.eventIri) cleanupEventIris.push(prevJson.eventIri);
      const prevIri = prevJson.iri as string;

      const prevTab = ownerPage.locator(`.object-tab[data-object-iri="${prevIri}"]`);
      await expect(prevTab).toBeVisible({ timeout: 10000 });
      await expect(prevTab.locator('[data-testid="daily-note-date"]')).toHaveText(yesterday);

      // Navigate Next from yesterday -> returns to today's Daily Note idempotently
      const [backToTodayResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/daily-notes/navigate') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        prevTab.locator('[data-testid="daily-note-next"]').click(),
      ]);
      expect(backToTodayResp.ok()).toBeTruthy();
      const backJson = await backToTodayResp.json();
      expect(backJson.date).toBe(today);
      expect(backJson.iri).toBe(todayIri);
      expect(backJson.created).toBe(false);

      // Navigate Next from today -> opens tomorrow's Daily Note
      const [nextResp] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/browser/daily-notes/navigate') && r.request().method() === 'POST',
          { timeout: 10000 },
        ),
        todayTab.locator('[data-testid="daily-note-next"]').click(),
      ]);
      expect(nextResp.ok()).toBeTruthy();
      const nextJson = await nextResp.json();
      expect(nextJson.date).toBe(tomorrow);
      if (nextJson.eventIri) cleanupEventIris.push(nextJson.eventIri);
      const nextTab = ownerPage.locator(`.object-tab[data-object-iri="${nextJson.iri}"]`);
      await expect(nextTab).toBeVisible({ timeout: 10000 });
      await expect(nextTab.locator('[data-testid="daily-note-date"]')).toHaveText(tomorrow);

      // 7. Verify clean RDF metadata via SPARQL (single note for today, xsd:date, journal noteType)
      const sparqlCheck = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: {
          query: `
            PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
            PREFIX dcterms: <http://purl.org/dc/terms/>
            PREFIX xsd: <http://www.w3.org/2001/XMLSchema#>
            SELECT ?iri (DATATYPE(?d) AS ?dt) WHERE {
              GRAPH <urn:sempkm:current> {
                ?iri rdf:type <${TYPES.Note}> ;
                     <urn:sempkm:model:basic-pkm:noteType> "journal" ;
                     dcterms:date ?d .
                FILTER(STR(?d) = "${today}")
              }
            }
          `,
        },
      });
      expect(sparqlCheck.ok()).toBeTruthy();
      const sparqlJson = await sparqlCheck.json();
      const bindings = sparqlJson.results?.bindings || [];
      expect(bindings.length).toBe(1);
      expect(bindings[0].iri.value).toBe(todayIri);
      expect(bindings[0].dt.value).toBe('http://www.w3.org/2001/XMLSchema#date');

      // 8. Verify zero SHACL lint violations on today's Daily Note
      await waitForIdle(ownerPage);
      const lintPanelResp = await ownerRequest.get(
        `${BASE_URL}/browser/lint/${encodeURIComponent(todayIri)}`,
      );
      expect(lintPanelResp.ok()).toBeTruthy();
      const lintResultsResp = await ownerRequest.get(
        `${BASE_URL}/api/lint/results?severity=Violation&search=${encodeURIComponent(todayIri)}`,
      );
      expect(lintResultsResp.ok()).toBeTruthy();
      const lintData = await lintResultsResp.json();
      const matchingViolations = (lintData.results || []).filter(
        (r: any) => r.object_iri === todayIri && r.severity === 'Violation',
      );
      expect(matchingViolations).toEqual([]);

      // 9. Zero CSP violations
      const cspViolations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
      expect(cspViolations).toEqual([]);
    } finally {
      for (const evIri of cleanupEventIris.reverse()) {
        await ownerRequest
          .post(`${BASE_URL}/browser/events/${encodeURIComponent(evIri)}/undo`)
          .catch(() => {});
      }
    }
  });
});
