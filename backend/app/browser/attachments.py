"""Image attachment upload and authenticated serving for Markdown editor.

Provides:
- ``POST /browser/attachments/upload`` (requires ``owner`` or ``member`` role)
- ``GET /browser/attachments/{attachment_id}/{filename}`` (requires authenticated user)

Validates real image magic bytes (PNG, JPEG, GIF, WebP) to explicitly block
SVG/HTML script vectors, enforces a bounded 10 MB upload cap, sanitizes
filenames, and stores blobs + index metadata atomically under
``data/attachments/`` (overridable via ``SEMPKM_ATTACHMENTS_DIR``).
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import re
import tempfile
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User

logger = logging.getLogger(__name__)

attachments_router = APIRouter(prefix="/attachments", tags=["attachments"])

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024  # 10 MB
_READ_CHUNK_SIZE = 64 * 1024

_ATTACHMENT_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_SAFE_STEM_CHARS_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SCRIPT_VECTOR_PREFIXES = (
    b"<svg",
    b"<?xml",
    b"<!doctype",
    b"<html",
    b"<script",
    b"<body",
    b"<head",
    b"<iframe",
)

_ATTACHMENTS_LOCK = threading.Lock()


def get_attachments_dir() -> Path:
    """Return the root directory for storing uploaded editor attachments."""
    configured = os.environ.get("SEMPKM_ATTACHMENTS_DIR", "").strip()
    if configured:
        return Path(configured)
    return Path("./data/attachments")


@contextmanager
def _attachments_lock(attachments_dir: Path):
    """Acquire an in-process thread lock + cross-process flock for metadata ops."""
    attachments_dir.mkdir(parents=True, exist_ok=True)
    lock_path = attachments_dir / ".index.json.lock"
    with _ATTACHMENTS_LOCK:
        with open(lock_path, "a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def detect_image_format(data: bytes) -> tuple[str, str]:
    """Sniff image magic bytes and return ``(mime_type, canonical_ext)``.

    Supports only raster formats safe for inline ``<img>`` rendering:
    PNG, JPEG, GIF (87a/89a), and WebP. Explicitly rejects SVG, HTML,
    XML, and any other payload regardless of filename or Content-Type header.

    Raises:
        ValueError: If the payload is empty, an SVG/HTML script vector, or
            does not match an allowed raster image signature.
    """
    if not data:
        raise ValueError("Uploaded image file is empty")

    stripped_head = data[:512].lstrip().lower()

    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("image/png", ".png")
    if data.startswith(b"\xff\xd8\xff"):
        return ("image/jpeg", ".jpg")
    if data.startswith((b"GIF87a", b"GIF89a")):
        return ("image/gif", ".gif")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ("image/webp", ".webp")

    if any(stripped_head.startswith(prefix) for prefix in _SCRIPT_VECTOR_PREFIXES) or (
        b"<svg" in stripped_head or b"<script" in stripped_head
    ):
        raise ValueError("SVG and HTML files are not permitted for security reasons")

    raise ValueError(
        "Unsupported or invalid image format. Allowed formats: PNG, JPEG, GIF, WebP."
    )


def sanitize_filename(raw_name: str | None, canonical_ext: str) -> str:
    """Sanitize a user-supplied filename to a safe basename with validated extension.

    Strips directory paths, traversal segments, brackets/parentheses (which
    would break Markdown image links), and unsafe characters, while forcing
    an extension consistent with the verified magic-byte image type.
    """
    raw = str(raw_name or "").replace("\\", "/").strip()
    basename = PurePosixPath(raw).name if raw else ""
    if basename in ("", ".", ".."):
        basename = "image"

    p = PurePosixPath(basename)
    orig_ext = p.suffix.lower()
    stem = p.stem if orig_ext else basename

    # Allow .jpeg for JPEG magic bytes, otherwise use canonical extension
    if canonical_ext == ".jpg" and orig_ext == ".jpeg":
        final_ext = ".jpeg"
    else:
        final_ext = canonical_ext

    cleaned_stem = _SAFE_STEM_CHARS_RE.sub("-", stem).strip("._-")
    if not cleaned_stem or cleaned_stem in (".", ".."):
        cleaned_stem = "image"
    if len(cleaned_stem) > 80:
        cleaned_stem = cleaned_stem[:80].rstrip("._-") or "image"

    return f"{cleaned_stem}{final_ext}"


def _load_index(attachments_dir: Path) -> dict[str, dict]:
    index_path = attachments_dir / "index.json"
    if not index_path.is_file():
        return {}
    try:
        data = json.loads(index_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        logger.warning("Failed to parse attachments index at %s", index_path, exc_info=True)
        return {}


def _write_index_atomic(attachments_dir: Path, index: dict[str, dict]) -> None:
    attachments_dir.mkdir(parents=True, exist_ok=True)
    index_path = attachments_dir / "index.json"
    payload = json.dumps(index, indent=2, sort_keys=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".index.json.", suffix=".tmp", dir=attachments_dir)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_file:
            tmp_file.write(payload)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, index_path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _write_blob_atomic(target_path: Path, data: bytes) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target_path.stem[:12]}.",
        suffix=f"{target_path.suffix}.tmp",
        dir=target_path.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as tmp_file:
            tmp_file.write(data)
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, target_path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


async def _read_bounded_upload(upload: UploadFile, max_bytes: int) -> bytes:
    """Read an uploaded file in chunks, aborting immediately if it exceeds ``max_bytes``."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_READ_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Image exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def store_attachment(
    raw_bytes: bytes,
    original_filename: str | None,
    *,
    uploaded_by: str,
    attachments_dir: Path | None = None,
) -> dict:
    """Validate, atomically persist, and index an image attachment."""
    mime_type, canonical_ext = detect_image_format(raw_bytes)
    safe_name = sanitize_filename(original_filename, canonical_ext)
    attachment_id = uuid.uuid4().hex
    storage_name = f"{attachment_id}{canonical_ext}"

    target_dir = attachments_dir or get_attachments_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    blob_path = target_dir / storage_name

    _write_blob_atomic(blob_path, raw_bytes)

    record = {
        "id": attachment_id,
        "filename": safe_name,
        "storage_name": storage_name,
        "content_type": mime_type,
        "size": len(raw_bytes),
        "uploaded_by": uploaded_by,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    with _attachments_lock(target_dir):
        index = _load_index(target_dir)
        index[attachment_id] = record
        _write_index_atomic(target_dir, index)

    return record


@attachments_router.post("/upload", status_code=201)
async def upload_attachment(
    file: UploadFile = File(...),
    user: User = Depends(require_role("owner", "member")),
) -> dict:
    """Upload a raster image attachment (PNG, JPEG, GIF, WebP) up to 10 MB."""
    raw_bytes = await _read_bounded_upload(file, MAX_ATTACHMENT_BYTES)

    # Reject explicit SVG/HTML MIME declarations early with a clear security error
    declared_ct = str(file.content_type or "").lower()
    if "svg" in declared_ct or "html" in declared_ct:
        raise HTTPException(
            status_code=400,
            detail="SVG and HTML files are not permitted for security reasons",
        )

    try:
        record = store_attachment(
            raw_bytes,
            file.filename,
            uploaded_by=f"urn:sempkm:user:{user.id}",
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "id": record["id"],
        "filename": record["filename"],
        "url": f"/browser/attachments/{record['id']}/{record['filename']}",
        "content_type": record["content_type"],
        "size": record["size"],
    }


@attachments_router.get("/{attachment_id}/{filename}")
async def get_attachment(
    attachment_id: str,
    filename: str,
    user: User = Depends(get_current_user),
) -> Response:
    """Serve an uploaded image attachment to authenticated users."""
    if not _ATTACHMENT_ID_RE.fullmatch(attachment_id):
        raise HTTPException(status_code=404, detail="Attachment not found")

    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=404, detail="Attachment not found")

    target_dir = get_attachments_dir()
    with _attachments_lock(target_dir):
        index = _load_index(target_dir)
        record = index.get(attachment_id)

    if not record or record.get("filename") != filename:
        raise HTTPException(status_code=404, detail="Attachment not found")

    storage_name = str(record.get("storage_name") or "")
    blob_path = (target_dir / storage_name).resolve()
    if blob_path.parent != target_dir.resolve() or not blob_path.is_file():
        raise HTTPException(status_code=404, detail="Attachment not found")

    return Response(
        content=blob_path.read_bytes(),
        media_type=record["content_type"],
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, max-age=31536000, immutable",
            "Content-Disposition": f'inline; filename="{record["filename"]}"',
        },
    )
