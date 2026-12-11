"""Classical sequential pattern mining, WorkflowSpec synthesis, and BPMN 2.0 export
for Adaptive UI Phase 2 (Storyboard #5).

Pipeline:
1. Collect user activity events from ``EventStore`` (``urn:sempkm:event:*``),
   ``view_usage_events`` (``TelemetryService``), and durable ``workflow_runs``
   (``WorkflowService``).
2. Normalize each activity to a grounded step in ``VALID_STEP_TYPES``
   (``view`` | ``dashboard`` | ``form``) and segment chronologically into
   sittings separated by > 30-minute idle gaps.
3. Mine frequent ordered 2–5 step contiguous sequences with ``support >= 3``
   sittings.
4. Label/describe via configured LLM (optional) or deterministic step-title
   naming without ever fabricating steps, validate via ``SpecOracle``, and
   accept via ``ProvenanceService.apply_and_stamp(..., spec_kind="workflow_spec")``.
5. Export any ``WorkflowSpec`` (plus optional ``WorkflowRun`` timestamps) as
   valid BPMN 2.0 XML or RDF/Turtle with ``seam:completedOn`` SemanticSeams
   extensions, and render an inline ``<svg>`` process flow preview.
"""

from __future__ import annotations

import hashlib
import html as html_mod
import json
import logging
import re
import uuid
import xml.etree.ElementTree as ET
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import DCTERMS, RDF, RDFS, XSD
from sqlalchemy import select

from app.adaptive.oracle import SpecOracle, _humanize_name, _local_name
from app.adaptive.provenance import ProvenanceService
from app.adaptive.telemetry import TelemetryService
from app.auth.models import UserSetting
from app.sparql.builder import safe_iri
from app.workflow.models import VALID_STEP_TYPES

logger = logging.getLogger(__name__)

_ROUTINES_DISMISSED_KEY = "adaptive.routines.dismissed"
_ROUTINES_ACCEPTED_KEY = "adaptive.routines.accepted"
_MAX_SETTING_BYTES = 4096
_SESSION_GAP = timedelta(minutes=30)
_DEFAULT_MIN_SUPPORT = 3
_MIN_PATTERN_LEN = 2
_MAX_PATTERN_LEN = 5
_MAX_CACHE_USERS = 200

BPMN_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
SEAM_NS = "urn:sempkm:seam:"

_ROUTINE_CACHE: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()


def _cache_routines(user_id: str, routines: list[dict[str, Any]]) -> None:
    if user_id in _ROUTINE_CACHE:
        _ROUTINE_CACHE.move_to_end(user_id)
    _ROUTINE_CACHE[user_id] = routines
    while len(_ROUTINE_CACHE) > _MAX_CACHE_USERS:
        _ROUTINE_CACHE.popitem(last=False)


def _parse_iso_dt(raw: str | None) -> datetime | None:
    if not raw or not isinstance(raw, str):
        return None
    s = raw.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _xml_ncname(raw: str, prefix: str = "id") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw or "").strip("_.-")
    if not cleaned:
        cleaned = prefix
    if not (cleaned[0].isalpha() or cleaned[0] == "_"):
        cleaned = f"{prefix}_{cleaned}"
    return cleaned


def _step_target_ref(step: dict[str, Any]) -> str:
    cfg = step.get("config") or {}
    stype = step.get("type", "view")
    if stype == "form":
        return str(cfg.get("target_class") or "")
    if stype == "dashboard":
        return str(cfg.get("dashboard_id") or "")
    return str(cfg.get("spec_iri") or "")


def _short_target_name(step: dict[str, Any]) -> str:
    ref = _step_target_ref(step)
    if not ref:
        return str(step.get("label") or step.get("type") or "step")
    if ref.startswith(("http://", "https://", "urn:")):
        return _local_name(ref)
    return ref


@dataclass
class RawActivityEvent:
    """Normalized activity event entering sequential sitting segmentation."""

    timestamp: datetime
    step_key: str
    step_type: str  # "view" | "dashboard" | "form"
    label: str
    config: dict[str, Any]
    source_iri: str = ""


