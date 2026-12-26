from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from typing import Iterable
from uuid import UUID

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage, message_to_dict, messages_from_dict
from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import Session, selectinload

from backend.app.models.agent_conversation import AgentConversation
from backend.app.models.agent_message import AgentMessage
from backend.app.models.agent_turn import AgentTurn, AgentTurnStatus
from backend.app.models.order import Order
from backend.app.models.order_confirmation import OrderConfirmation
from backend.app.models.user import User
from backend.app.schemas.tracking import OrderTrackingResponse
from backend.app.services.order_tracking import advance_order_status, order_response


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
    title: str | None = None


@dataclass(frozen=True)
class ConversationSummaryRecord:
    id: UUID
    user_id: int
    title: str
    custom_title: str | None
    created_at: datetime
    updated_at: datetime
    message_count: int
    has_pending_confirmation: bool
    has_summary: bool


@dataclass(frozen=True)
class ConversationDisplayMessage:
    id: str
    role: str
    text: str
    created_at: datetime
    sequence: int
    turn_id: UUID
    confirmable: bool = False
    order_result: dict | None = None


@dataclass(frozen=True)
class ConversationDetailRecord:
    summary: ConversationSummaryRecord
    messages: tuple[ConversationDisplayMessage, ...]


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
MAX_CONVERSATION_TITLE_LENGTH = 120
DERIVED_TITLE_MAX_LENGTH = 60
DEFAULT_CONVERSATION_TITLE = "New chat"
_PREVIEW_CONFIRMATION_TEXT = (
    "Reply YES to place this exact order, or NO to discard this preview."
)


def normalize_conversation_title(title: str) -> str:
    collapsed = " ".join(title.split())
    if not collapsed:
        raise ValueError("Conversation title cannot be blank.")
    if len(collapsed) > MAX_CONVERSATION_TITLE_LENGTH:
        raise ValueError(
            f"Conversation title must be {MAX_CONVERSATION_TITLE_LENGTH} characters or fewer."
        )
    return collapsed


def _extract_message_text(payload: dict | None) -> str:
    if not isinstance(payload, dict):
        return ""
    data = payload.get("data")
    content = data.get("content") if isinstance(data, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            block["text"]
            for block in content
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        )
    return ""


def derive_conversation_title(
    explicit_title: str | None, first_user_payload: dict | None = None
) -> str:
    if isinstance(explicit_title, str):
        cleaned = " ".join(explicit_title.split())
        if cleaned:
            return cleaned
    text = " ".join(_extract_message_text(first_user_payload).split())
    if not text:
        return DEFAULT_CONVERSATION_TITLE
    if len(text) <= DERIVED_TITLE_MAX_LENGTH:
        return text
    cutoff = text.rfind(" ", 0, DERIVED_TITLE_MAX_LENGTH - 1)
    if cutoff < DERIVED_TITLE_MAX_LENGTH // 2:
        cutoff = DERIVED_TITLE_MAX_LENGTH - 1
    return text[:cutoff].rstrip(" ,;:-") + "\u2026"


