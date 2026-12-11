# Chapter 25: Virtual Filesystem (WebDAV)

SemPKM exposes your knowledge base as a virtual filesystem over WebDAV (`/dav/`). You can mount it in your operating system's file manager, browse your objects as Markdown files, and save edits back via WebDAV `PUT` -- no API calls or browser required.

## How It Works

The WebDAV endpoint at `/dav/` presents your knowledge base as a directory tree:

```
/dav/
  basic-pkm/
    Note/
      My First Note.md
      Weekly Review.md
    Project/
      Website Redesign.md
    Person/
      Alice Smith.md
    Concept/
      Knowledge Graph.md
```

Each Mental Model becomes a top-level folder. Inside each model folder, objects are grouped by type. Each object is a Markdown file with YAML frontmatter containing its metadata.

## Generating an API Token

WebDAV uses HTTP Basic authentication. Your password is an API token, not your account password.

1. Log in to SemPKM in your browser
2. Open **Settings** from the sidebar and select **Virtual Filesystem**
3. Under **Generate API Token**, enter a name (e.g., "Finder mount") and click **Generate Token**
4. Copy the token immediately (UI-created tokens receive full `*` access)

You can also generate a token via the API (requires an authenticated `sempkm_session` cookie; `scope` is optional and defaults to `"*"`):

```bash
curl -X POST http://localhost:4000/api/auth/tokens \
  -H "Content-Type: application/json" \
  -b "sempkm_session=<your-session-cookie>" \
  -d '{"name": "WebDAV mount"}'
```

The token is shown exactly once -- save it somewhere safe.

## Connecting from macOS (Finder)

1. Open **Finder**
2. Press **Cmd+K** or go to **Go > Connect to Server**
3. Enter the server address:
   - Local development: `http://localhost:4000/dav/`
   - Production: `https://your-domain.com/dav/`
4. Click **Connect**
5. When prompted for credentials:
   - **Name:** your SemPKM email address
   - **Password:** your API token

The knowledge base appears as a mounted drive in Finder's sidebar.

## Connecting from Windows

1. Open **File Explorer**
2. Right-click **This PC** and select **Map Network Drive**
3. Enter the folder path:
   - `http://localhost:4000/dav/` (local) or `https://your-domain.com/dav/` (production)
4. Check **Connect using different credentials**
5. Enter your SemPKM email and API token when prompted

Alternatively, use the command line:

```cmd
net use Z: http://localhost:4000/dav/ /user:you@example.com YOUR_TOKEN
```

## Connecting from Linux

### Nautilus (GNOME Files)

1. Open **Files**
2. Click **Other Locations** in the sidebar
3. In the **Connect to Server** field at the bottom, enter:
   - `dav://localhost:4000/dav/` (local) or `davs://your-domain.com/dav/` (production)
4. Enter your email and API token when prompted

### Command Line (cadaver)

```bash
cadaver http://localhost:4000/dav/
# Username: you@example.com
# Password: <your API token>
```

### Mount via davfs2

```bash
sudo mount -t davfs http://localhost:4000/dav/ /mnt/sempkm
# Enter email and token when prompted
```

## File Format

Each object is rendered as a Markdown file with YAML frontmatter:

```markdown
---
type_iri: "urn:sempkm:model:basic-pkm:Note"
object_iri: "urn:sempkm:object:abc123"
label: "My First Note"
properties:
  created: "2026-01-15"
  modified: "2026-02-20"
---

This is the body content of the note, pulled from the object's
body property in the knowledge graph.
```

The frontmatter contains:

| Field | Description |
|-------|-------------|
| `type_iri` | The full IRI of the object's RDF type |
| `object_iri` | The full IRI of this specific object |
| `label` | The display name of the object |
| `properties` | Additional RDF properties as key-value pairs |

The body text (below the `---` separator) comes from the object's body property, if one exists.

## Directory Structure

