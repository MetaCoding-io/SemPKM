# Chapter 51: MCP Server

SemPKM includes a built-in **Model Context Protocol (MCP)** server speaking JSON-RPC 2.0 across three transports:

- **Streamable HTTP (`POST /api/mcp`)** — stateless request/response JSON-RPC 2.0 over HTTP (MCP `2025-03-26`).
- **Server-Sent Events (`GET /api/mcp/sse` + `POST /api/mcp/messages`)** — streaming SSE transport for MCP `2024-11-05` clients.
- **Stdio (`python -m app.mcp.stdio`)** — local process bridge that reads JSON-RPC 2.0 lines from `stdin` and forwards authenticated requests to `{SEMPKM_URL}/api/mcp` via `SEMPKM_API_TOKEN`.

With the MCP server enabled, external AI assistants — **Claude Desktop**, **Claude Code**, **OpenAI Codex CLI**, **Cursor**, and **Antigravity** — can inspect installed Mental Model types and SHACL shapes, search objects, read properties and Markdown bodies, traverse knowledge graph neighbors, run read-only SPARQL queries, create or update objects with optimistic concurrency, and trigger SHACL validation.

---

## Authentication, Roles, and Scopes

Every MCP transport authenticates using SemPKM's standard dual-auth layer ([Chapter 33: API Surface](33-api-surface.md)):

- **Bearer API Token (`Authorization: Bearer <token>`):** Recommended for all external MCP clients (`stdio`, Streamable HTTP, and SSE). Create tokens in **Settings → Virtual Filesystem → Generate API Token** or via `POST /api/auth/tokens`.
- **Session Cookie (`sempkm_session`):** Accepted on HTTP/SSE endpoints for browser-hosted integrations; session auth bypasses token scope checks and inherits the user's role.

### Role & Scope Matrix

| Tool | Required Role | Required Bearer Scope | Notes |
|---|---|---|---|
| `list_types` | `guest`, `member`, `owner` | *(any valid token)* | Hides `browserVisible: false` types unless `include_hidden=true` |
| `get_type_shape` | `guest`, `member`, `owner` | *(any valid token)* | Returns SHACL `NodeShape` fields, datatypes, cardinality, and `sh:in` options |
| `search_objects` | `guest`, `member`, `owner` | `sparql:read` or `objects:read` | Full-text search via LuceneSail |
| `get_object` | `guest`, `member`, `owner` | `sparql:read` or `objects:read` | Returns properties, Markdown `body`, SHA-256 `body_hash`, and relations |
| `traverse_neighbors` | `guest`, `member`, `owner` | `sparql:read` or `objects:read` | Multi-hop BFS (`depth` 1–3) across direct links and `sempkm:Edge` resources |
| `get_lint_results` | `guest`, `member`, `owner` | `sparql:read` or `objects:read` | Respects the user's lint suppressions and dismissals |
| `sparql_query` | `member`, `owner` (`guest` denied) | `sparql:read` | Read-only `SELECT`/`ASK`/`CONSTRUCT` scoped via `scope_to_current_graph()`; `all_graphs=true` requires `owner` |
| `create_object` | `member`, `owner` (`guest` denied) | `commands:execute` | Mints IRI via `object.create` (and optional `body.set`) atomically |
| `patch_object` | `member`, `owner` (`guest` denied) | `commands:execute` | Updates specified predicates via `object.patch` with SHACL coercion |
| `set_body` | `member`, `owner` (`guest` denied) | `commands:execute` | Writes Markdown body via `body.set` with optional `expected_hash` concurrency check |
| `create_edge` | `member`, `owner` (`guest` denied) | `commands:execute` | Creates a first-class `sempkm:Edge` resource via `edge.create` |
| `trigger_validation` | `member`, `owner` (`guest` denied) | `commands:execute` | Runs SHACL validation synchronously (`wait=true`) or queues a job (`wait=false`) |

> **Recommended Token Scope for AI Agents:**
> Create a scoped token with `sparql:read,commands:execute` (or `*` for full access). For a strictly read-only assistant, issue a token with `sparql:read` only — write tools (`create_object`, `patch_object`, `set_body`, `create_edge`, `trigger_validation`) will be denied with JSON-RPC error `-32003` (`Forbidden`).

