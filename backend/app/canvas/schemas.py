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
    tentativeFrameIds: list[str] | None = None
    extractedProperties: list[dict[str, Any]] | None = None
    pinned: bool | None = None
    discourseRole: str | None = None
    # Pillar F / NG-5 fields (Source Excerpts, Narrow-to-Section, Tentative AI ops)
    sourcePointer: dict[str, Any] | None = None
    sectionHeading: str | None = None
    tentative: bool | None = None
    provenance: str | None = None
    tentativeBatchId: str | None = None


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
    tentative: bool | None = None
    provenance: str | None = None
    batchId: str | None = None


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
    tentative: bool | None = None
    provenance: str | None = None
    lensMode: Literal["extract_claims", "find_counter_evidence"] | None = None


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
    trails: list[dict[str, Any]] | None = None
    patterns: list[dict[str, Any]] | None = None
    focusQuestion: dict[str, Any] | str | None = None
    opLog: list[dict[str, Any]] | None = None
    inkStrokes: list[dict[str, Any]] | None = None
    dismissedNudges: list[str] | None = None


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


# ------------------------------------------------------------------
# Spatial Canvas v3.0-4 Formalize & Narrate (Pillars D & E / NG-4)
# ------------------------------------------------------------------


class StructureLensRequest(BaseModel):
    """Request payload for POST /api/canvas/{canvas_id}/structure-lens."""

    model_config = ConfigDict(extra="allow")

    document: dict[str, Any] | None = None


class StructureCandidate(BaseModel):
    """A spatially detected structure candidate (list, stack, or proximity cluster)."""

    id: str
    kind: Literal["vertical_stack", "horizontal_stack", "spatial_list", "proximity_cluster"]
    label: str
    nodeIds: list[str] = Field(default_factory=list)
    bounds: dict[str, float] = Field(default_factory=dict)
    suggestedFrameTitle: str = ""
    suggestedPredicate: str | None = None
    suggestedPredicateLabel: str | None = None
    proposedEdges: list[dict[str, Any]] = Field(default_factory=list)
    suggestedActions: list[str] = Field(default_factory=list)


class StructureLensResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/structure-lens."""

    canvas_id: str
    candidates: list[StructureCandidate] = Field(default_factory=list)
    summary: dict[str, int] = Field(default_factory=dict)


class StructureAcceptRequest(BaseModel):
    """Commit a detected structure candidate as a frame, ordering, and/or atomic edge batch."""

    candidateId: str | None = None
    action: Literal["frame", "ordering", "edge.create", "all"] = "all"
    nodeIds: list[str] = Field(default_factory=list)
    bounds: dict[str, float] | None = None
    frameTitle: str | None = None
    predicate: str | None = None
    edges: list[dict[str, Any]] = Field(default_factory=list)
    document: dict[str, Any] | None = None


class StructureAcceptResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/structure-lens/accept."""

    canvas_id: str
    action: str
    frame: dict[str, Any] | None = None
    ordering: list[str] = Field(default_factory=list)
    createdEdges: list[dict[str, Any]] = Field(default_factory=list)
    event_iri: str | None = None


class BatchPromoteRequest(BaseModel):
    """Request payload for POST /api/canvas/{canvas_id}/batch-promote."""

    nodeIds: list[str] | None = None
    frameId: str | None = None
    typeIri: str = Field(..., min_length=1)
    defaultProperties: dict[str, Any] = Field(default_factory=dict)
    upgradeEdges: bool = True
    document: dict[str, Any] | None = None


class BatchPromoteResultEntry(BaseModel):
    """Single promoted node mapping returned by batch-promote."""

    nodeId: str
    iri: str
    title: str
    typeIri: str


class BatchPromoteResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/batch-promote."""

    canvas_id: str
    event_iri: str | None = None
    count: int = 0
    promoted: list[BatchPromoteResultEntry] = Field(default_factory=list)
    upgradedEdges: int = 0


class ExtractPropertyRequest(BaseModel):
    """Request payload for POST /api/canvas/{canvas_id}/extract-property."""

    nodeId: str = Field(..., min_length=1)
    selectedText: str = Field(..., min_length=1, max_length=2000)
    propertyPath: str = Field(..., min_length=1)
    propertyLabel: str | None = None
    datatype: str | None = None
    value: str | None = None


class ExtractedPropertyChip(BaseModel):
    """Typed property chip extracted onto a draft card without full promotion."""

    path: str
    label: str
    value: str
    datatype: str = "xsd:string"
    extractedFromText: str


class ExtractPropertyResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/extract-property."""

    canvas_id: str
    nodeId: str
    promoted: bool = False
    chip: ExtractedPropertyChip
    extractedProperties: list[ExtractedPropertyChip] = Field(default_factory=list)


