"""Beta Customer Discovery & Cohort Tracking Service (GH #147).

Parses `.marketing/pkm-complaint-corpus.csv` (with an embedded 59-discussion
fallback when `.marketing/` is not mounted inside a Docker container), exposes
the canonical 11-tag complaint taxonomy with positioning hypotheses, persists
beta cohort participants and structured discovery interviews as RDF triples in
the dedicated named graph ``urn:sempkm:beta-discovery`` (zero Alembic migration,
zero leakage into ``urn:sempkm:current``), and cross-links open docs feedback
confusion clusters from ``DocFeedbackService``.
"""

from __future__ import annotations

import csv
import logging
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rdflib.namespace import DCTERMS, RDF, XSD

from app.sparql.builder import safe_iri, safe_literal, sparql_escape_string
from app.triplestore.client import TriplestoreClient

if TYPE_CHECKING:
    from .doc_feedback import DocFeedbackService

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Dedicated Named Graph & RDF Vocabulary Constants
# ---------------------------------------------------------------------------

BETA_DISCOVERY_GRAPH = "urn:sempkm:beta-discovery"

VALID_DISCOVERY_STAGES: tuple[str, ...] = (
    "recruited",
    "screened",
    "interviewed",
    "active_beta",
    "graduated",
)

WAVE1_INTERVIEW_TARGET = 5

CANONICAL_COMPLAINT_TAGS: tuple[str, ...] = (
    "schema drift",
    "plugin maintenance",
    "capture friction",
    "rigidity",
    "relationship semantics",
    "migration",
    "portability",
    "querying",
    "complexity",
    "simplification response",
    "willingness to tinker",
)

_PARTICIPANT_NS = "urn:sempkm:beta-discovery:participant:"
_INTERVIEW_NS = "urn:sempkm:beta-discovery:interview:"
_VOCAB_NS = "urn:sempkm:vocab:"

BETA_PARTICIPANT_TYPE = f"{_VOCAB_NS}BetaParticipant"
BETA_INTERVIEW_TYPE = f"{_VOCAB_NS}BetaInterview"

PRED_PARTICIPANT_ID = f"{_VOCAB_NS}participantId"
PRED_HANDLE = f"{_VOCAB_NS}handle"
PRED_CHANNEL = f"{_VOCAB_NS}channel"
PRED_COHORT_WAVE = f"{_VOCAB_NS}cohortWave"
PRED_STAGE = f"{_VOCAB_NS}stage"
PRED_PRIMARY_TOOL = f"{_VOCAB_NS}primaryTool"
PRED_COMPLAINT_TAG = f"{_VOCAB_NS}complaintTag"
PRED_DOC_FEEDBACK_WEBID = f"{_VOCAB_NS}docFeedbackWebId"
PRED_NOTES = f"{_VOCAB_NS}notes"

PRED_INTERVIEW_ID = f"{_VOCAB_NS}interviewId"
PRED_PARTICIPANT_REF = f"{_VOCAB_NS}participant"
PRED_INTERVIEW_DATE = f"{_VOCAB_NS}interviewDate"
PRED_EVIDENCE_SCORE = f"{_VOCAB_NS}evidenceScore"
PRED_PAIN_TAG = f"{_VOCAB_NS}painTag"
PRED_MESSAGE_RESONANCE = f"{_VOCAB_NS}messageResonance"
PRED_KEY_QUOTES = f"{_VOCAB_NS}keyQuotes"
PRED_FOLLOW_UP_ACTION = f"{_VOCAB_NS}followUpAction"

DCTERMS_CREATED = str(DCTERMS.created)
DCTERMS_MODIFIED = str(DCTERMS.modified)
RDF_TYPE = str(RDF.type)
XSD_DATETIME = str(XSD.dateTime)
XSD_INTEGER = str(XSD.integer)

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")

# ---------------------------------------------------------------------------
# Positioning Hypotheses & Messaging Territories (.marketing synthesis)
# ---------------------------------------------------------------------------

_TAG_METADATA: dict[str, dict[str, str]] = {
    "schema drift": {
        "slug": "schema_drift",
        "csv_col": "schema_drift",
        "messaging_territory": "Territory A/B — Explicit Schema & Model Evolution",
        "positioning_hypothesis": (
            "Your PKM already has a schema scattered across templates and YAML; "
            "Mental Models + RDF/SHACL make types explicit and propagate model changes cleanly."
        ),
    },
    "plugin maintenance": {
        "slug": "plugin_maintenance",
        "csv_col": "plugin_maintenance",
        "messaging_territory": "Territory B/C — Integrated Mental Models",
        "positioning_hypothesis": (
            "You've designed a data model — stop maintaining it with fragile plugin stacks, "
            "Dataview snippets, and YAML cleanup scripts."
        ),
    },
    "capture friction": {
        "slug": "capture_friction",
        "csv_col": "capture_friction",
        "messaging_territory": "UX Principle — Progressive Formalization",
        "positioning_hypothesis": (
            "Capture first and formalize when useful so types and SHACL validation "
            "never become a toll gate before writing."
        ),
    },
    "rigidity": {
        "slug": "rigidity",
        "csv_col": "rigidity",
        "messaging_territory": "Territory C — Ordinary-Language Mental Models",
        "positioning_hypothesis": (
            "Installable Mental Models deliver rich object semantics using ordinary language "
            "and open standards rather than rigid, proprietary object abstractions."
        ),
    },
    "relationship semantics": {
        "slug": "relationship_semantics",
        "csv_col": "relationship_semantics",
        "messaging_territory": "Territory D — Meaningful Relationships",
        "positioning_hypothesis": (
            "Don't just link your notes — say how they relate with first-class typed "
            "RDF edges (authoredBy, supports, contradicts) that stay queryable."
        ),
    },
    "migration": {
        "slug": "migration",
        "csv_col": "migration",
        "messaging_territory": "Territory B/E — Durable Model & Vault Import",
        "positioning_hypothesis": (
            "Treat schema updates and cross-tool imports as explicit model transformations "
            "rather than losing structure in regex migrations."
        ),
    },
    "portability": {
        "slug": "portability",
        "csv_col": "portability",
        "messaging_territory": "Territory E — Structure Without Surrendering Files",
        "positioning_hypothesis": (
            "A knowledge graph when you need meaning, Markdown files over WebDAV VFS "
            "when you want files — preserving both semantic models and file ownership."
        ),
    },
    "querying": {
        "slug": "querying",
        "csv_col": "querying",
        "messaging_territory": "Territory A/D — Unified Views & SPARQL",
        "positioning_hypothesis": (
            "Multiple views (tables, cards, graph, calendar, SPARQL) read one coherent "
            "RDF model instead of duplicating per-note Dataview or tag-vs-object workarounds."
        ),
    },
    "complexity": {
        "slug": "complexity",
        "csv_col": "complexity",
        "messaging_territory": "Beachhead Qualification — Essential vs. Self-Inflicted",
        "positioning_hypothesis": (
            "Separate essential domain complexity from plumbing overhead: give system "
            "builders coherent platform infrastructure rather than DIY database glue."
        ),
    },
    "simplification response": {
        "slug": "simplification_response",
        "csv_col": "simplification_response",
        "messaging_territory": "Counter-Signal — Falsification Guardrail",
        "positioning_hypothesis": (
            "Qualify out users who thrive after deleting metadata; focus on builders "
            "whose work genuinely breaks if structure is removed."
        ),
    },
    "willingness to tinker": {
        "slug": "willingness_to_tinker",
        "csv_col": "tinker_signal",
        "messaging_territory": "Beachhead Ethos — Tinker With the Model, Not Plumbing",
        "positioning_hypothesis": (
            "Advanced users enjoy designing domain models; move their tinkering up from "
            "fragile plugin glue to shareable Mental Models and declarative views."
        ),
    },
}

