"""Pydantic schemas for Adaptive UI Phase 0 endpoints."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class OracleIssueSchema(BaseModel):
    severity: Literal["error", "warning", "info"] = "error"
    code: str
    message: str
    path: str | None = None


class ValidateSpecRequest(BaseModel):
    spec_kind: Literal["view_spec", "dashboard_spec", "workflow_spec", "context_rule"]
    spec: dict[str, Any] = Field(default_factory=dict)
    dry_run: bool = False


class ValidateSpecResponse(BaseModel):
    valid: bool
    spec_kind: str
    issues: list[OracleIssueSchema] = Field(default_factory=list)
    projected_variables: list[str] = Field(default_factory=list)
    referenced_classes: list[str] = Field(default_factory=list)
    referenced_predicates: list[str] = Field(default_factory=list)
    unknown_classes: list[str] = Field(default_factory=list)
    unknown_predicates: list[str] = Field(default_factory=list)
    plain_language_reading: str = ""
    semantic_gaps: list[dict[str, Any]] = Field(default_factory=list)
    dry_run_ok: bool | None = None
    dry_run_row_count: int | None = None
    dry_run_error: str | None = None


class ProvenanceStampRequest(BaseModel):
    spec_kind: Literal["view_spec", "dashboard_spec", "workflow_spec", "context_rule"]
    spec_id: str | None = None
    operation: Literal["create", "update", "delete"] = "create"
    actor: str = Field(default="user", min_length=1, max_length=255)
    model_id: str | None = Field(default=None, max_length=128)
    evidence_event_iris: list[str] = Field(default_factory=list)
    reason: str = ""
    spec: dict[str, Any] = Field(default_factory=dict)
    previous_spec: dict[str, Any] | None = None
    apply_spec: bool = False


class ProvenanceRecordSchema(BaseModel):
    id: str
    user_id: str
    spec_kind: str
    spec_id: str
    operation: str
    actor: str
    model_id: str | None = None
    evidence_event_iris: list[str] = Field(default_factory=list)
    reason: str = ""
    spec_snapshot: dict[str, Any] = Field(default_factory=dict)
    undo_patch: dict[str, Any] = Field(default_factory=dict)
    reverted_at: str | None = None
    reverted_by_record_id: str | None = None
    created_at: str = ""


class TelemetryEventItem(BaseModel):
    target_kind: Literal["view_spec", "dashboard", "dashboard_block", "workflow"]
    target_id: str = Field(..., min_length=1, max_length=512)
    event_type: Literal["open", "dwell", "query"]
    dwell_ms: int | None = Field(default=None, ge=0)
    session_id: str | None = Field(default=None, max_length=128)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TelemetryIngestRequest(BaseModel):
    # Supports either a single event fields OR a batch list of events
    target_kind: Literal["view_spec", "dashboard", "dashboard_block", "workflow"] | None = None
    target_id: str | None = Field(default=None, max_length=512)
    event_type: Literal["open", "dwell", "query"] | None = None
    dwell_ms: int | None = Field(default=None, ge=0)
    session_id: str | None = Field(default=None, max_length=128)
    metadata: dict[str, Any] = Field(default_factory=dict)
    events: list[TelemetryEventItem] | None = None


class BenchmarkCandidateSubmission(BaseModel):
    case_id: str
    action: Literal["patch", "refuse", "clarify"] = "patch"
    spec: dict[str, Any] = Field(default_factory=dict)
    patched_graph_ttl: str | None = None
    repair_iterations: int = Field(default=0, ge=0)
    refusal_reason: str = ""
    missing_terms: list[str] = Field(default_factory=list)
    proposed_schema_change: dict[str, Any] | None = None


class BenchmarkEvaluateRequest(BaseModel):
    submissions: list[BenchmarkCandidateSubmission] | None = None
    case_ids: list[str] | None = None


# ---------------------------------------------------------------------------
# Adaptive UI Phase 1: Proposals, Refinements, Honest Fallback & Suggestions
# ---------------------------------------------------------------------------


class CreateProposalRequest(BaseModel):
    prompt: str = Field(default="", max_length=2000)
    spec: dict[str, Any] | None = None
    view: dict[str, Any] | None = None
    action: str | None = None
    target_class: str | None = None
    renderer_type: str | None = None
    group_by: str | None = None
    label: str | None = None
    conversation_id: str | None = None
    dry_run: bool = True

    @field_validator("prompt")
    @classmethod
    def _reject_whitespace_only_prompt(cls, v: str) -> str:
        if v is not None and not v.strip():
            raise ValueError("prompt must not be empty or whitespace-only")
        return v

    @model_validator(mode="after")
    def _require_prompt_or_spec(self) -> "CreateProposalRequest":
        if not self.prompt.strip() and not self.spec and not self.view:
            raise ValueError("Either prompt or spec/view must be provided")
        return self


class RefineProposalRequest(BaseModel):
    prompt: str = Field(default="", max_length=2000)
    spec: dict[str, Any] | None = None
    renderer_type: str | None = None
    group_by: str | None = None
    clarify_property_path: str | None = None
    include_optional: bool | None = None
    label: str | None = None


class KeepProposalRequest(BaseModel):
    label: str | None = None
    pin_to_dashboard_id: str | None = None
    actor: str = Field(default="ai_copilot", min_length=1, max_length=255)


class ApproveSchemaDiffRequest(BaseModel):
    property_name: str | None = None
    datatype_iri: str | None = None
    description: str | None = None


# ---------------------------------------------------------------------------
# Adaptive UI Phase 2: Weekly Sunday Digest & Mined Routine-to-Workflow
# ---------------------------------------------------------------------------


class DigestApplyRequest(BaseModel):
    proposal_ids: list[str] = Field(default_factory=list)
    lookback_days: int | None = Field(default=None, ge=1, le=90)


class DigestDismissRequest(BaseModel):
    proposal_ids: list[str] | None = None


class RoutineAcceptRequest(BaseModel):
    name: str | None = Field(default=None, max_length=255)
    description: str | None = Field(default=None, max_length=2000)


class RoutineDismissRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)
