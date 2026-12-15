<!-- GENERATED FILE. Do not edit. Source: models/notebook-sync/README.md. Regenerate with: python3 scripts/sync-model-docs.py -->
> **Bundled model documentation.** This page mirrors the `README.md` shipped inside the `notebook-sync` Mental Model archive. The same text is available in the app under **Admin > Models > Notebook Sync > Documentation** and at `/api/models/notebook-sync/docs`. To change it, edit `models/notebook-sync/README.md` and run `scripts/sync-model-docs.py`.

# Notebook Sync

**Model ID:** `notebook-sync` · **Namespace:** `urn:sempkm:model:notebook-sync:` · **Prefix:** `nb:`

The Notebook Sync model bridges physical and e-ink notebooks into SemPKM's knowledge graph. It provides a digital twin representation (**Notebook** → **Page** → **BulletEntry** + **InkStrokeLayer**) alongside **SyncChannel** provenance so analog captures, BuJo glyph states, and digital edits stay auditable and reconcilable.

## Types

### Notebook

A digital twin of a physical or e-ink notebook.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Notebook Name | string | ✓ | Display title (e.g., "Leuchtturm1917 Dotted A5") |
| Physical Format | enum | | `dotted-a5`, `ruled-a5`, `grid-b5`, `remarkable`, `supernote`, `blank` |
| Total Pages | integer | | Number of pages in the notebook |
| Cover Color | string | | Hex or label for cover identification |
| Status | enum | | `active`, `archived` |
| Default Channel | → SyncChannel | | Default capture/sync channel |
| Date Created | date | | Creation date |

### Page

An explicit numbered page (`P1..PN`) inside a notebook with a user-declared page type.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Page Title | string | ✓ | Title or heading for the page |
| Page Number | integer | ✓ | Physical page number |
| Page Type | enum | ✓ | `task`, `project`, `freeform`, `meeting`, `daily` |
| Notebook | → Notebook | ✓ | Parent notebook (`nb:inNotebook`) |
| Captured From Channel | → SyncChannel | | Origin channel |
| Last Scanned At | dateTime | | Timestamp of most recent snapshot |
| Scan Hash | string | | Content hash for unchanged-page skip |
| Snapshot URI | URI | | URI of stored snapshot image |

### BulletEntry

A structured BuJo-glyph line slot reconciled by geometry `(notebookId, pageNumber, regionId, slotIndex)`.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Entry Text | string | ✓ | Extracted line text |
| BuJo Glyph | enum | ✓ | `task-bullet`, `event-circle`, `note-dash`, `completed-x`, `migrated-right`, `scheduled-left`, `priority-star` |
| Status | enum | | `open`, `completed`, `migrated`, `scheduled`, `cancelled` |
| Page | → Page | ✓ | Source page (`nb:onPage`) |
| Slot Index | integer | | Sequential line slot position |
| Region ID | string | | Page-type extraction region identifier |
| Confidence Score | decimal | | Extractor confidence (0.0 – 1.0) |
| Needs Review | boolean | | Flagged for manual reconciliation |
| Parent Entry | → BulletEntry | | Optional indented parent entry |
| Last Edit Channel | → SyncChannel | | Most recent channel to modify this entry |
| Linked Task IRI | URI | | Optional linked task/object IRI in another model |

### SyncChannel

A configured capture, sync, or render-out surface for cross-channel provenance.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Channel Name | string | ✓ | Display name |
| Pattern | enum | ✓ | `lossy-capture`, `structured-sync`, `render-out`, `quick-capture` |
| Medium | enum | | `paper-camera`, `remarkable-cloud`, `e-ink-usb`, `obsidian-vault`, `mobile-widget` |
| Status | enum | | `connected`, `paused`, `disconnected` |
| Last Synced At | dateTime | | Last sync timestamp |
| Retention (Months) | integer | | Snapshot full-res retention window |

### InkStrokeLayer

Vector ink strokes, bounding boxes, or OCR crop overlays linked to a page.

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| Layer Label | string | ✓ | Descriptive label for the ink layer |
| Stroke Format | enum | ✓ | `svg-path`, `rm-lines`, `json-bbox`, `image-crop` |
| Page | → Page | ✓ | Target page (`nb:layerPage`) |
| Captured From Channel | → SyncChannel | | Origin channel |
| Bounding Box | string | | JSON bounding box coordinates |
| OCR Text | string | | Raw extracted text |
| Stroke Data | string | | Serialized stroke/slot payload |
| Captured Date | date | | Capture date |

## Relationships

```
Notebook ──defaultChannel──▸ SyncChannel
Page ──inNotebook──▸ Notebook (inverse: hasPage)
BulletEntry ──onPage──▸ Page (inverse: hasBulletEntry)
BulletEntry ──parentEntry──▸ BulletEntry
InkStrokeLayer ──layerPage──▸ Page
```

## Views and saved queries

Table views exist for every type, plus three saved queries:

| Query | Description |
|-------|-------------|
| Entries Needing Review | Low-confidence bullet entries flagged for manual confirmation |
| Open Notebook Tasks | Open bullet entries across notebooks |
| Notebook Digital Twin Graph | Graph linking notebooks, pages, and bullet entries |

## Installation

Go to **Admin > Models**, pick **Notebook Sync** from the bundled catalog (or enter `/app/models/notebook-sync`), and click **Install**.

---

**Back:** [Chapter 11: Mental Model Catalog](11-mental-model-catalog.md)
