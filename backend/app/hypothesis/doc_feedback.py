"""Beta documentation annotation feedback loop: canonical URIs, commit provenance,
selector-first fuzzy re-anchoring, opt-in shared graph publishing, and clustered triage.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import re
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from rdflib import Literal, URIRef
from rdflib.namespace import RDF, XSD

from app._version import get_build_info
from app.commands.dispatcher import dispatch
from app.commands.schemas import ObjectUpsertCommand, ObjectUpsertParams
from app.config import settings
from app.events.store import EventStore, Operation
from app.federation.service import FederationService
from app.rdf.namespaces import CURRENT_GRAPH, DCTERMS, FEDERATION_GRAPH, SEMPKM
from app.services.labels import LabelService
from app.services.shapes import ShapesService
from app.sparql.builder import safe_iri, sparql_escape_string
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Canonical Guide & RDF Vocabulary Constants
# ---------------------------------------------------------------------------

CANONICAL_GUIDE_BASE_URL = "https://docs.sempkm.metacoding.io/guide"
DOC_URN_PREFIX = "urn:sempkm:doc:"
SHARED_DOCS_FEEDBACK_PREFIX = "urn:sempkm:shared:docs-feedback-"

OA_NS = "http://www.w3.org/ns/oa#"
OA_ANNOTATION = f"{OA_NS}Annotation"
OA_SPECIFIC_RESOURCE = f"{OA_NS}SpecificResource"
OA_TEXT_QUOTE_SELECTOR = f"{OA_NS}TextQuoteSelector"
OA_TEXT_POSITION_SELECTOR = f"{OA_NS}TextPositionSelector"
OA_HAS_TARGET = f"{OA_NS}hasTarget"
OA_HAS_SOURCE = f"{OA_NS}hasSource"
OA_HAS_SELECTOR = f"{OA_NS}hasSelector"
OA_EXACT = f"{OA_NS}exact"
OA_PREFIX = f"{OA_NS}prefix"
OA_SUFFIX = f"{OA_NS}suffix"
OA_START = f"{OA_NS}start"
OA_END = f"{OA_NS}end"
OA_BODY_VALUE = f"{OA_NS}bodyValue"
OA_MOTIVATED_BY = f"{OA_NS}motivatedBy"
OA_REPLYING = f"{OA_NS}replying"

SEMPKM_VOCAB_NS = "urn:sempkm:vocab:"
SEMPKM_DOCS_COMMIT = f"{SEMPKM_VOCAB_NS}docsCommit"
SEMPKM_DOC_SLUG = f"{SEMPKM_VOCAB_NS}docSlug"
SEMPKM_DOC_URI = f"{SEMPKM_VOCAB_NS}docUri"
SEMPKM_FEEDBACK_STATUS = f"{SEMPKM_VOCAB_NS}feedbackStatus"
SEMPKM_ANCHOR_STATUS = f"{SEMPKM_VOCAB_NS}anchorStatus"
SEMPKM_CLUSTER_ID = f"{SEMPKM_VOCAB_NS}clusterId"
SEMPKM_REPLIED_TO = f"{SEMPKM_VOCAB_NS}repliedTo"
SEMPKM_DOC_FEEDBACK_CLUSTER_TYPE = f"{SEMPKM_VOCAB_NS}DocFeedbackCluster"

RES_TARGET_URI = "urn:sempkm:model:research:targetUri"
RES_ANNOTATED_RESOURCE = "urn:sempkm:model:research:annotatedResource"
RES_PROMOTED_CLAIM = "urn:sempkm:model:research:promotedClaim"
RES_PROMOTED_EVIDENCE = "urn:sempkm:model:research:promotedEvidence"
RES_HYPOTHESIS_GROUP = "urn:sempkm:model:research:hypothesisGroup"
BPKM_TAGS = "urn:sempkm:model:basic-pkm:tags"

SEMPKM_HYPOTHESIS_ID = "urn:sempkm:hypothesisId"
SEMPKM_HYPOTHESIS_UPDATED = "urn:sempkm:hypothesisUpdated"

DCTERMS_TITLE = str(DCTERMS.title)
DCTERMS_CREATOR = str(DCTERMS.creator)
DCTERMS_CREATED = str(DCTERMS.created)
DCTERMS_MODIFIED = str(DCTERMS.modified)

VALID_FEEDBACK_STATUSES: frozenset[str] = frozenset(
    {"open", "responded", "verify_close", "closed"}
)
PASSAGE_REWRITTEN_LABEL = "Passage Rewritten — Verify & Close"
REANCHOR_FUZZY_THRESHOLD = 0.78
CLUSTER_JACCARD_THRESHOLD = 0.35

# Private predicates that must NEVER be copied to shared doc-feedback graphs
_PRIVATE_ANNOTATION_PREDICATES: frozenset[str] = frozenset(
    {
        RES_ANNOTATED_RESOURCE,
        RES_PROMOTED_CLAIM,
        RES_PROMOTED_EVIDENCE,
    }
)

def _resolve_repo_and_guide_dir() -> tuple[Path, Path]:
    here = Path(__file__).resolve()
    for ancestor in here.parents:
        candidate = ancestor / "docs" / "guide"
        if candidate.is_dir():
            return (ancestor, candidate)
    root = here.parents[3]
    return (root, root / "docs" / "guide")


REPO_ROOT, GUIDE_DIR = _resolve_repo_and_guide_dir()
_LEGACY_MAP_PATH = GUIDE_DIR / "legacy-chapter-map.json"

_NUMBER_PREFIX_RE = re.compile(r"^\d{2}-")
_SAFE_DOC_SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class ReanchorResult(dict):
    """Dictionary-and-attribute accessible result from ``reanchor_doc_annotation``."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


# ---------------------------------------------------------------------------
# Guide Slugs, Legacy Chapter Map & Commit Provenance
# ---------------------------------------------------------------------------


def load_legacy_chapter_map() -> dict[str, str]:
    """Load ``docs/guide/legacy-chapter-map.json`` (``{old_stem: current_filename}``)."""
    try:
        raw = json.loads(_LEGACY_MAP_PATH.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(k): str(v) for k, v in raw.items()}
    except (OSError, ValueError):
        pass
    return {}


def extract_guide_slug(filename_or_slug: str) -> str:
    """Derive chapter-number-independent canonical slug from a guide filename or slug.

    Examples:
        ``28-spatial-canvas.md`` -> ``spatial-canvas``
        ``/guide/50-federation.md`` -> ``federation``
        ``spatial-canvas`` -> ``spatial-canvas``
        ``appendix-a-environment-variables.md`` -> ``appendix-a-environment-variables``
        ``model-ppv.md`` -> ``model-ppv``
    """
    cleaned = unquote(str(filename_or_slug or "")).strip()
    cleaned = cleaned.split("#", 1)[0].split("?", 1)[0].rstrip("/")
    if "/" in cleaned:
        cleaned = cleaned.rsplit("/", 1)[-1]
    if cleaned.endswith(".md"):
        cleaned = cleaned[:-3]
    cleaned = _NUMBER_PREFIX_RE.sub("", cleaned)
    return cleaned


