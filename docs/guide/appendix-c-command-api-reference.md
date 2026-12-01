# Appendix C: Command API Reference

This appendix provides a complete reference for the SemPKM Command API. Write operations flow through `POST /api/commands` (single command or atomic array batch) or `POST /api/commands/bulk` (high-throughput batches with compact event metadata).

## Endpoints

```
POST /api/commands
POST /api/commands/bulk
GET  /api/commands/body-hash?iri=<iri>[&predicate=<pred>][&target_graph=<graph>]
POST /api/commands/grants/principals
GET  /api/commands/grants/principals
POST /api/commands/grants
GET  /api/commands/grants
GET  /api/commands/grants/{grant_id}
PATCH /api/commands/grants/{grant_id}
DELETE /api/commands/grants/{grant_id}
GET  /api/commands/grants/provenance[?actor=<iri>&delegator=<iri>&plan=<iri>]
Content-Type: application/json
```

**Authentication:** Requires `owner` or `member` role (`guest` receives `403`) via either:

- **Session cookie (`sempkm_session`):** Checked first if present; bypasses API token scope checks and grant evaluation.
- **Bearer API token (`Authorization: Bearer <token>`):** Supports personal user API tokens (`commands:execute` or `*` scope), per-app HS256 JWTs, agent HS256 JWTs, and registered `AgentPrincipal` Bearer tokens. See [Chapter 33: API Surface](33-api-surface.md) for token creation (`POST /api/auth/tokens` or **Settings > Virtual Filesystem > Generate API Token**).
- **Agent / Service Grant Enforcement:** Authenticated agent/service principals (and registered app principals) are evaluated against SQLite/SHACL `command_grants` before dispatch (command type, `target_graph`, `sh:targetClass`, permitted predicates, `effect_class`, `delegator_user_iri`, `expires_at`, and atomic `remaining_budget`). Any failure returns `403 Forbidden` with structured `violations`. Supply optional `X-SemPKM-Grant-Id` to target a specific grant; authorized responses include `X-SemPKM-Grant-IRI` and `X-SemPKM-Remaining-Budget` headers.

**Rate limits (`POST /api/commands` & `POST /api/commands/bulk`):** `20/minute` for personal Bearer/API callers (`api:<ip>`), `120/minute` for browser session callers (`session:<ip>`), and a dedicated `120/minute` default service tier (`service:<agent_iri>:<ip>`, configurable via `SEMPKM_SERVICE_RATE_LIMIT` or per-principal `rate_limit`) for authenticated agent/app/service principals.

**Batch semantics:** When an array of commands is submitted, all commands are committed atomically as a single event. If any command fails, none are applied.

## Request Format

### Single Command (`POST /api/commands`)

```json
{
  "command": "object.create",
  "slot": "alice",
  "target_graph": "urn:sempkm:shared:team-kb",
  "idempotency_key": "req-01J...",
  "params": { ... }
}
```

- `slot` *(string, optional, `object.create` and `object.upsert` only)*: Binds the resulting IRI to `<name>` for `@slot:<name>` references later in the batch.
- `target_graph` *(string, optional, `POST /api/commands` only)*: Target named graph IRI (defaults to `urn:sempkm:current`). When targeting a shared graph (`urn:sempkm:shared:...`), triggers federation sync alerts to remote members.
- `idempotency_key` *(string, optional, `POST /api/commands` only)*: Client deduplication key (alternatively passed via the `Idempotency-Key` HTTP header), scoped per authenticated principal. Re-sending the same key and canonical payload returns `200 OK` with `"idempotent_replay": true`; re-sending the same key with a different payload returns `409 Conflict`.

### Batch (Array) of Commands (`POST /api/commands`)

Must contain at least one command (empty arrays `[]` are rejected with HTTP 400). On a batch array, an optional `target_graph` on the first command object (`body[0]`) applies to the entire batch:

```json
[
  { "command": "object.create", "slot": "alice", "params": { ... } },
  { "command": "object.patch", "params": { "iri": "@slot:alice", "properties": { ... } } }
]
```

### Batch IRI Resolution (`@slot:<name>`)

Commands in a batch (`POST /api/commands` or `POST /api/commands/bulk`) can reference an IRI created or upserted earlier in the same batch using `"@slot:<name>"` in these fields:

| Command | Slot-Resolvable Fields |
|---|---|
| `edge.create` | `params.source`, `params.target` |
| `body.set` | `params.iri` |
| `body.diff` | `params.iri` |
| `object.patch` | `params.iri` |
| `object.upsert` | `params.iri` |
| `object.delete` | `params.iri` |

