# Chapter 18: The Command API

All writes in SemPKM flow through the Command API: `POST /api/commands` (and its
high-throughput sibling `POST /api/commands/bulk`). Whether you click Save in the
workspace or send a request from a script, the same command pipeline processes the
change, creates an immutable event, and updates the current state graph atomically.

This chapter covers how to use the Command API for scripting, automation, and
integration. You will learn the available commands, how batching, `@slot:` IRI
resolution, and bulk commits work, and how to authenticate with Bearer API tokens
or session cookies.

---

## Overview

The Command API follows a simple pattern:

1. Send a `POST` request to `/api/commands` (or `/api/commands/bulk`) with a JSON body.
2. Each command contains a `command` field (the discriminator) and a `params` object.
3. All commands in the request execute atomically -- they share a single event
   and transaction. If any command fails, none are applied.
4. `POST /api/commands` returns a `results` array, the shared `event_iri`, and a
   `timestamp`. `POST /api/commands/bulk` returns compact summary counts instead of
   per-operation results.

### Single Command

```json
{
  "command": "object.create",
  "params": {
    "type": "Note",
    "slug": "standup-notes",
    "properties": {
      "rdfs:label": "Standup Notes"
    }
  }
}
```

### Batch Commands

Send an array of commands to `POST /api/commands` to execute them all in a
single atomic transaction:

```json
[
  {
    "command": "object.create",
    "slot": "standup",
    "params": {
      "type": "Note",
      "slug": "standup-notes",
      "properties": {
        "rdfs:label": "Standup Notes"
      }
    }
  },
  {
    "command": "body.set",
    "params": {
      "iri": "@slot:standup",
      "body": "# Standup Notes\n\nDaily standup log."
    }
  }
]
```

All commands in a batch share a single event graph. If any command fails,
the entire batch is rolled back. Batches must contain at least one command;
an empty array (`[]`) is rejected with HTTP 400 so no empty event is recorded.

### Batch IRI Resolution (`slot` and `@slot:<name>`)

When creating objects with server-minted UUIDs (or when you do not want to
precompute IRIs), bind a temporary name on `object.create` or `object.upsert`
using the top-level `"slot"` field (alongside `"command"` and `"params"`).
Subsequent commands in the same batch (on both `/api/commands` and
`/api/commands/bulk`) can reference that minted IRI with `"@slot:<name>"`:

| Command | Fields supporting `"@slot:<name>"` |
|---|---|
| `edge.create` | `params.source`, `params.target` |
| `body.set` | `params.iri` |
| `body.diff` | `params.iri` |
| `object.patch` | `params.iri` |
| `object.upsert` | `params.iri` |
| `object.delete` | `params.iri` |

Slots are resolved in order during batch execution. Referencing a slot that was
not bound by an earlier `object.create` or `object.upsert` in the same request
fails with HTTP 400 (`Unresolved slot reference: @slot:<name>`).

### Targeting a Named Graph (`target_graph`)

`POST /api/commands` accepts an optional `"target_graph"` string on a single
command object, or on the first object in a batch array, to materialize writes
into a specific named graph instead of the default `urn:sempkm:current` graph:

```json
{
  "command": "object.create",
  "target_graph": "urn:sempkm:shared:team-notes",
  "params": {
    "type": "Note",
    "slug": "shared-agenda",
    "properties": { "rdfs:label": "Team Agenda" }
  }
}
```

When `target_graph` begins with `urn:sempkm:shared:`, SemPKM also notifies
remote federation members of the change after commit.

### Idempotent Retries (`Idempotency-Key` / `idempotency_key`)

`POST /api/commands` accepts an optional idempotency key so retries after
network timeouts or crashes never commit duplicate events:

- Supply it via the **`Idempotency-Key`** HTTP header or the JSON **`idempotency_key`**
  field (on a single command object or on the first object of a batch array).
- Keys are **scoped per authenticated principal** (user or app), so one caller
  cannot probe or collide with another caller's keys.