class GraphDiffItem(BaseModel):
    """A single implication on the canvas not yet asserted in urn:sempkm:current."""

    id: str
    diffKind: Literal["unpromoted_node", "untyped_edge", "tentative_frame_assertion"]
    title: str
    detail: str = ""
    nodeId: str | None = None
    edgeId: str | None = None
    frameId: str | None = None
    source: str | None = None
    target: str | None = None
    suggestedTypeIri: str | None = None
    suggestedPredicate: str | None = None
    propertyPath: str | None = None
    propertyLabel: str | None = None
    propertyValue: str | None = None
    status: str = "pending"


class GraphDiffRequest(BaseModel):
    """Optional live canvas document for POST /api/canvas/{canvas_id}/graph-diff."""

    document: dict[str, Any] | None = None


class GraphDiffResponse(BaseModel):
    """Response payload for GET/POST /api/canvas/{canvas_id}/graph-diff."""

    canvas_id: str
    totalCount: int = 0
    counts: dict[str, int] = Field(default_factory=dict)
    items: list[GraphDiffItem] = Field(default_factory=list)


class GraphDiffCommitRequest(BaseModel):
    """Selective commit of Assert-vs-Graph diff items."""

    itemIds: list[str] = Field(default_factory=list)
    document: dict[str, Any] | None = None
    defaultTypeIri: str = "urn:sempkm:model:basic-pkm:Note"
    defaultPredicate: str = "http://purl.org/dc/terms/references"


class GraphDiffCommitResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/graph-diff/commit."""

    canvas_id: str
    committedCount: int = 0
    event_iri: str | None = None
    promoted: list[BatchPromoteResultEntry] = Field(default_factory=list)
    upgradedEdgeIds: list[str] = Field(default_factory=list)
    assertedMembers: list[dict[str, Any]] = Field(default_factory=list)


class DiscoursePresetRequest(BaseModel):
    """Request payload for POST /api/canvas/presets/discourse."""

    name: str = Field(default="Discourse Synthesis", min_length=1, max_length=100)
    focusQuestion: str = Field(
        default="What is the core question this synthesis addresses?",
        min_length=1,
        max_length=500,
    )


class DiscoursePresetResponse(BaseModel):
    """Response payload for POST /api/canvas/presets/discourse."""

    session_id: str
    name: str
    revision: int = 1
    document: dict[str, Any] = Field(default_factory=dict)


class PatternDetectRequest(BaseModel):
    """Request payload for POST /api/canvas/{canvas_id}/patterns/detect."""

    document: dict[str, Any] | None = None


class PatternDetectResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/patterns/detect."""

    canvas_id: str
    patterns: list[dict[str, Any]] = Field(default_factory=list)


class TrailStop(BaseModel):
    """A single ordered stop on a Narrative Trail."""

    model_config = ConfigDict(extra="allow")

    id: str = Field(..., min_length=1, max_length=120)
    targetNodeOrFrameId: str = Field(..., min_length=1)
    targetType: Literal["node", "frame"] = "node"
    viewport: dict[str, Any] = Field(default_factory=lambda: {"x": 0, "y": 0, "zoom": 1})
    narration: str = ""
    branchToTrailId: str | None = None
    branchLabel: str | None = None


class CanvasTrail(BaseModel):
    """A named, ordered, branching Narrative Trail persisted in canvas + RDF."""

    model_config = ConfigDict(extra="allow")

    id: str = Field(..., min_length=1, max_length=120)
    title: str = Field(..., min_length=1, max_length=160)
    description: str = ""
    stops: list[TrailStop] = Field(default_factory=list)
    createdAt: str | None = None
    updatedAt: str | None = None
    rdfIri: str | None = None


class TrailCreateRequest(BaseModel):
    """Request payload for POST /api/canvas/{canvas_id}/trails."""

    id: str | None = None
    title: str = Field(..., min_length=1, max_length=160)
    description: str = ""
    stops: list[TrailStop] = Field(default_factory=list)


