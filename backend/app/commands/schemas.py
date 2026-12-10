"""Pydantic v2 models for the SemPKM command API.

Uses discriminated unions on the `command` field to route requests to
the correct handler. Supports both single command and batch (array)
request payloads, normalizing both to a list internally.
"""

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, Field, model_validator


# --- Parameter models ---


class ObjectCreateParams(BaseModel):
    """Parameters for creating a new object."""

    type: str  # RDF type: full IRI (e.g. "urn:sempkm:model:basic-pkm:Note") or local name ("Note")
    iri: str | None = None  # Optional deterministic IRI; minted from type/slug if omitted
    slug: str | None = None  # Optional human-readable slug; UUID fallback
    properties: dict[str, Any] = {}  # predicate -> value pairs (compact IRI or full)


class ObjectUpsertParams(BaseModel):
    """Parameters for idempotently creating or updating an object at a deterministic IRI."""

    iri: str  # Required deterministic object IRI
    type: str  # RDF type: full IRI (e.g. "urn:sempkm:model:basic-pkm:Note") or local name ("Note")
    properties: dict[str, Any] = {}  # predicate -> value pairs (replaces specified predicates)


class ObjectPatchParams(BaseModel):
    """Parameters for patching an existing object's properties."""

    iri: str  # The object IRI to patch
    properties: dict[str, Any]  # predicate -> new value (only specified predicates updated)


class ObjectDeleteParams(BaseModel):
    """Parameters for deleting an existing object and its materialized triples."""

    iri: str = Field(min_length=1)  # The object IRI to delete (supports @slot:<name>)


class BodySetParams(BaseModel):
    """Parameters for setting an object's Markdown body."""

    iri: str  # The object IRI
    body: str  # Markdown content
    predicate: str | None = None  # Optional override; defaults to sempkm:body
    expected_hash: str | None = None  # Optional SHA-256 hex for optimistic concurrency
    if_match: str | None = None  # Optional alias (supports ETag-style quoted SHA-256 hex)


class BodyDiffParams(BaseModel):
    """Parameters for storing an incremental body diff."""

    iri: str  # The object IRI
    body: str  # Full new body content (for materialization)
    diff_text: str  # Unified diff string (for event storage)
    predicate: str | None = None  # Optional override; defaults to sempkm:body
    expected_hash: str | None = None  # Optional SHA-256 hex for optimistic concurrency
    if_match: str | None = None  # Optional alias (supports ETag-style quoted SHA-256 hex)


class EdgeCreateParams(BaseModel):
    """Parameters for creating a typed edge between objects."""

    source: str  # Source object IRI
    target: str  # Target object IRI
    predicate: str  # Relationship type IRI or compact form
    properties: dict[str, Any] = {}  # Optional edge annotations


class EdgePatchParams(BaseModel):
    """Parameters for patching edge annotation properties."""

    iri: str  # Edge resource IRI
    properties: dict[str, Any]  # Updated edge annotations


# --- Command models (discriminated union) ---


class ObjectCreateCommand(BaseModel):
    """Create a new object."""

    command: Literal["object.create"]
    params: ObjectCreateParams
    slot: str | None = None  # Optional slot name for batch IRI resolution


class ObjectUpsertCommand(BaseModel):
    """Idempotently create or update an object at a deterministic IRI."""

    command: Literal["object.upsert"]
    params: ObjectUpsertParams
    slot: str | None = None  # Optional slot name for batch IRI resolution


class ObjectPatchCommand(BaseModel):
    """Patch an existing object's properties."""

    command: Literal["object.patch"]
    params: ObjectPatchParams


class ObjectDeleteCommand(BaseModel):
    """Delete an existing object and record a reversible event."""

    command: Literal["object.delete"]
    params: ObjectDeleteParams


class BodySetCommand(BaseModel):
    """Set an object's Markdown body."""

    command: Literal["body.set"]
    params: BodySetParams


class BodyDiffCommand(BaseModel):
    """Store an incremental body diff."""

    command: Literal["body.diff"]
    params: BodyDiffParams


