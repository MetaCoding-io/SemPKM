"""Pydantic schemas for Spatial Canvas persistence and enrichment endpoints."""

import json
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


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
    parentId: str | None = None
    color: str | None = None
    detachedFromUri: str | None = None
    shaclChips: list[dict[str, Any]] | None = None
    chipFields: list[str] | None = None
    ghostedInFrames: list[str] | None = None
    parkedInFrameId: str | None = None
    embedConfig: dict[str, Any] | None = None
    typeIri: str | None = None
    typeLabel: str | None = None
    typeIcon: str | None = None
    typeColor: str | None = None
    convoMeta: dict[str, Any] | None = None
    portalSessionId: str | None = None
    portalMeta: dict[str, Any] | None = None
    blockType: str | None = None
    blockConfig: dict[str, Any] | None = None
    file: str | None = None
    subpath: str | None = None
    url: str | None = None
    imageSrc: str | None = None
    zIndex: int | None = None
    locked: bool | None = None
    groupId: str | None = None
    shape: Literal[
        "rectangle",
        "rounded",
        "ellipse",
        "diamond",
        "pill",
        "parallelogram",
        "cylinder",
        "document",
    ] | None = None
    style: dict[str, Any] | None = None
    mimeType: str | None = None
    attachmentId: str | None = None


class CanvasEdge(BaseModel):
    """Additive M-C1 / Stage 3 canvas edge schema."""

    model_config = ConfigDict(extra="allow")

    id: str | None = None
    source: str
    target: str
    label: str | None = None
    predicate: str | None = None
    edgeKind: str | None = None
    inferred: bool | None = None
    mirrored: bool | None = None
    fromSide: str | None = None
    toSide: str | None = None
    fromEnd: str | None = None
    toEnd: str | None = None
    color: str | None = None
    routing: Literal["curved", "straight", "elbow"] | None = None
    waypoints: list[dict[str, float]] | None = None
    labelOffset: float | None = Field(default=None, ge=0.0, le=1.0)
    arrowheads: Literal["none", "end", "both"] | None = None


class CanvasFrame(BaseModel):
    """Additive M-C1 / Stage 3 Smart Frame / visual group container."""

    model_config = ConfigDict(extra="allow")

    id: str
    title: str = ""
    mode: Literal["group", "pull", "push"] = "group"
    x: float = 0
    y: float = 0
    width: float = 400
    height: float = 300
    color: str | None = None
    queryConfig: dict[str, Any] | None = None
    assertConfig: dict[str, Any] | None = None
    collapsed: bool | None = None
    expandedHeight: float | None = None
    parentFrameId: str | None = None
    zIndex: int | None = None
    refreshPolicy: Literal["automatic", "manual", "frozen"] | None = None
    layout: Literal["free", "grid", "kanban", "table", "timeline"] | None = None
    layoutConfig: dict[str, Any] | None = None
    parkingStripIds: list[str] | None = None
    ghostedNodeIds: list[str] | None = None
    keptNodeIds: list[str] | None = None


class CanvasDocument(BaseModel):
    """Additive M-C1 canvas document schema (100% v1 backward compatible)."""

    model_config = ConfigDict(extra="allow")

    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    viewport: dict[str, Any] = Field(default_factory=lambda: {"x": 0, "y": 0, "zoom": 1})
    expandProvenance: dict[str, Any] | None = None
    frames: list[dict[str, Any]] | None = None
    hiddenEdges: list[str] | None = None
    groups: list[dict[str, Any]] | None = None
    schemaVersion: str | None = None
    revision: int | None = None
    styleRules: list[dict[str, Any]] | None = None
    lenses: list[dict[str, Any]] | None = None
    legend: dict[str, Any] | None = None
    cardFields: dict[str, Any] | None = None
    edgeFilter: dict[str, Any] | None = None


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


# ------------------------------------------------------------------
# Stage 3 Spatial Canvas 2.0 + 2.1 API schemas
# ------------------------------------------------------------------


class PredicateSuggestion(BaseModel):
    """A suggested RDF predicate for connecting two canvas nodes."""

    predicate: str
    label: str
    qname: str
    source: Literal["shacl", "rbox", "common"]
    targetClass: str | None = None
    targetClassLabel: str | None = None


class SuggestPredicatesResponse(BaseModel):
    """Response payload for GET /api/canvas/suggest-predicates."""

    predicates: list[PredicateSuggestion] = Field(default_factory=list)


class SmartFramePresetProperty(BaseModel):
    """A SHACL property entry available for Smart Frame pull/push rules."""

    path: str
    label: str
    values: list[str] = Field(default_factory=list)


class SmartFramePresetType(BaseModel):
    """An installed Mental Model type preset for Smart Frame creation."""

    iri: str
    label: str
    icon: str
    color: str
    properties: list[SmartFramePresetProperty] = Field(default_factory=list)


class SmartFramePresetsResponse(BaseModel):
    """Response payload for GET /api/canvas/smart-frame/presets."""

    types: list[SmartFramePresetType] = Field(default_factory=list)