MESSAGING_TERRITORIES: list[dict[str, str]] = [
    {
        "id": "A",
        "name": "Schema",
        "headline": "Your PKM already has a schema. Make it explicit.",
        "best_for": "Users maintaining typed frontmatter, templates, and queries.",
    },
    {
        "id": "B",
        "name": "Maintenance",
        "headline": "You've designed a data model. Why are you maintaining it with YAML and scripts?",
        "best_for": "Users hitting schema drift and bulk migration pain.",
    },
    {
        "id": "C",
        "name": "Mental Models",
        "headline": "Mental Models turn a PKM methodology into an installable system.",
        "best_for": "Explaining SemPKM's reusable domain package abstraction.",
    },
    {
        "id": "D",
        "name": "Relationships",
        "headline": "Don't just link your notes. Say how they relate.",
        "best_for": "Graph, research, and structured domain-modeling users.",
    },
    {
        "id": "E",
        "name": "Files & VFS",
        "headline": "A knowledge graph when you need meaning. Markdown files when you want files.",
        "best_for": "Obsidian and local-first users worried about lock-in.",
    },
]

_TAG_ALIASES: dict[str, str] = {}
for _canonical in CANONICAL_COMPLAINT_TAGS:
    _TAG_ALIASES[_canonical] = _canonical
    _TAG_ALIASES[_canonical.replace(" ", "_")] = _canonical
    _TAG_ALIASES[_canonical.replace(" ", "-")] = _canonical
_TAG_ALIASES["tinker_signal"] = "willingness to tinker"
_TAG_ALIASES["tinker signal"] = "willingness to tinker"

_CORPUS_COLUMNS: tuple[str, ...] = (
    "id",
    "product",
    "year",
    "source_url",
    "primary_code",
    "schema_drift",
    "plugin_maintenance",
    "capture_friction",
    "rigidity",
    "relationship_semantics",
    "migration",
    "portability",
    "querying",
    "complexity",
    "simplification_response",
    "tinker_signal",
    "evidence_strength",
    "summary",
)

