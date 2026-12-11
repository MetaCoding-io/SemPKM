/**
 * Wave 14 Adaptive UI Phase 1 E2E Tests (GH #135)
 *
 * Verifies against the live isolated Slot 1 stack (http://localhost:4010):
 * 1. Storyboard 1: Elective Suggestion Strip in #right-content (Why? evidence,
 *    dashed-amber Dockview Preview without moving existing layout, Dismiss persisted
 *    across reload).
 * 2. Storyboard 2: Ask, approve, keep via Copilot View Designer (plain-language
 *    reading, "Group by company instead", missing-OPTIONAL-join gap + "Include them",
 *    dashed-amber Dockview preview, Keep with actor="ai_copilot" + dashboard pin).
 * 3. Storyboard 6: Honest fallback — underspecified "a board for my reading" ->
 *    outcome="clarify" with generic table + SHACL chips -> kanban; missing property
 *    "timeline by date finished" -> outcome="refusal_with_schema_diff" +
 *    approve-schema-diff -> timeline empty state.
 * 4. Strict CSP compliance: zero securitypolicyviolation events across all flows.
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

test.describe('Adaptive UI Phase 1: On-Request Views, Honest Fallback & Suggestion Strip', () => {
  test('Storyboards 1, 2, and 6 end-to-end with zero CSP violations', async ({
    ownerRequest,
    ownerPage,
  }) => {
    const tag = Date.now();

    // Ensure at least one fresh suggestion exists even if a prior run left seed suggestions dismissed
    const initialSugResp = await ownerRequest.get(`${BASE_URL}/api/adaptive/suggestions`);
    expect(initialSugResp.status()).toBe(200);
    const initialSugData = await initialSugResp.json();
    if (!initialSugData.suggestion) {
      const createCmd = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.create',
          params: {
            type: 'urn:sempkm:model:basic-pkm:Task',
            properties: {
              'http://purl.org/dc/terms/title': `Adaptive E2E Task ${tag}`,
              'urn:sempkm:model:basic-pkm:taskStatus': 'todo',
              'urn:sempkm:model:basic-pkm:priority': 'high',
            },
          },
        },
      });
      expect(createCmd.status()).toBe(200);
    }

    // Create a clean dashboard to test pinning in Storyboard 2
    const dashResp = await ownerRequest.post(`${BASE_URL}/api/dashboard`, {
      data: {
        name: `Adaptive Phase1 Pin Target ${tag}`,
        description: 'E2E pin target',
        layout: 'gridstack',
        blocks: [],
      },
    });
    expect(dashResp.status()).toBe(201);
    const pinDash = await dashResp.json();
    let dismissedSuggestionId: string | null = null;

    try {

    // Attach strict CSP violation listener
    await ownerPage.addInitScript(() => {
      (window as any).__cspViolations = [];
      document.addEventListener('securitypolicyviolation', (e: SecurityPolicyViolationEvent) => {
        (window as any).__cspViolations.push({
          directive: e.violatedDirective,
          blockedURI: e.blockedURI,
          sourceFile: e.sourceFile,
        });
      });
    });

    // -----------------------------------------------------------------------
    // 1. Storyboard 1: Elective Suggestion Strip in #right-content
    // -----------------------------------------------------------------------
    await ownerPage.goto(`${BASE_URL}/browser/`);
    await waitForWorkspace(ownerPage);
    await waitForIdle(ownerPage);

    const suggestionCard = ownerPage.locator('[data-testid="adaptive-suggestion-card"]');
    await expect(suggestionCard).toBeVisible({ timeout: 15000 });
    const suggestionId = await suggestionCard.getAttribute('data-suggestion-id');
    expect(suggestionId).toBeTruthy();

    // Verify existing right-pane-dynamic was not removed/replaced
    await expect(ownerPage.locator('#right-pane-dynamic')).toBeAttached();

    // Expand Why? evidence disclosure
    await ownerPage.locator('[data-testid="suggestion-why-btn"]').click();
    const evidenceBox = ownerPage.locator('[data-testid="suggestion-evidence"]');
    await expect(evidenceBox).toBeVisible();
    await expect(evidenceBox.locator('li').first()).toBeVisible();

    // Open dashed-amber Dockview Preview tab from Suggestion Strip
    await ownerPage.locator('[data-testid="suggestion-preview-btn"]').click();
    await expect(ownerPage.locator('[data-testid="adaptive-preview-shell"]').first()).toBeVisible({
      timeout: 15000,
    });
    await expect(ownerPage.locator('.dv-tab.adaptive-preview-tab').first()).toBeVisible({
      timeout: 5000,
    });

    // Dismiss suggestion & confirm persistence across page reload
    dismissedSuggestionId = suggestionId;
    await ownerPage.locator('[data-testid="suggestion-dismiss-btn"]').click();
    await expect(suggestionCard).toBeHidden({ timeout: 10000 });

    await ownerPage.reload();
    await waitForWorkspace(ownerPage);
    await waitForIdle(ownerPage);
    await ownerPage.waitForTimeout(600);
    await expect(ownerPage.locator(`[data-suggestion-id="${suggestionId}"]`)).toHaveCount(0);

    // -----------------------------------------------------------------------
    // 2. Storyboard 2: Ask, approve, keep via Copilot View Designer
    // -----------------------------------------------------------------------
    await ownerPage.evaluate(() => {
      const panel = document.getElementById('bottom-panel');
      if (panel && panel.getBoundingClientRect().height < 10) {
        (window as any).SemPKM.toggleBottomPanel();
      }
    });
    await ownerPage.locator('#panel-tab-bar button[data-panel="ai-copilot"]').click();
    await ownerPage.waitForSelector('#copilot-container', { state: 'visible', timeout: 15000 });

    // Enable Model-Backed View Designer mode (works with or without external LLM key)
    const enableViewBtn = ownerPage.locator('[data-testid="copilot-enable-view-mode-btn"]');
    const designViewToggle = ownerPage.locator('[data-testid="copilot-design-view-btn"]');
    await expect(enableViewBtn.or(designViewToggle).first()).toBeVisible({ timeout: 10000 });
    if (await enableViewBtn.isVisible().catch(() => false)) {
      await enableViewBtn.click();
    } else {
      await designViewToggle.click();
    }

    const copilotInput = ownerPage.locator('#copilot-input');
    const copilotSend = ownerPage.locator('#copilot-send-btn');

    await copilotInput.fill("Show me people I haven't contacted in 60 days, as cards");
    await copilotSend.click();

    const firstProposalCard = ownerPage.locator('[data-testid="copilot-view-proposal-card"]').last();
    await expect(firstProposalCard).toBeVisible({ timeout: 15000 });
    await expect(firstProposalCard.locator('[data-testid="copilot-view-reading"]')).toContainText(
      'Contact',
    );
    // Semantic gap detector flags missing OPTIONAL join (Marcus Cole has 0 interactions)
    await expect(firstProposalCard.locator('[data-testid="copilot-view-gap"]')).toBeVisible();
    await expect(firstProposalCard.locator('[data-testid="copilot-include-them-btn"]')).toBeVisible();

    // Iterative refinement: "Group by company instead"
    await firstProposalCard.locator('[data-testid="copilot-refine-input"]').fill('Group by company instead');
    await firstProposalCard.locator('[data-testid="copilot-refine-btn"]').click();
    await expect(firstProposalCard).toContainText('grouped by company', { timeout: 10000 });

    // Click "Include them" to apply OPTIONAL rewrite
    await firstProposalCard.locator('[data-testid="copilot-include-them-btn"]').click();
    await expect(firstProposalCard.locator('[data-testid="copilot-view-gap"]')).toHaveCount(0, {
      timeout: 10000,
    });
    await expect(firstProposalCard).toContainText('4 matching item(s)');

    // Open dashed-amber Dockview preview tab and Keep + pin to dashboard
    await firstProposalCard.locator('[data-testid="copilot-preview-view-btn"]').click();
    const previewShell = ownerPage.locator('[data-testid="adaptive-preview-shell"]').last();
    await expect(previewShell).toBeVisible({ timeout: 15000 });
    await expect(previewShell.locator('[data-testid="adaptive-preview-groups"]')).toBeVisible();
    await expect(previewShell.locator('[data-testid="adaptive-preview-groups"]')).toContainText('Acme Corp');

    const keptLabel = `Stale Contacts ${tag}`;
    await previewShell.locator('[data-testid="adaptive-keep-name-input"]').fill(keptLabel);
    await previewShell.locator('[data-testid="adaptive-pin-dashboard-select"]').selectOption(pinDash.id);
    await previewShell.locator('[data-testid="adaptive-keep-btn"]').click();

    await expect(previewShell.locator('[data-testid="adaptive-preview-status"]')).toContainText(
      'Kept',
      { timeout: 10000 },
    );
    const keptLink = previewShell.locator('[data-testid="adaptive-open-kept-link"]');
    await expect(keptLink).toBeVisible();

    // Verify provenance (actor="ai_copilot") & dashboard view-embed pin via API
    const histResp = await ownerRequest.get(`${BASE_URL}/api/adaptive/history`);
    expect(histResp.status()).toBe(200);
    const histData = await histResp.json();
    const keptRecord = histData.find(
      (r: any) => r.actor === 'ai_copilot' && r.spec_kind === 'view_spec' && r.reason.includes(keptLabel),
    );
    expect(keptRecord).toBeTruthy();

    const dashRdfResp = await ownerRequest.get(`${BASE_URL}/api/dashboards/${pinDash.id}/rdf?format=json-ld`);
    expect(dashRdfResp.status()).toBe(200);
    const dashRdfText = await dashRdfResp.text();
    expect(dashRdfText).toContain('view-embed');
    expect(dashRdfText).toContain(keptRecord.spec_id);

    // -----------------------------------------------------------------------
    // 3. Storyboard 6: Honest Fallback (clarify -> kanban; refusal + schema diff)
    // -----------------------------------------------------------------------
    await copilotInput.fill('a board for my reading');
    await copilotSend.click();

    const clarifyCard = ownerPage.locator('[data-testid="copilot-view-proposal-card"]').last();
    await expect(clarifyCard).toBeVisible({ timeout: 15000 });
    await expect(clarifyCard).toHaveAttribute('data-outcome', 'clarify');
    await expect(clarifyCard.locator('[data-testid="copilot-clarify-table-btn"]')).toBeVisible();
    const clarifyChips = clarifyCard.locator('[data-testid="copilot-clarify-chip"]');
    expect(await clarifyChips.count()).toBeGreaterThanOrEqual(1);

    // Click first SHACL clarifying chip -> produces validated kanban ViewSpec proposal
    await clarifyChips.first().click();
    await expect(clarifyCard).toHaveAttribute('data-outcome', 'proposal', { timeout: 10000 });
    await expect(clarifyCard).toContainText('kanban');

    // Request a non-existent property -> refusal_with_schema_diff
    await copilotInput.fill('now a timeline of my reading by date finished');
    await copilotSend.click();

    const refusalCard = ownerPage.locator('[data-testid="copilot-view-proposal-card"]').last();
    await expect(refusalCard).toBeVisible({ timeout: 15000 });
    await expect(refusalCard).toHaveAttribute('data-outcome', 'refusal_with_schema_diff');
    const diffPre = refusalCard.locator('[data-testid="copilot-schema-diff-pre"]');
    await expect(diffPre).toBeVisible();
    await expect(diffPre).toContainText('owl:DatatypeProperty');
    await expect(diffPre).toContainText('sh:property');

    // Approve schema change -> creates user-types property + ProvenanceService undo record
    await refusalCard.locator('[data-testid="copilot-approve-schema-btn"]').click();
    await expect(refusalCard).toHaveAttribute('data-outcome', 'proposal', { timeout: 15000 });
    await expect(refusalCard).toContainText('timeline');

    // Verify 0 CSP violations occurred across the entire run
    const violations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
    expect(violations).toEqual([]);
    } finally {
      if (dismissedSuggestionId) {
        await ownerRequest
          .delete(`${BASE_URL}/api/adaptive/suggestions/${encodeURIComponent(dismissedSuggestionId)}/dismiss`)
          .catch(() => {});
      }
      await ownerRequest.delete(`${BASE_URL}/api/dashboard/${pinDash.id}`).catch(() => {});
    }
  });
});
