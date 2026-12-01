"""Unit and integration tests for Research Workflow (GH #98):
- DOI / arXiv / PDF identifier normalization and parsers
- Deterministic offline PDF metadata + FlateDecode text extraction
- Mocked Crossref / arXiv HTTP transport + fixture injection
- Event-sourced res:Paper import, PDF serving, Split-Pane Paper Reader,
  and inline res:Claim / res:Evidence creation & linking
"""

from __future__ import annotations

import json
import uuid
import zlib
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import Literal, URIRef
from rdflib.namespace import RDF, XSD

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.browser import router as browser_router_module
from app.browser.research import (
    DCTERMS_CREATED,
    RES_ABSTRACT,
    RES_AUTHORS,
    RES_CLAIM,
    RES_CONFIDENCE,
    RES_DESCRIPTION,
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
    RES_VENUE,
    RES_YEAR,
    SEMPKM_BODY,
    detect_identifier_kind,
    extract_pdf_metadata_and_text,
    fetch_arxiv_metadata,
    fetch_crossref_metadata,
    normalize_arxiv_id,
    normalize_doi,
    parse_arxiv_atom,
    parse_crossref_message,
)
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.services.shapes import NodeShapeForm, PropertyShape

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"


def _make_user(role: str = "owner") -> User:
    return User(id=uuid.uuid4(), email="researcher@example.com", role=role)


def build_minimal_pdf(
    *,
    title: str = "Semantic Knowledge Extraction",
    author: str = "Ada Lovelace",
    subject: str = "A study on structured knowledge extraction.",
    creation_date: str = "D:20250415120000Z",
    body_lines: list[str] | None = None,
    compress: bool = True,
) -> bytes:
    """Build a valid single-page PDF in memory with Info dict and text stream."""
    lines = body_lines or [
        title,
        "Abstract",
        "Structured knowledge graphs improve scholarly synthesis. DOI: 10.5555/sempkm-2025.",
        "1. Introduction",
        "Researchers extract claims and empirical evidence from academic literature.",
    ]
    stream_cmds = ["BT", "/F1 12 Tf", "72 720 Td"]
    for idx, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        if idx > 0:
            stream_cmds.append("0 -18 Td")
        stream_cmds.append(f"({escaped}) Tj")
    stream_cmds.append("ET")
    raw_stream = "\n".join(stream_cmds).encode("latin-1")

    if compress:
        stream_data = zlib.compress(raw_stream)
        stream_dict = f"<< /Length {len(stream_data)} /Filter /FlateDecode >>"
    else:
        stream_data = raw_stream
        stream_dict = f"<< /Length {len(stream_data)} >>"

    info_esc = lambda s: s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R >>\nendobj\n",
        stream_dict.encode("ascii") + b"\nstream\n" + stream_data + b"\nendstream\n",
        (
            f"5 0 obj\n<< /Title ({info_esc(title)}) /Author ({info_esc(author)}) "
            f"/Subject ({info_esc(subject)}) /CreationDate ({info_esc(creation_date)}) >>\nendobj\n"
        ).encode("utf-8"),
    ]
    objects[3] = b"4 0 obj\n" + objects[3] + b"endobj\n"

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info 5 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(buf)


