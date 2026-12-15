# Chapter 33: API Surface

The **API surface** is a set of JSON endpoints that external clients — browser
extensions, mobile apps, CLI tools, and integrations — use to interact with a
SemPKM instance programmatically. These endpoints let you discover the instance,
query available types and shapes, and find related objects by URL or keywords.

The API surface complements the [Command API](18-command-api.md) (`/api/commands`
and `/api/commands/bulk`, which handle writes), the [SPARQL endpoint](19-sparql-endpoint.md)
(`/api/sparql`, which handles ad-hoc queries), and the [MCP Server](51-mcp-server.md)
(`/api/mcp` and `/api/mcp/sse`, which expose SemPKM tools over JSON-RPC 2.0 to AI agents). All of these programmatic endpoints
share the same dual-authentication layer supporting both session cookies and
`Authorization: Bearer <token>` API tokens.

---

## Authentication

All API surface endpoints require authentication. Two methods are supported:

### Session Cookies (Web UI)

When you are logged into the SemPKM web interface, your browser automatically
sends a `sempkm_session` cookie with every request. No additional configuration
is needed — the API surface accepts this cookie for authentication.

Session-authenticated requests inherit the user's full role permissions and
**bypass** API token scope restrictions.

### Bearer API Tokens (External Clients)

External clients (browser extensions, mobile apps, CLI tools, and scripts)
authenticate via a Bearer token in the `Authorization` header across the API
surface, the [Command API](18-command-api.md), and the [SPARQL endpoint](19-sparql-endpoint.md):

```
Authorization: Bearer your-api-token-here
```

**How to generate a token in the Web UI:**

1. Log in to the SemPKM web interface.
2. Navigate to **Settings** (gear icon in the sidebar or via the command palette)
   and select **Virtual Filesystem**.
3. Under **Generate API Token**, enter a descriptive token name and click
   **Generate Token**. (Tokens created in the UI default to `*` full-access scope.)
4. Copy the token immediately — it is only shown once.
5. Store the token securely (e.g., in your extension's encrypted storage or
   a keychain).

**How to manage tokens via the API (requires `sempkm_session` cookie):**

- `POST /api/auth/tokens` (HTTP `201 Created`, rate-limited `5/minute`): Create a
  token with an optional comma-separated `scope` (defaults to `"*"`):

  ```bash
  curl -X POST http://localhost:8000/api/auth/tokens \
    -H "Content-Type: application/json" \
    -b cookies.txt \
    -d '{"name": "cli-sync", "scope": "commands:execute,sparql:read"}'
  ```

- `GET /api/auth/tokens`: List active tokens (`id`, `name`, `scope`, `created_at`;
  plaintext token values are never returned again).
- `DELETE /api/auth/tokens/{token_id}` (HTTP `204 No Content`): Revoke a token immediately.

**Auth resolution order:** If both a `sempkm_session` cookie and a Bearer token
are present, the session cookie takes priority (and bypasses scope checks). If
the cookie is invalid or absent, the Bearer token is verified next (supporting
both user API tokens and per-app HS256 JWTs). If neither succeeds, the endpoint
returns HTTP `401`.

### API Token Scopes (`VALID_SCOPES`)

When authenticating with a Bearer token, scope-protected endpoints verify that the
token carries the required scope (or the wildcard `*` scope); otherwise they
return HTTP `403 Forbidden` (`Token lacks required scope: ...`). Note that user
role permissions still apply alongside token scopes.

| Scope | Grants Access To |
|---|---|
| `*` | Full access (wildcard; satisfies all scope checks) |
| `commands:execute` | `POST /api/commands` and `POST /api/commands/bulk` (`owner`/`member` role required; `20/min` personal Bearer vs `120/min` session vs `120/min` configurable service principal tier on `/api/commands`; agent/service principals additionally enforce server-side SHACL-constrained grants under `/api/commands/grants`) |
| `sparql:read` | `GET /api/sparql`, `POST /api/sparql` (`60/min` rate limit; `guest` denied; `member` restricted from `all_graphs`/`FROM`/`GRAPH`/`SERVICE`), and `GET /api/search` |
| `copilot:use` | AI copilot endpoints (`/api/copilot/*`) |
| `sparql:write` | Reserved scope for future SPARQL update operations |
| `objects:read` | Reserved scope for object/view read endpoints |
| `objects:write` | Reserved scope for object write operations |
| `models:admin` | Reserved scope for Mental Model admin operations |
| `users:admin` | Reserved scope for user/invitation administration |

The discovery and schema endpoints in this chapter (`/.well-known/sempkm`,
`/api/types`, `/api/shapes/{type_iri}`, and `/api/context-query`) require any
valid session cookie or Bearer token and do not enforce an additional scope.

---

## Instance Discovery

```
GET /.well-known/sempkm
```

The discovery endpoint is the first endpoint an external client should call. It
returns a JSON document describing the instance: its version, available
endpoints, supported authentication methods, and enabled capabilities.

### Example Request

