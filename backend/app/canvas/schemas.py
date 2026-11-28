"""Pydantic schemas for Spatial Canvas persistence and enrichment endpoints."""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CanvasViewport(BaseModel):
    """Canvas pan/zoom viewport state."""

    model_config = ConfigDict(extra="allow")

    x: float = 0
    y: float = 0
    zoom: float = 1


class CanvasNode(BaseModel):
    """Additive M-C1 canvas node schema (strict superset of v1 nodes).

    Optional fields default to None and should be omitted via
    ``model_dump(exclude_none=True)`` on regular RDF nodes to preserve v1
    serialization invariants.
    """

    model_config = ConfigDict(extra="allow")

    id: str
    x: float = 0
    y: float = 0
    title: str = ""
    uri: str = ""
    markdown: str | None = None
    collapsed: bool | None = None
    width: float | None = None
    height: float | None = None
    showProperties: bool | None = None
    marginNotes: str | None = None
    storage: str | None = None
    nodeType: str | None = None
    embedConfig: dict[str, Any] | None = None
    typeIri: str | None = None
    typeLabel: str | None = None
    typeIcon: str | None = None
    typeColor: str | None = None


class CanvasEdge(BaseModel):
    """Additive M-C1 canvas edge schema."""

    model_config = ConfigDict(extra="allow")

    id: str | None = None
    source: str
    target: str
    label: str | None = None
    predicate: str | None = None
    inferred: bool | None = None
    mirrored: bool | None = None


class CanvasFrame(BaseModel):
    """Additive M-C1 Smart Frame / visual group container."""

    model_config = ConfigDict(extra="allow")

    id: str
    title: str = ""
    mode: str = "group"
    x: float = 0
    y: float = 0
    width: float = 400
    height: float = 300
    color: str | None = None


class CanvasDocument(BaseModel):
    """Additive M-C1 canvas document schema (100% v1 backward compatible)."""

    model_config = ConfigDict(extra="allow")

    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    viewport: dict[str, Any] = Field(default_factory=lambda: {"x": 0, "y": 0, "zoom": 1})
    expandProvenance: dict[str, Any] | None = None
    frames: list[dict[str, Any]] | None = None
    schemaVersion: str | None = None
    revision: int | None = None


class CanvasPutBody(BaseModel):
    """Request body for saving a canvas document."""

    document: dict[str, Any] = Field(default_factory=dict)
    revision: int | None = None


class CanvasResponse(BaseModel):
    """Response payload for canvas load/save endpoints."""

    canvas_id: str
    document: dict[str, Any]
    updated_at: str | None = None
    revision: int | None = None


class SessionCreateBody(BaseModel):
    """Request body for creating a named canvas session."""

    name: str = Field(..., min_length=1, max_length=100)
    document: dict[str, Any] = Field(default_factory=dict)


class SessionRenameBody(BaseModel):
    """Request body for renaming an existing canvas session."""

    name: str = Field(..., min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def strip_and_require_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Session name must not be empty")
        return cleaned


class SessionRenameResponse(BaseModel):
    """Response payload for renaming a canvas session."""

    session_id: str
    id: str
    name: str
    updated_at: str | None = None


class SessionEntry(BaseModel):
    """A single saved canvas session."""

    id: str
    name: str
    updated_at: str | None = None


class SessionListResponse(BaseModel):
    """Response for listing canvas sessions."""

    sessions: list[SessionEntry]
    active_session_id: str | None = None


class WikilinkResolveRequest(BaseModel):
    """Request body for resolving wiki-link titles to IRIs."""

    titles: list[str] = Field(
        ..., max_length=50, description="Wiki-link display text to resolve to IRIs"
    )


class WikilinkResolveResponse(BaseModel):
    """Response for wiki-link title resolution."""

    resolved: dict[str, str | None]  # {title: iri_or_null}


class BatchEdgesRequest(BaseModel):
    """Request body for discovering edges between a set of IRIs."""

    iris: list[str] = Field(
        ..., min_length=1, max_length=100, description="IRIs to find edges between"
    )


class BatchEdge(BaseModel):
    """A single edge between two IRIs."""

    source: str
    target: str
    predicate: str
    predicate_label: str
    inferred: bool = False
    mirrored: bool = False


class BatchEdgesResponse(BaseModel):
    """Response for batch edge discovery."""

    edges: list[BatchEdge]


class NodesMetaRequest(BaseModel):
    """Request body for batch node semantic metadata hydration."""

    iris: list[str] = Field(
        default_factory=list,
        max_length=200,
        description="Node IRIs to enrich with type, label, icon, and color metadata",
    )


class NodeMetaEntry(BaseModel):
    """Semantic type metadata for a single RDF node."""

    iri: str
    typeIri: str | None = None
    typeLabel: str | None = None
    typeIcon: str | None = None
    typeColor: str | None = None


class NodesMetaResponse(BaseModel):
    """Response payload for batch node semantic metadata."""

    nodes: dict[str, NodeMetaEntry] = Field(default_factory=dict)
