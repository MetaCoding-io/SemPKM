"""SHACL validation in a separate process, with each rule query parsed once."""

import asyncio
import os
import subprocess
import sys
import time
from functools import lru_cache
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from rdflib import Graph, URIRef, Variable, plugin
from rdflib.compare import isomorphic
from rdflib.namespace import RDF, SH
from rdflib.query import Processor

from app.rdf.worker import RdfWorker, parse_turtle, use_query_cache
from app.services.validation import ValidationService
from app.validation.queue import AsyncValidationQueue
from app.validation.report import ValidationReport
from app.validation.run import run_validation

BACKEND = Path(__file__).resolve().parents[1]
MODELS = BACKEND.parent / "models"
MODEL_NAMES = sorted(p.parent.name for p in MODELS.glob("*/manifest.yaml"))
EVENT = "urn:sempkm:event:11111111-2222-3333-4444-555555555555"
AT = "2026-12-23T00:00:00Z"

SHAPES = """
@prefix sh: <http://www.w3.org/ns/shacl#> . @prefix ex: <http://example.org/> .
ex:S a sh:NodeShape ; sh:targetClass ex:Person ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .
"""
DATA = "@prefix ex: <http://example.org/> . ex:bob a ex:Person . ex:amy a ex:Person ; ex:name 'Amy' ."


@lru_cache
def _turtle(model: str, *folders: str) -> str:
    graph = Graph()
    for folder in folders:
        for path in sorted((MODELS / model / folder).glob("*")):
            fmt = {".jsonld": "json-ld", ".ttl": "turtle"}.get(path.suffix)
            if fmt:
                graph.parse(str(path), format=fmt)
    return graph.serialize(format="turtle")


def _inputs(*names: str):
    """The models' seed data plus an empty instance of every class a rule targets."""
    shapes = [_turtle(n, "shapes", "rules") for n in names]
    empty = Graph()
    for i, cls in enumerate(sorted(set(parse_turtle(shapes).objects(None, SH.targetClass)))):
        empty.add((URIRef(f"urn:test:empty-{i}"), RDF.type, cls))
    return (
        [*(_turtle(n, "seed") for n in names), empty.serialize(format="turtle")],
        shapes,
        [_turtle(n, "ontology") for n in names],
    )


@pytest.fixture
def query_cache():
    use_query_cache()
    yield
    plugin.register("sparql", Processor, "rdflib.plugins.sparql.processor", "SPARQLProcessor")


@pytest.mark.parametrize("model", MODEL_NAMES)
def test_cached_queries_give_the_same_report(model, request):
    """For every shipped model, parsing each query once changes nothing in the report."""
    inputs = _inputs(model)
    plain, plain_turtle = run_validation(*inputs, EVENT, AT)
    request.getfixturevalue("query_cache")
    cached, cached_turtle = run_validation(*inputs, EVENT, AT)

    assert plain.results, "the empty instances should break at least one rule"
    assert cached.conforms == plain.conforms
    assert cached.summary() == plain.summary()
    assert isomorphic(Graph().parse(data=cached_turtle), Graph().parse(data=plain_turtle))


@pytest.fixture
def process():
    proc = RdfWorker()
    yield proc
    proc.stop()


def _pid(proc: RdfWorker) -> int:
    (pid,) = proc._executor._processes
    return pid


async def _wait_gone(pid: int, timeout: float = 5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] == "Z":
                return True
        except FileNotFoundError:
            return True
        await asyncio.sleep(0.05)
    return False


@pytest.mark.asyncio
async def test_process_reports_the_same_as_running_inline(process):
    report, turtle = await process.run(run_validation, [DATA], [SHAPES], [], EVENT, AT)
    inline, inline_turtle = run_validation([DATA], [SHAPES], [], EVENT, AT)

    assert [r.focus_node for r in report.results] == ["http://example.org/bob"]
    assert report.summary() == inline.summary()
    assert isomorphic(Graph().parse(data=turtle), Graph().parse(data=inline_turtle))
    assert _pid(process) != os.getpid()


@pytest.mark.asyncio
async def test_validation_uses_almost_no_time_in_the_server(process):
    """The server must stay free while validation runs."""
    inputs = _inputs("ppv", "basic-pkm")
    await process.run(run_validation, [DATA], [SHAPES], [], EVENT, AT)  # start the child first

    cpu, wall = time.process_time(), time.monotonic()
    await process.run(run_validation, *inputs, EVENT, AT)
    cpu, wall = time.process_time() - cpu, time.monotonic() - wall

    assert wall > 0.3, "too quick to tell"
    assert cpu < wall * 0.25


@pytest.mark.asyncio
async def test_a_dead_child_is_replaced(process):
    await process.run(run_validation, [DATA], [SHAPES], [], EVENT, AT)
    first = _pid(process)
    os.kill(first, 9)
    assert await _wait_gone(first)

    report, _ = await process.run(run_validation, [DATA], [SHAPES], [], EVENT, AT)
    assert len(report.results) == 1
    assert _pid(process) != first


@pytest.mark.asyncio
async def test_stop_does_not_wait_for_a_running_validation(process):
    await process.run(run_validation, [DATA], [SHAPES], [], EVENT, AT)
    pid = _pid(process)
    running = asyncio.create_task(process.run(run_validation, *_inputs("ppv", "basic-pkm"), EVENT, AT))
    await asyncio.sleep(0.1)
    running.cancel()

    process.stop()
    assert await _wait_gone(pid, timeout=2)
    await asyncio.gather(running, return_exceptions=True)