```
/dav/
  {model-id}/           # One folder per installed Mental Model
    {type-label}/       # One folder per type defined in the model
      {object-label}.md # One file per object of that type
```

- **Model folders** correspond to installed Mental Models (e.g., `basic-pkm`)
- **Type folders** correspond to SHACL node shapes in the model (e.g., `Note`, `Project`, `Person`, `Concept`)
- **Object files** are named after the object's label, with a `.md` extension

## Caching

Directory listings are cached for 30 seconds to reduce load on the triplestore. If you create or modify an object in the browser, it may take up to 30 seconds to appear in the mounted filesystem.

## Writing and Editing Files (WebDAV PUT)

SemPKM supports saving edits back to your knowledge graph via WebDAV `PUT`. Every write flows through SemPKM's event-sourced `EventStore`, preserving full audit history and user provenance. Write-back behavior depends on whether you edit a file under a default model mount or a custom mount:

### Default Model Mounts (`/dav/{model-id}/{type}/{file}.md`)

- **Markdown body write-back:** Saving a file via `PUT` extracts the Markdown body and commits a `body.set` event.
- **YAML frontmatter is ignored:** Any edits made to the YAML frontmatter block on a default model mount are stripped and ignored by the server. Use the web UI, the [Command API](18-command-api.md), or a custom mount to edit metadata properties.

### Custom Mounts (`/dav/{mount-prefix}/...`)

- **SHACL-driven frontmatter:** Custom mounts render YAML frontmatter dynamically from each type's SHACL property shapes (`sh:name` labels). Object references are rendered as `{label, iri}` mappings, while `object_iri` and `type_iri` are read-only system keys.
- **Property and body write-back:** Saving a file under a custom mount diffs both the YAML frontmatter and the Markdown body against the current state:
  - Changed frontmatter properties are committed via `object.patch`.
  - Changed body content is committed via `body.set`.

### Concurrency Control (`If-Match` ETag)

SemPKM provides `ETag` headers on `GET` and `HEAD` responses for all WebDAV files:

- If a WebDAV client sends an `If-Match` header with a stale ETag (because the object changed since it was read), the server rejects the `PUT` with **HTTP `412 Precondition Failed`**.
- On custom mounts, the ETag is derived from `object_iri`, so multiple folder paths pointing to the same object share the same ETag.

### Write Authorization & Read-Only Guards (`HTTP 403 Forbidden`)

WebDAV writes (`PUT`) enforce role, token-scope, and mount-level authorization:

- **Role check:** Only `owner` and `member` accounts can write via WebDAV. `guest` accounts receive **HTTP `403 Forbidden`** on all mutating WebDAV methods (`PUT`, `DELETE`, `MKCOL`, `MOVE`, `COPY`), and cannot create, update, or delete custom mounts.
- **API token scopes:** Tokens created with read-only scopes (such as `objects:read`) cannot write via WebDAV (`403 Forbidden`). Tokens with `*`, `objects:write`, `webdav:write`, or `vfs:write` permit `PUT` write-back (`object.patch` / `body.set`).
- **Read-only mounts & system projections:** Custom mounts marked **Read-only** (`read_only: true`), model-derived mounts (`source: "model"`), and system/schema directories reject mutating WebDAV operations with **HTTP `403 Forbidden`**.
- **Legacy single-strategy mounts vs. multi-subtree write-through mounts:** Legacy single-strategy mounts preserve read-only lifecycle guards (`DELETE`, `MKCOL`, `MOVE`, `COPY` return `403 Forbidden`). Multi-subtree mounts (`subtrees` configured, or `write_through: true`) unlock full WebDAV write-through lifecycle operations as described below.

## Multi-Subtree Mounts & Write-Through VFS (v3)

A multi-subtree `MountSpec` lets you combine multiple filter-driven subtrees inside a single WebDAV mount (such as an Obsidian vault with `/Tasks/`, `/Daily/{YYYY}/{MM}/`, `/Notes/{tag}/`, `/Attachments/{ext}/`, and read-only `/Views/`). An object appears in **every** subtree whose filter it matches simultaneously, sharing the same `ETag` and `LOCK` state across all paths.

