"""Pydantic v2 request and response schemas for the RAG & Gardening API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class RagIndexRequest(BaseModel):
    """Request body for POST /api/rag/index."""

    force: bool = False
    iris: list[str] | None = None
    drain_outbox: bool = True


class RagIndexResponse(BaseModel):
    """Response body for POST /api/rag/index."""

    indexed: int = 0
    skipped: int = 0
    deleted: int = 0
    total: int = 0
    model_id: str = "local-hash-256"
    outbox_processed: int = 0


class RagStatusResponse(BaseModel):
    """Response body for GET /api/rag/status."""

    total_embeddings: int = 0
    model_id: str = "local-hash-256"
    outbox_subscription_id: str | None = None
    outbox_last_sequence: int = 0
    llm_configured: bool = False


class RagAskRequest(BaseModel):
    """Request body for POST /api/rag/ask and POST /api/ask."""

    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=6, ge=1, le=20)
    object_iri: str | None = None
    focus_iris: list[str] = Field(default_factory=list)

    @field_validator("query")
    @classmethod
    def _reject_whitespace_only_query(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("query must not be empty or whitespace-only")
        return v


class RagCitationTriple(BaseModel):
    """1-hop RDF triple associated with a retrieved citation."""

    predicate: str
    object: str


class RagCitation(BaseModel):
    """A grounded citation returned by hybrid RRF GraphRAG."""

    iri: str
    label: str
    type_iri: str | None = None
    rrf_score: float
    legs: list[str] = Field(default_factory=list)
    triples: list[RagCitationTriple] = Field(default_factory=list)
    snippet: str = ""


class RagRetrievalStats(BaseModel):
    """Diagnostic retrieval counters across the 3 RRF legs."""

    vector_hits: int = 0
    fts_hits: int = 0
    graph_hits: int = 0
    total_candidates: int = 0
    k: int = 60
    llm_used: bool = False
    embedding_model: str = "local-hash-256"


class RagAskResponse(BaseModel):
    """Response body for POST /api/rag/ask and POST /api/ask."""

    answer: str
    citations: list[RagCitation] = Field(default_factory=list)
    retrieval_stats: RagRetrievalStats


class RagNeighborItem(BaseModel):
    """A semantic neighbor returned by GET /api/rag/neighbors."""

    iri: str
    title: str
    label: str
    type_iri: str | None = None
    score: float
    legs: list[str] = Field(default_factory=list)
    rationale: str = ""


class RagNeighborsResponse(BaseModel):
    """Response body for GET /api/rag/neighbors."""

    neighbors: list[RagNeighborItem] = Field(default_factory=list)


class RagSummarizeRequest(BaseModel):
    """Request body for POST /api/rag/summarize."""

    text: str = Field(min_length=1, max_length=50000)
    title: str = ""
    object_iri: str | None = None

    @field_validator("text")
    @classmethod
    def _reject_whitespace_only_text(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("text must not be empty or whitespace-only")
        return v


class RagSummarizeResponse(BaseModel):
    """Response body for POST /api/rag/summarize."""

    summary: str
    callout_markdown: str
    llm_used: bool = False


class RagExtractRequest(BaseModel):
    """Request body for POST /api/rag/extract."""

    text: str = Field(min_length=1, max_length=50000)
    object_iri: str | None = None
    title: str = ""

    @field_validator("text")
    @classmethod
    def _reject_whitespace_only_text(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("text must not be empty or whitespace-only")
        return v


class RagExtractProposal(BaseModel):
    """A single reviewable claim, task, or link proposal extracted from text."""

    id: str
    kind: Literal["claim", "task", "link"]
    title: str
    description: str = ""
    type_iri: str | None = None
    target_iri: str | None = None
    predicate_iri: str | None = None
    properties: dict[str, Any] = Field(default_factory=dict)
    confidence: str = "medium"


class RagExtractResponse(BaseModel):
    """Response body for POST /api/rag/extract."""

    proposals: list[RagExtractProposal] = Field(default_factory=list)
    llm_used: bool = False


class GardeningSuggestionItem(BaseModel):
    """Serialized proactive gardening suggestion."""

    id: str
    source_iri: str
    source_label: str = ""
    target_iri: str | None = None
    target_label: str = ""
    suggestion_kind: Literal["link", "tag", "revisit"]
    predicate_iri: str = ""
    suggested_value: str = ""
    score: float = 0.0
    rationale: str = ""
    status: Literal["pending", "approved", "dismissed"] = "pending"
    created_at: str | None = None


class GardeningListResponse(BaseModel):
    """Response body for GET /api/rag/gardening."""

    suggestions: list[GardeningSuggestionItem] = Field(default_factory=list)


class GardeningScanRequest(BaseModel):
    """Optional request body for POST /api/rag/gardening/scan."""

    object_iri: str | None = None
    limit: int = Field(default=10, ge=1, le=50)


class GardeningScanResponse(BaseModel):
    """Response body for POST /api/rag/gardening/scan."""

    created: int = 0
    suggestions: list[GardeningSuggestionItem] = Field(default_factory=list)


class GardeningActionResponse(BaseModel):
    """Response body for approve/dismiss actions."""

    id: str
    status: Literal["pending", "approved", "dismissed"]
    event_iri: str | None = None
    command: str | None = None
    result_iri: str | None = None
