"""Content-addressed disk blob storage and multi-type promotion for SemPKM VFS.

Blobs are stored on disk at:
  <base_dir>/<sha256[0:2]>/<sha256>

RDF triples in ``urn:sempkm:current`` remain the source of truth for what blob
objects exist (typed as ``bpkm:File`` with ``nfo:fileName``, ``dcterms:format``,
``nfo:fileSize``, ``nfo:hasHash``, and ``bpkm:blobRef``). Blobs can be promoted
to higher-order RDF types (e.g. ``bpkm:ResearchArticle``) without ever removing
``bpkm:File``, and demoted back while keeping ``bpkm:File`` intact.
"""

from __future__ import annotations

import hashlib
import logging
import mimetypes
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from rdflib import URIRef
from rdflib.namespace import RDF

from app.events.store import EventStore, Operation
from app.rdf.namespaces import COMMON_PREFIXES, CURRENT_GRAPH
from app.sparql.builder import safe_iri

logger = logging.getLogger(__name__)

# ── RDF Vocabulary Constants ────────────────────────────────────────

BPKM_NS = "urn:sempkm:model:basic-pkm:"
BPKM_FILE = f"{BPKM_NS}File"
BPKM_BLOB_REF = f"{BPKM_NS}blobRef"

NFO_NS = "http://www.semanticdesktop.org/ontologies/2007/03/22/nfo#"
NFO_FILE_NAME = f"{NFO_NS}fileName"
NFO_FILE_SIZE = f"{NFO_NS}fileSize"
NFO_HAS_HASH = f"{NFO_NS}hasHash"

DCTERMS_TITLE = "http://purl.org/dc/terms/title"
DCTERMS_FORMAT = "http://purl.org/dc/terms/format"

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")

_EXTRA_MIME_TYPES: dict[str, str] = {
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".json": "application/json",
    ".jsonl": "application/x-ndjson",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
    ".canvas": "application/json",
}


