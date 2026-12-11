"""Unit & integration tests for Milestone 4: Beta Docs Annotation Feedback Loop (GH #142)."""

from __future__ import annotations

import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import Dataset, Literal, URIRef
from rdflib.namespace import RDF, XSD
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.hypothesis import hypothesis_api_router, hypothesis_browser_router
from app.hypothesis.doc_feedback import (
    OA_ANNOTATION,
    OA_BODY_VALUE,
    OA_HAS_SOURCE,
    OA_MOTIVATED_BY,
    OA_REPLYING,
    PASSAGE_REWRITTEN_LABEL,
    RES_ANNOTATED_RESOURCE,
    SEMPKM_DOC_SLUG,
    SEMPKM_DOC_URI,
    SEMPKM_DOCS_COMMIT,
    DocFeedbackService,
    canonical_doc_url,
    canonical_doc_urn,
    extract_guide_slug,
    normalize_doc_uri,
    reanchor_doc_annotation,
    resolve_guide_filename,
)
from app.hypothesis.schemas import HypothesisSyncRequest
from app.hypothesis.service import HypothesisSyncService
from app.middleware.csp import CSPMiddleware
from app.rdf.namespaces import CURRENT_GRAPH
from app.services.shapes import NodeShapeForm, PropertyShape
from app.shell.router import router as shell_router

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

    async def transaction_update(self, conn, sparql: str) -> None:
        self.dataset.update(sparql)

    async def begin_transaction(self) -> str:
        return "tx-inmem"

    async def commit_transaction(self, conn) -> None:
        return None

    async def rollback_transaction(self, conn) -> None:
        return None


def _make_user(email: str = "beta-reader@example.com", role: str = "owner") -> User:
    return User(id=uuid.uuid4(), email=email, role=role)


def _shapes_service_mock() -> MagicMock:
    ann_form = NodeShapeForm(
        shape_iri="urn:sempkm:model:research:AnnotationShape",
        target_class=OA_ANNOTATION,
        label="Annotation Shape",
        properties=[],
    )

    async def _get_form(type_iri: str):
        return ann_form if type_iri == OA_ANNOTATION else None

    async def _get_props_for_types(type_iris: list[str]):
        return {}

    svc = MagicMock()
    svc.get_form_for_type = AsyncMock(side_effect=_get_form)
    svc.get_property_shapes_for_types = AsyncMock(side_effect=_get_props_for_types)
    return svc


async def _make_db_session_factory(tmp_path: Path):
    db_path = tmp_path / "doc_feedback_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    return engine, session_factory


def _doc_annotation_fixture(
    ann_id: str,
    *,
    uri: str,
    exact: str,
    prefix: str = "",
    suffix: str = "",
    text: str = "Clarify this step.",
    user: str = "acct:beta1@hypothes.is",
    docs_commit: str | None = None,
) -> dict:
    row: dict = {
        "id": ann_id,
        "created": "2026-06-01T10:00:00+00:00",
        "updated": "2026-06-01T10:00:00+00:00",
        "user": user,
        "uri": uri,
        "text": text,
        "tags": ["beta-docs"],
        "group": "__world__",
        "document": {"title": ["SemPKM User Guide"], "link": [{"href": uri}]},
        "target": [
            {
                "source": uri,
                "selector": [
                    {
                        "type": "TextQuoteSelector",
                        "exact": exact,
                        "prefix": prefix,
                        "suffix": suffix,
                    }
                ],
            }
        ],
    }
    if docs_commit:
        row["docs_commit"] = docs_commit
    return row


# ---------------------------------------------------------------------------
# 1. Canonical Guide URIs, Slugs & Shell Router Metadata
# ---------------------------------------------------------------------------


