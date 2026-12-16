# WebAssembly (Wasm) Opportunities & Architecture Assessment for SemPKM

> **Status:** Open for architectural review (`P2` research item in `.meta/backlog.json`)
> **Date:** 2026-12-16

**Bottom Line:** SemPKM is an **htmx + Jinja2 + RDF4J** server-rendered knowledge graph platform (`CODEBASE.md`). Rewriting its workspace UI in Wasm (e.g., Yew/Leptos or Pyodide) would be a net negative. Instead, WebAssembly offers **three transformative strategic wedges** for SemPKM:

1. **Unblocking Zero-Server Interactive Demos & Cryptographic Zero-Peek Cloud** (via **Oxigraph-Wasm** + **Tantivy/embedding Wasm** + **Argon2id/CRDT Wasm** in browser Web Workers),
2. **True Capability Sandboxing & Pod Density for Untrusted Apps / Model Renderers** on SemPKMCloud (via **Wasmtime + WASI 0.2 Component Model** on the backend), and
3. **Offloading Spatial Canvas v3.0 / Large-Graph Geometry & 500 MB Import Pre-Flight** off both the browser main thread and FastAPI pods.

---

## 1. Top 6 Highest-Leverage WebAssembly Opportunities (Ranked by Strategic ROI vs. Complexity)

