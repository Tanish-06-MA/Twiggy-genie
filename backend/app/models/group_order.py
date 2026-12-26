from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database import Base

if TYPE_CHECKING:
    from backend.app.models.dish import Dish
    from backend.app.models.order import Order
    from backend.app.models.order_confirmation import OrderConfirmation
    from backend.app.models.restaurant import Restaurant
    from backend.app.models.user import User


class GroupOrder(Base):
    __tablename__ = "group_orders"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'locked', 'placed', 'cancelled')",
            name="ck_group_orders_status",
        ),
        UniqueConstraint(
            "placed_order_id",
            name="uq_group_orders_placed_order",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    invite_code: Mapped[str] = mapped_column(
        String(12), nullable=False, unique=True, index=True
    )
    organizer_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), nullable=False, index=True
    )
    restaurant_id: Mapped[str] = mapped_column(
        String(10), ForeignKey("restaurants.id"), nullable=False, index=True
    )
    name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="open", index=True
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    confirmation_record_id: Mapped[int | None] = mapped_column(
        ForeignKey("order_confirmations.id", ondelete="SET NULL"), nullable=True
    )
    placed_order_id: Mapped[int | None] = mapped_column(
        ForeignKey("orders.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )

    organizer: Mapped[User] = relationship("User", foreign_keys=[organizer_id])
    restaurant: Mapped[Restaurant] = relationship("Restaurant")
    confirmation: Mapped[OrderConfirmation | None] = relationship(
        "OrderConfirmation", foreign_keys=[confirmation_record_id]
    )
    placed_order: Mapped[Order | None] = relationship(
        "Order", foreign_keys=[placed_order_id]
    )
    members: Mapped[list[GroupOrderMember]] = relationship(
        "GroupOrderMember",
        back_populates="group",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    items: Mapped[list[GroupOrderItem]] = relationship(
        "GroupOrderItem",
        back_populates="group",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class GroupOrderMember(Base):
    __tablename__ = "group_order_members"
    __table_args__ = (
        UniqueConstraint(
            "group_order_id", "user_id", name="uq_group_order_members_group_user"
        ),
        CheckConstraint(
            "role IN ('organizer', 'member')",
            name="ck_group_order_members_role",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_order_id: Mapped[int] = mapped_column(
        ForeignKey("group_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="member")
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
    removed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    group: Mapped[GroupOrder] = relationship("GroupOrder", back_populates="members")
    user: Mapped[User] = relationship("User")


class GroupOrderItem(Base):
    __tablename__ = "group_order_items"
    __table_args__ = (
        UniqueConstraint(
            "group_order_id",
            "member_user_id",
            "dish_id",
            name="uq_group_order_items_group_member_dish",
        ),
        CheckConstraint(
            "quantity > 0",
            name="ck_group_order_items_quantity_positive",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_order_id: Mapped[int] = mapped_column(
        ForeignKey("group_orders.id", ondelete="CASCADE"), nullable=False, index=True
    )
    member_user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), nullable=False, index=True
    )
    dish_id: Mapped[str] = mapped_column(
        String(10), ForeignKey("dishes.id"), nullable=False
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
    )

    group: Mapped[GroupOrder] = relationship("GroupOrder", back_populates="items")
    member: Mapped[User] = relationship("User")
    dish: Mapped[Dish] = relationship("Dish")
