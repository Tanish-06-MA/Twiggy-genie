"""Add optional title column to agent_conversations.

Revision ID: 20261226_03
Revises: 20261226_02
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op


revision = "20261226_03"
down_revision = "20261226_02"
branch_labels = None
depends_on = None


def _table_exists(table_name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(table_name)


def _existing_columns(table_name: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {column["name"] for column in inspector.get_columns(table_name)}


def upgrade() -> None:
    if not _table_exists("agent_conversations"):
        return
    # The baseline revision invokes Base.metadata.create_all on fresh databases,
    # so only add the column when upgrading an existing pre-20261226_03 schema.
    if "title" not in _existing_columns("agent_conversations"):
        op.add_column(
            "agent_conversations",
            sa.Column("title", sa.String(length=120), nullable=True),
        )


def downgrade() -> None:
    if not _table_exists("agent_conversations"):
        return
    if "title" in _existing_columns("agent_conversations"):
        op.drop_column("agent_conversations", "title")