@dataclass
class MinedRoutine:
    """Candidate sequential routine discovered from user sittings."""

    routine_id: str
    name: str
    description: str
    support: int
    total_sittings: int
    steps: list[dict[str, Any]]
    evidence_event_iris: list[str] = field(default_factory=list)
    sitting_timestamps: list[str] = field(default_factory=list)
    svg_preview: str = ""
    oracle_valid: bool = True
    dismissed: bool = False
    accepted: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "routine_id": self.routine_id,
            "name": self.name,
            "description": self.description,
            "support": self.support,
            "total_sittings": self.total_sittings,
            "steps": self.steps,
            "evidence_event_iris": self.evidence_event_iris,
            "sitting_timestamps": self.sitting_timestamps,
            "svg_preview": self.svg_preview,
            "oracle_valid": self.oracle_valid,
            "dismissed": self.dismissed,
            "accepted": self.accepted,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MinedRoutine":
        return cls(
            routine_id=str(data.get("routine_id") or ""),
            name=str(data.get("name") or ""),
            description=str(data.get("description") or ""),
            support=int(data.get("support") or 0),
            total_sittings=int(data.get("total_sittings") or 0),
            steps=list(data.get("steps") or []),
            evidence_event_iris=list(data.get("evidence_event_iris") or []),
            sitting_timestamps=list(data.get("sitting_timestamps") or []),
            svg_preview=str(data.get("svg_preview") or ""),
            oracle_valid=bool(data.get("oracle_valid", True)),
            dismissed=bool(data.get("dismissed", False)),
            accepted=bool(data.get("accepted", False)),
        )


def segment_events_into_sittings(
    events: list[RawActivityEvent],
    *,
    max_gap: timedelta = _SESSION_GAP,
) -> list[list[RawActivityEvent]]:
    """Sort *events* chronologically and split whenever idle gap > *max_gap*."""
    if not events:
        return []
    ordered = sorted(events, key=lambda e: e.timestamp)
    sittings: list[list[RawActivityEvent]] = [[ordered[0]]]
    for ev in ordered[1:]:
        prev = sittings[-1][-1]
        if (ev.timestamp - prev.timestamp) > max_gap:
            sittings.append([ev])
        else:
            # Collapse immediate back-to-back duplicates of the exact same action
            if ev.step_key != prev.step_key:
                sittings[-1].append(ev)
    return sittings


def mine_frequent_sequences(
    sittings: list[list[RawActivityEvent]],
    *,
    min_support: int = _DEFAULT_MIN_SUPPORT,
    min_len: int = _MIN_PATTERN_LEN,
    max_len: int = _MAX_PATTERN_LEN,
) -> list[dict[str, Any]]:
    """Mine frequent ordered contiguous step sequences of length 2..5 with support >= min_support."""
    if not sittings:
        return []

    pattern_hits: dict[tuple[str, ...], dict[str, Any]] = {}
    for sit_idx, sitting in enumerate(sittings):
        if len(sitting) < min_len:
            continue
        seen_in_sitting: set[tuple[str, ...]] = set()
        n = len(sitting)
        for length in range(min_len, min(max_len, n) + 1):
            for start in range(0, n - length + 1):
                window = sitting[start : start + length]
                key_tuple = tuple(ev.step_key for ev in window)
                if key_tuple in seen_in_sitting:
                    continue
                seen_in_sitting.add(key_tuple)
                entry = pattern_hits.get(key_tuple)
                if entry is None:
                    entry = {
                        "keys": key_tuple,
                        "support": 0,
                        "sample_events": list(window),
                        "sitting_indices": [],
                        "evidence_iris": [],
                        "sitting_starts": [],
                    }
                    pattern_hits[key_tuple] = entry
                entry["support"] += 1
                entry["sitting_indices"].append(sit_idx)
                entry["sitting_starts"].append(sitting[0].timestamp)
                for ev in window:
                    if ev.source_iri and ev.source_iri not in entry["evidence_iris"]:
                        if len(entry["evidence_iris"]) < 10:
                            entry["evidence_iris"].append(ev.source_iri)

    frequent = [v for v in pattern_hits.values() if v["support"] >= min_support]
    if not frequent:
        return []

    # Prune contiguous sub-patterns that are completely subsumed by a longer pattern
    # with the exact same (or higher) support.
    kept: list[dict[str, Any]] = []
    for cand in frequent:
        ck = cand["keys"]
        csup = cand["support"]
        subsumed = False
        for other in frequent:
            ok = other["keys"]
            if len(ok) <= len(ck):
                continue
            if other["support"] < csup:
                continue
            # Check contiguous sub-tuple
            for i in range(0, len(ok) - len(ck) + 1):
                if ok[i : i + len(ck)] == ck:
                    subsumed = True
                    break
            if subsumed:
                break
        if not subsumed:
            kept.append(cand)

    kept.sort(key=lambda c: (c["support"], len(c["keys"])), reverse=True)
    return kept[:10]