- Re-submitting the **same key with an identical canonical payload** returns
  **HTTP `200 OK`** with the original `event_iri`, `timestamp`, `results`, and
  `"idempotent_replay": true` without creating a new event or re-mutating state
  (persisted in RDF4J event metadata across server restarts).
- Re-submitting the **same key with a different command payload** by the same
  principal is rejected with **HTTP `409 Conflict`**.
- The Python SDK's `CommandClient.execute(..., idempotency_key="...")` and
  `CommandClient.set_body(..., idempotency_key="...")` forward this header automatically.

### Bulk Command Endpoint (`POST /api/commands/bulk`)

For large imports or sync jobs, use `POST /api/commands/bulk`. While
`POST /api/commands` records per-operation metadata in the event graph (~5 triples
per operation), `/api/commands/bulk` records a compact `sempkm:BulkEvent` (~10
summary triples regardless of batch size) while materializing the exact same
data triples into `urn:sempkm:current`.

**Request body:**

| Field | Type | Required | Description |
|---|---|---|---|
| `commands` | array | Yes | Non-empty array of command objects (up to **1,000** operations per request) |
| `summary` | string | No | Human-readable summary stored on the bulk event (default `""`) |
| `source` | string | No | Identifier for the caller/import source (default `""`) |

Batches exceeding **1,000** operations are rejected with HTTP 400. Note that
`/api/commands/bulk` does not accept `target_graph` (it always materializes to
`urn:sempkm:current`) and returns summary counts rather than a `results` array:

```json
{
  "event_iri": "urn:sempkm:event:a1b2c3d4-...",
  "timestamp": "2026-02-24T14:32:07.123456+00:00",
  "operation_count": 2,
  "affected_count": 2
}
```

---

## Command Reference

### `object.create`

Creates a new object with a minted IRI, an `rdf:type` triple, and optional
property triples.

**Parameters:**

| Parameter    | Type              | Required | Description                                         |
|--------------|-------------------|----------|-----------------------------------------------------|
| `type`       | string            | Yes      | The type local name (e.g., `"Note"`, `"Person"`) or full IRI |
| `iri`        | string or null    | No       | Optional deterministic IRI (validated); minted if omitted |
| `slug`       | string or null    | No       | Human-readable slug for the IRI; UUID if omitted (ignored if `iri` is given) |
| `properties` | object            | No       | Predicate-value pairs (compact IRI or full IRI keys)  |

You can also include an optional top-level `"slot": "<name>"` field on the
command object (alongside `"command"` and `"params"`) to bind the resulting IRI
for `@slot:<name>` references later in the same batch.

**IRI minting:** If `iri` is omitted, the new object's IRI follows the pattern
`{base_namespace}/{type}/{slug-or-uuid}`. For example, with the default
namespace and `type: "Note"`, `slug: "standup-notes"`:

```
https://example.org/data/Note/standup-notes
```

**Property keys** can use compact IRIs (`rdfs:label`, `schema:dateCreated`) or
full IRIs (`http://xmlns.com/foaf/0.1/name`). SemPKM resolves compact IRIs using
the built-in prefix registry. Bare local names (no colon) are treated as terms
under the base data namespace.

**Property values** are converted to typed RDF terms:

- Strings starting with `http://`, `https://`, or `urn:` become IRI references (`URIRef`).
- Valid ISO 8601 date (`YYYY-MM-DD`) and datetime (`YYYY-MM-DDTHH:MM:SS...`) strings become typed `xsd:date` or `xsd:dateTime` literals; other strings become string literals.
- Numbers become typed numeric literals (`xsd:integer` or `xsd:double`), and booleans become `xsd:boolean` literals.
- When a predicate is governed by an installed SHACL property shape (`sh:datatype`, `sh:class`, or `sh:nodeKind`), SemPKM aligns typed literals and IRI references with the declared SHACL property type, falling back to automatic literal/IRI inference for untyped or custom properties.