Unresolved slot references fail with HTTP 400 (`"Unresolved slot reference: @slot:<name>"`).

### Bulk Request (`POST /api/commands/bulk`)

Commits up to **1,000** commands atomically using `EventStore.commit_bulk()`, writing a compact `sempkm:BulkEvent` (~10 summary triples regardless of batch size) instead of per-operation metadata. Does not accept `target_graph`.

```json
{
  "summary": "Initial import",
  "source": "sync-script",
  "commands": [
    { "command": "object.create", "slot": "p1", "params": { ... } },
    { "command": "body.set", "params": { "iri": "@slot:p1", "body": "..." } }
  ]
}
```

| Field | Type | Required | Description |
|---|---|---|---|
| `commands` | array | Yes | Non-empty array of command objects (max 1,000 operations; exceeding 1,000 returns HTTP 400). |
| `summary` | string | No | Summary description stored on the `sempkm:BulkEvent` (default `""`). |
| `source` | string | No | Caller/source identifier stored on the `sempkm:BulkEvent` (default `""`). |

## Response Format

### `POST /api/commands` (`CommandResponse`)

```json
{
  "results": [
    {
      "iri": "https://example.org/data/Person/alice-chen",
      "event_iri": "urn:sempkm:event:2026-01-15T09:00:00.000Z:abc123",
      "command": "object.create"
    }
  ],
  "event_iri": "urn:sempkm:event:2026-01-15T09:00:00.000Z:abc123",
  "timestamp": "2026-01-15T09:00:00.000Z",
  "idempotent_replay": false
}
```

| Field | Type | Description |
|-------|------|-------------|
| `results` | array | One result per command in the request, in order. |
| `results[].iri` | string | The IRI of the created or modified resource. |
| `results[].event_iri` | string | The event graph IRI for this operation. |
| `results[].command` | string | The command type that was executed. |
| `event_iri` | string | The shared event graph IRI for the entire batch. |
| `timestamp` | string | ISO 8601 timestamp of the event. |
| `idempotent_replay` | boolean | `true` when replaying a prior committed response for the same `idempotency_key`. |

### `POST /api/commands/bulk`

```json
{
  "event_iri": "urn:sempkm:event:2026-01-15T09:00:00.000Z:abc123",
  "timestamp": "2026-01-15T09:00:00.000Z",
  "operation_count": 2,
  "affected_count": 2
}
```

### Error Responses

| Status | Body | Cause |
|--------|------|-------|
| 400 | `{ "error": "..." }` | Invalid request body, empty command batch (`[]`), unresolved `@slot:<name>`, bulk batch > 1,000 operations, missing required fields, or malformed JSON. |
| 401 | `{ "detail": "..." }` | Not authenticated (missing/expired session cookie or invalid/expired Bearer token). |
| 403 | `{ "detail": "..." }` | Insufficient role (requires `owner` or `member`) or Bearer token lacking `commands:execute` scope. |
| 404 | `{ "error": "..." }` | Target object not found (e.g., `object.delete` on an IRI with no triples in the target graph). |
| 409 | `{ "error": "...", ... }` | Optimistic concurrency conflict (`expected_hash` / `if_match` mismatch on `body.set` / `body.diff`), or `idempotency_key` reused with a different command payload (`idempotency_key`, `event_iri`). |
| 429 | `{ "error": "..." }` | Rate limit exceeded (`20/min` Bearer vs `120/min` session on `/api/commands`). |
| 500 | `{ "error": "..." }` | Internal server error during command execution. |

---

## Command Types

### object.create

Creates a new RDF object with a minted IRI, a type triple, and property triples.

**Parameters:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `type` | string | Yes | The RDF type local name (e.g., `"Person"`, `"Note"`, `"Project"`) or full IRI. |
| `iri` | string | No | Optional client-supplied deterministic IRI (validated). If omitted, an IRI is minted from `type` and `slug`. |
| `slug` | string | No | Human-readable slug for the object IRI. If omitted, a UUID is generated (ignored if `iri` is provided). |
| `properties` | object | No | Key-value pairs of predicate-to-value mappings. Keys can be compact IRIs (e.g., `"dcterms:title"`), full IRIs, or bare local names. |

Also accepts an optional top-level `"slot": "<name>"` field on the command object to bind the resulting IRI for `@slot:<name>` batch references.

**Predicate Resolution:**

