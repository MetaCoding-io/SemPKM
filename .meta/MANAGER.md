# SemPKM — AI Project Manager & Unified Backlog

> **Generated file — do not hand-edit.** Source of truth: [`.meta/backlog.json`](backlog.json) + live [`TOUR.md`](../TOUR.md) checkboxes.  
> Regenerate with `python3 scripts/render_backlog.py` (or `--sync-gh` to sync GitHub Issues).  
> Interactive HTML view: [`.meta/dashboard.html`](dashboard.html)

## Status Snapshot

| Metric | Value | Notes |
|---|---|---|
| **OpenGSD Milestones** | **56 / 56** (100%) | M001–M056 + Stages 0–5 complete |
| **Active Backlog Items** | **18** open · **9** in progress · **47** done | P0: 0, P1: 3, P2: 3, P3: 12 |
| **Tracked Open GitHub Issues** | **10** | Just-in-time issues opened when dispatching unfiled items |
| **TOUR.md Walkthrough** | **63 / 159** (40%) | 96 unchecked across remaining sections |
| **Unmerged Remote Branches** | **0 groups** | Incl. GH #61 migrations PR & 1 pre-scrub secret hazard |
| **Last Synced** | `2026-11-30` | Integration: `develop` · Prod: `main` |

## Parallel Execution Lanes

Dispatch at most **one active agent worktree per lane** to avoid merge conflicts. Workers never edit `.meta/backlog.json`, `MANAGER.md`, or `dashboard.html` on feature branches — only the manager/merge step updates them on `develop`.

