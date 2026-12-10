"""Add command_approvals and llm_activities tables for Phase 0.5 agent substrate.

Creates SQLite persistence for GH #116 (``SEMANTIC-AGENTS-EPIC-REVIEW.md`` §9.7 & §2.5):
- ``command_approvals``: immutable payload + canonical SHA-256 ``payload_hash``,
  ``precondition_sequence`` and target-object ``precondition_hash``,
  ``behavior_iri`` & ``run_version``, grant/capability snapshot, requesting principal,
  approving user, ``autonomy_level`` (``autonomous_reversible`` vs
  ``approval_required``), execution budget (``max_executions`` / ``execution_count``),
  expiry, undo metadata, and lifecycle status.
- ``llm_activities``: schema-constrained LLM activity ledger keyed uniquely by
  ``(run_id, activity_key)`` for deterministic replay, storing model, prompt/system/
  schema SHA-256 hashes, redacted prompt payload, token/latency accounting,
  bounded repair round counts, validated output / structured refusal JSON, and
  dual-linked ``prov:Activity`` IRI.

Revision ID: 029
Revises: 028
Create Date: 2026-12-10
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers
revision = "029"
down_revision = "028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "command_approvals",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("approval_iri", sa.String(512), nullable=False, unique=True),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("target_graph", sa.String(512), nullable=True),
        sa.Column(
            "target_iris_json",
            sa.Text(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "precondition_sequence",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column("precondition_hash", sa.String(64), nullable=False),
        sa.Column("behavior_iri", sa.String(512), nullable=True),
        sa.Column("run_id", sa.String(255), nullable=True),
        sa.Column("run_version", sa.String(128), nullable=True),
        sa.Column(
            "capability_snapshot_json",
            sa.Text(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("requesting_principal", sa.String(512), nullable=False),
        sa.Column("delegator_user_iri", sa.String(512), nullable=True),
        sa.Column(
            "approving_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("approving_user_iri", sa.String(512), nullable=True),
        sa.Column("decision_reason", sa.Text(), nullable=True),
        sa.Column(
            "autonomy_level",
            sa.String(32),
            nullable=False,
            server_default="approval_required",
        ),
        sa.Column(
            "status",
            sa.String(32),
            nullable=False,
            server_default="pending",
        ),
        sa.Column(
            "max_executions",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
        sa.Column(
            "execution_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rejected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_event_iri", sa.String(512), nullable=True),
        sa.Column("undo_metadata_json", sa.Text(), nullable=True),
        sa.Column("prov_activity_iri", sa.String(512), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_command_approvals_approval_iri",
        "command_approvals",
        ["approval_iri"],
    )
    op.create_index(
        "ix_command_approvals_status",
        "command_approvals",
        ["status"],
    )
    op.create_index(
        "ix_command_approvals_requesting_principal",
        "command_approvals",
        ["requesting_principal"],
    )
    op.create_index(
        "ix_command_approvals_run_id",
        "command_approvals",
        ["run_id"],
    )
    op.create_index(
        "ix_command_approvals_behavior_iri",
        "command_approvals",
        ["behavior_iri"],
    )

    op.create_table(
        "llm_activities",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("activity_iri", sa.String(512), nullable=False, unique=True),
        sa.Column("activity_key", sa.String(255), nullable=False),
        sa.Column("run_id", sa.String(255), nullable=False),
        sa.Column("model_id", sa.String(255), nullable=False),
        sa.Column("provider_url", sa.String(512), nullable=True),
        sa.Column("prompt_hash", sa.String(64), nullable=False),
        sa.Column("system_hash", sa.String(64), nullable=False),
        sa.Column("schema_hash", sa.String(64), nullable=False),
        sa.Column(
            "redacted_prompt_json",
            sa.Text(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("input_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("output_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("latency_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("repair_rounds", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "status",
            sa.String(32),
            nullable=False,
            server_default="completed",
        ),
        sa.Column("output_json", sa.Text(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("prov_activity_iri", sa.String(512), nullable=True),
        sa.Column("requesting_principal", sa.String(512), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "run_id",
            "activity_key",
            name="uq_llm_activities_run_key",
        ),
    )
    op.create_index("ix_llm_activities_run_id", "llm_activities", ["run_id"])
    op.create_index("ix_llm_activities_activity_key", "llm_activities", ["activity_key"])
    op.create_index("ix_llm_activities_status", "llm_activities", ["status"])


def downgrade() -> None:
    op.drop_index("ix_llm_activities_status", table_name="llm_activities")
    op.drop_index("ix_llm_activities_activity_key", table_name="llm_activities")
    op.drop_index("ix_llm_activities_run_id", table_name="llm_activities")
    op.drop_table("llm_activities")

    op.drop_index("ix_command_approvals_behavior_iri", table_name="command_approvals")
    op.drop_index("ix_command_approvals_run_id", table_name="command_approvals")
    op.drop_index("ix_command_approvals_requesting_principal", table_name="command_approvals")
    op.drop_index("ix_command_approvals_status", table_name="command_approvals")
    op.drop_index("ix_command_approvals_approval_iri", table_name="command_approvals")
    op.drop_table("command_approvals")
