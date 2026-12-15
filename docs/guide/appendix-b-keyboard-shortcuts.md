# Appendix B: Keyboard Shortcut Reference

This appendix lists all keyboard shortcuts available in the SemPKM workspace. SemPKM uses the `Alt` modifier key to avoid conflicts with browser-reserved shortcuts.

## Global Shortcuts

These shortcuts work from anywhere in the workspace.

| Shortcut | Action | Description |
|----------|--------|-------------|
| `Alt+K` (or `F1`) | Open command palette | Opens the command palette for quick access to actions, views, and recently opened objects. |
| `Alt+S` | Save current object | Saves both form properties and Markdown body content of the active tab. |
| `Alt+W` | Close current tab | Closes the active tab in the active editor group. |
| `Ctrl+Shift+T` | Reopen closed tab | Reopens the most recently closed workspace tab. |
| `Alt+N` (or `Ctrl+Shift+N`) | Quick Capture | Opens the Global Quick Capture modal anywhere outside a text input (`Ctrl+Enter` / `Cmd+Enter` captures; `Shift+Ctrl+Enter` / `Shift+Cmd+Enter` creates & opens). |
| `Alt+D` | Open Today's Daily Note | Opens or creates today's Daily Note (`bpkm:noteType = "journal"`, `dcterms:date`) idempotently outside text inputs. |
| `Alt+Shift+V` | Run validation | Runs SHACL validation on the knowledge graph. |
| `Alt+E` | Toggle edit mode | Switches the active object between read mode and edit mode. |
| `Alt+,` | Open Settings | Opens the Settings tab in the active editor group. |
| `Alt+J` | Toggle bottom panel | Opens or closes the bottom panel (SPARQL console, event log). |
| `Escape` | Pop Holonic Lens | When an active Holonic Lens breadcrumb is visible (outside dialogs, sheets, and text inputs), pops back to the parent lens or clears the root lens. |

## Editor Group Shortcuts

These shortcuts manage the split editor layout.