@pytest.mark.asyncio
async def test_child_exits_when_the_server_is_killed(tmp_path):
    script = tmp_path / "server.py"
    script.write_text(
        "import asyncio, os\n"
        "from app.rdf.worker import RdfWorker\n"
        "async def main():\n"
        "    p = RdfWorker()\n"
        "    await p.run(os.getpid)\n"
        "    print(*p._executor._processes, flush=True)\n"
        "    os.kill(os.getpid(), 9)\n"
        "if __name__ == '__main__':\n"
        "    asyncio.run(main())\n"
    )
    out = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, str(script)],
        stdout=subprocess.PIPE,
        env={**os.environ, "PYTHONPATH": str(BACKEND)},
        timeout=30,
    )
    assert await _wait_gone(int(out.stdout))


@pytest.mark.asyncio
async def test_service_sends_raw_turtle_to_the_process():
    """Data and shapes are not parsed in the server, and empty shapes still store a report."""
    process = MagicMock()
    process.run = AsyncMock(side_effect=lambda func, *args: func(*args))
    client = AsyncMock()
    client.construct.return_value = DATA.encode()
    service = ValidationService(client, AsyncMock(return_value=[SHAPES.encode()]), worker=process)

    report = await service.validate(EVENT, AT)

    _, data, shapes, ontology, *_ = process.run.call_args.args
    assert (data, shapes, ontology) == ([DATA.encode()], [SHAPES.encode()], [])
    assert len(report.results) == 1
    client.insert_graph.assert_awaited_once()

    client.insert_graph.reset_mock()
    client.update.reset_mock()
    empty = ValidationService(client, AsyncMock(return_value=[]), worker=process)
    assert (await empty.validate(EVENT, AT)).conforms is True
    client.insert_graph.assert_not_awaited()
    assert client.update.await_count > 0


@pytest.mark.asyncio
async def test_queue_passes_on_what_triggered_the_run():
    service = MagicMock()
    service.validate = AsyncMock(return_value=ValidationReport(event_iri=EVENT, conforms=True))
    queue = AsyncValidationQueue(service)
    await queue.start()
    await queue.enqueue(EVENT, AT, trigger_source="inference")
    await asyncio.wait_for(queue._queue.join(), 5)
    await queue.stop()
    assert service.validate.call_args.kwargs["trigger_source"] == "inference"


@pytest.mark.asyncio
async def test_a_burst_of_changes_is_one_run_after_inference():
    """Store notifications come from any thread; writers enqueue the same event again."""
    calls = []

    async def refresh(subjects):
        calls.append(subjects)
        raise RuntimeError("inference must not stop validation")

    async def validate(event_iri, timestamp, trigger_source):
        calls.append(event_iri)
        return ValidationReport(event_iri=event_iri, conforms=True)

    queue = AsyncValidationQueue(
        MagicMock(validate=validate), refresh_inferences=refresh, settle_seconds=0.2
    )
    queue.notify("urn:e:early", AT)  # before start: ignored
    await queue.start()
    queue.notify("urn:e:1", AT, frozenset({"urn:a"}))
    queue.notify("urn:e:2", AT, frozenset({"urn:b"}))
    await queue.enqueue("urn:e:2", AT)  # must not replace the notice, which knows more
    await asyncio.sleep(0.05)
    await asyncio.wait_for(queue._queue.join(), 5)
    await queue.enqueue("urn:e:2", AT)
    assert queue._changes.empty()
    await asyncio.to_thread(queue.models_changed)
    await asyncio.sleep(0.05)
    await asyncio.wait_for(queue._queue.join(), 5)
    await queue.stop()

    assert calls[:3] == [{"urn:a", "urn:b"}, "urn:e:2", None]
    assert len(calls) == 4 and calls[3].startswith("urn:sempkm:model-change:")


@pytest.mark.asyncio
async def test_event_store_reports_commits_that_change_current_data():
    from app.events.store import EventStore, Operation, on_change

    client = AsyncMock()
    client.query.return_value = {"results": {"bindings": []}}
    store, seen = EventStore(client), []
    triple = (URIRef("urn:t:a"), RDF.type, URIRef("urn:t:B"))

    def op(**kwargs):
        return Operation(operation_type="t", affected_iris=["urn:t:a"], description="", data_triples=[],
                         **{"materialize_inserts": [], "materialize_deletes": [], **kwargs})

    on_change(lambda event, at, subjects: seen.append((event, subjects)))
    try:
        done = await store.commit([op(materialize_inserts=[triple])])
        bulk = await store.commit_bulk([op(materialize_delete_data=[triple])])
        anyone = await store.commit([op(materialize_deletes=[(Variable("s"), RDF.type, triple[2])])])
        await store.commit([op()])  # only a log entry
        await store.commit([op(materialize_inserts=[triple])], target_graph="urn:sempkm:shared:x")
    finally:
        on_change(None)
    assert seen == [
        (str(done.event_iri), {"urn:t:a"}), (str(bulk.event_iri), {"urn:t:a"}), (str(anyone.event_iri), None),
    ]


def test_a_model_change_triggers_a_run():
    """Every model install, upgrade, refresh and removal calls invalidate_cache()."""
    service = ValidationService(AsyncMock(), AsyncMock())
    service.on_invalidate = MagicMock()
    service.invalidate_cache()
    service.on_invalidate.assert_called_once_with()