### `SubtreeSpec` Configuration

Each entry in `MountSpec.subtrees` accepts:

| Field | Description |
|-------|-------------|
| `name` | Display identifier for the subtree (e.g. `"Tasks"`) |
| `path_pattern` | Relative folder/file pattern (e.g. `"/Tasks/"`, `"/Daily/{YYYY}/{MM}/"`, `"/Notes/{tag}/"`, `"/Attachments/{ext}/"`) |
| `filter` | Filter expression (`"*"`, `"type=Task"`, `"type=Task AND priority=high"`, `"tag=urgent"`, `"modified within 7d"`, `"body matches ^TODO"`) |
| `default_type` | Default `rdf:type` assigned when creating new Markdown files |
| `accepts` | Allowed content types: `["markdown"]`, `["blob"]`, or `["markdown", "blob"]` |
| `frontmatter_mode` | Unknown YAML frontmatter handling: `strict`, `passthrough` (default), or `promote` |
| `allow_arbitrary_typing` | Whether frontmatter `type:` can override the subtree's type rule (`false` by default) |

### Filter Satisfiability

Creation (`PUT` of a new file) is gated by `check_filter_satisfiability(filter)`:

- **Satisfiable filters** (`type=Task`, `type=Task AND priority=high`, `tag=urgent`, `*`) enable file creation and automatically derive the `rdf:type` and initial properties for `object.create`.
- **Non-satisfiable filters** (temporal predicates like `modified within 7d`, regex predicates like `body matches ...`, disjunctions `OR`, negations, or raw SPARQL fragments) mark the subtree read-only for creation (`403 Forbidden` on new-file `PUT`), while reads and edits to existing files continue to work.

### WebDAV Write Operations & `LOCK`

On multi-subtree write-through mounts:

| Method | Behavior |
|--------|----------|
| `PUT` (existing path) | Updates properties (`object.patch`) and body (`body.set`), enforcing `If-Match` and active `LOCK` ETags |
| `PUT` (new `.md` in satisfiable subtree) | Creates a new object (`object.create`) with `default_type` + filter/path-derived properties |
| `PUT` (new `.md` in non-satisfiable subtree) | Returns `403 Forbidden` with an explanatory message |
| `PUT` (non-markdown file) | Stores binary blob content-addressed on disk and creates `bpkm:File` (or `415 Unsupported Media Type` on markdown-only subtrees) |
| `MKCOL` | Allowed for date-strategy subtrees (`{YYYY}/{MM}`); returns `403 Forbidden` otherwise |
| `DELETE` | Deletes the underlying RDF object globally across all paths |
| `MOVE` (within same subtree) | Allowed for slug/title renames (triggering title rename propagation) and date/tag folder reclassification |
| `MOVE` (cross-subtree / cross-mount) | Returns `403 Forbidden` — change object types/semantics via the workspace UI |
| `COPY` | Returns `403 Forbidden` — copying objects is a semantic operation |
| `LOCK` / `UNLOCK` | Acquires cross-path locks keyed by canonical object IRI (`get_ref_url`) and mapped to ETag optimistic concurrency (`412 Precondition Failed` if the object mutated while locked) |

### Frontmatter Drift Modes

Per subtree (`frontmatter_mode`), unknown YAML frontmatter keys are handled as:

- **`strict`** — Rejects unknown frontmatter keys with `422 Unprocessable Entity` (ideal for fixed-schema subtrees such as DailyNotes).
- **`passthrough`** *(default)* — Stores unknown keys as a JSON literal in `bpkm:extraFrontmatter` and round-trips them cleanly on read.
- **`promote`** — Automatically maps unknown keys to `bpkm:<camelCaseKey>` RDF properties.

