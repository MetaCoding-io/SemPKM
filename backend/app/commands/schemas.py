"""Pydantic v2 models for the SemPKM command API.

Uses discriminated unions on the `command` field to route requests to
the correct handler. Supports both single command and batch (array)
request payloads, normalizing both to a list internally.
"""

from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, Field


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
