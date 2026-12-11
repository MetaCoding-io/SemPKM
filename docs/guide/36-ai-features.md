# Chapter 36: AI Features

SemPKM integrates AI capabilities in five places:

- **Hybrid Vector + SPARQL GraphRAG (`/api/rag/ask`, `/api/ask`)** — Answer natural-language questions grounded in your knowledge graph using 3-leg retrieval (vector similarity over `entity_embeddings`, Lucene FTS, and 1-hop SPARQL neighborhood expansion) fused with Reciprocal Rank Fusion (`k = 60`).
- **CodeMirror 6 Tier 2 AI `/` Slash Commands** — Invoke `/ask`, `/summarize`, `/suggest-links`, and `/extract` directly inside the Markdown editor with zero inline-handler CSP overhead.
- **Proactive Knowledge Gardening Panel** — Surfaces pending `link`, `tag`, and `revisit` suggestions in the right-hand **Details > GARDENING** section when viewing an object, committing approved changes through the event-sourced command pipeline.
- **Browser Extension AI Insights** — Analyze web pages as you browse to detect claims, match them against your existing knowledge graph, suggest new relationships, and generate personalized summaries that highlight what is new versus what you already know.
- **Spatial Canvas AI Convo Notes** — Run streaming, context-aware Markdown conversations directly on a [Spatial Canvas](28-spatial-canvas.md), visually wiring RDF objects and drafts into the prompt and automatically synthesizing structured follow-up cards onto the board.
- **MCP Server (`stdio`, Streamable HTTP, & SSE)** — Expose typed knowledge graph tools (`list_types`, `get_type_shape`, `search_objects`, `get_object`, `traverse_neighbors`, read-only `sparql_query`, `create_object`, `patch_object`, `set_body`, `create_edge`, `get_lint_results`, `trigger_validation`) to external AI agents such as Claude Desktop, Claude Code, Codex, Cursor, and Antigravity. See [Chapter 51: MCP Server](51-mcp-server.md).

By the end of this chapter you will understand how claim detection, graph matching, relationship suggestions, personalized summaries, and Spatial Canvas AI Convo Notes work together with your configured LLM provider.

---

## Prerequisites

Before using AI features, make sure you have:

1. **LLM configuration.** Navigate to **Admin > Settings > LLM Configuration** and provide:
   - `api_base_url` — the base URL of your OpenAI-compatible LLM provider (e.g., `https://api.openai.com/v1`)
   - `api_key` — your API key for the provider
   - `default_model` — the model identifier to use (e.g., `gpt-4o`)

   Without LLM configuration, the AI Insights section will display a message: *"AI features require LLM configuration."*

2. **Research Workflow model (recommended).** Graph matching works with any Mental Model, but installing the Research Workflow model enables richer results — particularly claim-to-claim matching with confidence-based contradiction detection and research question gap analysis. Install it via **Admin > Mental Models**. See [Chapter 10: Managing Mental Models](10-managing-mental-models.md).

3. **Browser extension installed and connected.** The AI features are accessed through the extension sidebar. See [Chapter 34: Browser Extension](34-browser-extension.md) for installation and connection instructions.

---

## Claim Detection

Claim detection extracts testable assertions from the text content of the web page you are currently viewing. The LLM analyzes the page and returns structured claims — specific statements that could be verified, challenged, or built upon.

### How it works

1. The extension extracts the visible text content from the current page (up to 8,000 characters)
2. The text is sent to your configured LLM via the `POST /api/ai/detect-claims` endpoint
3. The LLM returns a list of claims, each with a confidence level and type classification
4. Claims appear in the **Claims** section of the AI Insights panel

### Confidence levels

Each claim is assigned a confidence level indicating how well-established the assertion is:

| Level | Description | Badge color |
|-------|-------------|-------------|
| **Established** | Widely accepted, well-supported by evidence | Green |
| **Likely** | Supported by evidence but not universally accepted | Blue |
| **Possible** | Plausible but lacking strong evidence | Amber |
| **Speculative** | Preliminary or hypothetical, needs investigation | Gray |

