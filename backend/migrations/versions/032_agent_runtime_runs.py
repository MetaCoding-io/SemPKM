"""Add agent_behavior_deployments, agent_behavior_runs, agent_node_runs, and agent_global_control tables.

Creates SQLite persistence for SemPKM Wave 16 (GH #145, Semantic Agents Epic A):
- ``agent_behavior_deployments``: compiled BehaviorSpec IR JSON, SHA-256 ``ir_hash``,
  pinned ``handler_version``, ``shadow_verified`` gate, and ``autonomy_level``.
- ``agent_behavior_runs``: durable sequential BT execution state machine
  (``ready -> running -> {suspended, blocked, completed, failed, cancelled}``),
  durable cursor, working memory, wake signal log, shadow proposals, and kill-switch flag.
- ``agent_node_runs``: deterministic recorded activity outputs keyed by
  ``(run_id, activity_key)`` for replay without re-executing effects.
- ``agent_global_control``: operator global Pause All / Kill Switch state.

Revision ID: 032
Revises: 031
Create Date: 2026-12-11
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers
revision = "032"
down_revision = "031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_behavior_deployments",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("behavior_iri", sa.String(512), nullable=False),
        sa.Column("version", sa.String(128), nullable=False),
        sa.Column("agent_iri", sa.String(512), nullable=False),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("source_rdf_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("compiled_ir_json", sa.Text(), nullable=False),
        sa.Column("ir_hash", sa.String(64), nullable=False),
        sa.Column(
            "handler_version",
            sa.String(64),
            nullable=False,
            server_default="1.0.0",
        ),
        sa.Column(
            "shadow_verified",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "shadow_runs_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column(
            "autonomy_level",
            sa.String(32),
            nullable=False,
            server_default="propose",
        ),
        sa.Column(
            "created_by_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("delegator_user_iri", sa.String(512), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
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
            "behavior_iri",
            "version",
            name="uq_agent_behavior_deployments_iri_ver",
        ),
    )
    op.create_index(
        "ix_agent_behavior_deployments_behavior_iri",
        "agent_behavior_deployments",
        ["behavior_iri"],
    )
    op.create_index(
        "ix_agent_behavior_deployments_agent_iri",
        "agent_behavior_deployments",
        ["agent_iri"],
    )
    op.create_index(
        "ix_agent_behavior_deployments_ir_hash",
        "agent_behavior_deployments",
        ["ir_hash"],
    )

    op.create_table(
        "agent_behavior_runs",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("run_iri", sa.String(512), nullable=False, unique=True),
        sa.Column(
            "deployment_id",
            sa.Uuid(),
            sa.ForeignKey("agent_behavior_deployments.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("behavior_iri", sa.String(512), nullable=False),
        sa.Column("agent_iri", sa.String(512), nullable=False),
        sa.Column("delegator_user_iri", sa.String(512), nullable=True),
        sa.Column("pinned_ir_hash", sa.String(64), nullable=False),
        sa.Column(
            "pinned_handler_version",
            sa.String(64),
            nullable=False,
            server_default="1.0.0",
        ),
        sa.Column("state", sa.String(32), nullable=False, server_default="ready"),
        sa.Column("cursor_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column(
            "working_memory_json", sa.Text(), nullable=False, server_default="{}"
        ),
        sa.Column("wake_signals_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column(
            "would_have_executed_json", sa.Text(), nullable=False, server_default="[]"
        ),
        sa.Column("approval_id", sa.String(255), nullable=True),
        sa.Column("impasse_json", sa.Text(), nullable=True),
        sa.Column("uncertainty_json", sa.Text(), nullable=True),
        sa.Column("is_shadow", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column(
            "kill_switch_triggered",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("trigger_event_iri", sa.String(512), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("suspended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
        "ix_agent_behavior_runs_deployment_id",
        "agent_behavior_runs",
        ["deployment_id"],
    )
    op.create_index(
        "ix_agent_behavior_runs_behavior_iri",
        "agent_behavior_runs",
        ["behavior_iri"],
    )
    op.create_index(
        "ix_agent_behavior_runs_agent_iri",
        "agent_behavior_runs",
        ["agent_iri"],
    )
    op.create_index(
        "ix_agent_behavior_runs_state",
        "agent_behavior_runs",
        ["state"],
    )

    op.create_table(
        "agent_node_runs",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "run_id",
            sa.Uuid(),
            sa.ForeignKey("agent_behavior_runs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("node_iri", sa.String(512), nullable=False),
        sa.Column("node_type", sa.String(64), nullable=False),
        sa.Column("activity_key", sa.String(255), nullable=False),
        sa.Column(
            "is_activity", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "input_bindings_json", sa.Text(), nullable=False, server_default="{}"
        ),
        sa.Column("output_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.UniqueConstraint(
            "run_id",
            "activity_key",
            name="uq_agent_node_runs_run_activity_key",
        ),
    )
    op.create_index(
        "ix_agent_node_runs_run_id",
        "agent_node_runs",
        ["run_id"],
    )

    op.create_table(
        "agent_global_control",
        sa.Column("id", sa.String(64), primary_key=True, nullable=False),
        sa.Column(
            "kill_switch_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("pause_all", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("updated_by_user_iri", sa.String(512), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_table("agent_global_control")

    op.drop_index("ix_agent_node_runs_run_id", table_name="agent_node_runs")
    op.drop_table("agent_node_runs")

    op.drop_index("ix_agent_behavior_runs_state", table_name="agent_behavior_runs")
    op.drop_index("ix_agent_behavior_runs_agent_iri", table_name="agent_behavior_runs")
    op.drop_index("ix_agent_behavior_runs_behavior_iri", table_name="agent_behavior_runs")
    op.drop_index("ix_agent_behavior_runs_deployment_id", table_name="agent_behavior_runs")
    op.drop_table("agent_behavior_runs")

    op.drop_index(
        "ix_agent_behavior_deployments_ir_hash",
        table_name="agent_behavior_deployments",
    )
    op.drop_index(
        "ix_agent_behavior_deployments_agent_iri",
        table_name="agent_behavior_deployments",
    )
    op.drop_index(
        "ix_agent_behavior_deployments_behavior_iri",
        table_name="agent_behavior_deployments",
    )
    op.drop_table("agent_behavior_deployments")
