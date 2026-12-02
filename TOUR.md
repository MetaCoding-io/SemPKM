# SemPKM Feature Tour & Bug Hunt

**Purpose:** Walk through every major feature area together, verify it works, note UI issues and bugs, accumulate them into future milestone work.

**Process:** Start Docker stack → work through each section → you drive the UI, I verify/diagnose from the backend. Mark each item pass/fail/bug. At the end, we'll distill findings into concrete milestones.

**Stack:** `docker compose up -d` (port 4000 = UI, port 8001 = API)

---

## Pre-flight

- [ ] Docker stack starts cleanly (all 3 services healthy)
- [ ] Setup wizard completes (Step 1 `configure-instance` accepting bare domains and HTTP/HTTPS namespace path URIs + Step 2 `POST /api/auth/setup` with optional `include_seed`, deferred `basic-pkm` seed verified in `01-setup-wizard.spec.ts`)
- [ ] Login works (magic link flow)
- [ ] Basic health check (`/api/health` returns OK)

---

## 1. Mental Model Management

> Admin → Models page. Install, inspect, uninstall models.

- [x] **1.1** Navigate to Admin portal
- [x] **1.2** Install `basic-pkm` model from archive
- [x] **1.3** Install `business-planning` model
- [x] **1.4** Install `crm` model
- [x] **1.5** Install `zettelkasten` model
- [x] **1.6** Install `research` model
- [x] **1.7** Install `ppv` model
- [x] **1.8** Model detail page shows real stats + charts
- [ ] **1.9** Schema refresh works (POST without uninstall)
- [ ] **1.10** Uninstall a model (verify clean removal)
- [ ] **1.11** Install a model with **"Include starter seed data"** unchecked (`skip_seed`, `GH #72`)
- [ ] **1.12** Browse & install from **Admin → Mental Models → Marketplace** tab (`M053`)
- [ ] **1.13** Inspect Model Detail **Shapes**, **Documentation**, and **Migrations** tabs (dry-run preview, upgrade, rollback, `GH #61`, `#4b–#9`)

**Notes:**
```
Wave 6 (GH #72): Admin UI (Available Models, Marketplace, Install from path) and `POST /api/models/install` support optional `skip_seed` / `include_seed` (defaulting to include seed data).
```

---

## 2. Object CRUD

> Create, read, edit, delete objects of various types.

- [x] **2.1** Create a Note (basic-pkm) — form renders, save works
- [x] **2.2** Create a Project — verify all SHACL fields present
- [x] **2.3** Create a Concept — definition field, related concepts
- [x] **2.4** Create a Person — contact fields
- [x] **2.5** Create a Task — status, priority, due date, scheduled times
- [x] **2.6** Object read view renders (markdown body, properties)
- [ ] **2.7** Click-to-edit Markdown body in place (`Alt+E` / click prose, `Ctrl+S` save, `Escape` cancel) + slide-over **Edit Properties** sheet (`Save` primary / `Cancel` ghost, replaces legacy 3D flip card, `GH #105`)
- [x] **2.8** Edit properties — save persists
- [x] **2.9** Edit markdown body — save persists
- [x] **2.10** Delete object — confirmation, clean removal
- [x] **2.11** Edge creation (link two objects)
- [x] **2.12** Edge deletion
- [x] **2.13** Markdown rendering in body (headings, code, lists, links)
- [x] **2.14** Form advanced section (collapse/expand)
- [ ] **2.15** Per-object **History** header button → slide-over sheet showing event diffs & one-click **Restore** (`GH #117`)
- [ ] **2.16** Per-shape & per-type starter Markdown body templates with placeholder expansion (`GH #120`)
- [ ] **2.17** Rendered **Heading Outline (TOC)** (`<details>` above read body for `h1–h4` jump links) & live editor **words · chars** status counter (`GH #109`)
- [ ] **2.18** Redesigned SHACL Create/Edit form layout (full-width inputs, hairline uppercase group headers, inline Form Guide disclosure, typed `xsd:boolean`/`xsd:integer`/`xsd:dateTime`/`sh:class` coercion with zero false lint warnings, `GH #91`, `GH #93`, `GH #99`)

**Notes:**
```

```

---

## 3. Workspace & Navigation

> IDE-style workspace: tabs, sidebar, command palette, keyboard shortcuts.

