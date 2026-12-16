# Chapter 4: The Workspace Interface

SemPKM's workspace is an IDE-style environment designed for navigating, reading, and editing semantic objects. It uses a flexible panel system built on dockview, with a sidebar for global navigation, an explorer for browsing objects and views, a tabbed editor area with drag-and-drop group management, and a details panel for relationships and validation results.

This chapter walks through every region of the workspace so you know where things are and how they behave.

![Full workspace showing sidebar, explorer tree, editor area, and details panel](images/01-workspace-overview.png)

---

## Overall Layout

When you open the **Object Browser** (from the sidebar under Apps), the workspace loads with a flexible panel layout powered by dockview:

| Region | Purpose |
|--------|---------|
| **Explorer** (left) | Object tree and views tree |
| **Editor Area** (center) | Tabbed object viewer/editor organized into draggable groups, plus a bottom panel |
| **Details** (right) | Relations and lint (validation) panels |

Unlike a fixed-column layout, dockview lets you reorganize panels by dragging tabs between groups, splitting groups, and resizing boundaries freely. Your layout is saved automatically to local storage and restored on your next visit.

> **Tip:** If you need more room in the editor, hide the Explorer with `Alt+[` or the Details panel with `Alt+]`. Both are toggles -- press the same shortcut again to bring the panel back.

---

## The Sidebar

The **Sidebar** is the narrow vertical bar on the far left of the screen, outside the dockview workspace. It provides global navigation across the entire SemPKM application.


### Navigation Sections

The sidebar organizes links into clean, collapsible groups:

- **Workspace** -- **Object Browser** (your main workspace), **File Browser**, a consolidated **Import** submenu (**Import Vault**, **Import Notion**, **Import RDF**), and **Settings**
- **Help** -- Keyboard **Shortcuts** reference and **Docs & Tutorials**
- **Admin** *(hidden by default)* -- Mental Models, Applications, Webhooks, Operations Log, API Tokens, and SPARQL Console. Owners can open **Admin Portal** directly from the User Menu or pin the Admin group via **User Menu → Admin Sidebar** (or **Settings → General → Show Admin in Sidebar**).
- **Developer** *(hidden by default)* -- Event Console, API Docs (ReDoc and Swagger), and Health Check. Reveal it via **User Menu → Developer Mode** (or **Settings → General → Developer Mode**).

Click a group header to collapse or expand its links. The collapsed/expanded state of each group is saved to local storage so your preferred arrangement persists across sessions.

### Compact Icon Rail (`48px`) & Hover-Expand Peek

