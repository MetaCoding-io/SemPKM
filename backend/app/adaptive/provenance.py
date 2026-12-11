"""Provenance stamping, Workspace History revert, and Everything directory."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from app.adaptive.models import SpecProvenanceRecord, VALID_SPEC_KINDS
from app.rdf.namespaces import SEMPKM_VOCAB, SH, USER_TYPES_GRAPH
from app.sparql.builder import safe_iri, safe_literal

logger = logging.getLogger(__name__)


class ProvenanceAccessError(PermissionError):
    """Raised when a user attempts to read, overwrite, or delete another user's spec."""

ADAPTIVE_VIEWS_GRAPH = "urn:sempkm:adaptive:views"
_SV = str(SEMPKM_VOCAB)
_RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
_RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
_DCTERMS_CREATOR = "http://purl.org/dc/terms/creator"


@dataclass
class ProvenanceRecordData:
    """Read model for a SpecProvenanceRecord."""

    id: str
    user_id: str
    spec_kind: str
    spec_id: str
    operation: str
    actor: str
    model_id: str | None = None
    evidence_event_iris: list[str] = field(default_factory=list)
    reason: str = ""
    spec_snapshot: dict[str, Any] = field(default_factory=dict)
    undo_patch: dict[str, Any] = field(default_factory=dict)
    reverted_at: str | None = None
    reverted_by_record_id: str | None = None
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "spec_kind": self.spec_kind,
            "spec_id": self.spec_id,
            "operation": self.operation,
            "actor": self.actor,
            "model_id": self.model_id,
            "evidence_event_iris": self.evidence_event_iris,
            "reason": self.reason,
            "spec_snapshot": self.spec_snapshot,
            "undo_patch": self.undo_patch,
            "reverted_at": self.reverted_at,
            "reverted_by_record_id": self.reverted_by_record_id,
            "created_at": self.created_at,
        }