- [x] **3.1** Sidebar navigation tree loads (explorer sections)
- [x] **3.2** Explorer mode dropdown works (by-type, by-hierarchy, by-tag, VFS)
- [x] **3.3** Click object in tree → opens in dockview tab
- [x] **3.4** Multiple tabs open simultaneously
- [x] **3.5** Tab close, tab switching
- [x] **3.6** Dockview drag to split (horizontal/vertical groups)
- [x] **3.7** Command palette (Ctrl+K) — search, actions
- [x] **3.8** Keyboard shortcuts (documented ones work)
- [x] **3.9** Named layouts — save and restore
- [x] **3.10** Personas — create, switch, verify layout persistence
- [x] **3.11** Sidebar panel drag-drop reordering
- [x] **3.12** Dark mode toggle (system/light/dark)
- [x] **3.13** Sidebar sections collapse/expand
- [x] **3.14** Bottom panel toggle (Ctrl+J) — SPARQL, Event Log, Copilot tabs
- [ ] **3.15** **Workspace Home** (empty Dockview watermark with Recents, Favorites, Canvases, Onboarding) & **Quick Capture** modal (`Alt+N` / `+ Capture`)
- [ ] **3.16** **48px Collapsed App Rail** (`Alt+Shift+\` toggle, hover tooltips), consolidated `Import` submenu, and `Admin` / `Developer` visibility toggles in User Menu / Settings (`GH #80`)
- [ ] **3.17** **Browser URL History & Tab Recovery** (`?tab=...` URL sync, Back/Forward tab navigation, `Ctrl+Shift+T` / Command Palette reopen closed tab, `M055`)
- [ ] **3.18** **Explorer Composable Filter / Group / Sort** (`#explorer-config-btn` stackable layers & saved explorer configs, `M054`, `GH #107`)
- [ ] **3.19** **Daily Notes** (`Alt+D`, Workspace Home / Explorer button, and `<` / `>` prev/next day header arrows on journal notes, `GH #81`)
- [ ] **3.20** **PKM Linking, Transclusion & Unlinked Mentions** (type `[[` in editor for autocomplete + inline **"Create Note"** + body-to-RDF edge sync on save; `![[Note Title]]` inline transclusion; ~200-char hover preview on `.ref-pill`; right-pane **RELATIONS → Unlinked Mentions** one-click **Link**, `GH #83`)
- [ ] **3.21** **Markdown Editor Image Drag-and-Drop & Clipboard Paste** (drop/paste PNG/JPEG/GIF/WebP into editor → `![Uploading ...]()` → authenticated `/browser/attachments/...` inline image, `GH #119`)
- [ ] **3.22** **Version Display in User Menu & System Health View** (lower-left user menu / `#user-popover` footer shows `SemPKM v2.7.0` and links to `/health/`, where header badge, Application table row, and `/api/health` Service Status card all report `v2.7.0`, `GH #127`)

**Notes:**
```
Daily Notes (GH #81): idempotent per-date lookup/create (`bpkm:Note`, `bpkm:noteType = "journal"`, typed `dcterms:date` `^^xsd:date`) via `backend/app/browser/daily_notes.py` and `frontend/static/js/daily-notes.js`.
PKM Part 2 (GH #83): `backend/app/browser/_wikilinks.py`, `backend/app/browser/objects.py`, `backend/app/templates/browser/ref_tooltip.html`, `properties.html`, `partials/note_transclusion.html`, `frontend/static/js/editor.js`, `markdown-render.js`, `actions.js`, `workspace.js`.
Editor Image Drop/Paste (GH #119): `backend/app/browser/attachments.py`, `backend/app/browser/router.py`, `frontend/nginx.conf`, `frontend/static/js/editor.js`.
```

---

## 4. Views & Data Browsing

> Table, cards, graph, kanban, calendar, timeline, map renderers.

- [x] **4.1** Table view — loads, columns correct, pagination
- [x] **4.2** Cards view — renders, flip animation
- [x] **4.3** Graph view (2D) — nodes, edges, layout
- [x] **4.4** Kanban view — columns from SHACL sh:in, drag cards
- [x] **4.5** Calendar view — tasks/events display, drag-to-reschedule
- [x] **4.6** Timeline/Gantt view — bars, dependencies, zoom
- [x] **4.7** Map view (if geo data exists)
- [x] **4.8** Generic views (any type → table/cards/graph)
- [x] **4.9** View filtering / scope select
- [x] **4.10** Column preferences (table) persist
- [x] **4.11** Save view / promoted views folder
- [ ] **4.12** **Compact Cards View & Wrapping Read Pills** (~92px cards with type chip, 2-line excerpt, tags, modified date, relation count; unclipped `.inferred-badge` / `.mirrored-badge`, `GH #94`)
- [ ] **4.13** **Graph View Legibility & Argument Debate Layout** (side halo labels, hover-only horizontal edge labels, auto-fit, aligned hover popover `#43`, and layered `Paper → Claim → Support (emerald) / Refute (dashed crimson)` layout on `research` objects, `GH #96`)
- [ ] **4.14** **3D WebGL Force Graph & Isometric 2.5D Layout** (toggle **3D** mode in Graph View via lazy `vendor-graph-3d` bundle with zero CSP errors, plus **Isometric** 2.5D layer view, `GH #74`, `M033`)
- [ ] **4.15** **Timeline Bar Detail Panel, Multi-Panel Isolation & Map Seed Pins** (click Gantt bar → opens object + right Details pane `#56`; open two Timeline panels side-by-side `GH #106`; open **Map View** to inspect seeded `basic-pkm` event pins `#60`, `GH #97`)
- [ ] **4.16** **Zettel Tree Viewer Phase 1 ("Trains of Thought")** (open `zettelkasten` **Trains of Thought** `tree` view → section selector, Folgezettel chain highlight, right-hand **Chain / See / Linked from** detail pane, **Train** focus toggle `T`, arrow-key nav, `GH #64`)
- [ ] **4.17** **Zettel Tree Viewer Phase 2 (Structural Editing)** (drag a Zettel card onto another card to reparent + batch-renumber subtree `zk:sequenceId` with Undo; test `+ child` / `+ sibling` quick-create; verify `followsFrom` mismatch lint warning, `GH #108`)

**Notes:**
```
Zettel Tree Viewer Phase 1 (GH #64): `backend/app/views/folgezettel.py`, `registry.py` (`tree`), `service.py`, `router.py` (`/browser/views/tree/*`), `tree_view.html`, `tree-view.css`, `tree-view.js`, `models/zettelkasten/views/zettelkasten.jsonld` (`zk:view-trains-of-thought`).
Research PDF Hardening (GH #104): `backend/app/browser/research.py` enforces `%PDF-` magic bytes on direct multipart uploads, strictly bounded `zlib` decompression without `max_length=0` bypass, and thread + `fcntl.flock` atomic temp-file writes for `index.json`.
```

---

## 5. Business Planning Renderers

> Install business-planning model, test custom renderers.

- [x] **5.1** Quadrant view (e.g. SWOT, Eisenhower) — 2×2 grid renders
- [ ] **5.2** Drag-to-reclassify in quadrant
- [x] **5.3** BMC (Business Model Canvas) 9-box poster
- [ ] **5.4** BMC inline editing
- [x] **5.5** OKR progress bars
- [x] **5.6** Decision Matrix weighted scoring
- [x] **5.7** Extended frameworks (Porter, PESTLE, BSC, etc.)
- [ ] **5.8** **Inline Container Read Renderers & Empty-State Guidance (All 15 Frameworks)** (open Eisenhower, SWOT, BMC, **Lean Canvas**, OKR, Decision Matrix, Porter, PESTLE, BSC, RACI, Value Chain objects in Read view → inline visual grid + empty-state quick-create buttons, `GH #95`)

**Notes:**
```

```

---

## 6. Spatial Canvas

> Modular Spatial Canvas 2.1 surface (`canvas.js` + 12 `canvas-*.js` modules) with 3D flippable cards, Smart Frames, AI Convo Notes, htmx Live Blocks, Nested Portals, and JSON Canvas 1.0 interop.

- [x] **6.1** Open canvas (new session)
- [x] **6.2** Add objects to canvas (drag from explorer or toolbar)
- [x] **6.3** Canvas node resize (drag handles)
- [x] **6.4** Property flip on canvas nodes
- [x] **6.5** Live view/dashboard embeds on canvas
- [x] **6.6** SPARQL query embed
- [x] **6.7** Edge creation on canvas (wiki-link style & port Connect & Create)
- [x] **6.8** Snap-to-grid, keyboard nav
- [x] **6.9** Save/load canvas sessions
- [ ] **6.10** **Semantic Zoom (3-Tier LOD) & Minimap** (zoom across Macro cluster badges → Meso title + SHACL chips → Micro full markdown/properties; toggle Minimap)
- [ ] **6.11** **Smart Frames (`group`, `pull`, `push`)** (visual `group` frame, SPARQL `pull` frame auto-populating matching nodes, and semantic `push` frame asserting RDF property/edge values on drop)
- [ ] **6.12** **Ephemeral Stickies, Mind-Map (`Tab`/`Enter`) & Promote to RDF** (create color stickies + mind-map branches, run **Auto-Tidy**, and **Promote** drafts/edges to real event-sourced RDF objects)
- [ ] **6.13** **Spatial AI Conversation Branches** (add an **AI Convo Note**, prompt it, and watch streaming replies + `<canvas_ops>` spawn child cards on the canvas)
- [ ] **6.14** **Nested Canvas Portals, Slash Palette (`/`) & JSON Canvas 1.0 Interop** (place a Portal to another canvas session, open `/` slash palette, and export/import Obsidian `.canvas` files)

**Notes:**
```
Verified 22/22 E2E specs passing in Stage 5 (1eb26f91) across e2e/tests/17-spatial-canvas/ (canvas-api, canvas-ui, canvas-resize, canvas-property-flip, canvas-embeds, canvas-v2-editing, canvas-v2-semantic, canvas-v2-ai-interop) and e2e/tests/61-workspace-home-capture/.
```

---

## 7. SPARQL Console

> Bottom panel SPARQL tab with Yasgui.

- [ ] **7.1** Console loads, can type query
- [ ] **7.2** Execute SELECT query — results render
- [ ] **7.3** IRI pills in results (clickable → opens object tab)
- [ ] **7.4** Query history persists
- [ ] **7.5** Saved queries — save, load, share
- [ ] **7.6** Named queries as views (pin to explorer)
- [ ] **7.7** **SPARQL Remote Endpoints Allowlist & Mirrored Triples** (`Admin → SPARQL Remote Endpoints` at `/admin/federation` disambiguated from Shared Graphs `GH #26`, `SERVICE` query execution & `urn:sempkm:mirrored` badges)

**Notes:**
```

```

---

## 8. Search

> Full-text search + command palette search.

- [ ] **8.1** Ctrl+K search finds objects by text
- [ ] **8.2** Search results show type, label, snippet
- [ ] **8.3** Fuzzy search toggle
- [ ] **8.4** Search from explorer

**Notes:**
```

```

---

## 9. Validation & Lint

> SHACL validation, lint dashboard, lint panel.

- [ ] **9.1** Create object with invalid data → validation fires
- [ ] **9.2** Lint panel shows violations in object tab
- [ ] **9.3** Global lint dashboard loads (filterable, sortable)
- [ ] **9.4** SSE auto-refresh on lint dashboard
- [ ] **9.5** Dismiss individual lint result
- [ ] **9.6** Suppress rule type
- [ ] **9.7** Named lint presets
- [ ] **9.8** Data quality rules fire (empty body, comma-in-tags, etc.)
- [ ] **9.9** **Instant SSE Right-Pane Lint Refresh & Ontology-Aware Validation** (save an object edit → right-pane `#lint-content` updates immediately over `/api/events/stream` `GH #79`; subclass references conform against superclass `sh:class` `GH #89`)

**Notes:**
```

```

---

## 10. VFS / WebDAV

> Virtual filesystem browser and WebDAV mount.

- [ ] **10.1** VFS browser tab opens (model → type → objects tree)
- [ ] **10.2** File preview (markdown render of object body)
- [ ] **10.3** Breadcrumb navigation
- [ ] **10.4** Custom MountSpec (VFS scope dropdown, strategies)
- [ ] **10.5** VFS Settings page (API token, mount config)
- [ ] **10.6** WebDAV mount from OS file manager (if feasible to test)
- [ ] **10.7** **Template-Driven Mount Strategies & WebDAV Write/Read-Only Guards** (configure `template` path pattern e.g. `{type}/{year}/{title}.md` in Settings / VFS Browser and verify `read_only` & guest `403` write protection, `GH #19`, `GH #23`)
- [ ] **10.8** **One-Click VFS Markdown Vault `.zip` Export** (download full vault or single mount `.zip` with YAML frontmatter + optional attachments from `Settings → Virtual Filesystem` or VFS Browser, `GH #118`)

**Notes:**
```

```

---

## 11. Importers

> Obsidian vault import, Notion import, RDF import.

- [ ] **11.1** Obsidian import — ZIP upload, scan, type mapping, preview, execute
- [ ] **11.2** Notion import — ZIP upload, scan, mapping, execute
- [ ] **11.3** RDF import — paste/upload, format detection, SHACL preview, import

**Notes:**
```

```

---

## 12. Apps Platform

> App lifecycle, admin monitoring, RSS reader.

- [ ] **12.1** Admin → Apps section shows installed apps
- [ ] **12.2** RSS Reader app loads
- [ ] **12.3** Add RSS feed subscription
- [ ] **12.4** Feed polling works (articles appear)
- [ ] **12.5** Article reader UI (split pane, typography)
- [ ] **12.6** OPML import
- [ ] **12.7** Star/unread toggle
- [ ] **12.8** Media Scheduler app (if applicable)
- [ ] **12.9** **Platform-Rendered App Settings UI & Lifecycle Hook** (`Admin → Applications → [App] → Settings` at `/admin/apps/{app_id}/settings`: auto-generated manifest form, save + `settings-changed` hook, Reset to Defaults, `GH #21`, `GH #24`)

**Notes:**
```

```

---

## 13. Sync Apps

> Linear, GitHub, Jira, Monday.com, Google Calendar, Todoist, Outlook, CalDAV, Asana.

_These need API keys/OAuth to test fully. Test at minimum: settings UI loads, connect flow starts._

- [ ] **13.1** Linear Sync — settings page loads, fields present
- [ ] **13.2** GitHub Sync — settings page loads
- [ ] **13.3** Jira Sync — settings page loads
- [ ] **13.4** Monday.com Sync — settings page loads
- [ ] **13.5** Google Calendar — settings page loads
- [ ] **13.6** Todoist — settings page loads
- [ ] **13.7** Outlook Calendar — settings page loads
- [ ] **13.8** CalDAV — settings page loads
- [ ] **13.9** Asana — settings page loads

**Notes:**
```

```

---

## 14. AI Copilot

> Chat, SPARQL generation, object creation, personas. Needs LLM config.

- [ ] **14.1** Copilot tab opens (bottom panel)
- [ ] **14.2** LLM connection configured (Settings → LLM)
- [ ] **14.3** Chat message sends, streaming response renders
- [ ] **14.4** SPARQL query generated → approval flow
- [ ] **14.5** Object creation from chat
- [ ] **14.6** Conversation persistence (new, switch, history)
- [ ] **14.7** AI personas — switch, system prompt changes
- [ ] **14.8** Graph context injection (open an object, ask about it)

**Notes:**
```

```

---

## 15. Auth & Multi-User

> Passwordless auth, roles, invites, sessions.

- [ ] **15.1** Magic link login flow
- [ ] **15.2** Session persistence across browser refresh
- [ ] **15.3** Invite flow (owner invites member)
- [ ] **15.4** Member permissions (restricted access)
- [ ] **15.5** Settings page loads, user info correct
- [ ] **15.6** Logout works

**Notes:**
```

```

---

## 16. Identity & Federation

> WebID, IndieAuth, federation sync.

- [ ] **16.1** WebID profile page renders (`/users/{username}`)
- [ ] **16.2** Content negotiation (Turtle, JSON-LD, HTML)
- [ ] **16.3** IndieAuth metadata endpoint
- [ ] **16.4** Federation UI partials load
- [ ] **16.5** **Disambiguated Shared Graphs, Collaboration & LDN Inbox Labels** (Explorer **SHARED GRAPHS** and right-pane **COLLABORATION** / **INBOX** vs Admin **SPARQL Remote Endpoints**, `GH #26`)

**Notes:**
```

```

---

## 17. Dashboards & Workflows

> Dashboard builder, workflow stepper.

- [ ] **17.1** Dashboard builder UI loads
- [ ] **17.2** Create a dashboard (grid layout, stat/chart/table blocks)
- [ ] **17.3** Dashboard renders in viewer
- [ ] **17.4** Cross-view context filtering works
- [ ] **17.5** Workflow builder UI loads
- [ ] **17.6** Create a workflow (steps, actions)
- [ ] **17.7** Workflow stepper runs
- [ ] **17.8** **Block-Based Custom Multi-Object `form-group` & 12-Widget SHACL Library** (compose a dashboard `form-group` with curated `fields`, 2-column `col_span`, widget overrides like `slider`/`rating-stars`/`toggle-switch`/`segmented-pills`/`color-swatch`/`tag-chips`/`reference-autocomplete`, and `repeatable` child rows creating `1 Project + N Tasks` via `@slot:` in one atomic batch, `GH #122`)
- [ ] **17.9** **Zabbix/Notion `kpi-progress` & `action-bar` Dashboard Blocks** (add threshold progress bars and quick-command action buttons in Dashboard Builder, `GH #122`)
- [ ] **17.10** **Dashboard RDF Export & Import (`JSON-LD` / `Turtle`)** (round-trip a dashboard via `GET /api/dashboards/{id}/rdf` and `POST /api/dashboards/import-rdf`, `GH #122`)

**Notes:**
```
Wave 11 (GH #122): Block Forms & Widget Library (`backend/app/dashboard/{widgets.py,rdf_codec.py,registry.py,models.py,service.py,router.py}`, `dashboard_{builder,form_group,page,explorer}.html`, `partials/block_widget_*.html`, `workspace.js`, `actions.js`, `workspace.css`). Supports 12 typed SHACL widgets, repeatable multi-object `@slot:` child batches, `kpi-progress`/`action-bar` blocks, and JSON-LD/Turtle RDF round-trip.
```

---

## 18. Inference & Ontology

> OWL inference, SHACL-AF rules, ontology viewer.

- [ ] **18.1** Ontology viewer — TBox, ABox, RBox tabs
- [ ] **18.2** User-created class (name, icon, parent, properties)
- [ ] **18.3** User-created property
- [ ] **18.4** OWL inference fires (inverse properties materialized)
- [ ] **18.5** SHACL-AF rules fire (e.g. overdue task warning)
- [ ] **18.6** **Ontology Visualization Overhaul** (layered `gist` → Mental Models TBox graph, multi-model filter pills, bottom node detail inspector, persistence across TBox/ABox/RBox switches, `M056`)
- [ ] **18.7** **Experimental `sparql-rl` Engine Selector & Parity/Latency Benchmark** (in the **Inference** panel, switch engine between `owlrl` default and `sparql-rl`, run **Benchmark** `POST /api/inference/benchmark`, and verify dismiss/promote triple state persists, `GH #38`)

**Notes:**
```
Experimental SPARQL-RL Inference (GH #38): `backend/app/inference/sparql_rl.py` compiles OWL 2 RL ontology axioms (`owl:inverseOf`, `rdfs:subClassOf`, `rdfs:subPropertyOf`, `owl:TransitiveProperty`, `owl:SymmetricProperty`, `rdfs:domain`, `rdfs:range`) into iterative fixpoint SPARQL 1.1 rules executed directly against RDF4J (with `RdflibDatasetRunner` for unit tests), bounded by `max_iterations` with blank-node filtering, `classify_entailment` tagging, and per-step telemetry. `InferenceService` + `POST /api/inference/run` support opt-in `engine="owlrl" | "sparql-rl"` (preserving SQLite dismiss/promote state and `sh:rule`), and `POST /api/inference/benchmark` + `inference_panel.html` provide dry-run parity/latency comparison.
```

---

## 19. Event Log

> Event timeline, diffs, undo.

- [ ] **19.1** Event log tab shows recent events
- [ ] **19.2** Event detail (inline diff)
- [ ] **19.3** Filter by type/user
- [ ] **19.4** Undo via compensating event
- [ ] **19.5** **Undo on `object.delete`, Monotonic `sempkm:sequence` & PROV-O Delegated Provenance** (delete an object via `object.delete`, inspect `sempkm:sequence` & diff in Event Log, click **Undo** to restore `GH #18`/`#103`, and inspect `prov:actedOnBehalfOf` / `prov:hadPlan` metadata on delegated agent/app events, `GH #112`, `GH #115`)

**Notes:**
```

```

---

## 20. Docs & Guided Tours

> User guide, Driver.js tours.

- [ ] **20.1** Docs page loads (`/guide`)
- [ ] **20.2** Driver.js welcome tour starts
- [ ] **20.3** User guide chapters render correctly
- [ ] **20.4** **Refreshed Website (`docs/index.html`) & Web Guide Reader Polish** (verify Waves 3–9 light/dark GUI screenshots `GH #111`, solid readable `#reader-content` background, scroll-to-top on chapter click, and full-width homepage `<p>` copy)

**Notes:**
```

```

---

## 21. General UI Quality

> Cross-cutting polish, performance, accessibility.

- [ ] **21.1** Page load speed (subjective)
- [ ] **21.2** Dark mode renders correctly everywhere
- [ ] **21.3** No layout shifts on load
- [ ] **21.4** Mobile/responsive (if expected to work)
- [ ] **21.5** Console errors (check DevTools)
- [ ] **21.6** Broken images or icons
- [ ] **21.7** Tooltip/helptext quality

**Notes:**
```

```

---

## 22. Research Workflow & Academic Reading

> Install `research` model — DOI/arXiv/PDF paper import, Split-Pane Paper Reader, inline Claims/Evidence, and Hypothes.is Web/PDF annotation sync.

- [ ] **22.1** **DOI / arXiv / PDF Paper Auto-Import Modal** (trigger Paper Import from Explorer/Command Palette, test DOI/arXiv metadata lookup or offline fixture, and upload a `%PDF-` file, `GH #98`, `GH #104`)
- [ ] **22.2** **Split-Pane PDF Paper Reader & Inline Claim / Evidence Extraction** (open a `res:Paper` tab → Split-Pane Reader → extract inline `res:Claim` and supporting/refuting `res:Evidence`, `GH #98`)
- [ ] **22.3** **Hypothes.is Settings & W3C Web Annotation Sync** (open `Settings → Hypothes.is`, configure credentials or run offline fixture sync, and verify idempotent `oa:Annotation` + `oa:TextQuoteSelector` objects auto-link to matching `res:Paper` / `zk:Source` / `schema:Article` by URL/DOI/arXiv, `GH #121`)
- [ ] **22.4** **Paper Reader Annotations Sidebar & One-Click Promotion** (open the **Annotations** tab in Split-Pane Paper Reader and promote a synced highlight to a `res:Claim` or `res:Evidence`, `GH #121`)

**Notes:**
```
Research Workflow v2 (GH #98, #104): `backend/app/browser/research.py`, `templates/browser/partials/research_*.html`, `frontend/static/js/research-workflow.js`.
Hypothes.is Web/PDF Sync (GH #121): `backend/app/hypothesis/{client.py,service.py,router.py,schemas.py}`, `templates/browser/partials/{hypothesis_*.html,research_paper_reader.html}`, `models/research/`.
```

---

## 23. MCP Server & Semantic Agents Governance

> Model Context Protocol server (`stdio` + HTTP/SSE), constrained agent command grants, budgets, idempotency, and durable event outbox.

- [ ] **23.1** **MCP Server Discovery, Resources & Tools** (test `POST /api/mcp` `initialize`, `tools/list` → 12 tools, `resources/list` → 4 `sempkm://` resources, or connect an MCP client via `stdio`/`/api/mcp/sse`; see Guide Ch. 51, `GH #110`)
- [ ] **23.2** **Agent Principals, SHACL-Constrained Grants, Budgets & Rate Tier** (create an `AgentPrincipal` + `CommandGrant` via `/api/commands/grants`, verify permitted commands decrement SQLite budget while disallowed command types/classes/predicates return structured `403` violations, `GH #114`)
- [ ] **23.3** **Idempotent Commands, Conditional `body.set` & Durable Outbox** (verify `Idempotency-Key` replay returns `200` `idempotent_replay: true` and payload mismatch returns `409` `GH #113`; `expected_hash` optimistic concurrency on `body.set` `GH #20`; `/api/events/outbox/*` cursor subscriptions `GH #112`)

**Notes:**
```
MCP Server (GH #110): `backend/app/mcp/{server.py,router.py,stdio.py,tools.py}`, `docs/guide/51-mcp-server.md`.
Agents Phase 0.1–0.4 (GH #112, #113, #114, #115): `backend/app/events/{models.py,store.py,query.py,outbox.py,outbox_router.py}`, `backend/app/commands/{grants.py,router.py,schemas.py}`, `backend/app/auth/{models.py,rate_limit.py}`, `027_event_outbox.py`, `028_agent_grants_and_budgets.py`.
```

---

## Bug & Issue Log

> Running list of everything found during the tour. Each gets a severity and category.
>
> **Round 1 triage note (2026-11-29):** ~38 Round 1 items below (`#1–#2`, `#10–#14`, `#19–#20`, `#25–#32`, `#36–#41`, `#44–#47`, `#49`, `#51–#54`, `#57–#59`, `#63`) were addressed during OpenGSD milestones `M048–M056` and only need live re-verification during your next walkthrough pass. All genuinely open bugs and follow-ups (`#18`, `#21–#23`, `#43`, `#56`, `#60–#62`, `#64`, `#75–#78`) are tracked in [`.meta/backlog.json`](.meta/backlog.json) / [`.meta/MANAGER.md`](.meta/MANAGER.md).

| # | Severity | Category | Section | Description | Repro Steps |
|---|----------|----------|---------|-------------|-------------|
| 1 | 🔴 Broken | infra | Pre-flight | SQLite "attempt to write a readonly database" after `docker compose up --build` — volume data owned by root:root, process runs as uid 1000 (sempkm). Dockerfile `chown` only applies at image build, not to existing volume data. | `docker compose down && docker compose up --build -d` → API crash loop |
| 2 | 🔴 Broken | infra | Pre-flight | nginx frontend crashes with `setgid(101) failed (Operation not permitted)` — `security_opt: no-new-privileges` in docker-compose.yml prevents nginx worker setgid. Fixed by removing security_opt from frontend service. | `docker compose up -d` after a fresh build → frontend container exits immediately |
| 3 | 🟢 Polish | model-mgmt | 1 | Install UI should auto-discover models from `/app/models/` and show installable list (like Applications page does for apps) instead of requiring user to type a filesystem path. | Admin → Mental Models → Install field |
| 4a | 🔴 Broken | model-mgmt | 1 | Model installer only loads a fraction of SHACL shapes — business-planning has 33 shapes on disk but only 2 (Eisenhower) made it into the triplestore (154 triples vs expected thousands). JSON-LD parsing likely drops shapes after the first block. | Install business-planning → query shapes graph → only 2 NodeShapes |
| 4b | 🟡 Bug | model-mgmt | 1 | Model detail page has no tab/section to view SHACL shapes. Add a "Shapes" tab showing all shapes with their properties. | Click into any model → no shapes section |
| 5 | 🟢 Polish | model-mgmt | 1 | Type references (including xsd types) need consistent styling — color, icon (use model-declared icon when available). Currently unstyled plain text. | Model detail page → types listed without visual distinction |
| 6 | 🟡 Bug | model-mgmt | 1 | Analytics/growth charts show incorrect data for most new types — growth not displayed correctly. | Model detail → stats charts |
| 7 | 🟢 Polish | model-mgmt | 1 | Model detail page has too much whitespace on right side. Should use centered layout. Relationship map should use 100% width and height. | Model detail page layout |
| 8 | 🟡 Bug | model-mgmt | 1 | Inference Settings UI is confusing — no separation between items in "in this model" section. Needs unordered list formatting, better visual separation, and tooltip help text explaining each line. | Model detail → Inference section |
| 9 | 🟢 Polish | model-mgmt | 1 | Model detail page is laggy to load — API calls likely heavy. Needs performance investigation. | Click into any model → noticeable delay |
| 10 | 🟡 Bug | workspace | 3 | Bottom panel EVENT LOG tab shows stale placeholder "Event Log Explorer — coming in Phase 16" — event log was built in M012. | Object Browser → bottom panel → EVENT LOG tab |
| 11 | 🟢 Polish | workspace | 3 | Explorer shows "Project Shape", "Person Shape" etc. — the " Shape" suffix is noisy. Should show just the type name. | Object Browser → OBJECTS section |
| 12 | 🟡 Bug | workspace | 3 | OBJECTS dropdown is poorly organized — raw model IDs with `(by-type)` suffix, VFS Mounts 404s, no visual grouping between generic modes and per-model filters. | Object Browser → OBJECTS dropdown |
| 13 | 🟢 Polish | object-crud | 2 | Object view is bland/generic — no distinctive color, no type-colored accents, flat gray/white palette. Needs visual identity and warmth. | Create any object → view it |
| 14 | 🟢 Polish | object-crud | 2 | Type badge shows raw namespace IRI (`sempkm:model:basic-pkm:Note`) — should be a styled pill with type icon and just the type name "Note". | Object header bar |
| 15 | 🟢 Polish | object-crud | 2 | Body editor uses code-editor line numbers — feels wrong for note-taking. Should feel like a writing surface, not an IDE. | Object body area |
| 16 | 🟢 Polish | object-crud | 2 | "2 properties" link in header is cryptic — unclear what properties, why 2. Needs better labeling or context. | Object header bar |
| 17 | 🟢 Polish | object-crud | 2 | Right panel sections (RELATIONS, LINT, COMMENTS, INBOX, COLLABORATION) all have equal visual weight, most are empty — wall of "nothing here" messages. Needs smarter collapse/hide when empty. | Object right panel |
| 18 | ✅ Fixed | object-crud | 2 | Form helptext has too much vertical spacing — wastes screen real estate. Fixed in Wave 5 (`forms.css`: tightened `.form-field`, `label`, `.field-help`, `.field-helptext`, and `.form-group-content` spacing). | Create object form |
| 19 | 🟢 Polish | object-crud | 2 | Read view properties table — no visual distinction between property name and value (same font, weight, color). Needs bolder labels or muted values. No zebra striping or separators. | Object read view → properties |
| 20 | 🟢 Polish | object-crud | 2 | Read view has no `?` tooltip icons on properties — edit form has them but read view doesn't. Should show helptext in both modes. | Object read view vs edit form |
| 21 | ✅ Fixed | object-crud | 2 | Edit form inputs are fixed-width (~55% of panel) — right half is dead white space. Fixed in Wave 5 (`forms.css`: removed narrow `72ch`/`760px` container caps on `.object-form-container` / `.object-face-edit .object-form-container` so inputs scale responsively to full panel width). | Object edit form |
| 22 | ✅ Fixed | object-crud | 2 | Edit form section headers (Content, Relationships, Metadata) have tiny orange squares — don't create strong visual grouping. Fixed in Wave 5 (`forms.css`, `object_form.html`, `_group.html`: clean uppercase section headers with subtle horizontal separators, no boxed cards/left accent bars, calm inline Form Guide link, and primary Save / ghost Cancel / destructive Delete semantics). | Object edit form |
| 23 | ✅ Fixed | ui-quality | 21 | Lists and panels across the entire Object Browser lack visual borders, zebra striping, or subtle separators — properties table, relations panel, lint results, comments, explorer tree items all blend together. Fixed in Wave 6 (`workspace.css`, `views.css`: systemic hairline `--color-border-subtle` dividers across `.tree-node`, `.tree-leaf`, `.relation-item`, `.view-menu-item`, `.property-label`/`.property-value`, and even-row `.property-row` zebra striping). | All panels in Object Browser |
| 24 | 🟡 Bug | workspace | 3 | Command palette (ninja-keys) has a scroll jump bug — moving mouse slowly from top to bottom, near "Create Project" the list scrolls away. Likely a hover-highlight layout shift or overflow issue inside the shadow DOM. | F1 → move mouse slowly down the command list |
| 25 | 🟡 Bug | object-crud | 2 | Relationship autocomplete dropdowns don't dismiss on click-outside or Escape — must click another element to close. Affects all relation search fields (Participants, Notes, Tasks, Milestones, About Concepts, etc.). | Edit any object → click a relation search field → type → try to dismiss |
| 26 | 🟡 Bug | object-crud | 2 | Tag autocomplete dropdown gets clipped/cutoff by the Metadata section container boundary. Dropdown renders inside parent instead of escaping to document.body. Same stacking context issue as dockview popovers (KNOWLEDGE.md). | Edit object → Metadata → Tags → type "garden" → dropdown is cut off at bottom |
| 27 | 🟡 Bug | workspace | 3 | URL never changes while browsing — no browser history integration. Can't bookmark, share, or use back/forward to navigate. Closing a tab is irreversible — no undo, no "Reopen closed tab" in command palette. | Open objects, switch tabs, close a tab → URL stays at /browser/, no way to recover |
| 28 | 🟢 Polish | workspace | 3 | Explorer OBJECTS panel entries should show hover-reveal action buttons — `?` tooltip with shape/type description from ontology, and a delete button for object instances. | Hover over entries in explorer → no actions appear |
| 29 | 🔴 Broken | object-crud | 2 | Object deletion does not exist — no `object.delete` command, no delete button in UI, no command palette entry. There is no way to delete an object. Need: backend command handler (event-sourced soft delete or hard delete), UI button on object header and explorer hover, confirmation dialog. | Try to delete any object → no mechanism exists |
| 30 | 🔴 Broken | object-crud | 2 | Save does a full replace instead of diffing — every save sends ALL fields as if new, even unchanged ones. Causes: (1) unnecessary `body.set` events when body wasn't edited, (2) event log shows `(new)` for properties that already existed (e.g. Type showing as `(new) → observation` when it was already observation), (3) pollutes event history with noise, making real changes hard to find. The editor.js save should diff current vs original values and only send changed fields. | Edit "Be Useful" → only add About Concepts → save → event log shows body.set + all properties as (new) |
| 31 | 🟢 Polish | workspace | 3 | Tab styling — tab colors too close to background color, not prominent enough. Tabs don't stand out visually. | Multiple tabs open → hard to distinguish active vs inactive |
| 32 | 🔴 Broken | ui-quality | 21 | Severe backend performance issue — opening an object takes 4+ seconds. Network tab shows "Waiting for server response" at 4.07s on individual requests. Opening one object triggers a cascade of htmx partial loads (object tab, comments, inbox, lint, relations, shapes) each hitting the API with slow SPARQL queries. Needs performance profiling and optimization (query caching, parallel loading, lazy loading of secondary panels). | Open any object → 4+ second delay, visible in Network tab |
| 33 | 🟡 Bug | workspace | 3 | Persona "Create New" doesn't work from command palette — requires typing a name in the search field first then selecting the action, which is not discoverable. No modal/dialog prompt for the name. | F1 → Persona: Create New → nothing happens unless you typed a name first |
| 34 | 🟡 Bug | workspace | 3 | Layout "Save As" has same broken UX as persona create — "type a name above, then select this item to save" is not discoverable. Should show an input dialog. | F1 → Layout: Save As → same issue |
| 35 | 🟢 Polish | workspace | 3 | Personas vs Named Layouts distinction is unclear to users. Personas = layout + sidebar positions + explorer mode (server-stored). Layouts = dockview panel arrangement only (localStorage). Consider merging into a single "Workspace" concept or at minimum clarifying the difference in UI. | F1 → see both Persona and Layout sections |
| 36 | 🔴 Broken | views | 4 | Generic Table View shows "No objects found" even with "All Types" selected — objects exist (visible in explorer + just created). The generic view query is broken. | VIEWS → Table View → All Types selected → empty table |
| 37 | 🟢 Polish | views | 4 | Type filter pills are overwhelming — 37 pills across 4 rows, all with " Shape" suffix. Unscalable. Replace with a dropdown that only shows types present in the current query's result set. | Table View → type pills area |
| 38 | 🟢 Polish | views | 4 | Remove "View Variants" dropdown — concept is confusing and adds no clear value. The query/scope dropdown is sufficient. | Table View → "All Objects" variant dropdown |
| 39 | 🟢 Polish | views | 4 | View toolbar needs clearer separation between query filter (what universe of objects) and type filter (which types within that universe). Query dropdown should be primary, type dropdown secondary and smart-filtered. | Table View toolbar |
| 40 | 🟢 Polish | workspace | 3 | View icons in explorer VIEWS section (Spatial Canvas, Ontology Viewer, Table, Cards, Graph, Kanban) are too dim/muted — need brighter colors to stand out. | Explorer → VIEWS section → first 6 entries |
| 41 | 🔴 Broken | views | 4 | Cards View is broken — doesn't render/load. | VIEWS → Cards View → broken |
| 42 | 🟡 Bug | model-mgmt | 1 | Model detail relationship graph — hover popover appears far away from the node, not anchored to it. Likely the dockview stacking context / CSS transform coordinate issue (documented in KNOWLEDGE.md for Cytoscape). | Admin → model detail → relationship graph → hover a node |
| 43 | ✅ Fixed | views | 4 | Graph view node hover popover — property names and values need alignment (left-align labels, right-align or indent values). Add borders/separators between rows. Fixed in Wave 7 (`views.css`: two-column CSS Grid `.graph-popover-prop` layout with hairline `--color-border-subtle` dividers and even-row striping). | Graph View → hover a node → popover content is unstyled |
| 44 | 🟢 Polish | views | 4 | Kanban cards are too bare — just a title in a white box. Need: type icon, priority indicator, due date, assignee, tags. Compare to Trello/Linear card density. | Kanban View → cards show only title |
| 45 | 🟢 Polish | views | 4 | Kanban column headers need color coding and icons from the Mental Model's SHACL enum values. Currently plain text + count. | Kanban View → column headers "Todo", "In Progress" etc. |
| 46 | 🟢 Polish | views | 4 | Kanban cards need hover-reveal action buttons — delete, open in new tab, and a mini popover with key properties. | Kanban View → hover a card → nothing happens |
| 47 | 🟢 Polish | views | 4 | Kanban pills should only show types that have a status field (sh:in enum) — showing all 37 types makes no sense for kanban. Smart filtering by renderer compatibility. | Kanban View → pill bar shows all types including ones without status fields |
| 48 | 🟡 Bug | views | 4 | Calendar View doesn't take 100% available width — only fills after manually collapsing explorer/details panels. Should be responsive to available space. | Open Calendar View with panels open → doesn't fill |
| 49 | 🟡 Bug | views | 4 | Calendar nav buttons (back/forward arrows) invisible in dark mode — icon stroke color matches dark button background. Only "today" button text is visible. | Calendar View → upper left nav buttons → dark rectangle with invisible icons |
| 50 | 🟢 Polish | views | 4 | Calendar filter text field shows raw namespace IRI (`sempkm:model:basic-p...`) instead of human-readable label. | Calendar View → filter field |
| 51 | 🟢 Polish | views | 4 | Timeline/Gantt bars are plain gray rectangles — no color coding by status/priority, no progress indicator, no type icon. Small empty white squares on left edge of bars look like broken checkboxes. | Timeline View → bar styling |
| 52 | 🟢 Polish | views | 4 | Timeline has no "scroll to today" button — opens showing December/January seed data instead of current date. Calendar has a "today" button but timeline doesn't. | Timeline View → shows old dates, no navigation aid |
| 53 | 🟡 Bug | views | 4 | Timeline pills should only show types with date fields (scheduledStart, dueDate, etc.) — same smart filtering issue as kanban (#47). | Timeline View → all 37 types shown |
| 54 | 🟡 Bug | views | 4 | Timeline/Gantt popover (on bar click/hover) is impossible to dismiss — no click-outside or Escape handling. Same class of issue as relation autocomplete (#25). | Timeline View → click a bar → popover sticks |
| 55 | 🟡 Bug | views | 4 | Timeline doesn't fill 100% available height — Gantt area uses ~30% of viewport, rest is empty white space below. | Timeline View → large empty area below bars |
| 56 | ✅ Fixed | views | 4 | Timeline should show object detail in a right-hand panel when a bar is selected (like calendar does when clicking an event). Fixed in Wave 7 (`timeline.js`, `timeline_view.html`: clicking a bar calls `SemPKM.refreshRightPane(task.id)` + `SemPKM.openTab(task.id, task.name)` with hover popup and drag guard). | Timeline View → click a bar → no detail panel |
| 57 | 🟡 Bug | views | 4 | No discoverable way to save the current view — save button/flow is missing or broken. | Any view → try to save → unclear how |
| 58 | 🟡 Bug | views | 4 | Saved Views menu/section doesn't work — saved views can't be loaded or managed. | Explorer → Saved Views |
| 59 | 🟢 Polish | workspace | 3 | View names in explorer VIEWS section are underlined (link-styled) — inconsistent with other explorer items which are plain text. | Explorer → VIEWS → entries are underlined |
| 60 | ✅ Fixed | views | 4 | No seed data exists for Map View — no models define geo properties (wgs84:lat/long). Fixed in Wave 7 (`models/basic-pkm/{shapes,seed}/basic-pkm.jsonld`, `map_view.html`: added `wgs84:lat`/`wgs84:long` properties on `bpkm:EventShape`, sample coordinates on starter events, and inline SVG `L.divIcon` pins). | Map View → nothing to display |
| 61 | ✅ Fixed | views | 5 | Eisenhower Matrix (and all 15 Business Planning containers) creation had zero workflow guidance. Fixed in Wave 6 (`_bp_inline.py`, `partials/_bp_inline_header.html` + `bp_*_inline.html`: empty containers display inline workflow guidance explaining item types, linking predicates, and CSP-safe quick-create buttons instead of "No content"). | Create Eisenhower Matrix → save → now what? |
| 62 | ✅ Fixed | views | 5 | Eisenhower Matrix (and all 15 Business Planning containers) object read view showed generic properties table + "No content" instead of visual layout. Fixed in Wave 6 (`objects.py`, `_bp_inline.py`, `object_read.html`, `partials/bp_*_inline.html`: inline Quadrant, BMC/LeanCanvas, OKR, Decision Matrix, Porter, PESTLE, BSC, RACI, and Value Chain visual components on read view). | Create Eisenhower Matrix → save → cancel edit → see flat properties, no grid |
| 63 | 🔴 Broken | object-crud | 2 | `object.create` does not set `dcterms:created` automatically — new objects have no creation timestamp. The "Eisenhower Matrices Table" shows the seed data row with a CREATED value but the user-created row has an empty CREATED cell. | Create any object → view in table → CREATED column is empty |
| 64 | ✅ Fixed | views | 5 | "Browse: Eisenhower Quadrant" and Business Planning ViewSpec routes 404ed (`/{quadrant,bmc,okr,decision-matrix}/{spec_iri}` missing; `LeanCanvasSection` hardcoded to `sectionContent`). Fixed in Wave 6 (`views/router.py`, `views/service.py`, `bmc.js`, `bmc.css`, `models/business-planning/views/business-planning.jsonld`). | Explorer → VIEWS → no quadrant entry |
| 65 | 🟢 Polish | object-crud | 2 | Object tab header needs a refresh button (cycle icon, same as explorer panel) next to the star/favorite icon. Currently no way to reload an object without closing and reopening the tab. | Any object tab → no refresh action |

### Round 2 (2026-10-28) — re-verification after M048–M056

> Dev data was wiped on 2026-04-05 by `docker compose down -v` in M048/S04/T02 (R09 violation). Instance rebuilt from model seed data. Guards added: `.claude/hooks/guard-docker-volumes.sh` (Claude Code sessions only), and the dev data volumes are now `external: true` in `docker-compose.yml` so `down -v` can't delete them from any tool. `scripts/verify-docker-fresh.sh` (the script that did the wipe) now uses a throwaway `sempkm-fresh` project and volumes.

**Pick up here:** section 1 detail-page checks (#4b shapes tab, #5–#9). Logged in as `admin@example.com`; `james.quacinella@gmail.com` not yet re-invited; Ideaverse not yet re-imported.

| # | Severity | Category | Section | Description | Repro Steps |
|---|----------|----------|---------|-------------|-------------|
| 3 | ✅ Fixed | model-mgmt | 1 | Verified: "Available Models" list auto-discovers `/app/models/` with one-click Install. All 5 missing models installed from it. | Admin → Mental Models |
| 4a | ✅ Not a bug | model-mgmt | 1 | Verified: business-planning shapes graph has all 33 NodeShapes after reinstall. The 2-of-33 was stale data from an older install. | SPARQL count of sh:NodeShape |
| 66 | ✅ Fixed | model-mgmt | 1 | Mental Models page recursively embedded itself (40+ copies, growing) — `GET /models/{model_id}` was registered before `GET /models/marketplace`. Fixed in `ceb1060b` (`admin/router.py`); route-order regression test added in `46442141` (`backend/tests/test_stage1_sse_and_labels.py`). | Admin → Mental Models → page grows endlessly |
| 67 | ✅ Fixed | infra | Pre-flight | Validation queue worker `ValueError: task_done() called too many times` on shutdown/hot-reload. Fixed in `39acd45d` (`backend/app/validation/queue.py` + `backend/tests/test_stage0_backend.py`). | Edit any backend file → watch api logs |
| 68 | ✅ Fixed | infra | Pre-flight | Login Send Magic Link button stayed disabled after a failed/unknown-email attempt. Fixed in `cfb6c0c9` (`frontend/static/js/auth.js` re-enables button in `finally` unless redirecting). | Login with unknown email → button disabled |

### Round 3 (2026-11-29) — Stages 0–5 Stabilization, Foundation & Spatial Canvas 2.1

> Summary of TOUR items and newly caught issues resolved across Stages 0–5 (verified via unit tests, E2E suites, and live browser checks). Round 1 items not listed below remain unverified / open.

| # | Severity | Category | Section | Description | Resolution |
|---|----------|----------|---------|-------------|------------|
| 4b | ✅ Fixed | model-mgmt | 1 | Model detail page Shapes tab showing all SHACL NodeShapes and properties. | `46442141` (`model_detail.html`, `test_stage1_sse_and_labels.py`) |
| 5 | ✅ Fixed | model-mgmt | 1 | Styled type & `xsd:*` datatype reference badges with model-declared colors and icons. | `46442141`, `6b2d707d` (`admin/router.py`, `model_detail.html`) |
| 6 | ✅ Fixed | model-mgmt | 1 | Model detail growth charts with `dcterms:created` fallback, active-window anchoring, and Chart.js init inside htmx-swappable content block. | `46442141`, `6b2d707d` (`admin/router.py`, `model_detail.html`) |
| 7 | ✅ Fixed | model-mgmt | 1 | Centered Model Detail layout and full-width/full-height Cytoscape relationship map container. | `46442141`, `6b2d707d` (`model_detail.html`, `model_ontology_diagram.html`) |
| 8 | ✅ Fixed | model-mgmt | 1 | Inference Settings list separation and plain-English tooltip help text per rule. | `46442141` (`admin/router.py`, `model_detail.html`) |
| 9 | ✅ Fixed | model-mgmt | 1 | Model detail load latency: replaced 1+N shape queries with 1 batched SPARQL query (`_query_shapes_batched`) and concurrent `asyncio.gather` calls. | `46442141` (`admin/router.py`, `test_stage1_sse_and_labels.py`) |
| 15 | ✅ Fixed | object-crud | 2 | Body editor converted from IDE line-number gutter to distraction-free writing surface. | `c05c0903` (`frontend/static/js/editor.js`, `object_tab.html`) |
| 16 | ✅ Fixed | object-crud | 2 | Cryptic "2 properties" toggle replaced with explicit `Show/Hide N properties` label, chevron icon, and `aria-expanded`. | `c05c0903` (`object_tab.html`) |
| 17 | ✅ Fixed | object-crud | 2 | Right panel shows a unified empty state (`#right-pane-empty`) instead of a wall of empty sections when no object tab is active. | `c05c0903` (`workspace.html`, `workspace.js`) |
| 24 | ✅ Fixed | workspace | 3 | Command palette (`ninja-keys`) scroll jump bug fixed. | `c05c0903` (`workspace.js`) |
| 33, 34, 35 | ✅ Fixed | workspace | 3 | Persona Create New & Layout Save As now open native `SemPKM.ui.prompt` input dialogs, with clear labels distinguishing local Pane Arrangements from server-synced Workspace Profiles. | `c05c0903` (`workspace.js`) |
| 42 | ✅ Fixed | model-mgmt | 1 | Model detail Cytoscape relationship graph hover popover fixed to anchor cleanly to the hovered node (`position: fixed` viewport coordinates). | `6b2d707d` (`model_ontology_diagram.html`) |
| 48 | ✅ Fixed | views | 4 | Calendar view resizes cleanly to 100% available width/height via `ResizeObserver`. | `c05c0903` (`calendar_view.html`) |
| 50 | ✅ Fixed | views | 4 | View toolbar filter placeholder humanizes raw IRI/QName type fallbacks. | `c05c0903` (`view_toolbar.html`) |
| 55 | ✅ Fixed | views | 4 | Timeline/Gantt view fills 100% available height (`flex: 1 1 auto; height: 100%` + dynamic `container_height`). | `c05c0903` (`timeline_view.html`) |
| 65 | ✅ Fixed | object-crud | 2 | Object tab header includes an accessible refresh button (`SemPKM.refreshObjectTab`). | `c05c0903` (`object_tab.html`) |
| 69 | ✅ Fixed | infra | 3 / 7 | `/browser?panel=sparql` sidebar link & nginx trailing-slash 301s dropped `:4000` port on port-mapped dev stacks. Fixed via `absolute_redirect off`, `Host $http_host`, and `/browser/?panel=sparql`. | `6b2d707d` (`frontend/nginx.conf`, `_sidebar.html`) |
| 70 | ✅ Fixed | events | 19 | `/events` Event Console layout, shared Event Log styling, and htmx filter targets broken after CSS refactor. Restored shared styles and filter targeting. | `167dd399` (`events.py`, `event_console.html`, `event_log.html`, `style.css`) |
| 71 | ✅ Fixed | docs | 20 | `/docs` (Swagger UI) & `/redoc` blocked by default nginx CSP on CDN scripts/workers. Added scoped CSP headers + regression tests. | `791828d4` (`nginx.conf`, `nginx.demo.conf`, `test_api_docs_links.py`) |
| 72 | ✅ Fixed | ui-quality | 21 | Undefined CSS custom properties, WCAG contrast regressions, and design-token drift across themes. Resolved all tokens, unified Teal design system, and added `scripts/check-css-tokens.py` + `test_css_tokens.py`. | `0942ffe4`, `7e87a294` |
| 73 | ✅ Fixed | canvas | 6 | Spatial Canvas v1 blockers (`saveSessionAs` dialog/JSON bug, Saved Views drag payload) fixed, followed by full Spatial Canvas 2.0/2.1 overhaul (12-module engine, infinite SVG, 3D flip, Semantic Zoom, Smart Frames, Mind-Map, AI Convo Notes, htmx Live Blocks, Nested Portals, JSON Canvas 1.0) verified 22/22 E2E. | `d9864724`, `908f4625`..`1eb26f91` |
| 74 | ✅ Fixed | workspace | 2 / 3 | Quick Capture recursion bug, Research/CRM model label fallbacks, and rich reference autocomplete fixed. | `8304d624` |
| 79 | ✅ Fixed | validation | 9 | Right-pane `#lint-content` auto-refreshes immediately on save via `SemPKM.eventBus` (`lint:complete`) without 2s timeout, inline `<script data-lint-sse>` removed from `lint_panel.html`, and `refreshRightPaneSection` guards non-2xx responses. | `agent/workspace-shell` (`lint_panel.html`, `workspace.js`) |
| 80 | ✅ Fixed | workspace | 3 / 21 | Shell density & accessibility pass: 48px default icon rail with `Alt+Shift+\` toggle & unclipped tooltips, Admin/Developer sidebar groups behind Settings/User Menu toggles, consolidated Import submenu, Explorer hover actions keeping `+` visible, collapsed Inbox by default, and `:focus-visible` + `prefers-reduced-motion` flip crossfade guards. | `agent/workspace-shell` (`_sidebar.html`, `sidebar.js`, `settings.py`, `workspace.css`, `style.css`, `views.css`, `canvas.css`) |
| GH #68 | ✅ Fixed | infra | Pre-flight | Setup wizard `POST /api/setup/configure-instance` sentinel guard excludes `urn:sempkm:StateGraph` and `urn:sempkm:model:*`, applies `data/.instance-config.json` immediately in-memory without being shadowed by the placeholder `BASE_NAMESPACE=https://example.org/data/`, and verifies against real RDF graphs + E2E. | `agent/setup-infra-w4` (`setup_routes.py`, `config.py`, `test_instance_config.py`, `01-setup-wizard.spec.ts`) |
| GH #69 | ✅ Fixed | infra | Pre-flight / 1 | Fresh startup installs `basic-pkm` schema/shapes/views/rules with `skip_seed=True` (unless `DEMO_MODE=true`) and defers seed materialization until `POST /api/auth/setup` completes (with optional `include_seed` checkbox in Step 2), keeping `urn:sempkm:current` clean before onboarding. | `agent/setup-infra-w4` (`main.py`, `services/models.py`, `auth/router.py`, `auth/schemas.py`, `setup.html`, `auth.js`, `test_starter_seed.py`, `01-setup-wizard.spec.ts`) |
| 18, 21, 22 | ✅ Fixed | object-crud | 2 | SHACL Create/Edit form visual polish (`wt-forms`): responsive full-width input layout on `.object-form-container` / `.object-face-edit`, tighter `.form-field`/`.field-help`/`.form-group-content` spacing, clean uppercase collapsible section headers with hairline separators, calm inline `.form-helptext-top` Form Guide link, Lucide collapse toggle (zero stray `◁▷`), and primary `Save` / ghost `Cancel` / `--color-danger` `Delete` semantics. | `agent/shacl-forms` (`forms.css`, `workspace.css`, `object_form.html`, `_group.html`, `object_tab.html`, `shacl-form-redesign.spec.ts`) |
| 23 | ✅ Fixed | ui-quality | 21 | Systemic separators & Object Read/Editor Polish (`GH #94`): compact Cards view (`~92px` `.flip-card` with type chip, 2-line excerpt, tags, modified date, relation count), read-view `.property-table`/`.tag-pill`/`.ref-pill` wrapping without clipping inline `.inferred-badge`/`.mirrored-badge`, Lucide editor toolbar + Link-to-Object (`[[`) & ordered-list commands, and hairline `--color-border-subtle` dividers across tree nodes, relations, view menu items, and property rows. | `agent/views-graph` (`views/service.py`, `views/router.py`, `cards_view.html`, `object_tab.html`, `editor.js`, `views.css`, `workspace.css`, `wave6-polish.spec.ts`) |
| 61, 62, 64 | ✅ Fixed | views | 5 | Business Planning ViewSpec routes, LeanCanvas fix, & all 15 inline container read renderers (`GH #95`): added `/browser/views/{quadrant,bmc,okr,decision-matrix}/{spec_iri}` + `/data` routes, `LeanCanvasSection` (`leanSectionContent` + 9 blocks + ViewSpec), and container-scoped inline visual renderers + empty-state workflow guidance across all 15 BP frameworks (including 0-score `DecisionMatrix`). | `agent/views-graph` (`views/router.py`, `views/service.py`, `browser/objects.py`, `browser/_bp_inline.py`, `object_read.html`, `partials/bp_*_inline.html`, `bmc.js`, `bmc.css`, `business-planning.jsonld`, `bp-inline-and-views.spec.ts`) |

### Round 4 (2026-11-30) — Waves 6–11 Shipped Features & Fixes

| # | Severity | Category | Section | Description | Resolution |
|---|----------|----------|---------|-------------|------------|
| GH #70 | ✅ Fixed | infra | Pre-flight | Setup wizard custom domain (`POST /api/setup/configure-instance` + `setup.html` + `auth.js`) now accepts valid `http://`/`https://` namespace URIs with optional paths (e.g. `https://example.org/kb/` -> `base_namespace="https://example.org/kb/"`, `app_base_url="https://example.org"`) while preserving bare-hostname back-compat (`https://<host>/data/`) and rejecting invalid URI syntax (`?`, `#`, `user:pass@`, non-HTTP(S) schemes, whitespace). | `agent/setup-infra` (`setup_routes.py`, `setup.html`, `auth.js`, `test_instance_config.py`, `01-setup-wizard.spec.ts`) |
| GH #72 | ✅ Fixed | model-mgmt | 1 | Mental Model install supports `skip_seed` / `include_seed` (defaulting to include seed data) across `POST /api/models/install`, `POST /admin/models/install` (also passes `user_id=user.id`), `POST /admin/models/marketplace-install` + `MarketplaceRegistryService.download_and_install()`, and all Admin UI install forms (`models.html`, `_marketplace.html`). | `agent/setup-infra` (`models/router.py`, `admin/router.py`, `marketplace.py`, `models.html`, `_marketplace.html`, `test_model_install_skip_seed.py`, `test_marketplace_service.py`, `admin-model-lifecycle.spec.ts`) |
| GH #99 | ✅ Fixed | object-crud | 2 | Wired `shapes_service=shapes_service` (plus `client=client` and `type_iris=[type_iri] if type_iri else None` on `handle_object_patch`) into HTML form `create_object` and `save_object` in `backend/app/browser/objects.py` so browser form creates/saves inherit full SHACL `sh:datatype` and `sh:class` RDF coercion from `#93`. | `agent/workspace-shell-w7` (`backend/app/browser/objects.py`, `test_workspace_shell_w7.py`, `workspace-shell-w7.spec.ts`) |
| GH #26 | ✅ Fixed | workspace | 16 / 23 | Disambiguated the `"Federation"` naming collision across UI labels and guide docs: Admin & SPARQL Console use **SPARQL Remote Endpoints** (`/admin/federation` kept backward-compatible), while Workspace Explorer/Right Pane use **SHARED GRAPHS**, **COLLABORATION**, and **INBOX** (LDN instance sync via `/api/federation/*`), documented consistently across `04-workspace-interface.md`, `23-sparql-console.md`, `50-federation.md`, and `appendix-d-glossary.md`. | `agent/workspace-shell-w7` (`admin/index.html`, `admin/federation.html`, `partials/{shared_nav_*,inbox_panel,collaboration_panel}.html`, `sparql-console.js`, guide docs, `test_workspace_shell_w7.py`, `workspace-shell-w7.spec.ts`) |
| GH #100 | ✅ Fixed | workspace | 2 / 4 | Replaced legacy `"B I H 🔗"` editor toolbar in `object_tab_app.html` with Lucide icons + `lucide.createIcons` initialization matching `object_tab.html`, and fixed non-dockview `loadViewContent` `/table/` fallback in `workspace.js` so every renderer type routes to `/browser/views/<viewType>/<viewId>`. | `agent/workspace-shell-w7` (`object_tab_app.html`, `workspace.js`, `test_workspace_shell_w7.py`, `workspace-shell-w7.spec.ts`) |
| GH #101 | ✅ Fixed | docs | 3 / 14 / 34 | Updated stale `"API Keys"` / `"Generate New Key"` web UI terminology to **API Tokens** / **Settings → Virtual Filesystem → Generate API Token** across `04-workspace-interface.md`, `14-settings.md`, `34-browser-extension.md`, `35-context-overlay.md`, `46-mobile-app-context.md`, and `appendix-d-glossary.md` (with `test_guide_structure.py` coverage). | `agent/workspace-shell-w7` (`docs/guide/*.md`, `test_workspace_shell_w7.py`) |
| GH #18 | ✅ Fixed | object-crud | 2 | Added first-class event-sourced `object.delete` command handler (`POST /api/commands` & `POST /api/commands/bulk`) + `sempkm_app_sdk` `CommandClient` support: removes outbound/inbound triples and referencing `sempkm:Edge` resources, records deleted triples in the event graph for `EventQueryService.build_compensation()` undo (`object.delete.undo`), supports `@slot:` batch references, and returns 404 on missing targets. | `agent/app-sdk-w7` (`commands/handlers/object_delete.py`, `commands/schemas.py`, `commands/dispatcher.py`, `commands/router.py`, `events/query.py`, `sdk/sempkm_app_sdk/clients/commands.py`, `test_object_delete.py`, `object-delete-command.spec.ts`) |
| GH #24 | ✅ Fixed | apps | 12 | Relaxed `AppSettingDef.key` regex (`^[a-zA-Z][a-zA-Z0-9_]*$`) to support underscores (`snake_case`) and unified setting key/label/input-type/options validation with Mental Model `ManifestSettingDef`. | `agent/app-sdk-w7` (`apps/manifest.py`, `models/manifest.py`, `test_manifest_setting_key.py`) |
| GH #98 | ✅ Fixed | research-pkm | 1 / 2 | Research Workflow v2 (`wt-research`): added DOI / arXiv / PDF Paper Auto-Import modal (Crossref/arXiv lookup, offline fixture injection, pure-Python PDF metadata & FlateDecode text extraction, event-sourced `res:Paper` creation + PDF storage) and Split-Pane Paper Reader on `res:Paper` tabs with inline `res:Claim` (`res:extractedFrom`) & supporting/refuting `res:Evidence` (`res:supports`/`res:refutes`, `res:fromPaper`) extraction. | `agent/research-pkm-w7` (`browser/research.py`, `browser/router.py`, `workspace.html`, `object_tab.html`, `object_read.html`, `partials/research_*.html`, `research-workflow.js`, `actions.js`, `research-workflow.css`, `test_research_workflow.py`, `research-workflow.spec.ts`) |
| 43, GH #96 | ✅ Fixed | views | 4 | Graph View legibility, hover popover alignment & Claims/Evidence Argument layout (`GH #96`): side node labels with text halos, Explorer-matching node colors via `IconService`, edge labels revealed cleanly on hover/selection instead of cluttered rotated text, automatic `fit()` on load, two-column CSS Grid `.graph-popover-prop` alignment (`#43`), and layered `Paper -> Claim -> Support / Refute Evidence` hierarchy with emerald support vs dashed crimson refute styling + legend when `research` objects are in view. | `agent/views-graph-w7` (`graph.js`, `views.css`, `views/router.py`, `graph_view.html`, `test_wave7_views_graph.py`, `wave7-views-graph.spec.ts`) |
| 56, 60, GH #97 | ✅ Fixed | views | 4 | Timeline bar click & Map View geo seed pins (`GH #97`): extracted Timeline init to `timeline.js` where clicking a Gantt bar opens the object tab and refreshes the right Details pane (`#56`), added `wgs84:lat`/`wgs84:long` properties to `bpkm:EventShape` + seed coordinates on `basic-pkm` events + CSP-safe inline SVG Leaflet `L.divIcon` pins (`#60`). | `agent/views-graph-w7` (`timeline.js`, `timeline_view.html`, `map_view.html`, `views.css`, `models/basic-pkm/*`, `test_wave7_views_graph.py`, `wave7-views-graph.spec.ts`) |
| GH #102 | ✅ Fixed | infra | Pre-flight | Disabled `slowapi` rate limiting by default in `backend/tests/conftest.py` (`RATE_LIMIT_ENABLED=false` before `app.*` imports + `autouse` `limiter.reset()` fixture) so multi-suite `pytest` invocations never suffer cross-suite `429` bleed while dedicated rate-limit tests in `test_security_hardening.py` and `test_stage0_backend.py` still opt in cleanly. | `agent/app-sdk-w8` (`backend/tests/conftest.py`) |
| GH #103 | ✅ Fixed | object-crud | 2 / 19 | Same-batch `@slot:<name>` `object.create`/`object.upsert` → `object.delete` pending-triple resolution and post-delete `materialize_inserts` pruning in `commands/router.py`, `dispatcher.py`, and `handlers/object_delete.py`, plus `event_log.html` Undo button gating updated to enable Undo on `object.delete` events (while keeping `.undo` events disabled). | `agent/app-sdk-w8` (`commands/router.py`, `dispatcher.py`, `handlers/object_delete.py`, `event_log.html`, `test_object_delete.py`, `conditional-body-set.spec.ts`) |
| GH #20 | ✅ Fixed | api | 2 | Server-side Markdown body SHA-256 content hash (`GET /api/commands/body-hash`, `X-SemPKM-Body-Hash` / `ETag` response headers) + optional `expected_hash` / `if_match` optimistic concurrency check on `body.set` and `body.diff` returning `409 Conflict` (`current_hash`, `expected_hash`) on mismatch while preserving unconditional `body.set` compatibility, plus `sempkm_app_sdk` `CommandClient.get_body_hash()`, `set_body()`, `compute_body_hash()`, and `BodyConflictError`. | `agent/app-sdk-w8` (`commands/{exceptions,schemas,dispatcher,router}.py`, `handlers/body_{set,diff}.py`, `sdk/sempkm_app_sdk/clients/commands.py`, `test_conditional_body_set.py`, `conditional-body-set.spec.ts`) |
| GH #21 | ✅ Fixed | apps | 12 | Platform-rendered app settings UI (`/admin/apps/{app_id}/settings` + `/api/apps/{app_id}/settings`, `apps/settings_service.py`, `templates/apps/{settings,_settings_form}.html`) auto-generated from manifest `AppSettingDef` declarations (`text`, `password`, `toggle`, `select`, `number`, reset-to-defaults), invoking `@app.on_settings_changed` via `AppProxy.invoke_lifecycle()` and dispatching redacted `app.settings.changed` webhooks. | `agent/app-sdk-w8` (`apps/{admin_router,router,proxy,settings_service}.py`, `templates/apps/*`, `sdk/sempkm_app_sdk/app.py`, `test_app_settings_platform.py`, `app-settings-platform.spec.ts`) |
| GH #23, GH #19 | ✅ Fixed | vfs-sync | 4 | WebDAV write authorization & read-only guards (`GH #23`) + pluggable/template-driven mount strategies (`GH #19`): enforced role (`owner`/`member` vs `guest` `403`), token-scope, `read_only` mount, and system-projection guards on WebDAV `PUT`/`DELETE`/`MKCOL`/`MOVE`; added `template` strategy (`path_template` + traversal sanitization + `STRATEGY_REGISTRY` + WebDAV write-back + Settings/VFS Browser UI via `vfs-mounts.js`/`vfs-mounts.css`). | `agent/vfs-sync-w8` (`backend/app/vfs/*`, `_vfs_settings.html`, `vfs-mounts.js`, `vfs-mounts.css`, `vfs-browser.js`, `test_vfs_auth_and_templates.py`, `vfs-templates-and-auth.spec.ts`, `25-vfs.md`, `CODEBASE.md`, `TOUR.md`) |
| GH #105 | ✅ Fixed | object-crud | 2 | Click-to-Edit Object View replacing 3D flip card (`WORKSPACE-UI-POLISH D.7`): replaced `.object-flip-*` / `.object-face-*` dual-face overlay on object tabs with a flat scrollable `.object-surface`, in-place Markdown body click-to-edit (preserving wikilinks, ref-pills, embeds, text drag-selection, `Ctrl+S` save, `Escape`/`Cancel` exit, and `Alt+E` toggle), and an explicit slide-over **Edit Properties** sheet with `Save` primary / `Cancel` ghost semantics, split dirty tracking, and automatic Lint jump-to-field opening. | `agent/shacl-forms-w8` (`objects.py`, `object_tab.html`, `object_read.html`, `object_form.html`, `workspace.js`, `editor.js`, `workspace.css`, `forms.css`, `test_click_to_edit.py`, `click-to-edit.spec.ts`) |
| GH #106 | ✅ Fixed | views | 4 | Timeline per-panel listener isolation & legacy pytest drift (`GH #106`): replaced module-global `_commandHandler` / `_scopeHandler` singletons in `timeline.js` with a per-container registry, shared `MutationObserver`, and detached-node cleanup guards so side-by-side Timeline dockview panels refresh independently; aligned `test_basic_pkm_v2.py`, `test_basic_pkm_event.py`, and `test_model_refresh.py` with current seed data, `TitlelessObjectValidationShape`, v2.2.0 manifest, and `resolve_model_dir` contracts. | `agent/views-graph-w9` (`timeline.js`, `test_timeline_multi_panel.py`, `test_basic_pkm_v2.py`, `test_basic_pkm_event.py`, `test_model_refresh.py`) |
| GH #107 | ✅ Fixed | workspace | 3 / 4 | Explorer selector E2E migration (`GH #107`): migrated `e2e/tests/20-vfs-explorer/vfs-explorer.spec.ts` and `e2e/tests/24-tag-hierarchy/tag-hierarchy.spec.ts` off removed `#explorer-mode-select` (`SEL.explorer.modeSelect`) to the VFS Browser dockview panel (`?tab=special:vfs`), `#explorer-config-btn`, and `#section-objects .explorer-config-dropdown` UI, verified against live stack. | `agent/views-graph-w9` (`vfs-explorer.spec.ts`, `tag-hierarchy.spec.ts`) |
| GH #112 | ✅ Fixed | events | 19 | Monotonic `sempkm:sequence` & rebuildable SQLite event outbox (`GH #112`): hydrated process-local `asyncio.Lock`-guarded counter from `MAX(sempkm:sequence)` on startup, persisted `sempkm:sequence` (`xsd:integer`) in every `EventStore.commit()`/`commit_bulk()` graph, fixed `EventQueryService.list_events()` timestamp-tie pagination via `(sequence DESC, timestamp DESC, event_iri DESC)` + `(sequence, event_iri)` cursor support, added Alembic `027_event_outbox.py` (`event_subscriptions`, `event_deliveries`), `OutboxService`, and `/api/events/outbox/*` endpoints proving lossless drop-and-rebuild from RDF4J. | `agent/agents-ai-w10` (`events/{models,store,query,outbox,outbox_router}.py`, `027_event_outbox.py`, `main.py`, `test_event_sequence_and_outbox.py`, `sequence-outbox-and-idempotency.spec.ts`) |
| GH #113 | ✅ Fixed | api | 18 | Command `idempotency_key` deduplication (`GH #113`): added optional per-principal `Idempotency-Key` header / `idempotency_key` JSON field on `POST /api/commands` (and `CommandClient.execute(..., idempotency_key=...)`) persisted via `sempkm:idempotencyKey` + `sempkm:payloadHash` + `sempkm:idempotencyPrincipal` in event graphs with per-key `asyncio.Lock`, bounded cache, and cross-restart RDF4J fallback (`200` `idempotent_replay: true` on matching payload, `409 Conflict` on mismatch). | `agent/agents-ai-w10` (`commands/{schemas,router}.py`, `events/{models,store}.py`, `sdk/sempkm_app_sdk/clients/commands.py`, `test_command_idempotency.py`, `sequence-outbox-and-idempotency.spec.ts`) |
| GH #118 | ✅ Fixed | vfs-sync | 10 | One-click VFS Markdown vault ZIP export (`GH #118`): added `GET /api/vfs/export` (selectable strategy `by-type`/`by-model`/`flat`/`by-date`/`by-tag`/`by-property`/`template` + optional `include_attachments`) and `GET /api/vfs/mounts/{mount_id}/export` (supports saved custom, chained, `template`, and `model:<id>` mounts) with session/Bearer `sparql:read` auth, zip-slip sanitization, deterministic `--{hash}` deduplication, and CSP-safe Settings + VFS Browser UI controls. | `agent/vfs-sync-w10` (`backend/app/vfs/export.py`, `router.py`, `mount_router.py`, `_vfs_settings.html`, `vfs-mounts.js`, `vfs-mounts.css`, `vfs-browser.js`, `test_vfs_zip_export.py`, `vfs-zip-export.spec.ts`, `25-vfs.md`, `CODEBASE.md`, `TOUR.md`) |
| GH #119 | ✅ Fixed | research-pkm | 3 | Markdown editor image drag-and-drop & paste upload (`GH #119`): added `POST /browser/attachments/upload` (`owner`/`member`) and `GET /browser/attachments/{id}/{filename}` (authenticated read) in `backend/app/browser/attachments.py` (mounted before `objects_router`) with PNG/JPEG/GIF/WebP magic-byte validation blocking SVG/HTML vectors, 10 MB cap + matching `/browser/attachments/` `client_max_body_size` in `frontend/nginx.conf`, sanitized filenames, atomic `data/attachments/` storage, `X-Content-Type-Options: nosniff` + `Cache-Control`, and CM6 `EditorView.domEventHandlers({ drop, paste })` in `frontend/static/js/editor.js` inserting `![Uploading ...]()` placeholders and replacing them in place. | `agent/research-pkm-w10` (`attachments.py`, `browser/router.py`, `nginx.conf`, `editor.js`, `test_editor_attachments.py`, `editor-image-drop.spec.ts`) |
| GH #121 | ✅ Fixed | research-pkm | 1 / 2 / 22 | Hypothes.is Web & PDF Annotation Integration (`res-hyp`, `GH #121`): added `backend/app/hypothesis/` (async `httpx` client with incremental pagination + SSRF-validated base URL, encrypted per-user token/username/group config, offline fixture import, idempotent W3C `oa:Annotation` + `oa:TextQuoteSelector` + `oa:TextPositionSelector` + `bpkm:tags` RDF sync via `object.upsert` and `sempkm:hypothesisId`, auto-linking to `res:Paper`/`zk:Source`/`schema:Article` by URL/DOI/arXiv, and one-click Promote to Claim/Evidence), Settings → Hypothes.is UI, and Paper Reader Annotations sidebar tab under strict CSP. | `agent/research-pkm-w11` (`backend/app/hypothesis/*`, `main.py`, `browser/{research,settings}.py`, `settings_page.html`, `partials/{hypothesis_*.html,research_paper_reader.html}`, `research-workflow.{js,css}`, `models/research/*`, `docs/guide/{model-research,31-rss-reader}.md`, `test_hypothesis_integration.py`, `hypothesis-sync.spec.ts`) |
| GH #64 | ✅ Fixed | research-pkm | 4 | Zettel Tree Viewer Phase 1 (`GH #64`): Folgezettel branching tree renderer (`tree`), chain highlighting, right-hand Chain/See/Linked-from detail pane, Train focus mode (`T`), and WAI-ARIA keyboard nav over `zettelkasten` `zk:PermanentNote`. | `agent/research-pkm-w8` (`25f2b03b`: `views/folgezettel.py`, `tree_view.html`, `tree-view.{js,css}`) |
| GH #108 | ✅ Fixed | research-pkm | 4 | Zettel Tree Viewer Phase 2 (`GH #108`): drag-to-reparent cards with atomic subtree `zk:sequenceId` renumbering & Undo, `+ child` / `+ sibling` pre-filled PermanentNote quick-create, and SHACL-AF `followsFrom` disagreement lint rule. | `agent/research-pkm-w9` (`ff2c2284`: `tree-view.js`, `models/zettelkasten/rules/*`) |
| GH #109 | ✅ Fixed | research-pkm | 2 | PKM Outline & Word Count (`GH #109`): interactive heading Table of Contents (`h1–h4`) above read view and live `words · chars` counter in CodeMirror 6 editor toolbar. | `agent/research-pkm-w9` (`ff2c2284`: `object_read.html`, `editor.js`) |
| GH #110 | ✅ Fixed | agents-ai | 23 | SemPKM MCP Server (`GH #110`): JSON-RPC 2.0 Model Context Protocol (`stdio` + `/api/mcp` HTTP & SSE) exposing 12 typed tools & 4 `sempkm://` resources with scope enforcement and read-only SPARQL guard. | `agent/agents-ai-w9` (`c1f1a317`: `backend/app/mcp/*`, `51-mcp-server.md`) |
| GH #111 | ✅ Fixed | docs | 20 | Website & User Guide GUI Screenshots Refresh (`GH #111`): replaced stale PNGs with fresh Waves 3–9 light/dark captures across `docs/index.html` & User Guide. | `agent/docs-hygiene-w9` (`daccf1c7`: `docs/index.html`, `docs/guide/*`) |
| GH #117, GH #120 | ✅ Fixed | shacl-forms | 2 | Per-Object History & Shape Templates (`GH #117`, `GH #120`): per-object `History` slide-over diffs & one-click Restore plus per-shape/per-type starter Markdown body templates (`{{date}}`, `{{datetime}}`, `{{title}}`). | `agent/shacl-forms-w10` (`bd18e886`: `objects.py`, `object_tab.html`, `partials/object_history.html`, `object_form.html`) |
| GH #114, GH #115 | ✅ Fixed | agents-ai | 19 / 23 | Agent Constrained Grants & PROV-O Delegation (`GH #114`, `GH #115`): Alembic `028`, `AgentPrincipal` & `CommandGrant` enforcement with atomic budgets & service rate-limit tier plus `prov:actedOnBehalfOf` / `prov:hadPlan` provenance in EventStore & ops-log. | `agent/agents-ai-w11` (`acff75e3`: `commands/grants.py`, `events/*`, `028_agent_grants_and_budgets.py`) |
| GH #38 | ✅ Fixed | backend-rdf | 18 | Experimental SPARQL-RL Inference (`GH #38`): iterative fixpoint SPARQL 1.1 OWL 2 RL rule compiler, opt-in `engine="owlrl" \| "sparql-rl"` selector, and `POST /api/inference/benchmark`. | `agent/backend-rdf-w11` (`b40b8932`: `inference/sparql_rl.py`, `inference/{service,router}.py`, `inference_panel.html`) |
| GH #122 | ✅ Fixed | views-graph | 17 | Block-Based Custom Multi-Object SHACL Forms & Widget Library (`block-forms`, `GH #122`): 12 typed SHACL widgets, repeatable `@slot:` child slots in `form-group`, `kpi-progress`/`action-bar` blocks, and lossless JSON-LD/Turtle RDF codec. | `agent/views-graph-w11` (`4f0a797e`: `dashboard/{widgets,rdf_codec,registry,router}.py`, `partials/block_widget_*.html`) |

### Backend Model-Layer Audit (LinkML Assessment, renumbered & verified 2026-11-29 via #52)

> Originally logged as `#66–#69` on `claude/linkml-integration-assessment-b7vlrq` (2026-08-20) and renumbered to `#75–#78` on merge to avoid colliding with Round 2/3 `#66–#74`. All four verified **still confirmed open** against `develop` (`90e971c5`).

| # | Severity | Category | Section | Description | Repro Steps |
|---|----------|----------|---------|-------------|-------------|
| 75 | ✅ Fixed | model-mgmt | 1 | **Fixed (`agent/backend-rdf`, GH #87):** Archive validator's view→class reference-integrity check now uses `SEMPKM_VOCAB.targetClass` (`urn:sempkm:vocab:targetClass`, shared via `backend/app/rdf/namespaces.py`) matching all 8 shipped views files and runtime (`views/service.py`). Verified across all 8 bundled models plus negative tests in `test_model_validator.py`. | Install a model with a views file targeting a bogus class → `ref-integrity-view-class` error |
| 76 | ✅ Fixed | object-crud | 2 | **Fixed (`agent/backend-rdf-w6`, GH #93 & `agent/workspace-shell-w7`, GH #99):** Write path now consults SHACL `PropertyShape` (`sh:datatype` / `sh:class` / `sh:nodeKind`) via `_to_rdf_value()`, `ShapesService`, `commands/dispatcher.py`, and HTML form callers in `browser/objects.py` (`create_object`, `save_object`), preserving sniffing fallback for untyped properties. | Create object with a `sh:datatype xsd:boolean` field → typed literal emitted accurately |
| 77 | ✅ Fixed | inference | 18 | **Fixed (`agent/backend-rdf`, GH #88):** `ManifestSchema` (`backend/app/models/manifest.py`) now declares `entailment_defaults: dict[str, bool] = Field(default_factory=dict)` (warning on unknown keys), and both `InferenceService.get_entailment_config()` and `admin/router.py` `_load_entailment_defaults()` now consolidate on `parse_manifest(resolve_model_dir(model_id))`. Verified in `test_entailment_defaults.py` and `test_ppv_ontology.py`. | Add a non-bool `entailment_defaults` value → Pydantic `ValidationError` |
| 78 | ✅ Fixed | validation | 9 | **Fixed (`agent/backend-rdf`, GH #89):** `ValidationService.validate()` (`backend/app/services/validation.py`) now CONSTRUCTs from both `CURRENT_GRAPH` (`urn:sempkm:current`) and `INFERRED_GRAPH` (`urn:sempkm:inferred`) and passes a TTL-cached merged ontology graph (`model_ontology_loader`: `gist` + installed model ontologies + `user-types`) as `ont_graph=` without `inference=` (Option A) so `sh:class` superclass constraints and inferred triples validate accurately. Cache invalidated on model install/remove/upgrade/refresh. | Reference a subclass-typed object from a property whose `sh:class` names the parent class → conforms |

**Severity:** 🔴 Broken (feature doesn't work) · 🟡 Bug (works but wrong) · 🟢 Polish (cosmetic/UX)

**Category:** `model-mgmt` · `object-crud` · `workspace` · `views` · `canvas` · `sparql` · `search` · `validation` · `vfs` · `import` · `apps` · `sync` · `copilot` · `auth` · `identity` · `dashboard` · `workflow` · `inference` · `events` · `docs` · `ui-quality`

---

## Unmerged Branches (all 17 resolved on 2026-11-29 via #73, #74, #61, #52)

> **Wave 1 (`#73`, `9ccc0138`):** Merged all 7 clean docs/research branches, safely copied `docs/research/pkm-community-gap-analysis-2026.md` from pre-scrub `claude/research-pkm-community-s0ziC` (without merging its history), merged `readme-updates-screenshots-nxwphu` & `sempkm-onboarding-personas-p93rx4`, and pruned 13 remote branches on `origin`.
>
> **Wave 2 (parallel lanes, 2026-11-29):** Dropped `claude/tweet-photo-retrieval-d28uqw` (RepoLens), and merged all 3 remaining branches into `develop` via isolated parallel worktrees:
> - `claude/plan-3d-rdf-rendering-DHD6p` → modernized (vendored lazy `vendor-graph-3d`, strict CSP, M050 toolbar + E2E) via `agent/modernize-3d-graph` (**GH #74**, `2de194f8`).
> - `claude/busy-wright-i7dsxj` → verified/CSP-hardened Versioned Mental Model Migrations (67 unit + 9 E2E tests) via `agent/model-migrations-61` (**GH #61**, `f6986bff`).
> - `claude/linkml-integration-assessment-b7vlrq` → merged LinkML assessment + renumbered & verified bugs `#75–#78` via `agent/linkml-assessment-52` (**GH #52**, `c20ac778`).
>
> **0 unmerged remote branches remain on `origin`.** Local branches remain preserved per policy.

---

## Fix Notes: #75–#78 (backend model layer)

> Found during the 2026-08-20 LinkML integration assessment (`docs/research/linkml-integration-assessment.md`; originally drafted as `#66–#69`, renumbered to `#75–#78` in GH #52). All four re-verified **still confirmed open** against current `develop` (`90e971c5`, 2026-11-29). File:line references below are exact as of `develop` `90e971c5`.

### #75 — Dead view reference-integrity check (wrong predicate IRI)

**Status:** **Fixed (`agent/backend-rdf`, GH #87)** (`backend/app/rdf/namespaces.py`, `backend/app/models/validator.py`, `backend/tests/test_model_validator.py`). `SEMPKM_VOCAB = Namespace("urn:sempkm:vocab:")` is exported from `backend/app/rdf/namespaces.py` and `SEMPKM_TARGET_CLASS = SEMPKM_VOCAB.targetClass` in `validator.py`. All 8 bundled models pass `validate_archive()`, and `test_invalid_view_target_class_is_caught` confirms invalid `sempkm:targetClass` targets fail with `ref-integrity-view-class`.

**Root cause:** `backend/app/models/validator.py:20` defines

```python
SEMPKM_TARGET_CLASS = URIRef("urn:sempkm:targetClass")
```

but every shipped views file binds `"sempkm": "urn:sempkm:vocab:"` (verified across all 8 `models/*/views/*.jsonld`), and the runtime reads views with `urn:sempkm:vocab:targetClass` (`backend/app/views/service.py:38` defines `SEMPKM_VOCAB = "urn:sempkm:vocab:"`, used at line 167). Check #4 in `validate_reference_integrity()` (the loop over `views.triples((None, SEMPKM_TARGET_CLASS, None))`, line 168) therefore iterates zero triples and can never report an issue.

**Fix:**
1. Change the constant to `URIRef("urn:sempkm:vocab:targetClass")`.
2. Better: define the vocab namespace once (e.g. `SEMPKM_VOCAB = "urn:sempkm:vocab:"` in `backend/app/rdf/namespaces.py`) and derive both the validator constant and `views/service.py:38` from it, so they can't drift again.

**Verify:** unit test in `backend/tests/` — build a `ModelArchive` whose views graph contains a `sempkm:ViewSpec` with `urn:sempkm:vocab:targetClass` pointing at a class **not** in the ontology graph, call `validate_archive`, assert one error with rule `ref-integrity-view-class`. This test fails before the fix (no error reported) and passes after. Also re-run `pytest backend/tests -k validator` and confirm the 8 bundled models still validate cleanly (`test_model_audit.py` covers install).

**Gotcha:** after the fix, any *existing* model archive with a broken view target will start failing installation — check all 8 bundled models' views files reference real ontology classes before merging (the check only applies to targets inside the model's own namespace, so gist/external targets are unaffected).

### #76 — Write path ignores declared `sh:datatype` (string-sniffing coercion)

**Status:** **Fixed (`agent/backend-rdf-w6`, GH #93)** (`backend/app/services/shapes.py`, `backend/app/commands/handlers/object_create.py`, `object_upsert.py`, `object_patch.py`, `edge_create.py`, `edge_patch.py`, `backend/app/commands/dispatcher.py`, `backend/app/commands/router.py`, `backend/tests/test_shacl_command_typing.py`, `e2e/tests/01-objects/shacl-typed-commands.spec.ts`). `PropertyShape` now extracts `sh:nodeKind`, `ShapesService.get_property_shapes_for_type()` / `get_property_shapes_for_types()` merge shapes across NodeShapes/types, `_to_rdf_value()` coerces values per SHACL `sh:datatype` (`xsd:boolean`, `xsd:integer` + subtypes, `xsd:decimal`, `xsd:double`/`xsd:float`, `xsd:dateTime` including 16-char `datetime-local`, `xsd:date`, `xsd:anyURI` as typed literal, `xsd:string`/string subtypes keeping URL text as literals) and `sh:class` / `sh:nodeKind sh:IRI` (as `URIRef`) with untyped fallback sniffing preserved, and `commands/router.py` + `dispatcher.py` thread optional `ShapesService` and `batch_types` (including `@slot:` batches and triplestore `rdf:type` lookup for `object.patch`). Direct HTML form callers in `backend/app/browser/objects.py` (`create_object` / `save_object`) are noted for post-merge wiring since they lie outside the `backend-rdf` lane boundary.

**Root cause:** `_to_rdf_value()` at `backend/app/commands/handlers/object_create.py:49-76` converts form values to RDF terms purely by inspecting the Python value: strings starting with `http(s)://`/`urn:` become IRIs, ISO-8601-looking strings become `xsd:dateTime`/`xsd:date`, everything else becomes an untyped string literal. The SHACL `sh:datatype` declared on the property shape is never consulted. The helper is shared — imported and called from:
- `backend/app/commands/handlers/object_create.py:116,119`
- `backend/app/commands/handlers/object_patch.py:84`
- `backend/app/commands/handlers/edge_create.py:56`
- `backend/app/commands/handlers/edge_patch.py:38`

**Symptoms:** booleans arrive from forms as `"true"`/`"false"` and are stored as plain string literals (the `isinstance(value, bool)` branch never fires for form input); integers/decimals stored as strings; a free-text field whose value happens to start with `urn:` becomes a URIRef; all of which produce SHACL datatype-mismatch lint results and break typed sorting/filtering in table views.

**Fix (shape-driven coercion with sniffing as fallback):**
1. Extend the helper signature: `_to_rdf_value(value, *, expected_datatype: str | None = None, is_object_ref: bool = False)`.
   - `expected_datatype` (an XSD IRI string) → emit `Literal(value, datatype=URIRef(expected_datatype))`, converting `"true"/"false"` → boolean, numeric strings → int/decimal first so rdflib serializes canonically.
   - `is_object_ref` (property has `sh:class` or `sh:nodeKind sh:IRI`) → emit `URIRef(value)`, error if not IRI-shaped.
   - Neither → current sniffing behavior (back-compat for untyped/unknown properties, e.g. RDF import and user-created types with no shape).
2. Thread the shape info in at the dispatch layer, not inside the pure handlers: in `backend/app/commands/dispatcher.py`, before invoking the handler, resolve the object's type → `ShapesService.get_form_for_type()` (`backend/app/services/shapes.py:381-416`, already TTL-cached) → build `{predicate_iri: PropertyShape}` and pass it through to the handlers (`PropertyShape` already carries `datatype` and `target_class` fields, `backend/app/services/shapes.py:30-45`). For edge handlers, the predicate's shape comes from the source object's type.
3. Update all 4 handlers to pass the per-predicate shape into `_to_rdf_value`.

**Verify:** unit tests on `_to_rdf_value` per datatype (`xsd:boolean`, `xsd:integer`, `xsd:decimal`, `xsd:date`, `xsd:dateTime`, `xsd:anyURI`, `sh:class` ref, no-shape fallback). Integration: create a Task with a boolean/int field via `POST /api/commands`, SPARQL the stored literal's datatype, assert typed. E2E: `e2e/tests/04-validation/` — a freshly created valid object should produce zero datatype lint results.

**Gotcha:** existing stored data keeps its old (untyped) literals — this fix is forward-only. Don't attempt migration here; note it as a follow-up (relates to the "Mental Model Schema Migrations" idea in `.gsd/QUEUE.md`). Watch `sh:in` dropdowns: their values are plain strings by design; only coerce when `sh:datatype` says so.

### #77 — `entailment_defaults` silently dropped by `ManifestSchema`

**Status:** **Fixed (`agent/backend-rdf`, GH #88)** (`backend/app/models/manifest.py`, `backend/app/inference/service.py`, `backend/app/admin/router.py`, `backend/tests/test_entailment_defaults.py`). `ManifestSchema.entailment_defaults: dict[str, bool] = Field(default_factory=dict)` parses and type-checks defaults (logging a warning on unrecognized keys), and both `InferenceService.get_entailment_config()` and `admin/router.py` `_load_entailment_defaults()` now use `parse_manifest(resolve_model_dir(model_id))`.

**Root cause:** `ManifestSchema` (`backend/app/models/manifest.py:61-145`) declares `settings` (line 95) and `icons` (line 96) but **not** `entailment_defaults`. Pydantic's default `extra="ignore"` silently discards the key during `parse_manifest()`. Two places work around this by re-reading the raw YAML with their own parsing loops:
- `backend/app/inference/service.py:658-669` (`yaml.safe_load` at line 663, `raw["entailment_defaults"]` at lines 664-667)
- `backend/app/admin/router.py:1951-1976` (`_load_entailment_defaults`, `yaml.safe_load` at line 1968, `raw["entailment_defaults"]` at lines 1969-1972)

Consequences: the key gets zero schema validation (a typo'd entailment name or non-bool value is silently accepted/ignored), and the two ad-hoc readers can drift from each other and from the manifest spec.

**Fix:**
1. Add to `ManifestSchema` (next to `settings`/`icons`):
   ```python
   entailment_defaults: dict[str, bool] = Field(default_factory=dict)
   ```
   Optionally validate keys against the known entailment types in `backend/app/inference/entailments.py` — warn (don't fail install) on unknown keys, since older/newer models may name entailments this version doesn't know.
2. Replace both raw-YAML readers with the parsed manifest: `_load_entailment_defaults` in `backend/app/admin/router.py:1951-1976` and the block in `backend/app/inference/service.py:657-670` should call `parse_manifest(model_dir)` (or better, read from the model registry if the parsed manifest is stored there at install time) and return `manifest.entailment_defaults`.
3. Grep for any other raw-YAML manifest reads while in there (`rg "yaml.safe_load" backend/app`) and consolidate on `parse_manifest`.

**Verify:** unit test — manifest YAML with `entailment_defaults: {inverse_properties: true, subclass_transitivity: false}` parses into the field; manifest with a bogus value type (`entailment_defaults: {x: "yes"}`) raises a Pydantic error. Regression: `pytest backend/tests -k "manifest or inference"`; the admin model-detail Inference section (bug #8's screen) still shows correct per-model defaults.

**Gotcha:** `ppv` is the model that ships manifest extras — confirm its manifest still parses and its inference defaults still apply after the change (`test_ppv_ontology.py`).

### #78 — pyshacl validates without ontology axioms (`ont_graph` absent)

**Status:** **Fixed (`agent/backend-rdf`, GH #89)** using **Option A** (`backend/app/services/validation.py`, `backend/app/services/models.py`, `backend/app/main.py`, `backend/app/admin/router.py`, `backend/app/models/router.py`, `backend/tests/test_validation_pipeline.py`). `ValidationService.validate()` CONSTRUCTs `FROM <urn:sempkm:current> FROM <urn:sempkm:inferred>` and passes a TTL-cached `ont_graph` from `model_ontology_loader` (`gist` + installed model ontologies + `user-types`) without `inference=`, invalidating the cache on model install/remove/upgrade/refresh.

**Root cause:** `ValidationService.validate()` at `backend/app/services/validation.py:52-119` CONSTRUCTs **only** `urn:sempkm:current` as the data graph (lines 72-74) and calls `pyshacl.validate(data_graph, shacl_graph=..., advanced=True)` with no `ont_graph` and no inference (lines 99-106). The shapes loader (`model_shapes_loader`, `backend/app/services/models.py:1399-1468`) merges shapes + rules graphs but no ontologies. So SHACL validation has no knowledge of `rdfs:subClassOf`, `owl:inverseOf`, etc.

**Concrete failure:** models subclass gist (`bpkm:Note rdfs:subClassOf gist:FormattedContent`). A property shape with `sh:class gist:FormattedContent` (or `sh:class` naming any superclass) flags every reference to a subclass-typed object as a violation, because the data graph contains only `?x a bpkm:Note` and pyshacl can't derive the supertype. Separately, triples materialized by the inference engine into `urn:sempkm:inferred` (inverse edges etc.) are invisible to validation.

**Fix — two options; pick one and record it in `.gsd/DECISIONS.md`:**
- **Option A (recommended): include the inferred graph in the data.** Change the CONSTRUCT to `FROM <urn:sempkm:current> FROM <urn:sempkm:inferred>` (named-graph IRIs are in `backend/app/rdf/namespaces.py:79-91`). The inference engine (`backend/app/inference/service.py`, owlrl OWL 2 RL) already materializes subclass/inverse entailments there, so validation sees exactly what the user sees, at zero extra per-run cost. Note the interaction: only *enabled* entailment types are materialized, and user-dismissed inferred triples are excluded — that's arguably correct ("validate what's visible") but is a semantic choice worth writing down. Also add the *type hierarchy itself* (model ontology graphs + `urn:sempkm:ontology:gist`) via `ont_graph=` **without** an `inference=` argument, so pyshacl's own `sh:class` evaluation can walk `rdfs:subClassOf` — pyshacl handles subclass traversal for `sh:class` natively when the hierarchy is present.
- **Option B: full pyshacl-side inference.** Pass `ont_graph=` (merged model ontologies + gist) plus `inference="rdfs"`. Self-contained, but re-computes the closure over the whole current graph on **every** validation run (it already CONSTRUCTs the full graph each time — see bug #32's performance findings) and duplicates work the inference engine does. Avoid unless Option A proves insufficient.

**Verify:** integration test — install basic-pkm, create a shape constraint `sh:class gist:FormattedContent` on a test property, link a `bpkm:Note`, run validation, assert conforms. Before the fix this reports a violation; after, it passes. Then run the full validation-pipeline suite (`test_validation_pipeline.py`, `test_cross_model_validation.py`) and `e2e/tests/04-validation/` — expect some previously-reported violations to legitimately disappear; eyeball the diff to confirm none of the *intended* violations (required-field, datatype, `sh:in`) got swallowed.

**Gotcha:** watch validation latency after adding graphs (gist is ~138 KB Turtle, parsed per run unless cached) — cache the parsed ontology graph in the service alongside the existing shapes cache pattern (`test_shapes_cache.py` shows the convention).

---

## Milestone Candidates (Completed)

> All nine Round 1 milestone candidates distilled from this tour shipped as OpenGSD milestones `M048–M056`:
>
> - **Candidate F — Critical Bug Fixes** → `M048`
> - **Candidate E — Backend Performance & Observability** → `M049`
> - **Candidate H — View System Rework** → `M050`
> - **Candidate I — Workspace UX Improvements** → `M051`
> - **Candidate G — UI Design System & Polish Pass** → `M052`
> - **Candidate A — Model Marketplace** → `M053`
> - **Candidate C — Explorer Composable Filter/Group/Sort** → `M054`
> - **Candidate D — Browser History & Tab Recovery** → `M055`
> - **Candidate B — Ontology Visualization Overhaul** → `M056`
>
> Active post-OpenGSD backlog and issue planning now live in [`.meta/MANAGER.md`](.meta/MANAGER.md) and [`.meta/dashboard.html`](.meta/dashboard.html) (generated from [`.meta/backlog.json`](.meta/backlog.json)).
