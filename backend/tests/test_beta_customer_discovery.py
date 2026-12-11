"""Unit & integration tests for Wave 16 Beta Customer Discovery & Cohort Hub (GH #147)."""

from __future__ import annotations

import re
import uuid
import warnings
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import Dataset, Literal, URIRef
from rdflib.namespace import RDF

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.hypothesis import hypothesis_api_router, hypothesis_browser_router
from app.hypothesis.discovery import (
    BETA_DISCOVERY_GRAPH,
    BETA_PARTICIPANT_TYPE,
    CANONICAL_COMPLAINT_TAGS,
    PRED_CHANNEL,
    PRED_COHORT_WAVE,
    PRED_HANDLE,
    PRED_PARTICIPANT_ID,
    PRED_STAGE,
    DiscoveryService,
    get_corpus_summary,
    normalize_complaint_tags,
)
from app.hypothesis.doc_feedback import (
    OA_ANNOTATION,
    OA_BODY_VALUE,
    OA_EXACT,
    OA_HAS_SELECTOR,
    OA_HAS_SOURCE,
    OA_HAS_TARGET,
    OA_SPECIFIC_RESOURCE,
    OA_TEXT_QUOTE_SELECTOR,
    SEMPKM_DOC_SLUG,
    SEMPKM_DOC_URI,
    SEMPKM_DOCS_COMMIT,
)
from app.middleware.csp import CSPMiddleware
from app.rdf.namespaces import CURRENT_GRAPH, DCTERMS

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"


class InMemoryTriplestoreClient:
    """SPARQL 1.1 Query & Update backed by rdflib.Dataset for isolated tests."""

    def __init__(self) -> None:
        self.dataset = Dataset()

    async def query(self, sparql: str) -> dict:
        q_res = self.dataset.query(sparql)
        if q_res.type == "ASK":
            return {"boolean": bool(q_res.askAnswer)}
        vars_ = [str(v) for v in (q_res.vars or [])]
        bindings: list[dict] = []
        for row in q_res:
            b: dict[str, dict] = {}
            for idx, vname in enumerate(vars_):
                val = row[idx]
                if val is not None:
                    entry: dict[str, str] = {"value": str(val)}
                    if isinstance(val, URIRef):
                        entry["type"] = "uri"
                    else:
                        entry["type"] = "literal"
                        if getattr(val, "datatype", None):
                            entry["datatype"] = str(val.datatype)
                        if getattr(val, "language", None):
                            entry["xml:lang"] = str(val.language)
                    b[vname] = entry
            bindings.append(b)
        return {"results": {"bindings": bindings}}

    async def update(self, sparql: str) -> None:
        self.dataset.update(sparql)


def _make_user(email: str = "maintainer@example.com", role: str = "owner") -> User:
    return User(id=uuid.uuid4(), email=email, role=role)


def _build_test_app(ts: InMemoryTriplestoreClient, user: User) -> FastAPI:
    app = FastAPI()
    app.add_middleware(CSPMiddleware)
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters["asset_url"] = lambda name: f"/static/{name}"
    app.state.templates = templates
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_role("owner", "member")] = lambda: user
    app.dependency_overrides[get_triplestore_client] = lambda: ts
    app.dependency_overrides[get_label_service] = lambda: MagicMock()
    app.dependency_overrides[get_shapes_service] = lambda: MagicMock()
    app.dependency_overrides[get_validation_queue] = lambda: AsyncMock()
    app.include_router(hypothesis_api_router)
    app.include_router(hypothesis_browser_router)
    return app


# ---------------------------------------------------------------------------
# 1. Corpus Parsing, Embedded Container Fallback & 11-Tag Taxonomy
# ---------------------------------------------------------------------------


