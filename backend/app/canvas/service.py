"""Canvas persistence service backed by user_settings entries."""

from __future__ import annotations

import json
from datetime import datetime, timezone
import uuid

from sqlalchemy import delete as sa_delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import UserSetting
from app.canvas.schemas import CanvasDocument, CanvasEdge, CanvasFrame, CanvasNode

_SESSIONS_INDEX_KEY = "canvas.sessions.index"
_ACTIVE_SESSION_KEY = "canvas.active_session"
_SHELF_KEY = "canvas.shelf"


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
        doc_value = json.dumps(document)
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

        # Delete document and meta rows
        for key in (self._doc_key(session_id), self._meta_key(session_id)):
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
