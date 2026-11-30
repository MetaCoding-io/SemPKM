/**
 * Zettel Tree Viewer (GH #64) E2E Tests
 *
 * Covers Phase 1 requirements ZT-01..ZT-12, ZT-21..ZT-24:
 * - ZT-01 / ZT-12: `tree` renderer registered, compatible-types filtering, "Trains of Thought" ViewSpec
 * - ZT-02 / ZT-03 / ZT-04: Folgezettel hierarchy, natural sibling order (4.1b1 < 4.1b2 < 4.1b10),
 *   orphan "Unattached" root (9.3c), cycle-safe followsFrom fallback
 * - ZT-05: Section scoping (integer prefix & zk:StructureNote)
 * - ZT-07: Click selection, .on-chain / .dimmed classes, ?selected=<uri> URL persistence across reload
 * - ZT-08: Detail pane (object_embed iframe, Chain with previous badge, See, Linked from, empty states)
 * - ZT-09: Enter opens workspace object tab firing sempkm:tab-activated (isObjectTab: true)
 * - ZT-10: Train mode re-roots forest + clickable breadcrumb (4 › 4.1 › 4.1b)
 * - ZT-11 / ZT-24: WAI-ARIA tree roles + keyboard navigation (Arrows, T, Esc, Enter)
 * - ZT-23: Responsive <768px outline at 375px width with zero horizontal overflow
 * - Strict CSP: zero securitypolicyviolation events
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

const ZK = 'urn:sempkm:model:zettelkasten:';
const DCTERMS_TITLE = 'http://purl.org/dc/terms/title';

async function cleanupTestIris(
  ownerRequest: import('@playwright/test').APIRequestContext,
  iris: string[],
  summary: string,
) {
  if (iris.length === 0) return;
  for (const iri of iris) {
    try {
      await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: { command: 'object.delete', params: { iri } },
      });
    } catch (_) {
      // Ignore individual cleanup errors
    }
  }
}

async function purgeStaleZettelTestNotes(
  ownerRequest: import('@playwright/test').APIRequestContext,
) {
  try {
    const resp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
      data: {
        query:
          'SELECT DISTINCT ?s FROM <urn:sempkm:current> WHERE { ?s ?p ?o . FILTER(STRSTARTS(STR(?s), "urn:sempkm:test:zt")) }',
      },
    });
    if (!resp.ok()) return;
    const json = await resp.json();
    const iris: string[] = (json?.results?.bindings || [])
      .map((b: { s?: { value?: string } }) => b?.s?.value || '')
      .filter(Boolean);
    await cleanupTestIris(ownerRequest, iris, 'Purge stale Zettel Tree E2E fixtures');
  } catch (_) {
    // Best-effort pre-cleanup
  }
}

test.describe('Zettel Tree Viewer (GH #64)', () => {
  test('tree render, chain highlight, detail pane, train mode, keyboard nav, responsive & strict CSP', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const createdIris: string[] = [];
    const suffix = Date.now().toString(36);

    await purgeStaleZettelTestNotes(ownerRequest);

    // 1. Ensure zettelkasten model is installed and artifacts refreshed (loads Trains of Thought ViewSpec)
    const modelsResp = await ownerRequest.get(`${BASE_URL}/admin/models`);
    const modelsHtml = await modelsResp.text();
    if (!modelsHtml.includes('/admin/models/zettelkasten/refresh-artifacts')) {
      const installResp = await ownerRequest.post(`${BASE_URL}/admin/models/install`, {
        form: { path: '/app/models/zettelkasten' },
      });
      expect(installResp.ok()).toBeTruthy();
    } else {
      const refreshResp = await ownerRequest.post(`${BASE_URL}/admin/models/zettelkasten/refresh-artifacts`);
      expect(refreshResp.ok()).toBeTruthy();
    }

    // Verify ZT-01 & ZT-12 API registration
    const compatResp = await ownerRequest.get(`${BASE_URL}/browser/views/compatible-types?renderer=tree`);
    expect(compatResp.ok()).toBeTruthy();
    const compatJson = await compatResp.json();
    expect(compatJson.types.some((t: { iri: string }) => t.iri === `${ZK}PermanentNote`)).toBeTruthy();

    const availResp = await ownerRequest.get(`${BASE_URL}/browser/views/available`);
    expect(availResp.ok()).toBeTruthy();
    const availSpecs = await availResp.json();
    const trainsSpec = availSpecs.find(
      (s: { spec_iri: string; renderer_type: string; label: string }) =>
        s.renderer_type === 'tree' && s.label === 'Trains of Thought',
    );
    expect(trainsSpec).toBeDefined();

    // 2. Seed Folgezettel test notes via POST /api/commands/bulk
    const noteIri = (key: string) => `urn:sempkm:test:zt:${suffix}:${key}`;
    const noteSpecs: Array<{
      key: string;
      title: string;
      seq?: string;
      supports?: string;
      followsFrom?: string;
    }> = [
      { key: '4', title: `ZT Root Four ${suffix}`, seq: '4' },
      { key: '4.1', title: `ZT Sub Four One ${suffix}`, seq: '4.1' },
      { key: '4.1a', title: `ZT Branch A ${suffix}`, seq: '4.1a' },
      { key: '4.1b', title: `ZT Branch B ${suffix}`, seq: '4.1b' },
      { key: '4.1b1', title: `ZT Sibling One ${suffix}`, seq: '4.1b1' },
      { key: '4.1b2', title: `ZT Sibling Two ${suffix}`, seq: '4.1b2' },
      { key: '4.1b10', title: `ZT Sibling Ten ${suffix}`, seq: '4.1b10' },
      { key: '4.1b1a', title: `ZT Deep A ${suffix}`, seq: '4.1b1a' },
      { key: '4.1b1a1', title: `ZT Leaf A1 ${suffix}`, seq: '4.1b1a1', supports: noteIri('4.1a') },
      { key: '9.3c', title: `ZT Orphan 9.3c ${suffix}`, seq: '9.3c' },
      { key: 'cycA', title: `ZT Cycle Alpha ${suffix}`, followsFrom: noteIri('cycB') },
      { key: 'cycB', title: `ZT Cycle Beta ${suffix}`, followsFrom: noteIri('cycA') },
    ];

    const commands = noteSpecs.map((n) => {
      const props: Record<string, string> = {
        [DCTERMS_TITLE]: n.title,
        [`${ZK}body`]: `Body content for ${n.title}.`,
      };
      if (n.seq) props[`${ZK}sequenceId`] = n.seq;
      if (n.supports) props[`${ZK}supports`] = n.supports;
      if (n.followsFrom) props[`${ZK}followsFrom`] = n.followsFrom;
      createdIris.push(noteIri(n.key));
      return {
        command: 'object.create',
        params: {
          iri: noteIri(n.key),
          type: `${ZK}PermanentNote`,
          properties: props,
        },
      };
    });

    const bulkResp = await ownerRequest.post(`${BASE_URL}/api/commands/bulk`, {
      data: { commands, summary: 'Seed Zettel Tree E2E fixtures' },
    });
    expect(bulkResp.ok()).toBeTruthy();

    try {
      const cspViolations: Array<{ directive: string; blockedURI: string }> = [];
      const pageErrors: string[] = [];
      await ownerPage.addInitScript(() => {
        const w = window as any;
        w.__ztCspViolations = [];
        w.__ztTabEvents = [];
        document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
          w.__ztCspViolations.push({
            directive: e.violatedDirective,
            blockedURI: e.blockedURI,
          });
        });
        document.addEventListener('sempkm:tab-activated', (e: Event) => {
          const ce = e as CustomEvent;
          w.__ztTabEvents.push(ce.detail || {});
        });
      });
      ownerPage.on('pageerror', (err) => pageErrors.push(err.message));

      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);

      // 3. Open "Trains of Thought" view tab
      await ownerPage.evaluate(
        ({ specIri, label, renderer }) => (window as any).SemPKM?.openViewTab?.(specIri, label, renderer),
        { specIri: trainsSpec.spec_iri, label: trainsSpec.label, renderer: trainsSpec.renderer_type },
      );
      const treeView = ownerPage.locator('[data-testid="tree-view"]').first();
      await expect(treeView).toBeVisible({ timeout: 15000 });

      // Expand all so deep nodes are visible for assertions
      await treeView.locator('[data-testid="zt-expand-all-btn"]').click();

      // Verify WAI-ARIA roles & natural sibling ordering (4.1b1 < 4.1b2 < 4.1b10)
      await expect(treeView.locator('[role="tree"]').first()).toBeVisible();
      const b1Children = treeView.locator(
        `.zt-node[data-seq-id="4.1b"] > .zt-children > .zt-node`,
      );
      const seqOrder = await b1Children.evaluateAll((els) =>
        els.map((el) => el.getAttribute('data-seq-id')),
      );
      expect(seqOrder).toEqual(['4.1b1', '4.1b2', '4.1b10']);

      // Verify orphan 9.3c under synthetic Unattached in section 9 (ZT-04)
      const sec9 = treeView.locator('[data-testid="zt-section-9"]');
      await expect(sec9).toBeVisible();
      await expect(sec9).toContainText('Unattached');
      await expect(sec9.locator('.zt-card[data-seq-id="9.3c"]')).toHaveClass(/unattached/);

      // Verify mutually followsFrom cycle notes both render (ZT-04)
      await expect(treeView.locator(`.zt-card[data-iri="${noteIri('cycA')}"]`)).toBeVisible();
      await expect(treeView.locator(`.zt-card[data-iri="${noteIri('cycB')}"]`)).toBeVisible();

      // 4. Selection & .on-chain / .dimmed (ZT-07)
      await treeView.locator('.zt-card[data-seq-id="4.1b1a1"]').click();
      for (const id of ['4.1b1a1', '4.1b1a', '4.1b1', '4.1b', '4.1', '4']) {
        await expect(treeView.locator(`.zt-card[data-seq-id="${id}"]`)).toHaveClass(/on-chain/);
      }
      await expect(treeView.locator('.zt-card[data-seq-id="4.1a"]')).toHaveClass(/dimmed/);
      expect(ownerPage.url()).toContain('selected=');

      // 5. Detail pane: Chain, See, Linked from + empty states (ZT-08)
      const detailPane = treeView.locator('[data-testid="zt-detail-pane"]');
      await expect(detailPane).toBeVisible();
      await expect(detailPane.locator('[data-testid="zt-detail-chain"]')).toContainText('4.1b1a');
      await expect(detailPane.locator('[data-testid="zt-detail-chain"]')).toContainText('previous');
      await expect(detailPane.locator('[data-testid="zt-detail-see"]')).toContainText('Supports');
      await expect(detailPane.locator('[data-testid="zt-detail-see"]')).toContainText('4.1a');
      await expect(detailPane.locator('[data-testid="zt-detail-linked-from"]')).toContainText(
        'Nothing links here yet',
      );

      // Select 4.1a -> Linked from lists 4.1b1a1, See shows empty state
      await treeView.locator('.zt-card[data-seq-id="4.1a"]').click();
      await expect(detailPane.locator('[data-testid="zt-detail-linked-from"]')).toContainText('4.1b1a1');
      await expect(detailPane.locator('[data-testid="zt-detail-see"]')).toContainText('No outgoing links');

      // Verify ?selected=<uri> survives full page reload (ZT-07)
      const selectedUrl = ownerPage.url();
      await ownerPage.goto(selectedUrl);
      await waitForWorkspace(ownerPage);
      await ownerPage.evaluate(
        ({ specIri, label, renderer }) => (window as any).SemPKM?.openViewTab?.(specIri, label, renderer),
        { specIri: trainsSpec.spec_iri, label: trainsSpec.label, renderer: trainsSpec.renderer_type },
      );
      const reloadedTree = ownerPage.locator('[data-testid="tree-view"]').first();
      await expect(reloadedTree.locator('.zt-card[data-seq-id="4.1a"]')).toHaveClass(/selected/, {
        timeout: 15000,
      });

      // 6. Train mode & breadcrumb (ZT-10)
      await reloadedTree.locator('.zt-card[data-seq-id="4.1b"]').click();
      await reloadedTree.locator('[data-testid="zt-train-btn"]').click();
      const breadcrumb = reloadedTree.locator('[data-testid="zt-train-breadcrumb"]');
      await expect(breadcrumb).toBeVisible();
      await expect(breadcrumb).toContainText('4');
      await expect(breadcrumb).toContainText('4.1');
      await expect(breadcrumb).toContainText('4.1b');
      await expect(reloadedTree.locator('.zt-card[data-seq-id="4.1b1a1"]')).toBeVisible();
      await expect(reloadedTree.locator('.zt-card[data-seq-id="4.1a"]')).toBeHidden();

      // Toggle Train off -> restores section view with 4.1b still selected
      await reloadedTree.locator('[data-testid="zt-train-btn"]').click();
      await expect(breadcrumb).toBeHidden();
      await expect(reloadedTree.locator('.zt-card[data-seq-id="4.1a"]')).toBeVisible();
      await expect(reloadedTree.locator('.zt-card[data-seq-id="4.1b"]')).toHaveClass(/selected/);

      // 7. Keyboard navigation: 4.1 -> Down -> 4.1a -> Right -> 4.1b -> Down -> 4.1b1 -> Up -> 4.1b (ZT-11)
      await reloadedTree.locator('.zt-card[data-seq-id="4.1"]').click();
      await ownerPage.keyboard.press('ArrowDown');
      await expect(reloadedTree.locator('.zt-card[data-seq-id="4.1a"]')).toHaveClass(/selected/);
      await ownerPage.keyboard.press('ArrowRight');
      await expect(reloadedTree.locator('.zt-card[data-seq-id="4.1b"]')).toHaveClass(/selected/);
      await ownerPage.keyboard.press('ArrowDown');
      await expect(reloadedTree.locator('.zt-card[data-seq-id="4.1b1"]')).toHaveClass(/selected/);
      await ownerPage.keyboard.press('ArrowUp');
      await expect(reloadedTree.locator('.zt-card[data-seq-id="4.1b"]')).toHaveClass(/selected/);

      // T toggles Train, Esc clears selection & closes detail pane
      await ownerPage.keyboard.press('t');
      await expect(breadcrumb).toBeVisible();
      await ownerPage.keyboard.press('Escape');
      await expect(reloadedTree.locator('[data-testid="zt-detail-pane"]')).toBeHidden();

      // Enter opens selected note as workspace object tab firing sempkm:tab-activated (ZT-09)
      await reloadedTree.locator('.zt-card[data-seq-id="4.1b"]').click();
      await expect(reloadedTree.locator('.zt-card[data-seq-id="4.1b"]')).toHaveClass(/selected/);
      await ownerPage.keyboard.press('Enter');
      await expect(
        ownerPage.locator(`.object-tab[data-object-iri="${noteIri('4.1b')}"]`),
      ).toBeVisible({ timeout: 10000 });
      const tabEvents = await ownerPage.evaluate(() => (window as any).__ztTabEvents || []);
      expect(tabEvents.some((ev: { isObjectTab?: boolean }) => ev.isObjectTab === true)).toBeTruthy();

      // Re-activate tree view tab & check Section selector + StructureNote scoping (ZT-05)
      await ownerPage.evaluate(
        ({ specIri, label, renderer }) => (window as any).SemPKM?.openViewTab?.(specIri, label, renderer),
        { specIri: trainsSpec.spec_iri, label: trainsSpec.label, renderer: trainsSpec.renderer_type },
      );
      const sectionSelect = reloadedTree.locator('[data-testid="zt-section-select"]');
      await sectionSelect.selectOption('4');
      await waitForIdle(ownerPage);
      await expect(reloadedTree.locator('[data-testid="zt-section-4"]')).toBeVisible();
      await expect(reloadedTree.locator('[data-testid="zt-section-9"]')).toHaveCount(0);

      // Scope to StructureNote
      await sectionSelect.selectOption(`structure:${ZK}seed-structure-case`);
      await waitForIdle(ownerPage);
      await expect(reloadedTree.locator('.zt-card[data-seq-id="1a"]')).toBeVisible();
      await expect(reloadedTree.locator('.zt-card[data-seq-id="4.1b"]')).toHaveCount(0);

      // 8. Responsive <768px check at 375px viewport (ZT-23)
      await ownerPage.setViewportSize({ width: 375, height: 812 });
      await ownerPage.waitForTimeout(200);
      const hasOverflow = await reloadedTree.locator('.zt-canvas').evaluate((el) => {
        return el.scrollWidth > el.clientWidth + 2;
      });
      expect(hasOverflow).toBeFalsy();

      const recordedCsp = await ownerPage.evaluate(() => (window as any).__ztCspViolations || []);
      expect(recordedCsp).toEqual([]);
      expect(cspViolations).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await cleanupTestIris(ownerRequest, createdIris, 'Clean up Zettel Tree E2E fixtures');
    }
  });

  test('Phase 2: drag-to-reparent with undo, +child/+sibling quick-create, and ZT-15 lint warning', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const createdIris: string[] = [];
    const suffix = `${Date.now().toString(36)}p2`;
    const noteIri = (key: string) => `urn:sempkm:test:zt2:${suffix}:${key}`;

    await purgeStaleZettelTestNotes(ownerRequest);

    // Ensure zettelkasten model is installed (picking up latest rules/zettelkasten.ttl)
    const modelsResp = await ownerRequest.get(`${BASE_URL}/admin/models`);
    const modelsHtml = await modelsResp.text();
    if (!modelsHtml.includes('/admin/models/zettelkasten/refresh-artifacts')) {
      const installResp = await ownerRequest.post(`${BASE_URL}/admin/models/install`, {
        form: { path: '/app/models/zettelkasten' },
      });
      expect(installResp.ok()).toBeTruthy();
    } else {
      const refreshResp = await ownerRequest.post(`${BASE_URL}/admin/models/zettelkasten/refresh-artifacts`);
      expect(refreshResp.ok()).toBeTruthy();
    }

    const fixtures: Array<{
      key: string;
      title: string;
      seq: string;
      followsFrom?: string;
    }> = [
      { key: '4', title: `ZT2 Root Four ${suffix}`, seq: '4' },
      { key: '4.1', title: `ZT2 Sub 4.1 ${suffix}`, seq: '4.1', followsFrom: noteIri('4') },
      { key: '4.1a', title: `ZT2 Branch A ${suffix}`, seq: '4.1a', followsFrom: noteIri('4.1') },
      { key: '4.1b', title: `ZT2 Branch B ${suffix}`, seq: '4.1b', followsFrom: noteIri('4.1') },
      { key: '4.1b1', title: `ZT2 Child B1 ${suffix}`, seq: '4.1b1', followsFrom: noteIri('4.1b') },
      { key: '4.1b2', title: `ZT2 Child B2 ${suffix}`, seq: '4.1b2', followsFrom: noteIri('4.1b') },
      { key: '4.1b2a', title: `ZT2 Grandchild B2a ${suffix}`, seq: '4.1b2a', followsFrom: noteIri('4.1b2') },
      { key: '4.2', title: `ZT2 Sub 4.2 ${suffix}`, seq: '4.2', followsFrom: noteIri('4') },
      // Intentional mismatch: seq 4.2a (derived parent 4.2) but followsFrom 4.1a (ZT-15)
      { key: 'conflict', title: `ZT2 Conflict Note ${suffix}`, seq: '4.2a', followsFrom: noteIri('4.1a') },
    ];

    const bulkResp = await ownerRequest.post(`${BASE_URL}/api/commands/bulk`, {
      data: {
        commands: fixtures.map((n) => {
          createdIris.push(noteIri(n.key));
          const props: Record<string, string> = {
            [DCTERMS_TITLE]: n.title,
            [`${ZK}body`]: `Body for ${n.title}.`,
            [`${ZK}sequenceId`]: n.seq,
          };
          if (n.followsFrom) props[`${ZK}followsFrom`] = n.followsFrom;
          return {
            command: 'object.create',
            params: {
              iri: noteIri(n.key),
              type: `${ZK}PermanentNote`,
              properties: props,
            },
          };
        }),
        summary: 'Seed Zettel Tree Phase 2 E2E fixtures',
      },
    });
    expect(bulkResp.ok()).toBeTruthy();

    const availResp = await ownerRequest.get(`${BASE_URL}/browser/views/available`);
    const availSpecs = await availResp.json();
    const trainsSpec = availSpecs.find(
      (s: { renderer_type: string; label: string }) =>
        s.renderer_type === 'tree' && s.label === 'Trains of Thought',
    );
    expect(trainsSpec).toBeDefined();

    const queryTriple = async (subjIri: string, predIri: string): Promise<string[]> => {
      const resp = await ownerRequest.post(`${BASE_URL}/api/sparql`, {
        data: {
          query: `SELECT ?o FROM <urn:sempkm:current> WHERE { <${subjIri}> <${predIri}> ?o }`,
        },
      });
      const json = await resp.json();
      return (json?.results?.bindings || []).map((b: { o: { value: string } }) => b.o.value);
    };

    try {
      const pageErrors: string[] = [];
      await ownerPage.addInitScript(() => {
        const w = window as any;
        w.__zt2CspViolations = [];
        document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
          w.__zt2CspViolations.push({
            directive: e.violatedDirective,
            blockedURI: e.blockedURI,
          });
        });
      });
      ownerPage.on('pageerror', (err) => pageErrors.push(err.message));

      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);

      await ownerPage.evaluate(
        ({ specIri, label, renderer }) => (window as any).SemPKM?.openViewTab?.(specIri, label, renderer),
        { specIri: trainsSpec.spec_iri, label: trainsSpec.label, renderer: trainsSpec.renderer_type },
      );

      const treeView = ownerPage.locator('[data-testid="tree-view"]').first();
      await expect(treeView).toBeVisible({ timeout: 15000 });
      await treeView.locator('[data-testid="zt-expand-all-btn"]').click();

      // ── ZT-13: Drag 4.1b2 (with child 4.1b2a) onto 4.1a ──
      const draggedCard = treeView.locator(`.zt-card[data-iri="${noteIri('4.1b2')}"]`);
      const targetCard = treeView.locator(`.zt-card[data-iri="${noteIri('4.1a')}"]`);
      await expect(draggedCard).toBeVisible();
      await expect(targetCard).toBeVisible();
      await draggedCard.scrollIntoViewIfNeeded();
      await targetCard.scrollIntoViewIfNeeded();

      expect(await queryTriple(noteIri('4.1b2'), `${ZK}followsFrom`)).toEqual([noteIri('4.1b')]);
      const prefillProbe = await ownerRequest.get(
        `${BASE_URL}/browser/objects/new?type=${encodeURIComponent(`${ZK}PermanentNote`)}&prefill=${encodeURIComponent(JSON.stringify({ [`${ZK}sequenceId`]: '99.1' }))}`,
      );
      expect(await prefillProbe.text()).toContain('99.1');

      const draggedNodeLoc = treeView.locator(`.zt-node[data-node-iri="${noteIri('4.1b2')}"]`);
      await expect(draggedNodeLoc).toHaveAttribute('data-follows-from', noteIri('4.1b'));

      const forwardReqPromise = ownerPage.waitForRequest(
        (req) => req.url().includes('/api/commands') && req.method() === 'POST',
      );
      await draggedCard.locator('.zt-card-title').dragTo(targetCard);
      const forwardReq = await forwardReqPromise;
      const forwardPayload = forwardReq.postDataJSON();
      expect(Array.isArray(forwardPayload)).toBeTruthy();
      expect(forwardPayload.length).toBe(2);
      expect(forwardPayload[0]).toEqual({
        command: 'object.patch',
        params: {
          iri: noteIri('4.1b2'),
          properties: {
            [`${ZK}sequenceId`]: '4.1a1',
            [`${ZK}followsFrom`]: noteIri('4.1a'),
          },
        },
      });
      expect(forwardPayload[1]).toEqual({
        command: 'object.patch',
        params: {
          iri: noteIri('4.1b2a'),
          properties: {
            [`${ZK}sequenceId`]: '4.1a1a',
          },
        },
      });

      // Tree re-renders with 4.1a1 and 4.1a1a under 4.1a
      await expect(
        treeView.locator(`.zt-node[data-node-iri="${noteIri('4.1a')}"] > .zt-children > .zt-node[data-seq-id="4.1a1"]`),
      ).toBeVisible({ timeout: 10000 });
      await expect(
        treeView.locator(`.zt-node[data-node-iri="${noteIri('4.1b2a')}"][data-seq-id="4.1a1a"]`),
      ).toBeVisible();

      // Verify triplestore: root followsFrom updated, descendant followsFrom untouched
      expect(await queryTriple(noteIri('4.1b2'), `${ZK}sequenceId`)).toEqual(['4.1a1']);
      expect(await queryTriple(noteIri('4.1b2'), `${ZK}followsFrom`)).toEqual([noteIri('4.1a')]);
      expect(await queryTriple(noteIri('4.1b2a'), `${ZK}sequenceId`)).toEqual(['4.1a1a']);
      expect(await queryTriple(noteIri('4.1b2a'), `${ZK}followsFrom`)).toEqual([noteIri('4.1b2')]);

      // Undo via tree Undo button (reverse batch restores original IDs & followsFrom)
      const undoBtn = treeView.locator('[data-testid="zt-undo-btn"]');
      await expect(undoBtn).toBeEnabled({ timeout: 5000 });
      const reverseReqPromise = ownerPage.waitForRequest(
        (req) => req.url().includes('/api/commands') && req.method() === 'POST',
      );
      await undoBtn.click();
      const reverseReq = await reverseReqPromise;
      const reversePayload = reverseReq.postDataJSON();
      expect(reversePayload[0]).toEqual({
        command: 'object.patch',
        params: {
          iri: noteIri('4.1b2'),
          properties: {
            [`${ZK}sequenceId`]: '4.1b2',
            [`${ZK}followsFrom`]: noteIri('4.1b'),
          },
        },
      });

      await expect(
        treeView.locator(`.zt-node[data-node-iri="${noteIri('4.1b')}"] > .zt-children > .zt-node[data-seq-id="4.1b2"]`),
      ).toBeVisible({ timeout: 10000 });
      expect(await queryTriple(noteIri('4.1b2'), `${ZK}sequenceId`)).toEqual(['4.1b2']);
      expect(await queryTriple(noteIri('4.1b2'), `${ZK}followsFrom`)).toEqual([noteIri('4.1b')]);
      expect(await queryTriple(noteIri('4.1b2a'), `${ZK}sequenceId`)).toEqual(['4.1b2a']);

      // ── ZT-14: Quick-create + child and + sibling ──
      await treeView.locator('[data-testid="zt-expand-all-btn"]').click();
      const card41b = treeView.locator(`.zt-card[data-iri="${noteIri('4.1b')}"]`);
      await card41b.hover();
      await card41b.locator('[data-testid="zt-quick-child"]').click();

      const childForm = ownerPage.locator('[data-testid="object-form"]').last();
      await expect(childForm).toBeVisible({ timeout: 10000 });
      await expect(childForm.locator(`input[name="${ZK}sequenceId"]`)).toHaveValue('4.1b3');
      await expect(childForm.locator(`input[name="${ZK}followsFrom[]"]`)).toHaveValue(noteIri('4.1b'));
      await expect(childForm.locator('.reference-search[data-field-id$="followsFrom"]')).toHaveValue(`ZT2 Branch B ${suffix}`);

      // Switch back to tree tab and test + sibling on 4.1b -> 4.1c with followsFrom = 4.1
      await ownerPage.evaluate(
        ({ specIri, label, renderer }) => (window as any).SemPKM?.openViewTab?.(specIri, label, renderer),
        { specIri: trainsSpec.spec_iri, label: trainsSpec.label, renderer: trainsSpec.renderer_type },
      );
      await expect(treeView).toBeVisible({ timeout: 10000 });
      await card41b.hover();
      await card41b.locator('[data-testid="zt-quick-sibling"]').click();

      const sibForm = ownerPage.locator('[data-testid="object-form"]').last();
      await expect(sibForm).toBeVisible({ timeout: 10000 });
      await expect(sibForm.locator(`input[name="${ZK}sequenceId"]`)).toHaveValue('4.1c');
      await expect(sibForm.locator(`input[name="${ZK}followsFrom[]"]`)).toHaveValue(noteIri('4.1'));
      await expect(sibForm.locator('.reference-search[data-field-id$="followsFrom"]')).toHaveValue(`ZT2 Sub 4.1 ${suffix}`);

      // Submit the + sibling form and capture created IRI for cleanup
      const quickTitle = `ZT2 Quick Sibling ${suffix}`;
      await sibForm.locator('input[name="http://purl.org/dc/terms/title"]').fill(quickTitle);
      await sibForm.locator('[data-testid="save-button"]').click();
      const createdTab = ownerPage.locator('.object-tab').last();
      await expect(createdTab).toBeVisible({ timeout: 10000 });
      const quickIri = await createdTab.getAttribute('data-object-iri');
      if (quickIri) createdIris.push(quickIri);

      // ── ZT-15: SHACL-AF chain/ID disagreement lint warning ──
      await ownerPage.evaluate(
        ({ iri, title }) => (window as any).SemPKM?.openTab?.(iri, title, 'read'),
        { iri: noteIri('conflict'), title: `ZT2 Conflict Note ${suffix}` },
      );
      await expect(
        ownerPage.locator(`.object-tab[data-object-iri="${noteIri('conflict')}"]`),
      ).toBeVisible({ timeout: 10000 });

      // Ensure Lint details section is expanded and poll until async validation completes
      await ownerPage.evaluate(() => {
        const det = document.querySelector('details.right-section[data-panel-name="lint"]') as HTMLDetailsElement | null;
        if (det) det.open = true;
      });
      await expect(async () => {
        await ownerPage.evaluate(
          (iri) => (window as any).SemPKM?.refreshRightPaneSection?.(iri, 'lint'),
          noteIri('conflict'),
        );
        const txt = await ownerPage.locator('#lint-content').innerText();
        expect(txt).toContain('Follows-from link disagrees with the parent derived from Sequence ID.');
      }).toPass({ timeout: 25000, intervals: [500, 1000, 1500] });

      // Fix followsFrom to match derived parent (4.2) -> warning clears
      const fixResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.patch',
          params: {
            iri: noteIri('conflict'),
            properties: {
              [`${ZK}followsFrom`]: noteIri('4.2'),
            },
          },
        },
      });
      expect(fixResp.ok()).toBeTruthy();

      await expect(async () => {
        await ownerPage.evaluate(
          (iri) => (window as any).SemPKM?.refreshRightPaneSection?.(iri, 'lint'),
          noteIri('conflict'),
        );
        const txt = await ownerPage.locator('#lint-content').innerText();
        expect(txt).not.toContain('Follows-from link disagrees with the parent derived from Sequence ID.');
      }).toPass({ timeout: 25000, intervals: [500, 1000, 1500] });

      const cspViolations2 = await ownerPage.evaluate(() => (window as any).__zt2CspViolations || []);
      expect(cspViolations2).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      await cleanupTestIris(ownerRequest, createdIris, 'Clean up Zettel Tree Phase 2 E2E fixtures');
    }
  });
});