class ShaclChip(BaseModel):
    """Compact scalar property chip rendered on Smart Frame / Meso cards."""

    label: str
    value: str


class SmartFrameQueryRequest(BaseModel):
    """Request payload for POST /api/canvas/smart-frame/query."""

    filterType: str | None = None
    filterProperty: str | None = None
    filterValue: str | None = None
    sparql: str | None = None
    limit: int = Field(default=20, ge=1, le=50)


class SmartFrameNodeEntry(BaseModel):
    """Enriched RDF node returned by a Smart Frame SPARQL Pull query."""

    id: str
    title: str
    typeIri: str | None = None
    typeLabel: str | None = None
    typeIcon: str | None = None
    typeColor: str | None = None
    shaclChips: list[ShaclChip] = Field(default_factory=list)


class SmartFrameQueryResponse(BaseModel):
    """Response payload for POST /api/canvas/smart-frame/query."""

    nodes: list[SmartFrameNodeEntry] = Field(default_factory=list)
    total: int = 0


class SuggestPromotionRequest(BaseModel):
    """Request payload for POST /api/canvas/suggest-promotion."""

    title: str = ""
    markdown: str = ""
    connectedRdfIris: list[str] = Field(default_factory=list, max_length=50)
    targetFrame: dict[str, Any] | None = None
    shape: str | None = None


class PromotionTypeOption(BaseModel):
    """Type choice for ephemeral-to-RDF promotion."""

    iri: str
    label: str
    icon: str
    color: str


class PromotionPropertySuggestion(BaseModel):
    """Prefilled SHACL property field suggestion for promotion."""

    path: str
    label: str
    value: str = ""
    options: list[str] = Field(default_factory=list)


class PromotionEdgeSuggestion(BaseModel):
    """Suggested RDF edge upgrade for a neighbor connected to a draft."""

    targetIri: str
    targetLabel: str
    predicate: str
    predicateLabel: str


class SuggestPromotionResponse(BaseModel):
    """Response payload for POST /api/canvas/suggest-promotion."""

    suggestedType: PromotionTypeOption
    availableTypes: list[PromotionTypeOption] = Field(default_factory=list)
    suggestedProperties: list[PromotionPropertySuggestion] = Field(default_factory=list)
    suggestedEdges: list[PromotionEdgeSuggestion] = Field(default_factory=list)


class InboundSampleSource(BaseModel):
    """A single inbound referencing object for safe demote confirmation."""

    iri: str
    label: str


class InboundCountResponse(BaseModel):
    """Response payload for GET /api/canvas/inbound-count."""

    iri: str
    inboundCount: int = 0
    sampleSources: list[InboundSampleSource] = Field(default_factory=list)


class ExpandFacetItem(BaseModel):
    """A single 1-hop neighbor item inside a predicate-direction facet."""

    iri: str
    label: str
    typeIri: str | None = None
    typeLabel: str | None = None
    typeIcon: str | None = None
    typeColor: str | None = None
    inferred: bool = False


class ExpandFacetGroup(BaseModel):
    """A grouped (predicate, direction) 1-hop neighbor facet."""

    predicate: str
    label: str
    direction: Literal["out", "in"]
    count: int
    items: list[ExpandFacetItem] = Field(default_factory=list)


class ExpandFacetsResponse(BaseModel):
    """Response payload for GET /api/canvas/expand-facets."""

    iri: str
    total: int = 0
    facets: list[ExpandFacetGroup] = Field(default_factory=list)


# ------------------------------------------------------------------
# Stage 4 Spatial Canvas M-C4 API schemas
# ------------------------------------------------------------------