---

## Client Setup Snippets

Before configuring your AI client:

1. Generate an API token in SemPKM (**Settings → Virtual Filesystem → Generate API Token**, or `POST /api/auth/tokens` with `{"name": "mcp-agent", "scope": "sparql:read,commands:execute"}`).
2. Replace `http://localhost:4000` with your SemPKM instance URL (e.g. `https://pkm.example.com`) and `YOUR_SEMPKM_API_TOKEN` with your token.
3. For `stdio` mode, point `command` at the Python interpreter in your SemPKM backend environment (or a local checkout with `PYTHONPATH=/path/to/SemPKM/backend` and `httpx`/`pydantic`/`rdflib` installed).

### Claude Desktop (`claude_desktop_config.json`)

**Option A — `stdio` transport (recommended for local instances):**

```json
{
  "mcpServers": {
    "sempkm": {
      "command": "/path/to/SemPKM/backend/.venv/bin/python",
      "args": ["-m", "app.mcp.stdio"],
      "env": {
        "PYTHONPATH": "/path/to/SemPKM/backend",
        "SEMPKM_URL": "http://localhost:4000",
        "SEMPKM_API_TOKEN": "YOUR_SEMPKM_API_TOKEN"
      }
    }
  }
}
```

**Option B — Remote `SSE` transport (via `mcp-remote` or native HTTP/SSE support):**

```json
{
  "mcpServers": {
    "sempkm": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote",
        "https://pkm.example.com/api/mcp/sse",
        "--header",
        "Authorization: Bearer YOUR_SEMPKM_API_TOKEN"
      ]
    }
  }
}
```

### Claude Code (`.mcp.json` or `~/.claude.json`)

**Streamable HTTP / SSE:**

```json
{
  "mcpServers": {
    "sempkm": {
      "type": "http",
      "url": "http://localhost:4000/api/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_SEMPKM_API_TOKEN"
      }
    }
  }
}
```

Or using `sse` transport:

```json
{
  "mcpServers": {
    "sempkm-sse": {
      "type": "sse",
      "url": "http://localhost:4000/api/mcp/sse",
      "headers": {
        "Authorization": "Bearer YOUR_SEMPKM_API_TOKEN"
      }
    }
  }
}
```

Or using `stdio`:

```json
{
  "mcpServers": {
    "sempkm-stdio": {
      "type": "stdio",
      "command": "/path/to/SemPKM/backend/.venv/bin/python",
      "args": ["-m", "app.mcp.stdio"],
      "env": {
        "PYTHONPATH": "/path/to/SemPKM/backend",
        "SEMPKM_URL": "http://localhost:4000",
        "SEMPKM_API_TOKEN": "YOUR_SEMPKM_API_TOKEN"
      }
    }
  }
}
```

### OpenAI Codex CLI (`~/.codex/config.toml`)

**`stdio` configuration:**

```toml
[mcp_servers.sempkm]
command = "/path/to/SemPKM/backend/.venv/bin/python"
args = ["-m", "app.mcp.stdio"]

[mcp_servers.sempkm.env]
PYTHONPATH = "/path/to/SemPKM/backend"
SEMPKM_URL = "http://localhost:4000"
SEMPKM_API_TOKEN = "YOUR_SEMPKM_API_TOKEN"
```

**Streamable HTTP configuration:**

```toml
[mcp_servers.sempkm]
url = "http://localhost:4000/api/mcp"
bearer_token_env_var = "SEMPKM_API_TOKEN"
```

### Cursor (`.cursor/mcp.json`)

```json
{
  "mcpServers": {
    "sempkm": {
      "url": "http://localhost:4000/api/mcp/sse",
      "headers": {
        "Authorization": "Bearer YOUR_SEMPKM_API_TOKEN"
      }
    },
    "sempkm-stdio": {
      "command": "/path/to/SemPKM/backend/.venv/bin/python",
      "args": ["-m", "app.mcp.stdio"],
      "env": {
        "PYTHONPATH": "/path/to/SemPKM/backend",
        "SEMPKM_URL": "http://localhost:4000",
        "SEMPKM_API_TOKEN": "YOUR_SEMPKM_API_TOKEN"
      }
    }
  }
}
```

