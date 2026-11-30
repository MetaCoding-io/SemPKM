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

test.describe('Zettel Tree Viewer (GH #64)', () => {
  test('tree render, chain highlight, detail pane, train mode, keyboard nav, responsive & strict CSP', async ({
    ownerPage,
    ownerRequest,
  }) => {
    const createdIris: string[] = [];
    const suffix = Date.now().toString(36);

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
      if (createdIris.length > 0) {
        await ownerRequest.post(`${BASE_URL}/api/commands/bulk`, {
          data: {
            commands: createdIris.map((iri) => ({
              command: 'object.delete',
              params: { iri },
            })),
            summary: 'Clean up Zettel Tree E2E fixtures',
          },
        }).catch(() => {});
      }
    }
  });
});
