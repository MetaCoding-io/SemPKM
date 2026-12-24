# SemPKM Codebase Guide

**Last updated:** 2026-12-15

> **Keeping this file honest:** when a milestone adds a backend module, a top-level
> directory, a Mental Model, or a Compose stack, update this file in the same change.
> Sanity-check the module list against `ls backend/app` — this map intentionally avoids
> exact file/line counts because those rot fastest.

## Overview

SemPKM is an event-sourced RDF knowledge graph application with htmx server-side rendering. It provides an IDE-style workspace for creating, browsing, and exploring structured knowledge through auto-generated forms, views, and graph visualizations.

The dev stack runs four Docker services: a **FastAPI backend** (Python, host port 8001), an **nginx frontend** (static assets + reverse proxy, host port 4000), an **RDF4J triplestore** (SPARQL graph database), and **Jaeger** (tracing). All writes flow through a single `POST /api/commands` endpoint into an immutable event store with current-state materialization. All reads query `urn:sempkm:current` via SPARQL and render Jinja2/htmx partials.

Domain schemas are pluggable **Mental Models** (OWL ontology + SHACL shapes + view specs + dashboards/workflows + seed data) installed at runtime from the bundled catalog or the remote marketplace. Beyond the web app, the repo ships **first-party platform apps** (`apps/` — sync integrations, RSS reader, media scheduler), a **browser extension** (`extension/`), and an **Expo mobile companion** (`mobile/`).

---

## Directory Layout

```
SemPKM/
├── backend/                       # FastAPI Python backend
│   ├── app/                       # Application package (~40 modules, see tables below)
│   ├── migrations/                # Alembic SQL migrations
│   ├── ontologies/                # Bundled base ontologies (gist)
│   ├── sdk/                       # sempkm-app-sdk package (App incl. @app.on_settings_changed, AppContext, CommandClient incl. get_body_hash/set_body/BodyConflictError/idempotency_key, GraphClient, StateClient via /api/apps/{app_id}/state, SettingsClient, HttpClient)
│   └── pyproject.toml             # Python dependencies
├── frontend/                      # Nginx static server + auth pages
│   ├── static/css/                # CSS (theme tokens, workspace, per-view styles)
│   ├── static/js/                 # Vanilla JS modules (window.SemPKM namespace)
│   ├── login.html / setup.html / invite.html
│   └── nginx.conf                 # Reverse proxy config
├── apps/                          # First-party platform apps (run by the app platform)
│   │                              #   linear-sync, github-sync, jira-sync, monday-sync,
│   │                              #   asana-sync, todoist-sync, google-calendar,
│   │                              #   outlook-calendar, caldav-calendar,
│   │                              #   rss-reader, media-scheduler, test-app
├── extension/                     # WebExtension (Chrome + Firefox manifests):
│   │                              #   sidebar, popup, content scripts, AI insights
├── mobile/                        # Expo/React Native companion app (context reporting)
├── models/                        # Mental Model bundles (see Mental Models below)
├── config/rdf4j/                  # RDF4J repository config (TTL)
├── docs/guide/                    # User guide (50+ markdown chapters + HTML viewer)
├── docs/research/                 # Architecture & domain research notes
├── e2e/                           # Playwright E2E tests (tests/, fixtures/, helpers/, scripts/)
├── scripts/                       # Dev utilities (worktree.py, render_backlog.py, prepare_release.py, stamp_build_meta.py, ...)
├── .github/workflows/             # CI release automation (prepare-release.yml on PRs, publish-release.yml on main)
├── .meta/                         # Active AI manager backlog & release state (backlog.json, release.json, MANAGER.md, dashboard.html)
├── .gsd/                          # Historical OpenGSD milestones (M001–M056, complete) & design docs
├── docker-compose.yml             # Dev stack (see Docker Stacks below for the others)
├── docker-compose.{test,test-ollama,demo,cloud,federation-test}.yml
├── Dockerfile.cloud               # Self-contained root-context multi-stage Cloud/prod image (baked assets + SERVE_STATIC_ASSETS=true)
└── Caddyfile.cloud / Caddyfile.demo
```

---

## Backend Modules

All modules live under `backend/app/`. Standard shape per module: `__init__.py`, `router.py`, `service.py`, `models.py`, `schemas.py` (subset as needed).

### Core

| Module | Purpose |
|--------|---------|
| `main` | App factory, lifespan startup, router registration, conditional in-process Cloud static serving (`cloud_static.py` when `SERVE_STATIC_ASSETS=true` + `StaticAuthCSPMiddleware`), deferred starter model/seed orchestration |
| `cloud_static` | In-process static asset serving (`/assets/*` with `.gz` + immutable caching, `/css/*`, `/js/*`, `/app-static/*`, favicons, strict-CSP `/login.html`/`/setup.html`/`/invite.html`) with traversal/symlink guards |
| `config` | Single-source SemVer + git build metadata in `_version.py` (`__version__`, `get_build_info()`) + Pydantic BaseSettings (`env` > `data/.instance-config.json` > defaults, incl. `cloud_sso_public_key`, `cloud_upgrade_url`, `serve_static_assets`, `sse_max_idle_seconds`) |
| `dependencies` | FastAPI DI functions (pull from `app.state`) |
| `db` | SQLAlchemy engine, async session, Base model |
| `rdf` | IRI minting, JSON-LD parsing, namespace definitions, and the child process for heavy RDF work (`worker.py`), where each distinct rule query is parsed once (`sparql_cache.py`) |
| `triplestore` | RDF4J async HTTP client + repository setup |
| `sparql` | SPARQL passthrough router + `scope_to_current_graph()` |
| `middleware` | ETag conditional GET for JSON APIs, request timing + admin report (`/api/admin/timing-report`, owner-only `/api/admin/resources`) |
| `security` | SSRF guard (`validate_outbound_url`), ZIP-bomb and tar validators |