| Shortcut | Action | Description |
|----------|--------|-------------|
| `Alt+\` | Split right | Creates a new editor group to the right of the active group. |
| `Alt+1` | Focus group 1 | Switches focus to the first (leftmost) editor group. |
| `Alt+2` | Focus group 2 | Switches focus to the second editor group. |
| `Alt+3` | Focus group 3 | Switches focus to the third editor group. |
| `Alt+4` | Focus group 4 | Switches focus to the fourth editor group. |

## Panel Shortcuts

These shortcuts control the visibility of workspace panels.

| Shortcut | Action | Description |
|----------|--------|-------------|
| `Alt+[` | Toggle Explorer panel | Shows or hides the left navigation pane (Explorer tree). |
| `Alt+Shift+\` | Toggle Navigation Sidebar | Collapses or expands the left navigation icon rail. |
| `Alt+]` | Toggle Details panel | Shows or hides the right details pane (Relations and Lint). |
| `Alt+J` | Toggle bottom panel | Shows or hides the bottom panel. |

## Spatial Canvas Shortcuts

These shortcuts work when a Spatial Canvas tab is active and focused (outside text inputs and inline editors).

| Shortcut | Action | Description |
|----------|--------|-------------|
| `/` | Quick Insert Slash Palette | Opens the floating Slash Palette (`/note`, `/sticky`, `/mindmap`, `/frame`, `/object`, `/convo`, `/portal`, `/import`). |
| `F` | Flip card (3D) | Flips the selected card between its front Markdown face and back face (SHACL properties, OWL badges, Margin Notes, IRI pill / AI Convo context). |
| `Delete` / `Backspace` | Remove card(s) or edge | Removes selected card(s) and incident edges from the canvas without deleting RDF objects; when edge(s) are selected, opens the two-mode edge delete prompt (**Hide on this canvas** or **Remove relationship from graph**). |
| `Ctrl+Z` / `Cmd+Z` | Undo | Undoes up to 40 canvas steps; automatically reverts backend RDF events (such as `edge.create` / Connect & Create) in the Event Log. |
| `Ctrl+Shift+Z` / `Ctrl+Y` (`Cmd+Shift+Z`) | Redo | Re-applies undone canvas steps. |
| `Ctrl+S` / `Cmd+S` | Save canvas | Saves the active canvas session immediately. |
| `Ctrl+A` / `Cmd+A` | Select all cards | Selects every card on the active canvas. |
| `Ctrl+C` / `Cmd+C` | Copy selection | Copies selected card(s) to the clipboard. |
| `Ctrl+X` / `Cmd+X` | Cut selection | Cuts selected card(s) to the clipboard. |
| `Ctrl+V` / `Cmd+V` | Paste / Outline-to-Tree | Pastes copied cards at the pointer or viewport center (or spawns a draft tree from an indented Markdown outline). |
| `Ctrl+D` / `Cmd+D` | Duplicate selection | Duplicates selected card(s) on the canvas. |
| `Ctrl+F` / `Cmd+F` | Find on canvas | Opens the in-canvas Find bar (`Escape` closes it). |
| `Ctrl+G` / `Cmd+G` | Group selection | Groups selected cards into a frame (`Ctrl+Shift+G` / `Cmd+Shift+G` ungroups). |
| `Tab` | Child branch / Cycle selection | Spawns a child mind-map branch on a selected Ephemeral Draft; cycles selection on RDF cards, `Shift+Tab`, or empty selection. |
| `Enter` | Sibling draft / Expand neighbors | Spawns a sibling draft on a selected Ephemeral Draft; toggles 1-hop expand on a selected RDF card. |
| `Arrow` keys (`Shift+Arrow` / `Alt+Arrow`) | Nudge card | Moves selected card(s) by 24 px (`120 px` with `Shift`, `1 px` fine nudge with `Alt`). |
| `Escape` | Clear / Cancel / Exit Trail | Closes active popovers or the Find bar, clears card/edge selection, cancels inline editing, or exits the Presentation Trail Player. |
| `ArrowRight` / `ArrowDown` / `Space` *(Trail Player)* | Next Trail stop | Advances to the next stop while an RDF Narrative Trail is playing. |
| `ArrowLeft` / `ArrowUp` *(Trail Player)* | Previous Trail stop | Steps back to the previous stop while an RDF Narrative Trail is playing. |
| `Shift+Drag` (empty canvas) | Marquee multi-select | Draws a marquee box to select multiple cards (`Shift+Click` toggles membership). |
| `Alt+Click` (on `[[wikilink]]`) | Expand wikilink | Places the linked object onto the canvas with a dashed wavy emerald `[[link]]` arrow. |
| `Alt+Drag` | Free placement / Frame-only drag | Moves a card without 24 px grid snap, or drags a Smart Frame without enclosed cards. |
| Double-click (empty canvas) | New Ephemeral Draft | Creates a new Ephemeral Draft card and focuses inline editing. |
| `Ctrl+Enter` / `Cmd+Enter` (inline editor) | Save Markdown | Commits inline Markdown edits (`[[` opens wikilink autocomplete). |

## Command Palette Actions

The following actions are available through the command palette (`Alt+K`) and may also have direct keyboard shortcuts.

| Action | Palette Section | Shortcut |
|--------|----------------|----------|
| Open Today's Daily Note | Objects | `Alt+D` |
| Daily Note: Previous Day | Objects | -- |
| Daily Note: Next Day | Objects | -- |
| Quick Capture | Objects | `Alt+N` |
| Create new object | Objects | -- |
| Toggle Edit Mode | Objects | `Alt+E` |
| Run Validation | Tools | `Alt+Shift+V` |
| Split Right | View | `Alt+\` |
| Close Group | View | -- |
| Reopen Closed Tab | View | `Ctrl+Shift+T` |
| Toggle Panel | View | `Alt+J` |
| Maximize Panel | View | -- |
| Toggle Explorer Panel | View | `Alt+[` |
| Toggle Navigation Sidebar | View | `Alt+Shift+\` |
| Toggle Details Panel | View | `Alt+]` |
| Open View Menu | Views | -- |
| Theme: Light | Appearance | -- |
| Theme: Dark | Appearance | -- |
| Theme: System Default | Appearance | -- |
| Browse: (view name) | Views | -- |
| Open: (object name) | Objects | -- |

> **Tip:** The command palette dynamically adds entries for views and recently opened objects. As you work with more objects, the palette becomes a quick launcher for jumping to anything in your workspace.

## Platform Notes

SemPKM uses the `Alt` modifier key on all platforms. Unlike `Ctrl`-based shortcuts, `Alt` shortcuts do not conflict with browser defaults (`Ctrl+W`, `Ctrl+N`, `Ctrl+T`, etc.), so the same bindings work consistently across Windows, macOS, and Linux.

## See Also

- [Keyboard Shortcuts and Command Palette](08-keyboard-shortcuts.md) -- detailed usage guide
- [The Workspace Interface](04-workspace-interface.md) -- workspace layout overview

---

**Previous:** [Appendix A: Environment Variable Reference](appendix-a-environment-variables.md) | **Next:** [Appendix C: Command API Reference](appendix-c-command-api-reference.md)
