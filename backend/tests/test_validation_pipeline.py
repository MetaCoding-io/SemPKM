"""Tests for the SHACL validation pipeline fix (M030/S01).

Proves:
1. model_shapes_loader merges shapes + rules graphs from installed models
2. model_shapes_loader handles edge cases (no models, empty rules)
3. ValidationService.validate passes advanced=True to pyshacl
4. SPARQLConstraint rules actually fire for overdue tasks (functional/e2e)
5. pyshacl performance with advanced=True is acceptable
"""

import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pyshacl
import pytest
from rdflib import Graph, Literal, Namespace, URIRef
from rdflib.namespace import RDF, XSD

from app.services.models import model_ontology_loader, model_shapes_loader
from app.services.validation import ValidationService
from app.rdf.namespaces import CURRENT_GRAPH, GIST_GRAPH, INFERRED_GRAPH, USER_TYPES_GRAPH

# Namespaces
BPKM = Namespace("urn:sempkm:model:basic-pkm:")
SH = Namespace("http://www.w3.org/ns/shacl#")
DCTERMS = Namespace("http://purl.org/dc/terms/")

# Paths to real model files
MODEL_DIR = Path(__file__).resolve().parents[2] / "models" / "basic-pkm"
SHAPES_FILE = MODEL_DIR / "shapes" / "basic-pkm.jsonld"
RULES_FILE = MODEL_DIR / "rules" / "basic-pkm.ttl"

# Canned Turtle fragments for unit tests
CANNED_SHAPES_TURTLE = """\
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <http://example.org/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:PersonShape a sh:NodeShape ;
    sh:targetClass ex:Person ;
    sh:property [
        sh:path ex:name ;
        sh:datatype xsd:string ;
        sh:minCount 1 ;
    ] .
"""

CANNED_RULES_TURTLE = """\
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <http://example.org/> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

ex:SomeValidationRule a sh:NodeShape ;
    sh:targetClass ex:Person ;
    sh:severity sh:Warning ;
    rdfs:label "Test rule" .
"""


# ── model_shapes_loader tests ──────────────────────────────────────


@pytest.mark.asyncio
async def test_loader_merges_shapes_and_rules():
    """model_shapes_loader returns a graph containing triples from both shapes and rules."""
    client = AsyncMock()

    # query() returns one installed model
    client.query.return_value = {
        "results": {
            "bindings": [{"modelId": {"value": "basic-pkm"}}]
        }
    }

    # construct() returns shapes on first call, rules on second call
    client.construct.side_effect = [CANNED_SHAPES_TURTLE, CANNED_RULES_TURTLE]

    graph = await model_shapes_loader(client)

    # Graph should contain triples from both shapes and rules
    assert len(graph) > 0

    # Check for shapes content (ex:PersonShape)
    EX = Namespace("http://example.org/")
    person_shape_triples = list(graph.triples((EX.PersonShape, RDF.type, SH.NodeShape)))
    assert len(person_shape_triples) == 1, "Shapes graph triples missing"

    # Check for rules content (ex:SomeValidationRule)
    rule_triples = list(graph.triples((EX.SomeValidationRule, RDF.type, SH.NodeShape)))
    assert len(rule_triples) == 1, "Rules graph triples missing"


@pytest.mark.asyncio
async def test_loader_no_models_returns_empty_graph():
    """model_shapes_loader returns an empty graph when no models are installed."""
    client = AsyncMock()

    # query() returns empty bindings
    client.query.return_value = {
        "results": {
            "bindings": []
        }
    }

    graph = await model_shapes_loader(client)

    assert len(graph) == 0