### Commands and Events

| Module | Purpose |
|--------|---------|
| `commands` | Write command API (`POST /api/commands`, `POST /api/commands/bulk`, `GET /api/commands/body-hash`, `/api/commands/grants/*`, `/api/commands/approvals/*`): non-empty batch validation, optional per-principal `Idempotency-Key` / `idempotency_key` deduplication (`200` `idempotent_replay`, `409 Conflict` on payload mismatch with RDF4J fallback), server-side SHACL-constrained command grants (`commands/grants.py`, `028_agent_grants_and_budgets.py` — command type, target graph, `sh:targetClass` SPARQL check, permitted predicates, reversible effect class, delegator, expiry, atomic SQLite budget decrement, `/api/commands/grants` CRUD & `/api/commands/grants/provenance`), immutable payload & precondition-hash approval substrate (`commands/approvals.py`, `029_agent_approvals_and_llm_activities.py` — canonical SHA-256 `payload_hash`, `precondition_sequence` & target read-set `precondition_hash` returning `409` `stale_precondition` / `payload_hash_mismatch`, `autonomous_reversible` vs `approval_required` autonomy levels, visible `undo_metadata`, human-only approve/reject), configurable service rate-limit tier, router, dispatcher with SHACL property-shape coercion (`ShapesService`) and `@slot:` batch type tracking + same-batch `object.delete` pending-insert pruning, typed handlers (`object.create` with optional deterministic `iri`, `object.upsert`, `object.patch`, `object.delete` with reversible triple snapshot & edge cascade, `body.set` & `body.diff` with optional `expected_hash` / `if_match` SHA-256 optimistic concurrency returning `409 Conflict`, `edge.create`, `edge.patch`), atomic `@slot:` batches |
| `events` | Event store: immutable named graphs with monotonic `sempkm:sequence` (`xsd:integer`) hydrated on startup + W3C PROV-O dual-write (`prov:Activity`, `prov:wasAssociatedWith`, `prov:actedOnBehalfOf`, `prov:hadPlan`) + current-state materialization, tie-safe `(sequence, event_iri)` cursor pagination and delegated provenance surfacing (`EventQueryService`), diff/undo support, rebuildable SQLite outbox (`events/outbox.py`, `events/outbox_router.py` → `/api/events/outbox/*`, `027_event_outbox.py`), unified multiplexed SSE bus (`events/stream.py` → `/api/events/stream` with opt-in `sse_max_idle_seconds` `server:idle-close` hibernation hook) |

### Services and Knowledge

| Module | Purpose |
|--------|---------|
| `services` | Domain service singletons: labels, shapes (`nodeKind` extraction, merged `get_property_shapes_for_type(s)`), validation (with `ont_graph` + inferred graph), webhooks, settings, search (Lucene), LLM connection, marketplace registry, ops log, email, icons, prefixes |
| `models` | Mental Model loader, registry, manifest validation (`ManifestComponents` + `sempkm-` tag / `components/` path-containment / static JS scan / `trust_level` gating), bundled-model discovery, versioned data migrations (`migrations.py`), component discovery & asset serving (`GET /api/models/components`, `GET /api/models/{id}/components/{asset_path:path}`) |
| `views` | ViewSpec service + paginated SPARQL query execution for all view renderers (including compact Cards metadata, Folgezettel parser/forest builder in `views/folgezettel.py` for the `tree` Zettel Tree Viewer + `/browser/views/tree/{spec_iri,detail}`, custom model renderer routes `/browser/views/{quadrant,bmc,okr,decision-matrix}/{spec_iri}` with `LeanCanvasSection` support, and model-contributed custom element views `/browser/views/{renderer_type}/{spec_iri}` via `custom_element_view.html` + `RENDERER_REGISTRY` install/uninstall sync) |
| `validation` | Background queue (`queue.py`, asyncio worker) that `EventStore` notifies after every change: refreshes inferred triples, then runs SHACL validation (`run.py`) in the `rdf` worker process |
| `inference` | OWL 2 RL forward-chaining inference engine, run after every change and on demand, computed in an `rdf` worker process: only what a change touches (`incremental.py`), or everything (`compute.py`), stored as a difference (`owlrl` default + experimental SPARQL-RL compiler/fixpoint engine in `sparql_rl.py` + `POST /api/inference/benchmark` parity/latency dry-run) |
| `lint` | Structured SHACL lint results (paginated API, SSE stream) |
| `ontology` | Ontology viewer endpoints: TBox class graph/tree, ABox, RBox, user-created classes |

### Auth, Identity, and Federation

| Module | Purpose |
|--------|---------|
| `auth` | Passwordless magic-link auth, opt-in Ed25519 Cloud SSO (`auth/cloud_sso.py` → `GET /api/auth/cloud-sso`, 60s TTL, `used_magic_tokens` replay guard, Owner Zero-Peek disable toggle `GET/POST /api/auth/cloud-sso/settings`), sessions, roles (owner/member), teams, `AgentPrincipal` / `CommandGrant` models, agent Bearer tokens & JWT verification, configurable `slowapi` service rate-limit tier |
| `indieauth` | IndieAuth OAuth2 provider (authorization code + PKCE) |
| `webid` | WebID profile (username, Ed25519 keys, link management, public page) |
| `federation` | Instance-to-instance Shared Graphs & Collaboration: shared named graphs (`SHARED GRAPHS` / `COLLABORATION`), WebFinger, LDN inbox (`INBOX`), RFC 9421 HTTP Message Signatures, RDF Patch sync via `/api/federation/*` (distinct from Admin SPARQL Remote Endpoints; see [user guide ch. 50](docs/guide/50-federation.md)) |

