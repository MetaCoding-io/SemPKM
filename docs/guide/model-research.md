<!-- GENERATED FILE. Do not edit. Source: models/research/README.md. Regenerate with: python3 scripts/sync-model-docs.py -->
> **Bundled model documentation.** This page mirrors the `README.md` shipped inside the `research` Mental Model archive. The same text is available in the app under **Admin > Models > Research Workflow > Documentation** and at `/api/models/research/docs`. To change it, edit `models/research/README.md` and run `scripts/sync-model-docs.py`.

# Research Workflow

**Model ID:** `research` · **Namespace:** `urn:sempkm:model:research:` · **Prefix:** `res:`

The Research Workflow model supports academic and research knowledge management. It tracks
**Papers**, extracts **Claims**, links **Evidence**, constructs **Arguments**, and manages
**Research Questions** — all with confidence tracking and evidence quality assessment.
SHACL-AF rules surface unsupported and contested claims automatically.

## Types

### Paper

An academic paper or publication.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Title | string | ✓ | Full title of the paper |
| Authors | string | | Author names (comma-separated) |
| Year | gYear | | Publication year |
| Venue | string | | Journal, conference, or publication venue |
| DOI | URI | | Digital Object Identifier |
| Paper Type | enum | | `journal-article`, `conference-paper`, `preprint`, `book-chapter`, `thesis`, `report`, `other` |
| Date Added | date | | When the paper entered your library |
| Abstract | string | | Abstract or summary |
| Cites | → Paper | | Papers this paper references |
| Cited By | → Paper | | Papers that cite this paper (inverse) |
| Has Claims | → Claim | | Claims extracted from this paper |

### Claim

A specific assertion or proposition extracted from a paper, with a confidence level.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Statement | string | ✓ | The assertion text |
| Confidence | enum | | `established`, `supported`, `contested`, `speculative`, `refuted` |
| Rationale | string | | Justification for the confidence assessment |
| Date Added | date | | When the claim was recorded |
| Extracted From | → Paper | | The paper this claim came from |
| Corroborates | → Claim | | Claims that say the same thing from different sources |
| Contradicts | → Claim | | Claims that oppose this one |
| Depends On | → Claim | | Claims this one logically depends on |
| Supported By | → Evidence | | Evidence that supports this claim |
| Refuted By | → Evidence | | Evidence that refutes this claim |
| Addressed By | → Argument | | Arguments that incorporate this claim |

### Evidence

Empirical data, experimental results, or observations that support or refute claims.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Description | string | ✓ | What this evidence shows |
| Evidence Type | enum | | `empirical-data`, `statistical-finding`, `case-study`, `expert-opinion`, `logical-argument`, `observation`, `quote` |
| Source | string | | Citation or reference (e.g., "Table 3, p. 42") |
| Methodology | string | | Research methodology used |
| Strength | enum | | `strong`, `moderate`, `weak`, `anecdotal`, `preliminary` |
| Date Added | date | | When the evidence was recorded |
| Supports | → Claim | | Claims this evidence supports |
| Refutes | → Claim | | Claims this evidence refutes |
| From Paper | → Paper | | The paper this evidence originates from |

### ResearchQuestion

An open question driving your investigation.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Question | string | ✓ | The research question text |
| Status | enum | | `open`, `partially-answered`, `answered`, `abandoned` |
| Context | string | | Background or motivation |
| Significance | string | | Why this question matters |
| Date Added | date | | When the question was posed |
| Has Arguments | → Argument | | Arguments that address this question |

### Argument

A structured reasoning unit that synthesizes claims and evidence to address a research question.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Thesis | string | ✓ | The central thesis |
| Argument Type | enum | | `literature-review`, `position-paper`, `analysis`, `synthesis`, `rebuttal` |
| Summary | string | | Brief summary of the reasoning |
| Date Added | date | | When the argument was drafted |
| Addresses | → ResearchQuestion | | The research question being answered |
| Uses Claims | → Claim | | Claims used as premises |
| Uses Evidence | → Evidence | | Evidence incorporated in the argument |

### Author

A researcher or scholar who authors papers, optionally identified by an ORCID URI.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Name | string | ✓ | Full name of the author |
| ORCID | string | | Canonical ORCID URI (`orcid:0000-0002-1825-0097`) |
| Affiliation | string | | Institutional affiliation |
| Authored Papers | → Paper | | Papers authored by this researcher (`res:authored`) |

### Annotation (`oa:Annotation`)

