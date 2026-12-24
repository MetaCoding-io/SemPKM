"""One SHACL validation run. Executed in the RDF worker process, so imports stay light."""

import pyshacl

from app.rdf.worker import TurtleDocs, parse_turtle
from app.validation.report import ValidationReport


def run_validation(
    data: TurtleDocs,
    shapes: TurtleDocs,
    ontology: TurtleDocs,
    event_iri: str,
    timestamp: str,
) -> tuple[ValidationReport, str]:
    """Validate data against shapes.

    Returns the parsed report and the raw pyshacl results graph as Turtle. With
    no shapes there is nothing to check: the report conforms and the Turtle is
    empty.
    """
    shapes_graph = parse_turtle(shapes)
    if len(shapes_graph) == 0:
        return ValidationReport(event_iri=event_iri, conforms=True, timestamp=timestamp), ""

    ontology_graph = parse_turtle(ontology)
    conforms, results_graph, _text = pyshacl.validate(
        parse_turtle(data),
        shacl_graph=shapes_graph,
        ont_graph=ontology_graph if len(ontology_graph) > 0 else None,
        advanced=True,
        allow_infos=True,
        allow_warnings=True,
    )
    report = ValidationReport.from_pyshacl(
        event_iri=event_iri,
        results_graph=results_graph,
        conforms=conforms,
        timestamp=timestamp,
    )
    turtle = results_graph.serialize(format="turtle") if len(results_graph) > 0 else ""
    return report, turtle