@pytest.mark.asyncio
async def test_loader_empty_rules_returns_shapes_only():
    """model_shapes_loader handles empty rules graph gracefully, returning shapes only."""
    client = AsyncMock()

    # query() returns one installed model
    client.query.return_value = {
        "results": {
            "bindings": [{"modelId": {"value": "basic-pkm"}}]
        }
    }

    # construct() returns shapes on first call, empty string for rules
    client.construct.side_effect = [CANNED_SHAPES_TURTLE, ""]

    graph = await model_shapes_loader(client)

    # Graph should contain shapes triples only
    assert len(graph) > 0

    EX = Namespace("http://example.org/")
    person_shape_triples = list(graph.triples((EX.PersonShape, RDF.type, SH.NodeShape)))
    assert len(person_shape_triples) == 1, "Shapes triples should be present"

    # Rules triples should NOT be present
    rule_triples = list(graph.triples((EX.SomeValidationRule, RDF.type, SH.NodeShape)))
    assert len(rule_triples) == 0, "No rules triples expected for empty rules response"


# ── ValidationService.validate tests ───────────────────────────────


@pytest.mark.asyncio
async def test_validate_passes_advanced_true_to_pyshacl():
    """ValidationService.validate passes advanced=True, allow_infos=True, allow_warnings=True to pyshacl."""
    # Mock triplestore client
    client = AsyncMock()
    client.construct.return_value = ""  # empty data graph
    client.query.return_value = {"results": {"bindings": []}}
    client.update.return_value = None

    # Mock shapes loader returning a non-empty graph
    shapes_graph = Graph()
    shapes_graph.parse(data=CANNED_SHAPES_TURTLE, format="turtle")

    async def mock_shapes_loader():
        return shapes_graph

    service = ValidationService(
        triplestore_client=client,
        shapes_loader=mock_shapes_loader,
    )

    with patch("app.services.validation.pyshacl") as mock_pyshacl_module:
        mock_pyshacl_module.validate.return_value = (True, Graph(), "Conforms")

        await service.validate(
            event_iri="urn:sempkm:event:test-123",
            timestamp="2025-01-01T00:00:00Z",
        )

        # Assert pyshacl.validate was called
        mock_pyshacl_module.validate.assert_called_once()

        # Get the actual call kwargs
        call_args = mock_pyshacl_module.validate.call_args
        kwargs = call_args.kwargs if call_args.kwargs else {}
        # Also check positional/keyword args from the call
        # asyncio.to_thread(pyshacl.validate, data_graph, shacl_graph=..., ...)
        # The call happens inside asyncio.to_thread, so we need to check the
        # patched module's validate was called with the right args
        # Since we patched the module, to_thread calls mock_pyshacl_module.validate(...)

    # Re-do with a direct patch approach that intercepts asyncio.to_thread
    with patch("app.services.validation.asyncio.to_thread") as mock_to_thread:
        mock_to_thread.return_value = (True, Graph(), "Conforms")

        await service.validate(
            event_iri="urn:sempkm:event:test-456",
            timestamp="2025-01-01T00:00:00Z",
        )

        mock_to_thread.assert_called_once()
        call_args = mock_to_thread.call_args

        # asyncio.to_thread(pyshacl.validate, data_graph, shacl_graph=..., ...)
        # Positional: [0]=pyshacl.validate, [1]=data_graph
        # Keyword: shacl_graph, allow_infos, allow_warnings, advanced
        assert call_args.kwargs.get("advanced") is True, "advanced=True must be passed"
        assert call_args.kwargs.get("allow_infos") is True, "allow_infos=True must be passed"
        assert call_args.kwargs.get("allow_warnings") is True, "allow_warnings=True must be passed"
        assert call_args.kwargs.get("shacl_graph") is not None, "shacl_graph must be passed"


# ── Functional test: SPARQLConstraint fires for overdue task ───────