```bash
curl -H "Authorization: Bearer $TOKEN" \
     https://sempkm.example.com/.well-known/sempkm
```

### Example Response

```json
{
  "version": "0.1.0",
  "endpoints": {
    "types": "/api/types",
    "shapes": "/api/shapes/{type_iri}",
    "context_query": "/api/context-query",
    "sparql": "/api/sparql",
    "commands": "/api/commands"
  },
  "auth": {
    "session": true,
    "api_key": true,
    "indieauth": "/auth/authorize"
  },
  "capabilities": [
    "types",
    "shapes",
    "context-query",
    "sparql",
    "commands"
  ]
}
```

### Fields

| Field            | Type   | Description                                                             |
|------------------|--------|-------------------------------------------------------------------------|
| `version`        | string | SemPKM application version                                             |
| `endpoints`      | object | Map of endpoint names to their URL paths                                |
| `auth`           | object | Supported auth methods (`session`, `api_key`, `indieauth`)              |
| `capabilities`   | array  | List of enabled capabilities on this instance                           |

Use the `endpoints` map to discover URLs dynamically rather than hardcoding
paths. This allows the API to evolve without breaking existing clients.

---

## Available Types

```
GET /api/types
```

Returns all types defined by installed Mental Models. Each type includes its IRI,
human-readable label, Lucide icon name, icon color, and the model it belongs to.

Use this endpoint to populate type pickers, display object type badges, or
discover which types are available before creating objects via the Command API.

### Example Request

```bash
curl -H "Authorization: Bearer $TOKEN" \
     https://sempkm.example.com/api/types
```

### Example Response

```json
{
  "types": [
    {
      "iri": "urn:sempkm:model:basic-pkm:Note",
      "label": "Note",
      "icon": "sticky-note",
      "icon_color": "#f59e0b",
      "model_id": "basic-pkm",
      "model_name": "Basic PKM"
    },
    {
      "iri": "urn:sempkm:model:basic-pkm:Project",
      "label": "Project",
      "icon": "folder-kanban",
      "icon_color": "#3b82f6",
      "model_id": "basic-pkm",
      "model_name": "Basic PKM"
    }
  ]
}
```

### Fields

| Field          | Type         | Description                                              |
|----------------|--------------|----------------------------------------------------------|
| `iri`          | string       | The type's full IRI (globally unique identifier)         |
| `label`        | string       | Human-readable type name                                 |
| `icon`         | string\|null | Lucide icon name (e.g., `"sticky-note"`, `"user"`)       |
| `icon_color`   | string\|null | CSS color for the icon (e.g., `"#f59e0b"`)               |
| `model_id`     | string\|null | ID of the Mental Model that defines this type            |
| `model_name`   | string\|null | Human-readable name of the Mental Model                  |

---

## SHACL Shapes

```
GET /api/shapes/{type_iri}
```

Returns the SHACL property shapes for a specific type — the form structure,
field constraints, and validation rules needed to build a dynamic editing
interface.

### URL Encoding

The `{type_iri}` parameter is a full IRI and must be URL-encoded when it
contains special characters. For example:

```
GET /api/shapes/urn:sempkm:model:basic-pkm:Note
```

Most IRIs using the `urn:` scheme do not require encoding, but HTTP URLs
used as type IRIs must encode colons and slashes:

```
GET /api/shapes/https%3A%2F%2Fexample.org%2Fontology%2FMyType
```

### Example Request

```bash
curl -H "Authorization: Bearer $TOKEN" \
     https://sempkm.example.com/api/shapes/urn:sempkm:model:basic-pkm:Note
```

### Example Response

```json
{
  "shape_iri": "urn:sempkm:model:basic-pkm:NoteShape",
  "target_class": "urn:sempkm:model:basic-pkm:Note",
  "label": "Note",
  "helptext": "A freeform note for capturing ideas and information.",
  "groups": [
    {
      "iri": "urn:sempkm:model:basic-pkm:CoreGroup",
      "label": "Core Properties",
      "order": 1.0
    }
  ],
  "properties": [
    {
      "path": "http://purl.org/dc/terms/title",
      "name": "Title",
      "datatype": "http://www.w3.org/2001/XMLSchema#string",
      "target_class": null,
      "order": 1.0,
      "group": "urn:sempkm:model:basic-pkm:CoreGroup",
      "min_count": 1,
      "max_count": 1,
      "in_values": [],
      "default_value": null,
      "description": "The title of the note",
      "helptext": null
    },
    {
      "path": "urn:sempkm:model:basic-pkm:status",
      "name": "Status",
      "datatype": null,
      "target_class": null,
      "order": 2.0,
      "group": "urn:sempkm:model:basic-pkm:CoreGroup",
      "min_count": 0,
      "max_count": 1,
      "in_values": ["active", "archived"],
      "default_value": "active",
      "description": "Current status of the note",
      "helptext": "Set to 'archived' to hide from default views."
    }
  ]
}
```

### Fields

**Shape (top-level):**