# Embedded fallback copy of `.marketing/pkm-complaint-corpus.csv` (59 coded discussions)
# used transparently inside Docker containers where `.marketing/` is not volume-mounted.
_EMBEDDED_CORPUS_ROWS: tuple[tuple[str, ...], ...] = (
    ('C001', 'Obsidian', '2026', 'https://www.reddit.com/r/ObsidianMD/comments/1vwcill/updating_templates/', 'schema_drift', '1', '0', '0', '0', '0', '1', '0', '0', '1', 'formalize', 'embrace', 'high', 'Template changes do not propagate cleanly to existing typed notes; users seek bulk/scripted updates.'),
    ('C002', 'Obsidian', '2026', 'https://www.reddit.com/r/ObsidianMD/comments/1ts04jm/editing_properties/', 'schema_drift', '1', '0', '0', '0', '0', '1', '0', '0', '1', 'formalize', 'embrace', 'high', 'Bulk property corrections that are trivial in databases push users toward scripts or plugins.'),
    ('C003', 'Obsidian', '2025', 'https://www.reddit.com/r/ObsidianMD/comments/1n0s2iu/', 'schema_drift', '1', '1', '0', '0', '0', '1', '0', '0', '1', 'simplify', 'embrace', 'medium', 'Large vault overhaul requires multiple plugins/tools; old-format notes remain because conversion is costly.'),
    ('C004', 'Obsidian', '2026', 'https://www.reddit.com/r/ObsidianMD/comments/1v1ydjn/as_the_author_of_metadata_menu_i_rebuilt_it_from/', 'schema_drift', '1', '1', '0', '0', '0', '0', '0', '1', '1', 'formalize', 'embrace', 'high', 'Metadata Menu rebuilt around schema + typed validated properties + guided input + Bases.'),
    ('C005', 'Obsidian', '2026', 'https://www.reddit.com/r/ObsidianMD/comments/1v5kk4j/how_much_time_do_you_spend_managing_obsidian/', 'complexity', '0', '1', '0', '0', '0', '0', '0', '0', '1', 'mixed', 'mixed', 'high', 'Users debate how much time goes to managing/configuring the vault instead of using it.'),
    ('C006', 'Obsidian', '2023', 'https://www.reddit.com/r/ObsidianMD/comments/13quloq/who_else_has_decided_to_get_rid_of_their_plugins/', 'plugin_maintenance', '0', '1', '0', '0', '0', '0', '1', '0', '1', 'simplify', 'avoid', 'high', 'Plugin-heavy workflows add cognitive load, breakage risk and sync friction; some users deliberately remove them.'),
    ('C007', 'Obsidian', '2024', 'https://www.reddit.com/r/ObsidianMD/comments/1cscws5/', 'complexity', '0', '1', '0', '0', '0', '0', '0', '0', '1', 'simplify', 'avoid', 'medium', 'Elaborate tracking/customization is abandoned in favor of simpler folders and daily notes.'),
    ('C008', 'Obsidian', '2026', 'https://www.reddit.com/r/ObsidianMD/comments/1tskxtj/community_plugin_longevity/', 'plugin_maintenance', '0', '1', '0', '0', '0', '0', '1', '0', '1', 'unknown', 'neutral', 'medium', 'Prospective users worry essential workflows may depend on abandoned community plugins.'),
    ('C009', 'Obsidian', '2026', 'https://www.reddit.com/r/ObsidianMD/comments/1upqpbq/we_dont_need_20_halfmaintained_plugins_for_the/', 'plugin_maintenance', '0', '1', '0', '0', '0', '0', '0', '0', '1', 'formalize', 'embrace', 'high', 'Overlapping, partly abandoned plugins force users to evaluate maintenance and sometimes build their own.'),
    ('C010', 'Obsidian', '2026', 'https://www.reddit.com/r/ObsidianMD/comments/1vztk2y/what_did_you_remove_from_your_obsidian_setup_that/', 'simplification_response', '0', '1', '0', '0', '0', '0', '0', '0', '1', 'simplify', 'avoid', 'high', 'Users report improvement after removing properties, templates, plugins and automation; important counter-segment.'),
    ('C011', 'Obsidian', '2023', 'https://www.reddit.com/r/ObsidianMD/comments/182shef/how_many_plugins_is_too_many/', 'plugin_maintenance', '0', '1', '0', '0', '0', '0', '1', '0', '1', 'unknown', 'embrace', 'medium', 'Tinkerers worry that modding the vault excessively may make notes dependent on plugins.'),
    ('C012', 'Obsidian', '2024', 'https://www.reddit.com/r/ObsidianMD/comments/1c84kum/how_many_plugins_do_you_use/', 'plugin_maintenance', '0', '1', '0', '0', '0', '0', '0', '0', '1', 'simplify', 'mixed', 'medium', 'Users periodically remove plugins to simplify and de-risk workflows.'),
    ('C013', 'Obsidian', '2026', 'https://www.reddit.com/r/ObsidianMD/comments/1v6s2j2/using_far_fewer_plugins/', 'plugin_maintenance', '0', '1', '0', '0', '0', '0', '0', '0', '1', 'simplify', 'avoid', 'high', 'Heavy users report dropping from dozens of plugins to a small stable core to reduce maintenance.'),
    ('C014', 'Obsidian', '2025', 'https://www.reddit.com/r/ObsidianMD/comments/1mixziq/for_those_with_bigger_vaults_how_do_you_futureproof_it_and_prevent_clutter/', 'schema_drift', '1', '1', '0', '0', '0', '1', '1', '0', '1', 'mixed', 'embrace', 'high', 'Long-lived vaults accumulate obsolete YAML, plugin artifacts and inconsistent styles, raising migration questions.'),
    ('C015', 'Obsidian', '2024', 'https://www.reddit.com/r/ObsidianMD/comments/1bhou3k/future_proofing_your_vault_how_might_one_keep_a_regularly_updated_sparkling_clean_version/', 'portability', '0', '1', '0', '0', '0', '0', '1', '0', '1', 'simplify', 'embrace', 'high', 'User fears plugin-specific code is eroding the plain-text future-proofing promise.'),
    ('C016', 'Obsidian', '2023', 'https://www.reddit.com/r/ObsidianMD/comments/15wmd10/tools_to_migrate_old_notes_to_the_new_properties_system/', 'migration', '1', '0', '0', '0', '0', '1', '0', '0', '1', 'formalize', 'embrace', 'high', 'Changing metadata conventions across an established vault requires migration tooling/scripts.'),
    ('C017', 'Obsidian', '2026', 'https://www.reddit.com/r/ObsidianMD/comments/1smemow/obsidian_but_with_objectorientednotes/', 'relationship_semantics', '0', '1', '1', '0', '1', '0', '0', '1', '1', 'formalize', 'embrace', 'high', 'Developer adds object types and inline creation to Obsidian after preferring object-oriented PKM concepts elsewhere.'),
    ('C018', 'Obsidian Forum', '2026', 'https://forum.obsidian.md/t/strong-object-typing/117966', 'schema_drift', '1', '0', '0', '0', '0', '1', '0', '0', '1', 'formalize', 'embrace', 'high', 'Request for strong types so changing a type definition can propagate to existing objects.'),
    ('C019', 'Obsidian Forum', '2022-2025', 'https://forum.obsidian.md/t/super-fr-enhance-obsidian-with-a-type-system-for-notes-and-database-like-views-metadata-object-oriented-model/46444', 'schema_drift', '1', '1', '0', '0', '0', '0', '0', '1', '1', 'formalize', 'embrace', 'high', 'Long-running request for explicit note classes, schemas, validation and generated database-like views.'),
    ('C020', 'Obsidian Forum', '2025', 'https://forum.obsidian.md/t/i-present-to-you-obsidian-the-database-management-system-emulator/95828', 'complexity', '1', '1', '0', '0', '1', '0', '0', '1', '1', 'formalize', 'embrace', 'high', 'User builds a DBMS-like layer with templates, frontmatter, JS, forms, required fields and object relationships.'),
    ('C021', 'Obsidian', '2024', 'https://www.reddit.com/r/ObsidianMD/comments/1f4yp9c/frontmatter_consistency_and_scaling/', 'schema_drift', '1', '1', '0', '0', '0', '1', '0', '0', '1', 'formalize', 'embrace', 'high', 'Frontmatter is explicitly treated as a schema; users use JSON Schema, Python and plugins to keep note types consistent.'),
    ('C022', 'Obsidian', '2023', 'https://www.reddit.com/r/ObsidianMD/comments/13pn3n1/why_are_plugins_so_difficult_to_understand/', 'complexity', '0', '1', '0', '0', '0', '0', '0', '0', '1', 'simplify', 'avoid', 'medium', 'Plugin documentation and jargon create onboarding friction even before workflow complexity.'),
    ('C023', 'Obsidian', '2025', 'https://www.reddit.com/r/ObsidianMD/comments/1ibvewl/do_not_feel_obligated_to_turn_obsidian_into_your_everything_app/', 'simplification_response', '0', '1', '0', '0', '0', '0', '0', '0', '1', 'simplify', 'avoid', 'high', 'Popular advice explicitly recommends resisting overbuilding and using Obsidian simply unless complexity is necessary.'),
    ('C024', 'Obsidian', '2025', 'https://www.reddit.com/r/ObsidianMD/comments/1kftn0y/simplifying_my_daily_notes/', 'portability', '0', '1', '0', '0', '0', '0', '1', '0', '1', 'simplify', 'mixed', 'high', 'Rich templates/Dataview make raw Markdown noisy; user wants clean files readable outside Obsidian.'),
    ('C025', 'Anytype', '2023', 'https://www.reddit.com/r/Anytype/comments/161vnmi/is_it_me_or_is_anytype_one_of_the_most/', 'complexity', '0', '0', '0', '1', '1', '0', '0', '0', '1', 'simplify', 'avoid', 'high', 'Users find Types, Relations, Sets, Templates and Layouts semantically heavy despite liking the vision.'),
    ('C026', 'Anytype', '2024', 'https://www.reddit.com/r/Anytype/comments/1guttnl/', 'complexity', '0', '0', '0', '1', '1', '0', '0', '0', '1', 'simplify', 'avoid', 'high', 'Critique frames Anytype abstractions as conceptual barriers to adoption.'),
    ('C027', 'Anytype', '2025', 'https://www.reddit.com/r/Anytype/comments/1kedd1n/', 'capture_friction', '0', '0', '1', '1', '0', '0', '0', '0', '1', 'simplify', 'avoid', 'high', 'User prefers tools that start simple and add complexity later; Anytype feels overcomplicated for simple tasks.'),
    ('C028', 'Anytype→Obsidian', '2026', 'https://www.reddit.com/r/ObsidianMD/comments/1v0bcbk/migrating_from_anytype_to_obsidian_and_seeking/', 'rigidity', '0', '0', '0', '1', '1', '1', '1', '0', '1', 'simplify', 'mixed', 'high', "Migrant likes types/databases but feels they are fighting Anytype's structure and wants Obsidian flexibility."),
    ('C029', 'Anytype→Obsidian', '2024', 'https://www.reddit.com/r/ObsidianMD/comments/1g7tgtc/', 'portability', '0', '0', '0', '0', '1', '1', '1', '0', '1', 'unknown', 'embrace', 'medium', 'Migration exposes difficulty preserving relations/properties while retaining usable Markdown.'),
    ('C030', 'Anytype', '2025', 'https://www.reddit.com/r/Anytype/comments/1jx14l3/migrating_away_from_anytype/', 'portability', '0', '0', '0', '0', '1', '1', '1', '0', '1', 'unknown', 'mixed', 'high', 'Markdown export is portable but loses linked semantics; richer export is harder for other tools to consume.'),
    ('C031', 'Anytype', '2024', 'https://www.reddit.com/r/Anytype/comments/1buwz6h/anytype_is_needlessly_convoluted/', 'relationship_semantics', '0', '0', '0', '1', '1', '0', '0', '0', '1', 'simplify', 'avoid', 'high', 'Users object to private/product-specific vocabulary and overloaded concepts such as Relations.'),
    ('C032', 'Anytype', '2024', 'https://www.reddit.com/r/Anytype/comments/1eldlf8/', 'relationship_semantics', '0', '0', '0', '0', '1', '0', '0', '1', '1', 'unknown', 'mixed', 'medium', 'Global relation/value behavior creates semantic clutter across different object types.'),
    ('C033', 'Anytype', '2024', 'https://www.reddit.com/r/Anytype/comments/1dfrkpr/', 'relationship_semantics', '0', '0', '0', '0', '1', '0', '0', '0', '1', 'unknown', 'mixed', 'medium', "Users struggle with Anytype's relation/property terminology and context."),
    ('C034', 'Anytype', '2024', 'https://www.reddit.com/r/Anytype/comments/19c1udi/my_personal_way_to_know_when_to_use_sets_and/', 'querying', '0', '0', '0', '1', '0', '0', '0', '1', '1', 'unknown', 'embrace', 'medium', 'Users need heuristics to decide among Sets and Collections, indicating abstraction overlap.'),
    ('C035', 'Anytype', '2023', 'https://www.reddit.com/r/Anytype/comments/17dgq07/', 'querying', '0', '0', '0', '1', '0', '0', '0', '1', '1', 'unknown', 'mixed', 'medium', 'Set-vs-Collection distinction causes recurring organizational confusion.'),
    ('C036', 'Anytype', '2024', 'https://www.reddit.com/r/Anytype/comments/1diiuq8/', 'querying', '0', '0', '0', '1', '0', '0', '0', '1', '1', 'unknown', 'mixed', 'medium', 'Users ask for further tutorials explaining Sets versus Collections after existing explanations fail to stick.'),
    ('C037', 'Anytype', '2024', 'https://www.reddit.com/r/Anytype/comments/1fgcmo1/', 'querying', '0', '0', '0', '1', '0', '0', '0', '1', '1', 'simplify', 'mixed', 'medium', 'Community proposes renaming/eliminating overlapping organizational abstractions.'),
    ('C038', 'Anytype', '2024', 'https://www.reddit.com/r/Anytype/comments/1ffi1k5/', 'querying', '0', '0', '0', '1', '0', '0', '0', '1', '1', 'formalize', 'embrace', 'medium', 'User reports Anytype became powerful only after finally understanding Sets/Collections.'),
    ('C039', 'Anytype', '2025', 'https://www.reddit.com/r/Anytype/comments/1omvv6n/', 'schema_drift', '1', '0', '0', '0', '0', '0', '0', '0', '1', 'formalize', 'embrace', 'medium', 'Many closely related types create pressure for subtype/grouping mechanisms.'),
    ('C040', 'Capacities', '2024', 'https://www.reddit.com/r/capacitiesapp/comments/1f99o4u/', 'complexity', '0', '0', '0', '1', '1', '0', '0', '0', '1', 'unknown', 'mixed', 'high', 'Experienced PKM user asks what an object really is, whether it is like a folder, and when to create object types.'),
    ('C041', 'Capacities', '2026', 'https://www.reddit.com/r/capacitiesapp/comments/1qj7xxv/tags_vs_objects_new_user_question/', 'relationship_semantics', '0', '0', '0', '0', '1', '0', '0', '1', '1', 'unknown', 'mixed', 'high', 'User explicitly asks how to choose between tags and objects.'),
    ('C042', 'Capacities', '2026', 'https://www.reddit.com/r/capacitiesapp/comments/1uxjpul/object_vs_tag_queries/', 'querying', '0', '0', '0', '0', '1', '0', '0', '1', '1', 'unknown', 'embrace', 'high', 'User duplicates Person-as-object and Person-as-tag because query behavior differs.'),
    ('C043', 'Capacities', '2024', 'https://www.reddit.com/r/capacitiesapp/comments/1g9q48l/', 'complexity', '0', '0', '0', '1', '0', '0', '0', '0', '1', 'unknown', 'mixed', 'high', 'Newcomer asks what object-based PKM adds over folders, templates and tags.'),
    ('C044', 'Capacities', '2024', 'https://www.reddit.com/r/capacitiesapp/comments/191rlrt/', 'relationship_semantics', '0', '0', '0', '1', '1', '0', '0', '0', '1', 'unknown', 'mixed', 'medium', 'User attempts to map PARA/folder categories directly onto objects/types/collections.'),
    ('C045', 'Capacities', '2026', 'https://www.reddit.com/r/capacitiesapp/comments/1uqytu8/how_do_you_use_projects/', 'complexity', '0', '0', '0', '1', '0', '0', '0', '0', '1', 'formalize', 'mixed', 'medium', 'User recognizes confusion came from treating Projects as folders instead of objects.'),
    ('C046', 'Capacities', '2025', 'https://www.reddit.com/r/capacitiesapp/comments/1mqafra/', 'relationship_semantics', '0', '0', '0', '0', '1', '0', '0', '0', '1', 'unknown', 'mixed', 'medium', 'Discussion asks whether conceptual categories belong as objects or tags.'),
    ('C047', 'Capacities', '2025', 'https://www.reddit.com/r/capacitiesapp/comments/1icqiyg/', 'relationship_semantics', '0', '0', '0', '0', '1', '0', '0', '1', '1', 'unknown', 'mixed', 'medium', 'Users expect relationships to appear naturally from the inverse side and question why they do not.'),
    ('C048', 'Capacities', '2024', 'https://www.reddit.com/r/capacitiesapp/comments/1fsqwfz/', 'complexity', '0', '0', '0', '1', '0', '0', '0', '0', '1', 'simplify', 'mixed', 'medium', 'Even a restrained object taxonomy can create a long type list needing further organization.'),
    ('C049', 'Tana', '2026', 'https://www.reddit.com/r/TanaInc/comments/1vmccz1/i_just_have_so_many_questions/', 'complexity', '0', '0', '1', '1', '1', '0', '0', '1', '1', 'unknown', 'mixed', 'high', "Users describe a steep conceptual learning curve around Tana's structured model."),
    ('C050', 'Tana', '2025', 'https://www.reddit.com/r/TanaInc/comments/1pe4nzj/frustrated_tana_believer/', 'complexity', '0', '0', '0', '1', '1', '0', '0', '1', '1', 'simplify', 'mixed', 'high', 'Supertag/category proliferation creates overlapping classifications and organizational burden.'),
    ('C051', 'Notion', '2026', 'https://www.reddit.com/r/Notion/comments/1tcacbh/notions_importexport_is_an_absolute_disaster/', 'portability', '0', '0', '0', '0', '1', '1', '1', '0', '1', 'unknown', 'mixed', 'high', 'Export preserves text but loses structures, views, associations and setup; strong system-portability complaint.'),
    ('C052', 'Notion', '2024', 'https://www.reddit.com/r/Notion/comments/1he1pm7/export_notion_database/', 'portability', '0', '0', '0', '0', '1', '1', '1', '0', '1', 'unknown', 'mixed', 'medium', 'Relational database exports require cleanup and lose useful structure.'),
    ('C053', 'Notion', '2026', 'https://www.reddit.com/r/Notion/comments/1rv52hd/notion_is_focusing_on_enterprise_and_forgetting/', 'portability', '0', '0', '0', '0', '1', '1', '1', '0', '1', 'unknown', 'mixed', 'medium', 'User worries richer formulas/relations/views increase lock-in despite nominal export.'),
    ('C054', 'Notion→Obsidian', '2026', 'https://www.reddit.com/r/ObsidianMD/comments/1tgmwcw/switching_from_notion_to_obsidian_need_tips/', 'migration', '0', '0', '0', '0', '1', '1', '1', '0', '1', 'unknown', 'mixed', 'medium', 'Migration from Notion separates databases and loses some structural behavior.'),
    ('C055', 'Notion', '2025', 'https://www.reddit.com/r/Notion/comments/1jeag3y/', 'relationship_semantics', '0', '0', '0', '0', '1', '0', '0', '1', '1', 'unknown', 'mixed', 'medium', 'Users struggle with reciprocal/two-way relation semantics.'),
    ('C056', 'PKMS', '2024', 'https://www.reddit.com/r/PKMS/comments/1axua8o/help_me_choosing_a_pkm/', 'rigidity', '0', '0', '0', '1', '0', '0', '1', '1', '1', 'simplify', 'mixed', 'high', 'Discussion distinguishes users needing database-like granularity from those whose work is less formal.'),
    ('C057', 'PKMS', '2026', 'https://www.reddit.com/r/PKMS/comments/1qybh8m/obsidiancapacitiestanaloking_for_an_unicorn/', 'complexity', '0', '1', '1', '1', '1', '0', '1', '1', '1', 'unknown', 'embrace', 'medium', 'Academic user needs many structured information types and struggles to find a PKM balancing them.'),
    ('C058', 'PKMS', '2024', 'https://www.reddit.com/r/PKMS/comments/1fp6bhd/anytype_vs_obsidian_whats_your_suggestion/', 'complexity', '0', '0', '0', '1', '0', '0', '1', '0', '1', 'simplify', 'mixed', 'medium', "Users compare Anytype's database/object model with Obsidian's easier plain-file starting point."),
    ('C059', 'PKMS', '2023', 'https://www.reddit.com/r/PKMS/comments/119qydz/help_me_find_a_particular_type_of_pkm/', 'querying', '0', '0', '0', '0', '0', '0', '1', '1', '1', 'unknown', 'mixed', 'medium', 'User seeks graph + databases + simple mobile + cross-device PKM, exposing market demand for combined structure and usability.'),
)


