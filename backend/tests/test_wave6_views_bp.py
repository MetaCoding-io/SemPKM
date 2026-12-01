"""Unit tests for Wave 6 views-graph changes:
- Compact Cards metadata (type_iri, type_label, tags, modified, relation_count, cleaned snippet)
- LeanCanvasSection support in execute_bmc_query / _detect_bmc_content_path
- Model ViewSpec routes (/quadrant|bmc|okr|decision-matrix/{spec_iri:path})
- All 15 Business Planning inline container renderers and empty-state guidance
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import jinja2
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.browser._bp_inline import (
    BP_CONTAINER_SPECS,
    BP_NS,
    detect_bp_container_type,
    load_bp_inline_context,
)
from app.services.shapes import NodeShapeForm, PropertyShape, ShapesService
from app.views.router import router as views_router
from app.views.service import ViewSpec, ViewSpecService

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"


def _make_prop(
    path: str,
    name: str,
    *,
    in_values: list[str] | None = None,
    datatype: str | None = None,
    target_class: str | None = None,
) -> PropertyShape:
    return PropertyShape(
        path=path,
        name=name,
        order=0.0,
        in_values=in_values or [],
        datatype=datatype,
        target_class=target_class,
    )


def _make_form(target_class: str, props: list[PropertyShape], label: str = "Shape") -> NodeShapeForm:
    return NodeShapeForm(
        shape_iri=f"urn:test:{label.lower().replace(' ', '-')}",
        target_class=target_class,
        label=label,
        properties=props,
    )


class TestCompactCardsMetadata:
    """Verify execute_cards_query extracts type chip, tags, modified date, relation count, and excerpt."""

    @pytest.mark.asyncio
    async def test_cards_extracts_type_tags_modified_and_relations(self):
        client = MagicMock()

        async def mock_query(q: str):
            if "COUNT(DISTINCT ?s)" in q:
                return {"results": {"bindings": [{"total": {"value": "1"}}]}}
            if "SELECT DISTINCT ?s" in q:
                return {"results": {"bindings": [{"s": {"value": "urn:obj:note1"}}]}}
            if "FILTER(isLiteral(?o))" in q:
                return {
                    "results": {
                        "bindings": [
                            {
                                "s": {"value": "urn:obj:note1"},
                                "p": {"value": "urn:sempkm:body"},
                                "o": {"value": "## Heading\nFirst line\n\nSecond line with **bold** text."},
                            },
                            {
                                "s": {"value": "urn:obj:note1"},
                                "p": {"value": "https://schema.org/keywords"},
                                "o": {"value": "pkm, knowledge-graph"},
                            },
                            {
                                "s": {"value": "urn:obj:note1"},
                                "p": {"value": "http://purl.org/dc/terms/modified"},
                                "o": {"value": "2026-04-12T10:15:00Z"},
                            },
                        ]
                    }
                }
            if "?s ?predicate ?object" in q:
                return {
                    "results": {
                        "bindings": [
                            {
                                "s": {"value": "urn:obj:note1"},
                                "predicate": {"value": "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"},
                                "object": {"value": "urn:sempkm:model:basic-pkm:Note"},
                            },
                            {
                                "s": {"value": "urn:obj:note1"},
                                "predicate": {"value": "urn:sempkm:model:basic-pkm:isAbout"},
                                "object": {"value": "urn:obj:concept1"},
                            },
                        ]
                    }
                }
            if "?subject ?predicate ?s" in q:
                return {
                    "results": {
                        "bindings": [
                            {
                                "s": {"value": "urn:obj:note1"},
                                "predicate": {"value": "urn:sempkm:model:basic-pkm:hasNote"},
                                "subject": {"value": "urn:obj:proj1"},
                            }
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client.query = AsyncMock(side_effect=mock_query)
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={
            "urn:obj:note1": "Architecture Note",
            "urn:sempkm:model:basic-pkm:Note": "Note",
            "urn:sempkm:model:basic-pkm:isAbout": "Is About",
            "urn:obj:concept1": "RDF",
            "urn:sempkm:model:basic-pkm:hasNote": "Has Note",
            "urn:obj:proj1": "SemPKM",
            "https://schema.org/keywords": "Keywords",
            "http://purl.org/dc/terms/modified": "Modified",
        })

        svc = ViewSpecService(client=client, label_service=label_svc)
        spec = ViewSpec(
            spec_iri="urn:sempkm:view:generic-card",
            label="Cards",
            target_class="",
            renderer_type="card",
            sparql_query="SELECT ?s WHERE { ?s a ?type }",
        )
        res = await svc.execute_cards_query(spec)
        assert res["total"] == 1
        card = res["cards"][0]
        assert card["type_iri"] == "urn:sempkm:model:basic-pkm:Note"
        assert card["type_label"] == "Note"
        assert card["tags"] == ["pkm", "knowledge-graph"]
        assert card["modified"] == "Apr 12, 2026"
        assert card["relation_count"] == 2
        assert "\n" not in card["snippet"]
        assert "**" not in card["snippet"]
        assert "Heading First line Second line with bold text." in card["snippet"]


class TestLeanCanvasSupport:
    """Verify LeanCanvasSection works in _detect_bmc_content_path and execute_bmc_query."""

    @pytest.mark.asyncio
    async def test_lean_canvas_query_uses_lean_section_content_and_9_labels(self):
        lean_values = [
            "Problem",
            "Solution",
            "Key Metrics",
            "Unique Value Proposition",
            "Unfair Advantage",
            "Channels",
            "Customer Segments",
            "Cost Structure",
            "Revenue Streams",
        ]
        form = _make_form(
            f"{BP_NS}LeanCanvasSection",
            [
                _make_prop(f"{BP_NS}leanSectionType", "Section Type", in_values=lean_values),
                _make_prop(f"{BP_NS}leanSectionContent", "Content", datatype="http://www.w3.org/2001/XMLSchema#string"),
                _make_prop(f"{BP_NS}belongsToLeanCanvas", "Lean Canvas", target_class=f"{BP_NS}LeanCanvas"),
            ],
        )
        shapes = MagicMock(spec=ShapesService)
        shapes.get_form_for_type = AsyncMock(return_value=form)

        captured_queries: list[str] = []

        async def mock_query(q: str):
            captured_queries.append(q)
            return {
                "results": {
                    "bindings": [
                        {
                            "s": {"value": f"{BP_NS}seed-lean-problem"},
                            "label": {"value": "Problem"},
                            "sectionType": {"value": "Problem"},
                            "sectionContent": {"value": "Researchers lose context."},
                            "canvas": {"value": f"{BP_NS}seed-lean-app"},
                        }
                    ]
                }
            }

        client = MagicMock()
        client.query = AsyncMock(side_effect=mock_query)
        svc = ViewSpecService(client=client, label_service=MagicMock(), shapes_service=shapes)

        section_prop, canvas_prop = await svc._detect_bmc_sections(f"{BP_NS}LeanCanvasSection")
        assert section_prop is not None
        assert canvas_prop is not None

        res = await svc.execute_bmc_query(f"{BP_NS}LeanCanvasSection", section_prop, canvas_prop)
        assert res["content_predicate"] == f"{BP_NS}leanSectionContent"
        assert res["total"] == 1
        assert len(res["sections"]) == 9
        assert [s["type"] for s in res["sections"]] == lean_values
        assert res["sections"][0]["items"][0]["content"] == "Researchers lose context."
        assert f"<{BP_NS}leanSectionContent>" in captured_queries[0]


class TestViewSpecCustomRoutes:
    """Verify /{quadrant|bmc|okr|decision-matrix}/{spec_iri:path} routes work and 404 cleanly."""

    def _make_test_app(self, view_spec_service: ViewSpecService) -> TestClient:
        from app.auth.dependencies import get_current_user
        from app.dependencies import get_label_service, get_view_spec_service

        app = FastAPI()
        app.include_router(views_router)
        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
            autoescape=True,
        )
        env.filters["asset_url"] = lambda name: f"/static/{name}"
        templates = MagicMock()
        templates.env = env

        def _render(request, name, context):
            from fastapi.responses import HTMLResponse
            html = env.get_template(name).render(context)
            return HTMLResponse(content=html)

        templates.TemplateResponse = _render
        app.state.templates = templates

        fake_user = MagicMock()
        fake_user.id = "00000000-0000-0000-0000-000000000001"
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(return_value={})

        app.dependency_overrides[get_current_user] = lambda: fake_user
        app.dependency_overrides[get_view_spec_service] = lambda: view_spec_service
        app.dependency_overrides[get_label_service] = lambda: label_svc
        return TestClient(app)

    @pytest.mark.parametrize("renderer,spec_id,target_cls", [
        ("quadrant", "urn:sempkm:model:business-planning:view-eisenhower-item-quadrant", f"{BP_NS}EisenhowerItem"),
        ("bmc", "urn:sempkm:model:business-planning:view-leancanvas-section-bmc", f"{BP_NS}LeanCanvasSection"),
        ("okr", "urn:sempkm:model:business-planning:view-keyresult-okr", f"{BP_NS}KeyResult"),
        ("decision-matrix", "urn:sempkm:model:business-planning:view-score-decisionmatrix", f"{BP_NS}Score"),
    ])
    def test_custom_renderer_spec_route_renders_200(self, renderer: str, spec_id: str, target_cls: str):
        svc = MagicMock(spec=ViewSpecService)
        svc.get_view_spec_by_iri = AsyncMock(return_value=ViewSpec(
            spec_iri=spec_id,
            label=f"Test {renderer}",
            target_class=target_cls,
            renderer_type=renderer,
            sparql_query="SELECT ?s WHERE { ?s a <" + target_cls + "> }",
            source_model="business-planning",
        ))
        svc._detect_quadrant_axes = AsyncMock(return_value=(
            _make_prop(f"{BP_NS}urgency", "Urgency", in_values=["high", "low"]),
            _make_prop(f"{BP_NS}importance", "Importance", in_values=["high", "low"]),
            ["high", "low"],
            ["high", "low"],
        ))
        svc.execute_quadrant_query = AsyncMock(return_value={
            "quadrants": [{"x_value": "high", "y_value": "high", "label": "Do First", "items": []}],
            "axes": {"x": {"path": f"{BP_NS}urgency", "name": "Urgency"}, "y": {"path": f"{BP_NS}importance", "name": "Importance"}},
            "total": 0,
        })
        svc._detect_bmc_sections = AsyncMock(return_value=(
            _make_prop(f"{BP_NS}leanSectionType", "Section Type", in_values=["Problem", "Solution", "Key Metrics", "Unique Value Proposition", "Unfair Advantage", "Channels", "Customer Segments", "Cost Structure", "Revenue Streams"]),
            None,
        ))
        svc.execute_bmc_query = AsyncMock(return_value={
            "sections": [{"type": "Problem", "label": "Problem", "items": []}],
            "section_types": {"Problem": "Problem"},
            "content_predicate": f"{BP_NS}leanSectionContent",
            "total": 0,
        })
        svc._detect_okr_structure = AsyncMock(return_value=(
            _make_prop(f"{BP_NS}currentValue", "Current", datatype="http://www.w3.org/2001/XMLSchema#decimal"),
            _make_prop(f"{BP_NS}targetValue", "Target", datatype="http://www.w3.org/2001/XMLSchema#decimal"),
            None,
            None,
        ))
        svc.execute_okr_query = AsyncMock(return_value={"objectives": [], "ungrouped": [], "total": 0})
        svc._detect_decision_matrix_structure = AsyncMock(return_value=(
            _make_prop(f"{BP_NS}value", "Value", datatype="http://www.w3.org/2001/XMLSchema#decimal"),
            _make_prop(f"{BP_NS}scoreAlternative", "Alternative", target_class=f"{BP_NS}Alternative"),
            _make_prop(f"{BP_NS}scoreCriterion", "Criterion", target_class=f"{BP_NS}Criterion"),
            None,
        ))
        svc.execute_decision_matrix_query = AsyncMock(return_value={
            "alternatives": [], "criteria": [], "total_scores": 0,
        })

        tc = self._make_test_app(svc)
        resp = tc.get(f"/browser/views/{renderer}/{spec_id}")
        assert resp.status_code == 200
        assert f"Test {renderer}" in resp.text

    def test_custom_renderer_spec_route_404_when_missing(self):
        svc = MagicMock(spec=ViewSpecService)
        svc.get_view_spec_by_iri = AsyncMock(return_value=None)
        tc = self._make_test_app(svc)
        for renderer in ("quadrant", "bmc", "okr", "decision-matrix"):
            resp = tc.get(f"/browser/views/{renderer}/urn:missing:spec")
            assert resp.status_code == 404


class TestBusinessPlanningInlineContainers:
    """Verify all 15 BP container frameworks produce valid inline context & render empty states cleanly."""

    def test_all_15_container_types_registered(self):
        expected = {
            f"{BP_NS}EisenhowerMatrix",
            f"{BP_NS}SWOTAnalysis",
            f"{BP_NS}BCGMatrix",
            f"{BP_NS}AnsoffMatrix",
            f"{BP_NS}StakeholderMap",
            f"{BP_NS}RiskMatrix",
            f"{BP_NS}BusinessModelCanvas",
            f"{BP_NS}LeanCanvas",
            f"{BP_NS}Objective",
            f"{BP_NS}DecisionMatrix",
            f"{BP_NS}PorterAnalysis",
            f"{BP_NS}PESTLEAnalysis",
            f"{BP_NS}BalancedScorecard",
            f"{BP_NS}RACIMatrix",
            f"{BP_NS}ValueChain",
        }
        assert set(BP_CONTAINER_SPECS.keys()) == expected
        assert detect_bp_container_type(["http://example.org/Other", f"{BP_NS}SWOTAnalysis"]) == f"{BP_NS}SWOTAnalysis"
        assert detect_bp_container_type(["http://example.org/Other"]) is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize("container_type", sorted(BP_CONTAINER_SPECS.keys()))
    async def test_every_container_renders_empty_state_cleanly(self, container_type: str):
        spec = BP_CONTAINER_SPECS[container_type]
        item_type = spec["item_type"]

        # Build minimal SHACL form for item_type
        props = []
        if spec["kind"] == "quadrant":
            props = [
                _make_prop(f"{BP_NS}axisX", "Axis X", in_values=["high", "low"]),
                _make_prop(f"{BP_NS}axisY", "Axis Y", in_values=["high", "low"]),
            ]
        elif spec["kind"] == "bmc":
            vals = ["Problem", "Solution", "Key Metrics", "Unique Value Proposition", "Unfair Advantage", "Channels", "Customer Segments", "Cost Structure", "Revenue Streams"]
            props = [_make_prop(f"{BP_NS}secType", "Section Type", in_values=vals)]
        elif spec["kind"] == "okr":
            xsd_dec = "http://www.w3.org/2001/XMLSchema#decimal"
            props = [
                _make_prop(f"{BP_NS}currentValue", "Current", datatype=xsd_dec),
                _make_prop(f"{BP_NS}targetValue", "Target", datatype=xsd_dec),
            ]

        shapes = MagicMock(spec=ShapesService)
        shapes.get_form_for_type = AsyncMock(return_value=_make_form(item_type, props))
        client = MagicMock()
        client.query = AsyncMock(return_value={"results": {"bindings": []}})
        label_svc = MagicMock()

        ctx = await load_bp_inline_context(
            container_iri=f"{BP_NS}test-container",
            container_type_iri=container_type,
            container_title="My Empty Framework",
            container_values={},
            client=client,
            label_service=label_svc,
            shapes_service=shapes,
        )
        assert ctx is not None
        assert ctx["total"] == 0
        assert ctx["guide_hint"]

        # Render via actual Jinja2 template to catch any template syntax/missing-key errors
        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
            autoescape=True,
        )
        env.filters["asset_url"] = lambda name: f"/static/{name}"
        html = env.get_template(ctx["template"]).render(bp_inline=ctx)
        assert "bp-inline-view" in html
        assert "bp-empty-guidance" in html
        import html as _html
        assert spec["framework_label"] in _html.unescape(html)
        assert "onclick=" not in html.lower()

    @pytest.mark.asyncio
    async def test_raci_matrix_builds_2d_grid(self):
        client = MagicMock()
        client.query = AsyncMock(return_value={
            "results": {
                "bindings": [
                    {
                        "s": {"value": f"{BP_NS}r1"},
                        "title": {"value": "Design — Tech Lead (R)"},
                        "role": {"value": "Responsible"},
                        "person": {"value": "Tech Lead"},
                        "activity": {"value": "Architecture"},
                    },
                    {
                        "s": {"value": f"{BP_NS}r2"},
                        "title": {"value": "Design — CTO (A)"},
                        "role": {"value": "Accountable"},
                        "person": {"value": "CTO"},
                        "activity": {"value": "Architecture"},
                    },
                ]
            }
        })
        ctx = await load_bp_inline_context(
            container_iri=f"{BP_NS}raci-1",
            container_type_iri=f"{BP_NS}RACIMatrix",
            container_title="Platform RACI",
            container_values={},
            client=client,
            label_service=MagicMock(),
            shapes_service=MagicMock(),
        )
        assert ctx is not None
        assert ctx["total"] == 2
        assert ctx["raci_activities"] == ["Architecture"]
        assert ctx["raci_people"] == ["Tech Lead", "CTO"]

        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
            autoescape=True,
        )
        env.filters["asset_url"] = lambda name: f"/static/{name}"
        html = env.get_template(ctx["template"]).render(bp_inline=ctx)
        assert "bp-raci-table" in html
        assert "bp-raci-badge--r" in html
        assert "bp-raci-badge--a" in html
        assert "bp-empty-guidance" not in html

    @pytest.mark.asyncio
    async def test_decision_matrix_renders_criteria_and_alternatives_with_zero_scores(self):
        client = MagicMock()

        async def mock_query(q: str):
            if "Criterion" in q and "Score" not in q:
                return {"results": {"bindings": [{"crit": {"value": f"{BP_NS}c1"}, "title": {"value": "Cost"}, "weight": {"value": "5"}}]}}
            if "Alternative" in q and "Score" not in q:
                return {"results": {"bindings": [{"alt": {"value": f"{BP_NS}a1"}, "title": {"value": "Option A"}}]}}
            return {"results": {"bindings": []}}

        client.query = AsyncMock(side_effect=mock_query)
        ctx = await load_bp_inline_context(
            container_iri=f"{BP_NS}dm-1",
            container_type_iri=f"{BP_NS}DecisionMatrix",
            container_title="Tech Selection",
            container_values={},
            client=client,
            label_service=MagicMock(),
            shapes_service=MagicMock(),
        )
        assert ctx is not None
        assert ctx["total"] == 2
        assert ctx["total_scores"] == 0
        assert len(ctx["criteria"]) == 1
        assert len(ctx["alternatives"]) == 1

        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
            autoescape=True,
        )
        env.filters["asset_url"] = lambda name: f"/static/{name}"
        html = env.get_template(ctx["template"]).render(bp_inline=ctx)
        assert "Option A" in html
        assert "Cost" in html
        assert "no Scores exist yet" in html

    @pytest.mark.asyncio
    async def test_bp_inline_queries_include_sempkm_edge_union(self):
        from app.browser._bp_inline import _link_pattern

        pat = _link_pattern("?crit", "<urn:pred>", "<urn:dm>", "crit")
        assert "{ ?crit <urn:pred> <urn:dm> } UNION" in pat
        assert "<urn:sempkm:Edge>" in pat
        assert "<urn:sempkm:source> ?crit" in pat
        assert "<urn:sempkm:target> <urn:dm>" in pat

        seen_queries: list[str] = []
        client = MagicMock()

        async def mock_query(q: str):
            seen_queries.append(q)
            return {"results": {"bindings": []}}

        client.query = AsyncMock(side_effect=mock_query)
        await load_bp_inline_context(
            container_iri=f"{BP_NS}dm-edge-test",
            container_type_iri=f"{BP_NS}DecisionMatrix",
            container_title="Edge Test DM",
            container_values={},
            client=client,
            label_service=MagicMock(),
            shapes_service=MagicMock(),
        )
        assert len(seen_queries) == 3
        for q in seen_queries:
            assert "<urn:sempkm:Edge>" in q


def _make_rdflib_select_client(dataset):
    """Wrap an rdflib.Dataset in an async triplestore client for real SPARQL SELECT."""
    client = MagicMock()

    async def _query(sparql: str) -> dict:
        res = dataset.query(sparql)
        bindings = []
        for row in res:
            binding = {}
            for var in res.vars:
                val = row[var]
                if val is not None:
                    binding[str(var)] = {"value": str(val)}
            bindings.append(binding)
        return {"results": {"bindings": bindings}}

    client.query = AsyncMock(side_effect=_query)
    return client


class TestObjectiveEdgeProgressRealSparql:
    """Real rdflib.Dataset SPARQL tests for Objective inline aggregate progress with sempkm:Edge KRs."""

    def _kr_shapes(self) -> ShapesService:
        xsd_dec = "http://www.w3.org/2001/XMLSchema#decimal"
        xsd_str = "http://www.w3.org/2001/XMLSchema#string"
        form = _make_form(
            f"{BP_NS}KeyResult",
            [
                _make_prop(f"{BP_NS}currentValue", "Current Value", datatype=xsd_dec),
                _make_prop(f"{BP_NS}targetValue", "Target Value", datatype=xsd_dec),
                _make_prop(f"{BP_NS}unit", "Unit", datatype=xsd_str),
                _make_prop(
                    f"{BP_NS}belongsToObjective",
                    "Objective",
                    target_class=f"{BP_NS}Objective",
                ),
            ],
            label="Key Result",
        )
        shapes = MagicMock(spec=ShapesService)
        shapes.get_form_for_type = AsyncMock(return_value=form)
        return shapes

    @pytest.mark.asyncio
    async def test_objective_with_edge_linked_kr_computes_progress(self, monkeypatch):
        import rdflib.plugins.sparql
        from rdflib import Dataset, Literal, URIRef
        from rdflib.namespace import DCTERMS, RDF, XSD
        from app.rdf.namespaces import CURRENT_GRAPH, SEMPKM

        monkeypatch.setattr(rdflib.plugins.sparql, "SPARQL_LOAD_GRAPHS", False)
        ds = Dataset()
        g = ds.graph(URIRef(CURRENT_GRAPH))

        obj_iri = URIRef(f"{BP_NS}obj-edge-only")
        kr_iri = URIRef(f"{BP_NS}kr-edge-1")
        edge_iri = URIRef("urn:sempkm:edge:obj-kr-1")

        g.add((obj_iri, RDF.type, URIRef(f"{BP_NS}Objective")))
        g.add((obj_iri, DCTERMS.title, Literal("Grow Adoption")))

        g.add((kr_iri, RDF.type, URIRef(f"{BP_NS}KeyResult")))
        g.add((kr_iri, DCTERMS.title, Literal("50% Active Users")))
        g.add((kr_iri, URIRef(f"{BP_NS}currentValue"), Literal("50", datatype=XSD.decimal)))
        g.add((kr_iri, URIRef(f"{BP_NS}targetValue"), Literal("100", datatype=XSD.decimal)))
        g.add((kr_iri, URIRef(f"{BP_NS}unit"), Literal("%")))

        # Link KR -> Objective solely via reified urn:sempkm:Edge (edge.create)
        g.add((edge_iri, RDF.type, SEMPKM.Edge))
        g.add((edge_iri, SEMPKM.source, kr_iri))
        g.add((edge_iri, SEMPKM.predicate, URIRef(f"{BP_NS}belongsToObjective")))
        g.add((edge_iri, SEMPKM.target, obj_iri))

        client = _make_rdflib_select_client(ds)
        ctx = await load_bp_inline_context(
            container_iri=str(obj_iri),
            container_type_iri=f"{BP_NS}Objective",
            container_title="Grow Adoption",
            container_values={},
            client=client,
            label_service=MagicMock(),
            shapes_service=self._kr_shapes(),
        )
        assert ctx is not None
        assert ctx["total"] >= 1
        assert len(ctx["key_results"]) == 1
        assert ctx["progress"] == 50.0

        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
            autoescape=True,
        )
        env.filters["asset_url"] = lambda name: f"/static/{name}"
        html = env.get_template(ctx["template"]).render(bp_inline=ctx)
        assert '<span class="okr-objective-progress">50.0%</span>' in html

    @pytest.mark.asyncio
    async def test_objective_with_mixed_direct_and_edge_krs_computes_average_progress(self, monkeypatch):
        import rdflib.plugins.sparql
        from rdflib import Dataset, Literal, URIRef
        from rdflib.namespace import DCTERMS, RDF, XSD
        from app.rdf.namespaces import CURRENT_GRAPH, SEMPKM

        monkeypatch.setattr(rdflib.plugins.sparql, "SPARQL_LOAD_GRAPHS", False)
        ds = Dataset()
        g = ds.graph(URIRef(CURRENT_GRAPH))

        obj_iri = URIRef(f"{BP_NS}obj-mixed")
        kr_direct = URIRef(f"{BP_NS}kr-direct-1")
        kr_edge = URIRef(f"{BP_NS}kr-edge-2")
        edge_iri = URIRef("urn:sempkm:edge:obj-kr-mixed")

        g.add((obj_iri, RDF.type, URIRef(f"{BP_NS}Objective")))
        g.add((obj_iri, DCTERMS.title, Literal("Mixed Link Objective")))

        # Direct triple link: 50 / 100 -> 50.0%
        g.add((kr_direct, RDF.type, URIRef(f"{BP_NS}KeyResult")))
        g.add((kr_direct, DCTERMS.title, Literal("Direct KR")))
        g.add((kr_direct, URIRef(f"{BP_NS}currentValue"), Literal("50", datatype=XSD.decimal)))
        g.add((kr_direct, URIRef(f"{BP_NS}targetValue"), Literal("100", datatype=XSD.decimal)))
        g.add((kr_direct, URIRef(f"{BP_NS}belongsToObjective"), obj_iri))

        # Reified sempkm:Edge link: 100 / 100 -> 100.0%
        g.add((kr_edge, RDF.type, URIRef(f"{BP_NS}KeyResult")))
        g.add((kr_edge, DCTERMS.title, Literal("Edge KR")))
        g.add((kr_edge, URIRef(f"{BP_NS}currentValue"), Literal("100", datatype=XSD.decimal)))
        g.add((kr_edge, URIRef(f"{BP_NS}targetValue"), Literal("100", datatype=XSD.decimal)))
        g.add((edge_iri, RDF.type, SEMPKM.Edge))
        g.add((edge_iri, SEMPKM.source, kr_edge))
        g.add((edge_iri, SEMPKM.predicate, URIRef(f"{BP_NS}belongsToObjective")))
        g.add((edge_iri, SEMPKM.target, obj_iri))

        client = _make_rdflib_select_client(ds)
        ctx = await load_bp_inline_context(
            container_iri=str(obj_iri),
            container_type_iri=f"{BP_NS}Objective",
            container_title="Mixed Link Objective",
            container_values={},
            client=client,
            label_service=MagicMock(),
            shapes_service=self._kr_shapes(),
        )
        assert ctx is not None
        assert ctx["total"] == 2
        assert len(ctx["key_results"]) == 2
        assert ctx["progress"] == 75.0

        env = jinja2.Environment(
            loader=jinja2.FileSystemLoader(str(TEMPLATES_DIR)),
            autoescape=True,
        )
        env.filters["asset_url"] = lambda name: f"/static/{name}"
        html = env.get_template(ctx["template"]).render(bp_inline=ctx)
        assert '<span class="okr-objective-progress">75.0%</span>' in html
