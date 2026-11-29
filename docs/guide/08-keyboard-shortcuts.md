# Chapter 8: Keyboard Shortcuts and Command Palette

SemPKM's workspace is built for keyboard-driven productivity. Every frequent action has a shortcut, and the command palette gives you instant access to every command in the system. This chapter documents all available shortcuts and the full list of command palette actions.

> **Note:** SemPKM uses `Alt` as its modifier key to avoid conflicts with browser shortcuts (`Ctrl+W`, `Ctrl+N`, etc.). The `Alt` key works consistently across all platforms and browsers.

## Global Keyboard Shortcuts

These shortcuts work anywhere in the workspace, regardless of which pane or panel is focused.

### Navigation and Panels

| Shortcut | Action | Description |
|----------|--------|-------------|
| `Alt+K` (or `F1`) | Open Command Palette | Opens the searchable command palette. Start typing to filter commands, then press Enter to execute. |
| `Alt+J` | Toggle Bottom Panel | Shows or hides the bottom panel (SPARQL console, Event Log). |
| `Alt+[` | Toggle Explorer Pane | Collapses or expands the left explorer pane. |
| `Alt+]` | Toggle Details Pane | Collapses or expands the right details pane (Relations, Lint). |
| `Alt+Shift+\` | Toggle Navigation Sidebar | Expands or collapses the left navigation sidebar between the 48px icon rail and full width. |
| `Alt+,` | Open Settings | Opens the Settings tab in the editor area. |

### Editor and Tabs

| Shortcut | Action | Description |
|----------|--------|-------------|
| `Alt+S` | Save | Saves the current object -- both form properties and body content. After saving, the lint panel updates automatically over SSE. |
| `Alt+D` | Open Today's Daily Note | Opens today's Daily Note (`bpkm:noteType = "journal"`, `dcterms:date`) in a tab, creating it idempotently if it does not yet exist. |
| `Alt+E` | Toggle Edit Mode | Switches the current object between read mode and edit mode. In read mode, you see rendered properties and formatted markdown. In edit mode, you get the editable form and the code editor. |
| `Alt+W` | Close Tab | Closes the currently active tab. |
| `Ctrl+Shift+T` | Reopen Closed Tab | Reopens the most recently closed workspace tab. |
| `Alt+N` (or `Ctrl+Shift+N`) | Quick Capture | Opens the **Global Quick Capture** modal anywhere outside a text input to rapidly create a typed object with an optional Markdown body. Inside Quick Capture, press `Ctrl+Enter` / `Cmd+Enter` to Capture, or `Shift+Ctrl+Enter` / `Shift+Cmd+Enter` to Create & Open. |
| `Alt+\` | Split Right | Creates a new editor group to the right of the current one, splitting the editor area. Useful for viewing two objects or views side by side. |
| `Alt+1` through `Alt+4` | Focus Editor Group | Switches keyboard focus to editor group 1, 2, 3, or 4 (if that many groups exist). |

## Spatial Canvas Shortcuts

These shortcuts apply when a **Spatial Canvas** tab is active and focused (outside text inputs and inline editors). See [Chapter 28: Spatial Canvas](28-spatial-canvas.md) for full details.

| Shortcut | Action | Description |
|----------|--------|-------------|
| `/` | Quick Insert Slash Palette | Opens the floating Slash Palette at the cursor (`/note`, `/sticky`, `/mindmap`, `/frame`, `/object`, `/convo`, `/portal`, `/import`). |
| `F` | Flip Card (3D) | Flips the selected card in 3D between its front Markdown face and its back face (SHACL properties, OWL badges, Margin Notes, and IRI pill / AI Convo context settings). |
| `Delete` / `Backspace` | Remove Card(s) | Removes the selected card(s) and incident canvas edges from the board. Underlying RDF objects remain intact in the knowledge base. |
| `Ctrl+Z` / `Cmd+Z` | Undo | Steps backward through up to 40 canvas history snapshots. Also automatically reverts backend RDF events (such as `edge.create` or **Connect & Create Node**) in the Event Log. |
| `Ctrl+Shift+Z` / `Ctrl+Y` (`Cmd+Shift+Z`) | Redo | Steps forward through undone canvas snapshots. |
| `Ctrl+S` / `Cmd+S` | Save Canvas | Saves the active canvas session immediately (prompts for a session name on an unnamed draft). |
| `Tab` | Spawn Child Branch / Cycle Selection | On a selected **Ephemeral Draft**, spawns a child mind-map branch to the right and enters inline edit mode. On an RDF card, with `Shift+Tab`, or when nothing is selected, cycles card selection in spatial order. |
| `Enter` | Spawn Sibling / Expand Neighbors | On a selected **Ephemeral Draft**, spawns a sibling draft below sharing the same parent. On a selected **RDF card**, toggles 1-hop neighborhood expansion. |
| `Arrow` keys (`Shift+Arrow`) | Nudge Card | Moves the selected card by 24 px (`120 px` while holding `Shift`). |
| `Escape` | Clear / Cancel | Clears multi-selection and card selection, closes active popovers, or cancels inline editing. |
| `Shift+Drag` (empty canvas) | Marquee Multi-Select | Draws a selection rectangle to select multiple cards at once (`Shift+Click` toggles an individual card). |
| `Alt+Click` (on `[[wikilink]]`) | Expand Wikilink on Canvas | Places the wikilinked object directly on the canvas next to the source card and connects it with a dashed wavy emerald arrow (`[[link]]`). |
| `Alt+Drag` (card or Smart Frame) | Free Placement / Frame-Only Drag | Drags a card without 24 px grid snapping, or drags a Smart Frame header without moving enclosed cards. |
| Double-click (empty canvas) | New Ephemeral Draft | Creates a new Ephemeral Draft at the pointer and enters inline editing. |
| `Ctrl+Enter` / `Cmd+Enter` (in inline editor) | Save Inline Markdown | Commits inline Markdown edits (typing `[[` opens live wikilink autocomplete; use `ArrowUp`/`ArrowDown` and `Enter`/`Tab` to insert). |

## The Command Palette

The **command palette** is a searchable overlay that gives you access to every action in SemPKM. Press `Alt+K` (or `F1`) to open it. It uses the ninja-keys web component, providing a familiar experience similar to VS Code's Command Palette or Spotlight on macOS.

![Command palette open with search results and keyboard shortcuts](images/09-command-palette.png)

### How to Use the Palette

1. Press `Alt+K` (or `F1`) to open the palette.
2. Start typing to filter commands. The palette matches against command titles using fuzzy search.
3. Use the arrow keys to navigate the results list.
4. Press Enter to execute the selected command.
5. Press Escape to close the palette without executing anything.

### Full Command List

The command palette organizes commands into sections. Here is the complete list of built-in commands:

**Objects**

| Command | Shortcut | Description |
|---------|----------|-------------|
| Open Today's Daily Note | `Alt+D` | Opens or creates today's Daily Note idempotently. |
| Daily Note: Previous Day | -- | Opens or creates the previous day's Daily Note (relative to the active Daily Note tab or today). |
| Daily Note: Next Day | -- | Opens or creates the next day's Daily Note (relative to the active Daily Note tab or today). |
| Quick Capture | `Alt+N` | Opens the Global Quick Capture modal to create a typed object with an optional Markdown body. |
| Create new object | -- | Opens the full SHACL type picker to create a new object. |
| Toggle Edit Mode | `Alt+E` | Switches the active object between read and edit mode. |
| Delete Object | -- | Prompts to delete the active object tab. |
| Create from Template | -- | Instantiates a task template with pre-configured properties and edges. |

**Tools**

| Command | Shortcut | Description |
|---------|----------|-------------|
| Run Validation | `Alt+Shift+V` | Saves and validates the current object against SHACL shapes. |

**View**

| Command | Shortcut | Description |
|---------|----------|-------------|
| Split Right | `Alt+\` | Splits the editor area by adding a new group to the right. |
| Close Group | -- | Closes the current editor group (only available if more than one group exists). |
| Reopen Closed Tab | `Ctrl+Shift+T` | Reopens the most recently closed tab. |
| Toggle Panel | `Alt+J` | Shows or hides the bottom panel. |
| Maximize Panel | -- | Toggles the bottom panel between normal and maximized height. |
| Toggle Lint Dashboard | -- | Opens the lint dashboard in the bottom panel. |
| Toggle Explorer Panel | `Alt+[` | Collapses or expands the left explorer pane. |
| Toggle Details Panel | `Alt+]` | Collapses or expands the right details pane. |
| Toggle Navigation Sidebar | `Alt+Shift+\` | Expands or collapses the left navigation sidebar. |

**Layout**

| Command | Description |
|---------|-------------|
| Layout: Save As... | Saves the current workspace arrangement (groups, tabs, sizes) as a named layout. Type the name in the search field, then confirm. |
| Layout: Restore... | Restores a previously saved named layout. Shows a list of saved layouts to choose from. |
| Layout: Delete... | Deletes a saved named layout. |

**Navigation**

| Command | Description |
|---------|-------------|
| Import Vault | Opens the Obsidian vault import wizard. |

**Views**

| Command | Description |
|---------|-------------|
| Open View Menu | Opens the full view menu showing all available views grouped by source model. |

In addition to the static commands above, the command palette dynamically registers entries for:

- **All available views** -- each installed view specification appears as a "Browse:" command (e.g., "Browse: Table: Projects Table", "Browse: Cards: People Cards", "Browse: Graph: Notes Graph"). Selecting one opens the view in a new tab.
- **Recently opened objects** -- as you open objects from the explorer tree, they are added to the palette as searchable commands for quick re-access.

**Appearance**

| Command | Description |
|---------|-------------|
| Theme: Light | Switches to the light color theme. |
| Theme: Dark | Switches to the dark color theme. |
| Theme: System Default | Uses your operating system's preferred color scheme. |

## Tips for Keyboard-First Workflows

Here are some practical patterns for working efficiently with keyboard shortcuts.

### Quick Object Capture

1. Press `Alt+N` (or `Ctrl+Shift+N`) anywhere outside a text field to open **Global Quick Capture**.
2. Confirm or change the **Type** (your last-used type is remembered automatically).
3. Type a **Title** and optional Markdown body with `[[wikilinks]]`.
4. Press `Ctrl+Enter` / `Cmd+Enter` to capture and stay in the modal for rapid follow-up entries, or `Shift+Ctrl+Enter` / `Shift+Cmd+Enter` to create and open the object in a tab immediately.
5. Need full SHACL fields? Click **Full form** in the modal header (or run **Create new object** from `Alt+K`).

### Switching Between Views and Objects

1. Press `Alt+K` and type part of a view name (e.g., "proj table") to find "Browse: Table: Projects Table".
2. Press Enter to open the view.
3. Click a row in the table to open an object.
4. Press `Alt+K` and type part of the object's name to switch back to it later.

### Side-by-Side Comparison

1. Open the first object you want to compare.
2. Press `Alt+\` to split the editor.
3. The new editor group becomes active. Press `Alt+K` and open the second object.
4. Use `Alt+1` and `Alt+2` to switch focus between the two groups.

### Quick Validation Workflow

1. Open an object and press `Alt+E` to enter edit mode.
2. Make your changes.
3. Press `Alt+S` to save. Validation runs automatically after saving.
4. Check the right panel's Lint section for any issues.
5. If a lint issue points to a specific field, click it to jump directly to that field in the form.

### Managing Screen Space

- Press `Alt+[` to hide the explorer when you do not need the navigation tree.
- Press `Alt+]` to hide the details pane when you do not need relations or lint.
- Press `Alt+J` to toggle the bottom panel for SPARQL queries or the event log.
- These shortcuts let you maximize the editor area on smaller screens and restore the panels when needed.

> **Tip:** All pane sizes are remembered across sessions. When you toggle a panel open or closed, SemPKM saves the layout to your browser's local storage and restores it on your next visit.

### Saving and Restoring Layouts

- Use `Alt+K` and select **Layout: Save As...** to name and save your current workspace arrangement.
- Use `Alt+K` and select **Layout: Restore...** to switch between saved layouts.
- This is useful for maintaining different workspaces for different tasks -- a research layout, a review layout, a writing layout.

## Customization

Keyboard shortcuts in SemPKM are currently fixed and cannot be remapped through the UI. SemPKM uses the `Alt` modifier key instead of `Ctrl` to avoid conflicts with browser-reserved shortcuts (like `Ctrl+W` closing tabs or `Ctrl+N` opening new windows). The key letters mirror VS Code conventions where possible:

- `Alt+K` for command palette (VS Code uses `Ctrl+K`)
- `Alt+S` for save (VS Code uses `Ctrl+S`)
- `Alt+E` for edit mode toggle
- `Alt+J` for bottom panel toggle (VS Code uses `Ctrl+J`)
- `Alt+,` for settings (VS Code uses `Ctrl+,`)
- `Alt+\` for split editor (VS Code uses `Ctrl+\`)

The `F1` key also opens the command palette, matching the VS Code convention.

---

**Previous:** [Chapter 7: Browsing and Visualizing Data](07-browsing-and-visualizing.md) | **Next:** [Chapter 9: Understanding Mental Models](09-understanding-mental-models.md)
