"""Full "all the fixins" SemPKM demo seeder (everything except inference).

Packaged directly inside ``backend/app/demo/seed.py`` so both local Docker
Compose stacks AND SemPKMCloud's single-container ``Dockerfile.cloud`` image
can run it identically via:

    python -m app.demo.seed              # full seed
    python -m app.demo.seed --verify-only
    python -m app.demo.seed --skip-apps  # skip app venv creation

Phases (all idempotent):
    1. Install all 11 Mental Models (basic-pkm, crm, zettelkasten, research,
       agents, ppv, business-planning, personal-finance, notebook-sync,
       rss-feeds, media-scheduler) — without running inference.
    2. Seed sample RSS Feeds and Media Scheduler objects (those two models
       ship with no bundled seed data).
    3. Create 20 cross-model edges connecting objects across all models.
    4. Set rich Markdown bodies on key objects.
    5. Provision self-contained Apps (rss-reader, media-scheduler) into
       /app/data/apps/ and register them as status='running' for auto_start.
    6. Seed demo user (and existing owner if present) with tuned settings,
       3 Dashboards, 2 Spatial Canvases, 3 Saved SPARQL Queries, 5 Favorites,
       built-in AI Personas, a sample Copilot conversation, and env-based LLM
       configuration (DEMO_LLM_API_BASE_URL / DEMO_LLM_API_KEY / DEMO_LLM_DEFAULT_MODEL).
    7. Verify counts across triplestore and SQLite.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import uuid as _uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import func, select

from app.apps.manifest import parse_app_manifest
from app.apps.models import AppInstance
from app.auth.models import User
from app.canvas.service import CanvasService
from app.commands.handlers.body_set import handle_body_set
from app.commands.handlers.edge_create import handle_edge_create
from app.commands.handlers.object_create import handle_object_create
from app.commands.schemas import BodySetParams, EdgeCreateParams, ObjectCreateParams
from app.config import settings
from app.copilot.models import CopilotConversation, CopilotMessage
from app.copilot.personas import AIPersonaService
from app.dashboard.models import DashboardSpec
from app.db.session import async_session_factory
from app.events.store import EventStore
from app.favorites.models import UserFavorite
from app.models.registry import is_model_installed
from app.services.llm import LLMConfigService
from app.services.models import ModelService
from app.services.prefixes import PrefixRegistry
from app.services.settings import SettingsService
from app.sparql.query_service import QueryService
from app.triplestore.client import TriplestoreClient
from app.triplestore.setup import ensure_repository

# ---------------------------------------------------------------------------
# Namespace constants
# ---------------------------------------------------------------------------
BPKM = "urn:sempkm:model:basic-pkm:"
CRM = "urn:sempkm:model:crm:"
ZK = "urn:sempkm:model:zettelkasten:"
RES = "urn:sempkm:model:research:"
AGENTS = "urn:sempkm:model:agents:"
PPV = "urn:sempkm:model:ppv:"
BP = "urn:sempkm:model:business-planning:"
PF = "urn:sempkm:model:personal-finance:"
NB = "urn:sempkm:model:notebook-sync:"
RSS = "urn:sempkm:model:rss-feeds:"
MS = "urn:sempkm:model:media-scheduler:"
DCTERMS = "http://purl.org/dc/terms/"

# All 11 Mental Models (basic-pkm is handled first, then the remaining 10)
ALL_DEMO_MODELS: list[str] = [
    "crm",
    "zettelkasten",
    "research",
    "agents",
    "ppv",
    "business-planning",
    "personal-finance",
    "notebook-sync",
    "rss-feeds",
    "media-scheduler",
]

# Self-contained Apps that do not require external OAuth/API tokens
DEMO_APPS: list[str] = [
    "rss-reader",
    "media-scheduler",
]

# Well-known deterministic UUIDs for idempotent SQLite seeding
DEMO_USER_UUID = _uuid.UUID("00000000-0000-0000-0000-000000000000")
DEMO_DASHBOARD_UUID = _uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
DEMO_DASHBOARD_RESEARCH_UUID = _uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeee02")
DEMO_DASHBOARD_PLANNING_UUID = _uuid.UUID("aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeee03")
DEMO_COPILOT_CONV_UUID = _uuid.UUID("bbbbbbbb-cccc-dddd-eeee-ffffffff0001")

# ---------------------------------------------------------------------------
# Phase 2: Sample objects for seedless models (rss-feeds & media-scheduler)
# ---------------------------------------------------------------------------
SEED_RSS_AND_MEDIA_OBJECTS: list[dict] = [
    # RSS Feed Subscriptions
    {
        "iri": f"{RSS}seed-feed-w3c",
        "type": f"{RSS}FeedSubscription",
        "properties": {
            f"{DCTERMS}title": "W3C Semantic Web & Linked Data Blog",
            f"{RSS}feedUrl": "https://www.w3.org/blog/feed/",
            f"{RSS}siteUrl": "https://www.w3.org/blog/",
            f"{RSS}errorCount": 0,
        },
    },
    {
        "iri": f"{RSS}seed-feed-local-first",
        "type": f"{RSS}FeedSubscription",
        "properties": {
            f"{DCTERMS}title": "Local-First Software & PKM Digest",
            f"{RSS}feedUrl": "https://www.inkandswitch.com/feed.xml",
            f"{RSS}siteUrl": "https://www.inkandswitch.com/",
            f"{RSS}errorCount": 0,
        },
    },
    # RSS Articles
    {
        "iri": f"{RSS}seed-article-rdf-pkm",
        "type": f"{RSS}Article",
        "properties": {
            f"{DCTERMS}title": "Why RDF and SHACL Make Personal Knowledge Graphs Evolvable",
            f"{RSS}link": "https://www.w3.org/blog/rdf-pkm-evolvable",
            f"{RSS}author": "Dr. Elena Vance",
            f"{DCTERMS}description": "How semantic schemas and SHACL shapes let personal knowledge bases evolve without brittle migrations.",
            f"{RSS}feedSource": f"{RSS}seed-feed-w3c",
            f"{RSS}isRead": False,
            f"{RSS}isStarred": True,
            f"{RSS}articleId": "demo-rdf-pkm-001",
        },
    },
    {
        "iri": f"{RSS}seed-article-local-first",
        "type": f"{RSS}Article",
        "properties": {
            f"{DCTERMS}title": "Local-First Knowledge Tools: Owning Your Graph Forever",
            f"{RSS}link": "https://www.inkandswitch.com/local-first-pkm",
            f"{RSS}author": "Martin Kleppmann",
            f"{DCTERMS}description": "Comparing local-first storage, open RDF exports, and split-privacy cloud companions.",
            f"{RSS}feedSource": f"{RSS}seed-feed-local-first",
            f"{RSS}isRead": False,
            f"{RSS}isStarred": True,
            f"{RSS}articleId": "demo-local-first-002",
        },
    },
    {
        "iri": f"{RSS}seed-article-shacl-forms",
        "type": f"{RSS}Article",
        "properties": {
            f"{DCTERMS}title": "Generating Adaptive UIs Directly from SHACL NodeShapes",
            f"{RSS}link": "https://www.w3.org/blog/shacl-adaptive-ui",
            f"{RSS}author": "Soren Auer",
            f"{DCTERMS}description": "Using declarative SHACL property groups and constraints to render forms, tables, and graph lenses.",
            f"{RSS}feedSource": f"{RSS}seed-feed-w3c",
            f"{RSS}isRead": True,
            f"{RSS}isStarred": False,
            f"{RSS}articleId": "demo-shacl-ui-003",
        },
    },
    # Media Scheduler Categories
    {
        "iri": f"{MS}seed-cat-kg",
        "type": f"{MS}MediaCategory",
        "properties": {
            f"{DCTERMS}title": "Knowledge Graphs",
            f"{DCTERMS}description": "Talks and podcasts on RDF, SPARQL, and semantic PKM.",
            f"{MS}color": "#6366f1",
        },
    },
    {
        "iri": f"{MS}seed-cat-systems",
        "type": f"{MS}MediaCategory",
        "properties": {
            f"{DCTERMS}title": "Systems Engineering",
            f"{DCTERMS}description": "Event sourcing, local-first architecture, and distributed systems.",
            f"{MS}color": "#0ea5e9",
        },
    },
    # Media Scheduler Sources
    {
        "iri": f"{MS}seed-source-kg-podcast",
        "type": f"{MS}MediaSource",
        "properties": {
            f"{DCTERMS}title": "The Knowledge Graph Podcast",
            f"{MS}sourceType": "podcast",
            f"{MS}feedUrl": "https://example.org/feeds/kg-podcast.xml",
            f"{MS}category": f"{MS}seed-cat-kg",
            f"{MS}errorCount": 0,
        },
    },
    {
        "iri": f"{MS}seed-source-systems-video",
        "type": f"{MS}MediaSource",
        "properties": {
            f"{DCTERMS}title": "Local-First Conf Talks",
            f"{MS}sourceType": "youtube",
            f"{MS}feedUrl": "https://example.org/feeds/localfirst-talks.xml",
            f"{MS}category": f"{MS}seed-cat-systems",
            f"{MS}errorCount": 0,
        },
    },
    # Media Scheduler Items
    {
        "iri": f"{MS}seed-item-kg-podcast",
        "type": f"{MS}MediaItem",
        "properties": {
            f"{DCTERMS}title": "Ep. 42: Event-Sourced RDF Graphs in Production",
            f"{MS}enclosureUrl": "https://example.org/audio/ep42-event-sourced-rdf.mp3",
            f"{MS}externalId": "kg-pod-042",
            f"{MS}duration": 2640,
            f"{DCTERMS}description": "Deep dive on combining immutable PROV-O event graphs with materialized current-state graphs.",
            f"{MS}mediaSource": f"{MS}seed-source-kg-podcast",
            f"{MS}status": "queued",
        },
    },
    {
        "iri": f"{MS}seed-item-canvas-talk",
        "type": f"{MS}MediaItem",
        "properties": {
            f"{DCTERMS}title": "Spatial Canvases for Semantic Thought",
            f"{MS}enclosureUrl": "https://example.org/video/spatial-canvases.mp4",
            f"{MS}externalId": "lf-conf-2026-07",
            f"{MS}duration": 1820,
            f"{DCTERMS}description": "How infinite canvases bridge freeform visual thinking and formal RDF ontologies.",
            f"{MS}mediaSource": f"{MS}seed-source-systems-video",
            f"{MS}status": "in-progress",
        },
    },
]

# ---------------------------------------------------------------------------
# Phase 3: Cross-model edges (20 edges spanning all 11 Mental Models)
# ---------------------------------------------------------------------------
CROSS_MODEL_EDGES: list[dict[str, str]] = [
    # Original 12 edges (basic-pkm ↔ crm ↔ zettelkasten ↔ research)
    {
        "source": f"{BPKM}seed-person-alice",
        "target": f"{CRM}seed-contact-sarah",
        "predicate": f"{BPKM}knows",
        "label": "Alice knows Sarah (CRM contact)",
    },
    {
        "source": f"{BPKM}seed-person-bob",
        "target": f"{CRM}seed-contact-james",
        "predicate": f"{BPKM}knows",
        "label": "Bob knows James (CRM contact)",
    },
    {
        "source": f"{BPKM}seed-note-architecture",
        "target": f"{RES}seed-paper-kg-survey",
        "predicate": f"{BPKM}isAbout",
        "label": "Architecture note references KG survey paper",
    },
    {
        "source": f"{BPKM}seed-note-graph-viz",
        "target": f"{ZK}seed-perm-emergent-structure",
        "predicate": f"{BPKM}hasRelatedNote",
        "label": "Graph viz idea relates to emergent structure note",
    },
    {
        "source": f"{BPKM}seed-concept-knowledge-management",
        "target": f"{RES}seed-claim-kg-reduce-silos",
        "predicate": f"{BPKM}isAbout",
        "label": "Knowledge management concept relates to KG-reduces-silos claim",
    },
    {
        "source": f"{BPKM}seed-concept-semantic-web",
        "target": f"{ZK}seed-perm-cognitive-load",
        "predicate": f"{BPKM}relatedConcept",
        "label": "Semantic web concept relates to cognitive load note",
    },
    {
        "source": f"{CRM}seed-contact-sarah",
        "target": f"{RES}seed-paper-pkm-tools",
        "predicate": f"{CRM}knows",
        "label": "CRM contact Sarah linked to PKM tools paper",
    },
    {
        "source": f"{ZK}seed-source-ahrens",
        "target": f"{RES}seed-paper-kg-survey",
        "predicate": f"{ZK}relatedTo",
        "label": "Zettelkasten source Ahrens relates to KG survey paper",
    },
    {
        "source": f"{ZK}seed-perm-confirmation-bias",
        "target": f"{BPKM}seed-concept-event-sourcing",
        "predicate": f"{ZK}relatedTo",
        "label": "Confirmation bias note relates to event sourcing concept",
    },
    {
        "source": f"{RES}seed-claim-pkm-adoption",
        "target": f"{BPKM}seed-project-sempkm",
        "predicate": f"{RES}addresses",
        "label": "PKM adoption claim relates to SemPKM project",
    },
    {
        "source": f"{RES}seed-rq-pkm-effectiveness",
        "target": f"{ZK}seed-structure-case",
        "predicate": f"{RES}addresses",
        "label": "PKM effectiveness question relates to structured note-taking case",
    },
    {
        "source": f"{BPKM}seed-project-sempkm",
        "target": f"{CRM}seed-deal-platform",
        "predicate": f"{BPKM}relatedProject",
        "label": "SemPKM project linked to platform licensing deal",
    },
    # 8 new edges connecting ppv, business-planning, notebook-sync, personal-finance,
    # agents, rss-feeds, and media-scheduler into the unified knowledge graph
    {
        "source": f"{PPV}seed-pillar-career",
        "target": f"{BPKM}seed-project-sempkm",
        "predicate": f"{BPKM}relatedProject",
        "label": "PPV Career Pillar links to SemPKM project",
    },
    {
        "source": f"{BP}seed-item-strategy-doc",
        "target": f"{BPKM}seed-project-sempkm",
        "predicate": f"{BPKM}relatedProject",
        "label": "Eisenhower strategy doc links to SemPKM project",
    },
    {
        "source": f"{NB}seed-notebook-field-a5",
        "target": f"{BPKM}seed-note-architecture",
        "predicate": f"{BPKM}hasRelatedNote",
        "label": "Field A5 notebook links to Architecture note",
    },
    {
        "source": f"{PF}seed-budget-groceries-2026",
        "target": f"{PPV}seed-pillar-health",
        "predicate": f"{BPKM}isAbout",
        "label": "Groceries budget aligns with PPV Health Pillar",
    },
    {
        "source": f"{AGENTS}seed-task-triage-agent",
        "target": f"{BPKM}seed-project-sempkm",
        "predicate": f"{BPKM}relatedProject",
        "label": "Task Triage Agent monitors SemPKM project",
    },
    {
        "source": f"{RSS}seed-article-rdf-pkm",
        "target": f"{BPKM}seed-concept-semantic-web",
        "predicate": f"{BPKM}isAbout",
        "label": "RSS RDF-PKM article relates to Semantic Web concept",
    },
    {
        "source": f"{RSS}seed-article-local-first",
        "target": f"{RES}seed-paper-pkm-tools",
        "predicate": f"{BPKM}isAbout",
        "label": "RSS Local-First article relates to PKM tools paper",
    },
    {
        "source": f"{MS}seed-item-kg-podcast",
        "target": f"{RES}seed-paper-kg-survey",
        "predicate": f"{BPKM}isAbout",
        "label": "KG Podcast episode relates to KG survey paper",
    },
]

# ---------------------------------------------------------------------------
# Phase 4: Rich Markdown bodies
# ---------------------------------------------------------------------------
MARKDOWN_BODIES: dict[str, str] = {
    f"{BPKM}seed-note-architecture": """\