class TrailUpdateRequest(BaseModel):
    """Request payload for PATCH /api/canvas/{canvas_id}/trails/{trail_id}."""

    title: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = None
    stops: list[TrailStop] | None = None


class TrailListResponse(BaseModel):
    """Response payload for GET /api/canvas/{canvas_id}/trails."""

    canvas_id: str
    trails: list[dict[str, Any]] = Field(default_factory=list)


class TrailMutationResponse(BaseModel):
    """Response payload for trail create/update/delete."""

    canvas_id: str
    trail: dict[str, Any] | None = None
    trails: list[dict[str, Any]] = Field(default_factory=list)
    revision: int | None = None
    rdfSynced: bool = False


class LinearizeRequest(BaseModel):
    """Request payload for POST /api/canvas/{canvas_id}/linearize."""

    sourceType: Literal["trail", "frame", "selection", "canvas"] = "canvas"
    trailId: str | None = None
    frameId: str | None = None
    nodeIds: list[str] | None = None
    title: str | None = None
    saveAsDraftNote: bool = False
    noteTypeIri: str = "urn:sempkm:model:basic-pkm:Note"
    document: dict[str, Any] | None = None


class LinearizeResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/linearize."""

    canvas_id: str
    title: str
    markdown: str
    itemCount: int = 0
    backReferences: list[dict[str, str]] = Field(default_factory=list)
    savedNoteIri: str | None = None
    event_iri: str | None = None


class OutlineToTreeRequest(BaseModel):
    """Request payload for POST /api/canvas/{canvas_id}/outline-to-tree."""

    markdown: str = Field(..., min_length=1, max_length=50000)
    originX: float = 96
    originY: float = 96
    edgeKind: Literal["annotation", "mindmap-branch"] = "annotation"


class OutlineToTreeResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/outline-to-tree."""

    canvas_id: str
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    rootIds: list[str] = Field(default_factory=list)


class SnapshotCreateRequest(BaseModel):
    """Request payload for POST /api/canvas/{canvas_id}/snapshots."""

    name: str = Field(..., min_length=1, max_length=120)
    document: dict[str, Any] | None = None


class SnapshotSummary(BaseModel):
    """Immutable canvas snapshot summary."""

    id: str
    name: str
    created_at: str
    revision: int = 0
    node_count: int = 0
    edge_count: int = 0


class SnapshotListResponse(BaseModel):
    """Response payload for GET /api/canvas/{canvas_id}/snapshots."""

    canvas_id: str
    snapshots: list[SnapshotSummary] = Field(default_factory=list)


class SnapshotCreateResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/snapshots."""

    canvas_id: str
    snapshot: SnapshotSummary


class SnapshotRestoreResponse(BaseModel):
    """Response payload for GET/POST /api/canvas/{canvas_id}/snapshots/{snap_id}/restore."""

    canvas_id: str
    snapshot: SnapshotSummary
    document: dict[str, Any] = Field(default_factory=dict)
    previous_document: dict[str, Any] | None = None
    revision: int | None = None


class SinceLastVisitResponse(BaseModel):
    """Response payload for GET /api/canvas/{canvas_id}/since-last-visit."""

    canvas_id: str
    hasBaseline: bool = False
    visitedAt: str | None = None
    addedNodeIds: list[str] = Field(default_factory=list)
    removedNodeIds: list[str] = Field(default_factory=list)
    movedNodes: list[dict[str, Any]] = Field(default_factory=list)
    promotedNodeIds: list[str] = Field(default_factory=list)
    summary: dict[str, int] = Field(default_factory=dict)


# ------------------------------------------------------------------
# Spatial Canvas v3.0-5 Pillar F & NG-5 Later API schemas
# ------------------------------------------------------------------


class SourcePointer(BaseModel):
    """Exact source span / annotation pointer attached to a canvas card."""

    model_config = ConfigDict(extra="allow")

    sourceUri: str = ""
    selectorExact: str | None = None
    selectorPrefix: str | None = None
    selectorSuffix: str | None = None
    pageNumber: int | None = None
    annotationIri: str | None = None


class SourceExcerptItem(BaseModel):
    """A Web/PDF oa:Annotation highlight ready to place on the canvas."""

    annotationIri: str
    title: str
    comment: str = ""
    sourceUri: str = ""
    selectorExact: str = ""
    selectorPrefix: str = ""
    selectorSuffix: str = ""
    pageNumber: int | None = None
    created: str = ""
    tags: list[str] = Field(default_factory=list)
    linkedResources: list[str] = Field(default_factory=list)


class SourceExcerptsResponse(BaseModel):
    """Response payload for GET /api/canvas/source-excerpts."""

    excerpts: list[SourceExcerptItem] = Field(default_factory=list)
    total: int = 0


class NarrowToSectionRequest(BaseModel):
    """Request payload for POST /api/canvas/{canvas_id}/narrow-to-section."""

    nodeId: str | None = None
    sourceUri: str | None = None
    heading: str = Field(..., min_length=1, max_length=300)
    markdown: str | None = None
    originX: float | None = None
    originY: float | None = None
    document: dict[str, Any] | None = None


class NarrowToSectionResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/narrow-to-section."""

    canvas_id: str
    sectionHeading: str
    node: dict[str, Any]
    edge: dict[str, Any] | None = None
    availableHeadings: list[str] = Field(default_factory=list)