**Example:**

```json
{
  "command": "object.create",
  "slot": "alice",
  "params": {
    "type": "Person",
    "slug": "alice",
    "properties": {
      "rdfs:label": "Alice Johnson",
      "schema:email": "alice@example.com"
    }
  }
}
```

---

### `object.upsert`

Idempotently creates or updates an object at a caller-supplied deterministic IRI.
If the object does not exist yet, it is created with `dcterms:created` and
`dcterms:modified`. If it already exists, `rdf:type` and the specified properties
are replaced, `dcterms:modified` is updated, and any existing `dcterms:created`
timestamp is preserved without duplication (including across earlier commands in
the same batch).

**Parameters:**

| Parameter    | Type   | Required | Description                                              |
|--------------|--------|----------|----------------------------------------------------------|
| `iri`        | string | Yes      | Deterministic full IRI of the object (supports `@slot:<name>`) |
| `type`       | string | Yes      | The type local name or full IRI                          |
| `properties` | object | No       | Predicate-value pairs to set (replaces specified predicates) |

Like `object.create`, `object.upsert` also accepts an optional top-level
`"slot": "<name>"` field to bind its `iri` for downstream commands in a batch.

**Example:**

```json
{
  "command": "object.upsert",
  "params": {
    "iri": "https://example.org/data/Person/alice",
    "type": "Person",
    "properties": {
      "rdfs:label": "Alice Johnson",
      "schema:jobTitle": "Staff Engineer"
    }
  }
}
```

---

### `object.patch`

Updates one or more properties on an existing object. Only the specified properties
are changed; all other properties remain untouched. For each property, the old
value is deleted and the new value is inserted.

**Parameters:**

| Parameter    | Type   | Required | Description                                           |
|--------------|--------|----------|-------------------------------------------------------|
| `iri`        | string | Yes      | The full IRI of the object to patch (supports `@slot:<name>`) |
| `properties` | object | Yes      | Predicate-value pairs to update (same format as create) |

**Example -- rename a Project:**

```json
{
  "command": "object.patch",
  "params": {
    "iri": "https://example.org/data/Project/q1-planning",
    "properties": {
      "rdfs:label": "Q1 Planning 2026"
    }
  }
}
```

> **Note:** `object.patch` replaces the entire value for each specified
> predicate. If an object has multiple values for a predicate and you patch it,
> all existing values for that predicate are removed and replaced with the
> single new value.

---

### `object.delete`

Deletes an existing object and records a reversible event in the EventStore.
SemPKM queries all outbound triples (`<iri> ?p ?o`), inbound references
(`?s ?p <iri>`), and any `sempkm:Edge` resources whose source or target is
`iri`, removes them from the current state graph (or `target_graph`), and stores
the deleted triple snapshot in the immutable event graph so the deletion can be
reversed via Event Log Undo (`POST /browser/events/{event_iri}/undo`, which
records a compensating `object.delete.undo` event and is enabled directly in the
Event Log UI). Same-batch `@slot:<name>` creation or upsert followed by
`object.delete` cleanly resolves pending triples and prunes their inserts so
deleted objects are not re-materialized. Returns HTTP 404 if no triples exist
for `iri`.

**Parameters:**

| Parameter | Type | Required | Description |
|---|---|---|---|
| `iri` | string | Yes | The full IRI of the object to delete (supports `@slot:<name>`) |

**Example:**

```json
{
  "command": "object.delete",
  "params": {
    "iri": "https://example.org/data/Note/standup-notes"
  }
}
```

---

### `body.set`

Sets or replaces the Markdown body content of an object. The body is stored as
a string literal under the `sempkm:body` predicate (or a model-specific body
predicate if overridden).

**Parameters:**