A W3C Web Annotation (highlight, note, or comment) synced from Hypothes.is.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Title | string | ✓ | Short summary label for the annotation |
| Comment | string | | Annotation note or commentary (`oa:bodyValue`) |
| Target URI | URI | | Canonical URL or DOI URI (`res:targetUri`) |
| Hypothes.is ID | string | | Unique Hypothes.is ID (`sempkm:hypothesisId`) for idempotent sync |
| Group | string | | Hypothes.is group identifier (`res:hypothesisGroup`) |
| Author | string | | Hypothes.is account URI (`dcterms:creator`) |
| Tags | string | | Tags (`bpkm:tags`) |
| Created | dateTime | | Annotation creation timestamp (`dcterms:created`) |
| Motivation | IRI | | `oa:highlighting` or `oa:commenting` (`oa:motivatedBy`) |
| Target Selector | IRI | | Links to `oa:SpecificResource` with `oa:TextQuoteSelector` (`exact`/`prefix`/`suffix`) and `oa:TextPositionSelector` (`start`/`end`) |
| Annotated Resource | IRI | | Auto-linked `res:Paper`, `zk:Source`, or `schema:Article` (`res:annotatedResource`) |
| Promoted Claim | → Claim | | Claim promoted from this annotation (`res:promotedClaim`) |
| Promoted Evidence | → Evidence | | Evidence promoted from this annotation (`res:promotedEvidence`) |

## Evidence tracking

Each Claim can accumulate multiple Evidence objects. Evidence has both a **type** (what kind of
data it is) and a **strength** (how compelling it is). Evidence links to claims via `supports`
(confirming) or `refutes` (challenging). When a claim has both supporting and refuting evidence,
the rules flag it as contested.

## Paper Auto-Import & Split-Pane Paper Reader

SemPKM provides built-in Research Workflow tooling in the Workspace for ingesting papers and
extracting structured claims directly while reading:

- **Import Paper (DOI / arXiv / PDF):** Open via `Alt+K` → **Import Paper (DOI / arXiv / PDF)** or
  the **Import Paper** button in the Explorer header. Enter a DOI (`10.xxxx/...` or `https://doi.org/...`),
  an arXiv ID/URL (`2301.07041` or `https://arxiv.org/abs/...`), or upload a `.pdf` file. SemPKM
  fetches bibliographic metadata from Crossref/arXiv (when reachable) or extracts metadata and
  readable text deterministically from the uploaded PDF, lets you review/adjust fields (including
  offline Crossref JSON / arXiv Atom XML fallback), and creates an event-sourced `res:Paper` object.
- **Split-Pane Paper Reader:** Open any `res:Paper` object and click **Paper Reader** in the toolbar
  (or the inline **Open Paper Reader** banner) to switch to a side-by-side reading and extraction view:
  - **Left pane:** Displays paper metadata, DOI/URL link, abstract, rendered Markdown/extracted text,
    and an inline **PDF** preview tab when a PDF was uploaded. Highlight text and click **Use Selection as Quote**
    to copy passages into the extraction form.
  - **Right pane:** Provides **Extract Claim** (`res:Claim` linked via `res:extractedFrom` with
    `res:confidence`, optional `res:rationale`, and optional attached quote `res:Evidence`) and
    **Add Evidence** (`res:Evidence` with `supports` / `refutes` polarity, `res:strength`,
    `res:evidenceType`, quote/source excerpt, linked via `res:supports`/`res:refutes` and
    `res:fromPaper`) alongside a live list of extracted claims and evidence, plus an **Annotations**
    tab displaying synced Hypothes.is highlights (`oa:Annotation`) with one-click **Promote to Claim**
    and **Promote to Evidence** actions.

## Hypothes.is Web & PDF Annotation Sync

Configure your per-user Hypothes.is API token, username, optional group, and SSRF-validated API base URL
under **Settings → Hypothes.is** (or `/api/hypothesis/config`). Triggering a sync (`POST /api/hypothesis/sync`
or **Sync Annotations Now**) incrementally paginates `/api/search?sort=updated&order=desc`, deduplicates
via `sempkm:hypothesisId` and deterministic `object.upsert` IRIs, stores W3C Web Annotation triples
(`oa:Annotation`, `oa:SpecificResource`, `oa:TextQuoteSelector` `exact`/`prefix`/`suffix`,
`oa:TextPositionSelector` `start`/`end`, `bpkm:tags`, `res:targetUri`), and auto-links annotations whose
URL/DOI/arXiv identifier matches existing `res:Paper`, `zk:Source`, or `schema:Article` objects.