# ---------------------------------------------------------------------------
# Normalization & Path Helpers
# ---------------------------------------------------------------------------


def _resolve_corpus_csv_path() -> Path | None:
    here = Path(__file__).resolve()
    for ancestor in here.parents:
        candidate = ancestor / ".marketing" / "pkm-complaint-corpus.csv"
        if candidate.is_file():
            return candidate
    return None


def _embedded_rows() -> list[dict[str, str]]:
    return [dict(zip(_CORPUS_COLUMNS, row)) for row in _EMBEDDED_CORPUS_ROWS]


def load_corpus_rows(csv_path: Path | None = None) -> tuple[list[dict[str, str]], str]:
    """Load complaint corpus rows from CSV or fall back to embedded rows."""
    target = csv_path if csv_path is not None else _resolve_corpus_csv_path()
    if target is not None and target.is_file():
        rows: list[dict[str, str]] = []
        with target.open("r", encoding="utf-8", newline="") as fh:
            for raw in csv.DictReader(fh):
                if None in raw and raw[None]:
                    raw["summary"] = ",".join([raw.get("summary", ""), *raw[None]])
                    del raw[None]
                rows.append({k: str(v or "") for k, v in raw.items()})
        if rows:
            return (rows, "csv")
    return (_embedded_rows(), "embedded_fallback")


