"""Handler for the object.delete command.

Cleanly deletes all materialized outbound and inbound triples for an object
(plus any ``sempkm:Edge`` resources referencing it) from the target/current
state graph, while recording the removed triples in the immutable event graph
so ``EventQueryService.build_compensation()`` can reverse the deletion.
"""

from __future__ import annotations

import logging
from typing import Any

from rdflib import BNode, Literal, URIRef, Variable

from app.commands.exceptions import InvalidCommandError, ObjectNotFoundError
from app.commands.schemas import ObjectDeleteParams
from app.events.store import Operation
from app.rdf.namespaces import CURRENT_GRAPH, SEMPKM
from app.sparql.builder import safe_iri

logger = logging.getLogger(__name__)

_EDGE_ENDPOINT_PREDICATES = frozenset({str(SEMPKM.source), str(SEMPKM.target)})


def _binding_to_term(cell: dict[str, Any]) -> URIRef | Literal | BNode:
    """Convert a SPARQL JSON result binding cell into its exact rdflib term."""
    term_type = cell.get("type", "literal")
    val = cell.get("value", "")
    if term_type == "uri":
        return URIRef(val)
    if term_type == "bnode":
        return BNode(val)
    datatype = cell.get("datatype")
    lang = cell.get("xml:lang")
    if datatype:
        return Literal(val, datatype=URIRef(datatype))
    if lang:
        return Literal(val, lang=lang)
    return Literal(val)


def _collect_pending_batch_state(
    subject: URIRef,
    iri: str,
    pending_operations: list[Operation] | None,
) -> tuple[bool, list[tuple]]:
    """Inspect earlier operations in the same batch for pending triples touching ``subject``.

    Returns ``(deleted_earlier_without_recreate, pending_triples)`` where
    ``pending_triples`` contains outbound/inbound/edge triples from earlier
    ``materialize_inserts`` in the batch (after the most recent prior
    ``object.delete`` of ``iri``, if any).
    """
    if not pending_operations:
        return False, []

    deleted_earlier = False
    active_inserts: list[tuple] = []
    for op in pending_operations:
        if op.operation_type == "object.delete" and iri in op.affected_iris:
            deleted_earlier = True
            active_inserts = [
                t for t in active_inserts
                if t[0] != subject and t[2] != subject
            ]
            continue
        if op.materialize_inserts:
            active_inserts.extend(op.materialize_inserts)

    pending_triples: list[tuple] = []
    candidate_edge_subjects: set[URIRef] = set()
    for s, p, o in active_inserts:
        if s == subject or o == subject:
            pending_triples.append((s, p, o))
            if (
                o == subject
                and str(p) in _EDGE_ENDPOINT_PREDICATES
                and isinstance(s, URIRef)
            ):
                candidate_edge_subjects.add(s)

    if candidate_edge_subjects:
        for s, p, o in active_inserts:
            if s in candidate_edge_subjects:
                pending_triples.append((s, p, o))

    return deleted_earlier, pending_triples