### Custom `PROPFIND` Properties & `DAV:displayname`

Every mounted resource exposes custom live properties in the `sempkm:` (`urn:sempkm:`) namespace alongside type-icon prefixed `DAV:displayname` values:

- `sempkm:objectIri` — Canonical RDF IRI (allows clients to deduplicate multi-path objects)
- `sempkm:type` — List of `rdf:type` IRIs
- `sempkm:tags` — Current tag values
- `sempkm:appearsAt` — All `/dav/...` paths where this object projects
- `sempkm:backlinkCount` — Count of incoming `dcterms:references` edges
- `sempkm:isBlob` — `"true"` if the resource is a `bpkm:File` binary blob
- `sempkm:promotedTypes` — Additional `rdf:type` IRIs beyond `bpkm:File`

## Content-Addressed Blob Storage & Multi-Type Promotion

Non-markdown files dropped into subtrees whose `accepts` includes `"blob"` are hashed with SHA-256 and stored content-addressed on disk under `<blobs_dir>/<sha256[0:2]>/<sha256>` (e.g., `/app/data/blobs/ab/abcd...`). In the knowledge graph, they are always created strictly as `bpkm:File` with `nfo:fileName`, `dcterms:format`, `nfo:fileSize`, `nfo:hasHash`, and `bpkm:blobRef`.

You can promote any `bpkm:File` to additional higher-order types without losing its blob plumbing or `bpkm:File` base type:

- `POST /api/vfs/blobs/{iri}/promote` (`{"type_iri": "..."}`) — Adds a higher `rdf:type` while preserving `bpkm:File`.
- `POST /api/vfs/blobs/{iri}/demote` (`{"type_iri": "..."}`) — Removes a higher `rdf:type` (refusing to remove `bpkm:File`).
- `GET /api/vfs/blobs/{iri}/download` — Streams the raw stored bytes with `Content-Disposition` and `X-Content-Type-Options: nosniff`.

## Wiki-Link Sync & Title Rename Propagation

Every body-mutating WebDAV `PUT` runs live wiki-link reconciliation (`wikilink_sync.py`):

1. **Wiki-links (`[[Target]]`, `[[Target|alias]]`, `[[Target#heading]]`)** are resolved in batch against object titles/labels/filenames and reconciled into `dcterms:references` edges (duplicates collapsed).
2. **Embeds (`![[image.png]]`, `![[note]]`)** are reconciled into `foaf:depiction` for image assets and `bpkm:embeds` for general embeds.
3. **Unresolved targets** are parked in the multi-valued `bpkm:unresolvedRef` property and automatically promoted to edges via **late reconciliation** when a matching object or blob is later created.
4. **Rename propagation:** When an object's `dcterms:title` changes (`Foo` → `Bar`) via frontmatter edit or within-subtree `MOVE`, all referencing notes discovered via `dcterms:references` / embeds have their `[[Foo]]` / `[[Foo|alias]]` links rewritten to `[[Bar]]` / `[[Bar|alias]]` with `"auto: title rename"` provenance.

## Mount Config Live Preview & VFS Inspector

- **Live Subtree Preview (`POST /api/vfs/mounts/preview-subtree` & `/browser/vfs/mount-config`):** Evaluates filter satisfiability inline, returns 5–10 matching sample objects, computes sibling subtree overlap counts, and flags slug collisions with deterministic hash suffixes.
- **VFS Inspector (`GET /api/vfs/inspector?iri=...` & `/browser/vfs/inspector`):** Shows an object's canonical IRI (with copy button), all `rdf:type` values, every `/dav/...` path it projects to across all mounts, backlink counts, and blob download / type-promotion controls.

## Troubleshooting

