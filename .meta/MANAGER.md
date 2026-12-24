# SemPKM — AI Project Manager & Unified Backlog

> **Generated file — do not hand-edit.** Source of truth: [`.meta/backlog.json`](backlog.json) + live [`TOUR.md`](../TOUR.md) checkboxes.  
> Regenerate with `python3 scripts/render_backlog.py` (or `--sync-gh` to sync GitHub Issues).  
> Interactive HTML view: [`.meta/dashboard.html`](dashboard.html)

## Status Snapshot

| Metric | Value | Notes |
|---|---|---|
| **OpenGSD Milestones** | **56 / 56** (100%) | M001–M056 + Stages 0–5 complete |
| **Platform Version & Releases** | **v2.10.5** (last tag: `v2.9.4`, GH Releases: `7`, next PR: `bump=patch`) | Next develop -> main PR follows .meta/release.json (patch by default; run prepare_release.py --set-version 3.0.0 when ready to cut SemPKM v3.0.0) |
| **Active Backlog Items** | **17** open · **5** in progress · **107** done | P0: 0, P1: 3, P2: 5, P3: 9 |
| **Tracked Open GitHub Issues** | **0** | Just-in-time issues opened when dispatching unfiled items |
| **TOUR.md Walkthrough** | **60 / 204** (29%) | 144 unchecked across remaining sections |
| **Unmerged Remote Branches** | **0 groups** | Incl. GH #61 migrations PR & 1 pre-scrub secret hazard |
| **Last Synced** | `2026-12-15` | Integration: `develop` · Prod: `main` |

## Parallel Execution Lanes

Dispatch at most **one active agent worktree per lane** to avoid merge conflicts. Workers never edit `.meta/backlog.json`, `MANAGER.md`, or `dashboard.html` on feature branches — only the manager/merge step updates them on `develop`.