@pytest.mark.skipif(
    not SHAPES_FILE.exists() or not RULES_FILE.exists(),
    reason="Real model files not available",
)
def test_sparql_constraint_fires_for_overdue_task():
    """SPARQLConstraint rules from basic-pkm fire a warning for an overdue task.

    This is the key proof that the pipeline fix works end-to-end:
    shapes + rules loaded together with advanced=True causes pyshacl
    to execute SPARQL-based validation constraints.
    """
    # Load real shapes and rules into a combined graph
    combined = Graph()
    combined.parse(str(SHAPES_FILE), format="json-ld")
    combined.parse(str(RULES_FILE), format="turtle")

    combined_triples = len(combined)
    assert combined_triples > 0, "Combined graph should have triples"

    # Build a small data graph with an overdue task
    data_graph = Graph()
    task_uri = URIRef("urn:sempkm:instance:test-overdue-task")

    data_graph.add((task_uri, RDF.type, BPKM.Task))
    data_graph.add((task_uri, DCTERMS.title, Literal("Test overdue task")))
    data_graph.add((task_uri, BPKM.dueDate, Literal("2020-01-01", datatype=XSD.date)))
    data_graph.add((task_uri, BPKM.taskStatus, Literal("todo")))

    # Run pyshacl with advanced=True and measure performance
    start = time.perf_counter()
    conforms, results_graph, results_text = pyshacl.validate(
        data_graph,
        shacl_graph=combined,
        advanced=True,
        allow_warnings=True,
        allow_infos=True,
    )
    elapsed = time.perf_counter() - start

    print(f"\npyshacl advanced=True execution time: {elapsed:.3f}s")
    print(f"Combined shapes+rules graph: {combined_triples} triples")
    print(f"Conforms: {conforms}")
    print(f"Results text:\n{results_text}")

    # Note: conforms=True is correct because allow_warnings=True means warnings
    # don't cause non-conformance. The important thing is that the warning EXISTS
    # in the results graph — proving that the SPARQLConstraint fired.

    # Parse results graph for the overdue warning
    results_subjects = list(results_graph.subjects(RDF.type, SH.ValidationResult))
    assert len(results_subjects) > 0, "Expected at least one ValidationResult"

    # Find the overdue-related result
    found_overdue_warning = False
    for result_node in results_subjects:
        severity = list(results_graph.objects(result_node, SH.resultSeverity))
        messages = list(results_graph.objects(result_node, SH.resultMessage))

        for msg in messages:
            if "overdue" in str(msg).lower():
                found_overdue_warning = True
                # Verify severity is Warning
                assert any(
                    str(s) == str(SH.Warning) for s in severity
                ), f"Overdue result should have sh:Warning severity, got {severity}"
                break

    assert found_overdue_warning, (
        f"Expected a ValidationResult with 'overdue' in sh:resultMessage.\n"
        f"Found {len(results_subjects)} results but none matched.\n"
        f"Results text:\n{results_text}"
    )

    # Performance assertion: should complete well under 10 seconds
    assert elapsed < 10.0, f"pyshacl took {elapsed:.3f}s — exceeds 10s budget"


@pytest.mark.skipif(
    not SHAPES_FILE.exists() or not RULES_FILE.exists(),
    reason="Real model files not available",
)
def test_non_overdue_task_conforms():
    """A task with a future due date and 'done' status should NOT trigger the overdue warning."""
    combined = Graph()
    combined.parse(str(SHAPES_FILE), format="json-ld")
    combined.parse(str(RULES_FILE), format="turtle")

    data_graph = Graph()
    task_uri = URIRef("urn:sempkm:instance:test-ok-task")

    data_graph.add((task_uri, RDF.type, BPKM.Task))
    data_graph.add((task_uri, DCTERMS.title, Literal("Test done task")))
    data_graph.add((task_uri, BPKM.dueDate, Literal("2020-01-01", datatype=XSD.date)))
    data_graph.add((task_uri, BPKM.taskStatus, Literal("done")))

    conforms, results_graph, results_text = pyshacl.validate(
        data_graph,
        shacl_graph=combined,
        advanced=True,
        allow_warnings=True,
        allow_infos=True,
    )

    # A done task should not trigger the overdue warning
    overdue_found = False
    for result_node in results_graph.subjects(RDF.type, SH.ValidationResult):
        for msg in results_graph.objects(result_node, SH.resultMessage):
            if "overdue" in str(msg).lower():
                overdue_found = True

    assert not overdue_found, (
        f"Done task should NOT trigger overdue warning.\n"
        f"Results text:\n{results_text}"
    )


