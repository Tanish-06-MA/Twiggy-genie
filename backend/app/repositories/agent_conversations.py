from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Iterable
from uuid import UUID

from langchain_core.messages import BaseMessage, message_to_dict, messages_from_dict
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from backend.app.models.agent_conversation import AgentConversation
from backend.app.models.agent_message import AgentMessage
from backend.app.models.agent_turn import AgentTurn, AgentTurnStatus
from backend.app.models.order_confirmation import OrderConfirmation
from backend.app.models.user import User


class ConversationPersistenceError(RuntimeError):
    """Base exception for conversation persistence operations."""


class ConversationNotFound(ConversationPersistenceError):
    """Conversation is missing or does not belong to the requested user."""


class TurnNotFound(ConversationPersistenceError):
    """Turn is missing or does not belong to the requested conversation."""


class TurnStateConflict(ConversationPersistenceError):
    """Turn has already left the running state."""


class TurnAlreadyRunning(ConversationPersistenceError):
    """Another request is currently executing in this conversation."""


class PersistenceConflict(ConversationPersistenceError):
    """Optimistic concurrency or unique-reference conflict."""


class MessageSerializationError(ConversationPersistenceError):
    """LangChain message cannot be represented as JSON safely."""


class UnsafeErrorCode(ValueError):
    """Error code must be a short stable code without user or secret content."""


@dataclass(frozen=True)
class ConversationRecord:
    id: UUID
    user_id: int
    created_at: datetime
    updated_at: datetime
    version: int
    summary_text: str | None
    summary_through_sequence: int
    pending_order_confirmation_id: int | None


@dataclass(frozen=True)
class TurnRecord:
    id: UUID
    conversation_id: UUID
    client_request_id: UUID
    status: AgentTurnStatus
    created_at: datetime
    updated_at: datetime
    error_code: str | None


@dataclass(frozen=True)
class MessageRecord:
    id: int
    conversation_id: UUID
    turn_id: UUID
    sequence: int
    role: str
    payload: dict
    created_at: datetime


@dataclass(frozen=True)
class ConversationHistory:
    conversation: ConversationRecord
    turns: tuple[TurnRecord, ...]
    messages: tuple[MessageRecord, ...]


@dataclass(frozen=True)
class TurnStartResult:
    turn: TurnRecord
    claimed: bool


@dataclass(frozen=True)
class ConfirmationReference:
    order_confirmation_id: int
    confirmation_id: str
    expires_at: datetime
    subtotal: Decimal = Decimal("0")
    requires_extra_confirmation: bool = False
    extra_confirmed: bool = False


_ROLE_BY_LANGCHAIN_TYPE = {
    "system": "system",
    "human": "user",
    "ai": "assistant",
    "tool": "tool",
}
_SAFE_ERROR_CODE = re.compile(r"[A-Z0-9][A-Z0-9_.-]{0,79}\Z")


def serialize_langchain_message(message: BaseMessage) -> tuple[str, dict]:
    if not isinstance(message, BaseMessage):
        raise MessageSerializationError("Only LangChain BaseMessage instances can be persisted.")
    role = _ROLE_BY_LANGCHAIN_TYPE.get(message.type)
    if role is None:
        raise MessageSerializationError("Unsupported LangChain message type.")
    try:
        payload = json.loads(json.dumps(message_to_dict(message), ensure_ascii=False))
    except (TypeError, ValueError, OverflowError):
        raise MessageSerializationError("LangChain message metadata must be JSON-compatible.") from None
    return role, payload


def deserialize_langchain_messages(messages: Iterable[AgentMessage | MessageRecord]) -> list[BaseMessage]:
    payloads = [message.payload for message in messages]
    try:
        return messages_from_dict(payloads)
    except (TypeError, ValueError, KeyError):
        raise MessageSerializationError("Stored LangChain message payload is invalid.") from None


