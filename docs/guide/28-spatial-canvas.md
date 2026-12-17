# Chapter 28: Spatial Canvas

The **Spatial Canvas** is an interactive, infinite freeform workspace for visual thinking, mind-mapping, knowledge graph exploration, and AI-assisted synthesis. Unlike the auto-arranged Graph View, a Spatial Canvas lets you combine permanent RDF objects from your knowledge graph with lightweight **Ephemeral Drafts**, **Yellow Sticky Notes**, **Smart Frames**, **AI Convo Notes**, **Live Embeds**, **htmx Live Blocks**, and **Nested Canvas Portals** on one continuous board.

![Spatial Canvas 2.1 overview with RDF cards, curved parallel edges, inline Markdown with wikilinks, and interactive minimap](images/23-spatial-canvas-overview.png)

---

## Opening a Spatial Canvas

You can open a Spatial Canvas in any of three ways:

- **Explorer sidebar** — Expand the **CANVASES** section in the Explorer to click any saved canvas session (with its card count badge), click **New Canvas** (`+`), or rename/delete existing sessions inline.
- **Workspace Home** — Click the **Spatial Canvas** quick action card or pick a canvas from the **Saved Spatial Canvases** list.
- **Command Palette** — Press `Alt+K` (or `F1`), type **Spatial Canvas**, and press `Enter`.

Each canvas runs as an independent tab in the editor area, so you can keep multiple saved canvases open side by side across split editor groups.

When a canvas is empty, it displays the hint *"Drag items from the Explorer or double-click to create a draft"* along with the three shortcuts worth learning first (`/` to insert anything, `Tab` to branch a mind-map, `Ctrl+F` to find).

---

## The Toolbar & Floating Dock

The board runs edge to edge and every control floats above it on a translucent **island**, so the canvas itself always gets the full tab:

- **Top-left — canvas identity:** the **canvas switcher** (shows the current canvas name; pick another saved canvas or **New canvas**), the auto-save indicator (a status dot plus `Draft`, `Unsaved`, `Saving…`, `Saved`), and **Undo / Redo**.
- **Top-right — actions:** **Save**, **Save as…**, **Export**, and **`⋯` (More)**.
- **Left — tool rail:** icon buttons grouped by purpose. *Navigate:* **Find**, **Outline**, **Shelf**. *Arrange:* **Tidy**, **Arrange**, **Layout**. *Lens:* **Lenses**, **Edges**, **Structure**, **Clusters**. *Formalize:* **Formalize**, **Sources**, **Diagram**. *Time:* **Trails**, **Snapshots**, **Timeline**.
- **Bottom-center — creation dock:** **Draft**, **Sticky**, **Shape**, **Arrow**, **Frame**, **Embed**, **Ink**, and **AI Convo**.
- **Bottom-right — view:** the **Minimap** toggle, **Zoom** (`−` / `100%` / `+`), **Fit**, and the **Macro / Meso / Micro** semantic zoom control. The minimap sits directly above it.

Rail and dock buttons are icon-only; hover (or keyboard-focus) any button for a tooltip with its name, a one-line description, and its shortcut. Menus opened from the dock rise above it and menus opened from the rail open to its right, so they never cover the button you clicked.

| Control | Action |
|---------|--------|
| **Auto-save pill** | Shows live persistence state (`Draft`, `Unsaved`, `Saving…`, `Saved`, or `Save failed`). Named sessions auto-save 2 seconds after edits. |
| **Undo / Redo** | Step backward (`Ctrl+Z` / `Cmd+Z`) or forward (`Ctrl+Shift+Z` / `Ctrl+Y`) through up to **40 history snapshots**. |
| **Draft** | Place a new Ephemeral Draft card in the viewport. |
| **Sticky** | Place a warm amber/yellow Quick Sticky note (`/sticky`). |
| **AI Convo** | Create a new **AI Convo Note** (`✨ AI Convo` / `/convo`). |
| **Frame** | Open the **New Smart Frame** popover (`Group`, `SPARQL Pull`, or `Drop-to-Assert`). |
| **Tidy** | Auto-arrange ephemeral mind-map trees into a clean horizontal hierarchy without moving RDF cards or Smart Frames. |
| **Arrange** | Align (`left`/`center`/`right`/`top`/`middle`/`bottom`), distribute (`horizontal`/`vertical`), **Tidy Selection**, `zIndex` ordering, lock/unlock, and `Ctrl+G` grouping. |
| **Find** | Open the in-canvas Find bar (`Ctrl+F` / `Cmd+F`) to match card titles and bodies, step Next/Prev, and zoom to selection. |
| **Outline** | Toggle the floating Outline panel listing all frames (including nested frames) and cards for instant jump navigation. |
| **Shelf** | Toggle the **Cross-Canvas Shelf** drawer to stage cards and place copies across different canvas sessions. |
| **Macro / Meso / Micro** | Jump directly to the **Macro** (`42%`), **Meso** (`75%`), or **Micro** (`105%`) semantic zoom tier. |
| **Minimap toggle** | Show or hide the floating interactive SVG minimap. |
| **`-` / `100%` / `+`** | Zoom out, inspect the current zoom percentage, or zoom in (30%–250%). |
| **Fit** | Compute the exact bounding box of all cards and frames (including negative coordinates) and zoom to fit inside the area not covered by the floating controls. Zoom buttons, **Fit**, and the semantic zoom tiers glide to their target (instant when *reduce motion* is enabled). |
| **Embed** | Open the 5-tab Embed Picker (**Views**, **Dashboards**, **Queries**, **Blocks**, and **Portals**). |
| **Canvas switcher** | Switch between saved canvas sessions or start a **New canvas**. |
| **Save** | Save the current canvas (`Ctrl+S` / `Cmd+S`). Prompts for a session name if the canvas is still an unnamed draft. |
| **Save as…** | Save a copy of the current canvas under a new session name. |
| **`⋯` (More)** | Open **Canvas Interop & Portals** (`Export .canvas`, `Import .canvas…`, `Insert Canvas Portal…`). |

---

## Core Navigation, Selection & Editing

### Infinite Pan, Zoom & Grid Placement

- **Pan:** Click and drag on empty canvas space (left or middle mouse button — right-click never starts a pan), or use two-finger trackpad scroll to pan in any direction. The subtle 24-pixel dot grid and infinite world-transformed SVG edge layer scale and pan in lockstep, so cards and edges placed at negative coordinates or far from the origin never clip.
- **Zoom:** Hold `Ctrl`/`Cmd` while scrolling (or pinch-to-zoom on a trackpad) to zoom smoothly toward the cursor (30%–250%), or use `-`, `+`, **Fit**, and the **Macro / Meso / Micro** buttons.
- **Drag cards:** Drag any card to reposition it; positions snap to a 24-pixel grid for clean alignment. Hold **`Ctrl`/`Cmd`** while dragging to override grid snap for free unsnapped placement, or **`Alt`-drag** to duplicate the card as you drag.
- **Resize cards:** Hover over a card to grab its right edge, bottom edge, or bottom-right corner handle (24-pixel grid snapping; minimum 160 × 80 px; unresized default width is 260 px).