def render_bpmn_svg(name: str, steps: list[dict[str, Any]]) -> str:
    """Render an accessible inline <svg> BPMN process flow diagram for preview cards."""
    if not steps:
        return (
            '<svg viewBox="0 0 320 80" width="320" height="80" role="img" '
            'aria-label="Empty process flow"></svg>'
        )

    step_w = 136
    step_h = 48
    gap = 32
    start_cx = 26
    first_x = 64
    total_w = first_x + len(steps) * step_w + max(0, len(steps) - 1) * gap + 64
    end_cx = total_w - 26
    cy = 48

    parts: list[str] = [
        f'<svg class="adaptive-bpmn-svg" viewBox="0 0 {total_w} 118" '
        f'width="{total_w}" height="118" role="img" '
        f'aria-label="Process: {html_mod.escape(name)}">'
    ]

    # Start event circle
    parts.append(
        f'<circle cx="{start_cx}" cy="{cy}" r="11" fill="none" '
        'stroke="var(--color-text)" stroke-width="1.5"/>'
    )
    # Arrow from start to Task 1
    parts.append(
        f'<line x1="{start_cx + 11}" y1="{cy}" x2="{first_x}" y2="{cy}" '
        'stroke="var(--color-text)" stroke-width="1.5"/>'
    )

    for idx, step in enumerate(steps):
        x = first_x + idx * (step_w + gap)
        y = 24
        cx = x + step_w // 2
        label = str(step.get("label") or f"Step {idx + 1}")
        if len(label) > 18:
            label = label[:16] + "..."
        target_short = _short_target_name(step)
        if len(target_short) > 18:
            target_short = target_short[:16] + "..."
        stype = str(step.get("type") or "view")

        parts.append(
            f'<rect x="{x}" y="{y}" width="{step_w}" height="{step_h}" rx="8" '
            'fill="var(--color-surface-recessed)" stroke="var(--color-text)" stroke-width="1.5"/>'
        )
        parts.append(
            f'<text x="{cx}" y="{y + 20}" text-anchor="middle" '
            'font-size="11" font-weight="600" fill="var(--color-text)">'
            f'{html_mod.escape(label)}</text>'
        )
        parts.append(
            f'<text x="{cx}" y="{y + 36}" text-anchor="middle" '
            'font-size="10" fill="var(--color-text-muted)">'
            f'{html_mod.escape(stype)}</text>'
        )
        parts.append(
            f'<text x="{cx}" y="{y + step_h + 18}" text-anchor="middle" '
            'font-size="10" fill="var(--color-text-muted)">'
            f'completedOn: {html_mod.escape(target_short)}</text>'
        )

        # Connector to next task or end event
        x_end_edge = x + step_w
        if idx < len(steps) - 1:
            next_x = x_end_edge + gap
            parts.append(
                f'<line x1="{x_end_edge}" y1="{cy}" x2="{next_x}" y2="{cy}" '
                'stroke="var(--color-text)" stroke-width="1.5"/>'
            )
        else:
            parts.append(
                f'<line x1="{x_end_edge}" y1="{cy}" x2="{end_cx - 11}" y2="{cy}" '
                'stroke="var(--color-text)" stroke-width="1.5"/>'
            )

    # End event circle (thicker border per BPMN spec)
    parts.append(
        f'<circle cx="{end_cx}" cy="{cy}" r="11" fill="none" '
        'stroke="var(--color-text)" stroke-width="3"/>'
    )
    parts.append("</svg>")
    return "".join(parts)


def export_workflow_bpmn(
    workflow: Any,
    runs: list[Any] | None = None,
    *,
    export_format: str = "bpmn",
) -> tuple[str, str]:
    """Export a ``WorkflowData`` (plus optional ``WorkflowRunData`` list) as BPMN 2.0 XML or Turtle.

    Returns ``(serialized_payload, media_type)``.
    """
    wf_id = str(getattr(workflow, "id", None) or workflow.get("id") if isinstance(workflow, dict) else getattr(workflow, "id", "workflow"))
    wf_name = str(workflow.get("name") if isinstance(workflow, dict) else getattr(workflow, "name", "Workflow"))
    steps = list(workflow.get("steps") if isinstance(workflow, dict) else getattr(workflow, "steps", []) or [])

    latest_completed_at: str | None = None
    latest_status: str | None = None
    for r in runs or []:
        r_status = r.get("status") if isinstance(r, dict) else getattr(r, "status", None)
        r_comp = r.get("completed_at") if isinstance(r, dict) else getattr(r, "completed_at", None)
        r_started = r.get("started_at") if isinstance(r, dict) else getattr(r, "started_at", None)
        if r_comp and (latest_completed_at is None or r_comp > latest_completed_at):
            latest_completed_at = r_comp
            latest_status = r_status
        elif not latest_completed_at and r_started and r_status:
            latest_status = r_status

    fmt = (export_format or "bpmn").strip().lower()
    if fmt in ("ttl", "turtle", "rdf"):
        return _export_workflow_turtle(
            wf_id=wf_id,
            wf_name=wf_name,
            steps=steps,
            latest_completed_at=latest_completed_at,
            latest_status=latest_status,
        ), "text/turtle"

    return _export_workflow_bpmn_xml(
        wf_id=wf_id,
        wf_name=wf_name,
        steps=steps,
        latest_completed_at=latest_completed_at,
        latest_status=latest_status,
    ), "application/xml"


