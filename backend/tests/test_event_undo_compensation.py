"""Unit tests for EventQueryService.build_compensation() on object.create undo."""

from unittest.mock import MagicMock

import pytest
from rdflib import URIRef, Variable

from app.events.query import EventDetail, EventQueryService, EventSummary
from app.events.store import _build_delete_where_sparql


@pytest.mark.asyncio
async def test_object_create_undo_uses_variable_wildcards_for_typed_literals():
    """object.create compensation uses Variable wildcards per unique (s, p)
    so typed literals (e.g. xsd:dateTime on dcterms:created/modified) are
    deleted even though EventDetail.data_triples stores lexical strings only.
    """
    client = MagicMock()
    svc = EventQueryService(client)

    subject = "https://example.org/data/Note/test-undo-1"
    detail = EventDetail(
        summary=EventSummary(
            event_iri="urn:sempkm:event:test-1",
            timestamp="2026-01-01T00:00:00Z",
            operation_type="object.create",
            affected_iris=[subject],
        ),
        data_triples=[
            (subject, "http://www.w3.org/1999/02/22-rdf-syntax-ns#type", "urn:sempkm:model:basic-pkm:Note"),
            (subject, "http://purl.org/dc/terms/title", "Undo Test Note"),
            (subject, "http://purl.org/dc/terms/created", "2026-01-01T00:00:00+00:00"),
            (subject, "http://purl.org/dc/terms/modified", "2026-01-01T00:00:00+00:00"),
            (subject, "urn:sempkm:model:basic-pkm:tags", "tag-a"),
            (subject, "urn:sempkm:model:basic-pkm:tags", "tag-b"),
        ],
        before_values={},
        new_values={},
        body_diff=None,
    )

    comp = await svc.build_compensation("urn:sempkm:event:test-1", detail)
    assert comp is not None
    assert comp.operation_type == "object.create.undo"
    assert comp.affected_iris == [subject]
    # 6 triples -> 5 unique (subject, predicate) pairs (tags deduplicated)
    assert len(comp.materialize_deletes) == 5

    predicates = set()
    for s, p, o in comp.materialize_deletes:
        assert s == URIRef(subject)
        assert isinstance(p, URIRef)
        assert isinstance(o, Variable)
        predicates.add(str(p))

    assert "http://purl.org/dc/terms/created" in predicates
    assert "http://purl.org/dc/terms/modified" in predicates
    assert "urn:sempkm:model:basic-pkm:tags" in predicates

    # Verify serialized SPARQL uses ?undo_* wildcard variable
    sparql = _build_delete_where_sparql(
        URIRef("urn:sempkm:current"), [comp.materialize_deletes[0]]
    )
    assert "DELETE WHERE" in sparql
    assert "?undo_0" in sparql
