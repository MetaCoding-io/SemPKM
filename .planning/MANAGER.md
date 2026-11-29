# SemPKM — AI Project Manager & Unified Backlog

> **Generated file — do not hand-edit.** Source of truth: [`.planning/backlog.json`](backlog.json) + live [`TOUR.md`](../TOUR.md) checkboxes.  
> Regenerate with `python3 scripts/render_backlog.py` (or `--sync-gh` to sync GitHub Issues).  
> Interactive HTML view: [`.planning/dashboard.html`](dashboard.html)

## Status Snapshot

| Metric | Value | Notes |
|---|---|---|
| **OpenGSD Milestones** | **56 / 56** (100%) | M001–M056 + Stages 0–5 complete |
| **Active Backlog Items** | **46** open · **0** in progress · **0** done | P0: 10, P1: 11, P2: 12, P3: 13 |
| **Tracked Open GitHub Issues** | **24** | Just-in-time issues opened when dispatching unfiled items |
| **TOUR.md Walkthrough** | **57 / 157** (36%) | 100 unchecked across remaining sections |
| **Unmerged Remote Branches** | **9 groups** | Incl. GH #61 migrations PR & 1 pre-scrub secret hazard |
| **Last Synced** | `2026-11-29` | Integration: `develop` · Prod: `main` |

## Parallel Execution Lanes

Dispatch at most **one active agent worktree per lane** to avoid merge conflicts. Workers never edit `.planning/backlog.json`, `MANAGER.md`, or `dashboard.html` on feature branches — only the manager/merge step updates them on `develop`.