def test_canonical_guide_slug_and_url_normalization():
    assert extract_guide_slug("28-spatial-canvas.md") == "spatial-canvas"
    assert extract_guide_slug("50-federation.md") == "federation"
    assert extract_guide_slug("appendix-a-environment-variables.md") == "appendix-a-environment-variables"
    assert extract_guide_slug("model-ppv.md") == "model-ppv"
    assert canonical_doc_urn("28-spatial-canvas.md") == "urn:sempkm:doc:spatial-canvas"
    assert canonical_doc_url("28-spatial-canvas.md") == "https://docs.sempkm.metacoding.io/guide/spatial-canvas"

    cases = [
        ("http://localhost:4040/guide/28-spatial-canvas.md", ("urn:sempkm:doc:spatial-canvas", "spatial-canvas")),
        ("http://localhost:4040/guide/spatial-canvas", ("urn:sempkm:doc:spatial-canvas", "spatial-canvas")),
        ("https://docs.sempkm.metacoding.io/guide/spatial-canvas", ("urn:sempkm:doc:spatial-canvas", "spatial-canvas")),
        ("http://127.0.0.1:4040/docs/guide/index.html#27-spatial-canvas", ("urn:sempkm:doc:spatial-canvas", "spatial-canvas")),
        ("https://demo.sempkm.app/docs/guide/51-federation.md", ("urn:sempkm:doc:federation", "federation")),
        ("urn:sempkm:doc:federation", ("urn:sempkm:doc:federation", "federation")),
        ("https://doi.org/10.5555/non-guide", (None, None)),
        ("https://notes.example.org/other-page", (None, None)),
    ]
    for raw, expected in cases:
        assert normalize_doc_uri(raw) == expected, raw


@pytest.mark.asyncio
async def test_shell_guide_router_resolves_canonical_slugs_and_emits_head_meta():
    user = _make_user()
    app = FastAPI()
    app.add_middleware(CSPMiddleware)
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters["asset_url"] = lambda name: f"/static/{name}"
    app.state.templates = templates
    app.dependency_overrides[get_current_user] = lambda: user
    app.include_router(shell_router)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        # Numberless canonical slug resolves to 28-spatial-canvas.md and emits head tags
        r_slug = await ac.get("/guide/spatial-canvas")
        assert r_slug.status_code == 200
        assert '<link rel="canonical" href="https://docs.sempkm.metacoding.io/guide/spatial-canvas">' in r_slug.text
        assert '<meta name="sempkm-doc-uri" content="urn:sempkm:doc:spatial-canvas">' in r_slug.text
        assert '<meta name="sempkm-docs-commit" content="' in r_slug.text
        assert '"28-spatial-canvas.md"' in r_slug.text

        # Numbered filename resolves identically
        r_num = await ac.get("/guide/28-spatial-canvas.md")
        assert r_num.status_code == 200
        assert '<link rel="canonical" href="https://docs.sempkm.metacoding.io/guide/spatial-canvas">' in r_num.text

        # Legacy renumbered slug issues 301 redirect
        r_leg = await ac.get("/guide/27-spatial-canvas", follow_redirects=False)
        assert r_leg.status_code == 301
        assert r_leg.headers["location"] == "/guide/28-spatial-canvas.md"

    # Static docs/guide/index.html has canonical + data-doc-uri script hook and zero inline on*=
    static_guide = (REPO_ROOT / "docs" / "guide" / "index.html").read_text(encoding="utf-8")
    assert "updateCanonicalMetadata" in static_guide
    assert "https://docs.sempkm.metacoding.io/guide/" in static_guide
    assert 'data-doc-uri' in static_guide


# ---------------------------------------------------------------------------
# 2. Selector-First Fuzzy Re-Anchoring & Passage Rewritten Detection
# ---------------------------------------------------------------------------