| Lane | State | File Ownership | Active Queue | Top Next Candidates |
|---|---|---|---|---|
| `setup-infra` | 🟢 Free | Setup wizard, startup seed hooks, docker-compose, auth bootstrap | 3 | `P3` backend/alembic.ini · backend/migrations/env.py: Info messages from the app stop appearing in the logs once; `P3` backend/app/admin/router.py · backend/app/auth/audit.py: Model upgrades leave no entry in the security audit log |
| `app-sdk` | 🟢 Free | backend/sdk/, backend/app/commands/, backend/app/apps/, apps/rss-reader/ | 0 | — |
| `backend-rdf` | 🟡 Busy (models/ppv/ · backend/app/dashboard/, models/*/ontology · backend/app/browser/search.py · backend/app/dashboard/object_pages.py, backend/app/inference/service.py, backend/app/inference/service.py · backend/app/rdf_import/executor.py) | backend/app/services/validation.py, backend/app/models/, models/, importers | 5 | `P3` backend/app/events/stream.py: Log fills with "Task was destroyed but it is pending" whil |
| `shacl-forms` | 🟢 Free | backend/app/templates/forms/, frontend/static/css/forms.css, object read/edit | 0 | — |
| `workspace-shell` | 🟢 Free | _sidebar.html, workspace.html/css/js, lint_panel.html, theme.css | 1 | `P3` frontend/static/js/event-bus.js · backend/app/templates/browser/inference_panel.html: Open pages do not show new derived values until they are r |
| `views-graph` | 🟡 Busy (backend/app/rdf/worker.py · backend/app/rdf/sparql_cache.py) | backend/app/views/, graph.js, cards/timeline/map/business-planning renderers | 4 | `P2` backend/app/browser/_bp_inline.py · GH #95: Move Business Planning object renderers out of core and in; `P3` backend/app/views/router.py · backend/app/views/service.py: Let models declare which dates calendar and timeline views |
| `research-pkm` | 🟢 Free | models/research/, DOI/PDF import, Daily Notes, transclusion, Zettel Tree | 0 | — |
| `vfs-sync` | 🟢 Free | backend/app/vfs/ | 0 | — |
| `agents-ai` | 🟢 Free | MCP server, PROV-O alignment, agent runtime, AI Copilot | 0 | — |
| `docs-hygiene` | 🟢 Free | docs/guide/, TOUR.md, .gsd/QUEUE.md, unmerged branch triage | 2 | `P1` TOUR Pre-flight, Sec 1–33: Complete interactive walkthrough checks across TOUR.md (in; `P3` backend/tests: About 60 backend tests fail on a local run, unrelated to P |
| `beta-community` | 🟢 Free | Beta doc annotations feedback loop, user onboarding/research, .marketing/ discovery & community | 0 | — |
| `cloud-readiness` | 🟢 Free | Dockerfile.cloud / packaging, GHCR image publishing, AppManager path sandbox & venv dedup, Cloud SSO & idle SSE hooks | 2 | `P2` docs/research/webassembly-opportunities.md: Review WebAssembly opportunities memo (Oxigraph-Wasm playg |

## Prioritized Backlog

### P0 — Fix Now (First-Run, App SDK & Validation Trust) (0)

_No active items._

### P1 — High-ROI UX, Research Workflow & QA Pass (3)

| Status | Ref | Lane | Item | Next Action |
|---|---|---|---|---|
| 🟡 In Progress | `models/ppv/ · backend/app/dashboard/` | `backend-rdf` | **Rework PPV dashboards until SemPKM can replace the August Bradley Notion workspace** | Merge agent/ppv-daily into develop once approved. Before upgrading another copy, check its PPV due dates: the migration keeps them as due dates except for the four sample projects confirmed as planned ends |
| 🟡 In Progress | `backend/app/rdf/worker.py · backend/app/rdf/sparql_cache.py` | `views-graph` | **Server stalls for 2-8 seconds after writes, so object pages stay on Loading** | Merge agent/ppv-validation after agent/ppv-daily. Validation still checks everything (about 2 s in its own process), so lint results lag a save by a few seconds; checking only affected objects is possible if that bothers anyone |
| ⚪ Open | `TOUR Pre-flight, Sec 1–33` | `docs-hygiene` | **Complete interactive walkthrough checks across TOUR.md (including Waves 3–18 features)** | Active next step: run interactive QA walkthrough in dedicated TOUR session & commit findings |

### P2 — Ready Branch Merges, Docs Drift & Repo Hygiene (5)

| Status | Ref | Lane | Item | Next Action |
|---|---|---|---|---|
| 🟡 In Progress | `backend/app/inference/service.py` | `backend-rdf` | **Model rules that produce text or dates never store a result, and inference only runs by hand** | Merge agent/ppv-validation after agent/ppv-daily |
| 🟡 In Progress | `models/*/ontology · backend/app/browser/search.py · backend/app/dashboard/object_pages.py` | `backend-rdf` | **Review how Mental Models inherit from and connect to each other** | Decide whether Zettelkasten notes become a kind of bpkm:Note. That gives them To Review and lists them with other notes, but their text is in zk:body, so it would have to move to bpkm:body (with a migration) or Basic PKM reports every one as empty. Also open: research:Author as a kind of bpkm:Person |
| 🟡 In Progress | `backend/app/inference/service.py · backend/app/rdf_import/executor.py` | `backend-rdf` | **Running inference and previewing an RDF import still slow the whole app** | Merge agent/ppv-validation |
| ⚪ Open | `docs/research/webassembly-opportunities.md` | `cloud-readiness` | **Review WebAssembly opportunities memo (Oxigraph-Wasm playground/Zero-Peek, Wasmtime app sandbox, Canvas/Import workers)** | Owner review of docs/research/webassembly-opportunities.md to decide which Phase 1-3 tracks to promote into implementation issues |
| ⚪ Open | `backend/app/browser/_bp_inline.py · GH #95` | `views-graph` | **Move Business Planning object renderers out of core and into the business-planning model** | Unblocked once agent/ppv-daily merges: backend/app/dashboard/object_pages.py lets a model declare its object pages (object_dashboards manifest entrypoint). It supports task-list and sections blocks only, so the Business Planning grids also need a way for a model to supply its own template or web component. Then move the specs, queries and templates into models/business-planning/, delete the bp_inline special cases from core, and add a guard test |

### P3 — Next Scheduled Milestones & Strategic Bets (9)

| Status | Ref | Lane | Item | Next Action |
|---|---|---|---|---|
| ⚪ Open | `backend/app/events/stream.py` | `backend-rdf` | **Log fills with "Task was destroyed but it is pending" while pages open and close** | Find which stream leaves its Queue.get() task behind when a page closes, and cancel it |
| ⚪ Open | `backend/tests` | `docs-hygiene` | **About 60 backend tests fail on a local run, unrelated to PPV** | Run the suite on Python 3.12, then give each app sync_engine test its own module name and fix the tests that need model_service |
| ⚪ Open | `backend/alembic.ini · backend/migrations/env.py` | `setup-infra` | **Info messages from the app stop appearing in the logs once startup migrations have run** | Do not let migrations change the log level when the app runs them, and check that the validation lines appear |
| ⚪ Open | `backend/app/admin/router.py · backend/app/auth/audit.py` | `setup-infra` | **Model upgrades leave no entry in the security audit log** | Commit the upgrade before writing the audit entry, and test that the entry exists |
| ⚪ Open | `e2e/tests/97-ppv-dashboards-workflows/ppv-dashboards-workflows.spec.ts` | `setup-infra` | **Workflow runner browser spec sometimes finds no dashboard in step 1** | Capture a trace when it next fails |
| ⚪ Open | `backend/app/views/router.py · backend/app/views/service.py` | `views-graph` | **Let models declare which dates calendar and timeline views use and write** | Add a model-level declaration of start/end date properties, use it for both reading and writing, and drop the hard-coded map |
| ⚪ Open | `frontend/static/js/event-bus.js · backend/app/templates/browser/inference_panel.html` | `workspace-shell` | **Open pages do not show new derived values until they are reopened** | Reload the Inference panel and the open object sections that show derived values when inference:complete arrives |
| ⏸ Deferred | `backend/app/federation/ · docs/guide/50-federation.md` | `cloud-readiness` | **Outbound-only 'Cloud Companion' federation pairing for private behind-NAT local SemPKM instances (split-privacy hybrid mode)** | Postponed per user direction — revisit when pairing private behind-NAT local instances with SemPKMCloud |
| ⏸ Deferred | `reports/Memory palace mode design research.md` | `views-graph` | **2D Memory Palace Mode (models/palace/ + apps/palace/ furnished rooms, locus pinning & recall walks)** | Deferred (lowest priority — revisit after core roadmap) |

### Completed Since Transition (107)

- ✅ [GH #68](https://github.com/MetaCoding-io/SemPKM/issues/68) — Setup wizard refuses instance configuration on every fresh install
- ✅ [GH #69](https://github.com/MetaCoding-io/SemPKM/issues/69) — Basic PKM starter auto-installs seed data before setup wizard runs
- ✅ [GH #71](https://github.com/MetaCoding-io/SemPKM/issues/71) — POST /api/commands with empty batch still records an event
- ✅ [GH #12](https://github.com/MetaCoding-io/SemPKM/issues/12) — sempkm_app_sdk: CommandClient.execute() sends payload rejected by POST /api/commands
- ✅ [GH #13](https://github.com/MetaCoding-io/SemPKM/issues/13) — sempkm_app_sdk: ctx.graph checks sparql_read permission manifest cannot express
- ✅ [GH #14](https://github.com/MetaCoding-io/SemPKM/issues/14) — sempkm_app_sdk: StateClient/SettingsClient post SPARQL UPDATE to query-only /api/sparql
- ✅ [GH #15](https://github.com/MetaCoding-io/SemPKM/issues/15) — rss-reader: object.create passes iri that server silently ignores
- ✅ [GH #77](https://github.com/MetaCoding-io/SemPKM/issues/77) — Validation report persistence returns HTTP 415 Unsupported Media Type
- ✅ [GH #78](https://github.com/MetaCoding-io/SemPKM/issues/78) — Obsidian import writes malformed xsd:dateTime literals (note title concatenated)
- ✅ [GH #79](https://github.com/MetaCoding-io/SemPKM/issues/79) — Lint panel (#lint-content) does not auto-refresh on save via unified SSE eventBus
- ✅ [GH #98 · Walkthrough + academic-workspace.md](https://github.com/MetaCoding-io/SemPKM/issues/98) — Research Workflow v2: DOI/arXiv/PDF auto-import + split-pane Paper reader with inline Claim extraction
- ✅ [GH #91](https://github.com/MetaCoding-io/SemPKM/issues/91) — Create/Edit Object SHACL Form visual redesign
- ✅ [GH #96 · WORKSPACE-UI-POLISH D.2 + TOUR #43](https://github.com/MetaCoding-io/SemPKM/issues/96) — Graph View legibility & structured Claims/Evidence debate layout
- ✅ [GH #80](https://github.com/MetaCoding-io/SemPKM/issues/80) — Workspace shell density & accessibility pass
- ✅ [GH #94 · WORKSPACE-UI-POLISH D.1,D.4,D.6 + TOUR #23](https://github.com/MetaCoding-io/SemPKM/issues/94) — Cards view density, Read view wrapping, Lucide editor toolbar & systemic borders
- ✅ [GH #95 · TOUR #61, #62, #64](https://github.com/MetaCoding-io/SemPKM/issues/95) — Business Planning inline custom renderers on object read view & empty-state guidance
- ✅ [GH #72](https://github.com/MetaCoding-io/SemPKM/issues/72) — Let users skip seed data when installing a Mental Model (UI + API)
- ✅ [GH #70](https://github.com/MetaCoding-io/SemPKM/issues/70) — Setup wizard: Custom domain cannot express a namespace path
- ✅ [GH #17](https://github.com/MetaCoding-io/SemPKM/issues/17) — Deterministic identity for external writers (client-supplied IRI or object.upsert)
- ✅ [GH #18](https://github.com/MetaCoding-io/SemPKM/issues/18) — First-class object.delete / tombstone command in Command API
- ✅ [GH #61 · busy-wright-i7dsxj](https://github.com/MetaCoding-io/SemPKM/issues/61) — Review & merge Versioned Mental Model Migrations (~4,200 lines)
- ✅ [GH #52 · linkml-assessment](https://github.com/MetaCoding-io/SemPKM/issues/52) — Review LinkML assessment & verify 4 backend validation/write-path bugs
- ✅ [GH #87](https://github.com/MetaCoding-io/SemPKM/issues/87) — Dead view->class reference-integrity check in model validator (wrong predicate IRI)
- ✅ [GH #93 · TOUR #76](https://github.com/MetaCoding-io/SemPKM/issues/93) — Command write path (_to_rdf_value) ignores declared SHACL sh:datatype and sh:class
- ✅ [GH #88](https://github.com/MetaCoding-io/SemPKM/issues/88) — ManifestSchema silently drops entailment_defaults (ad-hoc raw YAML readers remain)
- ✅ [GH #89](https://github.com/MetaCoding-io/SemPKM/issues/89) — ValidationService runs pyshacl without ont_graph or urn:sempkm:inferred
- ✅ [GH #53 · prof-alignment.md](https://github.com/MetaCoding-io/SemPKM/issues/53) — PROF 1.0 Mental Model research resolved — close issue or spawn small derived-export task
- ✅ [GH #29](https://github.com/MetaCoding-io/SemPKM/issues/29) — Document Bearer / API-token auth for /api/commands, /api/commands/bulk & /api/sparql
- ✅ [GH #16](https://github.com/MetaCoding-io/SemPKM/issues/16) — Docs drift: Command API auth/bulk/@slot/target_graph (ch.17) & VFS read-only claim (ch.23)
- ✅ [GH #26](https://github.com/MetaCoding-io/SemPKM/issues/26) — Disambiguate "Federation" naming collision in UI & codebase
- ✅ [GH #73 · 7 Clean Docs + 2 1-Hunk Branches](https://github.com/MetaCoding-io/SemPKM/issues/73) — Merge 7 clean docs/research branches + 2 CSP-safe 1-hunk branches
- ✅ [GH #74 · 3D Graph Modernized + RepoLens Dropped](https://github.com/MetaCoding-io/SemPKM/issues/74) — Modernize 3D WebGL Graph (lazy bundle, strict CSP, M050 toolbar) & drop RepoLens branch
- ✅ [GH #73 · 13 Remote Branches Pruned](https://github.com/MetaCoding-io/SemPKM/issues/73) — Delete 13 merged/superseded/pre-scrub remote branches (after safely copying pkm-community-gap-analysis-2026.md)
- ✅ [GH #76 · .meta/ migration & TOUR/QUEUE cleanup](https://github.com/MetaCoding-io/SemPKM/issues/76) — Move AI manager to .meta/, archive legacy .planning/, & tidy TOUR.md / .gsd/QUEUE.md
- ✅ [GH #97 · TOUR #56, #60](https://github.com/MetaCoding-io/SemPKM/issues/97) — Timeline bar detail panel (#56) & Map View geo seed data (#60)
- ✅ [GH #24](https://github.com/MetaCoding-io/SemPKM/issues/24) — Relax app settings key pattern (allow underscores) & unify with model-manifest schema
- ✅ [GH #81](https://github.com/MetaCoding-io/SemPKM/issues/81) — PKM Table Stakes Part 2 (Daily Notes slice): Alt+D Daily Notes + prev/next nav
- ✅ [GH #83](https://github.com/MetaCoding-io/SemPKM/issues/83) — PKM Part 2 (Wave 4 Slice): Unresolved [[wikilink]] create + body edge sync, ![[embed]] transclusion, hover excerpts & unlinked mentions
- ✅ [GH #108 · ZETTEL-TREE-PRD Phase 2](https://github.com/MetaCoding-io/SemPKM/issues/108) — Zettel Tree Viewer Phase 2: Drag-to-reparent with subtree renumbering, +child/+sibling quick-create & followsFrom lint rule
- ✅ [GH #109 · WORKSPACE-UI-POLISH Part 2](https://github.com/MetaCoding-io/SemPKM/issues/109) — PKM Part 2 (Outline & Word Count): Rendered heading Table of Contents & live Markdown editor word/character count
- ✅ [GH #117 · WORKSPACE-UI-POLISH Part 2](https://github.com/MetaCoding-io/SemPKM/issues/117) — PKM Part 2 (Object History): Per-object History tab with readable diffs & restore
- ✅ [GH #118 · WORKSPACE-UI-POLISH Part 2](https://github.com/MetaCoding-io/SemPKM/issues/118) — PKM Part 2 (Vault Export): One-click VFS Markdown folder ZIP export from Settings
- ✅ [GH #119 · WORKSPACE-UI-POLISH Part 2](https://github.com/MetaCoding-io/SemPKM/issues/119) — PKM Part 2 (Editor Attachments): Drag-and-drop / paste image upload into Markdown body editor
- ✅ [GH #120 · WORKSPACE-UI-POLISH Part 2](https://github.com/MetaCoding-io/SemPKM/issues/120) — PKM Part 2 (Note Templates): Per-shape default Markdown body templates applied on object create
- ✅ [GH #64 · ZETTEL-TREE-PRD](https://github.com/MetaCoding-io/SemPKM/issues/64) — Zettel Tree Viewer: Folgezettel / train-of-thought renderer for Zettelkasten
- ✅ [GH #110 · docs/research/mcp-server-proposal.md](https://github.com/MetaCoding-io/SemPKM/issues/110) — Build MCP Server for AI Agent access to SemPKM (stdio + SSE)
- ✅ [GH #112 · SEMANTIC-AGENTS-EPIC-REVIEW](https://github.com/MetaCoding-io/SemPKM/issues/112) — Semantic Agents Phase 0.1: Monotonic sempkm:sequence ledger cursor & rebuildable SQLite event subscription outbox
- ✅ [GH #113 · SEMANTIC-AGENTS-EPIC-REVIEW](https://github.com/MetaCoding-io/SemPKM/issues/113) — Semantic Agents Phase 0.2: Optional idempotency_key deduplication on POST /api/commands & EventStore
- ✅ [GH #114 · SEMANTIC-AGENTS-EPIC-REVIEW](https://github.com/MetaCoding-io/SemPKM/issues/114) — Semantic Agents Phase 0.3: Agent principals, server-side SHACL-constrained command grants & dedicated rate-limit class
- ✅ [GH #115 · SEMANTIC-AGENTS-EPIC-REVIEW](https://github.com/MetaCoding-io/SemPKM/issues/115) — Semantic Agents Phase 0.4: PROV-O delegated-actor provenance (prov:Agent, prov:actedOnBehalfOf, prov:wasAssociatedWith)
- ✅ [GH #116 · SEMANTIC-AGENTS-EPIC-REVIEW](https://github.com/MetaCoding-io/SemPKM/issues/116) — Semantic Agents Phase 0.5: Immutable payload + precondition-hash approval substrate & recorded LLMActivity layer
- ✅ [GH #105 · WORKSPACE-UI-POLISH D.7](https://github.com/MetaCoding-io/SemPKM/issues/105) — Click-to-edit object view (replace 3D flip card Read/Edit mode)
- ✅ [GH #21](https://github.com/MetaCoding-io/SemPKM/issues/21) — Platform-rendered app settings UI + settings-changed lifecycle hook
- ✅ [GH #20](https://github.com/MetaCoding-io/SemPKM/issues/20) — Server-side body content hash + conditional body.set (optimistic concurrency)
- ✅ [GH #23](https://github.com/MetaCoding-io/SemPKM/issues/23) — Read-only marking and write authorization for VFS WebDAV PUT
- ✅ [GH #19](https://github.com/MetaCoding-io/SemPKM/issues/19) — Pluggable or template-driven VFS mount strategies
- ✅ [GH #38](https://github.com/MetaCoding-io/SemPKM/issues/38) — Experimental SPARQL-RL inference support
- ✅ [GH #122](https://github.com/MetaCoding-io/SemPKM/issues/122) — Block-Based Custom Multi-Object SHACL Forms & Widget Library
- ✅ [GH #121](https://github.com/MetaCoding-io/SemPKM/issues/121) — Hypothes.is Web/PDF Annotation Integration
- ✅ [GH #151 · docs/research/web-components-for-mental-models.md](https://github.com/MetaCoding-io/SemPKM/issues/151) — Web Components / Custom Renderers packaged inside Mental Models
- ✅ [GH #82](https://github.com/MetaCoding-io/SemPKM/issues/82) — Missing browser/right_pane_sections.html template in GET /browser/apps/right-pane-sections
- ✅ [GH #86](https://github.com/MetaCoding-io/SemPKM/issues/86) — Obsidian import_page() omits warning_categories when reloading existing scan_result.json
- ✅ [GH #92](https://github.com/MetaCoding-io/SemPKM/issues/92) — Broken internal guide link 04-workspace-interface.md -> 30-personas.md fails test_guide_structure.py
- ✅ [GH #90](https://github.com/MetaCoding-io/SemPKM/issues/90) — SHACL warning-count assertion drift in test_cross_model_validation.py (basic-pkm & zettelkasten)
- ✅ [GH #85](https://github.com/MetaCoding-io/SemPKM/issues/85) — test_feed_service.py collection fails when feedparser is absent from backend/.venv
- ✅ [GH #84](https://github.com/MetaCoding-io/SemPKM/issues/84) — GET /api/apps/commands omits appId/pageId on navigate commands matching manifest pages (regression from c287be12)
- ✅ [GH #99 · Wave 6 Follow-up](https://github.com/MetaCoding-io/SemPKM/issues/99) — Wire shapes_service into HTML form create_object / save_object in browser/objects.py
- ✅ [GH #100 · Wave 6 Follow-up](https://github.com/MetaCoding-io/SemPKM/issues/100) — Replace legacy B I H emoji toolbar in object_tab_app.html & non-dockview loadViewContent /table/ fallback
- ✅ [GH #101 · Wave 6 Follow-up](https://github.com/MetaCoding-io/SemPKM/issues/101) — Align stale 'API Keys' / 'Generate New Key' terminology across 6 guide chapters
- ✅ [GH #102 · Wave 7 Audit](https://github.com/MetaCoding-io/SemPKM/issues/102) — Disable slowapi rate limiting by default in pytest conftest.py (+ autouse limiter.reset)
- ✅ [GH #103 · Wave 7 Follow-up](https://github.com/MetaCoding-io/SemPKM/issues/103) — Support same-batch @slot:<name> ordering on object.delete & align event_log.html undo gating
- ✅ [GH #104 · Wave 7 Follow-up](https://github.com/MetaCoding-io/SemPKM/issues/104) — Harden research.py PDF multipart magic-bytes check, zlib decompression cap & .index.json.tmp atomic lock
- ✅ [GH #106 · Wave 7 Follow-up](https://github.com/MetaCoding-io/SemPKM/issues/106) — Scope timeline.js event listeners per-panel & align legacy test_basic_pkm / test_model_refresh assertions
- ✅ [GH #107 · Wave 8 Audit](https://github.com/MetaCoding-io/SemPKM/issues/107) — Migrate 20-vfs-explorer & 24-tag-hierarchy E2E specs off deprecated #explorer-mode-select
- ✅ [GH #111 · Website & Guide GUI Refresh](https://github.com/MetaCoding-io/SemPKM/issues/111) — Refresh User Guide & Website (docs/index.html) screenshots to showcase Waves 3–8 GUIs
- ✅ [GH #127](https://github.com/MetaCoding-io/SemPKM/issues/127) — Version 2.7.0 single-source-of-truth, UI version display (User Menu & Health View), and GitHub Release process
- ✅ [GH #128](https://github.com/MetaCoding-io/SemPKM/issues/128) — Declarative PR release automation (.meta/release.json + GitHub Actions) and live develop build stamp
- ✅ [GH #137 · WORKSPACE-UI-POLISH Part 1](https://github.com/MetaCoding-io/SemPKM/issues/137) — Workspace UI Tightening Pass: Close remaining 11 Part 1 polish & leakage stragglers
- ✅ [GH #129 · WORKSPACE-UI-POLISH Part 2 + Gap Analysis](https://github.com/MetaCoding-io/SemPKM/issues/129) — PKM Capture Inbox Triage & CodeMirror 6 '/' Slash Commands (Tier 1)
- ✅ `docs/research/spatial-canvas-ng.md §2.3, NG-0` — Spatial Canvas v3.0 Hardening (v3.0-0): Fix 7 confirmed Canvas 2.1 data-loss/scale defects & input ergonomics
- ✅ `docs/research/self-adapting-interfaces-research.md` — Self-Adapting UI Phase 0: Spec Validator Oracle, Provenance/Revert, View Telemetry & Model-Edit Benchmark
- ✅ [GH #136 · docs/research/spatial-canvas-ng.md NG-1](https://github.com/MetaCoding-io/SemPKM/issues/136) — Spatial Canvas v3.0 Craft (v3.0-1 / Pillar A): Selectable/routable edges, clipboard, smart guides, align/tidy & 1k-card scale
- ✅ [GH #140 · docs/research/spatial-canvas-ng.md NG-2](https://github.com/MetaCoding-io/SemPKM/issues/140) — Spatial Canvas v3.0 Freeform Vocabulary (v3.0-2 / Pillar B): Shapes as proto-types, untyped arrows, media nodes & PNG/SVG/Mermaid
- ✅ [GH #135 · docs/research/adaptive-interface-mockups.html #1,#2,#6](https://github.com/MetaCoding-io/SemPKM/issues/135) — Self-Adapting UI Phase 1: Copilot Ask-Approve-Keep Views, Honest Fallback + Schema Diff & Elective Suggestion Strip
- ✅ [GH #141 · docs/research/holons-comparison.md](https://github.com/MetaCoding-io/SemPKM/issues/141) — Holonic Parameterized Views (?focus) & Stackable Workspace Lens Breadcrumb + Model Personas
- ✅ [GH #138 · docs/research/pkm-community-gap-analysis-2026.md](https://github.com/MetaCoding-io/SemPKM/issues/138) — Hybrid Vector + SPARQL RRF GraphRAG, AI '/' Slash Commands (Tier 2) & Proactive Gardening
- ✅ [GH #144 · docs/research/spatial-canvas-ng.md NG-3](https://github.com/MetaCoding-io/SemPKM/issues/144) — Spatial Canvas v3.0 Semantic Lens (v3.0-3 / Pillar C): Data-driven style rules + auto-legend, live frame policies & frame layouts
- ✅ [GH #139 · docs/research/adaptive-interface-mockups.html #4,#5](https://github.com/MetaCoding-io/SemPKM/issues/139) — Self-Adapting UI Phase 2: Weekly Sunday Digest & Mined Routine-to-Workflow Proposals
- ✅ [GH #149 · docs/research/spatial-canvas-ng.md NG-4](https://github.com/MetaCoding-io/SemPKM/issues/149) — Spatial Canvas v3.0 Formalize & Narrate (v3.0-4 / Pillars D & E): Trails, Linearize, Snapshots, Structure Lens & Embeds
- ✅ [GH #152 · docs/research/spatial-canvas-ng.md NG-5](https://github.com/MetaCoding-io/SemPKM/issues/152) — Spatial Canvas v3.0 Sources, Narrow AI Instruments & Later (v3.0-5 / Pillar F)
- ✅ [GH #153 · Waves 16–18 Docs](https://github.com/MetaCoding-io/SemPKM/issues/153) — Waves 16–18 User Guide Completeness & Mirror Audit (docs-guide-w16-18-audit)
- ✅ [GH #145 · SEMANTIC-AGENTS-EPIC §17.1 Steps 7–10](https://github.com/MetaCoding-io/SemPKM/issues/145) — Semantic Agents Epic A Runtime: Epistemic quarantine, models/agents/, sequential BT runtime, shadow mode & Agent Studio
- ✅ [GH #146 · .gsd/research/VFS-WRITE-THROUGH-DESIGN.md](https://github.com/MetaCoding-io/SemPKM/issues/146) — VFS Write-Through v3: Multi-subtree MountSpec, WebDAV PUT-create/MOVE/LOCK, /data/blobs/ & rename propagation
- ✅ [GH #150 · academic-workspace.md + personal-finance + notebook-sync](https://github.com/MetaCoding-io/SemPKM/issues/150) — Academic Workspace v3 (Zotero/BibTeX, Literature Matrix, LaTeX Draft-from-Graph) & Domain Models (Personal Finance, Notebook Sync)
- ✅ [GH #142 · docs/guide/ + GH #121 (oa:Annotation) + Ch. 50 Shared Graphs](https://github.com/MetaCoding-io/SemPKM/issues/142) — Beta Docs Annotation Feedback Loop (Hypothes.is + Shared Graphs -> Clustered Triage -> Respond/Close)
- ✅ [GH #147 · .marketing/README.md + docs/research/structured-pkm/index.html](https://github.com/MetaCoding-io/SemPKM/issues/147) — Beta Cohort Onboarding & Customer Discovery Loop (.marketing/ Kit + Cohort Tracking)
- ✅ `PR #143 · v2.7.0` — Cut SemPKM v2.7.0 Annotated Git Tag & First GitHub Release on Next develop -> main PR
- ✅ [GH #130 · backend/app/apps/admin_router.py · backend/app/apps/manager.py](https://github.com/MetaCoding-io/SemPKM/issues/130) — Enforce /app/apps path containment on POST /admin/apps/install (prevent arbitrary subprocess RCE)
- ✅ [GH #132 · backend/Dockerfile · frontend/Dockerfile · .github/workflows/publish-release.yml](https://github.com/MetaCoding-io/SemPKM/issues/132) — Build self-contained production/cloud Docker image (baked static assets & read-only bundles) + multi-arch GHCR publish
- ✅ [GH #131 · backend/Dockerfile · backend/app/apps/manager.py](https://github.com/MetaCoding-io/SemPKM/issues/131) — Deduplicate per-app uv venv disk footprint (~78 MB -> <2 MB/app) via pre-installed SDK & --system-site-packages
- ✅ [GH #133 · backend/app/middleware/timing.py · backend/app/templates/admin/performance.html](https://github.com/MetaCoding-io/SemPKM/issues/133) — Expose cgroup-v2 & ZFS-quota-aware CPU, Memory, and Disk gauges in Admin Performance Dashboard (+ optional CLOUD_UPGRADE_URL CTA)
- ✅ [GH #134 · backend/app/auth/router.py · backend/app/auth/models.py · backend/app/config.py](https://github.com/MetaCoding-io/SemPKM/issues/134) — Opt-in Ed25519 Cloud SSO launch endpoint (/api/auth/cloud-sso) + user-controlled 'Disable Cloud SSO' Zero-Peek toggle
- ✅ `frontend/static/css/canvas.css · frontend/static/js/canvas/ · backend/app/templates/browser/canvas_page.html` — Spatial Canvas UX/UI Polish Wave: split overflowing toolbar, fix card title truncation, Kanban headers, flipped SHACL properties, Promote clipping, human edge/Linearize labels & Timeline replay
- ✅ `e2e/tests/screenshots/walkthrough-devon.spec.ts · e2e/tests/screenshots/walkthrough-elena.spec.ts · docs/walkthroughs/walkthroughs.css` — Retake Devon & Elena Spatial Canvas walkthroughs after UX Polish Wave + fix choreography & subtitle collisions
- ✅ `backend/app/templates/browser/agent_studio.html · backend/app/templates/browser/event_log.html · backend/app/views/router.py · backend/app/templates/components/_sidebar.html` — Polish Agent Studio UX & Overall Workspace UI: replace raw Python dict dumps/URNs, center Agent Studio & add sidebar nav, render PROV-O delegation in Event Log, fix camelCase table headers & Explorer/SHACL polish
- ✅ `e2e/tests/screenshots/walkthrough-capture.spec.ts · docs/walkthroughs/index.html` — Retake Agents walkthrough (agents-1..5) with clean fixture state, real Approve/Undo/Kill Switch clicks, PROV-O Event Log diff & fixed caption timing
- ✅ `models/ppv/seed/james-life.jsonld` — An outcome goal in the personal PPV seed has a status that is not allowed

## TOUR.md Walkthrough Coverage

| Section | Done | Open | Progress |
|---|---:|---:|---:|
| Pre-flight | 0 | 4 | 0% |
| 1. Mental Model Management | 8 | 5 | 62% |
| 2. Object CRUD | 13 | 5 | 72% |
| 3. Workspace & Navigation | 14 | 8 | 64% |
| 4. Views & Data Browsing | 11 | 6 | 65% |
| 5. Business Planning Renderers | 5 | 3 | 62% |
| 6. Spatial Canvas | 9 | 5 | 64% |
| 7. SPARQL Console | 0 | 7 | 0% |
| 8. Search | 0 | 4 | 0% |
| 9. Validation & Lint | 0 | 9 | 0% |
| 10. VFS / WebDAV | 0 | 8 | 0% |
| 11. Importers | 0 | 3 | 0% |
| 12. Apps Platform | 0 | 9 | 0% |
| 13. Sync Apps | 0 | 9 | 0% |
| 14. AI Copilot | 0 | 8 | 0% |
| 15. Auth & Multi-User | 0 | 6 | 0% |
| 16. Identity & Federation | 0 | 5 | 0% |
| 17. Dashboards & Workflows | 0 | 10 | 0% |
| 18. Inference & Ontology | 0 | 7 | 0% |
| 19. Event Log | 0 | 5 | 0% |
| 20. Docs & Guided Tours | 0 | 4 | 0% |
| 21. General UI Quality | 0 | 7 | 0% |
| 22. Research Workflow & Academic Reading | 0 | 4 | 0% |
| 23. MCP Server & Semantic Agents Governance | 0 | 3 | 0% |

## Unmerged Remote Branches

| Bucket | Branch | Summary |
|---|---|---|

## Workflow & Mandatory Definition of Done

1. **Dispatch:** Pick items in disjoint `lane`s, open a GitHub issue (just-in-time) if unfiled, label `status:in-progress`, and spin up an isolated worktree (`./scripts/worktree.py create <slug> --seed`).
2. **Docs Sync (Required):** Update applicable user guides (`docs/guide/*.md`), marketing/walkthrough docs, `CODEBASE.md`, and `TOUR.md` in the same branch.
3. **E2E & Regression Gate (Required):** Add/update `pytest` + Playwright E2E specs for new/changed behavior, run strict CSP + CSS token + E2E checks against the worktree stack (`source .env`).
4. **Closeout:** Merge `--no-ff` into `develop` (never `main`), tear down worktree (keeping local branch), close the GitHub issue with a structured summary (Changes, Docs Updated, Tests/E2E), then update `.meta/backlog.json` on `develop` and run `python3 scripts/render_backlog.py --sync-gh`.
5. **Production Release (`develop` → `main`):** Bump `backend/app/_version.py` + `backend/pyproject.toml` (`uv lock`), merge `--no-ff` into `main`, create annotated tag `vX.Y.Z`, push `--follow-tags`, and publish a GitHub Release (`gh release create vX.Y.Z`).