| Rank | Opportunity | Runtime / Target | Strategic Unlock | Complexity | ROI |
|---:|---|---|---|---|---|
| **1** | **Browser RDF/SPARQL Engine (Oxigraph-Wasm)** | Browser Web Worker (`docs/` + Workspace) | Live writable `sempkm.metacoding.io` playground (no server/read-only wall) + foundation for Offline / Zero-Peek Cloud | Medium (Playground) / High (Full Offline) | **Very High** |
| **2** | **Sandboxed App & Model Renderer Runtime (Wasmtime / WASI 0.2)** | FastAPI Backend (`backend/app/apps/`) | Real capability isolation for 3rd-party apps & untrusted Mental Model renderers; slashes Cloud pod RAM | Medium–High | **Very High** |
| **3** | **Zero-Peek Local Search, Embeddings & Import Pre-Flight** | Browser Web Worker | Solves E2EE Cloud search/RAG blind spot (LuceneSail/`EntityEmbedding` can't read ciphertext); avoids 500 MB vault uploads | Medium (Import) / High (RAG) | **High** |
| **4** | **Spatial Canvas & Graph Compute Worker (Rust→Wasm)** | Browser Web Worker (`canvas/` & `graph.js`) | Moves `detect_canvas_structures` ($O(N^2)$), layout, obstacle-avoiding routing, & 1k+ card spatial indexing off main thread & server | Low–Medium | **High** |
| **5** | **Client-Side SHACL Core Validation & RDF Canonicalization** | Browser Worker / Shared Crate | Sub-10ms live form/editor lint without `CONSTRUCT`+`pyshacl` round-trips; deterministic hashing for E2EE/federation | Medium | **Medium–High** |
| **6** | **Zero-Peek E2EE Key Derivation & CRDT Sync Kernel** | Browser + `extension/` + `mobile/` | `Argon2id` + Markdown CRDT (`Loro`/`Automerge`) where WebCrypto falls short; keep AES-GCM/Ed25519 on WebCrypto | Medium–High | **Medium–High** |

---

### #1 — Browser-Side RDF / SPARQL Engine (Oxigraph-Wasm)
- **Grounded Problem Today:**
  - `docs/index.html` routes "Try Demo" to `https://demo.sempkm.app` (`docker-compose.demo.yml`), requiring an always-on JVM (`eclipse/rdf4j-workbench:5.0.1`, `-Xmx512m`) + FastAPI + nginx stack. Worse, `frontend/nginx.demo.conf` hard-blocks all mutations (`403`) and `docs/security-model.md` blocks `guest` from `/api/sparql`. Prospects cannot test creating objects, running SPARQL, or seeing Mental Model queries live.
  - On the Cloud side, `backend/app/auth/cloud_sso.py` (`GH #134`) provides *access* Zero-Peek (`cloud_sso_disabled`), **not cryptographic Zero-Peek**: RDF4J still holds plaintext triples on the Cloud pod.
- **How Wasm Fits:**
  - **Oxigraph** (Rust, MIT/Apache-2.0) compiles cleanly to Wasm (~1.2–1.8 MB gzipped) with full SPARQL 1.1 Query/Update, named graphs (`urn:sempkm:current`, `urn:sempkm:model:{id}:*`), and Turtle/JSON-LD/N-Triples parsing, persistable to **OPFS** or **IndexedDB**.
  - **Use Case A — Zero-Server Interactive Playground on `sempkm.metacoding.io`:** Load `models/basic-pkm/` or `models/research/` seed files directly in static `docs/` so visitors can run live SPARQL queries, mutate objects, and inspect the graph with zero backend cost and no `403` wall.
  - **Use Case B — Offline-First & Zero-Peek E2EE Cloud Query Layer:** The server stores only encrypted `urn:sempkm:event:{uuid}` snapshots/patches; the browser decrypts events, materializes `urn:sempkm:current` into Oxigraph-Wasm inside OPFS, and evaluates `scope_to_current_graph()` SPARQL locally.
- **Architecture Caveat:** Because SemPKM renders UI views via Jinja2/htmx on FastAPI (`backend/app/browser/`), Oxigraph-Wasm alone does not make the full htmx workspace serverless. For a static `sempkm.metacoding.io` playground, build a focused Graph + SPARQL + SHACL-Form playground shell rather than porting 50+ Jinja routes to JS.

---

### #2 — Sandboxed App Platform & Untrusted Model Renderers (Wasmtime + WASI 0.2 Component Model)
- **Grounded Problem Today:**
  - In `backend/app/apps/manager.py` and `backend/sdk/sempkm_app_sdk/`, every installed app spawns a **resident Python + Uvicorn subprocess** on `/tmp/sempkm-app-{app_id}.sock`. Even after `GH #131` deduplicated per-app venv disk usage (`<2 MB/app`), each idle process still holds **~40–80 MB RSS RAM**, taxing tenant pod cgroup-v2 `memory.max` limits (`backend/app/monitoring/resources.py`, `GH #133`).
  - **Security gap:** `manifest.yaml` `AppPermissions` (`commands`, `sparql.read`, `network`) are enforced **cooperatively inside the guest Python process** (`clients/http.py`, `clients/commands.py`). There is no OS/container jail around the subprocess; an untrusted third-party Python app could bypass `manifest.yaml`. That is why `GH #130` restricted installs strictly to `/app/apps`.
  - Similarly, `backend/app/models/validator.py` and `frontend/static/js/model-components.js` forbid untrusted Mental Models (`trust_level != "trusted"`) from shipping Web Component JS modules.
- **How Wasm Fits:**
  - Embed **Wasmtime (`wasmtime` Python bindings) with WASI 0.2 Component Model** as a second runtime tier (`runtime: wasm` in `AppManifestSchema` alongside existing `runtime: python`).
  - Define a typed **WIT interface** mirroring `AppProxy` (`handle_fragment`, `run_task`, `on_settings_changed`) and host-provided capabilities (`sempkm:host/commands`, `sempkm:host/sparql`, `sempkm:host/state`, `sempkm:host/http`).
  - **Hard Capability Isolation:** Zero filesystem, zero env vars, zero raw sockets. Outbound HTTP passes through host `wasi:http/outgoing-handler` where the host enforces `manifest.permissions.network` + `backend/app/security/ssrf.py::validate_outbound_url()`.
  - **Cloud Pod Density:** Wasmtime instantiates components in **~1–5 ms**, runs the task/fragment, and pools/drops the instance — eliminating idle 50 MB Uvicorn workers.
  - **Untrusted Mental Model Renderers:** Untrusted community models can ship a tiny pure `.wasm` renderer (`(object_json_ld) -> sanitized_html`) without ever granting arbitrary JS execution in the workspace DOM.
- **Keep Existing First-Party Python Apps As-Is:** Do not port `apps/*` to Wasm (`componentize-py` bundles ~35 MB CPython and breaks C-extension wheels). Use Wasmtime specifically to open a **safe third-party community App & Custom Renderer ecosystem**.

---

### #3 — Zero-Peek Local Search, Vector Embeddings & Import Pre-Flight (Browser Workers)
- **Grounded Problem Today:**
  - `SearchService` (`backend/app/services/search.py`) relies on server-side RDF4J **LuceneSail**, and `backend/app/rag/` persists plaintext `EntityEmbedding.context_text` and `vector_json` in server-side SQLite. In cryptographic Zero-Peek Cloud, the server cannot index encrypted literals.
  - `frontend/nginx.conf` raises `client_max_body_size 500m` for `/browser/import/upload` because `VaultScanner._do_scan()` (`backend/app/obsidian/scanner.py`) requires uploading the entire Obsidian ZIP to FastAPI just to scan Markdown frontmatter, `[[wikilinks]]`, `#tags`, and `xsd:dateTime` issues (`GH #78`).
- **How Wasm Fits:**
  - **Client-side Bulk Import Pre-Flight:** Run ZIP extraction, Markdown/YAML frontmatter linting, `xsd:dateTime` normalization, and Turtle/JSON-LD validation in a browser Web Worker before transmitting clean command batches (or E2EE payloads).
  - **Zero-Peek Hybrid GraphRAG (`rrf.py` in browser):** Pair **Tantivy-Wasm** (or SQLite-Wasm FTS5, ~1 MB gz) for BM25 full-text search + **ONNX Runtime Web (Wasm SIMD)** quantized embedder (cached in OPFS) + Oxigraph-Wasm 1-hop traversal, fused with RRF (`k=60`) inside a Worker.

---

### #4 — Spatial Canvas & Graph Compute Offloading in Web Workers (Rust→Wasm)
- **Grounded Problem Today:**
  - `canvas-lens.js` (`autoLayoutSubgraph`), `canvas-sources-ai.js` (`computeMacroClusters`), and `canvas-edges.js` run synchronously on the UI thread, while `backend/app/canvas/service.py` (`detect_canvas_structures`) runs $O(N^2)$ spatial clustering on FastAPI via `POST /api/canvas/{id}/structure-lens`.
- **How Wasm Fits:**
  - A compact Rust crate (~120–200 KB gz) in a Dedicated Web Worker over packed `Float64Array` bounds: **R-tree (`rstar`)** spatial indexing for 1,000–5,000+ cards, local `detect_canvas_structures`, obstacle-avoiding orthogonal elbow routing, and Sugiyama / stress-majorization layout.
- **Scope Boundary:** Keep DOM rendering (`canvas-nodes.js`) and `<150`-node drags in plain JS to avoid `postMessage` overhead on small boards.

---

### #5 — Client-Side SHACL Core Validation & RDF Canonicalization
- **Grounded Problem Today:** `ValidationService.validate()` (`backend/app/services/validation.py`) runs full-graph `CONSTRUCT` + `pyshacl` asynchronously per edit.
- **How Wasm Fits:** A Rust-Wasm SHACL Core evaluator validates local entity neighborhoods in **<10 ms** inside forms and offline/Zero-Peek editing, paired with **RDFC-1.0** canonicalization for deterministic event/approval/E2EE hashing across Python, browser, `extension/`, and `mobile/`. Keep full `pyshacl` + `SPARQL-RL` on the server for global SHACL-AF rules.

---

### #6 — Zero-Peek E2EE Key Derivation & CRDT Sync Kernel
- **Keep on native WebCrypto (`crypto.subtle`):** `AES-GCM`, `HKDF`, `SHA-256`, and `Ed25519` (hardware-accelerated, non-extractable keys).
- **Use Wasm for:** **`Argon2id`** (~40 KB Wasm) for passphrase vault-key wrapping (WebCrypto only has PBKDF2) and **`Loro` / `Automerge`** (~250–350 KB gz) for offline multi-device Markdown CRDT merges (`sempkm:body`) shared across Web, `extension/`, and `mobile/`.

---

## 2. Real Constraints & Gotchas in SemPKM

1. **Strict CSP (`'wasm-unsafe-eval'` vs `'unsafe-eval'`):**
   - Instantiating Wasm requires `'wasm-unsafe-eval'` in `script-src` — **not** `'unsafe-eval'` or `'unsafe-inline'` (`e2e/tests/62-csp-strict/strict-csp.spec.ts` remains strict).
   - Keep `STATIC_AUTH_CSP` (`backend/app/cloud_static.py`) locked to `script-src 'self'`; scope `'wasm-unsafe-eval'` only to `/browser/*` or playground routes, and block `.wasm` hosting on `/browser/attachments/` and `/app-static/`.
   - **Worker CSP catch:** Dedicated Workers govern their own CSP from the **worker `.js` response header**, not the parent HTML. `/assets/` in `frontend/nginx.conf` and `backend/app/cloud_static.py` currently emit no CSP header on static JS and omit `application/wasm` MIME / gzip rules.
2. **Avoid Wasm Threads (`SharedArrayBuffer`):** Requiring `COEP: require-corp` would break external `https:` images (`img-src 'self' data: https:` in `backend/app/middleware/csp.py`). Stick to **single-threaded Wasm in Dedicated Web Workers** (OPFS sync access works without COOP/COEP).
3. **Anti-Patterns:** Do not replace htmx/Jinja2 CRUD, do not ship Pyodide (10–25+ MB), do not port first-party Python apps, and keep **zero Wasm on initial workspace boot** (lazy-load via `frontend/build.js` + `lazy-loader.js`).

---

## 3. Recommended Phased Adoption Roadmap

- **Phase 1 (Quickest High-Impact Wins):**
  1. Add `.wasm` (`application/wasm`) + `.gz` + worker CSP plumbing to `frontend/build.js`, `frontend/nginx.conf`, `backend/app/cloud_static.py`, `backend/app/middleware/csp.py`, and `lazy-loader.js`.
  2. Ship a zero-server **Oxigraph-Wasm interactive playground** on `sempkm.metacoding.io` (`docs/`) pre-loaded with `basic-pkm` + `research` seeds.
  3. Add a browser **Import Pre-Flight Worker** for Obsidian ZIPs & Turtle/JSON-LD validation before upload.
- **Phase 2 (Cloud Density, Ecosystem & Canvas Scale):**
  1. Add `runtime: wasm` (**Wasmtime + WASI 0.2**) alongside Python in `backend/app/apps/` for untrusted community apps and untrusted Mental Model custom renderers.
  2. Offload Spatial Canvas `detect_canvas_structures`, layout, elbow routing, and `rstar` R-tree culling to a Rust-Wasm Worker.
- **Phase 3 (Cryptographic Zero-Peek Cloud Moat):**
  1. Evolve `cloud_sso.py` Zero-Peek to full E2EE: WebCrypto (`AES-GCM`/`Ed25519`) + Wasm (`Argon2id` + `RDFC-1.0` + CRDTs) syncing encrypted events into browser **Oxigraph-Wasm (OPFS)** + Wasm SHACL-Core + **Tantivy/ONNX-Wasm** hybrid GraphRAG.
