# Research: Spatial Canvas NG

**Date:** 2026-11-30 (Track 5 added 2026-12-01)
**Status:** Research & Direction
**Goal:** Decide what the next generation of the Spatial Canvas should be, based on four reconnaissance tracks — (1) Lucidchart as the baseline every diagramming user expects, (2) the Obsidian visual ecosystem, (3) what PKM communities say is missing, (4) lessons from the tools-for-thought tradition — checked against a code audit of Spatial Canvas 2.1. A fifth track, on how current products put AI agents on a canvas, was added a day later.

---

## Table of Contents

1. [The short version](#1-the-short-version)
2. [Where Spatial Canvas 2.1 stands](#2-where-spatial-canvas-21-stands)
3. [Track 1 — Lucidchart and the diagramming baseline](#3-track-1--lucidchart-and-the-diagramming-baseline)
4. [Track 2 — The Obsidian ecosystem](#4-track-2--the-obsidian-ecosystem)
5. [Track 3 — What PKM communities ask for](#5-track-3--what-pkm-communities-ask-for)
6. [Track 4 — Tools for thought](#6-track-4--tools-for-thought)
7. [Track 5 — Agents on the canvas](#7-track-5--agents-on-the-canvas)
8. [Where the tracks agree](#8-where-the-tracks-agree)
9. [What Spatial Canvas NG looks like](#9-what-spatial-canvas-ng-looks-like)
10. [Sequencing](#10-sequencing)
11. [What not to build](#11-what-not-to-build)
12. [Open decisions](#12-open-decisions)
13. [Evidence quality and sources](#13-evidence-quality-and-sources)

---

## 1. The short version

Spatial Canvas 2.1 is **ahead of the market on semantics and behind it on canvas craft**.

- **Ahead.** Edges that are real typed triples, existing relationships drawn automatically, query-backed frames, drop-to-assert, draft → promote, and the canvas itself being a graph resource with backlinks. These are the things Obsidian users have open feature requests for (470 and 175 likes on the two "canvas as first-class citizen" requests) and approximate with plugins (Semantic Canvas, ExcaliBrain, Breadcrumbs). Logseq and Heptabase users filed the same requests in 2026.
- **Behind.** There are no shapes, no user-chosen colour, no copy/paste or duplicate, no context menu, no alignment help, no image or file nodes, and no image export. Edges cannot be selected, labelled, restyled or deleted. A two-finger trackpad scroll zooms instead of panning. Someone arriving from Lucidchart, draw.io or Obsidian Canvas hits these in the first minute.

The tools-for-thought research adds the constraint that shapes everything else: across thirty years of studies, **people adopt the spatial and reading side of structured tools and skip authoring formal relations**. A canvas that demands a predicate for every arrow will be used less than one that lets an arrow just be an arrow.

So NG is two moves made together:

1. **A diagramming-grade freeform layer** — shapes, colour, plain arrows, images, clipboard, alignment, export — where nothing has to be typed or stored in the graph.
2. **The semantic layer repositioned from toll to lens** — the graph styles, suggests, populates and remembers; it stops being a required input. Formalization happens late, in small reversible steps.

The community signal on AI is clear enough to act on: "less AI and more basic features". AI work should follow the basics, and arrive as narrow instruments whose output is tentative.

Track 5 sharpens what that AI work should be. The products furthest along do not add more chat or more bespoke AI commands. They let an agent **read and edit the canvas as text, through a handful of tools**, and they move the conversation onto the board as comments. SemPKM already has an MCP server and a lossless JSON Canvas round trip, so most of the foundation exists (section 7).

A hardening pass comes first. The audit found seven defects, several of which lose data or break at scale (section 2.3).

---

## 2. Where Spatial Canvas 2.1 stands

### 2.1 Real strengths

| Capability | Why it matters externally |
|---|---|
| Edges between object cards are RDF triples chosen through a SHACL-ranked predicate picker; existing relationships auto-draw | The most-liked Obsidian graph request is "link types" (823 likes). A July 2026 Logseq request asks for whiteboard connections that "create persistent, discoverable relationships". |
| Canvas is a `urn:sempkm:Canvas` resource; objects list the canvases they sit on | Directly answers the "canvas is a second-class citizen" complaint. |
| Ephemeral drafts and stickies with promote / demote | This is incremental formalization, the central recommendation of the spatial hypertext literature. |
| SPARQL Pull frames and Drop-to-Assert frames | Heptabase users asked for tag-sourced whiteboards in Nov 2026; Obsidian's Bases-in-canvas is a read-only embed. |
| Semantic zoom (Macro / Meso / Micro) and minimap | Answers the Obsidian "overview mode" request. |
| Neighbourhood and faceted expand | Communities report using local graphs at depth 1–3, not the global hairball. |
| AI Convo notes with visual context wiring | Ahead of the Obsidian chat-on-canvas plugins. |

### 2.2 Gaps confirmed in code

The audit verified absences in the code rather than inferring them from the guide.

| Area | Finding |
|---|---|
| Shapes | Rectangular cards only. No shape property, no text-only labels. |
| Colour | `color` exists on nodes and frames and is persisted, but **nothing renders it** and there is no picker. Every sticky is amber. |
| Edges | The SVG layer is `pointer-events: none`. Edges cannot be selected, labelled, renamed, restyled, re-routed or deleted. A triple created with the predicate picker can only be removed by immediate undo. A single edge is a straight line; curves appear only for parallel edges. |
| Clipboard | No copy, cut, paste, duplicate or select-all. No paste of text, URLs or images. |
| Context menu | None. Right-click and middle-click start a pan because the button is not checked. |
| Arrangement | 24 px grid only. No alignment guides, align/distribute, z-order, lock, or grouping other than frames. Arrow-key nudge moves only the primary card of a multi-selection. |
| Media | No image, PDF, file or external link nodes. File drops are ignored. Markdown `![](url)` renders inside a card body. |
| Layout | Tidy works on mind-map trees only, left-to-right only. |
| Find | No search within a canvas and no outline of its contents. |
| Export / sharing | JSON Canvas only. No PNG, SVG, PDF or print. Canvases are private per user. A canvas cannot be embedded in a dashboard or object page, and nothing routes a canvas IRI to its tab. |
| Input | Every wheel event zooms by a fixed step. No wheel-pan, pinch handling, space-drag or `touch-action`. No canvas code in `mobile/`. |
| Frames | Cannot be renamed or reconfigured after creation, collapsed, nested or coloured. Pull refreshes manually and never removes cards that no longer match. Drop-to-Assert sets one property to one value. |
| Rich content | Task checkboxes render but are not clickable. No Mermaid or LaTeX. |
| History | 40 in-memory undo snapshots. No versions, snapshots or restore. |
| AI | The model can emit one op, `spawn_cluster`, creating at most 8 drafts. It cannot reference existing cards, create frames, or arrange anything. |
| Performance | DOM cards with no off-screen culling; the edge layer is rebuilt wholesale on each update. |

### 2.3 Defects to fix before anything else

These were found by the audit and spot-checked against the code.

| # | Defect | Where | Consequence |
|---|---|---|---|
| 1 | Frontend never sends `revision` on save | `canvas-engine.js` save PUT sends `{document}` only; backend check in `service.py` | The 409 conflict check never fires. Two tabs on one canvas silently overwrite each other. |
| 2 | `batch-edges` and `nodes-meta` are called unchunked | `fetchBulkEdges` in `canvas-engine.js`; limits of 100 and 200 in `schemas.py` | Past 100 RDF cards the request should be rejected, so relationship discovery stops. Not reproduced at runtime; inferred from the code. |
| 3 | AI edge sources `root` / `convo` are never mapped to the convo card id | `canvas-convo.js` around line 835; backend allows them in `convo.py` | Spawned edges can point at a node that does not exist. |
| 4 | Node and frame `color` are dead fields | `canvas-state.js`, `canvas-frames.js`, `canvas.css` | Imported Obsidian colours vanish; AI-suggested colours do nothing. |
| 5 | Canvas IRI has no user scope | `canvas_resource_iri` in `rdf_sync.py` | Every user's `default` canvas maps to `urn:sempkm:canvas:default`. |
| 6 | JSON Canvas import loses fidelity | `jsoncanvas.py` | `file`, `link` and image nodes become plain-text drafts; edge sides, ends and colours are dropped; imported edges have no `edgeKind` so they render as asserted RDF edges even between drafts. |
| 7 | Server-side export writes non-spec colours | `jsoncanvas.py` (the client fallback in `canvas-interop.js` is correct) | Exported files carry values like `slate` where the spec expects `"1"`–`"6"` or hex. |

Also worth noting: RDF sync writes with a direct SPARQL update rather than an event-log command, and the feature has 20 e2e tests across 8 specs for roughly 23,000 lines.

---

## 3. Track 1 — Lucidchart and the diagramming baseline

Lucid's redesigned editor (single toolbar, floating property bar, unified feature search) is reported to become the default for all users in December 2026, so it is the baseline people will arrive with. The comparison set was draw.io, Miro, FigJam, Whimsical, tldraw and Excalidraw.

### 3.1 What every tool has that we do not

Ranked by how jarring the absence is to someone arriving from Lucidchart:

1. **Smart guides.** Guides appear while dragging when centres or edges line up, with spacing readouts. A grid alone reads as "no alignment help".
2. **Align, distribute, tidy.** Align to a reference object; distribute three or more; "tidy up" a selection into a grid near where it already is.
3. **Shapes with text.** At minimum rectangle, rounded rectangle, ellipse, diamond, pill and bare text. Not being able to draw a decision diamond is the first wall.
4. **Elbow and straight routing with editable bends.** Lucid defaults to elbow connectors that re-route when shapes move; segment midpoints are drag handles.
5. **Line labels and endpoint control.** Double-click a line to type; drag the label along the path; choose arrowheads; swap ends.
6. **Per-line style, plus a plain arrow.** Colour, width and dash per line. Predicate-driven style can stay the default, but an untyped annotation arrow has to exist.
7. **Duplicate and clipboard idioms.** Ctrl+D, Alt-drag to duplicate, paste an image or text and get a node.
8. **Group, lock, z-order.**
9. **Image export.** PNG, SVG and PDF of the canvas or a selection, plus copy-as-image.
10. **Images, icons, a basic pen.**
11. **Auto-layout for any selection**, not only mind-map trees.
12. **Find on canvas** and one search box for commands as well as inserts.

Our `Alt` = free placement collides with Alt-drag = duplicate in Lucid, Excalidraw and Obsidian. Lucid uses Ctrl/Cmd to override snapping.

### 3.2 Lucid's data features map onto RDF almost one-to-one

Lucid puts these behind its Enterprise plan. We can do them natively.

| Lucid mechanic | How it works there | SemPKM equivalent |
|---|---|---|
| Reference key | A unique-ID column lets linked rows survive reordering | The IRI. Free. |
| Drag a row onto a shape | Links data to an existing shape, or creates a linked shape on empty canvas | Already how Explorer drag works. |
| Header fields | Each linked shape chooses which data fields to show | Per-type or per-card choice of which SHACL properties appear as chips. |
| Conditional formatting | IF / ELSE-IF rules on shape type, data value, text, **number of connections**, or **containment in a given container**; effects are fill, line, icon, badge; each rule shows a match count and can be toggled | Rules whose condition is a type, a property test, node degree, frame membership or a SPARQL `ASK`. |
| Dynamic shapes | A progress fill driven by a data field | A progress bar chip bound to a numeric property. |
| Rules as toggles | A click action switches a rule or layer on and off | Named lenses: "colour by status", "show inferred edges". |
| Refresh policy | Automatic, manual or never; "refresh" keeps local edits, "replace" overwrites | The same vocabulary for SPARQL-backed frames. |
| Generate from data | Org chart from a reports-to column; ERD from SQL | Tree from any transitive predicate; class diagram from SHACL shapes. |

Lucid's own support confirms that generic datasets do not create one shape per row. "One card per query result" already beats it.

---

## 4. Track 2 — The Obsidian ecosystem

### 4.1 State of play

- **Core Canvas has barely moved since 2023.** Changes since 2024 are Bases cards with a pinned view, an align / arrange / distribute menu, and canvas links counting in backlinks and Graph view (v1.12, Feb 2026).
- **JSON Canvas is still 1.0.** Proposals for versioning, shapes and custom metadata remain open.
- **Obsidian's stated position** is that Canvas is "a sensemaking tool rather than a drawing tool". Plugins fill the gap.
- **Advanced Canvas** (about a million downloads) is the de facto extension. A newer all-in-one, Overpowered Canvas, bundles drawing, shapes, mind map, kanban and query groups.
- The only Canvas item on the public roadmap is Publish support.

### 4.2 Parity gaps, ranked

1. **Media nodes** — image, PDF, audio, video; drag from the OS, paste from the clipboard. Also required for honest `.canvas` import, since `file` nodes often point at images.
2. **Shapes and card styling** — Advanced Canvas offers pill, diamond, parallelogram, circle, predefined-process, document and database, plus border styles, text alignment and colour. Flowcharting is the top reason people install it.
3. **Edge styling and routing** — dashed and dotted lines, arrowhead set, orthogonal and obstacle-avoiding paths, floating anchors, flip direction, free-text labels, undirected lines.
4. **Align / distribute / arrange and object snapping** — now in core.
5. **Freehand ink** — the most-viewed Canvas request (about 64k views).
6. **Presentation mode** — a start node, arrows define slide order, arrow keys navigate.
7. **Find in canvas, zoom to selection, jump to group, focus mode.**
8. **Narrow to heading or block** — show one section of a long note.
9. **Image export** — PNG in core, SVG through Advanced Canvas.
10. **Mind-map depth** — vertical and radial layouts, keyboard traversal, paste an indented outline and get a tree (and the reverse).
11. **Group polish** — collapsible groups, z-order, lock, auto-height.
12. **Deep links to a card, and canvas embeds in a note.**

### 4.3 Where plugins grope toward what we already have

| Plugin | What it approximates | How to widen the lead |
|---|---|---|
| Semantic Canvas | Manual command that pushes edge labels into note properties | Edges are the data already. Add a "canvas asserts vs graph has" diff and bulk re-typing of edges. |
| ExcaliBrain | Maps field names to compass roles (parents north, children south, friends at the sides) and recentres on click | A "Brain layout" on any card: map predicates or SHACL property groups to directions. |
| Breadcrumbs | Implied and transitive relations | Inverse and transitive inferences as togglable overlays with provenance. |
| Juggl | CSS-like graph styling | Rule-based styling (section 3.2). |
| Cannoli | Runs a canvas as an LLM workflow graph | A "run frame as pipeline" mode on AI Convo nodes — later, and only if demand appears. |
| Bases in canvas | Read-only database embed | Query frames hold real cards. Add table, kanban and timeline layouts inside a frame. |

### 4.4 Interop

Advanced Canvas writes a superset of JSON Canvas 1.0: `styleAttributes` on nodes (`shape`, `border`, `textAlign`) and edges (`path`, `arrow`, `pathfindingMethod`), plus `zIndex`, `dynamicHeight`, `collapsed` on groups, floating-edge flags, and a top-level `metadata` block. The practical rules:

- Map `shape`, `border`, `path` and `arrow` onto native styling once it exists.
- **Preserve unknown keys verbatim** on import and export. The spec has no extension mechanism yet.

---

## 5. Track 3 — What PKM communities ask for

Evidence came from the Obsidian, Logseq and Anytype forums, Hacker News, GitHub issues, and Reddit read through a public archive (reddit.com itself was not reachable). Coverage limits are in section 13.

### 5.1 Ranked wishlist

| # | Wish | Strength | Our status |
|---|---|---|---|
| 1 | Canvas as a first-class citizen: links count, backlinks, properties | Very common | **Met** |
| 2 | Ink, stylus, sketching | Very common | Gap |
| 3 | A usable graph: local, typed and coloured links, filters, positions that stay put | Very common | Mostly met; no edge filter or colour-by-predicate |
| 4 | Usable at scale: collapsible groups, title-only cards, find, speed | Very common | Partial |
| 5 | Mobile and tablet editing | Common | Gap |
| 6 | Drawing an edge creates a real relationship | Common, rising | **Met** |
| 7 | Mess-first freeform: images, screenshots, shapes, moodboards | Common | Partial |
| 8 | PDF and web highlights become source-linked cards | Common among researchers | Gap |
| 9 | Keyboard-first creation, sane align and tidy, straight or orthogonal arrows | Common | Partial |
| 10 | Export and share: image, SVG, PDF, public link | Common | Partial |
| 11 | Canvas ↔ document round trip (cards to an outline or note) | Common | Gap |
| 12 | Embed a canvas in a note; deep-link to a card | Common | Partial |
| 13 | Query-fed boards; canvas as dashboard | Common | **Met** |
| 14 | Colour by type or property, thumbnails, z-order | Common | Partial |
| 15 | Board snapshots, lockable cards, timeline axis, templates | Niche | Gap |

### 5.2 What people praise

- **One card on many boards** — a board as a view of your notes, not a container of copies.
- **Read, highlight, drag the highlight onto the board with its source attached.** The Heptabase interaction users say sold them.
- **The same content as document and canvas**, one toggle apart (AFFiNE).
- **Drawings that remain part of the graph** (Excalidraw plugin), with backlinks and metadata.
- **Keyboard flow and low click count.**
- **Minimal-change alignment** — cards shift slightly instead of being re-flowed.
- **Canvas as synthesis workbench**: drag in three or four existing notes, cluster them, label the edges "supports" or "contradicts".

### 5.3 Failure modes

- **Performance cliffs.** Heptabase users report lag around 100 cards per board.
- **Data loss.** A Logseq user lost a week of whiteboard work; an Advanced Canvas bug deleted notes on group collapse. Defect 1 in section 2.3 is the same class of risk.
- **Wall of text when zoomed in, unreadable when zoomed out.** Semantic zoom addresses this.
- **Granularity too coarse.** Users want to place a block of a note, not the whole note.
- **AI ahead of basics.** "Less AI and more basic features… I want to read and understand myself." In August 2026 Heptabase announced "the first batch of non-AI features and improvements that you've requested".

### 5.4 Contrarian signals

- **Many users cannot find a use for canvas.** A thread asking for uses drew 69 comments; the top answers were family trees, RPG campaigns and storyboards rather than knowledge synthesis.
- **"I take canvas as a draft."** For many it is a staging area, not a home.
- **Portability-driven avoidance.** People skip canvas formats they could not move. One Hacker News commenter observed that the value of a canvas app lives in node semantics an interchange format cannot carry. Our JSON Canvas export drops typed edges for any other reader; the UI should say so.
- **Global-graph scepticism is mainstream.** This supports neighbourhood expand over any whole-graph view.

---

## 6. Track 4 — Tools for thought

### 6.1 Principles that change the design

**Formalize late, in small reversible steps.** Shipman and Marshall's "Formality Considered Harmful" names four reasons formal structure fails: cognitive overhead, tacit knowledge, premature structure and situational structure. Joel Chan's 2024 Discourse Graphs deployment found typed nodes were easy to create, explicit relations were rare, and the most-used feature was the read-side context panel (70% called it core).
*Implication:* promotion should be a set of small refactorings — extract one property, upgrade one arrow — not a single all-or-nothing step. Arrows may stay untyped.

**Layout is data.** Marshall and Shipman's VIKI and VKB recognised lists, piles and composites from position alone, and found far fewer in randomised layouts. Inference does not have to be perfect if errors are visible.
*Implication:* a "structure lens" that outlines detected clusters and offers "make a frame" or "assert `skos:broader X` for these six", as a previewed batch.

**Preserve ambiguity.** Users in these studies preferred near-but-not-in placement over explicit links to say "possibly related".
*Implication:* a card overlapping a Drop-to-Assert frame's border is a candidate; no triple is written.

**Appearance is computed.** Tinderbox computes colour, badge and shape from attributes; VKB warns that hand-applied visual codes drift and get forgotten.
*Implication:* style rules with an auto-generated legend stored on the canvas (the same idea as Lucid's conditional formatting).

**History is a dimension.** VKB had playback, and let users ask "when did this get here?" to recover what an old colour code meant.
*Implication:* a canvas timeline scrubber and per-card provenance, built on the event log.

**Trails are the missing output.** Bush's memex trails are named, shareable, branching paths through items. Almost no canvas ships them.
*Implication:* a `Trail` resource — ordered stops of card, viewport and narration — that plays as a presentation and exports as an outline.

**Separate view control from content.** Engelbart's ViewSpecs; Sensecape's multilevel views roughly tripled the concepts participants explored (68 vs 23 in a 12-person study).
*Implication:* saved view settings per canvas (type and predicate filters, inferred edges on or off, detail tier), and class-level aggregation when zoomed out ("14 × cites").

**Give synthesis a small grammar.** Question, Claim, Evidence, Source with supports / opposes / informs. Novak's concept maps add a focus question and a "parking lot" for unplaced ideas.
*Implication:* a discourse-graph Mental Model, a pinned focus question, and a parking-lot frame.

**Construct and retrieve; do not just arrange.** Constructing a map helps learning more than studying one, and retrieval practice beats both.
*Implication:* a "cover" mode that hides edge labels or property chips for recall is cheap to build and well supported. Lower priority than the rest.

**Anchor to a real deliverable.** The Muse retrospective reports new users could not tell what the product was for. Critiques of the movement (collector's fallacy, note-taking as procrastination) point the same way.
*Implication:* starter canvases tied to outputs — literature synthesis, decision, plan — and a "linearize" action that turns a trail or frame into a draft document.

### 6.2 AI: augmentation versus autopilot

- **Narrow instruments, not a universal box.** Lens frames such as "extract claims" or "find counter-evidence" alongside the chat card.
- **AI output arrives as drafts and tentative edges**, visually distinct and provenance-stamped until the user edits them.
- **Human first, model second.** Offer "commit, then reveal": the user places their own links, then sees where the model differs. Studies cited by the research agent report that LLM-first workflows anchor and homogenise ideas (several of these were seen as abstracts only).
- **Provocateur over ghostwriter.** Graph-grounded prompts ("this claim has no opposing evidence") as dismissible margin notes.
- **Every agent action is one undoable batch.**

### 6.3 Anti-lessons

1. **Schema-first capture** has failed repeatedly (Aquanet, IBIS tools, QuestMap).
2. **The global graph as insight.** Local context and hierarchy do better.
3. **Passive maps as learning.**
4. **Novel gestures.** Muse's lab-tested interactions were "too hard to explain"; Capstone called stylus modes "a significant unsolved design problem". If ink is added, go desktop-first with conventional gestures.
5. **Programming-flavoured canvas computation.** Crosscut's and Potluck's richer constructs confused users.

---

## 7. Track 5 — Agents on the canvas

Added 2026-12-01. The starting point was a thread by Kasper Marx Andersen, an AI designer at Miro, collecting current work on canvases that agents work in. This track covers the thread, the essays and demos it links to, and two further links from those.

The sources are few, recent, and written by people building these products, mostly for teams. Section 13 lists the limits.

### 7.1 What was read

| Source | What it is |
|---|---|
| Kasper Marx Andersen, "A love letter to the infinite canvas" | Essay: why AI work belongs on a canvas rather than in a chat box |
| Monika Pawlak, "Agents as collaborators, not chatbots" | Four Miro design experiments in removing the chat panel |
| Joe McLean, "How Miro fixed AI canvas editing" | Engineering account of how Miro made agents read and edit boards reliably |
| Kasper Marx Andersen, Miro board generation and widget creator case studies | How generated boards were judged, styled and prompted |
| tldraw Office (site and agent docs), demo by Max Drake | A file-based whiteboard that Claude Code, Codex and others edit directly |
| Rounds, by Kris Puckett | Everything a user's Claude Code sessions produce, on one local canvas |
| Magic Patterns demo | Drop a requirements PDF on the canvas; the agent reads it as context |
| Dan Billson, "tracing paper experiment" | A translucent sheet dragged over an image redraws what is under it as a line tracing |
| Mainframe, Dessn | A running product (web or iOS) as live frames on a design canvas |

### 7.2 Findings

**Agents edit the canvas as text, in formats they already know, through very few tools.** This is the central lesson of the Miro account.

- Miro had grown more than 50 canvas-editing tools, one pipeline per object type. Agents called them with wrong parameters or invented tools that did not exist.
- The replacement lets the agent read part of the board as text, change the text, and write it back. Miro first tried a custom format, then switched to ones models are trained on: SVG, HTML, Mermaid and Markdown.
- Each object type needs a **lossless translator** to and from that text. Without one, every round trip degrades the board.
- Going from 50 tools to 3 more than halved tool-call errors. Miro reports week-one retention of its MCP server up by over 50% and weekly use tripled.

**Agents read a scoped part of the board, not all of it.** Miro treats board content as clusters with semantic labels, forming a tree the agent can zoom into and edit in part. Kasper's rule of thumb is the same: what is selected, what is nearby, and what just changed.

**Layout problems are solved in tooling, not in the prompt.** Miro built a size estimator so the agent knows how big a table will be before placing it. tldraw Office warns the agent when an edit leaves text crossing a border or a card outside its frame, and has it screenshot its own work.

**The chat panel tested badly; comments did not.** Monika Pawlak's experiments, in order:

1. A multiplayer chat panel. User tests met scepticism: "I don't come to Miro to chat."
2. Agents in comments. Comments are already attached to a thing on the board, so they carry its context.
3. Short messages beside the cursor, with a small model deciding whether the agent is being addressed. In the prototype it offers help above a score of about a third and acts only near 0.86.
4. "Cursor Town": no chat at all. The user writes a goal on the board and a team of agents works on it, asking questions as sticky notes.

Experiments 3 and 4 had not been tested with users when she wrote. tldraw Office and Rounds both ship the comment pattern: pin a note, and the agent makes the change, replies in the thread and resolves it.

**A canvas lets you review in parallel.** Max Drake's point is that chat makes you work in series and scroll back for old results, while a canvas shows a grid of variants at once. Kasper adds that the rejected versions stay beside the chosen one, with the brief they came from. Rounds lets you drag a result over the one it replaced to compare them, and step back to any earlier day.

**A generated board should be a place to work.** Kasper's quality scale for Miro's generated boards has five steps: useful content, the right formats, clear layout, room left for people, and a next step. On formats, a kanban drawn from rectangles "is just a picture of a kanban board"; the agent should use the real widget.

**Prompting lessons from the same work:**

- Rules work as defaults, not bans. Told that some lines could break a board, the model stopped drawing lines.
- Examples get copied whole, mistakes included.
- Describing a style worked better than giving exact colour values.
- Layout guidance made results worse than no guidance. Every instruction should be tested against having none.
- Asking the agent what was confusing about the tools found real inconsistencies.

**Quality is judged from pictures, in bulk.** Miro's "Board Lab" runs a fixed panel of prompts and shows dozens of resulting boards side by side, with blind comparison. Scripted checks catch overlaps; model judges score against a rubric.

**The user's own agent is the client.** Miro, tldraw Office, Dessn and Rounds all expose the canvas to Claude Code, Codex or Cursor, mostly through an MCP server. Monika mentions a user who writes prompts on sticky notes that Claude picks up that way.

**Speed changes the interaction.** Kasper describes a fast model putting the structure on the board at once while a slower one fills it in. Monika's demo shows a progress chip ("Building 3 of 5 · Show me") that jumps to where the agent is working.

### 7.3 What transfers to SemPKM

| Idea | SemPKM today | NG move |
|---|---|---|
| Few tools over a text format | The in-app model can emit one operation, `spawn_cluster`, creating at most 8 drafts. The MCP server has 12 tools for objects, edges, SPARQL and lint, and none for the canvas. | Add a small set of canvas tools to the MCP server: read a scoped region, apply a patch, check the result. Do not grow a bespoke operation per feature. |
| Lossless translator | JSON Canvas export and import already round-trip SemPKM canvases, including RDF links and frame configuration. | Use that as the agent's text format, with Markdown for bodies. Decide whether Mermaid is offered for structure (section 12). |
| Scoped reading | Context scope is wired cards, the whole canvas, or nothing. | Add selection, one frame, a card's neighbourhood, and "changed since". Frames and RDF types supply the cluster labels for free. |
| Tooling catches layout faults | The client places spawned cards itself: one column to the right of the AI note, each moved down to a free slot at a default size. The model never chooses a position and gets no feedback. | Once the agent can place and move things, return size and overlap warnings from the patch tool, and offer a rendered image of the affected region. |
| Comments as the task queue | No comments. The AI Convo note is a chat thread inside a card. | A pinned note on a card, edge or frame that an agent can act on, answer and resolve. Useful to a single user as a to-do addressed to the agent. |
| Parallel review | Spawned drafts fan out from the AI note. | Lay alternatives out as a labelled grid in a frame, keep the prompt and rejected versions beside the result, and add drag-to-compare. |
| Real widgets | Drop-to-Assert frames, query frames and live embeds exist, but the model cannot create them. | When asked for a board or a plan, the agent builds Drop-to-Assert frames that write properties, and leaves empty drafts and a next step. |
| Visual evaluation | Playwright screenshot specs exist for the canvas. | A fixed prompt panel, contact sheets of results, and scripted overlap checks, before any prompt change ships. |
| Tracing paper | Lenses are proposed as canvas-wide toggles (Pillar C). | A lens as a draggable sheet: cards under it show another view, such as inferred edges only, SHACL violations or provenance. |
| Dropped document as context | Dragging an object onto an AI note wires it as context. | The same for file and PDF nodes once they exist (Pillar B). |

### 7.4 What does not transfer

- **The multiplayer argument.** Much of the case for AI on a canvas in these sources is that a team can watch it work. SemPKM is single-user. What carries over is the agent as a second collaborator whose work is visible and reviewable.
- **Autonomous agent teams.** Untested with users by its own author, and at odds with the caution in sections 5 and 6.
- **Generated mini-apps on the board.** Miro's widget creator and tldraw's file scripts run arbitrary code. SemPKM enforces a strict script policy. The fitting version is a declarative block bound to a query.
- **Live product frames** (Mainframe, Dessn). These are design tools for software teams. The one reusable idea is duplicating a frame to branch a variant.

---

## 8. Where the tracks agree

| Theme | Lucid | Obsidian | Community | ToFT | Reading |
|---|:-:|:-:|:-:|:-:|---|
| Shapes, colour, untyped arrows | ✓ | ✓ | ✓ | ✓ | Unanimous. Also the ToFT answer to premature structure. |
| Edge editing: label, style, routing, delete | ✓ | ✓ | ✓ | | Table stakes. |
| Align, guides, tidy, clipboard, z-order | ✓ | ✓ | ✓ | | Table stakes. |
| Image / PDF / link nodes | ✓ | ✓ | ✓ | ✓ | Needed for moodboards, literature work and import fidelity. |
| Find, jump, scale | ✓ | ✓ | ✓ | | Required before canvases grow. |
| Image export | ✓ | ✓ | ✓ | | Also answers lock-in fear. |
| Data-driven appearance | ✓ | ✓ | ✓ | ✓ | **Our best differentiator**: Lucid gates it, Obsidian hand-rolls it, Tinderbox proved it. |
| Live query frames with a refresh policy | ✓ | ✓ | ✓ | ✓ | Extends what exists. |
| Presentation / trails | ✓ | ✓ | ✓ | ✓ | Trails as graph resources go beyond slide mode. |
| Canvas ↔ outline / document | | ✓ | ✓ | ✓ | Gives the canvas an output. |
| History and snapshots | ✓ | | ✓ | ✓ | The event log is an unused asset here. |
| Ink | ✓ | ✓ | ✓ | ✗ | Highest demand, highest cost and risk. Defer; see section 12. |
| Real-time collaboration | ✓ | | | | Not wanted for single-user PKM. |
| More AI | ✓ | ✓ | ✗ | ✗ | Vendors push it; users and researchers are wary. Keep it narrow. |

Track 5 is not a column here because it covers one theme only. It does not change the last row: its authors build AI canvases for a living. What it adds is *how* to do the narrow version well — agent access through a few text-based tools, comments in place of chat, and review side by side. It also independently supports three rows above: data-driven appearance (the tracing-paper lens), history and snapshots (Rounds), and presentation of alternatives.

---

## 9. What Spatial Canvas NG looks like

Six pillars. The first two close the gap; the next three are the lead; the last is deliberately small.

### Pillar A — Canvas craft

The behaviours every diagramming user assumes.

- **Selection and clipboard.** Ctrl+A, Ctrl+C / X / V, Ctrl+D, Alt-drag duplicate. Pasting text makes a draft, a URL makes a link card, an image makes an image node. A persistent **shelf** carries cards between canvases.
- **Context menu** on canvas, cards, edges and frames. Right-click stops panning.
- **Arrangement.** Smart guides with spacing readouts, object snapping, align and distribute, "tidy selection" with minimal movement, z-order, lock, and Ctrl+G grouping without a frame.
- **Edges become objects.** Hit-testable and selectable. Editable label that can be dragged along the path. Per-edge routing (curved, straight, elbow) with waypoints. Arrowhead choice (none, one, both). Reconnect by dragging an endpoint. Anchors float to the nearest side.
- **Deleting an edge is two-mode**, mirroring demote: *hide on this canvas* (default) or *remove the relationship from the graph* (through the event log, undoable).
- **Find.** Ctrl+F across titles and bodies, jump to result, zoom to selection, and an outline panel listing frames and cards.
- **Input.** Two-finger scroll pans, Ctrl/Cmd+scroll and pinch zoom, space-drag and middle-drag pan, `touch-action` set so tablets can at least view and lightly edit.
- **Frames.** Rename, reconfigure, colour, collapse, nest.
- **Scale.** Off-screen culling and incremental edge updates, with a stated target (for example, 1,000 cards at interactive frame rates).

### Pillar B — A freeform vocabulary

New canvas-only node kinds that sit beside drafts and stickies and never touch the graph unless promoted.

| Kind | Behaviour |
|---|---|
| **Shape** | Rectangle, rounded, ellipse, diamond, pill, parallelogram, cylinder, document. Centred text. Fill, border and text colour from a small theme-aware palette. |
| **Text** | A bare label or heading with no card chrome. |
| **Annotation arrow** | An edge kind with no predicate. Free-text label. Connects anything, including frames. |
| **Image** | Paste or drop. Stored as an attachment. |
| **Link card** | A URL with title and preview. |
| **File / PDF** | A page thumbnail first; reading and highlighting later (Pillar F). |

Three design points make this more than a Lucidchart imitation:

- **Shapes are proto-types.** A Mental Model can declare a default shape for a type — a diamond for Decision, a cylinder for Dataset. Promoting a diamond then suggests Decision; an object card can optionally render in its type's shape. Three similarly styled drafts can be offered as a proposed new type.
- **Annotation arrows are upgradeable.** Selecting one between two object cards offers the predicate picker. If the label reads "supports", the matching predicate is ranked first.
- **Colour finally renders**, which also restores colours from imported Obsidian canvases.

Mermaid deserves a place here: paste Mermaid text and get native shapes and arrows, and render Mermaid blocks inside card Markdown.

### Pillar C — The semantic lens

The graph styles and populates the canvas instead of gating it.

- **Style rules.** A condition — type, property test, node degree, frame membership, SHACL violation, or a SPARQL `ASK` — maps to a visual channel: colour, badge, icon, shape, opacity, edge style. Each rule shows a match count. A **legend is generated automatically** and stored on the canvas. Rule sets are named lenses the user toggles ("by status", "stale", "inferred only").
- **Card fields.** Choose which properties appear as chips, per type or per card. A numeric property can render as a progress bar.
- **Edge filters.** Show or hide by predicate; toggle inferred, inverse and transitive edges.
- **Lens sheets.** A lens can also be a translucent sheet dragged over part of the canvas, changing how the cards beneath it are shown and leaving the rest alone.
- **Live frames.** Refresh policy of automatic, manual or frozen. New matches arrive in the frame's parking strip; cards that stop matching ghost out rather than vanish. The query decides membership; the user owns positions.
- **Frame layouts.** Grid, kanban columns by property, table, and a timeline axis by date property.
- **Generated diagrams.** Tree from any transitive predicate. Class diagram from a Mental Model's SHACL shapes. "Brain layout": recentre on a card with predicates mapped to compass directions.
- **Aggregation at Macro zoom.** Clusters collapse into type-level nodes with counts and bundled edges; click to step back down.

### Pillar D — Incremental formalization

Promotion today is one step for one card. NG makes structure something the canvas offers.

- **Structure lens.** A toggle that outlines lists, stacks and clusters detected from layout and offers a frame, an ordering, or a batch of triples. Nothing is written until accepted; acceptance is one event-log batch.
- **Tentative membership.** A card overlapping a Drop-to-Assert frame's border is a dashed candidate.
- **Batch promote** a selection or a frame's contents, with shared type and property defaults.
- **Extract property.** Turn selected text in a draft into a property chip without promoting the whole card.
- **Assert-vs-graph diff.** A panel listing what this canvas implies that the graph does not yet hold.
- **Stamp a pattern.** When the same arrangement recurs — a claim above two evidence cards — offer it as a reusable template.
- **Discourse pack.** Question, Claim, Evidence, Source as a Mental Model, with a pinned focus question and a parking-lot frame on every synthesis canvas.

### Pillar E — Time and narrative

- **Trails.** A `Trail` is an RDF resource with ordered stops (card or frame, viewport, optional narration). It plays as a presentation with arrow keys, branches, and exports as an outline. Cards show which trails pass through them. This covers presentation mode and goes past it.
- **Linearize.** Turn a trail, frame or mind-map tree into a draft document with links back to the cards. Paste an indented outline to get a tree.
- **Snapshots.** Named versions with restore, and a "since your last visit" highlight.
- **Canvas timeline.** Scrub through how a board evolved; ask of any card "when was this placed, moved, promoted?" This needs canvas edits recorded as operations rather than whole-document snapshots — see section 12.
- **Reach.** Embed a canvas in a dashboard or object page; deep-link to a card or frame; open a canvas from its IRI anywhere in the app.
- **Export.** PNG, SVG and PDF of the canvas, a frame or a selection; copy as image. The JSON Canvas dialog states plainly what other apps will not understand.

### Pillar F — Sources, and the agent as a visible collaborator

Kept small on purpose. The AI items follow Track 5: fewer, more general tools, and work that lands on the board where it can be reviewed.

- **Source-linked excerpts.** Highlight in a PDF or web clip, drag the highlight to the canvas, and the card keeps a pointer to the exact span. This is the most-praised Heptabase interaction, and it connects to the existing [RSS reader and Hypothesis research](rss-reader-hypothesis-integration.md).
- **Narrow to section.** Place one heading or block of a long object instead of the whole body.
- **Canvas tools on the MCP server.** Three tools — read a scoped region, apply a patch, check the result — over the JSON Canvas text form. The user's own agent (Claude Code, Codex, Cursor) and the in-app AI note use the same path. This replaces growing `canvas_ops` one operation at a time.
- **Scoped context.** Selection, a frame, a neighbourhood, or what changed since a given time.
- **Checked edits.** The patch tool reports overlaps and cards outside their frame, and can return an image of the region, so the agent fixes layout before it reports done.
- **Everything tentative and undoable.** Agent output is provenance-stamped, visually distinct until the user edits it, and applied as one batch in the event log. When asked for a plan or a board, the agent builds real Drop-to-Assert and query frames and leaves room to work.
- **Pinned notes as the task queue.** A note pinned to a card, edge or frame that an agent acts on, answers and resolves.
- **Variant grids.** Alternatives arrive as a labelled grid with the prompt and earlier attempts beside them; drag one over another to compare.
- **Lens frames.** Drop cards into "extract claims" or "find counter-evidence" and get drafts out.
- **Graph-grounded nudges.** "This claim has no opposing evidence"; "these two clusters share no edge". Dismissible, never blocking.
- **A visual evaluation harness.** A fixed set of prompts, contact sheets of the resulting canvases, and scripted overlap checks, run before any prompt or tool change ships.

---

## 10. Sequencing

Ordered by dependency and by how much each stage changes first impressions. No effort estimates are attached; sizing needs a design pass per item.

| Stage | Contents | Why here |
|---|---|---|
| **NG-0 Hardening** | The seven defects in section 2.3; trackpad and wheel input; right-click; arrow-nudge for multi-select; broader e2e coverage | Data-loss and scale defects undermine everything built on top. All are small. |
| **NG-1 Craft** | Pillar A, plus colour rendering and frame rename / recolour / collapse | Removes the first-minute walls. Edge hit-testing is the prerequisite for most of Pillar B and C. |
| **NG-2 Vocabulary** | Shapes, text, annotation arrows, image and link nodes, PNG / SVG export, Advanced Canvas import mapping, Mermaid paste | The user-visible "it's a diagramming tool now" release. Needs the document schema extension in section 12. |
| **NG-3 Lens** | Style rules and legend, card fields, edge filters, live frames with refresh policy and layouts, general auto-layout | The differentiating release. Depends on colour and shape channels from NG-1 and NG-2. |
| **NG-3a Agent access** | Canvas read / patch / check tools on the MCP server, scoped context, layout warnings, the evaluation harness | Can run alongside NG-3 once the NG-2 schema is settled, since it touches the backend and the text format, not the canvas UI. |
| **NG-4 Formalize and narrate** | Trails, linearize, snapshots, batch promote, structure lens, tentative membership, discourse pack, canvas embeds and deep links, pinned notes, variant grids | Gives the canvas outputs and makes structure cheap. |
| **NG-5 Later** | Canvas timeline, source-linked excerpts, lens frames and lens sheets, generated diagrams, Macro aggregation, ink | Each needs its own research or infrastructure. |

If only one thing ships after hardening, it should be **edge editing plus shapes and colour**: that is the overlap of all four tracks and the smallest change that makes the canvas feel complete.

---

## 11. What not to build

- **Real-time collaboration, cursors, voting, timers, reactions.** Out of scope for single-user PKM.
- **Enterprise notation packs** (AWS, Cisco, ArchiMate, full BPMN). SVG import and a handful of basic shapes cover the long tail.
- **Visio, Gliffy, OmniGraffle import.** Mermaid and Advanced Canvas import give more value per effort.
- **Master pages, page sizes, print layout.**
- **A global graph view inside the canvas.** The evidence favours local neighbourhoods and hierarchy.
- **Canvas programming** — formulas on edges, loops, runnable pipelines. Research prototypes that tried it confused users. Revisit only on demand.
- **A general "AI, organise my canvas" button.** Narrow instruments instead.
- **A bespoke AI operation per canvas feature.** Miro reached 50 such tools before replacing them with 3.
- **Autonomous agent teams on the board.** Unproven even by their proponents.
- **Generated script widgets.** They conflict with the strict script policy. Declarative, query-bound blocks only.
- **Novel gestures.** Use the conventions people already know from Lucid, Figma and Obsidian.

---

## 12. Open decisions

1. **Modifier keys.** `Alt` means free placement today and duplicate everywhere else. Recommendation: move snap override to Ctrl/Cmd and give Alt-drag to duplicate. `Tab` both spawns a child and cycles selection; recommendation: keep Tab for mind-map children and move traversal to arrow keys with a modifier.
2. **Plain drag on empty canvas.** Today it pans and Shift-drag selects. Once two-finger scroll and space-drag pan, plain drag could become marquee select, as in Lucid and draw.io. This changes muscle memory for current users.
3. **Document schema.** NG-2 needs new fields: node `shape`, `style`, `zIndex`, `locked`, `groupId`; edge `routing`, `waypoints`, `style`, `fromEnd` / `toEnd`, and an `annotation` edge kind. Recommendation: align names with Advanced Canvas `styleAttributes` where possible so import and export are a mapping, not a translation.
4. **Operation log versus snapshots.** Canvas history, the timeline scrubber, structure-lens provenance and reliable conflict handling are all much easier if canvas edits are stored as operations. That is a larger change to persistence, which is a JSON document in `user_settings` today. It can be deferred past NG-3, but the decision affects how snapshots are built in NG-4.
5. **How much canvas structure belongs in RDF.** Only object references are synced today. Trails and style rules are natural graph resources. Positions and shapes probably are not. Frame membership is the interesting middle case.
6. **Ink.** It is the single most-requested canvas feature in the Obsidian community, and the most cautioned-against in the tools-for-thought retrospectives. Recommendation: defer, and when it comes, ship a pen and highlighter annotation layer on desktop with conventional gestures before any tablet-first work.
7. **Multi-user visibility.** Canvases are private per user but their RDF resource is global. Fixing the IRI collision (defect 5) forces a decision on whether canvases can be shared read-only.
8. **Attachment storage** for image and file nodes, and its size limits.
9. **The agent's text format.** JSON Canvas is already lossless for SemPKM canvases, but Miro's result came from formats models know best (SVG, HTML, Mermaid, Markdown). JSON Canvas is a published spec, yet far less common in training data. Recommendation: start with JSON Canvas plus Markdown bodies, measure error rates with the evaluation harness, and add a Mermaid view for structure only if needed.
10. **Whether pinned notes are a general comment feature** or only an agent task queue. The first is more work and more useful; the second is enough for the agent pattern.

---

## 13. Evidence quality and sources

**How this was produced.** Four research agents and one code-audit agent ran in parallel on 2026-11-30. Their findings were combined here; the code defects in section 2.3 were re-checked directly against the source.

Track 5 was added on 2026-12-01 by reading one thread on X and following its links by hand.

**Limits to keep in mind.**

- **Reddit** was not reachable directly. Threads were read through the Arctic Shift archive, so scores are as archived. Several subreddits (r/logseq, r/tana, r/AnytypeIO, r/capacities, r/ADHD among them) timed out and are not represented. Evidence about visual thinkers with ADHD is thin.
- **r/PKMS** canvas threads are heavily vendor-seeded and were discounted.
- **Kosmik, Napkin, Scrintal, TheBrain, Xmind and Muse** have little independent 2024–26 discussion in what was retrieved.
- **Lucidchart.** UML / AWS library details, transparent PNG export and some competitor features (smart guides in FigJam, Miro, Whimsical, Excalidraw) were recalled rather than verified from a primary source.
- **Obsidian plugins.** Canvas Candy specifics, Cannoli's colour schema and several smaller plugins were recalled rather than verified.
- **Tools for thought.** The learning-science and AI-homogenisation studies (Karpicke & Blunt, Schroeder et al., Kosmyna et al., Doshi & Hauser, Lee et al.) were seen as search abstracts only; verify before quoting figures. Sketchpad, Dynamicland, Pad++ and ZigZag were not read and are not relied on.
- **Defect 2** (the 100-IRI cliff) is inferred from code, not reproduced.
- Product version numbers and release dates for late 2026 are as reported by the vendors' pages on the day of research.
- **Track 5** rests on about ten sources chosen by one person, most of them by employees of Miro or tldraw describing their own work. Miro's retention and error-rate figures are self-reported. The demos are short videos, examined as still frames, so what they show in motion was not seen. Mainframe's site is a waitlist page with no detail. X hides replies from logged-out readers; the thread was read through the FxTwitter mirror.

**Key sources.**

*Lucidchart and diagramming*
- Lucid help centre: lines (`16157138194836`), organize and arrange (`14589107304468`), conditional formatting (`16293796201108`), link data (`16493391394068`), actions (`15059514038420`), layers (`16296419779476`), find and replace (`25346550290068`), keyboard navigation (`30939569926164`) — all under `https://help.lucid.co/hc/en-us/articles/`
- https://lucid.co/blog/announcing-the-next-generation-of-lucidchart
- https://www.drawio.com/docs/features/ and https://www.drawio.com/blog/waypoints-connectors.html
- https://help.figma.com/hc/en-us/articles/1500004414542
- https://whimsical.com/releases/year/2026
- https://tldraw.dev/features/composable-primitives/drawing-and-canvas-interactions

*Obsidian*
- https://obsidian.md/help/plugins/canvas and https://obsidian.md/roadmap/
- https://jsoncanvas.org/spec/1.0/ and https://github.com/obsidianmd/jsoncanvas/issues
- https://github.com/Developer-Mike/obsidian-advanced-canvas
- https://github.com/aarongilly/obsidian-semantic-canvas-plugin
- https://github.com/zsviczian/excalibrain and https://github.com/zsviczian/obsidian-excalidraw-plugin
- https://github.com/SkepticMystic/breadcrumbs, https://github.com/HEmile/juggl, https://github.com/DeabLabs/cannoli
- https://forum.obsidian.md/c/feature-requests/8/l/top?period=all&tags=canvas

*Community*
- Obsidian forum topics 50245 (ink), 49697 and 49619 (first-class canvas), 6994 (link types), 1423 (saved positions), 49542 (collapsible groups), 51936 (find), 54379 (SVG export), 51614 (canvas embeds) — `https://forum.obsidian.md/t/<id>`
- Logseq forum topics 35111 (edges as relationships), 17908 (whiteboard to document), 26663 (data loss) — `https://discuss.logseq.com/t/<id>`
- https://community.anytype.io/t/1389
- https://news.ycombinator.com/item?id=39670922
- https://github.com/toeverything/AFFiNE/issues/13782

*Agents on the canvas*
- Thread: https://x.com/KaAnDK/status/2127682006402367998
- Kasper Marx Andersen: https://www.kasper.website/articles/a-love-letter-to-the-infinite-canvas, https://www.kasper.website/work/miro-board-generation, https://www.kasper.website/work/miro-widget-creator
- Monika Pawlak: https://monika.fyi/writing/agents-as-collaborators-not-chatbots
- Joe McLean: https://joemclean.substack.com/p/how-miro-fixed-ai-canvas-editing
- tldraw Office: https://office.tldraw.com, https://office.tldraw.com/docs/agents, https://office.tldraw.com/docs/agent-collab
- Max Drake: https://x.com/max__drake/status/2123860196292538557
- Rounds: https://x.com/krispuckett/status/2123811826895036437 and https://github.com/krispuckett/rounds
- Magic Patterns: https://x.com/magicpatterns/status/2123099032088109470
- Dan Billson: https://x.com/danbillson/status/2125227954401656897 and https://pg.dnbls.com/paper
- Mainframe: https://x.com/jsngr/status/2126353170980897279; Dessn: https://x.com/eminimnim/status/2122350451655864466

*Tools for thought*
- Shipman & Marshall, "Formality Considered Harmful": https://people.engr.tamu.edu/shipman/formality-paper/harmful.html
- Marshall & Shipman, "Searching for the Missing Link" (1993): https://people.engr.tamu.edu/shipman/viki/papers/ht93/ht93.html
- VKB, "Analytic Workspaces": https://people.engr.tamu.edu/shipman/vkb/www2000.htm
- Bush, "As We May Think" §7: https://www.w3.org/History/1945/vbush/vbush7.shtml
- Victor, "Up and Down the Ladder of Abstraction": https://worrydream.com/LadderOfAbstraction/
- Kirsh, "The Intelligent Use of Space": https://interactivity.ucsd.edu/articles/Space/AIJ.html
- Bernstein, "More Map Grammar": https://www.markbernstein.org/Mar10/MoreMapGrammar.html
- Chan et al., "Steps Towards an Infrastructure for Scholarly Synthesis" (2024): https://arxiv.org/html/2407.20666v2
- Novak & Cañas, concept map theory: https://cmap.ihmc.us/docs/theory-of-concept-maps
- Matuschak & Nielsen (2019): https://numinous.productions/ttft/
- Appleton, "Squish Meets Structure": https://maggieappleton.com/squish-structure/
- Ink & Switch: https://www.inkandswitch.com/muse/, https://www.inkandswitch.com/capstone/, https://www.inkandswitch.com/crosscut/, https://www.inkandswitch.com/potluck/
- Wiggins, Muse retrospective: https://adamwiggins.com/muse-retrospective/
- Suh et al., Sensecape: https://arxiv.org/html/2305.11483v2
- Sarkar, "AI Should Challenge, Not Obey": https://arxiv.org/html/2411.02263v2