def normalize_complaint_tag(raw: str) -> str:
    """Normalize a tag alias (e.g. ``schema_drift``) to a canonical 11-tag label."""
    key = re.sub(r"\s+", " ", str(raw or "").strip().lower())
    mapped = _TAG_ALIASES.get(key)
    if not mapped:
        raise ValueError(
            f"Unknown complaint tag {raw!r}; expected one of {list(CANONICAL_COMPLAINT_TAGS)}"
        )
    return mapped


def normalize_complaint_tags(raw_tags: list[str] | None) -> list[str]:
    """Normalize and deduplicate a list of complaint/pain tags."""
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_tags or []:
        text = str(item or "").strip()
        if not text:
            continue
        canonical = normalize_complaint_tag(text)
        if canonical not in seen:
            seen.add(canonical)
            out.append(canonical)
    return out


def _normalize_tools(raw_tools: list[str] | None) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for item in raw_tools or []:
        clean = str(item or "").strip()
        if not clean:
            continue
        low = clean.lower()
        if low not in seen:
            seen.add(low)
            out.append(clean)
    return out


def _clean_participant_id(raw_id: str) -> str:
    pid = str(raw_id or "").strip()
    if pid.startswith(_PARTICIPANT_NS):
        pid = pid[len(_PARTICIPANT_NS) :]
    if not _SAFE_ID_RE.match(pid):
        raise ValueError(f"Invalid participant id: {raw_id!r}")
    return pid


def _participant_iri(participant_id: str) -> str:
    clean = _clean_participant_id(participant_id)
    iri = f"{_PARTICIPANT_NS}{clean}"
    safe_iri(iri)
    return iri


def _interview_iri(interview_id: str) -> str:
    clean = str(interview_id or "").strip()
    if not _SAFE_ID_RE.match(clean):
        raise ValueError(f"Invalid interview id: {interview_id!r}")
    iri = f"{_INTERVIEW_NS}{clean}"
    safe_iri(iri)
    return iri


def _row_matches_tag(row: dict[str, str], canonical_tag: str) -> bool:
    meta = _TAG_METADATA[canonical_tag]
    col = meta["csv_col"]
    if canonical_tag == "simplification response":
        return row.get("simplification_response") == "simplify"
    if canonical_tag == "willingness to tinker":
        return row.get("tinker_signal") == "embrace"
    return row.get(col) == "1"


def get_corpus_summary(csv_path: Path | None = None) -> dict[str, Any]:
    """Return the 11-tag complaint taxonomy, corpus counts, and positioning hypotheses."""
    rows, source = load_corpus_rows(csv_path=csv_path)

    evidence_breakdown: dict[str, int] = {}
    products: dict[str, int] = {}
    for row in rows:
        ev = row.get("evidence_strength") or "unknown"
        evidence_breakdown[ev] = evidence_breakdown.get(ev, 0) + 1
        prod = row.get("product") or "unknown"
        products[prod] = products.get(prod, 0) + 1

    taxonomy: list[dict[str, Any]] = []
    for tag in CANONICAL_COMPLAINT_TAGS:
        meta = _TAG_METADATA[tag]
        slug = meta["slug"]
        matching = [r for r in rows if _row_matches_tag(r, tag)]
        primary_matches = [r for r in rows if r.get("primary_code") == slug]
        high_ev = sum(1 for r in matching if r.get("evidence_strength") == "high")

        signal_breakdown: dict[str, int] = {}
        if tag == "simplification response":
            for r in rows:
                val = r.get("simplification_response") or "unknown"
                signal_breakdown[val] = signal_breakdown.get(val, 0) + 1
        elif tag == "willingness to tinker":
            for r in rows:
                val = r.get("tinker_signal") or "unknown"
                signal_breakdown[val] = signal_breakdown.get(val, 0) + 1

        # Pick up to 3 representative high-evidence discussions
        prioritized = sorted(
            matching,
            key=lambda r: (
                0 if r.get("primary_code") == slug else 1,
                0 if r.get("evidence_strength") == "high" else 1,
                r.get("id", ""),
            ),
        )
        samples = [
            {
                "id": r.get("id", ""),
                "product": r.get("product", ""),
                "year": r.get("year", ""),
                "source_url": r.get("source_url", ""),
                "evidence_strength": r.get("evidence_strength", ""),
                "summary": r.get("summary", ""),
            }
            for r in prioritized[:3]
        ]

        taxonomy.append(
            {
                "tag": tag,
                "slug": slug,
                "corpus_count": len(matching),
                "primary_count": len(primary_matches),
                "high_evidence_count": high_ev,
                "positioning_hypothesis": meta["positioning_hypothesis"],
                "messaging_territory": meta["messaging_territory"],
                "signal_breakdown": signal_breakdown,
                "sample_discussions": samples,
            }
        )

    return {
        "ok": True,
        "source": source,
        "total_discussions": len(rows),
        "purposive_note": (
            "Purposive research sample of high-signal structured-PKM discussions "
            "(not a statistically representative prevalence survey)."
        ),
        "evidence_breakdown": evidence_breakdown,
        "products": dict(sorted(products.items(), key=lambda kv: (-kv[1], kv[0]))),
        "taxonomy": taxonomy,
        "messaging_territories": MESSAGING_TERRITORIES,
    }


# ---------------------------------------------------------------------------
# Discovery Service (RDF Named Graph urn:sempkm:beta-discovery)
# ---------------------------------------------------------------------------


