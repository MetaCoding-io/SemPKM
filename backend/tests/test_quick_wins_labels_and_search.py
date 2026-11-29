"""Regression tests for Quick Capture nav-tree recursion, Research/CRM LabelService
fallback predicates, and enriched relationship autocomplete suggestions.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.browser._helpers import get_icon_service
from app.browser.search import _format_suggestion_meta, search_router
from app.dependencies import get_label_service, get_triplestore_client
from app.services.icons import IconService
from app.services.labels import LabelService
from app.services.prefixes import PrefixRegistry

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"


def _make_user() -> User:
    return User(id=uuid.uuid4(), email="quickwins@example.com", role="owner")


class TestLabelServiceModelFallbacks:
    @pytest.mark.asyncio
    async def test_query_includes_model_predicates_after_standard_five(self):
        client = AsyncMock()
        client.query = AsyncMock(return_value={"results": {"bindings": []}})
        svc = LabelService(client, PrefixRegistry())

        await svc.resolve_batch(["https://example.org/data/Paper/uuid-1234"])
        sparql = client.query.await_args.args[0]

        # Standard 5 predicates stay first in COALESCE order, with no nested IF/COALESCE
        assert "COALESCE(?t, ?r, ?s, ?n, ?f, ?rt, ?cd, ?rs, ?rq, ?rth, ?rd)" in sparql
        assert "res:title" in sparql
        assert "res:statement" in sparql
        assert "res:question" in sparql
        assert "res:thesis" in sparql
        assert "res:description" in sparql
        assert "crm:dealName" in sparql
        assert "crm:firstName" in sparql
        assert "crm:lastName" in sparql

    @pytest.mark.asyncio
    async def test_prose_fallback_truncates_only_overlong_statements(self):
        short_iri = "https://example.org/data/Claim/short"
        long_iri = "https://example.org/data/Evidence/long"
        contact_iri = "https://example.org/data/Contact/jane"
        long_text = (
            "A longitudinal controlled trial across fourteen cohorts demonstrated "
            "statistically significant retention gains when retrieval intervals "
            "expanded across multiple weeks compared to massed rereading."
        )

        client = AsyncMock()
        client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        {
                            "iri": {"value": short_iri},
                            "label": {"value": "Retrieval practice improves recall."},
                            "prose": {"value": "Retrieval practice improves recall."},
                        },
                        {
                            "iri": {"value": long_iri},
                            "label": {"value": long_text},
                            "prose": {"value": long_text},
                        },
                        {
                            "iri": {"value": contact_iri},
                            "cfn": {"value": "Jane"},
                            "cln": {"value": "Doe"},
                        },
                    ]
                }
            }
        )
        svc = LabelService(client, PrefixRegistry())
        resolved = await svc.resolve_batch([short_iri, long_iri, contact_iri])

        assert resolved[short_iri] == "Retrieval practice improves recall."
        assert resolved[long_iri].endswith("…")
        assert len(resolved[long_iri]) <= 121
        assert resolved[contact_iri] == "Jane Doe"


class TestReferenceAutocompleteEnrichment:
    def test_format_suggestion_meta_variants(self):
        paper_meta = _format_suggestion_meta(
            {
                "authors": "Cepeda, N. J.; Pashler, H.",
                "year": "2008",
                "venue": "Psychological Bulletin",
            }
        )
        assert "Cepeda, N. J.; Pashler, H." in paper_meta
        assert "2008" in paper_meta
        assert "Psychological Bulletin" in paper_meta

        project_meta = _format_suggestion_meta(
            {
                "status": "active",
                "priority": "high",
                "desc": "Core platform architecture and workspace polish",
            }
        )
        assert project_meta.startswith("active · high · ")

        person_meta = _format_suggestion_meta(
            {"role": "Lead Developer", "email": "mailto:alice@example.com"}
        )
        assert person_meta == "Lead Developer · alice@example.com"

        concept_meta = _format_suggestion_meta(
            {"desc": "A network of real-world entities and typed semantic links."}
        )
        assert concept_meta == "A network of real-world entities and typed semantic links."

    @pytest.mark.asyncio
    async def test_search_references_renders_rich_items_and_escapes_quotes(self):
        paper_iri = "https://example.org/data/Paper/cepeda-2008"
        type_iri = "urn:sempkm:model:research:Paper"

        client = AsyncMock()
        client.query = AsyncMock(
            side_effect=[
                # 1. Instances query
                {"results": {"bindings": [{"obj": {"value": paper_iri}}]}},
                # 2. Metadata enrichment query
                {
                    "results": {
                        "bindings": [
                            {
                                "obj": {"value": paper_iri},
                                "authors": {"value": "Cepeda et al."},
                                "year": {"value": "2008"},
                                "venue": {"value": "Psychological Bulletin"},
                            }
                        ]
                    }
                },
            ]
        )

        label_svc = AsyncMock()
        label_svc.resolve_batch = AsyncMock(
            side_effect=[
                {paper_iri: "Cepeda's \"Distributed Practice\" Study"},
                {type_iri: "Paper"},
            ]
        )

        icon_svc = IconService(models_dir=REPO_ROOT / "models")

        app = FastAPI()
        app.state.templates = Jinja2Blocks(directory=str(TEMPLATES_DIR))
        app.include_router(search_router, prefix="/browser")
        app.dependency_overrides[get_current_user] = _make_user
        app.dependency_overrides[get_triplestore_client] = lambda: client
        app.dependency_overrides[get_label_service] = lambda: label_svc
        app.dependency_overrides[get_icon_service] = lambda: icon_svc

        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as ac:
            resp = await ac.get(
                "/browser/search",
                params={"type": type_iri, "q": "cepeda", "field_id": "extractedFrom"},
            )
            assert resp.status_code == 200
            html = resp.text
            assert "suggestion-item-rich" in html
            assert "suggestion-type-badge" in html
            assert ">Paper<" in html
            assert "Cepeda et al. · 2008 · Psychological Bulletin" in html
            assert 'data-field-id="extractedFrom"' in html
            assert f'data-iri="{paper_iri}"' in html
            assert "lucide.createIcons" in html