- Full IRIs (`http://...`, `https://...`, `urn:...`) are used as-is.
- Compact IRIs with known prefixes (`dcterms:title`, `foaf:name`, `schema:url`) are expanded using the system's common prefix mappings.
- Bare local names (`title`) are prefixed with `BASE_NAMESPACE`.

**Value Resolution:**

- Strings starting with `http://`, `https://`, or `urn:` are treated as IRI references (`URIRef`).
- Valid ISO 8601 date (`YYYY-MM-DD`) and datetime (`YYYY-MM-DDTHH:MM:SS...`) strings become typed `xsd:date` or `xsd:dateTime` literals; other strings become string literals.
- Numbers become typed numeric literals and booleans become `xsd:boolean` literals.
- For predicates governed by installed SHACL property shapes (`sh:datatype`, `sh:class`, `sh:nodeKind`), SemPKM aligns typed literals and IRI references with the declared SHACL property type, falling back to automatic literal/IRI inference for untyped or custom properties.

**Example Request:**

```json
{
  "command": "object.create",
  "params": {
    "type": "Person",
    "slug": "alice-chen",
    "properties": {
      "foaf:name": "Alice Chen",
      "foaf:mbox": "alice@example.com",
      "schema:jobTitle": "Lead Developer",
      "schema:worksFor": "SemPKM Labs"
    }
  }
}
```

**Example Response:**

```json
{
  "results": [
    {
      "iri": "https://example.org/data/Person/alice-chen",
      "event_iri": "urn:sempkm:event:2026-01-15T09:00:00.000Z:a1b2c3",
      "command": "object.create"
    }
  ],
  "event_iri": "urn:sempkm:event:2026-01-15T09:00:00.000Z:a1b2c3",
  "timestamp": "2026-01-15T09:00:00.000Z"
}
```

---

### object.upsert

Idempotently creates or updates an object at a deterministic client-supplied IRI. Replaces `rdf:type` and any specified predicates in `properties`, updates `dcterms:modified`, and preserves any existing `dcterms:created` triple without duplicating it (including across earlier commands in the same batch). Also accepts an optional top-level `"slot": "<name>"` field.

**Parameters:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `iri` | string | Yes | Deterministic full IRI of the object to create or update (supports `@slot:<name>`). |
| `type` | string | Yes | The RDF type local name or full IRI. |
| `properties` | object | No | Key-value pairs of predicate-to-value mappings. Same resolution rules as `object.create`. |

---

### object.patch

Updates specified properties on an existing object. Only the listed properties are changed; all other properties remain untouched. For each property, the old value is deleted and the new value is inserted.

**Parameters:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `iri` | string | Yes | The full IRI of the object to patch (supports `@slot:<name>`). |
| `properties` | object | Yes | Key-value pairs of predicate-to-new-value mappings. Same resolution rules as `object.create`. |

**Example Request:**

```json
{
  "command": "object.patch",
  "params": {
    "iri": "https://example.org/data/Person/alice-chen",
    "properties": {
      "schema:jobTitle": "Principal Architect",
      "schema:worksFor": "SemPKM Inc."
    }
  }
}
```

**Example Response:**

```json
{
  "results": [
    {
      "iri": "https://example.org/data/Person/alice-chen",
      "event_iri": "urn:sempkm:event:2026-02-10T14:30:00.000Z:d4e5f6",
      "command": "object.patch"
    }
  ],
  "event_iri": "urn:sempkm:event:2026-02-10T14:30:00.000Z:d4e5f6",
  "timestamp": "2026-02-10T14:30:00.000Z"
}
```

---

### object.delete

Deletes an existing object by removing all outbound triples (`<iri> ?p ?o`), inbound references (`?s ?p <iri>`), and any `sempkm:Edge` resources referencing `iri` from `urn:sempkm:current` (or `target_graph`). The deleted triples are recorded in the immutable event graph so the operation is reversible via Event Log Undo (`object.delete.undo`). Returns HTTP 404 if no triples exist for `iri`.

**Parameters:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `iri` | string | Yes | Full IRI of the object to delete (supports `@slot:<name>`). |

**Example Request:**

```json
{
  "command": "object.delete",
  "params": {
    "iri": "https://example.org/data/Person/alice-chen"
  }
}
```

**Example Response:**

```json
{
  "results": [
    {
      "iri": "https://example.org/data/Person/alice-chen",
      "event_iri": "urn:sempkm:event:2026-02-10T14:40:00.000Z:z9y8x7",
      "command": "object.delete"
    }
  ],
  "event_iri": "urn:sempkm:event:2026-02-10T14:40:00.000Z:z9y8x7",
  "timestamp": "2026-02-10T14:40:00.000Z"
}
```