### Claim types

Each claim is also classified by type:

| Type | Description |
|------|-------------|
| **Factual** | A statement of fact that can be directly verified |
| **Statistical** | A claim involving numbers, percentages, or quantitative data |
| **Analytical** | An interpretation or analysis of underlying data |
| **Predictive** | A forward-looking statement about expected outcomes |
| **Causal** | A claim asserting a cause-and-effect relationship |

### Accessing AI Insights

Open the browser extension sidebar by pressing **Alt+K** (or clicking the extension icon), then scroll to the **AI Insights** section. Claims begin loading automatically when the sidebar opens on a page with extractable text content.

---

## Graph Matching

After claims are detected, each claim is automatically matched against existing objects in your knowledge graph using full-text search. This helps you see how new information on the page relates to what you already know.

### Match indicators

Each match includes an indicator describing the relationship between the detected claim and your existing knowledge:

| Indicator | Meaning | Badge color |
|-----------|---------|-------------|
| **Corroborates** | Your existing object agrees with the detected claim | Green |
| **Contradicts** | Your existing object disagrees with the detected claim, based on confidence comparison | Red |
| **Contested** | Mixed evidence — some supporting, some refuting | Amber |
| **Related** | Same topic area, but no directional agreement or disagreement | Gray |

Contradiction detection is bidirectional: if an established existing claim is matched against a speculative page claim, or vice versa, both cases register as a contradiction.

### Match limits

Each claim returns up to **5 matches**, sorted by full-text search relevance score. This cap keeps the results focused on the most relevant connections.

### Research question gap detection

If you have the Research Workflow model installed, graph matching also detects **open research questions** related to the page's topics that lack linked evidence. These appear as highlighted gap cards, helping you identify where the page content might address questions you've been investigating.

Research gap detection requires at least 2 meaningful keyword overlaps between the page content and an open research question (common stop words are filtered out).

---

## Relationship Suggestions

Relationship suggestions help you connect the current page to objects in your knowledge graph. Unlike graph matching (which compares detected claims), suggestions are generated using URL matching and keyword overlap — no LLM is required for this step.

### How suggestions are generated

1. **URL matching:** If objects in your graph reference the current page's URL (via `schema:url` properties), they appear as suggestions
2. **Keyword matching:** The page title and key terms are matched against existing objects using full-text search
3. Results are deduplicated by IRI and capped at 10 suggestions

### Suggestion types

Each suggestion includes a recommended relationship type:

| Type | Action when accepted |
|------|---------------------|
| **Link** | Creates a `schema:url` edge linking the existing object to the current page URL |
| **Evidence** | Creates a new Evidence object from the page content, then creates an edge connecting it to the existing object |
| **Supports** | Creates a `res:supports` edge between the objects |
| **Contradicts** | Creates a `res:refutes` edge between the objects |

### Accept and Dismiss

- **Accept:** Click the **Accept** button to create the suggested relationship. This immediately creates the edge (and any intermediate objects) in your knowledge graph. The button is replaced with a "✓ Accepted" badge on success.

- **Dismiss:** Click the **Dismiss** button to hide the suggestion for this URL. Dismissed suggestions are persisted in browser storage (`chrome.storage.local`) and filtered out on subsequent visits to the same page. Dismissals are per-URL, not global.

---

## Personalized Summaries

The LLM generates a summary of the current page that incorporates context from your existing knowledge graph. Rather than a generic summary, this personalized version highlights:

- What information on the page is **new** relative to your existing knowledge
- What information **overlaps** with objects you already have
- How the page content **connects** to your existing research or notes

The summary appears in the **Summary** section at the bottom of the AI Insights panel after all other sections have loaded.

---

## Progressive Loading

The AI Insights panel uses a progressive loading pattern — each section renders independently as its API call completes, rather than waiting for all results before showing anything.

The loading sequence is:

