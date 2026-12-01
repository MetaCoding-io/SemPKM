"""Unit and integration tests for Hypothes.is integration (res-hyp / GH #121).

Covers:
- Async httpx HypothesisClient pagination, incremental cutoff, Bearer auth, and SSRF guard
- Encrypted per-user config persistence in SQLite UserSetting (token masked on read)
- W3C Web Annotation RDF mapping (oa:Annotation, oa:SpecificResource,
  oa:TextQuoteSelector exact/prefix/suffix, oa:TextPositionSelector start/end,
  bpkm:tags, res:targetUri, sempkm:hypothesisId) via EventStore / CommandDispatcher
- Idempotent deduplication on re-sync (unchanged skipped, updated patched in place)
- Auto-linking annotations to res:Paper, zk:Source, and schema:Article by URL/DOI/arXiv
- One-click Promote to Claim & Promote to Evidence + Paper Reader integration
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import Dataset, URIRef
from rdflib.namespace import RDF, XSD
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User, UserSetting
from app.browser import router as browser_router_module
from app.db.base import Base
from app.db.session import get_db_session
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.hypothesis import hypothesis_api_router, hypothesis_browser_router
from app.hypothesis.client import (
    HypothesisClient,
    normalize_hypothesis_user,
    parse_hypothesis_annotation,
    validate_hypothesis_base_url,
)
from app.hypothesis.schemas import (
    HypothesisConfigUpdate,
    HypothesisSyncRequest,
    PromoteAnnotationRequest,
)
from app.hypothesis.service import (
    BPKM_TAGS,
    OA_ANNOTATION,
    OA_BODY_VALUE,
    OA_END,
    OA_EXACT,
    OA_HAS_SELECTOR,
    OA_HAS_SOURCE,
    OA_HAS_TARGET,
    OA_PREFIX,
    OA_SPECIFIC_RESOURCE,
    OA_START,
    OA_SUFFIX,
    OA_TEXT_POSITION_SELECTOR,
    OA_TEXT_QUOTE_SELECTOR,
    RES_ANNOTATED_RESOURCE,
    RES_PROMOTED_CLAIM,
    RES_PROMOTED_EVIDENCE,
    RES_TARGET_URI,
    SCHEMA_ARTICLE,
    SCHEMA_URL,
    SEMPKM_HYPOTHESIS_ID,
    ZK_SOURCE,
    HypothesisSyncService,
    get_decrypted_hypothesis_token,
    get_hypothesis_config,
    normalize_match_keys,
    save_hypothesis_config,
)
from app.browser.research import (
    RES_CLAIM,
    RES_DOI,
    RES_EVIDENCE,
    RES_EXTRACTED_FROM,
    RES_FROM_PAPER,
    RES_PAPER,
    RES_REFUTES,
    RES_SOURCE,
    RES_STATEMENT,
    RES_SUPPORTS,
    RES_TITLE,
)
from app.rdf.namespaces import CURRENT_GRAPH
from app.services.shapes import NodeShapeForm, PropertyShape

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"


def _make_user(role: str = "owner") -> User:
    return User(id=uuid.uuid4(), email="hyp-researcher@example.com", role=role)


def _sample_annotation(
    ann_id: str = "hyp-ann-1",
    *,
    uri: str = "https://doi.org/10.5555/hyp-paper-2025",
    text: str = "Split-pane reading reduces context switching.",
    exact: str = "Task time dropped by 32% when researchers extracted claims inside a split-pane reader.",
    prefix: str = "Section 3: ",
    suffix: str = " across 24 participants.",
    start: int = 120,
    end: int = 205,
    tags: list[str] | None = None,
    updated: str = "2026-03-01T14:30:00+00:00",
    created: str = "2026-03-01T14:20:00+00:00",
) -> dict:
    return {
        "id": ann_id,
        "created": created,
        "updated": updated,
        "user": "acct:alice@hypothes.is",
        "uri": uri,
        "text": text,
        "tags": tags if tags is not None else ["research", "evaluation"],
        "group": "__world__",
        "document": {
            "title": ["Split-Pane Research Paper"],
            "link": [{"href": uri}],
        },
        "target": [
            {
                "source": uri,
                "selector": [
                    {
                        "type": "TextQuoteSelector",
                        "exact": exact,
                        "prefix": prefix,
                        "suffix": suffix,
                    },
                    {
                        "type": "TextPositionSelector",
                        "start": start,
                        "end": end,
                    },
                ],
            }
        ],
    }


class InMemoryTriplestoreClient:
    """SPARQL 1.1 Query & Update backed by rdflib.Dataset for faithful E2E-like unit tests."""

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
                    b[vname] = {"value": str(val)}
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


def _shapes_service_mock() -> MagicMock:
    ann_form = NodeShapeForm(
        shape_iri="urn:sempkm:model:research:AnnotationShape",
        target_class=OA_ANNOTATION,
        label="Annotation Shape",
        properties=[
            PropertyShape(path=RES_TARGET_URI, name="Target URI", datatype=str(XSD.anyURI), max_count=1),
            PropertyShape(path=RES_ANNOTATED_RESOURCE, name="Annotated Resource", node_kind="http://www.w3.org/ns/shacl#IRI"),
            PropertyShape(path=RES_PROMOTED_CLAIM, name="Promoted Claim", target_class=RES_CLAIM, node_kind="http://www.w3.org/ns/shacl#IRI"),
            PropertyShape(path=RES_PROMOTED_EVIDENCE, name="Promoted Evidence", target_class=RES_EVIDENCE, node_kind="http://www.w3.org/ns/shacl#IRI"),
            PropertyShape(path=OA_HAS_TARGET, name="Target", node_kind="http://www.w3.org/ns/shacl#IRI"),
        ],
    )
    claim_form = NodeShapeForm(
        shape_iri="urn:sempkm:model:research:ClaimShape",
        target_class=RES_CLAIM,
        label="Claim Shape",
        properties=[
            PropertyShape(path=RES_STATEMENT, name="Statement", datatype=str(XSD.string), min_count=1, max_count=1),
            PropertyShape(path=RES_EXTRACTED_FROM, name="Extracted From", target_class=RES_PAPER, max_count=1),
        ],
    )
    ev_form = NodeShapeForm(
        shape_iri="urn:sempkm:model:research:EvidenceShape",
        target_class=RES_EVIDENCE,
        label="Evidence Shape",
        properties=[
            PropertyShape(path=RES_SUPPORTS, name="Supports", target_class=RES_CLAIM),
            PropertyShape(path=RES_REFUTES, name="Refutes", target_class=RES_CLAIM),
            PropertyShape(path=RES_FROM_PAPER, name="From Paper", target_class=RES_PAPER, max_count=1),
        ],
    )

    async def _get_form(type_iri: str):
        return {
            OA_ANNOTATION: ann_form,
            RES_CLAIM: claim_form,
            RES_EVIDENCE: ev_form,
        }.get(type_iri)

    async def _get_props_for_types(type_iris: list[str]):
        merged: dict[str, PropertyShape] = {}
        for ti in type_iris:
            form = await _get_form(ti)
            if form:
                for p in form.properties:
                    merged.setdefault(p.path, p)
        return merged

    svc = MagicMock()
    svc.get_form_for_type = AsyncMock(side_effect=_get_form)
    svc.get_property_shapes_for_types = AsyncMock(side_effect=_get_props_for_types)
    return svc


async def _make_db_session_factory(tmp_path: Path):
    db_path = tmp_path / "hyp_test.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    return engine, session_factory


# ---------------------------------------------------------------------------
# 1. Client, Parser & SSRF Guard Tests
# ---------------------------------------------------------------------------


def test_normalize_hypothesis_user_and_parsers():
    assert normalize_hypothesis_user("alice") == "acct:alice@hypothes.is"
    assert normalize_hypothesis_user("acct:bob@hypothes.is") == "acct:bob@hypothes.is"
    assert normalize_hypothesis_user("carol@example.org") == "acct:carol@example.org"
    assert normalize_hypothesis_user("") == ""

    raw = _sample_annotation("ann-parse-1")
    parsed = parse_hypothesis_annotation(raw)
    assert parsed.id == "ann-parse-1"
    assert parsed.exact.startswith("Task time dropped")
    assert parsed.prefix == "Section 3: "
    assert parsed.suffix == " across 24 participants."
    assert parsed.start == 120
    assert parsed.end == 205
    assert parsed.tags == ["research", "evaluation"]


def test_ssrf_guard_blocks_private_and_invalid_urls():
    for bad_url in (
        "http://localhost:9999/api",
        "http://127.0.0.1/api",
        "http://169.254.169.254/latest/meta-data/",
        "ftp://hypothes.is/api",
        "file:///etc/passwd",
    ):
        with pytest.raises(ValueError, match="SSRF blocked"):
            validate_hypothesis_base_url(bad_url)

    with patch("app.security.ssrf.socket.getaddrinfo") as mock_dns:
        mock_dns.return_value = [(2, 1, 6, "", ("93.184.216.34", 443))]
        assert validate_hypothesis_base_url("") == "https://hypothes.is/api"
        assert validate_hypothesis_base_url("https://hypothes.is/api/") == "https://hypothes.is/api"


@pytest.mark.asyncio
async def test_client_incremental_pagination_and_cutoff():
    seen_requests: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        params = dict(request.url.params)
        seen_requests.append((request.headers.get("authorization", ""), params))
        offset = int(params.get("offset", "0"))
        if offset == 0:
            return httpx.Response(
                200,
                json={
                    "total": 4,
                    "rows": [
                        _sample_annotation("ann-4", updated="2026-03-04T10:00:00+00:00"),
                        _sample_annotation("ann-3", updated="2026-03-03T10:00:00+00:00"),
                    ],
                },
            )
        return httpx.Response(
            200,
            json={
                "total": 4,
                "rows": [
                    _sample_annotation("ann-2", updated="2026-03-02T10:00:00+00:00"),
                    _sample_annotation("ann-1", updated="2026-02-01T10:00:00+00:00"),  # before cutoff
                ],
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as mock_http:
        client = HypothesisClient(
            api_base_url="https://hypothes.is/api",
            api_token="secret-hyp-token",
            http_client=mock_http,
            validate_url=False,
        )
        items, pages = await client.search_annotations(
            user="alice",
            since="2026-03-01T00:00:00+00:00",
            page_size=2,
            max_pages=5,
            incremental=True,
        )

    assert pages == 2
    assert [i.id for i in items] == ["ann-4", "ann-3", "ann-2"]
    assert seen_requests[0][0] == "Bearer secret-hyp-token"
    assert seen_requests[0][1]["user"] == "acct:alice@hypothes.is"
    assert seen_requests[0][1]["sort"] == "updated"
    assert seen_requests[0][1]["order"] == "desc"


# ---------------------------------------------------------------------------
# 2. Config Persistence, Token Encryption, RDF Sync & Auto-Linking Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_config_encryption_and_masking(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-hypothesis-encryption-32b")
    engine, session_factory = await _make_db_session_factory(tmp_path)
    user = _make_user()

    try:
        async with session_factory() as db:
            db.add(user)
            await db.commit()

            with patch("app.security.ssrf.socket.getaddrinfo") as mock_dns:
                mock_dns.return_value = [(2, 1, 6, "", ("93.184.216.34", 443))]
                cfg = await save_hypothesis_config(
                    user.id,
                    HypothesisConfigUpdate(
                        username="alice",
                        group="__world__",
                        api_base_url="https://hypothes.is/api",
                        api_token="hyp_secret_token_value",
                    ),
                    db,
                )
            assert cfg.token_set is True
            assert cfg.username == "alice"
            assert "hyp_secret_token_value" not in cfg.model_dump_json()

            # Verify stored SQLite value is Fernet ciphertext, not plaintext
            from sqlalchemy import select
            row = (
                await db.execute(
                    select(UserSetting).where(
                        UserSetting.user_id == user.id,
                        UserSetting.key == "hypothesis.api_token_enc",
                    )
                )
            ).scalar_one()
            assert row.value != "hyp_secret_token_value"
            assert await get_decrypted_hypothesis_token(user.id, db) == "hyp_secret_token_value"

            masked = await get_hypothesis_config(user.id, db)
            assert masked.token_set is True
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_sync_rdf_mapping_idempotency_autolink_and_promote(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-hypothesis-sync-tests")
    engine, session_factory = await _make_db_session_factory(tmp_path)
    user = _make_user()
    ts = InMemoryTriplestoreClient()
    label_svc = MagicMock()
    label_svc.invalidate = MagicMock()
    val_queue = MagicMock()
    val_queue.enqueue = AsyncMock()
    shapes_svc = _shapes_service_mock()

    # Seed Paper, zk:Source, and schema:Article in urn:sempkm:current
    paper_iri = "https://example.org/data/Paper/p-1"
    source_iri = "https://example.org/data/Source/s-1"
    article_iri = "https://example.org/data/Article/a-1"
    cur_g = URIRef(CURRENT_GRAPH)
    ts.dataset.add((URIRef(paper_iri), RDF.type, URIRef(RES_PAPER), cur_g))
    ts.dataset.add((URIRef(paper_iri), URIRef(RES_DOI), URIRef("https://doi.org/10.5555/hyp-paper-2025"), cur_g))
    ts.dataset.add((URIRef(source_iri), RDF.type, URIRef(ZK_SOURCE), cur_g))
    ts.dataset.add((URIRef(source_iri), URIRef(SCHEMA_URL), URIRef("https://notes.example.org/deep-work"), cur_g))
    ts.dataset.add((URIRef(article_iri), RDF.type, URIRef(SCHEMA_ARTICLE), cur_g))
    ts.dataset.add((URIRef(article_iri), URIRef(SCHEMA_URL), URIRef("https://blog.example.org/rdf-pkm"), cur_g))

    svc = HypothesisSyncService(
        client=ts,  # type: ignore[arg-type]
        label_service=label_svc,
        shapes_service=shapes_svc,
        validation_queue=val_queue,
    )

    fixtures = [
        _sample_annotation("ann-paper", uri="http://dx.doi.org/10.5555/hyp-paper-2025"),
        _sample_annotation("ann-source", uri="https://notes.example.org/deep-work/", text="Good framing"),
        _sample_annotation("ann-article", uri="https://blog.example.org/rdf-pkm#section-2", text="Useful graph tip"),
    ]

    try:
        async with session_factory() as db:
            db.add(user)
            await db.commit()

            # 1. Initial sync creates 3 oa:Annotation objects and auto-links all 3 types
            res1 = await svc.sync_annotations(
                user_id=user.id,
                user_role=user.role,
                db=db,
                req=HypothesisSyncRequest(fixture_annotations=fixtures),
            )
            assert res1.fetched == 3
            assert res1.created == 3
            assert res1.updated == 0
            assert res1.linked == 3
            assert res1.event_iri is not None

            listed = await svc.list_annotations()
            assert len(listed) == 3
            by_id = {a["hypothesis_id"]: a for a in listed}
            assert paper_iri in by_id["ann-paper"]["linked_resources"]
            assert source_iri in by_id["ann-source"]["linked_resources"]
            assert article_iri in by_id["ann-article"]["linked_resources"]
            assert by_id["ann-paper"]["exact"].startswith("Task time dropped")
            assert by_id["ann-paper"]["prefix"] == "Section 3: "
            assert by_id["ann-paper"]["suffix"] == " across 24 participants."
            assert by_id["ann-paper"]["start"] == 120
            assert by_id["ann-paper"]["end"] == 205
            assert set(by_id["ann-paper"]["tags"]) == {"research", "evaluation"}

            # Verify W3C OA selector triples in CURRENT_GRAPH
            ann_paper_iri = by_id["ann-paper"]["iri"]
            g_cur = ts.dataset.graph(cur_g)
            targets = list(g_cur.objects(URIRef(ann_paper_iri), URIRef(OA_HAS_TARGET)))
            assert len(targets) == 1
            selectors = list(g_cur.objects(targets[0], URIRef(OA_HAS_SELECTOR)))
            assert len(selectors) == 2

            # 2. Idempotent re-sync skips unchanged annotations (no duplicates!)
            res2 = await svc.sync_annotations(
                user_id=user.id,
                user_role=user.role,
                db=db,
                req=HypothesisSyncRequest(fixture_annotations=fixtures),
            )
            assert res2.fetched == 3
            assert res2.created == 0
            assert res2.updated == 0
            assert res2.skipped == 3
            assert res2.event_iri is None
            assert len(await svc.list_annotations()) == 3

            # 3. Updating one annotation updates it in place without creating duplicates
            modified_fixtures = list(fixtures)
            modified_fixtures[0] = _sample_annotation(
                "ann-paper",
                uri="https://doi.org/10.5555/hyp-paper-2025",
                text="Updated analytical insight.",
                updated="2026-03-02T09:00:00+00:00",
            )
            res3 = await svc.sync_annotations(
                user_id=user.id,
                user_role=user.role,
                db=db,
                req=HypothesisSyncRequest(fixture_annotations=modified_fixtures),
            )
            assert res3.created == 0
            assert res3.updated == 1
            assert res3.skipped == 2
            listed_after = await svc.list_annotations(resource_iri=paper_iri)
            assert len(listed_after) == 1
            assert listed_after[0]["comment"] == "Updated analytical insight."

            # 4. Promote annotation to Claim (also creates supporting Evidence from exact quote!)
            prom_claim = await svc.promote_annotation(
                user_id=user.id,
                user_role=user.role,
                req=PromoteAnnotationRequest(
                    annotation_iri=ann_paper_iri,
                    target_type="claim",
                    paper_iri=paper_iri,
                ),
            )
            assert prom_claim.claim_iri is not None
            assert prom_claim.evidence_iri is not None
            assert (
                URIRef(prom_claim.claim_iri),
                URIRef(RES_EXTRACTED_FROM),
                URIRef(paper_iri),
            ) in ts.dataset.graph(cur_g)
            assert (
                URIRef(ann_paper_iri),
                URIRef(RES_PROMOTED_CLAIM),
                URIRef(prom_claim.claim_iri),
            ) in ts.dataset.graph(cur_g)

            # 5. Promote annotation to Evidence linked to existing Claim
            prom_ev = await svc.promote_annotation(
                user_id=user.id,
                user_role=user.role,
                req=PromoteAnnotationRequest(
                    annotation_iri=ann_paper_iri,
                    target_type="evidence",
                    paper_iri=paper_iri,
                    claim_iri=prom_claim.claim_iri,
                    polarity="refutes",
                ),
            )
            assert prom_ev.evidence_iri is not None
            assert (
                URIRef(prom_ev.evidence_iri),
                URIRef(RES_REFUTES),
                URIRef(prom_claim.claim_iri),
            ) in ts.dataset.graph(cur_g)
            assert (
                URIRef(prom_ev.evidence_iri),
                URIRef(RES_FROM_PAPER),
                URIRef(paper_iri),
            ) in ts.dataset.graph(cur_g)
            assert (
                URIRef(ann_paper_iri),
                URIRef(RES_PROMOTED_EVIDENCE),
                URIRef(prom_ev.evidence_iri),
            ) in ts.dataset.graph(cur_g)
    finally:
        await engine.dispose()


# ---------------------------------------------------------------------------
# 3. FastAPI Router & Paper Reader Integration Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_hypothesis_routers_and_paper_reader_sidebar(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-hypothesis-router")
    engine, session_factory = await _make_db_session_factory(tmp_path)
    user = _make_user()
    ts = InMemoryTriplestoreClient()
    label_svc = MagicMock()
    label_svc.invalidate = MagicMock()
    label_svc.resolve_batch = AsyncMock(return_value={})
    val_queue = MagicMock()
    val_queue.enqueue = AsyncMock()
    shapes_svc = _shapes_service_mock()

    paper_iri = "https://example.org/data/Paper/reader-hyp-1"
    cur_g = URIRef(CURRENT_GRAPH)
    ts.dataset.add((URIRef(paper_iri), RDF.type, URIRef(RES_PAPER), cur_g))
    ts.dataset.add((URIRef(paper_iri), URIRef(RES_TITLE), URIRef("https://example.org/paper") if False else __import__("rdflib").Literal("Hypothesis Reader Paper"), cur_g))
    ts.dataset.add((URIRef(paper_iri), URIRef(RES_DOI), URIRef("https://doi.org/10.5555/reader-hyp-1"), cur_g))

    app = FastAPI()
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters["urlencode"] = lambda v: str(v)
    app.state.templates = templates
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[require_role("owner", "member")] = lambda: user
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
    app.include_router(browser_router_module.router)

    try:
        async with session_factory() as db:
            db.add(user)
            await db.commit()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # SSRF URL rejected on config update
            bad_cfg = await ac.put(
                "/api/hypothesis/config",
                json={"username": "alice", "api_base_url": "http://127.0.0.1:9999/api"},
            )
            assert bad_cfg.status_code == 400
            assert "SSRF blocked" in bad_cfg.json()["detail"]

            # Valid config saved & masked
            with patch("app.security.ssrf.socket.getaddrinfo") as mock_dns:
                mock_dns.return_value = [(2, 1, 6, "", ("93.184.216.34", 443))]
                good_cfg = await ac.put(
                    "/api/hypothesis/config",
                    json={
                        "username": "alice",
                        "group": "__world__",
                        "api_base_url": "https://hypothes.is/api",
                        "api_token": "tok-12345",
                    },
                )
            assert good_cfg.status_code == 200
            assert good_cfg.json()["token_set"] is True
            assert "tok-12345" not in good_cfg.text

            # Sync via fixture_annotations
            sync_resp = await ac.post(
                "/api/hypothesis/sync",
                json={
                    "fixture_annotations": [
                        _sample_annotation(
                            "ann-router-1",
                            uri="https://doi.org/10.5555/reader-hyp-1",
                            text="Highlight note from router test",
                        )
                    ]
                },
            )
            assert sync_resp.status_code == 200
            sj = sync_resp.json()
            assert sj["created"] == 1
            assert sj["linked"] == 1

            # List annotations filtered by paper_iri
            list_resp = await ac.get(f"/api/hypothesis/annotations?paper_iri={paper_iri}")
            assert list_resp.status_code == 200
            lj = list_resp.json()
            assert lj["total"] == 1
            ann_iri = lj["annotations"][0]["iri"]

            # Paper Reader includes Annotations tab + Promote buttons
            reader_resp = await ac.get(f"/browser/research/reader?iri={paper_iri}")
            assert reader_resp.status_code == 200
            assert "extract-tab-annotations" in reader_resp.text
            assert "Highlight note from router test" in reader_resp.text
            assert "promote-to-claim-btn" in reader_resp.text
            assert "promote-to-evidence-btn" in reader_resp.text

            # Browser promote endpoint promotes annotation to Claim
            prom_resp = await ac.post(
                "/browser/hypothesis/promote",
                json={
                    "annotation_iri": ann_iri,
                    "target_type": "claim",
                    "paper_iri": paper_iri,
                },
            )
            assert prom_resp.status_code == 201
            pj = prom_resp.json()
            assert pj["claim_iri"]
            assert pj["evidence_iri"]

            # Settings partial renders cleanly
            settings_resp = await ac.get("/browser/hypothesis/settings")
            assert settings_resp.status_code == 200
            assert "hypothesis-settings-form" in settings_resp.text
    finally:
        await engine.dispose()