def _research_shapes_service() -> MagicMock:
    paper_form = NodeShapeForm(
        shape_iri="urn:sempkm:model:research:PaperShape",
        target_class=RES_PAPER,
        label="Paper Shape",
        properties=[
            PropertyShape(path=RES_TITLE, name="Title", datatype=str(XSD.string), min_count=1, max_count=1),
            PropertyShape(path=RES_AUTHORS, name="Authors", datatype=str(XSD.string), max_count=1),
            PropertyShape(path=RES_YEAR, name="Year", datatype=str(XSD.gYear), max_count=1),
            PropertyShape(path=RES_VENUE, name="Venue", datatype=str(XSD.string), max_count=1),
            PropertyShape(path=RES_DOI, name="DOI", datatype=str(XSD.anyURI), max_count=1),
            PropertyShape(path=DCTERMS_CREATED, name="Date Added", datatype=str(XSD.date), max_count=1),
            PropertyShape(path=RES_ABSTRACT, name="Abstract", datatype=str(XSD.string), max_count=1),
        ],
    )
    claim_form = NodeShapeForm(
        shape_iri="urn:sempkm:model:research:ClaimShape",
        target_class=RES_CLAIM,
        label="Claim Shape",
        properties=[
            PropertyShape(path=RES_STATEMENT, name="Statement", datatype=str(XSD.string), min_count=1, max_count=1),
            PropertyShape(path=RES_CONFIDENCE, name="Confidence", datatype=str(XSD.string), max_count=1),
            PropertyShape(path=DCTERMS_CREATED, name="Date Added", datatype=str(XSD.date), max_count=1),
            PropertyShape(path=RES_EXTRACTED_FROM, name="Extracted From", target_class=RES_PAPER, max_count=1),
        ],
    )
    evidence_form = NodeShapeForm(
        shape_iri="urn:sempkm:model:research:EvidenceShape",
        target_class=RES_EVIDENCE,
        label="Evidence Shape",
        properties=[
            PropertyShape(path=RES_DESCRIPTION, name="Description", datatype=str(XSD.string), min_count=1, max_count=1),
            PropertyShape(path=RES_SOURCE, name="Source", datatype=str(XSD.string), max_count=1),
            PropertyShape(path=DCTERMS_CREATED, name="Date Added", datatype=str(XSD.date), max_count=1),
            PropertyShape(path=RES_SUPPORTS, name="Supports", target_class=RES_CLAIM),
            PropertyShape(path=RES_REFUTES, name="Refutes", target_class=RES_CLAIM),
            PropertyShape(path=RES_FROM_PAPER, name="From Paper", target_class=RES_PAPER, max_count=1),
        ],
    )
    mapping = {
        RES_PAPER: paper_form,
        RES_CLAIM: claim_form,
        RES_EVIDENCE: evidence_form,
    }

    svc = MagicMock()
    svc.get_form_for_type = AsyncMock(side_effect=lambda t: mapping.get(t))
    svc.get_property_shapes_for_types = AsyncMock(
        side_effect=lambda types: {
            p.path: p
            for t in types
            if t in mapping
            for p in mapping[t].properties
        }
    )
    return svc


# ---------------------------------------------------------------------------
# 1. Pure Normalization & Parser Tests
# ---------------------------------------------------------------------------