| Lane | State | File Ownership | Active Queue | Top Next Candidates |
|---|---|---|---|---|
| `setup-infra` | 🟢 Free | Setup wizard, startup seed hooks, docker-compose, auth bootstrap | 0 | — |
| `app-sdk` | 🟡 Busy (GH #21, GH #20, GH #102 · Wave 7 Audit, GH #103 · Wave 7 Follow-up) | backend/sdk/, backend/app/commands/, backend/app/apps/, apps/rss-reader/ | 4 | — |
| `backend-rdf` | 🟢 Free | backend/app/services/validation.py, backend/app/models/, models/, importers | 1 | `P3` GH #38: Experimental SPARQL-RL inference support |
| `shacl-forms` | 🟡 Busy (GH #105 · WORKSPACE-UI-POLISH D.7) | backend/app/templates/forms/, frontend/static/css/forms.css, object read/edit | 1 | — |
| `workspace-shell` | 🟢 Free | _sidebar.html, workspace.html/css/js, lint_panel.html, theme.css | 0 | — |
| `views-graph` | 🟢 Free | backend/app/views/, graph.js, cards/timeline/map/business-planning renderers | 3 | `P2` Wave 7 Follow-up: Scope timeline.js event listeners per-panel & align legacy; `P3` QUEUE.md + newms.txt: Block-Based Custom Multi-Object SHACL Forms & Widget Libra |
| `research-pkm` | 🟡 Busy (GH #64 · ZETTEL-TREE-PRD, GH #104 · Wave 7 Follow-up) | models/research/, DOI/PDF import, Daily Notes, transclusion, Zettel Tree | 4 | `P3` WORKSPACE-UI-POLISH Part 2: PKM Table Stakes Part 2 (Deferred Remainder): Outline/TOC ; `P3` docs/research/rss-reader-hypothesis-integration.md: Hypothes.is Web/PDF Annotation Integration |
| `vfs-sync` | 🟡 Busy (GH #23, GH #19) | backend/app/vfs/ | 2 | — |
| `agents-ai` | 🟢 Free | MCP server, PROV-O alignment, agent runtime, AI Copilot | 2 | `P3` SEMANTIC-AGENTS-EPIC-REVIEW: Semantic Agent Platform — Phase 0 Prerequisites + PROV-O A; `P3` docs/research/mcp-server-proposal.md: Build MCP Server for AI Agent access to SemPKM (stdio + SS |
| `docs-hygiene` | 🟢 Free | docs/guide/, TOUR.md, .gsd/QUEUE.md, unmerged branch triage | 1 | `P1` TOUR Sec 5, 7–21: Complete remaining 100 checks across 15 untested TOUR.md s |

## Prioritized Backlog

### P0 — Fix Now (First-Run, App SDK & Validation Trust) (0)

_No active items._

### P1 — High-ROI UX, Research Workflow & QA Pass (3)

| Status | Ref | Lane | Item | Next Action |
|---|---|---|---|---|
| 🟡 In Progress | [GH #102 · Wave 7 Audit](https://github.com/MetaCoding-io/SemPKM/issues/102) | `app-sdk` | **Disable slowapi rate limiting by default in pytest conftest.py (+ autouse limiter.reset)** | Set RATE_LIMIT_ENABLED=false + autouse limiter.reset() in backend/tests/conftest.py in Wave 8 |
| 🟡 In Progress | [GH #105 · WORKSPACE-UI-POLISH D.7](https://github.com/MetaCoding-io/SemPKM/issues/105) | `shacl-forms` | **Click-to-edit object view (replace 3D flip card Read/Edit mode)** | Open GH issue & ship in Wave 8 (shacl-forms lane) |
| ⚪ Open | `TOUR Sec 5, 7–21` | `docs-hygiene` | **Complete remaining 100 checks across 15 untested TOUR.md sections** | Schedule in Wave 9 interactive QA session |

### P2 — Ready Branch Merges, Docs Drift & Repo Hygiene (3)

| Status | Ref | Lane | Item | Next Action |
|---|---|---|---|---|
| 🟡 In Progress | [GH #103 · Wave 7 Follow-up](https://github.com/MetaCoding-io/SemPKM/issues/103) | `app-sdk` | **Support same-batch @slot:<name> ordering on object.delete & align event_log.html undo gating** | Ship alongside GH #20/#21 in Wave 8 (app-sdk lane) |
| 🟡 In Progress | [GH #104 · Wave 7 Follow-up](https://github.com/MetaCoding-io/SemPKM/issues/104) | `research-pkm` | **Harden research.py PDF multipart magic-bytes check, zlib decompression cap & .index.json.tmp atomic lock** | Ship alongside GH #64 in Wave 8 (research-pkm lane) |
| ⚪ Open | `Wave 7 Follow-up` | `views-graph` | **Scope timeline.js event listeners per-panel & align legacy test_basic_pkm / test_model_refresh assertions** | Schedule in Wave 9 alongside QA pass |

### P3 — Next Scheduled Milestones & Strategic Bets (12)

| Status | Ref | Lane | Item | Next Action |
|---|---|---|---|---|
| 🟡 In Progress | [GH #20](https://github.com/MetaCoding-io/SemPKM/issues/20) | `app-sdk` | **Server-side body content hash + conditional body.set (optimistic concurrency)** | Schedule in Command API v2 |
| 🟡 In Progress | [GH #21](https://github.com/MetaCoding-io/SemPKM/issues/21) | `app-sdk` | **Platform-rendered app settings UI + settings-changed lifecycle hook** | Schedule in App Platform v2 |
| 🟡 In Progress | [GH #64 · ZETTEL-TREE-PRD](https://github.com/MetaCoding-io/SemPKM/issues/64) | `research-pkm` | **Zettel Tree Viewer: Folgezettel / train-of-thought renderer for Zettelkasten** | Schedule Phase 1 tree renderer from PRD |
| 🟡 In Progress | [GH #19](https://github.com/MetaCoding-io/SemPKM/issues/19) | `vfs-sync` | **Pluggable or template-driven VFS mount strategies** | Schedule in VFS v3 |
| 🟡 In Progress | [GH #23](https://github.com/MetaCoding-io/SemPKM/issues/23) | `vfs-sync` | **Read-only marking and write authorization for VFS WebDAV PUT** | Schedule in VFS hardening pass |
| ⚪ Open | `SEMANTIC-AGENTS-EPIC-REVIEW` | `agents-ai` | **Semantic Agent Platform — Phase 0 Prerequisites + PROV-O Alignment** | Split Phase 0 platform prerequisites into GH issues |
| ⚪ Open | `docs/research/mcp-server-proposal.md` | `agents-ai` | **Build MCP Server for AI Agent access to SemPKM (stdio + SSE)** | Open GH issue & design MCP server transport |
| ⚪ Open | [GH #38](https://github.com/MetaCoding-io/SemPKM/issues/38) | `backend-rdf` | **Experimental SPARQL-RL inference support** | Spike when revisiting inference perf |
| ⚪ Open | `WORKSPACE-UI-POLISH Part 2` | `research-pkm` | **PKM Table Stakes Part 2 (Deferred Remainder): Outline/TOC & Word Count, Object History Tab, VFS ZIP Export & Image Drop** | Break into sub-issues in a future PKM wave |
| ⚪ Open | `docs/research/rss-reader-hypothesis-integration.md` | `research-pkm` | **Hypothes.is Web/PDF Annotation Integration** | Evaluate alongside Research Workflow v2 |
| ⚪ Open | `QUEUE.md + newms.txt` | `views-graph` | **Block-Based Custom Multi-Object SHACL Forms & Widget Library** | Schedule after SHACL form redesign |
| ⚪ Open | `docs/research/web-components-for-mental-models.md` | `views-graph` | **Web Components / Custom Renderers packaged inside Mental Models** | Future extensibility epic |

### Completed Since Transition (47)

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
- ✅ [GH #82](https://github.com/MetaCoding-io/SemPKM/issues/82) — Missing browser/right_pane_sections.html template in GET /browser/apps/right-pane-sections
- ✅ [GH #86](https://github.com/MetaCoding-io/SemPKM/issues/86) — Obsidian import_page() omits warning_categories when reloading existing scan_result.json
- ✅ [GH #92](https://github.com/MetaCoding-io/SemPKM/issues/92) — Broken internal guide link 04-workspace-interface.md -> 30-personas.md fails test_guide_structure.py
- ✅ [GH #90](https://github.com/MetaCoding-io/SemPKM/issues/90) — SHACL warning-count assertion drift in test_cross_model_validation.py (basic-pkm & zettelkasten)
- ✅ [GH #85](https://github.com/MetaCoding-io/SemPKM/issues/85) — test_feed_service.py collection fails when feedparser is absent from backend/.venv
- ✅ [GH #84](https://github.com/MetaCoding-io/SemPKM/issues/84) — GET /api/apps/commands omits appId/pageId on navigate commands matching manifest pages (regression from c287be12)
- ✅ [GH #99 · Wave 6 Follow-up](https://github.com/MetaCoding-io/SemPKM/issues/99) — Wire shapes_service into HTML form create_object / save_object in browser/objects.py
- ✅ [GH #100 · Wave 6 Follow-up](https://github.com/MetaCoding-io/SemPKM/issues/100) — Replace legacy B I H emoji toolbar in object_tab_app.html & non-dockview loadViewContent /table/ fallback
- ✅ [GH #101 · Wave 6 Follow-up](https://github.com/MetaCoding-io/SemPKM/issues/101) — Align stale 'API Keys' / 'Generate New Key' terminology across 6 guide chapters

## TOUR.md Walkthrough Coverage

| Section | Done | Open | Progress |
|---|---:|---:|---:|
| Pre-flight | 0 | 4 | 0% |
| 1. Mental Model Management | 8 | 2 | 80% |
| 2. Object CRUD | 14 | 0 | 100% |
| 3. Workspace & Navigation | 16 | 0 | 100% |
| 4. Views & Data Browsing | 11 | 0 | 100% |
| 5. Business Planning Renderers | 5 | 2 | 71% |
| 6. Spatial Canvas | 9 | 0 | 100% |
| 7. SPARQL Console | 0 | 6 | 0% |
| 8. Search | 0 | 4 | 0% |
| 9. Validation & Lint | 0 | 8 | 0% |
| 10. VFS / WebDAV | 0 | 6 | 0% |
| 11. Importers | 0 | 3 | 0% |
| 12. Apps Platform | 0 | 8 | 0% |
| 13. Sync Apps | 0 | 9 | 0% |
| 14. AI Copilot | 0 | 8 | 0% |
| 15. Auth & Multi-User | 0 | 6 | 0% |
| 16. Identity & Federation | 0 | 4 | 0% |
| 17. Dashboards & Workflows | 0 | 7 | 0% |
| 18. Inference & Ontology | 0 | 5 | 0% |
| 19. Event Log | 0 | 4 | 0% |
| 20. Docs & Guided Tours | 0 | 3 | 0% |
| 21. General UI Quality | 0 | 7 | 0% |

## Unmerged Remote Branches

| Bucket | Branch | Summary |
|---|---|---|

## Workflow & Mandatory Definition of Done

1. **Dispatch:** Pick items in disjoint `lane`s, open a GitHub issue (just-in-time) if unfiled, label `status:in-progress`, and spin up an isolated worktree (`./scripts/worktree.py create <slug> --seed`).
2. **Docs Sync (Required):** Update applicable user guides (`docs/guide/*.md`), marketing/walkthrough docs, `CODEBASE.md`, and `TOUR.md` in the same branch.
3. **E2E & Regression Gate (Required):** Add/update `pytest` + Playwright E2E specs for new/changed behavior, run strict CSP + CSS token + E2E checks against the worktree stack (`source .env`).
4. **Closeout:** Merge `--no-ff` into `develop` (never `main`), tear down worktree (keeping local branch), close the GitHub issue with a structured summary (Changes, Docs Updated, Tests/E2E), then update `.meta/backlog.json` on `develop` and run `python3 scripts/render_backlog.py --sync-gh`.