| Field           | Type         | Description                                     |
|-----------------|--------------|-------------------------------------------------|
| `shape_iri`     | string       | IRI of the SHACL node shape                     |
| `target_class`  | string       | The type IRI this shape describes                |
| `label`         | string       | Human-readable shape name                       |
| `helptext`      | string\|null | Help text for the type as a whole                |
| `groups`        | array        | Property group definitions (form sections)       |
| `properties`    | array        | Property shape definitions (form fields)         |

**Property groups:**

| Field    | Type   | Description                                    |
|----------|--------|------------------------------------------------|
| `iri`    | string | Group IRI                                      |
| `label`  | string | Group heading shown in the form                |
| `order`  | number | Sort order (lower values appear first)         |

**Properties:**

| Field          | Type         | Description                                         |
|----------------|--------------|-----------------------------------------------------|
| `path`         | string       | Property IRI (the RDF predicate)                    |
| `name`         | string       | Human-readable field label                          |
| `datatype`     | string\|null | XSD datatype IRI (e.g., `xsd:string`, `xsd:date`)  |
| `target_class` | string\|null | For object properties: the expected target type IRI |
| `order`        | number       | Sort order within the group                         |
| `group`        | string\|null | IRI of the property group this field belongs to     |
| `min_count`    | integer      | Minimum cardinality (0 = optional, 1+ = required)  |
| `max_count`    | integer\|null| Maximum cardinality (null = unlimited)              |
| `in_values`    | array        | Allowed values for dropdown fields (empty = free)   |
| `default_value`| string\|null | Default value for new objects                       |
| `description`  | string\|null | Short description of the property                   |
| `helptext`     | string\|null | Extended help text shown on hover or in tooltips    |

### Error: Type Not Found

If no shape exists for the given type IRI, the endpoint returns HTTP 404:

```json
{
  "detail": "No shape found for type: urn:sempkm:model:example:Unknown"
}
```

---

## Context Query

```
POST /api/context-query
```

The context query endpoint finds objects in your knowledge graph that are related
to a given page context. This is the primary endpoint for browser extensions —
send the current page's URL, title, and/or keywords, and receive matching objects
from your SemPKM instance.

### Request Body

```json
{
  "url": "https://example.com/article/semantic-web",
  "title": "Introduction to the Semantic Web",
  "keywords": "RDF SPARQL linked data"
}
```

All fields are optional, but **at least one** must be provided. If the body is
empty or all fields are null, the endpoint returns HTTP 400.

| Field      | Type         | Description                                             |
|------------|--------------|---------------------------------------------------------|
| `url`      | string\|null | URL to match exactly against object property values     |
| `title`    | string\|null | Page title — used for full-text keyword search          |
| `keywords` | string\|null | Additional keywords for full-text search                |

### Matching Behavior

The endpoint uses two matching strategies, run in parallel and deduplicated:

1. **URL matching (SPARQL):** Searches for any object that has a property value
   exactly equal to the given URL string. This catches objects that reference
   the URL as a source, citation, or link. Results have `match_type: "url"`.

2. **Keyword matching (LuceneSail FTS):** Combines the `title` and `keywords`
   fields into a search string and runs full-text search via LuceneSail. Results
   have `match_type: "keyword"` (or `"title"` if only `title` was provided
   without `keywords`).

If the same object is found by both URL match and keyword match, the URL match
takes priority (first-match-wins deduplication).

Results are enriched with labels (via the label service) and types (via a SPARQL
`rdf:type` query).

### Example Request

```bash
curl -X POST \
     -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"url": "https://example.com", "keywords": "semantic web"}' \
     https://sempkm.example.com/api/context-query
```

### Example Response

```json
{
  "results": [
    {
      "iri": "urn:sempkm:data:Note/semantic-web-overview",
      "label": "Semantic Web Overview",
      "type_iri": "urn:sempkm:model:basic-pkm:Note",
      "type_label": "Note",
      "match_type": "url",
      "snippet": null
    },
    {
      "iri": "urn:sempkm:data:Concept/linked-data",
      "label": "Linked Data",
      "type_iri": "urn:sempkm:model:basic-pkm:Concept",
      "type_label": "Concept",
      "match_type": "keyword",
      "snippet": "...linked data principles and the semantic web..."
    }
  ],
  "total": 2
}
```

### Response Fields

| Field        | Type         | Description                                       |
|--------------|--------------|---------------------------------------------------|
| `results`    | array        | Array of matching objects                         |
| `total`      | integer      | Total number of results                           |

**Each result:**

| Field        | Type         | Description                                         |
|--------------|--------------|-----------------------------------------------------|
| `iri`        | string       | Object's IRI                                        |
| `label`      | string       | Human-readable label (falls back to IRI if unknown) |
| `type_iri`   | string\|null | Type IRI of the object (if resolved)                |
| `type_label` | string\|null | Human-readable type label (if resolved)             |
| `match_type` | string       | How the object was found: `"url"`, `"keyword"`, or `"title"` |
| `snippet`    | string\|null | Text snippet from FTS match (null for URL matches)  |

### Empty Results