# ── _store_report() & TriplestoreClient.insert_graph() tests (kbe-415) ──


@pytest.mark.asyncio
async def test_store_report_sends_valid_turtle_to_insert_graph():
    """ValidationService._store_report() serializes non-empty results_graph as valid Turtle
    (including blank nodes and UTF-8 text) and sends it via client.insert_graph()."""
    from rdflib import BNode
    from app.validation.report import ValidationReport

    client = AsyncMock()
    client.insert_graph.return_value = None
    client.update.return_value = None

    service = ValidationService(
        triplestore_client=client,
        shapes_loader=AsyncMock(return_value=Graph()),
    )

    results_graph = Graph()
    report_node = BNode()
    result_node = BNode()
    results_graph.add((report_node, RDF.type, SH.ValidationReport))
    results_graph.add((report_node, SH.conforms, Literal(False)))
    results_graph.add((report_node, SH.result, result_node))
    results_graph.add((result_node, RDF.type, SH.ValidationResult))
    results_graph.add((result_node, SH.focusNode, URIRef("urn:sempkm:instance:note-1")))
    results_graph.add((result_node, SH.resultSeverity, SH.Warning))
    results_graph.add(
        (result_node, SH.resultMessage, Literal("Café note missing tag — 日本語"))
    )

    report = ValidationReport.from_pyshacl(
        event_iri="urn:sempkm:event:11111111-2222-3333-4444-555555555555",
        results_graph=results_graph,
        conforms=False,
        timestamp="2026-11-29T21:15:00+00:00",
    )

    await service._store_report(report, results_graph=results_graph, trigger_source="user_edit")

    client.insert_graph.assert_awaited_once()
    turtle_payload, graph_iri = client.insert_graph.call_args.args
    assert graph_iri == "urn:sempkm:validation:11111111-2222-3333-4444-555555555555"
    assert isinstance(turtle_payload, str)
    assert "Café note missing tag — 日本語" in turtle_payload

    # Confirm serialized payload parses cleanly as Turtle
    reparsed = Graph()
    reparsed.parse(data=turtle_payload, format="turtle")
    assert len(reparsed) == len(results_graph)

    # Confirm summary + structured + pointer updates executed
    assert client.update.await_count == 5


@pytest.mark.asyncio
async def test_store_report_skips_insert_graph_when_results_empty():
    """ValidationService._store_report() skips insert_graph() for synthetic/empty graphs."""
    from app.validation.report import ValidationReport

    client = AsyncMock()
    client.insert_graph.return_value = None
    client.update.return_value = None

    service = ValidationService(
        triplestore_client=client,
        shapes_loader=AsyncMock(return_value=Graph()),
    )

    report = ValidationReport(
        event_iri="urn:sempkm:event:empty-test",
        conforms=True,
        results=[],
        timestamp="2026-11-29T21:15:00+00:00",
    )

    await service._store_report(report, results_graph=None, trigger_source="user_edit")
    client.insert_graph.assert_not_awaited()
    assert client.update.await_count == 5

    client.update.reset_mock()
    await service._store_report(report, results_graph=Graph(), trigger_source="user_edit")
    client.insert_graph.assert_not_awaited()
    assert client.update.await_count == 5