def canonical_doc_urn(slug: str) -> str:
    """Return canonical SemPKM doc URN ``urn:sempkm:doc:<slug>``."""
    clean_slug = extract_guide_slug(slug)
    return f"{DOC_URN_PREFIX}{clean_slug}"


def canonical_doc_url(slug: str) -> str:
    """Return canonical public URL ``https://docs.sempkm.metacoding.io/guide/<slug>``."""
    clean_slug = extract_guide_slug(slug)
    return f"{CANONICAL_GUIDE_BASE_URL}/{clean_slug}"


def get_docs_commit_sha() -> str:
    """Resolve current docs git commit SHA with clean fallback ``'unknown'``."""
    try:
        info = get_build_info()
        sha = str(info.get("git_sha") or "").strip()
        if sha:
            return sha
    except Exception:
        pass

    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        if proc.returncode == 0:
            sha = proc.stdout.strip()
            if sha:
                return sha
    except (OSError, subprocess.SubprocessError):
        pass

    return "unknown"


def _is_safe_guide_identifier(raw: str) -> bool:
    """Return True if ``raw`` is a safe relative guide identifier (no traversal/escape)."""
    if not raw or "\x00" in raw or "\\" in raw:
        return False
    if raw.startswith("/") or Path(raw).is_absolute():
        return False
    if ".." in raw or ".." in Path(raw).parts:
        return False
    return True


def _is_contained_in_guide_dir(candidate: str) -> bool:
    """Verify ``candidate`` resolves strictly inside ``GUIDE_DIR.resolve()``."""
    if not _is_safe_guide_identifier(candidate):
        return False
    guide_root = GUIDE_DIR.resolve()
    try:
        resolved = (guide_root / candidate).resolve()
    except (OSError, ValueError):
        return False
    return resolved != guide_root and resolved.is_relative_to(guide_root)


def resolve_guide_filename(
    identifier: str,
    guide_filenames: list[str],
    legacy_map: dict[str, str] | None = None,
) -> tuple[str | None, bool]:
    """Resolve a guide filename, legacy stem, or numberless canonical slug.

    Returns ``(resolved_filename, is_legacy_redirect)``.
    """
    raw_input = str(identifier or "")
    if "\x00" in raw_input or "\\" in raw_input:
        return (None, False)

    raw = unquote(raw_input).strip()
    if raw.startswith("/"):
        return (None, False)
    raw = raw.rstrip("/")
    if not _is_safe_guide_identifier(raw):
        return (None, False)

    lmap = legacy_map if legacy_map is not None else load_legacy_chapter_map()
    stem = raw[:-3] if raw.endswith(".md") else raw
    legacy_target = lmap.get(stem)
    if legacy_target and _is_contained_in_guide_dir(legacy_target):
        return (legacy_target, True)

    known_set = set(guide_filenames)
    if raw in known_set and _is_contained_in_guide_dir(raw):
        return (raw, False)
    if f"{raw}.md" in known_set and _is_contained_in_guide_dir(f"{raw}.md"):
        return (f"{raw}.md", False)

    target_slug = extract_guide_slug(raw)
    if target_slug and _is_safe_guide_identifier(target_slug):
        slug_map: dict[str, str] = {}
        for fname in guide_filenames:
            slug_map[extract_guide_slug(fname)] = fname
        if target_slug in slug_map:
            mapped = slug_map[target_slug]
            if _is_contained_in_guide_dir(mapped):
                return (mapped, False)

    # Check on disk as fallback for unlisted guide markdown files
    guide_root = GUIDE_DIR.resolve()
    for candidate in (raw, f"{raw}.md"):
        if not candidate.endswith(".md") or not _is_safe_guide_identifier(candidate):
            continue
        try:
            cand_path = (guide_root / candidate).resolve()
        except (OSError, ValueError):
            continue
        if cand_path != guide_root and cand_path.is_relative_to(guide_root) and cand_path.is_file():
            return (cand_path.relative_to(guide_root).as_posix(), False)

    return (None, False)


def normalize_doc_uri(
    raw_uri: str | None,
    legacy_map: dict[str, str] | None = None,
) -> tuple[str | None, str | None]:
    """Normalize any SemPKM guide URL or URN to ``(urn:sempkm:doc:<slug>, slug)``.

    Recognizes:
    - ``urn:sempkm:doc:<slug>`` (and legacy chapter stems inside it)
    - ``https://docs.sempkm.metacoding.io/guide/<slug-or-filename>``
    - ``http(s)://localhost:*/guide/...`` and ``*/docs/guide/...``
    - Static viewer deep links ``*/docs/guide/index.html#<chapter-or-slug>``
    - Legacy renumbered stems resolved via ``docs/guide/legacy-chapter-map.json``

    Returns ``(None, None)`` for non-guide URLs (e.g. DOIs, external web articles).
    """
    text = str(raw_uri or "").strip()
    if not text:
        return (None, None)

    lmap = legacy_map if legacy_map is not None else load_legacy_chapter_map()

    if text.startswith(DOC_URN_PREFIX):
        rest = text[len(DOC_URN_PREFIX):].strip()
        stem = rest[:-3] if rest.endswith(".md") else rest
        if stem in lmap:
            rest = lmap[stem]
        slug = extract_guide_slug(rest)
        if slug and _SAFE_DOC_SLUG_RE.match(slug):
            return (f"{DOC_URN_PREFIX}{slug}", slug)
        return (None, None)

    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https"):
        return (None, None)

    netloc = parsed.netloc.lower()
    path = parsed.path or ""
    candidate = ""

    if netloc == "docs.sempkm.metacoding.io" and "/guide/" in path:
        candidate = path.split("/guide/", 1)[1]
    elif "/docs/guide/" in path:
        candidate = path.split("/docs/guide/", 1)[1]
    elif "/guide/" in path:
        candidate = path.split("/guide/", 1)[1]
    elif path.rstrip("/") in ("/docs/guide", "/guide"):
        candidate = ""
    else:
        return (None, None)

    candidate = candidate.strip("/")
    if not candidate or candidate == "index.html":
        frag = unquote(parsed.fragment or "").strip()
        if not frag:
            return (None, None)
        candidate = frag

    # Ignore nested non-markdown static assets if someone annotated an image
    if "/" in candidate:
        candidate = candidate.rsplit("/", 1)[-1]
    if any(candidate.lower().endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".svg", ".css", ".js")):
        return (None, None)

    stem = candidate[:-3] if candidate.endswith(".md") else candidate
    if stem in lmap:
        candidate = lmap[stem]

    slug = extract_guide_slug(candidate)
    if not slug or not _SAFE_DOC_SLUG_RE.match(slug):
        return (None, None)

    return (f"{DOC_URN_PREFIX}{slug}", slug)


# ---------------------------------------------------------------------------
# Selector-First Fuzzy Re-Anchoring & Commit Drift Detection
# ---------------------------------------------------------------------------


