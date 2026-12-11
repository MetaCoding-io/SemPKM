"""Pydantic schemas for Hypothes.is integration."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

DEFAULT_HYPOTHESIS_API_BASE = "https://hypothes.is/api"


class HypothesisConfigResponse(BaseModel):
    """Masked per-user Hypothes.is configuration."""

    username: str = ""
    group: str = ""
    api_base_url: str = DEFAULT_HYPOTHESIS_API_BASE
    token_set: bool = False
    last_synced_at: str | None = None
    last_sync_count: int = 0


class HypothesisConfigUpdate(BaseModel):
    """Payload to update per-user Hypothes.is configuration."""

    username: str = ""
    group: str = ""
    api_base_url: str = DEFAULT_HYPOTHESIS_API_BASE
    api_token: str | None = None
    clear_token: bool = False


class HypothesisTestResponse(BaseModel):
    """Result of testing the Hypothes.is API connection."""

    ok: bool
    message: str
    userid: str | None = None
    display_name: str | None = None


class HypothesisAnnotationItem(BaseModel):
    """Normalized representation of a Hypothes.is annotation."""

    id: str
    uri: str
    text: str = ""
    tags: list[str] = Field(default_factory=list)
    user: str = ""
    group: str = "__world__"
    created: str = ""
    updated: str = ""
    document_title: str = ""
    document_links: list[str] = Field(default_factory=list)
    exact: str = ""
    prefix: str = ""
    suffix: str = ""
    start: int | None = None
    end: int | None = None
    source_url: str = ""


class HypothesisSyncRequest(BaseModel):
    """Request parameters for syncing annotations from Hypothes.is or fixture payload."""

    uri: str | None = None
    paper_iri: str | None = None
    docs_commit: str | None = None
    incremental: bool = True
    force: bool = False
    max_pages: int = Field(default=10, ge=1, le=50)
    page_size: int = Field(default=200, ge=1, le=200)
    fixture_annotations: list[dict[str, Any]] | None = None
    fixture_payload: Any | None = None


class HypothesisSyncResponse(BaseModel):
    """Summary of a completed Hypothes.is sync run."""

    ok: bool = True
    fetched: int = 0
    created: int = 0
    updated: int = 0
    skipped: int = 0
    linked: int = 0
    pages_fetched: int = 0
    event_iri: str | None = None
    annotation_iris: list[str] = Field(default_factory=list)
    last_synced_at: str = ""


class PromoteAnnotationRequest(BaseModel):
    """Promote a synced oa:Annotation into a res:Claim or res:Evidence."""

    annotation_iri: str
    target_type: Literal["claim", "evidence"]
    paper_iri: str | None = None
    claim_iri: str | None = None
    statement: str | None = None
    description: str | None = None
    confidence: str = "supported"
    rationale: str | None = None
    polarity: Literal["supports", "refutes"] = "supports"
    strength: str = "moderate"
    evidence_type: str = "quote"


class PromoteAnnotationResponse(BaseModel):
    """Result of promoting an annotation to a Claim or Evidence."""

    ok: bool = True
    target_type: str
    annotation_iri: str
    claim_iri: str | None = None
    evidence_iri: str | None = None
    paper_iri: str | None = None
    event_iri: str


class DocFeedbackShareRequest(BaseModel):
    """Opt-in request to share consented documentation annotations to a shared graph."""

    annotation_iris: list[str] = Field(default_factory=list)
    share_all_doc_annotations: bool = False
    shared_graph_iri: str | None = None
    graph_name: str | None = None
    maintainer_webid: str | None = None
    notify_maintainer: bool = False


class DocFeedbackShareResponse(BaseModel):
    """Summary of opt-in documentation annotation sharing."""

    ok: bool = True
    shared_graph_iri: str
    shared_count: int = 0
    annotation_iris: list[str] = Field(default_factory=list)
    event_iri: str
    ldn_notified: bool = False
    ldn_status: str = "skipped"
    ldn_detail: str | None = None


class DocFeedbackRespondRequest(BaseModel):
    """Maintainer reply payload for a documentation feedback cluster."""

    body: str
    target_annotation_iri: str | None = None
    target_graph: str | None = None
    status: Literal["open", "responded", "verify_close", "closed"] | None = None


class DocFeedbackStatusRequest(BaseModel):
    """Status transition payload for a documentation feedback cluster."""

    status: str
    target_graph: str | None = None


class DocFeedbackStatusResponse(BaseModel):
    """Result of updating a documentation feedback cluster status."""

    ok: bool = True
    cluster_id: str
    status: str
    event_iri: str
