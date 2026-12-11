"""Canvas persistence service backed by user_settings entries."""

from __future__ import annotations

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