---

### body.set

Sets or replaces the Markdown body content of an object. Uses the `sempkm:body` predicate by default, but an alternative predicate can be specified (e.g., a model-specific body property like `bpkm:body`).

**Parameters:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `iri` | string | Yes | The full IRI of the object (supports `@slot:<name>`). |
| `body` | string | Yes | The Markdown content to set as the body. |
| `predicate` | string | No | Override the body predicate. Defaults to `urn:sempkm:body`. If a model-specific predicate is provided, any leftover value under the canonical `sempkm:body` predicate is also cleaned up. |
| `expected_hash` | string | No | Optional SHA-256 hex digest of the expected current body (`409 Conflict` on mismatch; empty string `""` matches an absent body). |
| `if_match` | string | No | Optional alias for `expected_hash` (accepts HTTP ETag-style quoted hex strings). |

Successful `body.set` responses also set the `X-SemPKM-Body-Hash` header (and `ETag` on single-command requests). Use `GET /api/commands/body-hash?iri=...` to read the current server-side SHA-256 body hash before writing.

**Example Request:**

```json
{
  "command": "body.set",
  "params": {
    "iri": "https://example.org/data/Note/architecture-decision",
    "body": "# Architecture Decision\n\nWe chose event sourcing for the persistence layer.\n\n## Key Points\n- Full audit trail\n- Temporal queries\n- Undo support"
  }
}
```

**Example Response:**

```json
{
  "results": [
    {
      "iri": "https://example.org/data/Note/architecture-decision",
      "event_iri": "urn:sempkm:event:2026-01-18T14:30:00.000Z:g7h8i9",
      "command": "body.set"
    }
  ],
  "event_iri": "urn:sempkm:event:2026-01-18T14:30:00.000Z:g7h8i9",
  "timestamp": "2026-01-18T14:30:00.000Z"
}
```

---

### body.diff

Records an incremental body diff (`sempkm:bodyDiff`) in the event graph while materializing the full new Markdown body identically to `body.set`.

**Parameters:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `iri` | string | Yes | The full IRI of the object (supports `@slot:<name>`). |
| `body` | string | Yes | The full new Markdown content (materialized to the target body predicate). |
| `diff_text` | string | Yes | Unified diff string stored in the event graph under `sempkm:bodyDiff`. |
| `predicate` | string | No | Override the body predicate. Defaults to `urn:sempkm:body`. |
| `expected_hash` | string | No | Optional SHA-256 hex digest of the expected current body (`409 Conflict` on mismatch). |
| `if_match` | string | No | Optional alias for `expected_hash` (accepts HTTP ETag-style quoted hex strings). |

---

### edge.create

Creates a first-class edge resource with its own IRI. Edges represent typed relationships between objects and can carry optional annotation properties.

The edge resource stores:
- `rdf:type` as `sempkm:Edge`
- `sempkm:source` -- the source object IRI
- `sempkm:target` -- the target object IRI
- `sempkm:predicate` -- the relationship type IRI
- Any additional annotation properties

**Parameters:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `source` | string | Yes | Full IRI of the source object (supports `@slot:<name>`). |
| `target` | string | Yes | Full IRI of the target object (supports `@slot:<name>`). |
| `predicate` | string | Yes | The relationship type. Can be a compact IRI (e.g., `"bpkm:hasParticipant"`) or full IRI. |
| `properties` | object | No | Optional annotation properties on the edge resource itself (e.g., a label, weight, or timestamp). |

**Example Request:**

```json
{
  "command": "edge.create",
  "params": {
    "source": "https://example.org/data/Project/sempkm-dev",
    "target": "https://example.org/data/Person/alice-chen",
    "predicate": "bpkm:hasParticipant",
    "properties": {
      "rdfs:label": "Lead Developer assignment"
    }
  }
}
```

**Example Response:**

```json
{
  "results": [
    {
      "iri": "https://example.org/data/edge/j0k1l2",
      "event_iri": "urn:sempkm:event:2026-01-15T09:05:00.000Z:m3n4o5",
      "command": "edge.create"
    }
  ],
  "event_iri": "urn:sempkm:event:2026-01-15T09:05:00.000Z:m3n4o5",
  "timestamp": "2026-01-15T09:05:00.000Z"
}
```

---

### edge.patch

Updates annotation properties on an existing edge resource. The structural properties (`source`, `target`, `predicate`) are immutable and cannot be changed after creation.