@pytest.mark.asyncio
async def test_triplestore_insert_graph_headers_and_params():
    """TriplestoreClient.insert_graph() POSTs UTF-8 Turtle with Content-Type text/turtle; charset=utf-8."""
    import httpx
    from app.triplestore.client import TriplestoreClient

    tc = TriplestoreClient("http://triplestore:8080/rdf4j-server", "sempkm")
    mock_resp = MagicMock()
    mock_resp.status_code = 204
    mock_resp.raise_for_status = MagicMock()
    tc._client.post = AsyncMock(return_value=mock_resp)

    turtle = '@prefix ex: <http://example.org/> .\nex:s ex:p "café" .\n'
    await tc.insert_graph(turtle, "urn:sempkm:validation:abc")

    tc._client.post.assert_awaited_once()
    call = tc._client.post.call_args
    assert call.args[0] == "http://triplestore:8080/rdf4j-server/repositories/sempkm/statements"
    assert call.kwargs["params"] == {"context": "<urn:sempkm:validation:abc>"}
    assert call.kwargs["headers"] == {"Content-Type": "text/turtle; charset=utf-8"}
    assert call.kwargs["content"] == turtle.encode("utf-8")
    mock_resp.raise_for_status.assert_called_once()

    # Empty/whitespace payload should skip POST
    tc._client.post.reset_mock()
    await tc.insert_graph("   \n", "urn:sempkm:validation:empty")
    tc._client.post.assert_not_awaited()

    # HTTP 415 from server should propagate via raise_for_status
    req = httpx.Request("POST", "http://triplestore:8080/rdf4j-server/repositories/sempkm/statements")
    err_resp = httpx.Response(415, request=req)
    tc._client.post = AsyncMock(return_value=err_resp)
    with pytest.raises(httpx.HTTPStatusError):
        await tc.insert_graph(turtle, "urn:sempkm:validation:err")

    await tc.close()


# ── GH #89 (tour-78): ont_graph + urn:sempkm:inferred validation ───


@pytest.mark.asyncio
async def test_ontology_loader_merges_gist_models_and_user_types():
    """model_ontology_loader constructs from gist, installed model ontology graphs, and user-types."""
    client = AsyncMock()
    client.query.return_value = {
        "results": {"bindings": [{"modelId": {"value": "basic-pkm"}}]}
    }
    client.construct.return_value = """\
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix bpkm: <urn:sempkm:model:basic-pkm:> .
@prefix gist: <https://w3id.org/semanticarts/ns/ontology/gist/> .

bpkm:Note rdfs:subClassOf gist:FormattedContent .
"""

    ont_graph = await model_ontology_loader(client)

    construct_sparql = client.construct.call_args.args[0]
    assert f"FROM <{GIST_GRAPH}>" in construct_sparql
    assert "FROM <urn:sempkm:model:basic-pkm:ontology>" in construct_sparql
    assert f"FROM <{USER_TYPES_GRAPH}>" in construct_sparql

    GIST = Namespace("https://w3id.org/semanticarts/ns/ontology/gist/")
    from rdflib.namespace import RDFS

    assert (BPKM.Note, RDFS.subClassOf, GIST.FormattedContent) in ont_graph


@pytest.mark.asyncio
async def test_validate_constructs_from_current_and_inferred_graphs():
    """ValidationService.validate() CONSTRUCTs from both CURRENT_GRAPH and INFERRED_GRAPH."""
    shapes_turtle = """\
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <http://example.org/> .

ex:AuthorShape a sh:NodeShape ;
    sh:targetClass ex:Author ;
    sh:property [
        sh:path ex:authored ;
        sh:minCount 1 ;
    ] .
"""
    # Simulate combined CURRENT + INFERRED data where ex:authored came from urn:sempkm:inferred
    combined_data_turtle = """\
@prefix ex: <http://example.org/> .
ex:alice a ex:Author ;
    ex:authored ex:note1 .
"""
    client = AsyncMock()
    client.construct.return_value = combined_data_turtle
    client.insert_graph.return_value = None
    client.update.return_value = None

    shapes_graph = Graph()
    shapes_graph.parse(data=shapes_turtle, format="turtle")

    service = ValidationService(
        triplestore_client=client,
        shapes_loader=AsyncMock(return_value=shapes_graph),
    )

    report = await service.validate(
        event_iri="urn:sempkm:event:inferred-test",
        timestamp="2026-11-30T00:00:00Z",
    )

    construct_sparql = client.construct.call_args.args[0]
    assert f"FROM <{CURRENT_GRAPH}>" in construct_sparql
    assert f"FROM <{INFERRED_GRAPH}>" in construct_sparql
    assert report.conforms is True
    assert report.results == []