1. **Claims** appear first (single LLM call, typically fastest)
2. **Matches** appear next (graph search against detected claims)
3. **Suggestions** appear next (URL + keyword matching, no LLM needed)
4. **Summary** appears last (LLM call with full graph context, typically slowest)

Each section shows a loading indicator until its data arrives. If any individual step fails, the remaining steps still attempt to load — you may see partial results (e.g., claims without matches if the graph search encounters an error).

---

## Spatial Canvas AI Convo Notes

Inside the [Spatial Canvas](28-spatial-canvas.md), **AI Convo Notes** let you hold multi-turn Markdown conversations anchored directly to the visual context on your board — no browser extension required.

![AI Convo Note with Visual Context Wiring, streamed synthesis, and spawned draft cards](images/25-spatial-canvas-ai-convo.png)

### Creating an AI Convo Note & Visual Context Wiring

Create an AI Convo Note by clicking **`AI Convo`** (`✨`) in the Spatial Canvas toolbar or typing **`/convo`** in the canvas Slash Palette.

Instead of copying and pasting text into a chat window, attach knowledge graph context visually with **Visual Context Wiring**:

- Click **`+ Wire`** in the card's context bar to pick any eligible card currently on the canvas.
- Drag a **magnetic port** from any card (RDF object, Ephemeral Draft, Sticky Note, or another AI Convo Note) onto the AI Convo card.
- Drag an object directly from the **Explorer sidebar** onto the AI Convo card to place it nearby and wire it in one step.

Wired sources connect via dotted **`context wire`** edges and appear as removable pills (`×`) in the card's context bar. Click the scope button in the context bar (or flip the card with **`F`**) to switch between three context modes:

| Context Scope | Context Sent to the Model |
|---------------|---------------------------|
| **Wired (`Wired (N)`)** | Only cards explicitly wired into this AI Convo Note (default) |
| **Canvas (`Canvas`)** | All non-embed cards currently placed on the canvas |
| **Isolated (`Isolated`)** | Only your prompt and this card's conversation history |

### `LLMConfigService` Integration & Heuristic Fallback

AI Convo turns stream over `POST /api/canvas/convo/turn` as typed Server-Sent Events (`markdown_delta`, `canvas_op`, `done`):

- **Configured LLM provider:** SemPKM reads your OpenAI-compatible provider settings (`api_base_url`, decrypted `api_key`, `default_model`) via `LLMConfigService` — the same settings configured under **Admin > Settings > LLM Configuration** — and streams chat completion tokens straight into the card's growing Markdown thread.
- **Graceful heuristic fallback:** If no `api_base_url` is configured yet, `POST /api/canvas/convo/turn` never fails with an error. Instead, it degrades cleanly to a deterministic local synthesis (`heuristic-fallback`) that summarizes your prompt and wired cards, reminds you where to configure an LLM, and (when **✦ Spawn Nodes** is enabled) still emits starter follow-up cards so you can keep mapping ideas immediately.

### `<canvas_ops>` Spatial Card Synthesis

When the **✦ Spawn Nodes** toggle is enabled (on by default), SemPKM instructs the assistant that it may append a structured JSON block wrapped in `<canvas_ops>...</canvas_ops>` at the end of its response:

1. An incremental streaming parser strips `<canvas_ops>...</canvas_ops>` cleanly across chunk boundaries so raw XML/JSON never leaks into visible Markdown prose.
2. Each block is validated and sanitized on the server (`spawn_cluster` operation, capped at 8 `mindmap`/`sticky` nodes and 16 edges).
3. The server emits a typed `canvas_op` SSE event, and the canvas materializes the synthesized draft cards in a collision-free column to the right of the AI Convo Note, linked by dashed `synthesized` edges.

### Branching & Promoting Threads

- **Branch (`Branch ↗`):** Forks a child AI Convo Note to the right seeded with a summary quote from the parent, inheriting all upstream context wires plus a new wire from the parent thread.
- **Promote to RDF:** Click **`↑ Promote`** in the card header (or flip the card with **`F`** and click **`↑ Promote Thread to RDF Note`**) to promote the conversation thread into a permanent RDF object via the standard Promote popover, with pre-suggested links to any wired RDF objects.