### UI Routers

| Module | Purpose |
|--------|---------|
| `browser` | Main IDE-style workspace (nav tree, object tabs with Object-Tab View Picker, Stackable Workspace Lens Breadcrumb `/browser/lens` & `/browser/lens/closure` with `?lens=` Explorer/Search/create-form scoping, SHACL-typed `create_object`/`save_object` forms, views, lint, explorer configs) plus Workspace Home, Quick Capture & Capture Inbox Triage, Daily Notes, Research Workflow, editor image attachments, object suggest & PKM Part 2 wikilink/embed/tooltip/unlinked-mentions endpoints (`browser/quickwins.py`: `/browser/home`, `/browser/quick-capture`, `/browser/inbox`, `/browser/inbox/triage`, `/browser/slash/{add-tag,create-stub}`, `/api/objects/suggest`, `/api/tags/suggest`; `browser/daily_notes.py`: `/browser/daily-notes/*`; `browser/research.py`: `/browser/research/{import,import/preview,paper/pdf,reader,paper-panel,claims,evidence,import-bib,export-bib,nanopub/*,literature-matrix,citation-network,draft-from-graph}`; `browser/attachments.py`: `/browser/attachments/{upload,{id}/{filename}}`; `browser/objects.py` + `browser/_wikilinks.py` + `browser/_bp_inline.py`: `/browser/objects/{iri}/body` edge sync, `/browser/objects/{iri}/history`, `/browser/objects/{iri}/history/restore`, `/browser/objects/body-template`, `/browser/wikilinks/create-note`, `/browser/embed/note`, `/browser/tooltip/{iri}`, `/browser/relations/{iri}`, `/browser/relations/link-mention`, inline Business Planning container views for all 15 frameworks) |
| `admin` | Admin portal (models + marketplace with optional `skip_seed`, webhooks, users, teams, API keys/tokens, applications, SPARQL Remote Endpoints allowlist at `/admin/federation`) |
| `shell` | Top-level navigation pages, Docs & Tutorials hub with numberless canonical guide slug resolution (`GUIDE_SECTIONS` chapter registry, `<link rel="canonical">`, `sempkm-doc-uri`, `sempkm-docs-commit`) |
| `debug` | SPARQL console, command executor (dev only) |
| `api` | External API surface: well-known discovery, types/shapes/context-query endpoints, first-run instance setup (`setup_routes.py` supporting bare hostnames and HTTP/HTTPS namespace path URIs) |

### Features

