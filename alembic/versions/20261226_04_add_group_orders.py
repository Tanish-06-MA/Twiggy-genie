"""Add group_orders, group_order_members, and group_order_items tables.

Revision ID: 20261226_04
Revises: 20261226_03
Create Date: 2026-12-26
"""

import sqlalchemy as sa
from alembic import op


revision = "20261226_04"
down_revision = "20261226_03"
branch_labels = None
depends_on = None


def _table_exists(table_name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(table_name)


def upgrade() -> None:
    if not _table_exists("users") or not _table_exists("restaurants"):
        return

    if not _table_exists("group_orders"):
        op.create_table(
            "group_orders",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("invite_code", sa.String(length=12), nullable=False),
            sa.Column("organizer_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column(
                "restaurant_id",
                sa.String(length=10),
                sa.ForeignKey("restaurants.id"),
                nullable=False,
            ),
            sa.Column("name", sa.String(length=100), nullable=True),
            sa.Column("status", sa.String(length=20), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column(
                "confirmation_record_id",
                sa.Integer(),
                sa.ForeignKey("order_confirmations.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "placed_order_id",
                sa.Integer(),
                sa.ForeignKey("orders.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.CheckConstraint(
                "status IN ('open', 'locked', 'placed', 'cancelled')",
                name="ck_group_orders_status",
            ),
            sa.UniqueConstraint("placed_order_id", name="uq_group_orders_placed_order"),
        )
        op.create_index("ix_group_orders_invite_code", "group_orders", ["invite_code"], unique=True)
        op.create_index("ix_group_orders_organizer_id", "group_orders", ["organizer_id"])
        op.create_index("ix_group_orders_restaurant_id", "group_orders", ["restaurant_id"])
        op.create_index("ix_group_orders_status", "group_orders", ["status"])
        op.create_index("ix_group_orders_expires_at", "group_orders", ["expires_at"])

    if not _table_exists("group_order_members"):
        op.create_table(
            "group_order_members",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "group_order_id",
                sa.Integer(),
                sa.ForeignKey("group_orders.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("role", sa.String(length=20), nullable=False),
            sa.Column(
                "joined_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint(
                "group_order_id", "user_id", name="uq_group_order_members_group_user"
            ),
            sa.CheckConstraint(
                "role IN ('organizer', 'member')",
                name="ck_group_order_members_role",
            ),
        )
        op.create_index(
            "ix_group_order_members_group_order_id",
            "group_order_members",
            ["group_order_id"],
        )
        op.create_index(
            "ix_group_order_members_user_id",
            "group_order_members",
            ["user_id"],
        )

    if not _table_exists("group_order_items"):
        op.create_table(
            "group_order_items",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column(
                "group_order_id",
                sa.Integer(),
                sa.ForeignKey("group_orders.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("member_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("dish_id", sa.String(length=10), sa.ForeignKey("dishes.id"), nullable=False),
            sa.Column("quantity", sa.Integer(), nullable=False),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.UniqueConstraint(
                "group_order_id",
                "member_user_id",
                "dish_id",
                name="uq_group_order_items_group_member_dish",
            ),
            sa.CheckConstraint(
                "quantity > 0",
                name="ck_group_order_items_quantity_positive",
            ),
        )
        op.create_index(
            "ix_group_order_items_group_order_id",
            "group_order_items",
            ["group_order_id"],
        )
        op.create_index(
            "ix_group_order_items_member_user_id",
            "group_order_items",
            ["member_user_id"],
        )


def downgrade() -> None:
    if _table_exists("group_order_items"):
        op.drop_table("group_order_items")
    if _table_exists("group_order_members"):
        op.drop_table("group_order_members")
    if _table_exists("group_orders"):
        op.drop_table("group_orders")