## Academic Workspace v3 (BibTeX/Zotero, Literature Matrix, Citation Network & Draft-from-Graph)

- **Bibliographic Import & Export (`POST /browser/research/import-bib`, `GET /browser/research/export-bib`):**
  Import BibTeX (`.bib`), CSL-JSON, or Zotero JSON payloads into `res:Paper` and `res:Author` objects with `dcterms:identifier`, DOI normalization, `orcid:` URI normalization, and deduplication by DOI or citation key. Export your library as BibTeX (`?format=bibtex`), CSL-JSON (`?format=csl-json`), or RIS (`?format=ris`).
- **Nanopublication Export (`GET /browser/research/nanopub/{claim_iri}`):**
  Export any `res:Claim` as a W3C Nanopublication with assertion, provenance, and publication-info named graphs in TriG (`?format=trig`) or JSON-LD (`?format=json-ld`) with ORCID attribution.
- **Literature Matrix (`GET /browser/research/literature-matrix`):**
  Interactive htmx tabular view comparing Papers × Research Questions, Claims, Methodologies, and Evidence Strength with automated gap highlighting and CSV/Markdown export.
- **Citation Network & Learning Metrics (`GET /browser/research/citation-network`):**
  Directed graph of `cito:cites` / `res:cites`, `res:supports`, and `res:refutes` links alongside non-gamified learning metrics (*papers annotated but not integrated*, *claims with weak or contested evidence*).
- **Draft-from-Graph (`GET/POST /browser/research/draft-from-graph`):**
  Synthesize structured academic outlines and drafts with inline citations and bibliography from Research Questions, Claims, and Evidence in Markdown, LaTeX (`\section`, `\cite{...}`, `\bibliography`), or Quarto (`.qmd`).

## Relationships

```
Paper ──cites──▸ Paper (inverse: citedBy)
Paper ──hasClaim──▸ Claim (inverse: extractedFrom)
Claim ──corroborates──▸ Claim
Claim ──contradicts──▸ Claim
Claim ──dependsOn──▸ Claim
Evidence ──supports──▸ Claim (inverse: supportedBy)
Evidence ──refutes──▸ Claim (inverse: refutedBy)
Evidence ──fromPaper──▸ Paper
Argument ──addresses──▸ ResearchQuestion (inverse: hasArgument)
Argument ──usesClaim──▸ Claim (inverse: addressedBy)
Argument ──usesEvidence──▸ Evidence
```

## Views and saved queries

Table views for every type, plus the **Evidence Map** graph on Claims. Saved queries:

| Query | Description |
|-------|-------------|
| Unsupported Claims | Claims with no linked evidence |
| Contested Claims | Claims with both supporting and refuting evidence |
| Research Gaps | Open research questions with no arguments |
| Orphan Evidence | Evidence not linked to any claim |
| High Confidence Claims | Claims marked as `established` or `supported` |
| Citation Network | Graph of paper-to-paper citation links |
| All Papers with Claim Counts | Paper table with count of extracted claims |
| Evidence Map | Graph of claims and their evidence connections |
| Synced Hypothes.is Annotations | Synced `oa:Annotation` objects with linked resources and promotion status |

## Validation rules

| Rule | Severity | Message |
|------|----------|---------|
| Unsupported claim | Warning | "Claim marked as {confidence} but has no supporting evidence." |
| Contested claim | Info | "This claim has conflicting evidence — review the argument." |
| Orphan evidence | Warning | "This evidence isn't linked to any claim." |
| Unanswered question | Info | "This research question has no arguments yet." |
| Claim without rationale | Info | "Claim has no rationale. Consider explaining why you believe this." |

## Installation

Go to **Admin > Models**, pick **Research Workflow** from the bundled catalog (or enter the path
`/app/models/research`) and click **Install**. The five types appear in the Explorer sidebar;
seed data includes an unsupported claim so the warning rule has something to flag.

## Recommended dashboards

Use a **sidebar-main** layout:

- **Sidebar:** embed the "Unsupported Claims" saved query — claims that need evidence are your highest-priority research gap.
- **Main:** embed the Evidence Map graph view to see how evidence connects to claims.

For a deeper overview, create a **grid-2x2** dashboard: Unsupported Claims (top-left), Contested
Claims (top-right), Research Gaps (bottom-left), and High Confidence Claims (bottom-right).

---

**Back:** [Chapter 11: Mental Model Catalog](11-mental-model-catalog.md)