| Module | Purpose |
|--------|---------|
| `canvas` | Spatial Canvas workspace (`backend/app/canvas/`): `router.py` (save/load, sessions, enrichment, SSE AI Convo, JSON Canvas, htmx live blocks, cross-canvas shelf `/api/canvas/shelf`, Spatial Canvas v3.0-2 Freeform Vocabulary `/api/canvas/proto-shapes` & `/api/canvas/attachments*`, Spatial Canvas v3.0-3 Semantic Lens `POST /api/canvas/{id}/evaluate-rules` & `POST /api/canvas/nodes-properties`, Spatial Canvas v3.0-4 Formalize & Narrate `/structure-lens*`, `/batch-promote`, `/extract-property`, `/graph-diff*`, `/presets/discourse`, `/patterns/detect`, `/trails*`, `/linearize`, `/outline-to-tree`, `/snapshots*`, `/since-last-visit`, `/visit`, `/embed`, Spatial Canvas v3.0-5 Sources, Narrow AI & Ink `/source-excerpts`, `/{id}/narrow-to-section`, `/{id}/lens-frames/run`, `/{id}/nudges`, `/{id}/generate-diagram`, `/{id}/timeline`), `service.py` (user-settings persistence + `409 Conflict` revision checks + `opLog` timeline tracking + user-scoped shelf + server-side rule evaluator with `safe_iri()` & read-only `ASK` guard + Structure Lens + Trail/Snapshot/Linearize/Outline-to-Tree + Lens Frames/Nudges/Diagram builders), `schemas.py` (Pydantic document/node/edge/frame/Craft/Vocabulary/Lens/Formalize/Trail/Snapshot/Sources-AI-Ink models), `convo.py` (streaming AI Convo Note turn engine + tentative `<canvas_ops>` parser), `jsoncanvas.py` (lossless Obsidian JSON Canvas 1.0 + Advanced Canvas `styleAttributes` & NG-3/NG-4/NG-5 `inkStrokes`/`opLog` round-trip, PNG/SVG export, Mermaid paste), `rdf_sync.py` (user-scoped `urn:sempkm:canvas:{user_id}:{session_id}` RDF backlink & `urn:sempkm:vocab:Trail` sync) |
| `agents` | Semantic Agents Epic A Runtime (`backend/app/agents/`, `032_agent_runtime_runs.py`, `agent_studio.html`): `epistemic.py` (`urn:sempkm:agent:{id}:hypotheses` quarantine + `promote_hypothesis`/`retract_hypothesis`), `ir.py` (`BehaviorIRCompiler` enforcing skolemised IRIs & sequential control nodes, rejecting `Parallel`), `compiler.py` (`ProposalToCommandCompiler` validating against `AgentGrant` + `CommandApproval` + `LLMActivity`), `runtime.py` (`SequentialBehaviorRuntime` durable cursor resume with ancestor guard re-eval, recorded activity replay, shadow-mode gate, global Kill Switch, `bpkm:Task` graduated autonomy slice with 1-click Undo), `router.py` (`/api/agents/*` & strict-CSP htmx Agent Studio Home `GET /browser/agents`) |
| `dashboard` | DashboardSpec CRUD + GridStack dashboard builder/renderer, 12-widget SHACL block-form library (`widgets.py`), `kpi-progress` / `action-bar` / repeatable `form-group` blocks, lossless Turtle/JSON-LD RDF codec (`rdf_codec.py`), and model-agnostic blocks for models to configure: `tasklist.py`, `sections.py`, `quickentry.py`, `fields.py`, `periods.py`. Models supply pages for their own types via `entrypoints.object_dashboards` (`object_pages.py`) |
| `workflow` | WorkflowSpec CRUD + step-by-step workflow runner/builder + durable `WorkflowRun` persistence (`workflow_runs` table with `case_id`, `session_id`, `step_events`, `/api/workflow/*/runs*`) |
| `adaptive` | Self-Adapting UI Phases 0–2 (`backend/app/adaptive/`): `oracle.py` (`SpecOracle` SPARQL/schema validator + plain-language query reading + missing-`OPTIONAL`-join gap detector & rewrite + `/api/adaptive/validate-spec`), `proposals.py` (`ProposalService` Ask-Approve-Keep lifecycle, underspecified clarifying chips, honest refusal + OWL/SHACL schema diff approval via `OntologyService`, `EventStore`/`view_usage_events` Suggestion Strip), `digest.py` (`DigestService` `/api/adaptive/digest*`, `/browser/adaptive/digest`, `ai_sunday_digest` provenance), `mining.py` (`RoutineMiningService` `/api/adaptive/routines*`, `/api/adaptive/workflows/*/export-bpmn` BPMN 2.0 XML + `seam:completedOn`), `provenance.py` (`ProvenanceService` spec provenance, Workspace History `/browser/workspace-history` & `/api/adaptive/history/*/revert`, immutable Everything directory `/browser/everything` & `/api/adaptive/everything`), `telemetry.py` (`view_usage_events` `/api/adaptive/telemetry`), `benchmark.py` (deterministic model-edit + honest-refusal benchmark `/api/adaptive/benchmark/evaluate`), `models.py` (`030_adaptive_telemetry_and_workflow_runs.py`) |
| `rag` | Hybrid Vector + SPARQL RRF GraphRAG & Proactive Gardening (`backend/app/rag/`, `031_entity_embeddings_and_gardening.py`): `embeddings.py` (`local-hash-256` deterministic embedder + OpenAI/Ollama via `LLMConfigService`, `RagEntityIndexer` `EventOutbox` consumer, `/api/rag/index`), `rrf.py` (3-leg Vector cosine + `SearchService` Lucene FTS + 1-hop SPARQL neighborhood expansion fused via RRF `k=60` at `/api/rag/ask`, `/api/ask`, `/api/rag/neighbors`, `/api/rag/summarize`, `/api/rag/extract`), `gardening.py` (`GardeningService` scan/approve `edge.create`/`object.patch`/dismiss at `/api/rag/gardening*`) |
| `apps` | App platform: manifest validation (`AppSettingDef`), `AppManager.resolve_contained_app_dir()` path/symlink containment, subprocess lifecycle manager (`uv venv --system-site-packages` + `_sempkm_platform.pth` shared SDK dedup), scheduler, proxy (`invoke_lifecycle`), tokens, per-app JWT state API (`/api/apps/{app_id}/state`), platform-rendered app settings UI & JSON API (`/admin/apps/{app_id}/settings`, `/api/apps/{app_id}/settings`, `settings_service.py` + `settings-changed` lifecycle/webhook hooks), admin routes |
| `ai` | Recorded schema-constrained `LLMActivity` layer (`backend/app/ai/activity.py`, `backend/app/ai/router.py`, `029_agent_approvals_and_llm_activities.py`, mounted via `app/api/ai.py` at `/api/ai/activities/*`): JSON Schema validation with bounded repair loop & structured refusal, secret redaction, token/latency metering, dual-linked `prov:Activity` ops-log entries, and deterministic `(run_id, activity_key)` replay |
| `copilot` | AI Copilot chat — natural-language SPARQL generation and execution |
| `mcp` | Model Context Protocol (MCP) JSON-RPC 2.0 server (`stdio`, `POST /api/mcp`, `GET /api/mcp/sse` + `POST /api/mcp/messages`) exposing 12 typed tools & `sempkm://` resources with role/scope enforcement and read-only SPARQL guard |
| `obsidian` | Obsidian vault import (ZIP upload, scan, frontmatter date sanitization, two-pass executor, streaming progress) |
| `notion` | Notion workspace ZIP import (scanner, models, router) |
| `rdf_import` | Generic RDF data import: format detection, parsing, subject extraction |
| `vfs` | Virtual filesystem / WebDAV (`backend/app/vfs/`): multi-subtree `MountSpec` & `check_filter_satisfiability()` (`mount_service.py`), full WebDAV write surface (`PUT`-create, `DELETE`, `MKCOL`, within-subtree `MOVE`, `LOCK`->ETag, custom `sempkm:*` `PROPFIND`, frontmatter `strict`/`passthrough`/`promote` modes in `mount_collections.py`, `mount_resource.py`, `write.py`, `provider.py`), content-addressed disk blob store (`blobs.py` -> `/data/blobs/` + `bpkm:File` multi-type `promote`/`demote`), wiki-link & title-rename propagation (`wikilink_sync.py`), Mount Config live preview & VFS "Where does this appear?" Inspector (`mount_router.py`, `router.py`), plus Markdown+frontmatter `.zip` export (`export.py`) |
| `context` | Context awareness: user location/activity/time tracking (feeds mobile + overlay) |
| `persona` | Workspace persona management (named layout/sidebar/explorer configurations, `home_dashboard_id` inside `Persona.layout_json`, model-bundled personas via `entrypoints.personas` in `models/manifest.py` + `services/models.py`) |
| `favorites` | Starred objects (SQLAlchemy model) |
| `hypothesis` | Hypothes.is Web/PDF annotations, Docs Feedback & Beta Discovery (`backend/app/hypothesis/`): async `httpx` client with SSRF guard, W3C `oa:Annotation` sync & Claim/Evidence promotion, `doc_feedback.py` (reorg-resilient `urn:sempkm:doc:<slug>` + clustered triage `/browser/hypothesis/docs-feedback`), and `discovery.py` (`.marketing/pkm-complaint-corpus.csv` 11-tag taxonomy parser, isolated `urn:sempkm:beta-discovery` cohort participant & interview tracking, Wave 1 summary + live docs-feedback cross-link via `/api/hypothesis/discovery/*` & `/browser/hypothesis/discovery`) |
| `task_templates` | RDF-backed reusable task template CRUD |
| `monitoring` | Optional Sentry-protocol error reporting (`monitoring/sentry.py`: scrubbed backend events; `monitoring/router.py`: browser config + same-origin `/api/monitoring/envelope` tunnel; enabled by `SENTRY_DSN`) + container-aware cgroup-v2 / `/proc/meminfo` / ZFS-`statvfs` resource telemetry collector (`monitoring/resources.py`) |
| `health` | Health check endpoint (`GET /api/health`) |

