"""SHACL validation service orchestrating data fetch, validation, and report storage.

Fetches the current state graph from the triplestore via SPARQL CONSTRUCT,
runs pyshacl.validate() against loaded SHACL shapes, parses the results
into a ValidationReport, and stores the report as named graphs.
"""

import asyncio
import logging
import uuid
from typing import Awaitable, Callable, Optional

import pyshacl
from cachetools import TTLCache
from rdflib import BNode, Graph, URIRef, Literal
from rdflib.namespace import XSD

from app.triplestore.client import TriplestoreClient
from app.validation.report import ValidationReport, ValidationReportSummary
from app.rdf.namespaces import CURRENT_GRAPH, INFERRED_GRAPH, VALIDATIONS_GRAPH

logger = logging.getLogger(__name__)

# Named graph for validation report summaries


async def empty_shapes_loader() -> Graph:
    """Default shapes loader returning an empty graph.

    Used until Phase 3 provides real SHACL shapes from Mental Models.
    An empty shapes graph means no constraints to validate against,
    so validation always conforms.
    """
    return Graph()


class ValidationService:
    """Orchestrates SHACL validation: fetch data, validate, store reports.

    Takes a triplestore client for data access, a shapes loader callable
    that returns an rdflib Graph of SHACL shapes, and an optional ontology
    loader callable returning the merged ontology graph (cached with a TTL
    for ``ont_graph`` superclass traversal in pyshacl).
    """

    def __init__(
        self,
        triplestore_client: TriplestoreClient,
        shapes_loader: Callable[[], Awaitable[Graph]],
        ontology_loader: Optional[Callable[[], Awaitable[Graph]]] = None,
        cache_ttl: int = 600,
    ) -> None:
        self._client = triplestore_client
        self._shapes_loader = shapes_loader
        self._ontology_loader = ontology_loader
        self._ontology_cache: TTLCache[str, Graph] = TTLCache(maxsize=1, ttl=cache_ttl)

    def invalidate_cache(self) -> None:
        """Clear the cached merged ontology graph."""
        self._ontology_cache.clear()

    async def _get_ontology_graph(self) -> Optional[Graph]:
        """Return the cached merged ontology graph, loading on miss."""
        if self._ontology_loader is None:
            return None
        cached = self._ontology_cache.get("ontology")
        if cached is not None:
            return cached
        graph = await self._ontology_loader()
        self._ontology_cache["ontology"] = graph
        return graph

    async def validate(
        self, event_iri: str, timestamp: str, trigger_source: str = "user_edit"
    ) -> ValidationReport:
        """Run full SHACL validation of current + inferred state against shapes.

        1. Fetch current and inferred state graphs via SPARQL CONSTRUCT
        2. Load shapes graph (and cached ontology graph if configured)
        3. Run pyshacl.validate() in thread (CPU-bound)
        4. Parse results into ValidationReport
        5. Store report as named graphs in triplestore

        Args:
            event_iri: The event IRI that triggered this validation.
            timestamp: ISO 8601 timestamp for the report.
            trigger_source: What triggered this run (user_edit, inference, manual).

        Returns:
            Parsed ValidationReport with results and summary.
        """
        # 1. Fetch current + inferred state graphs
        turtle_bytes = await self._client.construct(
            f"CONSTRUCT {{ ?s ?p ?o }} FROM <{CURRENT_GRAPH}> FROM <{INFERRED_GRAPH}> WHERE {{ ?s ?p ?o }}"
        )
        data_graph = Graph()
        if turtle_bytes.strip():
            data_graph.parse(data=turtle_bytes, format="turtle")

        # 2. Load shapes
        shapes_graph = await self._shapes_loader()

        # If no shapes installed, return synthetic conforms=True report
        if len(shapes_graph) == 0:
            logger.info(
                "No SHACL shapes loaded, returning synthetic conforms=True for %s",
                event_iri,
            )
            report = ValidationReport(
                event_iri=event_iri,
                conforms=True,
                results=[],
                timestamp=timestamp,
            )
            # Store the synthetic report
            await self._store_report(report, results_graph=None, trigger_source=trigger_source)
            return report

        # 3. Load cached ontology graph (if configured) and run pyshacl in thread
        ont_graph = await self._get_ontology_graph()
        validate_kwargs: dict = {
            "shacl_graph": shapes_graph,
            "allow_infos": True,
            "allow_warnings": True,
            "advanced": True,
        }
        if ont_graph is not None and len(ont_graph) > 0:
            validate_kwargs["ont_graph"] = ont_graph

        conforms, results_graph, _results_text = await asyncio.to_thread(
            pyshacl.validate,
            data_graph,
            **validate_kwargs,
        )

        # 4. Parse results
        report = ValidationReport.from_pyshacl(
            event_iri=event_iri,
            results_graph=results_graph,
            conforms=conforms,
            timestamp=timestamp,
        )

        # 5. Store report
        await self._store_report(report, results_graph=results_graph, trigger_source=trigger_source)

        return report

    async def _store_report(
        self,
        report: ValidationReport,
        results_graph: Optional[Graph],
        trigger_source: str = "user_edit",
    ) -> None:
        """Store validation report as named graphs in the triplestore.

        Stores the full pyshacl results_graph (if any) into a named graph
        keyed by the report IRI, inserts summary triples into the shared
        validations graph, and stores structured result triples in a
        per-run named graph for queryable access.

        Args:
            report: The parsed ValidationReport.
            results_graph: The raw pyshacl results graph (None for synthetic reports).
            trigger_source: What triggered this run (user_edit, inference, manual).
        """
        report_iri = report.report_iri

        # Store full report graph if available
        if results_graph and len(results_graph) > 0:
            # Use Graph Store protocol (Turtle POST) to avoid SPARQL INSERT DATA
            # issues with blank node identifiers in N-Triples format
            report_turtle = results_graph.serialize(format="turtle")
            await self._client.insert_graph(report_turtle, report_iri)

        # Store summary triples in the shared validations graph
        summary_triples = report.to_summary_triples()
        if summary_triples:
            triple_lines = []
            for s, p, o in summary_triples:
                triple_lines.append(f"  {_rdf_term_to_sparql(s)} {_rdf_term_to_sparql(p)} {_rdf_term_to_sparql(o)} .")
            triples_str = "\n".join(triple_lines)
            await self._client.update(
                f"INSERT DATA {{ GRAPH <{VALIDATIONS_GRAPH}> {{\n{triples_str}\n}} }}"
            )

        # Store structured result triples in a per-run named graph
        run_iri = f"urn:sempkm:lint-run:{uuid.uuid4()}"
        structured_triples = report.to_structured_triples(
            run_iri, trigger_source=trigger_source
        )
        if structured_triples:
            triple_lines = []
            for s, p, o in structured_triples:
                triple_lines.append(
                    f"  {_rdf_term_to_sparql(s)} {_rdf_term_to_sparql(p)} {_rdf_term_to_sparql(o)} ."
                )
            triples_str = "\n".join(triple_lines)
            await self._client.update(
                f"INSERT DATA {{ GRAPH <{run_iri}> {{\n{triples_str}\n}} }}"
            )

        # Update latest run pointer in validations graph
        # First get current latest to make it the previous
        await self._client.update(
            f"""DELETE {{ GRAPH <{VALIDATIONS_GRAPH}> {{
              <urn:sempkm:lint-latest> <urn:sempkm:previousRun> ?oldPrev .
            }} }}
            WHERE {{ GRAPH <{VALIDATIONS_GRAPH}> {{
              <urn:sempkm:lint-latest> <urn:sempkm:previousRun> ?oldPrev .
            }} }}"""
        )
        # Move current latest to previous, then set new latest
        await self._client.update(
            f"""DELETE {{ GRAPH <{VALIDATIONS_GRAPH}> {{
              <urn:sempkm:lint-latest> <urn:sempkm:latestRun> ?old .
            }} }}
            INSERT {{ GRAPH <{VALIDATIONS_GRAPH}> {{
              <urn:sempkm:lint-latest> <urn:sempkm:previousRun> ?old .
            }} }}
            WHERE {{ GRAPH <{VALIDATIONS_GRAPH}> {{
              <urn:sempkm:lint-latest> <urn:sempkm:latestRun> ?old .
            }} }}"""
        )
        await self._client.update(
            f"""INSERT DATA {{ GRAPH <{VALIDATIONS_GRAPH}> {{
              <urn:sempkm:lint-latest> <urn:sempkm:latestRun> <{run_iri}> .
            }} }}"""
        )

    async def get_latest_summary(self) -> Optional[ValidationReportSummary]:
        """Query the triplestore for the most recent validation report summary.

        Returns:
            The latest ValidationReportSummary, or None if no reports exist.
        """
        query = """
        SELECT ?report ?event ?conforms ?violations ?warnings ?infos ?ts
        WHERE {
          GRAPH <urn:sempkm:validations> {
            ?report a <urn:sempkm:ValidationReport> ;
                    <urn:sempkm:forEvent> ?event ;
                    <urn:sempkm:conforms> ?conforms ;
                    <urn:sempkm:violationCount> ?violations ;
                    <urn:sempkm:warningCount> ?warnings ;
                    <urn:sempkm:infoCount> ?infos ;
                    <http://www.w3.org/ns/prov#startedAtTime> ?ts .
          }
        }
        ORDER BY DESC(?ts) LIMIT 1
        """
        result = await self._client.query(query)
        bindings = result.get("results", {}).get("bindings", [])
        if not bindings:
            return None

        row = bindings[0]
        return ValidationReportSummary(
            report_iri=row["report"]["value"],
            event_iri=row["event"]["value"],
            conforms=row["conforms"]["value"].lower() == "true",
            violation_count=int(row["violations"]["value"]),
            warning_count=int(row["warnings"]["value"]),
            info_count=int(row["infos"]["value"]),
            timestamp=row["ts"]["value"],
        )

    async def get_report_by_event(
        self, event_iri: str
    ) -> Optional[ValidationReportSummary]:
        """Query the triplestore for a validation report by event IRI.

        Args:
            event_iri: The event IRI to find a report for.

        Returns:
            ValidationReportSummary for the event, or None if not found.
        """
        query = f"""
        SELECT ?report ?conforms ?violations ?warnings ?infos ?ts
        WHERE {{
          GRAPH <urn:sempkm:validations> {{
            ?report a <urn:sempkm:ValidationReport> ;
                    <urn:sempkm:forEvent> <{event_iri}> ;
                    <urn:sempkm:conforms> ?conforms ;
                    <urn:sempkm:violationCount> ?violations ;
                    <urn:sempkm:warningCount> ?warnings ;
                    <urn:sempkm:infoCount> ?infos ;
                    <http://www.w3.org/ns/prov#startedAtTime> ?ts .
          }}
        }}
        LIMIT 1
        """
        result = await self._client.query(query)
        bindings = result.get("results", {}).get("bindings", [])
        if not bindings:
            return None

        row = bindings[0]
        return ValidationReportSummary(
            report_iri=row["report"]["value"],
            event_iri=event_iri,
            conforms=row["conforms"]["value"].lower() == "true",
            violation_count=int(row["violations"]["value"]),
            warning_count=int(row["warnings"]["value"]),
            info_count=int(row["infos"]["value"]),
            timestamp=row["ts"]["value"],
        )


def _rdf_term_to_sparql(term) -> str:
    """Serialize an rdflib term to SPARQL syntax."""
    if isinstance(term, URIRef):
        return f"<{term}>"
    elif isinstance(term, BNode):
        return f"_:{term}"
    elif isinstance(term, Literal):
        escaped = (
            str(term)
            .replace("\\", "\\\\")
            .replace('"', '\\"')
            .replace("\n", "\\n")
            .replace("\r", "\\r")
            .replace("\t", "\\t")
        )
        if term.language:
            return f'"{escaped}"@{term.language}'
        elif term.datatype:
            return f'"{escaped}"^^<{term.datatype}>'
        else:
            return f'"{escaped}"'
    else:
        return f"<{term}>"


