"""Typed MCP tool definitions and executor delegating to SemPKM services."""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from rdflib import URIRef

from app.auth.models import User
from app.commands.dispatcher import dispatch
from app.commands.exceptions import CommandError
from app.commands.handlers.body_set import compute_body_hash
from app.commands.handlers.object_create import _resolve_predicate
from app.commands.schemas import (
    BodySetCommand,
    BodySetParams,
    EdgeCreateCommand,
    EdgeCreateParams,
    ObjectCreateCommand,
    ObjectCreateParams,
    ObjectPatchCommand,
    ObjectPatchParams,
)
from app.config import settings
from app.events.store import EventStore
from app.lint.broadcast import LintBroadcast, SSEEvent
from app.lint.filter_service import LintFilterService
from app.lint.service import LintService
from app.rdf.namespaces import CURRENT_GRAPH, INFERRED_GRAPH, MIRRORED_GRAPH, SEMPKM
from app.services.labels import LabelService
from app.services.models import ModelService, get_hidden_type_iris
from app.services.search import SearchService
from app.services.shapes import ShapesService
from app.services.validation import ValidationService
from app.services.webhooks import WebhookService
from app.sparql.builder import safe_iri, values_clause
from app.sparql.client import (
    _decode_sparql_unicode_escapes,
    _parse_query_form,
    _strip_sparql_non_code,
    check_member_query_safety,
    inject_prefixes,
    scope_to_current_graph,
)
from app.sparql.router import _resolve_user_shared_graphs
from app.triplestore.client import TriplestoreClient
from app.validation.queue import AsyncValidationQueue

logger = logging.getLogger(__name__)

_MODELS_DIR = "/app/models"
_MODEL_IRI_PATTERN = re.compile(r"^urn:sempkm:model:([^:]+):")
_RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
_SEMPKM_BODY = str(SEMPKM.body)

# Mutating SPARQL 1.1 Update keywords blocked in sparql_query
_SPARQL_UPDATE_RE = re.compile(
    r"(?<![\w:?$-])(?:INSERT|DELETE|LOAD|CLEAR|CREATE|DROP|COPY|MOVE|ADD|WITH)(?![\w:-])",
    re.IGNORECASE,
)
_ALLOWED_READ_QUERY_FORMS = frozenset({"SELECT", "ASK", "CONSTRUCT"})

_COMMAND_EVENT_MAP: dict[str, str] = {
    "object.create": "object.changed",
    "object.upsert": "object.changed",
    "object.patch": "object.changed",
    "object.delete": "object.changed",
    "body.set": "object.changed",
    "body.diff": "object.changed",
    "edge.create": "edge.changed",
    "edge.patch": "edge.changed",
}


class ToolPermissionError(Exception):
    """Raised when user role or API token scope denies a tool call."""


class InvalidToolParamsError(Exception):
    """Raised when tool arguments fail schema or structural validation."""


class ToolExecutionError(Exception):
    """Raised when a tool executes and encounters a domain/runtime error."""


@dataclass
class MCPAuthContext:
    """Authenticated caller identity, auth method, and Bearer token scopes."""

    user: User
    auth_method: str = "session"  # "session" | "bearer"
    scopes: set[str] | None = None

    def has_scope(self, *required_scopes: str) -> bool:
        """Return True if session-authenticated or token holds wildcard/matching scope."""
        if self.auth_method != "bearer":
            return True
        token_scopes = self.scopes or set()
        if "*" in token_scopes:
            return True
        return bool(token_scopes.intersection(required_scopes))

    def require_role(self, *allowed_roles: str) -> None:
        """Verify the authenticated user has one of *allowed_roles*."""
        if self.user.role not in allowed_roles:
            raise ToolPermissionError(
                f"Requires role: {', '.join(allowed_roles)} (current role: {self.user.role})"
            )

    def require_scope(self, *required_scopes: str) -> None:
        """Verify Bearer token scopes allow the operation (session bypasses)."""
        if not self.has_scope(*required_scopes):
            raise ToolPermissionError(
                f"Token lacks required scope: {', '.join(required_scopes)}"
            )


@dataclass
class MCPServices:
    """Service dependencies injected into MCP tool handlers."""

    triplestore_client: TriplestoreClient
    shapes_service: ShapesService
    label_service: LabelService
    search_service: SearchService
    lint_service: LintService
    validation_service: ValidationService
    validation_queue: AsyncValidationQueue | None = None
    model_service: ModelService | None = None
    webhook_service: WebhookService | None = None
    lint_broadcast: LintBroadcast | None = None
    lint_filter_service: LintFilterService | None = None
    base_namespace: str = settings.base_namespace
    models_dir: str = _MODELS_DIR


def validate_readonly_sparql(query: str) -> str:
    """Validate that *query* is a single read-only SELECT/ASK/CONSTRUCT query.

    Decodes SPARQL 1.1 Unicode escapes and blanks strings, IRIrefs, and
    comments before checking for SPARQL UPDATE keywords, semicolon-chained
    statements, or unsupported query forms.

    Returns:
        Upper-case query form ("SELECT", "ASK", or "CONSTRUCT").

    Raises:
        ToolExecutionError: If the query is empty, mutating, or unsupported.
    """
    if not query or not query.strip():
        raise ToolExecutionError("SPARQL query must not be empty")

    try:
        decoded, _ = _decode_sparql_unicode_escapes(query)
    except HTTPException as exc:
        raise ToolExecutionError(str(exc.detail)) from exc

    stripped = _strip_sparql_non_code(decoded)

    if ";" in stripped:
        # Note: Semicolons are valid inside triple patterns (predicate-object lists)
        # when brace depth > 0, so only reject semicolons at top level (depth == 0)
        # where SPARQL 1.1 Update chains multiple update operations.
        depth = 0
        for ch in stripped:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth = max(0, depth - 1)
            elif ch == ";" and depth == 0:
                raise ToolExecutionError(
                    "Read-only SPARQL guard rejected top-level ';' statement separator"
                )

    match = _SPARQL_UPDATE_RE.search(stripped)
    if match:
        raise ToolExecutionError(
            f"Read-only SPARQL guard rejected mutating keyword '{match.group(0).upper()}'; "
            "only SELECT, ASK, and CONSTRUCT queries are permitted"
        )

    parsed = _parse_query_form(stripped)
    if parsed is None:
        raise ToolExecutionError(
            "Read-only SPARQL guard: only SELECT, ASK, and CONSTRUCT queries are permitted"
        )

    query_form, _ = parsed
    if query_form not in _ALLOWED_READ_QUERY_FORMS:
        raise ToolExecutionError(
            f"Read-only SPARQL guard rejected {query_form} query; "
            "only SELECT, ASK, and CONSTRUCT queries are permitted"
        )
    return query_form


def _extract_model_id(type_iri: str) -> str | None:
    m = _MODEL_IRI_PATTERN.match(type_iri)
    return m.group(1) if m else None


