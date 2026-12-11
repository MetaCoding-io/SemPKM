"""Add entity_embeddings and gardening_suggestions tables.

Creates SQLite persistence for GH #138:
- ``entity_embeddings``: incremental entity-context vector store keyed by
  ``object_iri`` with ``context_hash`` change detection and ``model_id``.
- ``gardening_suggestions``: proactive knowledge gardening proposals
  (``link``, ``tag``, ``revisit``) with per-user status tracking.

Revision ID: 031
Revises: 030
Create Date: 2026-12-11
"""

from alembic import op
import sqlalchemy as sa

# revision identifiers
revision = "031"
down_revision = "030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "entity_embeddings",
        sa.Column("object_iri", sa.Text(), primary_key=True, nullable=False),
        sa.Column("type_iri", sa.Text(), nullable=False, server_default=""),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("context_text", sa.Text(), nullable=False, server_default=""),
        sa.Column("context_hash", sa.String(64), nullable=False),
        sa.Column(
            "model_id",
            sa.String(128),
            nullable=False,
            server_default="local-hash-256",
        ),
        sa.Column(
            "dimensions",
            sa.Integer(),
            nullable=False,
            server_default="256",
        ),
        sa.Column("vector_json", sa.Text(), nullable=False, server_default="[]"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_entity_embeddings_context_hash",
        "entity_embeddings",
        ["context_hash"],
    )

    op.create_table(
        "gardening_suggestions",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("source_iri", sa.Text(), nullable=False),
        sa.Column("target_iri", sa.Text(), nullable=True),
        sa.Column("suggestion_kind", sa.String(32), nullable=False),
        sa.Column("predicate_iri", sa.Text(), nullable=False, server_default=""),
        sa.Column("suggested_value", sa.Text(), nullable=False, server_default=""),
        sa.Column("score", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column(
            "status",
            sa.String(32),
            nullable=False,
            server_default="pending",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_gardening_suggestions_user_id",
        "gardening_suggestions",
        ["user_id"],
    )
    op.create_index(
        "ix_gardening_suggestions_target_iri",
        "gardening_suggestions",
        ["target_iri"],
    )
    op.create_index(
        "ix_gardening_suggestions_status",
        "gardening_suggestions",
        ["status"],
    )
    op.create_index(
        "ix_gardening_suggestions_user_status",
        "gardening_suggestions",
        ["user_id", "status"],
    )
    op.create_index(
        "ix_gardening_suggestions_source",
        "gardening_suggestions",
        ["source_iri"],
    )


def downgrade() -> None:
    op.drop_index("ix_gardening_suggestions_source", table_name="gardening_suggestions")
    op.drop_index(
        "ix_gardening_suggestions_user_status", table_name="gardening_suggestions"
    )
    op.drop_index("ix_gardening_suggestions_status", table_name="gardening_suggestions")
    op.drop_index(
        "ix_gardening_suggestions_target_iri", table_name="gardening_suggestions"
    )
    op.drop_index("ix_gardening_suggestions_user_id", table_name="gardening_suggestions")
    op.drop_table("gardening_suggestions")

    op.drop_index("ix_entity_embeddings_context_hash", table_name="entity_embeddings")
    op.drop_table("entity_embeddings")
