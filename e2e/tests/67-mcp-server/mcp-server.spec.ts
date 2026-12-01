/**
 * MCP Server E2E Tests (Streamable HTTP + SSE + Auth/Scopes + Read-Only SPARQL + Tools)
 *
 * Exercises the live SemPKM stack through nginx (BASE_URL -> FastAPI -> RDF4J):
 *   1. Unauthenticated /api/mcp & /api/mcp/sse -> 401
 *   2. Streamable HTTP JSON-RPC 2.0 lifecycle (initialize, notifications/initialized, tools/list, resources/list)
 *   3. Typed tools end-to-end against real RDF4J triplestore & pyshacl:
 *      list_types, get_type_shape, create_object, get_object, set_body (expected_hash conflict & update),
 *      patch_object, create_edge, traverse_neighbors, search_objects, sparql_query (SELECT/ASK + UPDATE guard),
 *      trigger_validation, get_lint_results
 *   4. Bearer token scope enforcement (sparql:read-only token denied on create_object)
 *   5. SSE transport (GET /api/mcp/sse -> endpoint event -> POST /api/mcp/messages -> live message event)
 */
import { test, expect, BASE_URL } from '../../fixtures/auth';

async function createToken(
  ownerRequest: import('@playwright/test').APIRequestContext,
  name: string,
  scope: string,
): Promise<{ id: string; token: string }> {
  const resp = await ownerRequest.post(`${BASE_URL}/api/auth/tokens`, {
    data: { name, scope },
  });
  expect(resp.status()).toBe(201);
  return await resp.json();
}

async function deleteToken(
  ownerRequest: import('@playwright/test').APIRequestContext,
  id: string,
): Promise<void> {
  await ownerRequest.delete(`${BASE_URL}/api/auth/tokens/${id}`);
}

async function mcpPost(
  token: string,
  body: Record<string, unknown>,
  sessionId?: string,
) {
  const headers: Record<string, string> = {
    Authorization: `Bearer ${token}`,
    'Content-Type': 'application/json',
  };
  if (sessionId) headers['Mcp-Session-Id'] = sessionId;
  return fetch(`${BASE_URL}/api/mcp`, {
    method: 'POST',
    headers,
    body: JSON.stringify(body),
  });
}