| Lane | State | File Ownership | Active Queue | Top Next Candidates |
|---|---|---|---|---|
| `setup-infra` | 🟢 Free | Setup wizard, startup seed hooks, docker-compose, auth bootstrap | 4 | `P0` GH #68: Setup wizard refuses instance configuration on every fresh; `P0` GH #69: Basic PKM starter auto-installs seed data before setup wiz |
| `app-sdk` | 🟢 Free | backend/sdk/, backend/app/commands/, backend/app/apps/, apps/rss-reader/ | 10 | `P0` GH #12: sempkm_app_sdk: CommandClient.execute() sends payload reje; `P0` GH #13: sempkm_app_sdk: ctx.graph checks sparql_read permission ma |
| `backend-rdf` | 🟢 Free | backend/app/services/validation.py, backend/app/models/, models/, importers | 5 | `P0` KNOWN-BACKEND-ERRORS: Validation report persistence returns HTTP 415 Unsupported; `P0` KNOWN-BACKEND-ERRORS: Obsidian import writes malformed xsd:dateTime literals (no |
| `shacl-forms` | 🟢 Free | backend/app/templates/forms/, frontend/static/css/forms.css, object read/edit | 2 | `P1` WORKSPACE-UI-POLISH + TOUR #18,#21,#22: Create/Edit Object SHACL Form visual redesign; `P3` WORKSPACE-UI-POLISH D.7: Click-to-edit object view (replace 3D flip card Read/Edit  |
| `workspace-shell` | 🟢 Free | _sidebar.html, workspace.html/css/js, lint_panel.html, theme.css | 3 | `P0` Walkthrough QA: Lint panel (#lint-content) does not auto-refresh on save v; `P1` WORKSPACE-UI-POLISH B & E: Workspace shell density & accessibility pass |
| `views-graph` | 🟢 Free | backend/app/views/, graph.js, cards/timeline/map/business-planning renderers | 6 | `P1` WORKSPACE-UI-POLISH D.1,D.4,D.6 + TOUR #23: Cards view density, Read view wrapping, Lucide editor tool; `P1` TOUR #61, #62, #64 (Sec 5): Business Planning inline custom renderers on object read v |
| `research-pkm` | 🟢 Free | models/research/, DOI/PDF import, Daily Notes, transclusion, Zettel Tree | 4 | `P1` Walkthrough + academic-workspace.md: Research Workflow v2: DOI/arXiv/PDF auto-import + split-pa; `P3` GH #64 · ZETTEL-TREE-PRD: Zettel Tree Viewer: Folgezettel / train-of-thought rendere |
| `vfs-sync` | 🟢 Free | backend/app/vfs/ | 2 | `P3` GH #19: Pluggable or template-driven VFS mount strategies; `P3` GH #23: Read-only marking and write authorization for VFS WebDAV P |
| `agents-ai` | 🟢 Free | MCP server, PROV-O alignment, agent runtime, AI Copilot | 2 | `P3` SEMANTIC-AGENTS-EPIC-REVIEW: Semantic Agent Platform — Phase 0 Prerequisites + PROV-O A; `P3` .planning/todos/pending/: Build MCP Server for AI Agent access to SemPKM (stdio + SS |
| `docs-hygiene` | 🟢 Free | docs/guide/, TOUR.md, .gsd/QUEUE.md, unmerged branch triage | 8 | `P1` TOUR Sec 5, 7–21: Complete remaining 100 checks across 15 untested TOUR.md s; `P2` 4 Branches to Delete: Delete 3 superseded branches + scrub-hazard branch (copy s |

## Prioritized Backlog

### P0 — Fix Now (First-Run, App SDK & Validation Trust) (10)

| Status | Ref | Lane | Item | Next Action |
|---|---|---|---|---|
| ⚪ Open | [GH #12](https://github.com/MetaCoding-io/SemPKM/issues/12) | `app-sdk` | **sempkm_app_sdk: CommandClient.execute() sends payload rejected by POST /api/commands** | Align SDK payload schema + integration test |
| ⚪ Open | [GH #13](https://github.com/MetaCoding-io/SemPKM/issues/13) | `app-sdk` | **sempkm_app_sdk: ctx.graph checks sparql_read permission manifest cannot express** | Align manifest schema & SDK permission key |
| ⚪ Open | [GH #14](https://github.com/MetaCoding-io/SemPKM/issues/14) | `app-sdk` | **sempkm_app_sdk: StateClient/SettingsClient post SPARQL UPDATE to query-only /api/sparql** | Route app state writes to dedicated state endpoint |
| ⚪ Open | [GH #15](https://github.com/MetaCoding-io/SemPKM/issues/15) | `app-sdk` | **rss-reader: object.create passes iri that server silently ignores** | Fix alongside #17 deterministic IRI / upsert |
| ⚪ Open | [GH #71](https://github.com/MetaCoding-io/SemPKM/issues/71) | `app-sdk` | **POST /api/commands with empty batch still records an event** | Validate non-empty batch + unit test |
| ⚪ Open | `KNOWN-BACKEND-ERRORS` | `backend-rdf` | **Validation report persistence returns HTTP 415 Unsupported Media Type** | Open GH issue, fix Content-Type header + verify live |
| ⚪ Open | `KNOWN-BACKEND-ERRORS` | `backend-rdf` | **Obsidian import writes malformed xsd:dateTime literals (note title concatenated)** | Open GH issue, sanitize importer date parsing + test |
| ⚪ Open | [GH #68](https://github.com/MetaCoding-io/SemPKM/issues/68) | `setup-infra` | **Setup wizard refuses instance configuration on every fresh install** | Fix sentinel guard + add fresh-install E2E test |
| ⚪ Open | [GH #69](https://github.com/MetaCoding-io/SemPKM/issues/69) | `setup-infra` | **Basic PKM starter auto-installs seed data before setup wizard runs** | Defer starter seed until setup completes (pair with #68) |
| ⚪ Open | `Walkthrough QA` | `workspace-shell` | **Lint panel (#lint-content) does not auto-refresh on save via unified SSE eventBus** | Open GH issue, wire lint_panel.html to eventBus + E2E test |

### P1 — High-ROI UX, Research Workflow & QA Pass (11)

| Status | Ref | Lane | Item | Next Action |
|---|---|---|---|---|
| ⚪ Open | [GH #17](https://github.com/MetaCoding-io/SemPKM/issues/17) | `app-sdk` | **Deterministic identity for external writers (client-supplied IRI or object.upsert)** | Implement object.upsert / IRI param + API docs & tests |
| ⚪ Open | [GH #18](https://github.com/MetaCoding-io/SemPKM/issues/18) | `app-sdk` | **First-class object.delete / tombstone command in Command API** | Add object.delete handler + Command API docs & tests |
| ⚪ Open | `TOUR Sec 5, 7–21` | `docs-hygiene` | **Complete remaining 100 checks across 15 untested TOUR.md sections** | Run guided QA pass section-by-section & log any bugs |
| ⚪ Open | `Walkthrough + academic-workspace.md` | `research-pkm` | **Research Workflow v2: DOI/arXiv/PDF auto-import + split-pane Paper reader with inline Claim extraction** | Open GH issue & design slice (DOI lookup + split reader) |
| ⚪ Open | [GH #70](https://github.com/MetaCoding-io/SemPKM/issues/70) | `setup-infra` | **Setup wizard: Custom domain cannot express a namespace path** | Relax URL validation + update setup docs & test |
| ⚪ Open | [GH #72](https://github.com/MetaCoding-io/SemPKM/issues/72) | `setup-infra` | **Let users skip seed data when installing a Mental Model (UI + API)** | Add skip_seed toggle to API, admin UI, docs & E2E |
| ⚪ Open | `WORKSPACE-UI-POLISH + TOUR #18,#21,#22` | `shacl-forms` | **Create/Edit Object SHACL Form visual redesign** | Open GH issue, polish forms CSS/templates + E2E visual check |
| ⚪ Open | `WORKSPACE-UI-POLISH D.1,D.4,D.6 + TOUR #23` | `views-graph` | **Cards view density, Read view wrapping, Lucide editor toolbar & systemic borders** | Open GH issue, polish cards/read view + E2E |
| ⚪ Open | `TOUR #61, #62, #64 (Sec 5)` | `views-graph` | **Business Planning inline custom renderers on object read view & empty-state guidance** | Open GH issue, wire inline custom renderers + E2E |
| ⚪ Open | `WORKSPACE-UI-POLISH D.2 + TOUR #43` | `views-graph` | **Graph View legibility & structured Claims/Evidence debate layout** | Open GH issue, update graph.js Cytoscape styles & layouts + E2E |
| ⚪ Open | `WORKSPACE-UI-POLISH B & E` | `workspace-shell` | **Workspace shell density & accessibility pass** | Open GH issue, update _sidebar.html/workspace.css + E2E |

### P2 — Ready Branch Merges, Docs Drift & Repo Hygiene (12)

| Status | Ref | Lane | Item | Next Action |
|---|---|---|---|---|
| ⚪ Open | [GH #24](https://github.com/MetaCoding-io/SemPKM/issues/24) | `app-sdk` | **Relax app settings key pattern (allow underscores) & unify with model-manifest schema** | Relax regex + update schema tests |
| ⚪ Open | [GH #52 · linkml-assessment](https://github.com/MetaCoding-io/SemPKM/issues/52) | `backend-rdf` | **Review LinkML assessment & cherry-pick 4 backend validation/write-path bugs** | Review branch, renumber TOUR #66-69, open/fix bugs |
| ⚪ Open | [GH #61 · busy-wright-i7dsxj](https://github.com/MetaCoding-io/SemPKM/issues/61) | `backend-rdf` | **Review & merge Versioned Mental Model Migrations (~4,200 lines already written!)** | Test branch in worktree, verify strict CSP & E2E, merge to develop |
| ⚪ Open | `4 Branches to Delete` | `docs-hygiene` | **Delete 3 superseded branches + scrub-hazard branch (copy single research doc first)** | Extract single doc & delete 4 remote branches |
| ⚪ Open | `4 Small-Conflict Branches` | `docs-hygiene` | **Decide on 4 small-conflict branches (3D Graph, Onboarding Tours, Homepage Clipper, RepoLens)** | Triage keep/rebase vs discard |
| ⚪ Open | `7 Clean Docs Branches` | `docs-hygiene` | **Merge 7 clean docs/research branches (incl. 1,953-line SEMANTIC-AGENTS-EPIC.md)** | Fast-review & merge clean docs branches into develop |
| ⚪ Open | [GH #16](https://github.com/MetaCoding-io/SemPKM/issues/16) | `docs-hygiene` | **Docs drift: Command API auth/bulk/@slot/target_graph (ch.17) & VFS read-only claim (ch.23)** | Update guide chapters alongside #29 |
| ⚪ Open | [GH #29](https://github.com/MetaCoding-io/SemPKM/issues/29) | `docs-hygiene` | **Document Bearer / API-token auth for /api/commands, /api/commands/bulk & /api/sparql** | Update docs/guide/18-command-api.md & 19-sparql-endpoint.md |
| ⚪ Open | [GH #53 · prof-alignment.md](https://github.com/MetaCoding-io/SemPKM/issues/53) | `docs-hygiene` | **PROF 1.0 Mental Model research resolved — close issue or spawn small derived-export task** | Close #53 with research summary |
| ⚪ Open | `.gsd/QUEUE.md` | `docs-hygiene` | **Archive ~40 already-shipped M008–M056 entries in .gsd/QUEUE.md & .planning/todos/backlog.md** | Add archive banner / prune stale entries |
| ⚪ Open | `TOUR #56, #60` | `views-graph` | **Timeline bar detail panel (#56) & Map View geo seed data (#60)** | Open GH issue when scheduling Views polish |
| ⚪ Open | [GH #26](https://github.com/MetaCoding-io/SemPKM/issues/26) | `workspace-shell` | **Disambiguate "Federation" naming collision in UI & codebase** | Rename UI labels & update docs/guide/50-federation.md |

### P3 — Next Scheduled Milestones & Strategic Bets (13)

| Status | Ref | Lane | Item | Next Action |
|---|---|---|---|---|
| ⚪ Open | `SEMANTIC-AGENTS-EPIC-REVIEW` | `agents-ai` | **Semantic Agent Platform — Phase 0 Prerequisites + PROV-O Alignment** | Split Phase 0 platform prerequisites into GH issues |
| ⚪ Open | `.planning/todos/pending/` | `agents-ai` | **Build MCP Server for AI Agent access to SemPKM (stdio + SSE)** | Open GH issue & design MCP server transport |
| ⚪ Open | [GH #20](https://github.com/MetaCoding-io/SemPKM/issues/20) | `app-sdk` | **Server-side body content hash + conditional body.set (optimistic concurrency)** | Schedule in Command API v2 |
| ⚪ Open | [GH #21](https://github.com/MetaCoding-io/SemPKM/issues/21) | `app-sdk` | **Platform-rendered app settings UI + settings-changed lifecycle hook** | Schedule in App Platform v2 |
| ⚪ Open | [GH #38](https://github.com/MetaCoding-io/SemPKM/issues/38) | `backend-rdf` | **Experimental SPARQL-RL inference support** | Spike when revisiting inference perf |
| ⚪ Open | [GH #64 · ZETTEL-TREE-PRD](https://github.com/MetaCoding-io/SemPKM/issues/64) | `research-pkm` | **Zettel Tree Viewer: Folgezettel / train-of-thought renderer for Zettelkasten** | Schedule Phase 1 tree renderer from PRD |
| ⚪ Open | `WORKSPACE-UI-POLISH Part 2` | `research-pkm` | **PKM Table Stakes Part 2: Daily Notes, Transclusion, Unlinked Mentions, History Tab & Export** | Break into sub-issues when ready for next PKM wave |
| ⚪ Open | `docs/research/rss-reader-hypothesis-integration.md` | `research-pkm` | **Hypothes.is Web/PDF Annotation Integration** | Evaluate alongside Research Workflow v2 |
| ⚪ Open | `WORKSPACE-UI-POLISH D.7` | `shacl-forms` | **Click-to-edit object view (replace 3D flip card Read/Edit mode)** | Design RFC after SHACL form polish lands |
| ⚪ Open | [GH #19](https://github.com/MetaCoding-io/SemPKM/issues/19) | `vfs-sync` | **Pluggable or template-driven VFS mount strategies** | Schedule in VFS v3 |
| ⚪ Open | [GH #23](https://github.com/MetaCoding-io/SemPKM/issues/23) | `vfs-sync` | **Read-only marking and write authorization for VFS WebDAV PUT** | Schedule in VFS hardening pass |
| ⚪ Open | `QUEUE.md + newms.txt` | `views-graph` | **Block-Based Custom Multi-Object SHACL Forms & Widget Library** | Schedule after SHACL form redesign |
| ⚪ Open | `.planning/research/web-components-for-mental-models.md` | `views-graph` | **Web Components / Custom Renderers packaged inside Mental Models** | Future extensibility epic |

## TOUR.md Walkthrough Coverage

| Section | Done | Open | Progress |
|---|---:|---:|---:|
| Pre-flight | 0 | 4 | 0% |
| 1. Mental Model Management | 8 | 2 | 80% |
| 2. Object CRUD | 14 | 0 | 100% |
| 3. Workspace & Navigation | 14 | 0 | 100% |
| 4. Views & Data Browsing | 11 | 0 | 100% |
| 5. Business Planning Renderers | 1 | 6 | 14% |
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

> **Security warning:** Never merge `origin/claude/research-pkm-community-s0ziC` (contains pre-scrub `.env` secrets). Copy `docs/research/pkm-community-gap-analysis-2026.md` via `git show` only, then delete the remote branch.

| Bucket | Branch | Summary |
|---|---|---|
| **Review Code** | `claude/busy-wright-i7dsxj` | Versioned Mental Model migrations + rollback (~4,200 lines, tests, 2 guide chapters) — resolves GH #61. |
| **Review Code** | `claude/linkml-integration-assessment-b7vlrq` | LinkML assessment (GH #52) + 4 backend bugs added to TOUR.md (renumber #66-69 on merge). |
| **1-Hunk Conflict** | `claude/plan-3d-rdf-rendering-DHD6p` | 3D WebGL graph renderer (3d-force-graph); predates M050 view rework. |
| **1-Hunk Conflict** | `claude/readme-updates-screenshots-nxwphu` | Web Clipper + Capture extension section on homepage (docs/index.html). |
| **1-Hunk Conflict** | `claude/sempkm-onboarding-personas-p93rx4` | A Day in the Graph interactive persona tours (tutorials.js, E2E, 13 screenshots). |
| **1-Hunk Conflict** | `claude/tweet-photo-retrieval-d28uqw` | tools/repolens/ code-graph tool (~56k lines + pre-commit hook change). |
| **Clean Docs (7)** | `holons / notebook-sync / finance-ontologies / vfs-write-through / agents-review / semantic-agents-epic-v2 / dashboard-workflows` | 7 docs/research-only branches that merge cleanly as-is (includes 1,953-line SEMANTIC-AGENTS-EPIC.md). |
| **Delete (3)** | `milestone/M043 / user-conversion-strategy-NGB0C / gsd/quick/2-screenshots` | Superseded by shipped code on main — safe to delete after quick screenshot check. |
| **DO NOT MERGE** | `origin/claude/research-pkm-community-s0ziC` | Pre-scrub history containing committed .env secrets. Copy only docs/research/pkm-community-gap-analysis-2026.md via git show, then delete remote branch. |

## Workflow & Mandatory Definition of Done

1. **Dispatch:** Pick items in disjoint `lane`s, open a GitHub issue (just-in-time) if unfiled, label `status:in-progress`, and spin up an isolated worktree (`./scripts/worktree.py create <slug> --seed`).
2. **Docs Sync (Required):** Update applicable user guides (`docs/guide/*.md`), marketing/walkthrough docs, `CODEBASE.md`, and `TOUR.md` in the same branch.
3. **E2E & Regression Gate (Required):** Add/update `pytest` + Playwright E2E specs for new/changed behavior, run strict CSP + CSS token + E2E checks against the worktree stack (`source .env`).
4. **Closeout:** Merge `--no-ff` into `develop` (never `main`), tear down worktree (keeping local branch), close the GitHub issue with a structured summary (Changes, Docs Updated, Tests/E2E), then update `.planning/backlog.json` on `develop` and run `python3 scripts/render_backlog.py --sync-gh`.