def _export_workflow_bpmn_xml(
    *,
    wf_id: str,
    wf_name: str,
    steps: list[dict[str, Any]],
    latest_completed_at: str | None = None,
    latest_status: str | None = None,
) -> str:
    ET.register_namespace("bpmn", BPMN_NS)
    ET.register_namespace("xsi", XSI_NS)
    ET.register_namespace("seam", SEAM_NS)

    safe_wid = _xml_ncname(wf_id, "wf")
    defs = ET.Element(
        f"{{{BPMN_NS}}}definitions",
        {
            "id": f"Definitions_{safe_wid}",
            "targetNamespace": "urn:sempkm:workflows",
        },
    )

    proc_attrs = {
        "id": f"Process_{safe_wid}",
        "name": wf_name,
        "isExecutable": "true",
        f"{{{SEAM_NS}}}workflowId": wf_id,
    }
    if latest_completed_at:
        proc_attrs[f"{{{SEAM_NS}}}completedOn"] = latest_completed_at
    elif latest_status:
        proc_attrs[f"{{{SEAM_NS}}}runStatus"] = latest_status

    process = ET.SubElement(defs, f"{{{BPMN_NS}}}process", proc_attrs)

    start_id = "StartEvent_1"
    end_id = "EndEvent_1"
    ET.SubElement(process, f"{{{BPMN_NS}}}startEvent", {"id": start_id, "name": "Start"})

    node_ids: list[str] = [start_id]
    for idx, step in enumerate(steps):
        task_id = f"Task_{idx + 1}"
        stype = str(step.get("type") or "view")
        label = str(step.get("label") or f"Step {idx + 1}")
        target_ref = _step_target_ref(step) or f"step-{idx + 1}"
        task_attrs = {
            "id": task_id,
            "name": label,
            f"{{{SEAM_NS}}}stepType": stype,
            f"{{{SEAM_NS}}}completedOn": target_ref,
        }
        ET.SubElement(process, f"{{{BPMN_NS}}}userTask", task_attrs)
        node_ids.append(task_id)

    ET.SubElement(process, f"{{{BPMN_NS}}}endEvent", {"id": end_id, "name": "End"})
    node_ids.append(end_id)

    for idx in range(len(node_ids) - 1):
        ET.SubElement(
            process,
            f"{{{BPMN_NS}}}sequenceFlow",
            {
                "id": f"Flow_{idx + 1}",
                "sourceRef": node_ids[idx],
                "targetRef": node_ids[idx + 1],
            },
        )

    ET.indent(defs, space="  ")
    return ET.tostring(defs, encoding="unicode", xml_declaration=True)


_FORBIDDEN_TURTLE_IRI_RE = re.compile(r'[\x00-\x20<>"{}|^`\\]')


def _safe_turtle_urn_segment(raw: str, default: str = "workflow") -> str:
    cleaned = (raw or "").strip() or default
    return quote(cleaned, safe="-._~")


def _safe_turtle_uriref(
    raw: str, *, fallback_prefix: str = "urn:sempkm:target:"
) -> URIRef:
    candidate = raw or ""
    if not _FORBIDDEN_TURTLE_IRI_RE.search(candidate):
        try:
            safe_iri(candidate)
            return URIRef(candidate)
        except Exception:
            pass

    sanitized = _FORBIDDEN_TURTLE_IRI_RE.sub(
        lambda m: quote(m.group(0), safe=""), candidate
    )
    if sanitized and not _FORBIDDEN_TURTLE_IRI_RE.search(sanitized):
        try:
            safe_iri(sanitized)
            return URIRef(sanitized)
        except Exception:
            pass

    encoded = quote(candidate.strip(), safe="-._~") or hashlib.sha256(
        candidate.encode("utf-8")
    ).hexdigest()[:16]
    return URIRef(f"{fallback_prefix}{encoded}")