def _nearest_heading(markdown_text: str, char_offset: int | None) -> str | None:
    """Return the nearest preceding Markdown heading at ``char_offset``."""
    if not markdown_text or char_offset is None or char_offset < 0:
        return None
    prefix = markdown_text[:char_offset]
    last_heading: str | None = None
    for line in prefix.splitlines():
        m = _HEADING_RE.match(line.strip())
        if m:
            last_heading = m.group(2).strip()
    return last_heading


def _context_score(markdown_text: str, idx: int, exact_len: int, prefix: str, suffix: str) -> float:
    score = 0.0
    if prefix:
        win_before = markdown_text[max(0, idx - len(prefix) - 16) : idx]
        if win_before.endswith(prefix):
            score += 2.0
        elif prefix in win_before:
            score += 1.2
        else:
            tail = win_before[-len(prefix) :] if win_before else ""
            score += difflib.SequenceMatcher(None, prefix, tail).ratio()
    if suffix:
        end_idx = idx + exact_len
        win_after = markdown_text[end_idx : end_idx + len(suffix) + 16]
        if win_after.startswith(suffix):
            score += 2.0
        elif suffix in win_after:
            score += 1.2
        else:
            head = win_after[: len(suffix)] if win_after else ""
            score += difflib.SequenceMatcher(None, suffix, head).ratio()
    return score