def compute_undo_patch(
    *,
    spec_kind: str,
    spec_id: str,
    operation: str,
    previous_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute a deterministic inverse patch for a spec mutation."""
    if operation == "create":
        return {
            "op": "delete",
            "spec_kind": spec_kind,
            "spec_id": spec_id,
        }
    if operation == "update":
        return {
            "op": "restore",
            "spec_kind": spec_kind,
            "spec_id": spec_id,
            "previous_spec": previous_spec or {},
        }
    if operation == "delete":
        return {
            "op": "recreate",
            "spec_kind": spec_kind,
            "spec_id": spec_id,
            "previous_spec": previous_spec or {},
        }
    return {"op": "noop", "spec_kind": spec_kind, "spec_id": spec_id}


class ProvenanceService:
    """Manages provenance stamping, history listing, atomic revert, and Everything directory."""

    def __init__(
        self,
        session_factory,
        *,
        dashboard_service=None,
        workflow_service=None,
        rules_engine=None,
        triplestore_client=None,
        view_spec_service=None,
        query_service=None,
    ) -> None:
        self._session_factory = session_factory
        self._dashboard_service = dashboard_service
        self._workflow_service = workflow_service
        self._rules_engine = rules_engine
        self._client = triplestore_client
        self._view_spec_service = view_spec_service
        self._query_service = query_service

    async def stamp_change(
        self,
        *,
        user_id: uuid.UUID,
        spec_kind: str,
        spec_id: str,
        operation: str,
        actor: str,
        model_id: str | None = None,
        evidence_event_iris: list[str] | None = None,
        reason: str = "",
        spec_snapshot: dict[str, Any] | None = None,
        previous_spec: dict[str, Any] | None = None,
        undo_patch: dict[str, Any] | None = None,
    ) -> ProvenanceRecordData:
        """Record a spec provenance entry in SQLite without mutating the target store."""
        if spec_kind not in VALID_SPEC_KINDS:
            raise ValueError(f"Invalid spec_kind: {spec_kind!r}")

        patch = undo_patch or compute_undo_patch(
            spec_kind=spec_kind,
            spec_id=spec_id,
            operation=operation,
            previous_spec=previous_spec,
        )

        rec = SpecProvenanceRecord(
            id=uuid.uuid4(),
            user_id=user_id,
            spec_kind=spec_kind,
            spec_id=spec_id,
            operation=operation,
            actor=actor,
            model_id=model_id,
            evidence_event_iris_json=json.dumps(list(evidence_event_iris or [])),
            reason=reason or "",
            spec_snapshot_json=json.dumps(spec_snapshot or {}),
            undo_patch_json=json.dumps(patch),
        )
        async with self._session_factory() as session:
            session.add(rec)
            await session.commit()
            await session.refresh(rec)
            return self._to_data(rec)

    async def apply_and_stamp(
        self,
        *,
        user_id: uuid.UUID,
        spec_kind: str,
        spec_id: str | None = None,
        operation: str = "create",
        actor: str = "user",
        model_id: str | None = None,
        evidence_event_iris: list[str] | None = None,
        reason: str = "",
        spec: dict[str, Any] | None = None,
        previous_spec: dict[str, Any] | None = None,
    ) -> ProvenanceRecordData:
        """Apply a spec create/update/delete to the live store and stamp provenance."""
        spec_data = dict(spec or {})
        prior = dict(previous_spec) if previous_spec is not None else None
        resolved_id = (spec_id or "").strip()

        if spec_kind == "dashboard_spec" and self._dashboard_service is not None:
            if operation == "create":
                created = await self._dashboard_service.create(
                    user_id=user_id,
                    name=spec_data.get("name", "Untitled Dashboard"),
                    layout=spec_data.get("layout", "single"),
                    blocks=spec_data.get("blocks", []),
                    description=spec_data.get("description", ""),
                )
                resolved_id = created.id
                spec_data = {
                    "id": created.id,
                    "name": created.name,
                    "description": created.description,
                    "layout": created.layout,
                    "blocks": created.blocks,
                }
            elif operation == "update":
                did = uuid.UUID(resolved_id)
                existing = await self._dashboard_service.get(did)
                if existing is None:
                    raise ValueError(f"Dashboard not found: {resolved_id}")
                if prior is None:
                    prior = {
                        "id": existing.id,
                        "name": existing.name,
                        "description": existing.description,
                        "layout": existing.layout,
                        "blocks": existing.blocks,
                    }
                updates = {
                    k: spec_data[k]
                    for k in ("name", "description", "layout", "blocks")
                    if k in spec_data
                }
                updated = await self._dashboard_service.update(did, user_id, **updates)
                if updated is None:
                    raise ValueError(f"Dashboard update unauthorized or missing: {resolved_id}")
                spec_data = {
                    "id": updated.id,
                    "name": updated.name,
                    "description": updated.description,
                    "layout": updated.layout,
                    "blocks": updated.blocks,
                }
            elif operation == "delete":
                did = uuid.UUID(resolved_id)
                existing = await self._dashboard_service.get(did)
                if existing is not None and prior is None:
                    prior = {
                        "id": existing.id,
                        "name": existing.name,
                        "description": existing.description,
                        "layout": existing.layout,
                        "blocks": existing.blocks,
                    }
                await self._dashboard_service.delete(did, user_id)

        elif spec_kind == "workflow_spec" and self._workflow_service is not None:
            if operation == "create":
                created = await self._workflow_service.create(
                    user_id=user_id,
                    name=spec_data.get("name", "Untitled Workflow"),
                    steps=spec_data.get("steps", []),
                    description=spec_data.get("description", ""),
                )
                resolved_id = created.id
                spec_data = {
                    "id": created.id,
                    "name": created.name,
                    "description": created.description,
                    "steps": created.steps,
                }
            elif operation == "update":
                wid = uuid.UUID(resolved_id)
                existing = await self._workflow_service.get(wid)
                if existing is None:
                    raise ValueError(f"Workflow not found: {resolved_id}")
                if prior is None:
                    prior = {
                        "id": existing.id,
                        "name": existing.name,
                        "description": existing.description,
                        "steps": existing.steps,
                    }
                updates = {
                    k: spec_data[k]
                    for k in ("name", "description", "steps")
                    if k in spec_data
                }
                updated = await self._workflow_service.update(wid, user_id, **updates)
                if updated is None:
                    raise ValueError(f"Workflow update unauthorized or missing: {resolved_id}")
                spec_data = {
                    "id": updated.id,
                    "name": updated.name,
                    "description": updated.description,
                    "steps": updated.steps,
                }
            elif operation == "delete":
                wid = uuid.UUID(resolved_id)
                existing = await self._workflow_service.get(wid)
                if existing is not None and prior is None:
                    prior = {
                        "id": existing.id,
                        "name": existing.name,
                        "description": existing.description,
                        "steps": existing.steps,
                    }
                await self._workflow_service.delete(wid, user_id)

        elif spec_kind == "context_rule" and self._rules_engine is not None:
            if operation == "create":
                created = await self._rules_engine.create_rule(
                    user_id=user_id,
                    name=spec_data.get("name", "Untitled Rule"),
                    conditions=spec_data.get("conditions", {}),
                    persona_id=str(spec_data.get("persona_id", "")),
                    priority=int(spec_data.get("priority", 0)),
                    enabled=bool(spec_data.get("enabled", True)),
                )
                resolved_id = str(created.id)
                spec_data = {
                    "id": resolved_id,
                    "name": created.name,
                    "conditions": created.conditions,
                    "persona_id": created.persona_id,
                    "priority": created.priority,
                    "enabled": created.enabled,
                }
            elif operation == "update":
                rid = uuid.UUID(resolved_id)
                existing = await self._rules_engine.get_rule(rid, user_id)
                if existing is None:
                    raise ValueError(f"ContextRule not found: {resolved_id}")
                if prior is None:
                    prior = {
                        "id": str(existing.id),
                        "name": existing.name,
                        "conditions": existing.conditions,
                        "persona_id": existing.persona_id,
                        "priority": existing.priority,
                        "enabled": existing.enabled,
                    }
                updates = {
                    k: spec_data[k]
                    for k in ("name", "conditions", "persona_id", "priority", "enabled")
                    if k in spec_data
                }
                updated = await self._rules_engine.update_rule(rid, user_id, **updates)
                spec_data = {
                    "id": str(updated.id),
                    "name": updated.name,
                    "conditions": updated.conditions,
                    "persona_id": updated.persona_id,
                    "priority": updated.priority,
                    "enabled": updated.enabled,
                }
            elif operation == "delete":
                rid = uuid.UUID(resolved_id)
                existing = await self._rules_engine.get_rule(rid, user_id)
                if existing is not None and prior is None:
                    prior = {
                        "id": str(existing.id),
                        "name": existing.name,
                        "conditions": existing.conditions,
                        "persona_id": existing.persona_id,
                        "priority": existing.priority,
                        "enabled": existing.enabled,
                    }
                await self._rules_engine.delete_rule(rid, user_id)

        elif spec_kind == "view_spec":
            if not resolved_id:
                resolved_id = str(
                    spec_data.get("spec_iri") or f"urn:sempkm:adaptive:view:{uuid.uuid4()}"
                )
            # Validate spec_iri (and target_class if provided) before any SPARQL call
            safe_iri(resolved_id)
            tc = str(spec_data.get("target_class") or spec_data.get("targetClass") or "").strip()
            if tc:
                safe_iri(tc)
            spec_data.setdefault("spec_iri", resolved_id)
            if self._client is not None:
                if operation in ("update", "delete") and prior is None:
                    prior = await self._fetch_adaptive_view_spec(resolved_id, user_id)
                if operation == "delete":
                    await self._delete_adaptive_view_spec(resolved_id, user_id)
                else:
                    await self._upsert_adaptive_view_spec(resolved_id, user_id, spec_data)

        if not resolved_id:
            resolved_id = str(uuid.uuid4())

        return await self.stamp_change(
            user_id=user_id,
            spec_kind=spec_kind,
            spec_id=resolved_id,
            operation=operation,
            actor=actor,
            model_id=model_id,
            evidence_event_iris=evidence_event_iris,
            reason=reason,
            spec_snapshot=spec_data,
            previous_spec=prior,
        )

    async def list_history(
        self,
        user_id: uuid.UUID,
        *,
        spec_kind: str | None = None,
        spec_id: str | None = None,
        include_reverted: bool = True,
        limit: int = 100,
    ) -> list[ProvenanceRecordData]:
        """List provenance records for *user_id*, newest first."""
        async with self._session_factory() as session:
            stmt = select(SpecProvenanceRecord).where(
                SpecProvenanceRecord.user_id == user_id
            )
            if spec_kind:
                stmt = stmt.where(SpecProvenanceRecord.spec_kind == spec_kind)
            if spec_id:
                stmt = stmt.where(SpecProvenanceRecord.spec_id == spec_id)
            if not include_reverted:
                stmt = stmt.where(SpecProvenanceRecord.reverted_at.is_(None))
            stmt = stmt.order_by(SpecProvenanceRecord.created_at.desc()).limit(
                max(1, min(limit, 500))
            )
            res = await session.execute(stmt)
            return [self._to_data(r) for r in res.scalars().all()]

    async def get_record(
        self, record_id: uuid.UUID, user_id: uuid.UUID
    ) -> ProvenanceRecordData | None:
        async with self._session_factory() as session:
            res = await session.execute(
                select(SpecProvenanceRecord).where(
                    SpecProvenanceRecord.id == record_id,
                    SpecProvenanceRecord.user_id == user_id,
                )
            )
            rec = res.scalar_one_or_none()
            return self._to_data(rec) if rec else None

    async def revert(
        self,
        record_id: uuid.UUID,
        user_id: uuid.UUID,
        *,
        actor: str = "user",
    ) -> tuple[ProvenanceRecordData, ProvenanceRecordData] | None:
        """Apply the inverse undo_patch for *record_id* and mark it reverted.

        Returns ``(reverted_original, compensating_record)`` or None if not found.
        Raises ``ValueError`` if already reverted.
        """
        async with self._session_factory() as session:
            res = await session.execute(
                select(SpecProvenanceRecord).where(
                    SpecProvenanceRecord.id == record_id,
                    SpecProvenanceRecord.user_id == user_id,
                )
            )
            rec = res.scalar_one_or_none()
            if rec is None:
                return None
            if rec.reverted_at is not None:
                raise ValueError("Provenance record has already been reverted")

            undo_patch = json.loads(rec.undo_patch_json or "{}")
            snapshot = json.loads(rec.spec_snapshot_json or "{}")

        await self._execute_undo_patch(user_id=user_id, undo_patch=undo_patch)

        now = datetime.now(timezone.utc)
        comp_id = uuid.uuid4()
        comp_rec = SpecProvenanceRecord(
            id=comp_id,
            user_id=user_id,
            spec_kind=rec.spec_kind,
            spec_id=rec.spec_id,
            operation="revert",
            actor=actor,
            model_id=rec.model_id,
            evidence_event_iris_json=rec.evidence_event_iris_json,
            reason=f"Reverted change {record_id}: {rec.reason}".strip(),
            spec_snapshot_json=json.dumps(undo_patch.get("previous_spec", {})),
            undo_patch_json=json.dumps(
                {
                    "op": "reapply",
                    "spec_kind": rec.spec_kind,
                    "spec_id": rec.spec_id,
                    "snapshot": snapshot,
                }
            ),
        )

        async with self._session_factory() as session:
            res = await session.execute(
                select(SpecProvenanceRecord).where(
                    SpecProvenanceRecord.id == record_id,
                    SpecProvenanceRecord.user_id == user_id,
                )
            )
            target = res.scalar_one()
            target.reverted_at = now
            target.reverted_by_record_id = comp_id
            session.add(comp_rec)
            await session.commit()
            await session.refresh(target)
            await session.refresh(comp_rec)
            return self._to_data(target), self._to_data(comp_rec)

    async def _execute_undo_patch(
        self, *, user_id: uuid.UUID, undo_patch: dict[str, Any]
    ) -> None:
        """Execute a stored inverse undo_patch against the backing store."""
        op = undo_patch.get("op")
        spec_kind = undo_patch.get("spec_kind")
        spec_id = str(undo_patch.get("spec_id") or "")
        prev = undo_patch.get("previous_spec") or {}

        if op == "delete_user_property":
            if self._client is not None:
                prop_n3 = safe_iri(spec_id)
                graph_n3 = safe_iri(str(undo_patch.get("graph") or USER_TYPES_GRAPH))
                shape_iri = str(undo_patch.get("shape_iri") or "").strip()
                if shape_iri:
                    shape_n3 = safe_iri(shape_iri)
                    sh_prop_n3 = safe_iri(str(SH.property))
                    sh_path_n3 = safe_iri(str(SH.path))
                    delete_shape_prop = (
                        f"DELETE {{ GRAPH {graph_n3} {{ "
                        f"{shape_n3} {sh_prop_n3} ?bn . ?bn ?pp ?oo . }} }} "
                        f"WHERE {{ GRAPH {graph_n3} {{ "
                        f"{shape_n3} {sh_prop_n3} ?bn . "
                        f"?bn {sh_path_n3} {prop_n3} ; ?pp ?oo . }} }}"
                    )
                    await self._client.update(delete_shape_prop)
                await self._client.update(
                    f"DELETE WHERE {{ GRAPH {graph_n3} {{ {prop_n3} ?p ?o . }} }}"
                )
                await self._client.update(
                    f"DELETE WHERE {{ GRAPH {graph_n3} {{ ?s ?p {prop_n3} . }} }}"
                )
            return

        if spec_kind == "dashboard_spec" and self._dashboard_service is not None:
            if op == "delete":
                await self._dashboard_service.delete(uuid.UUID(spec_id), user_id)
            elif op == "restore":
                await self._dashboard_service.update(
                    uuid.UUID(spec_id),
                    user_id,
                    name=prev.get("name", "Restored Dashboard"),
                    description=prev.get("description", ""),
                    layout=prev.get("layout", "single"),
                    blocks=prev.get("blocks", []),
                )
            elif op == "recreate":
                await self._dashboard_service.create(
                    user_id=user_id,
                    name=prev.get("name", "Restored Dashboard"),
                    layout=prev.get("layout", "single"),
                    blocks=prev.get("blocks", []),
                    description=prev.get("description", ""),
                )

        elif spec_kind == "workflow_spec" and self._workflow_service is not None:
            if op == "delete":
                await self._workflow_service.delete(uuid.UUID(spec_id), user_id)
            elif op == "restore":
                await self._workflow_service.update(
                    uuid.UUID(spec_id),
                    user_id,
                    name=prev.get("name", "Restored Workflow"),
                    description=prev.get("description", ""),
                    steps=prev.get("steps", []),
                )
            elif op == "recreate":
                await self._workflow_service.create(
                    user_id=user_id,
                    name=prev.get("name", "Restored Workflow"),
                    steps=prev.get("steps", []),
                    description=prev.get("description", ""),
                )

        elif spec_kind == "context_rule" and self._rules_engine is not None:
            if op == "delete":
                await self._rules_engine.delete_rule(uuid.UUID(spec_id), user_id)
            elif op == "restore":
                await self._rules_engine.update_rule(
                    uuid.UUID(spec_id),
                    user_id,
                    name=prev.get("name", "Restored Rule"),
                    conditions=prev.get("conditions", {}),
                    persona_id=str(prev.get("persona_id", "")),
                    priority=int(prev.get("priority", 0)),
                    enabled=bool(prev.get("enabled", True)),
                )
            elif op == "recreate":
                await self._rules_engine.create_rule(
                    user_id=user_id,
                    name=prev.get("name", "Restored Rule"),
                    conditions=prev.get("conditions", {}),
                    persona_id=str(prev.get("persona_id", "")),
                    priority=int(prev.get("priority", 0)),
                    enabled=bool(prev.get("enabled", True)),
                )

        elif spec_kind == "view_spec" and self._client is not None:
            if op == "delete":
                await self._delete_adaptive_view_spec(spec_id, user_id)
            elif op in ("restore", "recreate") and prev:
                await self._upsert_adaptive_view_spec(spec_id, user_id, prev)

    async def _get_adaptive_view_creators(self, spec_iri_n3: str) -> list[str]:
        """Return creator IRIs recorded on *spec_iri_n3* in ADAPTIVE_VIEWS_GRAPH."""
        sparql = (
            "SELECT ?creator WHERE {\n"
            f"  GRAPH <{ADAPTIVE_VIEWS_GRAPH}> {{\n"
            f"    {spec_iri_n3} {safe_iri(_DCTERMS_CREATOR)} ?creator .\n"
            "  }\n"
            "}"
        )
        res = await self._client.query(sparql)
        return [
            b["creator"]["value"]
            for b in res.get("results", {}).get("bindings", [])
            if "creator" in b
        ]

    async def _ensure_adaptive_view_ownership(
        self, spec_iri: str, user_id: uuid.UUID
    ) -> tuple[str, str]:
        """Validate *spec_iri* and verify it is not owned by a different user.

        Returns ``(spec_iri_n3, user_iri_n3)``.
        Raises ``ValueError`` on invalid IRI, ``ProvenanceAccessError`` on
        cross-user access.
        """
        spec_iri_n3 = safe_iri(spec_iri)
        user_iri = f"urn:sempkm:user:{user_id}"
        user_iri_n3 = safe_iri(user_iri)
        creators = await self._get_adaptive_view_creators(spec_iri_n3)
        if creators and user_iri not in creators:
            raise ProvenanceAccessError(
                f"Adaptive ViewSpec '{spec_iri}' is owned by another user"
            )
        return spec_iri_n3, user_iri_n3

    async def _upsert_adaptive_view_spec(
        self, spec_iri: str, user_id: uuid.UUID, spec: dict[str, Any]
    ) -> None:
        """Write or replace an adaptive user ViewSpec in urn:sempkm:adaptive:views."""
        spec_iri_n3, user_iri_n3 = await self._ensure_adaptive_view_ownership(
            spec_iri, user_id
        )
        label = str(spec.get("label") or spec_iri.rsplit(":", 1)[-1])
        renderer = str(spec.get("renderer_type") or spec.get("rendererType") or "table")
        sparql_query = str(spec.get("sparql_query") or spec.get("sparqlQuery") or "")
        target_class = str(spec.get("target_class") or spec.get("targetClass") or "").strip()
        target_class_n3 = safe_iri(target_class) if target_class else ""

        cols = spec.get("columns", [])
        if isinstance(cols, list):
            cols_str = ",".join(str(c) for c in cols)
        else:
            cols_str = str(cols or "")
        sort_default = str(spec.get("sort_default") or spec.get("sortDefault") or "")

        # Ownership already verified above; safe to delete prior triples for this spec
        await self._delete_adaptive_view_spec(spec_iri, user_id)

        triples = [
            f"{spec_iri_n3} {safe_iri(_RDF_TYPE)} {safe_iri(_SV + 'ViewSpec')} .",
            f"{spec_iri_n3} {safe_iri(_RDFS_LABEL)} {safe_literal(label)} .",
            f"{spec_iri_n3} {safe_iri(_SV + 'rendererType')} {safe_literal(renderer)} .",
            f"{spec_iri_n3} {safe_iri(_DCTERMS_CREATOR)} {user_iri_n3} .",
        ]
        if target_class_n3:
            triples.append(
                f"{spec_iri_n3} {safe_iri(_SV + 'targetClass')} {target_class_n3} ."
            )
        if sparql_query:
            triples.append(
                f"{spec_iri_n3} {safe_iri(_SV + 'sparqlQuery')} {safe_literal(sparql_query)} ."
            )
        if cols_str:
            triples.append(
                f"{spec_iri_n3} {safe_iri(_SV + 'columns')} {safe_literal(cols_str)} ."
            )
        if sort_default:
            triples.append(
                f"{spec_iri_n3} {safe_iri(_SV + 'sortDefault')} {safe_literal(sort_default)} ."
            )

        update = f"INSERT DATA {{ GRAPH <{ADAPTIVE_VIEWS_GRAPH}> {{ {' '.join(triples)} }} }}"
        await self._client.update(update)

    async def _delete_adaptive_view_spec(
        self, spec_iri: str, user_id: uuid.UUID
    ) -> None:
        spec_iri_n3, _ = await self._ensure_adaptive_view_ownership(spec_iri, user_id)
        update = (
            f"DELETE WHERE {{ GRAPH <{ADAPTIVE_VIEWS_GRAPH}> {{ {spec_iri_n3} ?p ?o . }} }}"
        )
        await self._client.update(update)

    async def _fetch_adaptive_view_spec(
        self, spec_iri: str, user_id: uuid.UUID
    ) -> dict[str, Any]:
        spec_iri_n3, user_iri_n3 = await self._ensure_adaptive_view_ownership(
            spec_iri, user_id
        )
        sparql = (
            "SELECT ?label ?targetClass ?renderer ?query ?columns ?sortDefault WHERE {\n"
            f"  GRAPH <{ADAPTIVE_VIEWS_GRAPH}> {{\n"
            f"    {spec_iri_n3} {safe_iri(_DCTERMS_CREATOR)} {user_iri_n3} .\n"
            f"    OPTIONAL {{ {spec_iri_n3} {safe_iri(_RDFS_LABEL)} ?label }}\n"
            f"    OPTIONAL {{ {spec_iri_n3} {safe_iri(_SV + 'targetClass')} ?targetClass }}\n"
            f"    OPTIONAL {{ {spec_iri_n3} {safe_iri(_SV + 'rendererType')} ?renderer }}\n"
            f"    OPTIONAL {{ {spec_iri_n3} {safe_iri(_SV + 'sparqlQuery')} ?query }}\n"
            f"    OPTIONAL {{ {spec_iri_n3} {safe_iri(_SV + 'columns')} ?columns }}\n"
            f"    OPTIONAL {{ {spec_iri_n3} {safe_iri(_SV + 'sortDefault')} ?sortDefault }}\n"
            "  }\n"
            "}"
        )
        res = await self._client.query(sparql)
        bindings = res.get("results", {}).get("bindings", [])
        if not bindings:
            return {"spec_iri": spec_iri}
        b = bindings[0]
        cols_str = b.get("columns", {}).get("value", "")
        return {
            "spec_iri": spec_iri,
            "label": b.get("label", {}).get("value", ""),
            "target_class": b.get("targetClass", {}).get("value", ""),
            "renderer_type": b.get("renderer", {}).get("value", "table"),
            "sparql_query": b.get("query", {}).get("value", ""),
            "columns": [c.strip() for c in cols_str.split(",") if c.strip()],
            "sort_default": b.get("sortDefault", {}).get("value", ""),
        }

    async def get_adaptive_view_spec(
        self, spec_iri: str, user_id: uuid.UUID
    ) -> dict[str, Any] | None:
        """Load a single adaptive ViewSpec owned by *user_id*, or None if missing."""
        if self._client is None:
            return None
        data = await self._fetch_adaptive_view_spec(spec_iri, user_id)
        if not data.get("sparql_query") and not data.get("label"):
            return None
        return data

    async def list_adaptive_view_specs(self, user_id: uuid.UUID) -> list[dict[str, Any]]:
        """List user-created adaptive ViewSpecs owned by *user_id* from urn:sempkm:adaptive:views."""
        if self._client is None:
            return []
        creator_n3 = safe_iri(f"urn:sempkm:user:{user_id}")
        sparql = (
            "SELECT ?spec ?label ?targetClass ?renderer ?query ?columns WHERE {\n"
            f"  GRAPH <{ADAPTIVE_VIEWS_GRAPH}> {{\n"
            f"    ?spec a {safe_iri(_SV + 'ViewSpec')} ;\n"
            f"          {safe_iri(_DCTERMS_CREATOR)} {creator_n3} .\n"
            f"    OPTIONAL {{ ?spec {safe_iri(_RDFS_LABEL)} ?label }}\n"
            f"    OPTIONAL {{ ?spec {safe_iri(_SV + 'targetClass')} ?targetClass }}\n"
            f"    OPTIONAL {{ ?spec {safe_iri(_SV + 'rendererType')} ?renderer }}\n"
            f"    OPTIONAL {{ ?spec {safe_iri(_SV + 'sparqlQuery')} ?query }}\n"
            f"    OPTIONAL {{ ?spec {safe_iri(_SV + 'columns')} ?columns }}\n"
            "  }\n"
            "}"
        )
        try:
            res = await self._client.query(sparql)
        except Exception:
            logger.warning("Failed listing adaptive ViewSpecs", exc_info=True)
            return []
        out = []
        for b in res.get("results", {}).get("bindings", []):
            spec_iri = b["spec"]["value"]
            out.append({
                "spec_iri": spec_iri,
                "label": b.get("label", {}).get("value", spec_iri.rsplit(":", 1)[-1]),
                "target_class": b.get("targetClass", {}).get("value", ""),
                "renderer_type": b.get("renderer", {}).get("value", "table"),
                "source_model": "adaptive-user",
                "origin": "user",
                "demoted": False,
            })
        return out

    async def list_everything(self, user_id: uuid.UUID) -> dict[str, Any]:
        """Return the immutable Everything directory: all views, dashboards, and workflows.

        Includes installed model ViewSpecs, adaptive user ViewSpecs, promoted views,
        and non-promoted/demoted user queries regardless of active persona or demotion.
        """
        views: list[dict[str, Any]] = []
        seen_view_ids: set[str] = set()

        if self._view_spec_service is not None:
            try:
                specs = await self._view_spec_service.get_all_view_specs()
                for sp in specs:
                    seen_view_ids.add(sp.spec_iri)
                    views.append({
                        "id": sp.spec_iri,
                        "label": sp.label,
                        "renderer_type": sp.renderer_type,
                        "target_class": sp.target_class,
                        "source_model": sp.source_model or "installed",
                        "origin": "model",
                        "demoted": False,
                    })
            except Exception:
                logger.warning("Everything directory failed loading model ViewSpecs", exc_info=True)

        for av in await self.list_adaptive_view_specs(user_id):
            if av["spec_iri"] not in seen_view_ids:
                seen_view_ids.add(av["spec_iri"])
                views.append({
                    "id": av["spec_iri"],
                    "label": av["label"],
                    "renderer_type": av["renderer_type"],
                    "target_class": av["target_class"],
                    "source_model": "user",
                    "origin": "adaptive",
                    "demoted": False,
                })

        promoted_query_ids: set[str] = set()
        if self._query_service is not None:
            try:
                promoted = await self._query_service.list_promoted_views(user_id)
                for pv in promoted:
                    if pv.query_id:
                        promoted_query_ids.add(pv.query_id)
                    has_query = bool(pv.query_id and pv.query_text)
                    vid = f"urn:sempkm:user-view:{pv.id}" if has_query else pv.id
                    views.append({
                        "id": vid,
                        "view_id": pv.id,
                        "query_id": pv.query_id,
                        "scope_query_id": pv.scope_query_id or "",
                        "has_query": has_query,
                        "label": pv.display_label,
                        "renderer_type": pv.renderer_type,
                        "target_class": pv.type_filter or "",
                        "source_model": "user",
                        "origin": "promoted",
                        "demoted": False,
                    })
            except Exception:
                logger.warning("Everything directory failed loading promoted views", exc_info=True)

            try:
                user_queries = await self._query_service.list_user_queries(user_id)
                for q in user_queries:
                    if q.id not in promoted_query_ids:
                        views.append({
                            "id": f"urn:sempkm:query:{q.id}",
                            "query_id": q.id,
                            "label": q.name,
                            "renderer_type": "query",
                            "target_class": "",
                            "source_model": "user",
                            "origin": "saved-query",
                            "demoted": True,
                        })
            except Exception:
                logger.warning("Everything directory failed loading user queries", exc_info=True)

        dashboards: list[dict[str, Any]] = []
        if self._dashboard_service is not None:
            try:
                for d in await self._dashboard_service.list_for_user(user_id):
                    dashboards.append({
                        "id": d.id,
                        "name": d.name,
                        "description": d.description,
                        "layout": d.layout,
                        "block_count": len(d.blocks),
                        "source_model": d.source_model or "user",
                        "origin": "model" if d.source_model else "user",
                    })
            except Exception:
                logger.warning("Everything directory failed loading dashboards", exc_info=True)

        workflows: list[dict[str, Any]] = []
        if self._workflow_service is not None:
            try:
                for w in await self._workflow_service.list_for_user(user_id):
                    workflows.append({
                        "id": w.id,
                        "name": w.name,
                        "description": w.description,
                        "step_count": len(w.steps),
                        "source_model": w.source_model or "user",
                        "origin": "model" if w.source_model else "user",
                    })
            except Exception:
                logger.warning("Everything directory failed loading workflows", exc_info=True)

        return {
            "views": views,
            "dashboards": dashboards,
            "workflows": workflows,
            "totals": {
                "views": len(views),
                "dashboards": len(dashboards),
                "workflows": len(workflows),
            },
        }

    @staticmethod
    def _to_data(rec: SpecProvenanceRecord) -> ProvenanceRecordData:
        try:
            evidence = json.loads(rec.evidence_event_iris_json or "[]")
        except (json.JSONDecodeError, TypeError):
            evidence = []
        try:
            snapshot = json.loads(rec.spec_snapshot_json or "{}")
        except (json.JSONDecodeError, TypeError):
            snapshot = {}
        try:
            undo_patch = json.loads(rec.undo_patch_json or "{}")
        except (json.JSONDecodeError, TypeError):
            undo_patch = {}

        return ProvenanceRecordData(
            id=str(rec.id),
            user_id=str(rec.user_id),
            spec_kind=rec.spec_kind,
            spec_id=rec.spec_id,
            operation=rec.operation,
            actor=rec.actor,
            model_id=rec.model_id,
            evidence_event_iris=evidence,
            reason=rec.reason or "",
            spec_snapshot=snapshot,
            undo_patch=undo_patch,
            reverted_at=rec.reverted_at.isoformat() if rec.reverted_at else None,
            reverted_by_record_id=(
                str(rec.reverted_by_record_id) if rec.reverted_by_record_id else None
            ),
            created_at=rec.created_at.isoformat() if rec.created_at else "",
        )