# Architecture Decision: Event Sourcing

## Context

SemPKM needed a persistence strategy that preserves the full history of every \
knowledge graph change while supporting real-time materialized views. After \
evaluating several approaches, event sourcing with RDF materialization was chosen.

## Key Decisions

- **Immutable event graphs**: Every write creates a named graph containing the \
operation metadata and data triples. These are never modified or deleted.
- **Current-state materialization**: A `urn:sempkm:current` graph is maintained \
by applying INSERT/DELETE operations atomically within the same RDF4J transaction.
- **SPARQL-native**: Both event storage and materialization use standard SPARQL \
UPDATE operations — no proprietary APIs.

## Trade-offs

| Aspect | Benefit | Cost |
|--------|---------|------|
| History | Full audit trail for every change | Storage grows linearly |
| Queries | Fast reads from materialized graph | Write path is 2× slower |
| Debugging | Can replay any point in time | Replay tooling requires care |
""",
    f"{BPKM}seed-note-kickoff": """\
# Meeting: Project Kickoff

**Date:** 2025-01-15  
**Attendees:** Alice, Bob, Carol

## Discussion Notes

Alice presented the vision for SemPKM as a *semantic personal knowledge manager* \
that uses RDF and SHACL to provide structured, validated, interconnected knowledge \
management. The key differentiator is **Mental Models** — installable ontology \
packages that define types, shapes, views, and seed data.

