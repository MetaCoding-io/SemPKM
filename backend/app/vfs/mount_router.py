"""REST API endpoints for VFS mount definition management.

Provides CRUD endpoints for creating, reading, updating, and deleting
mount definitions, plus a preview endpoint for dry-run directory structure
generation and a properties endpoint for populating strategy field dropdowns.

Uses async TriplestoreClient (not sync) since these run in FastAPI routes.
The SPARQL patterns mirror SyncMountService but use async client methods.
"""

import json
import logging
import re
import uuid
from datetime import UTC, datetime
from urllib.parse import unquote

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, Field, field_validator, model_validator

from app.auth.dependencies import get_current_user, require_role, require_role_or_api, scope_required
from app.auth.models import User
from app.dependencies import get_event_store, get_triplestore_client
from app.events.store import EventStore
from app.triplestore.client import TriplestoreClient
from app.vfs.cache import clear_mount_cache
from app.vfs.mount_service import (
    CREATED_AT,
    CREATED_BY,
    DATE_PROPERTY,
    DIRECTORY_STRATEGY,
    FILENAME_TEMPLATE,
    GRAPH_MOUNTS,
    GROUP_BY_PROPERTY,
    MOUNT_NAME,
    MOUNT_PATH,
    NS_MOUNT,
    NS_SEMPKM,
    PATH_TEMPLATE,
    READ_ONLY,
    SCOPE_QUERY,
    SPARQL_SCOPE,
    SUBTREES_JSON,
    TYPE_FILTER,
    VALID_STRATEGIES,
    VISIBILITY,
    WRITE_THROUGH,
    MountDefinition,
    SubtreeSpec,
    _validate_strategy_chain,
    parse_subtrees_json,
)
from app.sparql.builder import safe_iri, sparql_escape_string
from app.vfs.strategies import (
    QUERIES_GRAPH,
    PRED_QUERY_TEXT,
    build_chain_narrowing_filter,
    build_scope_filter,
    query_date_month_folders,
    query_date_year_folders,
    query_property_folders,
    query_tag_folders,
    query_type_folders,
)
from app.vfs.template_strategy import (
    TEMPLATE_STRATEGY_NAME,
    TEMPLATE_STRATEGY_PREFIX,
    list_registered_strategies,
    load_template_tree_async,
    parse_strategy_and_template,
    validate_path_template,
)
from app.rdf.namespaces import CURRENT_GRAPH

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/vfs", tags=["vfs-mounts"])

# Path validation regex (same as mount_service.py)
_PATH_REGEX = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_RESERVED_PATHS = {"_uncategorized"}


# ── Request/Response Models ─────────────────────────────────────────

def _normalize_strategy(v: str | list[str]) -> str:
    """Normalize strategy to pipe-delimited string and validate non-template chains."""
    if isinstance(v, list):
        v = "|".join(v)
    if isinstance(v, str):
        stripped = v.strip()
        if stripped == TEMPLATE_STRATEGY_NAME:
            return TEMPLATE_STRATEGY_NAME
        if stripped.startswith(TEMPLATE_STRATEGY_PREFIX):
            parse_strategy_and_template(stripped)
            return stripped
    _validate_strategy_chain(v)
    return v


class SubtreeSpecRequest(BaseModel):
    """Configuration for one subtree in a multi-subtree mount."""

    name: str = Field(..., min_length=1, max_length=128)
    path_pattern: str = Field(..., min_length=1, max_length=255)
    filter: str = "*"
    default_type: str | None = None
    accepts: list[str] = Field(default_factory=lambda: ["markdown"])
    frontmatter_mode: str = "passthrough"
    allow_arbitrary_typing: bool = False
    read_only: bool = False
    date_property: str | None = None
    tag_property: str | None = None

    def to_spec(self) -> SubtreeSpec:
        return SubtreeSpec(
            name=self.name,
            path_pattern=self.path_pattern,
            filter=self.filter,
            default_type=self.default_type,
            accepts=self.accepts,
            frontmatter_mode=self.frontmatter_mode,
            allow_arbitrary_typing=self.allow_arbitrary_typing,
            read_only=self.read_only,
            date_property=self.date_property,
            tag_property=self.tag_property,
        )


class SubtreePreviewRequest(BaseModel):
    """Request body for live subtree preview (``POST /api/vfs/mounts/preview-subtree``)."""

    subtree: SubtreeSpecRequest
    other_subtrees: list[SubtreeSpecRequest] = Field(default_factory=list)
    mount_id: str | None = None


class BlobPromoteRequest(BaseModel):
    """Request body for promoting or demoting a blob's rdf:type."""

    type_iri: str = Field(..., min_length=1, max_length=512)


class MountCreateRequest(BaseModel):
    """Request body for creating a mount."""

    name: str = Field(..., min_length=1, max_length=255)
    path: str = Field(..., min_length=1, max_length=100)
    strategy: str | list[str] = Field(
        default="multi-subtree",
        description="Strategy, chain, template, or 'multi-subtree' when subtrees are provided",
    )
    group_by_property: str | None = None
    date_property: str | None = None
    sparql_scope: str | None = "all"
    scope_query: str | None = None
    type_filter: list[str] | None = None
    filename_template: str | None = None
    path_template: str | None = None
    read_only: bool = False
    visibility: str | None = "personal"
    subtrees: list[SubtreeSpecRequest] | None = None
    write_through: bool | None = None

    @field_validator("strategy", mode="before")
    @classmethod
    def normalize_strategy(cls, v: str | list[str] | None) -> str:
        if v is None:
            return "multi-subtree"
        return _normalize_strategy(v)

    @model_validator(mode="after")
    def validate_template_strategy(self) -> "MountCreateRequest":
        if self.subtrees:
            # Validate every SubtreeSpec eagerly
            for st in self.subtrees:
                st.to_spec()
            if self.strategy == "multi-subtree" or not self.strategy:
                self.strategy = "multi-subtree"
                return self
        norm_strategy, norm_tpl = parse_strategy_and_template(
            self.strategy, self.path_template
        )
        self.strategy = norm_strategy
        self.path_template = norm_tpl
        return self


class MountUpdateRequest(BaseModel):
    """Request body for updating a mount (all fields optional)."""

    name: str | None = None
    path: str | None = None
    strategy: str | list[str] | None = None
    group_by_property: str | None = None
    date_property: str | None = None
    sparql_scope: str | None = None
    scope_query: str | None = None
    type_filter: list[str] | None = None
    filename_template: str | None = None
    path_template: str | None = None
    read_only: bool | None = None
    visibility: str | None = None
    subtrees: list[SubtreeSpecRequest] | None = None
    write_through: bool | None = None

    @field_validator("strategy", mode="before")
    @classmethod
    def normalize_strategy(cls, v: str | list[str] | None) -> str | None:
        if v is None:
            return v
        return _normalize_strategy(v)

    @model_validator(mode="after")
    def validate_partial_template(self) -> "MountUpdateRequest":
        if self.subtrees:
            for st in self.subtrees:
                st.to_spec()
        if self.strategy is not None and (
            self.strategy == TEMPLATE_STRATEGY_NAME
            or self.strategy.startswith(TEMPLATE_STRATEGY_PREFIX)
        ):
            if self.path_template is not None or self.strategy.startswith(TEMPLATE_STRATEGY_PREFIX):
                norm_strategy, norm_tpl = parse_strategy_and_template(
                    self.strategy, self.path_template
                )
                self.strategy = norm_strategy
                self.path_template = norm_tpl
        elif self.path_template is not None:
            self.path_template = validate_path_template(self.path_template)
        return self