| Parameter       | Type           | Required | Description                                         |
|-----------------|----------------|----------|-----------------------------------------------------|
| `iri`           | string         | Yes      | The full IRI of the object (supports `@slot:<name>`) |
| `body`          | string         | Yes      | The Markdown content                                  |
| `predicate`     | string or null | No       | Override the body predicate (defaults to `sempkm:body`) |
| `expected_hash` | string or null | No       | Optional SHA-256 hex digest for optimistic concurrency; returns `409 Conflict` on mismatch |
| `if_match`      | string or null | No       | Optional alias for `expected_hash` (accepts quoted ETag-style hex strings) |

**Example:**

```json
{
  "command": "body.set",
  "params": {
    "iri": "https://example.org/data/Note/standup-notes",
    "body": "# Standup Notes\n\n## 2026-02-24\n\n- Completed API docs\n- Started testing",
    "expected_hash": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
  }
}
```

If the object already has a body, the old body is deleted and replaced. If a
`predicate` is specified and it differs from the canonical `sempkm:body`, any
leftover value under `sempkm:body` is also cleaned up to avoid duplication.

**Optimistic Concurrency & Server-Side Body Hash:**

- Call `GET /api/commands/body-hash?iri=<iri>` (optional `predicate` / `target_graph`)
  to retrieve the current stored body's lowercase SHA-256 hex digest (`body_hash`,
  `exists`, and `X-SemPKM-Body-Hash` header).
- Successful `body.set` / `body.diff` responses include `X-SemPKM-Body-Hash` (and
  `ETag` for single-command writes) with the new SHA-256 hex digest.
- Passing `expected_hash` or `if_match` is optional — omitting both keeps `body.set`
  unconditional. When supplied, if the stored body hash differs (or an absent body
  receives a non-empty expected hash), the entire command or batch fails with
  **HTTP `409 Conflict`** containing `current_hash` and `expected_hash`.

---

### `body.diff`

Records an incremental Markdown body diff in the event graph while materializing
the updated full body identically to `body.set`. Used by editors that preserve
unified diffs in the audit log.

**Parameters:**

| Parameter       | Type           | Required | Description                                         |
|-----------------|----------------|----------|-----------------------------------------------------|
| `iri`           | string         | Yes      | The full IRI of the object (supports `@slot:<name>`) |
| `body`          | string         | Yes      | The full new Markdown body content (materialized)    |
| `diff_text`     | string         | Yes      | Unified diff text stored via `sempkm:bodyDiff` in the event graph |
| `predicate`     | string or null | No       | Override the body predicate (defaults to `sempkm:body`) |
| `expected_hash` | string or null | No       | Optional SHA-256 hex digest for optimistic concurrency (`409 Conflict` on mismatch) |
| `if_match`      | string or null | No       | Optional alias for `expected_hash` (accepts quoted ETag-style hex strings) |

---

### `edge.create`

Creates a typed relationship between two objects. Edges in SemPKM are first-class
resources with their own IRIs, enabling annotation properties (e.g., weight,
notes, timestamps) on the relationship itself.

**Parameters:**

| Parameter    | Type   | Required | Description                                              |
|--------------|--------|----------|----------------------------------------------------------|
| `source`     | string | Yes      | The source object IRI (supports `@slot:<name>`)           |
| `target`     | string | Yes      | The target object IRI (supports `@slot:<name>`)           |
| `predicate`  | string | Yes      | The relationship type (compact or full IRI)                |
| `properties` | object | No       | Optional annotation properties on the edge resource        |

The edge resource is created with:

- `rdf:type sempkm:Edge`
- `sempkm:source` pointing to the source object
- `sempkm:target` pointing to the target object
- `sempkm:predicate` storing the relationship type IRI
- Any additional annotation properties

**Example -- link a Person to a Project:**

```json
{
  "command": "edge.create",
  "params": {
    "source": "https://example.org/data/Person/alice",
    "target": "https://example.org/data/Project/q1-planning",
    "predicate": "schema:memberOf",
    "properties": {
      "rdfs:label": "Team Lead",
      "schema:startDate": "2026-01-15"
    }
  }
}
```