## Action Items

- [ ] Alice: Draft architecture decision record for event sourcing
- [ ] Bob: Set up CI/CD pipeline with Docker Compose
- [x] Carol: Create wireframes for explorer panel
""",
    f"{BPKM}seed-note-graph-viz": """\
# Idea: Graph Visualization

## The Problem

Knowledge graphs are powerful but invisible. Users create objects and connections \
but can't *see* the emergent structure of their knowledge. A graph visualization \
and spatial canvas make implicit patterns explicit.

## Approaches Considered

1. **Force-directed layout** — naturally clusters connected nodes together.
2. **Spatial Canvas** — lets users arrange notes, frames, and live views spatially.
""",
    f"{ZK}seed-perm-cognitive-load": """\
# Externalized Thinking Reduces Cognitive Load

Working memory is severely bottlenecked at roughly four chunks of information. \
When knowledge workers hold complex relationships in their heads, mental energy \
goes into *maintenance* rather than *synthesis*.

Externalizing atomic ideas into a linked knowledge graph frees working memory \
for pattern recognition and higher-order reasoning.
""",
    f"{ZK}seed-perm-emergent-structure": """\
# Structure Emerges from Connections, Not Planning

Top-down folder hierarchies force premature categorization before you understand \
how ideas relate. Bottom-up linking lets structure emerge organically from \
density of connections across notes, projects, and research claims.
""",
    f"{ZK}seed-structure-case": """\
# The Case for Structured Note-Taking

Unstructured notes are easy to write but hard to query. SemPKM pairs freeform \
Markdown bodies with SHACL-typed properties and RDF relationships so every note \
remains readable *and* queryable via SPARQL, tables, kanban boards, and canvases.
""",
    f"{RES}seed-paper-kg-survey": """\
# Knowledge Graphs: A Survey of Techniques and Applications

Surveys representation learning, RDF/OWL ontologies, SHACL validation, and \
practical graph query architectures across enterprise and personal domains.
""",
    f"{RES}seed-paper-pkm-tools": """\
# Personal Knowledge Management Tools: A Comparative Analysis

Compares markdown-based link graphs, block-based outliners, and semantic RDF \
platforms along portability, schema evolution, and query expressiveness.
""",
    f"{BPKM}seed-concept-knowledge-management": """\
# Knowledge Management

The discipline of capturing, structuring, validating, and connecting information \
so that insights compound over time rather than decaying in isolated silos.
""",
    f"{BPKM}seed-concept-event-sourcing": """\
# Event Sourcing

Storing every state transition as an immutable, timestamped event record rather \
than overwriting state in place — enabling full auditability, time-travel diffs, \
and safe undo.
""",
    f"{RSS}seed-article-rdf-pkm": """\
