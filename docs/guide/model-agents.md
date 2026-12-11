<!-- GENERATED FILE. Do not edit. Source: models/agents/README.md. Regenerate with: python3 scripts/sync-model-docs.py -->
> **Bundled model documentation.** This page mirrors the `README.md` shipped inside the `agents` Mental Model archive. The same text is available in the app under **Admin > Models > Semantic Agents > Documentation** and at `/api/models/agents/docs`. To change it, edit `models/agents/README.md` and run `scripts/sync-model-docs.py`.

# Semantic Agents

**Model ID:** `agents` · **Namespace:** `urn:sempkm:model:agents:` · **Prefix:** `agents:`

The `agents` Mental Model defines the core semantic vocabulary for SemPKM's Epic A **Semantic Agent Platform** (Durable Governed Automation). It aligns agent identity, behavior definitions, durable executions, impasses, uncertainty signals, human approvals, and epistemically quarantined hypotheses with **W3C PROV-O** (`prov:Agent`, `prov:Activity`, `prov:Plan`, `prov:hadPlan`, `prov:actedOnBehalfOf`).

---

## Core Concepts

### `agents:Agent` *(subclass of `prov:Agent`)*
A persistent, addressable software agent principal acting on behalf of a human owner (`prov:actedOnBehalfOf`). Carries an explicit autonomy policy (`observe`, `propose`, `act-reversible`, `act`), status, and optional WebID or template identifier.

### `agents:BehaviorSpec` *(subclass of `prov:Plan`)*
A versioned, skolemised sequential Behavior Tree specification compiled to a validated Intermediate Representation (IR) with a deterministic SHA-256 `irHash` and pinned `handlerVersion`. Blank nodes (`_:...`) and `Parallel` nodes are forbidden in v1.

### `agents:BehaviorRun` *(subclass of `prov:Activity`)*
A durable execution of a `BehaviorSpec` pinned to its `irHash` and `handlerVersion` (`prov:hadPlan`). Follows the state machine:
`ready -> running -> {suspended, blocked, completed, failed, cancelled}`
with ancestor `Guard` / `Condition` / `BudgetGuard` re-evaluation on cursor resume and immediate operator kill-switch cancellation from any active or waiting state.

### `agents:NodeRun` *(subclass of `prov:Activity`)*
An individual control or recorded activity step inside a `BehaviorRun`. Activity outputs (`SparqlSelect`, `ConstructProposal`, `LLMInterpret`, `RequestApproval`, `SemPKMCommand`, `WriteHypothesis`) are recorded once and replayed deterministically on resume without re-executing side effects.

### `agents:Impasse`
A first-class diagnostic record emitted when a behavior cannot safely proceed (e.g., missing handler version, exhausted budget, failed ancestor guard, or ambiguous state), placing the run in `blocked` or `failed` with an inspectable reason.

### `agents:UncertaintySignal`
An explicit signal capturing epistemic or decision uncertainty, alternatives considered, evidence used, and a system-owned escalation route (`clarify`, `research`, `review`, `audit`, `policy`).

### `agents:Approval`
A durable approval request binding an immutable canonical command `payloadHash`, target-object `preconditionSequence` / `preconditionHash`, capability snapshot, and expiry before high-impact mutations can execute.

### `agents:Hypothesis`
An unconfirmed candidate claim produced by an agent. Hypotheses are written exclusively to the agent's **epistemic quarantine graph** (`urn:sempkm:agent:{agent_id}:hypotheses`) — never `urn:sempkm:current` — with explicit provenance (`prov:wasGeneratedBy`), confidence, and justification until explicitly promoted via `EventStore` or retracted.

---

## Governance Invariants

1. **Shadow Before Effect:** A `BehaviorSpec` version must complete at least one shadow run (recording `would_have_executed` proposals without mutating the graph) before live execution is permitted.
2. **Epistemic Quarantine:** Agent hypotheses never enter `urn:sempkm:current` or user search/views until explicitly promoted by an authorized principal.
3. **Graduated Autonomy:** Low-risk internal actions (`act-reversible`) execute with visible 1-click Undo via `EventStore` compensation, while high-impact actions require durable `Approval`.
4. **Kill Switch:** Operators can pause new admissions or immediately cancel all `running`, `suspended`, and `blocked` runs from **Agent Studio Home** (`/browser/agents`).

---

**Back:** [Chapter 11: Mental Model Catalog](11-mental-model-catalog.md)