class MountPreviewRequest(BaseModel):
    """Request body for previewing a mount's directory structure."""

    strategy: str | list[str] = Field(
        default="multi-subtree",
        description="Strategy, chain, template, or 'multi-subtree' when subtrees are provided",
    )
    group_by_property: str | None = None
    date_property: str | None = None
    sparql_scope: str | None = "all"
    scope_query: str | None = None
    type_filter: list[str] | None = None
    path_template: str | None = None
    subtrees: list[SubtreeSpecRequest] | None = None

    @field_validator("strategy", mode="before")
    @classmethod
    def normalize_strategy(cls, v: str | list[str] | None) -> str:
        if v is None:
            return "multi-subtree"
        return _normalize_strategy(v)

    @model_validator(mode="after")
    def validate_template_strategy(self) -> "MountPreviewRequest":
        if self.subtrees:
            for st in self.subtrees:
                st.to_spec()
            if self.strategy == "multi-subtree":
                return self
        norm_strategy, norm_tpl = parse_strategy_and_template(
            self.strategy, self.path_template
        )
        self.strategy = norm_strategy
        self.path_template = norm_tpl
        return self


# ── Async Helpers ───────────────────────────────────────────────────

async def _validate_mount_path_async(
    path: str,
    client: TriplestoreClient,
    exclude_id: str | None = None,
) -> None:
    """Async version of mount path validation."""
    if not _PATH_REGEX.match(path):
        raise HTTPException(
            400,
            f"Mount path '{path}' is invalid. "
            "Use only lowercase letters, digits, and hyphens. "
            "Must start with a letter or digit.",
        )

    if path in _RESERVED_PATHS or path.startswith("."):
        raise HTTPException(400, f"Mount path '{path}' is reserved.")

    # Model conflict check
    result = await client.query(
        """
        SELECT DISTINCT ?modelId FROM <urn:sempkm:models>
        WHERE {
          ?model a <urn:sempkm:MentalModel> ;
                 <urn:sempkm:modelId> ?modelId .
        }
        """
    )
    model_ids = {b["modelId"]["value"] for b in result["results"]["bindings"]}
    if path in model_ids:
        raise HTTPException(
            400,
            f"Mount path '{path}' conflicts with installed model '{path}'.",
        )

    # Uniqueness check
    exclude_filter = ""
    if exclude_id:
        exclude_filter = f"FILTER(?mount != <{NS_MOUNT}{exclude_id}>)"
    result = await client.query(
        f"""
        SELECT ?mount FROM <{GRAPH_MOUNTS}>
        WHERE {{
          ?mount <{MOUNT_PATH}> "{path}" .
          {exclude_filter}
        }}
        LIMIT 1
        """
    )
    if result["results"]["bindings"]:
        raise HTTPException(400, f"Mount path '{path}' is already in use.")


async def _get_mount_by_id_async(
    mount_id: str, client: TriplestoreClient
) -> MountDefinition | None:
    """Async fetch of a single mount by ID."""
    mount_iri = f"{NS_MOUNT}{mount_id}"
    result = await client.query(
        f"""
        SELECT ?name ?path ?strategy ?groupByProp ?dateProp
               ?scope ?scopeQuery ?createdBy ?visibility ?createdAt
               ?filenameTemplate ?pathTemplate ?readOnly ?subtreesJson ?writeThrough
               (GROUP_CONCAT(DISTINCT ?tf; separator="|") AS ?typeFilters)
        FROM <{GRAPH_MOUNTS}>
        WHERE {{
          <{mount_iri}> a <{NS_SEMPKM}MountSpec> ;
                        <{MOUNT_NAME}> ?name ;
                        <{MOUNT_PATH}> ?path ;
                        <{DIRECTORY_STRATEGY}> ?strategy ;
                        <{CREATED_BY}> ?createdBy ;
                        <{VISIBILITY}> ?visibility .
          OPTIONAL {{ <{mount_iri}> <{GROUP_BY_PROPERTY}> ?groupByProp }}
          OPTIONAL {{ <{mount_iri}> <{DATE_PROPERTY}> ?dateProp }}
          OPTIONAL {{ <{mount_iri}> <{SPARQL_SCOPE}> ?scope }}
          OPTIONAL {{ <{mount_iri}> <{SCOPE_QUERY}> ?scopeQuery }}
          OPTIONAL {{ <{mount_iri}> <{CREATED_AT}> ?createdAt }}
          OPTIONAL {{ <{mount_iri}> <{TYPE_FILTER}> ?tf }}
          OPTIONAL {{ <{mount_iri}> <{FILENAME_TEMPLATE}> ?filenameTemplate }}
          OPTIONAL {{ <{mount_iri}> <{PATH_TEMPLATE}> ?pathTemplate }}
          OPTIONAL {{ <{mount_iri}> <{READ_ONLY}> ?readOnly }}
          OPTIONAL {{ <{mount_iri}> <{SUBTREES_JSON}> ?subtreesJson }}
          OPTIONAL {{ <{mount_iri}> <{WRITE_THROUGH}> ?writeThrough }}
        }}
        GROUP BY ?name ?path ?strategy ?groupByProp ?dateProp
                 ?scope ?scopeQuery ?createdBy ?visibility ?createdAt
                 ?filenameTemplate ?pathTemplate ?readOnly ?subtreesJson ?writeThrough
        LIMIT 1
        """
    )
    bindings = result["results"]["bindings"]
    if not bindings:
        return None

    b = bindings[0]
    tf_raw = b.get("typeFilters", {}).get("value", "")
    type_filter = [s for s in tf_raw.split("|") if s] or None
    read_only_raw = str(b.get("readOnly", {}).get("value", "")).lower()
    write_through_raw = str(b.get("writeThrough", {}).get("value", "")).lower()
    subtrees = parse_subtrees_json(b.get("subtreesJson", {}).get("value"))
    return MountDefinition(
        id=mount_id,
        name=b["name"]["value"],
        path=b["path"]["value"],
        strategy=b["strategy"]["value"],
        group_by_property=b.get("groupByProp", {}).get("value"),
        date_property=b.get("dateProp", {}).get("value"),
        sparql_scope=b.get("scope", {}).get("value", "all"),
        scope_query=b.get("scopeQuery", {}).get("value"),
        type_filter=type_filter,
        filename_template=b.get("filenameTemplate", {}).get("value"),
        path_template=b.get("pathTemplate", {}).get("value"),
        read_only=(read_only_raw == "true"),
        created_by=b["createdBy"]["value"],
        visibility=b["visibility"]["value"],
        created_at=b.get("createdAt", {}).get("value", ""),
        subtrees=subtrees,
        write_through=(write_through_raw == "true" or bool(subtrees)),
    )


# ── Endpoints ───────────────────────────────────────────────────────

@router.get("/mounts/strategies")
async def list_strategies(user: User = Depends(get_current_user)):
    """List all registered mount strategies (enum + pluggable/template)."""
    strategies = [
        {
            "name": s.name,
            "description": s.description,
            "requires_template": s.requires_template,
            "allow_in_chain": s.allow_in_chain,
        }
        for s in list_registered_strategies()
    ]
    return JSONResponse({"strategies": strategies})


