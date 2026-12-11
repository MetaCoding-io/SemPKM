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

import csv
import fcntl
import hashlib
import io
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
from rdflib import Dataset, Literal, URIRef
from rdflib.namespace import RDF, XSD

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.commands.dispatcher import dispatch
from app.commands.schemas import (
    BodySetCommand,
    BodySetParams,
    ObjectCreateCommand,
    ObjectCreateParams,
    ObjectPatchCommand,
    ObjectPatchParams,
    ObjectUpsertCommand,
    ObjectUpsertParams,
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
RES_AUTHOR = f"{RES_NS}Author"
RES_AUTHOR_NAME = f"{RES_NS}authorName"
RES_ORCID = f"{RES_NS}orcid"
RES_AFFILIATION = f"{RES_NS}affiliation"
RES_AUTHORED_BY = f"{RES_NS}authoredBy"
RES_AUTHORED = f"{RES_NS}authored"
RES_CITATION_KEY = f"{RES_NS}citationKey"
RES_BIBTEX_TYPE = f"{RES_NS}bibtexType"
RES_CITES = f"{RES_NS}cites"
RES_CITED_BY = f"{RES_NS}citedBy"
RES_RESEARCH_QUESTION = f"{RES_NS}ResearchQuestion"
RES_QUESTION = f"{RES_NS}question"
RES_STATUS = f"{RES_NS}status"
RES_CONTEXT = f"{RES_NS}context"
RES_SIGNIFICANCE = f"{RES_NS}significance"
RES_ARGUMENT = f"{RES_NS}Argument"
RES_THESIS = f"{RES_NS}thesis"
RES_ARGUMENT_TYPE = f"{RES_NS}argumentType"
RES_SUMMARY = f"{RES_NS}summary"
RES_ADDRESSES = f"{RES_NS}addresses"
RES_HAS_ARGUMENT = f"{RES_NS}hasArgument"
RES_USES_CLAIM = f"{RES_NS}usesClaim"
RES_ADDRESSED_BY = f"{RES_NS}addressedBy"
RES_USES_EVIDENCE = f"{RES_NS}usesEvidence"
RES_ADDRESSES_QUESTION = f"{RES_NS}addressesQuestion"
RES_CORROBORATES = f"{RES_NS}corroborates"
RES_CONTRADICTS = f"{RES_NS}contradicts"
RES_ANNOTATED_RESOURCE = f"{RES_NS}annotatedResource"
RES_PROMOTED_CLAIM = f"{RES_NS}promotedClaim"
RES_PROMOTED_EVIDENCE = f"{RES_NS}promotedEvidence"

DCTERMS_CREATED = "http://purl.org/dc/terms/created"
DCTERMS_TITLE = "http://purl.org/dc/terms/title"
DCTERMS_IDENTIFIER = "http://purl.org/dc/terms/identifier"
DCTERMS_CREATOR = "http://purl.org/dc/terms/creator"
CITO_CITES = "http://purl.org/spar/cito/cites"
OA_ANNOTATION = "http://www.w3.org/ns/oa#Annotation"
BPKM_NOTE = "urn:sempkm:model:basic-pkm:Note"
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


# ===========================================================================
# Academic Workspace v3 (GH #150):
# - BibTeX / CSL-JSON / Zotero Import & Export + ORCID normalization + Dedup
# - Nanopublication Export (TriG / JSON-LD)
# - Literature Matrix (Papers x RQs/Claims/Methodology/Strength + Gap Highlighting)
# - Citation Network & Learning Metrics
# - Draft-from-Graph Pipeline (Markdown / LaTeX / Quarto)
# ===========================================================================

_ORCID_RE = re.compile(
    r"(?:https?://orcid\.org/|orcid:\s*)?(\d{4}-\d{4}-\d{4}-\d{3}[\dX])",
    re.IGNORECASE,
)

_BIBTEX_TYPE_MAP = {
    "article": "journal-article",
    "inproceedings": "conference-paper",
    "conference": "conference-paper",
    "proceedings": "conference-paper",
    "incollection": "book-chapter",
    "inbook": "book-chapter",
    "book": "book-chapter",
    "phdthesis": "thesis",
    "mastersthesis": "thesis",
    "thesis": "thesis",
    "techreport": "report",
    "report": "report",
    "unpublished": "preprint",
    "misc": "other",
}

_CSL_TYPE_MAP = {
    "article-journal": "journal-article",
    "paper-conference": "conference-paper",
    "chapter": "book-chapter",
    "book": "book-chapter",
    "thesis": "thesis",
    "report": "report",
    "manuscript": "preprint",
    "article": "preprint",
}

_ZOTERO_TYPE_MAP = {
    "journalarticle": "journal-article",
    "conferencepaper": "conference-paper",
    "booksection": "book-chapter",
    "book": "book-chapter",
    "thesis": "thesis",
    "report": "report",
    "preprint": "preprint",
    "manuscript": "preprint",
}


def normalize_orcid(raw: str | None) -> str | None:
    """Normalize an ORCID ID or URL into canonical ``orcid:XXXX-XXXX-XXXX-XXXX`` URI."""
    if not raw:
        return None
    text = str(raw).strip()
    m = _ORCID_RE.search(text)
    if not m:
        return None
    return f"orcid:{m.group(1).upper()}"


def _make_citation_key(
    *,
    explicit_key: str = "",
    authors: str = "",
    year: str = "",
    title: str = "",
) -> str:
    """Return a clean BibTeX/Quarto-safe citation key."""
    clean_explicit = re.sub(r"[^A-Za-z0-9_:-]+", "", str(explicit_key or "").strip())
    if clean_explicit:
        return clean_explicit
    first_author = "ref"
    if authors:
        head = re.split(r"[;,]", authors)[0].strip()
        surname = head.split(",")[0].strip() if "," in head else head.split()[-1]
        clean_sur = re.sub(r"[^A-Za-z0-9]+", "", surname).lower()
        if clean_sur:
            first_author = clean_sur
    yr = re.sub(r"[^0-9]+", "", str(year or ""))[:4] or "nd"
    words = [
        re.sub(r"[^A-Za-z0-9]+", "", w).lower()
        for w in str(title or "").split()
    ]
    stop = {"a", "an", "the", "of", "on", "in", "for", "and", "to", "with"}
    topic = next((w for w in words if w and w not in stop and len(w) > 2), "work")
    return f"{first_author}{yr}{topic}"


def _clean_bibtex_value(raw: str) -> str:
    """Unwrap outer BibTeX braces/quotes and normalize whitespace."""
    val = str(raw or "").strip()
    while len(val) >= 2 and (
        (val[0] == "{" and val[-1] == "}") or (val[0] == '"' and val[-1] == '"')
    ):
        # Only strip outer braces if balanced at boundaries
        if val[0] == "{":
            depth = 0
            balanced_wrap = True
            for idx, ch in enumerate(val):
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0 and idx < len(val) - 1:
                        balanced_wrap = False
                        break
            if not balanced_wrap:
                break
        val = val[1:-1].strip()
    val = val.replace(r"\&", "&").replace(r"\%", "%").replace(r"\_", "_")
    val = re.sub(r"[{}]", "", val)
    return _WS_RE.sub(" ", val).strip()


def _split_bibtex_fields(body: str) -> list[str]:
    """Split a BibTeX entry body on top-level commas."""
    parts: list[str] = []
    cur: list[str] = []
    brace_depth = 0
    in_quote = False
    i = 0
    n = len(body)
    while i < n:
        ch = body[i]
        if ch == "\\" and i + 1 < n:
            cur.append(ch)
            cur.append(body[i + 1])
            i += 2
            continue
        if ch == '"' and brace_depth == 0:
            in_quote = not in_quote
            cur.append(ch)
        elif not in_quote:
            if ch == "{":
                brace_depth += 1
            elif ch == "}" and brace_depth > 0:
                brace_depth -= 1
            elif ch == "," and brace_depth == 0:
                piece = "".join(cur).strip()
                if piece:
                    parts.append(piece)
                cur = []
                i += 1
                continue
            cur.append(ch)
        else:
            cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


def parse_bibtex_entries(bib_text: str) -> list[dict[str, Any]]:
    """Parse one or more BibTeX entries into normalized paper dicts."""
    if not bib_text or not bib_text.strip():
        return []

    entries: list[dict[str, Any]] = []
    text = bib_text.strip()
    pos = 0
    n = len(text)
    header_re = re.compile(r"@([A-Za-z]+)\s*([{(])")

    while pos < n:
        m = header_re.search(text, pos)
        if not m:
            break
        entry_type = m.group(1).lower()
        open_delim = m.group(2)
        close_delim = "}" if open_delim == "{" else ")"
        start = m.end()
        depth = 1
        in_quote = False
        i = start
        while i < n and depth > 0:
            ch = text[i]
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"' and depth == 1:
                in_quote = not in_quote
            elif not in_quote:
                if ch == open_delim:
                    depth += 1
                elif ch == close_delim:
                    depth -= 1
                    if depth == 0:
                        break
            i += 1
        inner = text[start:i]
        pos = i + 1

        if entry_type in ("comment", "preamble", "string"):
            continue

        segments = _split_bibtex_fields(inner)
        if not segments:
            continue
        citation_key = segments[0].strip() if "=" not in segments[0] else ""
        field_segs = segments[1:] if citation_key else segments

        fields: dict[str, str] = {}
        for seg in field_segs:
            if "=" not in seg:
                continue
            k, v = seg.split("=", 1)
            fields[k.strip().lower()] = _clean_bibtex_value(v)

        title = fields.get("title", "").strip()
        if not title:
            continue

        raw_authors = fields.get("author", "") or fields.get("editor", "")
        raw_orcid_field = fields.get("orcid", "")
        entry_orcids = [
            o for o in (normalize_orcid(tok) for tok in re.split(r"[;,|\s]+", raw_orcid_field) if tok.strip())
            if o
        ]

        author_list: list[dict[str, str]] = []
        author_names: list[str] = []
        if raw_authors:
            raw_parts = re.split(r"\s+and\s+", raw_authors, flags=re.IGNORECASE)
            for idx, part in enumerate(raw_parts):
                cleaned_part = part.strip()
                if not cleaned_part:
                    continue
                inline_orcid = normalize_orcid(cleaned_part)
                name_only = _ORCID_RE.sub("", cleaned_part).strip(" ()[]|;,")
                if not name_only:
                    name_only = cleaned_part
                orcid_val = inline_orcid or (entry_orcids[idx] if idx < len(entry_orcids) else "")
                author_names.append(name_only)
                author_list.append({"name": name_only, "orcid": orcid_val or ""})

        year_match = _YEAR_RE.search(fields.get("year", ""))
        year = year_match.group(1) if year_match else ""
        venue = (
            fields.get("journal")
            or fields.get("booktitle")
            or fields.get("publisher")
            or fields.get("school")
            or fields.get("institution")
            or ""
        )
        raw_doi = fields.get("doi") or fields.get("url") or ""
        norm_doi = normalize_doi(raw_doi)
        doi_uri = format_doi_uri(norm_doi or fields.get("url") or "")
        identifier = f"doi:{norm_doi}" if norm_doi else (
            f"citekey:{citation_key}" if citation_key else ""
        )
        paper_type = _BIBTEX_TYPE_MAP.get(entry_type, "other")
        abstract = fields.get("abstract", "")
        citekey = _make_citation_key(
            explicit_key=citation_key,
            authors="; ".join(author_names),
            year=year,
            title=title,
        )

        body_lines = [f"# {title}"]
        if author_names:
            body_lines.append(f"**Authors:** {'; '.join(author_names)}")
        meta_bits = [b for b in (venue, year, doi_uri) if b]
        if meta_bits:
            body_lines.append("**Source:** " + " · ".join(meta_bits))
        if abstract:
            body_lines.extend(["", "## Abstract", "", abstract])

        entries.append({
            "citation_key": citekey,
            "bibtex_type": entry_type,
            "title": title,
            "authors": "; ".join(author_names),
            "author_list": author_list,
            "year": year,
            "venue": venue,
            "doi": doi_uri,
            "identifier": identifier or f"citekey:{citekey}",
            "paper_type": paper_type,
            "abstract": abstract,
            "body": "\n".join(body_lines).strip(),
        })

    return entries


def parse_csl_json_entries(payload: Any) -> list[dict[str, Any]]:
    """Parse CSL-JSON array/object into normalized paper dicts."""
    if isinstance(payload, str):
        payload = json.loads(payload)
    if isinstance(payload, dict):
        if isinstance(payload.get("items"), list):
            items = payload["items"]
        else:
            items = [payload]
    elif isinstance(payload, list):
        items = payload
    else:
        raise ValueError("CSL-JSON payload must be an object or array")

    entries: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = _WS_RE.sub(" ", str(item.get("title") or "")).strip()
        if not title:
            continue

        author_list: list[dict[str, str]] = []
        author_names: list[str] = []
        for auth in item.get("author") or []:
            if not isinstance(auth, dict):
                continue
            family = str(auth.get("family") or "").strip()
            given = str(auth.get("given") or "").strip()
            literal = str(auth.get("literal") or auth.get("name") or "").strip()
            name = f"{family}, {given}" if (family and given) else (family or literal or given)
            if not name:
                continue
            orcid = normalize_orcid(
                auth.get("ORCID") or auth.get("orcid") or auth.get("uri") or ""
            ) or ""
            author_names.append(name)
            author_list.append({"name": name, "orcid": orcid})

        year = ""
        issued = item.get("issued")
        if isinstance(issued, dict):
            date_parts = issued.get("date-parts")
            if isinstance(date_parts, list) and date_parts and isinstance(date_parts[0], list) and date_parts[0]:
                yr = str(date_parts[0][0]).strip()
                if re.fullmatch(r"\d{4}", yr):
                    year = yr
            elif isinstance(issued.get("raw"), str):
                m_yr = _YEAR_RE.search(issued["raw"])
                if m_yr:
                    year = m_yr.group(1)

        venue = _WS_RE.sub(
            " ",
            str(item.get("container-title") or item.get("publisher") or ""),
        ).strip()
        raw_doi = str(item.get("DOI") or item.get("doi") or "").strip()
        norm_doi = normalize_doi(raw_doi)
        raw_url = str(item.get("URL") or item.get("url") or "").strip()
        doi_uri = format_doi_uri(norm_doi or raw_url)
        csl_id = str(item.get("id") or item.get("citation-key") or "").strip()
        citekey = _make_citation_key(
            explicit_key=csl_id,
            authors="; ".join(author_names),
            year=year,
            title=title,
        )
        identifier = f"doi:{norm_doi}" if norm_doi else f"citekey:{citekey}"
        csl_type = str(item.get("type") or "").strip().lower()
        paper_type = _CSL_TYPE_MAP.get(csl_type, "other")
        abstract = _clean_abstract_text(str(item.get("abstract") or ""))

        body_lines = [f"# {title}"]
        if author_names:
            body_lines.append(f"**Authors:** {'; '.join(author_names)}")
        meta_bits = [b for b in (venue, year, doi_uri) if b]
        if meta_bits:
            body_lines.append("**Source:** " + " · ".join(meta_bits))
        if abstract:
            body_lines.extend(["", "## Abstract", "", abstract])

        entries.append({
            "citation_key": citekey,
            "bibtex_type": "article" if paper_type == "journal-article" else "inproceedings",
            "title": title,
            "authors": "; ".join(author_names),
            "author_list": author_list,
            "year": year,
            "venue": venue,
            "doi": doi_uri,
            "identifier": identifier,
            "paper_type": paper_type,
            "abstract": abstract,
            "body": "\n".join(body_lines).strip(),
        })
    return entries


def parse_zotero_json_entries(payload: Any) -> list[dict[str, Any]]:
    """Parse Zotero API/Export JSON items into normalized paper dicts."""
    if isinstance(payload, str):
        payload = json.loads(payload)
    if isinstance(payload, dict):
        items = payload.get("items") if isinstance(payload.get("items"), list) else [payload]
    elif isinstance(payload, list):
        items = payload
    else:
        raise ValueError("Zotero JSON payload must be an object or array")

    entries: list[dict[str, Any]] = []
    for raw_item in items:
        if not isinstance(raw_item, dict):
            continue
        item = raw_item.get("data") if isinstance(raw_item.get("data"), dict) else raw_item
        title = _WS_RE.sub(" ", str(item.get("title") or "")).strip()
        if not title:
            continue

        author_list: list[dict[str, str]] = []
        author_names: list[str] = []
        for creator in item.get("creators") or []:
            if not isinstance(creator, dict):
                continue
            ctype = str(creator.get("creatorType") or "author").lower()
            if ctype not in ("author", "presenter", "contributor"):
                continue
            last = str(creator.get("lastName") or "").strip()
            first = str(creator.get("firstName") or "").strip()
            name = f"{last}, {first}" if (last and first) else (last or str(creator.get("name") or "").strip() or first)
            if not name:
                continue
            orcid = normalize_orcid(creator.get("ORCID") or creator.get("orcid") or "") or ""
            author_names.append(name)
            author_list.append({"name": name, "orcid": orcid})

        year = ""
        raw_date = str(item.get("date") or item.get("year") or "")
        m_yr = _YEAR_RE.search(raw_date)
        if m_yr:
            year = m_yr.group(1)

        venue = _WS_RE.sub(
            " ",
            str(
                item.get("publicationTitle")
                or item.get("proceedingsTitle")
                or item.get("conferenceName")
                or item.get("bookTitle")
                or item.get("university")
                or item.get("publisher")
                or ""
            ),
        ).strip()
        raw_doi = str(item.get("DOI") or item.get("doi") or "").strip()
        norm_doi = normalize_doi(raw_doi)
        raw_url = str(item.get("url") or "").strip()
        doi_uri = format_doi_uri(norm_doi or raw_url)
        zot_key = str(
            item.get("citationKey") or raw_item.get("key") or item.get("key") or ""
        ).strip()
        citekey = _make_citation_key(
            explicit_key=zot_key,
            authors="; ".join(author_names),
            year=year,
            title=title,
        )
        identifier = f"doi:{norm_doi}" if norm_doi else (
            f"zotero:{raw_item.get('key') or zot_key}" if (raw_item.get("key") or zot_key) else f"citekey:{citekey}"
        )
        item_type = str(item.get("itemType") or "").strip().lower()
        paper_type = _ZOTERO_TYPE_MAP.get(item_type, "other")
        abstract = _clean_abstract_text(str(item.get("abstractNote") or item.get("abstract") or ""))

        body_lines = [f"# {title}"]
        if author_names:
            body_lines.append(f"**Authors:** {'; '.join(author_names)}")
        meta_bits = [b for b in (venue, year, doi_uri) if b]
        if meta_bits:
            body_lines.append("**Source:** " + " · ".join(meta_bits))
        if abstract:
            body_lines.extend(["", "## Abstract", "", abstract])

        entries.append({
            "citation_key": citekey,
            "bibtex_type": "article" if paper_type == "journal-article" else "misc",
            "title": title,
            "authors": "; ".join(author_names),
            "author_list": author_list,
            "year": year,
            "venue": venue,
            "doi": doi_uri,
            "identifier": identifier,
            "paper_type": paper_type,
            "abstract": abstract,
            "body": "\n".join(body_lines).strip(),
        })
    return entries


def parse_bibliographic_payload(
    raw_payload: Any,
    fmt: str = "auto",
) -> tuple[str, list[dict[str, Any]]]:
    """Detect format (BibTeX, CSL-JSON, or Zotero JSON) and parse entries."""
    clean_fmt = str(fmt or "auto").strip().lower()
    if clean_fmt == "bibtex":
        if not isinstance(raw_payload, str):
            raise ValueError("BibTeX payload must be text")
        return ("bibtex", parse_bibtex_entries(raw_payload))
    if clean_fmt in ("csl", "csl-json"):
        return ("csl-json", parse_csl_json_entries(raw_payload))
    if clean_fmt in ("zotero", "zotero-json"):
        return ("zotero", parse_zotero_json_entries(raw_payload))

    # Auto-detect
    if isinstance(raw_payload, str):
        stripped = raw_payload.strip()
        if not stripped:
            return ("bibtex", [])
        if stripped.startswith(("{", "[")):
            parsed = json.loads(stripped)
            return parse_bibliographic_payload(parsed, fmt="auto")
        return ("bibtex", parse_bibtex_entries(stripped))

    sample = raw_payload[0] if isinstance(raw_payload, list) and raw_payload else raw_payload
    if isinstance(sample, dict):
        inner = sample.get("data") if isinstance(sample.get("data"), dict) else sample
        if isinstance(sample.get("items"), list) and sample["items"]:
            first_item = sample["items"][0]
            if isinstance(first_item, dict) and ("itemType" in first_item or "creators" in first_item or "data" in first_item):
                return ("zotero", parse_zotero_json_entries(raw_payload))
            return ("csl-json", parse_csl_json_entries(raw_payload))
        if "data" in sample or "itemType" in inner or "creators" in inner:
            return ("zotero", parse_zotero_json_entries(raw_payload))
        return ("csl-json", parse_csl_json_entries(raw_payload))

    raise ValueError("Unrecognized bibliographic payload format")


def format_papers_bibtex(papers: list[dict[str, Any]]) -> str:
    """Format a list of Paper dicts as BibTeX entries."""
    blocks: list[str] = []
    used_keys: set[str] = set()
    type_to_bib = {
        "journal-article": "article",
        "conference-paper": "inproceedings",
        "preprint": "misc",
        "book-chapter": "incollection",
        "thesis": "phdthesis",
        "report": "techreport",
        "other": "misc",
    }
    for p in papers:
        bib_type = p.get("bibtex_type") or type_to_bib.get(p.get("paper_type", ""), "article")
        key = _make_citation_key(
            explicit_key=p.get("citation_key", ""),
            authors=p.get("authors", ""),
            year=p.get("year", ""),
            title=p.get("title", ""),
        )
        base_key = key
        suffix = 2
        while key in used_keys:
            key = f"{base_key}_{suffix}"
            suffix += 1
        used_keys.add(key)

        lines = [f"@{bib_type}{{{key},"]
        lines.append(f"  title = {{{p.get('title', 'Untitled')}}},")
        if p.get("authors"):
            bib_auth = " and ".join(a.strip() for a in re.split(r";\s*", p["authors"]) if a.strip())
            lines.append(f"  author = {{{bib_auth}}},")
        if p.get("year"):
            lines.append(f"  year = {{{p['year']}}},")
        if p.get("venue"):
            venue_key = "booktitle" if bib_type == "inproceedings" else "journal"
            lines.append(f"  {venue_key} = {{{p['venue']}}},")
        norm_doi = normalize_doi(p.get("doi", ""))
        if norm_doi:
            lines.append(f"  doi = {{{norm_doi}}},")
        elif p.get("doi"):
            lines.append(f"  url = {{{p['doi']}}},")
        if p.get("abstract"):
            lines.append(f"  abstract = {{{p['abstract']}}},")
        lines.append("}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def format_papers_csl_json(papers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Format a list of Paper dicts as CSL-JSON items."""
    type_to_csl = {
        "journal-article": "article-journal",
        "conference-paper": "paper-conference",
        "preprint": "manuscript",
        "book-chapter": "chapter",
        "thesis": "thesis",
        "report": "report",
        "other": "article",
    }
    out: list[dict[str, Any]] = []
    for p in papers:
        authors_csl: list[dict[str, str]] = []
        author_objs = p.get("author_objs") or []
        if author_objs:
            for a in author_objs:
                entry: dict[str, str] = {}
                nm = a.get("name", "")
                if "," in nm:
                    fam, giv = [x.strip() for x in nm.split(",", 1)]
                    entry["family"] = fam
                    if giv:
                        entry["given"] = giv
                elif nm:
                    entry["literal"] = nm
                if a.get("orcid"):
                    entry["ORCID"] = a["orcid"]
                if entry:
                    authors_csl.append(entry)
        elif p.get("authors"):
            for nm in [x.strip() for x in re.split(r";\s*", p["authors"]) if x.strip()]:
                if "," in nm:
                    fam, giv = [x.strip() for x in nm.split(",", 1)]
                    authors_csl.append({"family": fam, "given": giv})
                else:
                    authors_csl.append({"literal": nm})

        citekey = _make_citation_key(
            explicit_key=p.get("citation_key", ""),
            authors=p.get("authors", ""),
            year=p.get("year", ""),
            title=p.get("title", ""),
        )
        csl_item: dict[str, Any] = {
            "id": citekey,
            "type": type_to_csl.get(p.get("paper_type", ""), "article"),
            "title": p.get("title", "Untitled"),
        }
        if authors_csl:
            csl_item["author"] = authors_csl
        if p.get("year") and re.fullmatch(r"\d{4}", str(p["year"])):
            csl_item["issued"] = {"date-parts": [[int(p["year"])]]}
        if p.get("venue"):
            csl_item["container-title"] = p["venue"]
        norm_doi = normalize_doi(p.get("doi", ""))
        if norm_doi:
            csl_item["DOI"] = norm_doi
            csl_item["URL"] = f"https://doi.org/{norm_doi}"
        elif p.get("doi"):
            csl_item["URL"] = p["doi"]
        if p.get("abstract"):
            csl_item["abstract"] = p["abstract"]
        out.append(csl_item)
    return out


def format_papers_ris(papers: list[dict[str, Any]]) -> str:
    """Format a list of Paper dicts as RIS records."""
    type_to_ris = {
        "journal-article": "JOUR",
        "conference-paper": "CONF",
        "preprint": "UNPB",
        "book-chapter": "CHAP",
        "thesis": "THES",
        "report": "RPRT",
        "other": "GEN",
    }
    records: list[str] = []
    for p in papers:
        lines = [f"TY  - {type_to_ris.get(p.get('paper_type', ''), 'GEN')}"]
        lines.append(f"TI  - {p.get('title', 'Untitled')}")
        if p.get("authors"):
            for nm in [x.strip() for x in re.split(r";\s*", p["authors"]) if x.strip()]:
                lines.append(f"AU  - {nm}")
        if p.get("year"):
            lines.append(f"PY  - {p['year']}")
        if p.get("venue"):
            lines.append(f"JO  - {p['venue']}")
        norm_doi = normalize_doi(p.get("doi", ""))
        if norm_doi:
            lines.append(f"DO  - {norm_doi}")
        if p.get("doi"):
            lines.append(f"UR  - {p['doi']}")
        if p.get("abstract"):
            lines.append(f"AB  - {p['abstract']}")
        lines.append("ER  - ")
        records.append("\n".join(lines))
    return "\n\n".join(records)


# ---------------------------------------------------------------------------
# Triplestore Loaders for Bibliographic, Matrix, Network & Draft Views
# ---------------------------------------------------------------------------


async def _load_all_papers_with_authors(
    client: TriplestoreClient,
    filter_iris: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Query all res:Paper objects along with linked res:Author metadata."""
    values_clause = ""
    if filter_iris:
        valid = [safe_iri(i) for i in filter_iris if _validate_iri(i)]
        if valid:
            values_clause = f"VALUES ?paper {{ {' '.join(valid)} }}"

    sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX res: <{RES_NS}>

SELECT ?paper ?title ?authors ?year ?venue ?doi ?paperType ?abstract ?citationKey ?bibtexType ?identifier ?author ?authorName ?orcid WHERE {{
  {values_clause}
  GRAPH ?g {{ ?paper rdf:type <{RES_PAPER}> . }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?paper <{RES_TITLE}> ?title . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?paper <{RES_AUTHORS}> ?authors . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?paper <{RES_YEAR}> ?year . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?paper <{RES_VENUE}> ?venue . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?paper <{RES_DOI}> ?doi . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?paper <{RES_PAPER_TYPE}> ?paperType . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?paper <{RES_ABSTRACT}> ?abstract . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?paper <{RES_CITATION_KEY}> ?citationKey . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?paper <{RES_BIBTEX_TYPE}> ?bibtexType . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?paper <{DCTERMS_IDENTIFIER}> ?identifier . }} }}
  OPTIONAL {{
    GRAPH ?ga {{ ?paper <{RES_AUTHORED_BY}> ?author . }}
    FILTER(?ga IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
    OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?author <{RES_AUTHOR_NAME}> ?authorName . }} }}
    OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?author <{RES_ORCID}> ?orcid . }} }}
  }}
}}
ORDER BY ?title ?paper"""

    res = await client.query(sparql)
    papers_map: dict[str, dict[str, Any]] = {}
    for b in res.get("results", {}).get("bindings", []):
        p_iri = b.get("paper", {}).get("value", "")
        if not p_iri:
            continue
        entry = papers_map.setdefault(p_iri, {
            "iri": p_iri,
            "title": b.get("title", {}).get("value", "") or p_iri,
            "authors": b.get("authors", {}).get("value", ""),
            "year": b.get("year", {}).get("value", ""),
            "venue": b.get("venue", {}).get("value", ""),
            "doi": b.get("doi", {}).get("value", ""),
            "paper_type": b.get("paperType", {}).get("value", ""),
            "abstract": b.get("abstract", {}).get("value", ""),
            "citation_key": b.get("citationKey", {}).get("value", ""),
            "bibtex_type": b.get("bibtexType", {}).get("value", ""),
            "identifier": b.get("identifier", {}).get("value", ""),
            "author_objs": [],
            "_seen_authors": set(),
        })
        a_iri = b.get("author", {}).get("value", "")
        if a_iri and a_iri not in entry["_seen_authors"]:
            entry["_seen_authors"].add(a_iri)
            entry["author_objs"].append({
                "iri": a_iri,
                "name": b.get("authorName", {}).get("value", ""),
                "orcid": b.get("orcid", {}).get("value", ""),
            })
    out: list[dict[str, Any]] = []
    for p in papers_map.values():
        p.pop("_seen_authors", None)
        if not p["authors"] and p["author_objs"]:
            p["authors"] = "; ".join(a["name"] for a in p["author_objs"] if a["name"])
        if not p["citation_key"]:
            p["citation_key"] = _make_citation_key(
                authors=p["authors"],
                year=p["year"],
                title=p["title"],
            )
        out.append(p)
    return out


async def _load_existing_authors(client: TriplestoreClient) -> list[dict[str, str]]:
    sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX res: <{RES_NS}>
SELECT ?author ?name ?orcid WHERE {{
  GRAPH ?g {{ ?author rdf:type <{RES_AUTHOR}> . }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?author <{RES_AUTHOR_NAME}> ?name . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?author <{RES_ORCID}> ?orcid . }} }}
}}"""
    res = await client.query(sparql)
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for b in res.get("results", {}).get("bindings", []):
        a_iri = b.get("author", {}).get("value", "")
        if not a_iri or a_iri in seen:
            continue
        seen.add(a_iri)
        out.append({
            "iri": a_iri,
            "name": b.get("name", {}).get("value", ""),
            "orcid": normalize_orcid(b.get("orcid", {}).get("value", "")) or "",
        })
    return out


@research_router.post("/import-bib")
async def import_bibliography(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    shapes_service: ShapesService = Depends(get_shapes_service),
) -> JSONResponse:
    """Import BibTeX, CSL-JSON, or Zotero JSON into res:Paper & res:Author with deduplication."""
    content_type = request.headers.get("content-type", "").lower()
    fmt = "auto"
    raw_payload: Any = None

    if "multipart/form-data" in content_type:
        form = await request.form()
        fmt = str(form.get("format") or "auto")
        upload = form.get("file") or form.get("bib_file")
        if upload is not None and hasattr(upload, "read"):
            raw_bytes = await upload.read()
            raw_payload = raw_bytes.decode("utf-8", errors="replace")
        else:
            raw_payload = str(form.get("payload") or form.get("content") or "")
    else:
        raw_body = await request.body()
        if not raw_body:
            raise HTTPException(status_code=400, detail="Bibliographic payload is required")
        text_body = raw_body.decode("utf-8", errors="replace").strip()
        if text_body.startswith("@"):
            raw_payload = text_body
            fmt = "bibtex"
        else:
            try:
                parsed = json.loads(text_body)
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Invalid payload: {exc}") from exc
            if isinstance(parsed, dict) and ("payload" in parsed or "content" in parsed or "items" in parsed and "format" in parsed):
                fmt = str(parsed.get("format") or "auto")
                raw_payload = parsed.get("payload") if parsed.get("payload") is not None else (
                    parsed.get("content") if parsed.get("content") is not None else parsed.get("items")
                )
            else:
                raw_payload = parsed

    try:
        detected_fmt, parsed_entries = parse_bibliographic_payload(raw_payload, fmt=fmt)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Failed to parse bibliography: {exc}") from exc

    if not parsed_entries:
        raise HTTPException(status_code=400, detail="No valid bibliographic entries found in payload")

    existing_papers = await _load_all_papers_with_authors(client)
    existing_authors = await _load_existing_authors(client)

    by_doi: dict[str, dict[str, Any]] = {}
    by_identifier: dict[str, dict[str, Any]] = {}
    by_citekey: dict[str, dict[str, Any]] = {}
    for ep in existing_papers:
        nd = normalize_doi(ep.get("doi", ""))
        if nd:
            by_doi[nd.lower()] = ep
        if ep.get("identifier"):
            by_identifier[ep["identifier"].lower()] = ep
        if ep.get("citation_key"):
            by_citekey[ep["citation_key"].lower()] = ep

    author_by_orcid: dict[str, str] = {}
    author_by_name: dict[str, str] = {}
    for ea in existing_authors:
        if ea.get("orcid"):
            author_by_orcid[ea["orcid"].lower()] = ea["iri"]
        if ea.get("name"):
            author_by_name[ea["name"].strip().lower()] = ea["iri"]

    ns = settings.base_namespace
    batch_types: dict[str, list[str] | str] = {}
    operations: list[Operation] = []
    today_iso = datetime.now(timezone.utc).date().isoformat()

    created_papers: list[dict[str, Any]] = []
    dedup_papers: list[dict[str, Any]] = []
    created_authors: list[dict[str, Any]] = []

    for entry in parsed_entries:
        # Resolve / create Author entities first
        paper_author_iris: list[str] = []
        for a_info in entry.get("author_list") or []:
            a_name = a_info.get("name", "").strip()
            a_orcid = normalize_orcid(a_info.get("orcid", "")) or ""
            if not a_name:
                continue
            existing_a_iri = (
                author_by_orcid.get(a_orcid.lower()) if a_orcid else None
            ) or author_by_name.get(a_name.lower())

            if existing_a_iri:
                paper_author_iris.append(existing_a_iri)
                if a_orcid and a_orcid.lower() not in author_by_orcid:
                    patch_op = await dispatch(
                        ObjectPatchCommand(
                            command="object.patch",
                            params=ObjectPatchParams(
                                iri=existing_a_iri,
                                properties={RES_ORCID: a_orcid},
                            ),
                        ),
                        ns,
                        client=client,
                        shapes_service=shapes_service,
                        batch_types=batch_types,
                    )
                    operations.append(patch_op)
                    author_by_orcid[a_orcid.lower()] = existing_a_iri
            else:
                a_props: dict[str, Any] = {RES_AUTHOR_NAME: a_name}
                if a_orcid:
                    a_props[RES_ORCID] = a_orcid
                a_digest = hashlib.sha256(
                    (a_orcid or a_name).lower().encode("utf-8")
                ).hexdigest()[:16]
                a_iri = f"{ns.rstrip('/')}/Author/{a_digest}"
                a_op = await dispatch(
                    ObjectUpsertCommand(
                        command="object.upsert",
                        params=ObjectUpsertParams(
                            iri=a_iri,
                            type=RES_AUTHOR,
                            properties=a_props,
                        ),
                    ),
                    ns,
                    client=client,
                    shapes_service=shapes_service,
                    batch_types=batch_types,
                )
                operations.append(a_op)
                paper_author_iris.append(a_iri)
                author_by_name[a_name.lower()] = a_iri
                if a_orcid:
                    author_by_orcid[a_orcid.lower()] = a_iri
                created_authors.append({
                    "iri": a_iri,
                    "name": a_name,
                    "orcid": a_orcid,
                })

        # Deduplicate Paper by normalized DOI, dcterms:identifier, or citation_key
        norm_doi = normalize_doi(entry.get("doi", ""))
        ident = entry.get("identifier", "")
        citekey = entry.get("citation_key", "")
        matched_paper = (
            (by_doi.get(norm_doi.lower()) if norm_doi else None)
            or (by_identifier.get(ident.lower()) if ident else None)
            or (by_citekey.get(citekey.lower()) if citekey else None)
        )

        if matched_paper is not None:
            patch_props: dict[str, Any] = {}
            if ident and not matched_paper.get("identifier"):
                patch_props[DCTERMS_IDENTIFIER] = ident
            if citekey and not matched_paper.get("citation_key"):
                patch_props[RES_CITATION_KEY] = citekey
            if paper_author_iris:
                existing_auth_iris = {a["iri"] for a in matched_paper.get("author_objs", [])}
                merged_auth = list(existing_auth_iris | set(paper_author_iris))
                if set(merged_auth) != existing_auth_iris:
                    patch_props[RES_AUTHORED_BY] = merged_auth
            if patch_props:
                p_op = await dispatch(
                    ObjectPatchCommand(
                        command="object.patch",
                        params=ObjectPatchParams(
                            iri=matched_paper["iri"],
                            properties=patch_props,
                        ),
                    ),
                    ns,
                    client=client,
                    shapes_service=shapes_service,
                    batch_types=batch_types,
                )
                operations.append(p_op)
            dedup_papers.append({
                "iri": matched_paper["iri"],
                "title": matched_paper["title"],
                "doi": matched_paper.get("doi", "") or entry.get("doi", ""),
                "citationKey": citekey,
                "identifier": ident,
                "status": "deduplicated",
            })
            continue

        # Create new res:Paper
        p_props: dict[str, Any] = {
            RES_TITLE: entry["title"],
            DCTERMS_CREATED: today_iso,
            RES_PAPER_TYPE: entry["paper_type"] if entry["paper_type"] in ALLOWED_PAPER_TYPES else "other",
            RES_CITATION_KEY: citekey,
            DCTERMS_IDENTIFIER: ident,
        }
        if entry.get("bibtex_type"):
            p_props[RES_BIBTEX_TYPE] = entry["bibtex_type"]
        if entry.get("authors"):
            p_props[RES_AUTHORS] = entry["authors"]
        if entry.get("year") and re.fullmatch(r"\d{4}", str(entry["year"])):
            p_props[RES_YEAR] = str(entry["year"])
        if entry.get("venue"):
            p_props[RES_VENUE] = entry["venue"]
        if entry.get("doi"):
            p_props[RES_DOI] = entry["doi"]
        if entry.get("abstract"):
            p_props[RES_ABSTRACT] = entry["abstract"]
        if paper_author_iris:
            p_props[RES_AUTHORED_BY] = paper_author_iris

        create_op = await dispatch(
            ObjectCreateCommand(
                command="object.create",
                params=ObjectCreateParams(
                    type=RES_PAPER,
                    properties=p_props,
                ),
            ),
            ns,
            client=client,
            shapes_service=shapes_service,
            batch_types=batch_types,
        )
        minted_iri = create_op.affected_iris[0]
        operations.append(create_op)

        if entry.get("body"):
            body_op = await dispatch(
                BodySetCommand(
                    command="body.set",
                    params=BodySetParams(
                        iri=minted_iri,
                        body=entry["body"],
                        predicate=SEMPKM_BODY,
                    ),
                ),
                ns,
                client=client,
            )
            operations.append(body_op)

        # Register into local dedup maps so intra-batch duplicates also deduplicate
        new_rec = {
            "iri": minted_iri,
            "title": entry["title"],
            "doi": entry.get("doi", ""),
            "citation_key": citekey,
            "identifier": ident,
            "author_objs": [{"iri": ai} for ai in paper_author_iris],
        }
        if norm_doi:
            by_doi[norm_doi.lower()] = new_rec
        if ident:
            by_identifier[ident.lower()] = new_rec
        if citekey:
            by_citekey[citekey.lower()] = new_rec

        created_papers.append({
            "iri": minted_iri,
            "title": entry["title"],
            "doi": entry.get("doi", ""),
            "citationKey": citekey,
            "identifier": ident,
            "status": "created",
            "authors": entry.get("author_list", []),
        })

    event_iri_str = ""
    if operations:
        event_store = EventStore(client)
        user_iri = URIRef(f"urn:sempkm:user:{user.id}")
        event_result = await event_store.commit(
            operations,
            performed_by=user_iri,
            performed_by_role=user.role,
        )
        event_iri_str = str(event_result.event_iri)
        label_service.invalidate(event_result.affected_iris)
        await validation_queue.enqueue(
            event_iri=event_iri_str,
            timestamp=event_result.timestamp,
        )

    all_papers = created_papers + dedup_papers
    return JSONResponse(
        content={
            "ok": True,
            "format": detected_fmt,
            "createdCount": len(created_papers),
            "deduplicatedCount": len(dedup_papers),
            "papers": all_papers,
            "authors": created_authors,
            "eventIri": event_iri_str,
        },
        status_code=201 if created_papers else 200,
    )


@research_router.get("/export-bib")
async def export_bibliography(
    format: str = Query(default="bibtex"),
    iri: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> Response:
    """Export Paper library as BibTeX, CSL-JSON, or RIS."""
    fmt = format.strip().lower()
    if fmt not in ("bibtex", "csl-json", "ris"):
        raise HTTPException(
            status_code=400,
            detail="Unsupported bibliography export format (expected bibtex, csl-json, or ris)",
        )

    filter_iris: list[str] | None = None
    if iri:
        raw_iris = [unquote(part.strip()) for part in iri.split(",") if part.strip()]
        for item in raw_iris:
            if not _validate_iri(item):
                raise HTTPException(status_code=400, detail=f"Invalid IRI: {item}")
        filter_iris = raw_iris

    papers = await _load_all_papers_with_authors(client, filter_iris=filter_iris)

    if fmt == "csl-json":
        csl_data = format_papers_csl_json(papers)
        return Response(
            content=json.dumps(csl_data, indent=2),
            media_type="application/vnd.citationstyles.csl+json",
            headers={"Content-Disposition": 'attachment; filename="references.csl.json"'},
        )
    if fmt == "ris":
        ris_text = format_papers_ris(papers)
        return Response(
            content=ris_text,
            media_type="application/x-research-info-systems; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="references.ris"'},
        )
    bib_text = format_papers_bibtex(papers)
    return Response(
        content=bib_text,
        media_type="application/x-bibtex; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="references.bib"'},
    )


# ---------------------------------------------------------------------------
# Nanopublication Export (Assertion / Provenance / PubInfo named graphs)
# ---------------------------------------------------------------------------


def build_nanopub_dataset(
    *,
    claim_iri: str,
    claim_data: dict[str, Any],
    papers: list[dict[str, Any]],
    evidence_items: list[dict[str, Any]],
    publisher_uri: str,
) -> Dataset:
    """Construct a standard Nanopublication RDF Dataset for a res:Claim."""
    NP_NS = "http://www.nanopub.org/nschema#"
    PROV_NS = "http://www.w3.org/ns/prov#"
    PAV_NS = "http://purl.org/pav/"

    digest = hashlib.sha256(claim_iri.encode("utf-8")).hexdigest()[:16]
    np_base = f"urn:sempkm:nanopub:{digest}"
    np_uri = URIRef(np_base)
    head_uri = URIRef(f"{np_base}#Head")
    assertion_uri = URIRef(f"{np_base}#assertion")
    provenance_uri = URIRef(f"{np_base}#provenance")
    pubinfo_uri = URIRef(f"{np_base}#pubinfo")

    ds = Dataset()
    ds.bind("np", NP_NS)
    ds.bind("prov", PROV_NS)
    ds.bind("pav", PAV_NS)
    ds.bind("dcterms", "http://purl.org/dc/terms/")
    ds.bind("res", RES_NS)
    ds.bind("orcid", "orcid:")

    head_g = ds.graph(head_uri)
    head_g.add((np_uri, RDF.type, URIRef(f"{NP_NS}Nanopublication")))
    head_g.add((np_uri, URIRef(f"{NP_NS}hasAssertion"), assertion_uri))
    head_g.add((np_uri, URIRef(f"{NP_NS}hasProvenance"), provenance_uri))
    head_g.add((np_uri, URIRef(f"{NP_NS}hasPublicationInfo"), pubinfo_uri))

    assertion_g = ds.graph(assertion_uri)
    claim_ref = URIRef(claim_iri)
    assertion_g.add((claim_ref, RDF.type, URIRef(RES_CLAIM)))
    if claim_data.get("statement"):
        assertion_g.add((claim_ref, URIRef(RES_STATEMENT), Literal(claim_data["statement"])))
    if claim_data.get("confidence"):
        assertion_g.add((claim_ref, URIRef(RES_CONFIDENCE), Literal(claim_data["confidence"])))
    if claim_data.get("rationale"):
        assertion_g.add((claim_ref, URIRef(RES_RATIONALE), Literal(claim_data["rationale"])))
    for ev in evidence_items:
        ev_ref = URIRef(ev["iri"])
        assertion_g.add((ev_ref, RDF.type, URIRef(RES_EVIDENCE)))
        if ev.get("description"):
            assertion_g.add((ev_ref, URIRef(RES_DESCRIPTION), Literal(ev["description"])))
        pred = RES_REFUTES if ev.get("polarity") == "refutes" else RES_SUPPORTS
        assertion_g.add((ev_ref, URIRef(pred), claim_ref))

    prov_g = ds.graph(provenance_uri)
    orcid_uris: list[URIRef] = []
    for p in papers:
        p_ref = URIRef(p["iri"])
        prov_g.add((assertion_uri, URIRef(f"{PROV_NS}wasDerivedFrom"), p_ref))
        if p.get("title"):
            prov_g.add((p_ref, URIRef(RES_TITLE), Literal(p["title"])))
        if p.get("doi"):
            prov_g.add((p_ref, URIRef(RES_DOI), Literal(p["doi"], datatype=XSD.anyURI)))
        for auth in p.get("author_objs") or []:
            norm_o = normalize_orcid(auth.get("orcid"))
            if norm_o:
                o_ref = URIRef(norm_o)
                orcid_uris.append(o_ref)
                prov_g.add((assertion_uri, URIRef(f"{PROV_NS}wasAttributedTo"), o_ref))
            elif auth.get("iri"):
                prov_g.add((assertion_uri, URIRef(f"{PROV_NS}wasAttributedTo"), URIRef(auth["iri"])))
    if not orcid_uris:
        prov_g.add((assertion_uri, URIRef(f"{PROV_NS}wasAttributedTo"), URIRef(publisher_uri)))

    pubinfo_g = ds.graph(pubinfo_uri)
    now_iso = datetime.now(timezone.utc).isoformat()
    pubinfo_g.add((np_uri, URIRef(f"{PROV_NS}generatedAtTime"), Literal(now_iso, datatype=XSD.dateTime)))
    creator_ref = orcid_uris[0] if orcid_uris else URIRef(publisher_uri)
    pubinfo_g.add((np_uri, URIRef(DCTERMS_CREATOR), creator_ref))
    pubinfo_g.add((np_uri, URIRef(f"{PAV_NS}createdBy"), creator_ref))
    if claim_data.get("created"):
        pubinfo_g.add((np_uri, URIRef(DCTERMS_CREATED), Literal(claim_data["created"])))

    return ds


async def _export_nanopub_impl(
    *,
    claim_iri: str,
    fmt: str,
    user: User,
    client: TriplestoreClient,
) -> Response:
    decoded = unquote(claim_iri).strip()
    if not _validate_iri(decoded):
        raise HTTPException(status_code=400, detail="Invalid claim IRI")
    clean_fmt = fmt.strip().lower()
    if clean_fmt not in ("trig", "json-ld", "jsonld"):
        raise HTTPException(status_code=400, detail="Format must be 'trig' or 'json-ld'")

    claim_ref = safe_iri(decoded)
    claim_sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX res: <{RES_NS}>
SELECT ?statement ?confidence ?rationale ?created ?paper WHERE {{
  GRAPH ?g {{ ?claim rdf:type <{RES_CLAIM}> . }}
  FILTER(?claim = {claim_ref} && ?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim <{RES_STATEMENT}> ?statement . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim <{RES_CONFIDENCE}> ?confidence . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim <{RES_RATIONALE}> ?rationale . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim dcterms:created ?created . }} }}
  OPTIONAL {{
    {{ GRAPH ?gp {{ ?claim <{RES_EXTRACTED_FROM}> ?paper . }} }}
    UNION
    {{ GRAPH ?gp {{ ?paper <{RES_HAS_CLAIM}> ?claim . }} }}
    FILTER(?gp IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
}}"""
    c_res = await client.query(claim_sparql)
    bindings = c_res.get("results", {}).get("bindings", [])
    if not bindings:
        raise HTTPException(status_code=404, detail=f"Claim not found: {decoded}")

    claim_data = {
        "statement": bindings[0].get("statement", {}).get("value", ""),
        "confidence": bindings[0].get("confidence", {}).get("value", ""),
        "rationale": bindings[0].get("rationale", {}).get("value", ""),
        "created": bindings[0].get("created", {}).get("value", ""),
    }
    paper_iris = list(dict.fromkeys(
        b.get("paper", {}).get("value", "")
        for b in bindings
        if b.get("paper", {}).get("value")
    ))
    papers = await _load_all_papers_with_authors(client, filter_iris=paper_iris) if paper_iris else []

    ev_sparql = f"""PREFIX res: <{RES_NS}>
SELECT DISTINCT ?ev ?polarity ?description ?strength WHERE {{
  {{
    GRAPH ?ge {{ ?ev <{RES_SUPPORTS}> {claim_ref} . }}
    BIND("supports" AS ?polarity)
  }} UNION {{
    GRAPH ?ge {{ {claim_ref} <{RES_SUPPORTED_BY}> ?ev . }}
    BIND("supports" AS ?polarity)
  }} UNION {{
    GRAPH ?ge {{ ?ev <{RES_REFUTES}> {claim_ref} . }}
    BIND("refutes" AS ?polarity)
  }} UNION {{
    GRAPH ?ge {{ {claim_ref} <{RES_REFUTED_BY}> ?ev . }}
    BIND("refutes" AS ?polarity)
  }}
  FILTER(?ge IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?ev <{RES_DESCRIPTION}> ?description . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?ev <{RES_STRENGTH}> ?strength . }} }}
}}"""
    ev_res = await client.query(ev_sparql)
    evidence_items = [
        {
            "iri": b.get("ev", {}).get("value", ""),
            "polarity": b.get("polarity", {}).get("value", "supports"),
            "description": b.get("description", {}).get("value", ""),
            "strength": b.get("strength", {}).get("value", ""),
        }
        for b in ev_res.get("results", {}).get("bindings", [])
        if b.get("ev", {}).get("value")
    ]

    ds = build_nanopub_dataset(
        claim_iri=decoded,
        claim_data=claim_data,
        papers=papers,
        evidence_items=evidence_items,
        publisher_uri=f"urn:sempkm:user:{user.id}",
    )

    if clean_fmt in ("json-ld", "jsonld"):
        serialized = ds.serialize(format="json-ld", indent=2)
        return Response(
            content=serialized,
            media_type="application/ld+json",
            headers={"Content-Disposition": 'inline; filename="nanopub.jsonld"'},
        )
    serialized = ds.serialize(format="trig")
    return Response(
        content=serialized,
        media_type="application/trig; charset=utf-8",
        headers={"Content-Disposition": 'inline; filename="nanopub.trig"'},
    )


