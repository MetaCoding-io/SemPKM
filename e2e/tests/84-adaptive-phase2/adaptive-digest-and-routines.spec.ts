/**
 * Wave 15 Adaptive UI Phase 2 E2E Tests (GH #139)
 *
 * Verifies against the live isolated Slot 1 stack (http://localhost:4010):
 * 1. Storyboard 4 (Weekly Sunday Digest):
 *    - Unobtrusive Digest badge inside #context-indicator opens Weekly Digest in Dockview
 *    - Proposals (add-block, demote-block with "It stays reachable under Everything",
 *      add-stat-block with stat-card) all default to Off (unchecked checkboxes)
 *    - Selective Apply stamps ProvenanceService (actor="ai_sunday_digest")
 *    - Demoted view remains reachable under /browser/everything
 *    - Workspace History 1-click Revert restores prior dashboard blocks
 * 2. Storyboard 5 (Mined Routine-to-Workflow & BPMN 2.0 / SemanticSeams Export):
 *    - Classical sitting segmentation (>30m gaps) mines 2-5 step sequence with support >= 3
 *    - Inline <svg> process diagram preview renders cleanly
 *    - Accepting creates persisted WorkflowSpec stamped in ProvenanceService
 *    - /api/adaptive/workflows/{id}/export-bpmn returns valid BPMN 2.0 XML & Turtle
 *      with seam:completedOn attributes
 * 3. Strict CSP compliance: zero securitypolicyviolation events across all flows.
 */
import { execFileSync } from 'child_process';
import path from 'path';
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { waitForWorkspace, waitForIdle } from '../../helpers/wait-for';

const REPO_ROOT = path.resolve(__dirname, '../../..');
const COMPOSE_FILE = process.env.TEST_COMPOSE_FILE || 'docker-compose.agent.yml';
const COMPOSE_PROJECT = process.env.COMPOSE_PROJECT_NAME || '';

function runApiPython(script: string, args: string[] = []): string {
  const composeArgs = [];
  if (COMPOSE_PROJECT) {
    composeArgs.push('-p', COMPOSE_PROJECT);
  }
  composeArgs.push('-f', COMPOSE_FILE, 'exec', '-T', 'api', 'python3', '-c', script, ...args);
  return execFileSync('docker', ['compose', ...composeArgs], {
    cwd: REPO_ROOT,
    encoding: 'utf-8',
    timeout: 20000,
  });
}