def reanchor_doc_annotation(
    markdown_text: str,
    exact: str,
    prefix: str = "",
    suffix: str = "",
    annotation_commit: str | None = None,
    current_commit: str | None = None,
) -> ReanchorResult:
    """Re-anchor a W3C TextQuoteSelector against current Markdown content.

    Resolution order:
    1. Exact match (``exact in markdown_text``), disambiguated by ``prefix``/``suffix``.
    2. Sliding-window ``difflib.SequenceMatcher`` fuzzy match (``>= 0.78`` -> ``fuzzy_reanchored``).
    3. Below ``0.78`` across commit drift (``annotation_commit != current_commit``)
       -> ``passage_rewritten`` (``"Passage Rewritten — Verify & Close"``).
    """
    text = markdown_text or ""
    quote = exact or ""
    ann_sha = (annotation_commit or "").strip()
    cur_sha = (current_commit or "").strip()
    commit_drifted = bool(ann_sha and cur_sha and ann_sha != cur_sha)

    if not text or not quote:
        if commit_drifted:
            return ReanchorResult(
                anchor_status="passage_rewritten",
                label=PASSAGE_REWRITTEN_LABEL,
                score=0.0,
                start=None,
                end=None,
                matched_text="",
                heading=None,
                commit_drifted=True,
            )
        return ReanchorResult(
            anchor_status="unanchored",
            label="Unanchored",
            score=0.0,
            start=None,
            end=None,
            matched_text="",
            heading=None,
            commit_drifted=False,
        )

    # 1. Exact match + prefix/suffix context disambiguation
    exact_hits: list[int] = []
    search_from = 0
    while True:
        pos = text.find(quote, search_from)
        if pos == -1:
            break
        exact_hits.append(pos)
        search_from = pos + 1

    if exact_hits:
        best_idx = exact_hits[0]
        if len(exact_hits) > 1 and (prefix or suffix):
            best_idx = max(
                exact_hits,
                key=lambda idx: (_context_score(text, idx, len(quote), prefix, suffix), -idx),
            )
        end_idx = best_idx + len(quote)
        return ReanchorResult(
            anchor_status="exact",
            label="Anchored (Exact)",
            score=1.0,
            start=best_idx,
            end=end_idx,
            matched_text=quote,
            heading=_nearest_heading(text, best_idx),
            commit_drifted=commit_drifted,
        )

    # 2. Fuzzy sliding-window SequenceMatcher
    q_len = len(quote)
    best_ratio = 0.0
    best_span: tuple[int, int] | None = None

    candidate_spans: set[tuple[int, int]] = set()

    # Fast anchor via unchanged prefix + suffix if both exist nearby
    if prefix and suffix and prefix in text and suffix in text:
        p_idx = text.find(prefix)
        while p_idx != -1:
            span_start = p_idx + len(prefix)
            s_idx = text.find(suffix, span_start)
            if s_idx != -1 and 0 < (s_idx - span_start) <= max(q_len * 2, 400):
                candidate_spans.add((span_start, s_idx))
            p_idx = text.find(prefix, p_idx + 1)

    if len(text) <= q_len:
        candidate_spans.add((0, len(text)))
    else:
        step = max(1, min(12, q_len // 10))
        top_centers: list[tuple[float, int]] = []
        for start in range(0, len(text) - q_len + 1, step):
            window = text[start : start + q_len]
            sm = difflib.SequenceMatcher(None, quote, window)
            if sm.quick_ratio() < 0.62:
                continue
            r = sm.ratio()
            if r > best_ratio:
                best_ratio = r
                best_span = (start, start + q_len)
            if r >= 0.60:
                top_centers.append((r, start))

        # Tail window in case stride skipped the end
        tail_start = max(0, len(text) - q_len)
        top_centers.append((0.65, tail_start))

        # Refine around top candidate positions with varying lengths
        top_centers.sort(key=lambda pair: pair[0], reverse=True)
        for _, center in top_centers[:6]:
            s_min = max(0, center - step)
            s_max = min(len(text) - 1, center + step)
            for cand_len in (
                max(8, int(q_len * 0.85)),
                max(8, int(q_len * 0.93)),
                q_len,
                int(q_len * 1.07) + 1,
                int(q_len * 1.15) + 2,
            ):
                for s in range(s_min, s_max + 1, max(1, step // 4)):
                    e = min(len(text), s + cand_len)
                    if e > s:
                        candidate_spans.add((s, e))

    for s, e in candidate_spans:
        window = text[s:e]
        sm = difflib.SequenceMatcher(None, quote, window)
        if sm.quick_ratio() < best_ratio:
            continue
        r = sm.ratio()
        if r > best_ratio:
            best_ratio = r
            best_span = (s, e)

    if best_ratio >= REANCHOR_FUZZY_THRESHOLD and best_span is not None:
        s, e = best_span
        return ReanchorResult(
            anchor_status="fuzzy_reanchored",
            label="Fuzzy Re-Anchored",
            score=round(best_ratio, 4),
            start=s,
            end=e,
            matched_text=text[s:e],
            heading=_nearest_heading(text, s),
            commit_drifted=commit_drifted,
        )

    # 3. Below threshold
    if commit_drifted or (ann_sha != cur_sha and (ann_sha or cur_sha)):
        return ReanchorResult(
            anchor_status="passage_rewritten",
            label=PASSAGE_REWRITTEN_LABEL,
            score=round(best_ratio, 4),
            start=None,
            end=None,
            matched_text="",
            heading=None,
            commit_drifted=True,
        )

    return ReanchorResult(
        anchor_status="unanchored",
        label="Unanchored",
        score=round(best_ratio, 4),
        start=None,
        end=None,
        matched_text="",
        heading=None,
        commit_drifted=False,
    )


# ---------------------------------------------------------------------------
# Clustering & Markdown Loading Helpers
# ---------------------------------------------------------------------------


def _tokenize(text: str) -> set[str]:
    return {tok for tok in _TOKEN_RE.findall((text or "").lower()) if len(tok) >= 3}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _spans_overlap(a_start: int | None, a_end: int | None, b_start: int | None, b_end: int | None) -> bool:
    if a_start is None or a_end is None or b_start is None or b_end is None:
        return False
    return max(a_start, b_start) < min(a_end, b_end)


def _should_cluster_together(ann_a: dict[str, Any], ann_b: dict[str, Any]) -> bool:
    if ann_a["doc_slug"] != ann_b["doc_slug"]:
        return False

    h_a = (ann_a.get("heading") or "").strip().lower()
    h_b = (ann_b.get("heading") or "").strip().lower()
    if h_a and h_b and h_a == h_b:
        return True

    if _spans_overlap(
        ann_a.get("span_start"),
        ann_a.get("span_end"),
        ann_b.get("span_start"),
        ann_b.get("span_end"),
    ):
        return True

    tok_a = _tokenize(ann_a.get("exact") or "") or _tokenize(ann_a.get("comment") or "")
    tok_b = _tokenize(ann_b.get("exact") or "") or _tokenize(ann_b.get("comment") or "")
    if _jaccard(tok_a, tok_b) >= CLUSTER_JACCARD_THRESHOLD:
        return True

    return False


def _deterministic_cluster_id(doc_slug: str, members: list[dict[str, Any]]) -> str:
    # Prefer explicit cluster_id if any annotation already carries one
    for m in members:
        cid = str(m.get("cluster_id") or "").strip()
        if cid:
            return cid

    headings = sorted({(m.get("heading") or "").strip() for m in members if m.get("heading")})
    if headings:
        seed = f"{doc_slug}##{headings[0].lower()}"
    else:
        quotes = sorted({(m.get("exact") or m.get("comment") or m["iri"]).strip() for m in members})
        tokens = sorted(_tokenize(quotes[0]))[:8] if quotes else [members[0]["iri"]]
        seed = f"{doc_slug}|{' '.join(tokens) if tokens else quotes[0]}"
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:10]
    return f"{doc_slug}-{digest}"


def _read_guide_markdown(
    doc_slug: str,
    guide_filenames: list[str],
    legacy_map: dict[str, str],
    docs_overrides: dict[str, str] | None = None,
) -> str:
    if docs_overrides:
        if doc_slug in docs_overrides:
            return docs_overrides[doc_slug]
        urn = canonical_doc_urn(doc_slug)
        if urn in docs_overrides:
            return docs_overrides[urn]

    fname, _ = resolve_guide_filename(doc_slug, guide_filenames, legacy_map)
    if fname:
        path = GUIDE_DIR / fname
        if path.is_file():
            return path.read_text(encoding="utf-8")
    return ""


_IRI_OBJECT_PREDICATES: frozenset[str] = frozenset(
    {
        str(RDF.type),
        OA_HAS_TARGET,
        OA_HAS_SELECTOR,
        OA_HAS_SOURCE,
        OA_MOTIVATED_BY,
        SEMPKM_DOC_URI,
        SEMPKM_REPLIED_TO,
    }
)


def _sparql_term_from_binding(pred: str, binding: dict[str, Any]) -> URIRef | Literal:
    btype = binding.get("type")
    val = str(binding.get("value", ""))
    if btype == "uri":
        return URIRef(val)
    if btype == "literal":
        datatype = binding.get("datatype")
        lang = binding.get("xml:lang")
        if lang:
            return Literal(val, lang=lang)
        if datatype:
            return Literal(val, datatype=URIRef(datatype))
        return Literal(val)
    # Fallback when test SPARQL wrapper omits binding['type']
    if pred in _IRI_OBJECT_PREDICATES and val.startswith(("http://", "https://", "urn:")):
        return URIRef(val)
    return Literal(val)


# ---------------------------------------------------------------------------
# Service Class
# ---------------------------------------------------------------------------


class DocFeedbackService:
    """Manages opt-in shared doc-feedback publishing, clustering, replies, and triage."""

    def __init__(
        self,
        *,
        client: TriplestoreClient,
        label_service: LabelService | None = None,
        shapes_service: ShapesService | None = None,
        validation_queue: AsyncValidationQueue | None = None,
        guide_filenames: list[str] | None = None,
    ) -> None:
        self._client = client
        self._label_service = label_service
        self._shapes_service = shapes_service
        self._validation_queue = validation_queue
        self._guide_filenames = guide_filenames or self._discover_guide_filenames()
        self._legacy_map = load_legacy_chapter_map()

    @staticmethod
    def _discover_guide_filenames() -> list[str]:
        if not GUIDE_DIR.is_dir():
            return []
        return sorted(p.name for p in GUIDE_DIR.glob("*.md"))

    # ------------------------------------------------------------------
    # Opt-in Shared Feedback Graph Publishing
    # ------------------------------------------------------------------

    async def share_doc_annotations(
        self,
        *,
        user_id: uuid.UUID,
        user_role: str,
        annotation_iris: list[str] | None = None,
        share_all_doc_annotations: bool = False,
        shared_graph_iri: str | None = None,
        graph_name: str | None = None,
        maintainer_webid: str | None = None,
        notify_maintainer: bool = False,
    ) -> dict[str, Any]:
        """Copy ONLY consented ``urn:sempkm:doc:*`` annotations into a shared graph.

        Private PKM objects (``bpkm:Note``, ``res:Paper``, etc.), non-doc annotations,
        and private links (``res:annotatedResource``, ``res:promotedClaim``,
        ``res:promotedEvidence``) are strictly excluded.
        """
        requested = [iri.strip() for iri in (annotation_iris or []) if str(iri).strip()]
        for iri in requested:
            safe_iri(iri)

        if not requested and not share_all_doc_annotations:
            raise ValueError(
                "Explicit consent required: pass annotation_iris or set share_all_doc_annotations=True"
            )

        # Query all oa:Annotation items in urn:sempkm:current to validate doc-only scope
        raw_anns = await self._query_annotations_in_graph(CURRENT_GRAPH)
        by_iri = {item["iri"]: item for item in raw_anns}

        selected_iris: list[str] = []
        if requested:
            for iri in requested:
                item = by_iri.get(iri)
                if item is None:
                    raise ValueError(f"Annotation not found in current graph: {iri}")
                doc_urn, _ = normalize_doc_uri(
                    item.get("doc_uri") or item.get("has_source") or item.get("target_uri"),
                    self._legacy_map,
                )
                if not doc_urn:
                    raise ValueError(
                        f"Refused to share non-documentation resource {iri}: "
                        "only urn:sempkm:doc:* oa:Annotation records may be shared."
                    )
                if iri not in selected_iris:
                    selected_iris.append(iri)
        else:
            for item in raw_anns:
                if item.get("motivated_by") == OA_REPLYING:
                    continue
                doc_urn, _ = normalize_doc_uri(
                    item.get("doc_uri") or item.get("has_source") or item.get("target_uri"),
                    self._legacy_map,
                )
                if doc_urn and item["iri"] not in selected_iris:
                    selected_iris.append(item["iri"])

        if not selected_iris:
            raise ValueError("No eligible documentation annotations found to share")

        event_store = EventStore(self._client)
        user_iri = URIRef(f"urn:sempkm:user:{user_id}")
        user_webid = str(user_iri)

        # Resolve or create target shared graph (urn:sempkm:shared:docs-feedback-*)
        target_graph = (shared_graph_iri or "").strip()
        if target_graph:
            safe_iri(target_graph)
            if not target_graph.startswith("urn:sempkm:shared:"):
                raise ValueError("shared_graph_iri must be a urn:sempkm:shared:* graph")
        else:
            target_graph = f"{SHARED_DOCS_FEEDBACK_PREFIX}{uuid.uuid4().hex[:12]}"
            await self._ensure_shared_feedback_graph(
                graph_iri=target_graph,
                creator_webid=user_webid,
                name=graph_name or "Beta Docs Feedback",
            )

        # Collect ONLY annotation + SpecificResource + Selector triples (no private PKM triples)
        inserts: list[tuple] = []
        affected: list[str] = []
        for ann_iri in selected_iris:
            ann_triples, dep_iris = await self._collect_safe_annotation_triples(ann_iri)
            if not ann_triples:
                continue
            inserts.extend(ann_triples)
            affected.append(ann_iri)
            affected.extend(dep_iris)

        if not inserts:
            raise ValueError("No annotation triples collected for sharing")

        op = Operation(
            operation_type="hypothesis.docs_feedback.share",
            affected_iris=list(dict.fromkeys(affected)),
            description=(
                f"Share {len(selected_iris)} documentation annotation(s) "
                f"to {target_graph}"
            ),
            data_triples=[],
            materialize_inserts=inserts,
            materialize_deletes=[],
        )
        event_result = await event_store.commit(
            [op],
            performed_by=user_iri,
            performed_by_role=user_role,
            target_graph=target_graph,
        )
        event_iri = str(event_result.event_iri)

        # Optional non-fatal LDN notification to maintainer WebID/inbox
        ldn_notified = False
        ldn_status = "skipped"
        ldn_detail: str | None = None
        clean_maintainer = (maintainer_webid or "").strip()
        if notify_maintainer and clean_maintainer:
            try:
                fed = FederationService(self._client, event_store)
                await fed.send_notification(
                    recipient_handle=clean_maintainer,
                    notification_type="message",
                    sender_webid=user_webid,
                    content=(
                        f"Shared {len(selected_iris)} beta documentation annotation(s) "
                        f"in {target_graph}"
                    ),
                )
                ldn_notified = True
                ldn_status = "sent"
            except Exception as exc:
                logger.info(
                    "Non-fatal LDN maintainer notification skipped/failed for %s: %s",
                    clean_maintainer,
                    exc,
                )
                ldn_status = "failed_non_fatal"
                ldn_detail = str(exc)

        return {
            "ok": True,
            "shared_graph_iri": target_graph,
            "shared_count": len(selected_iris),
            "annotation_iris": selected_iris,
            "event_iri": event_iri,
            "ldn_notified": ldn_notified,
            "ldn_status": ldn_status,
            "ldn_detail": ldn_detail,
        }

    async def _ensure_shared_feedback_graph(
        self,
        *,
        graph_iri: str,
        creator_webid: str,
        name: str,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        sparql = f"""
        INSERT DATA {{
          GRAPH <{FEDERATION_GRAPH}> {{
            <{graph_iri}> a <{SEMPKM.SharedGraph}> ;
              <{DCTERMS.title}> "{sparql_escape_string(name)}" ;
              <{DCTERMS.description}> "Opt-in beta documentation annotation feedback" ;
              <{SEMPKM.requiredModel}> "" ;
              <{DCTERMS.created}> "{now}"^^<{XSD.dateTime}> ;
              <{SEMPKM.member}> <{creator_webid}> .
          }}
        }}
        """
        await self._client.update(sparql)

    async def _collect_safe_annotation_triples(
        self,
        ann_iri: str,
    ) -> tuple[list[tuple], list[str]]:
        """Extract ONLY ``oa:Annotation``, ``oa:SpecificResource``, and selector triples."""
        ann_ref = safe_iri(ann_iri)
        ann_sparql = f"""
        SELECT ?p ?o WHERE {{
          GRAPH <{CURRENT_GRAPH}> {{
            {ann_ref} ?p ?o .
          }}
        }}
        """
        res = await self._client.query(ann_sparql)
        bindings = res.get("results", {}).get("bindings", [])
        if not bindings:
            return ([], [])

        inserts: list[tuple] = []
        dep_iris: list[str] = []
        target_iris: list[str] = []

        ann_subj = URIRef(ann_iri)
        for row in bindings:
            pred = row["p"]["value"]
            if pred in _PRIVATE_ANNOTATION_PREDICATES:
                continue
            obj = _sparql_term_from_binding(pred, row["o"])
            inserts.append((ann_subj, URIRef(pred), obj))
            if pred == OA_HAS_TARGET and isinstance(obj, URIRef):
                target_iris.append(str(obj))

        for t_iri in target_iris:
            dep_iris.append(t_iri)
            t_ref = safe_iri(t_iri)
            t_sparql = f"""
            SELECT ?p ?o WHERE {{
              GRAPH <{CURRENT_GRAPH}> {{
                {t_ref} ?p ?o .
              }}
            }}
            """
            t_res = await self._client.query(t_sparql)
            t_subj = URIRef(t_iri)
            selector_iris: list[str] = []
            for row in t_res.get("results", {}).get("bindings", []):
                pred = row["p"]["value"]
                obj = _sparql_term_from_binding(pred, row["o"])
                inserts.append((t_subj, URIRef(pred), obj))
                if pred == OA_HAS_SELECTOR and isinstance(obj, URIRef):
                    selector_iris.append(str(obj))

            for s_iri in selector_iris:
                dep_iris.append(s_iri)
                s_ref = safe_iri(s_iri)
                s_sparql = f"""
                SELECT ?p ?o WHERE {{
                  GRAPH <{CURRENT_GRAPH}> {{
                    {s_ref} ?p ?o .
                  }}
                }}
                """
                s_res = await self._client.query(s_sparql)
                s_subj = URIRef(s_iri)
                for row in s_res.get("results", {}).get("bindings", []):
                    pred = row["p"]["value"]
                    obj = _sparql_term_from_binding(pred, row["o"])
                    inserts.append((s_subj, URIRef(pred), obj))

        return (inserts, dep_iris)

    # ------------------------------------------------------------------
    # Aggregation, Re-Anchoring & Clustering
    # ------------------------------------------------------------------

    async def _query_annotations_in_graph(
        self,
        graph_iri: str | None = None,
    ) -> list[dict[str, Any]]:
        """Fetch ``oa:Annotation`` records from ``graph_iri`` or current + shared graphs."""
        if graph_iri:
            g_filter = f"FILTER(?g = {safe_iri(graph_iri)})"
        else:
            g_filter = (
                f'FILTER(?g = <{CURRENT_GRAPH}> || STRSTARTS(STR(?g), "urn:sempkm:shared:"))'
            )

        sparql = f"""PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX oa: <{OA_NS}>

SELECT ?g ?ann ?hid ?title ?bodyValue ?targetUri ?docUri ?docSlug ?docsCommit
       ?creator ?created ?modified ?motivatedBy ?feedbackStatus ?repliedTo ?clusterId
       ?hasSource ?exact ?prefix ?suffix ?start ?end ?targetRes
WHERE {{
  GRAPH ?g {{
    ?ann a oa:Annotation .
    OPTIONAL {{ ?ann <{SEMPKM_HYPOTHESIS_ID}> ?hid . }}
    OPTIONAL {{ ?ann dcterms:title ?title . }}
    OPTIONAL {{ ?ann oa:bodyValue ?bodyValue . }}
    OPTIONAL {{ ?ann <{RES_TARGET_URI}> ?targetUri . }}
    OPTIONAL {{ ?ann <{SEMPKM_DOC_URI}> ?docUri . }}
    OPTIONAL {{ ?ann <{SEMPKM_DOC_SLUG}> ?docSlug . }}
    OPTIONAL {{ ?ann <{SEMPKM_DOCS_COMMIT}> ?docsCommit . }}
    OPTIONAL {{ ?ann dcterms:creator ?creator . }}
    OPTIONAL {{ ?ann dcterms:created ?created . }}
    OPTIONAL {{ ?ann dcterms:modified ?modified . }}
    OPTIONAL {{ ?ann oa:motivatedBy ?motivatedBy . }}
    OPTIONAL {{ ?ann <{SEMPKM_FEEDBACK_STATUS}> ?feedbackStatus . }}
    OPTIONAL {{ ?ann <{SEMPKM_REPLIED_TO}> ?repliedTo . }}
    OPTIONAL {{ ?ann <{SEMPKM_CLUSTER_ID}> ?clusterId . }}
    OPTIONAL {{
      ?ann oa:hasTarget ?targetRes .
      OPTIONAL {{ ?targetRes oa:hasSource ?hasSource . }}
      OPTIONAL {{
        ?targetRes oa:hasSelector ?qSel .
        ?qSel a oa:TextQuoteSelector ;
              oa:exact ?exact .
        OPTIONAL {{ ?qSel oa:prefix ?prefix . }}
        OPTIONAL {{ ?qSel oa:suffix ?suffix . }}
      }}
      OPTIONAL {{
        ?targetRes oa:hasSelector ?pSel .
        ?pSel a oa:TextPositionSelector .
        OPTIONAL {{ ?pSel oa:start ?start . }}
        OPTIONAL {{ ?pSel oa:end ?end . }}
      }}
    }}
  }}
  {g_filter}
}}
ORDER BY DESC(?created) ?ann"""

        res = await self._client.query(sparql)
        bindings = res.get("results", {}).get("bindings", [])

        by_iri: dict[str, dict[str, Any]] = {}
        for b in bindings:
            ann_iri = b.get("ann", {}).get("value", "")
            g_val = b.get("g", {}).get("value", "")
            if not ann_iri:
                continue
            item = by_iri.get(ann_iri)
            if item is None:
                start_raw = b.get("start", {}).get("value")
                end_raw = b.get("end", {}).get("value")
                item = {
                    "iri": ann_iri,
                    "graphs": [g_val] if g_val else [],
                    "is_shared": bool(g_val.startswith("urn:sempkm:shared:")),
                    "hypothesis_id": b.get("hid", {}).get("value", ""),
                    "title": b.get("title", {}).get("value", "") or ann_iri,
                    "comment": b.get("bodyValue", {}).get("value", ""),
                    "target_uri": b.get("targetUri", {}).get("value", ""),
                    "doc_uri": b.get("docUri", {}).get("value", ""),
                    "doc_slug": b.get("docSlug", {}).get("value", ""),
                    "docs_commit": b.get("docsCommit", {}).get("value", ""),
                    "has_source": b.get("hasSource", {}).get("value", ""),
                    "target_res": b.get("targetRes", {}).get("value", ""),
                    "creator": b.get("creator", {}).get("value", ""),
                    "created": b.get("created", {}).get("value", ""),
                    "modified": b.get("modified", {}).get("value", ""),
                    "motivated_by": b.get("motivatedBy", {}).get("value", ""),
                    "feedback_status": b.get("feedbackStatus", {}).get("value", ""),
                    "replied_to": b.get("repliedTo", {}).get("value", ""),
                    "cluster_id": b.get("clusterId", {}).get("value", ""),
                    "exact": b.get("exact", {}).get("value", ""),
                    "prefix": b.get("prefix", {}).get("value", ""),
                    "suffix": b.get("suffix", {}).get("value", ""),
                    "start": int(start_raw) if start_raw is not None and str(start_raw).isdigit() else None,
                    "end": int(end_raw) if end_raw is not None and str(end_raw).isdigit() else None,
                }
                by_iri[ann_iri] = item
            else:
                if g_val and g_val not in item["graphs"]:
                    item["graphs"].append(g_val)
                if g_val.startswith("urn:sempkm:shared:"):
                    item["is_shared"] = True
                # Fill missing fields if another graph has them
                for src_k, dst_k in (
                    ("docUri", "doc_uri"),
                    ("docSlug", "doc_slug"),
                    ("docsCommit", "docs_commit"),
                    ("hasSource", "has_source"),
                    ("exact", "exact"),
                    ("prefix", "prefix"),
                    ("suffix", "suffix"),
                    ("feedbackStatus", "feedback_status"),
                    ("clusterId", "cluster_id"),
                ):
                    if not item[dst_k] and b.get(src_k, {}).get("value"):
                        item[dst_k] = b[src_k]["value"]

        return list(by_iri.values())

    async def _query_cluster_statuses(self) -> dict[str, dict[str, str]]:
        """Read persisted ``DocFeedbackCluster`` statuses from current + shared graphs."""
        sparql = f"""PREFIX dcterms: <http://purl.org/dc/terms/>

SELECT ?g ?cluster ?cid ?status ?modified WHERE {{
  GRAPH ?g {{
    ?cluster a <{SEMPKM_DOC_FEEDBACK_CLUSTER_TYPE}> ;
             <{SEMPKM_CLUSTER_ID}> ?cid ;
             <{SEMPKM_FEEDBACK_STATUS}> ?status .
    OPTIONAL {{ ?cluster dcterms:modified ?modified . }}
  }}
  FILTER(?g = <{CURRENT_GRAPH}> || STRSTARTS(STR(?g), "urn:sempkm:shared:"))
}}"""
        res = await self._client.query(sparql)
        statuses: dict[str, dict[str, str]] = {}
        for b in res.get("results", {}).get("bindings", []):
            cid = b.get("cid", {}).get("value", "")
            st = b.get("status", {}).get("value", "")
            mod = b.get("modified", {}).get("value", "")
            if not cid or st not in VALID_FEEDBACK_STATUSES:
                continue
            prev = statuses.get(cid)
            if prev is None or mod >= prev.get("modified", ""):
                statuses[cid] = {"status": st, "modified": mod}
        return statuses

    async def get_clusters(
        self,
        *,
        doc_slug_filter: str | None = None,
        status_filter: str | None = None,
        current_commit: str | None = None,
        docs_overrides: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Aggregate, re-anchor, cluster, and rank doc feedback across current & shared graphs."""
        raw_items = await self._query_annotations_in_graph(None)
        cluster_statuses = await self._query_cluster_statuses()
        cur_sha = (current_commit or "").strip() or get_docs_commit_sha()

        doc_anns: list[dict[str, Any]] = []
        replies_by_cluster: dict[str, list[dict[str, Any]]] = {}
        replies_by_target: dict[str, list[dict[str, Any]]] = {}

        for item in raw_items:
            if item.get("motivated_by") == OA_REPLYING:
                reply_entry = {
                    "iri": item["iri"],
                    "body": item.get("comment", ""),
                    "creator": item.get("creator", ""),
                    "created": item.get("created", ""),
                    "target_iri": item.get("replied_to") or item.get("target_res") or "",
                    "cluster_id": item.get("cluster_id", ""),
                    "graphs": item.get("graphs", []),
                }
                if reply_entry["cluster_id"]:
                    replies_by_cluster.setdefault(reply_entry["cluster_id"], []).append(reply_entry)
                if reply_entry["target_iri"]:
                    replies_by_target.setdefault(reply_entry["target_iri"], []).append(reply_entry)
                continue

            doc_urn, doc_slug = normalize_doc_uri(
                item.get("doc_uri") or item.get("has_source") or item.get("target_uri"),
                self._legacy_map,
            )
            if not doc_urn or not doc_slug:
                continue
            if doc_slug_filter and doc_slug != extract_guide_slug(doc_slug_filter):
                continue

            md_text = _read_guide_markdown(
                doc_slug,
                self._guide_filenames,
                self._legacy_map,
                docs_overrides=docs_overrides,
            )
            anchor = reanchor_doc_annotation(
                markdown_text=md_text,
                exact=item.get("exact", ""),
                prefix=item.get("prefix", ""),
                suffix=item.get("suffix", ""),
                annotation_commit=item.get("docs_commit") or "",
                current_commit=cur_sha,
            )

            enriched = {
                **item,
                "doc_uri": doc_urn,
                "doc_slug": doc_slug,
                "canonical_url": canonical_doc_url(doc_slug),
                "anchor_status": anchor["anchor_status"],
                "anchor_label": anchor["label"],
                "anchor_score": anchor["score"],
                "span_start": anchor["start"],
                "span_end": anchor["end"],
                "matched_text": anchor["matched_text"],
                "heading": anchor["heading"],
                "commit_drifted": anchor["commit_drifted"],
            }
            doc_anns.append(enriched)

        # Group annotations into clusters via connected components per doc_slug
        n = len(doc_anns)
        visited = [False] * n
        groups: list[list[dict[str, Any]]] = []
        for i in range(n):
            if visited[i]:
                continue
            stack = [i]
            visited[i] = True
            component: list[dict[str, Any]] = []
            while stack:
                idx = stack.pop()
                component.append(doc_anns[idx])
                for j in range(n):
                    if not visited[j] and _should_cluster_together(doc_anns[idx], doc_anns[j]):
                        visited[j] = True
                        stack.append(j)
            component.sort(key=lambda a: (a.get("created") or "", a["iri"]))
            groups.append(component)

        clusters: list[dict[str, Any]] = []
        for members in groups:
            doc_slug = members[0]["doc_slug"]
            doc_urn = members[0]["doc_uri"]
            cid = _deterministic_cluster_id(doc_slug, members)

            # Collect replies targeting this cluster or any member annotation
            seen_reply_iris: set[str] = set()
            cluster_replies: list[dict[str, Any]] = []
            for rep in replies_by_cluster.get(cid, []):
                if rep["iri"] not in seen_reply_iris:
                    seen_reply_iris.add(rep["iri"])
                    cluster_replies.append(rep)
            for m in members:
                for rep in replies_by_target.get(m["iri"], []):
                    if rep["iri"] not in seen_reply_iris:
                        seen_reply_iris.add(rep["iri"])
                        cluster_replies.append(rep)
            cluster_replies.sort(key=lambda r: (r.get("created") or "", r["iri"]))

            # Determine aggregate anchor status
            statuses_present = {m["anchor_status"] for m in members}
            if "passage_rewritten" in statuses_present:
                cluster_anchor_status = "passage_rewritten"
                cluster_anchor_label = PASSAGE_REWRITTEN_LABEL
            elif "fuzzy_reanchored" in statuses_present:
                cluster_anchor_status = "fuzzy_reanchored"
                cluster_anchor_label = "Fuzzy Re-Anchored"
            elif "exact" in statuses_present:
                cluster_anchor_status = "exact"
                cluster_anchor_label = "Anchored (Exact)"
            else:
                cluster_anchor_status = "unanchored"
                cluster_anchor_label = "Unanchored"

            # Determine workflow status
            stored = cluster_statuses.get(cid)
            if stored:
                workflow_status = stored["status"]
            elif cluster_replies:
                workflow_status = "verify_close" if cluster_anchor_status == "passage_rewritten" else "responded"
            elif cluster_anchor_status == "passage_rewritten":
                workflow_status = "verify_close"
            else:
                workflow_status = "open"

            if status_filter and workflow_status != status_filter:
                continue

            reporters = sorted({m["creator"] or m["iri"] for m in members})
            heading = next((m["heading"] for m in members if m.get("heading")), None)
            sample_quote = next((m["exact"] for m in members if m.get("exact")), "")
            graphs = sorted({g for m in members for g in m.get("graphs", [])})
            is_shared = any(m.get("is_shared") for m in members)

            clusters.append(
                {
                    "cluster_id": cid,
                    "doc_slug": doc_slug,
                    "doc_uri": doc_urn,
                    "canonical_url": canonical_doc_url(doc_slug),
                    "heading": heading or "General / Rewritten Passage",
                    "sample_quote": sample_quote,
                    "reporter_count": len(reporters),
                    "reporters": reporters,
                    "annotation_count": len(members),
                    "anchor_status": cluster_anchor_status,
                    "anchor_label": cluster_anchor_label,
                    "status": workflow_status,
                    "is_shared": is_shared,
                    "graphs": graphs,
                    "annotations": [
                        {
                            "iri": m["iri"],
                            "hypothesis_id": m.get("hypothesis_id", ""),
                            "creator": m.get("creator", ""),
                            "comment": m.get("comment", ""),
                            "exact": m.get("exact", ""),
                            "prefix": m.get("prefix", ""),
                            "suffix": m.get("suffix", ""),
                            "docs_commit": m.get("docs_commit", ""),
                            "anchor_status": m["anchor_status"],
                            "anchor_label": m["anchor_label"],
                            "anchor_score": m["anchor_score"],
                            "heading": m.get("heading"),
                            "created": m.get("created", ""),
                            "is_shared": bool(m.get("is_shared")),
                            "graphs": m.get("graphs", []),
                        }
                        for m in members
                    ],
                    "replies": cluster_replies,
                }
            )

        # Rank by distinct reporter count descending, then annotation count descending
        clusters.sort(
            key=lambda c: (-c["reporter_count"], -c["annotation_count"], c["doc_slug"], c["cluster_id"])
        )

        return {
            "clusters": clusters,
            "total_clusters": len(clusters),
            "total_annotations": sum(c["annotation_count"] for c in clusters),
            "current_commit": cur_sha,
        }

    # ------------------------------------------------------------------
    # Maintainer Respond & Status Workflow
    # ------------------------------------------------------------------

    async def respond_to_cluster(
        self,
        *,
        cluster_id: str,
        body: str,
        user_id: uuid.UUID,
        user_role: str,
        user_label: str | None = None,
        target_annotation_iri: str | None = None,
        target_graph: str | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        """Record a maintainer ``oa:Annotation`` motivated by ``oa:replying``."""
        clean_body = (body or "").strip()
        if not clean_body:
            raise ValueError("Reply body must not be empty")

        snapshot = await self.get_clusters()
        cluster = next((c for c in snapshot["clusters"] if c["cluster_id"] == cluster_id), None)
        if cluster is None:
            raise LookupError(f"Feedback cluster not found: {cluster_id}")

        target_iri = (target_annotation_iri or "").strip() or cluster["annotations"][0]["iri"]
        safe_iri(target_iri)

        dest_graph = (target_graph or "").strip() or None
        if dest_graph:
            safe_iri(dest_graph)
            if dest_graph != CURRENT_GRAPH and not dest_graph.startswith("urn:sempkm:shared:"):
                raise ValueError("target_graph must be urn:sempkm:current or urn:sempkm:shared:*")

        next_status = (status or "").strip() or ("closed" if cluster["status"] == "closed" else "responded")
        if next_status not in VALID_FEEDBACK_STATUSES:
            raise ValueError(f"Invalid feedback status: {next_status}")

        ns = settings.base_namespace.rstrip("/") + "/"
        reply_iri = f"{ns}Annotation/reply-{uuid.uuid4().hex[:12]}"
        cluster_subject = f"urn:sempkm:doc-feedback:cluster:{cluster_id}"
        now_iso = datetime.now(timezone.utc).isoformat()
        creator = (user_label or "").strip() or f"urn:sempkm:user:{user_id}"

        reply_cmd = ObjectUpsertCommand(
            command="object.upsert",
            params=ObjectUpsertParams(
                iri=reply_iri,
                type=OA_ANNOTATION,
                properties={
                    DCTERMS_TITLE: clean_body[:80],
                    OA_BODY_VALUE: clean_body,
                    OA_MOTIVATED_BY: OA_REPLYING,
                    OA_HAS_TARGET: target_iri,
                    SEMPKM_REPLIED_TO: target_iri,
                    SEMPKM_CLUSTER_ID: cluster_id,
                    SEMPKM_DOC_URI: cluster["doc_uri"],
                    SEMPKM_DOC_SLUG: cluster["doc_slug"],
                    DCTERMS_CREATOR: creator,
                    DCTERMS_CREATED: now_iso,
                },
            ),
        )
        status_cmd = ObjectUpsertCommand(
            command="object.upsert",
            params=ObjectUpsertParams(
                iri=cluster_subject,
                type=SEMPKM_DOC_FEEDBACK_CLUSTER_TYPE,
                properties={
                    SEMPKM_CLUSTER_ID: cluster_id,
                    SEMPKM_DOC_URI: cluster["doc_uri"],
                    SEMPKM_DOC_SLUG: cluster["doc_slug"],
                    SEMPKM_FEEDBACK_STATUS: next_status,
                },
            ),
        )

        operations = [
            await dispatch(
                reply_cmd,
                settings.base_namespace,
                client=self._client,
                shapes_service=self._shapes_service,
                target_graph=dest_graph,
            ),
            await dispatch(
                status_cmd,
                settings.base_namespace,
                client=self._client,
                shapes_service=self._shapes_service,
                target_graph=dest_graph,
            ),
        ]

        event_store = EventStore(self._client)
        event_result = await event_store.commit(
            operations,
            performed_by=URIRef(f"urn:sempkm:user:{user_id}"),
            performed_by_role=user_role,
            target_graph=dest_graph,
        )
        if self._label_service is not None:
            self._label_service.invalidate(event_result.affected_iris)

        return {
            "ok": True,
            "cluster_id": cluster_id,
            "reply_iri": reply_iri,
            "target_iri": target_iri,
            "status": next_status,
            "event_iri": str(event_result.event_iri),
            "created": now_iso,
            "creator": creator,
            "body": clean_body,
        }

    async def update_cluster_status(
        self,
        *,
        cluster_id: str,
        status: str,
        user_id: uuid.UUID,
        user_role: str,
        target_graph: str | None = None,
    ) -> dict[str, Any]:
        """Transition a feedback cluster status within ``VALID_FEEDBACK_STATUSES``."""
        clean_status = (status or "").strip()
        if clean_status not in VALID_FEEDBACK_STATUSES:
            raise ValueError(
                f"Invalid status {status!r}; expected one of {sorted(VALID_FEEDBACK_STATUSES)}"
            )

        snapshot = await self.get_clusters()
        cluster = next((c for c in snapshot["clusters"] if c["cluster_id"] == cluster_id), None)
        if cluster is None:
            raise LookupError(f"Feedback cluster not found: {cluster_id}")

        dest_graph = (target_graph or "").strip() or None
        if dest_graph:
            safe_iri(dest_graph)
            if dest_graph != CURRENT_GRAPH and not dest_graph.startswith("urn:sempkm:shared:"):
                raise ValueError("target_graph must be urn:sempkm:current or urn:sempkm:shared:*")

        cluster_subject = f"urn:sempkm:doc-feedback:cluster:{cluster_id}"
        status_cmd = ObjectUpsertCommand(
            command="object.upsert",
            params=ObjectUpsertParams(
                iri=cluster_subject,
                type=SEMPKM_DOC_FEEDBACK_CLUSTER_TYPE,
                properties={
                    SEMPKM_CLUSTER_ID: cluster_id,
                    SEMPKM_DOC_URI: cluster["doc_uri"],
                    SEMPKM_DOC_SLUG: cluster["doc_slug"],
                    SEMPKM_FEEDBACK_STATUS: clean_status,
                },
            ),
        )
        op = await dispatch(
            status_cmd,
            settings.base_namespace,
            client=self._client,
            shapes_service=self._shapes_service,
            target_graph=dest_graph,
        )
        event_store = EventStore(self._client)
        event_result = await event_store.commit(
            [op],
            performed_by=URIRef(f"urn:sempkm:user:{user_id}"),
            performed_by_role=user_role,
            target_graph=dest_graph,
        )
        return {
            "ok": True,
            "cluster_id": cluster_id,
            "status": clean_status,
            "event_iri": str(event_result.event_iri),
        }