class DiscoveryService:
    """Manages beta cohort participants & discovery interviews in ``urn:sempkm:beta-discovery``."""

    def __init__(self, client: TriplestoreClient) -> None:
        self._client = client

    # ------------------------------------------------------------------
    # Participant CRUD
    # ------------------------------------------------------------------

    def _build_participant_triples(self, p: dict[str, Any]) -> list[str]:
        iri = safe_iri(p["iri"])
        lines = [
            f"{iri} <{RDF_TYPE}> <{BETA_PARTICIPANT_TYPE}> .",
            f"{iri} <{PRED_PARTICIPANT_ID}> {safe_literal(p['id'])} .",
            f"{iri} <{PRED_HANDLE}> {safe_literal(p['handle'])} .",
            f"{iri} <{PRED_CHANNEL}> {safe_literal(p['channel'])} .",
            f"{iri} <{PRED_COHORT_WAVE}> {safe_literal(p['cohort_wave'])} .",
            f"{iri} <{PRED_STAGE}> {safe_literal(p['stage'])} .",
        ]
        created_at = str(p.get("created_at") or "").strip()
        if created_at:
            lines.append(
                f"{iri} <{DCTERMS_CREATED}> {safe_literal(created_at, datatype=XSD_DATETIME)} ."
            )
        updated_at = str(p.get("updated_at") or "").strip()
        if updated_at:
            lines.append(
                f"{iri} <{DCTERMS_MODIFIED}> {safe_literal(updated_at, datatype=XSD_DATETIME)} ."
            )
        for tool in p.get("primary_tools", []):
            lines.append(f"{iri} <{PRED_PRIMARY_TOOL}> {safe_literal(tool)} .")
        for tag in p.get("complaint_tags", []):
            lines.append(f"{iri} <{PRED_COMPLAINT_TAG}> {safe_literal(tag)} .")
        if p.get("doc_feedback_webid"):
            lines.append(
                f"{iri} <{PRED_DOC_FEEDBACK_WEBID}> {safe_literal(p['doc_feedback_webid'])} ."
            )
        if p.get("notes"):
            lines.append(f"{iri} <{PRED_NOTES}> {safe_literal(p['notes'])} .")
        return lines

    async def create_participant(
        self,
        *,
        handle: str,
        channel: str = "direct",
        cohort_wave: str = "wave-1",
        stage: str = "recruited",
        primary_tools: list[str] | None = None,
        complaint_tags: list[str] | None = None,
        doc_feedback_webid: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        clean_handle = str(handle or "").strip()
        if not clean_handle:
            raise ValueError("Participant handle must not be empty")
        clean_stage = str(stage or "recruited").strip()
        if clean_stage not in VALID_DISCOVERY_STAGES:
            raise ValueError(
                f"Invalid stage {stage!r}; expected one of {list(VALID_DISCOVERY_STAGES)}"
            )

        pid = f"p-{uuid.uuid4().hex[:12]}"
        iri = _participant_iri(pid)
        now = datetime.now(timezone.utc).isoformat()
        participant = {
            "id": pid,
            "iri": iri,
            "handle": clean_handle,
            "channel": str(channel or "direct").strip() or "direct",
            "cohort_wave": str(cohort_wave or "wave-1").strip() or "wave-1",
            "stage": clean_stage,
            "primary_tools": _normalize_tools(primary_tools),
            "complaint_tags": normalize_complaint_tags(complaint_tags),
            "doc_feedback_webid": str(doc_feedback_webid or "").strip(),
            "notes": str(notes or "").strip(),
            "created_at": now,
            "updated_at": now,
            "interview_count": 0,
        }
        body = "\n    ".join(self._build_participant_triples(participant))
        sparql = (
            f"INSERT DATA {{\n"
            f"  GRAPH <{BETA_DISCOVERY_GRAPH}> {{\n"
            f"    {body}\n"
            f"  }}\n"
            f"}}"
        )
        await self._client.update(sparql)
        return participant

    async def list_participants(
        self,
        *,
        stage: str | None = None,
        cohort_wave: str | None = None,
        tag: str | None = None,
    ) -> list[dict[str, Any]]:
        if stage and stage not in VALID_DISCOVERY_STAGES:
            raise ValueError(
                f"Invalid stage filter {stage!r}; expected one of {list(VALID_DISCOVERY_STAGES)}"
            )
        normalized_tag = normalize_complaint_tag(tag) if tag else None

        scalar_sparql = f"""
SELECT ?p ?pid ?handle ?channel ?wave ?stage ?webid ?notes ?created ?modified
WHERE {{
  GRAPH <{BETA_DISCOVERY_GRAPH}> {{
    ?p a <{BETA_PARTICIPANT_TYPE}> ;
       <{PRED_PARTICIPANT_ID}> ?pid ;
       <{PRED_HANDLE}> ?handle ;
       <{PRED_STAGE}> ?stage .
    OPTIONAL {{ ?p <{PRED_CHANNEL}> ?channel . }}
    OPTIONAL {{ ?p <{PRED_COHORT_WAVE}> ?wave . }}
    OPTIONAL {{ ?p <{PRED_DOC_FEEDBACK_WEBID}> ?webid . }}
    OPTIONAL {{ ?p <{PRED_NOTES}> ?notes . }}
    OPTIONAL {{ ?p <{DCTERMS_CREATED}> ?created . }}
    OPTIONAL {{ ?p <{DCTERMS_MODIFIED}> ?modified . }}
  }}
}}
ORDER BY DESC(?created) ?handle
"""
        scalar_res = await self._client.query(scalar_sparql)
        by_iri: dict[str, dict[str, Any]] = {}
        for b in scalar_res.get("results", {}).get("bindings", []):
            iri = b.get("p", {}).get("value", "")
            if not iri or iri in by_iri:
                continue
            by_iri[iri] = {
                "id": b.get("pid", {}).get("value", ""),
                "iri": iri,
                "handle": b.get("handle", {}).get("value", ""),
                "channel": b.get("channel", {}).get("value", "") or "direct",
                "cohort_wave": b.get("wave", {}).get("value", "") or "wave-1",
                "stage": b.get("stage", {}).get("value", "") or "recruited",
                "primary_tools": [],
                "complaint_tags": [],
                "doc_feedback_webid": b.get("webid", {}).get("value", ""),
                "notes": b.get("notes", {}).get("value", ""),
                "created_at": b.get("created", {}).get("value", ""),
                "updated_at": b.get("modified", {}).get("value", ""),
                "interview_count": 0,
            }

        if not by_iri:
            return []

        tools_sparql = f"""
SELECT ?p ?tool WHERE {{
  GRAPH <{BETA_DISCOVERY_GRAPH}> {{
    ?p a <{BETA_PARTICIPANT_TYPE}> ;
       <{PRED_PRIMARY_TOOL}> ?tool .
  }}
}}
"""
        tools_res = await self._client.query(tools_sparql)
        for b in tools_res.get("results", {}).get("bindings", []):
            iri = b.get("p", {}).get("value", "")
            tool = b.get("tool", {}).get("value", "")
            if iri in by_iri and tool and tool not in by_iri[iri]["primary_tools"]:
                by_iri[iri]["primary_tools"].append(tool)

        tags_sparql = f"""
SELECT ?p ?tag WHERE {{
  GRAPH <{BETA_DISCOVERY_GRAPH}> {{
    ?p a <{BETA_PARTICIPANT_TYPE}> ;
       <{PRED_COMPLAINT_TAG}> ?tag .
  }}
}}
"""
        tags_res = await self._client.query(tags_sparql)
        for b in tags_res.get("results", {}).get("bindings", []):
            iri = b.get("p", {}).get("value", "")
            tval = b.get("tag", {}).get("value", "")
            if iri in by_iri and tval and tval not in by_iri[iri]["complaint_tags"]:
                by_iri[iri]["complaint_tags"].append(tval)

        # Count linked interviews per participant
        cnt_sparql = f"""
SELECT ?p ?int WHERE {{
  GRAPH <{BETA_DISCOVERY_GRAPH}> {{
    ?int a <{BETA_INTERVIEW_TYPE}> ;
         <{PRED_PARTICIPANT_REF}> ?p .
  }}
}}
"""
        cnt_res = await self._client.query(cnt_sparql)
        seen_pairs: set[tuple[str, str]] = set()
        for b in cnt_res.get("results", {}).get("bindings", []):
            p_iri = b.get("p", {}).get("value", "")
            int_iri = b.get("int", {}).get("value", "")
            if p_iri in by_iri and int_iri and (p_iri, int_iri) not in seen_pairs:
                seen_pairs.add((p_iri, int_iri))
                by_iri[p_iri]["interview_count"] += 1

        items = list(by_iri.values())
        if stage:
            items = [p for p in items if p["stage"] == stage]
        if cohort_wave:
            items = [p for p in items if p["cohort_wave"] == cohort_wave]
        if normalized_tag:
            items = [p for p in items if normalized_tag in p["complaint_tags"]]
        return items

    async def get_participant(self, participant_id: str) -> dict[str, Any] | None:
        clean_id = _clean_participant_id(participant_id)
        all_p = await self.list_participants()
        return next((p for p in all_p if p["id"] == clean_id), None)

    async def update_participant(
        self,
        participant_id: str,
        *,
        handle: str | None = None,
        channel: str | None = None,
        cohort_wave: str | None = None,
        stage: str | None = None,
        primary_tools: list[str] | None = None,
        complaint_tags: list[str] | None = None,
        doc_feedback_webid: str | None = None,
        notes: str | None = None,
    ) -> dict[str, Any]:
        existing = await self.get_participant(participant_id)
        if existing is None:
            raise LookupError(f"Participant not found: {participant_id}")

        updated = dict(existing)
        if handle is not None:
            clean_handle = str(handle).strip()
            if not clean_handle:
                raise ValueError("Participant handle must not be empty")
            updated["handle"] = clean_handle
        if channel is not None:
            updated["channel"] = str(channel).strip() or "direct"
        if cohort_wave is not None:
            updated["cohort_wave"] = str(cohort_wave).strip() or "wave-1"
        if stage is not None:
            clean_stage = str(stage).strip()
            if clean_stage not in VALID_DISCOVERY_STAGES:
                raise ValueError(
                    f"Invalid stage {stage!r}; expected one of {list(VALID_DISCOVERY_STAGES)}"
                )
            updated["stage"] = clean_stage
        if primary_tools is not None:
            updated["primary_tools"] = _normalize_tools(primary_tools)
        if complaint_tags is not None:
            updated["complaint_tags"] = normalize_complaint_tags(complaint_tags)
        if doc_feedback_webid is not None:
            updated["doc_feedback_webid"] = str(doc_feedback_webid).strip()
        if notes is not None:
            updated["notes"] = str(notes).strip()

        now = datetime.now(timezone.utc).isoformat()
        if not str(updated.get("created_at") or "").strip():
            updated["created_at"] = now
        updated["updated_at"] = now
        iri = safe_iri(updated["iri"])

        delete_sparql = (
            f"DELETE WHERE {{\n"
            f"  GRAPH <{BETA_DISCOVERY_GRAPH}> {{\n"
            f"    {iri} ?p ?o .\n"
            f"  }}\n"
            f"}}"
        )
        await self._client.update(delete_sparql)

        body = "\n    ".join(self._build_participant_triples(updated))
        insert_sparql = (
            f"INSERT DATA {{\n"
            f"  GRAPH <{BETA_DISCOVERY_GRAPH}> {{\n"
            f"    {body}\n"
            f"  }}\n"
            f"}}"
        )
        await self._client.update(insert_sparql)
        return updated

    # ------------------------------------------------------------------
    # Structured Discovery Interview CRUD
    # ------------------------------------------------------------------

    async def create_interview(
        self,
        *,
        participant_id: str,
        date: str,
        evidence_score: int,
        pain_tags: list[str] | None = None,
        message_resonance: str = "",
        key_quotes: str = "",
        follow_up_action: str = "",
    ) -> dict[str, Any]:
        participant = await self.get_participant(participant_id)
        if participant is None:
            raise LookupError(f"Participant not found: {participant_id}")

        clean_date = str(date or "").strip()
        if not clean_date:
            raise ValueError("Interview date must not be empty")
        if not (1 <= int(evidence_score) <= 5):
            raise ValueError("evidence_score must be between 1 and 5")

        clean_tags = normalize_complaint_tags(pain_tags)
        iid = f"int-{uuid.uuid4().hex[:12]}"
        iri = _interview_iri(iid)
        now = datetime.now(timezone.utc).isoformat()

        interview = {
            "id": iid,
            "iri": iri,
            "participant_id": participant["id"],
            "participant_iri": participant["iri"],
            "participant_handle": participant["handle"],
            "date": clean_date,
            "evidence_score": int(evidence_score),
            "pain_tags": clean_tags,
            "message_resonance": str(message_resonance or "").strip(),
            "key_quotes": str(key_quotes or "").strip(),
            "follow_up_action": str(follow_up_action or "").strip(),
            "created_at": now,
        }

        subj = safe_iri(iri)
        p_ref = safe_iri(participant["iri"])
        lines = [
            f"{subj} <{RDF_TYPE}> <{BETA_INTERVIEW_TYPE}> .",
            f"{subj} <{PRED_INTERVIEW_ID}> {safe_literal(iid)} .",
            f"{subj} <{PRED_PARTICIPANT_REF}> {p_ref} .",
            f"{subj} <{PRED_PARTICIPANT_ID}> {safe_literal(participant['id'])} .",
            f"{subj} <{PRED_INTERVIEW_DATE}> {safe_literal(clean_date)} .",
            f"{subj} <{PRED_EVIDENCE_SCORE}> {safe_literal(str(int(evidence_score)), datatype=XSD_INTEGER)} .",
            f"{subj} <{DCTERMS_CREATED}> {safe_literal(now, datatype=XSD_DATETIME)} .",
        ]
        for tag in clean_tags:
            lines.append(f"{subj} <{PRED_PAIN_TAG}> {safe_literal(tag)} .")
        if interview["message_resonance"]:
            lines.append(
                f"{subj} <{PRED_MESSAGE_RESONANCE}> {safe_literal(interview['message_resonance'])} ."
            )
        if interview["key_quotes"]:
            lines.append(
                f"{subj} <{PRED_KEY_QUOTES}> {safe_literal(interview['key_quotes'])} ."
            )
        if interview["follow_up_action"]:
            lines.append(
                f"{subj} <{PRED_FOLLOW_UP_ACTION}> {safe_literal(interview['follow_up_action'])} ."
            )

        body = "\n    ".join(lines)
        sparql = (
            f"INSERT DATA {{\n"
            f"  GRAPH <{BETA_DISCOVERY_GRAPH}> {{\n"
            f"    {body}\n"
            f"  }}\n"
            f"}}"
        )
        await self._client.update(sparql)

        # Advance participant stage from recruited/screened -> interviewed
        if participant["stage"] in ("recruited", "screened"):
            await self.update_participant(participant["id"], stage="interviewed")

        return interview

    async def list_interviews(
        self,
        *,
        participant_id: str | None = None,
        pain_tag: str | None = None,
        min_evidence: int | None = None,
    ) -> list[dict[str, Any]]:
        clean_pid = _clean_participant_id(participant_id) if participant_id else None
        normalized_tag = normalize_complaint_tag(pain_tag) if pain_tag else None

        sparql = f"""
SELECT ?int ?iid ?pid ?pIri ?pHandle ?date ?score ?resonance ?quotes ?followup ?created
WHERE {{
  GRAPH <{BETA_DISCOVERY_GRAPH}> {{
    ?int a <{BETA_INTERVIEW_TYPE}> ;
         <{PRED_INTERVIEW_ID}> ?iid ;
         <{PRED_PARTICIPANT_REF}> ?pIri ;
         <{PRED_PARTICIPANT_ID}> ?pid ;
         <{PRED_INTERVIEW_DATE}> ?date ;
         <{PRED_EVIDENCE_SCORE}> ?score .
    OPTIONAL {{ ?pIri <{PRED_HANDLE}> ?pHandle . }}
    OPTIONAL {{ ?int <{PRED_MESSAGE_RESONANCE}> ?resonance . }}
    OPTIONAL {{ ?int <{PRED_KEY_QUOTES}> ?quotes . }}
    OPTIONAL {{ ?int <{PRED_FOLLOW_UP_ACTION}> ?followup . }}
    OPTIONAL {{ ?int <{DCTERMS_CREATED}> ?created . }}
  }}
}}
ORDER BY DESC(?date) DESC(?created)
"""
        res = await self._client.query(sparql)
        by_iri: dict[str, dict[str, Any]] = {}
        for b in res.get("results", {}).get("bindings", []):
            iri = b.get("int", {}).get("value", "")
            if not iri or iri in by_iri:
                continue
            raw_score = b.get("score", {}).get("value", "1")
            try:
                score_val = int(raw_score)
            except ValueError:
                score_val = 1
            by_iri[iri] = {
                "id": b.get("iid", {}).get("value", ""),
                "iri": iri,
                "participant_id": b.get("pid", {}).get("value", ""),
                "participant_iri": b.get("pIri", {}).get("value", ""),
                "participant_handle": b.get("pHandle", {}).get("value", ""),
                "date": b.get("date", {}).get("value", ""),
                "evidence_score": score_val,
                "pain_tags": [],
                "message_resonance": b.get("resonance", {}).get("value", ""),
                "key_quotes": b.get("quotes", {}).get("value", ""),
                "follow_up_action": b.get("followup", {}).get("value", ""),
                "created_at": b.get("created", {}).get("value", ""),
            }

        if not by_iri:
            return []

        tags_sparql = f"""
SELECT ?int ?tag WHERE {{
  GRAPH <{BETA_DISCOVERY_GRAPH}> {{
    ?int a <{BETA_INTERVIEW_TYPE}> ;
         <{PRED_PAIN_TAG}> ?tag .
  }}
}}
"""
        tags_res = await self._client.query(tags_sparql)
        for b in tags_res.get("results", {}).get("bindings", []):
            iri = b.get("int", {}).get("value", "")
            tval = b.get("tag", {}).get("value", "")
            if iri in by_iri and tval and tval not in by_iri[iri]["pain_tags"]:
                by_iri[iri]["pain_tags"].append(tval)

        items = list(by_iri.values())
        if clean_pid:
            items = [i for i in items if i["participant_id"] == clean_pid]
        if normalized_tag:
            items = [i for i in items if normalized_tag in i["pain_tags"]]
        if min_evidence is not None:
            items = [i for i in items if i["evidence_score"] >= int(min_evidence)]
        return items

    # ------------------------------------------------------------------
    # Aggregated Summary & Wave 15 Docs-Feedback Cross-Link
    # ------------------------------------------------------------------

    async def get_summary(
        self,
        *,
        doc_feedback_service: DocFeedbackService | None = None,
    ) -> dict[str, Any]:
        participants = await self.list_participants()
        interviews = await self.list_interviews()
        corpus = get_corpus_summary()
        corpus_by_tag = {item["tag"]: item for item in corpus["taxonomy"]}

        funnel: dict[str, int] = {stage: 0 for stage in VALID_DISCOVERY_STAGES}
        participant_wave_by_id: dict[str, str] = {}
        for p in participants:
            st = p["stage"]
            if st in funnel:
                funnel[st] += 1
            participant_wave_by_id[p["id"]] = p.get("cohort_wave") or "wave-1"

        total_interviews = len(interviews)
        wave1_interviews = sum(
            1
            for iv in interviews
            if participant_wave_by_id.get(iv["participant_id"], "wave-1") == "wave-1"
        )
        avg_evidence = (
            round(sum(iv["evidence_score"] for iv in interviews) / total_interviews, 2)
            if total_interviews
            else 0.0
        )
        high_evidence = sum(1 for iv in interviews if iv["evidence_score"] >= 4)

        # Weight pain tags by interview evidence_score
        tag_stats: dict[str, dict[str, Any]] = {}
        for tag in CANONICAL_COMPLAINT_TAGS:
            c_meta = corpus_by_tag[tag]
            tag_stats[tag] = {
                "tag": tag,
                "slug": c_meta["slug"],
                "weighted_score": 0,
                "interview_count": 0,
                "avg_evidence_score": 0.0,
                "corpus_count": c_meta["corpus_count"],
                "primary_count": c_meta["primary_count"],
                "positioning_hypothesis": c_meta["positioning_hypothesis"],
                "messaging_territory": c_meta["messaging_territory"],
            }

        for iv in interviews:
            score = int(iv["evidence_score"])
            for tag in iv.get("pain_tags", []):
                if tag in tag_stats:
                    tag_stats[tag]["weighted_score"] += score
                    tag_stats[tag]["interview_count"] += 1

        for stat in tag_stats.values():
            if stat["interview_count"] > 0:
                stat["avg_evidence_score"] = round(
                    stat["weighted_score"] / stat["interview_count"], 2
                )

        top_pain_tags = sorted(
            tag_stats.values(),
            key=lambda s: (
                -s["weighted_score"],
                -s["interview_count"],
                -s["corpus_count"],
                s["tag"],
            ),
        )

        # Live cross-link summary of open docs annotation confusion clusters
        docs_summary: dict[str, Any] = {
            "total_clusters": 0,
            "total_annotations": 0,
            "open_cluster_count": 0,
            "active_cluster_count": 0,
            "matched_participant_count": 0,
            "open_clusters": [],
        }
        if doc_feedback_service is not None:
            clusters_data = await doc_feedback_service.get_clusters()
            all_clusters = clusters_data.get("clusters", [])
            open_only = [c for c in all_clusters if c.get("status") == "open"]
            active_clusters = [c for c in all_clusters if c.get("status") != "closed"]
            active_sorted = sorted(
                active_clusters,
                key=lambda c: (
                    0 if c.get("status") == "open" else 1,
                    -int(c.get("reporter_count", 0)),
                    -int(c.get("annotation_count", 0)),
                    c.get("doc_slug", ""),
                ),
            )

            all_reporters_lower = {
                str(r).strip().lower()
                for c in all_clusters
                for r in c.get("reporters", [])
                if str(r).strip()
            }
            matched_participants = 0
            for p in participants:
                webid = (p.get("doc_feedback_webid") or "").strip().lower()
                if not webid:
                    continue
                if any(webid == rep or webid in rep or rep in webid for rep in all_reporters_lower):
                    matched_participants += 1

            docs_summary = {
                "total_clusters": int(clusters_data.get("total_clusters", len(all_clusters))),
                "total_annotations": int(clusters_data.get("total_annotations", 0)),
                "open_cluster_count": len(open_only),
                "active_cluster_count": len(active_clusters),
                "matched_participant_count": matched_participants,
                "open_clusters": [
                    {
                        "cluster_id": c["cluster_id"],
                        "doc_slug": c["doc_slug"],
                        "heading": c["heading"],
                        "reporter_count": c["reporter_count"],
                        "annotation_count": c["annotation_count"],
                        "anchor_status": c["anchor_status"],
                        "status": c["status"],
                        "sample_quote": c.get("sample_quote", ""),
                        "reporters": c.get("reporters", []),
                    }
                    for c in active_sorted[:8]
                ],
            }

        has_simplifier_counter = any(
            "simplification response" in iv.get("pain_tags", [])
            or "simplification response" in p.get("complaint_tags", [])
            for iv in interviews
            for p in ([next((x for x in participants if x["id"] == iv["participant_id"]), {})])
        ) or any(
            "simplification response" in p.get("complaint_tags", [])
            for p in participants
        )

        progress_pct = min(
            100,
            round((wave1_interviews / WAVE1_INTERVIEW_TARGET) * 100),
        )
        validation = {
            "wave1_interview_target": WAVE1_INTERVIEW_TARGET,
            "interviews_completed": total_interviews,
            "wave1_interviews_completed": wave1_interviews,
            "progress_pct": progress_pct,
            "target_met": wave1_interviews >= WAVE1_INTERVIEW_TARGET,
            "average_evidence_score": avg_evidence,
            "high_evidence_interviews": high_evidence,
            "criteria": {
                "five_wave1_interviews": wave1_interviews >= WAVE1_INTERVIEW_TARGET,
                "avg_evidence_ge_3_5": avg_evidence >= 3.5 if total_interviews else False,
                "has_counter_signal_simplifier": has_simplifier_counter,
                "has_active_beta_testers": (funnel["active_beta"] + funnel["graduated"]) > 0,
            },
        }

        return {
            "ok": True,
            "graph_iri": BETA_DISCOVERY_GRAPH,
            "total_participants": len(participants),
            "total_interviews": total_interviews,
            "funnel": funnel,
            "validation": validation,
            "top_pain_tags": top_pain_tags,
            "docs_feedback_summary": docs_summary,
        }
