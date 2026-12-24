"""A child process for heavy RDF work: SHACL validation and inference.

pyshacl and owlrl are pure Python and CPU-bound. In a thread they compete with
the event loop for the interpreter lock and slow every request until they finish,
so the server hands the work to one long-lived child process instead.

The child imports this module, so keep its imports light: no app services.
"""

import asyncio
import logging
import multiprocessing
import os
import signal
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

from rdflib import Graph, plugin
from rdflib.query import Processor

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


def use_query_cache() -> None:
    """Make rdflib parse each distinct SPARQL query once in this process."""
    plugin.register("sparql", Processor, "app.rdf.sparql_cache", "CachingSPARQLProcessor")


def _exit_with_parent() -> None:
    parent = multiprocessing.parent_process()
    if parent is not None:
        parent.join()
        os._exit(1)


def _init_worker() -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # Requests matter more than background work when the machine has few cores.
    os.nice(10)
    # Otherwise the child would outlive a server that was killed.
    threading.Thread(target=_exit_with_parent, daemon=True).start()
    use_query_cache()


class RdfWorker:
    """Runs functions in one child process, started on first use.

    Functions, arguments and results must be picklable, and the function's module
    should be light to import, because the child imports it.
    """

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

    async def run[T](self, func: Callable[..., T], *args) -> T:
        """Call *func* in the child, replacing the child once if it has died."""
        loop = asyncio.get_running_loop()
        executor = self._get_executor()
        try:
            return await loop.run_in_executor(executor, func, *args)
        except BrokenProcessPool:
            logger.warning("RDF worker process died, starting a new one")
            self._discard(executor)
            return await loop.run_in_executor(self._get_executor(), func, *args)

    def _discard(self, executor: ProcessPoolExecutor) -> None:
        # Another caller may already have replaced the broken executor.
        if self._executor is executor:
            self._executor = None
        executor.shutdown(wait=False, cancel_futures=True)

    def stop(self) -> None:
        """Stop the child process without waiting for work in progress."""
        executor = self._executor
        if executor is None:
            return
        # Python 3.12 has no public way to end a running job, and shutdown()
        # alone would hold up server exit until it finished.
        processes = list((getattr(executor, "_processes", None) or {}).values())
        self._discard(executor)
        for process in processes:
            process.terminate()


async def run_in(worker: RdfWorker | None, func: Callable, *args):
    """Call *func* in the worker, or in a thread when there is none (as in tests)."""
    if worker is not None:
        return await worker.run(func, *args)
    return await asyncio.to_thread(func, *args)