| Symptom | Cause | Fix |
|---------|-------|-----|
| 401 Unauthorized | Invalid or expired token | Generate a new API token |
| 403 Forbidden on copy/move/delete | `COPY` and cross-subtree/cross-mount `MOVE` are always blocked (`403`); on legacy or read-only mounts/subtrees, `DELETE` and `MOVE` are also blocked (on write-through subtrees, `DELETE` deletes globally and within-subtree `MOVE` is supported) | Use within-subtree `MOVE` for renames/reclassification on write-through subtrees, or manage types and lifecycle in SemPKM or via `/api/commands` |
| 412 Precondition Failed | Stale ETag on `PUT` (`If-Match` mismatch) | Reload the file to fetch the latest ETag and reapply edits |
| Empty directories | No objects of that type exist | Create objects in the browser first |
| Stale file listing | Cache has not expired yet | Wait up to 30 seconds, then refresh |
| Cannot connect | Wrong URL or port | Verify the `/dav/` path is included in the URL |
| macOS "connection failed" | macOS prefers HTTPS for WebDAV | Use `http://` explicitly for local dev |

## Custom Mounts

In addition to the default model-based mount (which projects your Mental Model types as folders), you can create **custom mounts** that define your own virtual directory structures.

### Creating a Custom Mount

1. Navigate to **Settings** → **Virtual Filesystem** section
2. Under "Custom Mounts," click **Add Mount**
3. Configure the mount:
   - **Name** — a display label for the mount
   - **Strategy** — built-in organization strategy (`flat`, `by-type`, `by-date`, `by-tag`, `by-property`), a chained strategy, or **`template` (Custom Path Template)**
   - **Path Template** (when `strategy` is `template`) — a relative path template such as `{type}/{year}/{slug}.md` or `{property:status}/{label}.md`. Supported placeholders include `{type}`, `{year}`, `{month}`, `{day}`, `{date}`, `{slug}`, `{label}`, `{title}`, `{id}`, `{tag}`, and `{property:<name>}`. Path traversal (`..`), absolute paths, backslashes, and null bytes are rejected; every rendered segment is sanitized cleanly.
   - **Read-only** — optional guard that marks the mount read-only (`403 Forbidden` on WebDAV writes) and displays a **Read-only** badge in Settings and the VFS Explorer
   - **Filters** — optional type or query restrictions
4. Click **Preview** to inspect the resolved directory tree or **Save** to create the mount. Both WebDAV write-back (`PUT`) and the VFS browser resolve template-projected files back to their underlying object IRIs.

### Viewing Mounts in the Explorer

Custom mounts appear in the **VFS Browser** (`/browser/vfs`) and can be browsed in the Object Explorer via the **Explorer Config Builder** (click the settings icon in the **OBJECTS** header to choose grouping/mount presets). The VFS Browser shows:

- **Model mounts** at the top — system-managed directory trees generated from your installed Mental Models (shown with a "System" badge and dashed border; mount definitions cannot be edited or deleted, while object Markdown bodies can be edited via WebDAV `PUT`)
- **Custom mounts** below — your user-defined mounts with Edit and Delete actions

The **+** button in the VFS browser header navigates to Settings → Virtual Filesystem, where you can create new mounts.

Each mount tree lazy-loads: folders and files are fetched on demand as you expand them.

## Path Contract

The VFS translates between RDF objects (identified by IRIs with labels) and filesystem paths (directory trees of `.md` files). This mapping is bidirectional but **not stable across label changes**.

### Forward Mapping (IRI → Filename)

Given an object with IRI `urn:sempkm:object:abc123` and label `"My Research Note"`:

1. **Slugify the label:** lowercase, replace non-alphanumeric runs with `-`, strip leading/trailing hyphens → `my-research-note`
2. **Append extension:** → `my-research-note.md`
3. **Dedup if collision:** if another object in the same directory produces the same slug, both filenames get a `--{hash}` suffix (see below)

Examples:

| Label | Filename |
|-------|----------|
| `My Research Note` | `my-research-note.md` |
| `Hello/World: A <Test>` | `hello-world-a-test.md` |
| `ALLCAPS` | `allcaps.md` |
| `Chapter 42 Notes` | `chapter-42-notes.md` |
| _(empty string)_ | `untitled.md` |

