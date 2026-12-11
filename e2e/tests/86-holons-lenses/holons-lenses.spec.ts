import { test, expect, BASE_URL } from '../../fixtures/auth';
import { SEED } from '../../fixtures/seed-data';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

test.describe('Holons, Lenses, View Picker, and Home-Dashboard Personas', () => {
  test('object view picker, stackable workspace lens, search scoping, and persona home dashboard work with 0 CSP violations', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const cspViolations: Array<{ directive: string; blocked: string; sample: string }> = [];
    await ownerPage.addInitScript(() => {
      const w = window as any;
      w.__holonCspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        w.__holonCspViolations.push({
          directive: e.violatedDirective,
          blocked: e.blockedURI,
          sample: e.sample || '',
        });
      });
    });

    const suffix = Date.now().toString(36);
    const parentTitle = `Holon Parent ${suffix}`;
    const childTitle = `Holon Child ${suffix}`;
    const outsideTitle = `Outside Item ${suffix}`;

    let parentIri = '';
    let childIri = '';
    let outsideIri = '';
    let savedQueryId = '';
    let dashboardId = '';
    let testPersonaId = '';
    let origActivePersonaId = '';

    try {
      // Ensure clean lens stack before test starts
      await ownerRequest.delete(`${BASE_URL}/browser/lens?all=1`);

      // Capture original active persona so we can restore it during cleanup
      const origPersonasResp = await ownerRequest.get(`${BASE_URL}/api/personas`);
      expect(origPersonasResp.ok()).toBeTruthy();
      const origPersonas = await origPersonasResp.json();
      const origActive = origPersonas.find((p: any) => p.is_active);
      if (origActive) origActivePersonaId = origActive.id;

      // 1. Create parent Project, child Note (dcterms:isPartOf -> parent), and outside Note
      const createParentResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Project',
            properties: {
              'http://purl.org/dc/terms/title': parentTitle,
            },
          },
        },
      });
      expect(createParentResp.ok()).toBeTruthy();
      parentIri = (await createParentResp.json()).results[0].iri;

      const createChildResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Note',
            properties: {
              'http://purl.org/dc/terms/title': childTitle,
              'http://purl.org/dc/terms/isPartOf': parentIri,
            },
          },
        },
      });
      expect(createChildResp.ok()).toBeTruthy();
      childIri = (await createChildResp.json()).results[0].iri;

      const createOutsideResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Note',
            properties: {
              'http://purl.org/dc/terms/title': outsideTitle,
            },
          },
        },
      });
      expect(createOutsideResp.ok()).toBeTruthy();
      outsideIri = (await createOutsideResp.json()).results[0].iri;

      // 2. Save & promote a parameterized SPARQL query (?focus)
      const saveQueryResp = await ownerRequest.post(`${BASE_URL}/api/sparql/saved`, {
        data: {
          name: `Children View ${suffix}`,
          description: 'Parameterized children query for E2E',
          query_text:
            'PREFIX dcterms: <http://purl.org/dc/terms/>\n' +
            'SELECT ?s ?title WHERE {\n' +
            '  ?s dcterms:isPartOf ?focus .\n' +
            '  OPTIONAL { ?s dcterms:title ?title }\n' +
            '}',
          parameters: ['focus'],
        },
      });
      expect(saveQueryResp.ok()).toBeTruthy();
      const savedQuery = await saveQueryResp.json();
      expect(savedQuery.parameters).toContain('focus');
      savedQueryId = savedQuery.id;

      const promoteResp = await ownerRequest.post(
        `${BASE_URL}/api/sparql/saved/${savedQueryId}/promote`,
        {
          data: {
            display_label: `Child Lens ${suffix}`,
            renderer_type: 'table',
          },
        },
      );
      expect(promoteResp.ok()).toBeTruthy();

      // 3. Open workspace with both parent and outside object tabs
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);

      await ownerPage.evaluate(
        ({ pIri, pLabel, oIri, oLabel }) => {
          (window as any).SemPKM.openTab(oIri, oLabel);
          (window as any).SemPKM.openTab(pIri, pLabel);
        },
        { pIri: parentIri, pLabel: parentTitle, oIri: outsideIri, oLabel: outsideTitle },
      );

      const parentTab = ownerPage.locator(`.object-tab[data-object-iri="${parentIri}"]`);
      const picker = parentTab.locator('[data-testid="object-view-picker"]');
      await expect(picker).toBeVisible({ timeout: 10000 });
      const focusBtn = parentTab.locator('[data-testid="enter-lens-btn"]');
      await expect(focusBtn).toBeVisible({ timeout: 10000 });

      // 4. Switch object-tab View Picker to the promoted parameterized view and back
      const optionValue = await picker.evaluate((sel: HTMLSelectElement, targetLabel: string) => {
        const opt = Array.from(sel.options).find((o) => o.text.includes(targetLabel));
        return opt ? opt.value : '';
      }, `Child Lens ${suffix}`);
      expect(optionValue).toContain('focus=');

      await picker.selectOption(optionValue);
      const lensView = parentTab.locator('[data-testid="object-lens-view"]');
      await expect(lensView).toBeVisible({ timeout: 10000 });
      await expect(lensView).toContainText(childTitle, { timeout: 10000 });
      await expect(lensView).not.toContainText(outsideTitle);

      // Switch back to Markdown / Properties and verify surface + editor section survive
      await picker.selectOption('');
      await expect(lensView).toBeHidden({ timeout: 5000 });
      const surface = parentTab.locator('.object-surface');
      await expect(surface).toBeVisible();
      await expect(surface.locator('.object-body-region')).toBeAttached();

      // 5. Enter workspace lens -> breadcrumb appears, outside tab gets pill, search scopes
      await focusBtn.click();
      const lensBar = ownerPage.locator('[data-testid="workspace-lens-bar"]');
      await expect(lensBar).toBeVisible({ timeout: 10000 });
      await expect(lensBar).toContainText(parentTitle);

      // Wait for lens closure pill sync on the open outside object tab
      await expect(ownerPage.locator('.tab-outside-lens-pill')).toBeVisible({ timeout: 10000 });

      // Search scoping API verification (with lens vs without lens)
      const scopedSearchResp = await ownerRequest.get(
        `${BASE_URL}/api/search?q=${encodeURIComponent(outsideTitle)}&lens=${encodeURIComponent(parentIri)}`,
      );
      expect(scopedSearchResp.ok()).toBeTruthy();
      const scopedSearchJson = await scopedSearchResp.json();
      expect(scopedSearchJson.results.some((r: any) => r.iri === outsideIri)).toBeFalsy();

      const unscopedSearchResp = await ownerRequest.get(
        `${BASE_URL}/api/search?q=${encodeURIComponent(childTitle)}&lens=${encodeURIComponent(parentIri)}`,
      );
      expect(unscopedSearchResp.ok()).toBeTruthy();
      const unscopedSearchJson = await unscopedSearchResp.json();
      expect(unscopedSearchJson.results.some((r: any) => r.iri === childIri)).toBeTruthy();

      // Reload workspace and verify persisted lens stack restores automatically
      await ownerPage.reload();
      await waitForWorkspace(ownerPage);
      await expect(ownerPage.locator('[data-testid="workspace-lens-bar"]')).toBeVisible({ timeout: 10000 });
      await expect(ownerPage.locator('[data-testid="workspace-lens-bar"]')).toContainText(parentTitle);

      // Wait for client lens stack hydration, then press Escape to pop the lens
      await ownerPage.waitForFunction(() => Boolean((window as any).SemPKM?.getActiveLens?.()));
      await ownerPage.evaluate(() => {
        const active = document.activeElement as HTMLElement | null;
        if (active && typeof active.blur === 'function') active.blur();
      });
      await ownerPage.keyboard.press('Escape');
      await expect(ownerPage.locator('[data-testid="workspace-lens-bar"]')).toBeHidden({ timeout: 10000 });
      await expect(ownerPage.locator('.tab-outside-lens-pill')).toHaveCount(0);

      // 6. Persona with home_dashboard_id auto-opens dashboard tab on switch
      const dashResp = await ownerRequest.post(`${BASE_URL}/api/dashboards`, {
        data: {
          name: `Home Dash ${suffix}`,
          layout: 'single',
          blocks: [],
        },
      });
      expect(dashResp.ok()).toBeTruthy();
      dashboardId = (await dashResp.json()).id;

      const personaResp = await ownerRequest.post(`${BASE_URL}/api/personas`, {
        data: {
          name: `Home Persona ${suffix}`,
          explorer_mode: 'by-type',
          home_dashboard_id: dashboardId,
        },
      });
      expect(personaResp.ok()).toBeTruthy();
      const createdPersona = await personaResp.json();
      expect(createdPersona.home_dashboard_id).toBe(dashboardId);
      testPersonaId = createdPersona.id;

      // Switch to original persona (if different), then switch to testPersonaId via SemPKM.switchPersona
      if (origActivePersonaId && origActivePersonaId !== testPersonaId) {
        await ownerPage.evaluate((pid) => {
          (window as any).SemPKM.switchPersona(pid);
        }, origActivePersonaId);
        await waitForIdle(ownerPage);
      }

      await ownerPage.evaluate((pid) => {
        (window as any).SemPKM.switchPersona(pid);
      }, testPersonaId);

      await expect
        .poll(
          async () =>
            ownerPage.evaluate((dId) => {
              const dv = (window as any).SemPKM._dockview;
              return dv ? dv.panels.some((p: any) => p.id === `dashboard:${dId}`) : false;
            }, dashboardId),
          { timeout: 10000 },
        )
        .toBe(true);

      const collected = await ownerPage.evaluate(
        () => (window as any).__holonCspViolations || [],
      );
      cspViolations.push(...collected);
      expect(cspViolations).toEqual([]);
    } finally {
      await ownerRequest.delete(`${BASE_URL}/browser/lens?all=1`).catch(() => {});
      if (origActivePersonaId) {
        await ownerRequest
          .post(`${BASE_URL}/api/personas/${origActivePersonaId}/activate`)
          .catch(() => {});
      }
      if (testPersonaId) {
        await ownerRequest.delete(`${BASE_URL}/api/personas/${testPersonaId}`).catch(() => {});
      }
      if (dashboardId) {
        await ownerRequest.delete(`${BASE_URL}/api/dashboards/${dashboardId}`).catch(() => {});
      }
      if (savedQueryId) {
        await ownerRequest
          .delete(`${BASE_URL}/api/sparql/saved/${savedQueryId}/promote`)
          .catch(() => {});
        await ownerRequest.delete(`${BASE_URL}/api/sparql/saved/${savedQueryId}`).catch(() => {});
      }
    }
  });
});
