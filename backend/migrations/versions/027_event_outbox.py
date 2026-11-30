"""Add event_subscriptions and event_deliveries tables for rebuildable event outbox.

Creates the derived SQLite delivery layer over the immutable RDF4J event
ledger (SEMANTIC-AGENTS-EPIC-REVIEW §9.2, GH #112):
- ``event_subscriptions``: consumer cursor ``(last_sequence, last_event_iri)``,
  filter configuration, and retry/lease defaults.
- ``event_deliveries``: per-subscription delivery records with lease, retry,
  and dead-letter state, uniquely keyed by ``(subscription_id, event_iri)``.

Revision ID: 027
Revises: 026
Create Date: 2026-11-30
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers
revision = "027"
down_revision = "026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "event_subscriptions",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False, unique=True),
        sa.Column(
            "consumer_type",
            sa.Text(),
            nullable=False,
            server_default="internal",
        ),
        sa.Column(
            "filter_config_json",
            sa.Text(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "last_sequence",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column("last_event_iri", sa.Text(), nullable=True),
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            server_default="1",
        ),
        sa.Column(
            "max_retries",
            sa.Integer(),
            nullable=False,
            server_default="5",
        ),
        sa.Column(
            "lease_seconds",
            sa.Integer(),
            nullable=False,
            server_default="60",
        ),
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

    op.create_table(
        "event_deliveries",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "subscription_id",
            sa.Text(),
            sa.ForeignKey("event_subscriptions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_iri", sa.Text(), nullable=False),
        sa.Column("operation_type", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "affected_iris_json",
            sa.Text(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("performed_by", sa.Text(), nullable=True),
        sa.Column("event_timestamp", sa.Text(), nullable=True),
        sa.Column("payload_json", sa.Text(), nullable=False, server_default="{}"),
        sa.Column(
            "status",
            sa.Text(),
            nullable=False,
            server_default="pending",
        ),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("lease_owner", sa.Text(), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_retry_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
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
        sa.Column("acked_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "subscription_id",
            "event_iri",
            name="uq_event_deliveries_sub_event",
        ),
    )
    op.create_index(
        "ix_event_deliveries_sub_seq",
        "event_deliveries",
        ["subscription_id", "sequence"],
    )
    op.create_index(
        "ix_event_deliveries_status_retry",
        "event_deliveries",
        ["subscription_id", "status", "next_retry_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_event_deliveries_status_retry", table_name="event_deliveries")
    op.drop_index("ix_event_deliveries_sub_seq", table_name="event_deliveries")
    op.drop_table("event_deliveries")
    op.drop_table("event_subscriptions")