def test_reanchor_doc_annotation_exact_disambiguation_fuzzy_and_rewritten():
    md = (
        "# Chapter 50: Federation\n\n"
        "## Syncing\n"
        "Alpha section: Pull-based sync fetches changes from a remote instance since your last sync.\n\n"
        "Beta section: Pull-based sync fetches changes from a remote instance since your last sync.\n\n"
        "## Security\n"
        "Inbound notifications must carry a valid HTTP Message Signature verified against published Ed25519 keys.\n"
    )

    # 1. Exact match with prefix disambiguation picks second occurrence
    exact_res = reanchor_doc_annotation(
        md,
        exact="Pull-based sync fetches changes from a remote instance",
        prefix="Beta section: ",
        suffix=" since your last sync.",
        annotation_commit="commit-1",
        current_commit="commit-1",
    )
    assert exact_res["anchor_status"] == "exact"
    assert exact_res["score"] == 1.0
    assert exact_res["heading"] == "Syncing"
    assert md[exact_res["start"] - 14 : exact_res["start"]] == "Beta section: "

    # 2. Minor edit across commits -> fuzzy_reanchored (>= 0.78)
    fuzzy_res = reanchor_doc_annotation(
        md,
        exact="Inbound notifications must carry a valid HTTP Message Signature verified with published Ed25519 keys.",
        prefix="",
        suffix="",
        annotation_commit="commit-1",
        current_commit="commit-2",
    )
    assert fuzzy_res["anchor_status"] == "fuzzy_reanchored"
    assert fuzzy_res["score"] >= 0.78
    assert fuzzy_res["heading"] == "Security"

    # 3. Substantially rewritten passage across commits -> passage_rewritten
    rewritten_res = reanchor_doc_annotation(
        md,
        exact="Legacy WebSockets push real-time binary deltas directly without signatures.",
        prefix="",
        suffix="",
        annotation_commit="commit-old",
        current_commit="commit-new",
    )
    assert rewritten_res["anchor_status"] == "passage_rewritten"
    assert rewritten_res["label"] == PASSAGE_REWRITTEN_LABEL
    assert rewritten_res["score"] < 0.78
    assert rewritten_res["commit_drifted"] is True


