"""Tests for Academic Workspace v3 & Domain Mental Models (GH #150).

Covers:
- BibTeX, CSL-JSON, and Zotero JSON parsers + ORCID normalization
- POST /browser/research/import-bib with DOI/citation-key deduplication & res:Author creation
- GET /browser/research/export-bib (bibtex, csl-json, ris)
- GET /browser/research/nanopub/{claim_iri} (TriG & JSON-LD with Head/assertion/provenance/pubinfo + ORCID)
- GET /browser/research/literature-matrix (HTML, JSON, CSV, Markdown + gap highlighting)
- GET /browser/research/citation-network (HTML, JSON + cito:cites/supports/refutes + learning metrics)
- GET/POST /browser/research/draft-from-graph (Markdown, LaTeX, Quarto + save_as_object + download)
- Bundled Mental Models validation (personal-finance & notebook-sync) via ModelArchive, validate_archive, and pyshacl
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pyshacl
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks
from rdflib import Dataset, Graph, URIRef
from rdflib.namespace import RDF, XSD

from app.auth.dependencies import get_current_user, require_role
from app.auth.models import User
from app.browser import router as browser_router_module
from app.browser.research import (
    DCTERMS_CREATED,
    DCTERMS_IDENTIFIER,
    RES_ABSTRACT,
    RES_AFFILIATION,
    RES_AUTHOR,
    RES_AUTHORED_BY,
    RES_AUTHORS,
    RES_AUTHOR_NAME,
    RES_BIBTEX_TYPE,
    RES_CITATION_KEY,
    RES_CLAIM,
    RES_CONFIDENCE,
    RES_DESCRIPTION,
    RES_DOI,
    RES_EVIDENCE,
    RES_EXTRACTED_FROM,
    RES_FROM_PAPER,
    RES_ORCID,
    RES_PAPER,
    RES_REFUTES,
    RES_SOURCE,
    RES_STATEMENT,
    RES_SUPPORTS,
    RES_TITLE,
    RES_VENUE,
    RES_YEAR,
    normalize_orcid,
    parse_bibliographic_payload,
    parse_bibtex_entries,
    parse_csl_json_entries,
    parse_zotero_json_entries,
)
from app.dependencies import (
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)
from app.middleware.csp import CSPMiddleware
from app.models.loader import load_archive
from app.models.manifest import parse_manifest
from app.models.validator import validate_archive
from app.services.shapes import NodeShapeForm, PropertyShape

REPO_ROOT = Path(__file__).resolve().parents[2]
MODELS_ROOT = REPO_ROOT / "models"
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"


def _make_user(role: str = "owner") -> User:
    return User(id=uuid.uuid4(), email="academic@example.com", role=role)


def _shapes_svc() -> MagicMock:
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
            PropertyShape(path=DCTERMS_IDENTIFIER, name="Identifier", datatype=str(XSD.string), max_count=1),
            PropertyShape(path=RES_CITATION_KEY, name="Citation Key", datatype=str(XSD.string), max_count=1),
            PropertyShape(path=RES_BIBTEX_TYPE, name="BibTeX Type", datatype=str(XSD.string), max_count=1),
            PropertyShape(path=RES_ABSTRACT, name="Abstract", datatype=str(XSD.string), max_count=1),
            PropertyShape(path=RES_AUTHORED_BY, name="Authored By", target_class=RES_AUTHOR),
        ],
    )
    author_form = NodeShapeForm(
        shape_iri="urn:sempkm:model:research:AuthorShape",
        target_class=RES_AUTHOR,
        label="Author Shape",
        properties=[
            PropertyShape(path=RES_AUTHOR_NAME, name="Name", datatype=str(XSD.string), min_count=1, max_count=1),
            PropertyShape(path=RES_ORCID, name="ORCID", datatype=str(XSD.string), max_count=1),
            PropertyShape(path=RES_AFFILIATION, name="Affiliation", datatype=str(XSD.string), max_count=1),
        ],
    )
    mapping = {RES_PAPER: paper_form, RES_AUTHOR: author_form}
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
# 1. Pure Parser & ORCID Normalization Tests
# ---------------------------------------------------------------------------


class TestBibliographicParsersAndOrcid:
    def test_normalize_orcid_formats(self):
        assert normalize_orcid("0000-0002-1825-0097") == "orcid:0000-0002-1825-0097"
        assert normalize_orcid("orcid:0000-0002-1825-009x") == "orcid:0000-0002-1825-009X"
        assert normalize_orcid("https://orcid.org/0000-0001-5109-3700") == "orcid:0000-0001-5109-3700"
        assert normalize_orcid("invalid-orcid") is None

    def test_parse_bibtex_entries_with_orcid_and_braces(self):
        bib = r"""
        @article{hogan2021kg,
          title = {{Knowledge Graphs}: {A} Comprehensive Survey},
          author = {Hogan, Aidan and Blomqvist, Eva},
          orcid = {https://orcid.org/0000-0001-9482-1982; 0000-0002-1825-009X},
          journal = {ACM Computing Surveys},
          year = {2021},
          doi = {10.1145/3447772},
          abstract = {Knowledge graphs provide a unified semantic layer.}
        }
        """
        entries = parse_bibtex_entries(bib)
        assert len(entries) == 1
        e = entries[0]
        assert e["citation_key"] == "hogan2021kg"
        assert e["title"] == "Knowledge Graphs: A Comprehensive Survey"
        assert e["year"] == "2021"
        assert e["venue"] == "ACM Computing Surveys"
        assert e["doi"] == "https://doi.org/10.1145/3447772"
        assert e["identifier"] == "doi:10.1145/3447772"
        assert e["paper_type"] == "journal-article"
        assert len(e["author_list"]) == 2
        assert e["author_list"][0]["orcid"] == "orcid:0000-0001-9482-1982"
        assert e["author_list"][1]["orcid"] == "orcid:0000-0002-1825-009X"

    def test_parse_csl_json_and_zotero_json(self):
        csl = [
            {
                "id": "chen2023pkm",
                "type": "paper-conference",
                "title": "PKM Tool Adoption",
                "author": [{"family": "Chen", "given": "Lin", "ORCID": "0000-0003-1234-5678"}],
                "issued": {"date-parts": [[2023, 4]]},
                "container-title": "CHI 2023",
                "DOI": "10.1145/3544548",
            }
        ]
        fmt, csl_entries = parse_bibliographic_payload(csl)
        assert fmt == "csl-json"
        assert len(csl_entries) == 1
        assert csl_entries[0]["paper_type"] == "conference-paper"
        assert csl_entries[0]["author_list"][0]["orcid"] == "orcid:0000-0003-1234-5678"

        zot = [
            {
                "key": "ZOT99",
                "data": {
                    "itemType": "journalArticle",
                    "title": "Zotero Graph Sync",
                    "creators": [
                        {"creatorType": "author", "firstName": "Ada", "lastName": "Lovelace", "orcid": "https://orcid.org/0000-0002-9999-0001"}
                    ],
                    "publicationTitle": "Journal of PKM",
                    "date": "2024-09-12",
                    "DOI": "10.5555/zot-2024",
                    "citationKey": "lovelace2024zot",
                },
            }
        ]
        fmt2, zot_entries = parse_bibliographic_payload(zot)
        assert fmt2 == "zotero"
        assert len(zot_entries) == 1
        assert zot_entries[0]["citation_key"] == "lovelace2024zot"
        assert zot_entries[0]["year"] == "2024"
        assert zot_entries[0]["author_list"][0]["orcid"] == "orcid:0000-0002-9999-0001"


# ---------------------------------------------------------------------------
# 2. HTTP Route Tests (BibTeX Import/Dedup/Export, Nanopub, Matrix, Network, Draft)
# ---------------------------------------------------------------------------


def _build_research_test_app(
    monkeypatch,
    *,
    sparql_handler,
    role: str = "owner",
):
    captured_commits: list[dict] = []

    async def _fake_commit(self, operations, performed_by=None, performed_by_role="owner"):
        captured_commits.append({
            "operations": operations,
            "performed_by": str(performed_by),
            "role": performed_by_role,
        })
        affected = [iri for op in operations for iri in op.affected_iris]
        return SimpleNamespace(
            event_iri=URIRef("urn:sempkm:event:test-v3"),
            timestamp="2026-05-15T12:00:00Z",
            affected_iris=affected,
        )

    monkeypatch.setattr("app.browser.research.EventStore.commit", _fake_commit)

    client_mock = MagicMock()
    client_mock.query = AsyncMock(side_effect=sparql_handler)
    label_mock = MagicMock()
    label_mock.resolve_batch = AsyncMock(return_value={})
    label_mock.invalidate = MagicMock()
    val_mock = MagicMock()
    val_mock.enqueue = AsyncMock()
    shapes_svc = _shapes_svc()

    app = FastAPI()
    app.add_middleware(CSPMiddleware)
    templates = Jinja2Blocks(directory=str(TEMPLATES_DIR))
    templates.env.filters["asset_url"] = lambda name: f"/assets/{name}"
    app.state.templates = templates
    app.include_router(browser_router_module.router)

    user = _make_user(role=role)
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_triplestore_client] = lambda: client_mock
    app.dependency_overrides[get_label_service] = lambda: label_mock
    app.dependency_overrides[get_validation_queue] = lambda: val_mock
    app.dependency_overrides[get_shapes_service] = lambda: shapes_svc

    for route in app.routes:
        if hasattr(route, "dependant"):
            for dep in route.dependant.dependencies:
                if dep.call and getattr(dep.call, "__name__", "") == "_check_role":
                    app.dependency_overrides[dep.call] = lambda u=user: u

    return app, captured_commits


class TestAcademicV3Routes:
    @pytest.mark.asyncio
    async def test_import_bib_dedup_and_export_and_nanopub(self, monkeypatch):
        existing_paper = "https://example.org/data/Paper/existing-kg"
        existing_claim = "https://example.org/data/Claim/c1"
        existing_author = "https://example.org/data/Author/hogan"
        existing_ev = "https://example.org/data/Evidence/e1"

        call_state = {"paper_created": False}

        def _sparql(query: str):
            if "rdf:type <urn:sempkm:model:research:Paper>" in query and "authoredBy" in query:
                bindings = [
                    {
                        "paper": {"value": existing_paper},
                        "title": {"value": "Knowledge Graphs: A Survey"},
                        "authors": {"value": "Hogan, Aidan"},
                        "year": {"value": "2021"},
                        "venue": {"value": "ACM Computing Surveys"},
                        "doi": {"value": "https://doi.org/10.1145/3447772"},
                        "paperType": {"value": "journal-article"},
                        "citationKey": {"value": "hogan2021kg"},
                        "identifier": {"value": "doi:10.1145/3447772"},
                        "author": {"value": existing_author},
                        "authorName": {"value": "Hogan, Aidan"},
                        "orcid": {"value": "orcid:0000-0001-9482-1982"},
                    }
                ]
                return {"results": {"bindings": bindings}}
            if "rdf:type <urn:sempkm:model:research:Author>" in query:
                return {
                    "results": {
                        "bindings": [
                            {
                                "author": {"value": existing_author},
                                "name": {"value": "Hogan, Aidan"},
                                "orcid": {"value": "orcid:0000-0001-9482-1982"},
                            }
                        ]
                    }
                }
            if "rdf:type <urn:sempkm:model:research:Claim>" in query and "FILTER(?claim =" in query:
                return {
                    "results": {
                        "bindings": [
                            {
                                "statement": {"value": "Knowledge graphs unify heterogeneous silos."},
                                "confidence": {"value": "supported"},
                                "rationale": {"value": "Verified across multiple case studies."},
                                "created": {"value": "2026-05-01"},
                                "paper": {"value": existing_paper},
                            }
                        ]
                    }
                }
            if "<urn:sempkm:model:research:supports>" in query and "rdf:type" not in query:
                return {
                    "results": {
                        "bindings": [
                            {
                                "ev": {"value": existing_ev},
                                "polarity": {"value": "supports"},
                                "description": {"value": "Enterprise deployment study."},
                                "strength": {"value": "strong"},
                            }
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        app, commits = _build_research_test_app(monkeypatch, sparql_handler=_sparql)

        bib_payload = """
        @article{hogan2021kg,
          title = {Knowledge Graphs: A Survey},
          author = {Hogan, Aidan},
          orcid = {https://orcid.org/0000-0001-9482-1982},
          journal = {ACM Computing Surveys},
          year = {2021},
          doi = {10.1145/3447772}
        }
        @inproceedings{chen2023pkm,
          title = {Personal Knowledge Management Tools},
          author = {Chen, Lin},
          orcid = {0000-0003-1234-5678},
          booktitle = {CHI},
          year = {2023},
          doi = {10.1145/3544548}
        }
        """

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 1. Import BibTeX: 1 deduplicated (hogan2021kg), 1 created (chen2023pkm) + 1 new Author
            resp = await ac.post(
                "/browser/research/import-bib",
                json={"format": "bibtex", "payload": bib_payload},
            )
            assert resp.status_code == 201
            body = resp.json()
            assert body["createdCount"] == 1
            assert body["deduplicatedCount"] == 1
            assert len(body["authors"]) == 1
            assert body["authors"][0]["orcid"] == "orcid:0000-0003-1234-5678"

            # 2. Export BibTeX / CSL-JSON / RIS
            exp_bib = await ac.get("/browser/research/export-bib?format=bibtex")
            assert exp_bib.status_code == 200
            assert "@article{hogan2021kg" in exp_bib.text
            assert "10.1145/3447772" in exp_bib.text

            exp_csl = await ac.get("/browser/research/export-bib?format=csl-json")
            assert exp_csl.status_code == 200
            csl_json = exp_csl.json()
            assert len(csl_json) == 1
            assert csl_json[0]["author"][0]["ORCID"] == "orcid:0000-0001-9482-1982"

            exp_ris = await ac.get("/browser/research/export-bib?format=ris")
            assert exp_ris.status_code == 200
            assert "TY  - JOUR" in exp_ris.text
            assert "DO  - 10.1145/3447772" in exp_ris.text

            # 3. Nanopublication export (TriG & JSON-LD)
            np_trig = await ac.get(f"/browser/research/nanopub/{existing_claim}?format=trig")
            assert np_trig.status_code == 200
            assert "application/trig" in np_trig.headers["content-type"]
            assert "Nanopublication" in np_trig.text
            assert "orcid:0000-0001-9482-1982" in np_trig.text

            ds = Dataset()
            ds.parse(data=np_trig.text, format="trig")
            assert len(list(ds.graphs())) >= 4

            np_jsonld = await ac.get(f"/browser/research/nanopub?iri={existing_claim}&format=json-ld")
            assert np_jsonld.status_code == 200
            assert "application/ld+json" in np_jsonld.headers["content-type"]
            assert "orcid:0000-0001-9482-1982" in np_jsonld.text

    @pytest.mark.asyncio
    async def test_literature_matrix_citation_network_and_draft_from_graph(self, monkeypatch):
        p1 = "https://example.org/data/Paper/p1"
        p2 = "https://example.org/data/Paper/p2"
        c1 = "https://example.org/data/Claim/c1"
        c2 = "https://example.org/data/Claim/c2"
        e1 = "https://example.org/data/Evidence/e1"
        e2 = "https://example.org/data/Evidence/e2"
        rq1 = "https://example.org/data/ResearchQuestion/rq1"
        arg1 = "https://example.org/data/Argument/arg1"
        ann1 = "https://example.org/data/Annotation/ann1"

        def _sparql(query: str):
            if "rdf:type <urn:sempkm:model:research:Paper>" in query:
                return {
                    "results": {
                        "bindings": [
                            {
                                "paper": {"value": p1},
                                "title": {"value": "Graph Synthesis Foundations"},
                                "authors": {"value": "Smith, Alice"},
                                "year": {"value": "2024"},
                                "venue": {"value": "ISWC"},
                                "doi": {"value": "https://doi.org/10.1000/p1"},
                                "paperType": {"value": "conference-paper"},
                                "citationKey": {"value": "smith2024graph"},
                            },
                            {
                                "paper": {"value": p2},
                                "title": "Annotated Unintegrated Paper",
                                "authors": {"value": "Doe, Bob"},
                                "year": {"value": "2025"},
                                "venue": {"value": "arXiv"},
                                "paperType": {"value": "preprint"},
                                "citationKey": {"value": "doe2025ann"},
                            },
                        ]
                    }
                }
            if "rdf:type <urn:sempkm:model:research:ResearchQuestion>" in query:
                return {
                    "results": {
                        "bindings": [
                            {
                                "rq": {"value": rq1},
                                "question": {"value": "How do argument graphs improve literature synthesis?"},
                                "status": {"value": "open"},
                                "context": {"value": "Researchers struggle to synthesize across dozens of papers."},
                                "significance": {"value": "Reduces synthesis errors."},
                            }
                        ]
                    }
                }
            if "rdf:type <urn:sempkm:model:research:Claim>" in query:
                return {
                    "results": {
                        "bindings": [
                            {
                                "claim": {"value": c1},
                                "statement": {"value": "Argument graphs surface conflicting evidence."},
                                "confidence": {"value": "contested"},
                                "rationale": {"value": "Mixed empirical studies."},
                                "paper": {"value": p1},
                            },
                            {
                                "claim": {"value": c2},
                                "statement": {"value": "Structured claims accelerate review."},
                                "confidence": {"value": "supported"},
                                "paper": {"value": p1},
                            },
                        ]
                    }
                }
            if "rdf:type <urn:sempkm:model:research:Evidence>" in query:
                if "?polarity ?claim" in query:
                    return {
                        "results": {
                            "bindings": [
                                {
                                    "ev": {"value": e1},
                                    "description": {"value": "Controlled user study N=40."},
                                    "strength": {"value": "strong"},
                                    "polarity": {"value": "supports"},
                                    "claim": {"value": c1},
                                },
                                {
                                    "ev": {"value": e2},
                                    "description": {"value": "Small pilot observation."},
                                    "strength": {"value": "weak"},
                                    "polarity": {"value": "refutes"},
                                    "claim": {"value": c1},
                                },
                            ]
                        }
                    }
                return {
                    "results": {
                        "bindings": [
                            {
                                "ev": {"value": e1},
                                "description": {"value": "Controlled user study N=40."},
                                "evidenceType": {"value": "empirical-data"},
                                "methodology": {"value": "Randomized lab study"},
                                "strength": {"value": "strong"},
                                "fromPaper": {"value": p1},
                                "supportsClaim": {"value": c1},
                            },
                            {
                                "ev": {"value": e2},
                                "description": {"value": "Small pilot observation."},
                                "evidenceType": {"value": "observation"},
                                "methodology": {"value": "Field observation"},
                                "strength": {"value": "weak"},
                                "fromPaper": {"value": p1},
                                "refutesClaim": {"value": c1},
                            },
                        ]
                    }
                }
            if "rdf:type <urn:sempkm:model:research:Argument>" in query:
                return {
                    "results": {
                        "bindings": [
                            {
                                "arg": {"value": arg1},
                                "thesis": {"value": "Visualizing support and refutation clarifies debates."},
                                "summary": {"value": "Combining graph structure with evidence ratings aids synthesis."},
                                "rq": {"value": rq1},
                                "claim": {"value": c1},
                            }
                        ]
                    }
                }
            if "cito:cites" in query or "citedBy" in query:
                return {
                    "results": {
                        "bindings": [
                            {"src": {"value": p2}, "dst": {"value": p1}, "kind": {"value": "cito:cites"}}
                        ]
                    }
                }
            if "oa#Annotation" in query:
                return {
                    "results": {
                        "bindings": [
                            {"ann": {"value": ann1}, "paper": {"value": p2}}
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        # Fix dict structure for p2 title in mock
        def _clean_sparql(query: str):
            res = _sparql(query)
            for b in res.get("results", {}).get("bindings", []):
                if isinstance(b.get("title"), str):
                    b["title"] = {"value": b["title"]}
            return res

        app, commits = _build_research_test_app(monkeypatch, sparql_handler=_clean_sparql)

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 1. Literature Matrix JSON, CSV, Markdown, HTML
            m_json = await ac.get("/browser/research/literature-matrix?format=json")
            assert m_json.status_code == 200
            m_data = m_json.json()
            assert m_data["summary"]["total_papers"] == 2
            assert m_data["summary"]["papers_with_gaps"] == 2
            row_p1 = next(r for r in m_data["rows"] if r["paper"]["iri"] == p1)
            row_p2 = next(r for r in m_data["rows"] if r["paper"]["iri"] == p2)
            assert "contested_claims" in row_p1["gaps"]
            assert "no_claims" in row_p2["gaps"]

            m_csv = await ac.get("/browser/research/literature-matrix?format=csv")
            assert m_csv.status_code == 200
            assert "Graph Synthesis Foundations" in m_csv.text
            assert "Randomized lab study" in m_csv.text

            m_md = await ac.get("/browser/research/literature-matrix?format=markdown")
            assert m_md.status_code == 200
            assert "| Graph Synthesis Foundations |" in m_md.text

            m_html = await ac.get("/browser/research/literature-matrix")
            assert m_html.status_code == 200
            assert 'data-testid="literature-matrix-page"' in m_html.text

            # 2. Citation Network JSON & HTML + Learning Metrics
            n_json = await ac.get("/browser/research/citation-network?format=json")
            assert n_json.status_code == 200
            n_data = n_json.json()
            assert n_data["metrics"]["total_citations"] == 1
            assert any(e["predicate"] == "cito:cites" for e in n_data["edges"])
            assert any(e["predicate"] == "supports" for e in n_data["edges"])
            assert any(e["predicate"] == "refutes" for e in n_data["edges"])
            unint = n_data["metrics"]["papers_annotated_not_integrated"]
            assert len(unint) == 1 and unint[0]["iri"] == p2
            weak_claims = n_data["metrics"]["claims_weak_or_contested"]
            assert any(c["iri"] == c1 and "contested" in c["reasons"] for c in weak_claims)
            assert any(c["iri"] == c2 and "no_supporting_evidence" in c["reasons"] for c in weak_claims)

            n_html = await ac.get("/browser/research/citation-network")
            assert n_html.status_code == 200
            assert 'data-testid="citation-network-page"' in n_html.text

            # 3. Draft-from-Graph GET & POST (Markdown, LaTeX, Quarto + save_as_object + download)
            d_get = await ac.get("/browser/research/draft-from-graph")
            assert d_get.status_code == 200
            assert 'data-testid="draft-from-graph-page"' in d_get.text

            d_md = await ac.post(
                "/browser/research/draft-from-graph",
                json={"question_iri": rq1, "format": "markdown", "save_as_object": True},
            )
            assert d_md.status_code == 201
            md_json = d_md.json()
            assert md_json["format"] == "markdown"
            assert "[@smith2024graph]" in md_json["content"]
            assert "## References" in md_json["content"]
            assert md_json["savedIri"] is not None
            assert len(commits) == 1

            d_tex = await ac.post(
                "/browser/research/draft-from-graph",
                json={"question_iri": rq1, "format": "latex"},
            )
            assert d_tex.status_code == 200
            tex_content = d_tex.json()["content"]
            assert r"\section{" in tex_content
            assert r"\cite{smith2024graph}" in tex_content
            assert r"\bibliography{references}" in tex_content

            d_qmd = await ac.post(
                "/browser/research/draft-from-graph",
                json={"question_iri": rq1, "format": "quarto", "download": True},
            )
            assert d_qmd.status_code == 200
            assert 'filename="research-draft.qmd"' in d_qmd.headers["content-disposition"]
            assert "bibliography: references.bib" in d_qmd.text
            assert "@smith2024graph" in d_qmd.text


# ---------------------------------------------------------------------------
# 3. Domain Mental Models Validation (personal-finance & notebook-sync)
# ---------------------------------------------------------------------------


class TestDomainMentalModels:
    @pytest.mark.parametrize(
        "model_id,expected_classes",
        [
            (
                "personal-finance",
                {"Account", "Transaction", "Category", "Budget", "Goal", "RecurringRule"},
            ),
            (
                "notebook-sync",
                {"Notebook", "Page", "BulletEntry", "SyncChannel", "InkStrokeLayer"},
            ),
        ],
    )
    def test_domain_model_archive_validates_and_conforms(
        self, model_id: str, expected_classes: set[str]
    ):
        model_dir = MODELS_ROOT / model_id
        manifest = parse_manifest(model_dir)
        assert manifest.modelId == model_id
        assert manifest.entrypoints.docs == "README.md"

        archive = load_archive(model_dir, manifest)
        report = validate_archive(archive)
        assert report.is_valid, (
            f"{model_id} errors: " + "; ".join(e.message for e in report.errors)
        )
        assert report.errors == []
        assert report.warnings == []

        ns = manifest.namespace
        for cls_name in expected_classes:
            cls_uri = URIRef(f"{ns}{cls_name}")
            assert (cls_uri, RDF.type, URIRef("http://www.w3.org/2002/07/owl#Class")) in archive.ontology

        assert archive.seed is not None
        assert len(archive.seed) > 0

        # Validate seed data against shapes + ontology via pyshacl
        conforms, _, results_text = pyshacl.validate(
            data_graph=archive.seed,
            shacl_graph=archive.shapes,
            ont_graph=archive.ontology,
            allow_infos=True,
            allow_warnings=True,
        )
        assert conforms, f"{model_id} seed failed pyshacl validation:\n{results_text}"