> **Tip:** The `source`, `target`, and `predicate` of an edge are immutable after
> creation. To change a relationship's direction or type, delete the edge (undo
> the `edge.create` event) and create a new one.

---

### `edge.patch`

Updates annotation properties on an existing edge resource. Cannot modify the
source, target, or predicate -- those are immutable.

**Parameters:**

| Parameter    | Type   | Required | Description                                     |
|--------------|--------|----------|-------------------------------------------------|
| `iri`        | string | Yes      | The edge resource IRI                             |
| `properties` | object | Yes      | Annotation properties to update                   |

**Example:**

```json
{
  "command": "edge.patch",
  "params": {
    "iri": "https://example.org/data/Edge/550e8400-e29b-41d4-a716-446655440000",
    "properties": {
      "rdfs:label": "Project Lead"
    }
  }
}
```

---

## Response Format

A successful `POST /api/commands` response (HTTP 200) returns a `CommandResponse` with four fields:

```json
{
  "results": [
    {
      "iri": "https://example.org/data/Note/standup-notes",
      "event_iri": "urn:sempkm:event:a1b2c3d4-...",
      "command": "object.create"
    }
  ],
  "event_iri": "urn:sempkm:event:a1b2c3d4-...",
  "timestamp": "2026-02-24T14:32:07.123456+00:00",
  "idempotent_replay": false
}
```

| Field               | Description                                                   |
|---------------------|---------------------------------------------------------------|
| `results`           | Array with one entry per command: the affected IRI, event IRI, and command type |
| `event_iri`         | The shared event graph IRI (same for all commands in a batch) |
| `timestamp`         | ISO 8601 UTC timestamp of the commit                          |
| `idempotent_replay` | `true` when replaying a prior committed response for the same `idempotency_key`; otherwise `false` |

A successful `POST /api/commands/bulk` response (HTTP 200) returns summary counts
instead of per-operation results:

```json
{
  "event_iri": "urn:sempkm:event:a1b2c3d4-...",
  "timestamp": "2026-02-24T14:32:07.123456+00:00",
  "operation_count": 25,
  "affected_count": 20
}
```

### Error Responses

| HTTP Status | Meaning                                                    |
|-------------|-----------------------------------------------------------|
| 400         | Invalid request body, empty command batch (`[]`), unresolved `@slot:<name>`, bulk batch exceeding 1,000 operations, malformed JSON, or bad params |
| 401         | Not authenticated (missing/expired session cookie or invalid/expired Bearer token) |
| 403         | Insufficient role (requires `owner` or `member`; `guest` is denied) or Bearer token lacking `commands:execute` scope |
| 404         | Target object not found (e.g., `object.delete` on an IRI with no triples in the target graph) |
| 409         | Optimistic concurrency conflict (`expected_hash` / `if_match` mismatch on `body.set` / `body.diff`, containing `current_hash` and `expected_hash`), or `idempotency_key` reused with a different command payload |
| 429         | Rate limit exceeded on `POST /api/commands` (`20/minute` for Bearer callers; `120/minute` for session cookie callers) |
| 500         | Internal error (transaction rolled back)                    |

Command validation and execution errors return an `error` field (`{"error": "..."}`), while authentication and authorization rejections return `{"detail": "..."}`:

```json
{
  "error": "Unknown command type: object.unknown"
}
```

---

## Authentication

Both `POST /api/commands` and `POST /api/commands/bulk` accept **two** authentication
methods: a **Bearer API token** (recommended for scripts, CLI tools, and external
integrations) or a **session cookie** (`sempkm_session`). Only users with the
`owner` or `member` role can execute commands; `guest` accounts receive HTTP 403.

### Auth Resolution Order & Scopes

If both a `sempkm_session` cookie and an `Authorization: Bearer` header are sent,
SemPKM checks the session cookie first and falls back to the Bearer token if the
cookie is absent or invalid:

