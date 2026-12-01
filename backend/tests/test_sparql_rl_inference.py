"""Unit and integration tests for GH #38: Experimental SPARQL-RL Inference Support."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import owlrl
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from rdflib import BNode, Graph, Literal, Namespace, URIRef
from rdflib.namespace import OWL, RDF, RDFS, SH, XSD
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_event_store,
    get_ops_log_service,
    get_triplestore_client,
)
from app.inference.entailments import (
    ENTAILMENT_TYPES,
    MANIFEST_KEY_TO_TYPE,
    classify_entailment,
    filter_by_enabled,
)
from app.inference.models import InferenceTripleState, compute_triple_hash
from app.inference.router import router as inference_router
from app.inference.service import InferenceService
from app.inference.sparql_rl import (
    SPARQL_RL_SUPPORTED_TYPES,
    RdflibDatasetRunner,
    build_rdflib_dataset,
    compile_sparql_rl_rules,
    run_sparql_rl_fixpoint,
)
from app.rdf.namespaces import CURRENT_GRAPH, INFERRED_GRAPH, MODELS_GRAPH

EX = Namespace("http://example.org/ns#")
MODELS_ROOT = Path(__file__).resolve().parents[2] / "models"


class _DatasetBackedTriplestoreClient:
    """In-memory TriplestoreClient-compatible adapter backed by RdflibDatasetRunner."""

    def __init__(
        self,
        data_graph: Graph,
        ontology_graph: Graph,
        rules_graph: Graph | None = None,
        model_id: str = "test-model",
    ) -> None:
        self.dataset = build_rdflib_dataset(data_graph, source_graph=CURRENT_GRAPH)
        ont_g = self.dataset.graph(URIRef(f"urn:sempkm:model:{model_id}:ontology"))
        for t in ontology_graph:
            ont_g.add(t)
        if rules_graph is not None:
            rules_g = self.dataset.graph(URIRef(f"urn:sempkm:model:{model_id}:rules"))
            for t in rules_graph:
                rules_g.add(t)
        reg_g = self.dataset.graph(URIRef(MODELS_GRAPH))
        model_node = URIRef(f"urn:sempkm:model:{model_id}")
        reg_g.add((model_node, RDF.type, URIRef("urn:sempkm:MentalModel")))
        reg_g.add((model_node, URIRef("urn:sempkm:modelId"), Literal(model_id)))

        self._runner = RdflibDatasetRunner(self.dataset)
        self.model_id = model_id
        self.cleared_graphs: list[str] = []

    async def update(self, sparql: str) -> None:
        if sparql.strip().upper().startswith("CLEAR"):
            self.cleared_graphs.append(sparql.strip())
        await self._runner.update(sparql)

    async def query(self, sparql: str) -> dict:
        return await self._runner.query(sparql)

    async def construct(self, sparql: str) -> bytes:
        # Handle multi-FROM CONSTRUCT queries used by InferenceService._load_*
        if "FROM <" in sparql and "WHERE" in sparql:
            import re

            from_iris = re.findall(r"FROM\s+<([^>]+)>", sparql)
            merged = Graph()
            for iri in from_iris:
                for t in self.dataset.graph(URIRef(iri)):
                    merged.add(t)
            if len(merged) == 0:
                return b""
            ttl = merged.serialize(format="turtle")
            return ttl.encode("utf-8") if isinstance(ttl, str) else ttl
        return await self._runner.construct(sparql)


@pytest.fixture
async def async_db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(
        engine, class_=AsyncSession, expire_on_commit=False
    )
    async with session_factory() as session:
        yield session
    await engine.dispose()


def _build_full_test_ontology() -> Graph:
    g = Graph()
    # inverseOf
    g.add((EX.participatesIn, OWL.inverseOf, EX.hasParticipant))
    # SymmetricProperty
    g.add((EX.relatedTo, RDF.type, OWL.SymmetricProperty))
    # subClassOf chain: Intern -> Employee -> Person -> Agent
    g.add((EX.Intern, RDFS.subClassOf, EX.Employee))
    g.add((EX.Employee, RDFS.subClassOf, EX.Person))
    g.add((EX.Person, RDFS.subClassOf, EX.Agent))
    # subPropertyOf: leadsProject -> worksOn -> associatedWith
    g.add((EX.leadsProject, RDFS.subPropertyOf, EX.worksOn))
    g.add((EX.worksOn, RDFS.subPropertyOf, EX.associatedWith))
    # TransitiveProperty
    g.add((EX.broaderThan, RDF.type, OWL.TransitiveProperty))
    # domain / range
    g.add((EX.manages, RDFS.domain, EX.Manager))
    g.add((EX.manages, RDFS.range, EX.Department))
    g.add((EX.statusText, RDFS.domain, EX.Project))
    g.add((EX.statusText, RDFS.range, XSD.string))
    # Blank node unionOf domain (must be safely skipped)
    union_bnode = BNode()
    g.add((EX.taggedWith, RDFS.domain, union_bnode))
    g.add((EX.BlankSub, RDFS.subClassOf, BNode()))
    return g


class TestCompiler:
    """Axiom compilation and filtering rules in compile_sparql_rl_rules."""

    def test_compiles_all_supported_axiom_families_and_skips_bnodes(self):
        ont = _build_full_test_ontology()
        rules = compile_sparql_rl_rules(ont)

        types_present = {r.entailment_type for r in rules}
        assert types_present == set(SPARQL_RL_SUPPORTED_TYPES)

        # owl:inverseOf compiles both directions
        inv_rules = [r for r in rules if r.entailment_type == "owl:inverseOf"]
        assert len(inv_rules) == 2

        # Blank-node domain/subClassOf axioms must not appear
        for r in rules:
            assert "_:" not in r.sparql_update
            assert "FILTER(isIRI(" in r.sparql_update

    def test_respects_enabled_types_filter(self):
        ont = _build_full_test_ontology()
        rules = compile_sparql_rl_rules(
            ont, enabled_types={"owl:inverseOf", "owl:SymmetricProperty"}
        )
        assert {r.entailment_type for r in rules} == {
            "owl:inverseOf",
            "owl:SymmetricProperty",
        }

    def test_skips_self_loops_for_subclass_and_subproperty(self):
        ont = Graph()
        ont.add((EX.ThingA, RDFS.subClassOf, EX.ThingA))
        ont.add((EX.propA, RDFS.subPropertyOf, EX.propA))
        rules = compile_sparql_rl_rules(ont)
        assert rules == []

    def test_rejects_unsafe_graph_iri(self):
        ont = Graph()
        with pytest.raises(ValueError, match="Invalid graph IRI"):
            compile_sparql_rl_rules(ont, source_graph="urn:bad> {")


class TestFixpointEngine:
    """Iterative fixpoint execution, telemetry, BNode filtering, and max-iterations."""

    @pytest.mark.asyncio
    async def test_transitive_chain_converges_and_records_telemetry(self):
        ont = Graph()
        ont.add((EX.broader, RDF.type, OWL.TransitiveProperty))

        data = Graph()
        data.add((EX.c1, EX.broader, EX.c2))
        data.add((EX.c2, EX.broader, EX.c3))
        data.add((EX.c3, EX.broader, EX.c4))

        runner = RdflibDatasetRunner(build_rdflib_dataset(data))
        res = await run_sparql_rl_fixpoint(runner, ont)

        assert res.converged is True
        assert res.hit_max_iterations is False
        assert res.iterations >= 2
        assert res.rules_compiled == 1
        assert len(res.step_telemetry) == res.iterations
        assert res.step_telemetry[-1].triples_added == 0
        assert all(s.duration_ms >= 0 for s in res.step_telemetry)

        inferred = {t for t, _ in res.triples}
        assert (EX.c1, EX.broader, EX.c3) in inferred
        assert (EX.c2, EX.broader, EX.c4) in inferred
        assert (EX.c1, EX.broader, EX.c4) in inferred
        assert res.by_entailment_type == {"owl:TransitiveProperty": 3}

    @pytest.mark.asyncio
    async def test_max_iterations_guard_bounds_execution(self):
        ont = Graph()
        ont.add((EX.broader, RDF.type, OWL.TransitiveProperty))

        data = Graph()
        data.add((EX.n1, EX.broader, EX.n2))
        data.add((EX.n2, EX.broader, EX.n3))
        data.add((EX.n3, EX.broader, EX.n4))
        data.add((EX.n4, EX.broader, EX.n5))

        runner = RdflibDatasetRunner(build_rdflib_dataset(data))
        res = await run_sparql_rl_fixpoint(runner, ont, max_iterations=1)

        assert res.iterations == 1
        assert res.hit_max_iterations is True
        assert res.converged is False
        inferred = {t for t, _ in res.triples}
        # Depth-1 transitive pairs added, depth-3 (n1->n5) stopped by guard
        assert (EX.n1, EX.broader, EX.n3) in inferred
        assert (EX.n1, EX.broader, EX.n5) not in inferred

    @pytest.mark.asyncio
    async def test_invalid_max_iterations_raises(self):
        runner = RdflibDatasetRunner()
        with pytest.raises(ValueError, match="max_iterations"):
            await run_sparql_rl_fixpoint(runner, Graph(), max_iterations=0)

    @pytest.mark.asyncio
    async def test_filters_bnodes_and_literals_safely(self):
        ont = _build_full_test_ontology()
        data = Graph()
        bn = BNode()
        data.add((bn, RDF.type, EX.Intern))
        data.add((EX.alice, EX.hasParticipant, bn))
        data.add((EX.proj1, EX.statusText, Literal("active")))
        data.add((EX.bob, EX.manages, EX.eng))

        runner = RdflibDatasetRunner(build_rdflib_dataset(data))
        res = await run_sparql_rl_fixpoint(runner, ont)

        inferred = {t for t, _ in res.triples}
        # BNode triples must never be materialized
        for s, p, o in inferred:
            assert isinstance(s, URIRef)
            assert isinstance(p, URIRef)
            assert isinstance(o, URIRef)
        # Domain rule fires even when property value is Literal
        assert (EX.proj1, RDF.type, EX.Project) in inferred
        # Range rule on xsd:string must NOT materialize "active" rdf:type xsd:string
        assert all(o != XSD.string for _, _, o in inferred)
        # Normal domain/range fires
        assert (EX.bob, RDF.type, EX.Manager) in inferred
        assert (EX.eng, RDF.type, EX.Department) in inferred

    @pytest.mark.asyncio
    async def test_owlrl_vs_sparql_rl_parity_synthetic(self):
        ont = _build_full_test_ontology()
        data = Graph()
        data.add((EX.alice, RDF.type, EX.Intern))
        data.add((EX.alice, EX.leadsProject, EX.proj1))
        data.add((EX.proj1, EX.hasParticipant, EX.alice))
        data.add((EX.alice, EX.relatedTo, EX.bob))
        data.add((EX.c1, EX.broaderThan, EX.c2))
        data.add((EX.c2, EX.broaderThan, EX.c3))
        data.add((EX.bob, EX.manages, EX.dept1))

        # Run sparql-rl
        runner = RdflibDatasetRunner(build_rdflib_dataset(data))
        srl_res = await run_sparql_rl_fixpoint(runner, ont)
        srl_set = {t for t, _ in srl_res.triples}

        # Run owlrl
        working = Graph()
        for t in data:
            working.add(t)
        for t in ont:
            working.add(t)
        owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(working)
        raw_diff = set(working) - set(data) - set(ont)
        owl_set = {
            (s, p, o)
            for s, p, o in raw_diff
            if isinstance(s, URIRef)
            and isinstance(p, URIRef)
            and isinstance(o, URIRef)
            and classify_entailment(s, p, o, ont) is not None
        }

        assert srl_set == owl_set
        assert (EX.bob, EX.relatedTo, EX.alice) in srl_set
        assert (EX.alice, EX.participatesIn, EX.proj1) in srl_set
        assert (EX.alice, RDF.type, EX.Agent) in srl_set
        assert (EX.alice, EX.associatedWith, EX.proj1) in srl_set
        assert (EX.c1, EX.broaderThan, EX.c3) in srl_set

    @pytest.mark.asyncio
    async def test_owlrl_vs_sparql_rl_parity_basic_pkm_model(self):
        ont = Graph()
        ont.parse(
            str(MODELS_ROOT / "basic-pkm" / "ontology" / "basic-pkm.jsonld"),
            format="json-ld",
        )
        seed = Graph()
        seed.parse(
            str(MODELS_ROOT / "basic-pkm" / "seed" / "basic-pkm.jsonld"),
            format="json-ld",
        )

        enabled = set(SPARQL_RL_SUPPORTED_TYPES)
        runner = RdflibDatasetRunner(build_rdflib_dataset(seed))
        srl_res = await run_sparql_rl_fixpoint(runner, ont, enabled_types=enabled)
        srl_set = {t for t, _ in srl_res.triples}

        working = Graph()
        for t in seed:
            working.add(t)
        for t in ont:
            working.add(t)
        owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(working)
        raw_diff = set(working) - set(seed) - set(ont)
        owl_set = {
            (s, p, o)
            for s, p, o in raw_diff
            if isinstance(s, URIRef)
            and isinstance(p, URIRef)
            and isinstance(o, URIRef)
            and classify_entailment(s, p, o, ont) is not None
        }

        assert len(srl_set) > 0
        assert srl_set == owl_set

    def test_classify_entailment_supports_symmetric_and_enabled_types(self):
        ont = Graph()
        ont.add((EX.sym, RDF.type, OWL.SymmetricProperty))
        ont.add((EX.Sub, RDFS.subClassOf, EX.Shared))
        ont.add((EX.prop, RDFS.domain, EX.Shared))

        assert "owl:SymmetricProperty" in ENTAILMENT_TYPES
        assert MANIFEST_KEY_TO_TYPE["owl_SymmetricProperty"] == "owl:SymmetricProperty"
        assert (
            classify_entailment(EX.a, EX.sym, EX.b, ont)
            == "owl:SymmetricProperty"
        )
        # Overlapping class as superclass and domain respects enabled_types
        assert (
            classify_entailment(
                EX.a, RDF.type, EX.Shared, ont, enabled_types={"rdfs:domain/rdfs:range"}
            )
            == "rdfs:domain/rdfs:range"
        )


class TestInferenceServiceIntegration:
    """InferenceService engine selection, state preservation, sh:rule, and benchmark."""

    @pytest.mark.asyncio
    async def test_sparql_rl_preserves_dismiss_promote_and_runs_shacl_rules(
        self, async_db: AsyncSession
    ):
        ont = Graph()
        ont.add((EX.participatesIn, OWL.inverseOf, EX.hasParticipant))

        # SHACL-AF rule: ?this ex:tag "urgent" -> ?this ex:priority EX.HighPriority
        rules = Graph()
        shape = BNode()
        rule_node = BNode()
        rules.add((shape, RDF.type, SH.NodeShape))
        rules.add((shape, SH.targetClass, EX.Task))
        rules.add((shape, SH.rule, rule_node))
        rules.add((rule_node, RDF.type, SH.SPARQLRule))
        rules.add(
            (
                rule_node,
                SH.construct,
                Literal(
                    "CONSTRUCT { $this <http://example.org/ns#priority> <http://example.org/ns#HighPriority> } "
                    "WHERE { $this <http://example.org/ns#flag> 'urgent' }"
                ),
            )
        )

        data = Graph()
        data.add((EX.proj1, EX.hasParticipant, EX.alice))
        data.add((EX.proj2, EX.hasParticipant, EX.bob))
        data.add((EX.task1, RDF.type, EX.Task))
        data.add((EX.task1, EX.flag, Literal("urgent")))

        client = _DatasetBackedTriplestoreClient(data, ont, rules_graph=rules)
        event_store = AsyncMock()
        service = InferenceService(client=client, db_session=async_db, event_store=event_store)

        config = {etype: False for etype in ENTAILMENT_TYPES}
        config["owl:inverseOf"] = True
        config["sh:rule"] = True

        # Run 1 with default owlrl
        res_owl = await service.run_inference(config)
        assert res_owl.engine == "owlrl"
        assert res_owl.total_inferred == 3  # 2 inverses + 1 sh:rule
        assert res_owl.new_count == 3

        # Dismiss alice's inverse triple, mark bob's as promoted directly in SQLite
        h_alice = compute_triple_hash(
            str(EX.alice), str(EX.participatesIn), str(EX.proj1)
        )
        h_bob = compute_triple_hash(
            str(EX.bob), str(EX.participatesIn), str(EX.proj2)
        )
        dismissed = await service.dismiss_triple(h_alice)
        assert dismissed is not None and dismissed["status"] == "dismissed"

        from sqlalchemy import select

        bob_row = (
            await async_db.execute(
                select(InferenceTripleState).where(
                    InferenceTripleState.triple_hash == h_bob
                )
            )
        ).scalar_one()
        bob_row.status = "promoted"
        await async_db.flush()

        # Run 2 with engine="sparql-rl"
        res_srl = await service.run_inference(config, engine="sparql-rl")
        assert res_srl.engine == "sparql-rl"
        assert res_srl.total_inferred == 3
        assert res_srl.preserved_dismissed == 1
        assert res_srl.preserved_promoted == 1
        assert res_srl.new_count == 0
        assert res_srl.iterations >= 1
        assert len(res_srl.step_telemetry) >= 1

        # Verify dismissed/promoted were removed from urn:sempkm:inferred while sh:rule triple stays
        inferred_g = client.dataset.graph(URIRef(INFERRED_GRAPH))
        inferred_set = set(inferred_g)
        assert (EX.alice, EX.participatesIn, EX.proj1) not in inferred_set
        assert (EX.bob, EX.participatesIn, EX.proj2) not in inferred_set
        assert (EX.task1, EX.priority, EX.HighPriority) in inferred_set

    @pytest.mark.asyncio
    async def test_benchmark_is_dry_run_and_cleans_up_ephemeral_graph(
        self, async_db: AsyncSession
    ):
        ont = _build_full_test_ontology()
        data = Graph()
        data.add((EX.alice, RDF.type, EX.Intern))
        data.add((EX.proj1, EX.hasParticipant, EX.alice))

        client = _DatasetBackedTriplestoreClient(data, ont)
        # Seed a pre-existing triple in urn:sempkm:inferred to prove dry-run preserves it
        sentinel = (EX.keep, EX.me, EX.here)
        client.dataset.graph(URIRef(INFERRED_GRAPH)).add(sentinel)

        event_store = AsyncMock()
        service = InferenceService(client=client, db_session=async_db, event_store=event_store)

        config = {etype: True for etype in ENTAILMENT_TYPES if etype != "sh:rule"}
        config["sh:rule"] = False

        report = await service.benchmark_engines(config)

        assert report["dry_run"] is True
        assert report["parity"]["exact_match"] is True
        assert report["parity"]["jaccard_similarity"] == 1.0
        assert report["owlrl"]["total_triples"] == report["sparql_rl"]["total_triples"]
        assert report["owlrl"]["total_triples"] > 0
        assert report["sparql_rl"]["converged"] is True
        assert len(report["sparql_rl"]["step_telemetry"]) >= 1

        # Pre-existing inferred graph untouched & EventStore never called
        assert set(client.dataset.graph(URIRef(INFERRED_GRAPH))) == {sentinel}
        event_store.commit.assert_not_called()

        # Ephemeral benchmark graph was cleared
        assert any("urn:sempkm:inferred:benchmark:" in c for c in client.cleared_graphs)


class TestInferenceRouterEndpoints:
    """FastAPI router tests for /api/inference/run and /api/inference/benchmark."""

    def _make_app(self, client: _DatasetBackedTriplestoreClient, async_db: AsyncSession) -> FastAPI:
        import uuid

        app = FastAPI()
        app.include_router(inference_router)
        fake_user = MagicMock(spec=User)
        fake_user.id = uuid.UUID("00000000-0000-0000-0000-000000000001")
        fake_event_store = AsyncMock()
        fake_ops_log = AsyncMock()

        app.dependency_overrides[get_current_user] = lambda: fake_user
        app.dependency_overrides[get_triplestore_client] = lambda: client
        app.dependency_overrides[get_db_session] = lambda: async_db
        app.dependency_overrides[get_event_store] = lambda: fake_event_store
        app.dependency_overrides[get_ops_log_service] = lambda: fake_ops_log
        return app

    def test_run_endpoint_engine_selection_and_validation(self, async_db: AsyncSession):
        ont = Graph()
        ont.add((EX.participatesIn, OWL.inverseOf, EX.hasParticipant))
        data = Graph()
        data.add((EX.proj1, EX.hasParticipant, EX.alice))

        ts_client = _DatasetBackedTriplestoreClient(data, ont, model_id="basic-pkm")
        app = self._make_app(ts_client, async_db)
        tc = TestClient(app)

        with patch(
            "app.models.paths.resolve_model_dir",
            return_value=MODELS_ROOT / "basic-pkm",
        ):
            # Default owlrl
            r_default = tc.post("/api/inference/run")
            assert r_default.status_code == 200
            assert r_default.json()["engine"] == "owlrl"
            assert r_default.json()["total_inferred"] == 1

            # JSON body sparql-rl
            r_srl = tc.post("/api/inference/run", json={"engine": "sparql-rl"})
            assert r_srl.status_code == 200
            body = r_srl.json()
            assert body["engine"] == "sparql-rl"
            assert body["total_inferred"] == 1
            assert body["iterations"] >= 1
            assert isinstance(body["step_telemetry"], list)

            # Form body (htmx) sparql-rl
            r_htmx = tc.post(
                "/api/inference/run",
                data={"engine": "sparql-rl"},
                headers={"HX-Request": "true"},
            )
            assert r_htmx.status_code == 200
            assert "sparql-rl" in r_htmx.text
            assert "hx-swap-oob" in r_htmx.text

            # Invalid engine -> 400
            r_bad = tc.post("/api/inference/run?engine=invalid-engine")
            assert r_bad.status_code == 400

            # Invalid max_iterations -> 400
            r_bad_iter = tc.post("/api/inference/run?engine=sparql-rl&max_iterations=0")
            assert r_bad_iter.status_code == 400

    def test_benchmark_endpoint_json_and_htmx(self, async_db: AsyncSession):
        ont = Graph()
        ont.add((EX.participatesIn, OWL.inverseOf, EX.hasParticipant))
        data = Graph()
        data.add((EX.proj1, EX.hasParticipant, EX.alice))

        ts_client = _DatasetBackedTriplestoreClient(data, ont, model_id="basic-pkm")
        app = self._make_app(ts_client, async_db)
        tc = TestClient(app)

        with patch(
            "app.models.paths.resolve_model_dir",
            return_value=MODELS_ROOT / "basic-pkm",
        ):
            r_json = tc.post("/api/inference/benchmark")
            assert r_json.status_code == 200
            payload = r_json.json()
            assert payload["dry_run"] is True
            assert payload["parity"]["exact_match"] is True
            assert payload["owlrl"]["total_triples"] == 1
            assert payload["sparql_rl"]["total_triples"] == 1

            r_html = tc.post("/api/inference/benchmark", headers={"HX-Request": "true"})
            assert r_html.status_code == 200
            assert "Engine Benchmark (Dry Run)" in r_html.text
            assert "Exact Match" in r_html.text
            assert "SPARQL-RL Fixpoint Steps" in r_html.text
            # Strictly CSP-safe: no inline handlers or script tags
            assert "onclick" not in r_html.text.lower()
            assert "hx-on:" not in r_html.text.lower()
            assert "<script" not in r_html.text.lower()