test.describe('MCP Server', () => {
  test('unauthenticated requests to /api/mcp and /api/mcp/sse return 401', async ({ anonApi }) => {
    const ctx = (anonApi as any).request as import('@playwright/test').APIRequestContext;
    const postResp = await ctx.post(`${BASE_URL}/api/mcp`, {
      data: { jsonrpc: '2.0', id: 1, method: 'initialize' },
    });
    expect(postResp.status()).toBe(401);

    const sseResp = await ctx.get(`${BASE_URL}/api/mcp/sse`);
    expect(sseResp.status()).toBe(401);
  });

  test('Streamable HTTP lifecycle, all 12 tools, optimistic concurrency, SPARQL guard, and scopes', async ({
    ownerRequest,
  }) => {
    const uniqueSuffix = Date.now();
    const rwToken = await createToken(
      ownerRequest,
      `e2e-mcp-rw-${uniqueSuffix}`,
      'sparql:read,commands:execute',
    );
    const roToken = await createToken(
      ownerRequest,
      `e2e-mcp-ro-${uniqueSuffix}`,
      'sparql:read',
    );

    try {
      // 1. Initialize & notifications/initialized
      const initResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 1,
        method: 'initialize',
        params: { protocolVersion: '2025-03-26', clientInfo: { name: 'e2e', version: '1.0' } },
      });
      expect(initResp.status).toBe(200);
      const mcpSessionId = initResp.headers.get('mcp-session-id') || undefined;
      expect(mcpSessionId).toBeTruthy();
      const initJson = await initResp.json();
      expect(initJson.result.serverInfo.name).toBe('sempkm-mcp');
      expect(initJson.result.protocolVersion).toBe('2025-03-26');

      const notifResp = await mcpPost(
        rwToken.token,
        { jsonrpc: '2.0', method: 'notifications/initialized' },
        mcpSessionId,
      );
      expect(notifResp.status).toBe(202);

      // 2. tools/list & resources/list
      const toolsResp = await mcpPost(
        rwToken.token,
        { jsonrpc: '2.0', id: 2, method: 'tools/list' },
        mcpSessionId,
      );
      const toolsJson = await toolsResp.json();
      const toolNames = toolsJson.result.tools.map((t: any) => t.name);
      expect(toolNames).toEqual(
        expect.arrayContaining([
          'list_types',
          'get_type_shape',
          'search_objects',
          'get_object',
          'traverse_neighbors',
          'sparql_query',
          'create_object',
          'patch_object',
          'set_body',
          'create_edge',
          'get_lint_results',
          'trigger_validation',
        ]),
      );

      // 3. list_types & get_type_shape
      const listResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 3,
        method: 'tools/call',
        params: { name: 'list_types', arguments: {} },
      });
      const typesData = (await listResp.json()).result.structuredContent;
      expect(typesData.count).toBeGreaterThanOrEqual(1);
      const noteType = typesData.types.find((t: any) => t.iri.endsWith(':Note')) || typesData.types[0];

      const shapeResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 4,
        method: 'tools/call',
        params: { name: 'get_type_shape', arguments: { type_iri: noteType.iri } },
      });
      const shapeData = (await shapeResp.json()).result.structuredContent;
      expect(shapeData.target_class).toBe(noteType.iri);
      expect(shapeData.properties.length).toBeGreaterThanOrEqual(1);

      // 4. create_object (Note A + Note B)
      const titleA = `MCP E2E Alpha ${uniqueSuffix}`;
      const titleB = `MCP E2E Beta ${uniqueSuffix}`;
      const createAResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 5,
        method: 'tools/call',
        params: {
          name: 'create_object',
          arguments: {
            type: noteType.iri,
            properties: { 'http://purl.org/dc/terms/title': titleA },
            body: `Initial body ${uniqueSuffix}`,
          },
        },
      });
      const createAJson = await createAResp.json();
      expect(createAJson.result.isError).toBe(false);
      const iriA = createAJson.result.structuredContent.iri;
      const hashA1 = createAJson.result.structuredContent.body_hash;
      expect(iriA).toBeTruthy();
      expect(hashA1).toMatch(/^[0-9a-f]{64}$/);

      const createBResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 6,
        method: 'tools/call',
        params: {
          name: 'create_object',
          arguments: {
            type: noteType.iri,
            properties: { 'http://purl.org/dc/terms/title': titleB },
          },
        },
      });
      const iriB = (await createBResp.json()).result.structuredContent.iri;

      // 5. get_object verifies body + body_hash
      const getAResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 7,
        method: 'tools/call',
        params: { name: 'get_object', arguments: { iri: iriA } },
      });
      const objA = (await getAResp.json()).result.structuredContent;
      expect(objA.label).toBe(titleA);
      expect(objA.body).toBe(`Initial body ${uniqueSuffix}`);
      expect(objA.body_hash).toBe(hashA1);

      // 6. set_body optimistic concurrency: mismatch fails, matching expected_hash succeeds
      const badBodyResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 8,
        method: 'tools/call',
        params: {
          name: 'set_body',
          arguments: {
            iri: iriA,
            body: 'Should conflict',
            expected_hash: '0'.repeat(64),
          },
        },
      });
      const badBodyJson = await badBodyResp.json();
      expect(badBodyJson.result.isError).toBe(true);
      expect(badBodyJson.result.content[0].text).toContain('conflict');

      const goodBodyResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 9,
        method: 'tools/call',
        params: {
          name: 'set_body',
          arguments: {
            iri: iriA,
            body: `Updated body ${uniqueSuffix}`,
            expected_hash: hashA1,
          },
        },
      });
      const goodBodyJson = await goodBodyResp.json();
      expect(goodBodyJson.result.isError).toBe(false);
      expect(goodBodyJson.result.structuredContent.body_hash).not.toBe(hashA1);

      // 7. patch_object + create_edge + traverse_neighbors
      const patchedTitle = `MCP E2E Alpha Patched ${uniqueSuffix}`;
      const patchResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 10,
        method: 'tools/call',
        params: {
          name: 'patch_object',
          arguments: {
            iri: iriA,
            properties: { 'http://purl.org/dc/terms/title': patchedTitle },
          },
        },
      });
      expect((await patchResp.json()).result.isError).toBe(false);

      const edgeResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 11,
        method: 'tools/call',
        params: {
          name: 'create_edge',
          arguments: {
            source: iriA,
            target: iriB,
            predicate: 'http://purl.org/dc/terms/relation',
          },
        },
      });
      expect((await edgeResp.json()).result.isError).toBe(false);

      const travResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 12,
        method: 'tools/call',
        params: {
          name: 'traverse_neighbors',
          arguments: { iri: iriA, depth: 1, direction: 'outbound' },
        },
      });
      const travData = (await travResp.json()).result.structuredContent;
      expect(travData.edges.some((e: any) => e.target === iriB)).toBe(true);

      // 8. sparql_query (SELECT + ASK + read-only SPARQL UPDATE guard)
      const selResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 13,
        method: 'tools/call',
        params: {
          name: 'sparql_query',
          arguments: {
            query: `SELECT ?title WHERE { <${iriA}> <http://purl.org/dc/terms/title> ?title }`,
          },
        },
      });
      const selData = (await selResp.json()).result.structuredContent;
      expect(selData.bindings[0].title.value).toBe(patchedTitle);

      const updResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 14,
        method: 'tools/call',
        params: {
          name: 'sparql_query',
          arguments: {
            query: 'INSERT DATA { <urn:evil:1> <urn:evil:2> "bad" }',
          },
        },
      });
      const updJson = await updResp.json();
      expect(updJson.result.isError).toBe(true);
      expect(updJson.result.content[0].text).toContain('Read-only SPARQL guard');

      // 9. search_objects
      const searchResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 15,
        method: 'tools/call',
        params: { name: 'search_objects', arguments: { query: String(uniqueSuffix) } },
      });
      expect((await searchResp.json()).result.isError).toBe(false);

      // 10. trigger_validation + get_lint_results
      const valResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 16,
        method: 'tools/call',
        params: { name: 'trigger_validation', arguments: { wait: true } },
      });
      const valData = (await valResp.json()).result.structuredContent;
      expect(valData.status).toBe('completed');
      expect(typeof valData.conforms).toBe('boolean');

      const lintResp = await mcpPost(rwToken.token, {
        jsonrpc: '2.0',
        id: 17,
        method: 'tools/call',
        params: { name: 'get_lint_results', arguments: {} },
      });
      const lintData = (await lintResp.json()).result.structuredContent;
      expect(lintData).toHaveProperty('results');

      // 11. Scope enforcement: sparql:read-only token allowed to query, denied on create_object
      const roQueryResp = await mcpPost(roToken.token, {
        jsonrpc: '2.0',
        id: 18,
        method: 'tools/call',
        params: { name: 'sparql_query', arguments: { query: 'ASK { ?s ?p ?o }' } },
      });
      expect((await roQueryResp.json()).result.isError).toBe(false);

      const roWriteResp = await mcpPost(roToken.token, {
        jsonrpc: '2.0',
        id: 19,
        method: 'tools/call',
        params: {
          name: 'create_object',
          arguments: { type: noteType.iri, properties: { 'dcterms:title': 'Denied' } },
        },
      });
      const roWriteJson = await roWriteResp.json();
      expect(roWriteJson.error.code).toBe(-32003);
      expect(roWriteJson.error.message).toContain('commands:execute');
    } finally {
      await deleteToken(ownerRequest, rwToken.id);
      await deleteToken(ownerRequest, roToken.id);
    }
  });

  test('SSE transport (/api/mcp/sse + /api/mcp/messages) streams unbuffered through nginx', async ({
    ownerRequest,
  }) => {
    const tokenInfo = await createToken(
      ownerRequest,
      `e2e-mcp-sse-${Date.now()}`,
      'sparql:read',
    );
    const controller = new AbortController();

    try {
      const sseResp = await fetch(`${BASE_URL}/api/mcp/sse`, {
        headers: { Authorization: `Bearer ${tokenInfo.token}` },
        signal: controller.signal,
      });
      expect(sseResp.status).toBe(200);
      expect(sseResp.headers.get('content-type')).toContain('text/event-stream');
      expect(sseResp.body).toBeTruthy();

      const reader = sseResp.body!.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      async function readUntil(predicate: (text: string) => boolean): Promise<string> {
        const deadline = Date.now() + 8000;
        while (!predicate(buffer)) {
          if (Date.now() > deadline) {
            throw new Error(`Timed out waiting on SSE stream. Buffer so far:\n${buffer}`);
          }
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
        }
        return buffer;
      }

      await readUntil((t) => t.includes('event: endpoint') && t.includes('\n\n'));
      const endpointMatch = buffer.match(/event:\s*endpoint\s*\ndata:\s*(\S+)/);
      expect(endpointMatch).toBeTruthy();
      const messagesPath = endpointMatch![1];
      expect(messagesPath).toContain('/api/mcp/messages?session_id=');

      const postResp = await fetch(`${BASE_URL}${messagesPath}`, {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${tokenInfo.token}`,
          'Content-Type': 'application/json',
        },
        body: JSON.stringify({
          jsonrpc: '2.0',
          id: 42,
          method: 'tools/call',
          params: { name: 'list_types', arguments: {} },
        }),
      });
      expect(postResp.status).toBe(202);

      await readUntil((t) => t.includes('event: message') && t.includes('"id": 42'));
      const msgMatch = buffer.match(/event:\s*message\s*\ndata:\s*(\{[^\n]+\})/);
      expect(msgMatch).toBeTruthy();
      const msgJson = JSON.parse(msgMatch![1]);
      expect(msgJson.id).toBe(42);
      expect(msgJson.result.structuredContent.count).toBeGreaterThanOrEqual(1);
    } finally {
      controller.abort();
      await deleteToken(ownerRequest, tokenInfo.id);
    }
  });
});