@research_router.get("/nanopub")
async def export_nanopub_query(
    iri: str = Query(...),
    format: str = Query(default="trig"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> Response:
    """Export a res:Claim as a Nanopublication (query parameter variant)."""
    return await _export_nanopub_impl(claim_iri=iri, fmt=format, user=user, client=client)


@research_router.get("/nanopub/{claim_iri:path}")
async def export_nanopub_path(
    claim_iri: str,
    format: str = Query(default="trig"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> Response:
    """Export a res:Claim as a Nanopublication (TriG or JSON-LD)."""
    return await _export_nanopub_impl(claim_iri=claim_iri, fmt=format, user=user, client=client)


# ---------------------------------------------------------------------------
# Literature Matrix (Papers x Research Questions / Claims / Methodology / Strength)
# ---------------------------------------------------------------------------


async def build_literature_matrix_data(
    client: TriplestoreClient,
    *,
    question_iri: str = "",
    confidence: str = "",
    methodology: str = "",
    only_gaps: bool = False,
) -> dict[str, Any]:
    """Query Research Graph and assemble Papers x RQ/Claims/Methodology/Strength matrix."""
    papers = await _load_all_papers_with_authors(client)

    rq_sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX res: <{RES_NS}>
SELECT ?rq ?question ?status ?context ?significance WHERE {{
  GRAPH ?g {{ ?rq rdf:type <{RES_RESEARCH_QUESTION}> . }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?rq <{RES_QUESTION}> ?question . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?rq <{RES_STATUS}> ?status . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?rq <{RES_CONTEXT}> ?context . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?rq <{RES_SIGNIFICANCE}> ?significance . }} }}
}}
ORDER BY ?question"""
    rq_res = await client.query(rq_sparql)
    questions_map: dict[str, dict[str, Any]] = {}
    for b in rq_res.get("results", {}).get("bindings", []):
        rq_iri = b.get("rq", {}).get("value", "")
        if rq_iri and rq_iri not in questions_map:
            questions_map[rq_iri] = {
                "iri": rq_iri,
                "question": b.get("question", {}).get("value", "") or rq_iri,
                "status": b.get("status", {}).get("value", "open"),
                "context": b.get("context", {}).get("value", ""),
                "significance": b.get("significance", {}).get("value", ""),
                "paper_count": 0,
                "claim_count": 0,
                "argument_count": 0,
            }

    claims_sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX res: <{RES_NS}>
SELECT DISTINCT ?claim ?statement ?confidence ?rationale ?paper ?directRq WHERE {{
  GRAPH ?g {{ ?claim rdf:type <{RES_CLAIM}> . }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim <{RES_STATEMENT}> ?statement . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim <{RES_CONFIDENCE}> ?confidence . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim <{RES_RATIONALE}> ?rationale . }} }}
  OPTIONAL {{
    {{ GRAPH ?gp {{ ?claim <{RES_EXTRACTED_FROM}> ?paper . }} }}
    UNION
    {{ GRAPH ?gp {{ ?paper <{RES_HAS_CLAIM}> ?claim . }} }}
    FILTER(?gp IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
  OPTIONAL {{
    GRAPH ?gq {{ ?claim <{RES_ADDRESSES_QUESTION}> ?directRq . }}
    FILTER(?gq IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
}}"""
    claims_res = await client.query(claims_sparql)
    claims_map: dict[str, dict[str, Any]] = {}
    for b in claims_res.get("results", {}).get("bindings", []):
        c_iri = b.get("claim", {}).get("value", "")
        if not c_iri:
            continue
        c_obj = claims_map.setdefault(c_iri, {
            "iri": c_iri,
            "statement": b.get("statement", {}).get("value", "") or c_iri,
            "confidence": b.get("confidence", {}).get("value", "") or "speculative",
            "rationale": b.get("rationale", {}).get("value", ""),
            "paper_iris": [],
            "question_iris": [],
            "supports": [],
            "refutes": [],
        })
        p_iri = b.get("paper", {}).get("value", "")
        if p_iri and p_iri not in c_obj["paper_iris"]:
            c_obj["paper_iris"].append(p_iri)
        dq = b.get("directRq", {}).get("value", "")
        if dq and dq not in c_obj["question_iris"]:
            c_obj["question_iris"].append(dq)

    ev_sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX res: <{RES_NS}>
SELECT DISTINCT ?ev ?description ?evidenceType ?methodology ?strength ?fromPaper ?supportsClaim ?refutesClaim WHERE {{
  GRAPH ?g {{ ?ev rdf:type <{RES_EVIDENCE}> . }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?ev <{RES_DESCRIPTION}> ?description . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?ev <{RES_EVIDENCE_TYPE}> ?evidenceType . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?ev <{RES_METHODOLOGY}> ?methodology . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?ev <{RES_STRENGTH}> ?strength . }} }}
  OPTIONAL {{ GRAPH ?gp {{ ?ev <{RES_FROM_PAPER}> ?fromPaper . }} FILTER(?gp IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>)) }}
  OPTIONAL {{
    {{ GRAPH ?gs {{ ?ev <{RES_SUPPORTS}> ?supportsClaim . }} }}
    UNION
    {{ GRAPH ?gs {{ ?supportsClaim <{RES_SUPPORTED_BY}> ?ev . }} }}
    FILTER(?gs IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
  OPTIONAL {{
    {{ GRAPH ?gr {{ ?ev <{RES_REFUTES}> ?refutesClaim . }} }}
    UNION
    {{ GRAPH ?gr {{ ?refutesClaim <{RES_REFUTED_BY}> ?ev . }} }}
    FILTER(?gr IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
}}"""
    ev_res = await client.query(ev_sparql)
    evidence_map: dict[str, dict[str, Any]] = {}
    for b in ev_res.get("results", {}).get("bindings", []):
        ev_iri = b.get("ev", {}).get("value", "")
        if not ev_iri:
            continue
        ev_obj = evidence_map.setdefault(ev_iri, {
            "iri": ev_iri,
            "description": b.get("description", {}).get("value", "") or ev_iri,
            "evidence_type": b.get("evidenceType", {}).get("value", ""),
            "methodology": b.get("methodology", {}).get("value", ""),
            "strength": b.get("strength", {}).get("value", ""),
            "from_paper": b.get("fromPaper", {}).get("value", ""),
            "supports": [],
            "refutes": [],
        })
        sc = b.get("supportsClaim", {}).get("value", "")
        if sc and sc not in ev_obj["supports"]:
            ev_obj["supports"].append(sc)
            if sc in claims_map and ev_iri not in [e["iri"] for e in claims_map[sc]["supports"]]:
                claims_map[sc]["supports"].append(ev_obj)
        rc = b.get("refutesClaim", {}).get("value", "")
        if rc and rc not in ev_obj["refutes"]:
            ev_obj["refutes"].append(rc)
            if rc in claims_map and ev_iri not in [e["iri"] for e in claims_map[rc]["refutes"]]:
                claims_map[rc]["refutes"].append(ev_obj)

    arg_sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX res: <{RES_NS}>
SELECT DISTINCT ?arg ?thesis ?rq ?claim ?ev WHERE {{
  GRAPH ?g {{ ?arg rdf:type <{RES_ARGUMENT}> . }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?arg <{RES_THESIS}> ?thesis . }} }}
  OPTIONAL {{
    {{ GRAPH ?gq {{ ?arg <{RES_ADDRESSES}> ?rq . }} }}
    UNION
    {{ GRAPH ?gq {{ ?rq <{RES_HAS_ARGUMENT}> ?arg . }} }}
    FILTER(?gq IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
  OPTIONAL {{
    {{ GRAPH ?gc {{ ?arg <{RES_USES_CLAIM}> ?claim . }} }}
    UNION
    {{ GRAPH ?gc {{ ?claim <{RES_ADDRESSED_BY}> ?arg . }} }}
    FILTER(?gc IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
  OPTIONAL {{
    GRAPH ?ge {{ ?arg <{RES_USES_EVIDENCE}> ?ev . }}
    FILTER(?ge IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
}}"""
    arg_res = await client.query(arg_sparql)
    args_seen: dict[str, set[str]] = {}
    for b in arg_res.get("results", {}).get("bindings", []):
        a_iri = b.get("arg", {}).get("value", "")
        rq_iri = b.get("rq", {}).get("value", "")
        c_iri = b.get("claim", {}).get("value", "")
        if a_iri and rq_iri and rq_iri in questions_map:
            args_seen.setdefault(rq_iri, set()).add(a_iri)
        if c_iri and c_iri in claims_map and rq_iri and rq_iri not in claims_map[c_iri]["question_iris"]:
            claims_map[c_iri]["question_iris"].append(rq_iri)

    for rq_iri, arg_set in args_seen.items():
        if rq_iri in questions_map:
            questions_map[rq_iri]["argument_count"] = len(arg_set)

    strength_rank = {"strong": 5, "moderate": 4, "preliminary": 3, "weak": 2, "anecdotal": 1}
    all_methodologies: set[str] = set()
    rows: list[dict[str, Any]] = []

    for p in papers:
        p_iri = p["iri"]
        p_claims = [c for c in claims_map.values() if p_iri in c["paper_iris"]]
        p_evidence = [e for e in evidence_map.values() if e.get("from_paper") == p_iri]

        # Also include evidence linked to this paper's claims
        ev_by_iri = {e["iri"]: e for e in p_evidence}
        for c in p_claims:
            for e in c["supports"] + c["refutes"]:
                ev_by_iri.setdefault(e["iri"], e)
        combined_ev = list(ev_by_iri.values())

        methodologies = sorted({
            e["methodology"].strip()
            for e in combined_ev
            if e.get("methodology") and e["methodology"].strip()
        })
        all_methodologies.update(methodologies)

        strengths = [e["strength"] for e in combined_ev if e.get("strength")]
        top_strength = max(strengths, key=lambda s: strength_rank.get(s, 0)) if strengths else "none"
        support_count = sum(len(c["supports"]) for c in p_claims)
        refute_count = sum(len(c["refutes"]) for c in p_claims)

        rq_iris_for_paper = list(dict.fromkeys(
            q_iri for c in p_claims for q_iri in c["question_iris"] if q_iri in questions_map
        ))
        rq_items = [questions_map[q_iri] for q_iri in rq_iris_for_paper]

        # Gap detection
        gaps: list[str] = []
        if not p_claims:
            gaps.append("no_claims")
        if any(not c["supports"] for c in p_claims):
            gaps.append("unsupported_claims")
        if any(c["supports"] and c["refutes"] for c in p_claims):
            gaps.append("contested_claims")
        if combined_ev and all(s in ("weak", "anecdotal", "preliminary") for s in strengths):
            gaps.append("weak_evidence_only")
        if p_claims and not rq_items:
            gaps.append("unmapped_to_question")

        # Apply filters
        if question_iri and question_iri not in rq_iris_for_paper:
            continue
        if confidence and not any(c["confidence"] == confidence for c in p_claims):
            continue
        if methodology and methodology not in methodologies:
            continue
        if only_gaps and not gaps:
            continue

        rows.append({
            "paper": p,
            "questions": rq_items,
            "claims": p_claims,
            "methodologies": methodologies,
            "strengths": strengths,
            "top_strength": top_strength,
            "support_count": support_count,
            "refute_count": refute_count,
            "gaps": gaps,
            "has_gap": bool(gaps),
        })

    # Update RQ coverage counts across all papers (unfiltered)
    for c in claims_map.values():
        for q_iri in c["question_iris"]:
            if q_iri in questions_map:
                questions_map[q_iri]["claim_count"] += 1
    for p in papers:
        p_claims = [c for c in claims_map.values() if p["iri"] in c["paper_iris"]]
        p_rqs = {q_iri for c in p_claims for q_iri in c["question_iris"]}
        for q_iri in p_rqs:
            if q_iri in questions_map:
                questions_map[q_iri]["paper_count"] += 1

    questions_list = list(questions_map.values())
    gap_papers_count = sum(1 for r in rows if r["has_gap"])
    rq_gaps_count = sum(1 for q in questions_list if q["argument_count"] == 0 and q["claim_count"] == 0)

    return {
        "rows": rows,
        "questions": questions_list,
        "methodologies": sorted(all_methodologies),
        "summary": {
            "total_papers": len(rows),
            "papers_with_gaps": gap_papers_count,
            "total_questions": len(questions_list),
            "unaddressed_questions": rq_gaps_count,
            "total_claims": len(claims_map),
        },
    }


@research_router.get("/literature-matrix")
async def literature_matrix_view(
    request: Request,
    format: str = Query(default="html"),
    question_iri: str = Query(default=""),
    confidence: str = Query(default=""),
    methodology: str = Query(default=""),
    only_gaps: bool = Query(default=False),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> Response:
    """Render or export the Literature Matrix (Papers x RQs / Claims / Methodology / Strength)."""
    clean_q = unquote(question_iri).strip() if question_iri else ""
    if clean_q and not _validate_iri(clean_q):
        raise HTTPException(status_code=400, detail="Invalid question_iri")

    data = await build_literature_matrix_data(
        client,
        question_iri=clean_q,
        confidence=confidence.strip(),
        methodology=methodology.strip(),
        only_gaps=only_gaps,
    )

    fmt = format.strip().lower()
    if fmt == "json":
        return JSONResponse(content=data)

    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow([
            "Paper Title",
            "Authors",
            "Year",
            "Venue",
            "DOI",
            "Research Questions",
            "Claims",
            "Methodologies",
            "Evidence Strength",
            "Support Count",
            "Refute Count",
            "Gap Flags",
        ])
        for row in data["rows"]:
            p = row["paper"]
            writer.writerow([
                p.get("title", ""),
                p.get("authors", ""),
                p.get("year", ""),
                p.get("venue", ""),
                p.get("doi", ""),
                "; ".join(q["question"] for q in row["questions"]),
                "; ".join(f"[{c['confidence']}] {c['statement']}" for c in row["claims"]),
                "; ".join(row["methodologies"]),
                row["top_strength"],
                row["support_count"],
                row["refute_count"],
                ", ".join(row["gaps"]),
            ])
        return Response(
            content=buf.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="literature-matrix.csv"'},
        )

    if fmt == "markdown":
        lines = [
            "# Literature Matrix",
            "",
            "| Paper | Year | Research Questions | Claims | Methodology | Top Strength | Support / Refute | Gaps |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for row in data["rows"]:
            p = row["paper"]
            rqs = "; ".join(q["question"] for q in row["questions"]) or "—"
            clms = "; ".join(f"**{c['confidence']}**: {c['statement']}" for c in row["claims"]) or "—"
            meths = "; ".join(row["methodologies"]) or "—"
            gaps = ", ".join(row["gaps"]) or "None"
            lines.append(
                f"| {p.get('title', '').replace('|', '/')} | {p.get('year', '') or '—'} | "
                f"{rqs.replace('|', '/')} | {clms.replace('|', '/')} | {meths.replace('|', '/')} | "
                f"{row['top_strength']} | +{row['support_count']} / -{row['refute_count']} | {gaps} |"
            )
        return Response(
            content="\n".join(lines) + "\n",
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="literature-matrix.md"'},
        )

    templates = request.app.state.templates
    ctx = {
        "request": request,
        "user": user,
        "active_page": "research",
        "matrix": data,
        "filters": {
            "question_iri": clean_q,
            "confidence": confidence.strip(),
            "methodology": methodology.strip(),
            "only_gaps": only_gaps,
        },
        "confidence_levels": sorted(ALLOWED_CONFIDENCE_LEVELS),
    }
    hx_target = request.headers.get("HX-Target", "")
    if request.headers.get("HX-Request") == "true":
        if hx_target == "literature-matrix-results":
            return templates.TemplateResponse(
                request,
                "browser/research_literature_matrix.html",
                ctx,
                block_name="matrix_results",
            )
        return templates.TemplateResponse(
            request,
            "browser/research_literature_matrix.html",
            ctx,
            block_name="content",
        )
    return templates.TemplateResponse(
        request,
        "browser/research_literature_matrix.html",
        ctx,
    )


# ---------------------------------------------------------------------------
# Citation Network & Learning Metrics
# ---------------------------------------------------------------------------


async def build_citation_network_data(client: TriplestoreClient) -> dict[str, Any]:
    """Build directed graph (cito:cites / res:cites / res:supports / res:refutes) + learning metrics."""
    papers = await _load_all_papers_with_authors(client)
    paper_by_iri = {p["iri"]: p for p in papers}

    nodes: list[dict[str, Any]] = []
    node_ids: set[str] = set()
    edges: list[dict[str, Any]] = []
    edge_keys: set[tuple[str, str, str]] = set()

    for p in papers:
        node_ids.add(p["iri"])
        nodes.append({
            "id": p["iri"],
            "label": p["title"],
            "kind": "paper",
            "year": p.get("year", ""),
            "authors": p.get("authors", ""),
        })

    # Paper -> Paper citations (res:cites, res:citedBy inverse, cito:cites)
    cites_sparql = f"""PREFIX res: <{RES_NS}>
PREFIX cito: <http://purl.org/spar/cito/>
SELECT DISTINCT ?src ?dst ?kind WHERE {{
  {{
    GRAPH ?g {{ ?src <{RES_CITES}> ?dst . }}
    BIND("cites" AS ?kind)
  }} UNION {{
    GRAPH ?g {{ ?src <{CITO_CITES}> ?dst . }}
    BIND("cito:cites" AS ?kind)
  }} UNION {{
    GRAPH ?g {{ ?dst <{RES_CITED_BY}> ?src . }}
    BIND("cites" AS ?kind)
  }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
}}"""
    cites_res = await client.query(cites_sparql)
    citation_count = 0
    for b in cites_res.get("results", {}).get("bindings", []):
        src = b.get("src", {}).get("value", "")
        dst = b.get("dst", {}).get("value", "")
        kind = b.get("kind", {}).get("value", "cites")
        if src and dst and (src, dst, kind) not in edge_keys:
            edge_keys.add((src, dst, kind))
            edges.append({"source": src, "target": dst, "predicate": kind, "label": "cites"})
            citation_count += 1
            for endpoint in (src, dst):
                if endpoint not in node_ids:
                    node_ids.add(endpoint)
                    nodes.append({"id": endpoint, "label": endpoint, "kind": "paper"})

    # Claims & Evidence links
    claims_sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX res: <{RES_NS}>
SELECT DISTINCT ?claim ?statement ?confidence ?paper WHERE {{
  GRAPH ?g {{ ?claim rdf:type <{RES_CLAIM}> . }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim <{RES_STATEMENT}> ?statement . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?claim <{RES_CONFIDENCE}> ?confidence . }} }}
  OPTIONAL {{
    {{ GRAPH ?gp {{ ?claim <{RES_EXTRACTED_FROM}> ?paper . }} }}
    UNION
    {{ GRAPH ?gp {{ ?paper <{RES_HAS_CLAIM}> ?claim . }} }}
    FILTER(?gp IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
}}"""
    claims_res = await client.query(claims_sparql)
    claims_meta: dict[str, dict[str, Any]] = {}
    paper_claim_counts: dict[str, int] = {p["iri"]: 0 for p in papers}
    for b in claims_res.get("results", {}).get("bindings", []):
        c_iri = b.get("claim", {}).get("value", "")
        if not c_iri:
            continue
        c_obj = claims_meta.setdefault(c_iri, {
            "iri": c_iri,
            "statement": b.get("statement", {}).get("value", "") or c_iri,
            "confidence": b.get("confidence", {}).get("value", "") or "speculative",
            "supports": [],
            "refutes": [],
            "strengths": [],
        })
        if c_iri not in node_ids:
            node_ids.add(c_iri)
            nodes.append({
                "id": c_iri,
                "label": c_obj["statement"],
                "kind": "claim",
                "confidence": c_obj["confidence"],
            })
        p_iri = b.get("paper", {}).get("value", "")
        if p_iri:
            paper_claim_counts[p_iri] = paper_claim_counts.get(p_iri, 0) + 1
            if (c_iri, p_iri, "extractedFrom") not in edge_keys:
                edge_keys.add((c_iri, p_iri, "extractedFrom"))
                edges.append({
                    "source": c_iri,
                    "target": p_iri,
                    "predicate": "extractedFrom",
                    "label": "extracted from",
                })

    ev_sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX res: <{RES_NS}>
SELECT DISTINCT ?ev ?description ?strength ?polarity ?claim WHERE {{
  GRAPH ?g {{ ?ev rdf:type <{RES_EVIDENCE}> . }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?ev <{RES_DESCRIPTION}> ?description . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?ev <{RES_STRENGTH}> ?strength . }} }}
  OPTIONAL {{
    {{ GRAPH ?gs {{ ?ev <{RES_SUPPORTS}> ?claim . }} BIND("supports" AS ?polarity) }}
    UNION
    {{ GRAPH ?gs {{ ?claim <{RES_SUPPORTED_BY}> ?ev . }} BIND("supports" AS ?polarity) }}
    UNION
    {{ GRAPH ?gs {{ ?ev <{RES_REFUTES}> ?claim . }} BIND("refutes" AS ?polarity) }}
    UNION
    {{ GRAPH ?gs {{ ?claim <{RES_REFUTED_BY}> ?ev . }} BIND("refutes" AS ?polarity) }}
    FILTER(?gs IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
}}"""
    ev_res = await client.query(ev_sparql)
    evidence_ids: set[str] = set()
    for b in ev_res.get("results", {}).get("bindings", []):
        ev_iri = b.get("ev", {}).get("value", "")
        if not ev_iri:
            continue
        evidence_ids.add(ev_iri)
        desc = b.get("description", {}).get("value", "") or ev_iri
        strength = b.get("strength", {}).get("value", "")
        polarity = b.get("polarity", {}).get("value", "")
        claim_iri = b.get("claim", {}).get("value", "")
        if ev_iri not in node_ids:
            node_ids.add(ev_iri)
            nodes.append({
                "id": ev_iri,
                "label": desc,
                "kind": "evidence",
                "strength": strength,
            })
        if claim_iri and polarity in ("supports", "refutes"):
            if claim_iri in claims_meta:
                if ev_iri not in claims_meta[claim_iri][polarity]:
                    claims_meta[claim_iri][polarity].append(ev_iri)
                if strength:
                    claims_meta[claim_iri]["strengths"].append(strength)
            if (ev_iri, claim_iri, polarity) not in edge_keys:
                edge_keys.add((ev_iri, claim_iri, polarity))
                edges.append({
                    "source": ev_iri,
                    "target": claim_iri,
                    "predicate": polarity,
                    "label": polarity,
                })

    # Annotations linked to papers (for "papers annotated but not integrated")
    ann_sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX res: <{RES_NS}>
SELECT DISTINCT ?ann ?paper ?promotedClaim WHERE {{
  GRAPH ?g {{ ?ann rdf:type <{OA_ANNOTATION}> ; <{RES_ANNOTATED_RESOURCE}> ?paper . }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?ann <{RES_PROMOTED_CLAIM}> ?promotedClaim . }} }}
}}"""
    ann_res = await client.query(ann_sparql)
    paper_ann_counts: dict[str, int] = {}
    paper_unpromoted_anns: dict[str, int] = {}
    for b in ann_res.get("results", {}).get("bindings", []):
        p_iri = b.get("paper", {}).get("value", "")
        if p_iri:
            paper_ann_counts[p_iri] = paper_ann_counts.get(p_iri, 0) + 1
            if not b.get("promotedClaim", {}).get("value"):
                paper_unpromoted_anns[p_iri] = paper_unpromoted_anns.get(p_iri, 0) + 1

    # Learning metric 1: Papers annotated (or with PDF/notes) but not integrated into claims
    papers_annotated_not_integrated: list[dict[str, Any]] = []
    for p in papers:
        p_iri = p["iri"]
        ann_cnt = paper_ann_counts.get(p_iri, 0)
        unprom_cnt = paper_unpromoted_anns.get(p_iri, 0)
        claim_cnt = paper_claim_counts.get(p_iri, 0)
        if (ann_cnt > 0 and claim_cnt == 0) or unprom_cnt > 0:
            papers_annotated_not_integrated.append({
                "iri": p_iri,
                "title": p["title"],
                "annotation_count": ann_cnt,
                "unpromoted_count": unprom_cnt,
                "claim_count": claim_cnt,
            })

    # Learning metric 2: Claims with weak, missing, or contested evidence
    claims_weak_or_contested: list[dict[str, Any]] = []
    for c in claims_meta.values():
        sup_n = len(c["supports"])
        ref_n = len(c["refutes"])
        strengths = c["strengths"]
        reasons: list[str] = []
        if sup_n > 0 and ref_n > 0:
            reasons.append("contested")
        if sup_n == 0:
            reasons.append("no_supporting_evidence")
        elif strengths and all(s in ("weak", "anecdotal", "preliminary") for s in strengths):
            reasons.append("weak_evidence_only")
        if reasons:
            claims_weak_or_contested.append({
                "iri": c["iri"],
                "statement": c["statement"],
                "confidence": c["confidence"],
                "support_count": sup_n,
                "refute_count": ref_n,
                "strengths": strengths,
                "reasons": reasons,
            })

    return {
        "nodes": nodes,
        "edges": edges,
        "metrics": {
            "total_papers": len(papers),
            "total_citations": citation_count,
            "total_claims": len(claims_meta),
            "total_evidence": len(evidence_ids),
            "papers_annotated_not_integrated": papers_annotated_not_integrated,
            "claims_weak_or_contested": claims_weak_or_contested,
        },
    }


@research_router.get("/citation-network")
async def citation_network_view(
    request: Request,
    format: str = Query(default="html"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> Response:
    """Render or return JSON for the Citation Network & Research Learning Metrics."""
    data = await build_citation_network_data(client)
    if format.strip().lower() == "json":
        return JSONResponse(content=data)

    templates = request.app.state.templates
    ctx = {
        "request": request,
        "user": user,
        "active_page": "research",
        "network": data,
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request,
            "browser/research_citation_network.html",
            ctx,
            block_name="content",
        )
    return templates.TemplateResponse(
        request,
        "browser/research_citation_network.html",
        ctx,
    )


# ---------------------------------------------------------------------------
# Draft-from-Graph Pipeline (Markdown / LaTeX / Quarto)
# ---------------------------------------------------------------------------


def synthesize_draft_from_graph(
    *,
    title: str,
    author: str,
    output_format: str,
    question: dict[str, Any] | None,
    arguments: list[dict[str, Any]],
    claims: list[dict[str, Any]],
    papers: list[dict[str, Any]],
) -> dict[str, Any]:
    """Synthesize a structured academic draft with inline citations and bibliography."""
    fmt = output_format.strip().lower()
    if fmt not in ("markdown", "latex", "quarto"):
        raise ValueError("Format must be markdown, latex, or quarto")

    paper_map = {p["iri"]: p for p in papers}
    # Ensure deterministic citation keys across referenced papers
    citekeys: dict[str, str] = {}
    used_keys: set[str] = set()
    for p in papers:
        ck = _make_citation_key(
            explicit_key=p.get("citation_key", ""),
            authors=p.get("authors", ""),
            year=p.get("year", ""),
            title=p.get("title", ""),
        )
        base = ck
        n = 2
        while ck in used_keys:
            ck = f"{base}{n}"
            n += 1
        used_keys.add(ck)
        citekeys[p["iri"]] = ck

    def _cite(p_iris: list[str]) -> str:
        keys = [citekeys[pi] for pi in p_iris if pi in citekeys]
        if not keys:
            return ""
        if fmt == "latex":
            return r"\cite{" + ", ".join(keys) + "}"
        return "[" + "; ".join(f"@{k}" for k in keys) + "]"

    doc_title = title.strip() or (
        question["question"] if question and question.get("question") else "Research Synthesis Draft"
    )
    doc_author = author.strip() or "SemPKM Researcher"

    outline: list[dict[str, Any]] = [
        {"level": 1, "heading": doc_title, "summary": "Title & framing"},
        {"level": 2, "heading": "Research Question & Context", "summary": question.get("question", "Literature synthesis") if question else "Literature synthesis"},
        {"level": 2, "heading": "Arguments & Synthesis", "summary": f"{len(arguments)} argument(s)"},
        {"level": 2, "heading": "Claims & Empirical Evidence", "summary": f"{len(claims)} claim(s)"},
        {"level": 2, "heading": "References", "summary": f"{len(papers)} cited paper(s)"},
    ]

    lines: list[str] = []
    if fmt == "quarto":
        lines.extend([
            "---",
            f'title: "{doc_title.replace(chr(34), chr(39))}"',
            f'author: "{doc_author.replace(chr(34), chr(39))}"',
            f'date: "{datetime.now(timezone.utc).date().isoformat()}"',
            "format: html",
            "bibliography: references.bib",
            "---",
            "",
            f"# {doc_title}",
            "",
        ])
    elif fmt == "latex":
        lines.extend([
            r"\documentclass{article}",
            r"\usepackage[utf8]{inputenc}",
            f"\\title{{{doc_title}}}",
            f"\\author{{{doc_author}}}",
            r"\begin{document}",
            r"\maketitle",
            "",
        ])
    else:
        lines.extend([
            f"# {doc_title}",
            "",
            f"*Author: {doc_author}*",
            "",
        ])

    # Section 1: Research Question & Context
    if fmt == "latex":
        lines.append(r"\section{Research Question and Context}")
    else:
        lines.append("## Research Question & Context")
    lines.append("")
    if question:
        lines.append(question.get("question", ""))
        if question.get("context"):
            lines.extend(["", question["context"]])
        if question.get("significance"):
            lines.extend(["", f"Significance: {question['significance']}"])
    else:
        lines.append("Synthesized from selected knowledge graph claims, evidence, and source papers.")
    lines.append("")

    # Section 2: Arguments & Synthesis
    if fmt == "latex":
        lines.append(r"\section{Arguments and Synthesis}")
    else:
        lines.append("## Arguments & Synthesis")
    lines.append("")
    if arguments:
        for arg in arguments:
            heading = arg.get("thesis") or "Argument"
            if fmt == "latex":
                lines.append(f"\\subsection{{{heading}}}")
            else:
                lines.append(f"### {heading}")
            if arg.get("summary"):
                lines.append(arg["summary"])
            lines.append("")
    else:
        lines.append("The following synthesis organizes extracted claims and empirical evidence across the selected literature.")
        lines.append("")

    # Section 3: Claims & Evidence
    if fmt == "latex":
        lines.append(r"\section{Claims and Empirical Evidence}")
    else:
        lines.append("## Claims & Empirical Evidence")
    lines.append("")
    for claim in claims:
        cite_str = _cite(claim.get("paper_iris") or [])
        stmt = claim.get("statement", "").strip()
        conf = claim.get("confidence", "speculative")
        bullet_line = f"{stmt} ({conf})"
        if cite_str:
            bullet_line += f" {cite_str}"
        if fmt == "latex":
            lines.append(f"\\subsection{{{stmt[:80]}}}")
            lines.append(bullet_line)
        else:
            lines.append(f"### {stmt}")
            lines.append(f"- **Confidence:** `{conf}` {cite_str}".strip())
        if claim.get("rationale"):
            lines.append(f"  {claim['rationale']}")
        for ev in claim.get("supports") or []:
            ev_cite = _cite([ev["from_paper"]]) if ev.get("from_paper") else cite_str
            lines.append(
                f"- Supporting evidence ({ev.get('strength') or 'moderate'}): {ev.get('description', '')} {ev_cite}".strip()
            )
        for ev in claim.get("refutes") or []:
            ev_cite = _cite([ev["from_paper"]]) if ev.get("from_paper") else cite_str
            lines.append(
                f"- Counter-evidence ({ev.get('strength') or 'moderate'}): {ev.get('description', '')} {ev_cite}".strip()
            )
        lines.append("")

    # Section 4: References / Bibliography
    citations_meta: list[dict[str, str]] = []
    if fmt == "latex":
        lines.append(r"\section{References}")
        lines.append(r"\bibliographystyle{plain}")
        lines.append(r"\bibliography{references}")
        lines.append("")
        lines.append(r"\begin{thebibliography}{99}")
        for p in papers:
            ck = citekeys[p["iri"]]
            auth = p.get("authors") or "Unknown"
            yr = p.get("year") or "n.d."
            ttl = p.get("title") or p["iri"]
            ven = p.get("venue") or ""
            doi = p.get("doi") or ""
            ref_txt = f"{auth} ({yr}). {ttl}."
            if ven:
                ref_txt += f" {ven}."
            if doi:
                ref_txt += f" {doi}"
            lines.append(f"\\bibitem{{{ck}}} {ref_txt}")
            citations_meta.append({"citekey": ck, "title": ttl, "iri": p["iri"]})
        lines.append(r"\end{thebibliography}")
        lines.append(r"\end{document}")
    else:
        lines.append("## References")
        lines.append("")
        for p in papers:
            ck = citekeys[p["iri"]]
            auth = p.get("authors") or "Unknown"
            yr = p.get("year") or "n.d."
            ttl = p.get("title") or p["iri"]
            ven = p.get("venue") or ""
            doi = p.get("doi") or ""
            ref_txt = f"- `@{ck}` — {auth} ({yr}). *{ttl}*."
            if ven:
                ref_txt += f" {ven}."
            if doi:
                ref_txt += f" {doi}"
            lines.append(ref_txt)
            citations_meta.append({"citekey": ck, "title": ttl, "iri": p["iri"]})

    return {
        "format": fmt,
        "title": doc_title,
        "outline": outline,
        "content": "\n".join(lines).strip() + "\n",
        "bibtex": format_papers_bibtex(papers),
        "citations": citations_meta,
    }


async def _gather_draft_graph_context(
    client: TriplestoreClient,
    *,
    question_iri: str = "",
    claim_iris: list[str] | None = None,
    paper_iris: list[str] | None = None,
) -> dict[str, Any]:
    """Load selected (or all) ResearchQuestion, Arguments, Claims, Evidence, and Papers."""
    matrix = await build_literature_matrix_data(client)
    questions = matrix["questions"]
    selected_question = next((q for q in questions if q["iri"] == question_iri), None) if question_iri else None

    # Load arguments
    arg_sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX res: <{RES_NS}>
SELECT DISTINCT ?arg ?thesis ?summary ?rq ?claim WHERE {{
  GRAPH ?g {{ ?arg rdf:type <{RES_ARGUMENT}> . }}
  FILTER(?g IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?arg <{RES_THESIS}> ?thesis . }} }}
  OPTIONAL {{ GRAPH <{CURRENT_GRAPH}> {{ ?arg <{RES_SUMMARY}> ?summary . }} }}
  OPTIONAL {{
    {{ GRAPH ?gq {{ ?arg <{RES_ADDRESSES}> ?rq . }} }}
    UNION
    {{ GRAPH ?gq {{ ?rq <{RES_HAS_ARGUMENT}> ?arg . }} }}
    FILTER(?gq IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
  OPTIONAL {{
    {{ GRAPH ?gc {{ ?arg <{RES_USES_CLAIM}> ?claim . }} }}
    UNION
    {{ GRAPH ?gc {{ ?claim <{RES_ADDRESSED_BY}> ?arg . }} }}
    FILTER(?gc IN (<{CURRENT_GRAPH}>, <{INFERRED_GRAPH}>))
  }}
}}"""
    arg_res = await client.query(arg_sparql)
    args_map: dict[str, dict[str, Any]] = {}
    for b in arg_res.get("results", {}).get("bindings", []):
        a_iri = b.get("arg", {}).get("value", "")
        if not a_iri:
            continue
        a_obj = args_map.setdefault(a_iri, {
            "iri": a_iri,
            "thesis": b.get("thesis", {}).get("value", ""),
            "summary": b.get("summary", {}).get("value", ""),
            "rq_iris": [],
            "claim_iris": [],
        })
        rq_v = b.get("rq", {}).get("value", "")
        if rq_v and rq_v not in a_obj["rq_iris"]:
            a_obj["rq_iris"].append(rq_v)
        c_v = b.get("claim", {}).get("value", "")
        if c_v and c_v not in a_obj["claim_iris"]:
            a_obj["claim_iris"].append(c_v)

    all_claims_by_iri: dict[str, dict[str, Any]] = {}
    all_papers_by_iri: dict[str, dict[str, Any]] = {}
    for row in matrix["rows"]:
        p = row["paper"]
        all_papers_by_iri[p["iri"]] = p
        for c in row["claims"]:
            all_claims_by_iri[c["iri"]] = c

    # Also load claims not linked to a paper if any
    if claim_iris:
        selected_claims = [all_claims_by_iri[ci] for ci in claim_iris if ci in all_claims_by_iri]
    elif selected_question:
        q_args = [a for a in args_map.values() if selected_question["iri"] in a["rq_iris"]]
        q_claim_ids = {ci for a in q_args for ci in a["claim_iris"]}
        for c in all_claims_by_iri.values():
            if selected_question["iri"] in (c.get("question_iris") or []):
                q_claim_ids.add(c["iri"])
        selected_claims = [all_claims_by_iri[ci] for ci in q_claim_ids if ci in all_claims_by_iri]
        if not selected_claims:
            selected_claims = list(all_claims_by_iri.values())
    else:
        selected_claims = list(all_claims_by_iri.values())

    selected_args = (
        [a for a in args_map.values() if selected_question["iri"] in a["rq_iris"]]
        if selected_question
        else list(args_map.values())
    )

    ref_paper_iris: list[str] = list(paper_iris or [])
    for c in selected_claims:
        for pi in c.get("paper_iris") or []:
            if pi not in ref_paper_iris:
                ref_paper_iris.append(pi)
        for ev in (c.get("supports") or []) + (c.get("refutes") or []):
            fp = ev.get("from_paper")
            if fp and fp not in ref_paper_iris:
                ref_paper_iris.append(fp)

    selected_papers = (
        [all_papers_by_iri[pi] for pi in ref_paper_iris if pi in all_papers_by_iri]
        if ref_paper_iris
        else list(all_papers_by_iri.values())
    )

    return {
        "questions": questions,
        "all_claims": list(all_claims_by_iri.values()),
        "all_papers": list(all_papers_by_iri.values()),
        "selected_question": selected_question,
        "selected_arguments": selected_args,
        "selected_claims": selected_claims,
        "selected_papers": selected_papers,
    }


@research_router.get("/draft-from-graph", response_class=HTMLResponse)
async def draft_from_graph_page(
    request: Request,
    question_iri: str = Query(default=""),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
) -> HTMLResponse:
    """Render the Draft-from-Graph pipeline workspace."""
    clean_q = unquote(question_iri).strip() if question_iri else ""
    if clean_q and not _validate_iri(clean_q):
        raise HTTPException(status_code=400, detail="Invalid question_iri")

    graph_ctx = await _gather_draft_graph_context(client, question_iri=clean_q)
    templates = request.app.state.templates
    ctx = {
        "request": request,
        "user": user,
        "active_page": "research",
        "questions": graph_ctx["questions"],
        "claims": graph_ctx["all_claims"],
        "papers": graph_ctx["all_papers"],
        "selected_question_iri": clean_q,
        "draft": None,
        "saved_iri": None,
    }
    if request.headers.get("HX-Request") == "true":
        return templates.TemplateResponse(
            request,
            "browser/research_draft_from_graph.html",
            ctx,
            block_name="content",
        )
    return templates.TemplateResponse(
        request,
        "browser/research_draft_from_graph.html",
        ctx,
    )


@research_router.post("/draft-from-graph")
async def generate_draft_from_graph(
    request: Request,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    label_service: LabelService = Depends(get_label_service),
    validation_queue: AsyncValidationQueue = Depends(get_validation_queue),
    shapes_service: ShapesService = Depends(get_shapes_service),
) -> Response:
    """Synthesize a Markdown, LaTeX, or Quarto draft from the research knowledge graph."""
    content_type = request.headers.get("content-type", "").lower()
    is_json_request = "application/json" in content_type

    if is_json_request:
        try:
            data = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Invalid JSON payload") from exc
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="Request body must be a JSON object")
        question_iri = unquote(str(data.get("question_iri") or "").strip())
        raw_claims = data.get("claim_iris") or []
        claim_iris = [unquote(str(c).strip()) for c in raw_claims if str(c).strip()] if isinstance(raw_claims, list) else []
        raw_papers = data.get("paper_iris") or []
        paper_iris = [unquote(str(p).strip()) for p in raw_papers if str(p).strip()] if isinstance(raw_papers, list) else []
        output_format = str(data.get("format") or "markdown").strip().lower()
        title = str(data.get("title") or "").strip()
        author = str(data.get("author") or user.email or "SemPKM Researcher").strip()
        save_as_object = bool(data.get("save_as_object", False))
        download = bool(data.get("download", False))
    else:
        form = await request.form()
        question_iri = unquote(str(form.get("question_iri") or "").strip())
        claim_iris = [unquote(str(c).strip()) for c in form.getlist("claim_iris") if str(c).strip()]
        paper_iris = [unquote(str(p).strip()) for p in form.getlist("paper_iris") if str(p).strip()]
        output_format = str(form.get("format") or "markdown").strip().lower()
        title = str(form.get("title") or "").strip()
        author = str(form.get("author") or user.email or "SemPKM Researcher").strip()
        save_as_object = str(form.get("save_as_object") or "").lower() in ("1", "true", "on", "yes")
        download = str(form.get("download") or "").lower() in ("1", "true", "on", "yes")

    if question_iri and not _validate_iri(question_iri):
        raise HTTPException(status_code=400, detail="Invalid question_iri")
    for ci in claim_iris:
        if not _validate_iri(ci):
            raise HTTPException(status_code=400, detail=f"Invalid claim IRI: {ci}")
    for pi in paper_iris:
        if not _validate_iri(pi):
            raise HTTPException(status_code=400, detail=f"Invalid paper IRI: {pi}")
    if output_format not in ("markdown", "latex", "quarto"):
        raise HTTPException(status_code=400, detail="Format must be markdown, latex, or quarto")

    graph_ctx = await _gather_draft_graph_context(
        client,
        question_iri=question_iri,
        claim_iris=claim_iris or None,
        paper_iris=paper_iris or None,
    )

    draft = synthesize_draft_from_graph(
        title=title,
        author=author,
        output_format=output_format,
        question=graph_ctx["selected_question"],
        arguments=graph_ctx["selected_arguments"],
        claims=graph_ctx["selected_claims"],
        papers=graph_ctx["selected_papers"],
    )

    saved_iri: str | None = None
    event_iri_str: str | None = None
    if save_as_object:
        ns = settings.base_namespace
        batch_types: dict[str, list[str] | str] = {}
        create_op = await dispatch(
            ObjectCreateCommand(
                command="object.create",
                params=ObjectCreateParams(
                    type=BPKM_NOTE,
                    properties={
                        DCTERMS_TITLE: draft["title"],
                        DCTERMS_CREATED: datetime.now(timezone.utc).date().isoformat(),
                    },
                ),
            ),
            ns,
            client=client,
            shapes_service=shapes_service,
            batch_types=batch_types,
        )
        saved_iri = create_op.affected_iris[0]
        body_op = await dispatch(
            BodySetCommand(
                command="body.set",
                params=BodySetParams(
                    iri=saved_iri,
                    body=draft["content"],
                    predicate=SEMPKM_BODY,
                ),
            ),
            ns,
            client=client,
        )
        event_store = EventStore(client)
        event_result = await event_store.commit(
            [create_op, body_op],
            performed_by=URIRef(f"urn:sempkm:user:{user.id}"),
            performed_by_role=user.role,
        )
        event_iri_str = str(event_result.event_iri)
        label_service.invalidate(event_result.affected_iris)
        await validation_queue.enqueue(
            event_iri=event_iri_str,
            timestamp=event_result.timestamp,
        )

    if download:
        ext_map = {"markdown": "md", "latex": "tex", "quarto": "qmd"}
        media_map = {
            "markdown": "text/markdown; charset=utf-8",
            "latex": "application/x-tex; charset=utf-8",
            "quarto": "text/markdown; charset=utf-8",
        }
        ext = ext_map[output_format]
        return Response(
            content=draft["content"],
            media_type=media_map[output_format],
            headers={"Content-Disposition": f'attachment; filename="research-draft.{ext}"'},
        )

    if request.headers.get("HX-Request") == "true":
        templates = request.app.state.templates
        return templates.TemplateResponse(
            request,
            "browser/research_draft_from_graph.html",
            {
                "request": request,
                "user": user,
                "active_page": "research",
                "questions": graph_ctx["questions"],
                "claims": graph_ctx["all_claims"],
                "papers": graph_ctx["all_papers"],
                "selected_question_iri": question_iri,
                "draft": draft,
                "saved_iri": saved_iri,
                "event_iri": event_iri_str,
            },
            block_name="draft_output",
        )

    return JSONResponse(
        content={
            "ok": True,
            **draft,
            "savedIri": saved_iri,
            "eventIri": event_iri_str,
        },
        status_code=201 if saved_iri else 200,
    )