class AgentConversationRepository:
    """Session-bound SQLAlchemy operations. The caller owns the transaction."""

    def __init__(self, db: Session):
        self.db = db

    @staticmethod
    def _conversation_record(row: AgentConversation) -> ConversationRecord:
        return ConversationRecord(
            id=row.id,
            user_id=row.user_id,
            created_at=row.created_at,
            updated_at=row.updated_at,
            version=row.version,
            summary_text=row.summary_text,
            summary_through_sequence=row.summary_through_sequence,
            pending_order_confirmation_id=row.pending_order_confirmation_id,
        )

    @staticmethod
    def _turn_record(row: AgentTurn) -> TurnRecord:
        return TurnRecord(
            id=row.id,
            conversation_id=row.conversation_id,
            client_request_id=row.client_request_id,
            status=row.status,
            created_at=row.created_at,
            updated_at=row.updated_at,
            error_code=row.error_code,
        )

    @staticmethod
    def _message_record(row: AgentMessage) -> MessageRecord:
        return MessageRecord(
            id=row.id,
            conversation_id=row.conversation_id,
            turn_id=row.turn_id,
            sequence=row.sequence,
            role=row.role,
            payload=row.payload,
            created_at=row.created_at,
        )

    def create_conversation(self, user_id: int) -> ConversationRecord:
        if self.db.get(User, user_id) is None:
            raise ConversationNotFound("Authenticated user was not found.")
        row = AgentConversation(user_id=user_id)
        self.db.add(row)
        self.db.flush()
        self.db.refresh(row)
        return self._conversation_record(row)

    def get_conversation(self, conversation_id: UUID, user_id: int) -> ConversationRecord:
        row = self.db.scalar(
            select(AgentConversation).where(
                AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id,
            )
        )
        if row is None:
            raise ConversationNotFound("Conversation not found.")
        return self._conversation_record(row)

    def _touch_owned_conversation(self, conversation_id: UUID, user_id: int) -> AgentConversation:
        result = self.db.execute(
            update(AgentConversation)
            .where(
                AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id,
            )
            .values(
                version=AgentConversation.version + 1,
                updated_at=func.now(),
            )
        )
        if result.rowcount != 1:
            raise ConversationNotFound("Conversation not found.")
        row = self.db.scalar(
            select(AgentConversation).where(AgentConversation.id == conversation_id)
        )
        if row is None:
            raise ConversationNotFound("Conversation not found.")
        return row

    def update_summary(
        self,
        conversation_id: UUID,
        user_id: int,
        summary_text: str | None,
        summary_through_sequence: int,
        expected_version: int,
    ) -> ConversationRecord:
        if summary_through_sequence < 0:
            raise ValueError("summary_through_sequence cannot be negative.")
        max_sequence = (
            select(func.coalesce(func.max(AgentMessage.sequence), 0))
            .where(AgentMessage.conversation_id == conversation_id)
            .scalar_subquery()
        )
        result = self.db.execute(
            update(AgentConversation)
            .where(
                AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id,
                AgentConversation.version == expected_version,
                AgentConversation.summary_through_sequence <= summary_through_sequence,
                max_sequence >= summary_through_sequence,
            )
            .values(
                summary_text=summary_text,
                summary_through_sequence=summary_through_sequence,
                version=AgentConversation.version + 1,
                updated_at=func.now(),
            )
        )
        if result.rowcount != 1:
            row = self.db.scalar(
                select(AgentConversation).where(
                    AgentConversation.id == conversation_id,
                    AgentConversation.user_id == user_id,
                )
            )
            if row is None:
                raise ConversationNotFound("Conversation not found.")
            raise PersistenceConflict(
                "Conversation version changed or summary sequence is outside the persisted history."
            )
        row = self.db.scalar(
            select(AgentConversation).where(AgentConversation.id == conversation_id)
        )
        if row is None:
            raise ConversationNotFound("Conversation not found.")
        return self._conversation_record(row)

    def append_messages(
        self,
        conversation_id: UUID,
        user_id: int,
        turn_id: UUID,
        messages: Iterable[BaseMessage],
    ) -> list[MessageRecord]:
        serialized = [serialize_langchain_message(message) for message in messages]
        if not serialized:
            return []

        # This UPDATE is both the PostgreSQL row lock and the SQLite write-lock
        # acquisition point. The sequence read and inserts happen under it.
        self._touch_owned_conversation(conversation_id, user_id)
        turn = self.db.scalar(
            select(AgentTurn).where(
                AgentTurn.id == turn_id,
                AgentTurn.conversation_id == conversation_id,
                AgentTurn.status == "running",
            )
        )
        if turn is None:
            raise TurnNotFound("Running turn not found for this conversation.")
        last_sequence = self.db.scalar(
            select(func.coalesce(func.max(AgentMessage.sequence), 0)).where(
                AgentMessage.conversation_id == conversation_id
            )
        )
        rows = [
            AgentMessage(
                conversation_id=conversation_id,
                turn_id=turn_id,
                sequence=last_sequence + offset,
                role=role,
                payload=payload,
            )
            for offset, (role, payload) in enumerate(serialized, start=1)
        ]
        self.db.add_all(rows)
        self.db.flush()
        return [self._message_record(row) for row in rows]

    def get_messages(self, conversation_id: UUID, user_id: int) -> list[MessageRecord]:
        self.get_conversation(conversation_id, user_id)
        rows = self.db.scalars(
            select(AgentMessage)
            .where(AgentMessage.conversation_id == conversation_id)
            .order_by(AgentMessage.sequence)
        ).all()
        return [self._message_record(row) for row in rows]

    def get_messages_by_turn(
        self, conversation_id: UUID, user_id: int, turn_id: UUID
    ) -> list[MessageRecord]:
        self.get_conversation(conversation_id, user_id)
        rows = self.db.scalars(
            select(AgentMessage)
            .where(
                AgentMessage.conversation_id == conversation_id,
                AgentMessage.turn_id == turn_id,
            )
            .order_by(AgentMessage.sequence)
        ).all()
        return [self._message_record(row) for row in rows]

    def get_history(self, conversation_id: UUID, user_id: int) -> ConversationHistory:
        conversation = self.get_conversation(conversation_id, user_id)
        turn_rows = self.db.scalars(
            select(AgentTurn)
            .where(AgentTurn.conversation_id == conversation_id)
            .order_by(AgentTurn.created_at, AgentTurn.id)
        ).all()
        message_rows = self.db.scalars(
            select(AgentMessage)
            .where(AgentMessage.conversation_id == conversation_id)
            .order_by(AgentMessage.sequence)
        ).all()
        observed_version = self.db.scalar(
            select(AgentConversation.version).where(
                AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id,
            )
        )
        if observed_version is None:
            raise ConversationNotFound("Conversation not found.")
        if observed_version != conversation.version:
            raise PersistenceConflict("Conversation changed while its history snapshot was loading.")
        return ConversationHistory(
            conversation=conversation,
            turns=tuple(self._turn_record(row) for row in turn_rows),
            messages=tuple(self._message_record(row) for row in message_rows),
        )

    def start_turn(
        self, conversation_id: UUID, user_id: int, client_request_id: UUID
    ) -> TurnStartResult:
        self._touch_owned_conversation(conversation_id, user_id)
        existing = self.db.scalar(
            select(AgentTurn).where(
                AgentTurn.conversation_id == conversation_id,
                AgentTurn.client_request_id == client_request_id,
            )
        )
        if existing is not None:
            return TurnStartResult(self._turn_record(existing), claimed=False)
        running = self.db.scalar(
            select(AgentTurn.id).where(
                AgentTurn.conversation_id == conversation_id,
                AgentTurn.status == "running",
            )
        )
        if running is not None:
            raise TurnAlreadyRunning("Another request is already running in this conversation.")
        row = AgentTurn(
            conversation_id=conversation_id,
            client_request_id=client_request_id,
            status="running",
        )
        self.db.add(row)
        self.db.flush()
        return TurnStartResult(self._turn_record(row), claimed=True)

    def _transition_turn(
        self,
        conversation_id: UUID,
        user_id: int,
        turn_id: UUID,
        status: AgentTurnStatus,
        error_code: str | None,
    ) -> TurnRecord:
        self._touch_owned_conversation(conversation_id, user_id)
        result = self.db.execute(
            update(AgentTurn)
            .where(
                AgentTurn.id == turn_id,
                AgentTurn.conversation_id == conversation_id,
                AgentTurn.status == "running",
            )
            .values(status=status, error_code=error_code, updated_at=func.now())
        )
        if result.rowcount != 1:
            exists = self.db.scalar(
                select(AgentTurn.id).where(
                    AgentTurn.id == turn_id,
                    AgentTurn.conversation_id == conversation_id,
                )
            )
            if exists is None:
                raise TurnNotFound("Turn not found for this conversation.")
            raise TurnStateConflict("Turn is no longer running.")
        row = self.db.scalar(select(AgentTurn).where(AgentTurn.id == turn_id))
        if row is None:
            raise TurnNotFound("Turn not found for this conversation.")
        return self._turn_record(row)

    def complete_turn(
        self, conversation_id: UUID, user_id: int, turn_id: UUID
    ) -> TurnRecord:
        return self._transition_turn(conversation_id, user_id, turn_id, "completed", None)

    def fail_turn(
        self, conversation_id: UUID, user_id: int, turn_id: UUID, error_code: str
    ) -> TurnRecord:
        if not _SAFE_ERROR_CODE.fullmatch(error_code):
            raise UnsafeErrorCode("error_code must be a stable uppercase code without message content.")
        return self._transition_turn(conversation_id, user_id, turn_id, "failed", error_code)

    def associate_pending_confirmation(
        self, conversation_id: UUID, user_id: int, order_confirmation_id: int
    ) -> ConversationRecord:
        conversation = self._touch_owned_conversation(conversation_id, user_id)
        confirmation = self.db.scalar(
            select(OrderConfirmation).where(
                OrderConfirmation.id == order_confirmation_id,
                OrderConfirmation.user_id == user_id,
            )
        )
        if confirmation is None:
            raise ConversationNotFound("Order confirmation not found for this user.")
        conversation.pending_order_confirmation_id = confirmation.id
        self.db.flush()
        return self._conversation_record(conversation)

    def associate_pending_confirmation_by_public_id(
        self, conversation_id: UUID, user_id: int, confirmation_id: str
    ) -> ConversationRecord:
        confirmation = self.db.scalar(
            select(OrderConfirmation).where(
                OrderConfirmation.confirmation_id == confirmation_id,
                OrderConfirmation.user_id == user_id,
            )
        )
        if confirmation is None:
            raise ConversationNotFound("Order confirmation not found for this user.")
        return self.associate_pending_confirmation(
            conversation_id, user_id, confirmation.id
        )

    def get_pending_confirmation(
        self, conversation_id: UUID, user_id: int
    ) -> ConfirmationReference | None:
        conversation = self.db.scalar(
            select(AgentConversation).where(
                AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id,
            )
        )
        if conversation is None:
            raise ConversationNotFound("Conversation not found.")
        if conversation.pending_order_confirmation_id is None:
            return None
        confirmation = self.db.scalar(
            select(OrderConfirmation).where(
                OrderConfirmation.id == conversation.pending_order_confirmation_id,
                OrderConfirmation.user_id == user_id,
            )
        )
        if confirmation is None:
            return None
        return ConfirmationReference(
            confirmation.id,
            confirmation.confirmation_id,
            confirmation.expires_at,
            subtotal=confirmation.subtotal,
            requires_extra_confirmation=bool(confirmation.requires_extra_confirmation),
            extra_confirmed=bool(confirmation.extra_confirmed),
        )

    def claim_pending_confirmation(
        self, conversation_id: UUID, user_id: int
    ) -> ConfirmationReference | None:
        # Acquire a write lock before reading the pointer. This makes concurrent
        # claims serialize on SQLite and PostgreSQL, without touching the
        # authoritative OrderConfirmation.used/invalidated fields.
        result = self.db.execute(
            update(AgentConversation)
            .where(
                AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id,
                AgentConversation.pending_order_confirmation_id.is_not(None),
            )
            .values(
                version=AgentConversation.version + 1,
                updated_at=func.now(),
            )
        )
        if result.rowcount != 1:
            self.get_conversation(conversation_id, user_id)
            return None
        conversation = self.db.scalar(
            select(AgentConversation).where(AgentConversation.id == conversation_id)
        )
        if conversation is None or conversation.pending_order_confirmation_id is None:
            return None
        confirmation = self.db.scalar(
            select(OrderConfirmation).where(
                OrderConfirmation.id == conversation.pending_order_confirmation_id,
                OrderConfirmation.user_id == user_id,
            )
        )
        if confirmation is None:
            conversation.pending_order_confirmation_id = None
            self.db.flush()
            return None
        reference = ConfirmationReference(
            confirmation.id,
            confirmation.confirmation_id,
            confirmation.expires_at,
            subtotal=confirmation.subtotal,
            requires_extra_confirmation=bool(confirmation.requires_extra_confirmation),
            extra_confirmed=bool(confirmation.extra_confirmed),
        )
        conversation.pending_order_confirmation_id = None
        self.db.flush()
        return reference