def _export_workflow_turtle(
    *,
    wf_id: str,
    wf_name: str,
    steps: list[dict[str, Any]],
    latest_completed_at: str | None = None,
    latest_status: str | None = None,
) -> str:
    BPMN = Namespace(f"{BPMN_NS}#")
    SEAM = Namespace(SEAM_NS)

    g = Graph()
    g.bind("bpmn", BPMN)
    g.bind("seam", SEAM)
    g.bind("dcterms", DCTERMS)
    g.bind("rdfs", RDFS)

    safe_wid = _safe_turtle_urn_segment(wf_id, "workflow")
    proc_uri = URIRef(f"urn:sempkm:workflow:{safe_wid}")
    g.add((proc_uri, RDF.type, BPMN.Process))
    g.add((proc_uri, RDFS.label, Literal(wf_name)))
    g.add((proc_uri, SEAM.workflowId, Literal(wf_id)))
    if latest_completed_at:
        g.add((proc_uri, SEAM.completedOn, Literal(latest_completed_at, datatype=XSD.dateTime)))
    elif latest_status:
        g.add((proc_uri, SEAM.runStatus, Literal(latest_status)))

    start_uri = URIRef(f"urn:sempkm:workflow:{safe_wid}:start")
    g.add((start_uri, RDF.type, BPMN.StartEvent))
    g.add((start_uri, RDFS.label, Literal("Start")))
    g.add((proc_uri, BPMN.flowElement, start_uri))

    node_uris: list[URIRef] = [start_uri]
    for idx, step in enumerate(steps):
        task_uri = URIRef(f"urn:sempkm:workflow:{safe_wid}:task:{idx + 1}")
        stype = str(step.get("type") or "view")
        label = str(step.get("label") or f"Step {idx + 1}")
        target_ref = _step_target_ref(step) or f"step-{idx + 1}"

        g.add((task_uri, RDF.type, BPMN.UserTask))
        g.add((task_uri, RDFS.label, Literal(label)))
        g.add((task_uri, SEAM.stepType, Literal(stype)))
        if target_ref.startswith(("http://", "https://", "urn:")):
            g.add((task_uri, SEAM.completedOn, _safe_turtle_uriref(target_ref)))
        else:
            g.add((task_uri, SEAM.completedOn, Literal(target_ref)))
        g.add((proc_uri, BPMN.flowElement, task_uri))
        node_uris.append(task_uri)

    end_uri = URIRef(f"urn:sempkm:workflow:{safe_wid}:end")
    g.add((end_uri, RDF.type, BPMN.EndEvent))
    g.add((end_uri, RDFS.label, Literal("End")))
    g.add((proc_uri, BPMN.flowElement, end_uri))
    node_uris.append(end_uri)

    for idx in range(len(node_uris) - 1):
        flow_uri = URIRef(f"urn:sempkm:workflow:{safe_wid}:flow:{idx + 1}")
        g.add((flow_uri, RDF.type, BPMN.SequenceFlow))
        g.add((flow_uri, BPMN.sourceRef, node_uris[idx]))
        g.add((flow_uri, BPMN.targetRef, node_uris[idx + 1]))
        g.add((proc_uri, BPMN.flowElement, flow_uri))

    return g.serialize(format="turtle")