---

## Frontend Assets

Vanilla JS modules under `frontend/static/js/` (IIFE, `window.SemPKM` namespace), bundled with esbuild (`frontend/build.js`) into a lean `core-vendor.js` base bundle plus manifest-hashed `/assets/` chunks — no SPA framework. Heavy vendor libraries (Cytoscape `vendor-graph`, 3d-force-graph/Three.js `vendor-graph-3d`, GridStack, CodeMirror, Yasgui, Chart.js, etc.) are split out of `core-vendor.js` and fetched on demand by `lazy-loader.js`. Grouped by area:

| Area | Files |
|------|-------|
| Core & Stage 1 primitives | `core-vendor.js` (esbuild bundle built by `frontend/build.js`), `lazy-loader.js` (on-demand vendor chunk loader), `island-host.js` (`<sempkm-island>` lifecycle + `AbortSignal`/resize/visibility), `command-client.js` (`SemPKM.command` + `@slot:` batches + Undo toasts + draft recovery), `ui-chrome.js` (top-layer toast stack, native `<dialog>` confirm/prompt, popovers, htmx error boundary), `event-bus.js` (cross-tab leader-elected SSE bus over `/api/events/stream`) |
| Bootstrap & shared | `app.js`, `api-fetch.js`, `auth.js`, `cleanup.js`, `favicon-active.js`, `model-components.js` (dynamic Web Component ES module loader & `SemPKMComponents.register`), `sempkm-shims.js`, `dropdown-dismiss.js`, `sentry.js` (lazy-loads the `vendor-sentry[-replay].js` bundle only when error reporting is configured), `theme.js` |
| Workspace shell | `workspace.js` (Click-to-Edit body, Edit Properties sheet, Per-Object History sheet & restore, per-type body template override controllers, `#lint-content` SSE refresh via `eventBus`, relation IRI copy, `#ref-pill-popover` tab-switch dismissal, `#workspace-lens-bar`, Object-Tab View Picker, `home_dashboard_id` persona switching alongside `actions.js`), `workspace-layout.js` (Dockview, deep links, closed-tab recovery), `quick-capture.js` (`Alt+N` / `+ Capture` modal with auto-`inbox` tagging + strict-CSP Capture Inbox triage delegation), `daily-notes.js` (`Alt+D` Daily Notes + prev/next nav), `research-workflow.js` (DOI/arXiv/PDF Paper Auto-Import modal, Split-Pane Paper Reader, `#gardening-section` Proactive Gardening panel), `sidebar.js` (48px icon rail default with debounced hover-expand peek, `Alt+Shift+\` toggle, Admin/Developer visibility & Import submenu), `named-layouts.js`, `explorer-config.js`, `context-indicator.js` (user context + Elective Suggestion Strip + Sunday Digest badge), `tutorials.js` (Driver.js tours + persona walkthroughs registry, `?tour=` dispatcher, Docs page picker) |
| Editing | `editor.js` (writing-surface CodeMirror 6 + `[[wikilink]]` autocomplete with "Create Note" + Tier 1 `/` slash commands `/link`, `/type`, `/tag`, `/template`, `/callout`, `/date` + Tier 2 AI slash commands `/ask`, `/summarize`, `/suggest-links`, `/extract` + image drag-and-drop & paste upload + command dispatch), `markdown-render.js` (marked.js + DOMPurify + `[[wikilink]]` resolution/"Create Note" popover + `![[embed]]` transclusion with cycle/depth guard), `recurrence-editor.js`, `column-prefs.js` |
| View renderers | `graph.js` (Cytoscape with Explorer-matched colors, side halo labels, hover/selection edge labels, auto-fit, Claims/Evidence Argument layout), `graph-3d.js` (WebGL 3D force graph via lazy `vendor-graph-3d`), `tree-view.js` (Zettel Tree Viewer with Folgezettel chain highlight, detail pane, Train focus mode, drag-to-reparent subtree renumbering, `+ child`/`+ sibling` quick-create, and WAI-ARIA keyboard navigation), `timeline.js` (Frappe Gantt with per-container listener isolation & DOM-disconnect cleanup, bar-click tab/right-pane open, drag reschedule, hover tooltips), `kanban.js`, `calendar.js`, `okr.js`, `bmc.js`, `quadrant.js`, `decision-matrix.js` |
| Spatial Canvas 3.0 | `canvas.js` (island bootstrap shell) + 17 modular files under `frontend/static/js/canvas/`: `canvas-state.js`, `canvas-viewport.js`, `canvas-edges.js`, `canvas-nodes.js`, `canvas-embeds.js`, `canvas-lod.js`, `canvas-frames.js`, `canvas-mindmap.js`, `canvas-promote.js`, `canvas-convo.js`, `canvas-interop.js`, `canvas-craft.js`, `canvas-vocab.js`, `canvas-lens.js`, `canvas-formalize.js`, `canvas-sources-ai.js`, `canvas-engine.js` |
| Feature panels | `ontology-graph.js` (TBox graph), `federation.js` (collab/inbox panels), `copilot.js` (Ask-Approve-Keep view proposals, clarifying chips, OWL/SHACL diff approval), `sparql-console.js`, `vfs-browser.js`, `vfs-mounts.js`, `settings.js` |

CSS under `frontend/static/css/` follows the same split: base (`style.css`, `theme.css` — light/dark tokens), workspace (`workspace.css`, `workspace-home.css`, `dockview-sempkm-bridge.css`, `forms.css`, `views.css`), and one file per feature panel/renderer (`canvas.css`, `federation.css`, `copilot.css`, `explorer-config.css`, `okr.css`, `bmc.css`, `quadrant.css`, `decision-matrix.css`, `tree-view.css`, `context-indicator.css`, `import.css`, `research-workflow.css`, `vfs-browser.css`, `vfs-mounts.css`, `settings.css`).

---

## Templates

Jinja2 templates under `backend/app/templates/` (rendered full-page or as htmx fragments via `jinja2-fragments`):

```
backend/app/templates/
├── base.html / base_embed.html   # Base layouts (htmx, CDN scripts, sidebar)
├── admin/        # Admin portal (models, marketplace, webhooks, users, apps, SPARQL remote endpoints)
├── apps/         # Platform-rendered app settings UI (settings.html, _settings_form.html)
├── browser/      # Workspace: nav tree, object tabs, views, lint, canvas, dashboards,
│                 #   workflows, ontology viewer, federation panels (largest group)
├── components/   # Shared partials (_sidebar.html, _tabs.html)
├── debug/        # SPARQL console, command executor
├── errors/       # Error pages
├── forms/        # SHACL-driven form partials
├── importer/     # Generic import UI shared pieces
├── indieauth/    # IndieAuth authorization consent UI
├── notion/       # Notion import wizard
├── obsidian/     # Obsidian import wizard
├── rdf_import/   # RDF import wizard
└── webid/        # WebID public profile page
```

---

## Mental Models

Mental Models are pluggable domain schemas containing:
- `manifest.yaml` — metadata (modelId, version, namespace, entrypoints, icons)
- `ontology/` — OWL ontology (JSON-LD)
- `shapes/` — SHACL shapes for auto-generated forms (JSON-LD)
- `views/` — ViewSpec definitions for the view renderers (JSON-LD)
- `seed/` — Seed data objects (JSON-LD)
- `README.md` — Markdown documentation (`entrypoints.docs`, or root `README.md` by convention); rendered on the admin model detail page's Documentation tab, served at `GET /api/models/{id}/docs`, and mirrored into the user guide as `docs/guide/model-{id}.md` by `scripts/sync-model-docs.py` (generated files; the pre-commit hook and `test_model_docs.py` reject stale mirrors)
- `migrations/{version}.yaml` — optional declarative data migrations named for the version they upgrade *to*
- optionally dashboards, workflows, and rules

**Bundled models** (`models/`, mounted read-only at `/app/models/`):

| Model | Domain |
|-------|--------|
| `basic-pkm` | Starter PKM: Notes, Projects, Concepts, Persons, Tasks, Events (with `wgs84:lat`/`wgs84:long` map seed pins) |
| `zettelkasten` | Zettelkasten note-taking (fleeting/literature/permanent notes + bundled `<sempkm-zettel-card-deck>` custom Web Component renderer) |
| `research` | Research workflow (papers, authors, claims, evidence, research questions, BibTeX/CSL-JSON/Zotero/Nanopub) |
| `personal-finance` | GIST/REA-grounded Personal Finance (`Account`, `Transaction`, `Category`, `Budget`, `Goal`, `RecurringRule`) |
| `notebook-sync` | Analog/digital notebook capture (`Notebook`, `Page`, `BulletEntry`, `SyncChannel`, `InkStrokeLayer`) |
| `crm` | Contacts, companies, deals, interactions |
| `business-planning` | 15 strategic frameworks: 6 Quadrant matrices, Business Model & Lean Canvases, OKRs, Decision Matrices, Porter's Five Forces, PESTLE, Balanced Scorecard, RACI Matrix, and Value Chain (with inline container read views) |
| `ppv` | Pillars–Pipelines–Vaults personal productivity |
| `rss-feeds` | Types backing the RSS Reader app |
| `media-scheduler` | Types backing the Media Scheduler app |
| `agents` | Semantic Agents Epic A PROV-O ontology, shapes, views, and seed (`Agent`, `BehaviorSpec`, `BehaviorRun`, `NodeRun`, `Impasse`, `UncertaintySignal`, `Approval`, `Hypothesis`) |

Models install via the admin UI (bundled catalog card grid, path form, or remote **Marketplace** `MarketplaceRegistryService` with SHA-256-verified `.tar.gz` archives to `/app/data/models/`) or `POST /api/models/install`, with seed data materialized by default unless `skip_seed=True` (`include_seed=False`). Each model's artifacts land in named graphs: `urn:sempkm:model:{id}:ontology`, `:shapes`, `:views`, `:seed`.

**Upgrades.** Versioned Mental Model upgrades (`backend/app/models/migrations.py`, `ModelService.plan_upgrade()` / `upgrade()` / `rollback_migration()`) run declarative `migrations/{version}.yaml` steps with dry-run previews, `sempkm:appliedMigration` provenance in the EventStore, and rollback controls on the Admin Model Detail **Migrations** tab.

---

## E2E Tests

Playwright specs under `e2e/tests/`, grouped by numbered directory (55+ directories; run `ls e2e/tests` for the current list):

| Range | Test Areas |
|-------|-----------|
| `00`–`08` | Setup/auth, object CRUD + edges, view renderers, navigation/tabs/shortcuts, validation/lint, admin portal, settings, multi-user, search |
| `09`–`17` | Inference, lint dashboard, helptext, regressions, VFS, Obsidian import, WebID, IndieAuth, Spatial Canvas (`17-spatial-canvas/`: v1 API/UI/resize/embeds/flip + v2 editing/semantic/AI/interop) |
| `18`–`23` | Federation (UI + two-instance sync), explorer modes, favorites/tags/VFS explorer, comments, ontology viewer, class creation |
| `24`–`30` | Tag hierarchy, browser extension, ops log, mental models + marketplace, event log, body diff, personas, API surface, app platform |
| `31`–`47` | Sync apps (Linear, GitHub, Jira, Monday, Asana, Todoist, Google/Outlook/CalDAV calendars), RSS reader, business planning, dashboard blocks, copilot, PPV |
| `50`–`99` | Hosted demo, browser history, media scheduler, Notion import, Workspace Home & Quick Capture (`61-workspace-home-capture/`), strict CSP (`62-csp-strict/`), Daily Notes (`63-daily-notes/`), PKM Part 2 (`64-pkm-part2/`), Agents Phase 0 (`68-agents-phase0/`), Block Forms & Widgets (`71-block-forms/`), Agents Phase 0.5 (`72-agents-phase05/`), Spatial Canvas v3.0 Hardening (`73-canvas-v3-hardening/`), Adaptive UI Phase 0 (`74-adaptive-phase0/`), PKM Inbox Triage & Slash Commands (`75-pkm-inbox-slash/`), Cloud Readiness (`76-cloud-app-hardening/`, `77-cloud-static-serving/`, `78-cloud-resource-gauges/`, `79-cloud-sso-zero-peek/`), Adaptive UI Phase 1 (`80-adaptive-phase1/`), Spatial Canvas v3.0 Craft (`81-canvas-v3-craft/`), UI Tightening Pass (`82-ui-tightening-pass/`), Hybrid GraphRAG & Slash T2 (`83-hybrid-graphrag-slash-t2/`), Adaptive UI Phase 2 (`84-adaptive-phase2/`), Spatial Canvas v3.0 Vocabulary (`85-canvas-v3-vocab/`), Holons & Lenses (`86-holons-lenses/`), Beta Doc Feedback (`87-beta-doc-feedback/`), Spatial Canvas v3.0 Semantic Lens (`88-canvas-v3-lens/`), Semantic Agents Epic A Runtime (`89-agents-epic-a/`), VFS Write-Through v3 (`90-vfs-v3/`), Beta Customer Discovery (`91-beta-discovery/`), Spatial Canvas v3.0 Formalize & Trails (`92-canvas-v3-formalize/`), Academic Workspace v3 & Domain Models (`93-academic-v3-models/`), Model Web Components (`94-model-web-components/`), Spatial Canvas v3.0 Sources, Narrow AI & Ink (`95-canvas-v3-sources-ai/`), rate limiting |
| `screenshots/` | Marketing + guide screenshot capture (`capture.spec.ts`, `canvas-v2-capture.spec.ts`, `walkthrough-capture.spec.ts`) |

**Run:** `cd e2e && npx playwright test --project=chromium` against the test stack (`docker compose -f docker-compose.test.yml up -d --build`, sequential, 1 worker). Federation specs need the federation stack (`--project=federation`).

---

## Docker Stacks

Dev stack (`docker-compose.yml`):

| Service | Image | Host Port | Purpose |
|---------|-------|-----------|---------|
| `triplestore` | `eclipse/rdf4j-workbench:5.0.1` | (internal) | RDF4J SPARQL graph database |
| `api` | Custom (`./backend` Dockerfile) | 8001 | FastAPI backend (uvicorn, hot-reload) |
| `frontend` | `nginx:stable-alpine` | 4000 | Static assets + reverse proxy to API |
| `jaeger` | `jaegertracing/all-in-one` | 16686 (UI), 4318 (OTLP) | Distributed tracing |

**Key volumes:** `rdf4j_data` (triplestore persistence), `sempkm_data` (SQLite + secrets), plus hot-reload bind mounts (see [CLAUDE.md](CLAUDE.md) — Python, templates, CSS, JS, and migrations reload without a rebuild).

Additional self-contained stacks (ports and purposes in the [README](README.md#docker-stacks)): `docker-compose.test.yml` (E2E target with ~10 mock integration APIs; `test-ollama` variant swaps the mock LLM for real Ollama), `demo` (read-only public demo), `cloud` (Caddy TLS overlay), and `federation-test` (two full instances side by side). For single-image Cloud/production hosting without an nginx sidecar, `Dockerfile.cloud` builds a self-contained multi-arch (`linux/amd64`, `linux/arm64`, published to GHCR by `.github/workflows/publish-release.yml`) image with baked frontend assets, pre-installed `sempkm-app-sdk`, and `SERVE_STATIC_ASSETS=true`.

---

## Data Flow

### Write Flow

```
Browser JS (editor.js)
  |  POST /api/commands {command: "object.create", params: {...}}
  v
nginx (port 4000) --> proxy_pass --> FastAPI (port 8000)
  |
  v
commands/router.py --> dispatcher.py (ShapesService lookup) --> handlers/{command}.py
  |  Returns Operation (data_triples + materialize_inserts)
  v
events/store.py EventStore.commit()
  |  1. Begin RDF4J transaction
  |  2. Insert event triples into urn:sempkm:event:{uuid}
  |  3. Materialize into urn:sempkm:current (or a target graph, e.g. a shared graph)
  |  4. Commit transaction (atomic)
  v
Async: ValidationQueue.enqueue() + WebhookService.dispatch()
```

### Read Flow

```
Browser htmx (hx-get="/browser/object-tab?iri=...")
  |
  v
nginx --> FastAPI browser/router.py
  |  SPARQL SELECT FROM <urn:sempkm:current>
  |  via TriplestoreClient.query()
  v
LabelService.resolve_batch() (TTL-cached)
  |
  v
Jinja2 renders template (full page or htmx partial)
  |
  v
HTML response (hx-swap into DOM)
```

---

## Key Conventions

- **Single write path:** All data mutations go through `POST /api/commands` — never direct SPARQL UPDATE
- **Event sourcing:** Every write creates an immutable named graph event; current state is materialized. The event log UI supports per-event diff and undo
- **Module structure:** Each module follows `__init__.py`, `router.py`, `service.py`, `models.py`, `schemas.py`
- **Service injection:** Services are singletons on `app.state.*`, injected via FastAPI `Depends()` from `dependencies.py`
- **htmx partials:** Routes serve both full pages and htmx fragments using `jinja2-fragments` block rendering
- **Graph scoping:** All SPARQL reads use `scope_to_current_graph()` to prevent event graph data leaking; shared graph membership adds extra `FROM` clauses
- **Named graphs:** `urn:sempkm:current` (state), `urn:sempkm:event:{uuid}` (events), `urn:sempkm:model:{id}:{artifact}` (models), `urn:sempkm:inferred` (inference), `urn:sempkm:shared:{uuid}` (federation shared graphs), `urn:sempkm:inbox:{uuid}` (LDN notifications)
- **Label precedence:** `dcterms:title > rdfs:label > skos:prefLabel > schema:name > foaf:name > QName`
- **Naming:** Python `snake_case`, CSS/JS `kebab-case`, classes `PascalCase`, constants `UPPER_SNAKE_CASE`
- **Outbound HTTP:** Anything fetching a user-supplied URL must go through `security/ssrf.py::validate_outbound_url()`

### Where to Add New Code

- **New command type:** `commands/schemas.py` (union) + `commands/handlers/{name}.py` + register in `dispatcher.py`
- **Classes that build on another model:** `services/class_hierarchy.py` makes pickers, views and wikilinks follow `rdfs:subClassOf` at query time; use it for any new "objects of type X" lookup
- **Model-declared derived values:** `services/derived_values.py`, applied by `EventStore` inside each commit (`derived_properties` in `manifest.yaml`)
- **New service:** `services/{name}.py` + instantiate in `main.py` lifespan + DI in `dependencies.py`
- **New router/feature:** `{feature}/router.py` + `__init__.py` + register in `main.py` + templates in `templates/{feature}/`
- **New Mental Model:** `models/{id}/manifest.yaml` + `README.md` + `ontology/`, `shapes/`, `views/`, `seed/`
- **New platform app:** `apps/{id}/manifest.yaml` + entrypoint; install via Admin > Applications
- **New user guide chapter:** the chapter list lives in THREE places — `docs/guide/README.md`, `docs/guide/index.html`, and `GUIDE_SECTIONS` in `shell/router.py` (see `.gsd/KNOWLEDGE.md`)

---

## Deep-Dive References

| Document | Contents |
|----------|----------|
| [`.meta/MANAGER.md`](.meta/MANAGER.md) / [`.meta/dashboard.html`](.meta/dashboard.html) | Active AI manager backlog, parallel execution lanes, and live status dashboard |
| [`docs/AGENT-WORKTREES.md`](docs/AGENT-WORKTREES.md) | Isolated agent worktrees, port claiming, seeding, and `develop` → `main` workflow |
| [`docs/FRONTEND-CONVENTIONS.md`](docs/FRONTEND-CONVENTIONS.md) | Frontend strict-CSP, CSS token, Lucide icon, and bundle conventions |
| [`.gsd/PROJECT.md`](.gsd/PROJECT.md) | Historical OpenGSD architecture snapshot (M001–M056) |