class ConvoTurnRequest(BaseModel):
    """Request payload for POST /api/canvas/convo/turn SSE endpoint."""

    prompt: str = Field(..., min_length=1, max_length=16000)
    wiredNodes: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    history: list[dict[str, Any]] = Field(default_factory=list, max_length=100)
    contextMode: Literal["wired", "canvas", "isolated"] = "wired"
    model: str | None = None
    spawnNodes: bool = True

    @field_validator("prompt")
    @classmethod
    def strip_and_require_prompt(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Prompt must not be empty")
        return cleaned


class JsonCanvasImportRequest(BaseModel):
    """Request payload for POST /api/canvas/sessions/import-jsoncanvas."""

    name: str = Field(..., min_length=1, max_length=100)
    jsonCanvas: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def strip_and_require_import_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Canvas name must not be empty")
        return cleaned


class JsonCanvasImportResponse(BaseModel):
    """Response payload for POST /api/canvas/sessions/import-jsoncanvas."""

    session_id: str
    name: str
    node_count: int = 0
    edge_count: int = 0
    frame_count: int = 0


MAX_SHELF_PAYLOAD_BYTES = 256 * 1024


class CanvasShelfPayload(BaseModel):
    """Cross-Canvas Shelf items staged for reuse across canvases."""

    items: list[dict[str, Any]] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def validate_serialized_size(self) -> "CanvasShelfPayload":
        serialized = json.dumps(
            {"items": self.items},
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        ).encode("utf-8")
        if len(serialized) > MAX_SHELF_PAYLOAD_BYTES:
            raise ValueError(
                f"Shelf payload serialized size ({len(serialized)} bytes) exceeds "
                f"maximum allowed {MAX_SHELF_PAYLOAD_BYTES} bytes"
            )
        return self


# ------------------------------------------------------------------
# Spatial Canvas v3.0 Freeform Vocabulary (Pillar B) schemas
# ------------------------------------------------------------------


class ProtoShapeEntry(BaseModel):
    """Mapping from a canvas shape primitive to an installed or heuristic RDF type."""

    shape: str
    typeIri: str
    typeLabel: str
    typeIcon: str = "shapes"
    typeColor: str = "var(--color-accent)"
    source: Literal["ontology", "heuristic"] = "heuristic"


class ProtoShapesResponse(BaseModel):
    """Response payload for GET /api/canvas/proto-shapes."""

    shapes: list[ProtoShapeEntry] = Field(default_factory=list)


class AttachmentUploadResponse(BaseModel):
    """Response payload for POST /api/canvas/attachments."""

    attachmentId: str
    filename: str
    mimeType: str
    sizeBytes: int
    url: str


# ------------------------------------------------------------------
# Spatial Canvas v3.0-3 Semantic Lens (Pillar C / NG-3) schemas
# ------------------------------------------------------------------


class StyleRuleCondition(BaseModel):
    """Condition predicate for a data-driven canvas style rule."""

    model_config = ConfigDict(extra="allow")

    kind: Literal[
        "type",
        "property_test",
        "degree",
        "frame_membership",
        "shacl_violation",
        "sparql_ask",
    ]
    typeIri: str | None = None
    propertyPath: str | None = None
    op: str | None = None
    value: Any = None
    threshold: int | None = None
    direction: Literal["any", "in", "out"] | None = None
    frameId: str | None = None
    frameTitle: str | None = None
    severity: Literal["any", "Violation", "Warning", "Info"] | None = None
    sparql: str | None = None


class StyleRuleChannels(BaseModel):
    """Visual styling channels applied when a style rule matches."""

    model_config = ConfigDict(extra="allow")

    fill: str | None = None
    border: str | None = None
    badge: str | None = None
    icon: str | None = None
    shape: str | None = None
    opacity: float | None = Field(default=None, ge=0.0, le=1.0)
    edgeStyle: Literal["solid", "dashed", "dotted", "bold", "muted"] | None = None


class CanvasStyleRule(BaseModel):
    """A named, togglable data-driven conditional formatting rule."""

    model_config = ConfigDict(extra="allow")

    id: str = Field(..., min_length=1, max_length=120)
    name: str = Field(..., min_length=1, max_length=160)
    lensName: str | None = None
    enabled: bool = True
    target: Literal["node", "edge", "both"] = "node"
    condition: StyleRuleCondition
    channels: StyleRuleChannels = Field(default_factory=StyleRuleChannels)
    priority: int = 0


class CanvasLens(BaseModel):
    """A named lens grouping/activating one or more style rules or filters."""

    model_config = ConfigDict(extra="allow")

    id: str = Field(..., min_length=1, max_length=120)
    name: str = Field(..., min_length=1, max_length=120)
    enabled: bool = False
    description: str | None = None
    ruleIds: list[str] = Field(default_factory=list)
    builtIn: bool | None = None


class EvaluateRulesRequest(BaseModel):
    """Request payload for POST /api/canvas/{canvas_id}/evaluate-rules."""

    model_config = ConfigDict(extra="allow")

    document: dict[str, Any] | None = None
    styleRules: list[dict[str, Any]] | None = None
    activeLensNames: list[str] | None = None


class RuleMatchSummary(BaseModel):
    """Evaluation summary and live match count for a single style rule."""

    ruleId: str
    name: str
    lensName: str | None = None
    enabled: bool = True
    matchCount: int = 0
    matchedNodeIds: list[str] = Field(default_factory=list)
    matchedEdgeIds: list[str] = Field(default_factory=list)
    error: str | None = None


class EvaluateRulesResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/evaluate-rules."""

    canvas_id: str
    nodeStyles: dict[str, dict[str, Any]] = Field(default_factory=dict)
    edgeStyles: dict[str, dict[str, Any]] = Field(default_factory=dict)
    ruleResults: list[RuleMatchSummary] = Field(default_factory=list)
    legend: list[dict[str, Any]] = Field(default_factory=list)


class NodesPropertiesRequest(BaseModel):
    """Request payload for POST /api/canvas/nodes-properties."""

    iris: list[str] = Field(default_factory=list, max_length=200)


class NodePropertyEntry(BaseModel):
    """Compact property entry for configurable card chips & progress bars."""

    path: str
    label: str
    value: str
    datatype: str | None = None
    numericValue: float | None = None
    source: Literal["current", "inferred"] = "current"


class NodesPropertiesResponse(BaseModel):
    """Response payload for POST /api/canvas/nodes-properties."""

    propertiesByIri: dict[str, list[NodePropertyEntry]] = Field(default_factory=dict)
    availablePropertiesByType: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
