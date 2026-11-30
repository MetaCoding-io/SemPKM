"""Tests for PKM Part 2 (Wave 4 / GH #83):

1. [[wikilink]] lifecycle completion on regular Object Notes:
   - Unresolved wikilink "Create Note" endpoint (POST /browser/wikilinks/create-note)
   - Saved Markdown body -> typed RDF edge sync via POST /browser/objects/{iri}/body
   - SHACL predicate matching + dcterms:references fallback + duplicate edge avoidance
   - Editor & Markdown Read View frontend JS tests (via Node VM)
2. ![[embed]] inline note transclusion:
   - GET /browser/embed/note partial rendering
   - Cycle/self-embed detection (A->A, A->B->A) and depth cap (depth >= 3)
   - Client-side hydrateEmbeds sanitization, image skip, and cycle/depth guard (via Node VM)
3. Reference tooltip ~200-char hover preview excerpts:
   - Markdown stripping & ~200-char truncation
   - GET /browser/tooltip/{iri} excerpt extraction from bpkm:body / urn:sempkm:body / description
4. "Unlinked Mentions" section in Relations panel:
   - GET /browser/relations/{iri} querying sempkm:Edge + direct triples + Unlinked Mentions
   - Exclusion of self and already-linked IRIs
   - POST /browser/relations/link-mention one-click edge creation & body mention conversion
"""

from __future__ import annotations

import json
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from jinja2_fragments.fastapi import Jinja2Blocks

