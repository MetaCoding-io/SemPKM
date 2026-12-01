"""Research Workflow sub-router — DOI/arXiv/PDF Paper Auto-Import & Split-Pane Paper Reader.

Provides:
- ``GET /browser/research/import`` — native ``<dialog>`` modal for DOI/arXiv/PDF import
- ``POST /browser/research/import/preview`` — fetch Crossref/arXiv or extract PDF metadata/text
- ``POST /browser/research/import`` — create event-sourced ``res:Paper`` object (+ body/PDF)
- ``GET /browser/research/paper/pdf`` — serve uploaded PDF for a ``res:Paper``
- ``GET /browser/research/reader`` — split-pane Paper Reader + Claim/Evidence extraction panel
- ``GET /browser/research/paper-panel`` — refreshed Claims & Evidence panel partial
- ``POST /browser/research/claims`` — extract ``res:Claim`` (+ optional initial ``res:Evidence``)
- ``POST /browser/research/evidence`` — add supporting/refuting ``res:Evidence`` linked to Claim & Paper
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote

import defusedxml.ElementTree as DefusedET
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from rdflib import URIRef

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.commands.dispatcher import dispatch
from app.commands.schemas import (
    BodySetCommand,
    BodySetParams,
    ObjectCreateCommand,
    ObjectCreateParams,
)
from app.config import TIMEOUT_FEDERATION, settings
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.events.store import EventStore, Operation
from app.rdf.namespaces import CURRENT_GRAPH, INFERRED_GRAPH
from app.services.labels import LabelService
from app.services.shapes import ShapesService
from app.sparql.builder import safe_iri
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue

from ._helpers import _validate_iri

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Research Model Constants (urn:sempkm:model:research:)
# ---------------------------------------------------------------------------

RES_NS = "urn:sempkm:model:research:"
RES_PAPER = f"{RES_NS}Paper"
RES_CLAIM = f"{RES_NS}Claim"
RES_EVIDENCE = f"{RES_NS}Evidence"

RES_TITLE = f"{RES_NS}title"
RES_AUTHORS = f"{RES_NS}authors"
RES_YEAR = f"{RES_NS}year"
RES_VENUE = f"{RES_NS}venue"
RES_DOI = f"{RES_NS}doi"
RES_PAPER_TYPE = f"{RES_NS}paperType"
RES_ABSTRACT = f"{RES_NS}abstract"
RES_HAS_CLAIM = f"{RES_NS}hasClaim"

RES_STATEMENT = f"{RES_NS}statement"
RES_CONFIDENCE = f"{RES_NS}confidence"
RES_RATIONALE = f"{RES_NS}rationale"
RES_EXTRACTED_FROM = f"{RES_NS}extractedFrom"

RES_DESCRIPTION = f"{RES_NS}description"
RES_EVIDENCE_TYPE = f"{RES_NS}evidenceType"
RES_SOURCE = f"{RES_NS}source"
RES_METHODOLOGY = f"{RES_NS}methodology"
RES_STRENGTH = f"{RES_NS}strength"
RES_SUPPORTS = f"{RES_NS}supports"
RES_REFUTES = f"{RES_NS}refutes"
RES_SUPPORTED_BY = f"{RES_NS}supportedBy"
RES_REFUTED_BY = f"{RES_NS}refutedBy"
RES_FROM_PAPER = f"{RES_NS}fromPaper"

DCTERMS_CREATED = "http://purl.org/dc/terms/created"
DCTERMS_TITLE = "http://purl.org/dc/terms/title"
SEMPKM_BODY = "urn:sempkm:body"

ALLOWED_PAPER_TYPES = frozenset({
    "journal-article",
    "conference-paper",
    "preprint",
    "book-chapter",
    "thesis",
    "report",
    "other",
})
ALLOWED_CONFIDENCE_LEVELS = frozenset({
    "established",
    "supported",
    "contested",
    "speculative",
    "refuted",
})
ALLOWED_EVIDENCE_TYPES = frozenset({
    "empirical-data",
    "statistical-finding",
    "case-study",
    "expert-opinion",
    "logical-argument",
    "observation",
    "quote",
})
ALLOWED_STRENGTH_LEVELS = frozenset({
    "strong",
    "moderate",
    "weak",
    "anecdotal",
    "preliminary",
})

MAX_PDF_BYTES = 25 * 1024 * 1024  # 25 MB upload limit
MAX_PDF_STREAM_DECOMPRESSED = 20 * 1024 * 1024  # 20 MB zlib cap

_DOI_RE = re.compile(r"(10\.\d{4,9}/[^\s\"'<>\]\)]+)", re.IGNORECASE)
_ARXIV_NEW_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf)/|arxiv:\s*)?(\d{4}\.\d{4,5}(?:v\d+)?)(?:\.pdf)?",
    re.IGNORECASE,
)
_ARXIV_OLD_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf)/|arxiv:\s*)?([a-z-]+(?:\.[a-z-]+)?/\d{7}(?:v\d+)?)(?:\.pdf)?",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"\b(19\d{2}|20[0-3]\d)\b")
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

research_router = APIRouter(prefix="/research", tags=["research"])


# ---------------------------------------------------------------------------
# PDF Storage Helpers (safe path-confined storage for uploaded PDFs)
# ---------------------------------------------------------------------------


_PDF_INDEX_THREAD_LOCK = threading.Lock()


@contextmanager
def _pdf_index_lock(pdf_dir: Path):
    """Acquire an in-process thread lock + cross-process flock for PDF index ops."""
    pdf_dir.mkdir(parents=True, exist_ok=True)
    lock_path = pdf_dir / ".index.json.lock"
    with _PDF_INDEX_THREAD_LOCK:
        with open(lock_path, "a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def validate_pdf_magic_bytes(pdf_bytes: bytes) -> None:
    """Validate that raw uploaded bytes start with a ``%PDF-`` magic header."""
    if not pdf_bytes or not pdf_bytes.lstrip().startswith(b"%PDF-"):
        raise ValueError("Uploaded file is not a valid PDF (missing %PDF- header)")


def get_research_pdf_dir() -> Path:
    """Return directory for storing uploaded research PDFs."""
    configured = os.environ.get("SEMPKM_RESEARCH_PDF_DIR", "").strip()
    if configured:
        return Path(configured)
    return Path("./data/research_pdfs")


def _load_pdf_index(pdf_dir: Path) -> dict[str, str]:
    index_path = pdf_dir / "index.json"
    if not index_path.is_file():
        return {}
    try:
        data = json.loads(index_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_pdf_index_atomic(pdf_dir: Path, index: dict[str, str]) -> None:
    pdf_dir.mkdir(parents=True, exist_ok=True)
    index_path = pdf_dir / "index.json"
    payload = json.dumps(index, indent=2, sort_keys=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".index.json.", suffix=".tmp", dir=pdf_dir)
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


def _save_pdf_index(pdf_dir: Path, index: dict[str, str]) -> None:
    with _pdf_index_lock(pdf_dir):
        _write_pdf_index_atomic(pdf_dir, index)


def stage_pdf_bytes(pdf_bytes: bytes, pdf_dir: Path | None = None) -> str:
    """Store uploaded PDF bytes by SHA-256 token and return the hex token."""
    validate_pdf_magic_bytes(pdf_bytes)
    target_dir = pdf_dir or get_research_pdf_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    token = hashlib.sha256(pdf_bytes).hexdigest()
    pdf_path = target_dir / f"{token}.pdf"
    if not pdf_path.exists():
        fd, tmp_name = tempfile.mkstemp(prefix=f".{token[:12]}.", suffix=".pdf.tmp", dir=target_dir)
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as tmp_file:
                tmp_file.write(pdf_bytes)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, pdf_path)
        except BaseException:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
    return token


def bind_pdf_to_paper(paper_iri: str, pdf_token: str, pdf_dir: Path | None = None) -> bool:
    """Associate a staged SHA-256 ``pdf_token`` with a ``res:Paper`` IRI."""
    clean_token = str(pdf_token or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", clean_token):
        return False
    target_dir = pdf_dir or get_research_pdf_dir()
    pdf_path = target_dir / f"{clean_token}.pdf"
    if not pdf_path.is_file():
        return False
    with _pdf_index_lock(target_dir):
        index = _load_pdf_index(target_dir)
        index[paper_iri] = clean_token
        _write_pdf_index_atomic(target_dir, index)
    return True


def get_pdf_path_for_paper(paper_iri: str, pdf_dir: Path | None = None) -> Path | None:
    """Return the stored PDF file path for ``paper_iri``, or None if absent."""
    target_dir = pdf_dir or get_research_pdf_dir()
    index = _load_pdf_index(target_dir)
    token = index.get(paper_iri, "")
    if not re.fullmatch(r"[0-9a-f]{64}", token):
        return None
    pdf_path = target_dir / f"{token}.pdf"
    return pdf_path if pdf_path.is_file() else None


# ---------------------------------------------------------------------------
# Identifier Normalization & Detection
# ---------------------------------------------------------------------------


def normalize_doi(raw: str) -> str | None:
    """Normalize a DOI string or doi.org URL to canonical ``10.xxxx/...`` form."""
    if not raw:
        return None
    text = raw.strip()
    text = re.sub(r"^doi:\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", text, flags=re.IGNORECASE)
    text = text.strip().rstrip(".,;")
    m = _DOI_RE.search(text)
    if not m:
        return None
    candidate = m.group(1).rstrip(".,;)")
    return candidate


def format_doi_uri(doi_or_url: str) -> str:
    """Format a DOI or URL into a canonical URI suitable for ``xsd:anyURI``."""
    raw = str(doi_or_url or "").strip()
    if not raw:
        return ""
    if raw.startswith(("http://", "https://")):
        return raw
    norm_doi = normalize_doi(raw)
    if norm_doi:
        return f"https://doi.org/{norm_doi}"
    norm_arxiv = normalize_arxiv_id(raw)
    if norm_arxiv:
        return f"https://arxiv.org/abs/{norm_arxiv}"
    return raw


def normalize_arxiv_id(raw: str) -> str | None:
    """Normalize an arXiv ID or arXiv URL (abs/pdf) to canonical identifier."""
    if not raw:
        return None
    text = raw.strip()
    # Reject obvious DOIs so `10.1234/5678` isn't mistaken for an arXiv ID
    if text.lower().startswith(("10.", "doi:", "https://doi.org/", "http://doi.org/")):
        return None
    if "arxiv" in text.lower():
        m_new = _ARXIV_NEW_RE.search(text)
        if m_new:
            return m_new.group(1)
        m_old = _ARXIV_OLD_RE.search(text)
        if m_old:
            return m_old.group(1)
        return None
    # Bare arXiv ID without prefix: YYYY.NNNNN(vN) or archive/YYMMNNN
    if re.fullmatch(r"\d{4}\.\d{4,5}(?:v\d+)?", text):
        return text
    if re.fullmatch(r"[a-z-]+(?:\.[a-z-]+)?/\d{7}(?:v\d+)?", text, flags=re.IGNORECASE):
        return text
    return None


def detect_identifier_kind(raw: str, source_type: str = "auto") -> tuple[str, str]:
    """Return ``(kind, normalized_id)`` where ``kind`` is ``'doi'`` or ``'arxiv'``."""
    st = (source_type or "auto").strip().lower()
    if st == "doi":
        doi = normalize_doi(raw)
        if not doi:
            raise HTTPException(status_code=400, detail="Invalid DOI format (expected e.g. 10.1145/3447772)")
        return ("doi", doi)
    if st == "arxiv":
        aid = normalize_arxiv_id(raw)
        if not aid:
            raise HTTPException(status_code=400, detail="Invalid arXiv ID or URL (expected e.g. 2301.07041)")
        return ("arxiv", aid)

    # Auto-detect: check arXiv first if explicitly arxiv.org / arXiv: / YYYY.NNNNN, else DOI
    aid = normalize_arxiv_id(raw)
    if aid and ("arxiv" in raw.lower() or not normalize_doi(raw)):
        return ("arxiv", aid)
    doi = normalize_doi(raw)
    if doi:
        return ("doi", doi)
    if aid:
        return ("arxiv", aid)
    raise HTTPException(
        status_code=400,
        detail="Could not recognize a valid DOI (e.g. 10.1145/3447772) or arXiv ID/URL (e.g. 2301.07041)",
    )


# ---------------------------------------------------------------------------
# Crossref & arXiv Parsers (pure, deterministic)
# ---------------------------------------------------------------------------


def _clean_abstract_text(raw: str) -> str:
    """Strip JATS/HTML markup from Crossref abstracts and normalize whitespace."""
    if not raw:
        return ""
    stripped = _HTML_TAG_RE.sub(" ", raw)
    return _WS_RE.sub(" ", stripped).strip()


def _map_crossref_type(cr_type: str | None) -> str:
    mapping = {
        "journal-article": "journal-article",
        "proceedings-article": "conference-paper",
        "conference-paper": "conference-paper",
        "posted-content": "preprint",
        "preprint": "preprint",
        "book-chapter": "book-chapter",
        "dissertation": "thesis",
        "report": "report",
    }
    return mapping.get(str(cr_type or "").strip().lower(), "other")


def parse_crossref_message(payload: dict[str, Any], doi: str | None = None) -> dict[str, Any]:
    """Parse a Crossref ``/works/{doi}`` response (or inner ``message`` dict)."""
    msg = payload.get("message") if isinstance(payload.get("message"), dict) else payload

    titles = msg.get("title") or []
    title = ""
    if isinstance(titles, list) and titles:
        title = _WS_RE.sub(" ", str(titles[0])).strip()
    elif isinstance(titles, str):
        title = _WS_RE.sub(" ", titles).strip()

    author_parts: list[str] = []
    for author in msg.get("author") or []:
        if not isinstance(author, dict):
            continue
        family = str(author.get("family") or "").strip()
        given = str(author.get("given") or "").strip()
        name = str(author.get("name") or "").strip()
        if family and given:
            author_parts.append(f"{family}, {given}")
        elif family:
            author_parts.append(family)
        elif name:
            author_parts.append(name)
    authors = "; ".join(author_parts)

    year = ""
    for date_key in ("published-print", "published-online", "issued", "created"):
        date_obj = msg.get(date_key)
        if isinstance(date_obj, dict):
            parts = date_obj.get("date-parts")
            if isinstance(parts, list) and parts and isinstance(parts[0], list) and parts[0]:
                yr = str(parts[0][0]).strip()
                if re.fullmatch(r"\d{4}", yr):
                    year = yr
                    break

    venue = ""
    container = msg.get("container-title") or []
    if isinstance(container, list) and container:
        venue = _WS_RE.sub(" ", str(container[0])).strip()
    elif isinstance(container, str) and container.strip():
        venue = _WS_RE.sub(" ", container).strip()
    elif msg.get("publisher"):
        venue = _WS_RE.sub(" ", str(msg.get("publisher"))).strip()

    raw_doi = str(msg.get("DOI") or doi or "").strip()
    doi_uri = format_doi_uri(raw_doi)
    paper_type = _map_crossref_type(msg.get("type"))
    abstract = _clean_abstract_text(str(msg.get("abstract") or ""))

    body_lines = []
    if title:
        body_lines.append(f"# {title}")
    if authors:
        body_lines.append(f"**Authors:** {authors}")
    meta_bits = [bit for bit in (venue, year, doi_uri) if bit]
    if meta_bits:
        body_lines.append("**Source:** " + " · ".join(meta_bits))
    if abstract:
        body_lines.append("")
        body_lines.append("## Abstract")
        body_lines.append("")
        body_lines.append(abstract)

    return {
        "title": title or raw_doi or "Untitled Paper",
        "authors": authors,
        "year": year,
        "venue": venue,
        "doi": doi_uri,
        "paper_type": paper_type,
        "abstract": abstract,
        "body": "\n".join(body_lines).strip(),
    }


def parse_arxiv_atom(xml_text: str, arxiv_id: str | None = None) -> dict[str, Any]:
    """Parse an arXiv Atom feed XML response into normalized paper metadata."""
    try:
        root = DefusedET.fromstring(xml_text)
    except Exception as exc:
        raise ValueError(f"Invalid arXiv XML response: {exc}") from exc

    atom_ns = "{http://www.w3.org/2005/Atom}"
    arxiv_ns = "{http://arxiv.org/schemas/atom}"

    entry = root.find(f"{atom_ns}entry")
    if entry is None:
        # Handle bare <entry> root as well
        entry = root if root.tag == f"{atom_ns}entry" else None
    if entry is None:
        raise ValueError("arXiv feed did not return a matching paper entry")

    title_el = entry.find(f"{atom_ns}title")
    title = _WS_RE.sub(" ", (title_el.text or "")).strip() if title_el is not None else ""
    if title.lower().startswith("error"):
        raise ValueError(title)

    author_names: list[str] = []
    for author_el in entry.findall(f"{atom_ns}author"):
        name_el = author_el.find(f"{atom_ns}name")
        if name_el is not None and name_el.text:
            cleaned = _WS_RE.sub(" ", name_el.text).strip()
            if cleaned:
                author_names.append(cleaned)
    authors = "; ".join(author_names)

    published_el = entry.find(f"{atom_ns}published")
    year = ""
    if published_el is not None and published_el.text:
        m_year = _YEAR_RE.search(published_el.text[:10])
        if m_year:
            year = m_year.group(1)

    summary_el = entry.find(f"{atom_ns}summary")
    abstract = _WS_RE.sub(" ", (summary_el.text or "")).strip() if summary_el is not None else ""

    id_el = entry.find(f"{atom_ns}id")
    entry_url = (id_el.text or "").strip() if id_el is not None else ""
    resolved_id = normalize_arxiv_id(entry_url) or (arxiv_id or "")

    doi_el = entry.find(f"{arxiv_ns}doi")
    explicit_doi = (doi_el.text or "").strip() if doi_el is not None else ""
    doi_uri = format_doi_uri(explicit_doi) if explicit_doi else (
        f"https://arxiv.org/abs/{resolved_id}" if resolved_id else entry_url
    )

    cat_el = entry.find(f"{arxiv_ns}primary_category")
    cat_term = cat_el.attrib.get("term", "").strip() if cat_el is not None else ""
    venue = f"arXiv ({cat_term})" if cat_term else "arXiv preprint"

    body_lines = []
    if title:
        body_lines.append(f"# {title}")
    if authors:
        body_lines.append(f"**Authors:** {authors}")
    if resolved_id:
        body_lines.append(f"**arXiv:** https://arxiv.org/abs/{resolved_id}")
    if abstract:
        body_lines.append("")
        body_lines.append("## Abstract")
        body_lines.append("")
        body_lines.append(abstract)

    return {
        "title": title or (f"arXiv:{resolved_id}" if resolved_id else "Untitled arXiv Paper"),
        "authors": authors,
        "year": year,
        "venue": venue,
        "doi": doi_uri,
        "paper_type": "preprint",
        "abstract": abstract,
        "body": "\n".join(body_lines).strip(),
    }


# ---------------------------------------------------------------------------
# Deterministic Pure-Python PDF Metadata & Text Extractor
# ---------------------------------------------------------------------------


def _decode_pdf_literal_string(raw_inner: bytes) -> str:
    """Decode PDF literal string contents (handles escapes and UTF-16BE BOM)."""
    out = bytearray()
    i = 0
    n = len(raw_inner)
    while i < n:
        b = raw_inner[i]
        if b == 92 and i + 1 < n:  # backslash
            nxt = raw_inner[i + 1]
            if nxt == ord("n"):
                out.append(10)
                i += 2
            elif nxt == ord("r"):
                out.append(13)
                i += 2
            elif nxt == ord("t"):
                out.append(9)
                i += 2
            elif nxt == ord("b"):
                out.append(8)
                i += 2
            elif nxt == ord("f"):
                out.append(12)
                i += 2
            elif nxt in (40, 41, 92):  # (, ), \
                out.append(nxt)
                i += 2
            elif nxt in (10, 13):  # line continuation
                i += 2
                if nxt == 13 and i < n and raw_inner[i] == 10:
                    i += 1
            elif 48 <= nxt <= 55:  # octal \ddd
                oct_digits = bytes([nxt])
                j = i + 2
                while j < n and len(oct_digits) < 3 and 48 <= raw_inner[j] <= 55:
                    oct_digits += bytes([raw_inner[j]])
                    j += 1
                out.append(int(oct_digits, 8) & 0xFF)
                i = j
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(b)
            i += 1
    raw_bytes = bytes(out)
    if raw_bytes.startswith(b"\xfe\xff"):
        try:
            return raw_bytes[2:].decode("utf-16-be", errors="replace").strip("\x00")
        except Exception:
            pass
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return raw_bytes.decode("latin-1", errors="replace")


def _decode_pdf_hex_string(hex_inner: bytes) -> str:
    cleaned = re.sub(rb"\s+", b"", hex_inner)
    if len(cleaned) % 2 == 1:
        cleaned += b"0"
    try:
        raw_bytes = bytes.fromhex(cleaned.decode("ascii"))
    except ValueError:
        return ""
    if raw_bytes.startswith(b"\xfe\xff"):
        return raw_bytes[2:].decode("utf-16-be", errors="replace").strip("\x00")
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        return raw_bytes.decode("latin-1", errors="replace")


def _extract_balanced_pdf_string(data: bytes, start_paren: int) -> tuple[str, int]:
    """Extract ``(...)`` respecting backslash escapes and nested parentheses."""
    depth = 0
    i = start_paren
    n = len(data)
    start = i + 1
    while i < n:
        b = data[i]
        if b == 92:  # backslash
            i += 2
            continue
        if b == 40:  # '('
            depth += 1
        elif b == 41:  # ')'
            depth -= 1
            if depth == 0:
                return (_decode_pdf_literal_string(data[start:i]), i + 1)
        i += 1
    return ("", n)


def _extract_pdf_info_dict(pdf_bytes: bytes) -> dict[str, str]:
    """Extract standard PDF Info dictionary keys (/Title, /Author, /Subject, /CreationDate)."""
    info: dict[str, str] = {}
    for key in (b"Title", b"Author", b"Subject", b"Keywords", b"CreationDate"):
        pattern = re.compile(rb"/" + key + rb"\s*(?=[\(<])")
        for m in pattern.finditer(pdf_bytes):
            pos = m.end()
            if pos >= len(pdf_bytes):
                continue
            val = ""
            if pdf_bytes[pos : pos + 1] == b"(":
                val, _ = _extract_balanced_pdf_string(pdf_bytes, pos)
            elif pdf_bytes[pos : pos + 1] == b"<" and pdf_bytes[pos : pos + 2] != b"<<":
                end_hex = pdf_bytes.find(b">", pos + 1)
                if end_hex != -1:
                    val = _decode_pdf_hex_string(pdf_bytes[pos + 1 : end_hex])
            val = _WS_RE.sub(" ", val).strip()
            if val:
                info[key.decode("ascii")] = val
                break
    return info


def _extract_xmp_metadata(pdf_bytes: bytes) -> dict[str, str]:
    """Extract Dublin Core fields from an embedded XMP packet if present."""
    start = pdf_bytes.find(b"<x:xmpmeta")
    if start == -1:
        start = pdf_bytes.find(b"<rdf:RDF")
    if start == -1:
        return {}
    end = pdf_bytes.find(b"</x:xmpmeta>", start)
    if end == -1:
        end = pdf_bytes.find(b"</rdf:RDF>", start)
    if end == -1:
        return {}
    end_tag_len = 12 if b"</x:xmpmeta>" in pdf_bytes[end : end + 15] else 10
    xml_slice = pdf_bytes[start : end + end_tag_len]
    try:
        root = DefusedET.fromstring(xml_slice.decode("utf-8", errors="replace"))
    except Exception:
        return {}

    dc_ns = "{http://purl.org/dc/elements/1.1/}"
    out: dict[str, str] = {}
    title_el = root.find(f".//{dc_ns}title//*")
    if title_el is not None and title_el.text:
        out["title"] = _WS_RE.sub(" ", title_el.text).strip()
    creators = [
        _WS_RE.sub(" ", el.text).strip()
        for el in root.findall(f".//{dc_ns}creator//*")
        if el.text and el.text.strip()
    ]
    if creators:
        out["authors"] = "; ".join(creators)
    desc_el = root.find(f".//{dc_ns}description//*")
    if desc_el is not None and desc_el.text:
        out["abstract"] = _WS_RE.sub(" ", desc_el.text).strip()
    return out


def _extract_text_from_content_stream(stream_bytes: bytes) -> list[str]:
    """Parse PDF content stream operators (BT..ET, Tj, TJ, ', \") into text lines."""
    lines: list[str] = []
    bt_blocks = re.findall(rb"BT\b(.*?)\bET\b", stream_bytes, flags=re.DOTALL)
    blocks = bt_blocks if bt_blocks else [stream_bytes]

    for block in blocks:
        i = 0
        n = len(block)
        current_parts: list[str] = []
        while i < n:
            ch = block[i]
            if ch == 40:  # '('
                text, next_i = _extract_balanced_pdf_string(block, i)
                # Look ahead for Tj, ', or "
                tail = block[next_i : next_i + 12].lstrip()
                if tail.startswith((b"Tj", b"'", b'"')):
                    if text:
                        current_parts.append(text)
                    if tail.startswith((b"'", b'"')):
                        line = "".join(current_parts).strip()
                        if line:
                            lines.append(line)
                        current_parts = []
                i = next_i
                continue
            if ch == 91:  # '[' for TJ array
                end_br = block.find(b"]", i + 1)
                if end_br != -1:
                    tail = block[end_br + 1 : end_br + 12].lstrip()
                    if tail.startswith(b"TJ"):
                        arr = block[i + 1 : end_br]
                        j = 0
                        while j < len(arr):
                            if arr[j] == 40:
                                piece, j = _extract_balanced_pdf_string(arr, j)
                                if piece:
                                    current_parts.append(piece)
                            else:
                                # Large negative kerning implies space
                                m_kern = re.match(rb"\s*(-?\d+)", arr[j:])
                                if m_kern:
                                    try:
                                        if int(m_kern.group(1)) <= -150:
                                            current_parts.append(" ")
                                    except ValueError:
                                        pass
                                    j += m_kern.end()
                                else:
                                    j += 1
                        i = end_br + 1
                        continue
            # Line break positioning operators: Td, TD, T*, Tm
            if block[i : i + 2] in (b"Td", b"TD", b"T*", b"Tm"):
                prev_ok = i == 0 or block[i - 1] in (32, 9, 10, 13)
                nxt_ok = i + 2 >= n or block[i + 2] in (32, 9, 10, 13)
                if prev_ok and nxt_ok and current_parts:
                    line = _WS_RE.sub(" ", "".join(current_parts)).strip()
                    if line:
                        lines.append(line)
                    current_parts = []
                    i += 2
                    continue
            i += 1
        if current_parts:
            line = _WS_RE.sub(" ", "".join(current_parts)).strip()
            if line:
                lines.append(line)
    return lines


def extract_pdf_metadata_and_text(
    pdf_bytes: bytes,
    filename: str = "",
) -> dict[str, Any]:
    """Deterministically extract bibliographic metadata and readable text from PDF bytes."""
    validate_pdf_magic_bytes(pdf_bytes)

    info = _extract_pdf_info_dict(pdf_bytes)
    xmp = _extract_xmp_metadata(pdf_bytes)

    # Decompress /FlateDecode streams and extract raw content streams
    extracted_lines: list[str] = []
    stream_re = re.compile(rb"stream\r?\n(.*?)\r?\n?endstream", flags=re.DOTALL)
    total_decompressed = 0

    for m in stream_re.finditer(pdf_bytes):
        header_window = pdf_bytes[max(0, m.start() - 256) : m.start()]
        raw_stream = m.group(1)
        decoded_stream: bytes | None = None
        hit_cap = False
        if b"/FlateDecode" in header_window:
            remaining = MAX_PDF_STREAM_DECOMPRESSED - total_decompressed
            if remaining <= 0:
                break
            try:
                decomp = zlib.decompressobj()
                chunk = decomp.decompress(raw_stream, remaining)
                if decomp.unconsumed_tail:
                    hit_cap = True
                elif len(chunk) < remaining:
                    chunk = (chunk + decomp.flush())[:remaining]
                total_decompressed += len(chunk)
                if total_decompressed >= MAX_PDF_STREAM_DECOMPRESSED:
                    hit_cap = True
                decoded_stream = chunk
            except Exception:
                decoded_stream = None
        elif b"/Filter" not in header_window:
            decoded_stream = raw_stream

        if decoded_stream and (b"BT" in decoded_stream or b"Tj" in decoded_stream or b"TJ" in decoded_stream):
            extracted_lines.extend(_extract_text_from_content_stream(decoded_stream))

        if hit_cap:
            break

    # Deduplicate consecutive identical blank lines and join cleanly
    body_text = "\n".join(line for line in extracted_lines if line.strip()).strip()
    full_text_for_heuristics = "\n".join(
        part for part in (info.get("Subject", ""), body_text) if part
    )

    # Title resolution: PDF Info -> XMP -> first non-boilerplate text line -> filename
    title = info.get("Title") or xmp.get("title") or ""
    if not title and extracted_lines:
        for line in extracted_lines[:6]:
            cand = line.strip()
            if len(cand) >= 4 and not cand.lower().startswith(("arxiv:", "doi:", "http://", "https://")):
                title = cand
                break
    if not title and filename:
        stem = Path(filename).stem
        title = re.sub(r"[_\-]+", " ", stem).strip()
    if not title:
        title = "Imported PDF Paper"

    # Authors resolution
    authors = info.get("Author") or xmp.get("authors") or ""
    if not authors and extracted_lines:
        for line in extracted_lines[1:5]:
            if line.lower().startswith(("authors:", "by ")):
                authors = re.sub(r"^(?:authors:|by)\s*", "", line, flags=re.IGNORECASE).strip()
                break

    # Year resolution: PDF CreationDate (D:YYYY...) -> body text heuristic
    year = ""
    creation_date = info.get("CreationDate", "")
    m_cd = re.search(r"D:(\d{4})", creation_date)
    if m_cd:
        year = m_cd.group(1)
    if not year:
        m_yr = _YEAR_RE.search(full_text_for_heuristics[:1500])
        if m_yr:
            year = m_yr.group(1)

    # DOI / arXiv detection in metadata or text
    doi_uri = ""
    doi_match = normalize_doi(info.get("Subject", "")) or normalize_doi(full_text_for_heuristics[:3000])
    if doi_match:
        doi_uri = format_doi_uri(doi_match)
    else:
        arxiv_match = normalize_arxiv_id(full_text_for_heuristics[:3000])
        if arxiv_match:
            doi_uri = f"https://arxiv.org/abs/{arxiv_match}"

    # Abstract extraction: XMP -> Info /Subject -> "Abstract" section in text
    abstract = xmp.get("abstract") or ""
    if not abstract and info.get("Subject") and len(info["Subject"]) > 30:
        abstract = info["Subject"]
    if not abstract and body_text:
        m_abs = re.search(
            r"(?:^|\n)\s*Abstract[:.\s]*\n*(.+?)(?=\n\s*(?:1\.?\s+Introduction|Introduction|Keywords|Index Terms)\b|\Z)",
            body_text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if m_abs:
            abstract = _WS_RE.sub(" ", m_abs.group(1)).strip()[:2000]
        elif len(extracted_lines) > 1:
            # Take up to first 600 chars of extracted prose after title
            prose_lines = [ln for ln in extracted_lines[1:] if len(ln) > 25]
            if prose_lines:
                abstract = _WS_RE.sub(" ", " ".join(prose_lines[:4])).strip()[:600]

    paper_type = "preprint" if "arxiv.org" in doi_uri else "journal-article"

    if not body_text:
        body_text = f"# {title}\n\n" + (abstract or "_PDF uploaded (no embedded text stream detected)._")
    elif not body_text.lstrip().startswith("#"):
        body_text = f"# {title}\n\n{body_text}"

    return {
        "title": title,
        "authors": authors,
        "year": year,
        "venue": "arXiv preprint" if paper_type == "preprint" else "",
        "doi": doi_uri,
        "paper_type": paper_type,
        "abstract": abstract,
        "body": body_text,
    }


# ---------------------------------------------------------------------------
# Live Crossref / arXiv Lookup with Deterministic Fixture/Transport Injection
# ---------------------------------------------------------------------------


async def fetch_crossref_metadata(
    doi: str,
    *,
    http_client: httpx.AsyncClient | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    """Fetch bibliographic metadata from Crossref REST API for ``doi``."""
    api_base = (
        base_url
        or os.environ.get("SEMPKM_CROSSREF_API_URL", "").strip()
        or "https://api.crossref.org/works"
    ).rstrip("/")
    url = f"{api_base}/{quote(doi, safe='/')}"
    headers = {
        "Accept": "application/json",
        "User-Agent": f"SemPKM/{settings.app_version} (mailto:admin@sempkm.local)",
    }

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=TIMEOUT_FEDERATION, follow_redirects=True)
    try:
        resp = await client.get(url, headers=headers)
        if resp.status_code == 404:
            raise ValueError(f"DOI not found on Crossref: {doi}")
        resp.raise_for_status()
        data = resp.json()
        return parse_crossref_message(data, doi=doi)
    finally:
        if owns_client:
            await client.aclose()


async def fetch_arxiv_metadata(
    arxiv_id: str,
    *,
    http_client: httpx.AsyncClient | None = None,
    base_url: str | None = None,
) -> dict[str, Any]:
    """Fetch paper metadata from the arXiv Export Atom API for ``arxiv_id``."""
    api_base = (
        base_url
        or os.environ.get("SEMPKM_ARXIV_API_URL", "").strip()
        or "https://export.arxiv.org/api/query"
    )
    headers = {
        "Accept": "application/atom+xml,application/xml",
        "User-Agent": f"SemPKM/{settings.app_version} (mailto:admin@sempkm.local)",
    }

    owns_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=TIMEOUT_FEDERATION, follow_redirects=True)
    try:
        resp = await client.get(api_base, params={"id_list": arxiv_id}, headers=headers)
        resp.raise_for_status()
        return parse_arxiv_atom(resp.text, arxiv_id=arxiv_id)
    finally:
        if owns_client:
            await client.aclose()


def _parse_fixture_payload(
    fixture_payload: Any,
    kind: str,
    identifier: str,
) -> dict[str, Any]:
    """Parse an explicitly injected Crossref JSON or arXiv Atom XML fixture."""
    if isinstance(fixture_payload, dict):
        if "message" in fixture_payload or "title" in fixture_payload and isinstance(fixture_payload.get("title"), list):
            return parse_crossref_message(fixture_payload, doi=identifier if kind == "doi" else None)
        return {
            "title": str(fixture_payload.get("title") or "Untitled Paper").strip(),
            "authors": str(fixture_payload.get("authors") or "").strip(),
            "year": str(fixture_payload.get("year") or "").strip(),
            "venue": str(fixture_payload.get("venue") or "").strip(),
            "doi": format_doi_uri(str(fixture_payload.get("doi") or identifier)),
            "paper_type": str(fixture_payload.get("paper_type") or ("preprint" if kind == "arxiv" else "journal-article")),
            "abstract": str(fixture_payload.get("abstract") or "").strip(),
            "body": str(fixture_payload.get("body") or "").strip(),
        }
    if isinstance(fixture_payload, str):
        stripped = fixture_payload.strip()
        if stripped.startswith("<"):
            return parse_arxiv_atom(stripped, arxiv_id=identifier if kind == "arxiv" else None)
        parsed = json.loads(stripped)
        if not isinstance(parsed, dict):
            raise ValueError("Fixture JSON payload must be an object")
        return _parse_fixture_payload(parsed, kind, identifier)
    raise ValueError("Unsupported fixture payload type")


# ---------------------------------------------------------------------------
# SPARQL Helpers for Paper Reader
# ---------------------------------------------------------------------------


def _build_paper_reader_sparql(paper_iri: str) -> str:
    paper_ref = safe_iri(paper_iri)
    return f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX res: <{RES_NS}>

SELECT ?p ?o WHERE {{
  GRAPH ?g {{
    {paper_ref} ?p ?o .
  }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
}}"""


def _build_paper_claims_sparql(paper_iri: str) -> str:
    paper_ref = safe_iri(paper_iri)
    return f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX res: <{RES_NS}>

SELECT DISTINCT ?claim ?statement ?confidence ?rationale ?created WHERE {{
  {{
    GRAPH ?g1 {{ ?claim <{RES_EXTRACTED_FROM}> {paper_ref} . }}
    FILTER(?g1 IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
  UNION
  {{
    GRAPH ?g2 {{ {paper_ref} <{RES_HAS_CLAIM}> ?claim . }}
    FILTER(?g2 IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim <{RES_STATEMENT}> ?statement . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim <{RES_CONFIDENCE}> ?confidence . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim <{RES_RATIONALE}> ?rationale . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim dcterms:created ?created . }} }}
}}
ORDER BY DESC(?created) ?claim"""


def _build_paper_evidence_sparql(paper_iri: str, claim_iris: list[str]) -> str:
    paper_ref = safe_iri(paper_iri)
    claim_values = " ".join(safe_iri(c) for c in claim_iris if _validate_iri(c))
    if claim_values:
        claim_block = f"""
  {{
    VALUES ?claim {{ {claim_values} }}
    {{
      GRAPH ?ge1 {{ ?evidence <{RES_SUPPORTS}> ?claim . }}
      BIND("supports" AS ?polarity)
      FILTER(?ge1 IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
    }}
    UNION
    {{
      GRAPH ?ge2 {{ ?claim <{RES_SUPPORTED_BY}> ?evidence . }}
      BIND("supports" AS ?polarity)
      FILTER(?ge2 IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
    }}
    UNION
    {{
      GRAPH ?ge3 {{ ?evidence <{RES_REFUTES}> ?claim . }}
      BIND("refutes" AS ?polarity)
      FILTER(?ge3 IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
    }}
    UNION
    {{
      GRAPH ?ge4 {{ ?claim <{RES_REFUTED_BY}> ?evidence . }}
      BIND("refutes" AS ?polarity)
      FILTER(?ge4 IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
    }}
  }}
  UNION"""
    else:
        claim_block = ""

    return f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX res: <{RES_NS}>

SELECT DISTINCT ?evidence ?claim ?polarity ?description ?evidenceType ?source ?methodology ?strength ?created WHERE {{
  {claim_block}
  {{
    GRAPH ?ge5 {{ ?evidence <{RES_FROM_PAPER}> {paper_ref} . }}
    FILTER(?ge5 IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
    OPTIONAL {{
      GRAPH ?ge6 {{ ?evidence <{RES_SUPPORTS}> ?sClaim . }}
      FILTER(?ge6 IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
    }}
    OPTIONAL {{
      GRAPH ?ge7 {{ ?evidence <{RES_REFUTES}> ?rClaim . }}
      FILTER(?ge7 IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
    }}
    BIND(COALESCE(?sClaim, ?rClaim) AS ?claim)
    BIND(IF(BOUND(?sClaim), "supports", IF(BOUND(?rClaim), "refutes", "unlinked")) AS ?polarity)
  }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?evidence <{RES_DESCRIPTION}> ?description . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?evidence <{RES_EVIDENCE_TYPE}> ?evidenceType . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?evidence <{RES_SOURCE}> ?source . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?evidence <{RES_METHODOLOGY}> ?methodology . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?evidence <{RES_STRENGTH}> ?strength . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?evidence dcterms:created ?created . }} }}
}}
ORDER BY DESC(?created) ?evidence"""


async def load_paper_reader_context(
    *,
    paper_iri: str,
    client: TriplestoreClient,
    label_service: LabelService,
    pdf_dir: Path | None = None,
) -> dict[str, Any]:
    """Load paper metadata, body, PDF status, claims, and evidence for the Paper Reader."""
    props_res = await client.query(_build_paper_reader_sparql(paper_iri))
    prop_bindings = props_res.get("results", {}).get("bindings", [])

    props: dict[str, list[str]] = {}
    for b in prop_bindings:
        p = b.get("p", {}).get("value", "")
        o = b.get("o", {}).get("value", "")
        if p:
            props.setdefault(p, [])
            if o not in props[p]:
                props[p].append(o)

    def _first(pred: str, default: str = "") -> str:
        vals = props.get(pred, [])
        return vals[0] if vals else default

    title = _first(RES_TITLE) or _first(DCTERMS_TITLE)
    if not title:
        resolved = await label_service.resolve_batch([paper_iri])
        title = resolved.get(paper_iri, paper_iri)

    paper = {
        "iri": paper_iri,
        "title": title,
        "authors": _first(RES_AUTHORS),
        "year": _first(RES_YEAR),
        "venue": _first(RES_VENUE),
        "doi": _first(RES_DOI),
        "paper_type": _first(RES_PAPER_TYPE),
        "abstract": _first(RES_ABSTRACT),
        "body": _first(SEMPKM_BODY),
        "created": _first(DCTERMS_CREATED),
        "has_pdf": get_pdf_path_for_paper(paper_iri, pdf_dir=pdf_dir) is not None,
        "pdf_url": f"/browser/research/paper/pdf?iri={quote(paper_iri, safe='')}",
    }

    claims_res = await client.query(_build_paper_claims_sparql(paper_iri))
    claims_map: dict[str, dict[str, Any]] = {}
    for b in claims_res.get("results", {}).get("bindings", []):
        c_iri = b.get("claim", {}).get("value", "")
        if not c_iri or c_iri in claims_map:
            continue
        claims_map[c_iri] = {
            "iri": c_iri,
            "statement": b.get("statement", {}).get("value", "") or c_iri,
            "confidence": b.get("confidence", {}).get("value", "") or "speculative",
            "rationale": b.get("rationale", {}).get("value", ""),
            "created": b.get("created", {}).get("value", ""),
            "supports": [],
            "refutes": [],
        }

    ev_res = await client.query(_build_paper_evidence_sparql(paper_iri, list(claims_map.keys())))
    orphan_evidence: list[dict[str, Any]] = []
    seen_ev_claim: set[tuple[str, str, str]] = set()
    for b in ev_res.get("results", {}).get("bindings", []):
        ev_iri = b.get("evidence", {}).get("value", "")
        c_iri = b.get("claim", {}).get("value", "")
        polarity = b.get("polarity", {}).get("value", "unlinked")
        if not ev_iri:
            continue
        key = (ev_iri, c_iri, polarity)
        if key in seen_ev_claim:
            continue
        seen_ev_claim.add(key)
        ev_item = {
            "iri": ev_iri,
            "claim_iri": c_iri,
            "polarity": polarity,
            "description": b.get("description", {}).get("value", "") or ev_iri,
            "evidence_type": b.get("evidenceType", {}).get("value", ""),
            "source": b.get("source", {}).get("value", ""),
            "methodology": b.get("methodology", {}).get("value", ""),
            "strength": b.get("strength", {}).get("value", ""),
            "created": b.get("created", {}).get("value", ""),
        }
        if c_iri in claims_map and polarity in ("supports", "refutes"):
            claims_map[c_iri][polarity].append(ev_item)
        elif polarity == "unlinked":
            orphan_evidence.append(ev_item)

    claims = list(claims_map.values())
    total_evidence = sum(len(c["supports"]) + len(c["refutes"]) for c in claims) + len(orphan_evidence)

    annotations: list[dict[str, Any]] = []
    try:
        from app.hypothesis.service import HypothesisSyncService, normalize_match_keys

        hyp_svc = HypothesisSyncService(
            client=client,
            label_service=label_service,
            shapes_service=None,  # type: ignore[arg-type]
            validation_queue=None,  # type: ignore[arg-type]
        )
        all_anns = await hyp_svc.list_annotations()
        paper_keys = {f"iri:{paper_iri}"}
        if paper.get("doi"):
            paper_keys.update(normalize_match_keys(paper["doi"]))
        for ann in all_anns:
            if paper_iri in (ann.get("linked_resources") or []):
                annotations.append(ann)
                continue
            if paper_keys & normalize_match_keys(ann.get("target_uri")):
                annotations.append(ann)
    except Exception:
        logger.debug("Could not load Hypothes.is annotations for paper %s", paper_iri, exc_info=True)

    return {
        "paper": paper,
        "claims": claims,
        "orphan_evidence": orphan_evidence,
        "total_claims": len(claims),
        "total_evidence": total_evidence,
        "annotations": annotations,
        "total_annotations": len(annotations),
    }


# ---------------------------------------------------------------------------
# Routes: Paper Auto-Import (Modal, Preview, Commit, PDF Serve)
# ---------------------------------------------------------------------------


@research_router.get("/import", response_class=HTMLResponse)
async def research_import_modal(
    request: Request,
    user: User = Depends(get_current_user),
    shapes_service: ShapesService = Depends(get_shapes_service),
) -> HTMLResponse:
    """Render the Import Paper (DOI / arXiv / PDF) native ``<dialog>`` modal."""
    templates = request.app.state.templates
    paper_shape = None
    try:
        paper_shape = await shapes_service.get_form_for_type(RES_PAPER)
    except Exception:
        logger.debug("Could not check Paper shape availability", exc_info=True)

    return templates.TemplateResponse(
        request,
        "browser/partials/research_import_modal.html",
        {
            "request": request,
            "user": user,
            "research_installed": paper_shape is not None,
            "paper_types": sorted(ALLOWED_PAPER_TYPES),
        },
    )


@research_router.post("/import/preview")
async def preview_paper_import(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
) -> JSONResponse:
    """Fetch Crossref/arXiv metadata or extract PDF metadata/text for preview."""
    content_type = request.headers.get("content-type", "").lower()
    source_type = "auto"
    identifier = ""
    fixture_payload: Any = None
    pdf_bytes: bytes | None = None
    filename = ""

    if "multipart/form-data" in content_type:
        form = await request.form()
        source_type = str(form.get("source_type") or "auto")
        identifier = str(form.get("identifier") or "").strip()
        raw_fixture = form.get("fixture_payload")
        if raw_fixture:
            fixture_payload = str(raw_fixture)
        upload = form.get("pdf_file")
        if upload is not None and hasattr(upload, "read"):
            filename = getattr(upload, "filename", "") or ""
            pdf_bytes = await upload.read()
            if not pdf_bytes:
                pdf_bytes = None
    else:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc
        if not isinstance(body, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object")
        source_type = str(body.get("source_type") or "auto")
        identifier = str(body.get("identifier") or "").strip()
        fixture_payload = body.get("fixture_payload")

    # 1. PDF Upload path
    if pdf_bytes is not None or source_type == "pdf":
        if pdf_bytes is None:
            raise HTTPException(status_code=400, detail="Please choose a PDF file to extract metadata from.")
        if len(pdf_bytes) > MAX_PDF_BYTES:
            raise HTTPException(status_code=400, detail="PDF file exceeds 25 MB limit.")
        try:
            meta = extract_pdf_metadata_and_text(pdf_bytes, filename=filename)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        token = stage_pdf_bytes(pdf_bytes)
        meta["pdf_token"] = token
        return JSONResponse(
            content={
                "ok": True,
                "source_kind": "pdf",
                "identifier": filename or "uploaded.pdf",
                "metadata": meta,
                "warnings": [],
            },
            status_code=200,
        )

    # 2. DOI / arXiv lookup (or explicit fixture injection)
    if not identifier and fixture_payload is None:
        raise HTTPException(status_code=400, detail="Enter a DOI, arXiv ID/URL, or upload a PDF file.")

    if fixture_payload is not None:
        kind = "arxiv" if source_type == "arxiv" or normalize_arxiv_id(identifier) else "doi"
        try:
            meta = _parse_fixture_payload(fixture_payload, kind, identifier)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid fixture payload: {exc}") from exc
        return JSONResponse(
            content={
                "ok": True,
                "source_kind": kind,
                "identifier": identifier or meta.get("doi", ""),
                "metadata": meta,
                "warnings": [],
            },
            status_code=200,
        )

    kind, norm_id = detect_identifier_kind(identifier, source_type=source_type)

    # Check optional app.state fixture registry for deterministic tests
    app_fixtures = getattr(request.app.state, "research_fixtures", None)
    if isinstance(app_fixtures, dict) and norm_id in app_fixtures:
        meta = _parse_fixture_payload(app_fixtures[norm_id], kind, norm_id)
        return JSONResponse(
            content={
                "ok": True,
                "source_kind": kind,
                "identifier": norm_id,
                "metadata": meta,
                "warnings": [],
            },
            status_code=200,
        )

    http_client = getattr(request.app.state, "research_http_client", None)
    try:
        if kind == "doi":
            meta = await fetch_crossref_metadata(norm_id, http_client=http_client)
        else:
            meta = await fetch_arxiv_metadata(norm_id, http_client=http_client)
        return JSONResponse(
            content={
                "ok": True,
                "source_kind": kind,
                "identifier": norm_id,
                "metadata": meta,
                "warnings": [],
            },
            status_code=200,
        )
    except ValueError as exc:
        return JSONResponse(
            content={
                "ok": False,
                "offline_fallback": True,
                "source_kind": kind,
                "identifier": norm_id,
                "error": str(exc),
                "metadata": {
                    "title": "",
                    "authors": "",
                    "year": "",
                    "venue": "arXiv preprint" if kind == "arxiv" else "",
                    "doi": format_doi_uri(norm_id),
                    "paper_type": "preprint" if kind == "arxiv" else "journal-article",
                    "abstract": "",
                    "body": "",
                },
            },
            status_code=200,
        )
    except Exception as exc:
        logger.info("Research metadata lookup unreachable for %s (%s): %s", norm_id, kind, exc)
        return JSONResponse(
            content={
                "ok": False,
                "offline_fallback": True,
                "source_kind": kind,
                "identifier": norm_id,
                "error": f"Could not reach {'Crossref' if kind == 'doi' else 'arXiv'} ({exc}). Enter or adjust metadata manually below.",
                "metadata": {
                    "title": "",
                    "authors": "",
                    "year": "",
                    "venue": "arXiv preprint" if kind == "arxiv" else "",
                    "doi": format_doi_uri(norm_id),
                    "paper_type": "preprint" if kind == "arxiv" else "journal-article",
                    "abstract": "",
                    "body": "",
                },
            },
            status_code=200,
        )


@research_router.post("/import")
async def create_paper_from_import(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    shapes_service: ShapesService = Depends(get_shapes_service),
) -> JSONResponse:
    """Create an event-sourced ``res:Paper`` object from imported bibliographic metadata."""
    content_type = request.headers.get("content-type", "").lower()
    pdf_token = ""
    if "multipart/form-data" in content_type:
        form = await request.form()
        data = {k: str(v) for k, v in form.items() if isinstance(v, str)}
        upload = form.get("pdf_file")
        if upload is not None and hasattr(upload, "read"):
            raw_pdf = await upload.read()
            if raw_pdf:
                if len(raw_pdf) > MAX_PDF_BYTES:
                    raise HTTPException(status_code=400, detail="PDF file exceeds 25 MB limit.")
                try:
                    validate_pdf_magic_bytes(raw_pdf)
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
                pdf_token = stage_pdf_bytes(raw_pdf)
        pdf_token = pdf_token or str(data.get("pdf_token") or "").strip()
    else:
        try:
            data = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object")
        pdf_token = str(data.get("pdf_token") or "").strip()

    title = str(data.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Paper title is required")

    authors = str(data.get("authors") or "").strip()
    year = str(data.get("year") or "").strip()
    venue = str(data.get("venue") or "").strip()
    raw_doi = str(data.get("doi") or "").strip()
    doi_uri = format_doi_uri(raw_doi) if raw_doi else ""
    paper_type = str(data.get("paper_type") or "journal-article").strip()
    if paper_type not in ALLOWED_PAPER_TYPES:
        paper_type = "other"
    abstract = str(data.get("abstract") or "").strip()
    body = str(data.get("body") or "").strip()

    today_iso = datetime.now(timezone.utc).date().isoformat()
    props: dict[str, Any] = {
        RES_TITLE: title,
        DCTERMS_CREATED: today_iso,
        RES_PAPER_TYPE: paper_type,
    }
    if authors:
        props[RES_AUTHORS] = authors
    if year and re.fullmatch(r"\d{4}", year):
        props[RES_YEAR] = year
    if venue:
        props[RES_VENUE] = venue
    if doi_uri:
        props[RES_DOI] = doi_uri
    if abstract:
        props[RES_ABSTRACT] = abstract

    ns = settings.base_namespace
    batch_types: dict[str, list[str] | str] = {}
    create_cmd = ObjectCreateCommand(
        command="object.create",
        params=ObjectCreateParams(
            type=RES_PAPER,
            properties=props,
        ),
    )
    create_op = await dispatch(
        create_cmd,
        ns,
        client=client,
        shapes_service=shapes_service,
        batch_types=batch_types,
    )
    minted_iri = create_op.affected_iris[0]
    operations: list[Operation] = [create_op]

    if body:
        body_cmd = BodySetCommand(
            command="body.set",
            params=BodySetParams(
                iri=minted_iri,
                body=body,
                predicate=SEMPKM_BODY,
            ),
        )
        body_op = await dispatch(body_cmd, ns, client=client)
        operations.append(body_op)

    event_store = EventStore(client)
    user_iri = URIRef(f"urn:sempkm:user:{user.id}")
    event_result = await event_store.commit(
        operations,
        performed_by=user_iri,
        performed_by_role=user.role,
    )
    label_service.invalidate(event_result.affected_iris)

    await validation_queue.enqueue(
        event_iri=str(event_result.event_iri),
        timestamp=event_result.timestamp,
    )

    has_pdf = False
    if pdf_token:
        has_pdf = bind_pdf_to_paper(minted_iri, pdf_token)

    return JSONResponse(
        content={
            "iri": minted_iri,
            "title": title,
            "doi": doi_uri,
            "hasPdf": has_pdf,
            "eventIri": str(event_result.event_iri),
        },
        status_code=201,
    )


@research_router.get("/paper/pdf")
async def serve_paper_pdf(
    iri: str = Query(...),
    user: User = Depends(get_current_user),
) -> Response:
    """Serve the uploaded PDF file associated with a ``res:Paper`` IRI."""
    decoded_iri = unquote(iri)
    if not _validate_iri(decoded_iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")
    pdf_path = get_pdf_path_for_paper(decoded_iri)
    if pdf_path is None:
        raise HTTPException(status_code=404, detail="No PDF file attached to this paper")
    return Response(
        content=pdf_path.read_bytes(),
        media_type="application/pdf",
        headers={"Content-Disposition": 'inline; filename="paper.pdf"'},
    )


# ---------------------------------------------------------------------------
# Routes: Split-Pane Paper Reader & Claim / Evidence Extraction
# ---------------------------------------------------------------------------


@research_router.get("/reader", response_class=HTMLResponse)
async def paper_reader_view(
    request: Request,
    iri: str = Query(...),
    safe_id: str = Query(default=""),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
) -> HTMLResponse:
    """Render the Split-Pane Paper Reader partial for a ``res:Paper`` object."""
    decoded_iri = unquote(iri)
    if not _validate_iri(decoded_iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    templates = request.app.state.templates
    ctx = await load_paper_reader_context(
        paper_iri=decoded_iri,
        client=client,
        label_service=label_service,
    )
    computed_safe_id = safe_id or quote(decoded_iri, safe="").replace("%", "_")
    return templates.TemplateResponse(
        request,
        "browser/partials/research_paper_reader.html",
        {
            "request": request,
            "user": user,
            "safe_id": computed_safe_id,
            "confidence_levels": ["supported", "established", "contested", "speculative", "refuted"],
            "evidence_types": ["quote", "empirical-data", "statistical-finding", "case-study", "expert-opinion", "logical-argument", "observation"],
            "strength_levels": ["strong", "moderate", "weak", "anecdotal", "preliminary"],
            **ctx,
        },
    )


@research_router.get("/paper-panel", response_class=HTMLResponse)
async def paper_claims_panel(
    request: Request,
    iri: str = Query(...),
    safe_id: str = Query(default=""),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
) -> HTMLResponse:
    """Render the Claims & Evidence list partial for a ``res:Paper`` object."""
    decoded_iri = unquote(iri)
    if not _validate_iri(decoded_iri):
        raise HTTPException(status_code=400, detail="Invalid IRI")

    templates = request.app.state.templates
    ctx = await load_paper_reader_context(
        paper_iri=decoded_iri,
        client=client,
        label_service=label_service,
    )
    computed_safe_id = safe_id or quote(decoded_iri, safe="").replace("%", "_")
    return templates.TemplateResponse(
        request,
        "browser/partials/research_claims_panel.html",
        {
            "request": request,
            "user": user,
            "safe_id": computed_safe_id,
            **ctx,
        },
    )


@research_router.post("/claims")
async def create_claim_from_reader(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    shapes_service: ShapesService = Depends(get_shapes_service),
) -> JSONResponse:
    """Create a ``res:Claim`` (and optional linked ``res:Evidence``) from the Paper Reader."""
    try:
        data = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object")

    paper_iri = unquote(str(data.get("paper_iri") or "").strip())
    if not _validate_iri(paper_iri):
        raise HTTPException(status_code=400, detail="Valid paper_iri is required")

    statement = str(data.get("statement") or "").strip()
    if not statement:
        raise HTTPException(status_code=400, detail="Claim statement is required")

    confidence = str(data.get("confidence") or "supported").strip().lower()
    if confidence not in ALLOWED_CONFIDENCE_LEVELS:
        raise HTTPException(status_code=400, detail=f"Invalid confidence level: {confidence}")

    rationale = str(data.get("rationale") or "").strip()
    today_iso = datetime.now(timezone.utc).date().isoformat()

    claim_props: dict[str, Any] = {
        RES_STATEMENT: statement,
        RES_CONFIDENCE: confidence,
        RES_EXTRACTED_FROM: paper_iri,
        DCTERMS_CREATED: today_iso,
    }
    if rationale:
        claim_props[RES_RATIONALE] = rationale

    ns = settings.base_namespace
    batch_types: dict[str, list[str] | str] = {}

    claim_cmd = ObjectCreateCommand(
        command="object.create",
        params=ObjectCreateParams(
            type=RES_CLAIM,
            properties=claim_props,
        ),
    )
    claim_op = await dispatch(
        claim_cmd,
        ns,
        client=client,
        shapes_service=shapes_service,
        batch_types=batch_types,
    )
    claim_iri = claim_op.affected_iris[0]
    operations: list[Operation] = [claim_op]

    # Optional inline evidence creation linked to both Claim and Paper
    ev_desc = str(data.get("evidence_description") or "").strip()
    ev_quote = str(data.get("evidence_quote") or "").strip()
    ev_polarity = str(data.get("evidence_polarity") or "supports").strip().lower()
    evidence_iri: str | None = None

    if ev_desc or ev_quote:
        if ev_polarity not in ("supports", "refutes"):
            raise HTTPException(status_code=400, detail="evidence_polarity must be 'supports' or 'refutes'")
        ev_type = str(data.get("evidence_type") or "quote").strip()
        if ev_type not in ALLOWED_EVIDENCE_TYPES:
            ev_type = "quote"
        ev_strength = str(data.get("evidence_strength") or "moderate").strip()
        if ev_strength not in ALLOWED_STRENGTH_LEVELS:
            ev_strength = "moderate"

        link_pred = RES_SUPPORTS if ev_polarity == "supports" else RES_REFUTES
        ev_props: dict[str, Any] = {
            RES_DESCRIPTION: ev_desc or f'Excerpt: "{ev_quote}"',
            RES_EVIDENCE_TYPE: ev_type,
            RES_STRENGTH: ev_strength,
            RES_FROM_PAPER: paper_iri,
            link_pred: claim_iri,
            DCTERMS_CREATED: today_iso,
        }
        if ev_quote:
            ev_props[RES_SOURCE] = ev_quote

        ev_cmd = ObjectCreateCommand(
            command="object.create",
            params=ObjectCreateParams(
                type=RES_EVIDENCE,
                properties=ev_props,
            ),
        )
        ev_op = await dispatch(
            ev_cmd,
            ns,
            client=client,
            shapes_service=shapes_service,
            batch_types=batch_types,
        )
        evidence_iri = ev_op.affected_iris[0]
        operations.append(ev_op)

    event_store = EventStore(client)
    user_iri = URIRef(f"urn:sempkm:user:{user.id}")
    event_result = await event_store.commit(
        operations,
        performed_by=user_iri,
        performed_by_role=user.role,
    )
    label_service.invalidate(event_result.affected_iris)

    await validation_queue.enqueue(
        event_iri=str(event_result.event_iri),
        timestamp=event_result.timestamp,
    )

    return JSONResponse(
        content={
            "claimIri": claim_iri,
            "evidenceIri": evidence_iri,
            "paperIri": paper_iri,
            "statement": statement,
            "confidence": confidence,
            "eventIri": str(event_result.event_iri),
        },
        status_code=201,
    )


@research_router.post("/evidence")
async def create_evidence_from_reader(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    shapes_service: ShapesService = Depends(get_shapes_service),
) -> JSONResponse:
    """Create a ``res:Evidence`` linking to a ``res:Claim`` (supports/refutes) and ``res:Paper``."""
    try:
        data = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc
    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Request body must be a JSON object")

    paper_iri = unquote(str(data.get("paper_iri") or "").strip())
    claim_iri = unquote(str(data.get("claim_iri") or "").strip())
    if not _validate_iri(paper_iri):
        raise HTTPException(status_code=400, detail="Valid paper_iri is required")
    if not _validate_iri(claim_iri):
        raise HTTPException(status_code=400, detail="Valid claim_iri is required")

    polarity = str(data.get("polarity") or "supports").strip().lower()
    if polarity not in ("supports", "refutes"):
        raise HTTPException(status_code=400, detail="polarity must be 'supports' or 'refutes'")

    description = str(data.get("description") or "").strip()
    source = str(data.get("source") or "").strip()
    if not description:
        raise HTTPException(status_code=400, detail="Evidence description is required")

    evidence_type = str(data.get("evidence_type") or "quote").strip()
    if evidence_type not in ALLOWED_EVIDENCE_TYPES:
        evidence_type = "quote"

    strength = str(data.get("strength") or "moderate").strip()
    if strength not in ALLOWED_STRENGTH_LEVELS:
        strength = "moderate"

    methodology = str(data.get("methodology") or "").strip()
    today_iso = datetime.now(timezone.utc).date().isoformat()

    link_pred = RES_SUPPORTS if polarity == "supports" else RES_REFUTES
    ev_props: dict[str, Any] = {
        RES_DESCRIPTION: description,
        RES_EVIDENCE_TYPE: evidence_type,
        RES_STRENGTH: strength,
        RES_FROM_PAPER: paper_iri,
        link_pred: claim_iri,
        DCTERMS_CREATED: today_iso,
    }
    if source:
        ev_props[RES_SOURCE] = source
    if methodology:
        ev_props[RES_METHODOLOGY] = methodology

    ns = settings.base_namespace
    batch_types: dict[str, list[str] | str] = {}
    ev_cmd = ObjectCreateCommand(
        command="object.create",
        params=ObjectCreateParams(
            type=RES_EVIDENCE,
            properties=ev_props,
        ),
    )
    ev_op = await dispatch(
        ev_cmd,
        ns,
        client=client,
        shapes_service=shapes_service,
        batch_types=batch_types,
    )
    evidence_iri = ev_op.affected_iris[0]

    event_store = EventStore(client)
    user_iri = URIRef(f"urn:sempkm:user:{user.id}")
    event_result = await event_store.commit(
        [ev_op],
        performed_by=user_iri,
        performed_by_role=user.role,
    )
    label_service.invalidate(event_result.affected_iris)

    await validation_queue.enqueue(
        event_iri=str(event_result.event_iri),
        timestamp=event_result.timestamp,
    )

    return JSONResponse(
        content={
            "evidenceIri": evidence_iri,
            "claimIri": claim_iri,
            "paperIri": paper_iri,
            "polarity": polarity,
            "eventIri": str(event_result.event_iri),
        },
        status_code=201,
    )