test.describe('Adaptive UI Phase 2: Weekly Digest, Routine Mining & BPMN Export', () => {
  test('Storyboards 4 and 5 end-to-end with zero CSP violations', async ({
    ownerRequest,
    ownerPage,
  }) => {
    const tag = Date.now();

    // 1. Identify current owner user_id and real installed views
    const meResp = await ownerRequest.get(`${BASE_URL}/api/auth/me`);
    expect(meResp.status()).toBe(200);
    const meData = await meResp.json();
    const userId: string = meData.user_id;

    const everythingResp = await ownerRequest.get(`${BASE_URL}/api/adaptive/everything`);
    expect(everythingResp.status()).toBe(200);
    const everythingData = await everythingResp.json();
    const modelViews = (everythingData.views || []).filter(
      (v: any) => v.id && !String(v.id).startsWith('urn:sempkm:view:generic-'),
    );
    expect(modelViews.length).toBeGreaterThanOrEqual(3);
    const staleView = modelViews[0];
    const frequentView = modelViews[1];
    const thirdView = modelViews[2];

    // 2. Create a clean target dashboard with staleView embedded
    const dashResp = await ownerRequest.post(`${BASE_URL}/api/dashboard`, {
      data: {
        name: `Digest E2E Home ${tag}`,
        description: 'E2E digest test dashboard',
        layout: 'gridstack',
        blocks: [
          {
            type: 'view-embed',
            config: {
              spec_iri: staleView.id,
              renderer_type: staleView.renderer_type || 'table',
              title: staleView.label || 'Stale View',
            },
            x: 0,
            y: 0,
            w: 6,
            h: 4,
          },
        ],
      },
    });
    expect(dashResp.status()).toBe(201);
    const testDash = await dashResp.json();

    const seededIds: string[] = [];
    let createdWorkflowId: string | null = null;

    try {
      // 3. Seed aged telemetry for demote-block (35d ago) + 3 morning sittings (>30m gaps)
      //    for RoutineMiningService, plus recent opens & queries for add-block / add-stat-block
      const targetClass =
        frequentView.target_class || staleView.target_class || 'http://www.w3.org/2002/07/owl#Thing';
      const statQuery = `SELECT (COUNT(?s) AS ?count) WHERE { ?s a <${targetClass}> }`;

      const seedScript = `
import asyncio, json, sys, uuid
from datetime import datetime, timedelta, timezone
import app.auth.models  # noqa: F401
from app.db.session import async_session_factory
from app.adaptive.models import ViewUsageEvent

uid = uuid.UUID(sys.argv[1])
stale_iri = sys.argv[2]
stale_label = sys.argv[3]
freq_iri = sys.argv[4]
freq_label = sys.argv[5]
freq_rend = sys.argv[6]
stat_query = sys.argv[7]
dash_id = sys.argv[8]
third_iri = sys.argv[9]
third_label = sys.argv[10]
third_rend = sys.argv[11]

async def main():
    now = datetime.now(timezone.utc)
    rows = []
    # Stale block untouched for 35 days -> triggers demote-block
    rows.append(ViewUsageEvent(
        id=uuid.uuid4(), user_id=uid, target_kind="dashboard_block",
        target_id=stale_iri, event_type="open",
        created_at=now - timedelta(days=35),
        metadata_json=json.dumps({"label": stale_label, "dashboard_id": dash_id}),
    ))
    # 4 morning opens for frequentView within last 7 days -> triggers add-block
    for d in range(4):
        ts = (now - timedelta(days=d)).replace(hour=8, minute=15)
        rows.append(ViewUsageEvent(
            id=uuid.uuid4(), user_id=uid, target_kind="view_spec",
            target_id=freq_iri, event_type="open", created_at=ts,
            metadata_json=json.dumps({"label": freq_label, "renderer_type": freq_rend}),
        ))
    # 4 manual query runs -> triggers add-stat-block
    for d in range(4):
        rows.append(ViewUsageEvent(
            id=uuid.uuid4(), user_id=uid, target_kind="view_spec",
            target_id=f"manual-query-{d}", event_type="query",
            created_at=now - timedelta(hours=d * 2 + 1),
            metadata_json=json.dumps({"query": stat_query, "label": "Count stat"}),
        ))
    # 3 distinct sittings separated by 24h (>30 min idle gap) with sequence freq_iri -> third_iri
    for d in (12, 11, 10):
        base = (now - timedelta(days=d)).replace(hour=9, minute=0, second=0, microsecond=0)
        rows.append(ViewUsageEvent(
            id=uuid.uuid4(), user_id=uid, target_kind="view_spec",
            target_id=freq_iri, event_type="open", created_at=base,
            metadata_json=json.dumps({"label": freq_label, "renderer_type": freq_rend}),
        ))
        rows.append(ViewUsageEvent(
            id=uuid.uuid4(), user_id=uid, target_kind="view_spec",
            target_id=third_iri, event_type="open", created_at=base + timedelta(minutes=6),
            metadata_json=json.dumps({"label": third_label, "renderer_type": third_rend}),
        ))
    async with async_session_factory() as s:
        s.add_all(rows)
        await s.commit()
    print(json.dumps([str(r.id) for r in rows]))

asyncio.run(main())
`;
      const out = runApiPython(seedScript, [
        userId,
        staleView.id,
        staleView.label || 'Stale View',
        frequentView.id,
        frequentView.label || 'Frequent View',
        frequentView.renderer_type || 'table',
        statQuery,
        testDash.id,
        thirdView.id,
        thirdView.label || 'Third View',
        thirdView.renderer_type || 'table',
      ]);
      for (const id of JSON.parse(out.trim())) {
        seededIds.push(id);
      }

      // Refresh digest & routines caches via API before loading browser page
      const digRefresh = await ownerRequest.get(`${BASE_URL}/api/adaptive/digest?refresh=true`);
      expect(digRefresh.status()).toBe(200);
      const digData = await digRefresh.json();
      expect(digData.has_unreviewed).toBe(true);
      expect(digData.proposals.length).toBeGreaterThanOrEqual(2);
      for (const p of digData.proposals) {
        expect(p.selected).toBe(false);
      }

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

      // 4. Open workspace and click unobtrusive Digest badge in #context-indicator
      await ownerPage.goto(`${BASE_URL}/browser/`);
      await waitForWorkspace(ownerPage);
      await waitForIdle(ownerPage);

      const digestBadge = ownerPage.locator('[data-testid="adaptive-digest-badge"]');
      await expect(digestBadge).toBeVisible({ timeout: 15000 });
      await digestBadge.click();

      const digestPage = ownerPage.locator('[data-testid="adaptive-digest-page"]');
      await expect(digestPage).toBeVisible({ timeout: 15000 });

      // All proposal checkboxes default to unchecked (Off)
      const checkboxes = digestPage.locator('[data-testid="digest-proposal-checkbox"]');
      const cbCount = await checkboxes.count();
      expect(cbCount).toBeGreaterThanOrEqual(2);
      for (let i = 0; i < cbCount; i++) {
        await expect(checkboxes.nth(i)).not.toBeChecked();
      }

      // Demote card explicitly states "It stays reachable under Everything"
      const demoteCard = digestPage.locator(
        '[data-testid="digest-proposal-card"][data-action-type="demote-block"]',
      ).first();
      await expect(demoteCard).toBeVisible();
      await expect(demoteCard).toContainText('It stays reachable under Everything');

      const statCard = digestPage.locator(
        '[data-testid="digest-proposal-card"][data-action-type="add-stat-block"]',
      ).first();
      await expect(statCard).toBeVisible();

      // Toggle ONLY demote-block and add-stat-block ON, then Apply
      await demoteCard.locator('[data-testid="digest-proposal-checkbox"]').check();
      await expect(demoteCard.locator('[data-testid="digest-proposal-state"]')).toContainText('Accept');
      await statCard.locator('[data-testid="digest-proposal-checkbox"]').check();
      await expect(statCard.locator('[data-testid="digest-proposal-state"]')).toContainText('Accept');

      const [applyResponse] = await Promise.all([
        ownerPage.waitForResponse(
          (r) => r.url().includes('/api/adaptive/digest/apply') && r.request().method() === 'POST',
        ),
        digestPage.locator('[data-testid="digest-apply-btn"]').click(),
      ]);
      expect(applyResponse.status()).toBe(200);
      await expect(demoteCard.locator('[data-testid="digest-proposal-state"]')).toContainText(
        'Applied',
        { timeout: 10000 },
      );

      // Verify provenance stamped with actor="ai_sunday_digest"
      const histResp = await ownerRequest.get(`${BASE_URL}/api/adaptive/history`);
      expect(histResp.status()).toBe(200);
      const histRecords = await histResp.json();
      const digestRecs = histRecords.filter((r: any) => r.actor === 'ai_sunday_digest');
      expect(digestRecs.length).toBeGreaterThanOrEqual(2);

      // Verify demoted view remains reachable under /browser/everything
      const evPageResp = await ownerPage.goto(`${BASE_URL}/browser/everything`);
      expect(evPageResp?.status()).toBe(200);
      await expect(ownerPage.locator('body')).toContainText(staleView.label || staleView.id);

      // 5. One-click Revert in Workspace History restores prior dashboard blocks
      await ownerPage.goto(`${BASE_URL}/browser/workspace-history`);
      const demoteHist = digestRecs.find((r: any) => String(r.reason).includes('Hide'));
      expect(demoteHist).toBeTruthy();
      const revertBtn = ownerPage.locator(`[data-testid="revert-btn-${demoteHist.id}"]`);
      await expect(revertBtn).toBeVisible({ timeout: 10000 });
      await revertBtn.click();
      await expect(ownerPage.locator('[data-testid="history-status"]')).toContainText('Reverted', {
        timeout: 10000,
      });

      // 6. Storyboard 5: Mined Routine Preview, Accept -> Workflow, BPMN 2.0 Export
      await ownerPage.goto(`${BASE_URL}/browser/adaptive/digest`);
      const routineCard = ownerPage.locator('[data-testid="mined-routine-card"]').first();
      await expect(routineCard).toBeVisible({ timeout: 15000 });
      await expect(routineCard.locator('[data-testid="routine-svg-preview"] svg')).toBeVisible();

      // Open dedicated routine preview page
      await routineCard.locator('[data-testid="routine-preview-btn"]').click();
      const routinePreview = ownerPage.locator('[data-testid="adaptive-routine-preview"]');
      await expect(routinePreview).toBeVisible({ timeout: 15000 });
      await expect(routinePreview.locator('[data-testid="routine-svg-preview"] svg')).toBeVisible();

      // Accept routine -> creates WorkflowSpec & reloads to show "In your workflows" + BPMN Export
      await routinePreview.locator('[data-testid="routine-accept-btn"]').click();
      await expect(routinePreview.locator('[data-testid="routine-preview-status"]')).toContainText(
        'In your workflows',
        { timeout: 10000 },
      );

      const bpmnLink = routinePreview.locator('[data-testid="workflow-export-bpmn-link"]');
      await expect(bpmnLink).toBeVisible();
      const bpmnHref = await bpmnLink.getAttribute('href');
      expect(bpmnHref).toBeTruthy();
      const wfMatch = bpmnHref!.match(/workflows\/([^/]+)\/export-bpmn/);
      createdWorkflowId = wfMatch ? wfMatch[1] : null;
      expect(createdWorkflowId).toBeTruthy();

      const bpmnResp = await ownerRequest.get(`${BASE_URL}${bpmnHref}`);
      expect(bpmnResp.status()).toBe(200);
      const bpmnXml = await bpmnResp.text();
      expect(bpmnXml).toContain('bpmn:definitions');
      expect(bpmnXml).toContain('bpmn:process');
      expect(bpmnXml).toContain('bpmn:startEvent');
      expect(bpmnXml).toContain('bpmn:userTask');
      expect(bpmnXml).toContain('bpmn:sequenceFlow');
      expect(bpmnXml).toContain('bpmn:endEvent');
      expect(bpmnXml).toContain('seam:completedOn=');

      const ttlResp = await ownerRequest.get(
        `${BASE_URL}/api/adaptive/workflows/${createdWorkflowId}/export-bpmn?format=turtle`,
      );
      expect(ttlResp.status()).toBe(200);
      const ttlText = await ttlResp.text();
      expect(ttlText).toContain('seam:completedOn');

      // Verify zero CSP violations occurred
      const violations = await ownerPage.evaluate(() => (window as any).__cspViolations || []);
      expect(violations).toEqual([]);
    } finally {
      // Cleanup created dashboard, workflow, and seeded telemetry/settings
      await ownerRequest.delete(`${BASE_URL}/api/dashboard/${testDash.id}`).catch(() => {});
      if (createdWorkflowId) {
        await ownerRequest.delete(`${BASE_URL}/api/workflow/${createdWorkflowId}`).catch(() => {});
      }
      if (seededIds.length > 0) {
        const cleanupScript = `
import asyncio, json, sys, uuid
from sqlalchemy import delete
import app.auth.models  # noqa: F401
from app.db.session import async_session_factory
from app.adaptive.models import ViewUsageEvent
from app.auth.models import UserSetting

uid = uuid.UUID(sys.argv[1])
ids = [uuid.UUID(x) for x in json.loads(sys.argv[2])]

async def main():
    async with async_session_factory() as s:
        await s.execute(delete(ViewUsageEvent).where(ViewUsageEvent.id.in_(ids)))
        await s.execute(delete(UserSetting).where(
            UserSetting.user_id == uid,
            UserSetting.key.in_([
                "adaptive.digest.state",
                "adaptive.digest.dismissed",
                "adaptive.digest.applied",
                "adaptive.routines.dismissed",
                "adaptive.routines.accepted",
            ])
        ))
        await s.commit()

asyncio.run(main())
`;
        try {
          runApiPython(cleanupScript, [userId, JSON.stringify(seededIds)]);
        } catch {
          // ignore cleanup failures
        }
      }
    }
  });
});
