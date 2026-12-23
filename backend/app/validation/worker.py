"""SHACL validation in its own process.

pyshacl is pure Python and CPU-bound. In a thread it competes with the event
loop for the interpreter lock and slows every request until it finishes, so the
server hands the work to one long-lived child process instead.

The child imports this module, so keep its imports light: no app services.
"""

import asyncio
import logging
import multiprocessing
import os
import signal
import threading
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

import pyshacl
from rdflib import Graph, plugin
from rdflib.query import Processor

from app.validation.report import ValidationReport

logger = logging.getLogger(__name__)

# Turtle documents. Each is parsed on its own, so blank nodes never collide.
TurtleDocs = Sequence[str | bytes]


def parse_turtle(docs: TurtleDocs) -> Graph:
    """Parse Turtle documents into one graph, skipping empty ones."""
    graph = Graph()
    for doc in docs:
        if doc.strip():
            graph.parse(data=doc, format="turtle")
    return graph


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


def use_query_cache() -> None:
    """Make rdflib parse each distinct SPARQL query once in this process."""
    plugin.register("sparql", Processor, "app.validation.sparql_cache", "CachingSPARQLProcessor")


def _exit_with_parent() -> None:
    parent = multiprocessing.parent_process()
    if parent is not None:
        parent.join()
        os._exit(1)


def _init_worker() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # Requests matter more than validation when the machine has few cores.
    os.nice(10)
    # Otherwise the child would outlive a server that was killed.
    threading.Thread(target=_exit_with_parent, daemon=True).start()
    use_query_cache()


class ValidationProcess:
    """Runs :func:`run_validation` in one child process, started on first use."""

    def __init__(self) -> None:
        self._executor: ProcessPoolExecutor | None = None

    def _get_executor(self) -> ProcessPoolExecutor:
        if self._executor is None:
            # spawn, not fork: the server already has threads and open sockets.
            self._executor = ProcessPoolExecutor(
                max_workers=1,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=_init_worker,
            )
        return self._executor

    async def run(
        self,
        data: TurtleDocs,
        shapes: TurtleDocs,
        ontology: TurtleDocs,
        event_iri: str,
        timestamp: str,
    ) -> tuple[ValidationReport, str]:
        """Run a validation, replacing the child once if it has died."""
        args = (data, shapes, ontology, event_iri, timestamp)
        loop = asyncio.get_running_loop()
        executor = self._get_executor()
        try:
            return await loop.run_in_executor(executor, run_validation, *args)
        except BrokenProcessPool:
            logger.warning("Validation process died, starting a new one")
            self._discard(executor)
            return await loop.run_in_executor(self._get_executor(), run_validation, *args)

    def _discard(self, executor: ProcessPoolExecutor) -> None:
        # Another caller may already have replaced the broken executor.
        if self._executor is executor:
            self._executor = None
        executor.shutdown(wait=False, cancel_futures=True)

    def stop(self) -> None:
        """Stop the child process without waiting for a run in progress."""
        executor = self._executor
        if executor is None:
            return
        # Python 3.12 has no public way to end a running job, and shutdown()
        # alone would hold up server exit until it finished.
        processes = list((getattr(executor, "_processes", None) or {}).values())
        self._discard(executor)
        for process in processes:
            process.terminate()