### Antigravity (`~/.gemini/antigravity/mcp_config.json`)

```json
{
  "mcpServers": {
    "sempkm": {
      "serverUrl": "http://localhost:4000/api/mcp",
      "headers": {
        "Authorization": "Bearer YOUR_SEMPKM_API_TOKEN"
      }
    },
    "sempkm-sse": {
      "serverUrl": "http://localhost:4000/api/mcp/sse",
      "headers": {
        "Authorization": "Bearer YOUR_SEMPKM_API_TOKEN"
      }
    },
    "sempkm-stdio": {
      "command": "/path/to/SemPKM/backend/.venv/bin/python",
      "args": ["-m", "app.mcp.stdio"],
      "env": {
        "PYTHONPATH": "/path/to/SemPKM/backend",
        "SEMPKM_URL": "http://localhost:4000",
        "SEMPKM_API_TOKEN": "YOUR_SEMPKM_API_TOKEN"
      }
    }
  }
}
```

---

## Tool Reference

### `list_types`
Lists all RDF object types defined by installed Mental Models and user-created classes.
- **Arguments:** `include_hidden` (`boolean`, optional, default `false`)
- **Returns:** `{ "types": [{ "iri", "label", "model_id", "model_name" }], "count": N }`

### `get_type_shape`
Fetches the SHACL `NodeShape` metadata for a type IRI so an agent knows required fields, datatypes, reference target classes, and `sh:in` enum values before calling `create_object` or `patch_object`.
- **Arguments:** `type_iri` (`string`, required)
- **Returns:** `shape_iri`, `target_class`, `label`, `helptext`, `groups`, `properties`

### `search_objects`
Runs full-text keyword search against the LuceneSail index scoped to `urn:sempkm:current`.
- **Arguments:** `query` (`string`, required), `type_iri` (`string`, optional), `limit` (`integer`, 1–100, default `20`), `fuzzy` (`boolean`, default `false`)
- **Returns:** `{ "results": [{ "iri", "label", "type_iri", "type_label", "snippet", "score" }], "count": N }`

### `get_object`
Retrieves the complete state of an object: resolved label, RDF types, property values (distinguishing `user`, `inferred`, and `mirrored` sources), Markdown `body`, SHA-256 `body_hash`, and both outbound and inbound relations.
- **Arguments:** `iri` (`string`, required), `include_inferred` (`boolean`, default `true`), `include_relations` (`boolean`, default `true`)

### `traverse_neighbors`
Explores neighboring objects up to `depth` hops (`1..3`) across direct object-reference triples, first-class `sempkm:Edge` resources, and inferred triples.
- **Arguments:** `iri` (`string`, required), `depth` (`integer`, 1–3, default `1`), `direction` (`"outbound" | "inbound" | "both"`, default `"both"`), `predicate` (`string`, optional filter), `limit` (`integer`, 1–200, default `50`)

### `sparql_query`
Executes a **read-only** SPARQL `SELECT`, `ASK`, or `CONSTRUCT` query through `scope_to_current_graph()`.
- **Arguments:** `query` (`string`, required), `all_graphs` (`boolean`, default `false` — `owner` role required)
- **Read-Only Guard:** Rejects `INSERT`, `DELETE`, `LOAD`, `CLEAR`, `CREATE`, `DROP`, `COPY`, `MOVE`, `ADD`, `WITH`, and top-level `;` update chains even when obfuscated with SPARQL `\uXXXX` Unicode escapes. Member-role callers are also blocked from `FROM`, `GRAPH`, and `SERVICE` clauses.

### `create_object`
Creates a new object through the SemPKM EventStore (`object.create`, plus optional `body.set` in the same atomic transaction).
- **Arguments:** `type` (`string`, required), `properties` (`object`, default `{}`), `slug` (`string`, optional), `iri` (`string`, optional), `body` (`string`, optional)

