"""Canvas persistence service backed by user_settings entries."""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from sqlalchemy import delete as sa_delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import UserSetting
from app.canvas.schemas import (
    CanvasDocument,
    CanvasEdge,
    CanvasFrame,
    CanvasLens,
    CanvasNode,
    CanvasStyleRule,
    CanvasTrail,
)
from app.rdf.namespaces import CURRENT_GRAPH, INFERRED_GRAPH, VALIDATIONS_GRAPH
from app.sparql.builder import safe_iri
from app.sparql.client import (
    _decode_sparql_unicode_escapes,
    _strip_sparql_non_code,
    _strip_sparql_strings,
    check_member_query_safety,
    inject_prefixes,
    scope_to_current_graph,
)

_SESSIONS_INDEX_KEY = "canvas.sessions.index"
_ACTIVE_SESSION_KEY = "canvas.active_session"
_SHELF_KEY = "canvas.shelf"

CANVAS_ATTACHMENTS_DIR_ENV = "SEMPKM_CANVAS_ATTACHMENTS_DIR"
MAX_CANVAS_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB

ALLOWED_CANVAS_ATTACHMENT_MIMES: dict[str, str] = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/svg+xml": ".svg",
    "application/pdf": ".pdf",
}

_ATTACHMENT_ID_RE = re.compile(r"^[a-zA-Z0-9_-]{8,64}$")
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SVG_DANGEROUS_RE = re.compile(
    rb"<\s*script\b|<\s*foreignobject\b|javascript\s*:|\bon[a-z]+\s*=",
    re.IGNORECASE,
)

CANVAS_SHAPE_VOCAB_PRED = "urn:sempkm:vocab:canvasShape"

# Deterministic heuristic defaults for Shapes-as-Proto-Types
PROTO_SHAPE_HEURISTICS: list[tuple[str, tuple[str, ...], str, str, str]] = [
    ("diamond", ("decision", "choice", "gate", "question"), "Decision", "git-branch", "#f59e0b"),
    ("cylinder", ("dataset", "database", "store", "corpus", "table"), "Dataset", "database", "#0ea5e9"),
    ("document", ("note", "paper", "document", "article", "source"), "Note", "file-text", "#0d9488"),
    ("ellipse", ("concept", "person", "topic", "entity", "idea"), "Concept", "circle-dot", "#8b5cf6"),
    ("pill", ("tag", "milestone", "status", "stage", "label"), "Milestone", "tag", "#10b981"),
    ("parallelogram", ("process", "workflow", "input", "output", "task"), "Task", "check-square", "#3b82f6"),
    ("rounded", ("task", "event", "project", "action", "note"), "Task", "check-square", "#0d9488"),
    ("rectangle", ("project", "note", "concept", "object"), "Project", "folder-kanban", "#6366f1"),
]

VALID_CANVAS_SHAPES = {entry[0] for entry in PROTO_SHAPE_HEURISTICS}


class RevisionConflictError(Exception):
    """Raised when an optimistic concurrency revision check fails on save."""

    def __init__(self, current_revision: int, expected_revision: int) -> None:
        self.current_revision = current_revision
        self.expected_revision = expected_revision
        super().__init__(
            f"Canvas revision conflict: expected {expected_revision}, current is {current_revision}"
        )


class CanvasService:
    """Persist and load user-scoped canvas documents via user_settings."""

    @staticmethod
    def _doc_key(canvas_id: str) -> str:
        return f"canvas.{canvas_id}.document"

    @staticmethod
    def _meta_key(canvas_id: str) -> str:
        return f"canvas.{canvas_id}.meta"

    @staticmethod
    def _snapshots_key(canvas_id: str) -> str:
        return f"canvas.{canvas_id}.snapshots"

    @staticmethod
    def _last_visit_key(canvas_id: str) -> str:
        return f"canvas.{canvas_id}.last_visit"

    @staticmethod
    def validate_document(document: dict) -> CanvasDocument:
        """Validate a canvas document and its Stage 3 nodes, edges, and frames.

        Returns a validated CanvasDocument without mutating *document* so v1
        optional-key omission invariants are preserved verbatim on persistence.
        """
        doc = CanvasDocument.model_validate(document)
        for node in doc.nodes:
            if isinstance(node, dict):
                CanvasNode.model_validate(node)
        for edge in doc.edges:
            if isinstance(edge, dict):
                CanvasEdge.model_validate(edge)
        if doc.frames:
            for frame in doc.frames:
                if isinstance(frame, dict):
                    CanvasFrame.model_validate(frame)
        if doc.styleRules:
            for rule in doc.styleRules:
                if isinstance(rule, dict):
                    CanvasStyleRule.model_validate(rule)
        if doc.lenses:
            for lens in doc.lenses:
                if isinstance(lens, dict):
                    CanvasLens.model_validate(lens)
        if doc.trails:
            for trail in doc.trails:
                if isinstance(trail, dict):
                    CanvasTrail.model_validate(trail)
        return doc

    async def load_document_with_meta(
        self,
        user_id: uuid.UUID,
        canvas_id: str,
        db: AsyncSession,
    ) -> tuple[dict, str | None, int]:
        """Load a canvas document, updated timestamp, and revision counter."""
        doc_row = await db.execute(
            select(UserSetting).where(
                UserSetting.user_id == user_id,
                UserSetting.key == self._doc_key(canvas_id),
            )
        )
        doc_setting = doc_row.scalar_one_or_none()

        meta_row = await db.execute(
            select(UserSetting).where(
                UserSetting.user_id == user_id,
                UserSetting.key == self._meta_key(canvas_id),
            )
        )
        meta_setting = meta_row.scalar_one_or_none()

        document: dict = {
            "nodes": [],
            "edges": [],
            "viewport": {"x": 0, "y": 0, "zoom": 1},
        }
        updated_at: str | None = None
        revision = 0

        if doc_setting and doc_setting.value:
            try:
                parsed = json.loads(doc_setting.value)
                if isinstance(parsed, dict):
                    document = parsed
            except Exception:
                pass

        if meta_setting and meta_setting.value:
            try:
                parsed_meta = json.loads(meta_setting.value)
                if isinstance(parsed_meta, dict):
                    updated_at = parsed_meta.get("updated_at")
                    raw_rev = parsed_meta.get("revision")
                    if isinstance(raw_rev, int) and raw_rev >= 0:
                        revision = raw_rev
            except Exception:
                pass

        return document, updated_at, revision

    async def load_document(
        self,
        user_id: uuid.UUID,
        canvas_id: str,
        db: AsyncSession,
    ) -> tuple[dict, str | None]:
        """Load a canvas document and updated timestamp for a user."""
        document, updated_at, _ = await self.load_document_with_meta(user_id, canvas_id, db)
        return document, updated_at

    async def save_document_with_meta(
        self,
        user_id: uuid.UUID,
        canvas_id: str,
        document: dict,
        db: AsyncSession,
        *,
        expected_revision: int | None = None,
    ) -> tuple[str, int]:
        """Upsert canvas document + metadata and return (updated_at, revision)."""
        meta_row = await db.execute(
            select(UserSetting).where(
                UserSetting.user_id == user_id,
                UserSetting.key == self._meta_key(canvas_id),
            )
        )
        existing_meta = meta_row.scalar_one_or_none()
        current_revision = 0
        if existing_meta and existing_meta.value:
            try:
                parsed_meta = json.loads(existing_meta.value)
                if isinstance(parsed_meta, dict):
                    raw_rev = parsed_meta.get("revision")
                    if isinstance(raw_rev, int) and raw_rev >= 0:
                        current_revision = raw_rev
            except Exception:
                pass

        if (
            expected_revision is not None
            and current_revision > 0
            and expected_revision != current_revision
        ):
            raise RevisionConflictError(current_revision, expected_revision)

        next_revision = current_revision + 1
        updated_at = datetime.now(tz=timezone.utc).isoformat()

        # Load previous document to append compact operation-log entries
        prev_doc_row = await db.execute(
            select(UserSetting).where(
                UserSetting.user_id == user_id,
                UserSetting.key == self._doc_key(canvas_id),
            )
        )
        prev_doc_setting = prev_doc_row.scalar_one_or_none()
        prev_doc: dict[str, Any] = {}
        if prev_doc_setting and prev_doc_setting.value:
            try:
                parsed_prev = json.loads(prev_doc_setting.value)
                if isinstance(parsed_prev, dict):
                    prev_doc = parsed_prev
            except Exception:
                prev_doc = {}

        doc_to_save = dict(document) if isinstance(document, dict) else {}
        merged_oplog = merge_canvas_op_log(
            prev_doc,
            doc_to_save,
            actor=str(user_id),
            timestamp=updated_at,
        )
        if merged_oplog:
            doc_to_save["opLog"] = merged_oplog
            if isinstance(document, dict):
                document["opLog"] = merged_oplog

        doc_value = json.dumps(doc_to_save)
        meta_value = json.dumps({"updated_at": updated_at, "revision": next_revision})

        await self._upsert_setting(db, user_id, self._doc_key(canvas_id), doc_value)
        await self._upsert_setting(db, user_id, self._meta_key(canvas_id), meta_value)

        # Keep sessions index updated_at in sync when saving a named session
        sessions = await self.list_sessions(user_id, db)
        index_changed = False
        for entry in sessions:
            if entry.get("id") == canvas_id:
                entry["updated_at"] = updated_at
                index_changed = True
                break
        if index_changed:
            await self._upsert_setting(
                db, user_id, _SESSIONS_INDEX_KEY, json.dumps(sessions)
            )

        await db.commit()
        return updated_at, next_revision

    async def save_document(
        self,
        user_id: uuid.UUID,
        canvas_id: str,
        document: dict,
        db: AsyncSession,
    ) -> str:
        """Upsert canvas document + metadata and return updated_at ISO timestamp."""
        updated_at, _ = await self.save_document_with_meta(
            user_id, canvas_id, document, db
        )
        return updated_at

    # ------------------------------------------------------------------
    # Session management
    # ------------------------------------------------------------------

    async def list_sessions(
        self, user_id: uuid.UUID, db: AsyncSession
    ) -> list[dict]:
        """Return the list of saved canvas sessions for this user."""
        row = await db.execute(
            select(UserSetting).where(
                UserSetting.user_id == user_id,
                UserSetting.key == _SESSIONS_INDEX_KEY,
            )
        )
        setting = row.scalar_one_or_none()
        if not setting or not setting.value:
            return []
        try:
            parsed = json.loads(setting.value)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []

    async def list_sessions_with_stats(
        self, user_id: uuid.UUID, db: AsyncSession
    ) -> list[dict]:
        """Return saved canvas sessions sorted by updated_at desc with node/edge counts."""
        await self.migrate_default_canvas(user_id, db)
        sessions = await self.list_sessions(user_id, db)
        if not sessions:
            return []

        active_id = await self.get_active_session_id(user_id, db)

        # Batch-load all document and meta rows in a single query
        session_ids = [s["id"] for s in sessions if s.get("id")]
        keys_to_load: list[str] = []
        for sid in session_ids:
            keys_to_load.append(self._doc_key(sid))
            keys_to_load.append(self._meta_key(sid))

        settings_map: dict[str, str] = {}
        if keys_to_load:
            rows = await db.execute(
                select(UserSetting).where(
                    UserSetting.user_id == user_id,
                    UserSetting.key.in_(keys_to_load),
                )
            )
            for row_obj in rows.scalars().all():
                if row_obj.value:
                    settings_map[row_obj.key] = row_obj.value

        enriched: list[dict] = []
        for entry in sessions:
            sid = entry.get("id")
            if not sid:
                continue
            node_count = 0
            edge_count = 0
            doc_raw = settings_map.get(self._doc_key(sid))
            if doc_raw:
                try:
                    parsed_doc = json.loads(doc_raw)
                    if isinstance(parsed_doc, dict):
                        nodes = parsed_doc.get("nodes")
                        edges = parsed_doc.get("edges")
                        if isinstance(nodes, list):
                            node_count = len(nodes)
                        if isinstance(edges, list):
                            edge_count = len(edges)
                except Exception:
                    pass

            updated_at = entry.get("updated_at")
            meta_raw = settings_map.get(self._meta_key(sid))
            if meta_raw:
                try:
                    parsed_meta = json.loads(meta_raw)
                    if isinstance(parsed_meta, dict) and parsed_meta.get("updated_at"):
                        meta_ts = parsed_meta["updated_at"]
                        if not updated_at or meta_ts > updated_at:
                            updated_at = meta_ts
                except Exception:
                    pass

            enriched.append({
                "id": sid,
                "name": entry.get("name") or "Untitled Canvas",
                "updated_at": updated_at,
                "node_count": node_count,
                "edge_count": edge_count,
                "is_active": sid == active_id,
            })

        enriched.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
        return enriched

    async def create_session(
        self,
        user_id: uuid.UUID,
        name: str,
        document: dict,
        db: AsyncSession,
    ) -> str:
        """Create a new named canvas session and persist its document."""
        return await self.save_session_as(user_id, name, document, db)

    async def get_session_entry(
        self,
        user_id: uuid.UUID,
        session_id: str,
        db: AsyncSession,
    ) -> dict | None:
        """Return the session index metadata dict for *session_id*, or None if not found."""
        sessions = await self.list_sessions(user_id, db)
        for entry in sessions:
            if entry.get("id") == session_id:
                return entry
        return None

    async def save_session_as(
        self,
        user_id: uuid.UUID,
        name: str,
        document: dict,
        db: AsyncSession,
    ) -> str:
        """Create a new named session, persist its document, and return the session id."""
        session_id = str(uuid.uuid4())[:8]
        updated_at = datetime.now(tz=timezone.utc).isoformat()

        # Persist document + meta without intermediate commit
        doc_value = json.dumps(document)
        meta_value = json.dumps({"updated_at": updated_at, "revision": 1})
        await self._upsert_setting(db, user_id, self._doc_key(session_id), doc_value)
        await self._upsert_setting(db, user_id, self._meta_key(session_id), meta_value)

        # Update sessions index
        sessions = await self.list_sessions(user_id, db)
        sessions.append({"id": session_id, "name": name, "updated_at": updated_at})
        await self._upsert_setting(db, user_id, _SESSIONS_INDEX_KEY, json.dumps(sessions))

        # Set as active session
        await self._upsert_setting(db, user_id, _ACTIVE_SESSION_KEY, session_id)

        await db.commit()
        return session_id

    async def rename_session(
        self,
        user_id: uuid.UUID,
        session_id: str,
        new_name: str,
        db: AsyncSession,
    ) -> dict | None:
        """Rename an existing canvas session. Returns updated entry or None if not found."""
        sessions = await self.list_sessions(user_id, db)
        cleaned_name = new_name.strip()
        target: dict | None = None
        for entry in sessions:
            if entry.get("id") == session_id:
                target = entry
                break
        if target is None:
            return None

        updated_at = datetime.now(tz=timezone.utc).isoformat()
        target["name"] = cleaned_name
        target["updated_at"] = updated_at
        await self._upsert_setting(db, user_id, _SESSIONS_INDEX_KEY, json.dumps(sessions))
        await db.commit()
        return {
            "id": session_id,
            "name": cleaned_name,
            "updated_at": updated_at,
        }

    async def get_active_session_id(
        self, user_id: uuid.UUID, db: AsyncSession
    ) -> str | None:
        """Return the id of the user's active canvas session, or None."""
        row = await db.execute(
            select(UserSetting).where(
                UserSetting.user_id == user_id,
                UserSetting.key == _ACTIVE_SESSION_KEY,
            )
        )
        setting = row.scalar_one_or_none()
        return setting.value if setting and setting.value else None

    async def set_active_session(
        self, user_id: uuid.UUID, session_id: str, db: AsyncSession
    ) -> None:
        """Set the active canvas session for the user."""
        await self._upsert_setting(db, user_id, _ACTIVE_SESSION_KEY, session_id)
        await db.commit()

    async def delete_session(
        self, user_id: uuid.UUID, session_id: str, db: AsyncSession
    ) -> bool:
        """Delete a named session and its data. Returns False if not found."""
        sessions = await self.list_sessions(user_id, db)
        found = [s for s in sessions if s.get("id") == session_id]
        if not found:
            return False

        # Remove from index
        sessions = [s for s in sessions if s.get("id") != session_id]
        await self._upsert_setting(db, user_id, _SESSIONS_INDEX_KEY, json.dumps(sessions))

        # Delete document, meta, snapshots, and last_visit rows
        for key in (
            self._doc_key(session_id),
            self._meta_key(session_id),
            self._snapshots_key(session_id),
            self._last_visit_key(session_id),
        ):
            await db.execute(
                sa_delete(UserSetting).where(
                    UserSetting.user_id == user_id,
                    UserSetting.key == key,
                )
            )

        # If active session was deleted, switch to another or clear
        active = await self.get_active_session_id(user_id, db)
        if active == session_id:
            new_active = sessions[0]["id"] if sessions else ""
            await self._upsert_setting(db, user_id, _ACTIVE_SESSION_KEY, new_active)

        await db.commit()
        return True

    async def migrate_default_canvas(
        self, user_id: uuid.UUID, db: AsyncSession
    ) -> str | None:
        """One-time migration: move 'default' canvas to a named session."""
        # Already migrated?
        sessions = await self.list_sessions(user_id, db)
        if sessions:
            return None

        # Check for existing default canvas
        row = await db.execute(
            select(UserSetting).where(
                UserSetting.user_id == user_id,
                UserSetting.key == self._doc_key("default"),
            )
        )
        doc_setting = row.scalar_one_or_none()
        if not doc_setting or not doc_setting.value:
            return None

        try:
            document = json.loads(doc_setting.value)
            if not isinstance(document, dict):
                return None
            # Only migrate if there's actual content
            nodes = document.get("nodes", [])
            if not nodes:
                return None
        except Exception:
            return None

        return await self.save_session_as(user_id, "My Canvas", document, db)

    # ------------------------------------------------------------------
    # Cross-Canvas Shelf
    # ------------------------------------------------------------------

    async def load_shelf(
        self, user_id: uuid.UUID, db: AsyncSession
    ) -> list[dict]:
        """Return staged Cross-Canvas Shelf items for this user."""
        row = await db.execute(
            select(UserSetting).where(
                UserSetting.user_id == user_id,
                UserSetting.key == _SHELF_KEY,
            )
        )
        setting = row.scalar_one_or_none()
        if not setting or not setting.value:
            return []
        try:
            parsed = json.loads(setting.value)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []

    async def save_shelf(
        self, user_id: uuid.UUID, items: list[dict], db: AsyncSession
    ) -> list[dict]:
        """Persist staged Cross-Canvas Shelf items (capped at 200)."""
        cleaned = [item for item in items if isinstance(item, dict)][:200]
        await self._upsert_setting(db, user_id, _SHELF_KEY, json.dumps(cleaned))
        await db.commit()
        return cleaned

    # ------------------------------------------------------------------
    # Named Immutable Snapshots & Since-Last-Visit Diff (NG-4 / Pillar E)
    # ------------------------------------------------------------------

    async def _load_snapshots_raw(
        self, user_id: uuid.UUID, canvas_id: str, db: AsyncSession
    ) -> list[dict[str, Any]]:
        row = await db.execute(
            select(UserSetting).where(
                UserSetting.user_id == user_id,
                UserSetting.key == self._snapshots_key(canvas_id),
            )
        )
        setting = row.scalar_one_or_none()
        if not setting or not setting.value:
            return []
        try:
            parsed = json.loads(setting.value)
            return [s for s in parsed if isinstance(s, dict)] if isinstance(parsed, list) else []
        except Exception:
            return []

    async def list_snapshots(
        self, user_id: uuid.UUID, canvas_id: str, db: AsyncSession
    ) -> list[dict[str, Any]]:
        """List immutable snapshot summaries (newest first)."""
        snaps = await self._load_snapshots_raw(user_id, canvas_id, db)
        return [
            {
                "id": str(s.get("id") or ""),
                "name": str(s.get("name") or "Snapshot"),
                "created_at": str(s.get("created_at") or ""),
                "revision": int(s.get("revision") or 0),
                "node_count": int(s.get("node_count") or 0),
                "edge_count": int(s.get("edge_count") or 0),
            }
            for s in snaps
            if s.get("id")
        ]

    async def create_snapshot(
        self,
        user_id: uuid.UUID,
        canvas_id: str,
        name: str,
        document: dict[str, Any],
        db: AsyncSession,
        *,
        revision: int = 0,
    ) -> dict[str, Any]:
        """Capture an immutable named snapshot for *canvas_id*."""
        cleaned_name = (name or "").strip()[:120] or "Snapshot"
        snap_id = f"snap_{uuid.uuid4().hex[:10]}"
        created_at = datetime.now(tz=timezone.utc).isoformat()
        doc_copy = copy.deepcopy(document if isinstance(document, dict) else {"nodes": [], "edges": [], "viewport": {"x": 0, "y": 0, "zoom": 1}})
        nodes = doc_copy.get("nodes") if isinstance(doc_copy.get("nodes"), list) else []
        edges = doc_copy.get("edges") if isinstance(doc_copy.get("edges"), list) else []
        entry = {
            "id": snap_id,
            "name": cleaned_name,
            "created_at": created_at,
            "revision": int(revision or 0),
            "node_count": len(nodes),
            "edge_count": len(edges),
            "document": doc_copy,
        }
        snaps = await self._load_snapshots_raw(user_id, canvas_id, db)
        snaps.insert(0, entry)
        snaps = snaps[:50]
        await self._upsert_setting(
            db, user_id, self._snapshots_key(canvas_id), json.dumps(snaps)
        )
        await db.commit()
        return {
            "id": snap_id,
            "name": cleaned_name,
            "created_at": created_at,
            "revision": int(revision or 0),
            "node_count": len(nodes),
            "edge_count": len(edges),
        }

    async def get_snapshot(
        self, user_id: uuid.UUID, canvas_id: str, snap_id: str, db: AsyncSession
    ) -> dict[str, Any] | None:
        """Return a stored immutable snapshot dict (including document) or None."""
        snaps = await self._load_snapshots_raw(user_id, canvas_id, db)
        for s in snaps:
            if s.get("id") == snap_id:
                return copy.deepcopy(s)
        return None

    async def restore_snapshot(
        self, user_id: uuid.UUID, canvas_id: str, snap_id: str, db: AsyncSession
    ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], int] | None:
        """Restore *snap_id* as the active canvas document, returning (summary, restored_doc, prev_doc, new_rev)."""
        snap = await self.get_snapshot(user_id, canvas_id, snap_id, db)
        if snap is None:
            return None
        prev_doc, _, _ = await self.load_document_with_meta(user_id, canvas_id, db)
        restored_doc = copy.deepcopy(
            snap.get("document") if isinstance(snap.get("document"), dict) else {"nodes": [], "edges": [], "viewport": {"x": 0, "y": 0, "zoom": 1}}
        )
        _, new_rev = await self.save_document_with_meta(user_id, canvas_id, restored_doc, db)
        summary = {
            "id": str(snap.get("id") or snap_id),
            "name": str(snap.get("name") or "Snapshot"),
            "created_at": str(snap.get("created_at") or ""),
            "revision": int(snap.get("revision") or 0),
            "node_count": int(snap.get("node_count") or 0),
            "edge_count": int(snap.get("edge_count") or 0),
        }
        return summary, restored_doc, prev_doc, new_rev

    async def record_visit(
        self, user_id: uuid.UUID, canvas_id: str, document: dict[str, Any], db: AsyncSession
    ) -> str:
        """Record a visit baseline snapshot for Since-Last-Visit diff."""
        visited_at = datetime.now(tz=timezone.utc).isoformat()
        payload = {
            "visited_at": visited_at,
            "document": copy.deepcopy(document if isinstance(document, dict) else {"nodes": [], "edges": []}),
        }
        await self._upsert_setting(
            db, user_id, self._last_visit_key(canvas_id), json.dumps(payload)
        )
        await db.commit()
        return visited_at

    async def compute_since_last_visit(
        self,
        user_id: uuid.UUID,
        canvas_id: str,
        current_document: dict[str, Any],
        db: AsyncSession,
        *,
        baseline_snapshot_id: str | None = None,
    ) -> dict[str, Any]:
        """Compute added/removed/moved/promoted cards compared to last visit or snapshot."""
        baseline_doc: dict[str, Any] | None = None
        visited_at: str | None = None

        if baseline_snapshot_id:
            snap = await self.get_snapshot(user_id, canvas_id, baseline_snapshot_id, db)
            if snap and isinstance(snap.get("document"), dict):
                baseline_doc = snap["document"]
                visited_at = str(snap.get("created_at") or "")
        else:
            row = await db.execute(
                select(UserSetting).where(
                    UserSetting.user_id == user_id,
                    UserSetting.key == self._last_visit_key(canvas_id),
                )
            )
            setting = row.scalar_one_or_none()
            if setting and setting.value:
                try:
                    parsed = json.loads(setting.value)
                    if isinstance(parsed, dict) and isinstance(parsed.get("document"), dict):
                        baseline_doc = parsed["document"]
                        visited_at = str(parsed.get("visited_at") or "")
                except Exception:
                    baseline_doc = None

        if baseline_doc is None:
            return {
                "hasBaseline": False,
                "visitedAt": None,
                "addedNodeIds": [],
                "removedNodeIds": [],
                "movedNodes": [],
                "promotedNodeIds": [],
                "summary": {"added": 0, "removed": 0, "moved": 0, "promoted": 0},
            }

        return compute_document_visit_diff(baseline_doc, current_document, visited_at=visited_at)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    async def _upsert_setting(
        self,
        db: AsyncSession,
        user_id: uuid.UUID,
        key: str,
        value: str,
    ) -> None:
        row = await db.execute(
            select(UserSetting).where(
                UserSetting.user_id == user_id,
                UserSetting.key == key,
            )
        )
        existing = row.scalar_one_or_none()
        if existing:
            existing.value = value
        else:
            db.add(UserSetting(user_id=user_id, key=key, value=value))