In the Object Browser (`/browser/`), the sidebar defaults to a compact **48px icon rail** so the Explorer and Editor receive maximum horizontal space. Pausing the pointer over the collapsed rail smoothly peeks the full navigation labels as a floating overlay without shifting the workspace panes (respecting `prefers-reduced-motion`). Clicking the toggle button in the top-left brand bar — or pressing **`Alt+Shift+\`** — pins the sidebar open to full width with text labels (and pressing again collapses back to the icon rail).

### User Menu

At the bottom of the sidebar sits the **User Area**, displaying your avatar (an auto-generated circle with your initials in a deterministic color) and your display name. Click it to open the **User Popover**, which provides:

- **Settings** -- opens the Settings page
- **Admin Portal** *(owner role)* & **Admin Sidebar** toggle -- jump straight to `/admin/` or pin Admin links in the sidebar
- **Developer Mode** toggle -- show or hide the Developer group in the sidebar
- **Saved Layouts** & **Workspace Profiles** -- switch local pane arrangements or server-saved personas
- **Theme switcher** -- buttons for Light, System, and Dark themes
- **Clear & Reload** & **Log out** -- reset local layout cache or end your session

---

## The Explorer Panel (Left Column)

The left column of the workspace is titled **Explorer**. Its header includes a **Today's Daily Note** calendar button (`Alt+D`), a **`+ Capture`** button (opening [Global Quick Capture](#global-quick-capture)), and a pane collapse toggle (`Alt+[`), followed by a **Search & commands…** bar that opens the Command Palette.

Below the header, the Explorer organizes workspace resources into collapsible, lazy-loaded sections: **FAVORITES**, **OBJECTS**, **VIEWS**, **CANVASES**, **QUERIES**, **DASHBOARDS**, **WORKFLOWS**, **APPS**, and **SHARED GRAPHS** (for instance-to-instance shared graphs). Section headers keep their primary **`+`** creation button visible at rest while secondary actions (Configure, Duplicate, Refresh) reveal smoothly on hover or keyboard focus. Click any section header to expand or collapse it; the **CANVASES** section lets you open, create, rename, or delete saved Spatial Canvas sessions directly (see [Chapter 28: Spatial Canvas](28-spatial-canvas.md)).

### The Objects Section

At the top of the **OBJECTS** section sits a collapsible **INBOX** triage list (with a live untriaged count badge) showing objects tagged `inbox` from [Global Quick Capture](#global-quick-capture). Click any capture to open it, or click the checkmark **Mark Triaged** button to remove the `inbox` tag via the event-sourced command pipeline.

Below INBOX, the **OBJECTS** section displays a tree view of all objects in your knowledge base, organized by type. Each populated type from your installed Mental Models appears as a top-level tree node with a type-specific icon, color, and instance count badge, while unused (`0`-instance) types are folded into a collapsible **More types (N)** disclosure at the bottom of the list.


**How the tree works:**

1. **Expand a type node** by clicking it. The first time you expand a type, SemPKM queries the triplestore for all instances of that type and loads them as child leaf nodes beneath the type header.
2. **Each leaf node** shows the object's resolved label (not its raw IRI). Click any leaf to open that object in a new editor tab.
3. **Collapse a type node** by clicking the type header again. The chevron rotates to indicate the expanded/collapsed state.

The tree uses lazy loading: child objects are only fetched from the server when you first expand a type node. This keeps initial page load fast, even with thousands of objects.

> **Note:** When you create a new object, the tree does not automatically refresh. Collapse and re-expand the relevant type node to see newly created objects, or use the command palette to open them directly.

#### Explorer Modes

The OBJECTS section header includes a **mode selector** dropdown that lets you switch how objects are organized in the tree:

| Mode | Description |
|------|-------------|
| **By Type** (default) | Groups objects under their type (Project, Note, Concept, etc.) |
| **Hierarchy** | Groups objects by `dcterms:isPartOf` parent-child relationships |
| **By Tag** | Groups objects by their `schema:keywords` tags |
| **VFS Mounts** | Shows configured virtual filesystem mount trees (see [Virtual Filesystem](25-vfs.md)) |

Switch modes by clicking the dropdown next to "OBJECTS" and selecting a mode. The tree reloads to show objects organized according to the selected mode. Your mode selection is remembered across page reloads.

#### Hierarchical Tags

When using the **By Tag** explorer mode, tags that contain a `/` delimiter are displayed as nested folder hierarchies rather than flat entries. This lets you organize objects with structured tag vocabularies like `garden/cultivate`, `architect/build`, or `research/methods/qualitative`.

**How hierarchical tags work:**

- **Folder structure from `/` segments** — A tag like `garden/cultivate` creates a root folder "garden" with a sub-folder "cultivate" inside it. The top-level segments appear as root folders in the tree; deeper segments appear as nested sub-folders when you expand the parent.
- **Count badges** — Each folder shows a count badge indicating the total number of tagged objects at that level and below. A root folder's count includes objects tagged with any sub-tag beneath it.
- **Lazy expansion** — Folders expand on click. Sub-folders and the objects within them are loaded only when you click to expand a folder node, keeping the initial tree load fast.
- **Tags as both folders and values** — If a tag value is used directly *and* also serves as a prefix for deeper tags (e.g., objects tagged `garden` and others tagged `garden/cultivate`), the folder node shows both the directly tagged objects and the child sub-folders when expanded.

> **Example:** If your objects use tags `research`, `research/methods`, and `research/methods/qualitative`, the By Tag tree shows a "research" root folder. Expanding it reveals a "methods" sub-folder and any objects tagged `research` directly. Expanding "methods" reveals "qualitative" and any objects tagged `research/methods`.

#### Favorites

The **FAVORITES** section appears at the top of the Explorer, above OBJECTS. To add an object to your favorites:

1. Open any object in the editor
2. Click the **star icon** (☆) in the object header bar, next to the type badge
3. The star fills in gold and the object appears in the FAVORITES section

Favorites persist across page reloads and browser sessions — they are stored server-side on your user account. Click any favorite to open it directly. Click the filled star again to remove an object from favorites.

When the FAVORITES section is empty, it shows the hint: *"Star objects to add them here."*

### The Views Section

The **VIEWS** section lists all available views from your installed Mental Models, organized by the type they apply to. Each group header shows the type label and a count of available views.

Views come in three renderer types, each with a distinctive icon:

- Table views -- tabular display of objects and their properties
- Card views -- visual card grid layout
- Graph views -- interactive node-and-edge graph visualization

Click any view leaf node to open it as a tab in the editor area. View tabs are visually distinguished from object tabs with a small icon prefix indicating the view type.

**Expanding and collapsing view groups** works the same way as the Objects tree: click the group header to toggle.

---

## The Editor Area (Center Column)

The center column is where you do most of your work. It uses a **dockview** panel system that organizes tabs into flexible **editor groups**.

### Tabs

Every object, view, or settings page you open appears as a **tab** in the tab bar at the top of an editor group. Tabs show:

- A **type icon** (for object tabs, using the Lucide icon and color defined in the model's icon manifest)
- A **view type icon** (for view tabs: a small glyph indicating table, card, or graph)
- The **label** of the object or view
- A **dirty indicator** -- a small colored dot that appears when you have unsaved changes
- A **close button** that appears on hover or when the tab is active

**Tab accent colors:** Active tabs display an accent color bar that matches the type's color from the Mental Model's icon manifest. For example, a Note tab might show a blue accent, while a Person tab shows teal. This color appears on the active tab within the active editor group.

**Tab interactions:**

- **Click** a tab to switch to it
- **Click the close button** (or press `Alt+W`) to close the active tab
- **Right-click** a tab to open a context menu with options: Close, Close Others, Split Right, and (when multiple groups exist) Move to Group
- **Drag and drop** tabs to reorder them within a tab bar, move them between groups, or drag to the edge of the editor area to create a new split group

### Workspace Home (`/browser/home`)

When no tabs are open in the editor area, SemPKM renders the actionable **Workspace Home** surface (loaded from `/browser/home`) instead of a blank placeholder:

![Workspace Home tab showing quick actions, recent objects, starred favorites, and saved spatial canvases](images/21-workspace-home.png)

Workspace Home gives you one-click access to everything you need to start or resume a session:

- **Header & Shortcuts** — Displays shortcut hints (`Alt+D` Today's Note, `Alt+N` Quick Capture, `⌘K` Search & Commands) and a **Refresh** button to reload live counts and lists.
- **Quick Actions strip** — Action cards across the top: **Quick Capture**, **Today's Note**, **New Note** (or your installed model's default note type), **Inbox** (showing the live count of untriaged captures and jumping to the Capture Inbox list), **Spatial Canvas**, **Import Vault**, and **Mental Models** (showing the number of installed types).
- **Capture Inbox** — Untriaged Quick Captures tagged `inbox`, each with one-click **Mark Triaged** (removing the `inbox` tag via `object.patch` with Undo support) alongside object-open access.
- **Get Started onboarding card** — Shown automatically when your knowledge base has fewer than 3 objects, guiding you through capturing your first note, importing an existing vault, and arranging ideas on a Spatial Canvas.
- **Recent Objects** — Your 8 most recently updated objects with type icons, timestamps, and type badges. Click any row to open it in a tab.
- **Starred Favorites** — Up to 6 pinned favorites for immediate access.
- **Saved Spatial Canvases** — Your 4 most recently updated Spatial Canvas sessions plus an **Open** button to jump straight into a board.

### Global Quick Capture

**Global Quick Capture** lets you record a typed object and Markdown note from anywhere in the workspace without losing your place or switching tabs.

![Global Quick Capture modal for creating typed objects from anywhere in the workspace](images/22-quick-capture.png)

**Opening Quick Capture:**

- Press **`Alt+N`** (or **`Ctrl+Shift+N`**) anywhere outside a text input
- Click **`+ Capture`** in the Explorer panel header
- Click **Quick Capture** on Workspace Home or select **Quick Capture** in the Command Palette (`Alt+K`)

**Using the modal:**

1. **Type** — Select any installed Mental Model type. Quick Capture remembers your last-used type in `localStorage` so repeat captures default to the same type.
2. **Title** — Enter the object's title.
3. **Body (Markdown, optional)** — Add optional notes, bullet points, or `[[wikilinks]]`.
4. **Submit:**
   - Click **Capture** (or press **`Ctrl+Enter`** / **`⌘+Enter`**) to save atomically via `@slot:qc_1` (`object.create` + optional `body.set`). The inputs clear for rapid follow-up capture and an inline banner appears with an **Open** button.
   - Click **Create & Open** (or press **`Shift+Ctrl+Enter`** / **`Shift+⌘+Enter`**) to create the object and open it immediately in a new editor tab.
   - Click **Full form** in the modal header to switch to the full SHACL type picker and property form.

Every Quick Capture is automatically tagged `inbox` (`bpkm:tags`) so it surfaces in the **Capture Inbox** on Workspace Home and the Explorer **INBOX** section until triaged, refreshes the Explorer tree and Workspace Home automatically, and shows an **Undo** toast wired to the Event Log.

### Inline Markdown Editing & Image Attachments

When editing an object's Markdown body in the CodeMirror 6 writing surface, you can embed images directly without leaving the editor:

- **Drag and drop** image files (`PNG`, `JPEG`, `GIF`, or `WebP`, up to `10 MB`) onto the editor area, or **paste** an image directly from your clipboard (`Ctrl+V` / `⌘+V`).
- SemPKM immediately inserts an `![Uploading <name>...]()` placeholder at the drop or cursor position, uploads the image to `POST /browser/attachments/upload`, and replaces the placeholder in place with `![<alt>](/browser/attachments/<id>/<filename>)`.
- When you save (`Ctrl+S` / `⌘+S`) and return to read mode, the embedded image renders inline in the note body and is served to authenticated users with strict `X-Content-Type-Options: nosniff` headers.
- For security, uploads are validated by real image magic bytes (blocking `SVG` and `HTML` script vectors) and filenames are sanitized.

### Editor Groups (Split Panes)

Dockview organizes tabs into **editor groups**. Each group has its own tab bar and content area. You can have multiple groups arranged side-by-side, allowing you to view two or more objects simultaneously.

![Multiple tabs open across editor groups](images/15-multiple-tabs.png)

**How to create groups:**

- Press `Alt+\` to split right from the currently active group.
- Use the command palette (`Alt+K`) and choose "Split Right."
- Right-click a tab and select "Split Right."
- Drag a tab to the edge of the editor area -- dockview shows drop zones that let you create new groups to the left, right, top, or bottom.

**Managing groups:**

- Press `Alt+1` through `Alt+4` to focus a specific editor group by position.
- Click anywhere inside a group to make it the active group. The active group is indicated by an accent-colored top border on its tab bar.
- Close a group by closing all tabs within it -- the empty group is automatically removed unless it is the last one.
- Drag the borders between groups to resize their relative widths.

> **Tip:** Your editor group layout, including which tabs are open in each group and their sizes, is persisted automatically and restored when you return to the workspace.

### Named Layouts

SemPKM lets you save and restore named workspace layouts through the command palette:

**Saving a layout:**

1. Arrange your editor groups and tabs the way you want.
2. Press `Alt+K` to open the command palette.
3. Select **Save Layout As...** and type a name for the layout.
4. The current arrangement of groups, tabs, and sizes is saved to local storage.

**Restoring a layout:**

1. Press `Alt+K` and select **Restore Layout**.
2. Choose from the list of saved layouts.
3. The workspace rearranges to match the saved configuration.

**Deleting a layout:**

1. Press `Alt+K` and select **Delete Layout**.
2. Choose the layout to remove.

Named layouts are useful for switching between different work modes -- for example, a "Research" layout with a graph view alongside notes, or a "Review" layout with the lint panel prominently visible.

---

## The Details Panel (Right Column)

The right column is titled **Details** and contains two collapsible sections that update automatically when you select an object in the editor.

### Relations Section

The **Relations** section shows all edges connected to the currently active object, split into two subsections:

- **Outbound** -- edges where the current object is the source (e.g., a Note's "authored by" link pointing to a Person)
- **Inbound** -- edges where the current object is the target (e.g., a Project that references this Concept)

Edges are grouped by humanized predicate label (e.g., "Has note", "Target date", "Related to"). Each related object row shows a clickable label plus quick hover/focus actions to **Copy IRI** (`copy` icon) or **Open in tab** (`external-link` icon). Click the row itself to inspect edge provenance or click **Open in tab** to open the linked object.

For a deeper dive into relationships, see [Edges and Relationships](06-edges-and-relationships.md).

### Lint Section

The **Lint** section displays SHACL validation results for the current object. After you save an object, validation runs asynchronously and results stream into the panel in real time over SemPKM's live SSE Event Bus (`lint:complete`).

Results are categorized into three severity levels:

- **Violations** (red) -- constraint violations that block export
- **Warnings** (amber) -- advisory issues that do not block operations
- **Info** (blue) -- informational notes

Click any violation or warning to jump directly to the offending field — SemPKM automatically opens the **Edit Properties** sheet (if closed), scrolls the field into view, highlights it briefly, and focuses its input.

When all validations pass, a green confirmation message appears: "Object conforms to all constraints."

For details on validation behavior, see the validation section in [Working with Objects](05-working-with-objects.md).

> **Tip:** When an object is open in the editor, the Relations and Lint panels show a teal accent bar on their left edge — this indicates the panel content is scoped to the currently open object. When no object is open, the bar is hidden.

### Comments Section

The **COMMENTS** section lets you add threaded discussions to any object. When an object is open in the editor, the Comments panel shows existing comments and a text input for adding new ones.

**Adding a comment:**

1. Type your comment in the text area
2. Click **Post** (or press `Ctrl+Enter`)
3. Your comment appears with your display name and a timestamp

**Replying to comments:**

- Click **Reply** on any existing comment to start a threaded reply
- Replies are indented beneath the parent comment
- Thread depth is unlimited

Comments are stored server-side and visible to all users with access to the object.

### Inbox Section

When federation/WebID or shared graphs are active on your instance, the **INBOX** section appears in the right pane and shows instance-to-instance notifications relevant to your account — such as shared-graph invitations, sync alerts, object recommendations, and direct messages (LDN). On single-user instances without federation configured, it stays hidden so no idle polling occurs.

### Collaboration Section

When federation/WebID or shared graphs are active, the **COLLABORATION** section manages instance-to-instance **Shared Graphs** and **Contacts** — creating shared graphs, inviting remote collaborators by handle or WebID, and syncing RDF Patch updates (see [Chapter 50: Federation and Shared Graphs](50-federation.md)). On unconfigured single-user instances, it is omitted from the Details pane.

### Moving Sidebar Panels

Panels in the right sidebar (Relations, Lint) can be moved to the left sidebar (Explorer pane) and back:

1. Hover over a panel header — a grip icon appears on the left edge of the header
2. Drag the panel header to the left sidebar (Explorer pane) to move it there
3. Drag it back to the right sidebar to restore the default position

Panel positions are remembered across page reloads. This is useful if you prefer to keep the Relations panel visible alongside the object tree while keeping the editor area wider.

---

## The Bottom Panel

The bottom panel sits beneath the editor groups within the center column. It is **collapsed by default** (zero height) and can be toggled open with `Alt+J`.

![Bottom panel open showing Event Log tab](images/20-bottom-panel.png)

### Toggling and Resizing

- Press `Alt+J` to toggle the bottom panel open or closed
- Drag the resize handle at the top of the panel to adjust its height
- Click the **maximize button** (chevrons-up icon) in the panel header to expand the panel to fill the entire editor column, hiding the editor groups. Click again to restore.
- Click the **close button** (X icon) in the panel header to collapse the panel

The panel's open/closed state, height, active tab, and maximized state are all saved to local storage.

### Panel Tabs

The bottom panel has five tabs: **EVENT LOG**, **INFERENCE**, **AI COPILOT**, **LINT**, and **SPARQL** (for non-guest users):

| Tab | Description |
|-----|-------------|
| **SPARQL** | SPARQL Console for running ad-hoc queries against your triplestore |
| **EVENT LOG** | Timeline of all create, edit, and delete operations with diff views and undo support |
| **AI COPILOT** | AI-assisted knowledge management (planned for a future release) |

Click a tab label to switch between them. The **Event Log** tab lazy-loads its content the first time you activate it, so there is no performance cost until you actually need it.

The Event Log provides a filterable timeline of every operation performed on your data. Each event row shows a color-coded human verb badge (`Created`, `Updated`, `Edited body`, `Linked`, `Unlinked`, `Deleted` — with the underlying command identifier available on hover), affected objects, the user who performed it, and a timestamp. You can expand events to see property-level diffs and use the **Undo** button to create compensating events that reverse a change.

---

## Notifications, Dialogs & Live Event Bus

### Unified Top-Layer Toasts & Native Dialogs

SemPKM renders all transient feedback and confirmations in the browser's native top layer so notifications and modals are never clipped by Dockview panes, toolbars, or z-index stacking contexts:

- **Unified Toast Stack (`#sempkm-toasts`)** — Uses the HTML Popover API (`popover="manual"`) to display up to 5 stacked toast notifications (`success`, `error`, `info`, `warning`). Hovering or focusing a toast pauses its auto-dismiss timer. Commands that record an Event Log entry include an interactive **Undo** button that immediately invokes `POST /browser/events/{event_iri}/undo`.
- **Native `<dialog>` Modals** — Destructive confirmations (including htmx `hx-confirm` triggers) and text input prompts render as styled native `<dialog class="sempkm-dialog">` modals with keyboard Escape/Enter handling and backdrop click dismissal instead of browser-native `window.confirm()` or `window.prompt()` alerts.
- **Global Error Boundary** — Failed htmx requests are intercepted globally so raw JSON error payloads (`{"detail": ...}`) are never swapped into workspace panes; instead, SemPKM shows a readable toast notification and, for empty targets, a clean inline error card.

### Live Multiplexed SSE Event Bus (`/api/events/stream`)

To keep panels, lint results, context indicators, and graph views synchronized in real time without exhausting browser per-origin HTTP/1.1 connection limits, SemPKM multiplexes live updates over a single Server-Sent Events endpoint (`GET /api/events/stream`):

- **Typed Event Channels:** `lint:complete`, `context:update`, `context:stale`, `persona:switched`, `inference:complete`, `graph:event`, and `federation:inbox`.
- **Cross-Tab Leader Election:** Using the Web Locks API (`navigator.locks`) and `BroadcastChannel`, only **one leader tab** across all open SemPKM browser tabs holds the live `EventSource` connection and relays incoming events to every sibling tab. If the leader tab closes, another open tab seamlessly takes over the connection (with automatic exponential-backoff reconnection and a standalone fallback when browser multi-tab primitives are unavailable).

---

## The Command Palette

The **Command Palette** is a quick-access overlay for searching and executing workspace actions. Open it with `Alt+K` (or `F1`).

![Command palette overlay with searchable commands](images/09-command-palette.png)

The palette is powered by the `ninja-keys` web component and supports fuzzy search across all available actions. Commands are organized into sections:

| Section | Commands |
|---------|----------|
| **Objects** | Open Today's Daily Note (`Alt+D`), Daily Note: Previous/Next Day, Quick Capture (`Alt+N`), Create new object, Toggle Edit Mode (`Alt+E`), Delete Object, Create from Template, and recently opened objects |
| **Tools** | Run Validation (`Alt+Shift+V`) |
| **View** | Split Right (`Alt+\`), Close Group, Reopen Closed Tab (`Ctrl+Shift+T`), Toggle Panel (`Alt+J`), Maximize Panel, Toggle Lint Dashboard, Toggle Explorer Panel (`Alt+[`), Toggle Details Panel (`Alt+]`) |
| **Layout** | Save Pane Arrangement As..., Restore Pane Arrangement..., Delete Saved Arrangement... |
| **Persona** | Switch Workspace Profile..., Save Current Workspace Profile, Create New Workspace Profile... |
| **Views** | Open View Menu and browse any available view (dynamically loaded from installed Mental Models) |
| **Appearance** | Theme: Light, Theme: Dark, Theme: System Default |

The palette dynamically grows as you use the workspace: every object you open and every view available in your installed models is added as a searchable command. This means you can quickly jump to any object by pressing `Alt+K` and typing part of its name.

> **Tip:** The command palette shows keyboard shortcuts next to applicable commands, making it a convenient way to discover shortcuts you might not know about yet.

---

## Interactive Tutorials and Walkthroughs

The **Docs & Tutorials** page (sidebar **Meta** group, or the standalone `/guide` page) is the entry point for guided, in-workspace onboarding. Everything on it is built with [Driver.js](https://driverjs.com/) overlays that highlight the real interface rather than screenshots.

### Guided tours

| Tour | What it covers |
|------|----------------|
| **Welcome to SemPKM** | Sidebar, explorer, opening an object, Click-to-Edit & Edit Properties sheet, details panel, command palette, saving |
| **Creating Your First Object** | Type picker, the schema-generated form, saving your first object |

### Persona walkthroughs — "A Day in the Graph"

The **Walkthroughs** section mirrors the day-in-the-life stories on the SemPKM website. Pick a persona and follow their day, one chapter at a time or as a single run:

| Persona | Mental Model | Chapters |
|---------|--------------|----------|
| **Alice** — project lead | Basic PKM | 9:02 Daily Note & Quick Capture · 9:15 Give it a type · 11:30 Say how things connect · 14:00 Same graph, your lens · 16:45 Catch drift before it becomes debt · 18:00 History & immutable provenance |
| **Maya** — researcher | Research | 9:30 A paper becomes an object · 10:15 Claims, not highlights · 13:00 See the debate · 14:30 Synthesize on Spatial Canvas v3.0 · 15:45 Ask a precise question · 17:00 Share it with the lab |
| **Agents** — governed automation | Semantic Agents | 9:00 Agents as graph objects · 10:00 Agent Studio Home · 11:30 Shadow mode & epistemic quarantine · 14:00 Durable approvals & 1-click undo · 16:30 PROV-O provenance & MCP Server |

Each chapter opens the views, panels and sample objects it talks about — for example, Alice's afternoon opens the Task table, then the kanban, then the graph; Maya's afternoon opens Spatial Canvas v3.0 and the SPARQL console; Agents opens `Task Triage Assistant`, Agent Studio Home (`/browser/agents`), and the Event Log. Chapters need the persona's Mental Model (and its bundled sample objects) to be installed; if it is missing, the walkthrough tells you where to install it.

Completed chapters are ticked in the picker. Progress is stored in your browser (`sempkm_walkthrough_progress` in local storage) and can be reset per persona from the picker.

> **Note:** These onboarding personas are unrelated to [Workspace Personas](32-personas.md), which save panel layouts.

You can also start any tour from the command palette (**Help** section) or by linking straight to it:

| URL | Starts |
|-----|--------|
| `/browser/?tour=welcome` | Welcome tour |
| `/browser/?tour=create-object` | Creating Your First Object |
| `/browser/?tour=alice` | Alice's whole day |
| `/browser/?tour=maya:canvas` | One chapter (`persona:chapter`) |
| `/browser/?tour=agents` | Semantic Agents whole day |
| `/browser/?tour=agents:studio` | Agent Studio Home chapter |

---

## Keyboard Shortcut Summary

Here is a quick reference for all workspace-level shortcuts discussed in this chapter. For the full list (including Spatial Canvas shortcuts), see [Keyboard Shortcuts and Command Palette](08-keyboard-shortcuts.md).

| Shortcut | Action |
|----------|--------|
| `Alt+K` (or `F1`) | Open command palette |
| `Alt+D` | Open Today's Daily Note |
| `Alt+N` (or `Ctrl+Shift+N`) | Open Global Quick Capture |
| `Alt+J` | Toggle bottom panel |
| `Alt+\` | Split editor right |
| `Alt+Shift+\` | Toggle navigation sidebar (48px icon rail / expanded) |
| `Alt+[` | Toggle Explorer panel |
| `Alt+]` | Toggle Details panel |
| `Alt+W` | Close active tab |
| `Ctrl+Shift+T` | Reopen last closed tab |
| `Alt+S` | Save current object |
| `Alt+E` | Toggle inline body edit mode |
| `Alt+,` | Open Settings tab |
| `Alt+1` to `Alt+4` | Focus editor group 1-4 |

---

**Previous:** [Chapter 3: Installation and Setup](03-installation-and-setup.md) | **Next:** [Chapter 5: Working with Objects](05-working-with-objects.md)