# Why RDF and SHACL Make Personal Knowledge Graphs Evolvable

Unlike rigid relational tables, RDF graphs allow multiple domain ontologies \
(PKM, CRM, Research, Finance, Planning) to coexist on the same nodes without \
schema collisions. Adding a new Mental Model immediately extends the UI with \
forms, views, and icons.
""",
    f"{AGENTS}seed-task-triage-agent": """\
# Task Triage Assistant

A Semantic Agent governed by SHACL command grants and epistemic quarantine. \
When ambiguous tasks appear in the graph, it drafts structured triage proposals \
as **Hypotheses** for human review before any changes touch `urn:sempkm:current`.
""",
}

# ---------------------------------------------------------------------------
# Phase 6: Showcase Spatial Canvases, Saved Queries, Favorites, Settings
# ---------------------------------------------------------------------------
DEMO_CANVASES: list[dict] = [
    {
        "name": "SemPKM Knowledge Architecture",
        "document": {
            "nodes": [
                {
                    "id": "demo-node-project",
                    "type": "object",
                    "iri": f"{BPKM}seed-project-sempkm",
                    "title": "SemPKM Platform",
                    "x": 360,
                    "y": 140,
                    "width": 260,
                    "height": 120,
                },
                {
                    "id": "demo-node-arch",
                    "type": "object",
                    "iri": f"{BPKM}seed-note-architecture",
                    "title": "Architecture Decision: Event Sourcing",
                    "x": 60,
                    "y": 320,
                    "width": 260,
                    "height": 130,
                },
                {
                    "id": "demo-node-paper",
                    "type": "object",
                    "iri": f"{RES}seed-paper-kg-survey",
                    "title": "Knowledge Graphs: A Survey",
                    "x": 360,
                    "y": 340,
                    "width": 260,
                    "height": 130,
                },
                {
                    "id": "demo-node-agent",
                    "type": "object",
                    "iri": f"{AGENTS}seed-task-triage-agent",
                    "title": "Task Triage Assistant",
                    "x": 680,
                    "y": 140,
                    "width": 260,
                    "height": 120,
                },
                {
                    "id": "demo-node-deal",
                    "type": "object",
                    "iri": f"{CRM}seed-deal-platform",
                    "title": "Platform Licensing Deal",
                    "x": 680,
                    "y": 340,
                    "width": 260,
                    "height": 120,
                },
                {
                    "id": "demo-sticky-welcome",
                    "type": "sticky",
                    "title": "Welcome to Spatial Canvas",
                    "text": "Drag cards, double-click to inspect, or open AI Convo to synthesize across all 11 Mental Models.",
                    "color": "#fef3c7",
                    "x": 60,
                    "y": 140,
                    "width": 250,
                    "height": 120,
                },
            ],
            "edges": [
                {
                    "id": "demo-edge-1",
                    "source": "demo-node-arch",
                    "target": "demo-node-paper",
                    "label": "isAbout",
                },
                {
                    "id": "demo-edge-2",
                    "source": "demo-node-agent",
                    "target": "demo-node-project",
                    "label": "relatedProject",
                },
                {
                    "id": "demo-edge-3",
                    "source": "demo-node-project",
                    "target": "demo-node-deal",
                    "label": "relatedProject",
                },
            ],
            "viewport": {"x": 0, "y": 0, "zoom": 0.9},
        },
    },
    {
        "name": "Research Synthesis Map",
        "document": {
            "nodes": [
                {
                    "id": "res-node-rq",
                    "type": "object",
                    "iri": f"{RES}seed-rq-pkm-effectiveness",
                    "title": "PKM Effectiveness Question",
                    "x": 320,
                    "y": 80,
                    "width": 280,
                    "height": 120,
                },
                {
                    "id": "res-node-claim-silos",
                    "type": "object",
                    "iri": f"{RES}seed-claim-kg-reduce-silos",
                    "title": "Knowledge Graphs Reduce Silos",
                    "x": 80,
                    "y": 280,
                    "width": 260,
                    "height": 120,
                },
                {
                    "id": "res-node-claim-adoption",
                    "type": "object",
                    "iri": f"{RES}seed-claim-pkm-adoption",
                    "title": "Structured PKM Adoption",
                    "x": 580,
                    "y": 280,
                    "width": 260,
                    "height": 120,
                },
                {
                    "id": "res-node-zk-case",
                    "type": "object",
                    "iri": f"{ZK}seed-structure-case",
                    "title": "The Case for Structured Note-Taking",
                    "x": 320,
                    "y": 460,
                    "width": 280,
                    "height": 120,
                },
            ],
            "edges": [
                {
                    "id": "res-edge-1",
                    "source": "res-node-rq",
                    "target": "res-node-zk-case",
                    "label": "addresses",
                },
                {
                    "id": "res-edge-2",
                    "source": "res-node-claim-silos",
                    "target": "res-node-rq",
                    "label": "supports",
                },
                {
                    "id": "res-edge-3",
                    "source": "res-node-claim-adoption",
                    "target": "res-node-rq",
                    "label": "supports",
                },
            ],
            "viewport": {"x": 0, "y": 0, "zoom": 0.9},
        },
    },
]

DEMO_SAVED_QUERIES: list[dict[str, str]] = [
    {
        "name": "Cross-Model Connections",
        "description": "Lists all explicit semantic edges connecting objects across Mental Models.",
        "query_text": """\
PREFIX sempkm: <urn:sempkm:>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

SELECT ?source ?sourceTitle ?predicate ?target ?targetTitle WHERE {
  ?edge a sempkm:Edge ;
        sempkm:source ?source ;
        sempkm:predicate ?predicate ;
        sempkm:target ?target .
  OPTIONAL { ?source dcterms:title|rdfs:label ?sourceTitle }
  OPTIONAL { ?target dcterms:title|rdfs:label ?targetTitle }
}
LIMIT 50""",
    },
    {
        "name": "Research Papers & Claims",
        "description": "Shows seeded Research Papers, Claims, and Research Questions.",
        "query_text": """\
PREFIX res: <urn:sempkm:model:research:>
PREFIX dcterms: <http://purl.org/dc/terms/>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>

SELECT ?item ?type ?title WHERE {
  ?item a ?type .
  FILTER(?type IN (res:Paper, res:Claim, res:ResearchQuestion))
  OPTIONAL { ?item dcterms:title|rdfs:label ?title }
}
ORDER BY ?type ?title""",
    },
    {
        "name": "Starred RSS Articles & Queued Media",
        "description": "Combines starred articles from RSS Feeds with queued items from Media Scheduler.",
        "query_text": """\
PREFIX rss: <urn:sempkm:model:rss-feeds:>
PREFIX ms: <urn:sempkm:model:media-scheduler:>
PREFIX dcterms: <http://purl.org/dc/terms/>