### Selection, Multi-Select & Deletion

- **Select a card:** Click any card to select it. Selecting an RDF card automatically syncs the workspace's right-hand **Details** panel (Relations and Lint) to that object. Click an RDF card's **title** to open the object in its own editor tab.
- **Marquee multi-select:** Hold **`Shift`** and drag across empty canvas space to draw a selection marquee around multiple cards.
- **Toggle selection:** **`Shift+Click`** individual cards to add or remove them from the current multi-selection.
- **Move or delete together:** Drag any card in a multi-selection to move all selected cards together. Press **`Delete`** or **`Backspace`** (or click **`×`** on a card header) to remove selected card(s) from the canvas. Removing a card from the canvas never deletes the underlying RDF object from your knowledge base.
- **Keyboard nudging:** Use the **Arrow keys** to nudge all selected cards together by 24 px (`Shift+Arrow` nudges by 120 px; `Alt+Arrow` nudges by 1 px for fine alignment). Press **`Escape`** to clear selection.

### Auto-Save, Conflict Guard & 40-Step Undo/Redo (with Event Log Integration)

- **Debounced auto-save, tab-switch persistence & revision conflict guard:** Once a canvas is saved as a named session, layout and content mutations automatically persist after a 2-second debounce. The toolbar pill transitions through `Unsaved` → `Saving…` → `Saved`. Every save includes the session's `revision` counter so if another tab saves a newer version first (`409 Conflict`), SemPKM switches the pill to `Conflict` and warns you instead of silently overwriting newer work. Unsaved unnamed canvases show `Draft` until you click **Save** or **Save as…**, and switching to another workspace tab (such as an object editor) and returning to the Spatial Canvas tab preserves your unsaved cards, edges, selection, and undo history seamlessly until the canvas tab itself is closed.
- **Undo / Redo:** The canvas keeps a **40-step** undo/redo history of card, edge, and frame mutations (excluding small viewport pans so `Ctrl+Z` undoes real edits).
- **Event Log undo sync:** When a canvas action creates a backend RDF event — such as creating an RDF edge via the Predicate Picker (`edge.create`) or creating and linking a new object via **Connect & Create Node** — pressing **`Ctrl+Z` / `Cmd+Z`** both restores the previous canvas snapshot and automatically reverts that event in the triplestore via `POST /browser/events/{event_iri}/undo`. Likewise, clicking **Undo** on the toast notification or in the Event Log propagates back to remove the undone edge or node from the canvas.

---

## Adding Objects & Inline Markdown with `[[wikilinks]]`

### Dragging from the Explorer

Drag any individual object from the Explorer **OBJECTS** tree (or **FAVORITES**) onto the canvas to place it as a rich semantic RDF card with its Mental Model type accent color, Lucide icon, humanized type badge, and rendered Markdown body. Existing RDF relationships between cards on the canvas are discovered automatically in the background (`POST /api/canvas/batch-edges`).