def test_complaint_corpus_csv_and_embedded_fallback_parity(tmp_path: Path):
    csv_path = REPO_ROOT / ".marketing" / "pkm-complaint-corpus.csv"
    assert csv_path.is_file()

    from_csv = get_corpus_summary(csv_path=csv_path)
    from_fallback = get_corpus_summary(csv_path=tmp_path / "missing-corpus.csv")

    assert from_csv["source"] == "csv"
    assert from_fallback["source"] == "embedded_fallback"
    assert from_csv["total_discussions"] == 59
    assert from_fallback["total_discussions"] == 59
    assert from_csv["evidence_breakdown"] == from_fallback["evidence_breakdown"]
    assert from_csv["products"] == from_fallback["products"]

    assert len(from_csv["taxonomy"]) == 11
    assert [t["tag"] for t in from_csv["taxonomy"]] == list(CANONICAL_COMPLAINT_TAGS)
    assert from_csv["taxonomy"] == from_fallback["taxonomy"]

    by_tag = {t["tag"]: t for t in from_csv["taxonomy"]}
    assert by_tag["schema drift"]["corpus_count"] == 11
    assert by_tag["plugin maintenance"]["corpus_count"] == 21
    assert by_tag["relationship semantics"]["corpus_count"] == 24
    assert by_tag["complexity"]["corpus_count"] == 59
    assert by_tag["simplification response"]["corpus_count"] == 20
    assert by_tag["willingness to tinker"]["corpus_count"] == 20
    for item in from_csv["taxonomy"]:
        assert item["positioning_hypothesis"]
        assert item["messaging_territory"]

    assert normalize_complaint_tags(["schema_drift", "Schema Drift", "tinker_signal"]) == [
        "schema drift",
        "willingness to tinker",
    ]
    with pytest.raises(ValueError):
        normalize_complaint_tags(["not_a_real_tag"])