class LensFrameRunRequest(BaseModel):
    """Request payload for POST /api/canvas/{canvas_id}/lens-frames/run."""

    frameId: str | None = None
    lensKind: Literal["extract_claims", "find_counter_evidence"]
    nodeIds: list[str] = Field(default_factory=list)
    commit_then_reveal: bool = False
    commitThenReveal: bool | None = None
    userEdges: list[dict[str, Any]] = Field(default_factory=list)
    document: dict[str, Any] | None = None

    @model_validator(mode="after")
    def sync_commit_then_reveal(self) -> "LensFrameRunRequest":
        if self.commitThenReveal is not None:
            self.commit_then_reveal = bool(self.commitThenReveal)
        return self


class LensFrameRunResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/lens-frames/run."""

    canvas_id: str
    frameId: str | None = None
    lensKind: str
    batchId: str
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    commitThenReveal: bool = False
    comparisonDiff: dict[str, Any] | None = None


class CanvasNudgeItem(BaseModel):
    """A single dismissible graph-grounded provocateur nudge."""

    id: str
    kind: Literal[
        "claim_no_opposing_evidence",
        "unlinked_adjacent_clusters",
        "unpromoted_draft_cluster",
        "source_no_derived_claims",
    ]
    title: str
    detail: str
    targetNodeIds: list[str] = Field(default_factory=list)
    suggestedAction: str | None = None


class CanvasNudgesResponse(BaseModel):
    """Response payload for GET /api/canvas/{canvas_id}/nudges."""

    canvas_id: str
    nudges: list[CanvasNudgeItem] = Field(default_factory=list)
    dismissedCount: int = 0


class GenerateDiagramRequest(BaseModel):
    """Request payload for POST /api/canvas/{canvas_id}/generate-diagram."""

    mode: Literal["transitive_tree", "shacl_class_diagram", "brain_layout"]
    rootIri: str | None = None
    predicateIri: str | None = None
    depth: int = Field(default=3, ge=1, le=5)
    originX: float = 120
    originY: float = 120
    document: dict[str, Any] | None = None


class GenerateDiagramResponse(BaseModel):
    """Response payload for POST /api/canvas/{canvas_id}/generate-diagram."""

    canvas_id: str
    mode: str
    nodes: list[dict[str, Any]] = Field(default_factory=list)
    edges: list[dict[str, Any]] = Field(default_factory=list)
    nodePositions: dict[str, dict[str, float]] = Field(default_factory=dict)
    summary: str = ""


class CanvasOpLogEntry(BaseModel):
    """Compact operation-log record for the Canvas Timeline Scrubber."""

    opId: str
    timestamp: str
    actor: str = "user"
    kind: Literal[
        "placed",
        "moved",
        "promoted",
        "styled",
        "edge_added",
        "removed",
        "ai_batch",
        "ink",
    ]
    targetIds: list[str] = Field(default_factory=list)
    summary: str = ""


class CanvasTimelineResponse(BaseModel):
    """Response payload for GET /api/canvas/{canvas_id}/timeline."""

    canvas_id: str
    totalOps: int = 0
    entries: list[CanvasOpLogEntry] = Field(default_factory=list)
    nodeHistory: dict[str, list[CanvasOpLogEntry]] = Field(default_factory=dict)