class TestIdentifierAndMetadataParsers:
    def test_normalize_doi_variants(self):
        assert normalize_doi("10.1145/3447772") == "10.1145/3447772"
        assert normalize_doi("doi:10.1145/3447772") == "10.1145/3447772"
        assert normalize_doi("https://doi.org/10.1038/s41586-021-03819-2.") == "10.1038/s41586-021-03819-2"
        assert normalize_doi("not-a-doi") is None

    def test_normalize_arxiv_variants(self):
        assert normalize_arxiv_id("2301.07041") == "2301.07041"
        assert normalize_arxiv_id("arXiv:2301.07041v2") == "2301.07041v2"
        assert normalize_arxiv_id("https://arxiv.org/abs/2301.07041") == "2301.07041"
        assert normalize_arxiv_id("https://arxiv.org/pdf/2301.07041.pdf") == "2301.07041"
        assert normalize_arxiv_id("hep-th/9901001") == "hep-th/9901001"
        assert normalize_arxiv_id("10.1145/3447772") is None

    def test_detect_identifier_kind_auto(self):
        assert detect_identifier_kind("https://doi.org/10.1145/3447772") == ("doi", "10.1145/3447772")
        assert detect_identifier_kind("https://arxiv.org/abs/2301.07041") == ("arxiv", "2301.07041")

    def test_parse_crossref_message_strips_jats_and_formats_fields(self):
        payload = {
            "status": "ok",
            "message": {
                "DOI": "10.1145/3447772",
                "type": "proceedings-article",
                "title": ["Knowledge Graphs  in Practice"],
                "author": [
                    {"given": "Aidan", "family": "Hogan"},
                    {"given": "Eva", "family": "Blomqvist"},
                ],
                "published-print": {"date-parts": [[2021, 7]]},
                "container-title": ["ACM Computing Surveys"],
                "abstract": "<jats:p>A comprehensive <jats:italic>survey</jats:italic> of KGs.</jats:p>",
            },
        }
        parsed = parse_crossref_message(payload)
        assert parsed["title"] == "Knowledge Graphs in Practice"
        assert parsed["authors"] == "Hogan, Aidan; Blomqvist, Eva"
        assert parsed["year"] == "2021"
        assert parsed["venue"] == "ACM Computing Surveys"
        assert parsed["doi"] == "https://doi.org/10.1145/3447772"
        assert parsed["paper_type"] == "conference-paper"
        assert parsed["abstract"] == "A comprehensive survey of KGs."
        assert "## Abstract" in parsed["body"]

    def test_parse_arxiv_atom_extracts_authors_category_and_abstract(self):
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
          <entry>
            <id>http://arxiv.org/abs/2301.07041v1</id>
            <published>2023-01-17T18:00:00Z</published>
            <title>Structured  Claim Mining\n from Preprints</title>
            <summary>We evaluate automated claim extraction across 500 papers.</summary>
            <author><name>Maya Lin</name></author>
            <author><name>Sam Patel</name></author>
            <arxiv:primary_category term="cs.CL"/>
          </entry>
        </feed>"""
        parsed = parse_arxiv_atom(xml)
        assert parsed["title"] == "Structured Claim Mining from Preprints"
        assert parsed["authors"] == "Maya Lin; Sam Patel"
        assert parsed["year"] == "2023"
        assert parsed["venue"] == "arXiv (cs.CL)"
        assert parsed["doi"] == "https://arxiv.org/abs/2301.07041v1"
        assert parsed["paper_type"] == "preprint"
        assert "500 papers" in parsed["abstract"]

    @pytest.mark.asyncio
    async def test_fetch_crossref_and_arxiv_with_mock_transport(self):
        def _handler(request: httpx.Request) -> httpx.Response:
            if "crossref" in request.url.host:
                return httpx.Response(
                    200,
                    json={
                        "message": {
                            "DOI": "10.1234/demo",
                            "type": "journal-article",
                            "title": ["Mocked Crossref Title"],
                            "author": [{"given": "Jane", "family": "Doe"}],
                            "issued": {"date-parts": [[2024]]},
                            "container-title": ["Journal of Testing"],
                        }
                    },
                )
            return httpx.Response(
                200,
                text="""<feed xmlns="http://www.w3.org/2005/Atom">
                  <entry>
                    <id>http://arxiv.org/abs/2402.00001</id>
                    <published>2024-02-01T00:00:00Z</published>
                    <title>Mocked arXiv Paper</title>
                    <summary>Deterministic arXiv abstract.</summary>
                    <author><name>Alan Turing</name></author>
                  </entry>
                </feed>""",
            )

        transport = httpx.MockTransport(_handler)
        async with httpx.AsyncClient(transport=transport) as client:
            cr = await fetch_crossref_metadata("10.1234/demo", http_client=client)
            ax = await fetch_arxiv_metadata("2402.00001", http_client=client)

        assert cr["title"] == "Mocked Crossref Title"
        assert cr["authors"] == "Doe, Jane"
        assert ax["title"] == "Mocked arXiv Paper"
        assert ax["authors"] == "Alan Turing"


# ---------------------------------------------------------------------------
# 2. Deterministic PDF Extraction Tests
# ---------------------------------------------------------------------------


class TestPdfExtractor:
    def test_extracts_compressed_pdf_metadata_doi_and_body(self):
        pdf_bytes = build_minimal_pdf(compress=True)
        meta = extract_pdf_metadata_and_text(pdf_bytes, filename="semantic_kg.pdf")
        assert meta["title"] == "Semantic Knowledge Extraction"
        assert meta["authors"] == "Ada Lovelace"
        assert meta["year"] == "2025"
        assert meta["doi"] == "https://doi.org/10.5555/sempkm-2025"
        assert "structured knowledge extraction" in meta["abstract"].lower()
        assert "Researchers extract claims and empirical evidence" in meta["body"]

    def test_extracts_uncompressed_pdf_without_info_falls_back_to_stream(self):
        # Raw PDF without /Info dict
        raw_stream = b"BT\n/F1 12 Tf\n72 720 Td\n(Stream Derived Paper Title) Tj\n0 -18 Td\n(Authors: Grace Hopper) Tj\n0 -18 Td\n(Abstract) Tj\n0 -18 Td\n(Compiler architectures enable portable scientific tools in 2022.) Tj\nET"
        pdf_bytes = (
            b"%PDF-1.4\n1 0 obj\n<< /Length "
            + str(len(raw_stream)).encode("ascii")
            + b" >>\nstream\n"
            + raw_stream
            + b"\nendstream\nendobj\n%%EOF\n"
        )
        meta = extract_pdf_metadata_and_text(pdf_bytes, filename="fallback.pdf")
        assert meta["title"] == "Stream Derived Paper Title"
        assert meta["authors"] == "Grace Hopper"
        assert meta["year"] == "2022"
        assert "Compiler architectures" in meta["abstract"]

    def test_rejects_non_pdf_bytes(self):
        with pytest.raises(ValueError, match="not a valid PDF"):
            extract_pdf_metadata_and_text(b"hello world", filename="bad.pdf")


# ---------------------------------------------------------------------------
# 3. FastAPI Endpoint & EventStore Integration Tests
# ---------------------------------------------------------------------------


def _build_test_app(tmp_path: Path, monkeypatch) -> tuple[FastAPI, list[tuple], AsyncMock]:
    monkeypatch.setenv("SEMPKM_RESEARCH_PDF_DIR", str(tmp_path / "pdfs"))

    app = FastAPI()
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters["asset_url"] = lambda name: f"/js/{name}"
    app.state.templates = templates
    app.include_router(browser_router_module.router)

    committed_triples: list[tuple] = []
    triplestore_client = AsyncMock()
    triplestore_client.begin_transaction = AsyncMock(return_value="http://rdf4j/txn/1")
    triplestore_client.transaction_update = AsyncMock(return_value=None)
    triplestore_client.commit_transaction = AsyncMock(return_value=None)
    triplestore_client.rollback_transaction = AsyncMock(return_value=None)

    # Intercept EventStore.commit to record exact materialized triples without live RDF4J
    async def _fake_commit(self, operations, performed_by=None, performed_by_role=None, target_graph=None):
        for op in operations:
            committed_triples.extend(op.materialize_inserts)
        res = MagicMock()
        res.event_iri = URIRef("urn:sempkm:event:test-1")
        res.timestamp = "2026-11-30T15:00:00Z"
        res.affected_iris = [iri for op in operations for iri in op.affected_iris]
        return res

    monkeypatch.setattr("app.browser.research.EventStore.commit", _fake_commit)

    shapes_svc = _research_shapes_service()
    label_svc = MagicMock()
    label_svc.invalidate = MagicMock()
    label_svc.resolve_batch = AsyncMock(return_value={})
    val_queue = MagicMock()
    val_queue.enqueue = AsyncMock()

    user = _make_user("owner")
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_triplestore_client] = lambda: triplestore_client
    app.dependency_overrides[get_shapes_service] = lambda: shapes_svc
    app.dependency_overrides[get_label_service] = lambda: label_svc
    app.dependency_overrides[get_validation_queue] = lambda: val_queue
    # Override require_role("owner", "member") closure dependencies on research routes
    for route in app.routes:
        dep = getattr(route, "dependant", None)
        if dep:
            for d in dep.dependencies:
                if d.call is not get_current_user and getattr(d.call, "__name__", "") == "_check_role":
                    app.dependency_overrides[d.call] = lambda: user

    return app, committed_triples, triplestore_client


class TestResearchEndpoints:
    def test_research_routes_mounted_before_objects_catchall(self):
        paths = [getattr(r, "path", "") for r in browser_router_module._browser_router.routes]
        assert "/browser/research/import" in paths
        assert "/browser/research/reader" in paths
        assert "/browser/object/{object_iri:path}" in paths
        assert paths.index("/browser/research/import") < paths.index("/browser/object/{object_iri:path}")

    @pytest.mark.asyncio
    async def test_import_modal_preview_pdf_create_and_serve_pdf(self, tmp_path: Path, monkeypatch):
        app, committed_triples, _ = _build_test_app(tmp_path, monkeypatch)
        pdf_bytes = build_minimal_pdf()

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 1. Modal HTML renders cleanly
            modal_resp = await ac.get("/browser/research/import")
            assert modal_resp.status_code == 200
            assert "sempkm-research-import-dialog" in modal_resp.text

            # 2. Preview PDF extraction
            preview_resp = await ac.post(
                "/browser/research/import/preview",
                data={"source_type": "pdf"},
                files={"pdf_file": ("paper.pdf", pdf_bytes, "application/pdf")},
            )
            assert preview_resp.status_code == 200
            preview_json = preview_resp.json()
            assert preview_json["ok"] is True
            assert preview_json["source_kind"] == "pdf"
            meta = preview_json["metadata"]
            assert meta["title"] == "Semantic Knowledge Extraction"
            assert meta["year"] == "2025"
            assert meta["pdf_token"]

            # 3. Create Paper via POST /browser/research/import
            import_resp = await ac.post("/browser/research/import", json=meta)
            assert import_resp.status_code == 201
            import_json = import_resp.json()
            paper_iri = import_json["iri"]
            assert import_json["hasPdf"] is True
            assert import_json["title"] == "Semantic Knowledge Extraction"

            # Verify SHACL-typed RDF triples committed
            subj = URIRef(paper_iri)
            assert (subj, RDF.type, URIRef(RES_PAPER)) in committed_triples
            assert (subj, URIRef(RES_YEAR), Literal("2025", datatype=XSD.gYear)) in committed_triples
            assert (subj, URIRef(RES_DOI), Literal("https://doi.org/10.5555/sempkm-2025", datatype=XSD.anyURI)) in committed_triples
            assert any(p == URIRef(SEMPKM_BODY) for _, p, _ in committed_triples)

            # 4. Serve attached PDF back for Split-Pane Paper Reader
            pdf_resp = await ac.get(f"/browser/research/paper/pdf?iri={paper_iri}")
            assert pdf_resp.status_code == 200
            assert pdf_resp.headers["content-type"] == "application/pdf"
            assert pdf_resp.content == pdf_bytes

    @pytest.mark.asyncio
    async def test_preview_supports_fixture_injection_and_offline_fallback(self, tmp_path: Path, monkeypatch):
        app, _, _ = _build_test_app(tmp_path, monkeypatch)

        # Fixture map registered on app.state
        app.state.research_fixtures = {
            "10.1000/fixture-doi": {
                "message": {
                    "DOI": "10.1000/fixture-doi",
                    "type": "journal-article",
                    "title": ["Fixture Injected Paper"],
                    "author": [{"given": "Grace", "family": "Hopper"}],
                    "published-print": {"date-parts": [[2023]]},
                    "container-title": ["Fixture Journal"],
                }
            }
        }

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r1 = await ac.post(
                "/browser/research/import/preview",
                json={"source_type": "doi", "identifier": "https://doi.org/10.1000/fixture-doi"},
            )
            assert r1.status_code == 200
            j1 = r1.json()
            assert j1["ok"] is True
            assert j1["metadata"]["title"] == "Fixture Injected Paper"

            # Explicit fixture_payload (arXiv Atom XML)
            r2 = await ac.post(
                "/browser/research/import/preview",
                json={
                    "source_type": "arxiv",
                    "identifier": "2301.07041",
                    "fixture_payload": (
                        '<feed xmlns="http://www.w3.org/2005/Atom">'
                        "<entry><id>http://arxiv.org/abs/2301.07041</id>"
                        "<published>2023-01-17T00:00:00Z</published>"
                        "<title>Inline XML Fixture</title>"
                        "<summary>Offline test summary.</summary>"
                        "<author><name>Ada</name></author></entry></feed>"
                    ),
                },
            )
            assert r2.status_code == 200
            assert r2.json()["metadata"]["title"] == "Inline XML Fixture"

            # Unreachable HTTP transport degrades to offline_fallback without 500
            failing_transport = httpx.MockTransport(
                lambda req: (_ for _ in ()).throw(httpx.ConnectError("offline"))
            )
            app.state.research_http_client = httpx.AsyncClient(transport=failing_transport)
            try:
                r3 = await ac.post(
                    "/browser/research/import/preview",
                    json={"source_type": "doi", "identifier": "10.9999/offline-test"},
                )
                assert r3.status_code == 200
                j3 = r3.json()
                assert j3["ok"] is False
                assert j3["offline_fallback"] is True
                assert j3["metadata"]["doi"] == "https://doi.org/10.9999/offline-test"
            finally:
                await app.state.research_http_client.aclose()

    @pytest.mark.asyncio
    async def test_reader_and_inline_claim_and_evidence_creation(self, tmp_path: Path, monkeypatch):
        app, committed_triples, client = _build_test_app(tmp_path, monkeypatch)
        paper_iri = "https://example.org/data/Paper/test-paper-1"
        claim_iri = "https://example.org/data/Claim/test-claim-1"
        ev_iri = "https://example.org/data/Evidence/test-ev-1"

        async def _mock_sparql(query: str):
            if "SELECT ?p ?o WHERE" in query:
                return {
                    "results": {
                        "bindings": [
                            {"p": {"value": RES_TITLE}, "o": {"value": "Reader Test Paper"}},
                            {"p": {"value": RES_AUTHORS}, "o": {"value": "Lin, Maya"}},
                            {"p": {"value": RES_YEAR}, "o": {"value": "2024"}},
                            {"p": {"value": RES_ABSTRACT}, "o": {"value": "Paper abstract text."}},
                            {"p": {"value": SEMPKM_BODY}, "o": {"value": "# Body\n\nDetailed findings."}},
                        ]
                    }
                }
            if "extractedFrom" in query:
                return {
                    "results": {
                        "bindings": [
                            {
                                "claim": {"value": claim_iri},
                                "statement": {"value": "Typed RDF links improve recall."},
                                "confidence": {"value": "supported"},
                                "rationale": {"value": "Controlled study"},
                            }
                        ]
                    }
                }
            if "supports" in query or "fromPaper" in query:
                return {
                    "results": {
                        "bindings": [
                            {
                                "evidence": {"value": ev_iri},
                                "claim": {"value": claim_iri},
                                "polarity": {"value": "refutes"},
                                "description": {"value": "No gain on small graphs"},
                                "evidenceType": {"value": "empirical-data"},
                                "source": {"value": "Table 2, p. 5"},
                                "strength": {"value": "moderate"},
                            }
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client.query = AsyncMock(side_effect=_mock_sparql)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 1. Render Split-Pane Paper Reader
            reader_resp = await ac.get(f"/browser/research/reader?iri={paper_iri}")
            assert reader_resp.status_code == 200
            html = reader_resp.text
            assert "Reader Test Paper" in html
            assert "Typed RDF links improve recall." in html
            assert "No gain on small graphs" in html
            assert "refutes" in html

            # 2. Extract Claim + inline Evidence
            claim_resp = await ac.post(
                "/browser/research/claims",
                json={
                    "paper_iri": paper_iri,
                    "statement": "Split-pane readers speed up synthesis.",
                    "confidence": "supported",
                    "rationale": "User study",
                    "evidence_polarity": "supports",
                    "evidence_quote": "Task time dropped by 32%.",
                    "evidence_description": "Observed 32% speedup in literature review.",
                },
            )
            assert claim_resp.status_code == 201
            cj = claim_resp.json()
            assert cj["claimIri"]
            assert cj["evidenceIri"]
            assert (URIRef(cj["claimIri"]), URIRef(RES_EXTRACTED_FROM), URIRef(paper_iri)) in committed_triples
            assert (URIRef(cj["evidenceIri"]), URIRef(RES_SUPPORTS), URIRef(cj["claimIri"])) in committed_triples
            assert (URIRef(cj["evidenceIri"]), URIRef(RES_FROM_PAPER), URIRef(paper_iri)) in committed_triples

            # 3. Add refuting Evidence to existing Claim
            ev_resp = await ac.post(
                "/browser/research/evidence",
                json={
                    "paper_iri": paper_iri,
                    "claim_iri": cj["claimIri"],
                    "polarity": "refutes",
                    "description": "High cognitive load on mobile screens.",
                    "source": "Section 5.1, p. 9",
                    "evidence_type": "quote",
                    "strength": "weak",
                },
            )
            assert ev_resp.status_code == 201
            ej = ev_resp.json()
            assert (URIRef(ej["evidenceIri"]), URIRef(RES_REFUTES), URIRef(cj["claimIri"])) in committed_triples
            assert (URIRef(ej["evidenceIri"]), URIRef(RES_FROM_PAPER), URIRef(paper_iri)) in committed_triples