When no objects match the query, the endpoint returns HTTP 200 with an empty
results array — not HTTP 404:

```json
{
  "results": [],
  "total": 0
}
```

### Validation Error

If the request body is empty or all fields are null:

```json
HTTP 400

{
  "detail": "At least one of url, title, or keywords is required"
}
```

### Graceful Degradation

Each matching stage (URL match, keyword match, label resolution, type resolution)
is independently fault-tolerant. If SPARQL fails, keyword matching still runs.
If full-text search fails, URL matches are still returned. Partial results are
always returned rather than failing the entire request. Failures are logged
server-side at WARNING level.

---

## Cross-Origin Access (CORS)

Browser extensions that make cross-origin requests to your SemPKM instance need
proper CORS headers. How CORS is handled depends on your deployment:

**Reverse proxy (recommended):** Configure your reverse proxy (nginx, Caddy,
Traefik) to add `Access-Control-Allow-Origin` and related headers for the
API surface routes. For browser extensions that use a unique origin, use
`Access-Control-Allow-Origin: *` since extensions do not send cookies by
default (they use Bearer tokens instead).

Example nginx configuration for the API surface:

```nginx
location ~ ^/(\.well-known/sempkm|api/) {
    # CORS for browser extensions
    add_header Access-Control-Allow-Origin "*" always;
    add_header Access-Control-Allow-Methods "GET, POST, OPTIONS" always;
    add_header Access-Control-Allow-Headers "Authorization, Content-Type" always;

    if ($request_method = OPTIONS) {
        return 204;
    }

    proxy_pass http://backend:8000;
}
```