def _extract_positive_order_id(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return None
    return value


def extract_authoritative_order_id(
    messages: Iterable[BaseMessage],
) -> int | None:
    """Extract an order_id strictly from backend-written AIMessage metadata or
    structured track_order ToolMessage outputs — never from LLM prose."""
    tracked_order_id: int | None = None
    for message in messages:
        if isinstance(message, AIMessage) and not message.tool_calls:
            candidate = _extract_positive_order_id(
                (message.additional_kwargs or {}).get("order_id")
            )
            if candidate is not None:
                tracked_order_id = candidate
        elif (
            isinstance(message, ToolMessage)
            and message.name == "track_order"
            and message.status != "error"
        ):
            payload = message.content
            parsed: dict | None = None
            if isinstance(payload, dict):
                parsed = payload
            elif isinstance(payload, str):
                try:
                    raw = json.loads(payload)
                    parsed = raw if isinstance(raw, dict) else None
                except (TypeError, ValueError):
                    parsed = None
            if parsed is not None:
                candidate = _extract_positive_order_id(parsed.get("order_id"))
                if candidate is not None:
                    tracked_order_id = candidate
    return tracked_order_id


def _serialize_order_for_ui(order: Order) -> dict:
    return OrderTrackingResponse.model_validate(order_response(order)).model_dump(
        mode="json"
    )


def _is_active_confirmation(confirmation: OrderConfirmation | None) -> bool:
    if confirmation is None or confirmation.used or confirmation.invalidated:
        return False
    expires = confirmation.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    else:
        expires = expires.astimezone(timezone.utc)
    return expires > datetime.now(timezone.utc)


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
            title=row.title,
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

    def create_conversation(
        self, user_id: int, title: str | None = None
    ) -> ConversationRecord:
        if self.db.get(User, user_id) is None:
            raise ConversationNotFound("Authenticated user was not found.")
        normalized_title = (
            normalize_conversation_title(title) if title is not None else None
        )
        row = AgentConversation(user_id=user_id, title=normalized_title)
        self.db.add(row)
        self.db.flush()
        self.db.refresh(row)
        return self._conversation_record(row)

    def _build_summaries(
        self, rows: list[AgentConversation]
    ) -> list[ConversationSummaryRecord]:
        if not rows:
            return []
        ids = [row.id for row in rows]
        counts = dict(
            self.db.execute(
                select(AgentMessage.conversation_id, func.count(AgentMessage.id))
                .where(
                    AgentMessage.conversation_id.in_(ids),
                    AgentMessage.role.in_(("user", "assistant")),
                )
                .group_by(AgentMessage.conversation_id)
            ).all()
        )
        first_seq_subq = (
            select(
                AgentMessage.conversation_id.label("conversation_id"),
                func.min(AgentMessage.sequence).label("min_seq"),
            )
            .where(
                AgentMessage.conversation_id.in_(ids),
                AgentMessage.role == "user",
            )
            .group_by(AgentMessage.conversation_id)
            .subquery()
        )
        first_user_payloads = {
            cid: payload
            for cid, payload in self.db.execute(
                select(AgentMessage.conversation_id, AgentMessage.payload).join(
                    first_seq_subq,
                    (AgentMessage.conversation_id == first_seq_subq.c.conversation_id)
                    & (AgentMessage.sequence == first_seq_subq.c.min_seq),
                )
            ).all()
        }
        confirmation_ids = [
            row.pending_order_confirmation_id
            for row in rows
            if row.pending_order_confirmation_id is not None
        ]
        confirmations = (
            {
                conf.id: conf
                for conf in self.db.scalars(
                    select(OrderConfirmation).where(
                        OrderConfirmation.id.in_(confirmation_ids)
                    )
                ).all()
            }
            if confirmation_ids
            else {}
        )
        return [
            ConversationSummaryRecord(
                id=row.id,
                user_id=row.user_id,
                title=derive_conversation_title(row.title, first_user_payloads.get(row.id)),
                custom_title=row.title,
                created_at=row.created_at,
                updated_at=row.updated_at,
                message_count=int(counts.get(row.id, 0)),
                has_pending_confirmation=(
                    row.pending_order_confirmation_id is not None
                    and confirmations.get(row.pending_order_confirmation_id) is not None
                    and confirmations[row.pending_order_confirmation_id].user_id == row.user_id
                    and _is_active_confirmation(confirmations[row.pending_order_confirmation_id])
                ),
                has_summary=bool(row.summary_text),
            )
            for row in rows
        ]

    def list_conversations(
        self, user_id: int, limit: int = 30, offset: int = 0
    ) -> tuple[list[ConversationSummaryRecord], int]:
        if limit < 1 or limit > 100:
            raise ValueError("limit must be between 1 and 100.")
        if offset < 0:
            raise ValueError("offset cannot be negative.")
        total = int(
            self.db.scalar(
                select(func.count(AgentConversation.id)).where(
                    AgentConversation.user_id == user_id
                )
            )
            or 0
        )
        rows = list(
            self.db.scalars(
                select(AgentConversation)
                .where(AgentConversation.user_id == user_id)
                .order_by(AgentConversation.updated_at.desc(), AgentConversation.id.desc())
                .limit(limit)
                .offset(offset)
            ).all()
        )
        return self._build_summaries(rows), total

    def get_conversation_summary(
        self, conversation_id: UUID, user_id: int
    ) -> ConversationSummaryRecord:
        row = self.db.scalar(
            select(AgentConversation).where(
                AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id,
            )
        )
        if row is None:
            raise ConversationNotFound("Conversation not found.")
        return self._build_summaries([row])[0]

    def get_conversation_detail(
        self, conversation_id: UUID, user_id: int
    ) -> ConversationDetailRecord:
        row = self.db.scalar(
            select(AgentConversation).where(
                AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id,
            )
        )
        if row is None:
            raise ConversationNotFound("Conversation not found.")
        summary = self._build_summaries([row])[0]
        message_rows = list(
            self.db.scalars(
                select(AgentMessage)
                .where(AgentMessage.conversation_id == conversation_id)
                .order_by(AgentMessage.sequence)
            ).all()
        )
        visible_messages: list[ConversationDisplayMessage] = []
        message_order_ids: list[int | None] = []
        if message_rows:
            decoded_messages = deserialize_langchain_messages(message_rows)
            turn_tracked_order_id: dict[UUID, int] = {}
            for stored, decoded in zip(message_rows, decoded_messages):
                if stored.role == "tool" and isinstance(decoded, ToolMessage):
                    tracked_id = extract_authoritative_order_id([decoded])
                    if tracked_id is not None:
                        turn_tracked_order_id[stored.turn_id] = tracked_id
            for stored, decoded in zip(message_rows, decoded_messages):
                if stored.role == "user":
                    text = _extract_message_text(stored.payload).strip()
                    if text:
                        visible_messages.append(
                            ConversationDisplayMessage(
                                id=f"msg-{stored.id}",
                                role="user",
                                text=text,
                                created_at=stored.created_at,
                                sequence=stored.sequence,
                                turn_id=stored.turn_id,
                            )
                        )
                        message_order_ids.append(None)
                elif (
                    stored.role == "assistant"
                    and isinstance(decoded, AIMessage)
                    and not decoded.tool_calls
                ):
                    text = _extract_message_text(stored.payload).strip()
                    if text:
                        order_id = extract_authoritative_order_id([decoded])
                        if order_id is None:
                            order_id = turn_tracked_order_id.get(stored.turn_id)
                        visible_messages.append(
                            ConversationDisplayMessage(
                                id=f"msg-{stored.id}",
                                role="assistant",
                                text=text,
                                created_at=stored.created_at,
                                sequence=stored.sequence,
                                turn_id=stored.turn_id,
                            )
                        )
                        message_order_ids.append(order_id)

        candidate_order_ids = {oid for oid in message_order_ids if oid is not None}
        live_orders_by_id: dict[int, dict] = {}
        if candidate_order_ids:
            orders = list(
                self.db.scalars(
                    select(Order)
                    .where(Order.id.in_(candidate_order_ids), Order.user_id == user_id)
                    .options(selectinload(Order.items))
                ).all()
            )
            changed = False
            for order in orders:
                if advance_order_status(order):
                    changed = True
                live_orders_by_id[order.id] = _serialize_order_for_ui(order)
            if changed:
                self.db.flush()

        for idx, order_id in enumerate(message_order_ids):
            if order_id is not None and order_id in live_orders_by_id:
                msg = visible_messages[idx]
                visible_messages[idx] = ConversationDisplayMessage(
                    id=msg.id,
                    role=msg.role,
                    text=msg.text,
                    created_at=msg.created_at,
                    sequence=msg.sequence,
                    turn_id=msg.turn_id,
                    confirmable=msg.confirmable,
                    order_result=live_orders_by_id[order_id],
                )
        if (
            summary.has_pending_confirmation
            and visible_messages
            and visible_messages[-1].role == "assistant"
            and _PREVIEW_CONFIRMATION_TEXT in visible_messages[-1].text
        ):
            last = visible_messages[-1]
            visible_messages[-1] = ConversationDisplayMessage(
                id=last.id,
                role=last.role,
                text=last.text,
                created_at=last.created_at,
                sequence=last.sequence,
                turn_id=last.turn_id,
                confirmable=True,
                order_result=last.order_result,
            )
        return ConversationDetailRecord(
            summary=summary,
            messages=tuple(visible_messages),
        )

    def rename_conversation(
        self, conversation_id: UUID, user_id: int, title: str
    ) -> ConversationSummaryRecord:
        normalized_title = normalize_conversation_title(title)
        result = self.db.execute(
            update(AgentConversation)
            .where(
                AgentConversation.id == conversation_id,
                AgentConversation.user_id == user_id,
            )
            .values(
                title=normalized_title,
                version=AgentConversation.version + 1,
                updated_at=datetime.now(timezone.utc),
            )
        )
        if result.rowcount != 1:
            raise ConversationNotFound("Conversation not found.")
        return self.get_conversation_summary(conversation_id, user_id)

    def delete_conversation(self, conversation_id: UUID, user_id: int) -> None:
        # Lock the owned conversation row before checking for running turns.
        row = self._touch_owned_conversation(conversation_id, user_id)
        running_turn = self.db.scalar(
            select(AgentTurn.id).where(
                AgentTurn.conversation_id == conversation_id,
                AgentTurn.status == "running",
            )
        )
        if running_turn is not None:
            raise TurnAlreadyRunning(
                "Cannot delete a conversation while a response is running."
            )
        # Delete children explicitly so deletion cascades cleanly even if SQLite
        # foreign_keys PRAGMA is off on a connection. Never delete OrderConfirmation.
        self.db.execute(
            delete(AgentMessage).where(AgentMessage.conversation_id == conversation_id)
        )
        self.db.execute(
            delete(AgentTurn).where(AgentTurn.conversation_id == conversation_id)
        )
        self.db.delete(row)
        self.db.flush()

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
                updated_at=datetime.now(timezone.utc),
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
                updated_at=datetime.now(timezone.utc),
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
                updated_at=datetime.now(timezone.utc),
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