# ----------------------------------------------------------------------
# Canvas Attachments Storage & Validation (data/canvas-attachments/)
# ----------------------------------------------------------------------


class AttachmentValidationError(ValueError):
    """Raised when a canvas attachment upload fails MIME, magic-byte, or size checks."""


class AttachmentNotFoundError(FileNotFoundError):
    """Raised when a requested canvas attachment does not exist or fails containment."""


def get_canvas_attachments_dir() -> Path:
    """Return the root directory for storing uploaded canvas attachments."""
    configured = os.environ.get(CANVAS_ATTACHMENTS_DIR_ENV, "").strip()
    if configured:
        return Path(configured)
    return Path("./data/canvas-attachments")


def sanitize_attachment_id(raw_id: str) -> str:
    """Validate and return a safe attachment ID, rejecting traversal characters."""
    cleaned = (raw_id or "").strip()
    if (
        not cleaned
        or ".." in cleaned
        or "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or not _ATTACHMENT_ID_RE.match(cleaned)
    ):
        raise AttachmentValidationError("Invalid attachment ID")
    return cleaned


def resolve_contained_attachment_path(base_dir: Path, filename: str) -> Path:
    """Resolve *filename* inside *base_dir*, enforcing strict path containment."""
    resolved_base = base_dir.resolve()
    candidate = (resolved_base / filename).resolve()
    if not candidate.is_relative_to(resolved_base) or candidate == resolved_base:
        raise AttachmentValidationError("Attachment path escapes base directory")
    return candidate


def sanitize_attachment_filename(raw_name: str | None, canonical_ext: str) -> str:
    """Sanitize a user-supplied filename to a safe basename with validated extension."""
    raw = str(raw_name or "").replace("\\", "/").strip()
    basename = PurePosixPath(raw).name if raw else ""
    if basename in ("", ".", ".."):
        basename = "attachment"
    p = PurePosixPath(basename)
    orig_ext = p.suffix.lower()
    stem = p.stem if orig_ext else basename
    if canonical_ext == ".jpg" and orig_ext == ".jpeg":
        final_ext = ".jpeg"
    else:
        final_ext = canonical_ext
    cleaned_stem = _SAFE_NAME_RE.sub("-", stem).strip("._-")
    if not cleaned_stem or cleaned_stem in (".", ".."):
        cleaned_stem = "attachment"
    return f"{cleaned_stem[:80]}{final_ext}"


def detect_canvas_attachment_format(
    data: bytes,
    declared_mime: str | None = None,
) -> tuple[str, str]:
    """Sniff magic bytes for allowed canvas attachment types (images, SVG, PDF)."""
    if not data:
        raise AttachmentValidationError("Uploaded file is empty")
    if len(data) > MAX_CANVAS_ATTACHMENT_BYTES:
        raise AttachmentValidationError(
            f"Attachment size ({len(data)} bytes) exceeds 10 MB limit ({MAX_CANVAS_ATTACHMENT_BYTES} bytes)"
        )

    detected: tuple[str, str] | None = None
    stripped_head = data[:1024].lstrip()
    lower_head = stripped_head.lower()

    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        detected = ("image/png", ".png")
    elif data.startswith(b"\xff\xd8\xff"):
        detected = ("image/jpeg", ".jpg")
    elif data.startswith((b"GIF87a", b"GIF89a")):
        detected = ("image/gif", ".gif")
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        detected = ("image/webp", ".webp")
    elif stripped_head.startswith(b"%PDF-"):
        detected = ("application/pdf", ".pdf")
    elif (lower_head.startswith(b"<svg") or (lower_head.startswith(b"<?xml") and b"<svg" in lower_head)) and b"<svg" in data[:4096].lower():
        if _SVG_DANGEROUS_RE.search(data):
            raise AttachmentValidationError("SVG contains disallowed script or event-handler markup")
        detected = ("image/svg+xml", ".svg")

    if detected is None:
        raise AttachmentValidationError(
            "Unsupported or invalid file format. Allowed: PNG, JPEG, WebP, GIF, SVG, PDF."
        )

    norm_declared = (declared_mime or "").split(";", 1)[0].strip().lower()
    if norm_declared == "image/jpg":
        norm_declared = "image/jpeg"
    if norm_declared and norm_declared not in ("application/octet-stream", "binary/octet-stream"):
        if norm_declared not in ALLOWED_CANVAS_ATTACHMENT_MIMES:
            raise AttachmentValidationError(f"Unsupported MIME type: {norm_declared}")
        if norm_declared != detected[0]:
            raise AttachmentValidationError(
                f"Declared MIME type '{norm_declared}' does not match file content '{detected[0]}'"
            )

    return detected


def _write_bytes_atomic(target_path: Path, data: bytes) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target_path.stem[:12]}.",
        suffix=".tmp",
        dir=target_path.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target_path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def save_canvas_attachment(
    data: bytes,
    *,
    filename: str | None = None,
    declared_mime: str | None = None,
    user_id: str | None = None,
    base_dir: Path | None = None,
) -> dict:
    """Validate and persist a canvas attachment under *base_dir* (default data/canvas-attachments/)."""
    mime_type, ext = detect_canvas_attachment_format(data, declared_mime=declared_mime)
    clean_filename = sanitize_attachment_filename(filename, ext)
    attachment_id = sanitize_attachment_id(f"att-{uuid.uuid4().hex[:16]}")
    root_dir = base_dir if base_dir is not None else get_canvas_attachments_dir()
    root_dir.mkdir(parents=True, exist_ok=True)

    blob_name = f"{attachment_id}{ext}"
    meta_name = f"{attachment_id}.meta.json"
    blob_path = resolve_contained_attachment_path(root_dir, blob_name)
    meta_path = resolve_contained_attachment_path(root_dir, meta_name)

    meta = {
        "attachmentId": attachment_id,
        "filename": clean_filename,
        "mimeType": mime_type,
        "sizeBytes": len(data),
        "blobName": blob_name,
        "userId": str(user_id) if user_id else None,
        "createdAt": datetime.now(tz=timezone.utc).isoformat(),
    }
    _write_bytes_atomic(blob_path, data)
    _write_bytes_atomic(meta_path, json.dumps(meta, indent=2).encode("utf-8"))
    return {
        "attachmentId": attachment_id,
        "filename": clean_filename,
        "mimeType": mime_type,
        "sizeBytes": len(data),
        "url": f"/api/canvas/attachments/{attachment_id}",
    }


def load_canvas_attachment(
    attachment_id: str,
    *,
    base_dir: Path | None = None,
) -> tuple[Path, dict]:
    """Load and containment-check a stored canvas attachment by ID."""
    safe_id = sanitize_attachment_id(attachment_id)
    root_dir = base_dir if base_dir is not None else get_canvas_attachments_dir()
    meta_path = resolve_contained_attachment_path(root_dir, f"{safe_id}.meta.json")
    if not meta_path.is_file():
        raise AttachmentNotFoundError(f"Attachment not found: {safe_id}")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise AttachmentNotFoundError(f"Attachment metadata unreadable: {safe_id}") from exc
    if not isinstance(meta, dict) or not meta.get("blobName"):
        raise AttachmentNotFoundError(f"Invalid attachment metadata: {safe_id}")

    blob_name = str(meta["blobName"])
    if "/" in blob_name or "\\" in blob_name or ".." in blob_name:
        raise AttachmentValidationError("Invalid stored blob name")
    blob_path = resolve_contained_attachment_path(root_dir, blob_name)
    if not blob_path.is_file():
        raise AttachmentNotFoundError(f"Attachment blob missing: {safe_id}")
    return blob_path, meta


# ----------------------------------------------------------------------
# Semantic Lens & Data-Driven Style Rule Evaluator (NG-3 / Pillar C)
# ----------------------------------------------------------------------

_RULE_SPARQL_MUTATION_RE = re.compile(
    r"\b(INSERT|DELETE|DROP|CLEAR|LOAD|CREATE|MOVE|COPY|ADD)\b",
    re.IGNORECASE,
)
_RULE_SPARQL_ASK_RE = re.compile(
    r"^\s*(?:(?:PREFIX\s+[A-Za-z0-9_.-]*:\s*<[^>]*>|BASE\s*<[^>]*>)\s*)*(ASK)(?=\s|\{)",
    re.IGNORECASE | re.DOTALL,
)
_RELATIVE_AGE_RE = re.compile(r"^NOW\s*-\s*(\d+)\s*([DHM])$", re.IGNORECASE)
_RULE_CURIE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*:[A-Za-z0-9_.-]+$")
_RULE_UNSAFE_SCHEMES = frozenset({
    "javascript",
    "data",
    "vbscript",
    "file",
    "blob",
    "about",
    "ftp",
    "mailto",
    "tel",
})
_RULE_FORBIDDEN_CHARS_RE = re.compile(r'[<>"\\{}\s]')


class RuleValidationError(ValueError):
    """Raised when a canvas style rule contains an invalid IRI or unsafe SPARQL."""


def validate_readonly_ask_sparql(
    query: str,
    *,
    user_role: str = "owner",
) -> str:
    """Validate that a style-rule ``sparql_ask`` query is a safe read-only ASK."""
    cleaned = (query or "").strip()
    if not cleaned:
        raise RuleValidationError("sparql_ask query must not be empty")

    try:
        decoded, _ = _decode_sparql_unicode_escapes(cleaned)
    except Exception as exc:
        raise RuleValidationError("Invalid SPARQL Unicode escape in sparql_ask") from exc

    stripped_strings = _strip_sparql_strings(decoded)
    mut_match = _RULE_SPARQL_MUTATION_RE.search(stripped_strings)
    if mut_match:
        raise RuleValidationError(
            f"Mutating SPARQL keyword '{mut_match.group(1).upper()}' is not allowed in sparql_ask"
        )

    stripped_code = _strip_sparql_non_code(decoded)
    mut_code_match = _RULE_SPARQL_MUTATION_RE.search(stripped_code)
    if mut_code_match:
        raise RuleValidationError(
            f"Mutating SPARQL keyword '{mut_code_match.group(1).upper()}' is not allowed in sparql_ask"
        )

    if not _RULE_SPARQL_ASK_RE.search(stripped_code):
        raise RuleValidationError("sparql_ask condition must be a read-only ASK query")

    if user_role == "member":
        check_member_query_safety(cleaned)

    return cleaned