async def handle_object_delete(
    params: ObjectDeleteParams,
    base_namespace: str,
    *,
    client: Any = None,
    target_graph: str | None = None,
    pending_operations: list[Operation] | None = None,
) -> Operation:
    """Handle ``object.delete``: remove all triples for an object and record a reversible event.

    Args:
        params: Validated ``ObjectDeleteParams`` containing the object ``iri``.
        base_namespace: Configurable base namespace (included for handler consistency).
        client: ``TriplestoreClient`` used to query existing outbound, inbound,
            and referencing ``sempkm:Edge`` triples in the target graph.
        target_graph: Optional named graph IRI (defaults to ``CURRENT_GRAPH``).
        pending_operations: Optional list of prior ``Operation`` objects in the
            same atomic batch, enabling same-batch ``@slot:<name>`` creation
            followed by deletion.

    Returns:
        An ``Operation`` whose ``data_triples`` preserves the deleted triples
        for audit/undo and whose ``materialize_delete_data`` /
        ``materialize_deletes`` removes them from the materialized state graph.

    Raises:
        InvalidCommandError: If ``params.iri`` or ``target_graph`` is invalid,
            or if ``client`` is missing.
        ObjectNotFoundError: If no triples exist for ``params.iri`` in the
            target graph or pending batch state.
    """
    try:
        subject_ref = safe_iri(params.iri)
    except ValueError as exc:
        raise InvalidCommandError(f"Invalid IRI for object.delete: {exc}") from exc

    try:
        graph_ref = safe_iri(target_graph or CURRENT_GRAPH)
    except ValueError as exc:
        raise InvalidCommandError(
            f"Invalid target_graph for object.delete: {exc}"
        ) from exc

    if client is None:
        raise InvalidCommandError("Triplestore client is required for object.delete")

    subject = URIRef(params.iri)
    all_triples: list[tuple] = []
    seen_triples: set[tuple] = set()

    def _add_triple(triple: tuple) -> None:
        if triple not in seen_triples:
            seen_triples.add(triple)
            all_triples.append(triple)

    deleted_earlier, pending_triples = _collect_pending_batch_state(
        subject, params.iri, pending_operations
    )

    if not deleted_earlier:
        # 1. Query all outbound triples where <iri> is the subject
        outbound_sparql = (
            f"SELECT ?p ?o WHERE {{ GRAPH {graph_ref} {{ {subject_ref} ?p ?o . }} }}"
        )
        outbound_result = await client.query(outbound_sparql)
        outbound_bindings = (
            outbound_result.get("results", {}).get("bindings", [])
            if isinstance(outbound_result, dict)
            else []
        )
        for b in outbound_bindings:
            if not isinstance(b, dict) or "p" not in b or "o" not in b:
                continue
            pred = URIRef(b["p"]["value"])
            obj = _binding_to_term(b["o"])
            _add_triple((subject, pred, obj))

        # 2. Query all inbound triples where <iri> is the object
        inbound_sparql = (
            f"SELECT ?s ?p WHERE {{ GRAPH {graph_ref} {{ ?s ?p {subject_ref} . }} }}"
        )
        inbound_result = await client.query(inbound_sparql)
        inbound_bindings = (
            inbound_result.get("results", {}).get("bindings", [])
            if isinstance(inbound_result, dict)
            else []
        )

        candidate_edge_iris: list[str] = []
        for b in inbound_bindings:
            if not isinstance(b, dict) or "s" not in b or "p" not in b:
                continue
            s_cell = b["s"]
            s_term = (
                BNode(s_cell["value"])
                if s_cell.get("type") == "bnode"
                else URIRef(s_cell["value"])
            )
            p_val = b["p"]["value"]
            _add_triple((s_term, URIRef(p_val), subject))
            if p_val in _EDGE_ENDPOINT_PREDICATES and s_cell.get("type") == "uri":
                if s_cell["value"] not in candidate_edge_iris:
                    candidate_edge_iris.append(s_cell["value"])

        # 3. Cascade cleanup for sempkm:Edge resources whose source/target is <iri>
        for edge_iri in candidate_edge_iris:
            try:
                edge_ref = safe_iri(edge_iri)
            except ValueError:
                continue
            edge_sparql = (
                f"SELECT ?p ?o WHERE {{ GRAPH {graph_ref} {{ "
                f"{edge_ref} a <{SEMPKM.Edge}> ; ?p ?o . }} }}"
            )
            edge_result = await client.query(edge_sparql)
            edge_bindings = (
                edge_result.get("results", {}).get("bindings", [])
                if isinstance(edge_result, dict)
                else []
            )
            edge_subj = URIRef(edge_iri)
            for eb in edge_bindings:
                if not isinstance(eb, dict) or "p" not in eb or "o" not in eb:
                    continue
                _add_triple((edge_subj, URIRef(eb["p"]["value"]), _binding_to_term(eb["o"])))

    # 4. Merge any pending same-batch triples (e.g. @slot:<name> object.create -> object.delete)
    for t in pending_triples:
        _add_triple(t)

    if not all_triples:
        raise ObjectNotFoundError(params.iri)

    # Ground triples batch into chunked DELETE DATA; BNode triples use DELETE WHERE patterns
    materialize_delete_data: list[tuple] = []
    materialize_deletes: list[tuple] = []
    for idx, (s, p, o) in enumerate(all_triples):
        if isinstance(s, BNode) or isinstance(o, BNode):
            s_pat = Variable(f"del_s_{idx}") if isinstance(s, BNode) else s
            o_pat = Variable(f"del_o_{idx}") if isinstance(o, BNode) else o
            materialize_deletes.append((s_pat, p, o_pat))
        else:
            materialize_delete_data.append((s, p, o))

    affected_iris: list[str] = [params.iri]
    for s, _p, _o in all_triples:
        if isinstance(s, URIRef):
            s_str = str(s)
            if s_str not in affected_iris:
                affected_iris.append(s_str)

    return Operation(
        operation_type="object.delete",
        affected_iris=affected_iris,
        description=f"Deleted object: {params.iri}",
        data_triples=all_triples,
        materialize_inserts=[],
        materialize_deletes=materialize_deletes,
        materialize_delete_data=materialize_delete_data,
    )
