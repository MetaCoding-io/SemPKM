/**
 * Semantic Agents Phase 0.5 E2E Tests (GH #116):
 * - Immutable payload + precondition-hash command approval substrate (/api/commands/approvals)
 * - Recorded schema-constrained LLMActivity layer & deterministic replay (/api/ai/activities)
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';
import { request as pwRequest } from '@playwright/test';

const BPKM_TASK = 'urn:sempkm:model:basic-pkm:Task';
const BPKM_STATUS = 'urn:sempkm:model:basic-pkm:taskStatus';
const BPKM_PRIORITY = 'urn:sempkm:model:basic-pkm:priority';
const DCTERMS_TITLE = 'http://purl.org/dc/terms/title';

test.describe('Agents Phase 0.5: Approvals & LLMActivity (GH #116)', () => {
  test('enforces immutable payload hash, stale precondition 409, and autonomous_reversible undo metadata', async ({
    ownerRequest,
  }) => {
    const suffix = `${Date.now()}`;

    // 1. Seed a target bpkm:Task via Command API
    const createTaskResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
      data: {
        command: 'object.create',
        params: {
          type: BPKM_TASK,
          slug: `phase05-task-${suffix}`,
          properties: {
            [DCTERMS_TITLE]: `Phase 0.5 E2E Task ${suffix}`,
            [BPKM_STATUS]: 'todo',
            [BPKM_PRIORITY]: 'medium',
          },
        },
      },
    });
    expect(createTaskResp.status()).toBe(200);
    const taskIri: string = (await createTaskResp.json()).results[0].iri;

    // 2. Register an agent principal and SHACL-constrained reversible grant
    const principalResp = await ownerRequest.post(
      `${BASE_URL}/api/commands/grants/principals`,
      {
        data: {
          agent_iri: `urn:sempkm:agent:e2e-p05-${suffix}`,
          name: `Phase 0.5 Agent ${suffix}`,
          principal_type: 'agent',
        },
      },
    );
    expect(principalResp.status()).toBe(201);
    const principalData = await principalResp.json();
    const agentToken: string = principalData.token;
    const principalId: string = principalData.id;

    const grantResp = await ownerRequest.post(`${BASE_URL}/api/commands/grants`, {
      data: {
        principal_id: principalId,
        name: `Phase 0.5 Task Grant ${suffix}`,
        allowed_commands: ['object.patch'],
        allowed_target_classes: [BPKM_TASK],
        permitted_predicates: [BPKM_STATUS, BPKM_PRIORITY],
        effect_class: 'reversible',
        max_budget: 5,
      },
    });
    expect(grantResp.status()).toBe(201);

    const agentCtx = await pwRequest.newContext({
      baseURL: BASE_URL,
      extraHTTPHeaders: { Authorization: `Bearer ${agentToken}` },
    });

    try {
      // 3. Agent proposes an approval_required patch
      const propResp = await agentCtx.post(`${BASE_URL}/api/commands/approvals`, {
        data: {
          commands: [
            {
              command: 'object.patch',
              params: {
                iri: taskIri,
                properties: { [BPKM_STATUS]: 'done' },
              },
            },
          ],
          behavior_iri: 'urn:sempkm:behavior:e2e-triage',
          run_id: `e2e-run-${suffix}`,
          run_version: '1.0.0',
          autonomy_level: 'approval_required',
          max_executions: 1,
          expires_in_seconds: 3600,
        },
      });
      expect(propResp.status()).toBe(201);
      const approval = await propResp.json();
      expect(approval.status).toBe('pending');
      expect(approval.payload_hash).toHaveLength(64);
      expect(approval.precondition_hash).toHaveLength(64);
      expect(approval.precondition_sequence).toBeGreaterThan(0);
      expect(approval.target_iris).toContain(taskIri);

      // 4. Executing while pending -> 409 approval_required
      const pendingExec = await agentCtx.post(
        `${BASE_URL}/api/commands/approvals/${approval.id}/execute`,
        { data: {} },
      );
      expect(pendingExec.status()).toBe(409);
      expect((await pendingExec.json()).code).toBe('approval_required');

      // 5. Agent cannot self-approve -> 403 Forbidden
      const selfApprove = await agentCtx.post(
        `${BASE_URL}/api/commands/approvals/${approval.id}/approve`,
        { data: {} },
      );
      expect(selfApprove.status()).toBe(403);

      // 6. Owner approves
      const approveResp = await ownerRequest.post(
        `${BASE_URL}/api/commands/approvals/${approval.id}/approve`,
        {
          data: {
            reason: 'Approved in E2E',
            expected_payload_hash: approval.payload_hash,
          },
        },
      );
      expect(approveResp.status()).toBe(200);
      expect((await approveResp.json()).status).toBe('approved');

      // 7. Executing with tampered payload -> 409 payload_hash_mismatch
      const tamperedExec = await agentCtx.post(
        `${BASE_URL}/api/commands/approvals/${approval.id}/execute`,
        {
          data: {
            commands: [
              {
                command: 'object.patch',
                params: {
                  iri: taskIri,
                  properties: { [BPKM_STATUS]: 'cancelled' },
                },
              },
            ],
          },
        },
      );
      expect(tamperedExec.status()).toBe(409);
      expect((await tamperedExec.json()).code).toBe('payload_hash_mismatch');

      // 8. Execute with exact payload -> 200 OK
      const execResp = await agentCtx.post(
        `${BASE_URL}/api/commands/approvals/${approval.id}/execute`,
        { data: { expected_payload_hash: approval.payload_hash } },
      );
      expect(execResp.status()).toBe(200);
      const execData = await execResp.json();
      expect(execData.event_iri).toMatch(/^urn:sempkm:event:/);
      expect(execData.approval.status).toBe('executed');
      expect(execData.approval.execution_count).toBe(1);
      expect(execData.undo_metadata.reversible).toBe(true);

      // 9. Re-executing exhausted approval -> 409 approval_exhausted
      const exhaustedExec = await agentCtx.post(
        `${BASE_URL}/api/commands/approvals/${approval.id}/execute`,
        { data: {} },
      );
      expect(exhaustedExec.status()).toBe(409);
      expect((await exhaustedExec.json()).code).toBe('approval_exhausted');

      // 10. Stale precondition detection: propose, mutate target directly, execute -> 409 stale_precondition
      const stalePropResp = await agentCtx.post(`${BASE_URL}/api/commands/approvals`, {
        data: {
          commands: [
            {
              command: 'object.patch',
              params: {
                iri: taskIri,
                properties: { [BPKM_PRIORITY]: 'critical' },
              },
            },
          ],
          autonomy_level: 'autonomous_reversible',
        },
      });
      expect(stalePropResp.status()).toBe(201);
      const staleProp = await stalePropResp.json();

      // Mutate target task outside the approval
      const mutateResp = await ownerRequest.post(`${BASE_URL}/api/commands`, {
        data: {
          command: 'object.patch',
          params: {
            iri: taskIri,
            properties: { [BPKM_PRIORITY]: 'low' },
          },
        },
      });
      expect(mutateResp.status()).toBe(200);

      const staleExec = await agentCtx.post(
        `${BASE_URL}/api/commands/approvals/${staleProp.id}/execute`,
        { data: {} },
      );
      expect(staleExec.status()).toBe(409);
      const staleErr = await staleExec.json();
      expect(staleErr.code).toBe('stale_precondition');
      expect(staleErr.mutated_iris).toContain(taskIri);

      // 11. Autonomous reversible action executes without prior human approval and emits undo metadata
      const autoPropResp = await agentCtx.post(`${BASE_URL}/api/commands/approvals`, {
        data: {
          commands: [
            {
              command: 'object.patch',
              params: {
                iri: taskIri,
                properties: { [BPKM_PRIORITY]: 'high' },
              },
            },
          ],
          behavior_iri: 'urn:sempkm:behavior:e2e-auto',
          run_id: `e2e-auto-${suffix}`,
          run_version: '1.0.0',
          autonomy_level: 'autonomous_reversible',
        },
      });
      expect(autoPropResp.status()).toBe(201);
      const autoProp = await autoPropResp.json();

      const autoExecResp = await agentCtx.post(
        `${BASE_URL}/api/commands/approvals/${autoProp.id}/execute`,
        { data: {} },
      );
      expect(autoExecResp.status()).toBe(200);
      const autoExec = await autoExecResp.json();
      expect(autoExec.undo_metadata.reversible).toBe(true);
      expect(autoExec.undo_metadata.autonomy_level).toBe('autonomous_reversible');
      expect(autoExec.undo_metadata.undo_endpoint).toContain('/undo');

      // Inspect list & detail
      const listResp = await ownerRequest.get(
        `${BASE_URL}/api/commands/approvals?run_id=e2e-run-${suffix}`,
      );
      expect(listResp.status()).toBe(200);
      const listed = await listResp.json();
      expect(listed.some((item: any) => item.id === approval.id)).toBe(true);
    } finally {
      await agentCtx.dispose();
      await ownerRequest.delete(
        `${BASE_URL}/api/commands/grants/principals/${principalId}`,
      );
    }
  });

  test('executes schema-constrained LLMActivity against mock-llm, replays deterministically without LLM, and refuses invalid schemas', async ({
    ownerRequest,
  }) => {
    const suffix = `${Date.now()}`;
    const runId = `e2e-llm-run-${suffix}`;

    const setLlmConfig = async (baseUrl: string, model: string, apiKey: string) => {
      await ownerRequest.put(`${BASE_URL}/browser/llm/config`, {
        data: { field: 'api_base_url', value: baseUrl },
      });
      await ownerRequest.put(`${BASE_URL}/browser/llm/config`, {
        data: { field: 'default_model', value: model },
      });
      if (apiKey) {
        await ownerRequest.put(`${BASE_URL}/browser/llm/config`, {
          data: { field: 'api_key', value: apiKey },
        });
      }
    };

    await setLlmConfig('http://mock-llm:8080', 'test-model', 'sk-e2e-secret-9999');

    try {
      const claimsSchema = {
        type: 'object',
        required: ['claims'],
        additionalProperties: false,
        properties: {
          claims: {
            type: 'array',
            minItems: 1,
            items: {
              type: 'object',
              required: ['text', 'confidence', 'type'],
              properties: {
                text: { type: 'string', minLength: 3 },
                confidence: {
                  type: 'string',
                  enum: ['established', 'likely', 'possible', 'speculative'],
                },
                type: {
                  type: 'string',
                  enum: ['factual', 'statistical', 'analytical', 'causal', 'predictive'],
                },
              },
            },
          },
        },
      };

      // 1. Execute schema-constrained LLMActivity (mock-llm matches "extract" -> CLAIMS_RESPONSE)
      const execResp = await ownerRequest.post(`${BASE_URL}/api/ai/activities/execute`, {
        data: {
          run_id: runId,
          activity_key: 'extract-claims',
          system_prompt: 'You are a structured claim extractor. Use sk-secret-inline-1234',
          messages: [
            {
              role: 'user',
              content: 'Extract claims from this climate report. Bearer secret_token_abc',
            },
          ],
          response_schema: claimsSchema,
          model: 'test-model',
          max_repair_rounds: 1,
          behavior_iri: 'urn:sempkm:behavior:e2e-claims',
        },
      });
      expect(execResp.status()).toBe(200);
      const act = await execResp.json();
      expect(act.status).toBe('completed');
      expect(act.replayed).toBe(false);
      expect(act.output.claims.length).toBeGreaterThan(0);
      expect(act.input_tokens).toBeGreaterThan(0);
      expect(act.output_tokens).toBeGreaterThan(0);
      expect(act.prov_activity_iri).toMatch(/^urn:sempkm:ops-log:/);
      expect(act.prov_activity.rdf_type).toBe('prov:Activity');

      // Secrets redacted from stored prompt
      const serializedPrompt = JSON.stringify(act.redacted_prompt);
      expect(serializedPrompt).not.toContain('sk-secret-inline-1234');
      expect(serializedPrompt).not.toContain('secret_token_abc');

      // 2. Disable LLM config completely, then prove deterministic replay succeeds without calling LLM
      await ownerRequest.put(`${BASE_URL}/browser/llm/config`, {
        data: { field: 'api_base_url', value: '' },
      });

      const replayOnExec = await ownerRequest.post(
        `${BASE_URL}/api/ai/activities/execute`,
        {
          data: {
            run_id: runId,
            activity_key: 'extract-claims',
            system_prompt: 'You are a structured claim extractor. Use sk-secret-inline-1234',
            messages: [
              {
                role: 'user',
                content: 'Extract claims from this climate report. Bearer secret_token_abc',
              },
            ],
            response_schema: claimsSchema,
            model: 'test-model',
          },
        },
      );
      expect(replayOnExec.status()).toBe(200);
      const replayed1 = await replayOnExec.json();
      expect(replayed1.replayed).toBe(true);
      expect(replayed1.output).toEqual(act.output);

      const replayExplicit = await ownerRequest.post(
        `${BASE_URL}/api/ai/activities/replay`,
        {
          data: {
            run_id: runId,
            activity_key: 'extract-claims',
          },
        },
      );
      expect(replayExplicit.status()).toBe(200);
      expect((await replayExplicit.json()).replayed).toBe(true);

      // 3. Re-enable mock-llm and verify bounded repair exhaustion yields structured refusal
      await ownerRequest.put(`${BASE_URL}/browser/llm/config`, {
        data: { field: 'api_base_url', value: 'http://mock-llm:8080' },
      });

      const refuseResp = await ownerRequest.post(`${BASE_URL}/api/ai/activities/execute`, {
        data: {
          run_id: runId,
          activity_key: 'invalid-output-refusal',
          prompt: 'hello world',
          response_schema: {
            type: 'object',
            required: ['answer'],
            properties: { answer: { type: 'string' } },
          },
          max_repair_rounds: 1,
        },
      });
      expect(refuseResp.status()).toBe(200);
      const refused = await refuseResp.json();
      expect(refused.status).toBe('refused');
      expect(refused.repair_rounds).toBe(1);
      expect(refused.output.refused).toBe(true);
      expect(refused.output.validation_errors.length).toBeGreaterThan(0);

      // 4. Inspect & list endpoints
      const listResp = await ownerRequest.get(
        `${BASE_URL}/api/ai/activities?run_id=${encodeURIComponent(runId)}`,
      );
      expect(listResp.status()).toBe(200);
      const activities = await listResp.json();
      expect(activities.length).toBe(2);

      const detailResp = await ownerRequest.get(
        `${BASE_URL}/api/ai/activities/${act.id}`,
      );
      expect(detailResp.status()).toBe(200);
      expect((await detailResp.json()).activity_key).toBe('extract-claims');
    } finally {
      await setLlmConfig('', '', '');
    }
  });
});