If you drop an object that is already on the canvas, the existing card highlights with a pulse and you see *"Already on canvas"* instead of creating a duplicate. (Dropping an Explorer object directly onto an **AI Convo Note** wires it as AI context — see [AI Convo Notes](#ai-convo-notes--visual-context-wiring).)

### Inline Click-to-Edit Markdown & `[[wikilink]]` Autocomplete

You do not need to leave the canvas to edit card prose:

1. Click anywhere inside an expanded card's Markdown body (or click the **pencil icon** in the card header) to enter inline edit mode.
2. Edit the Markdown directly (on Ephemeral Drafts, a title input also appears above the body editor).
3. Type **`[[`** to open live **`[[wikilink]]` autocomplete** powered by `/api/objects/suggest`. Use `ArrowUp` / `ArrowDown` to choose a target object, `Enter` or `Tab` to insert `[[Title]]`, and `Escape` to dismiss the suggestions.
4. Press **`Ctrl+Enter` / `Cmd+Enter`** (or **`Ctrl+S` / `Cmd+S`**, or click **Save**) to commit, or **`Escape`** (or **Cancel**) to discard.

On RDF cards, saving an inline Markdown edit writes directly to the triplestore via `body.set` with an **Undo** toast. On Ephemeral Drafts, edits stay local to the canvas document.

### Clicking & `Alt+Click` Expanding `[[wikilinks]]`

Rendered links inside any canvas card support two modes:

- **Click a `[[wikilink]]`** — Opens the linked object in a workspace editor tab. Standard external `http(s)://` links open safely in a new browser tab (`Ctrl+Click` / `Cmd+Click` works natively without triggering inline edit mode).
- **`Alt+Click` a `[[wikilink]]`** — Expands the linked object **directly onto the canvas** to the right of the source card (snapped to the 24 px grid, nudging downward to avoid overlapping existing cards) and connects it with a **dashed wavy emerald arrow** labeled `[[link]]` originating from an anchor dot on the source card's edge. If the target object is already on the canvas, `Alt+Click` focuses and highlights that card and ensures the wikilink edge is displayed.
- **Ghost nodes:** Wikilinks pointing to objects not yet placed on the canvas also appear as clickable ghost previews — click a ghost node to materialize that object onto the canvas.

---

## Parallel Curved Edges, 3D Card Flip & Faceted Expand

### Parallel Curved Bézier Edges

When multiple relationships — or bidirectional edges — connect the same pair of cards, the SVG edge engine automatically fans them out symmetrically as smooth **quadratic Bézier curves** (44 px spacing) with centered labels so neither curves nor labels ever overlap. Self-loops arc cleanly off the top-right corner of the card.

Each relationship type has a distinct visual style:

| Edge Kind | Visual Style |
|-----------|--------------|
| **Asserted RDF edge** | Solid directed arrow with predicate label |
| **Inferred RDF edge** (`urn:sempkm:inferred`) | Styled inferred arrow with inferred label treatment |
| **Mirrored RDF edge** (`urn:sempkm:mirrored`) | Styled mirrored arrow for federated/mirrored data |
| **`[[wikilink]]` edge** | Dashed wavy emerald arrow with `[[link]]` pill and card-edge anchor dot |
| **Mind-map branch** | Dashed organic cubic Bézier curve |
| **Ephemeral link** | Dashed arrow connecting draft nodes |
| **AI Context Wire** | Dotted arrow with `context wire` pill |
| **AI Synthesized edge** | Dashed arrow from an AI Convo Note to spawned draft cards |

### 3D Flippable Cards (`F`) & Margin Notes

Click the **Flip** button in any card's header — or select a card and press **`F`** — to flip it in 3D (transitions respect `prefers-reduced-motion: reduce`):

- **Front face (RDF cards):** Type accent color bar, Lucide type icon, humanized type badge, compact SHACL property chips, and rendered/editable Markdown body.
- **Back face (RDF cards):**
  - **SHACL Property Table** showing explicit properties alongside OWL 2 RL inferred properties marked with a **`✦ OWL`** badge.
  - **Margin Notes** — an editable textarea for personal canvas-only annotations saved with the canvas session (never mutates the underlying RDF object).
  - **Copyable IRI pill** — click to copy the object's full IRI without cluttering the front face.
  - **↓ Demote to Draft** button (see [Safe 2-Mode Demote](#safe-2-mode-demote)).

Ephemeral Drafts flip to show **Margin Notes** and an **↑ Promote to RDF Store** button; AI Convo Notes flip to show their Context Scope, Wired Context Sources, Margin Notes, and **↑ Promote Thread to RDF Note**.

![3D-flipped RDF card showing properties and Margin Notes alongside a Smart Frame and Ephemeral Mind-Map Drafts](images/24-spatial-canvas-flip-mindmap.png)

### Neighborhood Expand (`+`) & Faceted Expand

RDF cards provide two expansion controls in the header:

- **Expand (`+`)** (or press **`Enter`** on a selected RDF card) — Loads all 1-hop neighbors (outbound and inbound) around the card. Click `(+)` again to collapse only the neighbors uniquely introduced by that expansion (shared neighbors remain intact).
- **Expand by relation** (circled `+` button next to `+`) — Queries `GET /api/canvas/expand-facets` and opens a **Faceted Expand** popover grouping 1-hop neighbors by **(predicate, direction)** with `→` (outbound) and `←` (inbound) arrows and item counts, plus an **Expand All** action. Click any single facet to pull only that relationship onto the canvas without flooding the board.

---

## Semantic Zoom (`Macro` / `Meso` / `Micro`) & Minimap

Spatial Canvas 2.1 adapts card density across **4 visual tiers** so large boards stay readable at any scale:

1. **Minimap (spatial overview):** The floating interactive SVG minimap in the bottom-right corner renders Smart Frames, type-colored RDF cards, dashed ephemeral drafts, and a live translucent teal viewport rectangle. Click or drag inside the minimap to pan smoothly across large canvases, or toggle it with the toolbar **Map** button.
2. **Macro (`< 50%`, toolbar preset `42%`):** High-level overview — card bodies, SHACL chips, and header action buttons hide so cards compact into bold, type-tinted title badges while Smart Frame titles counter-scale to stay crisp and readable.
3. **Meso (`50%–89%`, toolbar preset `75%`):** Balanced working view — displays type badges, compact SHACL property chips, and scrollable Markdown previews (`max-height: 240px`).
4. **Micro (`≥ 90%`, toolbar preset `105%`):** Full prose and editing view — displays unconstrained Markdown bodies, interactive wikilinks, inline editing, and full card detail.

Click **Fit** at any time to frame all cards and Smart Frames in the viewport automatically.

---

## Smart Frames (`Group`, `SPARQL Pull`, `Drop-to-Assert`)

**Smart Frames** are resizable, softly tinted containers that sit beneath cards and operate in three modes. Click **Frame** in the toolbar (or run `/frame` in the Slash Palette) to open **New Smart Frame**:

### 1. Group (`GROUP`)

A purely visual container for clustering cards — no triplestore queries or writes. Dragging a frame's header moves all cards enclosed within it together (hold **`Alt`** while dragging the header to reposition only the frame).

### 2. SPARQL Pull (`SPARQL PULL`)

A read-only live query container powered by `POST /api/canvas/smart-frame/query` and `GET /api/canvas/smart-frame/presets`:

- Configure a structured filter by **Object Type**, **Property**, and **Value** (enum properties show dropdown presets from your installed Mental Models), or supply a custom read-only `SELECT` SPARQL query.
- Click the **Refresh** button on the frame header to fetch matching RDF objects (up to 20 per pull by default, auto-expanding the frame into a clean 2-column grid, skipping duplicates already on the canvas, and hydrating RDF edges between cards).

### 3. Drop-to-Assert (`DROP-TO-ASSERT`) & Drop-to-Promote

A write-enabled semantic container bound to a target **Object Type**, **Property**, and **Value** (for example, `Task` · `Status` → `"In Progress"`):

- **Drop-to-Assert (RDF cards):** Dragging an existing RDF card (or dragging an object directly from the Explorer sidebar) over the frame highlights a preview pill (e.g., `Assert Status → "In Progress"`). Releasing executes `object.patch` via the Command API, updates the card's SHACL chip optimistically, refreshes the right-hand Details panel, and displays an **Undo** toast.
- **Drop-to-Promote (Ephemeral Drafts):** Dragging an Ephemeral Draft into a Drop-to-Assert frame shows `Promote + Assert → <Type>` and opens the **Promote to RDF Store** popover pre-populated with the frame's type and asserted property value.

---

## Magnetic Drag-to-Connect Ports & "Connect & Create Node"

Hovering any card reveals four **magnetic ports** along its top, right, bottom, and left edges. Drag from any port to draw a live curved connection wire:

### Dropping onto Another Card

- **RDF → RDF:** Opens the **Predicate Picker** popover (`GET /api/canvas/suggest-predicates`), ranking relationships by **SHACL** shape match (marked with a `SHACL` badge), **RBox** ontology/usage predicates, and common fallbacks (`dcterms:references`, `rdfs:seeAlso`, `skos:related`, `dcterms:isPartOf`, `prov:wasDerivedFrom`). Filter by typing, select with `Enter` or click, and SemPKM executes `edge.create` with an Undo toast (and `Ctrl+Z` Event Log undo).
- **Any card → AI Convo Note:** Creates a dotted **context wire** (`context-wire`) attaching the source card as live context for the AI Convo Note.
- **Involving an Ephemeral Draft:** Creates a dashed `ephemeral-link` edge on the canvas.

### Drag-to-Empty-Canvas ("Connect & Create Node")

Drag a magnetic port onto empty canvas space (at least 16 px away) to create and connect a new node in one motion:

- **From an RDF card:** Opens the **Connect & Create Node** popover at the drop position:
  1. Filter and select a SHACL-ranked **Relationship (Predicate)** — predicates with a SHACL `targetClass` automatically pre-select the matching **RDF Type**.
  2. Choose **RDF Object** (runs an atomic `@slot:new_node` batch of `object.create` + `edge.create` with Undo support) or **Ephemeral Draft** (creates a connected local draft).
  3. Enter a **Title** and click **Create & Connect**.
- **From an Ephemeral Draft:** Immediately spawns a connected child Ephemeral Draft (`mindmap-branch`) at the drop coordinates and focuses its inline title editor.

---

## Ephemeral Drafts, Quick Sticky & Mind-Mapping

Brainstorm freely on the canvas before committing structured objects to your RDF graph:

### Creating Drafts & the `/` Slash Palette

- Click **Draft** (slate scratchpad card) or **Sticky** (warm yellow/amber sticky note) in the toolbar.
- **Double-click** anywhere on empty canvas space to spawn a new Ephemeral Draft and start typing immediately.
- Press **`/`** anywhere on the focused canvas (outside text inputs) to open the keyboard-navigable **Canvas Quick Insert** Slash Palette:

| Command | Action |
|---------|--------|
| `/note` | Insert an **Ephemeral Draft** scratchpad card |
| `/sticky` | Insert a warm amber **Sticky Note** |
| `/mindmap` | Insert a **Mind-Map Root** card to start a collapsible idea tree |
| `/frame` | Open the **New Smart Frame** creator popover |
| `/object` | Search existing RDF objects (`/api/objects/suggest`) and place on canvas |
| `/convo` | Insert an **AI Convo Note** |
| `/portal` | Insert a **Nested Canvas Portal** linking to another saved canvas |
| `/import` | Open the **Import JSON Canvas 1.0 (`.canvas`)** dialog |

### Outliner Mind-Mapping Shortcuts & Auto-Tidy

When an Ephemeral Draft (mind-map or sticky card) is selected — or immediately while typing in its inline title field:

- **`Tab`** — Saves the current title (if editing), spawns a **child branch** to the right connected by a dashed `mindmap-branch` curve, and focuses the new child's title editor so you can mind-map continuously without reaching for the mouse. (Inside a non-empty body textarea, `Tab` inserts two spaces instead of leaving the canvas.)
- **`Enter`** — Saves the current title (if editing) and spawns a **sibling draft** below sharing the same parent. Press **`Shift+Enter`** in the title field to jump down into the card's Markdown body textarea.
- **Branch collapse/expand** — Any parent card with child branches displays a **`(N ▾)` / `(N ▸)`** button in its header to collapse or expand its entire descendant subtree.
- **Tidy** — Click **Tidy** in the toolbar to neatly arrange all ephemeral mind-map trees into a non-overlapping horizontal layout snapped to the 24 px grid. **Tidy** never moves RDF cards, stickies, AI Convo Notes, portals, live blocks, or Smart Frames.

### One-Click Atomic Promote

When an idea is ready to become a permanent semantic object:

1. Click **`↑ Promote`** on the draft card's badge row (or flip the card and click **`↑ Promote to RDF Store`**, or drop the draft into a Drop-to-Assert Smart Frame).
2. SemPKM calls `POST /api/canvas/suggest-promotion` to suggest the best installed **RDF Type** (honoring any target frame first, then inspecting checklist items, meeting terms, project keywords, etc.), pre-fill **SHACL properties** (including `#hashtags` found in the draft), and list connected RDF neighbors under **Upgrade Connected Links**.
3. Adjust the title, type, properties, or checked edges and click **Promote**.
4. SemPKM executes an atomic `@slot:prom_1` command batch (`object.create` + optional `body.set` + `edge.create`s), morphs the card in place into an RDF card (preserving its position and child links), upgrades checked edges to asserted RDF edges, and refreshes the Explorer tree and Details pane.

### Safe 2-Mode Demote

To detach an RDF card back into an ephemeral draft without risking accidental data loss, flip the card (`F`) and click **`↓ Demote to Draft`**. SemPKM queries `GET /api/canvas/inbound-count` to display how many objects in your graph link to it (along with sample referencing titles) and offers two explicit options:

1. **Detach to Local Draft Copy (Store intact)** — Default safe mode. Leaves the RDF object completely untouched in the triplestore and converts only the canvas card into a local editable draft (preserving title, Markdown, and margin notes).
2. **Detach & Archive in Store** — Marks the object as archived (`urn:sempkm:archived = true` via `object.patch`, undoable via the Event Log) and converts the canvas card to a local draft.

---

## AI Convo Notes & Visual Context Wiring

**AI Convo Notes** turn your canvas into an interactive, growing Markdown conversation grounded in the cards you visually wire to it. See also [Chapter 36: AI Features](36-ai-features.md#spatial-canvas-ai-convo-notes) for LLM provider setup details.

![AI Convo Note with Visual Context Wiring, streamed synthesis, and spawned draft cards](images/25-spatial-canvas-ai-convo.png)

### Creating & Wiring Context

Create an AI Convo Note by clicking **`AI Convo`** (`✨`) in the toolbar or running `/convo` in the Slash Palette. Wire cards as context in any of three ways:

1. Click **`+ Wire`** in the card's top context bar to choose any eligible card on the canvas.
2. Drag a **magnetic port** from any card (RDF object, Ephemeral Draft, Sticky, or another AI Convo Note) onto the AI Convo card.
3. Drag an object straight from the **Explorer sidebar** onto the AI Convo card — SemPKM places the card nearby (if not already on the canvas) and wires it automatically.

Wired sources appear as removable pills (`×`) in the context bar and connect with dotted **`context wire`** arrows. Click the scope badge in the context bar to cycle context scope between:

- **`Wired (N)`** — Sends only cards wired directly into this AI Convo Note (default).
- **`Canvas`** — Sends all non-embed cards currently on the canvas.
- **`Isolated`** — Uses only the prompt and this card's conversation history.

### Streaming Synthesis, `<canvas_ops>` & Branching

- **Run a turn:** Type a prompt in the composer (`Enter` to run, `Shift+Enter` for a newline, or click **Run**). SemPKM streams typed SSE events (`markdown_delta`, `canvas_op`, `done`) from `POST /api/canvas/convo/turn` using your configured LLM in **Settings → AI / LLM Configuration**. If no LLM is configured, SemPKM falls back gracefully to a local structured heuristic synthesis so you can keep working without errors.
- **✦ Spawn Nodes:** When the **✦ Spawn Nodes** toggle is active (on by default), structured `<canvas_ops>` synthesis instructions emitted by the assistant are stripped from prose and materialized as ephemeral mind-map and sticky cards to the right of the AI Convo Note, linked by dashed `synthesized` edges.
- **Branch `↗`:** Click **`Branch ↗`** to fork a child AI Convo Note to the right seeded with a summary quote from the parent, inheriting all upstream context wires plus a wire from the parent thread.
- **Promote Thread:** Click **`↑ Promote`** in the header — or flip the card (`F`) to manage context sources, write Margin Notes, and click **`↑ Promote Thread to RDF Note`** — to promote the conversation thread into a permanent RDF object linked to its wired RDF cards.

---

## Live Embeds, htmx Live Blocks & Nested Canvas Portals

Click **Embed** in the toolbar to open the 5-tab Embed Picker, which combines full iframe embeds with two lightweight, **cap-free** native card types:

![htmx Live Block Graph Stats Card, Nested Canvas Portal, and Embed Picker with Blocks and Portals tabs](images/26-spatial-canvas-blocks-portals.png)

### Iframe Embeds (`Views`, `Dashboards`, `Queries`)

- Embed live SemPKM **Views** (table, cards, graph, 3D graph, map, kanban, calendar, timeline, tree, business-planning views, custom model Web Components, and your Saved Views — searchable directly in **Embed → Views**, including direct typed shortcuts such as **Map: Event**), **Dashboards**, or saved **SPARQL Query Results** rendered with `?embed=1`.
- You can also drag views, dashboards, or saved queries directly from the Explorer sidebar onto the canvas.
- **Dark/Light theme sync:** Embedded iframes automatically stay in sync with the workspace's active Light or Dark theme.
- **Persistent layer & cap:** Iframes live in a dedicated persistent layer so dragging or resizing sibling cards never reloads them. Up to **8 simultaneous iframe embeds** are allowed per canvas (`"Maximum of 8 embeds reached"`). Default size is 400 × 300 px and fully resizable.

### Cap-Free htmx Live Blocks (`Blocks` Tab)

**htmx Live Blocks** render compact, themed, zero-iframe HTML fragments directly inside canvas cards via `GET /api/canvas/htmx-block`, with **no 8-embed cap** and a **Refresh** button in each card header:

- **Graph Stats Card** (`stat-card`) — Live counts of **Objects**, **Types**, and **Edges** in your knowledge graph.
- **Live Type Summary** (`sparql-summary`) — Compact live table of graph objects with clickable links that open objects in workspace tabs.
- The backend endpoint also supports compact `object-embed` fragments for single-object summaries.

### Nested Canvas Portals (`Portals` Tab / `/portal`)

**Nested Canvas Portals** are lightweight, **cap-free** cards that link to another saved canvas session, letting you organize complex maps hierarchically (boards inside boards):

- Insert a portal from **Embed → Portals**, via **`/portal`** in the Slash Palette, or via **`⋯` → Insert Canvas Portal…**.
- Each portal card displays the linked canvas's name, its card count badge, and an **`Enter Portal →`** button that opens the target canvas tab.

---

## Obsidian JSON Canvas 1.0 Interop & RDF Backlinks

### Exporting & Importing `.canvas` Files

Click **`⋯`** in the toolbar to open **Canvas Interop & Portals** (or run `/import` in the Slash Palette):

- **Export `.canvas`** (`GET /api/canvas/sessions/{session_id}/export-jsoncanvas`, with client-side fallback for unsaved drafts) — Downloads a spec-compliant **Obsidian JSON Canvas 1.0** `.canvas` file. Smart Frames export as `group` nodes, `file`/`link`/image cards preserve their native `file`/`subpath`/`url` types, standard cards export as `text` nodes, edges preserve `fromSide`/`toSide`/`fromEnd`/`toEnd`/`color`, and exported colors normalize strictly to JSON Canvas `"1"`–`"6"` presets or `#RRGGBB` hex. Additive `sempkm` metadata is embedded alongside standard fields so exported files open cleanly in Obsidian **and** round-trip back into SemPKM losslessly (preserving RDF IRIs, Smart Frame queries/assertions, AI Convo metadata, margin notes, portals, and live blocks).
- **Import `.canvas…`** (`POST /api/canvas/sessions/import-jsoncanvas`) — Upload a `.canvas`/`.json` file or paste JSON Canvas 1.0 directly to create and open a new saved canvas session. Standard Obsidian text, `file`, image, and `link` cards preserve their media/link attributes as editable canvas cards with rendered `"1"`–`"6"` / `#RRGGBB` colors (on both nodes and frames), non-RDF edges import with `edgeKind: "annotation"` so they never masquerade as asserted RDF triples, and previously exported SemPKM cards restore their RDF links and metadata automatically.

### First-Class `urn:sempkm:Canvas` RDF Backlinks

Every time you create, save, rename, or import a canvas session, SemPKM synchronizes a compact user-scoped canvas resource into `urn:sempkm:current`:

- Resource IRI: `urn:sempkm:canvas:{user_id}:{session_id}` (`rdf:type urn:sempkm:Canvas`)
- Metadata: `dcterms:title` and `dcterms:modified`
- Backlinks: `urn:sempkm:referencesObject <object_iri>` for every RDF object currently placed on the canvas

Deleting a canvas session cleans up its RDF triples automatically. Because canvases participate in the knowledge graph directly, any object placed on a canvas automatically surfaces that canvas under **Inbound Relations** in the right-hand Details panel and is queryable via SPARQL.

---

## Spatial Canvas v3.0 Craft

Spatial Canvas v3.0 Craft brings studio-grade canvas ergonomics across edges, clipboard workflows, alignment, frames, navigation, and scale:

### Selectable, Routable & Editable Edges

- **Click-to-select edges:** Every edge renders a wide transparent hit-test path (`stroke-width >= 16`) so edges can be selected cleanly (`selectedEdgeIds`) even on curved or zoomed-out boards.
- **Routing modes & draggable waypoints:** Switch any edge per-edge between **Curved**, **Straight**, and **Elbow** (orthogonal) routing via right-click context menu. Drag the midpoint `+` handle to add waypoints, drag existing waypoint handles to adjust paths, and switch arrowheads between **None**, **End arrow**, and **Both ends**.
- **Inline label editor & draggable `labelOffset`:** Double-click any edge path (or choose **Edit Label** from the context menu) to edit its label inline; drag the edge label pill along the path to reposition its normalized `labelOffset` (`0..1`).
- **Floating anchor reconnection:** Drag an edge's start or end handle onto another card to reconnect it cleanly with nearest-side floating anchors.
- **Two-mode edge delete:** Pressing `Delete` on a selected edge or choosing delete opens a safe two-choice prompt:
  1. **Hide on this canvas** *(default)* — Adds the edge to the canvas's `hiddenEdges` set (or removes an ephemeral/annotation edge) without modifying RDF triples.
  2. **Remove relationship from graph** — For persisted RDF edges, calls `POST /browser/edge/delete` to record an undoable EventStore deletion.

### Clipboard, Duplicate & Cross-Canvas Shelf

- **Standard shortcuts:** `Ctrl/Cmd+A` (select all), `Ctrl/Cmd+C` (copy), `Ctrl/Cmd+X` (cut), `Ctrl/Cmd+V` (paste), `Ctrl/Cmd+D` (duplicate), and **`Alt`-drag** on any card to duplicate as you drag (`Ctrl/Cmd`-drag temporarily overrides 24 px grid snap).
- **Rich paste:** Pasting plain text onto the canvas creates an Ephemeral Draft card; pasting an `http(s)://` URL creates a link card; pasting an image creates an image card.
- **Cross-Canvas Shelf:** Click **Shelf** in the toolbar (or right-click a card → **Send to Cross-Canvas Shelf**) to open the persistent Shelf drawer (`GET`/`PUT /api/canvas/shelf`). Stage cards from one canvas and place copies onto any other canvas session.

### Context Menus, Smart Guides & Arrange Tools

- **Strict-CSP Context Menus:** Right-click on empty canvas, cards (including newly created drafts while inline editing), edges, or frames for context-aware actions (create draft/sticky/frame, duplicate, copy/cut/paste, lock/unlock, bring forward/send backward, group/ungroup, routing/arrowheads/delete edge, frame color/collapse/rename). Hold **`Shift+Right-Click`** (or right-click an active text selection) inside an inline text editor whenever you want the browser's native spelling/copy menu.
- **Smart Alignment Guides:** Dragging cards renders live SVG edge/center alignment snap lines and equal-spacing dimension pills relative to sibling cards.
- **Arrange, Lock & Group:** Use **Arrange** in the toolbar or context menu to align (`left`, `center`, `right`, `top`, `middle`, `bottom`), distribute (`horizontal`, `vertical`), run minimal-movement **Tidy Selection**, adjust card `zIndex` (**Bring Forward** / **Send Backward**), toggle `locked` protection, or group/ungroup selected cards with **`Ctrl+G`** (`Ctrl+Shift+G` to ungroup).

### Frame Polish, Find/Outline & 1,000-Card Off-Screen Culling

- **Frame polish:** Double-click a frame's title to rename it inline, click its color swatch button to pick from presets or any custom `#RRGGBB` hex color, click the collapse chevron to collapse/expand without losing child card coordinates, and nest sub-frames inside parent frames cleanly.
- **`Ctrl+F` Find Bar & Outline Panel:** Press `Ctrl/Cmd+F` to search card titles and Markdown bodies, jump Next/Prev, and zoom directly to matching cards. Click **Outline** to browse frames (showing hierarchy) and cards in a filterable sidebar.
- **Viewport AABB Off-Screen Culling:** On large boards (more than 40 cards), off-screen card DOM nodes and non-visible edges outside the viewport AABB (+ margin) are culled cleanly during pan/zoom with incremental edge updates for connected endpoints, keeping 1,000-card canvases responsive.

---

## Spatial Canvas v3.0-2 Freeform Vocabulary & Export

Spatial Canvas v3.0-2 extends the canvas with Excalidraw-grade freeform diagramming shapes, bare labels, rich media attachments, upgradeable untyped arrows, Mermaid import, Advanced Canvas interop, and vector/raster export:

### 8 Diagram Shapes, Bare Text, Link & File Cards

- **8 Freeform Shapes (`nodeType: "shape"`):** Open **Shape** in the toolbar (or run `/shape` from the `/` slash palette, or right-click empty canvas → **New Shape Here**) to insert any of eight theme-aware SVG shapes: **Rectangle** (`rectangle`), **Rounded** (`rounded`), **Ellipse** (`ellipse`), **Diamond** (`diamond`), **Pill** (`pill`), **Parallelogram** (`parallelogram`), **Cylinder** (`cylinder`), and **Document** (`document`). Every shape supports centered editable labels, live-scaled SVG resize handles, four magnetic connection ports, palette colors, and custom `style` overrides (`fill`, `border`, `textColor`, `borderStyle`, `textAlign`, `fontSize`).
- **Shapes-as-Proto-Types:** `GET /api/canvas/proto-shapes` maps shape names to suggested RDF object types using ontology `urn:sempkm:vocab:canvasShape` annotations and built-in heuristics (for example, `diamond` → Decision, `cylinder` → Dataset/Source, `document` → Note/Document, `ellipse` → Concept/Topic, `pill` → Concept/Status). Promoting a shape pre-selects the matched RDF type automatically. When three or more unpromoted shapes share the same `(shape, color)` pair, a non-intrusive **"Propose custom type"** banner offers quick ontology/type creation or promotion.
- **Chromeless Bare Text & Link Cards:** Create borderless typographic headings/labels via `/text` (`nodeType: "text"`) or bookmark cards via `/link` (`nodeType: "link"`) showing an editable title, clickable URL, and derived hostname badge.
- **Image & PDF/File Attachments:** Drag and drop or paste PNG, JPEG, WebP, GIF, SVG, or PDF files (up to 10 MB) onto the canvas to upload them via `POST /api/canvas/attachments` (with magic-byte validation and path-confined storage under `data/canvas-attachments/`). Images render inline previews; PDFs and files display filename, MIME type, byte size, and a safe open link (`GET /api/canvas/attachments/{attachment_id}`).

### Upgradeable Untyped Annotation Arrows

- **Annotation Arrows (`edgeKind: "annotation"`, `predicate: null`):** Toggle **Arrow** in the toolbar (or hold `Alt` while dragging from a port, or connect freeform shapes/text cards) to draw lightweight untyped arrows with optional editable labels (`dashed` styling by default, zero RDF triples written).
- **Upgrade to RDF Relationship:** When a selected annotation arrow connects two RDF object cards (`node.uri` set on both endpoints), an **Upgrade to Relationship** pill appears along the edge (and in the edge right-click menu). Clicking it opens the predicate picker ranking label matches first (`GET /api/canvas/suggest-predicates?label=...`) and executes `POST /api/commands` (`edge.create`) to convert the arrow into an `rdf-asserted` relationship.

### Mermaid Paste, SVG/PNG Export & Advanced Canvas Interop

- **Mermaid Flowchart Paste (`/` → `/mermaid` or direct `Ctrl+V`):** Paste `flowchart` / `graph` definitions (`TD`, `TB`, `LR`, or `RL`) directly onto the canvas or via **Shape → Paste Mermaid…** to generate native shape nodes (mapping `[rect]`, `(rounded)`, `((circle))`, `{diamond}`, `[(cylinder)]`, `[/parallelogram/]`, `([pill])`) and annotation arrows arranged on a 24 px layered grid.
- **Client-Side SVG & PNG Export:** Open **Export** in the toolbar to export the full canvas, selected frame, or current selection as standalone theme-aware **SVG** (`.svg`), rasterized 2x **PNG** (`.png`), or **Copy as PNG** to the clipboard.
- **Lossless Advanced Canvas (`styleAttributes`) & Unknown-Key Round-Trip:** JSON Canvas export/import (`jsoncanvas.py`) maps `styleAttributes` (`shape`, `border`, `textAlign`, `path`, `arrow`, `pathfindingMethod`), `zIndex`, `locked`, `collapsed`, and top-level `metadata` bidirectionally and preserves unknown keys verbatim across round-trips. Export and import dialogs include a compatibility note explaining that strict JSON Canvas 1.0 viewers gracefully ignore extended SemPKM semantic fields while preserving standard cards, shapes, and colors.

---

## Spatial Canvas v3.0-3 Semantic Lens (`NG-3`)

Spatial Canvas v3.0-3 turns the knowledge graph into a live visual lens over your board — styling cards and edges from data, configuring card property and progress chips, filtering edges non-destructively, managing live query frame policies, and laying out frames or arbitrary subgraphs in one undoable step.

### Data-Driven Style Rules, Auto-Legend & Named Lenses

- **Named Lenses (`Lenses` toolbar button):** Toggle built-in Lenses — **By Status**, **Stale**, and **Validation Alerts** — or define custom rule sets grouped under any lens name. Active lenses show live match counts per lens and per rule.
- **Conditional Style Rules (`POST /api/canvas/{canvas_id}/evaluate-rules`):** Rules evaluate server-side (and locally for instant feedback) across six condition types:
  - `type` — Matches cards of a given `rdf:type` IRI or type label.
  - `property_test` — Compares RDF/SHACL or card properties using `eq`, `neq`, `gt`, `lt`, `contains`, or `missing` (including relative age expressions such as `NOW-30D` for staleness).
  - `degree` — Tests a card's connection count (`any`, `in`, or `out` edges).
  - `frame_membership` — Matches cards enclosed inside a target Smart Frame.
  - `shacl_violation` — Queries the latest SHACL validation run (`urn:sempkm:validations`) for objects with `Violation`, `Warning`, or `Info` alerts.
  - `sparql_ask` — Evaluates read-only SPARQL `ASK` patterns safely (mutating keywords such as `INSERT`, `DELETE`, `DROP`, `CLEAR`, `LOAD`, `CREATE`, `MOVE`, `COPY`, and `ADD` are rejected with HTTP 400).
- **Visual Channels & Auto-Generated Legend:** Each matching rule applies non-destructive overrides across `fill`, `border`, `badge`, `icon`, `shape`, `opacity`, and `edgeStyle` (`solid`, `dashed`, `dotted`, `bold`, `muted`). An **auto-generated Legend** overlay (`state.legend`) appears on the canvas reflecting all active rules, swatches, and live match counts, and persists with the canvas document and JSON Canvas round-trips.

### Configurable Card Property/Progress Chips & Predicate Edge Filters

- **Card Fields (`Lenses → Card Fields` or card context menu → `Configure Card Fields…`):** Choose which SHACL/RDF properties render as compact chips **per type** (`cardFields.perType`) or **per card** (`cardFields.perCard`), hydrated via `POST /api/canvas/nodes-properties`.
- **Inline Progress Bar Chips:** Numeric properties in `0..1` or `0..100` (such as completion/progress fields, or any field marked with the **Bar** toggle) render as inline progress bar chips directly on the card face.
- **Predicate & Provenance Edge Filters (`Edges` toolbar button):** Show or hide edges non-destructively without deleting any canvas or graph data:
  - Independent toggles for **Asserted**, **Inferred**, **Inverse**, **Annotation**, and **Mirrored** edges.
  - Per-predicate checkboxes for every predicate IRI present on the board.

### Live SPARQL Frame Policies, Frame Layouts & Subgraph Auto-Layout

- **Live SPARQL Frame Refresh Policies (`automatic` | `manual` | `frozen`):**
  - **Automatic** — Re-evaluates the frame query on canvas load and command mutations while preserving user-owned card positions.
  - **Manual** — Refreshes on demand via the frame's refresh button.
  - **Frozen** — Locks the frame against query refreshes until switched back to `manual` or `automatic`.
  - **Parking Strip & Ghost-Out Affordance:** Newly matching objects arrive in the frame's top **Parking Strip** (`New match` pill with one-click **Place** or drag-to-place) instead of overwriting existing card coordinates. Cards that stop matching a live query **ghost out** with explicit **Keep** and **Dismiss** buttons instead of silently vanishing.
- **Frame Layouts (`Layout` button on frame header or frame context menu):** Switch any frame between **Free**, **Grid**, **Kanban** (columns grouped by a configurable property such as `status`), **Table**, and **Timeline** (horizontal axis ordered by a date property such as `dcterms:created`).
- **Subgraph Auto-Layout (`Layout` toolbar button, `Arrange` menu, or right-click menu):** Arrange any selected subgraph, connected component, or frame contents using **Hierarchical (Layered)** or **Radial Brain** layout on the 24 px grid as a single undoable (`Ctrl+Z`) operation.

---

## Spatial Canvas v3.0-4 Formalize & Narrate (`NG-4`)

Spatial Canvas v3.0-4 bridges informal spatial thinking with structured knowledge and shareable narratives through **Incremental Formalization (Pillar D)** and **Time, Narrative & Reach (Pillar E)**:

### Incremental Formalization (`Structure` & `Formalize`)

- **Structure Lens (`Structure` toolbar button / `POST /api/canvas/{canvas_id}/structure-lens`):** Analyzes card coordinates to detect **Vertical Stacks / Spatial Lists**, **Horizontal Stacks**, and **Proximity Clusters** without writing any RDF until you accept. Detected groups render as dashed candidate overlays with one-click **+ Frame**, **Accept All** (creating frames, ordering, and an atomic `edge.create` EventStore batch via `POST /api/canvas/{canvas_id}/structure-lens/accept`), or **Dismiss** controls.
- **Tentative Membership:** Dragging a card so it partially overlaps a **Drop-to-Assert** (`push`) frame's border marks it as a dashed **Tentative Border Candidate** without writing any RDF triple. Drop the card fully inside the frame — or click **Confirm Assert** on the card — to commit the assertion.
- **Batch Promote & Extract Property (`POST /api/canvas/{canvas_id}/batch-promote`, `POST /api/canvas/{canvas_id}/extract-property`):**
  - **Batch Promote:** Select multiple draft/shape cards or a frame's contents (via **Formalize → Batch Promote…** or right-click menu) to promote them together with a shared RDF type and default properties in one undoable EventStore batch.
  - **Extract Property Chip:** Extract selected text from a draft card into a typed property chip (`xsd:string`, `xsd:date`, `xsd:integer`, `xsd:anyURI`) on the card without promoting the whole card. Extracted chips carry forward automatically if the card is later promoted.
- **Assert-vs-Graph Diff (`Formalize → Graph Diff` / `GET /api/canvas/{canvas_id}/graph-diff`):** Lists everything the canvas currently implies (unpromoted drafts/shapes, untyped annotation arrows between RDF objects, and tentative/unasserted Drop-to-Assert frame members) that `urn:sempkm:current` does not yet hold, with checkboxes for selective atomic commit.
- **Discourse Pack Starter & Stamp Recurring Pattern (`POST /api/canvas/presets/discourse`):** One-click **New Discourse Synthesis Canvas** preset pre-seeding a pinned **Focus Question** banner, a **Parking Lot** frame, Discourse proto-type shapes (**Question**, **Claim**, **Evidence**, **Source**), and **supports / opposes / informs** annotation arrow presets. Repeating any subgraph motif automatically surfaces **Stamp Recurring Pattern** to clone the arrangement cleanly.

### Narrative Trails, Linearize, Snapshots, Embeds & Deep Links

- **Named RDF Trails & Presentation Player (`Trails` toolbar button / `POST/GET/PATCH/DELETE /api/canvas/{canvas_id}/trails`):** Author ordered narrative stops (`targetNodeOrFrameId`, `viewport`, `narration`, optional `branchToTrailId`) persisted both in the canvas document and synced as `urn:sempkm:vocab:Trail` / `urn:sempkm:vocab:TrailStop` RDF resources in `urn:sempkm:current`. Cards display clickable **Trail Badges** showing which trails pass through them, and the **Presentation Player** supports `ArrowLeft` / `ArrowRight` / `Escape` navigation, smooth viewport pan/zoom, narration bar, and branching trail links.
- **Linearize & Outline-to-Tree (`POST /api/canvas/{canvas_id}/linearize`, `POST /api/canvas/{canvas_id}/outline-to-tree`):**
  - **Linearize:** Export any Trail, Frame, selection, or whole canvas to structured Markdown with `[[wikilink]]` and IRI back-references, with one-click **Save Note** to create an RDF Note directly.
  - **Outline-to-Tree:** Paste an indented Markdown outline (via `Ctrl+V` or `/outline` / **Formalize → Linearize / Outline**) to spawn a tidy hierarchical mind-map tree of draft cards and annotation arrows on the 24 px grid.
- **Named Snapshots & Since-Last-Visit Diff (`Snapshots` toolbar button / `POST/GET /api/canvas/{canvas_id}/snapshots`, `POST/GET /api/canvas/{canvas_id}/snapshots/{snap_id}/restore`):** Capture named immutable snapshots, restore any snapshot with single-step `Ctrl+Z` undo, and toggle **Highlight Since Last Visit** (`GET /api/canvas/{canvas_id}/since-last-visit`) to inspect added, moved, and promoted cards.
- **Canvas Embeds & Deep Links:** Embed any canvas in read-only or interactive mode via `GET /api/canvas/{canvas_id}/embed` (or same-origin iframe route `GET /browser/canvas/{canvas_id}/embed`, rendered by `canvas_embed.html` under strict CSP), and open deep links such as `/browser/?canvas=<id>&node=<node_id>` or `/browser/?canvas=<id>&frame=<frame_id>` to open, focus, and highlight the target card or frame automatically.

---

## Spatial Canvas v3.0-5 Sources, AI Instruments, Diagrams, Timeline & Ink (`NG-5`)

Spatial Canvas v3.0-5 completes the NG roadmap with **Pillar F (Sources & Narrow AI Instruments)** alongside **Generated Diagrams**, **Macro-Zoom Cluster Aggregation**, the **Operation-Log Timeline Scrubber**, and a desktop-first **Ink Annotation Layer**:

### Source-Linked Excerpts & Narrow-to-Section

- **Source Excerpts (`Sources` toolbar button / `GET /api/canvas/source-excerpts`):** Browse Web and PDF `oa:Annotation` highlights stored in `urn:sempkm:current` (including Hypothes.is clips with `TextQuoteSelector` spans and page numbers), filter by quote or source URI, and place them onto the canvas as source-linked excerpt cards (`sourcePointer` preserving `sourceUri`, `selectorExact`, `selectorPrefix`, `selectorSuffix`, `pageNumber`, and `annotationIri`). Every excerpt card displays a clickable **`↗ Source`** jump badge that opens the linked object tab or source URL.
- **Narrow to Heading Section (`Sources → Narrow Selected §` or right-click card → `Narrow to Heading Section…` / `POST /api/canvas/{canvas_id}/narrow-to-section`):** Extract a single Markdown heading section (`#`–`######`, including nested subheadings) from a long RDF object or draft card into a focused section card (`sectionHeading`, `sourcePointer`, `provenance: "narrow-to-section"`) connected back to the original card via an annotation arrow.

### Wider Tentative `<canvas_ops>`, Lens Frames & Graph-Grounded Nudges

- **Wider Tentative `<canvas_ops>` (`convo.py`):** AI Convo Notes can reference existing canvas cards (`targetNodeIds`), propose tentative `annotation` arrows, propose tentative Smart Frames, and suggest selection `arrangements` alongside spawned cards. Everything arrives stamped `tentative: true` and `provenance: "ai"` in a single undoable batch with one-click **Accept** and **Dismiss** controls on tentative items.
- **Lens Frames (`POST /api/canvas/{canvas_id}/lens-frames/run` / right-click frame or card → `Run AI Lens Frame…`):** Narrow, single-purpose AI instruments supporting **`extract_claims`** and **`find_counter_evidence`**:
  - Outputs arrive as tentative draft cards and `informs` / `opposes` annotation arrows in one undoable batch.
  - Enable **Commit, then reveal** (`commit_then_reveal: true`) to place your own edges first and compare them against the model's suggestions (`matched`, `userOnly`, `aiOnly`, and agreement ratio).
- **Graph-Grounded Provocateur Nudges (`GET /api/canvas/{canvas_id}/nudges`):** Non-blocking, dismissible margin pills surfaced from the board and knowledge graph — such as claims lacking opposing evidence, unconnected source excerpts, unlinked adjacent spatial clusters, or unpromoted draft clusters. Click a nudge pill to focus the target cards or `×` to dismiss it permanently for that board (`dismissedNudges`).

### Generated Diagrams & Macro-Zoom Cluster Aggregation

- **Generated Diagrams (`Diagram` toolbar button / `POST /api/canvas/{canvas_id}/generate-diagram`):** Generate structured layouts onto the 24 px grid as one undoable operation:
  - **Transitive Tree (`transitive_tree`):** Expand a hierarchical tree from a root IRI along any chosen predicate IRI (validated via `safe_iri()`).
  - **SHACL Class Diagram (`shacl_class_diagram`):** Visualize installed Mental Model `NodeShape` classes, property lists, and object-reference associations.
  - **Brain Layout (`brain_layout`):** Recenter on a focus node and map predicates into compass **N / S / E / W** quadrants (broader/parents North, narrower/children South, sources/evidence West, related/references East).
- **Macro-Zoom Cluster Aggregation (`Clusters` toolbar button or zoom `< 35%`):** When zoomed below `0.35` (or toggled manually via **Clusters**), dense card clusters collapse into type-level aggregate nodes (`"N × Type"`, e.g. `"4 × Note"`) with bundled inter-cluster edge count badges. Click any aggregate cluster node to step back down into its individual cards.

### Operation-Log Timeline Scrubber & Desktop-First Ink Layer

- **Operation-Log Canvas Timeline Scrubber (`Timeline` toolbar button / `GET /api/canvas/{canvas_id}/timeline`):** Every canvas save appends compact `opLog` records (`opId`, `timestamp`, `actor`, `kind` in `placed | moved | promoted | styled | edge_added | removed | ai_batch | ink`, `targetIds`, `summary`). Open **Timeline** and filter by any card or scrub the slider to answer *"when was this card placed, moved, or promoted?"* with live target highlighting.
- **Desktop-First Ink Annotation Layer (`Ink` toolbar button):** Toggle an opt-in SVG ink overlay (`inkStrokes`) with conventional desktop **Pen**, **Highlighter**, and **Eraser** tools plus palette swatches and **Clear** (zero novel gestures). Ink strokes undo/redo cleanly, persist in the canvas document, round-trip losslessly through JSON Canvas 1.0 (`jsoncanvas.py`), and are included in **SVG** and **PNG** exports.

---

## Dark Mode

Spatial Canvas 2.1, its curved SVG edges, Smart Frames, 3D card faces, floating popovers, minimap, htmx Live Blocks, and `?embed=1` iframes all adapt automatically to SemPKM's **Dark** and **Light** themes.

![Spatial Canvas 2.1 in Dark mode](images/27-spatial-canvas-dark.png)

---

## Canvas vs. Graph View

| | Graph View (Ch 7) | Spatial Canvas 2.1 |
|---|---|---|
| **Starting state** | Auto-populates all objects of a view | Freeform blank board or SPARQL Pull Smart Frames |
| **Layout** | Auto-arranged by layout algorithm | Freeform 24 px grid + Mind-Map Auto-Tidy |
| **Card types** | RDF nodes only | RDF cards, Ephemeral Drafts, Stickies, AI Convo Notes, Live Embeds, htmx Live Blocks, Portals |
| **Editing & graph writes** | Read-only exploration | Inline Markdown + `[[wikilinks]]`, Drag-to-Connect, Connect & Create, Drop-to-Assert, Atomic Promote/Demote |
| **Persistence & interop** | Regenerated on load | Auto-saved named sessions, `urn:sempkm:Canvas` RDF backlinks, lossless JSON Canvas 1.0 export/import |

---

**Previous:** [Chapter 27: Notion Import](27-notion-import.md) | **Next:** [Chapter 29: Dashboards and Workflows](29-dashboards-and-workflows.md)