def _extract_ask_inner_pattern(query: str) -> str | None:
    """Extract the outer `{ ... }` group graph pattern from an ASK query."""
    decoded, _ = _decode_sparql_unicode_escapes(query)
    stripped = _strip_sparql_non_code(decoded)
    ask_match = _RULE_SPARQL_ASK_RE.search(stripped)
    if not ask_match:
        return None
    open_idx = stripped.find("{", ask_match.end(1))
    if open_idx == -1:
        return None
    depth = 0
    close_idx = -1
    for idx in range(open_idx, len(stripped)):
        ch = stripped[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                close_idx = idx
                break
    if close_idx == -1:
        return None
    return decoded[open_idx + 1 : close_idx].strip()


def _extract_prologue(query: str) -> str:
    """Return any BASE / PREFIX declarations preceding ASK."""
    decoded, _ = _decode_sparql_unicode_escapes(query)
    stripped = _strip_sparql_non_code(decoded)
    ask_match = _RULE_SPARQL_ASK_RE.search(stripped)
    if not ask_match:
        return ""
    return decoded[: ask_match.start(1)].strip()


def _validate_rule_iri_or_path(raw_value: Any, field_name: str) -> None:
    """Validate rule ``typeIri`` / ``propertyPath`` values against injection and unsafe schemes."""
    if raw_value is None:
        return
    raw = str(raw_value).strip()
    if not raw:
        return
    if _RULE_FORBIDDEN_CHARS_RE.search(raw):
        try:
            safe_iri(raw)
        except ValueError as exc:
            raise RuleValidationError(f"Invalid {field_name} in rule: {raw}") from exc
    if ":" in raw:
        scheme_or_prefix = raw.split(":", 1)[0].lower()
        is_explicit_iri = raw.lower().startswith(("http://", "https://", "urn:")) or "://" in raw
        if is_explicit_iri or scheme_or_prefix in _RULE_UNSAFE_SCHEMES or not _RULE_CURIE_RE.match(raw):
            try:
                safe_iri(raw)
            except ValueError as exc:
                raise RuleValidationError(f"Invalid {field_name} in rule: {raw}") from exc


def _resolve_rule_iri(raw: str | None, prefix_registry: Any = None) -> str | None:
    """Resolve and validate an IRI or QName with ``safe_iri``."""
    candidate = (raw or "").strip()
    if not candidate:
        return None
    if prefix_registry is not None and ":" in candidate and not candidate.startswith(("http://", "https://", "urn:")):
        try:
            expanded = prefix_registry.expand(candidate)
            if expanded:
                candidate = expanded
        except Exception:
            pass
    try:
        safe_iri(candidate)
        return candidate
    except ValueError:
        return None


def _local_name_ci(iri: str) -> str:
    if "#" in iri:
        return iri.rsplit("#", 1)[-1].lower()
    if "/" in iri:
        return iri.rsplit("/", 1)[-1].lower()
    if ":" in iri:
        return iri.rsplit(":", 1)[-1].lower()
    return iri.lower()


def _parse_relative_or_date_value(raw: Any) -> tuple[float | None, datetime | None]:
    """Parse numeric float or ISO datetime / relative `NOW-30D` expression."""
    if raw is None or isinstance(raw, bool):
        return None, None
    if isinstance(raw, (int, float)):
        return float(raw), None
    text = str(raw).strip()
    if not text:
        return None, None
    rel = _RELATIVE_AGE_RE.match(text)
    if rel:
        amount = int(rel.group(1))
        unit = rel.group(2).upper()
        delta = (
            timedelta(days=amount)
            if unit == "D"
            else (timedelta(hours=amount) if unit == "H" else timedelta(minutes=amount))
        )
        return None, datetime.now(tz=timezone.utc) - delta
    try:
        return float(text), None
    except ValueError:
        pass
    iso_candidate = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return None, dt
    except ValueError:
        return None, None


def _compare_property_values(
    candidate_values: list[str],
    op: str,
    target_val: Any,
) -> bool:
    """Evaluate `eq`/`neq`/`gt`/`lt`/`contains`/`missing` over candidate string values."""
    norm_op = (op or "eq").strip().lower()
    non_empty = [v for v in candidate_values if v is not None and str(v).strip() != ""]

    if norm_op == "missing":
        return len(non_empty) == 0

    if not non_empty:
        return norm_op == "neq"

    target_str = "" if target_val is None else str(target_val).strip()
    target_lower = target_str.lower()

    if norm_op == "eq":
        return any(str(v).strip().lower() == target_lower for v in non_empty)
    if norm_op == "neq":
        return all(str(v).strip().lower() != target_lower for v in non_empty)
    if norm_op == "contains":
        return any(target_lower in str(v).lower() for v in non_empty)

    if norm_op in ("gt", "lt", "gte", "lte"):
        tgt_num, tgt_dt = _parse_relative_or_date_value(target_val)
        for v in non_empty:
            val_num, val_dt = _parse_relative_or_date_value(v)
            if tgt_num is not None and val_num is not None:
                if (
                    (norm_op == "gt" and val_num > tgt_num)
                    or (norm_op == "lt" and val_num < tgt_num)
                    or (norm_op == "gte" and val_num >= tgt_num)
                    or (norm_op == "lte" and val_num <= tgt_num)
                ):
                    return True
            elif tgt_dt is not None and val_dt is not None:
                if (
                    (norm_op == "gt" and val_dt > tgt_dt)
                    or (norm_op == "lt" and val_dt < tgt_dt)
                    or (norm_op == "gte" and val_dt >= tgt_dt)
                    or (norm_op == "lte" and val_dt <= tgt_dt)
                ):
                    return True
            else:
                v_str = str(v).strip()
                if (
                    (norm_op == "gt" and v_str > target_str)
                    or (norm_op == "lt" and v_str < target_str)
                    or (norm_op == "gte" and v_str >= target_str)
                    or (norm_op == "lte" and v_str <= target_str)
                ):
                    return True
        return False

    return False


def _node_in_frame(node: dict[str, Any], frame: dict[str, Any]) -> bool:
    """Return True if *node* center sits inside *frame* bounds."""
    nx = float(node.get("x") or 0)
    ny = float(node.get("y") or 0)
    nw = float(node.get("width") or 260)
    nh = float(node.get("height") or 140)
    cx = nx + nw / 2.0
    cy = ny + nh / 2.0

    fx = float(frame.get("x") or 0)
    fy = float(frame.get("y") or 0)
    fw = float(frame.get("width") or 420)
    fh = (
        float(frame["expandedHeight"])
        if frame.get("collapsed") and isinstance(frame.get("expandedHeight"), (int, float))
        else float(frame.get("height") or 300)
    )
    return fx <= cx <= fx + fw and fy <= cy <= fy + fh


async def evaluate_canvas_style_rules(
    document: dict[str, Any],
    *,
    style_rules: list[dict[str, Any]] | None = None,
    active_lens_names: list[str] | None = None,
    client: Any = None,
    prefix_registry: Any = None,
    user_role: str = "owner",
) -> dict[str, Any]:
    """Evaluate canvas style rules against *document* and optional live triplestore data."""
    doc = document if isinstance(document, dict) else {}
    nodes = [n for n in (doc.get("nodes") or []) if isinstance(n, dict) and n.get("id")]
    edges = [e for e in (doc.get("edges") or []) if isinstance(e, dict)]
    frames = [f for f in (doc.get("frames") or []) if isinstance(f, dict)]

    raw_rules = style_rules if style_rules is not None else (doc.get("styleRules") or [])
    raw_lenses = doc.get("lenses") or []

    # Determine which lenses are active
    active_lenses_set: set[str] | None = None
    if active_lens_names is not None:
        active_lenses_set = {str(name).strip() for name in active_lens_names if str(name).strip()}
    elif isinstance(raw_lenses, list) and raw_lenses:
        lens_map = {
            str(l.get("name") or l.get("id")): bool(l.get("enabled", False))
            for l in raw_lenses
            if isinstance(l, dict) and (l.get("name") or l.get("id"))
        }
    else:
        lens_map = {}

    parsed_rules: list[dict[str, Any]] = []
    for idx, raw_rule in enumerate(raw_rules):
        if not isinstance(raw_rule, dict):
            continue
        cond = raw_rule.get("condition") if isinstance(raw_rule.get("condition"), dict) else {}
        kind = str(cond.get("kind") or "").strip()
        if kind == "sparql_ask":
            validate_readonly_ask_sparql(str(cond.get("sparql") or ""), user_role=user_role)
        _validate_rule_iri_or_path(cond.get("typeIri"), "typeIri")
        _validate_rule_iri_or_path(cond.get("type"), "typeIri")
        _validate_rule_iri_or_path(cond.get("propertyPath"), "propertyPath")
        _validate_rule_iri_or_path(cond.get("property"), "propertyPath")

        rule_id = str(raw_rule.get("id") or f"rule_{idx + 1}")
        rule_name = str(raw_rule.get("name") or rule_id)
        lens_name = raw_rule.get("lensName")
        if active_lenses_set is not None:
            is_enabled = (
                (lens_name in active_lenses_set) if lens_name else bool(raw_rule.get("enabled", True))
            )
        else:
            if lens_name and lens_name in lens_map:
                is_enabled = bool(lens_map[lens_name]) and bool(raw_rule.get("enabled", True))
            else:
                is_enabled = bool(raw_rule.get("enabled", True))

        channels_raw = raw_rule.get("channels") if isinstance(raw_rule.get("channels"), dict) else {}
        channels = dict(channels_raw)
        for ch_key in ("fill", "border", "badge", "icon", "shape", "opacity", "edgeStyle"):
            if ch_key not in channels and raw_rule.get(ch_key) is not None:
                channels[ch_key] = raw_rule[ch_key]

        parsed_rules.append({
            "id": rule_id,
            "name": rule_name,
            "lensName": lens_name,
            "enabled": is_enabled,
            "target": str(raw_rule.get("target") or "node"),
            "condition": cond,
            "channels": channels,
            "priority": int(raw_rule.get("priority") or 0),
        })

    parsed_rules.sort(key=lambda r: r["priority"])

    # Collect valid RDF IRIs using safe_iri()
    rdf_node_iris: list[str] = []
    safe_iri_by_node_id: dict[str, str] = {}
    for node in nodes:
        if node.get("storage") == "ephemeral":
            continue
        raw_iri = str(node.get("uri") or node.get("id") or "").strip()
        if not raw_iri:
            continue
        try:
            safe_iri(raw_iri)
            safe_iri_by_node_id[node["id"]] = raw_iri
            if raw_iri not in rdf_node_iris:
                rdf_node_iris.append(raw_iri)
        except ValueError:
            continue

    # Compute canvas degree (respecting hiddenEdges)
    hidden_set = {str(h) for h in (doc.get("hiddenEdges") or [])}
    deg_in: dict[str, int] = {n["id"]: 0 for n in nodes}
    deg_out: dict[str, int] = {n["id"]: 0 for n in nodes}
    for e in edges:
        eid = str(e.get("id") or "")
        if eid and eid in hidden_set:
            continue
        src = str(e.get("source") or "")
        tgt = str(e.get("target") or "")
        if src in deg_out:
            deg_out[src] += 1
        if tgt in deg_in:
            deg_in[tgt] += 1

    # Query triplestore lazily only for active conditions that need it
    active_rules = [r for r in parsed_rules if r["enabled"]]
    needs_rdf_props = any(
        r["condition"].get("kind") in ("type", "property_test") for r in active_rules
    )
    needs_shacl = any(r["condition"].get("kind") == "shacl_violation" for r in active_rules)

    rdf_types_by_iri: dict[str, set[str]] = {iri: set() for iri in rdf_node_iris}
    rdf_props_by_iri: dict[str, dict[str, list[str]]] = {iri: {} for iri in rdf_node_iris}
    shacl_viol_by_iri: dict[str, set[str]] = {iri: set() for iri in rdf_node_iris}

    if client is not None and rdf_node_iris:
        values_clause = " ".join(safe_iri(iri) for iri in rdf_node_iris)
        if needs_rdf_props:
            sparql_props = f"""
            SELECT ?s ?p ?o WHERE {{
              VALUES ?s {{ {values_clause} }}
              {{
                GRAPH <{CURRENT_GRAPH}> {{ ?s ?p ?o . }}
              }}
              UNION
              {{
                GRAPH <{INFERRED_GRAPH}> {{ ?s ?p ?o . }}
              }}
            }}
            """
            try:
                res = await client.query(sparql_props)
                for row in res.get("results", {}).get("bindings", []):
                    s_val = row.get("s", {}).get("value", "")
                    p_val = row.get("p", {}).get("value", "")
                    o_val = row.get("o", {}).get("value", "")
                    if s_val not in rdf_props_by_iri or not p_val:
                        continue
                    if p_val == "http://www.w3.org/1999/02/22-rdf-syntax-ns#type":
                        rdf_types_by_iri[s_val].add(o_val)
                    else:
                        rdf_props_by_iri[s_val].setdefault(p_val, []).append(o_val)
            except Exception:
                pass

        if needs_shacl:
            try:
                latest_q = f"""
                SELECT ?run WHERE {{
                  GRAPH <{VALIDATIONS_GRAPH}> {{
                    <urn:sempkm:lint-latest> <urn:sempkm:latestRun> ?run .
                  }}
                }} LIMIT 1
                """
                latest_res = await client.query(latest_q)
                latest_rows = latest_res.get("results", {}).get("bindings", [])
                run_iri = latest_rows[0].get("run", {}).get("value", "") if latest_rows else ""
                if run_iri:
                    safe_run = safe_iri(run_iri)
                    viol_q = f"""
                    PREFIX sh: <http://www.w3.org/ns/shacl#>
                    PREFIX sempkm: <urn:sempkm:>
                    SELECT ?s ?sev WHERE {{
                      VALUES ?s {{ {values_clause} }}
                      GRAPH {safe_run} {{
                        ?res a sempkm:LintResult ;
                             sh:focusNode ?s ;
                             sh:resultSeverity ?sev .
                      }}
                    }}
                    """
                    viol_res = await client.query(viol_q)
                    for row in viol_res.get("results", {}).get("bindings", []):
                        s_val = row.get("s", {}).get("value", "")
                        sev_val = row.get("sev", {}).get("value", "")
                        if s_val in shacl_viol_by_iri and sev_val:
                            shacl_viol_by_iri[s_val].add(sev_val)
            except Exception:
                pass

    # Pre-evaluate sparql_ask rules in batch per rule
    sparql_ask_matches: dict[str, set[str]] = {}
    sparql_ask_errors: dict[str, str] = {}
    for rule in active_rules:
        if rule["condition"].get("kind") != "sparql_ask":
            continue
        ask_text = str(rule["condition"].get("sparql") or "").strip()
        matched_iris: set[str] = set()
        if client is not None and rdf_node_iris:
            inner = _extract_ask_inner_pattern(ask_text)
            prologue = _extract_prologue(ask_text)
            values_clause = " ".join(safe_iri(iri) for iri in rdf_node_iris)
            pattern_text = inner if inner is not None else ask_text
            var_name = "?this" if "?this" in pattern_text else ("?s" if "?s" in pattern_text else None)
            try:
                if inner is not None and var_name is not None:
                    select_raw = (
                        f"{prologue}\n"
                        f"SELECT DISTINCT {var_name} WHERE {{\n"
                        f"  VALUES {var_name} {{ {values_clause} }}\n"
                        f"  {inner}\n"
                        f"}}"
                    ).strip()
                    scoped = scope_to_current_graph(
                        inject_prefixes(select_raw),
                        include_inferred=True,
                        include_mirrored=False,
                    )
                    res = await client.query(scoped)
                    key = var_name[1:]
                    for row in res.get("results", {}).get("bindings", []):
                        cell = row.get(key)
                        if cell and cell.get("value"):
                            matched_iris.add(cell["value"])
                else:
                    scoped = scope_to_current_graph(
                        inject_prefixes(ask_text),
                        include_inferred=True,
                        include_mirrored=False,
                    )
                    res = await client.query(scoped)
                    if res.get("boolean") is True:
                        matched_iris.update(rdf_node_iris)
            except Exception as exc:
                sparql_ask_errors[rule["id"]] = str(exc)
        sparql_ask_matches[rule["id"]] = matched_iris

    # Helper to gather property values for any node
    def _collect_node_prop_values(node: dict[str, Any], prop_path: str) -> list[str]:
        vals: list[str] = []
        norm_prop = _resolve_rule_iri(prop_path, prefix_registry) or prop_path.strip()
        target_local = _local_name_ci(norm_prop)

        iri = safe_iri_by_node_id.get(node["id"])
        if iri and iri in rdf_props_by_iri:
            for p_iri, p_vals in rdf_props_by_iri[iri].items():
                if p_iri == norm_prop or _local_name_ci(p_iri) == target_local:
                    vals.extend(p_vals)

        for chip in node.get("shaclChips") or []:
            if not isinstance(chip, dict):
                continue
            c_path = str(chip.get("path") or "").strip()
            c_label = str(chip.get("label") or "").strip().lower()
            if (
                (c_path and (c_path == norm_prop or _local_name_ci(c_path) == target_local))
                or (c_label and (c_label == target_local or c_label == prop_path.strip().lower()))
            ):
                if chip.get("value") is not None:
                    vals.append(str(chip["value"]))

        if isinstance(node.get("properties"), dict):
            for pk, pv in node["properties"].items():
                if pk == norm_prop or _local_name_ci(str(pk)) == target_local:
                    if isinstance(pv, list):
                        vals.extend(str(item) for item in pv)
                    elif pv is not None:
                        vals.append(str(pv))

        # Built-in fallback fields (e.g. title, markdown, color, shape)
        if target_local in ("title", "label") and node.get("title") is not None:
            vals.append(str(node["title"]))
        elif target_local in ("markdown", "body", "description") and node.get("markdown"):
            vals.append(str(node["markdown"]))
        elif target_local == "color" and node.get("color"):
            vals.append(str(node["color"]))
        elif target_local == "shape" and node.get("shape"):
            vals.append(str(node["shape"]))

        return vals

    def _node_matches(node: dict[str, Any], rule: dict[str, Any]) -> bool:
        cond = rule["condition"]
        kind = str(cond.get("kind") or "")
        nid = node["id"]
        iri = safe_iri_by_node_id.get(nid)

        if kind == "type":
            raw_t = str(cond.get("typeIri") or cond.get("type") or "").strip()
            if not raw_t:
                return False
            resolved_t = _resolve_rule_iri(raw_t, prefix_registry) or raw_t
            node_types = set()
            if node.get("typeIri"):
                node_types.add(str(node["typeIri"]))
            if node.get("type"):
                node_types.add(str(node["type"]))
            if iri and iri in rdf_types_by_iri:
                node_types.update(rdf_types_by_iri[iri])
            if resolved_t in node_types or raw_t in node_types:
                return True
            t_local = _local_name_ci(resolved_t)
            if node.get("typeLabel") and str(node["typeLabel"]).strip().lower() == t_local:
                return True
            return any(_local_name_ci(nt) == t_local for nt in node_types)

        if kind == "property_test":
            prop_path = str(cond.get("propertyPath") or cond.get("property") or "").strip()
            if not prop_path:
                return False
            op = str(cond.get("op") or "eq")
            vals = _collect_node_prop_values(node, prop_path)
            return _compare_property_values(vals, op, cond.get("value"))

        if kind == "degree":
            direction = str(cond.get("direction") or "any")
            deg = (
                deg_in.get(nid, 0)
                if direction == "in"
                else (deg_out.get(nid, 0) if direction == "out" else deg_in.get(nid, 0) + deg_out.get(nid, 0))
            )
            threshold = int(cond.get("threshold") if cond.get("threshold") is not None else 1)
            op = str(cond.get("op") or "gte").lower()
            if op == "gt":
                return deg > threshold
            if op == "lt":
                return deg < threshold
            if op == "eq":
                return deg == threshold
            if op == "lte":
                return deg <= threshold
            return deg >= threshold

        if kind == "frame_membership":
            target_fid = str(cond.get("frameId") or "").strip()
            target_ftitle = str(cond.get("frameTitle") or "").strip().lower()
            for frame in frames:
                if target_fid and str(frame.get("id") or "") != target_fid:
                    continue
                if target_ftitle and str(frame.get("title") or "").strip().lower() != target_ftitle:
                    continue
                if _node_in_frame(node, frame):
                    return True
            return False

        if kind == "shacl_violation":
            wanted_sev = str(cond.get("severity") or "any").strip()
            sevs: set[str] = set()
            if iri and iri in shacl_viol_by_iri:
                sevs.update(shacl_viol_by_iri[iri])
            if isinstance(node.get("shaclViolations"), list):
                for v in node["shaclViolations"]:
                    if isinstance(v, dict) and v.get("severity"):
                        sevs.add(str(v["severity"]))
                    elif isinstance(v, str):
                        sevs.add(v)
            if not sevs:
                return False
            if wanted_sev == "any":
                return True
            return any(wanted_sev.lower() in s.lower() for s in sevs)

        if kind == "sparql_ask":
            if not iri:
                return False
            return iri in sparql_ask_matches.get(rule["id"], set())

        return False

    def _edge_matches(edge: dict[str, Any], rule: dict[str, Any]) -> bool:
        cond = rule["condition"]
        kind = str(cond.get("kind") or "")
        if kind == "property_test":
            prop_path = str(cond.get("propertyPath") or "").strip().lower()
            vals: list[str] = []
            if prop_path in ("predicate", "rdf:predicate", "") and edge.get("predicate"):
                vals.append(str(edge["predicate"]))
            if prop_path in ("label", "rdfs:label", "") and edge.get("label"):
                vals.append(str(edge["label"]))
            if prop_path in ("edgekind", "kind") and edge.get("edgeKind"):
                vals.append(str(edge["edgeKind"]))
            if prop_path == "inferred":
                vals.append("true" if edge.get("inferred") else "false")
            return _compare_property_values(vals, str(cond.get("op") or "eq"), cond.get("value"))
        if kind == "type":
            raw_t = str(cond.get("typeIri") or "").strip().lower()
            return raw_t in (
                str(edge.get("edgeKind") or "").lower(),
                str(edge.get("predicate") or "").lower(),
            )
        return False

    node_styles: dict[str, dict[str, Any]] = {}
    edge_styles: dict[str, dict[str, Any]] = {}
    rule_results: list[dict[str, Any]] = []
    legend: list[dict[str, Any]] = []

    for rule in parsed_rules:
        if not rule["enabled"]:
            rule_results.append({
                "ruleId": rule["id"],
                "name": rule["name"],
                "lensName": rule["lensName"],
                "enabled": False,
                "matchCount": 0,
                "matchedNodeIds": [],
                "matchedEdgeIds": [],
                "error": None,
            })
            continue

        matched_nodes: list[str] = []
        matched_edges: list[str] = []
        channels = rule["channels"]

        if rule["target"] in ("node", "both"):
            for node in nodes:
                if _node_matches(node, rule):
                    nid = node["id"]
                    matched_nodes.append(nid)
                    entry = node_styles.setdefault(nid, {"badges": [], "matchedRuleIds": []})
                    entry["matchedRuleIds"].append(rule["id"])
                    for ch in ("fill", "border", "icon", "shape"):
                        if channels.get(ch):
                            entry[ch] = channels[ch]
                    if channels.get("opacity") is not None:
                        entry["opacity"] = channels["opacity"]
                    if channels.get("badge"):
                        entry["badge"] = channels["badge"]
                        if channels["badge"] not in entry["badges"]:
                            entry["badges"].append(channels["badge"])

        if rule["target"] in ("edge", "both"):
            for idx_e, edge in enumerate(edges):
                eid = str(edge.get("id") or f"edge_{idx_e}")
                if _edge_matches(edge, rule):
                    matched_edges.append(eid)
                    e_entry = edge_styles.setdefault(eid, {"matchedRuleIds": []})
                    e_entry["matchedRuleIds"].append(rule["id"])
                    if channels.get("edgeStyle"):
                        e_entry["edgeStyle"] = channels["edgeStyle"]
                    if channels.get("border") or channels.get("fill"):
                        e_entry["color"] = channels.get("border") or channels.get("fill")
                    if channels.get("opacity") is not None:
                        e_entry["opacity"] = channels["opacity"]

        match_count = len(matched_nodes) + len(matched_edges)
        rule_results.append({
            "ruleId": rule["id"],
            "name": rule["name"],
            "lensName": rule["lensName"],
            "enabled": True,
            "matchCount": match_count,
            "matchedNodeIds": matched_nodes,
            "matchedEdgeIds": matched_edges,
            "error": sparql_ask_errors.get(rule["id"]),
        })
        legend.append({
            "ruleId": rule["id"],
            "name": rule["name"],
            "lensName": rule["lensName"],
            "channels": channels,
            "matchCount": match_count,
        })

    return {
        "nodeStyles": node_styles,
        "edgeStyles": edge_styles,
        "ruleResults": rule_results,
        "legend": legend,
    }


# ----------------------------------------------------------------------
# Spatial Canvas v3.0-4 Formalize & Narrate Helpers (Pillars D & E)
# ----------------------------------------------------------------------

_DEFAULT_CARD_W = 260.0
_DEFAULT_CARD_H = 140.0


def _snap24(val: float) -> float:
    return float(round(val / 24.0) * 24)


def _node_bbox(node: dict[str, Any]) -> tuple[float, float, float, float]:
    x = float(node.get("x") or 0.0)
    y = float(node.get("y") or 0.0)
    w = float(node.get("width") or _DEFAULT_CARD_W)
    h = float(node.get("height") or _DEFAULT_CARD_H)
    return x, y, w, h


def _is_ephemeral_node(node: dict[str, Any]) -> bool:
    storage = str(node.get("storage") or "").strip().lower()
    node_type = str(node.get("nodeType") or "").strip().lower()
    if storage == "ephemeral":
        return True
    if node_type in ("shape", "text", "sticky", "mindmap", "file", "link", "image"):
        return not bool(str(node.get("uri") or "").strip())
    return not bool(str(node.get("uri") or "").strip()) and not (
        str(node.get("id") or "").startswith(("http://", "https://", "urn:"))
    )


def classify_frame_overlap(node: dict[str, Any], frame: dict[str, Any]) -> str:
    """Return ``'inside'``, ``'tentative'`` (partially overlapping border), or ``'outside'``."""
    nx, ny, nw, nh = _node_bbox(node)
    fx = float(frame.get("x") or 0.0)
    fy = float(frame.get("y") or 0.0)
    fw = float(frame.get("width") or 420.0)
    fh = (
        float(frame["expandedHeight"])
        if frame.get("collapsed") and isinstance(frame.get("expandedHeight"), (int, float))
        else float(frame.get("height") or 300.0)
    )
    if frame.get("collapsed"):
        return "outside"

    intersects = not (nx + nw <= fx or nx >= fx + fw or ny + nh <= fy or ny >= fy + fh)
    if not intersects:
        return "outside"
    fully_inside = nx >= fx and (nx + nw) <= (fx + fw) and ny >= fy and (ny + nh) <= (fy + fh)
    return "inside" if fully_inside else "tentative"


def compute_document_visit_diff(
    baseline_doc: dict[str, Any],
    current_doc: dict[str, Any],
    *,
    visited_at: str | None = None,
) -> dict[str, Any]:
    """Compute added, removed, moved, and promoted cards between *baseline_doc* and *current_doc*."""
    base_nodes = {
        str(n["id"]): n
        for n in (baseline_doc.get("nodes") or [])
        if isinstance(n, dict) and n.get("id")
    }
    curr_nodes = {
        str(n["id"]): n
        for n in (current_doc.get("nodes") or [])
        if isinstance(n, dict) and n.get("id")
    }

    added: list[str] = []
    removed: list[str] = []
    moved: list[dict[str, Any]] = []
    promoted: list[str] = []

    # Track detachedFromUri / promotedFromId to recognize in-place draft->RDF promotion
    promoted_source_ids: set[str] = set()
    for cid, cnode in curr_nodes.items():
        orig_draft_id = str(cnode.get("promotedFromId") or "").strip()
        if orig_draft_id and orig_draft_id in base_nodes:
            promoted_source_ids.add(orig_draft_id)
            promoted.append(cid)
            continue
        if cid in base_nodes:
            bnode = base_nodes[cid]
            if _is_ephemeral_node(bnode) and not _is_ephemeral_node(cnode):
                promoted.append(cid)
            bx, by = float(bnode.get("x") or 0), float(bnode.get("y") or 0)
            cx, cy = float(cnode.get("x") or 0), float(cnode.get("y") or 0)
            if abs(cx - bx) > 4.0 or abs(cy - by) > 4.0:
                moved.append({"id": cid, "from": {"x": bx, "y": by}, "to": {"x": cx, "y": cy}})
        else:
            # Check if same coordinates/title as an ephemeral node that disappeared when promoted
            cx, cy = float(cnode.get("x") or 0), float(cnode.get("y") or 0)
            matched_promo = False
            if not _is_ephemeral_node(cnode):
                for bid, bnode in base_nodes.items():
                    if bid in curr_nodes or bid in promoted_source_ids:
                        continue
                    if _is_ephemeral_node(bnode):
                        bx, by = float(bnode.get("x") or 0), float(bnode.get("y") or 0)
                        if abs(cx - bx) <= 24.0 and abs(cy - by) <= 24.0:
                            promoted_source_ids.add(bid)
                            promoted.append(cid)
                            matched_promo = True
                            break
            if not matched_promo:
                added.append(cid)

    for bid in base_nodes:
        if bid not in curr_nodes and bid not in promoted_source_ids:
            removed.append(bid)

    return {
        "hasBaseline": True,
        "visitedAt": visited_at,
        "addedNodeIds": added,
        "removedNodeIds": removed,
        "movedNodes": moved,
        "promotedNodeIds": promoted,
        "summary": {
            "added": len(added),
            "removed": len(removed),
            "moved": len(moved),
            "promoted": len(promoted),
        },
    }


def detect_canvas_structures(document: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Detect spatial lists, vertical/horizontal stacks, and proximity clusters from coordinates.

    Pure read-only analysis: never mutates *document* and writes zero RDF.
    """
    doc = document if isinstance(document, dict) else {}
    nodes = [
        n for n in (doc.get("nodes") or [])
        if isinstance(n, dict) and n.get("id") and not n.get("pinned")
    ]
    edges = [e for e in (doc.get("edges") or []) if isinstance(e, dict)]
    if len(nodes) < 2:
        return []

    existing_edge_pairs = {
        (str(e.get("source") or ""), str(e.get("target") or ""))
        for e in edges
    }
    node_by_id = {str(n["id"]): n for n in nodes}

    def _compute_bounds(member_nodes: list[dict[str, Any]]) -> dict[str, float]:
        min_x = min(_node_bbox(n)[0] for n in member_nodes)
        min_y = min(_node_bbox(n)[1] for n in member_nodes)
        max_x = max(_node_bbox(n)[0] + _node_bbox(n)[2] for n in member_nodes)
        max_y = max(_node_bbox(n)[1] + _node_bbox(n)[3] for n in member_nodes)
        return {
            "x": _snap24(min_x - 24.0),
            "y": _snap24(min_y - 48.0),
            "width": _snap24((max_x - min_x) + 48.0),
            "height": _snap24((max_y - min_y) + 72.0),
        }

    def _proposed_edges_for_sequence(ordered_ids: list[str]) -> list[dict[str, Any]]:
        proposed: list[dict[str, Any]] = []
        for idx in range(len(ordered_ids) - 1):
            src = ordered_ids[idx]
            tgt = ordered_ids[idx + 1]
            if (src, tgt) in existing_edge_pairs or (tgt, src) in existing_edge_pairs:
                continue
            src_node = node_by_id[src]
            tgt_node = node_by_id[tgt]
            both_rdf = not _is_ephemeral_node(src_node) and not _is_ephemeral_node(tgt_node)
            proposed.append({
                "source": src,
                "target": tgt,
                "predicate": "http://purl.org/dc/terms/references" if both_rdf else None,
                "label": "next" if not both_rdf else "references",
                "edgeKind": "rdf-asserted" if both_rdf else "annotation",
            })
        return proposed

    candidates: list[dict[str, Any]] = []
    consumed_for_clusters: set[str] = set()

    # 1. Vertical stacks / spatial lists (x-aligned >= 2 nodes with bounded y-gap)
    sorted_by_x = sorted(nodes, key=lambda n: (_node_bbox(n)[0], _node_bbox(n)[1]))
    used_v: set[str] = set()
    v_idx = 0
    for anchor in sorted_by_x:
        aid = str(anchor["id"])
        if aid in used_v:
            continue
        ax, ay, aw, _ = _node_bbox(anchor)
        acx = ax + aw / 2.0
        col_members = [anchor]
        for other in sorted_by_x:
            oid = str(other["id"])
            if oid == aid or oid in used_v:
                continue
            ox, _, ow, _ = _node_bbox(other)
            ocx = ox + ow / 2.0
            if abs(ox - ax) <= 48.0 or abs(ocx - acx) <= 48.0:
                col_members.append(other)
        col_members.sort(key=lambda n: _node_bbox(n)[1])

        # Split into contiguous vertical runs where gap_y <= 120px
        run: list[dict[str, Any]] = [col_members[0]]
        for nxt in col_members[1:]:
            _, py, _, ph = _node_bbox(run[-1])
            _, ny, _, _ = _node_bbox(nxt)
            gap = ny - (py + ph)
            if -24.0 <= gap <= 120.0:
                run.append(nxt)
            else:
                if len(run) >= 3 or (len(run) == 2 and (ny - (py + ph)) <= 72.0):
                    pass
                if len(run) >= 3:
                    v_idx += 1
                    ids = [str(n["id"]) for n in run]
                    used_v.update(ids)
                    consumed_for_clusters.update(ids)
                    kind = "spatial_list" if len(run) >= 4 else "vertical_stack"
                    proposed = _proposed_edges_for_sequence(ids)
                    candidates.append({
                        "id": f"struct_v_{v_idx}",
                        "kind": kind,
                        "label": f"{'Spatial List' if kind == 'spatial_list' else 'Vertical Stack'} ({len(run)} cards)",
                        "nodeIds": ids,
                        "bounds": _compute_bounds(run),
                        "suggestedFrameTitle": f"List Group {v_idx}",
                        "suggestedPredicate": "http://purl.org/dc/terms/references",
                        "suggestedPredicateLabel": "references",
                        "proposedEdges": proposed,
                        "suggestedActions": ["frame", "ordering"] + (["edge.create"] if proposed else []),
                    })
                run = [nxt]
        if len(run) >= 3:
            v_idx += 1
            ids = [str(n["id"]) for n in run]
            used_v.update(ids)
            consumed_for_clusters.update(ids)
            kind = "spatial_list" if len(run) >= 4 else "vertical_stack"
            proposed = _proposed_edges_for_sequence(ids)
            candidates.append({
                "id": f"struct_v_{v_idx}",
                "kind": kind,
                "label": f"{'Spatial List' if kind == 'spatial_list' else 'Vertical Stack'} ({len(run)} cards)",
                "nodeIds": ids,
                "bounds": _compute_bounds(run),
                "suggestedFrameTitle": f"List Group {v_idx}",
                "suggestedPredicate": "http://purl.org/dc/terms/references",
                "suggestedPredicateLabel": "references",
                "proposedEdges": proposed,
                "suggestedActions": ["frame", "ordering"] + (["edge.create"] if proposed else []),
            })

    # 2. Horizontal stacks (y-aligned >= 3 nodes with bounded x-gap)
    sorted_by_y = sorted(nodes, key=lambda n: (_node_bbox(n)[1], _node_bbox(n)[0]))
    used_h: set[str] = set()
    h_idx = 0
    for anchor in sorted_by_y:
        aid = str(anchor["id"])
        if aid in used_h or aid in used_v:
            continue
        _, ay, _, ah = _node_bbox(anchor)
        acy = ay + ah / 2.0
        row_members = [anchor]
        for other in sorted_by_y:
            oid = str(other["id"])
            if oid == aid or oid in used_h or oid in used_v:
                continue
            _, oy, _, oh = _node_bbox(other)
            ocy = oy + oh / 2.0
            if abs(oy - ay) <= 48.0 or abs(ocy - acy) <= 48.0:
                row_members.append(other)
        row_members.sort(key=lambda n: _node_bbox(n)[0])

        run = [row_members[0]]
        for nxt in row_members[1:]:
            px, _, pw, _ = _node_bbox(run[-1])
            nx, _, _, _ = _node_bbox(nxt)
            gap = nx - (px + pw)
            if -24.0 <= gap <= 144.0:
                run.append(nxt)
            else:
                if len(run) >= 3:
                    h_idx += 1
                    ids = [str(n["id"]) for n in run]
                    used_h.update(ids)
                    consumed_for_clusters.update(ids)
                    proposed = _proposed_edges_for_sequence(ids)
                    candidates.append({
                        "id": f"struct_h_{h_idx}",
                        "kind": "horizontal_stack",
                        "label": f"Horizontal Stack ({len(run)} cards)",
                        "nodeIds": ids,
                        "bounds": _compute_bounds(run),
                        "suggestedFrameTitle": f"Row Stack {h_idx}",
                        "suggestedPredicate": "http://purl.org/dc/terms/references",
                        "suggestedPredicateLabel": "references",
                        "proposedEdges": proposed,
                        "suggestedActions": ["frame", "ordering"] + (["edge.create"] if proposed else []),
                    })
                run = [nxt]
        if len(run) >= 3:
            h_idx += 1
            ids = [str(n["id"]) for n in run]
            used_h.update(ids)
            consumed_for_clusters.update(ids)
            proposed = _proposed_edges_for_sequence(ids)
            candidates.append({
                "id": f"struct_h_{h_idx}",
                "kind": "horizontal_stack",
                "label": f"Horizontal Stack ({len(run)} cards)",
                "nodeIds": ids,
                "bounds": _compute_bounds(run),
                "suggestedFrameTitle": f"Row Stack {h_idx}",
                "suggestedPredicate": "http://purl.org/dc/terms/references",
                "suggestedPredicateLabel": "references",
                "proposedEdges": proposed,
                "suggestedActions": ["frame", "ordering"] + (["edge.create"] if proposed else []),
            })

    # 3. Proximity clusters (connected components with bbox gap <= 144px)
    remaining = [n for n in nodes if str(n["id"]) not in consumed_for_clusters]
    visited_c: set[str] = set()
    c_idx = 0

    def _bbox_gap(a: dict[str, Any], b: dict[str, Any]) -> float:
        ax, ay, aw, ah = _node_bbox(a)
        bx, by, bw, bh = _node_bbox(b)
        dx = max(0.0, max(ax - (bx + bw), bx - (ax + aw)))
        dy = max(0.0, max(ay - (by + bh), by - (ay + ah)))
        return (dx * dx + dy * dy) ** 0.5

    for seed in remaining:
        sid = str(seed["id"])
        if sid in visited_c:
            continue
        comp: list[dict[str, Any]] = []
        queue = [seed]
        visited_c.add(sid)
        while queue:
            cur = queue.pop(0)
            comp.append(cur)
            for cand in remaining:
                cid = str(cand["id"])
                if cid in visited_c:
                    continue
                if _bbox_gap(cur, cand) <= 144.0:
                    visited_c.add(cid)
                    queue.append(cand)
        if len(comp) >= 2:
            c_idx += 1
            comp.sort(key=lambda n: (_node_bbox(n)[1], _node_bbox(n)[0]))
            ids = [str(n["id"]) for n in comp]
            proposed = _proposed_edges_for_sequence(ids)
            candidates.append({
                "id": f"struct_cluster_{c_idx}",
                "kind": "proximity_cluster",
                "label": f"Proximity Cluster ({len(comp)} cards)",
                "nodeIds": ids,
                "bounds": _compute_bounds(comp),
                "suggestedFrameTitle": f"Cluster {c_idx}",
                "suggestedPredicate": "http://www.w3.org/2004/02/skos/core#related",
                "suggestedPredicateLabel": "related",
                "proposedEdges": proposed,
                "suggestedActions": ["frame"] + (["edge.create"] if proposed else []),
            })

    return candidates


async def compute_canvas_graph_diff(
    document: dict[str, Any] | None,
    *,
    client: Any = None,
) -> dict[str, Any]:
    """Compute Assert-vs-Graph diff: everything the canvas implies not yet in ``urn:sempkm:current``."""
    doc = document if isinstance(document, dict) else {}
    nodes = [n for n in (doc.get("nodes") or []) if isinstance(n, dict) and n.get("id")]
    edges = [e for e in (doc.get("edges") or []) if isinstance(e, dict)]
    frames = [f for f in (doc.get("frames") or []) if isinstance(f, dict)]

    node_by_id = {str(n["id"]): n for n in nodes}
    items: list[dict[str, Any]] = []

    # 1. Unpromoted shapes/drafts/stickies
    for n in nodes:
        nid = str(n["id"])
        nt = str(n.get("nodeType") or "").strip().lower()
        if nt in ("ai-convo", "portal", "embed", "htmx-embed"):
            continue
        if _is_ephemeral_node(n):
            shape_name = str(n.get("shape") or "").strip().lower()
            suggested_type = "urn:sempkm:model:basic-pkm:Note"
            for s_name, _, fallback_lbl, _, _ in PROTO_SHAPE_HEURISTICS:
                if s_name == shape_name:
                    suggested_type = f"urn:sempkm:model:basic-pkm:{fallback_lbl}"
                    break
            d_role = str(n.get("discourseRole") or "").strip().lower()
            if d_role in ("question", "claim", "evidence", "source"):
                suggested_type = f"urn:sempkm:vocab:{d_role.capitalize()}"
            items.append({
                "id": f"diff_node:{nid}",
                "diffKind": "unpromoted_node",
                "title": str(n.get("title") or "Untitled Draft"),
                "detail": f"Unpromoted {nt or 'draft'}" + (f" ({shape_name})" if shape_name else ""),
                "nodeId": nid,
                "suggestedTypeIri": suggested_type,
                "status": "unpromoted",
            })

    # 2. Untyped annotation arrows between two RDF objects
    for idx, e in enumerate(edges):
        eid = str(e.get("id") or f"edge_{idx}")
        src = str(e.get("source") or "")
        tgt = str(e.get("target") or "")
        ek = str(e.get("edgeKind") or "").strip().lower()
        pred = str(e.get("predicate") or "").strip()
        if (ek == "annotation" or not pred) and src in node_by_id and tgt in node_by_id:
            src_node = node_by_id[src]
            tgt_node = node_by_id[tgt]
            if not _is_ephemeral_node(src_node) and not _is_ephemeral_node(tgt_node):
                lbl = str(e.get("label") or "").strip()
                lbl_lower = lbl.lower()
                sugg_pred = "http://purl.org/dc/terms/references"
                if "support" in lbl_lower:
                    sugg_pred = "urn:sempkm:vocab:supports"
                elif "oppose" in lbl_lower or "contradict" in lbl_lower or "refute" in lbl_lower:
                    sugg_pred = "urn:sempkm:vocab:opposes"
                elif "inform" in lbl_lower:
                    sugg_pred = "urn:sempkm:vocab:informs"
                elif "relat" in lbl_lower:
                    sugg_pred = "http://www.w3.org/2004/02/skos/core#related"
                items.append({
                    "id": f"diff_edge:{eid}",
                    "diffKind": "untyped_edge",
                    "title": f"{src_node.get('title') or src} -> {tgt_node.get('title') or tgt}",
                    "detail": f"Untyped annotation arrow" + (f' ("{lbl}")' if lbl else ""),
                    "edgeId": eid,
                    "source": str(src_node.get("uri") or src),
                    "target": str(tgt_node.get("uri") or tgt),
                    "suggestedPredicate": sugg_pred,
                    "status": "untyped",
                })

    # 3. Tentative or unasserted Drop-to-Assert frame assertions
    push_frames = [f for f in frames if str(f.get("mode") or "") == "push"]
    rdf_check_pairs: list[tuple[dict[str, Any], dict[str, Any], str, str, str]] = []
    for frame in push_frames:
        fid = str(frame.get("id") or "")
        ac = frame.get("assertConfig") if isinstance(frame.get("assertConfig"), dict) else {}
        prop_path = str(ac.get("property") or "").strip()
        prop_val = str(ac.get("value") if ac.get("value") is not None else "").strip()
        prop_label = str(ac.get("propertyLabel") or humanize_path(prop_path)) if prop_path else ""
        if not prop_path:
            continue
        for node in nodes:
            overlap = classify_frame_overlap(node, frame)
            if overlap == "outside":
                continue
            nid = str(node["id"])
            if _is_ephemeral_node(node):
                if overlap == "tentative":
                    items.append({
                        "id": f"diff_frame:{fid}:{nid}",
                        "diffKind": "tentative_frame_assertion",
                        "title": f"{node.get('title') or nid} in {frame.get('title') or fid}",
                        "detail": f"Border candidate for {prop_label} = \"{prop_val}\" (promote + assert)",
                        "nodeId": nid,
                        "frameId": fid,
                        "propertyPath": prop_path,
                        "propertyLabel": prop_label,
                        "propertyValue": prop_val,
                        "status": "tentative",
                    })
                continue
            iri = str(node.get("uri") or nid)
            rdf_check_pairs.append((node, frame, iri, prop_path, prop_val))

    existing_triples: set[tuple[str, str, str]] = set()
    if client is not None and rdf_check_pairs:
        check_iris = list(dict.fromkeys(iri for _, _, iri, _, _ in rdf_check_pairs))
        valid_iris = []
        for iri in check_iris:
            try:
                safe_iri(iri)
                valid_iris.append(iri)
            except ValueError:
                pass
        if valid_iris:
            values_clause = " ".join(safe_iri(i) for i in valid_iris)
            q = f"""
            SELECT ?s ?p ?o WHERE {{
              VALUES ?s {{ {values_clause} }}
              GRAPH <{CURRENT_GRAPH}> {{ ?s ?p ?o . }}
            }}
            """
            try:
                res = await client.query(q)
                for row in res.get("results", {}).get("bindings", []):
                    s_v = row.get("s", {}).get("value", "")
                    p_v = row.get("p", {}).get("value", "")
                    o_v = row.get("o", {}).get("value", "")
                    if s_v and p_v:
                        existing_triples.add((s_v, p_v, o_v))
            except Exception:
                pass

    for node, frame, iri, prop_path, prop_val in rdf_check_pairs:
        fid = str(frame.get("id") or "")
        nid = str(node["id"])
        ac = frame.get("assertConfig") if isinstance(frame.get("assertConfig"), dict) else {}
        prop_label = str(ac.get("propertyLabel") or humanize_path(prop_path))
        overlap = classify_frame_overlap(node, frame)
        has_in_graph = (iri, prop_path, prop_val) in existing_triples
        if not has_in_graph:
            items.append({
                "id": f"diff_frame:{fid}:{nid}",
                "diffKind": "tentative_frame_assertion",
                "title": f"{node.get('title') or nid} -> {prop_label} = \"{prop_val}\"",
                "detail": (
                    f"Tentative border overlap in {frame.get('title') or fid}"
                    if overlap == "tentative"
                    else f"Inside {frame.get('title') or fid} (not yet in graph)"
                ),
                "nodeId": nid,
                "frameId": fid,
                "propertyPath": prop_path,
                "propertyLabel": prop_label,
                "propertyValue": prop_val,
                "status": "tentative" if overlap == "tentative" else "unasserted",
            })

    counts = {
        "unpromotedNodes": sum(1 for i in items if i["diffKind"] == "unpromoted_node"),
        "untypedEdges": sum(1 for i in items if i["diffKind"] == "untyped_edge"),
        "tentativeAssertions": sum(1 for i in items if i["diffKind"] == "tentative_frame_assertion"),
    }
    return {
        "totalCount": len(items),
        "counts": counts,
        "items": items,
    }


def humanize_path(path: str) -> str:
    if not path:
        return "Property"
    return _local_name_ci(path).replace("_", " ").replace("-", " ").title()


def build_discourse_synthesis_document(
    focus_question: str = "What is the core question this synthesis addresses?",
) -> dict[str, Any]:
    """Create a Discourse Synthesis Canvas starter document with Focus Question, Parking Lot, and Discourse Pack."""
    fq = (focus_question or "").strip() or "What is the core question this synthesis addresses?"
    discourse_pack = {
        "protoShapes": [
            {"role": "question", "label": "Question", "shape": "ellipse", "color": "6", "typeIri": "urn:sempkm:vocab:Question"},
            {"role": "claim", "label": "Claim", "shape": "rounded", "color": "5", "typeIri": "urn:sempkm:vocab:Claim"},
            {"role": "evidence", "label": "Evidence", "shape": "rectangle", "color": "4", "typeIri": "urn:sempkm:vocab:Evidence"},
            {"role": "source", "label": "Source", "shape": "document", "color": "2", "typeIri": "urn:sempkm:vocab:Source"},
        ],
        "arrowPresets": [
            {"id": "supports", "label": "supports", "color": "#10b981", "predicate": "urn:sempkm:vocab:supports"},
            {"id": "opposes", "label": "opposes", "color": "#ef4444", "predicate": "urn:sempkm:vocab:opposes"},
            {"id": "informs", "label": "informs", "color": "#3b82f6", "predicate": "urn:sempkm:vocab:informs"},
        ],
    }
    nodes = [
        {
            "id": "discourse_focus_question",
            "title": "Focus Question",
            "uri": "",
            "x": 48,
            "y": 24,
            "width": 720,
            "height": 96,
            "markdown": f"**Focus Question:** {fq}",
            "collapsed": False,
            "storage": "ephemeral",
            "nodeType": "shape",
            "shape": "rounded",
            "color": "blue",
            "locked": True,
            "pinned": True,
            "discourseRole": "focus-question",
        },
        {
            "id": "discourse_q_1",
            "title": "Key Sub-Question",
            "uri": "",
            "x": 48,
            "y": 168,
            "width": 240,
            "height": 120,
            "markdown": fq,
            "collapsed": False,
            "storage": "ephemeral",
            "nodeType": "shape",
            "shape": "ellipse",
            "color": "6",
            "discourseRole": "question",
        },
        {
            "id": "discourse_claim_1",
            "title": "Working Claim",
            "uri": "",
            "x": 384,
            "y": 168,
            "width": 240,
            "height": 120,
            "markdown": "Synthesized claim answering the question",
            "collapsed": False,
            "storage": "ephemeral",
            "nodeType": "shape",
            "shape": "rounded",
            "color": "5",
            "discourseRole": "claim",
        },
        {
            "id": "discourse_evidence_1",
            "title": "Supporting Evidence",
            "uri": "",
            "x": 384,
            "y": 336,
            "width": 240,
            "height": 120,
            "markdown": "Empirical observation or quote",
            "collapsed": False,
            "storage": "ephemeral",
            "nodeType": "shape",
            "shape": "rectangle",
            "color": "4",
            "discourseRole": "evidence",
        },
        {
            "id": "discourse_source_1",
            "title": "Primary Source",
            "uri": "",
            "x": 48,
            "y": 336,
            "width": 240,
            "height": 120,
            "markdown": "Paper, note, or interview reference",
            "collapsed": False,
            "storage": "ephemeral",
            "nodeType": "shape",
            "shape": "document",
            "color": "2",
            "discourseRole": "source",
        },
    ]
    edges = [
        {
            "id": "discourse_e_1",
            "source": "discourse_claim_1",
            "target": "discourse_q_1",
            "label": "informs",
            "predicate": None,
            "edgeKind": "annotation",
            "color": "#3b82f6",
        },
        {
            "id": "discourse_e_2",
            "source": "discourse_evidence_1",
            "target": "discourse_claim_1",
            "label": "supports",
            "predicate": None,
            "edgeKind": "annotation",
            "color": "#10b981",
        },
        {
            "id": "discourse_e_3",
            "source": "discourse_source_1",
            "target": "discourse_evidence_1",
            "label": "informs",
            "predicate": None,
            "edgeKind": "annotation",
            "color": "#3b82f6",
        },
    ]
    frames = [
        {
            "id": "frame_parking_lot",
            "title": "Parking Lot",
            "mode": "group",
            "x": 48,
            "y": 504,
            "width": 720,
            "height": 216,
            "color": "3",
        }
    ]
    return {
        "schemaVersion": "2.0",
        "nodes": nodes,
        "edges": edges,
        "frames": frames,
        "viewport": {"x": 0, "y": 0, "zoom": 1},
        "focusQuestion": fq,
        "metadata": {"discoursePack": discourse_pack},
    }


def detect_recurring_patterns(document: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Detect recurring local subgraph motifs (e.g., Claim + 2 Evidence cards) for Stamp Recurring Pattern."""
    doc = document if isinstance(document, dict) else {}
    nodes = [n for n in (doc.get("nodes") or []) if isinstance(n, dict) and n.get("id")]
    edges = [e for e in (doc.get("edges") or []) if isinstance(e, dict)]
    node_by_id = {str(n["id"]): n for n in nodes}

    def _node_sig(n: dict[str, Any]) -> str:
        role = str(n.get("discourseRole") or "").strip().lower()
        if role:
            return role
        t = str(n.get("typeLabel") or n.get("shape") or n.get("nodeType") or "card").strip().lower()
        return t

    # Group incoming/outgoing star motifs around each hub node
    incident: dict[str, list[tuple[str, str, str]]] = {nid: [] for nid in node_by_id}
    for e in edges:
        src = str(e.get("source") or "")
        tgt = str(e.get("target") or "")
        if src not in node_by_id or tgt not in node_by_id:
            continue
        lbl = str(e.get("label") or _local_name_ci(str(e.get("predicate") or "")) or "link").strip().lower()
        incident[tgt].append(("in", lbl, src))
        incident[src].append(("out", lbl, tgt))

    motif_groups: dict[tuple, list[dict[str, Any]]] = {}
    for hub_id, rels in incident.items():
        if len(rels) < 2:
            continue
        hub = node_by_id[hub_id]
        hub_sig = _node_sig(hub)
        sat_sigs = tuple(
            sorted((direction, lbl, _node_sig(node_by_id[other_id])) for direction, lbl, other_id in rels)
        )
        key = (hub_sig, sat_sigs)
        motif_groups.setdefault(key, []).append({
            "hub": hub,
            "rels": rels,
        })

    patterns: list[dict[str, Any]] = []
    p_idx = 0
    for (hub_sig, sat_sigs), occurrences in motif_groups.items():
        if len(occurrences) < 2:
            continue
        p_idx += 1
        sample = occurrences[0]
        hub = sample["hub"]
        hx = float(hub.get("x") or 0)
        hy = float(hub.get("y") or 0)
        tmpl_nodes = [
            {
                "ref": "hub",
                "title": f"New {hub_sig.capitalize()}",
                "dx": 0,
                "dy": 0,
                "shape": hub.get("shape"),
                "color": hub.get("color"),
                "nodeType": hub.get("nodeType") or "draft",
                "discourseRole": hub.get("discourseRole"),
            }
        ]
        tmpl_edges = []
        for s_idx, (direction, lbl, other_id) in enumerate(sample["rels"], start=1):
            other = node_by_id[other_id]
            ox = float(other.get("x") or 0)
            oy = float(other.get("y") or 0)
            o_sig = _node_sig(other)
            ref = f"sat_{s_idx}"
            tmpl_nodes.append({
                "ref": ref,
                "title": f"{o_sig.capitalize()} {s_idx}",
                "dx": _snap24(ox - hx),
                "dy": _snap24(oy - hy),
                "shape": other.get("shape"),
                "color": other.get("color"),
                "nodeType": other.get("nodeType") or "draft",
                "discourseRole": other.get("discourseRole"),
            })
            tmpl_edges.append({
                "sourceRef": ref if direction == "in" else "hub",
                "targetRef": "hub" if direction == "in" else ref,
                "label": lbl,
            })

        sat_desc = ", ".join(f"{cnt}x {sig}" for sig, cnt in _count_satellites(sat_sigs))
        patterns.append({
            "id": f"pattern_{p_idx}",
            "name": f"{hub_sig.capitalize()} + {sat_desc}",
            "occurrences": len(occurrences),
            "nodes": tmpl_nodes,
            "edges": tmpl_edges,
        })

    # Include any user-saved explicit patterns stored in document
    for saved in (doc.get("patterns") or []):
        if isinstance(saved, dict) and saved.get("id"):
            patterns.append(saved)

    return patterns


def _count_satellites(sat_sigs: tuple) -> list[tuple[str, int]]:
    counts: dict[str, int] = {}
    for _, _, o_sig in sat_sigs:
        counts[o_sig] = counts.get(o_sig, 0) + 1
    return list(counts.items())


def linearize_canvas_to_markdown(
    document: dict[str, Any] | None,
    *,
    source_type: str = "canvas",
    trail_id: str | None = None,
    frame_id: str | None = None,
    node_ids: list[str] | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """Linearize a Trail, Frame, selection, or canvas into structured Markdown with [[wikilink]] / IRI refs."""
    doc = document if isinstance(document, dict) else {}
    nodes = [n for n in (doc.get("nodes") or []) if isinstance(n, dict) and n.get("id")]
    edges = [e for e in (doc.get("edges") or []) if isinstance(e, dict)]
    frames = [f for f in (doc.get("frames") or []) if isinstance(f, dict)]
    trails = [t for t in (doc.get("trails") or []) if isinstance(t, dict)]

    node_by_id = {str(n["id"]): n for n in nodes}
    frame_by_id = {str(f["id"]): f for f in frames}
    back_refs: list[dict[str, str]] = []
    seen_refs: set[str] = set()

    def _humanize_label(raw: str) -> str:
        s = str(raw or "").strip()
        if not s:
            return "Untitled"
        if s.startswith(("urn:", "http://", "https://")):
            frag = s.rsplit("#", 1)[-1]
            frag = frag.rsplit("/", 1)[-1]
            frag = frag.rsplit(":", 1)[-1]
            frag = re.sub(r"[_-]+", " ", frag).strip()
            frag = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", frag).strip()
            return frag or "Untitled"
        return s

    def _record_ref(n: dict[str, Any]) -> str:
        n_title = _humanize_label(str(n.get("title") or n.get("id") or "Untitled"))
        n_iri = str(n.get("uri") or "").strip()
        ref_key = f"{n['id']}|{n_iri}"
        if ref_key not in seen_refs:
            seen_refs.add(ref_key)
            back_refs.append({"id": str(n["id"]), "title": n_title, "iri": n_iri})
        return f"[[{n_title}]]"

    lines: list[str] = []
    out_title = (title or "").strip()
    item_count = 0

    if source_type == "trail" and trail_id:
        trail = next((t for t in trails if t.get("id") == trail_id), None)
        out_title = out_title or (str(trail.get("title") or "Narrative Trail") if trail else "Narrative Trail")
        lines.append(f"# {out_title}")
        if trail and trail.get("description"):
            lines.append("")
            lines.append(str(trail["description"]).strip())
        stops = trail.get("stops") if (trail and isinstance(trail.get("stops"), list)) else []
        for idx, stop in enumerate(stops, start=1):
            if not isinstance(stop, dict):
                continue
            tid = str(stop.get("targetNodeOrFrameId") or "")
            narration = str(stop.get("narration") or "").strip()
            target_node = node_by_id.get(tid)
            target_frame = frame_by_id.get(tid)
            item_count += 1
            if target_node:
                ref_str = _record_ref(target_node)
                display_title = _humanize_label(str(target_node.get("title") or tid))
                lines.append("")
                lines.append(f"## {idx}. {display_title}")
                lines.append(f"Reference: {ref_str}")
                if narration:
                    lines.append("")
                    lines.append(f"> {narration}")
                body = str(target_node.get("markdown") or "").strip()
                if body:
                    lines.append("")
                    lines.append(body)
            elif target_frame:
                lines.append("")
                lines.append(f"## {idx}. Frame: {target_frame.get('title') or tid}")
                if narration:
                    lines.append("")
                    lines.append(f"> {narration}")
                enclosed = [n for n in nodes if classify_frame_overlap(n, target_frame) != "outside"]
                for en in sorted(enclosed, key=lambda x: (float(x.get("y") or 0), float(x.get("x") or 0))):
                    lines.append(f"- {_record_ref(en)}")
            else:
                lines.append("")
                lines.append(f"## {idx}. {tid}")
                if narration:
                    lines.append(f"> {narration}")
    else:
        selected_nodes: list[dict[str, Any]] = []
        if source_type == "frame" and frame_id and frame_id in frame_by_id:
            fr = frame_by_id[frame_id]
            out_title = out_title or str(fr.get("title") or "Frame Export")
            selected_nodes = [n for n in nodes if classify_frame_overlap(n, fr) != "outside"]
        elif source_type == "selection" and node_ids:
            wanted = set(node_ids)
            selected_nodes = [n for n in nodes if str(n["id"]) in wanted]
            out_title = out_title or "Canvas Selection"
        else:
            selected_nodes = list(nodes)
            out_title = out_title or "Canvas Outline"

        selected_ids = {str(n["id"]) for n in selected_nodes}
        # Build hierarchy using parentId or directed edges within selected_nodes
        children_map: dict[str, list[str]] = {nid: [] for nid in selected_ids}
        has_parent: set[str] = set()
        for n in selected_nodes:
            nid = str(n["id"])
            pid = str(n.get("parentId") or "").strip()
            if pid and pid in selected_ids and pid != nid:
                children_map[pid].append(nid)
                has_parent.add(nid)
        for e in edges:
            src = str(e.get("source") or "")
            tgt = str(e.get("target") or "")
            if src in selected_ids and tgt in selected_ids and src != tgt and tgt not in has_parent:
                if tgt not in children_map[src]:
                    children_map[src].append(tgt)
                    has_parent.add(tgt)

        roots = [
            n for n in selected_nodes
            if str(n["id"]) not in has_parent
        ]
        if not roots:
            roots = list(selected_nodes)
        roots.sort(key=lambda n: (float(n.get("y") or 0), float(n.get("x") or 0)))

        lines.append(f"# {out_title}")
        visited: set[str] = set()

        seen_emitted_keys: set[str] = set()

        def _emit_tree(nid: str, depth: int) -> None:
            nonlocal item_count
            if nid in visited or nid not in node_by_id:
                return
            visited.add(nid)
            n = node_by_id[nid]
            display_title = _humanize_label(str(n.get("title") or nid))
            dedup_key = f"{str(n.get('uri') or '').strip() or display_title.lower()}"
            if dedup_key in seen_emitted_keys:
                return
            seen_emitted_keys.add(dedup_key)
            item_count += 1
            ref_str = _record_ref(n)
            indent = "  " * depth
            if depth == 0:
                lines.append("")
                lines.append(f"## {display_title}")
                lines.append(f"Reference: {ref_str}")
                body = str(n.get("markdown") or "").strip()
                if body:
                    lines.append("")
                    lines.append(body)
            else:
                lines.append(f"{indent}- {ref_str}")
                body = str(n.get("markdown") or "").strip()
                if body:
                    first_line = body.splitlines()[0].strip()
                    if first_line and first_line != str(n.get("title") or "").strip():
                        lines.append(f"{indent}  {first_line}")
            child_ids = sorted(
                children_map.get(nid, []),
                key=lambda cid: (float(node_by_id[cid].get("y") or 0), float(node_by_id[cid].get("x") or 0)),
            )
            for cid in child_ids:
                _emit_tree(cid, depth + 1)

        for r in roots:
            _emit_tree(str(r["id"]), 0)
        for n in sorted(selected_nodes, key=lambda x: (float(x.get("y") or 0), float(x.get("x") or 0))):
            if str(n["id"]) not in visited:
                _emit_tree(str(n["id"]), 0)

    return {
        "title": out_title or "Canvas Export",
        "markdown": "\n".join(lines).strip() + "\n",
        "itemCount": item_count,
        "backReferences": back_refs,
    }


def parse_outline_to_tree(
    markdown: str,
    *,
    origin_x: float = 96.0,
    origin_y: float = 96.0,
    edge_kind: str = "annotation",
) -> dict[str, Any]:
    """Parse an indented Markdown outline or heading tree into draft cards + annotation arrows."""
    raw_lines = [ln.rstrip() for ln in (markdown or "").splitlines() if ln.strip()]
    parsed_items: list[dict[str, Any]] = []

    list_re = re.compile(r"^(\s*)(?:[-*+]|\d+[.)])\s+(.+)$")
    heading_re = re.compile(r"^(#{1,6})\s+(.+)$")

    for ln in raw_lines:
        hm = heading_re.match(ln)
        if hm:
            level = len(hm.group(1)) - 1
            parsed_items.append({"level": level, "title": hm.group(2).strip()})
            continue
        lm = list_re.match(ln)
        if lm:
            raw_indent = lm.group(1).replace("\t", "  ")
            level = len(raw_indent) // 2
            parsed_items.append({"level": level, "title": lm.group(2).strip()})
            continue
        parsed_items.append({"level": 0, "title": ln.strip()})

    if not parsed_items:
        return {"nodes": [], "edges": [], "rootIds": []}

    # Normalize indentation levels to contiguous depths via stack
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    root_ids: list[str] = []
    stack: list[tuple[int, dict[str, Any]]] = []
    children_by_id: dict[str, list[dict[str, Any]]] = {}

    batch_uid = uuid.uuid4().hex[:6]
    for idx, item in enumerate(parsed_items, start=1):
        nid = f"outline_{batch_uid}_{idx}"
        raw_lvl = item["level"]
        while stack and stack[-1][0] >= raw_lvl:
            stack.pop()
        parent_node = stack[-1][1] if stack else None
        depth = len(stack)
        node: dict[str, Any] = {
            "id": nid,
            "title": item["title"][:200],
            "uri": "",
            "x": _snap24(origin_x + depth * 312.0),
            "y": _snap24(origin_y),
            "markdown": "",
            "collapsed": False,
            "storage": "ephemeral",
            "nodeType": "draft",
        }
        if parent_node is not None:
            node["parentId"] = parent_node["id"]
            children_by_id.setdefault(parent_node["id"], []).append(node)
            edges.append({
                "id": f"outline_e_{batch_uid}_{idx}",
                "source": parent_node["id"],
                "target": nid,
                "label": "",
                "predicate": None,
                "edgeKind": edge_kind or "annotation",
            })
        else:
            root_ids.append(nid)
        children_by_id.setdefault(nid, [])
        nodes.append(node)
        stack.append((raw_lvl, node))

    # Compute tidy non-overlapping Y coordinates bottom-up
    row_cursor = float(origin_y)
    visited_pos: set[str] = set()

    def _place_y(n: dict[str, Any]) -> float:
        nonlocal row_cursor
        nid = n["id"]
        if nid in visited_pos:
            return float(n["y"])
        visited_pos.add(nid)
        ch = children_by_id.get(nid, [])
        if not ch:
            n["y"] = _snap24(row_cursor)
            row_cursor += 168.0
            return float(n["y"])
        child_ys = [_place_y(c) for c in ch]
        n["y"] = _snap24((child_ys[0] + child_ys[-1]) / 2.0)
        return float(n["y"])

    node_by_id = {n["id"]: n for n in nodes}
    for rid in root_ids:
        _place_y(node_by_id[rid])

    return {
        "nodes": nodes,
        "edges": edges,
        "rootIds": root_ids,
    }


# ----------------------------------------------------------------------
# Spatial Canvas v3.0-5 Pillar F & NG-5 Later helpers
# ----------------------------------------------------------------------

_MAX_OP_LOG_ENTRIES = 200
_HEADING_LINE_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_VALID_OP_LOG_KINDS = {
    "placed",
    "moved",
    "promoted",
    "styled",
    "edge_added",
    "removed",
    "ai_batch",
    "ink",
}


def _slugify_heading(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower()).strip("-")


def list_markdown_headings(markdown: str) -> list[dict[str, Any]]:
    """Return all ATX Markdown headings (with line index and level) outside code fences."""
    headings: list[dict[str, Any]] = []
    in_fence = False
    for idx, line in enumerate((markdown or "").splitlines()):
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        m = _HEADING_LINE_RE.match(line)
        if m:
            headings.append({
                "line": idx,
                "level": len(m.group(1)),
                "text": m.group(2).strip(),
                "slug": _slugify_heading(m.group(2)),
            })
    return headings


def extract_markdown_section(markdown: str, heading_query: str) -> dict[str, Any]:
    """Extract a single Markdown heading section (including its nested subheadings)."""
    lines = (markdown or "").splitlines()
    headings = list_markdown_headings(markdown)
    available = [h["text"] for h in headings]

    cleaned_query = (heading_query or "").strip().lstrip("#").strip()
    query_lower = cleaned_query.lower()
    query_slug = _slugify_heading(cleaned_query)

    chosen: dict[str, Any] | None = None
    for h in headings:
        if h["text"].lower() == query_lower:
            chosen = h
            break
    if chosen is None and query_slug:
        for h in headings:
            if h["slug"] == query_slug:
                chosen = h
                break
    if chosen is None and query_lower:
        for h in headings:
            if query_lower in h["text"].lower():
                chosen = h
                break

    if chosen is None:
        return {
            "found": False,
            "heading": cleaned_query or "Section",
            "level": 1,
            "body": "",
            "availableHeadings": available,
        }

    start_line = chosen["line"]
    target_level = chosen["level"]
    end_line = len(lines)
    for h in headings:
        if h["line"] > start_line and h["level"] <= target_level:
            end_line = h["line"]
            break

    section_lines = lines[start_line:end_line]
    body_text = "\n".join(section_lines).strip()
    return {
        "found": True,
        "heading": chosen["text"],
        "level": target_level,
        "body": body_text,
        "availableHeadings": available,
    }


def compute_canvas_op_log_entries(
    prev_doc: dict[str, Any] | None,
    new_doc: dict[str, Any] | None,
    *,
    actor: str = "user",
    timestamp: str | None = None,
) -> list[dict[str, Any]]:
    """Compute compact operation-log entries between two canvas document states."""
    ts = timestamp or datetime.now(tz=timezone.utc).isoformat()
    prev = prev_doc if isinstance(prev_doc, dict) else {}
    curr = new_doc if isinstance(new_doc, dict) else {}

    prev_nodes = {
        str(n["id"]): n
        for n in (prev.get("nodes") or [])
        if isinstance(n, dict) and n.get("id")
    }
    curr_nodes = {
        str(n["id"]): n
        for n in (curr.get("nodes") or [])
        if isinstance(n, dict) and n.get("id")
    }

    entries: list[dict[str, Any]] = []

    def _emit(kind: str, target_ids: list[str], summary: str, op_actor: str | None = None) -> None:
        if kind not in _VALID_OP_LOG_KINDS or not target_ids:
            return
        entries.append({
            "opId": f"op_{uuid.uuid4().hex[:10]}",
            "timestamp": ts,
            "actor": op_actor or actor,
            "kind": kind,
            "targetIds": target_ids[:32],
            "summary": summary[:160],
        })

    # 1. Placed / AI batch nodes
    added_ids = [nid for nid in curr_nodes if nid not in prev_nodes]
    if added_ids:
        ai_ids = [
            nid for nid in added_ids
            if curr_nodes[nid].get("tentative") and curr_nodes[nid].get("provenance") == "ai"
        ]
        normal_ids = [nid for nid in added_ids if nid not in ai_ids]
        if normal_ids:
            titles = [str(curr_nodes[nid].get("title") or nid) for nid in normal_ids[:3]]
            suffix = f" (+{len(normal_ids) - 3})" if len(normal_ids) > 3 else ""
            _emit("placed", normal_ids, f"Placed {len(normal_ids)} card(s): {', '.join(titles)}{suffix}")
        if ai_ids:
            _emit("ai_batch", ai_ids, f"AI proposed {len(ai_ids)} tentative card(s)", op_actor="ai")

    # 2. Removed nodes
    removed_ids = [nid for nid in prev_nodes if nid not in curr_nodes]
    if removed_ids:
        _emit("removed", removed_ids, f"Removed {len(removed_ids)} card(s)")

    # 3. Promoted / Moved / Styled existing nodes
    promoted_ids: list[str] = []
    moved_ids: list[str] = []
    styled_ids: list[str] = []
    for nid, cn in curr_nodes.items():
        pn = prev_nodes.get(nid)
        if pn is None:
            continue
        was_ephem = _is_ephemeral_node(pn)
        is_ephem = _is_ephemeral_node(cn)
        if was_ephem and not is_ephem:
            promoted_ids.append(nid)
        if abs(float(cn.get("x") or 0) - float(pn.get("x") or 0)) > 0.5 or abs(float(cn.get("y") or 0) - float(pn.get("y") or 0)) > 0.5:
            moved_ids.append(nid)
        if (
            pn.get("color") != cn.get("color")
            or pn.get("shape") != cn.get("shape")
            or pn.get("style") != cn.get("style")
        ):
            styled_ids.append(nid)

    if promoted_ids:
        _emit("promoted", promoted_ids, f"Promoted {len(promoted_ids)} card(s) to RDF")
    if moved_ids:
        _emit("moved", moved_ids, f"Moved {len(moved_ids)} card(s)")
    if styled_ids:
        _emit("styled", styled_ids, f"Restyled {len(styled_ids)} card(s)")
    elif (prev.get("styleRules") or []) != (curr.get("styleRules") or []) or (prev.get("lenses") or []) != (curr.get("lenses") or []):
        _emit("styled", ["canvas"], "Updated canvas style rules or lenses")

    # 4. Added edges
    prev_edges = {
        str(e.get("id") or f"{e.get('source')}->{e.get('target')}|{e.get('predicate') or ''}"): e
        for e in (prev.get("edges") or [])
        if isinstance(e, dict)
    }
    curr_edges = {
        str(e.get("id") or f"{e.get('source')}->{e.get('target')}|{e.get('predicate') or ''}"): e
        for e in (curr.get("edges") or [])
        if isinstance(e, dict)
    }
    added_edge_ids = [eid for eid in curr_edges if eid not in prev_edges]
    if added_edge_ids:
        ai_edge_ids = [
            eid for eid in added_edge_ids
            if curr_edges[eid].get("tentative") and curr_edges[eid].get("provenance") == "ai"
        ]
        user_edge_ids = [eid for eid in added_edge_ids if eid not in ai_edge_ids]
        if user_edge_ids:
            _emit("edge_added", user_edge_ids, f"Added {len(user_edge_ids)} edge(s)")
        if ai_edge_ids and not added_ids:
            _emit("ai_batch", ai_edge_ids, f"AI proposed {len(ai_edge_ids)} tentative edge(s)", op_actor="ai")

    # 5. Ink strokes
    prev_strokes = [s for s in (prev.get("inkStrokes") or []) if isinstance(s, dict)]
    curr_strokes = [s for s in (curr.get("inkStrokes") or []) if isinstance(s, dict)]
    if curr_strokes != prev_strokes:
        prev_sids = {str(s.get("id") or idx) for idx, s in enumerate(prev_strokes)}
        changed_sids = [
            str(s.get("id") or f"stroke_{idx}")
            for idx, s in enumerate(curr_strokes)
            if str(s.get("id") or idx) not in prev_sids
        ] or ["ink_layer"]
        delta_desc = f"Added {len(changed_sids)} ink stroke(s)" if len(curr_strokes) >= len(prev_strokes) else "Erased ink stroke(s)"
        _emit("ink", changed_sids, delta_desc)

    return entries


def merge_canvas_op_log(
    prev_doc: dict[str, Any] | None,
    new_doc: dict[str, Any] | None,
    *,
    actor: str = "user",
    timestamp: str | None = None,
) -> list[dict[str, Any]]:
    """Merge existing/client opLog entries with newly detected save-diff operations."""
    prev_log = [
        e for e in ((prev_doc or {}).get("opLog") or [])
        if isinstance(e, dict) and e.get("opId")
    ]
    incoming_log = [
        e for e in ((new_doc or {}).get("opLog") or [])
        if isinstance(e, dict) and e.get("opId")
    ]

    seen: set[str] = set()
    merged: list[dict[str, Any]] = []
    for entry in prev_log + incoming_log:
        op_id = str(entry.get("opId") or "").strip()
        kind = str(entry.get("kind") or "").strip()
        if not op_id or op_id in seen or kind not in _VALID_OP_LOG_KINDS:
            continue
        seen.add(op_id)
        merged.append({
            "opId": op_id,
            "timestamp": str(entry.get("timestamp") or timestamp or datetime.now(tz=timezone.utc).isoformat()),
            "actor": str(entry.get("actor") or actor),
            "kind": kind,
            "targetIds": [str(t) for t in (entry.get("targetIds") or [])][:32],
            "summary": str(entry.get("summary") or "")[:160],
        })

    prev_op_ids = {str(e.get("opId") or "").strip() for e in prev_log}
    new_client_entries = [
        e for e in incoming_log
        if isinstance(e, dict) and str(e.get("opId") or "").strip() not in prev_op_ids
    ]

    new_entries = compute_canvas_op_log_entries(
        prev_doc,
        new_doc,
        actor=actor,
        timestamp=timestamp,
    )
    # Avoid duplicating an op kind/target already emitted explicitly by client in THIS save
    # (never suppress repeated edits on the same node based on historical prev_log entries)
    recent_sigs = {
        (
            str(e.get("kind") or "").strip(),
            tuple(sorted(str(t) for t in (e.get("targetIds") or []))),
        )
        for e in new_client_entries
        if isinstance(e, dict) and e.get("kind")
    }
    for ne in new_entries:
        sig = (
            str(ne.get("kind") or "").strip(),
            tuple(sorted(str(t) for t in (ne.get("targetIds") or []))),
        )
        if sig in recent_sigs:
            continue
        merged.append(ne)

    if len(merged) > _MAX_OP_LOG_ENTRIES:
        merged = merged[-_MAX_OP_LOG_ENTRIES:]
    return merged


def build_canvas_timeline(
    document: dict[str, Any] | None,
    *,
    node_id: str | None = None,
) -> dict[str, Any]:
    """Build timeline scrubber response + per-node history index from canvas opLog."""
    doc = document if isinstance(document, dict) else {}
    raw_entries = [e for e in (doc.get("opLog") or []) if isinstance(e, dict) and e.get("opId")]
    node_history: dict[str, list[dict[str, Any]]] = {}

    for entry in raw_entries:
        for tid in (entry.get("targetIds") or []):
            s_tid = str(tid)
            node_history.setdefault(s_tid, []).append(entry)

    filtered = (
        [e for e in raw_entries if node_id in [str(t) for t in (e.get("targetIds") or [])]]
        if node_id
        else raw_entries
    )
    return {
        "totalOps": len(filtered),
        "entries": filtered,
        "nodeHistory": ({node_id: node_history.get(node_id, [])} if node_id else node_history),
    }


def _extract_claim_sentences(node: dict[str, Any]) -> list[str]:
    """Deterministically extract concise candidate claim statements from a card."""
    title = str(node.get("title") or "").strip()
    md = str(node.get("markdown") or "").strip()
    candidates: list[str] = []

    for line in md.splitlines():
        clean = re.sub(r"^[\s>*\-+\d.)#]+", "", line).strip()
        if len(clean) < 12:
            continue
        # Split long lines into sentences
        parts = re.split(r"(?<=[.!?])\s+", clean)
        for part in parts:
            p = part.strip()
            if len(p) >= 12 and p not in candidates:
                candidates.append(p[:280])
            if len(candidates) >= 2:
                break
        if len(candidates) >= 2:
            break

    if not candidates and title:
        candidates.append(f"Claim derived from {title}")
    return candidates[:2]


def run_lens_frame(
    document: dict[str, Any] | None,
    *,
    frame_id: str | None = None,
    lens_kind: str = "extract_claims",
    node_ids: list[str] | None = None,
    commit_then_reveal: bool = False,
    user_edges: list[dict[str, Any]] | None = None,
    graph_counter_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Execute a narrow AI Lens Frame ('extract_claims' or 'find_counter_evidence')."""
    doc = document if isinstance(document, dict) else {}
    nodes = [n for n in (doc.get("nodes") or []) if isinstance(n, dict) and n.get("id")]
    frames = [f for f in (doc.get("frames") or []) if isinstance(f, dict) and f.get("id")]

    target_frame = next((f for f in frames if f.get("id") == frame_id), None) if frame_id else None
    selected_nodes: list[dict[str, Any]] = []
    if node_ids:
        wanted = set(node_ids)
        selected_nodes = [n for n in nodes if str(n["id"]) in wanted]
    elif target_frame is not None:
        selected_nodes = [
            n for n in nodes
            if classify_frame_overlap(n, target_frame) != "outside"
            and not (n.get("tentative") and n.get("provenance") == "ai")
        ]
    else:
        selected_nodes = [
            n for n in nodes
            if not (n.get("tentative") and n.get("provenance") == "ai")
        ][:4]

    batch_id = f"lens_{uuid.uuid4().hex[:8]}"
    base_x = float(target_frame.get("x") or 120) + float(target_frame.get("width") or 420) + 48 if target_frame else 480.0
    base_y = float(target_frame.get("y") or 120) if target_frame else 120.0
    if selected_nodes and not target_frame:
        base_x = max(float(n.get("x") or 0) for n in selected_nodes) + 312.0
        base_y = min(float(n.get("y") or 0) for n in selected_nodes)

    out_nodes: list[dict[str, Any]] = []
    out_edges: list[dict[str, Any]] = []
    cursor_y = _snap24(base_y)

    if lens_kind == "extract_claims":
        idx = 0
        for src_node in selected_nodes[:4]:
            claims = _extract_claim_sentences(src_node)
            for claim_text in claims:
                idx += 1
                cid = f"tent_claim_{batch_id}_{idx}"
                short_title = claim_text[:68].rstrip(" .")
                if len(claim_text) > 68:
                    short_title += "..."
                out_nodes.append({
                    "id": cid,
                    "title": short_title or f"Claim {idx}",
                    "uri": "",
                    "x": _snap24(base_x),
                    "y": _snap24(cursor_y),
                    "width": 260,
                    "height": 140,
                    "markdown": f"{claim_text}\n\n_Extracted from [[{src_node.get('title') or src_node['id']}]]_",
                    "collapsed": False,
                    "storage": "ephemeral",
                    "nodeType": "shape",
                    "shape": "rounded",
                    "color": "5",
                    "discourseRole": "claim",
                    "tentative": True,
                    "provenance": "ai",
                    "tentativeBatchId": batch_id,
                    "sourcePointer": {
                        "sourceUri": str(src_node.get("uri") or src_node["id"]),
                        "selectorExact": claim_text[:200],
                    },
                })
                out_edges.append({
                    "id": f"tent_e_{batch_id}_{idx}",
                    "source": str(src_node["id"]),
                    "target": cid,
                    "label": "informs",
                    "predicate": None,
                    "edgeKind": "annotation",
                    "color": "#3b82f6",
                    "tentative": True,
                    "provenance": "ai",
                    "batchId": batch_id,
                })
                cursor_y += 168
    else:
        # find_counter_evidence
        idx = 0
        # First include any graph-sourced counter-evidence hits
        for g_item in (graph_counter_items or [])[:3]:
            if not selected_nodes:
                break
            idx += 1
            target_src = selected_nodes[(idx - 1) % len(selected_nodes)]
            cid = f"tent_counter_{batch_id}_{idx}"
            out_nodes.append({
                "id": cid,
                "title": str(g_item.get("title") or "Counter-Evidence")[:120],
                "uri": str(g_item.get("iri") or ""),
                "x": _snap24(base_x),
                "y": _snap24(cursor_y),
                "width": 260,
                "height": 140,
                "markdown": str(g_item.get("snippet") or f"Graph evidence challenging **{target_src.get('title') or target_src['id']}**"),
                "collapsed": False,
                "storage": "ephemeral" if not g_item.get("iri") else "rdf",
                "nodeType": "shape" if not g_item.get("iri") else None,
                "shape": "rectangle" if not g_item.get("iri") else None,
                "color": "1",
                "discourseRole": "evidence",
                "tentative": True,
                "provenance": "ai",
                "tentativeBatchId": batch_id,
            })
            # Clean None keys if rdf
            out_nodes[-1] = {k: v for k, v in out_nodes[-1].items() if v is not None}
            out_edges.append({
                "id": f"tent_e_{batch_id}_{idx}",
                "source": cid,
                "target": str(target_src["id"]),
                "label": "opposes",
                "predicate": None,
                "edgeKind": "annotation",
                "color": "#ef4444",
                "tentative": True,
                "provenance": "ai",
                "batchId": batch_id,
            })
            cursor_y += 168

        if not out_nodes:
            for src_node in selected_nodes[:3]:
                idx += 1
                src_title = str(src_node.get("title") or src_node["id"]).strip()
                cid = f"tent_counter_{batch_id}_{idx}"
                out_nodes.append({
                    "id": cid,
                    "title": f"Counter-check: {src_title[:56]}",
                    "uri": "",
                    "x": _snap24(base_x),
                    "y": _snap24(cursor_y),
                    "width": 260,
                    "height": 140,
                    "markdown": (
                        f"- What boundary condition or counter-example would falsify **{src_title}**?\n"
                        "- Check contradicting sources or alternative interpretations."
                    ),
                    "collapsed": False,
                    "storage": "ephemeral",
                    "nodeType": "shape",
                    "shape": "rectangle",
                    "color": "1",
                    "discourseRole": "evidence",
                    "tentative": True,
                    "provenance": "ai",
                    "tentativeBatchId": batch_id,
                })
                out_edges.append({
                    "id": f"tent_e_{batch_id}_{idx}",
                    "source": cid,
                    "target": str(src_node["id"]),
                    "label": "opposes",
                    "predicate": None,
                    "edgeKind": "annotation",
                    "color": "#ef4444",
                    "tentative": True,
                    "provenance": "ai",
                    "batchId": batch_id,
                })
                cursor_y += 168

    comparison_diff: dict[str, Any] | None = None
    if commit_then_reveal:
        raw_user_edges = list(user_edges or [])
        if not raw_user_edges:
            sel_ids = {str(n["id"]) for n in selected_nodes}
            raw_user_edges = [
                e for e in (doc.get("edges") or [])
                if isinstance(e, dict)
                and not e.get("tentative")
                and (str(e.get("source") or "") in sel_ids or str(e.get("target") or "") in sel_ids)
            ]

        def _edge_sig(e: dict[str, Any]) -> tuple[str, str]:
            lbl = str(e.get("label") or _local_name_ci(str(e.get("predicate") or "")) or "").strip().lower()
            tgt = str(e.get("target") or "")
            src = str(e.get("source") or "")
            # Normalize by anchor node (selected node) + normalized label
            return (lbl, f"{src}->{tgt}")

        user_sigs: list[dict[str, Any]] = []
        user_labels_by_node: set[tuple[str, str]] = set()
        for ue in raw_user_edges:
            if not isinstance(ue, dict):
                continue
            lbl = str(ue.get("label") or _local_name_ci(str(ue.get("predicate") or "")) or "link").strip().lower()
            s_id = str(ue.get("source") or "")
            t_id = str(ue.get("target") or "")
            user_sigs.append({"source": s_id, "target": t_id, "label": lbl})
            user_labels_by_node.add((s_id, lbl))
            user_labels_by_node.add((t_id, lbl))

        matched: list[dict[str, Any]] = []
        ai_only: list[dict[str, Any]] = []
        matched_user_keys: set[tuple[str, str]] = set()
        for ae in out_edges:
            lbl = str(ae.get("label") or "link").strip().lower()
            s_id = str(ae.get("source") or "")
            t_id = str(ae.get("target") or "")
            if (s_id, lbl) in user_labels_by_node or (t_id, lbl) in user_labels_by_node:
                matched.append({"source": s_id, "target": t_id, "label": lbl})
                matched_user_keys.add((s_id, lbl))
                matched_user_keys.add((t_id, lbl))
            else:
                ai_only.append({"source": s_id, "target": t_id, "label": lbl})

        user_only = [
            u for u in user_sigs
            if (u["source"], u["label"]) not in matched_user_keys
            and (u["target"], u["label"]) not in matched_user_keys
        ]
        denom = max(1, len(matched) + len(user_only) + len(ai_only))
        comparison_diff = {
            "matched": matched,
            "userOnly": user_only,
            "aiOnly": ai_only,
            "userEdgeCount": len(user_sigs),
            "aiEdgeCount": len(out_edges),
            "agreementRatio": round(len(matched) / denom, 2),
        }

    return {
        "frameId": frame_id,
        "lensKind": lens_kind,
        "batchId": batch_id,
        "nodes": out_nodes,
        "edges": out_edges,
        "commitThenReveal": bool(commit_then_reveal),
        "comparisonDiff": comparison_diff,
    }


def compute_canvas_nudges(
    document: dict[str, Any] | None,
    *,
    dismissed_ids: set[str] | None = None,
) -> dict[str, Any]:
    """Generate dismissible, graph-grounded provocateur nudges for the current board."""
    doc = document if isinstance(document, dict) else {}
    nodes = [n for n in (doc.get("nodes") or []) if isinstance(n, dict) and n.get("id")]
    edges = [e for e in (doc.get("edges") or []) if isinstance(e, dict)]
    doc_dismissed = {str(x) for x in (doc.get("dismissedNudges") or []) if x}
    ignored = doc_dismissed | (dismissed_ids or set())

    nudges: list[dict[str, Any]] = []

    # 1. Claims lacking opposing evidence
    opposing_words = ("oppose", "opposes", "contradict", "contradicts", "refute", "refutes", "counter", "critique")
    incident_edges: dict[str, list[dict[str, Any]]] = {str(n["id"]): [] for n in nodes}
    adj: dict[str, set[str]] = {str(n["id"]): set() for n in nodes}
    for e in edges:
        src = str(e.get("source") or "")
        tgt = str(e.get("target") or "")
        if src in incident_edges and tgt in incident_edges:
            incident_edges[src].append(e)
            incident_edges[tgt].append(e)
            adj[src].add(tgt)
            adj[tgt].add(src)

    for n in nodes:
        nid = str(n["id"])
        role = str(n.get("discourseRole") or "").strip().lower()
        t_lbl = str(n.get("typeLabel") or "").strip().lower()
        is_claim = role == "claim" or "claim" in t_lbl
        if not is_claim:
            continue
        has_opposing = False
        for e in incident_edges.get(nid, []):
            lbl = str(e.get("label") or _local_name_ci(str(e.get("predicate") or "")) or "").strip().lower()
            if any(w in lbl for w in opposing_words):
                has_opposing = True
                break
        if not has_opposing:
            nudge_id = f"nudge_no_counter_{nid}"
            if nudge_id not in ignored:
                nudges.append({
                    "id": nudge_id,
                    "kind": "claim_no_opposing_evidence",
                    "title": f"Claim lacks opposing evidence: {str(n.get('title') or nid)[:48]}",
                    "detail": "No 'opposes' or counter-evidence link is connected to this claim yet.",
                    "targetNodeIds": [nid],
                    "suggestedAction": "find_counter_evidence",
                })

    # 2. Source-excerpt cards with no outgoing synthesis/claim edges
    for n in nodes:
        nid = str(n["id"])
        if n.get("sourcePointer") and len(incident_edges.get(nid, [])) == 0:
            nudge_id = f"nudge_unlinked_source_{nid}"
            if nudge_id not in ignored:
                nudges.append({
                    "id": nudge_id,
                    "kind": "source_no_derived_claims",
                    "title": f"Unconnected source excerpt: {str(n.get('title') or nid)[:48]}",
                    "detail": "Link this excerpt to a claim or run Extract Claims to synthesize.",
                    "targetNodeIds": [nid],
                    "suggestedAction": "extract_claims",
                })

    # 3. Unlinked adjacent connected components
    if len(nodes) >= 2:
        visited: set[str] = set()
        components: list[list[dict[str, Any]]] = []
        node_by_id = {str(n["id"]): n for n in nodes}
        for n in nodes:
            nid = str(n["id"])
            if nid in visited:
                continue
            comp: list[dict[str, Any]] = []
            stack = [nid]
            visited.add(nid)
            while stack:
                cur = stack.pop()
                comp.append(node_by_id[cur])
                for nxt in adj.get(cur, set()):
                    if nxt not in visited:
                        visited.add(nxt)
                        stack.append(nxt)
            components.append(comp)

        if len(components) >= 2:
            # Find closest pair of multi-node (or nearby) components with zero edges between them
            best_pair: tuple[float, list[dict[str, Any]], list[dict[str, Any]]] | None = None
            for i in range(len(components)):
                for j in range(i + 1, len(components)):
                    c1 = components[i]
                    c2 = components[j]
                    if len(c1) < 2 and len(c2) < 2 and len(nodes) > 3:
                        continue
                    cx1 = sum(float(x.get("x") or 0) for x in c1) / len(c1)
                    cy1 = sum(float(x.get("y") or 0) for x in c1) / len(c1)
                    cx2 = sum(float(x.get("x") or 0) for x in c2) / len(c2)
                    cy2 = sum(float(x.get("y") or 0) for x in c2) / len(c2)
                    dist = ((cx1 - cx2) ** 2 + (cy1 - cy2) ** 2) ** 0.5
                    if dist <= 650.0 and (best_pair is None or dist < best_pair[0]):
                        best_pair = (dist, c1, c2)
            if best_pair is not None:
                _, c1, c2 = best_pair
                ids1 = sorted(str(x["id"]) for x in c1)
                ids2 = sorted(str(x["id"]) for x in c2)
                nudge_id = f"nudge_unlinked_clusters_{ids1[0]}_{ids2[0]}"
                if nudge_id not in ignored:
                    t1 = str(c1[0].get("title") or ids1[0])[:24]
                    t2 = str(c2[0].get("title") or ids2[0])[:24]
                    nudges.append({
                        "id": nudge_id,
                        "kind": "unlinked_adjacent_clusters",
                        "title": f"Adjacent clusters share no edge ({t1} ↔ {t2})",
                        "detail": f"These two nearby groups ({len(c1)} and {len(c2)} cards) have no connecting relationship.",
                        "targetNodeIds": (ids1[:2] + ids2[:2]),
                        "suggestedAction": "connect_clusters",
                    })

    # 4. 3+ unpromoted drafts cluster
    ephem_nodes = [n for n in nodes if _is_ephemeral_node(n) and not n.get("tentative")]
    if len(ephem_nodes) >= 3:
        nudge_id = "nudge_unpromoted_drafts_batch"
        if nudge_id not in ignored:
            nudges.append({
                "id": nudge_id,
                "kind": "unpromoted_draft_cluster",
                "title": f"{len(ephem_nodes)} unpromoted draft cards on board",
                "detail": "Ready to formalize? Use Batch Promote or Structure Lens to commit drafts as RDF.",
                "targetNodeIds": [str(n["id"]) for n in ephem_nodes[:6]],
                "suggestedAction": "batch_promote",
            })

    return {
        "nudges": nudges[:8],
        "dismissedCount": len(doc_dismissed),
    }


def build_transitive_tree_diagram(
    root_iri: str,
    predicate_iri: str,
    edge_pairs: list[tuple[str, str]],
    labels_map: dict[str, str],
    *,
    predicate_label: str = "",
    origin_x: float = 120.0,
    origin_y: float = 120.0,
) -> dict[str, Any]:
    """Lay out a BFS transitive tree from *root_iri* along *edge_pairs* on a 24 px grid."""
    children_map: dict[str, list[str]] = {}
    all_iris: set[str] = {root_iri}
    for src, tgt in edge_pairs:
        if src == tgt:
            continue
        all_iris.add(src)
        all_iris.add(tgt)
        children_map.setdefault(src, [])
        if tgt not in children_map[src]:
            children_map[src].append(tgt)

    depth_map: dict[str, int] = {root_iri: 0}
    tree_children: dict[str, list[str]] = {root_iri: []}
    queue = [root_iri]
    while queue:
        cur = queue.pop(0)
        d = depth_map[cur]
        for nxt in children_map.get(cur, []):
            if nxt not in depth_map:
                depth_map[nxt] = d + 1
                tree_children.setdefault(cur, []).append(nxt)
                tree_children.setdefault(nxt, [])
                queue.append(nxt)

    # Bottom-up tidy Y assignment
    row_cursor = float(origin_y)
    y_map: dict[str, float] = {}

    def _assign_y(iri: str) -> float:
        nonlocal row_cursor
        ch = tree_children.get(iri, [])
        if not ch:
            y_map[iri] = _snap24(row_cursor)
            row_cursor += 168.0
            return y_map[iri]
        ys = [_assign_y(c) for c in ch]
        y_map[iri] = _snap24((ys[0] + ys[-1]) / 2.0)
        return y_map[iri]

    _assign_y(root_iri)

    nodes: list[dict[str, Any]] = []
    node_positions: dict[str, dict[str, float]] = {}
    for iri, depth in depth_map.items():
        nx = _snap24(origin_x + depth * 312.0)
        ny = y_map.get(iri, _snap24(origin_y))
        lbl = labels_map.get(iri) or _local_name_ci(iri) or iri
        node_positions[iri] = {"x": nx, "y": ny}
        nodes.append({
            "id": iri,
            "uri": iri,
            "title": lbl,
            "x": nx,
            "y": ny,
            "width": 260,
            "height": 120,
            "collapsed": False,
        })

    pred_lbl = predicate_label or _local_name_ci(predicate_iri) or "related"
    edges: list[dict[str, Any]] = []
    for src, tgt in edge_pairs:
        if src in depth_map and tgt in depth_map:
            edges.append({
                "id": f"{src}|{predicate_iri}|{tgt}",
                "source": src,
                "target": tgt,
                "predicate": predicate_iri,
                "label": pred_lbl,
                "edgeKind": "rdf-asserted",
            })

    return {
        "nodes": nodes,
        "edges": edges,
        "nodePositions": node_positions,
        "summary": f"Generated transitive tree ({len(nodes)} nodes, {len(edges)} edges)",
    }


def build_shacl_class_diagram(
    forms: list[Any],
    labels_map: dict[str, str] | None = None,
    *,
    origin_x: float = 120.0,
    origin_y: float = 120.0,
) -> dict[str, Any]:
    """Generate a UML-like SHACL Class Diagram from installed Mental Model NodeShapeForms."""
    labels = labels_map or {}
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    node_positions: dict[str, dict[str, float]] = {}
    used_ids: set[str] = set()

    # Deduplicate by target_class
    forms_by_class: dict[str, Any] = {}
    for form in forms:
        tc = str(getattr(form, "target_class", "") or "").strip()
        if tc and tc not in forms_by_class:
            forms_by_class[tc] = form

    class_iris = list(forms_by_class.keys())
    cols = max(1, min(3, len(class_iris)))
    col_w = 336.0
    row_h = 240.0

    for idx, tc in enumerate(class_iris):
        form = forms_by_class[tc]
        col = idx % cols
        row = idx // cols
        nx = _snap24(origin_x + col * col_w)
        ny = _snap24(origin_y + row * row_h)
        c_label = labels.get(tc) or str(getattr(form, "label", "") or _local_name_ci(tc))
        props = getattr(form, "properties", []) or []
        prop_lines = []
        for p in props[:8]:
            p_name = str(getattr(p, "name", "") or _local_name_ci(str(getattr(p, "path", ""))))
            t_cls = getattr(p, "target_class", None)
            dt = getattr(p, "datatype", None)
            type_hint = (labels.get(t_cls) or _local_name_ci(str(t_cls))) if t_cls else (_local_name_ci(str(dt)) if dt else "Literal")
            prop_lines.append(f"- **{p_name}**: `{type_hint}`")
            if t_cls and str(t_cls) in forms_by_class:
                p_path = str(getattr(p, "path", "") or p_name)
                edges.append({
                    "id": f"shacl_{tc}_{p_path}_{t_cls}",
                    "source": tc,
                    "target": str(t_cls),
                    "label": p_name,
                    "predicate": p_path if p_path.startswith(("http://", "https://", "urn:")) else None,
                    "edgeKind": "annotation",
                })

        base_nid = f"shacl_class_{_slugify_heading(c_label) or idx}"
        nid = base_nid
        suffix = 2
        while nid in used_ids:
            nid = f"{base_nid}_{suffix}"
            suffix += 1
        used_ids.add(nid)
        # Remap edge source/target to nid cleanly below
        node_positions[tc] = {"x": nx, "y": ny}
        nodes.append({
            "id": nid,
            "uri": "",
            "title": c_label,
            "x": nx,
            "y": ny,
            "width": 260,
            "height": 168,
            "markdown": "\n".join(prop_lines) if prop_lines else "_No SHACL properties_",
            "collapsed": False,
            "storage": "ephemeral",
            "nodeType": "shape",
            "shape": "rectangle",
            "color": "5",
            "provenance": "shacl-diagram",
            "_targetClass": tc,
        })

    tc_to_nid = {n["_targetClass"]: n["id"] for n in nodes}
    clean_edges: list[dict[str, Any]] = []
    for e in edges:
        s_nid = tc_to_nid.get(e["source"])
        t_nid = tc_to_nid.get(e["target"])
        if s_nid and t_nid:
            clean_edges.append({
                "id": e["id"],
                "source": s_nid,
                "target": t_nid,
                "label": e["label"],
                "predicate": e["predicate"],
                "edgeKind": "annotation",
            })
    for n in nodes:
        n.pop("_targetClass", None)

    return {
        "nodes": nodes,
        "edges": clean_edges,
        "nodePositions": {n["id"]: {"x": n["x"], "y": n["y"]} for n in nodes},
        "summary": f"Generated SHACL class diagram ({len(nodes)} classes, {len(clean_edges)} associations)",
    }


def _classify_predicate_compass(predicate: str, direction: str) -> str:
    """Map a predicate + direction onto ExcaliBrain compass quadrant N/S/E/W."""
    low = (predicate or "").lower()
    north_tokens = ("broader", "parent", "ispartof", "subclassof", "type", "belongs", "super", "category")
    south_tokens = ("narrower", "child", "haspart", "part", "subtask", "contains", "includes")
    west_tokens = ("source", "derivedfrom", "informs", "evidence", "opposes", "contradict", "citedby", "author")
    if any(tok in low for tok in north_tokens):
        return "N" if direction == "out" else "S"
    if any(tok in low for tok in south_tokens):
        return "S" if direction == "out" else "N"
    if any(tok in low for tok in west_tokens):
        return "W" if direction == "out" else "E"
    return "E" if direction == "out" else "W"


def build_brain_layout_diagram(
    document: dict[str, Any] | None,
    focus_id: str,
    *,
    origin_x: float = 480.0,
    origin_y: float = 360.0,
) -> dict[str, Any]:
    """Re-center around *focus_id* mapping connected predicates to compass N/S/E/W quadrants."""
    doc = document if isinstance(document, dict) else {}
    nodes = [dict(n) for n in (doc.get("nodes") or []) if isinstance(n, dict) and n.get("id")]
    edges = [e for e in (doc.get("edges") or []) if isinstance(e, dict)]
    node_by_id = {str(n["id"]): n for n in nodes}

    focus_node = node_by_id.get(focus_id)
    if focus_node is None and nodes:
        focus_node = nodes[0]
        focus_id = str(focus_node["id"])
    if focus_node is None:
        return {"nodes": [], "edges": [], "nodePositions": {}, "summary": "No focus node found"}

    cx = _snap24(float(focus_node.get("x") or origin_x))
    cy = _snap24(float(focus_node.get("y") or origin_y))

    buckets: dict[str, list[str]] = {"N": [], "S": [], "E": [], "W": []}
    placed: set[str] = {focus_id}
    for e in edges:
        src = str(e.get("source") or "")
        tgt = str(e.get("target") or "")
        pred = str(e.get("predicate") or e.get("label") or "")
        if src == focus_id and tgt in node_by_id and tgt not in placed:
            q = _classify_predicate_compass(pred, "out")
            buckets[q].append(tgt)
            placed.add(tgt)
        elif tgt == focus_id and src in node_by_id and src not in placed:
            q = _classify_predicate_compass(pred, "in")
            buckets[q].append(src)
            placed.add(src)

    positions: dict[str, dict[str, float]] = {focus_id: {"x": cx, "y": cy}}

    # Place N above, S below, E right, W left with clean 24px spacing
    for idx, nid in enumerate(buckets["N"]):
        offset_x = (idx - (len(buckets["N"]) - 1) / 2.0) * 288.0
        positions[nid] = {"x": _snap24(cx + offset_x), "y": _snap24(cy - 216.0)}

    for idx, nid in enumerate(buckets["S"]):
        offset_x = (idx - (len(buckets["S"]) - 1) / 2.0) * 288.0
        positions[nid] = {"x": _snap24(cx + offset_x), "y": _snap24(cy + 216.0)}

    for idx, nid in enumerate(buckets["E"]):
        offset_y = (idx - (len(buckets["E"]) - 1) / 2.0) * 168.0
        positions[nid] = {"x": _snap24(cx + 336.0), "y": _snap24(cy + offset_y)}

    for idx, nid in enumerate(buckets["W"]):
        offset_y = (idx - (len(buckets["W"]) - 1) / 2.0) * 168.0
        positions[nid] = {"x": _snap24(cx - 336.0), "y": _snap24(cy + offset_y)}

    return {
        "nodes": [],
        "edges": [],
        "nodePositions": positions,
        "summary": (
            f"Brain layout centered on {focus_node.get('title') or focus_id} "
            f"(N:{len(buckets['N'])}, S:{len(buckets['S'])}, E:{len(buckets['E'])}, W:{len(buckets['W'])})"
        ),
    }
