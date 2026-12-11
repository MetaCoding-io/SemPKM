"""Epistemic quarantine for SemPKM Semantic Agents (GH #145).

Implements ``.gsd/design/SEMANTIC-AGENTS-EPIC-REVIEW.md`` §3.6 & §9.5:
- Agent hypotheses are written exclusively to ``urn:sempkm:agent:{agent_id}:hypotheses``
  and NEVER to ``urn:sempkm:current`` (nor ``urn:sempkm:inferred``).
- Every hypothesis carries explicit provenance (``prov:wasGeneratedBy``,
  ``prov:wasAssociatedWith``, ``agents:forAgent``), ``agents:confidence``,
  ``agents:justification``, and ``agents:epistemicStatus``.
- ``scope_to_current_graph()`` excludes ``urn:sempkm:agent:*:hypotheses`` so
  quarantined claims never leak into user views or search until explicitly promoted.
- ``promote_hypothesis()`` transitions a hypothesis to ``urn:sempkm:current``
  through ``EventStore.commit()`` with full provenance.
- ``retract_hypothesis()`` marks a hypothesis ``retracted`` inside its
  quarantine graph without touching ``urn:sempkm:current``.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from rdflib import URIRef

from app.commands.dispatcher import dispatch
from app.commands.schemas import (
    EdgeCreateCommand,
    EdgeCreateParams,
    ObjectCreateCommand,
    ObjectCreateParams,
    ObjectPatchCommand,
    ObjectPatchParams,
)
from app.config import settings
from app.events.store import EventStore
from app.rdf.namespaces import CURRENT_GRAPH, INFERRED_GRAPH, MIRRORED_GRAPH
from app.sparql.builder import safe_iri, sparql_escape_string
from app.triplestore.client import TriplestoreClient

logger = logging.getLogger(__name__)

AGENTS_NS = "urn:sempkm:model:agents:"
PROV_NS = "http://www.w3.org/ns/prov#"
DCTERMS_NS = "http://purl.org/dc/terms/"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
XSD_DECIMAL = "http://www.w3.org/2001/XMLSchema#decimal"
XSD_DATETIME = "http://www.w3.org/2001/XMLSchema#dateTime"
XSD_ANYURI = "http://www.w3.org/2001/XMLSchema#anyURI"

HYPOTHESIS_CLASS = f"{AGENTS_NS}Hypothesis"


class EpistemicQuarantineError(Exception):
    """Raised on invalid quarantine graph target or lifecycle transition."""


def normalize_agent_id(agent_id_or_iri: str) -> str:
    """Extract a safe slug identifier from an agent ID or agent IRI."""
    raw = (agent_id_or_iri or "").strip()
    if not raw:
        raise EpistemicQuarantineError("agent_id must not be empty")
    if raw.startswith("urn:sempkm:agent:"):
        slug = raw[len("urn:sempkm:agent:") :]
        if slug.endswith(":hypotheses"):
            slug = slug[: -len(":hypotheses")]
    elif "://" in raw or raw.startswith("urn:"):
        slug = raw.rsplit("/", 1)[-1].rsplit(":", 1)[-1].rsplit("#", 1)[-1]
    else:
        slug = raw
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "-", slug).strip("-")
    if not cleaned:
        raise EpistemicQuarantineError(f"Could not derive safe agent_id from {agent_id_or_iri!r}")
    return cleaned


def hypothesis_graph_iri(agent_id_or_iri: str) -> str:
    """Return the exclusive epistemic quarantine graph IRI for *agent_id_or_iri*."""
    slug = normalize_agent_id(agent_id_or_iri)
    graph_iri = f"urn:sempkm:agent:{slug}:hypotheses"
    if graph_iri in (CURRENT_GRAPH, INFERRED_GRAPH, MIRRORED_GRAPH):
        raise EpistemicQuarantineError(
            f"Quarantine graph {graph_iri!r} collides with authoritative graph"
        )
    return graph_iri


def _lit(val: str, datatype: str | None = None) -> str:
    escaped = sparql_escape_string(val)
    if datatype:
        return f'"{escaped}"^^<{datatype}>'
    return f'"{escaped}"'


@dataclass
class HypothesisRecord:
    """Structured view of a quarantined Hypothesis stored in RDF4J."""

    hypothesis_iri: str
    agent_id: str
    agent_iri: str
    quarantine_graph: str
    title: str
    epistemic_status: str
    confidence: float
    justification: str
    generated_by: str
    subject_iri: str | None = None
    predicate_iri: str | None = None
    proposed_value: str | None = None
    command_type: str = "object.patch"
    target_type: str | None = None
    created_at: str | None = None
    promoted_event_iri: str | None = None
    promoted_by: str | None = None
    retraction_reason: str | None = None
    retracted_by: str | None = None
    extra_properties: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "hypothesis_iri": self.hypothesis_iri,
            "agent_id": self.agent_id,
            "agent_iri": self.agent_iri,
            "quarantine_graph": self.quarantine_graph,
            "title": self.title,
            "epistemic_status": self.epistemic_status,
            "confidence": self.confidence,
            "justification": self.justification,
            "prov_was_generated_by": self.generated_by,
            "subject_iri": self.subject_iri,
            "predicate_iri": self.predicate_iri,
            "proposed_value": self.proposed_value,
            "command_type": self.command_type,
            "target_type": self.target_type,
            "created_at": self.created_at,
            "promoted_event_iri": self.promoted_event_iri,
            "promoted_by": self.promoted_by,
            "retraction_reason": self.retraction_reason,
            "retracted_by": self.retracted_by,
        }


class EpistemicQuarantineService:
    """Manages agent hypotheses inside ``urn:sempkm:agent:{agent_id}:hypotheses``."""

    def __init__(
        self,
        client: TriplestoreClient,
        *,
        base_namespace: str | None = None,
    ) -> None:
        self._client = client
        self._base_namespace = base_namespace or settings.base_namespace

    async def write_hypothesis(
        self,
        *,
        agent_id: str,
        title: str,
        confidence: float,
        justification: str,
        generated_by: str,
        subject_iri: str | None = None,
        predicate_iri: str | None = None,
        proposed_value: Any = None,
        command_type: str = "object.patch",
        target_type: str | None = None,
        hypothesis_iri: str | None = None,
        agent_iri: str | None = None,
        target_graph_override: str | None = None,
    ) -> HypothesisRecord:
        """Write an unconfirmed hypothesis exclusively into the agent's quarantine graph."""
        if target_graph_override and target_graph_override in (
            CURRENT_GRAPH,
            INFERRED_GRAPH,
            MIRRORED_GRAPH,
        ):
            raise EpistemicQuarantineError(
                f"Epistemic quarantine violation: cannot write hypothesis to {target_graph_override!r}"
            )

        slug = normalize_agent_id(agent_id)
        q_graph = hypothesis_graph_iri(slug)
        if target_graph_override and target_graph_override != q_graph:
            raise EpistemicQuarantineError(
                f"Hypotheses must be written to {q_graph!r}, got {target_graph_override!r}"
            )

        h_iri = hypothesis_iri or f"urn:sempkm:agent:{slug}:hypothesis:{uuid.uuid4()}"
        eff_agent_iri = agent_iri or f"urn:sempkm:agent:{slug}"
        safe_h_iri = safe_iri(h_iri)
        safe_q_graph = safe_iri(q_graph)
        now_iso = datetime.now(UTC).isoformat()
        conf_val = max(0.0, min(1.0, float(confidence)))
        prop_val_str = (
            json.dumps(proposed_value, ensure_ascii=False)
            if isinstance(proposed_value, (dict, list))
            else ("" if proposed_value is None else str(proposed_value))
        )

        triples: list[str] = [
            f"{safe_h_iri} <{RDF_TYPE}> <{HYPOTHESIS_CLASS}> .",
            f"{safe_h_iri} <{DCTERMS_NS}title> {_lit(title)} .",
            f"{safe_h_iri} <{AGENTS_NS}epistemicStatus> {_lit('hypothesis')} .",
            f"{safe_h_iri} <{AGENTS_NS}confidence> {_lit(f'{conf_val:.4f}', XSD_DECIMAL)} .",
            f"{safe_h_iri} <{AGENTS_NS}justification> {_lit(justification)} .",
            f"{safe_h_iri} <{AGENTS_NS}quarantineGraph> {_lit(q_graph, XSD_ANYURI)} .",
            f"{safe_h_iri} <{AGENTS_NS}forAgent> {safe_iri(eff_agent_iri)} .",
            f"{safe_h_iri} <{PROV_NS}wasAssociatedWith> {safe_iri(eff_agent_iri)} .",
            f"{safe_h_iri} <{PROV_NS}wasGeneratedBy> {safe_iri(generated_by)} .",
            f"{safe_h_iri} <{DCTERMS_NS}created> {_lit(now_iso, XSD_DATETIME)} .",
            f"{safe_h_iri} <{AGENTS_NS}commandType> {_lit(command_type)} .",
        ]
        if subject_iri:
            triples.append(f"{safe_h_iri} <{AGENTS_NS}subjectIri> {safe_iri(subject_iri)} .")
        if predicate_iri:
            triples.append(f"{safe_h_iri} <{AGENTS_NS}predicateIri> {safe_iri(predicate_iri)} .")
        if proposed_value is not None:
            triples.append(f"{safe_h_iri} <{AGENTS_NS}proposedValue> {_lit(prop_val_str)} .")
        if target_type:
            triples.append(f"{safe_h_iri} <{AGENTS_NS}targetType> {safe_iri(target_type)} .")

        sparql = (
            f"INSERT DATA {{\n  GRAPH {safe_q_graph} {{\n    "
            + "\n    ".join(triples)
            + "\n  }\n}"
        )
        await self._client.update(sparql)

        return HypothesisRecord(
            hypothesis_iri=h_iri,
            agent_id=slug,
            agent_iri=eff_agent_iri,
            quarantine_graph=q_graph,
            title=title,
            epistemic_status="hypothesis",
            confidence=conf_val,
            justification=justification,
            generated_by=generated_by,
            subject_iri=subject_iri,
            predicate_iri=predicate_iri,
            proposed_value=prop_val_str if proposed_value is not None else None,
            command_type=command_type,
            target_type=target_type,
            created_at=now_iso,
        )

    async def list_hypotheses(
        self,
        *,
        agent_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[HypothesisRecord]:
        """List hypotheses strictly from ``urn:sempkm:agent:*:hypotheses`` graphs."""
        if agent_id:
            q_graph = hypothesis_graph_iri(agent_id)
            graph_filter = f"FILTER(?g = {safe_iri(q_graph)})"
        else:
            graph_filter = (
                'FILTER(STRSTARTS(STR(?g), "urn:sempkm:agent:") '
                '&& STRENDS(STR(?g), ":hypotheses"))'
            )
        status_filter = (
            f'FILTER(STR(?status) = "{sparql_escape_string(status)}")'
            if status
            else ""
        )

        sparql = f"""SELECT ?g ?h ?title ?status ?conf ?just ?genBy ?agent ?subj ?pred ?val ?cmdType ?targetType ?created ?promEv ?promBy ?retReason ?retBy
WHERE {{
  GRAPH ?g {{
    ?h a <{HYPOTHESIS_CLASS}> ;
       <{DCTERMS_NS}title> ?title ;
       <{AGENTS_NS}epistemicStatus> ?status .
    OPTIONAL {{ ?h <{AGENTS_NS}confidence> ?conf }}
    OPTIONAL {{ ?h <{AGENTS_NS}justification> ?just }}
    OPTIONAL {{ ?h <{PROV_NS}wasGeneratedBy> ?genBy }}
    OPTIONAL {{ ?h <{AGENTS_NS}forAgent> ?agent }}
    OPTIONAL {{ ?h <{AGENTS_NS}subjectIri> ?subj }}
    OPTIONAL {{ ?h <{AGENTS_NS}predicateIri> ?pred }}
    OPTIONAL {{ ?h <{AGENTS_NS}proposedValue> ?val }}
    OPTIONAL {{ ?h <{AGENTS_NS}commandType> ?cmdType }}
    OPTIONAL {{ ?h <{AGENTS_NS}targetType> ?targetType }}
    OPTIONAL {{ ?h <{DCTERMS_NS}created> ?created }}
    OPTIONAL {{ ?h <{AGENTS_NS}promotedEventIri> ?promEv }}
    OPTIONAL {{ ?h <{AGENTS_NS}promotedBy> ?promBy }}
    OPTIONAL {{ ?h <{AGENTS_NS}retractionReason> ?retReason }}
    OPTIONAL {{ ?h <{AGENTS_NS}retractedBy> ?retBy }}
  }}
  {graph_filter}
  {status_filter}
}}
ORDER BY DESC(?created)
LIMIT {int(limit)}
"""
        res = await self._client.query(sparql)
        bindings = res.get("results", {}).get("bindings", []) if isinstance(res, dict) else []
        records: list[HypothesisRecord] = []
        for row in bindings:
            g_iri = row.get("g", {}).get("value", "")
            derived_slug = (
                g_iri[len("urn:sempkm:agent:") : -len(":hypotheses")]
                if g_iri.startswith("urn:sempkm:agent:") and g_iri.endswith(":hypotheses")
                else "agent"
            )
            conf_raw = row.get("conf", {}).get("value")
            try:
                conf_float = float(conf_raw) if conf_raw is not None else 0.5
            except ValueError:
                conf_float = 0.5
            records.append(
                HypothesisRecord(
                    hypothesis_iri=row["h"]["value"],
                    agent_id=derived_slug,
                    agent_iri=row.get("agent", {}).get("value") or f"urn:sempkm:agent:{derived_slug}",
                    quarantine_graph=g_iri,
                    title=row.get("title", {}).get("value", ""),
                    epistemic_status=row.get("status", {}).get("value", "hypothesis"),
                    confidence=conf_float,
                    justification=row.get("just", {}).get("value", ""),
                    generated_by=row.get("genBy", {}).get("value", ""),
                    subject_iri=row.get("subj", {}).get("value"),
                    predicate_iri=row.get("pred", {}).get("value"),
                    proposed_value=row.get("val", {}).get("value"),
                    command_type=row.get("cmdType", {}).get("value", "object.patch"),
                    target_type=row.get("targetType", {}).get("value"),
                    created_at=row.get("created", {}).get("value"),
                    promoted_event_iri=row.get("promEv", {}).get("value"),
                    promoted_by=row.get("promBy", {}).get("value"),
                    retraction_reason=row.get("retReason", {}).get("value"),
                    retracted_by=row.get("retBy", {}).get("value"),
                )
            )
        return records

    async def get_hypothesis(
        self,
        hypothesis_iri: str,
        *,
        agent_id: str | None = None,
    ) -> HypothesisRecord | None:
        items = await self.list_hypotheses(agent_id=agent_id, limit=500)
        for rec in items:
            if rec.hypothesis_iri == hypothesis_iri:
                return rec
        return None

    async def promote_hypothesis(
        self,
        *,
        hypothesis_iri: str,
        user_iri: str,
        user_role: str = "owner",
        agent_id: str | None = None,
        event_store: EventStore | None = None,
        shapes_service: Any = None,
    ) -> dict[str, Any]:
        """Promote a quarantined hypothesis into ``urn:sempkm:current`` via EventStore."""
        rec = await self.get_hypothesis(hypothesis_iri, agent_id=agent_id)
        if rec is None:
            raise EpistemicQuarantineError(f"Hypothesis not found: {hypothesis_iri}")
        if rec.epistemic_status != "hypothesis":
            raise EpistemicQuarantineError(
                f"Cannot promote hypothesis in status {rec.epistemic_status!r}"
            )

        # Build typed SemPKM command for authoritative materialization into urn:sempkm:current
        cmd: Any
        if rec.command_type == "object.create" and rec.target_type:
            props: dict[str, Any] = {}
            if rec.predicate_iri and rec.proposed_value is not None:
                props[rec.predicate_iri] = rec.proposed_value
            else:
                props[f"{DCTERMS_NS}title"] = rec.title
            cmd = ObjectCreateCommand(
                command="object.create",
                params=ObjectCreateParams(
                    type=rec.target_type,
                    iri=rec.subject_iri,
                    properties=props,
                ),
            )
        elif rec.command_type == "edge.create" and rec.subject_iri and rec.predicate_iri and rec.proposed_value:
            cmd = EdgeCreateCommand(
                command="edge.create",
                params=EdgeCreateParams(
                    source=rec.subject_iri,
                    target=rec.proposed_value,
                    predicate=rec.predicate_iri,
                ),
            )
        else:
            if not rec.subject_iri or not rec.predicate_iri or rec.proposed_value is None:
                raise EpistemicQuarantineError(
                    "Hypothesis lacks subject_iri/predicate_iri/proposed_value needed for promotion"
                )
            cmd = ObjectPatchCommand(
                command="object.patch",
                params=ObjectPatchParams(
                    iri=rec.subject_iri,
                    properties={rec.predicate_iri: rec.proposed_value},
                ),
            )

        op = await dispatch(
            cmd,
            self._base_namespace,
            client=self._client,
            target_graph=CURRENT_GRAPH,
            shapes_service=shapes_service,
        )
        store = event_store or EventStore(self._client)
        event_res = await store.commit(
            [op],
            performed_by=URIRef(user_iri),
            performed_by_role=user_role,
            acted_on_behalf_of=URIRef(user_iri),
            had_plan=URIRef(rec.hypothesis_iri),
        )

        # Update status in quarantine graph
        now_iso = datetime.now(UTC).isoformat()
        safe_q_graph = safe_iri(rec.quarantine_graph)
        safe_h_iri = safe_iri(rec.hypothesis_iri)
        safe_event_iri = safe_iri(str(event_res.event_iri))
        update_sparql = f"""DELETE {{
  GRAPH {safe_q_graph} {{
    {safe_h_iri} <{AGENTS_NS}epistemicStatus> ?oldStatus .
  }}
}}
INSERT {{
  GRAPH {safe_q_graph} {{
    {safe_h_iri} <{AGENTS_NS}epistemicStatus> {_lit('promoted')} ;
      <{AGENTS_NS}promotedEventIri> {safe_event_iri} ;
      <{AGENTS_NS}promotedBy> {safe_iri(user_iri)} ;
      <{AGENTS_NS}promotedAt> {_lit(now_iso, XSD_DATETIME)} .
  }}
}}
WHERE {{
  GRAPH {safe_q_graph} {{
    {safe_h_iri} <{AGENTS_NS}epistemicStatus> ?oldStatus .
  }}
}}"""
        await self._client.update(update_sparql)

        return {
            "hypothesis_iri": rec.hypothesis_iri,
            "quarantine_graph": rec.quarantine_graph,
            "epistemic_status": "promoted",
            "event_iri": str(event_res.event_iri),
            "affected_iris": event_res.affected_iris,
            "promoted_by": user_iri,
        }

    async def retract_hypothesis(
        self,
        *,
        hypothesis_iri: str,
        reason: str = "",
        retracted_by: str | None = None,
        agent_id: str | None = None,
    ) -> dict[str, Any]:
        """Mark a quarantined hypothesis as ``retracted`` without touching ``urn:sempkm:current``."""
        rec = await self.get_hypothesis(hypothesis_iri, agent_id=agent_id)
        if rec is None:
            raise EpistemicQuarantineError(f"Hypothesis not found: {hypothesis_iri}")
        if rec.epistemic_status != "hypothesis":
            raise EpistemicQuarantineError(
                f"Cannot retract hypothesis in status {rec.epistemic_status!r}"
            )

        now_iso = datetime.now(UTC).isoformat()
        safe_q_graph = safe_iri(rec.quarantine_graph)
        safe_h_iri = safe_iri(rec.hypothesis_iri)
        retracted_triples = (
            f"{safe_h_iri} <{AGENTS_NS}epistemicStatus> {_lit('retracted')} ;\n"
            f"      <{AGENTS_NS}retractedAt> {_lit(now_iso, XSD_DATETIME)}"
        )
        if reason:
            retracted_triples += f" ;\n      <{AGENTS_NS}retractionReason> {_lit(reason)}"
        if retracted_by:
            retracted_triples += f" ;\n      <{AGENTS_NS}retractedBy> {safe_iri(retracted_by)}"
        retracted_triples += " ."

        update_sparql = f"""DELETE {{
  GRAPH {safe_q_graph} {{
    {safe_h_iri} <{AGENTS_NS}epistemicStatus> ?oldStatus .
  }}
}}
INSERT {{
  GRAPH {safe_q_graph} {{
    {retracted_triples}
  }}
}}
WHERE {{
  GRAPH {safe_q_graph} {{
    {safe_h_iri} <{AGENTS_NS}epistemicStatus> ?oldStatus .
  }}
}}"""
        await self._client.update(update_sparql)

        return {
            "hypothesis_iri": rec.hypothesis_iri,
            "quarantine_graph": rec.quarantine_graph,
            "epistemic_status": "retracted",
            "reason": reason,
            "retracted_by": retracted_by,
        }