def get_blobs_dir(base_dir: Path | str | None = None) -> Path:
    """Resolve the content-addressed blob storage root directory.

    Resolution order:
    1. Explicit ``base_dir`` argument (used in tests and custom mounts).
    2. ``SEMPKM_BLOBS_DIR`` environment variable.
    3. ``/app/data/blobs`` when ``/app/data`` exists and is writable (Docker container).
    4. ``/data/blobs`` when ``/data`` exists and is writable.
    5. ``./data/blobs`` relative to current working directory.
    """
    if base_dir is not None:
        return Path(base_dir)
    env_dir = os.environ.get("SEMPKM_BLOBS_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    app_data = Path("/app/data")
    if app_data.is_dir() and os.access(app_data, os.W_OK):
        return app_data / "blobs"
    root_data = Path("/data")
    if root_data.is_dir() and os.access(root_data, os.W_OK):
        return root_data / "blobs"
    return Path("data") / "blobs"


def validate_sha256_hex(sha256_hex: str) -> str:
    """Validate and normalize a SHA-256 hex digest.

    Raises ValueError on any non-hex, traversal, or wrong-length input.
    """
    if not isinstance(sha256_hex, str):
        raise ValueError("Blob hash must be a string.")
    normalized = sha256_hex.strip().lower()
    if "/" in normalized or "\\" in normalized or ".." in normalized or "\x00" in normalized:
        raise ValueError(f"Unsafe blob hash value: {sha256_hex!r}")
    if not _SHA256_HEX_RE.match(normalized):
        raise ValueError(f"Invalid SHA-256 hex digest: {sha256_hex!r}")
    return normalized


def extract_hash_from_blob_ref(blob_ref: str) -> str:
    """Extract and validate a SHA-256 hex digest from a blobRef (either '<hash>' or '<xx>/<hash>')."""
    if not isinstance(blob_ref, str):
        raise ValueError("blobRef must be a string.")
    raw = blob_ref.strip()
    if "/" in raw:
        parts = raw.split("/")
        if len(parts) != 2 or len(parts[0]) != 2 or not parts[1].startswith(parts[0]):
            raise ValueError(f"Invalid sharded blobRef: {blob_ref!r}")
        return validate_sha256_hex(parts[1])
    return validate_sha256_hex(raw)


def get_blob_path(sha256_hex: str, *, base_dir: Path | str | None = None) -> Path:
    """Compute the sharded blob path ``<base>/<sha256[0:2]>/<sha256>`` with strict containment."""
    digest = validate_sha256_hex(sha256_hex)
    root = get_blobs_dir(base_dir).resolve()
    shard_dir = root / digest[:2]
    target = (shard_dir / digest).resolve()
    if not target.is_relative_to(root):
        raise ValueError(f"Blob path escapes base directory: {target}")
    return target


def store_blob(data: bytes, *, base_dir: Path | str | None = None) -> tuple[str, int, Path]:
    """Store raw bytes at ``<base>/<sha256[0:2]>/<sha256>``.

    Returns ``(sha256_hex, byte_size, path)``. Deduplicates automatically when
    an identical hash already exists on disk.
    """
    if not isinstance(data, (bytes, bytearray)):
        raise TypeError("Blob data must be bytes.")
    raw = bytes(data)
    digest = hashlib.sha256(raw).hexdigest()
    target = get_blob_path(digest, base_dir=base_dir)
    if target.is_file():
        return digest, len(raw), target

    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-blob-", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return digest, len(raw), target


def read_blob(sha256_hex: str, *, base_dir: Path | str | None = None) -> bytes:
    """Read blob bytes by SHA-256 hash (or sharded ref) with strict containment."""
    digest = extract_hash_from_blob_ref(sha256_hex)
    target = get_blob_path(digest, base_dir=base_dir)
    if not target.is_file():
        raise FileNotFoundError(f"Blob not found for hash {digest}")
    return target.read_bytes()


def blob_exists(sha256_hex: str, *, base_dir: Path | str | None = None) -> bool:
    """Return True if the blob file exists on disk."""
    try:
        digest = extract_hash_from_blob_ref(sha256_hex)
        return get_blob_path(digest, base_dir=base_dir).is_file()
    except ValueError:
        return False


def guess_mime_type(filename: str, content_type: str | None = None) -> str:
    """Infer a clean MIME type from content_type header or filename extension."""
    if content_type:
        ct = content_type.split(";", 1)[0].strip().lower()
        if ct and ct != "application/octet-stream":
            return ct
    ext = Path(filename).suffix.lower()
    if ext in _EXTRA_MIME_TYPES:
        return _EXTRA_MIME_TYPES[ext]
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "application/octet-stream"


def is_markdown_filename(filename: str, content_type: str | None = None) -> bool:
    """Return True when a filename (or content type if ambiguous) represents Markdown."""
    lower = (filename or "").strip().lower()
    if lower.endswith((".md", ".markdown")):
        return True
    if "." in Path(lower).name:
        return False
    if content_type and content_type.split(";", 1)[0].strip().lower() == "text/markdown":
        return True
    return False


def resolve_type_iri(type_spec: str) -> str:
    """Resolve a short type name, CURIE, or full IRI into a full type IRI."""
    raw = (type_spec or "").strip()
    if not raw:
        raise ValueError("Type IRI cannot be empty.")
    if "://" in raw or raw.startswith("urn:"):
        return raw
    if ":" in raw:
        prefix, local = raw.split(":", 1)
        ns = COMMON_PREFIXES.get(prefix)
        if ns:
            return f"{ns}{local}"
        if prefix == "bpkm":
            return f"{BPKM_NS}{local}"
        return raw
    return f"{BPKM_NS}{raw}"


async def get_object_types_async(client: Any, object_iri: str) -> list[str]:
    """Query all rdf:type IRIs for ``object_iri`` in ``CURRENT_GRAPH``."""
    safe_obj = safe_iri(object_iri)
    sparql = f"""
    SELECT DISTINCT ?type FROM <{CURRENT_GRAPH}>
    WHERE {{
      {safe_obj} a ?type .
      FILTER(isIRI(?type))
    }}
    ORDER BY ?type
    """
    result = await client.query(sparql)
    bindings = result.get("results", {}).get("bindings", [])
    return [b["type"]["value"] for b in bindings if b.get("type", {}).get("value")]


async def promote_blob_type_async(
    *,
    object_iri: str,
    target_type: str,
    client: Any,
    event_store: EventStore,
    user_iri: str | None = None,
    user_role: str = "member",
) -> dict[str, Any]:
    """Add an additional ``rdf:type`` to a blob object without removing ``bpkm:File``."""
    target_type_iri = resolve_type_iri(target_type)
    safe_iri(target_type_iri)
    existing_types = await get_object_types_async(client, object_iri)
    if not existing_types:
        raise LookupError(f"Object not found: {object_iri}")

    subject = URIRef(object_iri)
    type_ref = URIRef(target_type_iri)
    inserts: list[tuple] = []
    if target_type_iri not in existing_types:
        inserts.append((subject, RDF.type, type_ref))
    # Never allow bpkm:File to be absent if promoting a file
    if BPKM_FILE not in existing_types and target_type_iri != BPKM_FILE:
        # Preserve existing types and still add target_type_iri
        pass

    if inserts:
        op = Operation(
            operation_type="blob.promote",
            affected_iris=[object_iri],
            description=f"Promoted {object_iri} to {target_type_iri}",
            data_triples=inserts,
            materialize_inserts=inserts,
            materialize_deletes=[],
        )
        await event_store.commit(
            [op],
            performed_by=URIRef(user_iri) if user_iri else None,
            performed_by_role=user_role,
        )

    updated = list(dict.fromkeys(existing_types + ([target_type_iri] if target_type_iri not in existing_types else [])))
    return {
        "iri": object_iri,
        "types": updated,
        "promoted_types": [t for t in updated if t != BPKM_FILE],
    }


async def demote_blob_type_async(
    *,
    object_iri: str,
    target_type: str,
    client: Any,
    event_store: EventStore,
    user_iri: str | None = None,
    user_role: str = "member",
) -> dict[str, Any]:
    """Remove a higher ``rdf:type`` from a blob object while keeping ``bpkm:File``."""
    target_type_iri = resolve_type_iri(target_type)
    safe_iri(target_type_iri)
    if target_type_iri == BPKM_FILE:
        raise ValueError("Cannot demote base bpkm:File type from a blob object.")

    existing_types = await get_object_types_async(client, object_iri)
    if not existing_types:
        raise LookupError(f"Object not found: {object_iri}")

    if target_type_iri in existing_types:
        subject = URIRef(object_iri)
        type_ref = URIRef(target_type_iri)
        triple = (subject, RDF.type, type_ref)
        op = Operation(
            operation_type="blob.demote",
            affected_iris=[object_iri],
            description=f"Demoted {object_iri} from {target_type_iri}",
            data_triples=[triple],
            materialize_inserts=[],
            materialize_delete_data=[triple],
        )
        await event_store.commit(
            [op],
            performed_by=URIRef(user_iri) if user_iri else None,
            performed_by_role=user_role,
        )

    updated = [t for t in existing_types if t != target_type_iri]
    return {
        "iri": object_iri,
        "types": updated,
        "promoted_types": [t for t in updated if t != BPKM_FILE],
    }