@pytest.mark.asyncio
async def test_validate_with_ont_graph_passes_sh_class_superclass_constraint():
    """ValidationService passes ont_graph so sh:class superclass constraints validate accurately."""
    shapes_turtle = """\
@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <http://example.org/> .
@prefix gist: <https://w3id.org/semanticarts/ns/ontology/gist/> .

ex:ContainerShape a sh:NodeShape ;
    sh:targetClass ex:Container ;
    sh:property [
        sh:path ex:content ;
        sh:class gist:FormattedContent ;
    ] .
"""
    data_turtle = """\
@prefix ex: <http://example.org/> .
@prefix bpkm: <urn:sempkm:model:basic-pkm:> .

ex:container1 a ex:Container ;
    ex:content ex:note1 .
ex:note1 a bpkm:Note .
"""
    ont_turtle = """\
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix bpkm: <urn:sempkm:model:basic-pkm:> .
@prefix gist: <https://w3id.org/semanticarts/ns/ontology/gist/> .

bpkm:Note rdfs:subClassOf gist:FormattedContent .
"""
    shapes_graph = Graph()
    shapes_graph.parse(data=shapes_turtle, format="turtle")
    ont_graph = Graph()
    ont_graph.parse(data=ont_turtle, format="turtle")

    # Without ont_graph, bpkm:Note does not satisfy sh:class gist:FormattedContent
    client_no_ont = AsyncMock()
    client_no_ont.construct.return_value = data_turtle
    client_no_ont.insert_graph.return_value = None
    client_no_ont.update.return_value = None
    svc_no_ont = ValidationService(
        triplestore_client=client_no_ont,
        shapes_loader=AsyncMock(return_value=shapes_graph),
    )
    report_no_ont = await svc_no_ont.validate(
        event_iri="urn:sempkm:event:no-ont",
        timestamp="2026-11-30T00:00:00Z",
    )
    assert report_no_ont.conforms is False
    assert len(report_no_ont.results) == 1
    assert report_no_ont.results[0].severity == "Violation"

    # With ont_graph, pyshacl walks rdfs:subClassOf and conforms=True
    client_with_ont = AsyncMock()
    client_with_ont.construct.return_value = data_turtle
    client_with_ont.insert_graph.return_value = None
    client_with_ont.update.return_value = None
    svc_with_ont = ValidationService(
        triplestore_client=client_with_ont,
        shapes_loader=AsyncMock(return_value=shapes_graph),
        ontology_loader=AsyncMock(return_value=ont_graph),
    )
    report_with_ont = await svc_with_ont.validate(
        event_iri="urn:sempkm:event:with-ont",
        timestamp="2026-11-30T00:00:00Z",
    )
    assert report_with_ont.conforms is True
    assert report_with_ont.results == []


@pytest.mark.asyncio
async def test_validate_caches_ontology_graph_and_invalidate_clears_it():
    """ValidationService caches ont_graph across runs and clears it on invalidate_cache()."""
    shapes_graph = Graph()
    shapes_graph.parse(data=CANNED_SHAPES_TURTLE, format="turtle")
    ont_graph = Graph()
    ont_graph.parse(
        data="@prefix ex: <http://example.org/> . @prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> . ex:Sub rdfs:subClassOf ex:Super .",
        format="turtle",
    )

    ont_loader = AsyncMock(return_value=ont_graph)
    client = AsyncMock()
    client.construct.return_value = ""
    client.insert_graph.return_value = None
    client.update.return_value = None

    service = ValidationService(
        triplestore_client=client,
        shapes_loader=AsyncMock(return_value=shapes_graph),
        ontology_loader=ont_loader,
        cache_ttl=600,
    )

    await service.validate(event_iri="urn:sempkm:event:1", timestamp="2026-11-30T00:00:00Z")
    await service.validate(event_iri="urn:sempkm:event:2", timestamp="2026-11-30T00:00:01Z")
    assert ont_loader.await_count == 1

    service.invalidate_cache()
    await service.validate(event_iri="urn:sempkm:event:3", timestamp="2026-11-30T00:00:02Z")
    assert ont_loader.await_count == 2

