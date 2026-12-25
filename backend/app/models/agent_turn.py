from __future__ import annotations

from datetime import datetime, timezone
from typing import TYPE_CHECKING, Literal
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import Uuid

from backend.app.database import Base

if TYPE_CHECKING:
    from backend.app.models.agent_conversation import AgentConversation
    from backend.app.models.agent_message import AgentMessage


AgentTurnStatus = Literal["running", "completed", "failed"]


class AgentTurn(Base):
    __tablename__ = "agent_turns"
    __table_args__ = (
        UniqueConstraint(
            "conversation_id",
            "client_request_id",
            name="uq_agent_turns_conversation_request",
        ),
        # Required as the target for AgentMessage's composite conversation/turn FK.
        UniqueConstraint("id", "conversation_id", name="uq_agent_turns_id_conversation"),
        CheckConstraint(
            "status IN ('running', 'completed', 'failed')",
            name="ck_agent_turns_status",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("agent_conversations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_request_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    status: Mapped[AgentTurnStatus] = mapped_column(
        String(16), nullable=False, default="running", server_default=text("'running'")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc), server_default=func.now()
    )
    # Store a stable code/type only; never put prompts, tool payloads, or credentials here.
    error_code: Mapped[str | None] = mapped_column(String(80), nullable=True)

    conversation: Mapped[AgentConversation] = relationship(
        "AgentConversation", back_populates="turns"
    )
    messages: Mapped[list[AgentMessage]] = relationship(
        "AgentMessage",
        back_populates="turn",
        cascade="all, delete-orphan",
        passive_deletes=True,
        overlaps="conversation,messages",
    )