Unicode characters outside `[a-z0-9]` are replaced by hyphens: `"Über Données"` → `ber-donn-es.md`.

### Collision Dedup

When two or more objects in the same directory produce the same slug, **all** colliding filenames receive a `--{hash}` suffix derived from the object's IRI:

```
# Two objects both labeled "Meeting Notes":
meeting-notes--a1b2c3.md   (IRI hash prefix of first object)
meeting-notes--d4e5f6.md   (IRI hash prefix of second object)
```

The suffix is the first 6 hex characters of `SHA-256(iri)`. This ensures:

- Filenames are deterministic (same IRI always produces the same suffix)
- Collisions are resolvable without sequential numbering
- Non-colliding objects are unaffected (no suffix)

### Reverse Mapping (Filename → IRI)

There is **no persistent filename index**. Instead, the VFS builds a `file_map` (filename → IRI lookup table) per-request by querying the triplestore and slugifying all labels. This means:

- Reverse lookup is always consistent with the current graph state
- There is no stale index to invalidate
- The cost is one SPARQL query per directory listing

### Filename Instability

**Filenames are derived from labels.** If an object's label changes, its filename changes. There is no redirect or alias from the old name.

This means:

- **Bookmarks break** — a saved path to `my-note.md` stops working if the label changes to `"My Updated Note"`
- **Obsidian vault indexing** — tools that cache file paths (e.g., Obsidian's link index) may show broken references after a label edit
- **Dedup suffixes are stable** as long as the IRI doesn't change (IRIs are immutable in practice)

If filename stability is critical for your workflow, avoid renaming objects while the filesystem is mounted.

## Exporting Vaults as ZIP Archives

You can download a portable `.zip` snapshot of your entire knowledge base or any individual mount (including custom `template` mounts and system `model:<id>` mounts) as Markdown files with SHACL-aware YAML frontmatter.

### Exporting from the UI

1. Open **Settings** → **Virtual Filesystem** (or click the **Export Vault (.zip)** download button in the **VFS Browser** header at `/browser/vfs`).
2. Under **Export Vault (.zip)**, choose a directory strategy:
   - **By Type** (`by-type`, default) — `{Type}/{slug}.md`
   - **By Model** (`by-model`) — `{model-id}/{Type}/{slug}.md`
   - **Flat** (`flat`) — all files at the archive root
   - **By Date** (`by-date`) — `{year}/{MM-MonthName}/{slug}.md`
   - **By Tag** (`by-tag`) — `{tag}/{slug}.md` (plus `_uncategorized/`)
3. Optionally check **Include attachments** to bundle stored images and uploaded research PDFs under `attachments/`.
4. Click **Export Vault (.zip)**, or click **Export (.zip)** next to any model or custom mount in the **All Mounts** list.

### Exporting via the API

Both export endpoints accept `sempkm_session` cookies or `Authorization: Bearer <token>` headers with the `sparql:read` (or `*`) scope:

```bash
# Export the entire vault using the by-type strategy
curl -H "Authorization: Bearer $SEMPKM_TOKEN" \
  "http://localhost:4000/api/vfs/export?strategy=by-type&include_attachments=false" \
  -o sempkm-vault.zip

# Export a specific saved custom mount or template mount
curl -H "Authorization: Bearer $SEMPKM_TOKEN" \
  "http://localhost:4000/api/vfs/mounts/<mount-id>/export" \
  -o mount-export.zip
```

Every ZIP entry path is sanitized against path-traversal (`..`, leading `/`, backslashes, and control characters), and colliding filenames are deterministically deduplicated using the `--{sha256(iri)[:6]}.md` suffix.

---

**Previous:** [Chapter 24: Keyword Search](24-keyword-search.md) | **Next:** [Chapter 26: Obsidian Import](26-obsidian-onboarding.md)
