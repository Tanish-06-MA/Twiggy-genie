"""Add high-value order confirmation columns to order_confirmations.

Revision ID: 20261226_02
Revises: 20261225_01
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op


revision = "20261226_02"
down_revision = "20261225_01"
branch_labels = None
depends_on = None


def _existing_columns(table_name: str) -> set[str]:
    inspector = sa.inspect(op.get_bind())
    return {column["name"] for column in inspector.get_columns(table_name)}


def upgrade() -> None:
    existing = _existing_columns("order_confirmations")
    # The baseline revision invokes Base.metadata.create_all on fresh databases,
    # so only add columns when upgrading an existing pre-20261226_02 schema.
    if "requires_extra_confirmation" not in existing:
        op.add_column(
            "order_confirmations",
            sa.Column(
                "requires_extra_confirmation",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )
    if "extra_confirmed" not in existing:
        op.add_column(
            "order_confirmations",
            sa.Column(
                "extra_confirmed",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )


def downgrade() -> None:
    existing = _existing_columns("order_confirmations")
    if "extra_confirmed" in existing:
        op.drop_column("order_confirmations", "extra_confirmed")
    if "requires_extra_confirmation" in existing:
        op.drop_column("order_confirmations", "requires_extra_confirmation")