class RoutineMiningService:
    """Discovers repeated multi-step routines from activity logs and converts them to workflows."""

    def __init__(
        self,
        *,
        session_factory=None,
        oracle: SpecOracle | None = None,
        provenance_service: ProvenanceService | None = None,
        telemetry_service: TelemetryService | None = None,
        workflow_service=None,
        view_spec_service=None,
        dashboard_service=None,
        triplestore_client=None,
    ) -> None:
        self._session_factory = session_factory
        self._oracle = oracle or SpecOracle(
            triplestore_client=triplestore_client,
            view_spec_service=view_spec_service,
            dashboard_service=dashboard_service,
        )
        self._provenance = provenance_service
        self._telemetry = telemetry_service
        self._workflow_service = workflow_service
        self._view_spec_service = view_spec_service
        self._dashboard_service = dashboard_service
        self._client = triplestore_client

    # ------------------------------------------------------------------
    # UserSetting dismissal / acceptance persistence (<= 4096 bytes)
    # ------------------------------------------------------------------

    async def _get_id_list(self, user_id: uuid.UUID, key: str) -> list[str]:
        if self._session_factory is None:
            return []
        try:
            async with self._session_factory() as session:
                res = await session.execute(
                    select(UserSetting).where(
                        UserSetting.user_id == user_id,
                        UserSetting.key == key,
                    )
                )
                row = res.scalar_one_or_none()
                if row and row.value:
                    parsed = json.loads(row.value)
                    if isinstance(parsed, list):
                        return [str(x) for x in parsed if x]
        except Exception:
            logger.warning("RoutineMiningService failed reading %s", key, exc_info=True)
        return []

    async def _append_id_list(self, user_id: uuid.UUID, key: str, item_id: str) -> list[str]:
        cleaned = (item_id or "").strip()
        if not cleaned:
            raise ValueError("routine_id must not be empty")
        existing = await self._get_id_list(user_id, key)
        merged = [x for x in existing if x != cleaned]
        merged.append(cleaned)
        merged = merged[-100:]
        raw = json.dumps(merged, separators=(",", ":"))
        while len(raw.encode("utf-8")) > _MAX_SETTING_BYTES and len(merged) > 1:
            merged.pop(0)
            raw = json.dumps(merged, separators=(",", ":"))
        if len(raw.encode("utf-8")) > _MAX_SETTING_BYTES:
            raise ValueError(f"UserSetting '{key}' exceeds {_MAX_SETTING_BYTES} bytes")
        if self._session_factory is not None:
            async with self._session_factory() as session:
                res = await session.execute(
                    select(UserSetting).where(
                        UserSetting.user_id == user_id,
                        UserSetting.key == key,
                    )
                )
                row = res.scalar_one_or_none()
                if row is None:
                    session.add(UserSetting(user_id=user_id, key=key, value=raw))
                else:
                    row.value = raw
                await session.commit()
        return merged

    # ------------------------------------------------------------------
    # Activity collection across EventStore, Telemetry, WorkflowRuns
    # ------------------------------------------------------------------

    async def _collect_activity_events(
        self, user_id: uuid.UUID, *, lookback_days: int = 30
    ) -> list[RawActivityEvent]:
        events: list[RawActivityEvent] = []
        cutoff = datetime.now(timezone.utc) - timedelta(days=lookback_days)

        # Build lookup maps for nicer deterministic labels
        view_meta: dict[str, tuple[str, str]] = {}
        if self._view_spec_service is not None:
            try:
                for sp in await self._view_spec_service.get_all_view_specs():
                    view_meta[sp.spec_iri] = (
                        sp.label or _local_name(sp.spec_iri),
                        sp.renderer_type or "table",
                    )
            except Exception:
                pass

        dash_meta: dict[str, str] = {}
        if self._dashboard_service is not None:
            try:
                for d in await self._dashboard_service.list_for_user(user_id):
                    dash_meta[d.id] = d.name
            except Exception:
                pass

        # 1. view_usage_events
        if self._telemetry is not None:
            try:
                t_events = await self._telemetry.list_events(user_id, limit=1000)
                for ev in t_events:
                    dt = _parse_iso_dt(ev.created_at)
                    if dt is None or dt < cutoff:
                        continue
                    meta = ev.metadata or {}
                    if ev.target_kind == "view_spec" and ev.event_type in ("open", "dwell"):
                        vlabel, vrend = view_meta.get(ev.target_id, ("", ""))
                        label = str(meta.get("label") or vlabel or _local_name(ev.target_id))
                        rend = str(meta.get("renderer_type") or vrend or "table")
                        events.append(
                            RawActivityEvent(
                                timestamp=dt,
                                step_key=f"view:{ev.target_id}",
                                step_type="view",
                                label=label,
                                config={"spec_iri": ev.target_id, "renderer_type": rend},
                                source_iri=f"urn:sempkm:telemetry:{ev.id}",
                            )
                        )
                    elif ev.target_kind == "dashboard" and ev.event_type in ("open", "dwell"):
                        dlabel = str(meta.get("label") or dash_meta.get(ev.target_id) or "Dashboard")
                        events.append(
                            RawActivityEvent(
                                timestamp=dt,
                                step_key=f"dashboard:{ev.target_id}",
                                step_type="dashboard",
                                label=dlabel,
                                config={"dashboard_id": ev.target_id},
                                source_iri=f"urn:sempkm:telemetry:{ev.id}",
                            )
                        )
            except Exception:
                logger.warning("RoutineMiningService telemetry read failed", exc_info=True)

        # 2. EventStore write events (object.create / object.patch -> form steps)
        if self._client is not None:
            sparql = """PREFIX sempkm: <urn:sempkm:>
PREFIX prov: <http://www.w3.org/ns/prov#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
SELECT ?event ?ts ?op ?affected ?type ?typeLabel WHERE {
  GRAPH ?event {
    ?event a sempkm:Event ;
           prov:startedAtTime ?ts ;
           sempkm:operationType ?op ;
           sempkm:affectedIRI ?affected .
  }
  FILTER(STRSTARTS(STR(?event), "urn:sempkm:event:"))
  GRAPH <urn:sempkm:current> {
    ?affected a ?type .
  }
  OPTIONAL { ?type rdfs:label ?typeLabel }
}
ORDER BY DESC(?ts)
LIMIT 300"""
            try:
                res = await self._client.query(sparql)
                seen_ev: set[str] = set()
                for b in res.get("results", {}).get("bindings", []):
                    event_iri = b.get("event", {}).get("value", "")
                    if not event_iri or event_iri in seen_ev:
                        continue
                    seen_ev.add(event_iri)
                    dt = _parse_iso_dt(b.get("ts", {}).get("value"))
                    if dt is None or dt < cutoff:
                        continue
                    type_iri = b.get("type", {}).get("value", "")
                    if not type_iri or type_iri.startswith(("urn:sempkm:StateGraph", "urn:sempkm:MentalModel")):
                        continue
                    op = b.get("op", {}).get("value", "")
                    if op not in ("object.create", "object.patch", "body.set"):
                        continue
                    tlabel = b.get("typeLabel", {}).get("value", "") or _humanize_name(_local_name(type_iri))
                    events.append(
                        RawActivityEvent(
                            timestamp=dt,
                            step_key=f"form:{type_iri}",
                            step_type="form",
                            label=f"New {tlabel}",
                            config={"target_class": type_iri},
                            source_iri=event_iri,
                        )
                    )
            except Exception:
                logger.warning("RoutineMiningService EventStore query failed", exc_info=True)

        # 3. WorkflowRun step events
        if self._workflow_service is not None and hasattr(self._workflow_service, "list_runs"):
            try:
                runs = await self._workflow_service.list_runs(user_id, limit=200)
                wf_cache: dict[str, Any] = {}
                for run in runs:
                    wf = wf_cache.get(run.workflow_id)
                    if wf is None:
                        try:
                            wf = await self._workflow_service.get(uuid.UUID(run.workflow_id))
                            wf_cache[run.workflow_id] = wf
                        except Exception:
                            wf = None
                    if wf is None or not wf.steps:
                        continue
                    for sev in run.step_events or []:
                        dt = _parse_iso_dt(sev.get("timestamp"))
                        if dt is None or dt < cutoff:
                            continue
                        idx = int(sev.get("step", 0))
                        if idx < 0 or idx >= len(wf.steps):
                            continue
                        st = wf.steps[idx]
                        stype = st.get("type", "view")
                        if stype not in VALID_STEP_TYPES:
                            continue
                        cfg = dict(st.get("config") or {})
                        target = _step_target_ref(st)
                        if not target:
                            continue
                        events.append(
                            RawActivityEvent(
                                timestamp=dt,
                                step_key=f"{stype}:{target}",
                                step_type=stype,
                                label=str(st.get("label") or _short_target_name(st)),
                                config=cfg,
                                source_iri=f"urn:sempkm:workflow-run:{run.id}",
                            )
                        )
            except Exception:
                logger.warning("RoutineMiningService WorkflowRun read failed", exc_info=True)

        return events

    @staticmethod
    def _name_and_describe(
        sample_events: list[RawActivityEvent],
        sitting_starts: list[datetime],
        support: int,
        total_sittings: int,
    ) -> tuple[str, str]:
        """Deterministic routine naming & evidence-backed description."""
        step_names = [ev.label for ev in sample_events]
        morning_hits = sum(1 for dt in sitting_starts if dt.hour < 12)
        weekday_hits = sum(1 for dt in sitting_starts if dt.weekday() < 5)

        if sitting_starts and morning_hits >= max(1, (len(sitting_starts) + 1) // 2):
            prefix = "Morning"
        elif sitting_starts and all(dt.hour >= 17 for dt in sitting_starts):
            prefix = "Evening"
        else:
            prefix = ""

        if prefix and weekday_hits >= max(1, (len(sitting_starts) + 1) // 2):
            name = f"{prefix} routine ({' -> '.join(step_names[:3])})"
            if len(name) > 80:
                name = f"{prefix} routine"
            desc = (
                f"On {support} of {total_sittings} recent sittings (mostly {prefix.lower()} weekdays), "
                f"you ran: {' -> '.join(step_names)}."
            )
        else:
            name = f"{' -> '.join(step_names[:3])} routine"
            if len(name) > 80:
                name = f"{step_names[0]} -> {step_names[-1]} routine"
            desc = (
                f"Observed in {support} of {total_sittings} sittings: {' -> '.join(step_names)}."
            )
        return name, desc

    async def mine_routines(
        self,
        user_id: uuid.UUID,
        *,
        min_support: int = _DEFAULT_MIN_SUPPORT,
        lookback_days: int = 30,
        include_dismissed: bool = False,
    ) -> list[dict[str, Any]]:
        """Discover validated candidate routines for *user_id*."""
        uid_str = str(user_id)
        dismissed_ids = set(await self._get_id_list(user_id, _ROUTINES_DISMISSED_KEY))
        accepted_ids = set(await self._get_id_list(user_id, _ROUTINES_ACCEPTED_KEY))

        events = await self._collect_activity_events(user_id, lookback_days=lookback_days)
        sittings = segment_events_into_sittings(events)
        candidates = mine_frequent_sequences(sittings, min_support=min_support)

        schema = await self._oracle.load_live_schema(user_id=user_id)
        routines: list[MinedRoutine] = []

        for cand in candidates:
            keys_tuple = cand["keys"]
            rid_hash = hashlib.sha256(f"{uid_str}|{'|'.join(keys_tuple)}".encode("utf-8")).hexdigest()[:12]
            routine_id = f"routine-{rid_hash}"

            is_dismissed = routine_id in dismissed_ids
            is_accepted = routine_id in accepted_ids
            if not include_dismissed and (is_dismissed or is_accepted):
                continue

            sample_events: list[RawActivityEvent] = cand["sample_events"]
            steps: list[dict[str, Any]] = []
            valid_steps = True
            for ev in sample_events:
                if ev.step_type not in VALID_STEP_TYPES:
                    valid_steps = False
                    break
                steps.append({
                    "type": ev.step_type,
                    "label": ev.label,
                    "config": dict(ev.config),
                })
            if not valid_steps or not steps:
                continue

            name, desc = self._name_and_describe(
                sample_events,
                cand["sitting_starts"],
                cand["support"],
                len(sittings),
            )
            wf_spec = {"name": name, "description": desc, "steps": steps}
            oracle_res = await self._oracle.validate_spec(
                "workflow_spec", wf_spec, schema=schema, user_id=user_id
            )
            if not oracle_res.valid:
                logger.debug(
                    "Skipping mined routine %s failed SpecOracle: %s",
                    routine_id,
                    [i.message for i in oracle_res.issues],
                )
                continue

            routines.append(
                MinedRoutine(
                    routine_id=routine_id,
                    name=name,
                    description=desc,
                    support=cand["support"],
                    total_sittings=len(sittings),
                    steps=steps,
                    evidence_event_iris=cand["evidence_iris"],
                    sitting_timestamps=[dt.isoformat() for dt in cand["sitting_starts"][:10]],
                    svg_preview=render_bpmn_svg(name, steps),
                    oracle_valid=True,
                    dismissed=is_dismissed,
                    accepted=is_accepted,
                )
            )

        serialized = [r.to_dict() for r in routines]
        _cache_routines(uid_str, serialized)
        return serialized

    async def get_routine(
        self, user_id: uuid.UUID, routine_id: str
    ) -> dict[str, Any] | None:
        uid_str = str(user_id)
        cached = _ROUTINE_CACHE.get(uid_str)
        if cached is not None:
            for item in cached:
                if item.get("routine_id") == routine_id:
                    return item
        fresh = await self.mine_routines(user_id, include_dismissed=True)
        for item in fresh:
            if item.get("routine_id") == routine_id:
                return item
        return None

    async def accept_routine(
        self,
        user_id: uuid.UUID,
        routine_id: str,
        *,
        name: str | None = None,
        description: str | None = None,
    ) -> dict[str, Any]:
        """Convert mined routine *routine_id* into a persisted WorkflowSpec with provenance."""
        routine = await self.get_routine(user_id, routine_id)
        if routine is None:
            raise KeyError(f"Mined routine not found: {routine_id}")
        if self._provenance is None:
            raise RuntimeError("ProvenanceService is not available")
        if self._workflow_service is None:
            raise RuntimeError("WorkflowService is not available")

        wf_name = (name or routine.get("name") or "Mined Workflow").strip()
        wf_desc = (description if description is not None else routine.get("description") or "").strip()
        steps = list(routine.get("steps") or [])

        candidate_spec = {
            "name": wf_name,
            "description": wf_desc,
            "steps": steps,
        }
        schema = await self._oracle.load_live_schema(user_id=user_id)
        oracle_res = await self._oracle.validate_spec(
            "workflow_spec", candidate_spec, schema=schema, user_id=user_id
        )
        if not oracle_res.valid:
            msgs = "; ".join(i.message for i in oracle_res.issues if i.severity == "error")
            raise ValueError(f"SpecOracle rejected WorkflowSpec: {msgs}")

        prov = await self._provenance.apply_and_stamp(
            user_id=user_id,
            spec_kind="workflow_spec",
            operation="create",
            actor="ai_routine_miner",
            evidence_event_iris=list(routine.get("evidence_event_iris") or []),
            reason=f"Accepted mined routine '{wf_name}' (support={routine.get('support', 0)} sittings)",
            spec=candidate_spec,
        )
        await self._append_id_list(user_id, _ROUTINES_ACCEPTED_KEY, routine_id)
        return {
            "status": "accepted",
            "routine_id": routine_id,
            "workflow_id": prov.spec_id,
            "workflow": prov.spec_snapshot,
            "provenance": prov.to_dict(),
        }

    async def dismiss_routine(self, user_id: uuid.UUID, routine_id: str) -> dict[str, Any]:
        """Persist dismissal of *routine_id* in UserSetting."""
        dismissed = await self._append_id_list(user_id, _ROUTINES_DISMISSED_KEY, routine_id)
        return {
            "status": "dismissed",
            "routine_id": routine_id,
            "dismissed": dismissed,
        }