# ---------------------------------------------------------------------------
# 2. RDF Graph Isolation, Cohort CRUD, Interviews & Wave 1 Summary
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_discovery_api_lifecycle_graph_isolation_and_docs_crosslink():
    ts = InMemoryTriplestoreClient()
    user = _make_user()

    # Seed one private PKM Note and one open doc feedback annotation in CURRENT_GRAPH
    cur_g = URIRef(CURRENT_GRAPH)
    private_note = URIRef("https://example.org/data/Note/secret-1")
    ts.dataset.add((private_note, RDF.type, URIRef("urn:sempkm:model:basic-pkm:Note"), cur_g))
    ts.dataset.add((private_note, DCTERMS.title, Literal("Private PKM Note"), cur_g))

    doc_ann = URIRef("https://example.org/data/Annotation/doc-fed-1")
    doc_target = URIRef("https://example.org/data/Target/doc-fed-1")
    doc_sel = URIRef("https://example.org/data/Selector/doc-fed-1")
    ts.dataset.add((doc_ann, RDF.type, URIRef(OA_ANNOTATION), cur_g))
    ts.dataset.add((doc_ann, URIRef(OA_BODY_VALUE), Literal("Does pull sync fetch tombstones?"), cur_g))
    ts.dataset.add((doc_ann, URIRef(SEMPKM_DOC_URI), URIRef("urn:sempkm:doc:federation"), cur_g))
    ts.dataset.add((doc_ann, URIRef(SEMPKM_DOC_SLUG), Literal("federation"), cur_g))
    ts.dataset.add((doc_ann, URIRef(SEMPKM_DOCS_COMMIT), Literal("live-commit"), cur_g))
    ts.dataset.add((doc_ann, DCTERMS.creator, Literal("acct:alice@hypothes.is"), cur_g))
    ts.dataset.add((doc_ann, URIRef(OA_HAS_TARGET), doc_target, cur_g))
    ts.dataset.add((doc_target, RDF.type, URIRef(OA_SPECIFIC_RESOURCE), cur_g))
    ts.dataset.add((doc_target, URIRef(OA_HAS_SOURCE), Literal("https://docs.sempkm.metacoding.io/guide/federation"), cur_g))
    ts.dataset.add((doc_target, URIRef(OA_HAS_SELECTOR), doc_sel, cur_g))
    ts.dataset.add((doc_sel, RDF.type, URIRef(OA_TEXT_QUOTE_SELECTOR), cur_g))
    ts.dataset.add((doc_sel, URIRef(OA_EXACT), Literal("Sync is a pull: your instance asks a remote member's instance"), cur_g))

    app = _build_test_app(ts, user)
    current_triples_before = len(ts.dataset.graph(cur_g))

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # 1. Corpus endpoint
        c_resp = await ac.get("/api/hypothesis/discovery/corpus")
        assert c_resp.status_code == 200
        assert c_resp.json()["total_discussions"] == 59
        assert len(c_resp.json()["taxonomy"]) == 11

        # 2. Register 5 participants (including 1 linked to docs feedback + 1 simplifier counter-signal)
        p1_resp = await ac.post(
            "/api/hypothesis/discovery/participants",
            json={
                "handle": "ChuckHaas",
                "channel": "Obsidian Forum",
                "cohort_wave": "wave-1",
                "stage": "screened",
                "primary_tools": ["Obsidian", "Templates"],
                "complaint_tags": ["schema drift", "migration"],
                "doc_feedback_webid": "acct:alice@hypothes.is",
            },
        )
        assert p1_resp.status_code == 201
        p1 = p1_resp.json()
        assert p1["stage"] == "screened"

        participants = [p1]
        for idx, (handle, tags) in enumerate(
            [
                ("wondwrstruck", ["rigidity", "portability", "willingness to tinker"]),
                ("OkTomatillo5699", ["capture friction", "querying", "relationship semantics"]),
                ("No_Pumpkin4381", ["plugin maintenance", "complexity"]),
                ("Kronostatic", ["simplification response", "plugin maintenance"]),
            ],
            start=2,
        ):
            r = await ac.post(
                "/api/hypothesis/discovery/participants",
                json={
                    "handle": handle,
                    "channel": "Reddit",
                    "cohort_wave": "wave-1",
                    "stage": "recruited",
                    "primary_tools": ["Obsidian"],
                    "complaint_tags": tags,
                },
            )
            assert r.status_code == 201, f"participant {idx}"
            participants.append(r.json())

        # 3. Record 5 structured interviews with varied evidence scores
        interview_specs = [
            (participants[0]["id"], "2026-12-01", 5, ["schema drift", "migration"], "Schema A: strong"),
            (participants[1]["id"], "2026-12-02", 4, ["rigidity", "portability"], "Files E: strong"),
            (participants[2]["id"], "2026-12-03", 5, ["schema drift", "relationship semantics", "querying"], "Relationships D: strong"),
            (participants[3]["id"], "2026-12-04", 4, ["plugin maintenance", "complexity"], "Maintenance B: strong"),
            (participants[4]["id"], "2026-12-05", 2, ["simplification response"], "Counter-signal: removed Dataview"),
        ]
        for pid, dt, score, tags, res in interview_specs:
            iv_resp = await ac.post(
                "/api/hypothesis/discovery/interviews",
                json={
                    "participant_id": pid,
                    "date": dt,
                    "evidence_score": score,
                    "pain_tags": tags,
                    "message_resonance": res,
                    "key_quotes": f"Quote from {pid}",
                    "follow_up_action": "Review notes",
                },
            )
            assert iv_resp.status_code == 201

        # Validation checks: invalid evidence_score -> 422, missing participant -> 404
        bad_score = await ac.post(
            "/api/hypothesis/discovery/interviews",
            json={
                "participant_id": p1["id"],
                "date": "2026-12-06",
                "evidence_score": 6,
                "pain_tags": ["schema drift"],
            },
        )
        assert bad_score.status_code == 422

        missing_p = await ac.post(
            "/api/hypothesis/discovery/interviews",
            json={
                "participant_id": "p-doesnotexist",
                "date": "2026-12-06",
                "evidence_score": 3,
                "pain_tags": ["schema drift"],
            },
        )
        assert missing_p.status_code == 404

        # 4. PATCH participant stage -> active_beta
        patch_resp = await ac.patch(
            f"/api/hypothesis/discovery/participants/{p1['id']}",
            json={"stage": "active_beta", "notes": "Testing v2.7.0+ vault import"},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["stage"] == "active_beta"
        assert patch_resp.json()["interview_count"] == 1

        # Filter queries
        list_p = await ac.get("/api/hypothesis/discovery/participants", params={"stage": "active_beta"})
        assert list_p.status_code == 200
        assert list_p.json()["total"] == 1
        assert list_p.json()["participants"][0]["handle"] == "ChuckHaas"

        list_iv = await ac.get("/api/hypothesis/discovery/interviews", params={"min_evidence": 5})
        assert list_iv.status_code == 200
        assert list_iv.json()["total"] == 2

        # 5. Summary checks: funnel, weighted pain tags, Wave 1 target=5 met, docs cross-link
        sum_resp = await ac.get("/api/hypothesis/discovery/summary")
        assert sum_resp.status_code == 200
        sj = sum_resp.json()
        assert sj["graph_iri"] == BETA_DISCOVERY_GRAPH
        assert sj["total_participants"] == 5
        assert sj["total_interviews"] == 5
        assert sj["funnel"] == {
            "recruited": 0,
            "screened": 0,
            "interviewed": 4,
            "active_beta": 1,
            "graduated": 0,
        }
        assert sj["validation"]["wave1_interview_target"] == 5
        assert sj["validation"]["wave1_interviews_completed"] == 5
        assert sj["validation"]["target_met"] is True
        assert sj["validation"]["progress_pct"] == 100
        assert sj["validation"]["average_evidence_score"] == 4.0
        assert sj["validation"]["criteria"]["has_counter_signal_simplifier"] is True
        assert sj["validation"]["criteria"]["has_active_beta_testers"] is True

        # Top weighted pain tag: schema drift = 5 + 5 = 10
        assert sj["top_pain_tags"][0]["tag"] == "schema drift"
        assert sj["top_pain_tags"][0]["weighted_score"] == 10
        assert sj["top_pain_tags"][0]["interview_count"] == 2

        # Cross-link to open docs feedback clusters
        dfs = sj["docs_feedback_summary"]
        assert dfs["open_cluster_count"] == 1
        assert dfs["matched_participant_count"] == 1
        assert dfs["open_clusters"][0]["doc_slug"] == "federation"

        # 6. Verify ZERO triples leaked into urn:sempkm:current
        assert len(ts.dataset.graph(cur_g)) == current_triples_before
        assert len(ts.dataset.graph(URIRef(BETA_DISCOVERY_GRAPH))) > 0


# ---------------------------------------------------------------------------
# 3. Strict-CSP htmx Discovery Hub UI & Recruiting Page Checks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_discovery_hub_strict_csp_ui_and_recruiting_page_hygiene():
    ts = InMemoryTriplestoreClient()
    user = _make_user()
    app = _build_test_app(ts, user)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Initial hub load
        resp = await ac.get("/browser/hypothesis/discovery")
        assert resp.status_code == 200
        csp = resp.headers["content-security-policy"]
        assert "script-src 'self' 'nonce-" in csp
        assert "'unsafe-inline'" not in csp.split("style-src")[0]
        assert "Beta Customer Discovery" in resp.text
        assert "/browser/hypothesis/docs-feedback" in resp.text

        # Create participant via htmx form
        p_resp = await ac.post(
            "/browser/hypothesis/discovery/participants",
            headers={"HX-Request": "true"},
            data={
                "handle": "Fuzzy_Run5971",
                "channel": "r/ObsidianMD",
                "cohort_wave": "wave-1",
                "stage": "screened",
                "primary_tools": "Obsidian, Properties",
                "complaint_tags": ["schema drift", "migration"],
                "doc_feedback_webid": "acct:fuzzy@hypothes.is",
            },
        )
        assert p_resp.status_code == 200
        assert "Fuzzy_Run5971" in p_resp.text
        assert "Registered participant Fuzzy_Run5971" in p_resp.text

        # Find generated participant id from HTML
        m = re.search(r'data-participant-id="(p-[a-f0-9]+)"', p_resp.text)
        assert m is not None
        pid = m.group(1)

        # Record interview via htmx form
        iv_resp = await ac.post(
            "/browser/hypothesis/discovery/interviews",
            headers={"HX-Request": "true"},
            data={
                "participant_id": pid,
                "date": "2026-12-11",
                "evidence_score": "5",
                "pain_tags": ["schema drift"],
                "message_resonance": "Maintenance B: immediately describes my problem",
                "key_quotes": "Bulk property updates forced me to write scripts.",
                "follow_up_action": "Invite to Wave 1 beta",
            },
        )
        assert iv_resp.status_code == 200
        assert "Bulk property updates forced me to write scripts." in iv_resp.text
        assert "Wave 1 Interviews: 1 / 5" in iv_resp.text

        # Transition stage via htmx form
        st_resp = await ac.post(
            f"/browser/hypothesis/discovery/participants/{pid}/stage",
            headers={"HX-Request": "true"},
            data={"stage": "active_beta"},
        )
        assert st_resp.status_code == 200
        assert "Updated Fuzzy_Run5971 stage to active_beta." in st_resp.text

    # Verify zero inline on*= or hx-on:* in beta_discovery_hub.html and recruiting page
    inline_re = re.compile(r"<[a-zA-Z][^>]*?\b(on[a-z]+|hx-on:[a-zA-Z0-9:_-]+)\s*=", re.I)
    hub_html = (TEMPLATES_DIR / "browser" / "beta_discovery_hub.html").read_text(encoding="utf-8")
    assert not inline_re.findall(hub_html)

    recruiting_html = (REPO_ROOT / "docs" / "research" / "structured-pkm" / "index.html").read_text(
        encoding="utf-8"
    )
    assert not inline_re.findall(recruiting_html), inline_re.findall(recruiting_html)
    assert "v2.7.0+" in recruiting_html
    assert "Hypothes.is" in recruiting_html


# ---------------------------------------------------------------------------
# 4. Gate 2 Regressions: Unique Route Registrations & Empty created_at Guard
# ---------------------------------------------------------------------------


def test_discovery_routers_have_no_duplicate_routes_or_operation_ids():
    for router_name, router, expected_discovery_count in (
        ("api_router", hypothesis_api_router, 7),
        ("browser_router", hypothesis_browser_router, 4),
    ):
        all_keys: list[tuple[str, tuple[str, ...]]] = []
        discovery_keys: list[tuple[str, tuple[str, ...]]] = []
        for route in router.routes:
            if not isinstance(route, APIRoute):
                continue
            key = (route.path, tuple(sorted(route.methods or ())))
            all_keys.append(key)
            if "/discovery" in route.path:
                discovery_keys.append(key)

        assert len(all_keys) == len(set(all_keys)), f"Duplicate routes in {router_name}: {all_keys}"
        assert len(discovery_keys) == expected_discovery_count
        assert len(discovery_keys) == len(set(discovery_keys))

    app = FastAPI()
    app.include_router(hypothesis_api_router)
    app.include_router(hypothesis_browser_router)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        schema = app.openapi()

    dup_warnings = [w for w in caught if "Duplicate Operation ID" in str(w.message)]
    assert dup_warnings == [], [str(w.message) for w in dup_warnings]

    operation_ids: list[str] = []
    for path_item in schema.get("paths", {}).values():
        for op in path_item.values():
            if isinstance(op, dict) and "operationId" in op:
                operation_ids.append(op["operationId"])
    assert len(operation_ids) == len(set(operation_ids))


@pytest.mark.asyncio
async def test_update_participant_handles_missing_and_empty_created_at():
    ts = InMemoryTriplestoreClient()
    disc_g = URIRef(BETA_DISCOVERY_GRAPH)

    # Participant 1: no dcterms:created triple at all
    pid1 = "p-legacy0001"
    p1_iri = URIRef(f"urn:sempkm:beta-discovery:participant:{pid1}")
    ts.dataset.add((p1_iri, RDF.type, URIRef(BETA_PARTICIPANT_TYPE), disc_g))
    ts.dataset.add((p1_iri, URIRef(PRED_PARTICIPANT_ID), Literal(pid1), disc_g))
    ts.dataset.add((p1_iri, URIRef(PRED_HANDLE), Literal("legacy_missing_created"), disc_g))
    ts.dataset.add((p1_iri, URIRef(PRED_CHANNEL), Literal("direct"), disc_g))
    ts.dataset.add((p1_iri, URIRef(PRED_COHORT_WAVE), Literal("wave-1"), disc_g))
    ts.dataset.add((p1_iri, URIRef(PRED_STAGE), Literal("recruited"), disc_g))

    # Participant 2: explicit empty string dcterms:created literal
    pid2 = "p-legacy0002"
    p2_iri = URIRef(f"urn:sempkm:beta-discovery:participant:{pid2}")
    ts.dataset.add((p2_iri, RDF.type, URIRef(BETA_PARTICIPANT_TYPE), disc_g))
    ts.dataset.add((p2_iri, URIRef(PRED_PARTICIPANT_ID), Literal(pid2), disc_g))
    ts.dataset.add((p2_iri, URIRef(PRED_HANDLE), Literal("legacy_empty_created"), disc_g))
    ts.dataset.add((p2_iri, URIRef(PRED_CHANNEL), Literal("direct"), disc_g))
    ts.dataset.add((p2_iri, URIRef(PRED_COHORT_WAVE), Literal("wave-1"), disc_g))
    ts.dataset.add((p2_iri, URIRef(PRED_STAGE), Literal("recruited"), disc_g))
    ts.dataset.add((p2_iri, DCTERMS.created, Literal(""), disc_g))

    svc = DiscoveryService(ts)

    updated1 = await svc.update_participant(pid1, stage="screened")
    assert updated1["stage"] == "screened"
    assert updated1["created_at"]
    datetime.fromisoformat(updated1["created_at"])
    datetime.fromisoformat(updated1["updated_at"])

    updated2 = await svc.update_participant(pid2, notes="Backfilled timestamp")
    assert updated2["notes"] == "Backfilled timestamp"
    assert updated2["created_at"]
    datetime.fromisoformat(updated2["created_at"])

    fetched = await svc.get_participant(pid1)
    assert fetched is not None
    assert fetched["stage"] == "screened"
    assert fetched["created_at"] == updated1["created_at"]
