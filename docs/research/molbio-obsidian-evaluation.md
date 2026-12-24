# Cloning MolBio: Domain Depth vs. the Mental Model Architecture

**Research Date:** 2026-12-17
**Status:** Evaluation complete -- no implementation proposed, three platform gaps identified
**Question:** The Obsidian plugin [MolBio](https://community.obsidian.md/plugins/molbio) implements a molecular-biology workbench on top of Markdown notes and YAML frontmatter. Could SemPKM deliver the same product as a Mental Model, and what does the attempt tell us about the mission of being "a flexible knowledge app that adapts to specific domains via a Mental Model"?

---

## Source Provenance

Everything in Part 1 and Part 2 is **reported from MolBio's own published material**, not verified by installing or running the plugin:

| Source | Status |
|--------|--------|
| `https://community.obsidian.md/plugins/molbio` | Read |
| `https://raw.githubusercontent.com/jvogan/obsidian-molbio/HEAD/README.md` | Read |
| `https://raw.githubusercontent.com/jvogan/obsidian-molbio/HEAD/manifest.json` | Read |
| `https://github.com/jvogan/obsidian-molbio/tree/HEAD/src` | Read (file tree only) |
| `.../HEAD/docs/notebook-schema.md` | Read |
| `.../HEAD/docs/feature-index.md` | Read |
| `https://x.com/JacobMolBio/status/2133404549671170244` (announcing tweet) | **Failed -- HTTP 402.** Mirrors not attempted. |
| CHANGELOG, wiki, user-guide / quick-start / MCP / PRIVACY docs | Not fetched |

The tweet reportedly carries a demo video. If it shows interaction patterns the README does not describe, the Tier 2 / Tier 3 boundary in Part 5 could move. **No claim here rests on the tweet.**

Claims about SemPKM, by contrast, are **verified against the source tree** at commit-time of this document. Where a SemPKM claim is an inference rather than a code reading, it is marked *(inferred)*.

---

## Executive Summary

MolBio is an alpha-stage (v0.1.5, MIT, desktop-only, ~103 downloads) molecular-biology suite: roughly 150 commands spanning plasmid maps, restriction digests, Gibson/Golden Gate/Gateway cloning simulation, primer design, multiple sequence alignment, CRISPR guide finding, protein structure viewing, lab inventory, and an electronic lab notebook. Its own manifest describes the second half of the value proposition as: *"Keep your research notebook and inventory as plain Markdown notes that your AI agents can read and write."*

Three findings:

1. **MolBio has reinvented, in YAML string conventions, most of the semantic layer SemPKM already provides.** A stable `molbio_id` that survives renames is an IRI. `molbio-notebook-schema: molbio.notebook.v2` is a versioned model migration. `molbio-parent-notes` + `molbio-derived-from` + a `MolBio/Provenance/` folder is PROV-O plus an event store. The "Conflict dashboard" and "Index health" commands exist *because frontmatter has no validation layer* -- that is SHACL plus the background validation queue and lint stream. This is strong external validation of SemPKM's core bet.

2. **The split is clean and it is not 50/50.** The notebook / inventory / provenance / lineage half is a Mental Model that could be written in days and would be **structurally better than the original**. The sequence-compute and sequence-visualisation half is not a Mental Model at all -- it is a domain engine plus custom renderers, and it is the larger engineering investment by an order of magnitude.

3. **The adaptability mission has a visible ceiling, and it is not where one might expect.** A Mental Model can declare types, constraints, views, rules, dashboards, workflows, personas, docs, migrations, and -- if *trusted* -- frontend components. It cannot declare: a calculation, a file-format parser, a binary dependency, or an MCP tool. MolBio's most-loved features live precisely in those gaps. Three concrete platform gaps follow in Part 7.

**Verdict:** cloning MolBio's data layer is easy and SemPKM would do it better. Cloning its compute and visualisation layer is a product in its own right, and the Mental Model format is not where that work goes.

---

## Part 1 -- What MolBio Is

Identity: `molbio` v0.1.5 by Jacob Vogan ([jvogan/obsidian-molbio](https://github.com/jvogan/obsidian-molbio)), MIT, `minAppVersion` 1.12.7, `isDesktopOnly: true`, ~103 downloads, GitHub Sponsors funding. The README describes it as alpha and advises trying it in a new vault first.

Manifest description, verbatim:

> "Map plasmids, run digests, plan cloning, design primers, and align sequences in an open-source molecular biology workbench. Keep your research notebook and inventory as plain Markdown notes that your AI agents can read and write."

### Feature surface by area

**Maps and sequences.** Fenced code blocks `plasmid`, `sequence`, `protein` render maps inline. A `MolBio: Open: Molecular workbench` view has Map / Sequence / Cloning tabs plus a properties panel. The sequence view shows complement, six-frame translation, restriction sites, ORFs, a GC track and primer binding sites. IUPAC-aware find/replace, auto-annotation against a built-in library of fluorescent proteins / tags / promoters / markers / origins, user-extensible via `MolBio: Library: Custom annotations`. Whole-plasmid reverse complement (in place, or as a new note). Sequence-level undo/redo as distinct commands.

**Import / export.** GenBank, FASTA, Sanger AB1 traces, direct fetch from NCBI or Addgene, bulk inventory from CSV/XLSX. Exports: GenBank, PNG, SVG, feature table CSV; SnapGene `.dna` export marked experimental.

**Cloning.** Restriction digest over 207 of 212 built-in enzymes (five mark sites only), with dam/dcm host methylation under *Select enzymes → Advanced → Host methylation*. Fragment ligation, Gibson assembly, Golden Gate, Gateway BP/LR, PCR, site-directed-mutagenesis primers, batch plasmid operations. The Gibson and Golden Gate planners offer Stairs / Board / Map views with junction mismatch flagging (a screenshot shows `AATG does not match GATC`), `Match →` / `Match ←` / `Auto-link all` actions, and a live primer set with Copy FASTA and Copy IDT CSV. Visualisations: linear restriction map, cloning graph, cloning lineage tree, construct dependencies, plasmid comparison.

**Analysis.** Calculators (dsDNA amounts, insert:vector ratios, dilutions, oligo stocks). ORF finding. Pairwise alignment (Needleman-Wunsch and Smith-Waterman). MSA of 2-50 sequences with guide tree and sequence logo, optionally delegating to external Kalign / MUSCLE / Clustal Omega / MAFFT. Sanger MSA construction, chromatogram rendering with shaded low-quality bases, FASTQ copy. MSA tree comparison. Codon usage clustering and codon optimisation (E. coli, yeast, human, mouse, Drosophila). CRISPR guide finding with offline off-target scanning against bundled E. coli K-12 / S. cerevisiae S288C / lambda phage indexes. BLAST via right-click on a selection, behind a consent prompt.

**Structure and graphs.** Protein structure viewing via bundled 3Dmol.js against UniProt / AlphaFold DB / RCSB PDB, with optional ChimeraX handoff. STRING interaction networks, Gene Ontology relationships, NCBI taxonomy trees, SBOL Visual operon glyphs, sequence similarity graph, restriction heatmap, provenance timeline, notebook knowledge graph, a "Connections center". Optional hosted language-model modules (Biohub ESM-C/ESM3, NVIDIA Evo 2, Carbon) on the user's own keys.

**Notebook and records.** Entry templates for experiment, cloning plan, project, operation report, primer, sequencing verification. Record types for article (DOI import via Crossref), project, protocol, artifact, dataset, result, ELN sync. Libraries for plasmids, primers, inventory, plus an artifact inbox and a cross-vault feature search. Maintenance commands: Conflict dashboard, Index health, Sync plasmid metadata, Move activity into notes, Tidy generated properties, Create starter Bases. Saved operations create linked report notes.

**Inventory.** Tubes, strains, oligos, plasmid stocks, cell lines, antibodies, materials and samples as notes, registered through `MolBio: Library: Inventory → Register new item`, with stock-to-plasmid linkage via a "Plasmid note" field. Freezer maps (freezer / shelf / box) and plate maps (well CSV).

**Team and agents.** Vault sync via Obsidian Sync / Drive / Dropbox; a Notion add-on for team inventory with a request queue; RO-Crate project export (`ro-crate-metadata.json` + `manifest.tsv`) with a privacy check; DOCX via an external Pandoc command. For agents: a local HTTP bridge on `127.0.0.1:7474` with four switches, **all off by default** (enable bridge / allow write / allow local module runs / allow outbound fetches); an MCP server (Node 26+) exposing **128 tools**; a Module Manager for local CLI adapters (Kalign, MUSCLE, Clustal Omega, MAFFT, BLAST+, GuideScan2, crisprScore, Pandoc) with a "Set up with my AI" affordance.

### Stated limitations

Alpha. No biological validation. MSA capped at 50 sequences. Trace import ABIF only. SnapGene export experimental. CpG methylation not modelled. Notebook search covers only the first 65,536 characters per note. `main.js` exceeds the 5 MB Obsidian Sync Standard limit. Agent modules disabled on Windows; agent terminal macOS/Linux only. No roadmap document found.

---

## Part 2 -- MolBio's Data Model

Everything is Markdown with YAML frontmatter; sequences live in the note body inside fenced blocks. The vocabulary is namespaced and disciplined -- which is exactly why it maps so cleanly.

**Kind discriminators:** `molbio-kind` (e.g. `plasmid`, `protein`, `operation-report`) and `molbio-research-kind` (experiments, samples, datasets, articles, artifacts, protocols, projects).

**Visible on new entries:** `created` (YYYY-MM-DD), `status` (`draft`), `project`, `molbio-artifacts`.

**Lifecycle:** `molbio-status` (draft / active / archived -- *takes precedence over* `status` / `state`), `molbio-review-status` (open / needs-review / reviewed / dismissed), `molbio-notebook-schema` (e.g. `molbio.notebook.v2`).

**Sequence facts:** `molbio-length` (also bare `length`), `molbio-topology` (linear / circular, also bare `topology`), `molbio-has-sequence` (also `has-sequence`), `molbio-feature-types`.

**Lineage:** `molbio-parent-notes`, `molbio-parent-ids`, `molbio-derived-from`, `molbio-source-note`, `molbio-operation-inputs`, `molbio-operation`, `molbio-operation-status`, bare `operation`. The prose form `Derived from [[source]]` is also parsed.

**Derived metadata:** `molbio-last-sync`, `molbio-curation-status` (also bare), `molbio-node-state`, `molbio-review-badges`, `molbio-evidence-count`, `gc-percent`, `feature-count`, `unique-cutters`, `lineage-depth`, `last-activity`.

**Article:** `authors`, `year`, `doi`, `title`, `molbio-citations`.

**Part record (synthetic biology assembly grammar):** `part-id`, `part-status`, `part-level`, `level-slot`, `part-role`, `part-family`, `part-module`, `assembly-system`, `assembly-grammar`, `fusion-sites`, `domestication-status`, `source-links`, `inventory-stocks`, `inventory-placeholders`.

**Assembly level:** `assembly-level`, `level-scope`, `accepted-fusion-sites`, `level-slots`, `part-roles`, `entry-parts`, `output-parts`, `domestication-rules`, `output-molecule-type`.

**Primer / oligo:** `sequence`, `target-plasmid`, `source-links`, `inventory-stocks`, `inventory-placeholders`.

**Verification** (prefix `molbio-verification-`): `-status`, `-at`, `-trace`, `-reference`, `-identity`, `-mismatches`, `-insertions`, `-deletions`, `-net-length-change`, `-protein-consequence` (not-evaluated / indeterminate / evaluated).

**Identity and storage:** a stable `molbio_id` survives renames. A hidden `molbio-cloning` block inside an Obsidian comment holds generated metadata. Activity records use terse keys `t`, `a`, `d`, `b`, `m` (where `m` carries `operationId`, `outputNotePath`, `resultStatus`). Legacy provenance notes live under `MolBio/Provenance/`. Plugin data (agent runs, downloaded CRISPR `.fmi` indexes) sits under `<configDir>/plugins/molbio/`.

**Surfaces:** Obsidian Bases files `Inventory.base`, `Plasmid Library.base`, `Review Queue.base` (filtered on `molbio-review-status: needs-review`); Dataview via *Sync plasmid metadata*; Canvas for the Strategy canvas and cloning schemes.

*(Inferred: original GenBank/FASTA/AB1 files do not appear to be copied into the vault; linked device files are tracked via `molbio-artifacts`.)*

---

## Part 3 -- The Structural Observation

Read the field list above next to SemPKM's architecture and a pattern emerges. MolBio is a natural experiment in what a domain expert builds when they model a hard domain on plain Markdown: they hand-roll a worse version of the semantic layer.

| MolBio mechanism | What it is compensating for | SemPKM equivalent |
|---|---|---|
| `molbio_id` surviving renames | Files are identified by path | IRIs; `vfs/wikilink_sync.py` title-rename propagation |
| `molbio-notebook-schema: molbio.notebook.v2` | No schema versioning | `migrations/{version}.yaml`, `plan_upgrade()` / `upgrade()` / `rollback_migration()`, `sempkm:appliedMigration` provenance |
| `MolBio: Maintenance: Conflict dashboard` | No validation layer | SHACL shapes + background `ValidationQueue` + the `lint` module's paginated API and SSE stream |
| `MolBio: Maintenance: Index health` | No index to trust | Materialised `urn:sempkm:current` + Lucene `SearchService` |
| `molbio-review-status` + `Review Queue.base` | No query layer | A `ViewSpec` whose SPARQL filters on review status |
| `molbio-parent-notes`, `-derived-from`, `-operation-inputs` | No provenance model | W3C PROV-O dual-write in the event store (`prov:Activity`, `prov:wasAssociatedWith`, `prov:actedOnBehalfOf`, `prov:hadPlan`) |
| `MolBio/Provenance/` notes, activity records (`t`/`a`/`d`/`b`/`m`), `MolBio: Maintenance: Move activity into notes` | No event log | Immutable per-event named graphs with monotonic `sempkm:sequence`, per-event diff and undo in the event log UI |
| `MolBio: Notebook: Tidy generated properties` | Derived values stored as hand-maintained frontmatter | OWL 2 RL forward chaining + SHACL-AF rules into `urn:sempkm:inferred` |
| Dual spellings (`molbio-length` *and* `length`, `molbio-topology` *and* `topology`) | No typed property definitions; backwards-compat by string convention | `sh:path` with `sh:datatype`, coerced on write by the dispatcher |
| Prose `Derived from [[source]]` parsed as a fallback | No typed edges | `edge.create` with `sh:class` targets and `owl:inverseOf` entailment |
| Hidden `molbio-cloning` comment block | Nowhere to put machine metadata | Event payloads and `urn:sempkm:app:{appId}:state` |
| `molbio-status` overriding `status` / `state` | Three competing conventions, no constraint | One `sh:in` enumeration, enforced |

Two of these deserve emphasis because they are not merely "SemPKM also has this":

- **The Golden Gate junction check is expressible as a SHACL SPARQL constraint.** In MolBio it is bespoke TypeScript producing an inline UI warning. In SemPKM, "a part whose `fusion-sites` are not in its level's `accepted-fusion-sites`" is a `sh:SPARQLConstraint` on a `NodeShape` with `sh:severity sh:Warning`, which lands in the existing lint dashboard with no new UI. The Zettelkasten model's `rules/zettelkasten.ttl` is the shape to copy.
- **Every simulated operation writing through `POST /api/commands` gets provenance and undo for free.** MolBio builds the provenance timeline by hand and has a maintenance command to migrate activity records into notes. In SemPKM the timeline *is* the event log, and the one-click undo already exists.

---

## Part 4 -- Field-Level Mapping

The notebook schema translates almost mechanically. SemPKM's SHACL layer supports `sh:path`, `sh:name`, `sh:datatype`, `sh:class`, `sh:nodeKind`, `sh:minCount`, `sh:maxCount`, `sh:order`, `sh:group`, `sh:in`, `sh:defaultValue` and `sempkm:bodyTemplate`, with `xsd:string | date | dateTime | integer | decimal | boolean | anyURI` rendering as text / date picker / datetime picker / number / number / checkbox / URL input respectively.

| MolBio frontmatter | SemPKM shape fragment | Gained |
|---|---|---|
| `molbio-kind: plasmid` | `rdf:type mb:Plasmid` | Type-scoped forms, views, icons, nav tree |
| `molbio-topology: circular` | `sh:in ("linear" "circular")` | Dropdown, validation, no typos |
| `molbio-length: 5386` | `sh:datatype xsd:integer` | Numeric input, coerced on write, sortable/filterable in SPARQL |
| `molbio-status: draft` | `sh:in ("draft" "active" "archived")`, `sh:defaultValue "draft"` | One canonical field; the `status`/`state` precedence rule disappears |
| `target-plasmid: "[[pUC19]]"` | `sh:class mb:Plasmid`, `sh:nodeKind sh:IRI` | A real typed edge with an inverse; `findReferences`-style traversal |
| `molbio-parent-notes: [...]` | `mb:derivedFrom` + PROV | Lineage tree, construct dependency graph, undo |
| `molbio-verification-protein-consequence` | `sh:in ("not-evaluated" "indeterminate" "evaluated")` | Enforced enumeration |
| `gc-percent`, `feature-count`, `unique-cutters`, `lineage-depth` | Derived properties written by the engine app, or inferred | Queryable without re-parsing the sequence |
| `created: 2026-12-17` | `sh:datatype xsd:date` | Date picker, range queries |
| `Review Queue.base` | `ViewSpec` + `sempkm:rendererType "table"` | Plus lint severity, plus SSE refresh |

A plausible `models/molbio/` bundle, by entrypoint:

```
models/molbio/
├── manifest.yaml        # modelId, namespace urn:sempkm:model:molbio:, prefixes {mb:},
│                        #   icons per type, entailment_defaults, components (see Part 5)
├── ontology/molbio.jsonld   # Plasmid, Part, AssemblyLevel, Primer, Oligo, Strain, CellLine,
│                            #   Antibody, Tube, PlasmidStock, Sample, Experiment, Protocol,
│                            #   Project, Dataset, Result, Article, OperationReport,
│                            #   SequencingVerification
├── shapes/molbio.jsonld     # the Part 4 table, as sh:NodeShape + sh:PropertyShape
├── views/molbio.jsonld      # Plasmid Library (table), Primer Library (table), Inventory
│                            #   (table), Review Queue (table, SPARQL-filtered), cloning
│                            #   lineage (tree), construct dependencies (graph),
│                            #   provenance timeline (timeline)
├── rules/molbio.ttl         # orphan stock, fusion-site mismatch, verified-with-mismatches,
│                            #   untargeted primer -- as sh:Warning
├── seed/molbio.jsonld       # a worked sample project (pUC19, pET-28a(+), a Golden Gate set)
├── migrations/1.1.0.yaml     # what molbio.notebook.v2 wishes it were
└── README.md                # mirrors into docs/guide/model-molbio.md
```

Available spec renderers are `table`, `card`, `graph`, `graph-3d`, `kanban`, `quadrant`, `bmc`, `okr`, `decision-matrix`, `tree` (`RENDERER_REGISTRY`), plus `calendar`, `timeline` and `map`, which have their own spec routes and are accepted by the generic route without a registry entry. Notably, the **Folgezettel tree renderer** -- with chain highlighting, a detail pane, drag-to-reparent with subtree renumbering, and `+ child` / `+ sibling` quick-create -- is a surprisingly good cloning-lineage browser out of the box.

---

## Part 5 -- The Three-Tier Split

Dividing MolBio's ~150 commands by where they land in SemPKM's stack.

### Tier 1 -- Pure Mental Model, no platform code (~45% of the surface)

Everything that is "a typed record with fields, links and views": all record and inventory types, all libraries, the review queue, the conflict rules, the lineage and dependency graphs, the provenance timeline, the artifact inbox, the entry templates (`sempkm:bodyTemplate` with `{{date}}` / `{{title}}` / `{{type}}` placeholders), the starter personas for "bench day" vs "cloning planning".

This tier needs **no core changes and no app**. It is JSON-LD plus Turtle. It would already beat MolBio on validation, provenance, query, multi-user and undo, and would lose on every visual affordance.

Freezer and plate maps are the interesting edge of Tier 1: both are grids over typed objects with coordinate properties. No stock renderer fits (`quadrant` is the wrong shape), but a `<sempkm-freezer-map>` light-DOM component is small -- and `models/zettelkasten/components/zettel-card-deck.js` is the reference implementation for exactly that pattern, down to the `data-bindings` JSON handoff and `data-data-url` lazy refetch.

### Tier 2 -- Mental Model + custom renderers + a platform app (~35%)

**The viewers.** Plasmid map, sequence viewer, chromatogram, MSA viewer and 3D structure viewer are all *views over a sequence attached to an object*. The manifest `components:` section already supports this: declare `<sempkm-plasmid-map>` and `<sempkm-sequence-viewer>` modules, bind them to renderer types `plasmid-map` / `sequence-view`, and reference those from `sempkm:rendererType` in a ViewSpec. The authoring contract is light DOM only (`attachShadow(` is rejected at archive validation), zero inline handlers, registration via `window.SemPKMComponents.register(tag, cls)`, and theme consumption through CSS tokens.

**The engine.** Digest, assembly simulation, primer design, Tm, ORF finding, codon optimisation and file parsing go in a **platform app**, not the model -- `apps/molbio-engine/` with:

```yaml
dependencies:
  models:
    - id: "molbio"
      version: ">=1.0.0"
permissions:
  commands: ["object.create", "object.patch", "body.set", "edge.create"]
  sparql: { read: true }
  backgroundTasks: true
  network: ["eutils.ncbi.nlm.nih.gov", "rest.uniprot.org", "www.addgene.org"]
ui:
  commandPalette: [...]        # MolBio's command surface
  contributions:
    rightPane:
      - targetTypes: ["urn:sempkm:model:molbio:Plasmid"]   # unique-cutters panel
  objectRenderers:
    - type: "urn:sempkm:model:molbio:Plasmid"
      modes: { read: "plasmid-read-renderer" }
```

The app/model pairing precedent exists: `apps/rss-reader` declares `dependencies.models: [{id: rss-feeds, version: ">=1.0.0"}]` and ships an `objectRenderers` entry for `urn:sempkm:model:rss-feeds:Article`. A `molbio-engine` app depending on a `molbio` model is the identical shape.

Every simulated operation writes back through `ctx.commands` as an `object.create` of an `OperationReport` plus `edge.create` lineage links. **This is the single strongest argument for the SemPKM version of MolBio**: the provenance timeline and undo that MolBio hand-rolls come out of the event store for free.

Three frictions in this tier, all verified in the source:

1. **Custom model renderers are unreachable from the Object-Tab View Picker.** `backend/app/browser/objects.py` routes any compatible spec whose renderer is not in `{table, card, graph, graph-3d, quadrant, bmc, okr, decision-matrix, tree}` to `/browser/views/generic/{r}?focus={iri}`, and `generic_view` rejects any renderer outside `_VALID_RENDERERS` (which contains no model-contributed types). So a `plasmid-map` ViewSpec cannot be selected from the per-object dropdown today, even though `custom_renderer_view` at `/browser/views/{renderer_type}/{spec_iri}` would serve it correctly. Two-line fix: route registered custom renderers to the spec route rather than the generic one.
2. **The focused object's identity does not reach the component.** `custom_renderer_view` *does* accept `focus` and scopes the SPARQL query by it -- so a focused component receives the right rows -- but its context dict carries no `focus` key and `browser/custom_element_view.html` emits no `data-focus-iri` attribute. A single-object view (one plasmid, one structure) therefore cannot know *which* object it is rendering except by inference from the bindings. Small patch; unlocks every "one record, rich view" domain.
3. **Trust level caps third-party visualisation.** Bundled core models and explicitly approved models may ship client-side ES modules; unknown user-uploaded archives default to `untrusted` even if the manifest claims otherwise, and may contribute only server-side Jinja `renderers[].template` views and CSS -- JS is rejected on install and 403'd on asset fetch. A `molbio` model installed **from the marketplace cannot ship a plasmid map at all.** For the stated mission this is the most consequential finding in this document: the component story works for first-party domains and stops at the marketplace boundary.

### Tier 3 -- Genuinely hard, or does not fit (~20%)

| MolBio capability | Why it resists | Best available path |
|---|---|---|
| **Sequence storage** | A 10 kb plasmid is a 10,000-character literal; a mammalian BAC is 200 kb. SPARQL over it is fine (it is never filtered on), but materialising it into `urn:sempkm:current` on every event and diffing it in the event log is not. | Store the sequence as a **content-addressed VFS blob** (`backend/app/vfs/blobs.py`, `bpkm:File` with `promote`/`demote`) and keep only `length`, `topology`, `gcPercent`, `featureCount`, `uniqueCutters` as queryable properties. **This is the decision that most determines whether the port works**; the naive move is a `sh:datatype xsd:string` property, which turns the triplestore into a sequence database. |
| **Local CLI execution** (BLAST+, MUSCLE, MAFFT, GuideScan2, Pandoc) | MolBio shells out to user-installed binaries and ships a Module Manager to help install them. SemPKM apps run as subprocesses in a container with `uv venv` isolation -- an app can execute a binary, but the binary must be in the image, and an app cannot ask the user to install one. There is no Module Manager equivalent. | Bake common tools into a Dockerfile layer, or compile to Wasm. A digest or a Tm calculation is pure Python; a 50-sequence MSA is not. |
| **AB1 / SnapGene `.dna` binary parsing** | Needs byte-level parsing (fine in Python in the app) *and* somewhere to keep the original file. Editor attachments are **images only** -- PNG/JPEG/GIF/WebP, 10 MB, with script-vector signature sniffing. | VFS blobs, not `/browser/attachments/`. |
| **Interactive assembly planning** (Golden Gate Stairs, `Match →`, `Auto-link all`) | A bespoke interactive constraint planner. Spatial Canvas is close in spirit -- freeform vocabulary, promote-to-graph, structure lens, rule evaluation -- but is not a constraint solver. | A canvas preset plus app-backed validation, or a trusted Web Component. Not a Mental Model artifact either way. |
| **Browser-side compute (Wasm)** | CSP is strict (`script-src 'self' 'nonce-…'`, no `unsafe-inline`), enforced by `e2e/tests/62-csp-strict/`. Wasm needs `'wasm-unsafe-eval'` scoped to `/browser/*`; dedicated Workers take CSP from the **worker JS response header**, which `/assets/` does not emit, and there is no `application/wasm` MIME rule. Threads are off the table (`COEP: require-corp` would break `img-src … https:`). | Documented in [`webassembly-opportunities.md`](webassembly-opportunities.md), not built. Real prerequisite work before client-side alignment is possible. |
| **MCP parity** | MolBio exposes **128** domain tools. SemPKM exposes **12** generic ones (`list_types`, `get_type_shape`, `search_objects`, `get_object`, `traverse_neighbors`, `sparql_query`, `create_object`, `patch_object`, `set_body`, `create_edge`, `get_lint_results`, `trigger_validation`). The 12 reach *any* domain, which is arguably the better design -- but an agent asked to "digest this with EcoRI" has no tool, and **apps cannot contribute MCP tools**. | Platform gap; see Part 7. |
| **Team inventory with request queue** | MolBio does it through a Notion add-on. | Federation shared graphs + LDN inbox is a *better* answer, but a different collaboration model, not a port. |

---

## Part 6 -- Effort

Assuming domain knowledge is available:

| Scope | Estimate | Notes |
|---|---|---|
| Tier 1 bundle alone (ontology + shapes + views + rules + seed + README + migrations) | **Days** | Genuinely "write some JSON-LD". Immediately better than MolBio at validation, provenance, query and multi-user; visually bare. |
| \+ custom renderers (plasmid map, sequence viewer) | **Weeks**, plus two small core patches (Tier 2 frictions 1 and 2) | The viewers are the bulk. A circular map with feature arcs and a six-frame translation track is real UI work -- MolBio evidently wrote its own, bundling only 3Dmol.js and `yaml`. Alternatives (SeqViz, Open Vector Editor) exist but must be vendored into the trusted-component path. |
| \+ the engine app (digest, assembly, primers, ORFs, codon tables) | **Weeks to months** | Enzyme tables, nearest-neighbour thermodynamics and assembly simulation are irreducible domain code. |

The part that does not shrink: **correctness here has wet-lab consequences.** MolBio itself disclaims biological validation and advises a fresh vault. Anything shipped under SemPKM's name needs at least the same posture, and probably a validation suite against known constructs.

---

## Part 7 -- Platform Gaps, Ranked by Leverage

These are the generalisable outputs of this evaluation -- each matters well beyond molecular biology.

1. **Untrusted-model components.** Today a marketplace model cannot ship JS, so every domain visualisation is a trusted-models decision and the marketplace is effectively capped at schemas. The sketched fix (Wasmtime + WASI 0.2 component model) is opportunity #2 in [`webassembly-opportunities.md`](webassembly-opportunities.md). Until it lands, "adapts to any domain" should be read as "adapts its schema and surfaces to any domain; adapts its *visuals* only for first-party or approved domains."
2. **Object-scoped custom renderers.** Two defects, both small: route registered custom renderers from the Object-Tab View Picker to the spec route rather than `/generic/`, and pass `data-focus-iri` through `custom_element_view.html`. Unlocks the whole class of "one record, rich view" domains -- a plasmid, a molecule, a floor plan, a musical score, a chess position.
3. **App-contributed MCP tools.** Agent support is a stated selling point on both sides; 128 domain tools against 12 generic ones is the gap an agent actually feels. Apps already declare `ui.commandPalette` entries -- an analogous `mcp.tools` declaration, gated by the existing permission model and command grants, is the natural shape *(inferred -- no design exists)*.
4. **A documented large-payload pattern.** The VFS blob store already solves sequences, traces, structures, audio and video. It is not currently presented to model authors as *the* pattern for domain payloads, so the obvious wrong thing (a giant string literal) is also the easy thing. A section in [ch. 20](../guide/20-creating-mental-models.md) would cost little.
5. *(Lower.)* **A Module Manager analogue** -- a declarative way for an app to require a system binary, with the platform reporting what is missing rather than the app crashing. MolBio's "Set up with my AI" affordance is a nice piece of design worth stealing.

---

## Part 8 -- What This Says About the Adaptability Mission

**The thesis holds, strongly, for the record-keeping half of any domain.** MolBio is the clearest external evidence yet for SemPKM's core bet: hand a domain expert plain Markdown and they will rebuild identity, schema versioning, validation, provenance, derived properties and review workflow out of string conventions -- and then ship maintenance commands to repair the result. Every one of those has a first-class home in SemPKM.

**The thesis has a ceiling, and it is computation and visualisation, not modelling.** A Mental Model can declare types, constraints, views, rules, dashboards, workflows, personas, docs, migrations, and -- if trusted -- components. It cannot declare a calculation, a parser, a binary dependency or an agent tool. MolBio's signature features are all on the far side of that line. The honest formulation of the mission today:

> SemPKM adapts its **schema, constraints, queries and surfaces** to any domain through a Mental Model. It adapts its **computation** only through a first-party platform app, and its **custom visuals** only for trusted models.

**A domain of MolBio's depth is a Mental Model *plus* an app *plus* trusted components -- a triple, not a bundle.** That is not a failure of the architecture; the three-way split is sound and each piece lands somewhere sensible. But it is worth stating plainly in the product narrative, because "install a Mental Model and the app becomes a molecular biology workbench" is not what would happen. What would happen is: install a Mental Model and the app becomes a *rigorous, queryable, provenance-tracked molecular biology notebook* -- which is the half MolBio's own manifest leads with, and the half it implements least well.

---

## Appendix -- Verification Notes

Verified against the SemPKM source tree while writing:

- Manifest entrypoints: `ontology`, `shapes`, `views`, `seed`, `rules`, `dashboards`, `workflows`, `templates`, `personas`, `docs`, `migrations` (`backend/app/models/manifest.py`, `ManifestEntrypoints`).
- `components:` section: `trust_level`, `modules[].path` + `elements[].tag` (must match `sempkm-*`), `styles[]`, `renderers[].{type,template,element}`; static JS scan rejects `eval(`, `new Function(`, `document.cookie`, `attachShadow(`.
- Custom element attributes actually emitted: `data-type-iri`, `data-view-spec`, `data-model-id`, `data-query`, `data-bindings`, `data-columns`, `data-data-url`, `data-filter` (`backend/app/templates/browser/custom_element_view.html`). **No focus attribute.**
- `custom_renderer_view` accepts `focus` and applies it to the query, but omits it from the template context (`backend/app/views/router.py`).
- Object-Tab View Picker renderer routing (`backend/app/browser/objects.py`) and `_VALID_RENDERERS` (`backend/app/views/router.py`).
- Migration step kinds: `rename_class`, `rename_property`, `drop_property`, `set_default`, `sparql`.
- Editor attachment limits: PNG/JPEG/GIF/WebP only, 10 MB (`backend/app/browser/attachments.py`).
- App manifest UI surface and SDK clients (`ctx.commands`, `ctx.graph`, `ctx.state`, `ctx.settings`, `ctx.http`) per [ch. 30](../guide/30-app-platform.md) and `apps/rss-reader/manifest.yaml`.
- MCP tool list per [ch. 51](../guide/51-mcp-server.md).

Not verified: anything about MolBio's runtime behaviour, and the contents of the announcing tweet.

## See Also

- [`web-components-for-mental-models.md`](web-components-for-mental-models.md) -- the trust model and component architecture this evaluation leans on
- [`webassembly-opportunities.md`](webassembly-opportunities.md) -- sandboxed untrusted renderers (#2) and worker compute (#4)
- [`academic-workspace.md`](academic-workspace.md) -- the prior "deep domain on SemPKM" analysis, for research rather than bench science
- [ch. 20 -- Creating Mental Models](../guide/20-creating-mental-models.md), [ch. 30 -- App Platform](../guide/30-app-platform.md), [ch. 51 -- MCP Server](../guide/51-mcp-server.md)
