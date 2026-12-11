"""Add spec_provenance_records, view_usage_events, and workflow_runs tables.

Creates SQLite persistence for Self-Adapting UI Phase 0:
- ``spec_provenance_records``: provenance, actor, model_id, evidence IRIs,
  reason, forward snapshot, and inverse undo_patch for ViewSpec, DashboardSpec,
  WorkflowSpec, and ContextRule mutations + revert history.
- ``view_usage_events``: per-user element-level usage telemetry (open, dwell,
  query) for views, dashboards, dashboard blocks, and workflows.
- ``workflow_runs``: durable workflow execution records with case_id,
  session_id, status, current_step, and step_events_json surviving restarts.

Revision ID: 030
Revises: 029
Create Date: 2026-12-10
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers
revision = "030"
down_revision = "029"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "spec_provenance_records",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("spec_kind", sa.String(32), nullable=False),
        sa.Column("spec_id", sa.String(512), nullable=False),
        sa.Column("operation", sa.String(32), nullable=False),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("model_id", sa.String(128), nullable=True),
        sa.Column(
            "evidence_event_iris_json",
            sa.Text(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "spec_snapshot_json",
            sa.Text(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "undo_patch_json",
            sa.Text(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column("reverted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reverted_by_record_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_spec_provenance_records_user_id",
        "spec_provenance_records",
        ["user_id"],
    )
    op.create_index(
        "ix_spec_provenance_records_spec_id",
        "spec_provenance_records",
        ["spec_id"],
    )
    op.create_index(
        "ix_spec_provenance_records_spec_kind",
        "spec_provenance_records",
        ["spec_kind"],
    )

    op.create_table(
        "view_usage_events",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("target_kind", sa.String(32), nullable=False),
        sa.Column("target_id", sa.String(512), nullable=False),
        sa.Column("event_type", sa.String(32), nullable=False),
        sa.Column("dwell_ms", sa.Integer(), nullable=True),
        sa.Column("session_id", sa.String(128), nullable=True),
        sa.Column(
            "metadata_json",
            sa.Text(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_view_usage_events_user_id",
        "view_usage_events",
        ["user_id"],
    )
    op.create_index(
        "ix_view_usage_events_target_id",
        "view_usage_events",
        ["target_id"],
    )
    op.create_index(
        "ix_view_usage_events_event_type",
        "view_usage_events",
        ["event_type"],
    )
    op.create_index(
        "ix_view_usage_events_session_id",
        "view_usage_events",
        ["session_id"],
    )
    op.create_index(
        "ix_view_usage_events_created_at",
        "view_usage_events",
        ["created_at"],
    )

    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "workflow_id",
            sa.Uuid(),
            sa.ForeignKey("workflow_specs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("case_id", sa.String(128), nullable=False),
        sa.Column("session_id", sa.String(128), nullable=True),
        sa.Column(
            "status",
            sa.String(32),
            nullable=False,
            server_default="running",
        ),
        sa.Column(
            "current_step",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "step_events_json",
            sa.Text(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_workflow_runs_workflow_id",
        "workflow_runs",
        ["workflow_id"],
    )
    op.create_index(
        "ix_workflow_runs_user_id",
        "workflow_runs",
        ["user_id"],
    )
    op.create_index(
        "ix_workflow_runs_case_id",
        "workflow_runs",
        ["case_id"],
    )
    op.create_index(
        "ix_workflow_runs_session_id",
        "workflow_runs",
        ["session_id"],
    )
    op.create_index(
        "ix_workflow_runs_status",
        "workflow_runs",
        ["status"],
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_runs_status", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_session_id", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_case_id", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_user_id", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_workflow_id", table_name="workflow_runs")
    op.drop_table("workflow_runs")

    op.drop_index("ix_view_usage_events_created_at", table_name="view_usage_events")
    op.drop_index("ix_view_usage_events_session_id", table_name="view_usage_events")
    op.drop_index("ix_view_usage_events_event_type", table_name="view_usage_events")
    op.drop_index("ix_view_usage_events_target_id", table_name="view_usage_events")
    op.drop_index("ix_view_usage_events_user_id", table_name="view_usage_events")
    op.drop_table("view_usage_events")

    op.drop_index("ix_spec_provenance_records_spec_kind", table_name="spec_provenance_records")
    op.drop_index("ix_spec_provenance_records_spec_id", table_name="spec_provenance_records")
    op.drop_index("ix_spec_provenance_records_user_id", table_name="spec_provenance_records")
    op.drop_table("spec_provenance_records")