- **Bearer API token (`Authorization: Bearer <token>`):** Enforces token scopes.
  The token must include the `commands:execute` scope or the wildcard `*` scope;
  otherwise the request fails with HTTP 403 (`Token lacks required scope: commands:execute`).
- **Session cookie (`sempkm_session`):** Inherits the user's full role permissions
  and bypasses API token scope checks.

### Rate Limits

`POST /api/commands` applies separate rate-limit buckets by caller type:

- **Bearer API token callers (`api:<ip>`):** `20/minute`
- **Browser session callers (`session:<ip>`):** `120/minute`

For large multi-object imports where 20 requests/minute is restrictive, batch up
to 1,000 operations per request via `POST /api/commands/bulk`.

### Bearer API Tokens (Recommended for Scripts)

1. Generate an API token in the web UI under **Settings > Virtual Filesystem > Generate API Token**
   (UI-created tokens default to `*` full access), or create a scoped token via
   `POST /api/auth/tokens` with a session cookie:

   ```bash
   curl -X POST http://localhost:8000/api/auth/tokens \
     -H "Content-Type: application/json" \
     -b cookies.txt \
     -d '{"name": "import-script", "scope": "commands:execute"}'
   ```

   See [Chapter 33: API Surface](33-api-surface.md) for the full list of `VALID_SCOPES`
   and token management endpoints (`GET /api/auth/tokens`, `DELETE /api/auth/tokens/{token_id}`).

2. Send the token in the `Authorization` header:

   ```bash
   curl -X POST http://localhost:8000/api/commands \
     -H "Content-Type: application/json" \
     -H "Authorization: Bearer $TOKEN" \
     -d '{
       "command": "object.create",
       "params": {
         "type": "Note",
         "slug": "scripted-note",
         "properties": {
           "rdfs:label": "Created via API"
         }
       }
     }'
   ```

### Session Cookie (Alternative)

In a browser, the httpOnly `sempkm_session` cookie is sent automatically. To obtain
a session cookie from a script (for example, to call `POST /api/auth/tokens` or
run session-authenticated requests):

1. **Request a magic link.** Send a POST to `/api/auth/magic-link`:

   ```bash
   curl -X POST http://localhost:8000/api/auth/magic-link \
     -H "Content-Type: application/json" \
     -d '{"email": "your@email.com"}'
   ```

   If SMTP is not configured (typical for local instances), the response includes
   the token directly. Otherwise, check your email or the server terminal log.

2. **Verify the token.** Send a POST to `/api/auth/verify` with the token. The
   response sets the `sempkm_session` cookie:

   ```bash
   curl -X POST http://localhost:8000/api/auth/verify \
     -H "Content-Type: application/json" \
     -d '{"token": "the-magic-link-token"}' \
     -c cookies.txt
   ```

3. **Use the cookie in subsequent requests:**

   ```bash
   curl -X POST http://localhost:8000/api/commands \
     -H "Content-Type: application/json" \
     -b cookies.txt \
     -d '{
       "command": "object.create",
       "params": {
         "type": "Note",
         "slug": "scripted-note",
         "properties": {
           "rdfs:label": "Created via API"
         }
       }
     }'
   ```

> **Tip:** Sessions use a sliding window expiration. If you use the session
> regularly, it stays valid. The session is extended when it passes the midpoint
> of its configured lifetime.

---

## Example Workflows

### Create an Object and Set Its Body (with `@slot:`)

Use a batch with `"slot"` and `"@slot:<name>"` to create a Note and set its
Markdown body in a single atomic operation:

