from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func, text
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from backend.app.database import Base

if TYPE_CHECKING:
    from backend.app.models.agent_message import AgentMessage
    from backend.app.models.agent_turn import AgentTurn
    from backend.app.models.order_confirmation import OrderConfirmation
    from backend.app.models.user import User


class AgentConversation(Base):
    __tablename__ = "agent_conversations"
    __table_args__ = (
        UniqueConstraint(
            "pending_order_confirmation_id",
            name="uq_agent_conversations_pending_confirmation",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc), server_default=func.now()
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    summary_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_through_sequence: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    pending_order_confirmation_id: Mapped[int | None] = mapped_column(
        ForeignKey("order_confirmations.id", ondelete="SET NULL"), nullable=True
    )

    user: Mapped[User] = relationship("User", back_populates="agent_conversations")
    pending_order_confirmation: Mapped[OrderConfirmation | None] = relationship(
        "OrderConfirmation", foreign_keys=[pending_order_confirmation_id]
    )
    messages: Mapped[list[AgentMessage]] = relationship(
        "AgentMessage",
        back_populates="conversation",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="AgentMessage.sequence",
    )
    turns: Mapped[list[AgentTurn]] = relationship(
        "AgentTurn",
        back_populates="conversation",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="AgentTurn.created_at",
    )