**Browser extensions:** Extensions using Manifest V3 typically do not need CORS
at all — they can use the `host_permissions` field in `manifest.json` to make
requests to the SemPKM instance directly. Only extensions that make requests
from content scripts (running in the page's origin) need CORS headers.

---

## Error Responses

All API surface endpoints follow a consistent error format. Errors return a JSON
body with a `detail` field:

```json
{
  "detail": "Human-readable error message"
}
```

### Standard Status Codes

| Code | Meaning       | When                                                       |
|------|---------------|------------------------------------------------------------|
| 400  | Bad Request   | Missing required fields (e.g., empty context-query body)   |
| 401  | Unauthorized  | No session cookie or Bearer token, or token is invalid     |
| 403  | Forbidden     | Authenticated but insufficient permissions                 |
| 404  | Not Found     | Resource not found (e.g., no shape for a type IRI)         |
| 500  | Server Error  | Unexpected error (e.g., triplestore unavailable)           |

### Example: Unauthenticated Request

```bash
curl -i https://sempkm.example.com/api/types
```

```
HTTP/1.1 401 Unauthorized
Content-Type: application/json

{"detail": "Not authenticated"}
```

### Example: Invalid API Token

```bash
curl -i -H "Authorization: Bearer invalid-token" \
     https://sempkm.example.com/api/types
```

```
HTTP/1.1 401 Unauthorized
Content-Type: application/json

{"detail": "Invalid or expired API token"}
```

---

## Quick Reference

| Endpoint | Method | Required Bearer Scope | Purpose |
|---|---|---|---|
| `/.well-known/sempkm` | GET | *(any valid token)* | Instance discovery |
| `/api/types` | GET | *(any valid token)* | List available types |
| `/api/shapes/{type_iri}` | GET | *(any valid token)* | Get form structure for a type |
| `/api/context-query` | POST | *(any valid token)* | Find related objects by URL/keywords |
| `/api/commands` | POST | `commands:execute` | Execute atomic command(s) ([Ch. 18](18-command-api.md)) |
| `/api/commands/bulk` | POST | `commands:execute` | Bulk command batch up to 1,000 ops ([Ch. 18](18-command-api.md)) |
| `/api/commands/grants/principals` | GET/POST | *(human owner only)* | Register or list agent/service principals ([Ch. 18](18-command-api.md)) |
| `/api/commands/grants` | GET/POST | *(human owner only)* | Create or list SHACL-constrained command grants ([Ch. 18](18-command-api.md)) |
| `/api/commands/grants/provenance` | GET | `commands:execute` / *(session)* | Query W3C PROV-O delegated-actor event provenance ([Ch. 16](16-event-log.md)) |
| `/api/sparql` | GET/POST | `sparql:read` | Execute read-only SPARQL queries ([Ch. 19](19-sparql-endpoint.md)) |
| `/api/search` | GET | `sparql:read` | Full-text keyword search |
| `/api/mcp` | POST | *(per-tool scope)* | MCP Streamable HTTP JSON-RPC 2.0 endpoint ([Ch. 51](51-mcp-server.md)) |
| `/api/mcp/sse`, `/api/mcp/messages` | GET / POST | *(per-tool scope)* | MCP Server-Sent Events transport ([Ch. 51](51-mcp-server.md)) |
| `/api/auth/tokens` | GET/POST | *(session cookie only)* | List or create API tokens |
| `/api/auth/tokens/{token_id}` | DELETE | *(session cookie only)* | Revoke an API token |

> **Mental Model Packaging & W3C PROF 1.0:** Mental Model bundles retain their
> `manifest.yaml` contract intact; any W3C Profiles Vocabulary (PROF 1.0)
> metadata is treated strictly as an optional, one-way derived export rather than
> a replacement for the manifest schema (see `docs/research/prof-mental-models-alignment.md`).

---

## Semantic Agent Runtime & Studio API (`/api/agents/*`)

The Semantic Agent Runtime exposes REST endpoints under `/api/agents/*` (and matching htmx form actions under `/browser/agents/*`) for deploying compiled Behavior Trees, enforcing the mandatory Shadow Mode gate, managing durable runs, toggling the global kill switch, and triaging epistemically quarantined hypotheses.

- **Auth & Roles:** All `/api/agents/*` endpoints accept either a `sempkm_session` cookie or a Bearer token (`require_role_or_api("owner", "member")`). Human-governance endpoints (`POST /api/agents/runs/{run_id}/undo`, `POST /api/agents/control`, `POST /api/agents/hypotheses/promote`, and `POST /api/agents/hypotheses/retract`) explicitly forbid agent/service principals (`403 Forbidden`).
- **Studio UI Routes:** `/browser/agents` and its action routes (`POST /browser/agents/control`, `/behaviors/{deployment_id}/run`, `/runs/{run_id}/resume`, `/runs/{run_id}/cancel`, `/runs/{run_id}/undo`, `/approvals/{approval_id}/approve`, `/approvals/{approval_id}/reject`, `/hypotheses/promote`, `/hypotheses/retract`) require a browser session (`get_current_user` for `GET`, `owner`/`member` for `POST`).

| Endpoint | Method | Auth / Role | Purpose |
|---|---|---|---|
| `/api/agents/behaviors` | `POST` | `owner`/`member` (session or Bearer) | Compile and deploy a `BehaviorSpec` tree (or `preset="task_triage"` with `task_iri`) (`201 Created`) |
| `/api/agents/behaviors` | `GET` | `owner`/`member` (session or Bearer) | List deployed `BehaviorSpec` versions, `ir_hash`, `handler_version`, and `shadow_verified` status |
| `/api/agents/behaviors/{deployment_id}/run` | `POST` | `owner`/`member` (session or Bearer) | Start a `BehaviorRun` (`shadow: true\|false`); live runs return `409` until shadow-verified or when kill switch is active |
| `/api/agents/runs` | `GET` | `owner`/`member` (session or Bearer) | List behavior runs (optional `state` and `limit` `1..200` query params) |
| `/api/agents/runs/{run_id}` | `GET` | `owner`/`member` (session or Bearer) | Retrieve run state, `working_memory`, `would_have_executed`, and recorded `node_runs` |
| `/api/agents/runs/{run_id}/resume` | `POST` | `owner`/`member` (session or Bearer) | Resume a `suspended` or `blocked` run with optional `wake_signal` after ancestor guard re-evaluation |
| `/api/agents/runs/{run_id}/cancel` | `POST` | `owner`/`member` (session or Bearer) | Immediately cancel an active or waiting run |
| `/api/agents/runs/{run_id}/undo` | `POST` | `owner`/`member` *(human only)* | Compensate a reversible `act-reversible` run effect via `EventStore` |
| `/api/agents/control` | `GET` | `owner`/`member` (session or Bearer) | Read global `kill_switch_active` and `pause_all` status |
| `/api/agents/control` | `POST` | `owner`/`member` *(human only)* | Activate/release the global kill switch or `pause_all` (cancels active/waiting runs) |
| `/api/agents/hypotheses` | `GET` | `owner`/`member` (session or Bearer) | List quarantined `agents:Hypothesis` records (filter by `agent_id`, `status`) |
| `/api/agents/hypotheses/write` | `POST` | `owner`/`member` (session or Bearer) | Write a candidate `agents:Hypothesis` exclusively into `urn:sempkm:agent:{agent_id}:hypotheses` (`201 Created`) |
| `/api/agents/hypotheses/promote` | `POST` | `owner`/`member` *(human only)* | Promote a quarantined hypothesis into `urn:sempkm:current` via `EventStore` + SHACL validation |
| `/api/agents/hypotheses/retract` | `POST` | `owner`/`member` *(human only)* | Retract a quarantined hypothesis with an optional reason |

---

## VFS Mounts, Subtree Preview, Inspector & Blobs (`/api/vfs/*`)

The Virtual Filesystem API manages WebDAV mount specifications, live `SubtreeSpec` satisfiability previews, cross-mount object inspection, and content-addressed binary blobs (`bpkm:File`).

- **Auth & Scopes:** Most `/api/vfs/*` endpoints require a valid session or Bearer token (`get_current_user`); `GET /api/vfs/mounts/{mount_id}/export` additionally requires the `sparql:read` Bearer scope (`scope_required("sparql:read")`). Blob promote/demote endpoints use `require_role_or_api("owner", "member")`, and `POST /api/vfs/mounts/preview-subtree` requires `owner`/`member`.

| Endpoint | Method | Auth / Scope | Purpose |
|---|---|---|---|
| `/api/vfs/mounts/strategies` | `GET` | Any authenticated user | List registered mount strategies (including `template` and `multi-subtree`) |
| `/api/vfs/mounts` | `GET` | Any authenticated user | List read-only model mounts (`model:*`) and visible custom mounts |
| `/api/vfs/mounts` | `POST` | `owner`/`member` (`owner` for `shared`) | Create a mount definition (supports `subtrees: SubtreeSpec[]`) (`201 Created`) |
| `/api/vfs/mounts/{mount_id}` | `PUT` | Creator or `owner` | Update a custom mount definition |
| `/api/vfs/mounts/{mount_id}` | `DELETE` | Creator or `owner` | Delete a custom mount definition (`204 No Content`) |
| `/api/vfs/mounts/{mount_id}/tree` | `GET` | Creator or `owner` (if personal) | List folders and files at `path` inside a template mount |
| `/api/vfs/mounts/{mount_id}/export` | `GET` | `sparql:read` | Export a saved mount (or `model:<id>`) as a ZIP archive (`?include_attachments=true`) |
| `/api/vfs/mounts/properties` | `GET` | Any authenticated user | List SHACL properties across installed models for strategy dropdowns |
| `/api/vfs/mounts/preview` | `POST` | Any authenticated user | Dry-run directory tree preview for a mount configuration |
| `/api/vfs/mounts/preview-subtree` | `POST` | `owner`/`member` | Live `SubtreeSpec` preview: filter satisfiability, sample objects, overlaps, and collisions |
| `/api/vfs/inspector` | `GET` | Any authenticated user | Return where `?iri=` appears across all mounts plus blob/type metadata |
| `/api/vfs/blobs/{iri}/promote` | `POST` | `owner`/`member` (session or Bearer) | Add a higher `rdf:type` (`type_iri`) to a `bpkm:File` blob without removing `bpkm:File` |
| `/api/vfs/blobs/{iri}/demote` | `POST` | `owner`/`member` (session or Bearer) | Remove a promoted `rdf:type` (`type_iri`) while keeping `bpkm:File` |
| `/api/vfs/blobs/by-hash/{sha256}` | `GET` | Any authenticated user | Download raw content-addressed blob bytes by SHA-256 hex digest (`?filename=`) |
| `/api/vfs/blobs/{iri}/download` | `GET` | Any authenticated user | Download raw blob bytes for a `bpkm:File` object IRI (or 64-char SHA-256 hash) |

Companion strict-CSP htmx UI routes live under `/browser/vfs/inspector` (`GET`), `/browser/vfs/inspector/promote` (`POST`), `/browser/vfs/inspector/demote` (`POST`), `/browser/vfs/mount-config` (`GET`), and `/browser/vfs/mount-config/preview-subtree` (`POST`).

---

## Mental Model Components & Management (`/api/models/*`)

Mental Model endpoints manage model installation/upgrades and serve model-bundled Web Components (`.js` ES modules, `.css` stylesheets, and custom renderer bindings) under strict CSP (`'self'`).

| Endpoint | Method | Auth / Role | Purpose |
|---|---|---|---|
| `/api/models` | `GET` | Any authenticated user | List installed Mental Models and metadata |
| `/api/models/install` | `POST` | `owner` | Install a Mental Model archive from disk (`201 Created`) |
| `/api/models/{model_id}` | `DELETE` | `owner` | Remove an installed model (returns `409` if user data exists) |
| `/api/models/components` | `GET` | Any authenticated user | Discover installed model Web Component modules, styles, and custom renderers |
| `/api/models/{model_id}/components/{asset_path}` | `GET` | Any authenticated user | Serve a validated `.js` or `.css` asset from a model's `components/` directory (`nosniff`, 1 h cache) |
| `/api/models/{model_id}/docs` | `GET` | Any authenticated user | Serve the model's bundled Markdown documentation (`text/markdown`) |
| `/api/models/{model_id}/upgrade-plan` | `GET` | `owner` | Preview pending migration triple deletes/inserts without mutating the graph |
| `/api/models/{model_id}/upgrade` | `POST` | `owner` | Upgrade an installed model in place, migrating instance data atomically |
| `/api/models/{model_id}/migrations` | `GET` | `owner` | List applied migrations for a model (newest first) |
| `/api/models/{model_id}/migrations/{version}/rollback` | `POST` | `owner` | Reverse the latest applied migration from its journal |

---

## Hypothes.is, Docs Feedback & Beta Discovery (`/api/hypothesis/*`)

The Hypothes.is router exposes per-user Hypothes.is annotation sync, maintainer documentation feedback clustering, and the **Beta Customer Discovery** API (`/api/hypothesis/discovery/*`) backed by `urn:sempkm:beta-discovery`.

| Endpoint | Method | Auth / Role | Purpose |
|---|---|---|---|
| `/api/hypothesis/config` | `GET` / `PUT` | Any authenticated user | Read or update masked per-user Hypothes.is API configuration (with SSRF check) |
| `/api/hypothesis/test` | `POST` | Any authenticated user | Test configured Hypothes.is API connectivity and token |
| `/api/hypothesis/sync` | `POST` | `owner`/`member` | Sync Hypothes.is annotations (or offline fixture payload) into `urn:sempkm:current` |
| `/api/hypothesis/annotations` | `GET` | Any authenticated user | List synced `oa:Annotation` items (filter by `resource_iri`, `paper_iri`, `target_uri`) |
| `/api/hypothesis/annotations/promote` | `POST` | `owner`/`member` | Promote a synced `oa:Annotation` into a `res:Claim` or `res:Evidence` |
| `/api/hypothesis/docs-feedback/share` | `POST` | `owner`/`member` | Opt-in copy of consented `urn:sempkm:doc:*` annotations into a shared graph |
| `/api/hypothesis/docs-feedback/clusters` | `GET` | Any authenticated user | Aggregate and cluster documentation feedback (filter by `doc_slug`, `status`, `current_commit`) |
| `/api/hypothesis/docs-feedback/clusters/{cluster_id}/respond` | `POST` | `owner`/`member` | Record a maintainer `oa:replying` annotation on a feedback cluster (`201 Created`) |
| `/api/hypothesis/docs-feedback/clusters/{cluster_id}/status` | `POST` | `owner`/`member` | Transition cluster status (`open\|responded\|verify_close\|closed`) |
| `/api/hypothesis/discovery/corpus` | `GET` | Any authenticated user | Return the coded PKM complaint corpus summary and 11-tag taxonomy |
| `/api/hypothesis/discovery/participants` | `GET` | Any authenticated user | List beta cohort participants (filter by `stage`, `cohort_wave`, `tag`) |
| `/api/hypothesis/discovery/participants` | `POST` | `owner`/`member` | Register a beta cohort participant in `urn:sempkm:beta-discovery` (`201 Created`) |
| `/api/hypothesis/discovery/participants/{participant_id}` | `PATCH` | `owner`/`member` | Update a participant's stage, complaint tags, tools, or feedback link |
| `/api/hypothesis/discovery/interviews` | `GET` | Any authenticated user | List structured discovery interviews (filter by `participant_id`, `pain_tag`, `min_evidence`) |
| `/api/hypothesis/discovery/interviews` | `POST` | `owner`/`member` | Record a structured customer discovery interview (`201 Created`) |
| `/api/hypothesis/discovery/summary` | `GET` | Any authenticated user | Return cohort funnel, weighted pain tags, Wave 1 progress, and docs-feedback cross-link |

---

## Research Workflow Endpoints (`/browser/research/*`)

The Research Workflow sub-router (`/browser/research/*`) provides DOI/arXiv/PDF paper import, the Split-Pane Paper Reader, claim/evidence extraction, bibliography import/export, W3C Nanopublication export, Literature Matrix, Citation Network, and Draft-from-Graph synthesis.

| Endpoint | Method | Auth / Role | Purpose |
|---|---|---|---|
| `/browser/research/import` | `GET` | Any authenticated user | Render the DOI / arXiv / PDF import `<dialog>` modal |
| `/browser/research/import/preview` | `POST` | `owner`/`member` | Fetch Crossref/arXiv metadata or extract PDF metadata/text and stage uploaded PDF |
| `/browser/research/import` | `POST` | `owner`/`member` | Create an event-sourced `res:Paper` object with optional body and attached PDF (`201 Created`) |
| `/browser/research/paper/pdf` | `GET` | Any authenticated user | Serve the uploaded PDF (`application/pdf`) attached to `?iri=` |
| `/browser/research/reader` | `GET` | Any authenticated user | Render the Split-Pane Paper Reader + Claim/Evidence extraction panel (`?iri=`) |
| `/browser/research/paper-panel` | `GET` | Any authenticated user | Render refreshed Claims & Evidence panel partial (`?iri=`) |
| `/browser/research/claims` | `POST` | `owner`/`member` | Create a `res:Claim` (and optional inline `res:Evidence`) from the Paper Reader (`201 Created`) |
| `/browser/research/evidence` | `POST` | `owner`/`member` | Create a `res:Evidence` linked to a `res:Claim` (`supports`/`refutes`) and `res:Paper` (`201 Created`) |
| `/browser/research/import-bib` | `POST` | `owner`/`member` | Import BibTeX, CSL-JSON, or Zotero JSON into `res:Paper` & `res:Author` with deduplication |
| `/browser/research/export-bib` | `GET` | Any authenticated user | Export Paper library as BibTeX, CSL-JSON, or RIS (`?format=bibtex\|csl-json\|ris`, optional `iri`) |
| `/browser/research/nanopub` | `GET` | Any authenticated user | Export a `res:Claim` (`?iri=`) as a W3C Nanopublication (`?format=trig\|json-ld`) |
| `/browser/research/nanopub/{claim_iri}` | `GET` | Any authenticated user | Path-parameter variant for exporting a `res:Claim` Nanopublication |
| `/browser/research/literature-matrix` | `GET` | Any authenticated user | Render or export JSON (`?format=json`) for the Papers × RQ/Claims/Methodology/Strength matrix |
| `/browser/research/citation-network` | `GET` | Any authenticated user | Render or return JSON (`?format=json`) for the Citation Network & learning metrics |
| `/browser/research/draft-from-graph` | `GET` / `POST` | `GET`: any user; `POST`: `owner`/`member` | Render the Draft-from-Graph workspace or synthesize Markdown/LaTeX/Quarto drafts |

---

## Spatial Canvas API (`/api/canvas/*`)

The Spatial Canvas router (`/api/canvas/*`, plus `/browser/canvas/{canvas_id}/embed` and `/browser/canvas/explorer`) manages user-scoped canvas sessions, JSON Canvas 1.0 import/export, semantic graph hydration, Smart Frames, AI Convo SSE streaming, and v3.0 Formalize & Narrate workflows. All endpoints require an authenticated user (`get_current_user`).

| Endpoint Group | Endpoints & Methods | Purpose |
|---|---|---|
| **Sessions & Documents** | `GET /api/canvas/sessions/list`, `POST /api/canvas/sessions`, `PATCH/DELETE /api/canvas/sessions/{session_id}`, `PUT /api/canvas/sessions/{session_id}/activate`, `GET/PUT /api/canvas/{canvas_id}` | List, create, rename, delete, activate, load, and save canvas sessions (with optimistic `revision` checks and `urn:sempkm:Canvas` RDF sync) |
| **JSON Canvas & Embeds** | `POST /api/canvas/sessions/import-jsoncanvas`, `GET /api/canvas/sessions/{session_id}/export-jsoncanvas`, `GET /api/canvas/{canvas_id}/embed`, `GET /browser/canvas/{canvas_id}/embed` | Lossless JSON Canvas 1.0 `.canvas` import/export and strict-CSP iframe/dashboard canvas embeds |
| **Graph Hydration & Shelf** | `GET /api/canvas/subgraph`, `POST /api/canvas/nodes-meta`, `GET /api/canvas/body`, `GET /api/canvas/properties`, `POST /api/canvas/nodes-properties`, `GET/PUT /api/canvas/shelf` | Expand neighborhoods, hydrate type/icon/SHACL metadata in batch, read bodies/properties, and persist the cross-canvas Shelf |
| **Links, Frames & Convo** | `POST /api/canvas/resolve-wikilinks`, `POST /api/canvas/batch-edges`, `GET /api/canvas/suggest-predicates`, `GET /api/canvas/smart-frame/presets`, `POST /api/canvas/smart-frame/query`, `POST /api/canvas/suggest-promotion`, `GET /api/canvas/inbound-count`, `GET /api/canvas/expand-facets`, `POST /api/canvas/convo/turn`, `GET /api/canvas/htmx-block`, `GET /api/canvas/proto-shapes`, `POST /api/canvas/attachments`, `GET /api/canvas/attachments/{attachment_id}`, `POST /api/canvas/{canvas_id}/evaluate-rules` | Wikilink edges, Smart Frame live queries, promotion suggestions, AI Convo SSE (`markdown_delta`, `canvas_op`, `done`), htmx Live Blocks, proto-type shapes, image attachments, and server-side style rule / lens evaluation |
| **Formalize & Narrate (v3.0-4)** | `POST /api/canvas/presets/discourse`, `POST /api/canvas/{canvas_id}/structure-lens`, `POST /api/canvas/{canvas_id}/structure-lens/accept`, `POST /api/canvas/{canvas_id}/batch-promote`, `POST /api/canvas/{canvas_id}/extract-property`, `GET/POST /api/canvas/{canvas_id}/graph-diff`, `POST /api/canvas/{canvas_id}/graph-diff/commit`, `POST /api/canvas/{canvas_id}/patterns/detect`, `GET/POST /api/canvas/{canvas_id}/trails`, `PATCH/DELETE /api/canvas/{canvas_id}/trails/{trail_id}`, `POST /api/canvas/{canvas_id}/linearize`, `POST /api/canvas/{canvas_id}/outline-to-tree`, `GET/POST /api/canvas/{canvas_id}/snapshots`, `GET/POST /api/canvas/{canvas_id}/snapshots/{snap_id}/restore`, `GET /api/canvas/{canvas_id}/since-last-visit`, `POST /api/canvas/{canvas_id}/visit` | Discourse synthesis preset, Structure Lens detection/acceptance, atomic Batch Promote, property chip extraction, Assert-vs-Graph diff & commit, recurring pattern detection, RDF Narrative Trails, Linearize/Outline-to-Tree, named Snapshots, and Since-Last-Visit diffing |

---

**Previous:** [Chapter 32: Workspace Personas](32-personas.md) | **Next:** [Chapter 34: Browser Extension](34-browser-extension.md)