class EdgeCreateCommand(BaseModel):
    """Create a typed edge between objects."""

    command: Literal["edge.create"]
    params: EdgeCreateParams


class EdgePatchCommand(BaseModel):
    """Patch edge annotation properties."""

    command: Literal["edge.patch"]
    params: EdgePatchParams


# Discriminated union type
Command = Annotated[
    Union[
        ObjectCreateCommand,
        ObjectUpsertCommand,
        ObjectPatchCommand,
        ObjectDeleteCommand,
        BodySetCommand,
        BodyDiffCommand,
        EdgeCreateCommand,
        EdgePatchCommand,
    ],
    Field(discriminator="command"),
]


# --- Request / Response models ---


class CommandResult(BaseModel):
    """Result of a single command execution."""

    iri: str  # The IRI of the created/modified resource
    event_iri: str  # The event graph IRI
    command: str  # The command type that was executed


class CommandResponse(BaseModel):
    """Response for the POST /api/commands endpoint."""

    results: list[CommandResult]
    event_iri: str  # The shared event graph IRI
    timestamp: str  # ISO 8601 timestamp
    idempotent_replay: bool = False


# --- Agent principals & SHACL-constrained command grants (GH #114) ---


class AgentPrincipalCreate(BaseModel):
    """Request to register a new agent/service principal."""

    agent_iri: str = Field(min_length=1, max_length=512)
    name: str = Field(min_length=1, max_length=255)
    principal_type: Literal["agent", "app", "service"] = "agent"
    delegator_user_id: str | None = None
    delegator_user_iri: str | None = None
    rate_limit: str | None = Field(default=None, max_length=64)
    issue_token: bool = True


class AgentPrincipalResponse(BaseModel):
    """Public metadata for a registered agent principal (never exposes token_hash)."""

    id: str
    agent_iri: str
    name: str
    principal_type: str
    delegator_user_id: str | None = None
    delegator_user_iri: str | None = None
    rate_limit: str | None = None
    enabled: bool
    revoked_at: str | None = None
    created_at: str | None = None


class AgentPrincipalCreateResponse(AgentPrincipalResponse):
    """Response when creating or rotating a principal token (plaintext shown once)."""

    token: str | None = None


class CommandGrantCreate(BaseModel):
    """Request to create a server-side SHACL-constrained command grant."""

    principal_id: str | None = None
    agent_iri: str | None = None
    name: str = ""
    description: str | None = None
    plan_iri: str | None = None
    delegator_user_id: str | None = None
    delegator_user_iri: str | None = None
    allowed_commands: list[str] = Field(default_factory=list)
    target_graph: str | None = None
    allowed_target_classes: list[str] = Field(default_factory=list)
    permitted_predicates: list[str] = Field(default_factory=list)
    effect_class: Literal["reversible", "non-destructive", "any", "observe", "propose"] = "reversible"
    max_budget: int | None = Field(default=None, ge=0)
    expires_at: str | None = None
    shacl_shape_turtle: str | None = None
    enabled: bool = True


class CommandGrantUpdate(BaseModel):
    """Request to update/top-up/toggle an existing command grant."""

    name: str | None = None
    description: str | None = None
    plan_iri: str | None = None
    allowed_commands: list[str] | None = None
    target_graph: str | None = None
    allowed_target_classes: list[str] | None = None
    permitted_predicates: list[str] | None = None
    effect_class: Literal["reversible", "non-destructive", "any", "observe", "propose"] | None = None
    max_budget: int | None = Field(default=None, ge=0)
    remaining_budget: int | None = Field(default=None, ge=0)
    expires_at: str | None = None
    shacl_shape_turtle: str | None = None
    enabled: bool | None = None