### `patch_object`
Updates specified predicate values on an existing object (`object.patch`) with SHACL datatype/IRI coercion.
- **Arguments:** `iri` (`string`, required), `properties` (`object`, required, non-empty)

### `set_body`
Updates an object's Markdown body (`body.set`). Pass `expected_hash` (obtained from `get_object.body_hash`) for optimistic concurrency protection — if another editor modified the body in the meantime, `set_body` fails cleanly with the current hash instead of overwriting changes.
- **Arguments:** `iri` (`string`, required), `body` (`string`, required), `predicate` (`string`, optional, defaults to `urn:sempkm:body`), `expected_hash` (`string`, optional SHA-256 hex)

### `create_edge`
Creates a first-class `sempkm:Edge` relationship between two existing objects (`edge.create`).
- **Arguments:** `source` (`string`, required), `target` (`string`, required), `predicate` (`string`, required), `properties` (`object`, optional)

### `get_lint_results`
Queries structured SHACL validation results from the latest lint run (globally with severity/type/search filters, or scoped to a single `object_iri`).
- **Arguments:** `object_iri` (`string`, optional), `severity` (`"Violation" | "Warning" | "Info"`, optional), `object_type` (`string`, optional), `search` (`string`, optional), `page` (`integer`, default `1`), `per_page` (`integer`, default `50`), `detail` (`boolean`, default `false`)

### `trigger_validation`
Triggers a SHACL validation run against the current + inferred graph.
- **Arguments:** `wait` (`boolean`, default `true` — runs validation and returns the summary report immediately; `false` enqueues onto the background validation worker)

---

## MCP Resources

In addition to tools, the MCP server exposes read-only resources via `resources/list`, `resources/templates/list`, and `resources/read`:

| Resource URI / Template | Description |
|---|---|
| `sempkm://types` | JSON list of installed types |
| `sempkm://lint/status` | Latest SHACL validation run summary |
| `sempkm://object/{iri}` | Full object representation (same schema as `get_object`) |
| `sempkm://shape/{type_iri}` | SHACL `NodeShape` definition (same schema as `get_type_shape`) |

---

## Semantic Agent Runtime & Agent Studio Home

Alongside external MCP clients, SemPKM includes a native **Semantic Agent Runtime** (Epic A) defined by the [`agents` Mental Model](model-agents.md). Resident agents execute compiled, skolemised sequential Behavior Trees (`Sequence`, `Selector`, `Guard`, `Condition`, `BudgetGuard`, `Retry`, `Timeout`) over SemPKM's event-sourced command layer with full **W3C PROV-O** provenance (`prov:Agent`, `prov:Activity`, `prov:hadPlan`, `prov:actedOnBehalfOf`).

### Key Governance Controls

- **Epistemic Quarantine (`urn:sempkm:agent:{agent_id}:hypotheses`):** Unconfirmed agent hypotheses (`agents:Hypothesis`) are written exclusively into the agent's quarantine named graph—never `urn:sempkm:current`—and are excluded from user views and search (`scope_to_current_graph()`) until explicitly promoted (`POST /api/agents/hypotheses/promote`) or retracted (`POST /api/agents/hypotheses/retract`).
- **Shadow Mode Gate:** Every newly deployed `BehaviorSpec` version must complete at least one shadow run (`shadow=true`), recording `would_have_executed` proposals without mutating the graph or consuming grant budgets, before live execution is permitted.
- **Durable Cursor Resume & Recorded Activities:** Suspended runs (`RequestApproval`) persist their tree cursor and working memory in SQLite (`agent_behavior_runs`) and replay recorded activity outputs (`agent_node_runs`) on resume after re-evaluating all ancestor `Guard`, `Condition`, and `BudgetGuard` nodes.
- **Graduated Autonomy & 1-Click Undo:** Low-risk internal actions (`act-reversible`) execute with visible 1-click compensation via `EventStore` (`POST /api/agents/runs/{run_id}/undo`), while high-impact mutations suspend for durable human approval (`CommandApproval`) bound to an immutable canonical `payload_hash` and `precondition_hash`.
- **Agent Studio Home (`/browser/agents`) & Global Kill Switch:** Visit `/browser/agents` for a strict-CSP overview answering *What is it waiting on?*, *What did it do recently?*, *What does it want to do next?*, and *What does it need from me?*, with an operator **Pause All / Kill Switch** (`POST /api/agents/control`) that immediately cancels all `running`, `suspended`, and `blocked` runs.