```bash
curl -X POST http://localhost:8000/api/commands \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $TOKEN" \
  -d '[
    {
      "command": "object.create",
      "slot": "weekly",
      "params": {
        "type": "Note",
        "slug": "weekly-review",
        "properties": {
          "rdfs:label": "Weekly Review",
          "schema:dateCreated": "2026-02-24"
        }
      }
    },
    {
      "command": "body.set",
      "params": {
        "iri": "@slot:weekly",
        "body": "# Weekly Review\n\n## Accomplishments\n\n- Shipped v2.0\n\n## Next Week\n\n- Plan v2.1"
      }
    }
  ]'
```

### Create Two Objects and Link Them

Create a Person and a Project, then link them using `@slot:` references -- all in
a single transaction (this also works with `-b cookies.txt` instead of the Bearer
header):

```bash
curl -X POST http://localhost:8000/api/commands \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $TOKEN" \
  -d '[
    {
      "command": "object.create",
      "slot": "bob",
      "params": {
        "type": "Person",
        "slug": "bob",
        "properties": { "rdfs:label": "Bob Smith" }
      }
    },
    {
      "command": "object.create",
      "slot": "site",
      "params": {
        "type": "Project",
        "slug": "website-redesign",
        "properties": { "rdfs:label": "Website Redesign" }
      }
    },
    {
      "command": "edge.create",
      "params": {
        "source": "@slot:bob",
        "target": "@slot:site",
        "predicate": "schema:memberOf"
      }
    }
  ]'
```

### Bulk Import with Compact Event Metadata

Use `POST /api/commands/bulk` when importing or syncing up to 1,000 operations in
a single atomic transaction:

```bash
curl -X POST http://localhost:8000/api/commands/bulk \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $TOKEN" \
  -d '{
    "summary": "Nightly CRM sync",
    "source": "crm-importer",
    "commands": [
      {
        "command": "object.upsert",
        "slot": "alice",
        "params": {
          "iri": "https://example.org/data/Person/alice",
          "type": "Person",
          "properties": { "rdfs:label": "Alice Johnson" }
        }
      },
      {
        "command": "body.set",
        "params": {
          "iri": "@slot:alice",
          "body": "Synced from CRM."
        }
      }
    ]
  }'
```

### Update a Property

Change the label of an existing Concept:

```bash
curl -X POST http://localhost:8000/api/commands \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $TOKEN" \
  -d '{
    "command": "object.patch",
    "params": {
      "iri": "https://example.org/data/Concept/event-sourcing",
      "properties": {
        "rdfs:label": "Event Sourcing (CQRS Pattern)"
      }
    }
  }'
```

---

## Agent Principals, SHACL-Constrained Grants & Rate Tiers

SemPKM separates **human session / personal API token writes** (which remain
backward-compatible without requiring a grant) from **agent / service / app
principal writes**, which are governed server-side before command dispatch:

1. **Register an Agent Principal (`POST /api/commands/grants/principals`, owner-only):**
   Creates a persistent `agent_principals` record (e.g., `urn:sempkm:agent:triage`)
   with a delegating user IRI (`delegator_user_iri`) and mints a dedicated
   Bearer token (stored as a SHA-256 hash).
2. **Create a SHACL-Constrained Grant (`POST /api/commands/grants`, owner-only):**
   Constrains every command invoked by the principal across:
   - **Allowed command types** (`allowed_commands` / `sempkm:allowedCommand`)
   - **Target graph** (`target_graph` / `sempkm:targetGraph`, defaulting to `urn:sempkm:current`)
   - **RDF target class** (`allowed_target_classes` / `sh:targetClass` — checked via live SPARQL `rdf:type` lookup on existing subjects for `object.patch`, `object.delete`, `body.set`, `body.diff`)
   - **Permitted predicates** (`permitted_predicates` / `sh:property [ sh:path ... ]`, plus optional `sh:in` and `sh:datatype` constraints in `shacl_shape_turtle`)
   - **Effect class** (`effect_class`: `"reversible"` permits only commands supported by `EventQueryService.build_compensation()`, rejecting `object.upsert`, `body.diff`, and `/api/commands/bulk`)
   - **Delegator user IRI** & **expiry** (`expires_at`)
   - **Atomic SQLite execution budget** (`max_budget` / `remaining_budget`, surviving restarts)