class CommandGrantResponse(BaseModel):
    """Serialized view of a command grant and its remaining budget."""

    id: str
    grant_iri: str
    principal_id: str
    agent_iri: str
    delegator_user_id: str | None = None
    delegator_user_iri: str
    name: str
    description: str | None = None
    plan_iri: str | None = None
    allowed_commands: list[str]
    target_graph: str | None = None
    allowed_target_classes: list[str]
    permitted_predicates: list[str]
    effect_class: str
    max_budget: int | None = None
    remaining_budget: int | None = None
    expires_at: str | None = None
    shacl_shape_turtle: str | None = None
    enabled: bool
    revoked_at: str | None = None
    created_at: str | None = None


class GrantViolation(BaseModel):
    """Structured detail for a single failed grant constraint check."""

    constraint: str
    message: str
    command_index: int | None = None
    command: str | None = None
    subject_iri: str | None = None
    actual: Any = None
    allowed: Any = None


# --- Immutable command approvals (GH #116) ---

AutonomyLevel = Literal["autonomous_reversible", "approval_required"]
ApprovalStatus = Literal[
    "pending", "approved", "rejected", "expired", "stale", "executed"
]


class CommandApprovalCreate(BaseModel):
    """Request to propose an immutable command or batch for approval/execution."""

    commands: dict[str, Any] | list[dict[str, Any]]
    target_graph: str | None = None
    read_set_iris: list[str] = Field(default_factory=list)
    behavior_iri: str | None = Field(default=None, max_length=512)
    run_id: str | None = Field(default=None, max_length=255)
    run_version: str | None = Field(default=None, max_length=128)
    capability_snapshot: dict[str, Any] = Field(default_factory=dict)
    autonomy_level: AutonomyLevel = "approval_required"
    max_executions: int = Field(default=1, ge=1, le=100)
    expires_at: str | None = None
    expires_in_seconds: int | None = Field(default=None, ge=1, le=31_536_000)

    @model_validator(mode="before")
    @classmethod
    def _normalize_single_command(cls, data: Any) -> Any:
        if isinstance(data, dict) and "commands" not in data and "command" in data:
            cmd_obj = {"command": data["command"], "params": data.get("params", {})}
            if "slot" in data:
                cmd_obj["slot"] = data["slot"]
            normalized = {
                k: v for k, v in data.items() if k not in ("command", "params", "slot")
            }
            normalized["commands"] = [cmd_obj]
            return normalized
        return data


class CommandApprovalDecisionRequest(BaseModel):
    """Optional metadata when approving or rejecting a proposed command approval."""

    reason: str | None = Field(default=None, max_length=2000)
    expected_payload_hash: str | None = Field(default=None, max_length=64)


class CommandApprovalExecuteRequest(BaseModel):
    """Optional payload verification & idempotency parameters when executing an approval."""

    commands: dict[str, Any] | list[dict[str, Any]] | None = None
    target_graph: str | None = None
    expected_payload_hash: str | None = Field(default=None, max_length=64)
    idempotency_key: str | None = Field(default=None, max_length=512)


class CommandApprovalResponse(BaseModel):
    """Serialized view of an immutable command approval."""

    id: str
    approval_iri: str
    commands: list[dict[str, Any]]
    payload_hash: str
    target_graph: str | None = None
    target_iris: list[str]
    precondition_sequence: int
    precondition_hash: str
    behavior_iri: str | None = None
    run_id: str | None = None
    run_version: str | None = None
    capability_snapshot: dict[str, Any]
    requesting_principal: str
    delegator_user_iri: str | None = None
    approving_user_id: str | None = None
    approving_user_iri: str | None = None
    decision_reason: str | None = None
    autonomy_level: str
    status: str
    max_executions: int
    execution_count: int
    expires_at: str | None = None
    approved_at: str | None = None
    rejected_at: str | None = None
    executed_at: str | None = None
    last_event_iri: str | None = None
    undo_metadata: dict[str, Any] | None = None
    prov_activity_iri: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class CommandApprovalExecuteResponse(BaseModel):
    """Response returned when executing a command approval."""

    approval: CommandApprovalResponse
    results: list[CommandResult]
    event_iri: str
    timestamp: str
    idempotent_replay: bool = False
    undo_metadata: dict[str, Any]