from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.browser._wikilinks import (
    DCTERMS_REFERENCES,
    build_wikilink_edge_operations,
    extract_mention_snippet,
    extract_wikilink_tokens,
    find_unlinked_mentions,
    pick_tooltip_excerpt,
    pick_wikilink_predicate,
    strip_markdown_for_excerpt,
    truncate_excerpt,
    wrap_first_unlinked_mention,
)
from app.browser.objects import objects_router
from app.dependencies import (
    get_event_store,
    get_label_service,
    get_shapes_service,
    get_triplestore_client,
    get_validation_queue,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = REPO_ROOT / "backend" / "app" / "templates"
JS_DIR = REPO_ROOT / "frontend" / "static" / "js"


def _make_user(role: str = "owner") -> User:
    return User(
        id=uuid.uuid4(),
        email="pkm-part2-test@example.com",
        role=role,
    )


def _make_templates() -> Jinja2Blocks:
    templates = Jinja2Blocks(directory=TEMPLATES_DIR)
    templates.env.filters["asset_url"] = lambda name: f"/static/{name}"
    return templates


@dataclass
class _FakeProp:
    path: str
    name: str
    target_class: str | None = None
    max_count: int | None = None


@dataclass
class _FakeForm:
    properties: list[_FakeProp] = field(default_factory=list)


def _build_test_app(
    *,
    user: User | None = None,
    triplestore_client=None,
    label_service=None,
    shapes_service=None,
    event_store=None,
    validation_queue=None,
    search_service=None,
) -> FastAPI:
    app = FastAPI()
    app.state.templates = _make_templates()
    if search_service is not None:
        app.state.search_service = search_service

    app.include_router(objects_router, prefix="/browser")

    if user is not None:
        app.dependency_overrides[get_current_user] = lambda: user
    if triplestore_client is not None:
        app.state.triplestore_client = triplestore_client
        app.dependency_overrides[get_triplestore_client] = lambda: triplestore_client
    if label_service is not None:
        app.dependency_overrides[get_label_service] = lambda: label_service
    if shapes_service is not None:
        app.dependency_overrides[get_shapes_service] = lambda: shapes_service
    if event_store is not None:
        app.dependency_overrides[get_event_store] = lambda: event_store
    if validation_queue is not None:
        app.dependency_overrides[get_validation_queue] = lambda: validation_queue

    return app


# ---------------------------------------------------------------------------
# 1. Pure Helpers: Wikilinks, Excerpts, Mention Snippets & Wrapping
# ---------------------------------------------------------------------------


class TestPurePkmHelpers:
    def test_extract_wikilink_tokens_skips_code_and_embeds(self):
        md = (
            "Intro [[Alpha Note]] and [[Alpha Note|Alias]] and [[Beta#Heading]].\n"
            "Direct [[urn:sempkm:obj:1|Obj One]].\n"
            "Embed ![[Transcluded Note]] and inline `[[Inline Code]]`.\n"
            "```\n[[Fenced Code]]\n```\n"
        )
        tokens = extract_wikilink_tokens(md)
        assert tokens == [
            {"iri": "", "title": "Alpha Note", "alias": ""},
            {"iri": "", "title": "Beta", "alias": ""},
            {"iri": "urn:sempkm:obj:1", "title": "Obj One", "alias": "Obj One"},
        ]

    def test_strip_markdown_and_truncate_excerpt(self):
        raw = (
            "# Heading Title\n\n"
            "> Important quote about **Event Sourcing** and [[Knowledge Graph|KG]].\n\n"
            "Here is a [doc link](https://example.org) and `code()` plus extra text "
            + ("word " * 50)
        )
        plain = strip_markdown_for_excerpt(raw)
        assert not plain.startswith("#")
        assert "**" not in plain
        assert "https://example.org" not in plain
        assert "Knowledge Graph" not in plain
        assert "KG" in plain

        excerpt = truncate_excerpt(raw, max_len=200)
        assert len(excerpt) <= 200
        assert excerpt.endswith("…")

    def test_extract_mention_snippet_and_wrap_first_unlinked_mention(self):
        body = (
            "Look at `Event Sourcing` in code, and [[Event Sourcing]] already linked.\n"
            "We adopted Event Sourcing for our immutable log, and Event Sourcing again.\n"
        )
        snippet = extract_mention_snippet(body, "Event Sourcing")
        assert snippet is not None
        assert "Event Sourcing" in snippet

        wrapped = wrap_first_unlinked_mention(body, "Event Sourcing")
        assert wrapped is not None
        assert "`Event Sourcing`" in wrapped
        assert "[[Event Sourcing]] already linked." in wrapped
        assert "We adopted [[Event Sourcing]] for our immutable log, and Event Sourcing again." in wrapped

        # When only inside code/wikilink, returns None
        already = "Only `Event Sourcing` and [[Event Sourcing]]."
        assert wrap_first_unlinked_mention(already, "Event Sourcing") is None


# ---------------------------------------------------------------------------
# 2. Wikilink Create-Note & Body-to-RDF Edge Sync
# ---------------------------------------------------------------------------


class TestWikilinkLifecycleAndEdgeSync:
    async def test_pick_wikilink_predicate_uses_shacl_match_and_falls_back(self):
        client = MagicMock()
        client.query = AsyncMock(return_value={"results": {"bindings": []}})

        note_form = _FakeForm(
            properties=[
                _FakeProp(
                    path="urn:sempkm:model:basic-pkm:isAbout",
                    name="About Concepts",
                    target_class="urn:sempkm:model:basic-pkm:Concept",
                ),
                _FakeProp(
                    path="urn:sempkm:model:basic-pkm:relatedProject",
                    name="Related Project",
                    target_class="urn:sempkm:model:basic-pkm:Project",
                    max_count=1,
                ),
            ]
        )

        # Matches Concept -> bpkm:isAbout
        pred_concept = await pick_wikilink_predicate(
            client,
            None,
            "urn:note:1",
            {"urn:sempkm:model:basic-pkm:Concept"},
            source_form=note_form,
            existing_source_preds=set(),
        )
        assert pred_concept == "urn:sempkm:model:basic-pkm:isAbout"

        # Project when maxCount=1 already set -> falls back to dcterms:references
        pred_proj = await pick_wikilink_predicate(
            client,
            None,
            "urn:note:1",
            {"urn:sempkm:model:basic-pkm:Project"},
            source_form=note_form,
            existing_source_preds={"urn:sempkm:model:basic-pkm:relatedProject"},
        )
        assert pred_proj == DCTERMS_REFERENCES

        # Note -> Note (no matching SHACL class on NoteShape) -> dcterms:references
        pred_note = await pick_wikilink_predicate(
            client,
            None,
            "urn:note:1",
            {"urn:sempkm:model:basic-pkm:Note"},
            source_form=note_form,
            existing_source_preds=set(),
        )
        assert pred_note == DCTERMS_REFERENCES

    async def test_build_wikilink_edge_operations_avoids_duplicates_and_self(self):
        source_iri = "urn:note:source"
        target_new = "urn:note:target-new"
        target_dup = "urn:note:target-dup"

        async def _query(sparql: str):
            if "FILTER(LCASE(STR(?label)) IN" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {"iri": {"value": target_new}, "label": {"value": "New Target"}},
                            {"iri": {"value": target_dup}, "label": {"value": "Dup Target"}},
                            {"iri": {"value": source_iri}, "label": {"value": "Self Note"}},
                        ]
                    }
                }
            if "?s <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> ?t" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {"s": {"value": source_iri}, "t": {"value": "urn:sempkm:model:basic-pkm:Note"}},
                            {"s": {"value": target_new}, "t": {"value": "urn:sempkm:model:basic-pkm:Concept"}},
                        ]
                    }
                }
            if "SELECT DISTINCT ?pred ?target WHERE" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {"pred": {"value": DCTERMS_REFERENCES}, "target": {"value": target_dup}}
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = MagicMock()
        client.query = AsyncMock(side_effect=_query)

        shapes_svc = MagicMock()
        shapes_svc.get_form_for_type = AsyncMock(
            return_value=_FakeForm(
                properties=[
                    _FakeProp(
                        path="urn:sempkm:model:basic-pkm:isAbout",
                        name="About Concepts",
                        target_class="urn:sempkm:model:basic-pkm:Concept",
                    )
                ]
            )
        )

        body = "Link to [[New Target]], [[Dup Target]], [[Self Note]], and [[Unresolved]]."
        ops = await build_wikilink_edge_operations(
            client=client,
            shapes_service=shapes_svc,
            source_iri=source_iri,
            body_text=body,
            base_namespace="https://example.org/data/",
        )
        assert len(ops) == 1
        op = ops[0]
        assert op.operation_type == "edge.create"
        predicates = {str(o) for _, p, o in op.data_triples if str(p) == "urn:sempkm:predicate"}
        targets = {str(o) for _, p, o in op.data_triples if str(p) == "urn:sempkm:target"}
        assert predicates == {"urn:sempkm:model:basic-pkm:isAbout"}
        assert targets == {target_new}

    async def test_save_body_commits_body_and_wikilink_edges_atomically(self):
        source_iri = "https://example.org/data/note-1"
        target_iri = "https://example.org/data/note-2"

        async def _query(sparql: str):
            if "SELECT ?body WHERE" in sparql:
                return {"results": {"bindings": []}}
            if "FILTER(LCASE(STR(?label)) IN" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {"iri": {"value": target_iri}, "label": {"value": "Target Note"}}
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = MagicMock()
        client.query = AsyncMock(side_effect=_query)
        shapes_svc = MagicMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=None)
        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        event_store = MagicMock()
        event_store.commit = AsyncMock(
            return_value=SimpleNamespace(
                event_iri="urn:sempkm:event:ev-1",
                timestamp="2026-11-30T01:00:00Z",
                affected_iris=[source_iri, target_iri],
            )
        )
        val_q = MagicMock()
        val_q.enqueue = AsyncMock()

        app = _build_test_app(
            user=_make_user(),
            triplestore_client=client,
            label_service=label_svc,
            shapes_service=shapes_svc,
            event_store=event_store,
            validation_queue=val_q,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(
                f"/browser/objects/{source_iri}/body",
                content="Hello [[Target Note]]!",
                headers={"Content-Type": "text/plain"},
            )
        assert resp.status_code == 200
        assert event_store.commit.await_count == 1
        committed_ops = event_store.commit.call_args.args[0]
        assert [op.operation_type for op in committed_ops] == ["body.set", "edge.create"]

    async def test_create_note_from_wikilink_creates_note_and_optional_edge(self):
        source_iri = "https://example.org/data/note-src"
        client = MagicMock()
        client.query = AsyncMock(return_value={"results": {"bindings": []}})

        shapes_svc = MagicMock()
        shapes_svc.get_types = AsyncMock(
            return_value=[{"iri": "urn:sempkm:model:basic-pkm:Note", "label": "Note"}]
        )
        shapes_svc.get_form_for_type = AsyncMock(return_value=None)
        label_svc = MagicMock()
        label_svc.invalidate = MagicMock()
        event_store = MagicMock()
        event_store.commit = AsyncMock(
            return_value=SimpleNamespace(
                event_iri="urn:sempkm:event:ev-create",
                timestamp="2026-11-30T01:00:00Z",
                affected_iris=[],
            )
        )
        val_q = MagicMock()
        val_q.enqueue = AsyncMock()

        app = _build_test_app(
            user=_make_user(),
            triplestore_client=client,
            label_service=label_svc,
            shapes_service=shapes_svc,
            event_store=event_store,
            validation_queue=val_q,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(
                "/browser/wikilinks/create-note",
                json={"title": "Fresh Wikilink Note", "source_iri": source_iri},
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["created"] is True
        assert data["edgeCreated"] is True
        assert data["title"] == "Fresh Wikilink Note"
        assert data["iri"]
        committed_ops = event_store.commit.call_args.args[0]
        assert [op.operation_type for op in committed_ops] == ["object.create", "edge.create"]


# ---------------------------------------------------------------------------
# 3. ![[embed]] Transclusion & Cycle/Depth Protection
# ---------------------------------------------------------------------------


class TestNoteTransclusion:
    async def test_embed_note_renders_resolved_and_blocks_cycles_and_depth(self):
        note_a = "https://example.org/data/note-a"
        note_b = "https://example.org/data/note-b"

        async def _query(sparql: str):
            if f"<{note_b}> ?p ?o" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "p": {"value": "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"},
                                "o": {"value": "urn:sempkm:model:basic-pkm:Note"},
                            },
                            {
                                "p": {"value": "urn:sempkm:model:basic-pkm:body"},
                                "o": {"value": "Embedded body of B with ![[Note A]]"},
                            },
                        ]
                    }
                }
            if 'LCASE("Note B")' in sparql:
                return {
                    "results": {
                        "bindings": [
                            {"iri": {"value": note_b}, "label": {"value": "Note B"}}
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = MagicMock()
        client.query = AsyncMock(side_effect=_query)
        shapes_svc = MagicMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=None)
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                note_a: "Note A",
                note_b: "Note B",
                "urn:sempkm:model:basic-pkm:Note": "Note",
            }
        )

        app = _build_test_app(
            user=_make_user(),
            triplestore_client=client,
            label_service=label_svc,
            shapes_service=shapes_svc,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 1. Valid embed by title
            ok_resp = await ac.get(
                "/browser/embed/note",
                params={"title": "Note B", "depth": 0, "source_iri": note_a},
            )
            assert ok_resp.status_code == 200
            assert 'data-testid="sempkm-embed-card"' in ok_resp.text
            assert "Embedded body of B" in ok_resp.text
            assert 'data-embed-depth="1"' in ok_resp.text

            # 2. Cycle A -> B -> A blocked
            cycle_resp = await ac.get(
                "/browser/embed/note",
                params={"iri": note_a, "depth": 1, "visited": f"{note_a},{note_b}"},
            )
            assert cycle_resp.status_code == 200
            assert 'data-embed-guard="cycle"' in cycle_resp.text
            assert "Circular embed blocked" in cycle_resp.text

            # 3. Depth cap (depth >= 3) blocked
            depth_resp = await ac.get(
                "/browser/embed/note",
                params={"title": "Note B", "depth": 3},
            )
            assert depth_resp.status_code == 200
            assert 'data-embed-guard="max_depth"' in depth_resp.text
            assert "Maximum embed depth" in depth_resp.text

            # 4. Missing note renders Create Note action
            missing_resp = await ac.get(
                "/browser/embed/note",
                params={"title": "Nonexistent Embed", "depth": 0, "source_iri": note_a},
            )
            assert missing_resp.status_code == 200
            assert 'data-embed-status="missing"' in missing_resp.text
            assert 'data-action="create-note-from-wikilink"' in missing_resp.text


# ---------------------------------------------------------------------------
# 4. Reference Tooltip ~200-Char Hover Excerpt
# ---------------------------------------------------------------------------


class TestTooltipExcerpt:
    async def test_tooltip_renders_200_char_body_excerpt(self):
        note_iri = "https://example.org/data/note-tooltip"
        long_body = (
            "# Event Sourcing Notes\n\n"
            "Event sourcing captures **every state change** as an immutable sequence of events. "
            + ("Additional context details here. " * 10)
        )

        client = MagicMock()
        client.query = AsyncMock(
            return_value={
                "results": {
                    "bindings": [
                        {
                            "p": {"value": "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"},
                            "o": {"value": "urn:sempkm:model:basic-pkm:Note"},
                        },
                        {
                            "p": {"value": "http://purl.org/dc/terms/title"},
                            "o": {"value": "Architecture Decision"},
                        },
                        {
                            "p": {"value": "urn:sempkm:model:basic-pkm:body"},
                            "o": {"value": long_body},
                        },
                    ]
                }
            }
        )
        shapes_svc = MagicMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=None)
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                note_iri: "Architecture Decision",
                "urn:sempkm:model:basic-pkm:Note": "Note",
                "http://purl.org/dc/terms/title": "Title",
            }
        )

        app = _build_test_app(
            user=_make_user(),
            triplestore_client=client,
            label_service=label_svc,
            shapes_service=shapes_svc,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get(f"/browser/tooltip/{note_iri}")
        assert resp.status_code == 200
        html = resp.text
        assert 'data-testid="ref-tooltip-excerpt"' in html
        assert "Event sourcing captures every state change" in html
        assert "**" not in html
        # Raw body should not be dumped into property rows
        assert "Additional context details here. Additional context details here. Additional context details here. Additional context details here." not in html


# ---------------------------------------------------------------------------
# 5. Unlinked Mentions in Relations Panel & One-Click Link Action
# ---------------------------------------------------------------------------


class TestUnlinkedMentionsAndLinkAction:
    async def test_relations_panel_excludes_linked_iris_and_self_and_lists_unlinked_mentions(self):
        target_iri = "https://example.org/data/concept-es"
        linked_note = "https://example.org/data/note-linked"
        unlinked_note = "https://example.org/data/note-unlinked"

        async def _query(sparql: str):
            if "SELECT ?predicate ?object ?source WHERE" in sparql:
                return {"results": {"bindings": []}}
            if "SELECT ?subject ?predicate ?source WHERE" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "subject": {"value": linked_note},
                                "predicate": {"value": DCTERMS_REFERENCES},
                                "source": {"value": "user"},
                            }
                        ]
                    }
                }
            if "SELECT DISTINCT ?mentioner ?bodyPred ?bodyText WHERE" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "mentioner": {"value": linked_note},
                                "bodyPred": {"value": "urn:sempkm:model:basic-pkm:body"},
                                "bodyText": {"value": "Already linked Event Sourcing note."},
                            },
                            {
                                "mentioner": {"value": target_iri},
                                "bodyPred": {"value": "urn:sempkm:model:basic-pkm:body"},
                                "bodyText": {"value": "Self mention Event Sourcing."},
                            },
                            {
                                "mentioner": {"value": unlinked_note},
                                "bodyPred": {"value": "urn:sempkm:model:basic-pkm:body"},
                                "bodyText": {"value": "We discussed Event Sourcing in kickoff."},
                            },
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = MagicMock()
        client.query = AsyncMock(side_effect=_query)
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                target_iri: "Event Sourcing",
                linked_note: "Linked Note",
                unlinked_note: "Kickoff Meeting",
                DCTERMS_REFERENCES: "References",
            }
        )

        app = _build_test_app(
            user=_make_user(),
            triplestore_client=client,
            label_service=label_svc,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.get(f"/browser/relations/{target_iri}")

        assert resp.status_code == 200
        html = resp.text
        assert 'data-testid="unlinked-mentions-section"' in html
        assert "Kickoff Meeting" in html
        assert f'data-source-iri="{unlinked_note}"' in html
        assert f'data-source-iri="{linked_note}"' not in html
        assert "We discussed Event Sourcing in kickoff." in html
        assert 'data-action="link-unlinked-mention"' in html

    async def test_link_unlinked_mention_creates_edge_and_wraps_body_mention(self):
        source_iri = "https://example.org/data/note-unlinked"
        target_iri = "https://example.org/data/concept-es"

        async def _query(sparql: str):
            if "SELECT ?p ?body WHERE" in sparql:
                return {
                    "results": {
                        "bindings": [
                            {
                                "p": {"value": "urn:sempkm:model:basic-pkm:body"},
                                "body": {"value": "We discussed Event Sourcing in kickoff."},
                            }
                        ]
                    }
                }
            return {"results": {"bindings": []}}

        client = MagicMock()
        client.query = AsyncMock(side_effect=_query)
        shapes_svc = MagicMock()
        shapes_svc.get_form_for_type = AsyncMock(return_value=None)
        label_svc = MagicMock()
        label_svc.resolve_batch = AsyncMock(
            return_value={
                source_iri: "Kickoff Meeting",
                target_iri: "Event Sourcing",
            }
        )
        label_svc.invalidate = MagicMock()
        event_store = MagicMock()
        event_store.commit = AsyncMock(
            return_value=SimpleNamespace(
                event_iri="urn:sempkm:event:ev-link",
                timestamp="2026-11-30T01:00:00Z",
                affected_iris=[source_iri, target_iri],
            )
        )
        val_q = MagicMock()
        val_q.enqueue = AsyncMock()

        app = _build_test_app(
            user=_make_user(),
            triplestore_client=client,
            label_service=label_svc,
            shapes_service=shapes_svc,
            event_store=event_store,
            validation_queue=val_q,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            resp = await ac.post(
                "/browser/relations/link-mention",
                json={"source_iri": source_iri, "target_iri": target_iri},
            )
        assert resp.status_code == 200
        data = resp.json()
        assert data["linked"] is True
        assert data["edgeCreated"] is True
        assert data["bodyUpdated"] is True
        committed_ops = event_store.commit.call_args.args[0]
        assert [op.operation_type for op in committed_ops] == ["edge.create", "body.diff"]
        body_triples = [
            str(o) for _, p, o in committed_ops[1].data_triples
            if str(p) == "urn:sempkm:model:basic-pkm:body"
        ]
        assert body_triples == ["We discussed [[Event Sourcing]] in kickoff."]


# ---------------------------------------------------------------------------
# 6. Frontend JS Tests via Node VM (Create Note + ![[embed]] Guards)
# ---------------------------------------------------------------------------


class TestFrontendPkmPart2Js:
    def test_markdown_render_unresolved_create_note_and_embed_cycle_protection(self):
        md_src = (JS_DIR / "markdown-render.js").read_text(encoding="utf-8")
        script = f"""
const vm = require('vm');

function makeElement(tag) {{
  const attrs = {{}};
  const classes = new Set();
  const children = [];
  let _text = '';
  let _inner = '';
  const el = {{
    tagName: tag.toUpperCase(),
    nodeType: 1,
    parentNode: null,
    children,
    childNodes: children,
    style: {{}},
    dataset: {{}},
    className: '',
    classList: {{
      add: (...cs) => cs.forEach((c) => classes.add(c)),
      remove: (...cs) => cs.forEach((c) => classes.delete(c)),
      contains: (c) => classes.has(c),
    }},
    setAttribute: (k, v) => {{ attrs[k] = String(v); }},
    getAttribute: (k) => (k in attrs ? attrs[k] : null),
    removeAttribute: (k) => {{ delete attrs[k]; }},
    appendChild: (c) => {{ c.parentNode = el; children.push(c); return c; }},
    replaceChild: (n, o) => {{
      const idx = children.indexOf(o);
      if (idx !== -1) {{ n.parentNode = el; children[idx] = n; }}
      return o;
    }},
    closest: () => null,
    querySelector: (sel) => {{
      if (sel === '.sempkm-embed-md') return el._mdEl || null;
      if (sel === '.sempkm-embed-body') return el._bodyEl || null;
      if (sel === '.sempkm-embed--resolved') return el._resolvedEl || null;
      return null;
    }},
    querySelectorAll: () => [],
    get textContent() {{ return _text; }},
    set textContent(v) {{ _text = String(v); }},
    get innerHTML() {{ return _inner; }},
    set innerHTML(v) {{
      _inner = String(v);
      if (_inner.includes('sempkm-embed--resolved')) {{
        el._resolvedEl = {{ getAttribute: (k) => (k === 'data-embed-iri' ? 'urn:note:b' : null) }};
        el._mdEl = {{ textContent: 'Back to ![[Note A]]' }};
        el._bodyEl = makeElement('div');
      }}
    }},
  }};
  return el;
}}

const fetchCalls = [];
const openedTabs = [];
const toasts = [];
let clickHandler = null;
const bodyEl = makeElement('body');

const sandbox = {{
  window: {{
    innerWidth: 1200,
    innerHeight: 800,
    SemPKM: {{
      openTab: (iri, title) => openedTabs.push({{ iri, title }}),
      showToast: (msg) => toasts.push(msg),
      refreshNavTree: () => {{}},
      refreshRightPaneSection: () => {{}},
    }},
    fetch: async (url, init) => {{
      fetchCalls.push({{ url: String(url), method: (init && init.method) || 'GET' }});
      if (String(url).startsWith('/browser/embed/note')) {{
        return {{
          ok: true,
          text: async () => '<div class="sempkm-embed sempkm-embed--resolved" data-embed-iri="urn:note:b"><div class="sempkm-embed-md" hidden>Back to ![[Note A]]</div><div class="sempkm-embed-body"></div></div>',
        }};
      }}
      if (String(url) === '/browser/wikilinks/create-note') {{
        return {{
          ok: true,
          json: async () => ({{ iri: 'urn:note:created', title: 'Brand New Note', created: true }}),
        }};
      }}
      return {{ ok: true, json: async () => ({{ resolved: {{}} }}) }};
    }},
  }},
  document: {{
    body: bodyEl,
    addEventListener: (evt, fn) => {{ if (evt === 'click') clickHandler = fn; }},
    createElement: makeElement,
    createDocumentFragment: () => {{
      const nodes = [];
      return {{
        nodeType: 11,
        children: nodes,
        appendChild: (c) => {{ nodes.push(c); return c; }},
      }};
    }},
    createTextNode: (t) => ({{ nodeType: 3, nodeValue: String(t), parentNode: null }}),
    createTreeWalker: (root) => {{
      const list = root._textNodes || [];
      let i = 0;
      return {{ nextNode: () => (i < list.length ? list[i++] : null) }};
    }},
    getElementById: () => null,
    querySelectorAll: () => [],
  }},
  DOMPurify: {{
    sanitize: (html) => html.replace(/<script[\\s\\S]*?<\\/script>/gi, ''),
  }},
  console,
  encodeURIComponent,
}};
sandbox.globalThis = sandbox;
sandbox.window.fetch = sandbox.window.fetch;
sandbox.fetch = sandbox.window.fetch;
vm.runInNewContext({json.dumps(md_src)}, sandbox);

(async () => {{
  // 1. Self-embed A -> A is blocked client-side before any fetch
  const selfRoot = makeElement('div');
  const selfText = {{ nodeType: 3, nodeValue: 'Self ![[Note A]] here', parentNode: selfRoot }};
  selfRoot.appendChild(selfText);
  selfRoot._textNodes = [selfText];
  selfRoot.replaceChild = (frag, old) => {{
    selfRoot._replaced = frag.children;
  }};

  sandbox.window.SemPKM.hydrateEmbeds(selfRoot, {{
    sourceIri: 'urn:note:a',
    depth: 0,
    visited: ['urn:note:a'],
    visitedTitles: ['note a'],
  }});
  const selfGuard = selfRoot._replaced[1].children[0].getAttribute('data-embed-guard');

  // 2. Depth >= 3 is blocked client-side
  const deepRoot = makeElement('div');
  const deepText = {{ nodeType: 3, nodeValue: 'Deep ![[Note C]] here', parentNode: deepRoot }};
  deepRoot.appendChild(deepText);
  deepRoot._textNodes = [deepText];
  deepRoot.replaceChild = (frag) => {{ deepRoot._replaced = frag.children; }};

  sandbox.window.SemPKM.hydrateEmbeds(deepRoot, {{
    sourceIri: 'urn:note:x',
    depth: 3,
    visited: ['urn:note:x'],
    visitedTitles: [],
  }});
  const deepGuard = deepRoot._replaced[1].children[0].getAttribute('data-embed-guard');

  // 3. Valid embed B fetches /browser/embed/note once
  const okRoot = makeElement('div');
  const okText = {{ nodeType: 3, nodeValue: 'Include ![[Note B]] end', parentNode: okRoot }};
  okRoot.appendChild(okText);
  okRoot._textNodes = [okText];
  okRoot.replaceChild = (frag) => {{ okRoot._replaced = frag.children; }};
  sandbox.window.SemPKM.hydrateEmbeds(okRoot, {{
    sourceIri: 'urn:note:a',
    depth: 0,
    visited: ['urn:note:a'],
    visitedTitles: ['note a'],
  }});

  // 4. createNoteFromWikilink creates note and opens tab
  const createBtn = makeElement('button');
  createBtn.setAttribute('data-title', 'Brand New Note');
  createBtn.setAttribute('data-source-iri', 'urn:note:a');
  const created = await sandbox.window.SemPKM.createNoteFromWikilink(createBtn);

  await new Promise((r) => setTimeout(r, 20));
  console.log(JSON.stringify({{
    selfGuard,
    deepGuard,
    fetchCalls,
    created,
    openedTabs,
  }}));
}})();
"""
        proc = subprocess.run(
            ["node", "-e", script],
            check=False,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"Node failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        out = json.loads(proc.stdout)
        assert out["selfGuard"] == "cycle"
        assert out["deepGuard"] == "max_depth"
        embed_fetches = [c for c in out["fetchCalls"] if c["url"].startswith("/browser/embed/note")]
        assert len(embed_fetches) == 1
        assert "title=Note%20B" in embed_fetches[0]["url"]
        assert out["created"]["iri"] == "urn:note:created"
        assert out["openedTabs"] == [{"iri": "urn:note:created", "title": "Brand New Note"}]

    def test_editor_wikilink_autocomplete_create_note_option(self):
        editor_src = (JS_DIR / "editor.js").read_text(encoding="utf-8")
        commonjs_src = editor_src.replace("export function ", "function ")
        test_hook = "\nglobalThis.__makeCtrl = _createWikilinkController;\n"
        script_full = f"""
const vm = require('vm');
function makeEl(tag) {{
  const attrs = {{}};
  const listeners = {{}};
  const children = [];
  let _inner = '';
  return {{
    tagName: tag.toUpperCase(),
    children,
    isConnected: true,
    hidden: false,
    className: '',
    offsetWidth: 260,
    offsetHeight: 120,
    style: {{ setProperty: () => {{}} }},
    setAttribute: (k, v) => {{ attrs[k] = String(v); }},
    getAttribute: (k) => (k in attrs ? attrs[k] : null),
    hasAttribute: () => false,
    appendChild: (c) => {{ children.push(c); return c; }},
    addEventListener: (evt, fn) => {{ listeners[evt] = fn; }},
    querySelectorAll: () => [],
    get innerHTML() {{ return _inner; }},
    set innerHTML(v) {{ _inner = String(v); children.length = 0; }},
    trigger: (evt) => {{
      if (listeners[evt]) listeners[evt]({{ preventDefault: () => {{}}, stopPropagation: () => {{}} }});
    }},
    _attrs: attrs,
  }};
}}

let suggestItems = [];
const createCalls = [];
const dispatched = [];
const toasts = [];
const bodyEl = makeEl('body');

const sandbox = {{
  window: {{
    innerWidth: 1200,
    innerHeight: 800,
    SemPKM: {{
      showToast: (m) => toasts.push(m),
      refreshNavTree: () => {{}},
      refreshRightPaneSection: () => {{}},
      apiFetch: async (url, opts) => {{
        if (String(url).startsWith('/api/objects/suggest')) {{
          return {{ ok: true, json: async () => suggestItems }};
        }}
        if (String(url) === '/browser/wikilinks/create-note') {{
          createCalls.push(JSON.parse(opts.body));
          return {{ ok: true, json: async () => ({{ iri: 'urn:note:new-1', title: 'Missing Idea', created: true }}) }};
        }}
        return {{ ok: true, json: async () => ({{}}) }};
      }},
    }},
  }},
  document: {{
    body: bodyEl,
    createElement: makeEl,
  }},
  AbortController,
  setTimeout,
  clearTimeout,
  console,
  encodeURIComponent,
}};
sandbox.globalThis = sandbox;
vm.runInNewContext({json.dumps(commonjs_src + test_hook)}, sandbox);

const fakeView = {{
  state: {{
    doc: {{ toString: () => 'See [[Missing Idea' }},
    selection: {{ main: {{ empty: true, head: 18 }} }},
  }},
  dom: {{ closest: () => ({{ dataset: {{ objectIri: 'urn:note:src' }} }}) }},
  coordsAtPos: () => ({{ left: 10, top: 20, bottom: 40 }}),
  dispatch: (tr) => dispatched.push(tr),
  focus: () => {{}},
}};

(async () => {{
  const ctrl = sandbox.__makeCtrl();
  // Case 1: no matches -> renders Create Note option
  ctrl.onUpdate({{ docChanged: true, selectionSet: true, view: fakeView, state: fakeView.state }});
  await new Promise((r) => setTimeout(r, 180));
  const popup = bodyEl.children[0];
  const createBtn = popup.children.find((c) => c._attrs['data-testid'] === 'wikilink-autocomplete-create-note');
  const createOptionPresent = Boolean(createBtn);
  createBtn.trigger('mousedown');
  await new Promise((r) => setTimeout(r, 30));

  // Case 2: exact match -> does NOT render Create Note option
  suggestItems = [{{ iri: 'urn:note:existing', title: 'Missing Idea', typeLabel: 'Note' }}];
  ctrl.onUpdate({{ docChanged: true, selectionSet: true, view: fakeView, state: fakeView.state }});
  await new Promise((r) => setTimeout(r, 180));
  const exactCreateBtn = popup.children.find((c) => c._attrs['data-testid'] === 'wikilink-autocomplete-create-note');

  console.log(JSON.stringify({{
    createOptionPresent,
    exactHasCreateOption: Boolean(exactCreateBtn),
    dispatchedInsert: dispatched[0] && dispatched[0].changes && dispatched[0].changes.insert,
    createCalls,
    toasts,
  }}));
}})();
"""
        proc = subprocess.run(
            ["node", "-e", script_full],
            check=False,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"Node failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"
        out = json.loads(proc.stdout)
        assert out["createOptionPresent"] is True
        assert out["exactHasCreateOption"] is False
        assert out["dispatchedInsert"] == "[[Missing Idea]]"
        assert out["createCalls"] == [{"title": "Missing Idea", "source_iri": "urn:note:src"}]
        assert any("Missing Idea" in t for t in out["toasts"])
