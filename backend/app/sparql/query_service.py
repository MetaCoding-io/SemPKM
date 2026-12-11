"""RDF-backed service for saved SPARQL queries, history, sharing, and promoted views.

All data stored in the triplestore under urn:sempkm:queries named graph.
Replaces the previous SQLAlchemy-backed models (SavedSparqlQuery,
SharedQueryAccess, PromotedQueryView, SparqlQueryHistory).

Resource IRI patterns:
  - Saved queries:   urn:sempkm:query:{uuid}
  - Query history:   urn:sempkm:query-exec:{uuid}
  - Promoted views:  urn:sempkm:query-view:{uuid}
  - Model queries:   urn:sempkm:model:{modelId}:query:{slug}
"""

import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.sparql.builder import safe_iri
from app.triplestore.client import TriplestoreClient
from app.rdf.namespaces import QUERIES_GRAPH

logger = logging.getLogger(__name__)

# Named graph for all query data

# Vocabulary IRIs
VOCAB = "urn:sempkm:vocab:"
RDF_TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
RDFS_LABEL = "http://www.w3.org/2000/01/rdf-schema#label"
DCTERMS_DESCRIPTION = "http://purl.org/dc/terms/description"
DCTERMS_CREATED = "http://purl.org/dc/terms/created"
DCTERMS_MODIFIED = "http://purl.org/dc/terms/modified"
PROV_STARTED = "http://www.w3.org/ns/prov#startedAtTime"
XSD_DATETIME = "http://www.w3.org/2001/XMLSchema#dateTime"

TYPE_SAVED_QUERY = VOCAB + "SavedQuery"
TYPE_QUERY_EXEC = VOCAB + "QueryExecution"
TYPE_PROMOTED_VIEW = VOCAB + "PromotedView"

PRED_OWNER = VOCAB + "owner"
PRED_QUERY_TEXT = VOCAB + "queryText"
PRED_SHARED_WITH = VOCAB + "sharedWith"
PRED_FROM_QUERY = VOCAB + "fromQuery"
PRED_RENDERER_TYPE = VOCAB + "rendererType"
PRED_TYPE_FILTER = VOCAB + "typeFilter"
PRED_SCOPE_QUERY = VOCAB + "scopeQueryId"
PRED_EXECUTED_BY = "http://www.w3.org/ns/prov#wasAssociatedWith"  # was VOCAB + "executedBy"
PRED_SOURCE = VOCAB + "source"
PRED_PARAMETER = VOCAB + "parameter"

_PARAM_NAME_RE = re.compile(r"^[A-Za-z_]\w*$")

MAX_HISTORY_ENTRIES = 100
VALID_RENDERERS = {"table", "card", "graph", "graph-3d"}


def _user_iri(user_id: uuid.UUID) -> str:
    return f"urn:sempkm:user:{user_id}"


def _query_iri(query_id: uuid.UUID | str) -> str:
    return f"urn:sempkm:query:{query_id}"


def _exec_iri() -> str:
    return f"urn:sempkm:query-exec:{uuid.uuid4()}"


def _view_iri(view_id: uuid.UUID | str | None = None) -> str:
    return f"urn:sempkm:query-view:{view_id or uuid.uuid4()}"