def _require_str(args: dict[str, Any], key: str) -> str:
    val = args.get(key)
    if not isinstance(val, str) or not val.strip():
        raise InvalidToolParamsError(f"Missing or invalid required string parameter '{key}'")
    return val.strip()


def _validate_iri_arg(iri: str, param_name: str = "iri") -> str:
    try:
        safe_iri(iri)
    except ValueError as exc:
        raise InvalidToolParamsError(f"Invalid {param_name}: {exc}") from exc
    return iri


# ---------------------------------------------------------------------------
# MCP Tool JSON Schema Catalog
# ---------------------------------------------------------------------------

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "list_types",
        "description": "List all RDF object types defined by installed Mental Models and custom user types.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "include_hidden": {
                    "type": "boolean",
                    "description": "Include internal/hidden types (browserVisible: false). Default false.",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "get_type_shape",
        "description": "Get the SHACL NodeShape form definition (properties, datatypes, target classes, cardinality, allowed values) for a type IRI.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "type_iri": {
                    "type": "string",
                    "description": "Full type IRI (e.g., urn:sempkm:model:basic-pkm:Note).",
                },
            },
            "required": ["type_iri"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_objects",
        "description": "Search knowledge graph objects by keyword using full-text LuceneSail search.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query string (supports Lucene terms and wildcards).",
                },
                "type_iri": {
                    "type": "string",
                    "description": "Optional RDF type IRI filter.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum results to return (1-100, default 20).",
                    "default": 20,
                    "minimum": 1,
                    "maximum": 100,
                },
                "fuzzy": {
                    "type": "boolean",
                    "description": "Enable fuzzy ~1 edit-distance matching for tokens >= 5 chars.",
                    "default": False,
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_object",
        "description": "Fetch full details of an object: resolved label, types, properties, Markdown body + SHA-256 body_hash, and outbound/inbound relations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "iri": {
                    "type": "string",
                    "description": "Object IRI to retrieve.",
                },
                "include_inferred": {
                    "type": "boolean",
                    "description": "Include OWL 2 RL inferred and mirrored values/relations (default true).",
                    "default": True,
                },
                "include_relations": {
                    "type": "boolean",
                    "description": "Include outbound and inbound object relations (default true).",
                    "default": True,
                },
            },
            "required": ["iri"],
            "additionalProperties": False,
        },
    },
    {
        "name": "traverse_neighbors",
        "description": "Traverse neighboring objects and edges around a starting object IRI up to N hops.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "iri": {
                    "type": "string",
                    "description": "Starting object IRI.",
                },
                "depth": {
                    "type": "integer",
                    "description": "Maximum traversal depth in hops (1-3, default 1).",
                    "default": 1,
                    "minimum": 1,
                    "maximum": 3,
                },
                "direction": {
                    "type": "string",
                    "enum": ["outbound", "inbound", "both"],
                    "description": "Edge direction to traverse (default 'both').",
                    "default": "both",
                },
                "predicate": {
                    "type": "string",
                    "description": "Optional predicate IRI or compact IRI to filter traversed edges.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum edges to return (1-200, default 50).",
                    "default": 50,
                    "minimum": 1,
                    "maximum": 200,
                },
            },
            "required": ["iri"],
            "additionalProperties": False,
        },
    },
    {
        "name": "sparql_query",
        "description": "Execute a read-only SPARQL SELECT, ASK, or CONSTRUCT query scoped to the current state graph.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "SPARQL SELECT, ASK, or CONSTRUCT query string (SPARQL UPDATE is rejected).",
                },
                "all_graphs": {
                    "type": "boolean",
                    "description": "Skip current-graph scoping (owner role only, default false).",
                    "default": False,
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "create_object",
        "description": "Create a new typed RDF object via the SemPKM Command API (with SHACL property coercion and optional initial Markdown body).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "description": "RDF type IRI or local name (e.g., urn:sempkm:model:basic-pkm:Note).",
                },
                "properties": {
                    "type": "object",
                    "description": "Predicate -> value map (compact IRI like dcterms:title or full IRI).",
                    "default": {},
                },
                "slug": {
                    "type": "string",
                    "description": "Optional human-readable URL slug for the minted IRI.",
                },
                "iri": {
                    "type": "string",
                    "description": "Optional explicit deterministic IRI.",
                },
                "body": {
                    "type": "string",
                    "description": "Optional initial Markdown body content.",
                },
            },
            "required": ["type"],
            "additionalProperties": False,
        },
    },
    {
        "name": "patch_object",
        "description": "Update specified properties on an existing object via object.patch.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "iri": {
                    "type": "string",
                    "description": "IRI of the existing object to patch.",
                },
                "properties": {
                    "type": "object",
                    "description": "Map of predicate -> new value (replaces existing values for those predicates).",
                },
            },
            "required": ["iri", "properties"],
            "additionalProperties": False,
        },
    },
    {
        "name": "set_body",
        "description": "Set an object's Markdown body via body.set with optional optimistic concurrency check (expected_hash).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "iri": {
                    "type": "string",
                    "description": "IRI of the object whose body to update.",
                },
                "body": {
                    "type": "string",
                    "description": "New Markdown body content.",
                },
                "predicate": {
                    "type": "string",
                    "description": "Optional body predicate IRI (defaults to urn:sempkm:body).",
                },
                "expected_hash": {
                    "type": "string",
                    "description": "Optional SHA-256 hex digest from get_object.body_hash for optimistic concurrency.",
                },
            },
            "required": ["iri", "body"],
            "additionalProperties": False,
        },
    },
    {
        "name": "create_edge",
        "description": "Create a typed first-class relationship edge between two objects via edge.create.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {
                    "type": "string",
                    "description": "Source object IRI.",
                },
                "target": {
                    "type": "string",
                    "description": "Target object IRI.",
                },
                "predicate": {
                    "type": "string",
                    "description": "Relationship predicate IRI or compact IRI (e.g., dcterms:relation).",
                },
                "properties": {
                    "type": "object",
                    "description": "Optional edge annotation properties.",
                    "default": {},
                },
            },
            "required": ["source", "target", "predicate"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_lint_results",
        "description": "Query SHACL validation lint results (globally or filtered to a single object IRI, severity, or type).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "object_iri": {
                    "type": "string",
                    "description": "Optional object IRI to retrieve lint results for that specific focus node.",
                },
                "severity": {
                    "type": "string",
                    "enum": ["Violation", "Warning", "Info"],
                    "description": "Filter results by SHACL severity.",
                },
                "object_type": {
                    "type": "string",
                    "description": "Filter results by RDF type IRI of the focus node.",
                },
                "search": {
                    "type": "string",
                    "description": "Filter results by keyword across message, IRI, or path.",
                },
                "page": {
                    "type": "integer",
                    "description": "Page number (1-indexed, default 1).",
                    "default": 1,
                    "minimum": 1,
                },
                "per_page": {
                    "type": "integer",
                    "description": "Results per page (1-200, default 50).",
                    "default": 50,
                    "minimum": 1,
                    "maximum": 200,
                },
                "detail": {
                    "type": "boolean",
                    "description": "Include constraint_component and source_model metadata.",
                    "default": False,
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "trigger_validation",
        "description": "Trigger a SHACL validation run against the current knowledge graph.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "wait": {
                    "type": "boolean",
                    "description": "If true (default), run validation synchronously and return the summary report; if false, enqueue asynchronously.",
                    "default": True,
                },
            },
            "additionalProperties": False,
        },
    },
]


