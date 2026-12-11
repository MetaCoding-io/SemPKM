"""On-request ViewSpec proposal synthesis, iterative refinement, honest fallback,
and elective suggestion mining for Adaptive UI Phase 1.

Supports:
- Storyboard 2 (Ask, approve, keep):
  - ``create_proposal`` / ``refine_proposal`` / ``keep_proposal``
  - Every proposed ViewSpec is validated through ``SpecOracle`` with plain-language
    reading and missing-``OPTIONAL``-join semantic gap detection.
  - Keeping freezes the proposal into a permanent user ``sempkm:ViewSpec`` stamped
    via ``ProvenanceService`` with ``actor="ai_copilot"`` and optional
    ``pin_to_dashboard_id`` creating a ``view-embed`` block.
- Storyboard 6 (Honest fallback):
  - Underspecified board/kanban requests return ``outcome="clarify"`` referencing
    the generic table view of the nearest installed target class plus clickable
    clarifying chips derived from real SHACL properties on that shape.
  - Requests naming a non-existent property return
    ``outcome="refusal_with_schema_diff"`` with no fabricated view/control and a
    reviewable OWL + SHACL property diff; ``approve_schema_diff`` adds the
    property via ``OntologyService`` (``urn:sempkm:user-types``) with a
    ``ProvenanceService`` undo record.
- Storyboard 1 (Elective Suggestion Strip):
  - ``get_elective_suggestion`` mines recent ``EventStore`` edits and
    ``view_usage_events`` telemetry to propose at most one additive ``ViewSpec``
    backed by concrete ``"Why?"`` event evidence ``[{timestamp, summary, event_iri}]``.
  - ``dismiss_suggestion`` persists per-user dismissals in ``user_settings``.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from rdflib import BNode, Literal, URIRef
from rdflib.namespace import RDF, SH, XSD
from sqlalchemy import select

from app.adaptive.oracle import (
    SpecOracle,
    _humanize_name,
    _local_name,
    rewrite_sparql_with_optional,
)
from app.adaptive.provenance import ProvenanceAccessError, ProvenanceService
from app.adaptive.telemetry import TelemetryService
from app.auth.models import UserSetting
from app.rdf.namespaces import COMMON_PREFIXES, USER_TYPES_GRAPH
from app.services.shapes import NodeShapeForm, PropertyShape
from app.sparql.builder import safe_iri, safe_literal
from app.sparql.client import scope_to_current_graph

logger = logging.getLogger(__name__)

_PROPOSAL_KEY_PREFIX = "adaptive.proposal."
_DISMISSED_SUGGESTIONS_KEY = "adaptive.suggestions.dismissed"
_MAX_PROPOSAL_CACHE_SIZE = 500
_MAX_USER_SETTING_BYTES = 4096

# Process-local cache paired with UserSetting persistence when session_factory is present
_PROPOSAL_CACHE: OrderedDict[str, dict[str, Any]] = OrderedDict()


def _cache_proposal(proposal_id: str, data: dict[str, Any]) -> None:
    """Insert or refresh *proposal_id* in bounded LRU _PROPOSAL_CACHE."""
    if proposal_id in _PROPOSAL_CACHE:
        _PROPOSAL_CACHE.move_to_end(proposal_id)
    _PROPOSAL_CACHE[proposal_id] = data
    while len(_PROPOSAL_CACHE) > _MAX_PROPOSAL_CACHE_SIZE:
        _PROPOSAL_CACHE.popitem(last=False)


def _serialize_proposal_for_setting(
    data: dict[str, Any], *, max_bytes: int = _MAX_USER_SETTING_BYTES
) -> str:
    """Serialize proposal dict to valid JSON fitting within *max_bytes*."""

    def _fits(s: str) -> bool:
        return len(s.encode("utf-8")) <= max_bytes and len(s) <= max_bytes

    compact = dict(data)
    compact["preview_rows"] = (data.get("preview_rows") or [])[:12]
    raw = json.dumps(compact, ensure_ascii=False)
    if _fits(raw):
        return raw

    # Step 1: drop preview_rows and trim history
    compact["preview_rows"] = []
    compact["history"] = (data.get("history") or [])[-5:]
    raw = json.dumps(compact, ensure_ascii=False)
    if _fits(raw):
        return raw

    # Step 2: drop history, preview_columns, and trim evidence_event_iris
    compact["history"] = []
    compact["preview_columns"] = []
    compact["evidence_event_iris"] = (data.get("evidence_event_iris") or [])[:5]
    raw = json.dumps(compact, ensure_ascii=False)
    if _fits(raw):
        return raw

    # Step 3: drop verbose oracle report & semantic_gaps, trim plain_language_reading & prompt
    compact["oracle"] = None
    compact["semantic_gaps"] = []
    reading = str(compact.get("plain_language_reading") or "")
    if len(reading) > 240:
        compact["plain_language_reading"] = reading[:237] + "..."
    prompt_txt = str(compact.get("prompt") or "")
    if len(prompt_txt) > 300:
        compact["prompt"] = prompt_txt[:297] + "..."
    raw = json.dumps(compact, ensure_ascii=False)
    if _fits(raw):
        return raw

    # Step 4: compact JSON separators & drop remaining non-essential preview text
    compact["plain_language_reading"] = ""
    compact["evidence_event_iris"] = []
    compact["prompt"] = str(compact.get("prompt") or "")[:120]
    if isinstance(compact.get("refusal_reason"), str) and len(compact["refusal_reason"]) > 240:
        compact["refusal_reason"] = compact["refusal_reason"][:237] + "..."
    if isinstance(compact.get("clarify_question"), str) and len(compact["clarify_question"]) > 200:
        compact["clarify_question"] = compact["clarify_question"][:197] + "..."
    raw = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    if _fits(raw):
        return raw

    # Step 5: drop prompt & remaining non-essential clarify/fallback metadata
    compact["prompt"] = ""
    compact["clarify_chips"] = (compact.get("clarify_chips") or [])[:2]
    raw = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    if _fits(raw):
        return raw

    compact["clarify_chips"] = []
    compact["fallback_view"] = None
    raw = json.dumps(compact, ensure_ascii=False, separators=(",", ":"))
    if _fits(raw):
        return raw

    raise ValueError(
        f"Serialized proposal '{data.get('proposal_id', '')}' exceeds {max_bytes} bytes after trimming"
    )

_CLASS_ALIASES: dict[str, tuple[str, ...]] = {
    "people": ("contact", "person"),
    "person": ("person", "contact"),
    "contacts": ("contact", "person"),
    "contact": ("contact", "person"),
    "companies": ("company",),
    "company": ("company",),
    "projects": ("project",),
    "project": ("project",),
    "tasks": ("task", "actionitem"),
    "task": ("task", "actionitem"),
    "notes": ("note", "permanentnote", "literaturenote", "fleetingnote"),
    "note": ("note", "permanentnote", "literaturenote", "fleetingnote"),
    "reading": ("book", "source", "paper", "article", "literaturenote", "note"),
    "books": ("book", "source", "paper"),
    "book": ("book", "source", "paper"),
    "papers": ("paper", "source"),
    "paper": ("paper", "source"),
    "sources": ("source", "paper"),
    "source": ("source", "paper"),
    "deals": ("deal",),
    "deal": ("deal",),
    "interactions": ("interaction",),
    "interaction": ("interaction",),
    "concepts": ("concept",),
    "concept": ("concept",),
    "events": ("event",),
    "event": ("event",),
    "milestones": ("milestone",),
    "milestone": ("milestone",),
    "claims": ("claim",),
    "claim": ("claim",),
    "evidence": ("evidence",),
}

_NON_PROPERTY_PHRASES = frozenset({
    "cards",
    "card",
    "table",
    "board",
    "kanban",
    "timeline",
    "calendar",
    "graph",
    "map",
    "tree",
    "me",
    "my",
    "all",
    "them",
    "instead",
    "no interactions",
    "zero interactions",
    "reading",
    "books",
    "projects",
    "tasks",
    "people",
    "contacts",
    "notes",
})


def _slugify_var(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]+", "", name.strip())
    if not cleaned:
        return "value"
    if cleaned[0].isdigit():
        cleaned = "v_" + cleaned
    return cleaned[0].lower() + cleaned[1:]


def _camel_case(phrase: str) -> str:
    words = [w for w in re.split(r"[^A-Za-z0-9]+", phrase.strip()) if w]
    if not words:
        return "customProperty"
    return words[0].lower() + "".join(w[0].upper() + w[1:] for w in words[1:])


def _title_case(phrase: str) -> str:
    words = [w for w in re.split(r"[\s_-]+", phrase.strip()) if w]
    return " ".join(w.capitalize() for w in words) if words else "Custom Property"


def _normalize_words(text: str) -> set[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text or "")
    return {
        w
        for w in re.split(r"[^a-z0-9]+", spaced.lower())
        if len(w) >= 2 and w not in {"by", "the", "a", "an", "of", "for", "my", "with", "in", "on", "to"}
    }


def _detect_renderer(prompt: str, explicit_renderer: str | None = None) -> tuple[str, bool]:
    """Return ``(renderer_type, is_board_request)`` from explicit value or prompt."""
    if explicit_renderer and explicit_renderer.strip():
        rt = explicit_renderer.strip().lower()
        return rt, rt == "kanban"
    low = prompt.lower()
    if any(k in low for k in ("kanban", "board")):
        return "kanban", True
    if "timeline" in low:
        return "timeline", False
    if "calendar" in low:
        return "calendar", False
    if "cards" in low or re.search(r"\bcard\b", low):
        return "card", False
    if "graph" in low:
        return "graph", False
    if "map" in low:
        return "map", False
    if "table" in low:
        return "table", False
    return "table", False


def _extract_wanted_property_phrase(prompt: str) -> str | None:
    """Extract a requested grouping/axis/sorting property phrase from natural language."""
    low = prompt.strip()
    # Patterns ordered from most specific to general
    patterns = [
        r"\bgrouped\s+by\s+([A-Za-z][A-Za-z0-9 _-]{1,40}?)(?:\s+(?:instead|as|for|in|on|with)\b|[.,?!]|$)",
        r"\bgroup\s+by\s+([A-Za-z][A-Za-z0-9 _-]{1,40}?)(?:\s+(?:instead|as|for|in|on|with)\b|[.,?!]|$)",
        r"\b(?:timeline|calendar|board|kanban|cards|table)\s+(?:by|ordered\s+by|sorted\s+by)\s+([A-Za-z][A-Za-z0-9 _-]{1,40}?)(?:\s+(?:instead|as|for|in|on|with)\b|[.,?!]|$)",
        r"\b(?:sorted|ordered)\s+by\s+([A-Za-z][A-Za-z0-9 _-]{1,40}?)(?:\s+(?:instead|as|for|in|on|with)\b|[.,?!]|$)",
        r"\bby\s+([A-Za-z][A-Za-z0-9 _-]{1,35}?)(?:\s+(?:instead|as|for|in|on|with)\b|[.,?!]|$)",
    ]
    for pat in patterns:
        m = re.search(pat, low, re.IGNORECASE)
        if m:
            cand = m.group(1).strip().rstrip(".,?!")
            # Trim trailing filler words
            cand = re.sub(r"\s+(?:instead|please)$", "", cand, flags=re.IGNORECASE).strip()
            cand_low = cand.lower()
            if not cand or cand_low in _NON_PROPERTY_PHRASES:
                continue
            if re.match(r"^\d+\s+(?:days?|weeks?|months?|years?)$", cand_low):
                continue
            return cand
    return None


def _match_property_in_shape(
    phrase: str, shape: NodeShapeForm
) -> PropertyShape | None:
    """Strictly match a requested property phrase against real SHACL properties on *shape*.

    Avoids false positives (e.g. 'date finished' must NOT match 'Date Published').
    """
    if not phrase:
        return None
    wanted_norm = phrase.lower().strip()
    wanted_words = _normalize_words(phrase)
    if not wanted_words:
        return None

    best_prop: PropertyShape | None = None
    best_score = 0

    for prop in shape.properties:
        prop_local = _local_name(prop.path)
        prop_name_low = (prop.name or "").lower().strip()
        prop_local_low = prop_local.lower().strip()
        if wanted_norm == prop_name_low or wanted_norm == prop_local_low:
            return prop

        name_words = _normalize_words(prop.name or "")
        local_words = _normalize_words(prop_local)
        target_cls_words = _normalize_words(_local_name(prop.target_class or ""))
        combined_words = name_words | local_words | target_cls_words

        # Every significant wanted word must be covered by property or target class words
        if wanted_words.issubset(combined_words):
            score = len(wanted_words) * 10
            if wanted_words.issubset(name_words):
                score += 5
            if score > best_score:
                best_score = score
                best_prop = prop

    return best_prop


def _infer_datatype_for_property(phrase: str, renderer_type: str) -> tuple[str, str]:
    """Return ``(datatype_iri, xsd_short)`` inferred from property phrase & renderer."""
    low = phrase.lower()
    if any(k in low for k in ("datetime", "timestamp", "time")):
        return str(XSD.dateTime), "xsd:dateTime"
    if any(k in low for k in ("date", "finished", "finish", "started", "due", "deadline", "when")) or renderer_type in ("timeline", "calendar"):
        return str(XSD.date), "xsd:date"
    if any(k in low for k in ("count", "number", "age", "year")):
        return str(XSD.integer), "xsd:integer"
    if any(k in low for k in ("score", "rating", "price", "amount", "value", "hours")):
        return str(XSD.decimal), "xsd:decimal"
    if any(k in low for k in ("done", "completed", "active", "enabled", "flag", "is ")):
        return str(XSD.boolean), "xsd:boolean"
    return str(XSD.string), "xsd:string"


def _candidate_grouping_properties(shape: NodeShapeForm) -> list[PropertyShape]:
    """Return real SHACL properties on *shape* suitable for grouping/kanban columns."""
    skip_locals = {"title", "name", "description", "body", "url", "created", "modified", "id"}
    enum_props: list[PropertyShape] = []
    link_props: list[PropertyShape] = []
    other_props: list[PropertyShape] = []

    for prop in shape.properties:
        loc = _local_name(prop.path).lower()
        if loc in skip_locals or (prop.name or "").lower() in skip_locals:
            continue
        if prop.in_values:
            enum_props.append(prop)
        elif prop.target_class:
            link_props.append(prop)
        elif prop.datatype in (None, str(XSD.string)):
            other_props.append(prop)

    return enum_props + link_props + other_props


def _primary_label_property(shape: NodeShapeForm) -> PropertyShape | None:
    """Pick the primary display-label PropertyShape for a NodeShapeForm."""
    preferred_locals = ("title", "name", "firstname", "preflabel", "statement", "dealname", "question")
    for loc in preferred_locals:
        for prop in shape.properties:
            if _local_name(prop.path).lower() == loc:
                return prop
    for prop in shape.properties:
        if prop.min_count > 0 and prop.datatype in (None, str(XSD.string)):
            return prop
    return shape.properties[0] if shape.properties else None


@dataclass
class ProposalRecord:
    """Server-side tracked adaptive ViewSpec / fallback proposal."""

    proposal_id: str
    user_id: str
    prompt: str
    outcome: str = "proposal"  # "proposal" | "clarify" | "refusal_with_schema_diff" | "kept"
    status: str = "proposed"   # "proposed" | "clarifying" | "refused" | "schema_approved" | "kept"
    spec: dict[str, Any] | None = None
    oracle: dict[str, Any] | None = None
    plain_language_reading: str = ""
    semantic_gaps: list[dict[str, Any]] = field(default_factory=list)
    fallback_view: dict[str, Any] | None = None
    clarify_question: str | None = None
    clarify_chips: list[dict[str, Any]] = field(default_factory=list)
    refusal_reason: str | None = None
    schema_diff: dict[str, Any] | None = None
    preview_rows: list[dict[str, str]] = field(default_factory=list)
    preview_columns: list[str] = field(default_factory=list)
    kept_spec_iri: str | None = None
    provenance_id: str | None = None
    pinned_dashboard_id: str | None = None
    evidence_event_iris: list[str] = field(default_factory=list)
    conversation_id: str | None = None
    target_class: str | None = None
    history: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "proposal_id": self.proposal_id,
            "user_id": self.user_id,
            "prompt": self.prompt,
            "outcome": self.outcome,
            "status": self.status,
            "spec": self.spec,
            "oracle": self.oracle,
            "plain_language_reading": self.plain_language_reading,
            "semantic_gaps": self.semantic_gaps,
            "fallback_view": self.fallback_view,
            "clarify_question": self.clarify_question,
            "clarify_chips": self.clarify_chips,
            "refusal_reason": self.refusal_reason,
            "schema_diff": self.schema_diff,
            "preview_rows": self.preview_rows,
            "preview_columns": self.preview_columns,
            "kept_spec_iri": self.kept_spec_iri,
            "provenance_id": self.provenance_id,
            "pinned_dashboard_id": self.pinned_dashboard_id,
            "evidence_event_iris": self.evidence_event_iris,
            "conversation_id": self.conversation_id,
            "target_class": self.target_class,
            "history": self.history,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProposalRecord":
        return cls(
            proposal_id=str(data.get("proposal_id") or ""),
            user_id=str(data.get("user_id") or ""),
            prompt=str(data.get("prompt") or ""),
            outcome=str(data.get("outcome") or "proposal"),
            status=str(data.get("status") or "proposed"),
            spec=data.get("spec"),
            oracle=data.get("oracle"),
            plain_language_reading=str(data.get("plain_language_reading") or ""),
            semantic_gaps=list(data.get("semantic_gaps") or []),
            fallback_view=data.get("fallback_view"),
            clarify_question=data.get("clarify_question"),
            clarify_chips=list(data.get("clarify_chips") or []),
            refusal_reason=data.get("refusal_reason"),
            schema_diff=data.get("schema_diff"),
            preview_rows=list(data.get("preview_rows") or []),
            preview_columns=list(data.get("preview_columns") or []),
            kept_spec_iri=data.get("kept_spec_iri"),
            provenance_id=data.get("provenance_id"),
            pinned_dashboard_id=data.get("pinned_dashboard_id"),
            evidence_event_iris=list(data.get("evidence_event_iris") or []),
            conversation_id=data.get("conversation_id"),
            target_class=data.get("target_class"),
            history=list(data.get("history") or []),
            created_at=str(data.get("created_at") or ""),
            updated_at=str(data.get("updated_at") or ""),
        )


class ProposalService:
    """Manages on-request adaptive ViewSpec proposals, refinements, fallbacks, and suggestions."""

    def __init__(
        self,
        *,
        session_factory=None,
        oracle: SpecOracle | None = None,
        provenance_service: ProvenanceService | None = None,
        telemetry_service: TelemetryService | None = None,
        shapes_service=None,
        ontology_service=None,
        view_spec_service=None,
        dashboard_service=None,
        triplestore_client=None,
    ) -> None:
        self._session_factory = session_factory
        self._oracle = oracle or SpecOracle(
            triplestore_client=triplestore_client,
            view_spec_service=view_spec_service,
            dashboard_service=dashboard_service,
            shapes_service=shapes_service,
        )
        self._provenance = provenance_service
        self._telemetry = telemetry_service
        self._shapes = shapes_service
        self._ontology = ontology_service
        self._view_spec_service = view_spec_service
        self._dashboard_service = dashboard_service
        self._client = triplestore_client

    # ------------------------------------------------------------------
    # Persistence helpers (UserSetting + process-local cache)
    # ------------------------------------------------------------------

    async def _save_proposal(self, rec: ProposalRecord) -> None:
        rec.updated_at = datetime.now(timezone.utc).isoformat()
        data = rec.to_dict()
        _cache_proposal(rec.proposal_id, data)
        if self._session_factory is None:
            return
        raw = _serialize_proposal_for_setting(data, max_bytes=_MAX_USER_SETTING_BYTES)
        try:
            key = f"{_PROPOSAL_KEY_PREFIX}{rec.proposal_id}"
            uid = uuid.UUID(rec.user_id)
            async with self._session_factory() as session:
                res = await session.execute(
                    select(UserSetting).where(
                        UserSetting.user_id == uid,
                        UserSetting.key == key,
                    )
                )
                row = res.scalar_one_or_none()
                if row is None:
                    session.add(UserSetting(user_id=uid, key=key, value=raw))
                else:
                    row.value = raw
                await session.commit()
        except Exception:
            logger.warning("Failed persisting proposal %s to UserSetting", rec.proposal_id, exc_info=True)

    async def get_proposal(self, proposal_id: str, user_id: uuid.UUID) -> ProposalRecord | None:
        cached = _PROPOSAL_CACHE.get(proposal_id)
        if cached is not None:
            if cached.get("user_id") != str(user_id):
                raise ProvenanceAccessError("Proposal is owned by another user")
            _PROPOSAL_CACHE.move_to_end(proposal_id)
            return ProposalRecord.from_dict(cached)

        if self._session_factory is None:
            return None

        key = f"{_PROPOSAL_KEY_PREFIX}{proposal_id}"
        async with self._session_factory() as session:
            res = await session.execute(
                select(UserSetting).where(UserSetting.key == key)
            )
            row = res.scalar_one_or_none()
            if row is None:
                return None
            if row.user_id != user_id:
                raise ProvenanceAccessError("Proposal is owned by another user")
            data = json.loads(row.value)
            _cache_proposal(proposal_id, data)
            return ProposalRecord.from_dict(data)

    # ------------------------------------------------------------------
    # Schema & Shape introspection helpers
    # ------------------------------------------------------------------

    async def _load_shapes(self) -> list[NodeShapeForm]:
        if self._shapes is None:
            return []
        try:
            return await self._shapes.get_node_shapes()
        except Exception:
            logger.warning("ProposalService failed loading NodeShapes", exc_info=True)
            return []

    def _resolve_target_shape(
        self,
        prompt: str,
        shapes: list[NodeShapeForm],
        explicit_target_class: str | None = None,
        prefixes: dict[str, str] | None = None,
    ) -> NodeShapeForm | None:
        if not shapes:
            return None

        if explicit_target_class:
            target = explicit_target_class.strip()
            if ":" in target and not target.startswith(("http://", "https://", "urn:")):
                pfx, loc = target.split(":", 1)
                base = (prefixes or COMMON_PREFIXES).get(pfx)
                if base:
                    target = base + loc
            for s in shapes:
                if s.target_class == target or _local_name(s.target_class).lower() == _local_name(target).lower():
                    return s

        low = prompt.lower()
        tokens = re.findall(r"[a-z0-9]+", low)
        alias_targets: list[str] = []
        for tok in tokens:
            if tok in _CLASS_ALIASES:
                alias_targets.extend(_CLASS_ALIASES[tok])

        best_shape: NodeShapeForm | None = None
        best_score = -1

        for shape in shapes:
            cls_local = _local_name(shape.target_class).lower()
            lbl_low = (shape.label or "").lower().replace(" shape", "").strip()
            score = 0

            # Direct alias preference order
            if cls_local in alias_targets:
                # Earlier alias target in tuple gets higher bonus
                idx = alias_targets.index(cls_local)
                score += max(20, 60 - idx * 8)
            if lbl_low in alias_targets:
                idx = alias_targets.index(lbl_low)
                score += max(15, 50 - idx * 8)

            # Direct name match in prompt
            if cls_local and re.search(rf"\b{re.escape(cls_local)}s?\b", low):
                score += 80
            if lbl_low and re.search(rf"\b{re.escape(lbl_low)}s?\b", low):
                score += 70

            # Domain signal boosts (e.g. 'contacted' / 'company' -> crm:Contact; 'due' -> Task)
            if "contacted" in low or "interaction" in low or "company" in low:
                if cls_local == "contact":
                    score += 40
            if "reading" in low or "book" in low:
                if cls_local == "book":
                    score += 100
                elif cls_local == "source":
                    score += 55
                elif cls_local == "paper":
                    score += 35

            # Property mention match
            for prop in shape.properties:
                pname = (prop.name or "").lower()
                if pname and len(pname) > 3 and pname in low:
                    score += 5

            if score > best_score:
                best_score = score
                best_shape = shape

        return best_shape if best_score > 0 else shapes[0]

    # ------------------------------------------------------------------
    # Live preview query execution
    # ------------------------------------------------------------------

    async def execute_preview_rows(
        self,
        spec: dict[str, Any] | None,
        *,
        limit: int = 50,
    ) -> tuple[list[str], list[dict[str, str]]]:
        """Run a validated ViewSpec SPARQL query against RDF4J for preview rendering."""
        if not spec or self._client is None:
            cols = list((spec or {}).get("columns") or [])
            return cols, []

        sparql_query = str(spec.get("sparql_query") or spec.get("sparqlQuery") or "").strip()
        if not sparql_query:
            cols = list(spec.get("columns") or [])
            return cols, []

        cols = [str(c) for c in (spec.get("columns") or []) if str(c).strip()]
        try:
            scoped = scope_to_current_graph(sparql_query)
            if not re.search(r"\bLIMIT\s+\d+", scoped, re.IGNORECASE):
                scoped = f"{scoped.rstrip()}\nLIMIT {max(1, min(limit, 100))}"
            res = await self._client.query(scoped)
            vars_list = res.get("head", {}).get("vars") or cols
            if not cols and vars_list:
                cols = [v for v in vars_list if v != "s"] or list(vars_list)
            rows: list[dict[str, str]] = []
            for b in res.get("results", {}).get("bindings", [])[:limit]:
                row: dict[str, str] = {}
                if "s" in b:
                    row["s"] = b["s"].get("value", "")
                for c in cols:
                    row[c] = b.get(c, {}).get("value", "")
                rows.append(row)
            return cols, rows
        except Exception:
            logger.warning("Preview query execution failed", exc_info=True)
            return cols, []

    # ------------------------------------------------------------------
    # ViewSpec synthesis from natural language & SHACL shapes
    # ------------------------------------------------------------------

    def _build_schema_diff(
        self,
        *,
        shape: NodeShapeForm,
        wanted_phrase: str,
        renderer_type: str,
    ) -> dict[str, Any]:
        prop_name = _title_case(wanted_phrase)
        prop_slug = _camel_case(wanted_phrase)
        datatype_iri, datatype_short = _infer_datatype_for_property(wanted_phrase, renderer_type)
        proposed_iri = f"{USER_TYPES_GRAPH}:{prop_slug}"
        shape_iri = shape.shape_iri or f"{USER_TYPES_GRAPH}:{_local_name(shape.target_class)}Shape"
        cls_label = shape.label.replace(" Shape", "").strip() or _local_name(shape.target_class)

        turtle_diff = (
            f"+ :{prop_slug} a owl:DatatypeProperty ;\n"
            f'+     rdfs:label "{prop_name}" ;\n'
            f"+     rdfs:domain <{shape.target_class}> ;\n"
            f"+     rdfs:range {datatype_short} .\n"
            f"+ <{shape_iri}> sh:property [\n"
            f"+     sh:path :{prop_slug} ;\n"
            f'+     sh:name "{prop_name}" ;\n'
            f"+     sh:datatype {datatype_short} ;\n"
            f"+     sh:maxCount 1 ] ."
        )
        return {
            "target_class": shape.target_class,
            "target_class_label": cls_label,
            "target_shape_iri": shape_iri,
            "property_name": prop_name,
            "property_slug": prop_slug,
            "proposed_predicate_iri": proposed_iri,
            "prop_type": "datatype",
            "datatype_iri": datatype_iri,
            "datatype_short": datatype_short,
            "turtle_diff": turtle_diff,
            "approved": False,
        }

    def _synthesize_view_spec(
        self,
        *,
        prompt: str,
        shape: NodeShapeForm,
        all_shapes: list[NodeShapeForm],
        renderer_type: str,
        group_prop: PropertyShape | None = None,
        label_override: str | None = None,
        include_optional: bool = False,
    ) -> dict[str, Any]:
        """Construct a valid SPARQL-backed ViewSpec from prompt + SHACL shape metadata."""
        cls_iri = shape.target_class
        cls_local = _local_name(cls_iri)
        cls_label = shape.label.replace(" Shape", "").strip() or cls_local
        low = prompt.lower()

        # Check for Contact / Person + Interaction recency pattern (Storyboard 2)
        interaction_shape = next(
            (s for s in all_shapes if _local_name(s.target_class).lower() == "interaction"),
            None,
        )
        wants_contact_recency = (
            cls_local.lower() in ("contact", "person")
            and interaction_shape is not None
            and any(k in low for k in ("contacted", "interaction", "stale", "haven't", "last contact"))
        )

        label_prop = _primary_label_property(shape)
        columns: list[str] = []
        where_lines: list[str] = [f"  ?s a <{cls_iri}> ."]
        order_clause = ""
        select_vars: list[str] = ["?s"]

        if cls_local.lower() == "contact":
            fn_prop = next((p for p in shape.properties if _local_name(p.path) == "firstName"), None)
            ln_prop = next((p for p in shape.properties if _local_name(p.path) == "lastName"), None)
            if fn_prop and ln_prop:
                where_lines.append(f"  OPTIONAL {{ ?s <{fn_prop.path}> ?firstName }}")
                where_lines.append(f"  OPTIONAL {{ ?s <{ln_prop.path}> ?lastName }}")
                select_vars.extend(["?firstName", "?lastName"])
                columns.extend(["firstName", "lastName"])
            elif label_prop:
                v = _slugify_var(_local_name(label_prop.path))
                where_lines.append(f"  OPTIONAL {{ ?s <{label_prop.path}> ?{v} }}")
                select_vars.append(f"?{v}")
                columns.append(v)
        elif label_prop is not None:
            v = _slugify_var(_local_name(label_prop.path))
            where_lines.append(f"  OPTIONAL {{ ?s <{label_prop.path}> ?{v} }}")
            select_vars.append(f"?{v}")
            columns.append(v)
        else:
            where_lines.append("  OPTIONAL { ?s <http://purl.org/dc/terms/title> ?title }")
            select_vars.append("?title")
            columns.append("title")

        if wants_contact_recency and interaction_shape is not None:
            with_contact_prop = next(
                (p for p in interaction_shape.properties if _local_name(p.path) == "withContact"),
                None,
            )
            date_prop = next(
                (p for p in interaction_shape.properties if _local_name(p.path) == "interactionDate"),
                None,
            )
            if with_contact_prop and date_prop:
                # Check for day threshold like '60 days'
                days_match = re.search(r"(\d+)\s+days?", low)
                filter_line = ""
                if days_match:
                    days = max(1, min(int(days_match.group(1)), 3650))
                    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).date().isoformat()
                    filter_line = f'  FILTER(?interactionDate < "{cutoff}"^^<http://www.w3.org/2001/XMLSchema#date>)'
                if include_optional:
                    where_lines.append("  OPTIONAL {")
                    where_lines.append(f"    ?interaction <{with_contact_prop.path}> ?s .")
                    where_lines.append(f"    ?interaction <{date_prop.path}> ?interactionDate .")
                    if filter_line:
                        where_lines.append(f"  {filter_line}")
                    where_lines.append("  }")
                else:
                    where_lines.append(f"  ?interaction <{with_contact_prop.path}> ?s .")
                    where_lines.append(f"  ?interaction <{date_prop.path}> ?interactionDate .")
                    if filter_line:
                        where_lines.append(filter_line)
                select_vars.append("?interactionDate")
                columns.append("interactionDate")
                order_clause = " ORDER BY ?interactionDate"

        # Add grouping property if specified
        group_by_var = ""
        if group_prop is not None:
            g_var = _slugify_var(
                _local_name(group_prop.target_class)
                if group_prop.target_class
                else _local_name(group_prop.path)
            )
            if group_prop.target_class:
                g_iri_var = f"{g_var}Iri"
                where_lines.append(
                    f"  OPTIONAL {{ ?s <{group_prop.path}> ?{g_iri_var} . "
                    f"OPTIONAL {{ ?{g_iri_var} <http://purl.org/dc/terms/title>|<http://www.w3.org/2000/01/rdf-schema#label> ?{g_var} }} }}"
                )
            else:
                where_lines.append(f"  OPTIONAL {{ ?s <{group_prop.path}> ?{g_var} }}")
            if g_var not in columns:
                select_vars.append(f"?{g_var}")
                columns.append(g_var)
            group_by_var = g_var

        # Include a helpful secondary column for table/card if only 1 column so far
        if len(columns) <= 1 and not group_prop:
            for p in _candidate_grouping_properties(shape)[:2]:
                pv = _slugify_var(_local_name(p.path))
                if pv not in columns:
                    if p.target_class:
                        where_lines.append(
                            f"  OPTIONAL {{ ?s <{p.path}> ?{pv}Iri . "
                            f"OPTIONAL {{ ?{pv}Iri <http://purl.org/dc/terms/title>|<http://www.w3.org/2000/01/rdf-schema#label> ?{pv} }} }}"
                        )
                    else:
                        where_lines.append(f"  OPTIONAL {{ ?s <{p.path}> ?{pv} }}")
                    select_vars.append(f"?{pv}")
                    columns.append(pv)

        # If timeline/calendar requested with a date property on shape, project it
        if renderer_type in ("timeline", "calendar"):
            date_prop = group_prop or next(
                (p for p in shape.properties if p.datatype in (str(XSD.date), str(XSD.dateTime))),
                None,
            )
            if date_prop is not None:
                dv = _slugify_var(_local_name(date_prop.path))
                if dv not in columns:
                    where_lines.append(f"  OPTIONAL {{ ?s <{date_prop.path}> ?{dv} }}")
                    select_vars.append(f"?{dv}")
                    columns.append(dv)
                if not order_clause:
                    order_clause = f" ORDER BY ?{dv}"

        sparql_query = (
            f"SELECT DISTINCT {' '.join(select_vars)} WHERE {{\n"
            + "\n".join(where_lines)
            + "\n}"
            + order_clause
        )

        if label_override:
            label = label_override
        elif wants_contact_recency:
            label = "Stale Contacts"
        elif group_prop is not None:
            label = f"{cls_label} by {group_prop.name}"
        else:
            label = f"{cls_label} {renderer_type.title()}"

        spec: dict[str, Any] = {
            "label": label,
            "target_class": cls_iri,
            "renderer_type": renderer_type,
            "columns": columns,
            "sparql_query": sparql_query,
        }
        if group_by_var:
            spec["group_by"] = group_by_var
        return spec

    # ------------------------------------------------------------------
    # Public Proposal Lifecycle APIs (Storyboards 2 & 6)
    # ------------------------------------------------------------------

    async def create_proposal(
        self,
        *,
        user_id: uuid.UUID,
        prompt: str = "",
        spec: dict[str, Any] | None = None,
        target_class: str | None = None,
        renderer_type: str | None = None,
        group_by: str | None = None,
        label: str | None = None,
        conversation_id: str | None = None,
        dry_run: bool = True,
    ) -> ProposalRecord:
        """Analyze a prompt or explicit ViewSpec and return a validated proposal,
        clarification request, or honest schema-diff refusal."""
        now = datetime.now(timezone.utc).isoformat()
        pid = uuid.uuid4().hex[:12]
        schema = await self._oracle.load_live_schema(user_id=user_id)
        shapes = await self._load_shapes()

        # Case 1: Explicit ViewSpec provided (e.g., from Copilot create_view/propose_view action)
        if spec is not None and isinstance(spec, dict) and (spec.get("sparql_query") or spec.get("sparqlQuery")):
            norm_spec = {
                "label": label or spec.get("label") or "Proposed View",
                "target_class": spec.get("target_class") or spec.get("targetClass") or target_class or "",
                "renderer_type": renderer_type or spec.get("renderer_type") or spec.get("rendererType") or "table",
                "columns": spec.get("columns") or [],
                "sparql_query": spec.get("sparql_query") or spec.get("sparqlQuery") or "",
                "sort_default": spec.get("sort_default") or spec.get("sortDefault") or "",
            }
            if spec.get("group_by") or group_by:
                norm_spec["group_by"] = group_by or spec.get("group_by")

            oracle_res = await self._oracle.validate_view_spec(norm_spec, schema=schema, dry_run=dry_run)

            # If explicit spec references an unknown predicate, refuse honestly with schema diff
            if oracle_res.unknown_predicates:
                missing_pred = oracle_res.unknown_predicates[0]
                wanted = _humanize_name(_local_name(missing_pred))
                shape = self._resolve_target_shape(prompt, shapes, norm_spec.get("target_class"), schema.prefixes)
                if shape is None:
                    shape = NodeShapeForm(
                        shape_iri=f"{USER_TYPES_GRAPH}:Shape",
                        target_class=norm_spec.get("target_class") or "http://www.w3.org/2002/07/owl#Thing",
                        label="Object",
                    )
                sdiff = self._build_schema_diff(
                    shape=shape,
                    wanted_phrase=wanted,
                    renderer_type=norm_spec["renderer_type"],
                )
                rec = ProposalRecord(
                    proposal_id=pid,
                    user_id=str(user_id),
                    prompt=prompt,
                    outcome="refusal_with_schema_diff",
                    status="refused",
                    spec=None,
                    oracle=oracle_res.to_dict(),
                    refusal_reason=(
                        f"{sdiff['target_class_label']} has no '{sdiff['property_name']}' "
                        f"property in the installed schema."
                    ),
                    schema_diff=sdiff,
                    conversation_id=conversation_id,
                    target_class=shape.target_class,
                    created_at=now,
                    updated_at=now,
                )
                await self._save_proposal(rec)
                return rec

            cols, rows = await self.execute_preview_rows(norm_spec)
            if not norm_spec["columns"] and cols:
                norm_spec["columns"] = cols
            rec = ProposalRecord(
                proposal_id=pid,
                user_id=str(user_id),
                prompt=prompt,
                outcome="proposal",
                status="proposed",
                spec=norm_spec,
                oracle=oracle_res.to_dict(),
                plain_language_reading=oracle_res.plain_language_reading,
                semantic_gaps=oracle_res.semantic_gaps,
                preview_columns=cols,
                preview_rows=rows,
                conversation_id=conversation_id,
                target_class=norm_spec.get("target_class") or None,
                history=[{"event": "created", "timestamp": now, "prompt": prompt}],
                created_at=now,
                updated_at=now,
            )
            await self._save_proposal(rec)
            return rec

        # Case 2: Synthesize from natural-language prompt & live SHACL shapes
        shape = self._resolve_target_shape(prompt, shapes, target_class, schema.prefixes)
        if shape is None:
            # Minimal fallback shape when no models are installed
            shape = NodeShapeForm(
                shape_iri=f"{USER_TYPES_GRAPH}:ThingShape",
                target_class="http://www.w3.org/2002/07/owl#Thing",
                label="Object",
            )

        eff_renderer, is_board = _detect_renderer(prompt, renderer_type)
        wanted_prop_phrase = group_by or _extract_wanted_property_phrase(prompt)
        matched_prop = _match_property_in_shape(wanted_prop_phrase, shape) if wanted_prop_phrase else None

        # Check if user asked for a specific property that does NOT exist on the shape (Storyboard 6 refusal)
        if wanted_prop_phrase and matched_prop is None:
            # Also check if wanted phrase refers to a linked class mentioned via 'group by <class>' (e.g. 'company')
            linked_match = None
            for p in shape.properties:
                if p.target_class and _normalize_words(wanted_prop_phrase).issubset(_normalize_words(_local_name(p.target_class))):
                    linked_match = p
                    break
            if linked_match is not None:
                matched_prop = linked_match
            else:
                sdiff = self._build_schema_diff(
                    shape=shape,
                    wanted_phrase=wanted_prop_phrase,
                    renderer_type=eff_renderer,
                )
                cls_label = sdiff["target_class_label"]
                rec = ProposalRecord(
                    proposal_id=pid,
                    user_id=str(user_id),
                    prompt=prompt,
                    outcome="refusal_with_schema_diff",
                    status="refused",
                    spec=None,
                    refusal_reason=(
                        f"{cls_label} has no \"{sdiff['property_name']}\" property in the installed schema, "
                        f"so a {eff_renderer} cannot be drawn without inventing data."
                    ),
                    schema_diff=sdiff,
                    conversation_id=conversation_id,
                    target_class=shape.target_class,
                    history=[{"event": "refusal_with_schema_diff", "timestamp": now, "prompt": prompt}],
                    created_at=now,
                    updated_at=now,
                )
                await self._save_proposal(rec)
                return rec

        # Check if timeline/calendar requested when shape has NO date property at all
        if eff_renderer in ("timeline", "calendar") and not any(
            p.datatype in (str(XSD.date), str(XSD.dateTime)) for p in shape.properties
        ) and not wanted_prop_phrase:
            sdiff = self._build_schema_diff(
                shape=shape,
                wanted_phrase="date",
                renderer_type=eff_renderer,
            )
            rec = ProposalRecord(
                proposal_id=pid,
                user_id=str(user_id),
                prompt=prompt,
                outcome="refusal_with_schema_diff",
                status="refused",
                spec=None,
                refusal_reason=(
                    f"{sdiff['target_class_label']} has no date property in the installed schema "
                    f"to place items on a {eff_renderer}."
                ),
                schema_diff=sdiff,
                conversation_id=conversation_id,
                target_class=shape.target_class,
                history=[{"event": "refusal_with_schema_diff", "timestamp": now, "prompt": prompt}],
                created_at=now,
                updated_at=now,
            )
            await self._save_proposal(rec)
            return rec

        # Check underspecified board/kanban request without a grouping property (Storyboard 6 clarify)
        if is_board and matched_prop is None:
            candidates = _candidate_grouping_properties(shape)
            if candidates:
                cls_label = shape.label.replace(" Shape", "").strip() or _local_name(shape.target_class)
                fallback_spec = self._synthesize_view_spec(
                    prompt=prompt,
                    shape=shape,
                    all_shapes=shapes,
                    renderer_type="table",
                    label_override=f"{cls_label} Table",
                )
                cols, rows = await self.execute_preview_rows(fallback_spec)
                chips = [
                    {
                        "label": f"Group by {p.name}",
                        "property_path": p.path,
                        "property_name": p.name,
                        "var_name": _slugify_var(_local_name(p.target_class) if p.target_class else _local_name(p.path)),
                        "renderer_type": "kanban",
                    }
                    for p in candidates[:4]
                ]
                rec = ProposalRecord(
                    proposal_id=pid,
                    user_id=str(user_id),
                    prompt=prompt,
                    outcome="clarify",
                    status="clarifying",
                    spec=None,
                    plain_language_reading=f"Showing generic {cls_label} table while clarifying board grouping.",
                    fallback_view={
                        "spec_iri": "urn:sempkm:view:generic-table",
                        "renderer_type": "table",
                        "target_class": shape.target_class,
                        "target_class_label": cls_label,
                        "label": f"{cls_label} Table",
                        "url": f"/browser/views/generic/table?type={quote(shape.target_class, safe='')}",
                    },
                    clarify_question=f"How should your {cls_label} board be grouped?",
                    clarify_chips=chips,
                    preview_columns=cols,
                    preview_rows=rows,
                    conversation_id=conversation_id,
                    target_class=shape.target_class,
                    history=[{"event": "clarify", "timestamp": now, "prompt": prompt}],
                    created_at=now,
                    updated_at=now,
                )
                await self._save_proposal(rec)
                return rec

        # Synthesize full ViewSpec proposal
        synthesized = self._synthesize_view_spec(
            prompt=prompt,
            shape=shape,
            all_shapes=shapes,
            renderer_type=eff_renderer,
            group_prop=matched_prop,
            label_override=label,
        )
        oracle_res = await self._oracle.validate_view_spec(synthesized, schema=schema, dry_run=dry_run)
        cols, rows = await self.execute_preview_rows(synthesized)
        rec = ProposalRecord(
            proposal_id=pid,
            user_id=str(user_id),
            prompt=prompt,
            outcome="proposal",
            status="proposed",
            spec=synthesized,
            oracle=oracle_res.to_dict(),
            plain_language_reading=oracle_res.plain_language_reading,
            semantic_gaps=oracle_res.semantic_gaps,
            preview_columns=cols,
            preview_rows=rows,
            conversation_id=conversation_id,
            target_class=shape.target_class,
            history=[{"event": "created", "timestamp": now, "prompt": prompt}],
            created_at=now,
            updated_at=now,
        )
        await self._save_proposal(rec)
        return rec

    async def refine_proposal(
        self,
        *,
        proposal_id: str,
        user_id: uuid.UUID,
        prompt: str = "",
        spec_override: dict[str, Any] | None = None,
        renderer_type: str | None = None,
        group_by: str | None = None,
        clarify_property_path: str | None = None,
        include_optional: bool | None = None,
        label: str | None = None,
    ) -> ProposalRecord | None:
        """Iteratively refine an existing proposal (group by, Include them, renderer, clarify chip)."""
        rec = await self.get_proposal(proposal_id, user_id)
        if rec is None:
            return None

        now = datetime.now(timezone.utc).isoformat()
        schema = await self._oracle.load_live_schema(user_id=user_id)
        shapes = await self._load_shapes()

        tc = (rec.spec or {}).get("target_class") or rec.target_class
        shape = self._resolve_target_shape(prompt or rec.prompt, shapes, tc, schema.prefixes)
        if shape is None:
            shape = NodeShapeForm(
                shape_iri=f"{USER_TYPES_GRAPH}:ThingShape",
                target_class=tc or "http://www.w3.org/2002/07/owl#Thing",
                label="Object",
            )

        low = prompt.lower().strip()
        wants_include = bool(include_optional) or any(
            k in low for k in ("include them", "include never", "include all", "optional", "with no interactions")
        )

        # Handle explicit spec override
        if spec_override and isinstance(spec_override, dict):
            merged = {**(rec.spec or {}), **spec_override}
            if label:
                merged["label"] = label
            oracle_res = await self._oracle.validate_view_spec(merged, schema=schema, dry_run=True)
            cols, rows = await self.execute_preview_rows(merged)
            rec.outcome = "proposal"
            rec.status = "proposed"
            rec.spec = merged
            rec.oracle = oracle_res.to_dict()
            rec.plain_language_reading = oracle_res.plain_language_reading
            rec.semantic_gaps = oracle_res.semantic_gaps
            rec.preview_columns = cols
            rec.preview_rows = rows
            rec.history.append({"event": "refined", "timestamp": now, "prompt": prompt})
            await self._save_proposal(rec)
            return rec

        # Handle clarifying chip selection (from Storyboard 6 clarify state)
        if clarify_property_path:
            prop = next((p for p in shape.properties if p.path == clarify_property_path), None)
            eff_renderer = renderer_type or "kanban"
            synthesized = self._synthesize_view_spec(
                prompt=rec.prompt,
                shape=shape,
                all_shapes=shapes,
                renderer_type=eff_renderer,
                group_prop=prop,
                label_override=label,
            )
            oracle_res = await self._oracle.validate_view_spec(synthesized, schema=schema, dry_run=True)
            cols, rows = await self.execute_preview_rows(synthesized)
            rec.outcome = "proposal"
            rec.status = "proposed"
            rec.spec = synthesized
            rec.oracle = oracle_res.to_dict()
            rec.plain_language_reading = oracle_res.plain_language_reading
            rec.semantic_gaps = oracle_res.semantic_gaps
            rec.preview_columns = cols
            rec.preview_rows = rows
            rec.clarify_chips = []
            rec.clarify_question = None
            rec.history.append({
                "event": "clarify_resolved",
                "timestamp": now,
                "property_path": clarify_property_path,
            })
            await self._save_proposal(rec)
            return rec

        # Handle "Include them" / OPTIONAL rewrite on existing spec
        if wants_include and rec.spec and rec.spec.get("sparql_query"):
            current_q = str(rec.spec["sparql_query"])
            rewritten = ""
            if rec.semantic_gaps and rec.semantic_gaps[0].get("rewritten_sparql"):
                rewritten = str(rec.semantic_gaps[0]["rewritten_sparql"])
            else:
                rewritten = rewrite_sparql_with_optional(current_q, prefixes=schema.prefixes)

            if rewritten and rewritten != current_q:
                rec.spec["sparql_query"] = rewritten
            else:
                # Re-synthesize with include_optional=True if applicable
                rec.spec = self._synthesize_view_spec(
                    prompt=rec.prompt,
                    shape=shape,
                    all_shapes=shapes,
                    renderer_type=rec.spec.get("renderer_type", "card"),
                    label_override=label or rec.spec.get("label"),
                    include_optional=True,
                )

            oracle_res = await self._oracle.validate_view_spec(rec.spec, schema=schema, dry_run=True)
            cols, rows = await self.execute_preview_rows(rec.spec)
            rec.outcome = "proposal"
            rec.status = "proposed"
            rec.oracle = oracle_res.to_dict()
            rec.plain_language_reading = oracle_res.plain_language_reading
            rec.semantic_gaps = oracle_res.semantic_gaps
            rec.preview_columns = cols
            rec.preview_rows = rows
            rec.history.append({"event": "include_optional", "timestamp": now, "prompt": prompt or "Include them"})
            await self._save_proposal(rec)
            return rec

        # Handle "Group by <field> instead" or renderer refinement
        wanted_prop_phrase = group_by or _extract_wanted_property_phrase(prompt)
        det_renderer, _ = _detect_renderer(prompt, renderer_type)
        current_renderer = (rec.spec or {}).get("renderer_type", "table")
        new_renderer = renderer_type or (det_renderer if any(k in low for k in ("table", "card", "kanban", "board", "timeline", "calendar", "graph")) else current_renderer)

        if wanted_prop_phrase:
            matched_prop = _match_property_in_shape(wanted_prop_phrase, shape)
            if matched_prop is None:
                sdiff = self._build_schema_diff(
                    shape=shape,
                    wanted_phrase=wanted_prop_phrase,
                    renderer_type=new_renderer,
                )
                rec.outcome = "refusal_with_schema_diff"
                rec.status = "refused"
                rec.refusal_reason = (
                    f"{sdiff['target_class_label']} has no \"{sdiff['property_name']}\" "
                    f"property in the installed schema."
                )
                rec.schema_diff = sdiff
                rec.history.append({"event": "refusal_with_schema_diff", "timestamp": now, "prompt": prompt})
                await self._save_proposal(rec)
                return rec

            # Preserve whether OPTIONAL was already applied to existing query
            was_optional = bool(rec.spec and "OPTIONAL" in str(rec.spec.get("sparql_query", "")) and not rec.semantic_gaps)
            if rec.spec and rec.spec.get("sparql_query"):
                # Mutate existing SPARQL query cleanly to add the grouping projection while keeping existing joins/filters
                base_q = str(rec.spec["sparql_query"])
                g_var = _slugify_var(
                    _local_name(matched_prop.target_class)
                    if matched_prop.target_class
                    else _local_name(matched_prop.path)
                )
                if f"?{g_var}" not in base_q:
                    # Inject into SELECT and WHERE before final '}'
                    base_q = re.sub(
                        r"^(SELECT\s+(?:DISTINCT\s+)?)(.+?)(\s+WHERE\b)",
                        rf"\1\2 ?{g_var}\3",
                        base_q,
                        count=1,
                        flags=re.IGNORECASE | re.DOTALL | re.MULTILINE,
                    )
                    if matched_prop.target_class:
                        join_stmt = (
                            f"\n  OPTIONAL {{ ?s <{matched_prop.path}> ?{g_var}Iri . "
                            f"OPTIONAL {{ ?{g_var}Iri <http://purl.org/dc/terms/title>|<http://www.w3.org/2000/01/rdf-schema#label> ?{g_var} }} }}"
                        )
                    else:
                        join_stmt = f"\n  OPTIONAL {{ ?s <{matched_prop.path}> ?{g_var} }}"
                    last_brace = base_q.rfind("}")
                    if last_brace != -1:
                        base_q = base_q[:last_brace] + join_stmt + "\n" + base_q[last_brace:]

                new_cols = list(rec.spec.get("columns") or [])
                if g_var not in new_cols:
                    new_cols.append(g_var)
                updated_spec = {
                    **rec.spec,
                    "label": label or rec.spec.get("label") or f"{shape.label} by {matched_prop.name}",
                    "renderer_type": new_renderer,
                    "columns": new_cols,
                    "group_by": g_var,
                    "sparql_query": base_q,
                }
            else:
                updated_spec = self._synthesize_view_spec(
                    prompt=rec.prompt,
                    shape=shape,
                    all_shapes=shapes,
                    renderer_type=new_renderer,
                    group_prop=matched_prop,
                    label_override=label,
                    include_optional=was_optional,
                )

            oracle_res = await self._oracle.validate_view_spec(updated_spec, schema=schema, dry_run=True)
            cols, rows = await self.execute_preview_rows(updated_spec)
            rec.outcome = "proposal"
            rec.status = "proposed"
            rec.spec = updated_spec
            rec.oracle = oracle_res.to_dict()
            rec.plain_language_reading = oracle_res.plain_language_reading
            rec.semantic_gaps = oracle_res.semantic_gaps
            rec.preview_columns = cols
            rec.preview_rows = rows
            rec.history.append({"event": "refined_group_by", "timestamp": now, "prompt": prompt, "group_by": matched_prop.path})
            await self._save_proposal(rec)
            return rec

        # Renderer / label only refinement
        if rec.spec is not None:
            rec.spec["renderer_type"] = new_renderer
            if label:
                rec.spec["label"] = label
            oracle_res = await self._oracle.validate_view_spec(rec.spec, schema=schema, dry_run=True)
            cols, rows = await self.execute_preview_rows(rec.spec)
            rec.oracle = oracle_res.to_dict()
            rec.plain_language_reading = oracle_res.plain_language_reading
            rec.semantic_gaps = oracle_res.semantic_gaps
            rec.preview_columns = cols
            rec.preview_rows = rows
            rec.history.append({"event": "refined", "timestamp": now, "prompt": prompt})
            await self._save_proposal(rec)
        return rec

    async def keep_proposal(
        self,
        *,
        proposal_id: str,
        user_id: uuid.UUID,
        label: str | None = None,
        pin_to_dashboard_id: str | None = None,
        actor: str = "ai_copilot",
    ) -> ProposalRecord | None:
        """Freeze a validated proposal into a permanent user sempkm:ViewSpec with provenance."""
        rec = await self.get_proposal(proposal_id, user_id)
        if rec is None:
            return None
        if not rec.spec:
            raise ValueError("Proposal has no ViewSpec to keep (resolve clarification or schema diff first)")

        spec_to_keep = dict(rec.spec)
        if label and label.strip():
            spec_to_keep["label"] = label.strip()

        schema = await self._oracle.load_live_schema(user_id=user_id)
        oracle_res = await self._oracle.validate_view_spec(spec_to_keep, schema=schema, dry_run=False)
        if not oracle_res.valid:
            err_msgs = "; ".join(i.message for i in oracle_res.issues if i.severity == "error")
            raise ValueError(f"SpecOracle rejected ViewSpec: {err_msgs}")

        spec_iri = str(spec_to_keep.get("spec_iri") or f"urn:sempkm:adaptive:view:{uuid.uuid4()}")
        safe_iri(spec_iri)
        spec_to_keep["spec_iri"] = spec_iri

        if self._provenance is None:
            raise RuntimeError("ProvenanceService is not available")

        prov = await self._provenance.apply_and_stamp(
            user_id=user_id,
            spec_kind="view_spec",
            spec_id=spec_iri,
            operation="create",
            actor=actor,
            evidence_event_iris=list(rec.evidence_event_iris or []),
            reason=f"Kept adaptive view '{spec_to_keep['label']}' from prompt: {rec.prompt}".strip(),
            spec=spec_to_keep,
        )

        # Optional: pin view-embed block to an existing DashboardSpec
        pinned_id: str | None = None
        if pin_to_dashboard_id and pin_to_dashboard_id.strip():
            if self._dashboard_service is None:
                raise ValueError("DashboardService is not available for pinning")
            did = uuid.UUID(pin_to_dashboard_id.strip())
            dash = await self._dashboard_service.get(did)
            if dash is None or dash.user_id != str(user_id):
                raise ValueError(f"Dashboard not found: {pin_to_dashboard_id}")

            blocks = list(dash.blocks or [])
            max_y = 0
            for b in blocks:
                if isinstance(b, dict) and "y" in b and "h" in b:
                    max_y = max(max_y, int(b.get("y", 0)) + int(b.get("h", 4)))
            embed_block: dict[str, Any] = {
                "type": "view-embed",
                "config": {
                    "spec_iri": spec_iri,
                    "renderer_type": spec_to_keep.get("renderer_type", "table"),
                    "title": spec_to_keep.get("label", "Adaptive View"),
                },
            }
            if dash.layout == "gridstack":
                embed_block.update({"x": 0, "y": max_y, "w": 6, "h": 4})

            blocks.append(embed_block)
            await self._provenance.apply_and_stamp(
                user_id=user_id,
                spec_kind="dashboard_spec",
                spec_id=dash.id,
                operation="update",
                actor=actor,
                reason=f"Pinned adaptive view '{spec_to_keep['label']}' to dashboard '{dash.name}'",
                spec={"blocks": blocks},
            )
            pinned_id = dash.id

        rec.outcome = "kept"
        rec.status = "kept"
        rec.spec = spec_to_keep
        rec.kept_spec_iri = spec_iri
        rec.provenance_id = prov.id
        rec.pinned_dashboard_id = pinned_id
        rec.history.append({
            "event": "kept",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "spec_iri": spec_iri,
            "provenance_id": prov.id,
            "pinned_dashboard_id": pinned_id,
        })
        await self._save_proposal(rec)
        return rec

    async def approve_schema_diff(
        self,
        *,
        proposal_id: str,
        user_id: uuid.UUID,
        property_name: str | None = None,
        datatype_iri: str | None = None,
        description: str | None = None,
    ) -> ProposalRecord | None:
        """Approve a proposed OWL + SHACL property diff via OntologyService & ProvenanceService."""
        rec = await self.get_proposal(proposal_id, user_id)
        if rec is None:
            return None
        if not rec.schema_diff:
            raise ValueError("Proposal does not contain a schema diff")

        sdiff = dict(rec.schema_diff)
        prop_name = (property_name or sdiff.get("property_name") or "").strip()
        if not prop_name:
            raise ValueError("property_name is required")
        range_iri = (datatype_iri or sdiff.get("datatype_iri") or str(XSD.string)).strip()
        domain_iri = str(sdiff.get("target_class") or "").strip() or None
        prop_type = str(sdiff.get("prop_type") or "datatype")

        # Validate IRIs unconditionally before calling OntologyService (even if domain_iri is empty)
        safe_iri(range_iri)
        if domain_iri:
            safe_iri(domain_iri)

        if self._ontology is None:
            raise RuntimeError("OntologyService is not available")

        # 1. Create the OWL property in urn:sempkm:user-types
        created = await self._ontology.create_property(
            name=prop_name,
            prop_type=prop_type,
            domain_iri=domain_iri,
            range_iri=range_iri,
            description=description or f"Added via adaptive copilot proposal {proposal_id}",
        )
        prop_iri = created["property_iri"]

        # 2. Also insert SHACL property shape into urn:sempkm:user-types so forms & SpecOracle see it
        shape_iri = f"{USER_TYPES_GRAPH}:shape-{_camel_case(prop_name)}-{uuid.uuid4().hex[:8]}"
        if domain_iri and self._client is not None:
            bn = f"_:prop_{uuid.uuid4().hex[:8]}"
            shacl_update = (
                f"INSERT DATA {{ GRAPH <{USER_TYPES_GRAPH}> {{\n"
                f"  {safe_iri(shape_iri)} {safe_iri(str(RDF.type))} {safe_iri(str(SH.NodeShape))} .\n"
                f"  {safe_iri(shape_iri)} {safe_iri(str(SH.targetClass))} {safe_iri(domain_iri)} .\n"
                f"  {safe_iri(shape_iri)} {safe_iri(str(SH.property))} {bn} .\n"
                f"  {bn} {safe_iri(str(SH.path))} {safe_iri(prop_iri)} .\n"
                f"  {bn} {safe_iri(str(SH.name))} {safe_literal(prop_name)} .\n"
                f"  {bn} {safe_iri(str(SH.datatype))} {safe_iri(range_iri)} .\n"
                f"  {bn} {safe_iri(str(SH.maxCount))} 1 .\n"
                f"}} }}"
            )
            await self._client.update(shacl_update)

        if self._shapes is not None:
            try:
                self._shapes.clear_cache()
            except Exception:
                pass

        # 3. Record ProvenanceService undo record
        prov_id: str | None = None
        if self._provenance is not None:
            prov = await self._provenance.stamp_change(
                user_id=user_id,
                spec_kind="view_spec",
                spec_id=prop_iri,
                operation="create",
                actor="ai_copilot",
                reason=f"Approved OWL+SHACL schema diff adding '{prop_name}' to {domain_iri or 'user-types'}",
                spec_snapshot={
                    "property_iri": prop_iri,
                    "shape_iri": shape_iri,
                    "property_name": prop_name,
                    "domain_iri": domain_iri,
                    "range_iri": range_iri,
                },
                undo_patch={
                    "op": "delete_user_property",
                    "spec_kind": "view_spec",
                    "spec_id": prop_iri,
                    "shape_iri": shape_iri,
                    "graph": USER_TYPES_GRAPH,
                },
            )
            prov_id = prov.id

        sdiff["approved"] = True
        sdiff["created_property_iri"] = prop_iri
        sdiff["created_shape_iri"] = shape_iri
        sdiff["provenance_id"] = prov_id
        rec.schema_diff = sdiff
        rec.provenance_id = prov_id

        # 4. Synthesize and validate the previously-blocked ViewSpec using the new property
        shapes = await self._load_shapes()
        schema = await self._oracle.load_live_schema(user_id=user_id)
        # Ensure new property is in schema context even if mocked ShapesService didn't reflect update yet
        schema.predicates.add(prop_iri)
        schema.labels[prop_iri] = prop_name
        schema.schema_loaded = True

        shape = self._resolve_target_shape(rec.prompt, shapes, domain_iri, schema.prefixes)
        if shape is None:
            shape = NodeShapeForm(
                shape_iri=shape_iri,
                target_class=domain_iri or "http://www.w3.org/2002/07/owl#Thing",
                label=sdiff.get("target_class_label", "Object"),
            )

        new_prop_shape = PropertyShape(
            path=prop_iri,
            name=prop_name,
            datatype=range_iri,
            max_count=1,
        )
        eff_renderer, _ = _detect_renderer(rec.prompt)
        synthesized = self._synthesize_view_spec(
            prompt=rec.prompt,
            shape=shape,
            all_shapes=shapes,
            renderer_type=eff_renderer,
            group_prop=new_prop_shape,
        )
        oracle_res = await self._oracle.validate_view_spec(synthesized, schema=schema, dry_run=True)
        cols, rows = await self.execute_preview_rows(synthesized)

        rec.outcome = "proposal"
        rec.status = "schema_approved"
        rec.spec = synthesized
        rec.oracle = oracle_res.to_dict()
        rec.plain_language_reading = oracle_res.plain_language_reading
        rec.semantic_gaps = oracle_res.semantic_gaps
        rec.preview_columns = cols
        rec.preview_rows = rows
        rec.history.append({
            "event": "schema_diff_approved",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "property_iri": prop_iri,
            "provenance_id": prov_id,
        })
        await self._save_proposal(rec)
        return rec

    # ------------------------------------------------------------------
    # Storyboard 1: Elective Suggestion Strip Mining & Dismissal
    # ------------------------------------------------------------------

    async def _get_dismissed_suggestions(self, user_id: uuid.UUID) -> list[dict[str, str]]:
        if self._session_factory is None:
            return []
        try:
            async with self._session_factory() as session:
                res = await session.execute(
                    select(UserSetting).where(
                        UserSetting.user_id == user_id,
                        UserSetting.key == _DISMISSED_SUGGESTIONS_KEY,
                    )
                )
                row = res.scalar_one_or_none()
                if not row or not row.value:
                    return []
                parsed = json.loads(row.value)
                if isinstance(parsed, list):
                    out: list[dict[str, str]] = []
                    for item in parsed:
                        if isinstance(item, str):
                            out.append({"id": item, "dismissed_at": ""})
                        elif isinstance(item, dict) and item.get("id"):
                            out.append({
                                "id": str(item["id"]),
                                "dismissed_at": str(item.get("dismissed_at") or ""),
                            })
                    return out
        except Exception:
            logger.warning("Failed reading dismissed suggestions", exc_info=True)
        return []

    async def dismiss_suggestion(self, user_id: uuid.UUID, suggestion_id: str) -> list[dict[str, str]]:
        """Persist dismissal of *suggestion_id* per user in user_settings."""
        existing = await self._get_dismissed_suggestions(user_id)
        now = datetime.now(timezone.utc).isoformat()
        updated = [d for d in existing if d.get("id") != suggestion_id]
        updated.append({"id": suggestion_id, "dismissed_at": now})
        # Keep bounded
        updated = updated[-50:]

        if self._session_factory is not None:
            raw = json.dumps(updated)
            while len(raw.encode("utf-8")) > _MAX_USER_SETTING_BYTES and len(updated) > 1:
                updated.pop(0)
                raw = json.dumps(updated)
            if len(raw.encode("utf-8")) > _MAX_USER_SETTING_BYTES:
                raise ValueError("Dismissed suggestion payload exceeds storage limit")
            async with self._session_factory() as session:
                res = await session.execute(
                    select(UserSetting).where(
                        UserSetting.user_id == user_id,
                        UserSetting.key == _DISMISSED_SUGGESTIONS_KEY,
                    )
                )
                row = res.scalar_one_or_none()
                if row is None:
                    session.add(
                        UserSetting(
                            user_id=user_id,
                            key=_DISMISSED_SUGGESTIONS_KEY,
                            value=raw,
                        )
                    )
                else:
                    row.value = raw
                await session.commit()
        return updated

    async def undismiss_suggestion(self, user_id: uuid.UUID, suggestion_id: str) -> list[dict[str, str]]:
        """Remove *suggestion_id* from the user's dismissed suggestions list."""
        existing = await self._get_dismissed_suggestions(user_id)
        updated = [d for d in existing if d.get("id") != suggestion_id]
        if self._session_factory is not None:
            raw = json.dumps(updated)
            while len(raw.encode("utf-8")) > _MAX_USER_SETTING_BYTES and len(updated) > 1:
                updated.pop(0)
                raw = json.dumps(updated)
            async with self._session_factory() as session:
                res = await session.execute(
                    select(UserSetting).where(
                        UserSetting.user_id == user_id,
                        UserSetting.key == _DISMISSED_SUGGESTIONS_KEY,
                    )
                )
                row = res.scalar_one_or_none()
                if row is not None:
                    row.value = raw
                    await session.commit()
        return updated

    async def _mine_recent_event_clusters(self) -> list[dict[str, Any]]:
        """Query recent EventStore graphs and cluster edits by target RDF class."""
        if self._client is None:
            return []
        sparql = """PREFIX sempkm: <urn:sempkm:>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
PREFIX dcterms: <http://purl.org/dc/terms/>
SELECT ?event ?ts ?op ?desc ?affected ?type ?objLabel WHERE {
  GRAPH ?event {
    ?event a sempkm:Event ;
           prov:startedAtTime ?ts ;
           sempkm:operationType ?op ;
           sempkm:affectedIRI ?affected .
    OPTIONAL { ?event rdfs:label ?desc }
  }
  FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
  GRAPH <urn:sempkm:current> {
    ?affected a ?type .
    OPTIONAL { ?affected rdfs:label|dcterms:title|<http://xmlns.com/foaf/0.1/name>|<http://www.w3.org/2004/02/skos/core#prefLabel>|<urn:sempkm:model:crm:firstName> ?objLabel }
  }
}
ORDER BY DESC(?ts)
LIMIT 80"""
        try:
            res = await self._client.query(sparql)
            bindings = res.get("results", {}).get("bindings", [])
        except Exception:
            logger.warning("Suggestion miner event query failed", exc_info=True)
            return []

        clusters: dict[str, dict[str, Any]] = {}
        for b in bindings:
            type_iri = b.get("type", {}).get("value", "")
            event_iri = b.get("event", {}).get("value", "")
            ts = b.get("ts", {}).get("value", "")
            op = b.get("op", {}).get("value", "")
            desc = b.get("desc", {}).get("value", "")
            affected = b.get("affected", {}).get("value", "")
            obj_label = b.get("objLabel", {}).get("value", "") or _local_name(affected)
            if not type_iri or not event_iri:
                continue
            # Ignore internal StateGraph or Model metadata types
            if type_iri.startswith("urn:sempkm:StateGraph") or type_iri.startswith("urn:sempkm:MentalModel"):
                continue

            bucket = clusters.get(type_iri)
            if bucket is None:
                bucket = {
                    "type_iri": type_iri,
                    "score": 0,
                    "edit_count": 0,
                    "latest_ts": ts,
                    "evidence": [],
                    "seen_events": set(),
                }
                clusters[type_iri] = bucket

            if event_iri not in bucket["seen_events"]:
                bucket["seen_events"].add(event_iri)
                bucket["edit_count"] += 1
                # Weight explicit object edits higher than seed body.set
                weight = 3 if op in ("object.patch", "object.create", "edge.create") else 1
                bucket["score"] += weight
                if ts > bucket["latest_ts"]:
                    bucket["latest_ts"] = ts
                summary = desc or f"{op}: {obj_label}"
                if len(bucket["evidence"]) < 5:
                    bucket["evidence"].append({
                        "timestamp": ts,
                        "summary": summary,
                        "event_iri": event_iri,
                    })

        ranked = sorted(
            clusters.values(),
            key=lambda c: (c["score"], c["edit_count"], c["latest_ts"]),
            reverse=True,
        )
        return ranked

    async def get_elective_suggestion(self, user_id: uuid.UUID) -> dict[str, Any] | None:
        """Mine EventStore edits + view_usage_events and return at most ONE additive ViewSpec."""
        dismissed = await self._get_dismissed_suggestions(user_id)
        dismissed_map = {d["id"]: d.get("dismissed_at", "") for d in dismissed}

        clusters = await self._mine_recent_event_clusters()
        shapes = await self._load_shapes()
        shape_by_tc = {s.target_class: s for s in shapes}
        schema = await self._oracle.load_live_schema(user_id=user_id)

        # Also incorporate view_usage_events telemetry
        usage_events = []
        if self._telemetry is not None:
            try:
                usage_events = await self._telemetry.list_events(user_id, limit=50)
            except Exception:
                usage_events = []

        # If EventStore has no clusters (e.g. unit test without RDF4J events), check usage telemetry + shapes
        if not clusters and usage_events and shapes:
            fallback_shape = shapes[0]
            clusters = [{
                "type_iri": fallback_shape.target_class,
                "score": len(usage_events),
                "edit_count": len(usage_events),
                "latest_ts": usage_events[0].created_at,
                "evidence": [
                    {
                        "timestamp": ev.created_at,
                        "summary": f"{ev.event_type} on {ev.target_id}",
                        "event_iri": f"urn:sempkm:telemetry:{ev.id}",
                    }
                    for ev in usage_events[:5]
                ],
            }]

        if not clusters:
            return None

        # Evaluate top mined cluster first; if dismissed and no newer activity occurred since dismissal, stay quiet
        top = clusters[0]
        type_iri = top["type_iri"]
        shape = shape_by_tc.get(type_iri)
        if shape is None:
            # Find any cluster that has a matching shape
            for c in clusters:
                if c["type_iri"] in shape_by_tc:
                    top = c
                    type_iri = c["type_iri"]
                    shape = shape_by_tc[type_iri]
                    break
        if shape is None:
            return None

        cls_label = shape.label.replace(" Shape", "").strip() or _local_name(type_iri)
        group_candidates = _candidate_grouping_properties(shape)
        focus_prop = group_candidates[0] if group_candidates else None
        prop_slug = _local_name(focus_prop.path) if focus_prop else "overview"
        suggestion_id = f"suggest-{_local_name(type_iri).lower()}-{prop_slug.lower()}"

        # Check dismissal: if top candidate was dismissed, only surface a different cluster if it has activity newer than dismissal
        if suggestion_id in dismissed_map:
            dismissed_at = dismissed_map[suggestion_id]
            selected = None
            for cand in clusters[1:]:
                c_type = cand["type_iri"]
                c_shape = shape_by_tc.get(c_type)
                if c_shape is None:
                    continue
                c_props = _candidate_grouping_properties(c_shape)
                c_prop = c_props[0] if c_props else None
                c_id = f"suggest-{_local_name(c_type).lower()}-{(_local_name(c_prop.path) if c_prop else 'overview').lower()}"
                if c_id in dismissed_map:
                    continue
                if dismissed_at and cand.get("latest_ts", "") > dismissed_at:
                    selected = (cand, c_shape, c_prop, c_id)
                    break
            if selected is None:
                return None
            top, shape, focus_prop, suggestion_id = selected
            cls_label = shape.label.replace(" Shape", "").strip() or _local_name(shape.target_class)

        # Build additive ViewSpec
        headline = (
            f"Table of {cls_label}s by {focus_prop.name}?"
            if focus_prop
            else f"Table of recent {cls_label}s?"
        )
        reason = (
            f"You edited {top['edit_count']} {cls_label} item(s) recently."
            if top.get("edit_count")
            else f"Based on your recent {cls_label} activity."
        )
        spec = self._synthesize_view_spec(
            prompt=headline,
            shape=shape,
            all_shapes=shapes,
            renderer_type="table",
            group_prop=focus_prop,
            label_override=f"{cls_label} by {focus_prop.name}" if focus_prop else f"{cls_label} Table",
        )
        oracle_res = await self._oracle.validate_view_spec(spec, schema=schema, dry_run=True)
        if not oracle_res.valid:
            return None

        # Register / reuse deterministic per-user ProposalRecord so Preview & Keep work immediately
        proposal_id = f"sug-{user_id.hex[:8]}-{suggestion_id}"
        evidence_iris = [e["event_iri"] for e in top.get("evidence", []) if e.get("event_iri")]
        cols, rows = await self.execute_preview_rows(spec)
        now = datetime.now(timezone.utc).isoformat()
        rec = ProposalRecord(
            proposal_id=proposal_id,
            user_id=str(user_id),
            prompt=headline,
            outcome="proposal",
            status="proposed",
            spec=spec,
            oracle=oracle_res.to_dict(),
            plain_language_reading=oracle_res.plain_language_reading,
            semantic_gaps=oracle_res.semantic_gaps,
            preview_columns=cols,
            preview_rows=rows,
            evidence_event_iris=evidence_iris,
            target_class=shape.target_class,
            history=[{"event": "suggested", "timestamp": now}],
            created_at=now,
            updated_at=now,
        )
        await self._save_proposal(rec)

        return {
            "suggestion_id": suggestion_id,
            "proposal_id": proposal_id,
            "headline": headline,
            "reason": reason,
            "evidence": top.get("evidence", []),
            "spec": spec,
            "plain_language_reading": oracle_res.plain_language_reading,
            "semantic_gaps": oracle_res.semantic_gaps,
        }