@router.get("/mounts")
async def list_mounts(
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """List all mounts visible to the current user.

    Returns both:
    - Model mounts (read-only, source="model") — auto-generated from
      installed mental models
    - Custom mounts (editable, source="custom") — user-created MountSpecs
    """
    # ── Model mounts (read-only) ─────────────────────────────────────
    models_result = await client.query("""
        SELECT DISTINCT ?modelId ?title FROM <urn:sempkm:models>
        WHERE {
          ?model a <urn:sempkm:MentalModel> ;
                 <urn:sempkm:modelId> ?modelId .
          OPTIONAL { ?model <http://purl.org/dc/terms/title> ?title }
        }
        ORDER BY ?modelId
    """)

    mounts: list[dict] = []
    for b in models_result["results"]["bindings"]:
        model_id = b["modelId"]["value"]
        title = b.get("title", {}).get("value", "")
        mounts.append({
            "id": f"model:{model_id}",
            "name": title if title else model_id,
            "path": model_id,
            "strategy": "by-type",
            "path_template": None,
            "read_only": True,
            "source": "model",
            "visibility": "shared",
            "created_by": "",
            "created_at": "",
        })

    # ── Custom mounts (editable) ─────────────────────────────────────
    user_iri = f"urn:sempkm:user:{user.id}"
    result = await client.query(
        f"""
        SELECT DISTINCT ?mount ?name ?path ?strategy ?groupByProp ?dateProp
               ?scope ?scopeQuery ?createdBy ?visibility ?createdAt
               ?filenameTemplate ?pathTemplate ?readOnly ?subtreesJson ?writeThrough
        FROM <{GRAPH_MOUNTS}>
        WHERE {{
          ?mount a <{NS_SEMPKM}MountSpec> ;
                 <{MOUNT_NAME}> ?name ;
                 <{MOUNT_PATH}> ?path ;
                 <{DIRECTORY_STRATEGY}> ?strategy ;
                 <{CREATED_BY}> ?createdBy ;
                 <{VISIBILITY}> ?visibility .
          OPTIONAL {{ ?mount <{GROUP_BY_PROPERTY}> ?groupByProp }}
          OPTIONAL {{ ?mount <{DATE_PROPERTY}> ?dateProp }}
          OPTIONAL {{ ?mount <{SPARQL_SCOPE}> ?scope }}
          OPTIONAL {{ ?mount <{SCOPE_QUERY}> ?scopeQuery }}
          OPTIONAL {{ ?mount <{CREATED_AT}> ?createdAt }}
          OPTIONAL {{ ?mount <{FILENAME_TEMPLATE}> ?filenameTemplate }}
          OPTIONAL {{ ?mount <{PATH_TEMPLATE}> ?pathTemplate }}
          OPTIONAL {{ ?mount <{READ_ONLY}> ?readOnly }}
          OPTIONAL {{ ?mount <{SUBTREES_JSON}> ?subtreesJson }}
          OPTIONAL {{ ?mount <{WRITE_THROUGH}> ?writeThrough }}
          FILTER(
            ?visibility = "shared" ||
            ?createdBy = <{user_iri}>
          )
        }}
        ORDER BY ?name
        """
    )

    # Fetch type_filter triples for all mounts in one query
    tf_result = await client.query(
        f"""
        SELECT ?mount ?tf
        FROM <{GRAPH_MOUNTS}>
        WHERE {{ ?mount <{TYPE_FILTER}> ?tf }}
        """
    )
    type_filters_map: dict[str, list[str]] = {}
    for tf_b in tf_result["results"]["bindings"]:
        m_iri = tf_b["mount"]["value"]
        type_filters_map.setdefault(m_iri, []).append(tf_b["tf"]["value"])

    for b in result["results"]["bindings"]:
        mount_iri = b["mount"]["value"]
        mount_id = (
            mount_iri.replace(NS_MOUNT, "")
            if mount_iri.startswith(NS_MOUNT)
            else mount_iri
        )
        type_filter = type_filters_map.get(mount_iri) or None
        read_only_raw = str(b.get("readOnly", {}).get("value", "")).lower()
        write_through_raw = str(b.get("writeThrough", {}).get("value", "")).lower()
        subtrees = parse_subtrees_json(b.get("subtreesJson", {}).get("value"))
        d = MountDefinition(
            id=mount_id,
            name=b["name"]["value"],
            path=b["path"]["value"],
            strategy=b["strategy"]["value"],
            group_by_property=b.get("groupByProp", {}).get("value"),
            date_property=b.get("dateProp", {}).get("value"),
            sparql_scope=b.get("scope", {}).get("value", "all"),
            scope_query=b.get("scopeQuery", {}).get("value"),
            type_filter=type_filter,
            filename_template=b.get("filenameTemplate", {}).get("value"),
            path_template=b.get("pathTemplate", {}).get("value"),
            read_only=(read_only_raw == "true"),
            created_by=b["createdBy"]["value"],
            visibility=b["visibility"]["value"],
            created_at=b.get("createdAt", {}).get("value", ""),
            subtrees=subtrees,
            write_through=(write_through_raw == "true" or bool(subtrees)),
        ).to_dict()
        d["source"] = "custom"
        mounts.append(d)

    return JSONResponse(mounts)


@router.post("/mounts", status_code=201)
async def create_mount(
    body: MountCreateRequest,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Create a new mount definition."""
    if user.role not in ("owner", "member"):
        raise HTTPException(403, f"Role '{user.role}' cannot create mounts.")

    # Only owners can create shared mounts
    visibility = body.visibility or "personal"
    if visibility == "shared" and user.role != "owner":
        raise HTTPException(403, "Only owners can create shared mounts.")

    # Validate path
    await _validate_mount_path_async(body.path, client)

    # Build and insert mount
    mount_id = str(uuid.uuid4())
    user_iri = f"urn:sempkm:user:{user.id}"
    created_at = datetime.now(UTC).isoformat()
    mount_iri = f"{NS_MOUNT}{mount_id}"
    subtrees = [st.to_spec() for st in body.subtrees] if body.subtrees else []
    write_through = bool(body.write_through) or bool(subtrees)

    triples = [
        f'<{mount_iri}> a <{NS_SEMPKM}MountSpec>',
        f'<{mount_iri}> <{MOUNT_NAME}> "{sparql_escape_string(body.name)}"',
        f'<{mount_iri}> <{MOUNT_PATH}> "{sparql_escape_string(body.path)}"',
        f'<{mount_iri}> <{DIRECTORY_STRATEGY}> "{sparql_escape_string(body.strategy)}"',
        f'<{mount_iri}> <{CREATED_BY}> <{user_iri}>',
        f'<{mount_iri}> <{VISIBILITY}> "{sparql_escape_string(visibility)}"',
        f'<{mount_iri}> <{CREATED_AT}> "{sparql_escape_string(created_at)}"^^<http://www.w3.org/2001/XMLSchema#dateTime>',
    ]
    try:
        if body.group_by_property:
            triples.append(
                f'<{mount_iri}> <{GROUP_BY_PROPERTY}> {safe_iri(body.group_by_property)}'
            )
        if body.date_property:
            triples.append(
                f'<{mount_iri}> <{DATE_PROPERTY}> {safe_iri(body.date_property)}'
            )
        if body.scope_query:
            triples.append(
                f'<{mount_iri}> <{SCOPE_QUERY}> {safe_iri(body.scope_query)}'
            )
        if body.type_filter:
            for type_iri in body.type_filter:
                triples.append(
                    f'<{mount_iri}> <{TYPE_FILTER}> {safe_iri(type_iri)}'
                )
    except ValueError as exc:
        logger.warning("create_mount: rejected invalid IRI in mount definition: %s", exc)
        raise HTTPException(400, f"Invalid IRI in mount definition: {exc}")
    scope = body.sparql_scope or "all"
    if scope != "all":
        triples.append(
            f'<{mount_iri}> <{SPARQL_SCOPE}> "{sparql_escape_string(scope)}"'
        )
    if body.filename_template:
        triples.append(
            f'<{mount_iri}> <{FILENAME_TEMPLATE}> "{sparql_escape_string(body.filename_template)}"'
        )
    if body.path_template:
        triples.append(
            f'<{mount_iri}> <{PATH_TEMPLATE}> "{sparql_escape_string(body.path_template)}"'
        )
    if body.read_only:
        triples.append(
            f'<{mount_iri}> <{READ_ONLY}> "true"^^<http://www.w3.org/2001/XMLSchema#boolean>'
        )
    if subtrees:
        serialized_subtrees = json.dumps([st.to_dict() for st in subtrees], ensure_ascii=False)
        triples.append(
            f'<{mount_iri}> <{SUBTREES_JSON}> "{sparql_escape_string(serialized_subtrees)}"'
        )
    if write_through:
        triples.append(
            f'<{mount_iri}> <{WRITE_THROUGH}> "true"^^<http://www.w3.org/2001/XMLSchema#boolean>'
        )

    sparql = f"""
    INSERT DATA {{
      GRAPH <{GRAPH_MOUNTS}> {{
        {' .\n        '.join(triples)} .
      }}
    }}
    """
    await client.update(sparql)
    clear_mount_cache()

    mount = MountDefinition(
        id=mount_id,
        name=body.name,
        path=body.path,
        strategy=body.strategy,
        group_by_property=body.group_by_property,
        date_property=body.date_property,
        sparql_scope=scope,
        scope_query=body.scope_query,
        type_filter=body.type_filter if body.type_filter else None,
        filename_template=body.filename_template,
        path_template=body.path_template,
        read_only=bool(body.read_only),
        created_by=user_iri,
        visibility=visibility,
        created_at=created_at,
        subtrees=subtrees,
        write_through=write_through,
    )
    return JSONResponse(mount.to_dict(), status_code=201)


@router.put("/mounts/{mount_id}")
async def update_mount(
    mount_id: str,
    body: MountUpdateRequest,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Update a mount definition. Only the creator or owner can update."""
    if mount_id.startswith("model:"):
        raise HTTPException(403, "System model mounts are read-only and cannot be modified.")
    if user.role not in ("owner", "member"):
        raise HTTPException(403, f"Role '{user.role}' cannot update mounts.")

    existing = await _get_mount_by_id_async(mount_id, client)
    if existing is None:
        raise HTTPException(404, f"Mount '{mount_id}' not found.")

    # Authorization: only creator or owner can update
    user_iri = f"urn:sempkm:user:{user.id}"
    if existing.created_by != user_iri and user.role != "owner":
        raise HTTPException(403, "Only the mount creator or an owner can update this mount.")

    # Only owners can set visibility to shared
    if body.visibility == "shared" and user.role != "owner":
        raise HTTPException(403, "Only owners can create shared mounts.")

    # Apply updates
    updates = body.model_dump(exclude_unset=True)
    for key, value in updates.items():
        if key == "subtrees":
            existing.subtrees = [st.to_spec() for st in (body.subtrees or [])]
        else:
            setattr(existing, key, value)

    if existing.has_subtrees:
        if not existing.strategy:
            existing.strategy = "multi-subtree"
        existing.write_through = True
    else:
        # Validate strategy + path_template together
        try:
            existing.strategy, existing.path_template = parse_strategy_and_template(
                existing.strategy, existing.path_template
            )
        except ValueError as e:
            raise HTTPException(400, str(e))

    # Validate path if changed
    if "path" in updates:
        await _validate_mount_path_async(existing.path, client, exclude_id=mount_id)

    # Delete old triples
    mount_iri = f"{NS_MOUNT}{mount_id}"
    await client.update(
        f"""
        DELETE WHERE {{
          GRAPH <{GRAPH_MOUNTS}> {{
            <{mount_iri}> ?p ?o .
          }}
        }}
        """
    )

    # Re-insert with updated values
    triples = [
        f'<{mount_iri}> a <{NS_SEMPKM}MountSpec>',
        f'<{mount_iri}> <{MOUNT_NAME}> "{sparql_escape_string(existing.name)}"',
        f'<{mount_iri}> <{MOUNT_PATH}> "{sparql_escape_string(existing.path)}"',
        f'<{mount_iri}> <{DIRECTORY_STRATEGY}> "{sparql_escape_string(existing.strategy)}"',
        f'<{mount_iri}> <{CREATED_BY}> <{existing.created_by}>',
        f'<{mount_iri}> <{VISIBILITY}> "{sparql_escape_string(existing.visibility)}"',
        f'<{mount_iri}> <{CREATED_AT}> "{sparql_escape_string(existing.created_at)}"^^<http://www.w3.org/2001/XMLSchema#dateTime>',
    ]
    if existing.group_by_property:
        triples.append(
            f'<{mount_iri}> <{GROUP_BY_PROPERTY}> {safe_iri(existing.group_by_property)}'
        )
    if existing.date_property:
        triples.append(
            f'<{mount_iri}> <{DATE_PROPERTY}> {safe_iri(existing.date_property)}'
        )
    if existing.sparql_scope and existing.sparql_scope != "all":
        triples.append(
            f'<{mount_iri}> <{SPARQL_SCOPE}> "{sparql_escape_string(existing.sparql_scope)}"'
        )
    if existing.scope_query:
        triples.append(
            f'<{mount_iri}> <{SCOPE_QUERY}> {safe_iri(existing.scope_query)}'
        )
    if existing.type_filter:
        for tf_iri in existing.type_filter:
            triples.append(
                f'<{mount_iri}> <{TYPE_FILTER}> {safe_iri(tf_iri)}'
            )
    if existing.filename_template:
        triples.append(
            f'<{mount_iri}> <{FILENAME_TEMPLATE}> "{sparql_escape_string(existing.filename_template)}"'
        )
    if existing.path_template:
        triples.append(
            f'<{mount_iri}> <{PATH_TEMPLATE}> "{sparql_escape_string(existing.path_template)}"'
        )
    if existing.read_only:
        triples.append(
            f'<{mount_iri}> <{READ_ONLY}> "true"^^<http://www.w3.org/2001/XMLSchema#boolean>'
        )
    if existing.subtrees:
        serialized_subtrees = json.dumps([st.to_dict() for st in existing.subtrees], ensure_ascii=False)
        triples.append(
            f'<{mount_iri}> <{SUBTREES_JSON}> "{sparql_escape_string(serialized_subtrees)}"'
        )
    if existing.is_write_through:
        triples.append(
            f'<{mount_iri}> <{WRITE_THROUGH}> "true"^^<http://www.w3.org/2001/XMLSchema#boolean>'
        )

    await client.update(
        f"""
        INSERT DATA {{
          GRAPH <{GRAPH_MOUNTS}> {{
            {' .\n            '.join(triples)} .
          }}
        }}
        """
    )
    clear_mount_cache()

    return JSONResponse(existing.to_dict())


@router.delete("/mounts/{mount_id}", status_code=204)
async def delete_mount(
    mount_id: str,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Delete a mount definition. Only the creator or owner can delete."""
    if mount_id.startswith("model:"):
        raise HTTPException(403, "System model mounts are read-only and cannot be deleted.")
    if user.role not in ("owner", "member"):
        raise HTTPException(403, f"Role '{user.role}' cannot delete mounts.")

    existing = await _get_mount_by_id_async(mount_id, client)
    if existing is None:
        raise HTTPException(404, f"Mount '{mount_id}' not found.")

    # Authorization: only creator or owner can delete
    user_iri = f"urn:sempkm:user:{user.id}"
    if existing.created_by != user_iri and user.role != "owner":
        raise HTTPException(403, "Only the mount creator or an owner can delete this mount.")

    mount_iri = f"{NS_MOUNT}{mount_id}"
    await client.update(
        f"""
        DELETE WHERE {{
          GRAPH <{GRAPH_MOUNTS}> {{
            <{mount_iri}> ?p ?o .
          }}
        }}
        """
    )
    clear_mount_cache()

    return JSONResponse(content=None, status_code=204)


@router.get("/mounts/{mount_id}/tree")
async def get_mount_tree(
    mount_id: str,
    path: str = Query("", description="Relative folder path inside mount"),
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """List folders and files at a relative path inside a template mount."""
    mount = await _get_mount_by_id_async(mount_id, client)
    if mount is None:
        raise HTTPException(404, f"Mount '{mount_id}' not found.")
    user_iri = f"urn:sempkm:user:{user.id}"
    if mount.visibility != "shared" and mount.created_by != user_iri:
        raise HTTPException(403, "Access denied to personal mount.")
    if not mount.is_template:
        raise HTTPException(400, "Tree listing endpoint is for template mounts.")

    from app.vfs.template_strategy import validate_request_path_segments

    parts = [p for p in path.strip("/").split("/") if p] if path.strip("/") else []
    if not validate_request_path_segments(parts):
        raise HTTPException(400, "Invalid path")

    resolved_query_text = None
    if mount.scope_query:
        safe_scope = safe_iri(mount.scope_query)
        q_res = await client.query(
            f"SELECT ?text FROM <{QUERIES_GRAPH}> WHERE {{ {safe_scope} <{PRED_QUERY_TEXT}> ?text }}"
        )
        qb = q_res.get("results", {}).get("bindings", [])
        if qb:
            resolved_query_text = str(qb[0]["text"]["value"])

    scope_filter = build_scope_filter(mount, resolved_query_text=resolved_query_text)
    tree = await load_template_tree_async(mount, client, scope_filter)
    dir_tuple = tuple(parts)
    folders = tree.folders_by_dir.get(dir_tuple, [])
    files = [
        {
            "filename": fname,
            "label": info["label"],
            "iri": info["iri"],
            "type_iri": info["type_iri"],
            "rel_path": "/".join((*dir_tuple, fname)),
        }
        for fname, info in tree.files_by_dir.get(dir_tuple, {}).items()
    ]
    return JSONResponse({
        "mount_id": mount.id,
        "read_only": mount.read_only,
        "path": "/".join(dir_tuple),
        "folders": folders,
        "files": files,
    })


@router.get("/mounts/{mount_id}/export")
async def export_mount(
    mount_id: str,
    include_attachments: bool = Query(False, description="Include stored attachments/PDFs under attachments/"),
    user: User = Depends(scope_required("sparql:read")),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Export a saved mount (including template mounts and model:<id> mounts) as a ZIP archive."""
    from app.vfs.export import export_mount_zip

    zip_bytes, filename = await export_mount_zip(
        mount_id,
        user,
        client,
        include_attachments=include_attachments,
    )
    return Response(
        content=zip_bytes,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


# ── Preview helper: strategy → folders query ─────────────────────────

async def _query_strategy_folders(
    client: TriplestoreClient,
    strategy: str,
    mount: MountDefinition,
    scope_filter: str,
) -> list[dict]:
    """Query folder-level data for a single strategy, used by chain preview.

    Returns list of dicts with 'name' and 'file_count' keys.
    """
    directories: list[dict] = []

    if strategy == "flat":
        result = await client.query(
            f"""
            SELECT (COUNT(DISTINCT ?iri) AS ?count) FROM <{CURRENT_GRAPH}>
            WHERE {{
              ?iri a ?type .
              {scope_filter}
            }}
            """
        )
        count = int(result["results"]["bindings"][0]["count"]["value"]) if result["results"]["bindings"] else 0
        directories.append({"name": "(all files)", "file_count": min(count, 100)})

    elif strategy == "by-type":
        sparql = query_type_folders(scope_filter)
        result = await client.query(sparql)
        for b in result["results"]["bindings"]:
            # Count objects per type
            type_iri = b["typeIri"]["value"]
            type_label = b["typeLabel"]["value"]
            count_result = await client.query(
                f"""
                SELECT (COUNT(DISTINCT ?iri) AS ?count) FROM <{CURRENT_GRAPH}>
                WHERE {{
                  ?iri a <{type_iri}> .
                  {scope_filter}
                }}
                """
            )
            count = int(count_result["results"]["bindings"][0]["count"]["value"]) if count_result["results"]["bindings"] else 0
            directories.append({"name": type_label, "file_count": min(count, 100)})

    elif strategy == "by-tag":
        if mount.group_by_property:
            sparql = query_tag_folders(mount.group_by_property, scope_filter)
            result = await client.query(sparql)
            for b in result["results"]["bindings"]:
                tag_value = b["tagValue"]["value"]
                # Count objects per tag
                count_result = await client.query(
                    f"""
                    SELECT (COUNT(DISTINCT ?iri) AS ?count) FROM <{CURRENT_GRAPH}>
                    WHERE {{
                      ?iri <{mount.group_by_property}> ?tv .
                      FILTER(STR(?tv) = "{tag_value}")
                      {scope_filter}
                    }}
                    """
                )
                count = int(count_result["results"]["bindings"][0]["count"]["value"]) if count_result["results"]["bindings"] else 0
                directories.append({"name": tag_value, "file_count": min(count, 100)})

    elif strategy == "by-date":
        if mount.date_property:
            sparql = query_date_year_folders(mount.date_property, scope_filter)
            result = await client.query(sparql)
            for b in result["results"]["bindings"]:
                year = b["year"]["value"]
                directories.append({"name": year, "file_count": 0})

    elif strategy == "by-property":
        if mount.group_by_property:
            sparql = query_property_folders(mount.group_by_property, scope_filter)
            result = await client.query(sparql)
            for b in result["results"]["bindings"]:
                label = b["groupLabel"]["value"]
                directories.append({"name": label, "file_count": 0})

    return directories


@router.post("/mounts/preview")
async def preview_mount(
    body: MountPreviewRequest,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Preview the directory structure a mount config would produce.

    Returns a tree of directories with object counts, without creating
    the mount. For chain strategies, returns nested tree (capped at 2 levels).
    Caps at 100 objects per folder.
    """
    # Strategy validation is handled by Pydantic field_validator (chain-aware)

    # ── Build scope filter ────────────────────────────────────────────
    resolved_query_text: str | None = None

    if body.scope_query:
        # Resolve saved query IRI to its SPARQL text via async client
        logger.debug("Preview: resolving scope_query %s", body.scope_query)
        safe_scope = safe_iri(body.scope_query)
        q_result = await client.query(
            f"SELECT ?text FROM <{QUERIES_GRAPH}> WHERE {{\n"
            f"  {safe_scope} <{PRED_QUERY_TEXT}> ?text\n"
            f"}}"
        )
        q_bindings = q_result.get("results", {}).get("bindings", [])
        if q_bindings:
            resolved_query_text = str(q_bindings[0]["text"]["value"])
            logger.debug("Preview: resolved scope_query to %d chars", len(resolved_query_text))
        else:
            raise HTTPException(404, "Saved query not found")

    # Build a temporary MountDefinition for scope filter composition
    temp_mount = MountDefinition(
        id="preview",
        name="preview",
        path="preview",
        strategy=body.strategy,
        group_by_property=body.group_by_property,
        date_property=body.date_property,
        sparql_scope=body.sparql_scope or "all",
        scope_query=body.scope_query,
        type_filter=body.type_filter if body.type_filter else None,
        path_template=body.path_template,
    )
    scope_filter = build_scope_filter(temp_mount, resolved_query_text=resolved_query_text)

    # ── Multi-subtree preview ─────────────────────────────────────────
    if body.subtrees:
        specs = [s.to_spec() for s in body.subtrees]
        subtree_dirs: list[dict] = []
        for st in specs:
            st_prev = await compute_subtree_preview(st, client, other_subtrees=specs)
            subtree_dirs.append({
                "name": "/".join(st.static_prefix) or st.name,
                "subtree_name": st.name,
                "file_count": st_prev["total_matches"],
                "satisfiable": st_prev["satisfiable"],
                "children": st_prev["path_preview_tree"],
            })
        return JSONResponse({
            "directories": subtree_dirs,
            "strategy": "multi-subtree",
        })

    # ── Template preview: nested directory tree ───────────────────────
    if temp_mount.is_template:
        tree = await load_template_tree_async(temp_mount, client, scope_filter)
        return JSONResponse({
            "directories": tree.to_preview_directories(),
            "strategy": "template",
            "path_template": temp_mount.effective_path_template,
        })

    # ── Chain preview: nested tree ────────────────────────────────────
    if temp_mount.is_chain:
        chain = temp_mount.strategy_chain
        logger.debug("Preview: chain strategy %s, %d levels", chain, len(chain))
        level0_folders = await _query_strategy_folders(
            client, chain[0], temp_mount, scope_filter
        )
        # Cap preview at 2 levels to avoid expensive queries
        preview_depth = min(len(chain), 2)
        if preview_depth < 2 or len(chain) < 2:
            # Single-level chain or only 1 level to preview
            return JSONResponse({
                "directories": level0_folders,
                "chain": chain,
            })

        # Build nested tree: level-0 folders each get level-1 children
        nested: list[dict] = []
        for l0_folder in level0_folders[:5]:  # cap top-level to 5
            narrowing = build_chain_narrowing_filter(
                chain[0], l0_folder["name"], temp_mount
            )
            combined_scope = scope_filter
            if narrowing:
                combined_scope = f"{scope_filter}\n  {narrowing}" if scope_filter else narrowing
            l1_folders = await _query_strategy_folders(
                client, chain[1], temp_mount, combined_scope
            )
            nested.append({
                "name": l0_folder["name"],
                "file_count": l0_folder.get("file_count", 0),
                "children": l1_folders[:10],  # cap children to 10
            })
        return JSONResponse({
            "directories": nested,
            "chain": chain,
        })

    directories: list[dict] = []

    if body.strategy == "flat":
        # Flat: just count all objects
        result = await client.query(
            f"""
            SELECT (COUNT(DISTINCT ?iri) AS ?count) FROM <{CURRENT_GRAPH}>
            WHERE {{
              ?iri a ?type .
              {scope_filter}
            }}
            """
        )
        count = int(result["results"]["bindings"][0]["count"]["value"]) if result["results"]["bindings"] else 0
        directories.append({"name": "(all files)", "file_count": min(count, 100)})

    elif body.strategy == "by-type":
        # Group by rdf:type
        result = await client.query(
            f"""
            SELECT ?typeLabel (COUNT(DISTINCT ?iri) AS ?count) FROM <{CURRENT_GRAPH}>
            WHERE {{
              ?iri a ?typeIri .
              {scope_filter}
              BIND(REPLACE(STR(?typeIri), ".*[/:#]", "") AS ?typeLabel)
            }}
            GROUP BY ?typeLabel
            ORDER BY ?typeLabel
            LIMIT 50
            """
        )
        for b in result["results"]["bindings"]:
            directories.append({
                "name": b["typeLabel"]["value"],
                "file_count": min(int(b["count"]["value"]), 100),
            })

    elif body.strategy == "by-tag":
        if not body.group_by_property:
            raise HTTPException(400, "by-tag strategy requires group_by_property.")
        safe_prop = safe_iri(body.group_by_property)
        result = await client.query(
            f"""
            SELECT ?tagValue (COUNT(DISTINCT ?iri) AS ?count) FROM <{CURRENT_GRAPH}>
            WHERE {{
              ?iri {safe_prop} ?tagValue .
              {scope_filter}
            }}
            GROUP BY ?tagValue
            ORDER BY ?tagValue
            LIMIT 50
            """
        )
        for b in result["results"]["bindings"]:
            directories.append({
                "name": str(b["tagValue"]["value"]),
                "file_count": min(int(b["count"]["value"]), 100),
            })
        # Check for uncategorized objects
        uncat_result = await client.query(
            f"""
            SELECT (COUNT(DISTINCT ?iri) AS ?count) FROM <{CURRENT_GRAPH}>
            WHERE {{
              ?iri a ?type .
              {scope_filter}
              FILTER NOT EXISTS {{ ?iri {safe_prop} ?val }}
            }}
            """
        )
        uncat_count = int(uncat_result["results"]["bindings"][0]["count"]["value"]) if uncat_result["results"]["bindings"] else 0
        if uncat_count > 0:
            directories.append({
                "name": "_uncategorized",
                "file_count": min(uncat_count, 100),
            })

    elif body.strategy == "by-date":
        if not body.date_property:
            raise HTTPException(400, "by-date strategy requires date_property.")
        safe_date_prop = safe_iri(body.date_property)
        result = await client.query(
            f"""
            SELECT ?year ?month (COUNT(DISTINCT ?iri) AS ?count) FROM <{CURRENT_GRAPH}>
            WHERE {{
              ?iri {safe_date_prop} ?date .
              {scope_filter}
              BIND(YEAR(xsd:dateTime(?date)) AS ?year)
              BIND(MONTH(xsd:dateTime(?date)) AS ?month)
            }}
            GROUP BY ?year ?month
            ORDER BY DESC(?year) DESC(?month)
            LIMIT 50
            """
        )
        month_names = [
            "", "January", "February", "March", "April", "May", "June",
            "July", "August", "September", "October", "November", "December",
        ]
        for b in result["results"]["bindings"]:
            year = b["year"]["value"]
            month_num = int(b["month"]["value"])
            month_label = month_names[month_num] if 1 <= month_num <= 12 else str(month_num)
            directories.append({
                "name": f"{year}/{month_num:02d}-{month_label}",
                "file_count": min(int(b["count"]["value"]), 100),
            })

    elif body.strategy == "by-property":
        if not body.group_by_property:
            raise HTTPException(400, "by-property strategy requires group_by_property.")
        safe_grp_prop = safe_iri(body.group_by_property)
        result = await client.query(
            f"""
            SELECT ?groupValue ?groupLabel (COUNT(DISTINCT ?iri) AS ?count)
            FROM <{CURRENT_GRAPH}>
            WHERE {{
              ?iri {safe_grp_prop} ?groupValue .
              {scope_filter}
              OPTIONAL {{ ?groupValue <http://purl.org/dc/terms/title> ?t }}
              OPTIONAL {{ ?groupValue <http://www.w3.org/2000/01/rdf-schema#label> ?r }}
              BIND(COALESCE(
                ?t, ?r,
                IF(isIRI(?groupValue),
                   REPLACE(STR(?groupValue), ".*[/:#]", ""),
                   STR(?groupValue))
              ) AS ?groupLabel)
            }}
            GROUP BY ?groupValue ?groupLabel
            ORDER BY ?groupLabel
            LIMIT 50
            """
        )
        for b in result["results"]["bindings"]:
            directories.append({
                "name": b["groupLabel"]["value"],
                "file_count": min(int(b["count"]["value"]), 100),
            })

    return JSONResponse({"directories": directories})


async def compute_subtree_preview(
    subtree: SubtreeSpec,
    client: TriplestoreClient,
    *,
    other_subtrees: list[SubtreeSpec] | None = None,
) -> dict:
    """Compute live subtree preview: satisfiability, sample matches, overlaps, collisions."""
    from app.vfs.mount_collections import (
        _build_subtree_sparql,
        _slugify,
        build_subtree_tree_from_bindings,
    )

    sat = subtree.check_satisfiability()
    temp_mount = MountDefinition(
        id="preview",
        name="preview",
        path="preview",
        strategy="multi-subtree",
        subtrees=[subtree],
    )
    sparql = _build_subtree_sparql(temp_mount, subtree)
    result = await client.query(sparql)
    bindings = result.get("results", {}).get("bindings", []) if isinstance(result, dict) else []

    # Fetch extra props if dynamic placeholders present
    extra_props: dict[str, dict[str, list[str]]] = {}
    iris = list(dict.fromkeys(b["iri"]["value"] for b in bindings if b.get("iri", {}).get("value")))
    if iris and ("{" in subtree.dynamic_pattern):
        for i in range(0, min(len(iris), 100), 100):
            chunk = iris[i : i + 100]
            values = " ".join(f"<{iri}>" for iri in chunk)
            p_res = await client.query(
                f"""
                SELECT ?iri ?p ?o FROM <{CURRENT_GRAPH}>
                WHERE {{
                  VALUES ?iri {{ {values} }}
                  ?iri ?p ?o .
                }}
                """
            )
            for pb in (p_res.get("results", {}).get("bindings", []) if isinstance(p_res, dict) else []):
                iri_v = pb.get("iri", {}).get("value", "")
                p_v = pb.get("p", {}).get("value", "")
                o_v = pb.get("o", {}).get("value", "")
                if iri_v and p_v and o_v:
                    extra_props.setdefault(iri_v, {}).setdefault(p_v, []).append(o_v)

    tree = build_subtree_tree_from_bindings(subtree, bindings, extra_props=extra_props)

    # Sample matches (up to 10)
    sample_matches: list[dict] = []
    seen_sample: set[str] = set()
    for b in bindings:
        iri = b["iri"]["value"]
        if iri in seen_sample:
            continue
        seen_sample.add(iri)
        label = b.get("label", {}).get("value", "")
        type_iri = b.get("typeIri", {}).get("value", "")
        paths = tree.paths_by_iri.get(iri, [])
        sample_matches.append({
            "iri": iri,
            "label": label,
            "type_iri": type_iri,
            "projected_path": "/" + paths[0] if paths else "/" + "/".join((*subtree.static_prefix, f"{_slugify(label)}.md")),
        })
        if len(sample_matches) >= 10:
            break

    # Slug collisions: detect folders with multiple IRIs sharing the same base stem
    slug_collisions: list[dict] = []
    for dt, fmap in tree.files_by_dir.items():
        by_base: dict[str, list[tuple[str, str]]] = {}
        for fname, info in fmap.items():
            base = re.sub(r"--[0-9a-f]{6}(?=\.[^.]+$|$)", "", fname)
            by_base.setdefault(base, []).append((fname, info["iri"]))
        for base, items in by_base.items():
            if len(items) > 1:
                dir_prefix = "/".join((*subtree.static_prefix, *dt))
                slug_collisions.append({
                    "base_path": f"/{dir_prefix}/{base}" if dir_prefix else f"/{base}",
                    "count": len(items),
                    "iris": [iri for _, iri in items],
                    "resolved_paths": [
                        f"/{dir_prefix}/{fn}" if dir_prefix else f"/{fn}"
                        for fn, _ in items
                    ],
                })

    # Overlap counts against sibling subtrees
    overlaps: list[dict] = []
    iri_set = set(iris)
    for sib in (other_subtrees or []):
        if sib.name == subtree.name:
            continue
        sib_sparql = _build_subtree_sparql(temp_mount, sib)
        sib_res = await client.query(sib_sparql)
        sib_iris = {
            b["iri"]["value"]
            for b in (sib_res.get("results", {}).get("bindings", []) if isinstance(sib_res, dict) else [])
            if b.get("iri", {}).get("value")
        }
        overlap_count = len(iri_set & sib_iris)
        overlaps.append({
            "subtree_name": sib.name,
            "overlap_count": overlap_count,
        })

    # Path preview tree
    def _dir_preview(dt: tuple[str, ...], depth: int = 0) -> list[dict]:
        if depth > 3:
            return []
        out: list[dict] = []
        for sub in tree.folders_by_dir.get(dt, [])[:25]:
            child_dt = dt + (sub,)
            entry: dict = {
                "name": sub,
                "file_count": len(tree.files_by_dir.get(child_dt, {})),
            }
            children = _dir_preview(child_dt, depth + 1)
            if children:
                entry["children"] = children
            out.append(entry)
        return out

    preview_tree = _dir_preview(())
    if not preview_tree and tree.files_by_dir.get(()):
        preview_tree = [{"name": "/".join(subtree.static_prefix) or "(root)", "file_count": len(tree.files_by_dir.get((), {}))}]

    return {
        "subtree_name": subtree.name,
        "path_pattern": subtree.path_pattern,
        "satisfiable": sat.satisfiable,
        "satisfiability_reason": sat.reason,
        "derived_type": sat.derived_type,
        "derived_properties": sat.derived_properties,
        "is_date_subtree": subtree.is_date_subtree,
        "accepts": list(subtree.accepts),
        "frontmatter_mode": subtree.frontmatter_mode,
        "total_matches": len(iris),
        "sample_matches": sample_matches,
        "overlaps": overlaps,
        "slug_collisions": slug_collisions,
        "path_preview_tree": preview_tree,
    }


@router.post("/mounts/preview-subtree")
async def preview_subtree(
    body: SubtreePreviewRequest,
    user: User = Depends(require_role("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Live preview for a single subtree: satisfiability, sample, overlaps, collisions."""
    try:
        spec = body.subtree.to_spec()
        others = [s.to_spec() for s in body.other_subtrees]
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    if not others and body.mount_id:
        existing = await _get_mount_by_id_async(body.mount_id, client)
        if existing and existing.subtrees:
            others = [s for s in existing.subtrees if s.name != spec.name]

    try:
        data = await compute_subtree_preview(spec, client, other_subtrees=others)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return JSONResponse(data)


@router.post("/blobs/{iri:path}/promote")
async def promote_blob(
    iri: str,
    body: BlobPromoteRequest,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    event_store: EventStore = Depends(get_event_store),
):
    """Promote a blob (``bpkm:File``) by adding a higher ``rdf:type`` without removing ``bpkm:File``."""
    from app.vfs.blobs import promote_blob_type_async

    decoded_iri = unquote(iri)
    try:
        safe_iri(decoded_iri)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        result = await promote_blob_type_async(
            object_iri=decoded_iri,
            target_type=body.type_iri,
            client=client,
            event_store=event_store,
            user_iri=f"urn:sempkm:user:{user.id}",
            user_role=user.role,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    clear_mount_cache()
    return JSONResponse(result)


@router.post("/blobs/{iri:path}/demote")
async def demote_blob(
    iri: str,
    body: BlobPromoteRequest,
    user: User = Depends(require_role_or_api("owner", "member")),
    client: TriplestoreClient = Depends(get_triplestore_client),
    event_store: EventStore = Depends(get_event_store),
):
    """Demote a promoted blob by removing a higher ``rdf:type`` while keeping ``bpkm:File``."""
    from app.vfs.blobs import demote_blob_type_async

    decoded_iri = unquote(iri)
    try:
        safe_iri(decoded_iri)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        result = await demote_blob_type_async(
            object_iri=decoded_iri,
            target_type=body.type_iri,
            client=client,
            event_store=event_store,
            user_iri=f"urn:sempkm:user:{user.id}",
            user_role=user.role,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    clear_mount_cache()
    return JSONResponse(result)


@router.get("/blobs/by-hash/{sha256}")
async def download_blob_by_hash(
    sha256: str,
    filename: str = Query("blob.bin"),
    user: User = Depends(get_current_user),
):
    """Download raw content-addressed blob bytes directly by SHA-256 hex digest."""
    from app.vfs.blobs import guess_mime_type, read_blob

    try:
        data = read_blob(sha256)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    safe_name = re.sub(r'[^a-zA-Z0-9._-]+', '_', filename) or "blob.bin"
    return Response(
        content=data,
        media_type=guess_mime_type(safe_name),
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/blobs/{iri:path}/download")
async def download_blob(
    iri: str,
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """Download raw blob bytes for a ``bpkm:File`` object IRI or SHA-256 hash."""
    from app.vfs.blobs import (
        BPKM_BLOB_REF,
        DCTERMS_FORMAT,
        NFO_FILE_NAME,
        NFO_HAS_HASH,
        guess_mime_type,
        read_blob,
    )

    decoded = unquote(iri)
    # Direct hash download support
    if re.fullmatch(r"[0-9a-fA-F]{64}", decoded):
        try:
            data = read_blob(decoded)
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        return Response(
            content=data,
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": f'attachment; filename="{decoded.lower()}"',
                "X-Content-Type-Options": "nosniff",
            },
        )

    try:
        safe_obj = safe_iri(decoded)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc

    res = await client.query(
        f"""
        SELECT ?p ?o FROM <{CURRENT_GRAPH}>
        WHERE {{
          {safe_obj} ?p ?o .
          VALUES ?p {{
            <{BPKM_BLOB_REF}>
            <{NFO_HAS_HASH}>
            <{NFO_FILE_NAME}>
            <{DCTERMS_FORMAT}>
          }}
        }}
        """
    )
    meta: dict[str, str] = {}
    for b in (res.get("results", {}).get("bindings", []) if isinstance(res, dict) else []):
        meta[b["p"]["value"]] = b["o"]["value"]

    ref = meta.get(BPKM_BLOB_REF) or meta.get(NFO_HAS_HASH)
    if not ref:
        raise HTTPException(404, f"Blob reference not found for {decoded}")

    try:
        data = read_blob(ref)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(404, str(exc)) from exc

    fname = meta.get(NFO_FILE_NAME) or "download.bin"
    safe_name = re.sub(r'[^a-zA-Z0-9._-]+', '_', fname) or "download.bin"
    mime = meta.get(DCTERMS_FORMAT) or guess_mime_type(safe_name)
    return Response(
        content=data,
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{safe_name}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/mounts/properties")
async def list_properties(
    user: User = Depends(get_current_user),
    client: TriplestoreClient = Depends(get_triplestore_client),
):
    """List available properties from SHACL shapes for strategy field dropdowns.

    Returns properties extracted from all shapes graphs, with their IRIs,
    human-readable names, and which types they belong to.
    """
    # First get all model IDs to query their shapes graphs
    models_result = await client.query(
        """
        SELECT DISTINCT ?modelId FROM <urn:sempkm:models>
        WHERE {
          ?model a <urn:sempkm:MentalModel> ;
                 <urn:sempkm:modelId> ?modelId .
        }
        """
    )
    model_ids = [b["modelId"]["value"] for b in models_result["results"]["bindings"]]

    properties: dict[str, dict] = {}  # iri -> {iri, name, types: set}

    for model_id in model_ids:
        shapes_graph = f"urn:sempkm:model:{model_id}:shapes"
        result = await client.query(
            f"""
            PREFIX sh: <http://www.w3.org/ns/shacl#>
            SELECT ?propIri ?propName ?typeLabel
            FROM <{shapes_graph}>
            WHERE {{
              ?shape sh:property ?propShape .
              ?propShape sh:path ?propIri .
              OPTIONAL {{ ?propShape sh:name ?propName }}
              OPTIONAL {{
                ?shape sh:targetClass ?cls .
                BIND(REPLACE(STR(?cls), ".*[/:#]", "") AS ?typeLabel)
              }}
            }}
            """
        )
        for b in result["results"]["bindings"]:
            prop_iri = b["propIri"]["value"]
            prop_name = b.get("propName", {}).get("value")
            type_label = b.get("typeLabel", {}).get("value")

            if prop_iri not in properties:
                # Use sh:name if available, otherwise derive from IRI
                display_name = prop_name or prop_iri.rsplit("/", 1)[-1].rsplit(":", 1)[-1].rsplit("#", 1)[-1]
                properties[prop_iri] = {
                    "iri": prop_iri,
                    "name": display_name,
                    "types": set(),
                }

            if type_label:
                properties[prop_iri]["types"].add(type_label)

    # Convert sets to sorted lists for JSON serialization
    prop_list = []
    for prop in sorted(properties.values(), key=lambda p: p["name"].lower()):
        prop_list.append({
            "iri": prop["iri"],
            "name": prop["name"],
            "types": sorted(prop["types"]),
        })

    return JSONResponse({"properties": prop_list})