**Parameters:**

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `iri` | string | Yes | The full IRI of the edge resource to patch. |
| `properties` | object | Yes | Key-value pairs of annotation properties to update. Same resolution rules as `object.patch`. |

**Example Request:**

```json
{
  "command": "edge.patch",
  "params": {
    "iri": "https://example.org/data/edge/j0k1l2",
    "properties": {
      "rdfs:label": "Architecture Lead assignment",
      "dcterms:modified": "2026-02-10T14:30:00Z"
    }
  }
}
```

**Example Response:**

```json
{
  "results": [
    {
      "iri": "https://example.org/data/edge/j0k1l2",
      "event_iri": "urn:sempkm:event:2026-02-10T14:35:00.000Z:p6q7r8",
      "command": "edge.patch"
    }
  ],
  "event_iri": "urn:sempkm:event:2026-02-10T14:35:00.000Z:p6q7r8",
  "timestamp": "2026-02-10T14:35:00.000Z"
}
```

---

## Batch Example

Create a Project, a Person, and link them together using `slot` and `@slot:` references in a single atomic transaction:

```json
[
  {
    "command": "object.create",
    "slot": "initiative",
    "params": {
      "type": "Project",
      "slug": "new-initiative",
      "properties": {
        "dcterms:title": "New Initiative",
        "urn:sempkm:model:basic-pkm:status": "active",
        "urn:sempkm:model:basic-pkm:priority": "high"
      }
    }
  },
  {
    "command": "object.create",
    "slot": "dana",
    "params": {
      "type": "Person",
      "slug": "dana-park",
      "properties": {
        "foaf:name": "Dana Park",
        "schema:jobTitle": "Project Manager"
      }
    }
  },
  {
    "command": "edge.create",
    "params": {
      "source": "@slot:initiative",
      "target": "@slot:dana",
      "predicate": "urn:sempkm:model:basic-pkm:hasParticipant"
    }
  }
]
```

All three commands share a single event graph and timestamp. If any one fails, none are applied.

## Common Prefix Mappings

These prefixes are recognized in compact IRIs throughout the Command API:

| Prefix    | Namespace                                           |
|-----------|-----------------------------------------------------|
| `rdf`     | `http://www.w3.org/1999/02/22-rdf-syntax-ns#`       |
| `rdfs`    | `http://www.w3.org/2000/01/rdf-schema#`              |
| `owl`     | `http://www.w3.org/2002/07/owl#`                     |
| `xsd`     | `http://www.w3.org/2001/XMLSchema#`                  |
| `sh`      | `http://www.w3.org/ns/shacl#`                        |
| `sempkm`  | `urn:sempkm:`                                        |
| `schema`  | `https://schema.org/`                                |
| `dcterms` | `http://purl.org/dc/terms/`                          |
| `skos`    | `http://www.w3.org/2004/02/skos/core#`               |
| `foaf`    | `http://xmlns.com/foaf/0.1/`                         |
| `prov`    | `http://www.w3.org/ns/prov#`                         |
| `ldp`     | `http://www.w3.org/ns/ldp#`                          |
| `as`      | `https://www.w3.org/ns/activitystreams#`             |
| `gist`    | `https://w3id.org/semanticarts/ns/ontology/gist/`    |

> **Note:** Model-specific prefixes (like `bpkm:` for the Basic PKM model) are not included in the common prefix map. Use the full namespace IRI for model-specific properties (e.g., `urn:sempkm:model:basic-pkm:status` instead of `bpkm:status`).

## Webhook Events

After successful command execution, SemPKM dispatches webhook events for registered subscribers:

| Command | Webhook Event Type |
|---------|-------------------|
| `object.create` | `object.changed` |
| `object.upsert` | `object.changed` |
| `object.patch` | `object.changed` |
| `object.delete` | `object.changed` |
| `body.set` | `object.changed` |
| `body.diff` | `object.changed` |
| `edge.create` | `edge.changed` |
| `edge.patch` | `edge.changed` |

Webhook payloads include the `event_iri`, `command` type, and `timestamp`.

## See Also

- [The Command API](18-command-api.md) -- conceptual guide to the command system
- [Webhooks](13-webhooks.md) -- configuring webhook integrations
- [The Data Model](17-data-model.md) -- how commands map to RDF triples and events

---

**Previous:** [Appendix B: Keyboard Shortcut Reference](appendix-b-keyboard-shortcuts.md) | **Next:** [Appendix D: Glossary](appendix-d-glossary.md)