SELECT ?item ?kind ?title WHERE {
  {
    ?item a rss:Article ;
          dcterms:title ?title ;
          rss:isStarred true .
    BIND("Starred Article" AS ?kind)
  } UNION {
    ?item a ms:MediaItem ;
          dcterms:title ?title .
    BIND("Media Item" AS ?kind)
  }
}
ORDER BY ?kind ?title""",
    },
]

DEMO_FAVORITE_IRIS: list[str] = [
    f"{BPKM}seed-project-sempkm",
    f"{BPKM}seed-note-architecture",
    f"{RES}seed-paper-kg-survey",
    f"{BP}seed-matrix-priorities",
    f"{AGENTS}seed-task-triage-agent",
]

DEMO_USER_SETTINGS: dict[str, str] = {
    "core.showAdminInSidebar": "true",
    "core.developerMode": "true",
}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _print_header(phase_num: int, total: int, title: str) -> None:
    print(f"\n{'=' * 60}")
    print(f"[{phase_num}/{total}] {title}")
    print("=" * 60)


async def _object_exists(client: TriplestoreClient, iri: str) -> bool:
    sparql = f"""ASK {{
  GRAPH <urn:sempkm:current> {{
    <{iri}> a ?t .
  }}
}}"""
    result = await client.query(sparql)
    return bool(result.get("boolean", False))


async def _edge_exists(
    client: TriplestoreClient,
    source: str,
    target: str,
    predicate: str,
) -> bool:
    sparql = f"""ASK {{
  GRAPH <urn:sempkm:current> {{
    ?edge a <urn:sempkm:Edge> ;
          <urn:sempkm:source> <{source}> ;
          <urn:sempkm:target> <{target}> ;
          <urn:sempkm:predicate> <{predicate}> .
  }}
}}"""
    result = await client.query(sparql)
    return bool(result.get("boolean", False))


async def sync_demo_llm_config_from_env() -> bool:
    """Sync DEMO_LLM_* (or LLM_API_URL) env vars into InstanceConfig if set.

    Safe to call from both the seeder CLI and FastAPI lifespan startup.
    Returns True if an LLM base URL was synced, False otherwise.
    """
    base_url = (
        settings.demo_llm_api_base_url.strip()
        or os.environ.get("LLM_API_URL", "").strip()
    )
    if not base_url:
        return False

    api_key = settings.demo_llm_api_key.strip() or None
    default_model = settings.demo_llm_default_model.strip() or None

    svc = LLMConfigService()
    async with async_session_factory() as session:
        await svc.save_config(
            session,
            api_base_url=base_url,
            api_key=api_key,
            default_model=default_model,
        )
    return True


# ---------------------------------------------------------------------------
# Phase 1: Install all 11 Mental Models (no inference)
# ---------------------------------------------------------------------------
async def phase_install_models(
    client: TriplestoreClient,
    model_service: ModelService,
    models_root: Path,
) -> tuple[int, int, int]:
    _print_header(1, 7, "Installing All 11 Mental Models (No Inference)")
    installed = 0
    skipped = 0
    errors = 0

    if await is_model_installed(client, "basic-pkm"):
        print("  ✓ basic-pkm: already installed")
        skipped += 1
    else:
        try:
            await model_service.install(models_root / "basic-pkm")
            print("  ✓ basic-pkm: installed successfully")
            installed += 1
        except Exception as e:
            print(f"  ✗ basic-pkm: install failed — {e}")
            errors += 1

    for model_id in ALL_DEMO_MODELS:
        try:
            if await is_model_installed(client, model_id):
                print(f"  ✓ {model_id}: already installed (skipped)")
                skipped += 1
            else:
                model_path = models_root / model_id
                await model_service.install(model_path)
                print(f"  ✓ {model_id}: installed successfully")
                installed += 1
        except Exception as e:
            print(f"  ✗ {model_id}: install failed — {e}")
            errors += 1

    print(f"\n  Summary: {installed} installed, {skipped} skipped, {errors} errors")
    return installed, skipped, errors


# ---------------------------------------------------------------------------
# Phase 2: Seed RSS Feeds & Media Scheduler sample objects
# ---------------------------------------------------------------------------
async def phase_seed_extra_objects(
    client: TriplestoreClient,
    event_store: EventStore,
) -> tuple[int, int, int]:
    _print_header(2, 7, "Seeding RSS Feeds & Media Scheduler Sample Objects")
    created = 0
    skipped = 0
    errors = 0

    for obj in SEED_RSS_AND_MEDIA_OBJECTS:
        iri = obj["iri"]
        slug = iri.split(":")[-1]
        try:
            if await _object_exists(client, iri):
                print(f"  ✓ {slug}: already exists (skipped)")
                skipped += 1
                continue

            params = ObjectCreateParams(
                type=obj["type"],
                slug=slug,
                properties=obj["properties"],
            )
            op = await handle_object_create(params, settings.base_namespace)
            # Rewrite generated IRI to deterministic seed IRI so cross-model
            # edges and idempotency checks always match across resets.
            from rdflib import URIRef

            old_iri = URIRef(op.affected_iris[0])
            new_iri = URIRef(iri)
            remapped_inserts = [
                (
                    new_iri if s == old_iri else s,
                    p,
                    new_iri if o == old_iri else o,
                )
                for s, p, o in op.data_triples
            ]
            op.data_triples = remapped_inserts
            op.materialize_inserts = remapped_inserts
            op.affected_iris = [iri]
            await event_store.commit(
                [op],
                performed_by=None,
                performed_by_role=None,
            )
            print(f"  ✓ {slug}: created")
            created += 1
        except Exception as e:
            print(f"  ✗ {slug}: failed — {e}")
            errors += 1

    print(f"\n  Summary: {created} created, {skipped} skipped, {errors} errors")
    return created, skipped, errors


# ---------------------------------------------------------------------------
# Phase 3: Create cross-model edges
# ---------------------------------------------------------------------------
async def phase_create_edges(
    client: TriplestoreClient,
    event_store: EventStore,
) -> tuple[int, int, int]:
    _print_header(3, 7, "Creating Cross-Model Edges")
    created = 0
    skipped = 0
    errors = 0

    for edge_def in CROSS_MODEL_EDGES:
        source = edge_def["source"]
        target = edge_def["target"]
        predicate = edge_def["predicate"]
        label = edge_def["label"]
        try:
            if await _edge_exists(client, source, target, predicate):
                print(f"  ✓ {label}: already exists (skipped)")
                skipped += 1
                continue

            params = EdgeCreateParams(
                source=source,
                target=target,
                predicate=predicate,
            )
            operation = await handle_edge_create(params, settings.base_namespace)
            await event_store.commit(
                [operation],
                performed_by=None,
                performed_by_role=None,
            )
            print(f"  ✓ {label}: created")
            created += 1
        except Exception as e:
            print(f"  ✗ {label}: failed — {e}")
            errors += 1

    print(f"\n  Summary: {created} created, {skipped} skipped, {errors} errors")
    return created, skipped, errors


# ---------------------------------------------------------------------------
# Phase 4: Set Markdown bodies
# ---------------------------------------------------------------------------
async def phase_set_bodies(event_store: EventStore) -> tuple[int, int]:
    _print_header(4, 7, "Setting Markdown Bodies")
    set_count = 0
    errors = 0

    for iri, body in MARKDOWN_BODIES.items():
        label = iri.split(":")[-1]
        try:
            params = BodySetParams(iri=iri, body=body)
            operation = await handle_body_set(params, settings.base_namespace)
            await event_store.commit(
                [operation],
                performed_by=None,
                performed_by_role=None,
            )
            lines = body.strip().splitlines()
            title = lines[0].lstrip("# ").strip() if lines else "(empty)"
            print(f'  ✓ {label}: "{title}" ({len(body)} chars)')
            set_count += 1
        except Exception as e:
            print(f"  ✗ {label}: failed — {e}")
            errors += 1

    print(f"\n  Summary: {set_count} set, {errors} errors")
    return set_count, errors


# ---------------------------------------------------------------------------
# Phase 5: Provision self-contained Apps (rss-reader, media-scheduler)
# ---------------------------------------------------------------------------
async def phase_install_apps(
    apps_root: Path,
    data_dir: Path,
    skip_apps: bool = False,
) -> tuple[int, int, int]:
    _print_header(5, 7, "Provisioning Self-Contained Demo Apps")
    if skip_apps:
        print("  ⊘ --skip-apps set: skipping app provisioning")
        return 0, len(DEMO_APPS), 0

    from app.apps.manager import AppManager

    installed = 0
    skipped = 0
    errors = 0

    app_manager = AppManager(
        session_factory=async_session_factory,
        triplestore_client=None,
        apps_dir=apps_root,
        data_dir=data_dir / "apps",
        platform_url="http://127.0.0.1:8000",
    )

    for app_id in DEMO_APPS:
        app_dir = apps_root / app_id
        manifest_path = app_dir / "manifest.yaml"
        if not manifest_path.is_file():
            print(f"  ✗ {app_id}: manifest not found at {manifest_path}")
            errors += 1
            continue

        try:
            async with async_session_factory() as session:
                existing = await session.get(AppInstance, app_id)
                if existing:
                    print(f"  ✓ {app_id}: already provisioned (status={existing.status}, skipped)")
                    skipped += 1
                    continue

            manifest = parse_app_manifest(str(manifest_path))
            manifest_hash = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            req_file = app_dir / manifest.backend.requirements

            app_data = data_dir / "apps" / app_id
            app_data.mkdir(parents=True, exist_ok=True)
            venv_path = app_data / "venv"
            venv_python = venv_path / "bin" / "python"

            await app_manager._run_uv(["venv", "--system-site-packages", str(venv_path)])
            app_manager._write_platform_pth_bridge(venv_path)

            if req_file.is_file():
                await app_manager._run_uv([
                    "pip", "install", "--no-cache",
                    "-r", str(req_file),
                    "--python", str(venv_python),
                ])

            if not await app_manager._is_sdk_importable(venv_python):
                sdk_path = Path("/app/backend/sdk")
                if not sdk_path.is_dir():
                    sdk_path = Path(__file__).resolve().parents[2] / "sdk"
                if sdk_path.is_dir():
                    await app_manager._run_uv([
                        "pip", "install", "--no-cache",
                        str(sdk_path),
                        "--python", str(venv_python),
                    ])

            app_manager._copy_static_assets(app_id, app_dir)

            now = datetime.now(timezone.utc)
            async with async_session_factory() as session:
                session.add(
                    AppInstance(
                        app_id=app_id,
                        version=manifest.version,
                        status="running",
                        manifest_hash=manifest_hash,
                        installed_at=now,
                    )
                )
                await session.commit()

            print(f"  ✓ {app_id} (v{manifest.version}): provisioned (auto-starts on API boot/restart)")
            installed += 1
        except Exception as e:
            print(f"  ✗ {app_id}: provisioning failed — {e}")
            errors += 1

    print(f"\n  Summary: {installed} provisioned, {skipped} skipped, {errors} errors")
    return installed, skipped, errors


# ---------------------------------------------------------------------------
# Phase 6: Demo User, Settings, Dashboards, Canvases, Queries, Favorites, AI
# ---------------------------------------------------------------------------
async def _seed_user_workspace_polish(
    user_id: _uuid.UUID,
    label: str,
    client: TriplestoreClient,
) -> None:
    """Seed settings, canvases, favorites, personas, copilot chat, and saved queries for *user_id*."""
    settings_svc = SettingsService()
    canvas_svc = CanvasService()
    persona_svc = AIPersonaService()
    query_svc = QueryService(client)

    async with async_session_factory() as session:
        # 1. Tuned settings
        for key, val in DEMO_USER_SETTINGS.items():
            await settings_svc.set_override(user_id, key, val, session)

        # 2. Spatial Canvases (idempotent by name)
        existing_sessions = await canvas_svc.list_sessions(user_id, session)
        existing_canvas_names = {s.get("name") for s in existing_sessions}
        canvases_created = 0
        for canvas_def in DEMO_CANVASES:
            if canvas_def["name"] not in existing_canvas_names:
                await canvas_svc.create_session(
                    user_id, canvas_def["name"], canvas_def["document"], session
                )
                canvases_created += 1

        # 3. Favorites (idempotent)
        existing_favs_result = await session.execute(
            select(UserFavorite.object_iri).where(UserFavorite.user_id == user_id)
        )
        existing_favs = set(existing_favs_result.scalars().all())
        favs_created = 0
        for iri in DEMO_FAVORITE_IRIS:
            if iri not in existing_favs:
                session.add(UserFavorite(user_id=user_id, object_iri=iri))
                favs_created += 1
        if favs_created:
            await session.commit()

        # 4. Built-in AI Personas
        await persona_svc.seed_builtins(session, user_id)

        # 5. Sample Copilot Conversation (for demo user only or first-time owner)
        existing_conv_res = await session.execute(
            select(CopilotConversation).where(
                CopilotConversation.user_id == user_id,
                CopilotConversation.title == "Explore the SemPKM Demo Graph",
            )
        )
        if existing_conv_res.scalar_one_or_none() is None:
            conv = CopilotConversation(
                id=DEMO_COPILOT_CONV_UUID if user_id == DEMO_USER_UUID else _uuid.uuid4(),
                user_id=user_id,
                title="Explore the SemPKM Demo Graph",
            )
            session.add(conv)
            await session.flush()
            session.add(
                CopilotMessage(
                    conversation_id=conv.id,
                    role="user",
                    content="Which objects connect the SemPKM project to our Research and CRM models?",
                )
            )
            session.add(
                CopilotMessage(
                    conversation_id=conv.id,
                    role="assistant",
                    content=(
                        "Your knowledge graph links **SemPKM** across multiple Mental Models:\n\n"
                        "- **CRM:** `Platform Licensing Deal` connects via `bpkm:relatedProject`\n"
                        "- **Research:** `Structured PKM Adoption` claim addresses the SemPKM project, and "
                        "`Architecture Decision: Event Sourcing` references `Knowledge Graphs: A Survey`\n"
                        "- **Semantic Agents:** `Task Triage Assistant` monitors the project\n\n"
                        "You can inspect every cross-model edge with:\n"
                        "```sparql\n"
                        "SELECT ?s ?p ?o WHERE {\n"
                        "  ?e a <urn:sempkm:Edge> ; <urn:sempkm:source> ?s ; "
                        "<urn:sempkm:predicate> ?p ; <urn:sempkm:target> ?o .\n"
                        "} LIMIT 25\n"
                        "```"
                    ),
                )
            )
            await session.commit()

    # 6. Saved SPARQL queries (RDF-backed, idempotent by name)
    existing_queries = await query_svc.list_user_queries(user_id)
    existing_q_names = {q.name for q in existing_queries}
    queries_created = 0
    for qdef in DEMO_SAVED_QUERIES:
        if qdef["name"] not in existing_q_names:
            await query_svc.save_query(
                user_id=user_id,
                name=qdef["name"],
                query_text=qdef["query_text"],
                description=qdef["description"],
            )
            queries_created += 1

    print(
        f"  ✓ Workspace polish ({label}): settings={len(DEMO_USER_SETTINGS)}, "
        f"+{canvases_created} canvases, +{favs_created} favorites, +{queries_created} saved queries"
    )


async def phase_create_workspace_artifacts(client: TriplestoreClient) -> None:
    _print_header(6, 7, "Seeding Demo User, Dashboards, Canvases, Queries, AI & LLM")

    target_users: list[tuple[_uuid.UUID, str]] = []

    async with async_session_factory() as session:
        # Ensure demo user exists
        demo_user = User(
            id=DEMO_USER_UUID,
            email="demo@sempkm.app",
            display_name="Demo Visitor",
            role="guest",
        )
        await session.merge(demo_user)
        await session.flush()
        target_users.append((DEMO_USER_UUID, "demo@sempkm.app"))
        print("  ✓ Demo user ensured (demo@sempkm.app)")

        # Also polish any existing owner user (e.g. admin@example.com on dev/slot stacks)
        owner_res = await session.execute(
            select(User).where(User.role == "owner").limit(1)
        )
        owner = owner_res.scalar_one_or_none()
        if owner and owner.id != DEMO_USER_UUID:
            target_users.append((owner.id, owner.email))

        # Seed 3 rich dashboards for demo user (idempotent upsert by UUID)
        dashboard_defs = [
            (
                DEMO_DASHBOARD_UUID,
                "Demo Dashboard",
                "Cross-view context filtering across all 11 Mental Models. Click a row in the table to filter the graph.",
                "sidebar-main",
                [
                    {
                        "type": "view-embed",
                        "slot": "sidebar",
                        "config": {
                            "spec_iri": "generic:table",
                            "renderer_type": "table",
                            "emits_context": True,
                        },
                    },
                    {
                        "type": "view-embed",
                        "slot": "main",
                        "config": {
                            "spec_iri": "generic:graph",
                            "renderer_type": "graph",
                            "listens_to_context": "iri",
                        },
                    },
                ],
            ),
            (
                DEMO_DASHBOARD_RESEARCH_UUID,
                "Research & Zettelkasten Hub",
                "Explore academic papers, claims, and permanent Zettelkasten notes side by side.",
                "grid-2x2",
                [
                    {
                        "type": "markdown",
                        "slot": "top-left",
                        "config": {
                            "content": "### Research & Zettelkasten\nBrowse claims, papers, and atomic notes connected across models."
                        },
                    },
                    {
                        "type": "view-embed",
                        "slot": "top-right",
                        "config": {
                            "spec_iri": "generic:graph",
                            "renderer_type": "graph",
                        },
                    },
                    {
                        "type": "view-embed",
                        "slot": "bottom-left",
                        "config": {
                            "spec_iri": f"generic:table:{RES}Paper",
                            "renderer_type": "table",
                        },
                    },
                    {
                        "type": "view-embed",
                        "slot": "bottom-right",
                        "config": {
                            "spec_iri": f"generic:card:{ZK}PermanentNote",
                            "renderer_type": "card",
                        },
                    },
                ],
            ),
            (
                DEMO_DASHBOARD_PLANNING_UUID,
                "Life & Planning Overview",
                "PPV pillars, Business Planning Eisenhower priorities, and Personal Finance snapshots.",
                "sidebar-main",
                [
                    {
                        "type": "markdown",
                        "slot": "sidebar",
                        "config": {
                            "content": "### All 11 Mental Models Active\n- Basic PKM, CRM, Zettelkasten, Research\n- PPV, Business Planning, Personal Finance\n- Notebook Sync, Semantic Agents, RSS Feeds, Media Scheduler"
                        },
                    },
                    {
                        "type": "view-embed",
                        "slot": "main",
                        "config": {
                            "spec_iri": f"generic:table:{BP}EisenhowerItem",
                            "renderer_type": "table",
                        },
                    },
                ],
            ),
        ]

        for dash_id, name, desc, layout, blocks in dashboard_defs:
            blocks_str = json.dumps(blocks)
            res = await session.execute(
                select(DashboardSpec).where(DashboardSpec.id == dash_id)
            )
            existing_dash = res.scalar_one_or_none()
            if existing_dash:
                if existing_dash.blocks_json != blocks_str or existing_dash.layout != layout:
                    existing_dash.name = name
                    existing_dash.description = desc
                    existing_dash.layout = layout
                    existing_dash.blocks_json = blocks_str
                    print(f"  ✓ Dashboard '{name}': updated to canonical generic view specs")
                else:
                    print(f"  ✓ Dashboard '{name}': already up to date (skipped)")
            else:
                session.add(
                    DashboardSpec(
                        id=dash_id,
                        user_id=DEMO_USER_UUID,
                        name=name,
                        description=desc,
                        layout=layout,
                        blocks_json=blocks_str,
                    )
                )
                print(f"  ✓ Dashboard '{name}': created")

        await session.commit()

    # Apply workspace polish to demo user (and owner if present)
    for uid, label in target_users:
        await _seed_user_workspace_polish(uid, label, client)

    # Sync LLM config from env vars if provided
    llm_synced = await sync_demo_llm_config_from_env()
    if llm_synced:
        print("  ✓ LLM config synced from DEMO_LLM_* / LLM_API_URL environment variables")
    else:
        print("  ℹ LLM env vars not set (set DEMO_LLM_API_BASE_URL/KEY/DEFAULT_MODEL to pre-wire AI)")


# ---------------------------------------------------------------------------
# Phase 7: Verify
# ---------------------------------------------------------------------------
async def phase_verify(client: TriplestoreClient, skip_apps: bool = False) -> bool:
    _print_header(7, 7, "Verifying Full Demo Seed Data")
    all_ok = True

    sparql_objects = """SELECT (COUNT(DISTINCT ?s) AS ?c) WHERE {
  GRAPH <urn:sempkm:current> { ?s a ?t }
}"""
    object_count = int((await client.query(sparql_objects))["results"]["bindings"][0]["c"]["value"])

    sparql_models = """SELECT (COUNT(?m) AS ?c) WHERE {
  GRAPH <urn:sempkm:models> { ?m a <urn:sempkm:MentalModel> . }
}"""
    model_count = int((await client.query(sparql_models))["results"]["bindings"][0]["c"]["value"])

    sparql_edges = """SELECT (COUNT(DISTINCT ?edge) AS ?c) WHERE {
  GRAPH <urn:sempkm:current> {
    ?edge a <urn:sempkm:Edge> ;
          <urn:sempkm:source> ?src ;
          <urn:sempkm:target> ?tgt .
  }
}"""
    edge_count = int((await client.query(sparql_edges))["results"]["bindings"][0]["c"]["value"])

    sparql_bodies = """SELECT (COUNT(DISTINCT ?s) AS ?c) WHERE {
  GRAPH <urn:sempkm:current> { ?s <urn:sempkm:body> ?body . }
}"""
    body_count = int((await client.query(sparql_bodies))["results"]["bindings"][0]["c"]["value"])

    query_svc = QueryService(client)
    saved_queries_count = len(await query_svc.list_user_queries(DEMO_USER_UUID))

    canvas_svc = CanvasService()
    async with async_session_factory() as session:
        dashboard_count = (
            await session.execute(select(func.count()).select_from(DashboardSpec))
        ).scalar() or 0
        app_count = (
            await session.execute(select(func.count()).select_from(AppInstance))
        ).scalar() or 0
        canvas_count = len(await canvas_svc.list_sessions(DEMO_USER_UUID, session))

    print()
    print(f"  {'Metric':<30} {'Actual':>8} {'Expected':>10} {'Status':>8}")
    print(f"  {'-' * 30} {'-' * 8} {'-' * 10} {'-' * 8}")

    checks = [
        ("Objects (distinct)", object_count, 150, "≥"),
        ("Installed models", model_count, 11, "≥"),
        ("Cross-model edges", edge_count, 18, "≥"),
        ("Objects with bodies", body_count, 10, "≥"),
        ("Dashboards", dashboard_count, 3, "≥"),
        ("Spatial canvases (demo)", canvas_count, 2, "≥"),
        ("Saved SPARQL queries (demo)", saved_queries_count, 3, "≥"),
    ]
    if not skip_apps:
        checks.append(("Provisioned apps", app_count, 2, "≥"))

    for label, actual, expected, op in checks:
        passed = actual >= expected if op == "≥" else actual == expected
        status = "✓ pass" if passed else "✗ FAIL"
        if not passed:
            all_ok = False
        print(f"  {label:<30} {actual:>8} {op + str(expected):>10} {status:>8}")

    print()
    if all_ok:
        print("  ✓ All verification checks passed!")
    else:
        print("  ✗ Some verification checks failed — see above.")

    return all_ok


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------
def _resolve_root(container_path: str, local_rel: str) -> Path:
    p = Path(container_path)
    if p.is_dir():
        return p
    return Path(__file__).resolve().parents[3] / local_rel


async def run_seed(*, verify_only: bool = False, skip_apps: bool = False) -> bool:
    print("╔══════════════════════════════════════════════════════════╗")
    print("║     SemPKM Full Demo Data Seeder (All the Fixins)       ║")
    print("╚══════════════════════════════════════════════════════════╝")

    client = TriplestoreClient(
        base_url=settings.triplestore_url,
        repository_id=settings.repository_id,
    )

    async with httpx.AsyncClient(timeout=30.0) as setup_client:
        await ensure_repository(
            client=setup_client,
            base_url=settings.triplestore_url,
            repo_id=settings.repository_id,
        )

    prefix_registry = PrefixRegistry()
    event_store = EventStore(client)
    model_service = ModelService(client, event_store, prefix_registry)

    if verify_only:
        print("\n  --verify-only: skipping phases 1-6")
        return await phase_verify(client, skip_apps=skip_apps)

    models_root = _resolve_root("/app/models", "models")
    apps_root = _resolve_root("/app/apps", "apps")
    data_dir = Path("/app/data") if Path("/app/data").is_dir() else Path("./data")

    try:
        await phase_install_models(client, model_service, models_root)
    except Exception as e:
        print(f"\n  ✗ Phase 1 failed critically: {e}")

    try:
        await phase_seed_extra_objects(client, event_store)
    except Exception as e:
        print(f"\n  ✗ Phase 2 failed critically: {e}")

    try:
        await phase_create_edges(client, event_store)
    except Exception as e:
        print(f"\n  ✗ Phase 3 failed critically: {e}")

    try:
        await phase_set_bodies(event_store)
    except Exception as e:
        print(f"\n  ✗ Phase 4 failed critically: {e}")

    try:
        await phase_install_apps(apps_root, data_dir, skip_apps=skip_apps)
    except Exception as e:
        print(f"\n  ✗ Phase 5 failed critically: {e}")

    try:
        await phase_create_workspace_artifacts(client)
    except Exception as e:
        print(f"\n  ✗ Phase 6 failed critically: {e}")

    ok = await phase_verify(client, skip_apps=skip_apps)

    print("\n" + "=" * 60)
    if ok:
        print("Done! Full demo instance is seeded and verified.")
    else:
        print("Done with warnings — some verification checks failed.")
    print("=" * 60)
    return ok


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Seed full demo data into a SemPKM instance (all 11 models, apps, canvases, settings, no inference)."
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Skip seeding phases; only run verification.",
    )
    parser.add_argument(
        "--skip-apps",
        action="store_true",
        help="Skip provisioning self-contained demo apps (rss-reader, media-scheduler).",
    )
    args = parser.parse_args()
    ok = asyncio.run(run_seed(verify_only=args.verify_only, skip_apps=args.skip_apps))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