### Step-by-Step Workflow

1. **Install the `agents` Mental Model:** Open **Admin > Models** and install **Semantic Agents** (`/app/models/agents`), or call `POST /api/models/install` with `{"path": "/app/models/agents"}` as an `owner`. This registers the PROV-O agent classes (`Agent`, `BehaviorSpec`, `BehaviorRun`, `NodeRun`, `Impasse`, `UncertaintySignal`, `Approval`, `Hypothesis`), four Agent Studio table views, and the seed `Task Triage Assistant` agent.
2. **Deploy a `BehaviorSpec`:** Call `POST /api/agents/behaviors` (session or Bearer token with `owner`/`member` role) with either a compiled sequential Behavior Tree `tree` or `{"preset": "task_triage", "task_iri": "<task-iri>", ...}`. SemPKM skolemises the graph, forbids blank nodes and `Parallel` nodes, computes a deterministic SHA-256 `ir_hash`, and pins `handler_version` (`shadow_verified` starts `false`).
3. **Run the Mandatory Shadow Pass:** Execute `POST /api/agents/behaviors/{deployment_id}/run` with `{"shadow": true}` (or click **Run Shadow** in **Agent Studio Home** at `/browser/agents`). The runtime walks the Behavior Tree and records `would_have_executed` proposals in `agent_behavior_runs` without mutating `urn:sempkm:current` or consuming grant budgets. Attempting a live run (`"shadow": false`) before at least one shadow run completes is rejected with HTTP `409 Conflict`.
4. **Execute Live, Review Approvals & Undo or Triage Hypotheses:**
   - Trigger a live run via `POST /api/agents/behaviors/{deployment_id}/run` with `{"shadow": false}` (or **Run Live** in `/browser/agents`).
   - Low-risk `act-reversible` mutations execute immediately and appear under **Recent Runs / Undoable Effects** with 1-click compensation (`POST /api/agents/runs/{run_id}/undo` or `POST /browser/agents/runs/{run_id}/undo`; human principals only).
   - High-impact mutations suspend the run at a `RequestApproval` node; inspect the canonical `payload_hash` and precondition check in `/browser/agents`, then **Approve & Resume** (`POST /browser/agents/approvals/{approval_id}/approve`) or **Reject** (`POST /browser/agents/approvals/{approval_id}/reject`).
   - Candidate claims written to `urn:sempkm:agent:{agent_id}:hypotheses` remain quarantined until a human promotes (`POST /api/agents/hypotheses/promote`) or retracts (`POST /api/agents/hypotheses/retract`) them.
5. **Engage or Release the Global Kill Switch:** If an agent misbehaves or needs maintenance, activate the **Kill Switch** in `/browser/agents` (`POST /browser/agents/control` with `action=activate_kill_switch`) or via `POST /api/agents/control` (`{"kill_switch_active": true, "pause_all": true, "reason": "..."}`; human principals only). This immediately cancels every `running`, `suspended`, and `blocked` run and blocks new admissions until released (`"kill_switch_active": false, "pause_all": false`).

---

## See Also

- [Chapter 33: API Surface](33-api-surface.md) — Bearer tokens, scopes, and HTTP endpoints
- [Chapter 18: The Command API](18-command-api.md) — underlying write commands and optimistic concurrency
- [Chapter 19: The SPARQL Endpoint](19-sparql-endpoint.md) — SPARQL scoping and role restrictions
- [Chapter 36: AI Features](36-ai-features.md) — in-app AI insights and Spatial Canvas AI Convo Notes
- [Semantic Agents Mental Model](model-agents.md) — core Epic A agent ontology and shapes

---

**Previous:** [Chapter 50: Federation and Shared Graphs](50-federation.md) | **Next:** [Appendix A: Environment Variable Reference](appendix-a-environment-variables.md)