# ---------------------------------------------------------------------------
# 3. Sync Normalization, Opt-In Sharing Isolation, Clustering, Reply & Close
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_full_beta_docs_annotation_feedback_loop_api_and_ui(tmp_path: Path):
    engine, session_factory = await _make_db_session_factory(tmp_path)
    user1 = _make_user("beta1@example.com", role="owner")
    user2 = _make_user("maintainer@example.com", role="owner")
    ts = InMemoryTriplestoreClient()
    label_svc = MagicMock()
    label_svc.invalidate = MagicMock()
    val_queue = MagicMock()
    val_queue.enqueue = AsyncMock()
    shapes_svc = _shapes_service_mock()

    # Seed a private PKM note and a non-doc research annotation to verify strict share isolation
    cur_g = URIRef(CURRENT_GRAPH)
    private_note_iri = "https://example.org/data/Note/private-journal-1"
    ts.dataset.add((URIRef(private_note_iri), RDF.type, URIRef("urn:sempkm:model:basic-pkm:Note"), cur_g))
    ts.dataset.add((URIRef(private_note_iri), URIRef("http://purl.org/dc/terms/title"), Literal("Private Journal Secret"), cur_g))

    app = FastAPI()
    app.add_middleware(CSPMiddleware)
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters["asset_url"] = lambda name: f"/static/{name}"
    app.state.templates = templates
    current_actor = {"user": user1}
    app.dependency_overrides[get_current_user] = lambda: current_actor["user"]
    app.dependency_overrides[require_role("owner", "member")] = lambda: current_actor["user"]
    app.dependency_overrides[get_triplestore_client] = lambda: ts
    app.dependency_overrides[get_label_service] = lambda: label_svc
    app.dependency_overrides[get_shapes_service] = lambda: shapes_svc
    app.dependency_overrides[get_validation_queue] = lambda: val_queue

    async def _override_db():
        async with session_factory() as s:
            yield s

    app.dependency_overrides[get_db_session] = _override_db
    app.include_router(hypothesis_api_router)
    app.include_router(hypothesis_browser_router)

    # Two overlapping annotations on 50-federation (Syncing) from 2 distinct reporters,
    # one rewritten passage on 28-spatial-canvas from an older commit, and one non-doc paper annotation.
    fixtures = [
        _doc_annotation_fixture(
            "doc-ann-1",
            uri="http://localhost:4040/guide/51-federation.md",
            exact="Sync is a pull: your instance asks a remote member's instance for everything that changed in the shared graph since your last sync.",
            text="Does this also sync deleted edges?",
            user="acct:alice@hypothes.is",
            docs_commit="commit-live",
        ),
        _doc_annotation_fixture(
            "doc-ann-2",
            uri="https://docs.sempkm.metacoding.io/guide/federation",
            exact="your instance asks a remote member's instance for everything that changed in the shared graph",
            text="Should clarify pull frequency here.",
            user="acct:bob@hypothes.is",
            docs_commit="commit-live",
        ),
        _doc_annotation_fixture(
            "doc-ann-rewritten",
            uri="http://localhost:4040/docs/guide/index.html#27-spatial-canvas",
            exact="Completely obsolete paragraph removed in v3 rewrite with zero overlap.",
            text="Old canvas instructions were confusing.",
            user="acct:carol@hypothes.is",
            docs_commit="commit-ancient-000",
        ),
        _doc_annotation_fixture(
            "paper-ann-private",
            uri="https://doi.org/10.5555/private-research",
            exact="Confidential paper quote.",
            text="Should never be shared as docs feedback.",
            user="acct:alice@hypothes.is",
        ),
    ]

    try:
        async with session_factory() as db:
            db.add_all([user1, user2])
            await db.commit()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            sync_resp = await ac.post(
                "/api/hypothesis/sync",
                json={"fixture_annotations": fixtures, "docs_commit": "commit-live"},
            )
            assert sync_resp.status_code == 200
            assert sync_resp.json()["created"] == 4

            # Verify canonical doc URN and docsCommit stamped in RDF
            svc = HypothesisSyncService(
                client=ts,  # type: ignore[arg-type]
                label_service=label_svc,
                shapes_service=shapes_svc,
                validation_queue=val_queue,
            )
            anns = await svc.list_annotations()
            by_id = {a["hypothesis_id"]: a for a in anns}
            assert by_id["doc-ann-1"]["doc_uri"] == "urn:sempkm:doc:federation"
            assert by_id["doc-ann-1"]["doc_slug"] == "federation"
            assert by_id["doc-ann-1"]["docs_commit"] == "commit-live"
            assert by_id["doc-ann-rewritten"]["doc_uri"] == "urn:sempkm:doc:spatial-canvas"
            assert by_id["doc-ann-rewritten"]["docs_commit"] == "commit-ancient-000"
            assert by_id["paper-ann-private"]["doc_uri"] == ""

            # Inject a private link onto doc-ann-1 in CURRENT_GRAPH to verify share strips private links
            doc_ann_1_iri = by_id["doc-ann-1"]["iri"]
            ts.dataset.add((URIRef(doc_ann_1_iri), URIRef(RES_ANNOTATED_RESOURCE), URIRef(private_note_iri), cur_g))

            # Refuses private PKM note IRI and non-doc annotation IRI
            bad_share = await ac.post(
                "/api/hypothesis/docs-feedback/share",
                json={"annotation_iris": [private_note_iri]},
            )
            assert bad_share.status_code == 400

            bad_share_paper = await ac.post(
                "/api/hypothesis/docs-feedback/share",
                json={"annotation_iris": [by_id["paper-ann-private"]["iri"]]},
            )
            assert bad_share_paper.status_code == 400

            # Opt-in share ONLY consented doc annotations (with non-fatal LDN failure)
            with patch(
                "app.hypothesis.doc_feedback.FederationService.send_notification",
                new=AsyncMock(side_effect=RuntimeError("offline local dev inbox")),
            ):
                share_resp = await ac.post(
                    "/api/hypothesis/docs-feedback/share",
                    json={
                        "annotation_iris": [
                            doc_ann_1_iri,
                            by_id["doc-ann-2"]["iri"],
                            by_id["doc-ann-rewritten"]["iri"],
                        ],
                        "maintainer_webid": "maintainer@docs.sempkm.metacoding.io",
                        "notify_maintainer": True,
                    },
                )
            assert share_resp.status_code == 200
            sj = share_resp.json()
            assert sj["shared_count"] == 3
            shared_graph_iri = sj["shared_graph_iri"]
            assert shared_graph_iri.startswith("urn:sempkm:shared:docs-feedback-")
            assert sj["ldn_status"] == "failed_non_fatal"

            # Verify shared graph contains ONLY doc annotation + selector triples, ZERO private PKM triples
            shared_g = ts.dataset.graph(URIRef(shared_graph_iri))
            shared_subjects = {str(s) for s in shared_g.subjects()}
            assert private_note_iri not in shared_subjects
            assert by_id["paper-ann-private"]["iri"] not in shared_subjects
            assert (
                URIRef(doc_ann_1_iri),
                URIRef(RES_ANNOTATED_RESOURCE),
                URIRef(private_note_iri),
            ) not in shared_g
            assert (
                URIRef(doc_ann_1_iri),
                URIRef(SEMPKM_DOC_URI),
                URIRef("urn:sempkm:doc:federation"),
            ) in shared_g

            # Cluster triage: 2 reporters on federation##Syncing rank #1, rewritten canvas passage #2
            current_actor["user"] = user2
            clusters_resp = await ac.get(
                "/api/hypothesis/docs-feedback/clusters",
                params={"current_commit": "commit-live"},
            )
            assert clusters_resp.status_code == 200
            cj = clusters_resp.json()
            assert cj["total_clusters"] == 2
            top_cluster = cj["clusters"][0]
            assert top_cluster["doc_slug"] == "federation"
            assert top_cluster["reporter_count"] == 2
            assert top_cluster["annotation_count"] == 2
            assert top_cluster["anchor_status"] == "exact"
            assert top_cluster["is_shared"] is True

            rewritten_cluster = cj["clusters"][1]
            assert rewritten_cluster["doc_slug"] == "spatial-canvas"
            assert rewritten_cluster["anchor_status"] == "passage_rewritten"
            assert rewritten_cluster["anchor_label"] == PASSAGE_REWRITTEN_LABEL

            # Maintainer replies to top cluster (oa:replying) -> status becomes 'responded'
            cid = top_cluster["cluster_id"]
            reply_resp = await ac.post(
                f"/api/hypothesis/docs-feedback/clusters/{cid}/respond",
                json={"body": "Yes, tombstones and deletes sync via RDF Patch."},
            )
            assert reply_resp.status_code == 201
            rj = reply_resp.json()
            assert rj["status"] == "responded"
            assert (
                URIRef(rj["reply_iri"]),
                URIRef(OA_MOTIVATED_BY),
                URIRef(OA_REPLYING),
            ) in ts.dataset.graph(cur_g)

            # Invalid status rejected
            bad_status = await ac.post(
                f"/api/hypothesis/docs-feedback/clusters/{cid}/status",
                json={"status": "bogus_state"},
            )
            assert bad_status.status_code == 400

            # Transition rewritten cluster to closed
            rcid = rewritten_cluster["cluster_id"]
            close_resp = await ac.post(
                f"/api/hypothesis/docs-feedback/clusters/{rcid}/status",
                json={"status": "closed"},
            )
            assert close_resp.status_code == 200
            assert close_resp.json()["status"] == "closed"

            # Strict-CSP htmx dashboard renders ranked clusters, reply, and Verify & Close badge
            ui_resp = await ac.get(
                "/browser/hypothesis/docs-feedback",
                params={"current_commit": "commit-live"},
            )
            assert ui_resp.status_code == 200
            assert "script-src 'self' 'nonce-" in ui_resp.headers["content-security-policy"]
            assert "'unsafe-inline'" not in ui_resp.headers["content-security-policy"].split("style-src")[0]
            assert "Passage Rewritten — Verify &amp; Close" in ui_resp.text
            assert "Yes, tombstones and deletes sync via RDF Patch." in ui_resp.text
            assert "docs-feedback-cluster-card" in ui_resp.text
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_guide_article_rejects_path_traversal_and_escapes_outside_guide_dir():
    """Regression: resolve_guide_filename and GET /guide/{filename} must reject '..' traversal."""
    assert resolve_guide_filename("../../README.md", []) == (None, False)
    assert resolve_guide_filename("../../README", []) == (None, False)
    assert resolve_guide_filename("..%2F..%2Fetc%2Fpasswd", []) == (None, False)

    user = _make_user()
    app = FastAPI()
    app.add_middleware(CSPMiddleware)
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters["asset_url"] = lambda name: f"/static/{name}"
    app.state.templates = templates
    app.dependency_overrides[get_current_user] = lambda: user
    app.include_router(shell_router)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        for trav in (
            "/guide/..%2F..%2Fetc%2Fpasswd",
            "/guide/..%5C..%5Cetc%5Cpasswd",
            "/guide/..%2F..%2FREADME.md",
        ):
            r = await ac.get(trav)
            assert r.status_code in (400, 404), f"{trav} returned {r.status_code}"
