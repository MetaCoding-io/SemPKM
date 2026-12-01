"""Add agent_principals and command_grants tables for SHACL-constrained grants & budgets.

Creates SQLite persistence for GH #114 (SEMANTIC-AGENTS-EPIC-REVIEW §9.3):
- ``agent_principals``: registered agent/app/service principals with optional
  delegating user, SHA-256 Bearer token hash, and rate-limit override.
- ``command_grants``: server-side SHACL-constrained command grants with allowed
  commands, target graph, target RDF classes, permitted predicates, effect class,
  delegator user IRI, expiry, and atomic budget counter surviving restarts.

Revision ID: 028
Revises: 027
Create Date: 2026-12-01
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers
revision = "028"
down_revision = "027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "agent_principals",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("agent_iri", sa.String(512), nullable=False, unique=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column(
            "principal_type",
            sa.String(32),
            nullable=False,
            server_default="agent",
        ),
        sa.Column(
            "delegator_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("delegator_user_iri", sa.String(512), nullable=True),
        sa.Column("token_hash", sa.String(64), nullable=True, unique=True),
        sa.Column("rate_limit", sa.String(64), nullable=True),
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            server_default="1",
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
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
        "ix_agent_principals_agent_iri",
        "agent_principals",
        ["agent_iri"],
    )
    op.create_index(
        "ix_agent_principals_delegator_user_id",
        "agent_principals",
        ["delegator_user_id"],
    )
    op.create_index(
        "ix_agent_principals_token_hash",
        "agent_principals",
        ["token_hash"],
    )

    op.create_table(
        "command_grants",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("grant_iri", sa.String(512), nullable=False, unique=True),
        sa.Column(
            "principal_id",
            sa.Uuid(),
            sa.ForeignKey("agent_principals.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "delegator_user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("delegator_user_iri", sa.String(512), nullable=False),
        sa.Column("name", sa.String(255), nullable=False, server_default=""),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("plan_iri", sa.String(512), nullable=True),
        sa.Column("shacl_shape_turtle", sa.Text(), nullable=True),
        sa.Column(
            "allowed_commands_json",
            sa.Text(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column("target_graph", sa.String(512), nullable=True),
        sa.Column(
            "allowed_target_classes_json",
            sa.Text(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "permitted_predicates_json",
            sa.Text(),
            nullable=False,
            server_default="[]",
        ),
        sa.Column(
            "effect_class",
            sa.String(32),
            nullable=False,
            server_default="reversible",
        ),
        sa.Column("max_budget", sa.Integer(), nullable=True),
        sa.Column("remaining_budget", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "enabled",
            sa.Boolean(),
            nullable=False,
            server_default="1",
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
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
    op.create_index("ix_command_grants_grant_iri", "command_grants", ["grant_iri"])
    op.create_index("ix_command_grants_principal_id", "command_grants", ["principal_id"])
    op.create_index(
        "ix_command_grants_delegator_user_id",
        "command_grants",
        ["delegator_user_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_command_grants_delegator_user_id", table_name="command_grants")
    op.drop_index("ix_command_grants_principal_id", table_name="command_grants")
    op.drop_index("ix_command_grants_grant_iri", table_name="command_grants")
    op.drop_table("command_grants")
    op.drop_index("ix_agent_principals_token_hash", table_name="agent_principals")
    op.drop_index("ix_agent_principals_delegator_user_id", table_name="agent_principals")
    op.drop_index("ix_agent_principals_agent_iri", table_name="agent_principals")
    op.drop_table("agent_principals")
