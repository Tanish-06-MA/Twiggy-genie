
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import String, DateTime, JSON, Boolean, Numeric, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.database import Base

if TYPE_CHECKING:
    from backend.app.models.agent_conversation import AgentConversation


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)

    name: Mapped[str] = mapped_column(String(100), nullable=False)

    email: Mapped[str] = mapped_column(
        String(255),
        unique=True,
        index=True,
        nullable=False
    )

    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    city: Mapped[str] = mapped_column(String(50), nullable=False, default="Bengaluru")

    diet: Mapped[str] = mapped_column(String(20), nullable=False, default="nonveg")

    allergens: Mapped[list] = mapped_column(JSON, nullable=False, default=list)

    budget: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, default=Decimal("500.00"), server_default=text("500")
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        default=datetime.utcnow,
        nullable=False
    )

    agent_conversations: Mapped[list[AgentConversation]] = relationship(
        "AgentConversation",
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
