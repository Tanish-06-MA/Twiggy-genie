from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from backend.app.database import Base

if TYPE_CHECKING:
    from backend.app.models.agent_conversation import AgentConversation
    from backend.app.models.agent_turn import AgentTurn


AgentMessageRole = Literal["system", "user", "assistant", "tool"]


class AgentMessage(Base):
    __tablename__ = "agent_messages"
    __table_args__ = (
        UniqueConstraint(
            "conversation_id", "sequence", name="uq_agent_messages_conversation_sequence"
        ),
        ForeignKeyConstraint(
            ["turn_id", "conversation_id"],
            ["agent_turns.id", "agent_turns.conversation_id"],
            name="fk_agent_messages_turn_conversation",
            ondelete="CASCADE",
        ),
        CheckConstraint("sequence > 0", name="ck_agent_messages_sequence_positive"),
        CheckConstraint(
            "role IN ('system', 'user', 'assistant', 'tool')",
            name="ck_agent_messages_role",
        ),
        Index("ix_agent_messages_conversation_id", "conversation_id"),
        Index("ix_agent_messages_turn_id", "turn_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("agent_conversations.id", ondelete="CASCADE"), nullable=False
    )
    turn_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[AgentMessageRole] = mapped_column(String(16), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), server_default=func.now()
    )

    conversation: Mapped[AgentConversation] = relationship(
        "AgentConversation",
        back_populates="messages",
        foreign_keys=[conversation_id],
        overlaps="messages,turn",
    )
    turn: Mapped[AgentTurn] = relationship(
        "AgentTurn",
        back_populates="messages",
        foreign_keys=[turn_id, conversation_id],
        overlaps="conversation,messages",
    )