For full Spatial Canvas controls and workflows, see [Chapter 28: Spatial Canvas](28-spatial-canvas.md#ai-convo-notes--visual-context-wiring).

---

## Troubleshooting

### "AI features require LLM configuration"

This message appears in the AI Insights section when no LLM provider is configured. To resolve:

1. Navigate to **Admin > Settings > LLM Configuration**
2. Enter your LLM provider's `api_base_url`, `api_key`, and `default_model`
3. Save the configuration
4. Reload the page in your browser — the AI Insights section should now show a loading state instead of the configuration message

### No graph matches appearing

If claims are detected but no matches appear:

- **Research Workflow model not installed:** Without this model, claim-type objects won't exist in your graph for matching. Install it via **Admin > Mental Models**.
- **No overlapping content:** Graph matching uses full-text search — if the detected claim keywords don't overlap with any existing object content, no matches will be found. Try adding more objects to your knowledge graph on the claim's topic area.
- **Empty knowledge graph:** Matches require existing objects to compare against. A newly created instance with no objects will return zero matches.

### Slow AI responses

AI feature latency depends on several factors:

- **LLM provider speed:** Cloud providers vary in response time; local models may be slower but more private
- **First call latency:** Some providers take longer on the first request while loading the model into memory
- **Page content length:** Longer pages produce more text for the LLM to analyze, increasing processing time
- **Graph size:** Larger knowledge graphs take longer for full-text search matching

The progressive loading pattern ensures you see early results (claims) while slower operations (summary) are still processing.

### Claims not relevant

Claim extraction quality varies by page content:

- **Best results:** Article-style pages with clear assertions, research papers, blog posts with specific claims
- **Weaker results:** Navigation-heavy pages, image galleries, pages with minimal text content, heavily formatted marketing copy
- **No results:** Pages with very little extractable text, or content that consists entirely of questions or instructions rather than assertions

The LLM assigns confidence levels and types as best it can, but these are AI-generated assessments and should be treated as starting points for your own evaluation.

---

## Recorded `LLMActivity` Layer (`/api/ai/activities`)

For durable agent workflows that must validate structured LLM outputs and
replay deterministically on resume without re-calling the model, SemPKM provides
the recorded `LLMActivity` ledger (`llm_activities` in SQLite):

| Endpoint | Purpose |
|---|---|
| `POST /api/ai/activities/execute` (alias `POST /api/ai/activities`) | Execute a schema-constrained LLM step (or replay immediately if `(run_id, activity_key)` is already recorded) |
| `POST /api/ai/activities/replay` | Deterministically replay a recorded activity by `(run_id, activity_key)` or `activity_id` without contacting the LLM (`404` if missing, `409` on strict hash mismatch) |
| `GET /api/ai/activities` | List recorded activities (filterable by `run_id`, `activity_key`, `status`, `model_id`) |
| `GET /api/ai/activities/{id}` | Inspect prompt/system/schema SHA-256 hashes, secret-redacted prompt payload, token/latency metrics, repair rounds, output JSON, and dual-linked `prov:Activity` metadata |

### Schema Validation, Bounded Repair & Deterministic Replay

- **JSON Schema Enforcement & Repair Loop:** Callers supply a JSON Schema
  (`response_schema`) and `max_repair_rounds` (default `2`). Invalid JSON or
  schema validation errors are fed back to the model up to `max_repair_rounds`
  times. If validation still fails, SemPKM records `status: "refused"` with a
  structured refusal payload (`{"refused": true, "validation_errors": [...]}`).
- **Secret Redaction & Metering:** Bearer tokens, `spkm_agent_*` tokens, `sk-*`
  API keys, and caller-supplied `redact_terms` are scrubbed before storing
  `redacted_prompt_json`, alongside `input_tokens`, `output_tokens`, and `latency_ms`.
- **Dual-Linked Provenance & Replay:** Every executed activity records a
  corresponding `prov:Activity` in `urn:sempkm:ops-log` (`prov_activity_iri`),
  and subsequent runs sharing `(run_id, activity_key)` return the persisted
  output (`replayed: true`) without issuing another LLM request.

---

## Hybrid GraphRAG, Tier 2 `/` Slash Commands & Proactive Gardening

### Incremental Entity-Context Embeddings (`EventOutbox`)

SemPKM maintains an incremental `entity_embeddings` index in SQLite updated automatically by the `rag_entity_indexer` `EventOutbox` consumer (or on demand via `POST /api/rag/index`):

- Each entity context document combines the object's title, RDF type label, literal properties, 1-hop outbound edges, and Markdown body.
- When an OpenAI-compatible `/v1/embeddings` or Ollama `/api/embed` endpoint is configured, SemPKM uses it; otherwise it uses the built-in deterministic `local-hash-256` embedder so offline and air-gapped workspaces work out of the box.

### Hybrid 3-Leg RRF Retrieval (`POST /api/rag/ask` & `POST /api/ask`)

Questions are answered by combining three retrieval legs with **Reciprocal Rank Fusion (`k = 60`)**:

1. Cosine similarity over `entity_embeddings`
2. Keyword/Lucene FTS via `SearchService`
3. 1-hop SPARQL graph neighborhood expansion around top hits

When an LLM is configured via `LLMConfigService`, it synthesizes a grounded answer with `[[IRI|Label]]` citations; otherwise SemPKM generates a deterministic extractive citation summary with the same structured citations and 1-hop triples.

### CodeMirror 6 Tier 2 `/` Slash Commands

Type `/` at the start of a line or after whitespace in the object Markdown editor to access four AI commands alongside Tier 1 commands:

| Command | Action |
|---------|--------|
| `/ask` | Opens an inline prompt popover, queries `POST /api/rag/ask`, and inserts the grounded answer with `[[IRI\|Label]]` citations at the cursor |
| `/summarize` | Summarizes the current note into a `> [!NOTE] Summary` callout block via `POST /api/rag/summarize` |
| `/suggest-links` | Queries `GET /api/rag/neighbors` for semantic and graph neighbors and inserts the selected `[[IRI\|Title]]` wikilink |
| `/extract` | Extracts candidate claims, tasks, and links via `POST /api/rag/extract` as a reviewable checklist and commits accepted items strictly through `POST /api/commands` |

### Proactive Knowledge Gardening (`GARDENING` Panel)

When an object tab is active, SemPKM mounts the **GARDENING** section inside the right-hand Details pane (`#right-pane-dynamic`):

- **Scan (`POST /api/rag/gardening/scan`):** Detects missing semantic `link` edges, neighbor `tag` propagation opportunities, and isolated `revisit` notes.
- **One-click Approve (`POST /api/rag/gardening/{id}/approve`):** Executes `edge.create` or `object.patch` through SemPKM's event-sourced command handlers and enqueues SHACL validation.
- **Dismiss (`POST /api/rag/gardening/{id}/dismiss`):** Marks the suggestion dismissed so it does not resurface.

---

## See Also

- [Chapter 28: Spatial Canvas](28-spatial-canvas.md) — AI Convo Notes, Visual Context Wiring, and `<canvas_ops>` synthesis
- [Chapter 51: MCP Server](51-mcp-server.md) — connect external AI agents via `stdio`, Streamable HTTP, or SSE
- [Chapter 10: Managing Mental Models](10-managing-mental-models.md) — install the Research Workflow model for richer graph matching
- [Chapter 34: Browser Extension](34-browser-extension.md) — extension installation and connection setup
- [Appendix A: Environment Variable Reference](appendix-a-environment-variables.md) — LLM configuration environment variables

---

**Previous:** [Chapter 35: Context Overlay](35-context-overlay.md) | **Next:** [Chapter 37: Linear Sync](37-linear-sync.md)