class MCPToolExecutor:
    """Executes typed MCP tools and resource reads against SemPKM services."""

    def __init__(self, services: MCPServices) -> None:
        self._svc = services

    async def call_tool(
        self, name: str, arguments: dict[str, Any] | None, ctx: MCPAuthContext
    ) -> dict[str, Any]:
        """Dispatch a tool call by name with permission and parameter validation."""
        args = arguments if arguments is not None else {}
        if not isinstance(args, dict):
            raise InvalidToolParamsError("Tool arguments must be an object")

        handlers = {
            "list_types": self.list_types,
            "get_type_shape": self.get_type_shape,
            "search_objects": self.search_objects,
            "get_object": self.get_object,
            "traverse_neighbors": self.traverse_neighbors,
            "sparql_query": self.sparql_query,
            "create_object": self.create_object,
            "patch_object": self.patch_object,
            "set_body": self.set_body,
            "create_edge": self.create_edge,
            "get_lint_results": self.get_lint_results,
            "trigger_validation": self.trigger_validation,
        }
        handler = handlers.get(name)
        if handler is None:
            raise InvalidToolParamsError(f"Unknown tool: {name}")
        return await handler(args, ctx)

    # ------------------------------------------------------------------
    # Schema & Discovery Tools
    # ------------------------------------------------------------------

    async def list_types(
        self, args: dict[str, Any], ctx: MCPAuthContext
    ) -> dict[str, Any]:
        include_hidden = bool(args.get("include_hidden", False))
        exclude_iris: set[str] | None = None
        if not include_hidden:
            try:
                exclude_iris = get_hidden_type_iris(self._svc.models_dir)
            except Exception:
                exclude_iris = None

        raw_types = await self._svc.shapes_service.get_types(exclude_iris=exclude_iris)
        model_name_map: dict[str, str] = {}
        if self._svc.model_service is not None:
            try:
                installed = await self._svc.model_service.list_models()
                model_name_map = {m.model_id: m.name for m in installed}
            except Exception:
                logger.warning("MCP list_types: failed to load model names", exc_info=True)

        types = []
        for t in raw_types:
            iri = t["iri"]
            model_id = _extract_model_id(iri)
            types.append(
                {
                    "iri": iri,
                    "label": t["label"],
                    "model_id": model_id,
                    "model_name": model_name_map.get(model_id) if model_id else None,
                }
            )
        return {"types": types, "count": len(types)}

    async def get_type_shape(
        self, args: dict[str, Any], ctx: MCPAuthContext
    ) -> dict[str, Any]:
        type_iri = _require_str(args, "type_iri")
        form = await self._svc.shapes_service.get_form_for_type(type_iri)
        if form is None:
            raise ToolExecutionError(f"No SHACL shape found for type: {type_iri}")
        return {
            "shape_iri": form.shape_iri,
            "target_class": form.target_class,
            "label": form.label,
            "helptext": form.helptext,
            "groups": [asdict(g) for g in form.groups],
            "properties": [asdict(p) for p in form.properties],
        }

    # ------------------------------------------------------------------
    # Search, Object Read, and Graph Traversal Tools
    # ------------------------------------------------------------------

    async def search_objects(
        self, args: dict[str, Any], ctx: MCPAuthContext
    ) -> dict[str, Any]:
        ctx.require_scope("sparql:read", "objects:read")
        query = _require_str(args, "query")
        type_iri = args.get("type_iri")
        if type_iri is not None:
            if not isinstance(type_iri, str) or not type_iri.strip():
                raise InvalidToolParamsError("type_iri must be a non-empty string")
            type_iri = _validate_iri_arg(type_iri.strip(), "type_iri")

        raw_limit = args.get("limit", 20)
        try:
            limit = max(1, min(100, int(raw_limit)))
        except (TypeError, ValueError) as exc:
            raise InvalidToolParamsError("limit must be an integer") from exc
        fuzzy = bool(args.get("fuzzy", False))

        fetch_limit = min(100, limit * 3) if type_iri else limit
        hits = await self._svc.search_service.search(query, limit=fetch_limit, fuzzy=fuzzy)
        if not hits:
            return {"results": [], "count": 0}

        # Filter by type_iri if requested, checking all rdf:type triples
        candidate_iris = [h.iri for h in hits]
        types_by_iri: dict[str, list[str]] = {}
        try:
            vc = values_clause("s", candidate_iris)
            type_sparql = (
                f"SELECT ?s ?type WHERE {{ GRAPH <{CURRENT_GRAPH}> {{ {vc} ?s a ?type . }} }}"
            )
            type_res = await self._svc.triplestore_client.query(type_sparql)
            for row in type_res.get("results", {}).get("bindings", []):
                s_val = row.get("s", {}).get("value", "")
                t_val = row.get("type", {}).get("value", "")
                if s_val and t_val:
                    types_by_iri.setdefault(s_val, []).append(t_val)
        except Exception:
            logger.warning("MCP search_objects: type lookup failed", exc_info=True)

        if type_iri:
            hits = [
                h for h in hits
                if type_iri in types_by_iri.get(h.iri, [h.type] if h.type else [])
            ]
        hits = hits[:limit]
        if not hits:
            return {"results": [], "count": 0}

        iris_to_label: set[str] = {h.iri for h in hits}
        for h in hits:
            t_list = types_by_iri.get(h.iri, [h.type] if h.type else [])
            for t in t_list:
                if t:
                    iris_to_label.add(t)

        labels = await self._svc.label_service.resolve_batch(list(iris_to_label))
        results = []
        for h in hits:
            t_list = types_by_iri.get(h.iri, [h.type] if h.type else [])
            primary_type = type_iri if (type_iri and type_iri in t_list) else (t_list[0] if t_list else h.type)
            results.append(
                {
                    "iri": h.iri,
                    "label": labels.get(h.iri, h.label or h.iri),
                    "type_iri": primary_type,
                    "type_label": labels.get(primary_type) if primary_type else None,
                    "snippet": h.snippet,
                    "score": h.score,
                }
            )
        return {"results": results, "count": len(results)}

    async def get_object(
        self, args: dict[str, Any], ctx: MCPAuthContext
    ) -> dict[str, Any]:
        ctx.require_scope("sparql:read", "objects:read")
        iri = _validate_iri_arg(_require_str(args, "iri"))
        include_inferred = bool(args.get("include_inferred", True))
        include_relations = bool(args.get("include_relations", True))

        iri_ref = safe_iri(iri)
        if include_inferred:
            props_sparql = f"""
            SELECT ?p ?o ?source WHERE {{
              {{ GRAPH <{CURRENT_GRAPH}> {{ {iri_ref} ?p ?o }} BIND("user" AS ?source) }}
              UNION
              {{ GRAPH <{INFERRED_GRAPH}> {{ {iri_ref} ?p ?o }} BIND("inferred" AS ?source) }}
              UNION
              {{ GRAPH <{MIRRORED_GRAPH}> {{ {iri_ref} ?p ?o }} BIND("mirrored" AS ?source) }}
            }}
            """
        else:
            props_sparql = f"""
            SELECT ?p ?o ?source WHERE {{
              GRAPH <{CURRENT_GRAPH}> {{ {iri_ref} ?p ?o }}
              BIND("user" AS ?source)
            }}
            """

        res = await self._svc.triplestore_client.query(props_sparql)
        bindings = res.get("results", {}).get("bindings", [])
        if not bindings:
            raise ToolExecutionError(f"Object not found: {iri}")

        type_iris: list[str] = []
        raw_user_props: dict[str, list[dict[str, Any]]] = {}
        raw_inferred_props: dict[str, list[dict[str, Any]]] = {}
        raw_mirrored_props: dict[str, list[dict[str, Any]]] = {}
        body_text: str | None = None

        user_bindings = [b for b in bindings if b.get("source", {}).get("value", "user") == "user"]
        inferred_bindings = [b for b in bindings if b.get("source", {}).get("value") == "inferred"]
        mirrored_bindings = [b for b in bindings if b.get("source", {}).get("value") == "mirrored"]

        seen_user_vals: dict[str, set[str]] = {}
        for b in user_bindings:
            pred = b["p"]["value"]
            o_obj = b["o"]
            val = o_obj["value"]
            val_type = o_obj.get("type", "literal")
            if pred == _RDF_TYPE:
                if val not in type_iris:
                    type_iris.append(val)
            elif pred == _SEMPKM_BODY:
                body_text = val
            else:
                raw_user_props.setdefault(pred, []).append(
                    {"value": val, "type": val_type, "source": "user"}
                )
                seen_user_vals.setdefault(pred, set()).add(val)

        seen_inf_vals: dict[str, set[str]] = {}
        for b in inferred_bindings:
            pred = b["p"]["value"]
            o_obj = b["o"]
            val = o_obj["value"]
            val_type = o_obj.get("type", "literal")
            if pred == _RDF_TYPE or pred == _SEMPKM_BODY:
                continue
            if val in seen_user_vals.get(pred, set()):
                continue
            raw_inferred_props.setdefault(pred, []).append(
                {"value": val, "type": val_type, "source": "inferred"}
            )
            seen_inf_vals.setdefault(pred, set()).add(val)

        for b in mirrored_bindings:
            pred = b["p"]["value"]
            o_obj = b["o"]
            val = o_obj["value"]
            val_type = o_obj.get("type", "literal")
            if pred == _RDF_TYPE or pred == _SEMPKM_BODY:
                continue
            if val in seen_user_vals.get(pred, set()) or val in seen_inf_vals.get(pred, set()):
                continue
            raw_mirrored_props.setdefault(pred, []).append(
                {"value": val, "type": val_type, "source": "mirrored"}
            )

        # Detect SHACL body predicate if defined on type shape
        body_predicate = _SEMPKM_BODY
        found_body_prop = False
        for type_iri in type_iris:
            form = await self._svc.shapes_service.get_form_for_type(type_iri)
            if form:
                for prop in form.properties:
                    if prop.name and prop.name.lower() == "body":
                        body_predicate = prop.path
                        if prop.path in raw_user_props and raw_user_props[prop.path]:
                            body_text = raw_user_props[prop.path][0]["value"]
                            del raw_user_props[prop.path]
                        found_body_prop = True
                        break
            if found_body_prop:
                break

        # Merge properties with source annotations
        merged_props: dict[str, list[dict[str, Any]]] = {}
        for source_map in (raw_user_props, raw_inferred_props, raw_mirrored_props):
            for pred, entries in source_map.items():
                merged_props.setdefault(pred, []).extend(entries)

        # Query outbound and inbound relations if requested
        outbound_edges: list[dict[str, str]] = []
        inbound_edges: list[dict[str, str]] = []
        if include_relations:
            outbound_edges, inbound_edges = await self._query_object_relations(
                iri_ref, include_inferred=include_inferred
            )

        # Collect IRIs for label resolution
        label_iris: set[str] = {iri, *type_iris, *merged_props.keys()}
        for entries in merged_props.values():
            for entry in entries:
                if entry["type"] == "uri":
                    label_iris.add(entry["value"])
        for e in outbound_edges:
            label_iris.add(e["predicate"])
            label_iris.add(e["target"])
        for e in inbound_edges:
            label_iris.add(e["predicate"])
            label_iris.add(e["source_iri"])

        labels = await self._svc.label_service.resolve_batch(list(label_iris))
        pred_labels = await self._svc.shapes_service.get_labels_for_predicates(
            list(merged_props.keys())
        )

        formatted_props: dict[str, dict[str, Any]] = {}
        for pred, entries in merged_props.items():
            formatted_values = []
            for entry in entries:
                item = dict(entry)
                if item["type"] == "uri":
                    item["label"] = labels.get(item["value"], item["value"])
                formatted_values.append(item)
            formatted_props[pred] = {
                "label": pred_labels.get(pred) or labels.get(pred, pred),
                "values": formatted_values,
            }

        body_hash = compute_body_hash(body_text) if body_text is not None else None

        return {
            "iri": iri,
            "label": labels.get(iri, iri),
            "types": [{"iri": t, "label": labels.get(t, t)} for t in type_iris],
            "properties": formatted_props,
            "body": body_text,
            "body_predicate": body_predicate,
            "body_hash": body_hash,
            "outbound_relations": [
                {
                    "predicate": e["predicate"],
                    "predicate_label": pred_labels.get(e["predicate"]) or labels.get(e["predicate"], e["predicate"]),
                    "target": e["target"],
                    "target_label": labels.get(e["target"], e["target"]),
                    "source": e["source"],
                }
                for e in outbound_edges
            ],
            "inbound_relations": [
                {
                    "predicate": e["predicate"],
                    "predicate_label": pred_labels.get(e["predicate"]) or labels.get(e["predicate"], e["predicate"]),
                    "source_iri": e["source_iri"],
                    "source_label": labels.get(e["source_iri"], e["source_iri"]),
                    "source": e["source"],
                }
                for e in inbound_edges
            ],
        }

    async def _query_object_relations(
        self, iri_ref: str, *, include_inferred: bool = True
    ) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        inferred_out = ""
        inferred_in = ""
        if include_inferred:
            inferred_out = f"""
              UNION {{
                GRAPH <{INFERRED_GRAPH}> {{
                  {iri_ref} ?predicate ?object .
                  FILTER(isIRI(?object))
                  FILTER(?predicate != rdf:type)
                }}
                BIND("inferred" AS ?source)
              }} UNION {{
                GRAPH <{MIRRORED_GRAPH}> {{
                  {iri_ref} ?predicate ?object .
                  FILTER(isIRI(?object))
                  FILTER(?predicate != rdf:type)
                }}
                BIND("mirrored" AS ?source)
              }}
            """
            inferred_in = f"""
              UNION {{
                GRAPH <{INFERRED_GRAPH}> {{
                  ?subject ?predicate {iri_ref} .
                  FILTER(isIRI(?subject))
                  FILTER(?predicate != rdf:type)
                }}
                BIND("inferred" AS ?source)
              }} UNION {{
                GRAPH <{MIRRORED_GRAPH}> {{
                  ?subject ?predicate {iri_ref} .
                  FILTER(isIRI(?subject))
                  FILTER(?predicate != rdf:type)
                }}
                BIND("mirrored" AS ?source)
              }}
            """

        outbound_sparql = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        SELECT ?predicate ?object ?source WHERE {{
          {{
            GRAPH <{CURRENT_GRAPH}> {{
              {iri_ref} ?predicate ?object .
              FILTER(isIRI(?object))
              FILTER(?predicate != rdf:type)
              FILTER(?predicate != <urn:sempkm:source> && ?predicate != <urn:sempkm:target> && ?predicate != <urn:sempkm:predicate>)
            }}
            BIND("user" AS ?source)
          }} UNION {{
            GRAPH <{CURRENT_GRAPH}> {{
              ?edge a <urn:sempkm:Edge> ;
                    <urn:sempkm:source> {iri_ref} ;
                    <urn:sempkm:predicate> ?predicate ;
                    <urn:sempkm:target> ?object .
              FILTER(isIRI(?object))
            }}
            BIND("user" AS ?source)
          }}
          {inferred_out}
        }}
        """

        inbound_sparql = f"""
        PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
        SELECT ?subject ?predicate ?source WHERE {{
          {{
            GRAPH <{CURRENT_GRAPH}> {{
              ?subject ?predicate {iri_ref} .
              FILTER(isIRI(?subject))
              FILTER(?predicate != rdf:type)
              FILTER(?predicate != <urn:sempkm:source> && ?predicate != <urn:sempkm:target> && ?predicate != <urn:sempkm:predicate>)
            }}
            BIND("user" AS ?source)
          }} UNION {{
            GRAPH <{CURRENT_GRAPH}> {{
              ?edge a <urn:sempkm:Edge> ;
                    <urn:sempkm:source> ?subject ;
                    <urn:sempkm:predicate> ?predicate ;
                    <urn:sempkm:target> {iri_ref} .
              FILTER(isIRI(?subject))
            }}
            BIND("user" AS ?source)
          }}
          {inferred_in}
        }}
        """

        outbound_edges: list[dict[str, str]] = []
        seen_out: set[tuple[str, str]] = set()
        out_res = await self._svc.triplestore_client.query(outbound_sparql)
        for b in out_res.get("results", {}).get("bindings", []):
            pred = b["predicate"]["value"]
            tgt = b["object"]["value"]
            if (pred, tgt) not in seen_out:
                seen_out.add((pred, tgt))
                outbound_edges.append(
                    {
                        "predicate": pred,
                        "target": tgt,
                        "source": b.get("source", {}).get("value", "user"),
                    }
                )

        inbound_edges: list[dict[str, str]] = []
        seen_in: set[tuple[str, str]] = set()
        in_res = await self._svc.triplestore_client.query(inbound_sparql)
        for b in in_res.get("results", {}).get("bindings", []):
            pred = b["predicate"]["value"]
            src = b["subject"]["value"]
            if (pred, src) not in seen_in:
                seen_in.add((pred, src))
                inbound_edges.append(
                    {
                        "predicate": pred,
                        "source_iri": src,
                        "source": b.get("source", {}).get("value", "user"),
                    }
                )

        return outbound_edges, inbound_edges

    async def traverse_neighbors(
        self, args: dict[str, Any], ctx: MCPAuthContext
    ) -> dict[str, Any]:
        ctx.require_scope("sparql:read", "objects:read")
        root_iri = _validate_iri_arg(_require_str(args, "iri"))

        try:
            depth = max(1, min(3, int(args.get("depth", 1))))
        except (TypeError, ValueError) as exc:
            raise InvalidToolParamsError("depth must be an integer between 1 and 3") from exc

        direction = str(args.get("direction", "both")).strip().lower()
        if direction not in ("outbound", "inbound", "both"):
            raise InvalidToolParamsError("direction must be 'outbound', 'inbound', or 'both'")

        try:
            limit = max(1, min(200, int(args.get("limit", 50))))
        except (TypeError, ValueError) as exc:
            raise InvalidToolParamsError("limit must be an integer") from exc

        pred_filter_iri: str | None = None
        if args.get("predicate") is not None:
            raw_pred = _require_str(args, "predicate")
            resolved = str(_resolve_predicate(raw_pred))
            pred_filter_iri = _validate_iri_arg(resolved, "predicate")

        pred_filter_clause = (
            f"FILTER(?predicate = {safe_iri(pred_filter_iri)})"
            if pred_filter_iri
            else ""
        )

        visited_hop: dict[str, int] = {root_iri: 0}
        frontier: list[str] = [root_iri]
        edges: list[dict[str, Any]] = []
        seen_edges: set[tuple[str, str, str]] = set()

        for hop in range(1, depth + 1):
            if not frontier or len(edges) >= limit:
                break

            vc = values_clause("node", frontier)
            next_frontier: list[str] = []

            if direction in ("outbound", "both"):
                out_sparql = f"""
                PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
                SELECT ?node ?predicate ?other ?source WHERE {{
                  {vc}
                  {{
                    GRAPH <{CURRENT_GRAPH}> {{
                      ?node ?predicate ?other .
                      FILTER(isIRI(?other))
                      FILTER(?predicate != rdf:type)
                      FILTER(?predicate != <urn:sempkm:source> && ?predicate != <urn:sempkm:target> && ?predicate != <urn:sempkm:predicate>)
                      {pred_filter_clause}
                    }}
                    BIND("user" AS ?source)
                  }} UNION {{
                    GRAPH <{CURRENT_GRAPH}> {{
                      ?edge a <urn:sempkm:Edge> ;
                            <urn:sempkm:source> ?node ;
                            <urn:sempkm:predicate> ?predicate ;
                            <urn:sempkm:target> ?other .
                      FILTER(isIRI(?other))
                      {pred_filter_clause}
                    }}
                    BIND("user" AS ?source)
                  }} UNION {{
                    GRAPH <{INFERRED_GRAPH}> {{
                      ?node ?predicate ?other .
                      FILTER(isIRI(?other))
                      FILTER(?predicate != rdf:type)
                      {pred_filter_clause}
                    }}
                    BIND("inferred" AS ?source)
                  }}
                }}
                LIMIT {limit}
                """
                out_res = await self._svc.triplestore_client.query(out_sparql)
                for row in out_res.get("results", {}).get("bindings", []):
                    if len(edges) >= limit:
                        break
                    src = row["node"]["value"]
                    pred = row["predicate"]["value"]
                    tgt = row["other"]["value"]
                    edge_key = (src, pred, tgt)
                    if edge_key not in seen_edges:
                        seen_edges.add(edge_key)
                        edges.append(
                            {
                                "source": src,
                                "predicate": pred,
                                "target": tgt,
                                "graph_source": row.get("source", {}).get("value", "user"),
                            }
                        )
                    if tgt not in visited_hop:
                        visited_hop[tgt] = hop
                        next_frontier.append(tgt)

            if direction in ("inbound", "both") and len(edges) < limit:
                in_sparql = f"""
                PREFIX rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#>
                SELECT ?other ?predicate ?node ?source WHERE {{
                  {vc}
                  {{
                    GRAPH <{CURRENT_GRAPH}> {{
                      ?other ?predicate ?node .
                      FILTER(isIRI(?other))
                      FILTER(?predicate != rdf:type)
                      FILTER(?predicate != <urn:sempkm:source> && ?predicate != <urn:sempkm:target> && ?predicate != <urn:sempkm:predicate>)
                      {pred_filter_clause}
                    }}
                    BIND("user" AS ?source)
                  }} UNION {{
                    GRAPH <{CURRENT_GRAPH}> {{
                      ?edge a <urn:sempkm:Edge> ;
                            <urn:sempkm:source> ?other ;
                            <urn:sempkm:predicate> ?predicate ;
                            <urn:sempkm:target> ?node .
                      FILTER(isIRI(?other))
                      {pred_filter_clause}
                    }}
                    BIND("user" AS ?source)
                  }} UNION {{
                    GRAPH <{INFERRED_GRAPH}> {{
                      ?other ?predicate ?node .
                      FILTER(isIRI(?other))
                      FILTER(?predicate != rdf:type)
                      {pred_filter_clause}
                    }}
                    BIND("inferred" AS ?source)
                  }}
                }}
                LIMIT {limit}
                """
                in_res = await self._svc.triplestore_client.query(in_sparql)
                for row in in_res.get("results", {}).get("bindings", []):
                    if len(edges) >= limit:
                        break
                    src = row["other"]["value"]
                    pred = row["predicate"]["value"]
                    tgt = row["node"]["value"]
                    edge_key = (src, pred, tgt)
                    if edge_key not in seen_edges:
                        seen_edges.add(edge_key)
                        edges.append(
                            {
                                "source": src,
                                "predicate": pred,
                                "target": tgt,
                                "graph_source": row.get("source", {}).get("value", "user"),
                            }
                        )
                    if src not in visited_hop:
                        visited_hop[src] = hop
                        next_frontier.append(src)

            frontier = next_frontier

        # Resolve node types and labels
        node_iris = list(visited_hop.keys())
        node_types: dict[str, str] = {}
        if node_iris:
            try:
                t_vc = values_clause("s", node_iris)
                t_sparql = (
                    f"SELECT ?s ?type WHERE {{ GRAPH <{CURRENT_GRAPH}> {{ {t_vc} ?s a ?type . }} }}"
                )
                t_res = await self._svc.triplestore_client.query(t_sparql)
                for row in t_res.get("results", {}).get("bindings", []):
                    s_val = row.get("s", {}).get("value", "")
                    t_val = row.get("type", {}).get("value", "")
                    if s_val and t_val and s_val not in node_types:
                        node_types[s_val] = t_val
            except Exception:
                logger.warning("MCP traverse_neighbors: type lookup failed", exc_info=True)

        all_iris_to_label: set[str] = set(node_iris) | set(node_types.values()) | {
            e["predicate"] for e in edges
        }
        labels = (
            await self._svc.label_service.resolve_batch(list(all_iris_to_label))
            if all_iris_to_label
            else {}
        )

        nodes = [
            {
                "iri": node_iri,
                "label": labels.get(node_iri, node_iri),
                "type_iri": node_types.get(node_iri),
                "type_label": labels.get(node_types[node_iri]) if node_iri in node_types else None,
                "hop": hop_num,
            }
            for node_iri, hop_num in visited_hop.items()
        ]
        labeled_edges = [
            {
                **e,
                "predicate_label": labels.get(e["predicate"], e["predicate"]),
            }
            for e in edges
        ]
        return {
            "root": root_iri,
            "depth": depth,
            "direction": direction,
            "nodes": nodes,
            "edges": labeled_edges,
        }

    # ------------------------------------------------------------------
    # SPARQL Read-Only Query Tool
    # ------------------------------------------------------------------

    async def sparql_query(
        self, args: dict[str, Any], ctx: MCPAuthContext
    ) -> dict[str, Any]:
        ctx.require_role("owner", "member")
        ctx.require_scope("sparql:read")

        query = _require_str(args, "query")
        all_graphs = bool(args.get("all_graphs", False))

        # Enforce read-only SPARQL guard before any role/scoping/execution
        query_form = validate_readonly_sparql(query)

        if ctx.user.role == "member":
            if all_graphs:
                raise ToolPermissionError("Requires owner role for all_graphs")
            try:
                check_member_query_safety(query)
            except HTTPException as exc:
                raise ToolPermissionError(str(exc.detail)) from exc

        shared_graphs = await _resolve_user_shared_graphs(
            ctx.user, self._svc.triplestore_client
        )

        try:
            processed = inject_prefixes(query)
            scoped = scope_to_current_graph(
                processed,
                all_graphs=all_graphs,
                shared_graphs=shared_graphs,
                include_mirrored=True,
            )
        except HTTPException as exc:
            raise ToolExecutionError(str(exc.detail)) from exc

        if query_form == "CONSTRUCT":
            turtle_bytes = await self._svc.triplestore_client.construct(scoped)
            turtle_text = turtle_bytes.decode("utf-8", errors="replace")
            return {
                "query_type": "CONSTRUCT",
                "format": "text/turtle",
                "turtle": turtle_text,
            }

        raw = await self._svc.triplestore_client.query(scoped)
        if query_form == "ASK":
            return {
                "query_type": "ASK",
                "boolean": bool(raw.get("boolean", False)),
            }

        vars_list = raw.get("head", {}).get("vars", [])
        bindings = raw.get("results", {}).get("bindings", [])
        return {
            "query_type": "SELECT",
            "vars": vars_list,
            "bindings": bindings,
            "count": len(bindings),
        }

    # ------------------------------------------------------------------
    # Command Mutation Tools
    # ------------------------------------------------------------------

    async def _commit_commands(
        self,
        commands: list[Any],
        ctx: MCPAuthContext,
    ) -> tuple[list[str], str, str]:
        operations = []
        primary_iris: list[str] = []
        batch_types: dict[str, list[str] | str] = {}

        try:
            for cmd in commands:
                op = await dispatch(
                    cmd,
                    self._svc.base_namespace,
                    client=self._svc.triplestore_client,
                    shapes_service=self._svc.shapes_service,
                    batch_types=batch_types,
                    pending_operations=operations,
                )
                operations.append(op)
                primary_iris.append(op.affected_iris[0] if op.affected_iris else "")

            event_store = EventStore(self._svc.triplestore_client)
            user_iri = URIRef(f"urn:sempkm:user:{ctx.user.id}")
            event_result = await event_store.commit(
                operations,
                performed_by=user_iri,
                performed_by_role=ctx.user.role,
            )
        except CommandError as exc:
            details = getattr(exc, "details", None)
            if isinstance(details, dict) and details:
                detail_str = ", ".join(f"{k}={v}" for k, v in details.items())
                raise ToolExecutionError(f"{exc.message} ({detail_str})") from exc
            raise ToolExecutionError(exc.message) from exc

        # Invalidate label cache for affected IRIs
        try:
            self._svc.label_service.invalidate(event_result.affected_iris)
        except Exception:
            logger.warning("MCP label cache invalidation failed", exc_info=True)

        # Enqueue background validation (non-blocking)
        if self._svc.validation_queue is not None:
            try:
                await self._svc.validation_queue.enqueue(
                    event_iri=str(event_result.event_iri),
                    timestamp=event_result.timestamp,
                )
            except Exception:
                logger.warning("MCP validation enqueue failed", exc_info=True)

        # Fire-and-forget webhooks
        if self._svc.webhook_service is not None:
            try:
                for cmd in commands:
                    ev_type = _COMMAND_EVENT_MAP.get(cmd.command)
                    if ev_type:
                        await self._svc.webhook_service.dispatch(
                            ev_type,
                            {
                                "event_iri": str(event_result.event_iri),
                                "command": cmd.command,
                                "timestamp": event_result.timestamp,
                            },
                        )
            except Exception:
                logger.warning("MCP webhook dispatch failed", exc_info=True)

        return primary_iris, str(event_result.event_iri), event_result.timestamp

    async def create_object(
        self, args: dict[str, Any], ctx: MCPAuthContext
    ) -> dict[str, Any]:
        ctx.require_role("owner", "member")
        ctx.require_scope("commands:execute")

        type_str = _require_str(args, "type")
        properties = args.get("properties") or {}
        if not isinstance(properties, dict):
            raise InvalidToolParamsError("properties must be an object")
        slug = args.get("slug")
        if slug is not None and not isinstance(slug, str):
            raise InvalidToolParamsError("slug must be a string")
        iri = args.get("iri")
        if iri is not None:
            iri = _validate_iri_arg(str(iri).strip(), "iri")
        body = args.get("body")
        if body is not None and not isinstance(body, str):
            raise InvalidToolParamsError("body must be a string")

        create_cmd = ObjectCreateCommand(
            command="object.create",
            params=ObjectCreateParams(
                type=type_str,
                iri=iri,
                slug=slug,
                properties=properties,
            ),
        )

        # Commit object creation first so we know its minted IRI for body.set
        # or dispatch both in sequence if iri was minted. Actually dispatching
        # object.create gives us primary_iri without committing yet!
        batch_types: dict[str, list[str] | str] = {}
        try:
            create_op = await dispatch(
                create_cmd,
                self._svc.base_namespace,
                client=self._svc.triplestore_client,
                shapes_service=self._svc.shapes_service,
                batch_types=batch_types,
            )
            created_iri = create_op.affected_iris[0]
            operations = [create_op]
            cmds: list[Any] = [create_cmd]
            if body is not None:
                body_cmd = BodySetCommand(
                    command="body.set",
                    params=BodySetParams(iri=created_iri, body=body),
                )
                body_op = await dispatch(
                    body_cmd,
                    self._svc.base_namespace,
                    client=self._svc.triplestore_client,
                    pending_operations=operations,
                )
                operations.append(body_op)
                cmds.append(body_cmd)

            event_store = EventStore(self._svc.triplestore_client)
            user_iri = URIRef(f"urn:sempkm:user:{ctx.user.id}")
            event_result = await event_store.commit(
                operations,
                performed_by=user_iri,
                performed_by_role=ctx.user.role,
            )
        except CommandError as exc:
            raise ToolExecutionError(exc.message) from exc

        try:
            self._svc.label_service.invalidate(event_result.affected_iris)
        except Exception:
            pass
        if self._svc.validation_queue is not None:
            try:
                await self._svc.validation_queue.enqueue(
                    event_iri=str(event_result.event_iri),
                    timestamp=event_result.timestamp,
                )
            except Exception:
                pass
        if self._svc.webhook_service is not None:
            try:
                for cmd in cmds:
                    ev_type = _COMMAND_EVENT_MAP.get(cmd.command)
                    if ev_type:
                        await self._svc.webhook_service.dispatch(
                            ev_type,
                            {
                                "event_iri": str(event_result.event_iri),
                                "command": cmd.command,
                                "timestamp": event_result.timestamp,
                            },
                        )
            except Exception:
                pass

        result: dict[str, Any] = {
            "iri": created_iri,
            "type": type_str,
            "event_iri": str(event_result.event_iri),
            "timestamp": event_result.timestamp,
        }
        if body is not None:
            result["body_hash"] = compute_body_hash(body)
        return result

    async def patch_object(
        self, args: dict[str, Any], ctx: MCPAuthContext
    ) -> dict[str, Any]:
        ctx.require_role("owner", "member")
        ctx.require_scope("commands:execute")

        iri = _validate_iri_arg(_require_str(args, "iri"))
        properties = args.get("properties")
        if not isinstance(properties, dict) or not properties:
            raise InvalidToolParamsError("properties must be a non-empty object")

        cmd = ObjectPatchCommand(
            command="object.patch",
            params=ObjectPatchParams(iri=iri, properties=properties),
        )
        _, event_iri, timestamp = await self._commit_commands([cmd], ctx)
        return {
            "iri": iri,
            "patched_predicates": list(properties.keys()),
            "event_iri": event_iri,
            "timestamp": timestamp,
        }

    async def set_body(
        self, args: dict[str, Any], ctx: MCPAuthContext
    ) -> dict[str, Any]:
        ctx.require_role("owner", "member")
        ctx.require_scope("commands:execute")

        iri = _validate_iri_arg(_require_str(args, "iri"))
        body = args.get("body")
        if not isinstance(body, str):
            raise InvalidToolParamsError("body must be a string")
        predicate = args.get("predicate")
        if predicate is not None:
            if not isinstance(predicate, str) or not predicate.strip():
                raise InvalidToolParamsError("predicate must be a non-empty string")
            predicate = _validate_iri_arg(predicate.strip(), "predicate")

        expected_hash = args.get("expected_hash")
        if expected_hash is not None and not isinstance(expected_hash, str):
            raise InvalidToolParamsError("expected_hash must be a string")

        cmd = BodySetCommand(
            command="body.set",
            params=BodySetParams(
                iri=iri,
                body=body,
                predicate=predicate,
                expected_hash=expected_hash,
            ),
        )
        _, event_iri, timestamp = await self._commit_commands([cmd], ctx)
        return {
            "iri": iri,
            "predicate": predicate or _SEMPKM_BODY,
            "body_hash": compute_body_hash(body),
            "event_iri": event_iri,
            "timestamp": timestamp,
        }

    async def create_edge(
        self, args: dict[str, Any], ctx: MCPAuthContext
    ) -> dict[str, Any]:
        ctx.require_role("owner", "member")
        ctx.require_scope("commands:execute")

        source = _validate_iri_arg(_require_str(args, "source"), "source")
        target = _validate_iri_arg(_require_str(args, "target"), "target")
        predicate = _require_str(args, "predicate")
        properties = args.get("properties") or {}
        if not isinstance(properties, dict):
            raise InvalidToolParamsError("properties must be an object")

        cmd = EdgeCreateCommand(
            command="edge.create",
            params=EdgeCreateParams(
                source=source,
                target=target,
                predicate=predicate,
                properties=properties,
            ),
        )
        primary_iris, event_iri, timestamp = await self._commit_commands([cmd], ctx)
        return {
            "edge_iri": primary_iris[0],
            "source": source,
            "target": target,
            "predicate": str(_resolve_predicate(predicate)),
            "event_iri": event_iri,
            "timestamp": timestamp,
        }

    # ------------------------------------------------------------------
    # Validation / Lint Tools
    # ------------------------------------------------------------------

    async def get_lint_results(
        self, args: dict[str, Any], ctx: MCPAuthContext
    ) -> dict[str, Any]:
        ctx.require_scope("sparql:read", "objects:read")

        suppressed_rules: set[str] | None = None
        dismissed_pairs: set[tuple[str, str]] | None = None
        if self._svc.lint_filter_service is not None:
            try:
                suppressed_rules, dismissed_pairs = (
                    await self._svc.lint_filter_service.get_user_filters(ctx.user.id)
                )
            except Exception:
                logger.warning("MCP get_lint_results: filter lookup failed", exc_info=True)

        object_iri = args.get("object_iri")
        if object_iri is not None:
            object_iri = _validate_iri_arg(_require_str(args, "object_iri"), "object_iri")
            status = await self._svc.lint_service.get_status()
            items = await self._svc.lint_service.get_results_for_object(
                object_iri,
                suppressed_rules=suppressed_rules or None,
                dismissed_pairs=dismissed_pairs or None,
            )
            return {
                "object_iri": object_iri,
                "status": status.model_dump(mode="json"),
                "results": items,
                "total": len(items),
            }

        severity = args.get("severity")
        if severity is not None and severity not in ("Violation", "Warning", "Info"):
            raise InvalidToolParamsError("severity must be 'Violation', 'Warning', or 'Info'")
        object_type = args.get("object_type")
        if object_type is not None:
            object_type = _validate_iri_arg(_require_str(args, "object_type"), "object_type")
        search = args.get("search")
        detail = bool(args.get("detail", False))
        try:
            page = max(1, int(args.get("page", 1)))
            per_page = max(1, min(200, int(args.get("per_page", 50))))
        except (TypeError, ValueError) as exc:
            raise InvalidToolParamsError("page and per_page must be integers") from exc

        resp = await self._svc.lint_service.get_results(
            page=page,
            per_page=per_page,
            severity=severity,
            object_type=object_type,
            detail=detail,
            search=search,
            suppressed_rules=suppressed_rules or None,
            dismissed_pairs=dismissed_pairs or None,
        )
        return resp.model_dump(mode="json")

    async def trigger_validation(
        self, args: dict[str, Any], ctx: MCPAuthContext
    ) -> dict[str, Any]:
        ctx.require_role("owner", "member")
        ctx.require_scope("commands:execute")

        wait = bool(args.get("wait", True))
        event_iri = f"urn:sempkm:event:manual-validation-{uuid.uuid4()}"
        timestamp = datetime.now(timezone.utc).isoformat()

        if not wait:
            if self._svc.validation_queue is None:
                raise ToolExecutionError("Async validation queue is not available")
            await self._svc.validation_queue.enqueue(
                event_iri=event_iri,
                timestamp=timestamp,
                trigger_source="manual",
            )
            return {
                "status": "queued",
                "event_iri": event_iri,
                "timestamp": timestamp,
            }

        report = await self._svc.validation_service.validate(
            event_iri=event_iri,
            timestamp=timestamp,
            trigger_source="manual",
        )
        summary = report.summary()

        if self._svc.validation_queue is not None:
            self._svc.validation_queue._latest_report = summary

        if self._svc.lint_broadcast is not None:
            try:
                await self._svc.lint_broadcast.publish(
                    SSEEvent(
                        event="validation_complete",
                        data={
                            "run_id": summary.report_iri or "",
                            "conforms": summary.conforms,
                            "violation_count": summary.violation_count,
                            "warning_count": summary.warning_count,
                            "info_count": summary.info_count,
                            "timestamp": summary.timestamp,
                            "trigger_source": "manual",
                        },
                    )
                )
            except Exception:
                logger.warning("MCP trigger_validation: SSE broadcast failed", exc_info=True)

        return {
            "status": "completed",
            "conforms": summary.conforms,
            "violation_count": summary.violation_count,
            "warning_count": summary.warning_count,
            "info_count": summary.info_count,
            "report_iri": summary.report_iri,
            "event_iri": summary.event_iri,
            "timestamp": summary.timestamp,
        }

    # ------------------------------------------------------------------
    # MCP Resources
    # ------------------------------------------------------------------

    async def read_resource(self, uri: str, ctx: MCPAuthContext) -> dict[str, Any]:
        """Resolve an MCP resource URI (sempkm://...)."""
        if uri == "sempkm://types":
            return await self.list_types({}, ctx)
        if uri == "sempkm://lint/status":
            ctx.require_scope("sparql:read", "objects:read")
            status = await self._svc.lint_service.get_status()
            return status.model_dump(mode="json")
        if uri.startswith("sempkm://object/"):
            object_iri = uri[len("sempkm://object/"):]
            return await self.get_object({"iri": object_iri}, ctx)
        if uri.startswith("sempkm://shape/"):
            type_iri = uri[len("sempkm://shape/"):]
            return await self.get_type_shape({"type_iri": type_iri}, ctx)
        raise ToolExecutionError(f"Unknown resource URI: {uri}")
