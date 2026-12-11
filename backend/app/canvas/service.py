"""Canvas persistence service backed by user_settings entries."""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from sqlalchemy import delete as sa_delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.models import UserSetting
from app.canvas.schemas import CanvasDocument, CanvasEdge, CanvasFrame, CanvasNode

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