3. **Structured `403 Forbidden` Rejections & Privilege Guard:**
   Any violated constraint returns HTTP `403` with a `violations` array naming
   each failed `constraint`, and never decrements the budget. Agent principals are
   also blocked (`403`) from managing or widening grants under `/api/commands/grants/*`.
4. **Dedicated Service Rate-Limit Tier:**
   Authenticated agent/service/app principals receive an isolated `service:`
   rate-limit bucket on `POST /api/commands` and `POST /api/commands/bulk`
   defaulting to `120/minute` (configurable via `SEMPKM_SERVICE_RATE_LIMIT` or
   per-principal `rate_limit`), distinct from the `20/minute` human personal
   Bearer API token tier (`api:<ip>`) and `120/minute` browser session tier
   (`session:<ip>`).

---

## Immutable Command Approvals & Autonomy Levels

For autonomous agents and human-in-the-loop workflows, `/api/commands/approvals`
provides a durable, payload- and precondition-bound approval gate stored in
SQLite (`command_approvals`):

| Endpoint | Purpose |
|---|---|
| `POST /api/commands/approvals` | Propose a single command or atomic batch, computing canonical SHA-256 `payload_hash`, `precondition_sequence`, target-object `precondition_hash`, and server-side capability snapshot |
| `GET /api/commands/approvals` | List proposals (filterable by `status`, `run_id`, `behavior_iri`, `autonomy_level`, `requesting_principal`) |
| `GET /api/commands/approvals/{id}` | Inspect proposal details, precondition hashes, execution counts, and undo metadata |
| `POST /api/commands/approvals/{id}/approve` | Human-only (`owner` or delegating `member`) approval — agent principals receive `403 Forbidden` |
| `POST /api/commands/approvals/{id}/reject` | Human-only rejection with optional `reason` |
| `POST /api/commands/approvals/{id}/execute` | Execute through the Command API + SHACL grant pipeline with strict immutability and freshness checks |

### Immutability, Stale Preconditions (`409 Conflict`) & Graduated Autonomy

- **Immutable Payload Hash (`payload_hash`):** `POST /execute` recomputes the
  canonical SHA-256 digest of the proposed commands and `target_graph`. Supplying
  modified `commands` or a mismatched `expected_payload_hash` fails with
  **HTTP `409 Conflict`** (`code: "payload_hash_mismatch"`).
- **Precondition Freshness (`stale_precondition`):** At proposal time, SemPKM
  snapshots `precondition_sequence` (`MAX(sempkm:sequence)`) and the canonical
  triple hash (`precondition_hash`) of all referenced `target_iris` (plus
  optional `read_set_iris`). If any target object mutated after
  `precondition_sequence`, approval or execution fails with **HTTP `409 Conflict`**
  (`code: "stale_precondition"`) and transitions the proposal to `stale` (while
  unrelated mutations elsewhere in the graph do not invalidate it).
- **Expiry & Execution Budget:** Proposals exceeding `expires_at` (`approval_expired`)
  or `execution_count >= max_executions` (`approval_exhausted`) return **HTTP `409 Conflict`**.
- **Autonomy Levels:**
  - `approval_required` (default): Execution is blocked (`409` `approval_required`)
    until explicitly approved by an authorized human.
  - `autonomous_reversible`: Permits reversible commands (`object.create`,
    `object.patch`, `object.delete`, `body.set`, `edge.create`, `edge.patch`)
    to execute directly (when backed by an executable grant) and returns visible
    `undo_metadata` (`reversible: true`, `event_iri`, `undo_endpoint`) alongside
    a `prov:Activity` entry in `urn:sempkm:ops-log`.

---

**Previous:** [Chapter 17: The Data Model](17-data-model.md) | **Next:** [Chapter 19: The SPARQL Endpoint](19-sparql-endpoint.md)
