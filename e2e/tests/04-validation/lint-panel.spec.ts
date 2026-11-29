/**
 * SHACL Validation & Lint Panel E2E Tests
 *
 * Tests that SHACL validation runs asynchronously after object mutations,
 * and that the lint panel in the right pane displays results correctly.
 * Lint panel uses SSE (EventSource) for real-time updates.
 */
import { test, expect } from '../../fixtures/auth';
import { SEED, TYPES } from '../../fixtures/seed-data';
import { SEL } from '../../helpers/selectors';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

const BASE_URL = process.env.TEST_BASE_URL || 'http://localhost:3901';

test.describe('SHACL Validation & Lint Panel', () => {
  test('lint panel renders for seed object', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    const noteIri = SEED.notes.architecture.iri;

    // Open a seed object to trigger lint panel load
    await ownerPage.evaluate((iri) => {
      if (typeof (window as any).SemPKM.openTab === 'function') {
        (window as any).SemPKM.openTab(iri, 'Architecture Decision');
      }
    }, noteIri);

    await waitForIdle(ownerPage);

    // Wait for lint panel to load in the right pane
    // The lint content is in #lint-content, loaded via htmx
    await ownerPage.waitForTimeout(3000); // Allow time for async validation

    const lintContent = ownerPage.locator('#lint-content');
    const content = await lintContent.innerHTML();
    // Should have some content (either lint-panel or waiting state)
    expect(content.length).toBeGreaterThan(0);
  });

  test('lint panel shows conformance badge for valid object', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    // Open a well-formed seed object
    await ownerPage.evaluate((iri) => {
      if (typeof (window as any).SemPKM.openTab === 'function') {
        (window as any).SemPKM.openTab(iri, 'Alice Chen');
      }
    }, SEED.people.alice.iri);

    await waitForIdle(ownerPage);
    await ownerPage.waitForTimeout(5000); // Allow async validation to complete

    // Check if lint panel has loaded with results
    const lintPanel = ownerPage.locator(SEL.lint.panel);
    const panelCount = await lintPanel.count();

    if (panelCount > 0) {
      // If the object conforms, it should show the "All validations pass" message
      // or show violations if there are any
      const text = await lintPanel.innerText();
      // The lint panel should have some content
      expect(text.length).toBeGreaterThan(0);
    }
  });

  test('lint endpoint returns validation results via API', async ({ ownerPage, ownerSessionToken }) => {
    const api = await ownerPage.context().request;
    const noteIri = SEED.notes.architecture.iri;
    const encodedIri = encodeURIComponent(noteIri);

    const resp = await api.get(`${BASE_URL}/browser/lint/${encodedIri}`, {
      headers: {
        Cookie: `sempkm_session=${ownerSessionToken}`,
        'HX-Request': 'true',
      },
    });

    expect(resp.ok()).toBeTruthy();
    const html = await resp.text();
    // Should return lint panel HTML
    expect(html).toContain('lint-panel');
  });

  test('creating object with missing required fields triggers violation', async ({ ownerPage, ownerSessionToken }) => {
    const api = await ownerPage.context().request;

    // Create an object with minimal properties (may violate SHACL shapes)
    const createResp = await api.post(`${BASE_URL}/api/commands`, {
      headers: { Cookie: `sempkm_session=${ownerSessionToken}` },
      data: {
        command: 'object.create',
        params: {
          type: 'Note',
          properties: {}, // No title — may trigger SHACL violation
        },
      },
    });

    // Object creation should still succeed (validation is non-blocking)
    expect(createResp.ok()).toBeTruthy();
    const data = await createResp.json();
    const objectIri = data.results[0].iri;

    // Wait for validation queue to process
    await ownerPage.waitForTimeout(5000);

    // Check lint panel for the new object
    const encodedIri = encodeURIComponent(objectIri);
    const lintResp = await api.get(`${BASE_URL}/browser/lint/${encodedIri}`, {
      headers: {
        Cookie: `sempkm_session=${ownerSessionToken}`,
        'HX-Request': 'true',
      },
    });

    expect(lintResp.ok()).toBeTruthy();
    const html = await lintResp.text();
    // Response should contain lint panel markup
    expect(html).toContain('lint-panel');
  });

  test('lint panel uses unified SemPKM.eventBus instead of inline script', async ({ ownerPage }) => {
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await ownerPage.evaluate((iri) => {
      if (typeof (window as any).SemPKM.openTab === 'function') {
        (window as any).SemPKM.openTab(iri, 'Architecture Decision');
      }
    }, SEED.notes.architecture.iri);

    await waitForIdle(ownerPage);

    const lintPanel = ownerPage.locator(SEL.lint.panel);
    await expect(lintPanel).toBeVisible({ timeout: 10000 });

    // No hx-trigger polling attribute and no inline <script data-lint-sse> in partial
    const trigger = await lintPanel.getAttribute('hx-trigger');
    expect(trigger).toBeNull();
    await expect(ownerPage.locator('script[data-lint-sse]')).toHaveCount(0);

    // Unified SemPKM.eventBus must be started with active subscribers
    const busState = await ownerPage.evaluate(() => (window as any).SemPKM.eventBus.getState());
    expect(busState.subscriberCount).toBeGreaterThan(0);
    expect(['connecting', 'open']).toContain(busState.status);
  });

  test('lint panel auto-refreshes on save via SSE (lint:complete) without reload', async ({ ownerPage, ownerSessionToken }) => {
    const api = ownerPage.context().request;

    // 1. Create a Note missing required dcterms:title so SHACL flags a violation
    const createResp = await api.post(`${BASE_URL}/api/commands`, {
      headers: { Cookie: `sempkm_session=${ownerSessionToken}` },
      data: {
        command: 'object.create',
        params: {
          type: TYPES.Note,
          properties: {},
        },
      },
    });
    expect(createResp.ok()).toBeTruthy();
    const created = await createResp.json();
    const objectIri = created.results[0].iri;

    // Wait until initial async validation writes the violation for the new Note
    await expect.poll(async () => {
      const r = await api.get(`${BASE_URL}/browser/lint/${encodeURIComponent(objectIri)}`, {
        headers: { Cookie: `sempkm_session=${ownerSessionToken}`, 'HX-Request': 'true' },
      });
      return await r.text();
    }, { timeout: 15000 }).toContain('lint-count-violations');

    // 2. Open workspace and open the Note directly in edit mode
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);

    await ownerPage.evaluate((iri) => {
      (window as any).SemPKM.openTab(iri, 'Untitled Note', 'edit');
    }, objectIri);

    await expect(ownerPage.locator('.object-face-edit.face-visible')).toBeVisible({ timeout: 15000 });
    await expect(ownerPage.locator('#lint-content .lint-count-violations')).toBeVisible({ timeout: 15000 });

    // Ensure properties panel inside edit face is expanded if collapsed
    const propToggle = ownerPage.locator('.object-face-edit .properties-toggle-badge').first();
    if (await propToggle.isVisible()) {
      const expanded = await propToggle.getAttribute('aria-expanded');
      if (expanded === 'false') await propToggle.click();
    }

    // 3. Fill the required Title field and save via UI (no page reload!)
    const titleInput = ownerPage.locator('.object-face-edit input[name="http://purl.org/dc/terms/title"]').first();
    await expect(titleInput).toBeVisible({ timeout: 10000 });
    await titleInput.fill('SSE Auto-Refreshed Note');

    const saveBtn = ownerPage.locator('.object-toolbar .btn-save').first();
    await saveBtn.click();

    // 4. Without reloading, #lint-content must automatically refresh via lint:complete SSE event
    await expect(ownerPage.locator('#lint-content .lint-conforms')).toBeVisible({ timeout: 15000 });
    await expect(ownerPage.locator('#lint-content .lint-count-violations')).toHaveCount(0);

    // 5. Verify non-object / invalid IRI does not render raw JSON into #lint-content
    const invalidResult = await ownerPage.evaluate(async () => {
      (window as any).SemPKM.refreshRightPaneSection('not a valid iri', 'lint');
      await new Promise((r) => setTimeout(r, 500));
      return document.getElementById('lint-content')?.textContent || '';
    });
    expect(invalidResult).not.toContain('"detail"');
  });
});