def _esc(value: str) -> str:
    """Escape a string for safe SPARQL literal inclusion."""
    return (
        value
        .replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dt(val: str) -> str:
    """Build an xsd:dateTime typed literal."""
    return f"'{val}'^^<{XSD_DATETIME}>"


def _lit(val: str) -> str:
    """Build a SPARQL string literal (single-quoted, escaped)."""
    return f"'{_esc(val)}'"


def _graph(body: str) -> str:
    """Wrap triples in a GRAPH clause."""
    return f"GRAPH <{QUERIES_GRAPH}> {{\n{body}\n}}"


@dataclass
class SavedQueryData:
    id: str
    name: str
    description: str | None
    query_text: str
    created_at: str
    updated_at: str
    owner_id: str | None = None
    source: str | None = None
    readonly: bool = False
    parameters: list[str] = field(default_factory=list)


@dataclass
class SharedQueryData:
    id: str
    name: str
    description: str | None
    query_text: str
    created_at: str
    updated_at: str
    owner_name: str
    is_updated: bool


@dataclass
class QueryHistoryData:
    id: str
    query_text: str
    executed_at: str


@dataclass
class PromotedViewData:
    id: str
    query_id: str
    display_label: str
    renderer_type: str
    query_text: str = ""
    type_filter: str = ""
    scope_query_id: str = ""
    parameters: list[str] = field(default_factory=list)


def normalize_parameters(parameters: list[str] | None) -> list[str]:
    """Validate and deduplicate SPARQL query parameter names."""
    if not parameters:
        return []
    seen: set[str] = set()
    normalized: list[str] = []
    for raw in parameters:
        name = str(raw).strip()
        if name.startswith("?"):
            name = name[1:]
        if not name or not _PARAM_NAME_RE.match(name):
            raise ValueError(f"Invalid SPARQL parameter name: {raw!r}")
        if name not in seen:
            seen.add(name)
            normalized.append(name)
    return normalized


def _find_outer_where_open_brace(query_text: str) -> int:
    """Locate the index of '{' opening the outer WHERE clause in a SPARQL query.

    Skips comments (#...), quoted strings ('...', \"...\", '''...''', \"\"\"...\"\"\"),
    angle-bracket IRIs (<...>), and braces inside CONSTRUCT templates.
    Returns -1 if no outer WHERE { ... } is found.
    """
    n = len(query_text)
    i = 0
    depth = 0
    while i < n:
        ch = query_text[i]
        # Line comment
        if ch == "#":
            nl = query_text.find("\n", i)
            i = n if nl == -1 else nl + 1
            continue
        # Triple-quoted strings
        if query_text[i : i + 3] in ("'''", '"""'):
            quote = query_text[i : i + 3]
            i += 3
            while i < n:
                if query_text[i] == "\\":
                    i += 2
                    continue
                if query_text[i : i + 3] == quote:
                    i += 3
                    break
                i += 1
            continue
        # Single-quoted / double-quoted strings
        if ch in ("'", '"'):
            quote = ch
            i += 1
            while i < n:
                if query_text[i] == "\\":
                    i += 2
                    continue
                if query_text[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        # Angle-bracket IRI (only when not whitespace/operator — safe to scan to > or newline)
        if ch == "<":
            j = i + 1
            while j < n and query_text[j] not in (">", "\n", "\r", " ", "\t"):
                j += 1
            if j < n and query_text[j] == ">":
                i = j + 1
                continue
        if ch == "{":
            depth += 1
            i += 1
            continue
        if ch == "}":
            if depth > 0:
                depth -= 1
            i += 1
            continue
        # Check for WHERE keyword at depth 0
        if depth == 0 and (ch == "W" or ch == "w"):
            prev_ok = i == 0 or not (query_text[i - 1].isalnum() or query_text[i - 1] == "_")
            if prev_ok and query_text[i : i + 5].upper() == "WHERE":
                after = i + 5
                if after == n or not (query_text[after].isalnum() or query_text[after] == "_"):
                    # Skip whitespace and comments until '{'
                    k = after
                    while k < n:
                        if query_text[k].isspace():
                            k += 1
                        elif query_text[k] == "#":
                            nl = query_text.find("\n", k)
                            k = n if nl == -1 else nl + 1
                        else:
                            break
                    if k < n and query_text[k] == "{":
                        return k
        i += 1
    return -1


def substitute_bindings(query_text: str, bindings: dict[str, str]) -> str:
    """Inject VALUES ?var { <iri> } clauses inside the outer WHERE { ... } block.

    Validates every variable name against ^[A-Za-z_]\\w*$ and every bound IRI
    via safe_iri(). Variables not referenced in ``query_text`` are skipped.
    Raises ValueError on invalid parameter names, malformed IRIs, or queries
    without an outer WHERE { ... } block.
    """
    if not bindings:
        return query_text

    validated: list[tuple[str, str]] = []
    for var_name, iri in bindings.items():
        if not var_name or not _PARAM_NAME_RE.match(var_name):
            raise ValueError(f"Invalid SPARQL parameter name: {var_name!r}")
        safe = safe_iri(iri)
        if re.search(rf"\?{re.escape(var_name)}\b", query_text):
            validated.append((var_name, safe))

    if not validated:
        return query_text

    brace_idx = _find_outer_where_open_brace(query_text)
    if brace_idx == -1:
        raise ValueError("Could not find outer WHERE { ... } block in SPARQL query")

    values_clause = "\n  ".join(
        f"VALUES ?{var_name} {{ {safe} }}" for var_name, safe in validated
    )
    return (
        query_text[: brace_idx + 1]
        + "\n  "
        + values_clause
        + query_text[brace_idx + 1 :]
    )


def inject_lens_scope(
    query_text: str,
    lens_iri: str,
    subject_var: str = "s",
) -> str:
    """Inject dcterms:isPartOf* descendant scoping for ?<subject_var> against <lens_iri>."""
    if not lens_iri:
        return query_text
    clean_var = subject_var.lstrip("?") if isinstance(subject_var, str) else ""
    if not clean_var or not _PARAM_NAME_RE.match(clean_var):
        raise ValueError(f"Invalid SPARQL subject variable name: {subject_var!r}")
    safe = safe_iri(lens_iri)
    brace_idx = _find_outer_where_open_brace(query_text)
    if brace_idx == -1:
        raise ValueError("Could not find outer WHERE { ... } block in SPARQL query")
    triple = f"?{clean_var} <http://purl.org/dc/terms/isPartOf>* {safe} ."
    return (
        query_text[: brace_idx + 1]
        + "\n  "
        + triple
        + query_text[brace_idx + 1 :]
    )


class QueryService:
    """RDF-backed service for SPARQL query management."""

    def __init__(self, client: TriplestoreClient) -> None:
        self._client = client

    # ---------- Saved queries CRUD ----------

    async def save_query(
        self,
        user_id: uuid.UUID,
        name: str,
        query_text: str,
        description: str | None = None,
        query_id: uuid.UUID | None = None,
        parameters: list[str] | None = None,
    ) -> SavedQueryData:
        qid = query_id or uuid.uuid4()
        iri = _query_iri(qid)
        user = _user_iri(user_id)
        now = _now_iso()
        norm_params = normalize_parameters(parameters)

        triples = [
            f"<{iri}> a <{TYPE_SAVED_QUERY}> .",
            f"<{iri}> <{PRED_OWNER}> <{user}> .",
            f"<{iri}> <{RDFS_LABEL}> {_lit(name)} .",
            f"<{iri}> <{PRED_QUERY_TEXT}> {_lit(query_text)} .",
            f"<{iri}> <{DCTERMS_CREATED}> {_dt(now)} .",
            f"<{iri}> <{DCTERMS_MODIFIED}> {_dt(now)} .",
        ]
        if description:
            triples.append(f"<{iri}> <{DCTERMS_DESCRIPTION}> {_lit(description)} .")
        for p in norm_params:
            triples.append(f"<{iri}> <{PRED_PARAMETER}> {_lit(p)} .")

        body = "\n  ".join(triples)
        sparql = f"INSERT DATA {{\n  {_graph(body)}\n}}"
        await self._client.update(sparql)
        logger.info("Saved query %s for user %s", iri, user_id)

        return SavedQueryData(
            id=str(qid), name=name, description=description,
            query_text=query_text, created_at=now, updated_at=now,
            owner_id=str(user_id),
            parameters=norm_params,
        )

    async def get_query(
        self, query_id: uuid.UUID, user_id: uuid.UUID | None = None
    ) -> SavedQueryData | None:
        iri = _query_iri(query_id)
        owner_filter = ""
        if user_id:
            owner_filter = f"  <{iri}> <{PRED_OWNER}> <{_user_iri(user_id)}> .\n"

        sparql = (
            "SELECT ?name ?desc ?text ?created ?modified ?owner ?source ?param WHERE {\n"
            f"  {_graph(f'<{iri}> a <{TYPE_SAVED_QUERY}> .' + chr(10) + owner_filter + chr(10).join([
                f'  <{iri}> <{RDFS_LABEL}> ?name .',
                f'  <{iri}> <{PRED_QUERY_TEXT}> ?text .',
                f'  OPTIONAL {{ <{iri}> <{DCTERMS_DESCRIPTION}> ?desc }}',
                f'  OPTIONAL {{ <{iri}> <{DCTERMS_CREATED}> ?created }}',
                f'  OPTIONAL {{ <{iri}> <{DCTERMS_MODIFIED}> ?modified }}',
                f'  OPTIONAL {{ <{iri}> <{PRED_OWNER}> ?owner }}',
                f'  OPTIONAL {{ <{iri}> <{PRED_SOURCE}> ?source }}',
                f'  OPTIONAL {{ <{iri}> <{PRED_PARAMETER}> ?param }}',
            ]))}\n"
            "}"
        )
        result = await self._client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        if not bindings:
            return None

        b = bindings[0]
        source = b.get("source", {}).get("value")
        params: list[str] = []
        for row in bindings:
            p_val = row.get("param", {}).get("value")
            if p_val and p_val not in params:
                params.append(p_val)
        return SavedQueryData(
            id=str(query_id),
            name=b["name"]["value"],
            description=b.get("desc", {}).get("value"),
            query_text=b["text"]["value"],
            created_at=b.get("created", {}).get("value", ""),
            updated_at=b.get("modified", {}).get("value", ""),
            owner_id=_extract_user_uuid(b.get("owner", {}).get("value", "")),
            source=source,
            readonly=source is not None,
            parameters=params,
        )

    async def list_user_queries(self, user_id: uuid.UUID) -> list[SavedQueryData]:
        user = _user_iri(user_id)
        sparql = (
            "SELECT ?query ?name ?desc ?text ?created ?modified ?param WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    ?query a <{TYPE_SAVED_QUERY}> .\n"
            f"    ?query <{PRED_OWNER}> <{user}> .\n"
            f"    ?query <{RDFS_LABEL}> ?name .\n"
            f"    ?query <{PRED_QUERY_TEXT}> ?text .\n"
            f"    OPTIONAL {{ ?query <{DCTERMS_DESCRIPTION}> ?desc }}\n"
            f"    OPTIONAL {{ ?query <{DCTERMS_CREATED}> ?created }}\n"
            f"    OPTIONAL {{ ?query <{DCTERMS_MODIFIED}> ?modified }}\n"
            f"    OPTIONAL {{ ?query <{PRED_PARAMETER}> ?param }}\n"
            f"    FILTER NOT EXISTS {{ ?query <{PRED_SOURCE}> ?src }}\n"
            "  }\n"
            "}\n"
            "ORDER BY DESC(?created)"
        )
        result = await self._client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        grouped: dict[str, SavedQueryData] = {}
        for b in bindings:
            qid = _extract_query_uuid(b["query"]["value"])
            if qid not in grouped:
                grouped[qid] = SavedQueryData(
                    id=qid,
                    name=b["name"]["value"],
                    description=b.get("desc", {}).get("value"),
                    query_text=b["text"]["value"],
                    created_at=b.get("created", {}).get("value", ""),
                    updated_at=b.get("modified", {}).get("value", ""),
                    owner_id=str(user_id),
                    parameters=[],
                )
            p_val = b.get("param", {}).get("value")
            if p_val and p_val not in grouped[qid].parameters:
                grouped[qid].parameters.append(p_val)
        return list(grouped.values())

    async def update_query(
        self,
        query_id: uuid.UUID,
        user_id: uuid.UUID,
        name: str | None = None,
        description: str | None = None,
        query_text: str | None = None,
        parameters: list[str] | None = None,
    ) -> SavedQueryData | None:
        current = await self.get_query(query_id, user_id)
        if current is None or current.readonly:
            return None

        iri = _query_iri(query_id)
        now = _now_iso()

        # Build per-field DELETE WHERE + INSERT DATA
        # Simplest approach: delete all mutable triples and reinsert
        new_name = name if name is not None else current.name
        new_desc = description if description is not None else current.description
        new_text = query_text if query_text is not None else current.query_text
        new_params = (
            normalize_parameters(parameters)
            if parameters is not None
            else list(current.parameters)
        )

        # Delete old mutable values
        del_sparql = (
            "DELETE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    <{iri}> <{RDFS_LABEL}> ?n .\n"
            f"    <{iri}> <{DCTERMS_DESCRIPTION}> ?d .\n"
            f"    <{iri}> <{PRED_QUERY_TEXT}> ?t .\n"
            f"    <{iri}> <{DCTERMS_MODIFIED}> ?m .\n"
            f"    <{iri}> <{PRED_PARAMETER}> ?p .\n"
            "  }\n"
            "} WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    OPTIONAL {{ <{iri}> <{RDFS_LABEL}> ?n }}\n"
            f"    OPTIONAL {{ <{iri}> <{DCTERMS_DESCRIPTION}> ?d }}\n"
            f"    OPTIONAL {{ <{iri}> <{PRED_QUERY_TEXT}> ?t }}\n"
            f"    OPTIONAL {{ <{iri}> <{DCTERMS_MODIFIED}> ?m }}\n"
            f"    OPTIONAL {{ <{iri}> <{PRED_PARAMETER}> ?p }}\n"
            "  }\n"
            "}"
        )
        await self._client.update(del_sparql)

        # Insert new values
        ins_triples = [
            f"<{iri}> <{RDFS_LABEL}> {_lit(new_name)} .",
            f"<{iri}> <{PRED_QUERY_TEXT}> {_lit(new_text)} .",
            f"<{iri}> <{DCTERMS_MODIFIED}> {_dt(now)} .",
        ]
        if new_desc:
            ins_triples.append(f"<{iri}> <{DCTERMS_DESCRIPTION}> {_lit(new_desc)} .")
        for p in new_params:
            ins_triples.append(f"<{iri}> <{PRED_PARAMETER}> {_lit(p)} .")

        body = "\n    ".join(ins_triples)
        ins_sparql = f"INSERT DATA {{\n  GRAPH <{QUERIES_GRAPH}> {{\n    {body}\n  }}\n}}"
        await self._client.update(ins_sparql)

        return await self.get_query(query_id, user_id)

    async def delete_query(self, query_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        current = await self.get_query(query_id, user_id)
        if current is None or current.readonly:
            return False

        iri = _query_iri(query_id)
        # Delete query + any promoted views referencing it
        sparql = (
            "DELETE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    <{iri}> ?p ?o .\n"
            "    ?view ?vp ?vo .\n"
            "  }\n"
            "} WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    <{iri}> ?p ?o .\n"
            f"    OPTIONAL {{\n"
            f"      ?view a <{TYPE_PROMOTED_VIEW}> .\n"
            f"      ?view <{PRED_FROM_QUERY}> <{iri}> .\n"
            "      ?view ?vp ?vo .\n"
            "    }\n"
            "  }\n"
            "}"
        )
        await self._client.update(sparql)
        logger.info("Deleted query %s for user %s", iri, user_id)
        return True

    # ---------- Sharing ----------

    async def get_shares(self, query_id: uuid.UUID, user_id: uuid.UUID) -> list[str]:
        current = await self.get_query(query_id, user_id)
        if current is None:
            raise ValueError("Query not found")

        iri = _query_iri(query_id)
        sparql = (
            "SELECT ?shared WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    <{iri}> <{PRED_SHARED_WITH}> ?shared .\n"
            "  }\n"
            "}"
        )
        result = await self._client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        return [_extract_user_uuid(b["shared"]["value"]) for b in bindings]

    async def update_shares(
        self, query_id: uuid.UUID, user_id: uuid.UUID, target_user_ids: list[uuid.UUID]
    ) -> None:
        current = await self.get_query(query_id, user_id)
        if current is None:
            raise ValueError("Query not found")

        iri = _query_iri(query_id)
        targets = [uid for uid in target_user_ids if uid != user_id]

        # Delete all existing shares
        del_sparql = (
            "DELETE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{ <{iri}> <{PRED_SHARED_WITH}> ?u . }}\n"
            "} WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{ <{iri}> <{PRED_SHARED_WITH}> ?u . }}\n"
            "}"
        )
        await self._client.update(del_sparql)

        if targets:
            share_triples = "\n    ".join(
                f"<{iri}> <{PRED_SHARED_WITH}> <{_user_iri(uid)}> ."
                for uid in targets
            )
            ins_sparql = f"INSERT DATA {{\n  GRAPH <{QUERIES_GRAPH}> {{\n    {share_triples}\n  }}\n}}"
            await self._client.update(ins_sparql)

    async def list_shared_with_me(
        self, user_id: uuid.UUID, user_display_names: dict[str, str] | None = None
    ) -> list[SharedQueryData]:
        user = _user_iri(user_id)
        sparql = (
            "SELECT ?query ?name ?desc ?text ?created ?modified ?owner WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    ?query a <{TYPE_SAVED_QUERY}> .\n"
            f"    ?query <{PRED_SHARED_WITH}> <{user}> .\n"
            f"    ?query <{RDFS_LABEL}> ?name .\n"
            f"    ?query <{PRED_QUERY_TEXT}> ?text .\n"
            f"    ?query <{PRED_OWNER}> ?owner .\n"
            f"    OPTIONAL {{ ?query <{DCTERMS_DESCRIPTION}> ?desc }}\n"
            f"    OPTIONAL {{ ?query <{DCTERMS_CREATED}> ?created }}\n"
            f"    OPTIONAL {{ ?query <{DCTERMS_MODIFIED}> ?modified }}\n"
            "  }\n"
            "}\n"
            "ORDER BY DESC(?modified)"
        )
        result = await self._client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        names = user_display_names or {}
        queries = []
        for b in bindings:
            owner_uuid = _extract_user_uuid(b.get("owner", {}).get("value", ""))
            queries.append(SharedQueryData(
                id=_extract_query_uuid(b["query"]["value"]),
                name=b["name"]["value"],
                description=b.get("desc", {}).get("value"),
                query_text=b["text"]["value"],
                created_at=b.get("created", {}).get("value", ""),
                updated_at=b.get("modified", {}).get("value", ""),
                owner_name=names.get(owner_uuid, owner_uuid or "Unknown"),
                is_updated=True,  # simplified — always mark as updated for shared
            ))
        return queries

    async def mark_viewed(self, query_id: uuid.UUID, user_id: uuid.UUID) -> None:
        # No-op for now — the is_updated logic was fragile in SQL too.
        # Will revisit with proper RDF reification if needed.
        pass

    async def fork_query(
        self, query_id: uuid.UUID, user_id: uuid.UUID
    ) -> SavedQueryData | None:
        source = await self.get_query(query_id)
        if source is None:
            return None
        return await self.save_query(
            user_id=user_id,
            name=f"Copy of {source.name}",
            query_text=source.query_text,
            description=source.description,
            parameters=source.parameters,
        )

    # ---------- Query history ----------

    async def save_history(self, user_id: uuid.UUID, query_text: str) -> None:
        stripped = query_text.strip()
        user = _user_iri(user_id)

        # Check most recent for dedup
        recent_sparql = (
            "SELECT ?exec ?text ?time WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    ?exec a <{TYPE_QUERY_EXEC}> .\n"
            f"    ?exec <{PRED_EXECUTED_BY}> <{user}> .\n"
            f"    ?exec <{PRED_QUERY_TEXT}> ?text .\n"
            f"    ?exec <{PROV_STARTED}> ?time .\n"
            "  }\n"
            "}\n"
            "ORDER BY DESC(?time)\n"
            "LIMIT 1"
        )
        result = await self._client.query(recent_sparql)
        bindings = result.get("results", {}).get("bindings", [])

        if bindings and bindings[0]["text"]["value"].strip() == stripped:
            # Update timestamp on existing
            exec_iri = bindings[0]["exec"]["value"]
            old_time = bindings[0]["time"]["value"]
            now = _now_iso()
            upd = (
                "DELETE {\n"
                f"  GRAPH <{QUERIES_GRAPH}> {{ <{exec_iri}> <{PROV_STARTED}> {_dt(old_time)} . }}\n"
                "} INSERT {\n"
                f"  GRAPH <{QUERIES_GRAPH}> {{ <{exec_iri}> <{PROV_STARTED}> {_dt(now)} . }}\n"
                "} WHERE {\n"
                f"  GRAPH <{QUERIES_GRAPH}> {{ <{exec_iri}> <{PROV_STARTED}> {_dt(old_time)} . }}\n"
                "}"
            )
            await self._client.update(upd)
            return

        # Insert new entry
        exec_iri = _exec_iri()
        now = _now_iso()
        triples = "\n    ".join([
            f"<{exec_iri}> a <{TYPE_QUERY_EXEC}> .",
            f"<{exec_iri}> <{PRED_EXECUTED_BY}> <{user}> .",
            f"<{exec_iri}> <{PRED_QUERY_TEXT}> {_lit(stripped)} .",
            f"<{exec_iri}> <{PROV_STARTED}> {_dt(now)} .",
        ])
        ins = f"INSERT DATA {{\n  GRAPH <{QUERIES_GRAPH}> {{\n    {triples}\n  }}\n}}"
        await self._client.update(ins)
        await self._prune_history(user_id)

    async def get_history(self, user_id: uuid.UUID, limit: int = 100) -> list[QueryHistoryData]:
        user = _user_iri(user_id)
        sparql = (
            "SELECT ?exec ?text ?time WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    ?exec a <{TYPE_QUERY_EXEC}> .\n"
            f"    ?exec <{PRED_EXECUTED_BY}> <{user}> .\n"
            f"    ?exec <{PRED_QUERY_TEXT}> ?text .\n"
            f"    ?exec <{PROV_STARTED}> ?time .\n"
            "  }\n"
            "}\n"
            f"ORDER BY DESC(?time)\nLIMIT {limit}"
        )
        result = await self._client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        return [
            QueryHistoryData(
                id=_extract_exec_uuid(b["exec"]["value"]),
                query_text=b["text"]["value"],
                executed_at=b["time"]["value"],
            )
            for b in bindings
        ]

    async def clear_history(self, user_id: uuid.UUID) -> None:
        user = _user_iri(user_id)
        sparql = (
            "DELETE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{ ?exec ?p ?o . }}\n"
            "} WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    ?exec a <{TYPE_QUERY_EXEC}> .\n"
            f"    ?exec <{PRED_EXECUTED_BY}> <{user}> .\n"
            "    ?exec ?p ?o .\n"
            "  }\n"
            "}"
        )
        await self._client.update(sparql)

    async def _prune_history(self, user_id: uuid.UUID) -> None:
        user = _user_iri(user_id)
        count_sparql = (
            "SELECT (COUNT(?exec) AS ?total) WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    ?exec a <{TYPE_QUERY_EXEC}> .\n"
            f"    ?exec <{PRED_EXECUTED_BY}> <{user}> .\n"
            "  }\n"
            "}"
        )
        result = await self._client.query(count_sparql)
        total = int(result["results"]["bindings"][0]["total"]["value"])
        if total <= MAX_HISTORY_ENTRIES:
            return

        cutoff_sparql = (
            "SELECT ?time WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    ?exec a <{TYPE_QUERY_EXEC}> .\n"
            f"    ?exec <{PRED_EXECUTED_BY}> <{user}> .\n"
            f"    ?exec <{PROV_STARTED}> ?time .\n"
            "  }\n"
            "}\n"
            f"ORDER BY DESC(?time)\nOFFSET {MAX_HISTORY_ENTRIES}\nLIMIT 1"
        )
        cutoff_result = await self._client.query(cutoff_sparql)
        cutoff_bindings = cutoff_result.get("results", {}).get("bindings", [])
        if not cutoff_bindings:
            return

        cutoff_time = cutoff_bindings[0]["time"]["value"]
        del_sparql = (
            "DELETE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{ ?exec ?p ?o . }}\n"
            "} WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    ?exec a <{TYPE_QUERY_EXEC}> .\n"
            f"    ?exec <{PRED_EXECUTED_BY}> <{user}> .\n"
            f"    ?exec <{PROV_STARTED}> ?time .\n"
            f"    FILTER(?time <= {_dt(cutoff_time)})\n"
            "    ?exec ?p ?o .\n"
            "  }\n"
            "}"
        )
        await self._client.update(del_sparql)
        logger.info("Pruned query history for user %s (was %d, cap %d)",
                     user_id, total, MAX_HISTORY_ENTRIES)

    # ---------- Promotion ----------

    async def promote_query(
        self,
        query_id: uuid.UUID,
        user_id: uuid.UUID,
        display_label: str,
        renderer_type: str = "table",
    ) -> PromotedViewData:
        if renderer_type not in VALID_RENDERERS:
            raise ValueError(
                f"renderer_type must be one of: {', '.join(sorted(VALID_RENDERERS))}"
            )

        current = await self.get_query(query_id, user_id)
        if current is None:
            raise ValueError("Query not found")

        existing = await self.get_promotion_status(query_id, user_id)
        if existing is not None:
            raise ValueError("Query is already promoted")

        iri = _query_iri(query_id)
        view_id = uuid.uuid4()
        view = _view_iri(view_id)
        user = _user_iri(user_id)
        now = _now_iso()

        triples = "\n    ".join([
            f"<{view}> a <{TYPE_PROMOTED_VIEW}> .",
            f"<{view}> <{PRED_FROM_QUERY}> <{iri}> .",
            f"<{view}> <{PRED_OWNER}> <{user}> .",
            f"<{view}> <{RDFS_LABEL}> {_lit(display_label)} .",
            f"<{view}> <{PRED_RENDERER_TYPE}> '{_esc(renderer_type)}' .",
            f"<{view}> <{DCTERMS_CREATED}> {_dt(now)} .",
        ])
        sparql = f"INSERT DATA {{\n  GRAPH <{QUERIES_GRAPH}> {{\n    {triples}\n  }}\n}}"
        await self._client.update(sparql)
        logger.info("Promoted query %s as view %s", iri, view)

        return PromotedViewData(
            id=str(view_id), query_id=str(query_id),
            display_label=display_label, renderer_type=renderer_type,
            query_text=current.query_text,
            parameters=list(current.parameters),
        )

    async def save_promoted_view(
        self,
        user_id: uuid.UUID,
        display_label: str,
        renderer_type: str,
        type_filter: str = "",
        scope_query_id: str = "",
    ) -> PromotedViewData:
        """Create a PromotedView directly, without requiring an existing saved query.

        This path is used by the "Save View" toolbar button to persist a generic
        view configuration (renderer + type filter + scope query).
        """
        if renderer_type not in VALID_RENDERERS:
            raise ValueError(
                f"renderer_type must be one of: {', '.join(sorted(VALID_RENDERERS))}"
            )

        view_id = uuid.uuid4()
        view = _view_iri(view_id)
        user = _user_iri(user_id)
        now = _now_iso()

        triples = [
            f"<{view}> a <{TYPE_PROMOTED_VIEW}> .",
            f"<{view}> <{PRED_OWNER}> <{user}> .",
            f"<{view}> <{RDFS_LABEL}> {_lit(display_label)} .",
            f"<{view}> <{PRED_RENDERER_TYPE}> '{_esc(renderer_type)}' .",
            f"<{view}> <{DCTERMS_CREATED}> {_dt(now)} .",
        ]
        if type_filter:
            triples.append(f"<{view}> <{PRED_TYPE_FILTER}> {_lit(type_filter)} .")
        if scope_query_id:
            triples.append(f"<{view}> <{PRED_SCOPE_QUERY}> '{_esc(scope_query_id)}' .")
            # Link to the saved query only when scope_query_id is a valid user-query UUID
            try:
                uuid.UUID(scope_query_id)
                query_iri = _query_iri(scope_query_id)
                triples.append(f"<{view}> <{PRED_FROM_QUERY}> <{query_iri}> .")
            except ValueError:
                pass

        triples_str = "\n    ".join(triples)
        sparql = f"INSERT DATA {{\n  GRAPH <{QUERIES_GRAPH}> {{\n    {triples_str}\n  }}\n}}"
        await self._client.update(sparql)
        logger.info("save_promoted_view: user=%s label=%s renderer=%s", user_id, display_label, renderer_type)

        return PromotedViewData(
            id=str(view_id),
            query_id=scope_query_id or "",
            display_label=display_label,
            renderer_type=renderer_type,
            type_filter=type_filter,
            scope_query_id=scope_query_id,
        )

    async def delete_promoted_view(self, view_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """Delete a promoted view by its view ID (not query ID).

        Used for unpinning generic saved views that have no associated query.
        """
        view = _view_iri(view_id)
        user = _user_iri(user_id)
        sparql = (
            "DELETE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{ <{view}> ?p ?o . }}\n"
            "} WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    <{view}> a <{TYPE_PROMOTED_VIEW}> .\n"
            f"    <{view}> <{PRED_OWNER}> <{user}> .\n"
            f"    <{view}> ?p ?o .\n"
            "  }\n"
            "}"
        )
        await self._client.update(sparql)
        logger.info("Deleted promoted view %s for user %s", view_id, user_id)
        return True

    async def demote_query(self, query_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        current = await self.get_query(query_id, user_id)
        if current is None:
            return False

        iri = _query_iri(query_id)
        sparql = (
            "DELETE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{ ?view ?p ?o . }}\n"
            "} WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    ?view a <{TYPE_PROMOTED_VIEW}> .\n"
            f"    ?view <{PRED_FROM_QUERY}> <{iri}> .\n"
            "    ?view ?p ?o .\n"
            "  }\n"
            "}"
        )
        await self._client.update(sparql)
        return True

    async def get_promotion_status(
        self, query_id: uuid.UUID, user_id: uuid.UUID
    ) -> PromotedViewData | None:
        iri = _query_iri(query_id)
        sparql = (
            "SELECT ?view ?label ?renderer WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    ?view a <{TYPE_PROMOTED_VIEW}> .\n"
            f"    ?view <{PRED_FROM_QUERY}> <{iri}> .\n"
            f"    ?view <{RDFS_LABEL}> ?label .\n"
            f"    ?view <{PRED_RENDERER_TYPE}> ?renderer .\n"
            "  }\n"
            "}"
        )
        result = await self._client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        if not bindings:
            return None
        b = bindings[0]
        return PromotedViewData(
            id=_extract_view_uuid(b["view"]["value"]),
            query_id=str(query_id),
            display_label=b["label"]["value"],
            renderer_type=b["renderer"]["value"],
        )

    async def list_promoted_views(self, user_id: uuid.UUID) -> list[PromotedViewData]:
        user = _user_iri(user_id)
        sparql = (
            "SELECT ?view ?query ?label ?renderer ?text ?typeFilter ?scopeQuery ?param WHERE {\n"
            f"  GRAPH <{QUERIES_GRAPH}> {{\n"
            f"    ?view a <{TYPE_PROMOTED_VIEW}> .\n"
            f"    ?view <{PRED_OWNER}> <{user}> .\n"
            f"    ?view <{RDFS_LABEL}> ?label .\n"
            f"    ?view <{PRED_RENDERER_TYPE}> ?renderer .\n"
            f"    OPTIONAL {{ ?view <{PRED_FROM_QUERY}> ?query . ?query <{PRED_QUERY_TEXT}> ?text . OPTIONAL {{ ?query <{PRED_PARAMETER}> ?param . }} }}\n"
            f"    OPTIONAL {{ ?view <{PRED_TYPE_FILTER}> ?typeFilter . }}\n"
            f"    OPTIONAL {{ ?view <{PRED_SCOPE_QUERY}> ?scopeQuery . }}\n"
            "  }\n"
            "}"
        )
        result = await self._client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        grouped: dict[str, PromotedViewData] = {}
        for b in bindings:
            vid = _extract_view_uuid(b["view"]["value"])
            if vid not in grouped:
                grouped[vid] = PromotedViewData(
                    id=vid,
                    query_id=_extract_query_uuid(b["query"]["value"]) if "query" in b else "",
                    display_label=b["label"]["value"],
                    renderer_type=b["renderer"]["value"],
                    query_text=b.get("text", {}).get("value", ""),
                    type_filter=b.get("typeFilter", {}).get("value", ""),
                    scope_query_id=b.get("scopeQuery", {}).get("value", ""),
                    parameters=[],
                )
            p_val = b.get("param", {}).get("value")
            if p_val and p_val not in grouped[vid].parameters:
                grouped[vid].parameters.append(p_val)
        return list(grouped.values())

    # ---------- Model queries ----------

    async def list_model_queries(self) -> list[SavedQueryData]:
        """List named queries from installed Mental Model views graphs."""
        model_sparql = (
            "SELECT ?modelId WHERE {\n"
            "  GRAPH <urn:sempkm:models> {\n"
            "    ?model a <urn:sempkm:MentalModel> .\n"
            "    ?model <urn:sempkm:modelId> ?modelId .\n"
            "  }\n"
            "}"
        )
        model_result = await self._client.query(model_sparql)
        model_bindings = model_result.get("results", {}).get("bindings", [])
        if not model_bindings:
            return []

        from_clauses = " ".join(
            f"FROM <urn:sempkm:model:{b['modelId']['value']}:views>"
            for b in model_bindings
        )
        sparql = (
            f"SELECT ?query ?name ?desc ?text ?source ?param\n{from_clauses}\n"
            "WHERE {\n"
            f"  ?query a <{TYPE_SAVED_QUERY}> .\n"
            f"  ?query <{RDFS_LABEL}> ?name .\n"
            f"  ?query <{PRED_QUERY_TEXT}> ?text .\n"
            f"  ?query <{PRED_SOURCE}> ?source .\n"
            f"  OPTIONAL {{ ?query <{DCTERMS_DESCRIPTION}> ?desc }}\n"
            f"  OPTIONAL {{ ?query <{PRED_PARAMETER}> ?param }}\n"
            "}\n"
            "ORDER BY ?name"
        )
        result = await self._client.query(sparql)
        bindings = result.get("results", {}).get("bindings", [])
        grouped: dict[str, SavedQueryData] = {}
        for b in bindings:
            qid = _extract_query_uuid(b["query"]["value"])
            if qid not in grouped:
                grouped[qid] = SavedQueryData(
                    id=qid,
                    name=b["name"]["value"],
                    description=b.get("desc", {}).get("value"),
                    query_text=b["text"]["value"],
                    created_at="", updated_at="",
                    source=b.get("source", {}).get("value"),
                    readonly=True,
                    parameters=[],
                )
            p_val = b.get("param", {}).get("value")
            if p_val and p_val not in grouped[qid].parameters:
                grouped[qid].parameters.append(p_val)
        return list(grouped.values())

    async def list_all_queries(self, user_id: uuid.UUID) -> list[SavedQueryData]:
        """List user queries + model queries (model queries marked readonly)."""
        user_queries = await self.list_user_queries(user_id)
        model_queries = await self.list_model_queries()
        return user_queries + model_queries

    async def resolve_query(
        self, query_id: str, user_id: uuid.UUID
    ) -> SavedQueryData | None:
        """Resolve a saved query by either user UUID or model query slug/IRI.

        Used by view scope filtering so both user saved queries (UUIDs) and
        installed Mental Model queries (slugs like ``active-projects``) work.
        """
        if not query_id:
            return None

        # 1. Try UUID lookup (owned by user, then shared with user)
        try:
            query_uuid = uuid.UUID(query_id)
        except ValueError:
            query_uuid = None

        if query_uuid is not None:
            saved = await self.get_query(query_uuid, user_id)
            if saved is not None:
                return saved
            shared_queries = await self.list_shared_with_me(user_id)
            for sq in shared_queries:
                if sq.id == str(query_uuid):
                    return SavedQueryData(
                        id=sq.id,
                        name=sq.name,
                        description=sq.description,
                        query_text=sq.query_text,
                        created_at=sq.created_at,
                        updated_at=sq.updated_at,
                        readonly=True,
                    )

        # 2. Fall back to model queries (matched by slug ID or full IRI suffix)
        target_slug = _extract_query_uuid(query_id)
        model_queries = await self.list_model_queries()
        for mq in model_queries:
            if mq.id == query_id or mq.id == target_slug:
                return mq

        return None


# ---------- IRI extraction helpers ----------

def _extract_user_uuid(iri: str) -> str:
    if iri and iri.startswith("urn:sempkm:user:"):
        return iri[len("urn:sempkm:user:"):]
    return iri


def _extract_query_uuid(iri: str) -> str:
    if iri.startswith("urn:sempkm:query:"):
        return iri[len("urn:sempkm:query:"):]
    if ":query:" in iri:
        return iri.rsplit(":query:", 1)[-1]
    return iri


def _extract_exec_uuid(iri: str) -> str:
    if iri.startswith("urn:sempkm:query-exec:"):
        return iri[len("urn:sempkm:query-exec:"):]
    return iri


def _extract_view_uuid(iri: str) -> str:
    if iri.startswith("urn:sempkm:query-view:"):
        return iri[len("urn:sempkm:query-view:"):]
    return iri
