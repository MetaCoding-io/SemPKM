/**
 * Mental Model Web Components & Custom Renderers (GH #151) E2E Tests
 *
 * Verifies:
 * 1. GET /api/models/components discovery and GET /api/models/zettelkasten/components/*
 *    asset serving with nosniff + Cache-Control headers.
 * 2. model-components.js loads in workspace under strict CSP, injects component CSS
 *    once, imports ES module, and enforces sempkm-* prefix in SemPKMComponents.register().
 * 3. Opening Zettelkasten Card Deck custom renderer mounts light-DOM <sempkm-zettel-card-deck>
 *    (no Shadow DOM), filters cards via live pills, executes light-DOM htmx inspect requests,
 *    and opens object tabs via delegated data-action="open-tab" with 0 CSP violations.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

const DECK_SPEC_IRI = 'urn:sempkm:model:zettelkasten:view-zettel-card-deck';

test.describe('Mental Model Web Components (GH #151)', () => {
  test('discovery API, strict-CSP module load, custom renderer view, live pills & htmx links', async ({
    ownerPage,
    ownerRequest,
  }) => {
    // 1. Ensure zettelkasten model is installed and artifacts are refreshed
    const modelsResp = await ownerRequest.get(`${BASE_URL}/admin/models`);
    const modelsHtml = await modelsResp.text();
    if (!modelsHtml.includes('/admin/models/zettelkasten/refresh-artifacts')) {
      const installResp = await ownerRequest.post(`${BASE_URL}/admin/models/install`, {
        form: { path: '/app/models/zettelkasten' },
      });
      expect(installResp.ok()).toBeTruthy();
    } else {
      const refreshResp = await ownerRequest.post(
        `${BASE_URL}/admin/models/zettelkasten/refresh-artifacts`,
      );
      expect(refreshResp.ok()).toBeTruthy();
    }

    // 2. Verify discovery API & static asset serving headers
    const discResp = await ownerRequest.get(`${BASE_URL}/api/models/components`);
    expect(discResp.status()).toBe(200);
    const discJson = await discResp.json();
    const zkComp = (discJson.components || []).find(
      (c: { model_id: string }) => c.model_id === 'zettelkasten',
    );
    expect(zkComp).toBeDefined();
    expect(zkComp.trust_level).toBe('trusted');
    expect(zkComp.modules[0].url).toBe('/api/models/zettelkasten/components/zettel-card-deck.js');
    expect(zkComp.styles[0].url).toBe('/api/models/zettelkasten/components/zettel-card-deck.css');
    expect(zkComp.renderers[0].type).toBe('zettel-deck');
    expect(zkComp.renderers[0].element).toBe('sempkm-zettel-card-deck');

    const jsResp = await ownerRequest.get(
      `${BASE_URL}/api/models/zettelkasten/components/zettel-card-deck.js`,
    );
    expect(jsResp.status()).toBe(200);
    expect(jsResp.headers()['content-type']).toContain('javascript');
    expect(jsResp.headers()['x-content-type-options']).toContain('nosniff');
    expect(jsResp.headers()['cache-control']).toBe('public, max-age=3600');

    const cssResp = await ownerRequest.get(
      `${BASE_URL}/api/models/zettelkasten/components/zettel-card-deck.css`,
    );
    expect(cssResp.status()).toBe(200);
    expect(cssResp.headers()['content-type']).toContain('text/css');
    expect(cssResp.headers()['x-content-type-options']).toContain('nosniff');

    const missingResp = await ownerRequest.get(
      `${BASE_URL}/api/models/zettelkasten/components/nonexistent.js`,
    );
    expect(missingResp.status()).toBe(404);

    // 3. Verify ViewSpec appears in /browser/views/available
    const availResp = await ownerRequest.get(`${BASE_URL}/browser/views/available`);
    expect(availResp.ok()).toBeTruthy();
    const availSpecs = await availResp.json();
    const deckSpec = availSpecs.find(
      (s: { spec_iri: string; renderer_type: string }) =>
        s.spec_iri === DECK_SPEC_IRI && s.renderer_type === 'zettel-deck',
    );
    expect(deckSpec).toBeDefined();

    // 4. Open workspace with CSP violation recorder
    await ownerPage.addInitScript(() => {
      const w = window as any;
      w.__wcCspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        w.__wcCspViolations.push({
          violatedDirective: e.violatedDirective,
          blockedURI: e.blockedURI,
          sourceFile: e.sourceFile,
          lineNumber: e.lineNumber,
        });
      });
    });

    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    // Wait for SemPKMComponents to finish loading installed modules
    await ownerPage.waitForFunction(
      () =>
        !!(window as any).SemPKMComponents &&
        (window as any).SemPKMComponents.isLoaded() &&
        !!window.customElements.get('sempkm-zettel-card-deck'),
      null,
      { timeout: 15000 },
    );

    // Verify tag prefix enforcement and single stylesheet injection
    const registryCheck = await ownerPage.evaluate(() => {
      const api = (window as any).SemPKMComponents;
      let prefixRejected = false;
      try {
        api.register('invalid-prefix-tag', class extends HTMLElement {});
      } catch (_e) {
        prefixRejected = true;
      }
      const styleLinks = document.querySelectorAll(
        'link[data-model-component-style="/api/models/zettelkasten/components/zettel-card-deck.css"]',
      );
      return {
        tags: api.getRegisteredTags(),
        prefixRejected,
        styleLinkCount: styleLinks.length,
      };
    });
    expect(registryCheck.tags).toContain('sempkm-zettel-card-deck');
    expect(registryCheck.prefixRejected).toBe(true);
    expect(registryCheck.styleLinkCount).toBe(1);

    // 5. Open Zettelkasten Card Deck custom renderer view tab
    await ownerPage.evaluate(
      ({ specIri }) => (window as any).SemPKM?.openViewTab?.(specIri, 'Zettelkasten Card Deck', 'zettel-deck'),
      { specIri: DECK_SPEC_IRI },
    );

    const deckEl = ownerPage.locator('sempkm-zettel-card-deck');
    await expect(deckEl).toBeVisible({ timeout: 15000 });
    await expect(deckEl).toHaveAttribute('data-model-id', 'zettelkasten');
    await expect(deckEl).toHaveAttribute('data-view-spec', DECK_SPEC_IRI);
    await expect(deckEl).toHaveAttribute(
      'data-type-iri',
      'urn:sempkm:model:zettelkasten:PermanentNote',
    );

    // Verify light DOM (no Shadow DOM) and cards rendered
    const hasShadowRoot = await deckEl.evaluate((el) => el.shadowRoot !== null);
    expect(hasShadowRoot).toBe(false);

    const cards = deckEl.locator('[data-testid="zcd-card"]');
    await expect(cards.first()).toBeVisible({ timeout: 10000 });
    const allCount = await cards.count();
    expect(allCount).toBeGreaterThanOrEqual(4);

    // 6. Test live filter pills
    const permPill = deckEl.locator('[data-testid="zcd-pill-permanent"]');
    await permPill.click();
    await expect(permPill).toHaveAttribute('aria-pressed', 'true');
    const permCount = await cards.count();
    expect(permCount).toBeGreaterThanOrEqual(1);
    expect(permCount).toBeLessThan(allCount);
    const permTypes = await cards.evaluateAll((els) =>
      els.map((e) => e.getAttribute('data-note-type')),
    );
    expect(permTypes.every((t) => t === 'permanent')).toBe(true);

    // Reset to All pill
    await deckEl.locator('[data-testid="zcd-pill-all"]').click();
    expect(await cards.count()).toBe(allCount);

    // 7. Test light-DOM htmx inspect button inside custom element
    await deckEl.locator('[data-testid="zcd-htmx-inspect"]').first().click();
    await waitForIdle(ownerPage);
    const drawer = deckEl.locator('[data-testid="zcd-detail-drawer"]');
    await expect(drawer).toBeVisible({ timeout: 10000 });

    // 8. Test click-to-open object tab via delegated data-action="open-tab"
    const firstTitleLink = deckEl.locator('[data-testid="zcd-open-link"]').first();
    const expectedIri = await firstTitleLink.getAttribute('data-iri');
    await firstTitleLink.click();
    await expect(
      ownerPage.locator(`.object-toolbar-title`).first(),
    ).toBeVisible({ timeout: 10000 });
    expect(expectedIri).toBeTruthy();

    // 9. Assert zero CSP violations
    const cspViolations = await ownerPage.evaluate(
      () => (window as any).__wcCspViolations || [],
    );
    expect(
      cspViolations,
      `Expected 0 CSP violations, got: ${JSON.stringify(cspViolations)}`,
    ).toEqual([]);
  });
});
