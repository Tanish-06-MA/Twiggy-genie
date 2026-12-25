from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from threading import Lock
from typing import Annotated, Any, Callable, TypedDict
from uuid import UUID

from langchain_core.messages import AnyMessage, HumanMessage, SystemMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


@dataclass(frozen=True)
class PendingConfirmation:
    confirmation_id: str
    expires_at: datetime
    preview: dict[str, Any]
    preview_fingerprint: str


class Conversation(TypedDict):
    owner_user_id: int
    messages: list[AnyMessage]
    pending_confirmation: PendingConfirmation | None


class InMemoryConversationStore:
    """Temporary single-process conversation storage; data is lost on restart."""

    def __init__(self) -> None:
        self._conversations: dict[UUID, Conversation] = {}
        self._guard = Lock()

    def read(self, conversation_id: UUID, user_id: int) -> Conversation | None:
        with self._guard:
            conversation = self._conversations.get(conversation_id)
            if conversation is None or conversation["owner_user_id"] != user_id:
                return None
            return {
                "owner_user_id": conversation["owner_user_id"],
                "messages": list(conversation["messages"]),
                "pending_confirmation": deepcopy(conversation["pending_confirmation"]),
            }

    def write(
        self,
        conversation_id: UUID,
        user_id: int,
        messages: list[AnyMessage],
        pending_confirmation: PendingConfirmation | None,
    ) -> None:
        with self._guard:
            existing = self._conversations.get(conversation_id)
            if existing is not None and existing["owner_user_id"] != user_id:
                raise RuntimeError("Conversation ownership changed during the request.")
            self._conversations[conversation_id] = {
                "owner_user_id": user_id,
                "messages": list(messages),
                "pending_confirmation": deepcopy(pending_confirmation),
            }

    def claim_pending(
        self, conversation_id: UUID, user_id: int
    ) -> PendingConfirmation | None:
        """Atomically consume the thread's pending confirmation before placement."""
        with self._guard:
            conversation = self._conversations.get(conversation_id)
            if conversation is None or conversation["owner_user_id"] != user_id:
                return None
            pending = conversation["pending_confirmation"]
            conversation["pending_confirmation"] = None
            return deepcopy(pending)


conversation_store = InMemoryConversationStore()


MAX_AGENT_REQUEST_BYTES = 18_000


class RequestPayloadBudgetError(ValueError):
    def __init__(self, estimated_bytes: int, max_bytes: int):
        self.estimated_bytes = estimated_bytes
        self.max_bytes = max_bytes
        super().__init__("The current agent turn exceeds the safe request budget.")


def fit_messages_to_payload_budget(
    messages: list[AnyMessage],
    payload_size: Callable[[list[AnyMessage]], int],
    *,
    max_bytes: int = MAX_AGENT_REQUEST_BYTES,
    allow_latest_overflow: bool = False,
) -> tuple[list[AnyMessage], dict[str, int]]:
    """Drop oldest complete turns until the complete serialized request fits.

    Tool-call messages and their ToolMessage results stay together because a
    whole user turn is removed at a time. The system prompt and newest turn are
    always retained. Confirmation authority is stored separately from messages.
    """
    system = [message for message in messages if isinstance(message, SystemMessage)][:1]
    turns: list[list[AnyMessage]] = []
    for message in messages:
        if isinstance(message, SystemMessage):
            continue
        if isinstance(message, HumanMessage) or not turns:
            turns.append([message])
        else:
            turns[-1].append(message)

    kept_reversed: list[list[AnyMessage]] = []
    measured_bytes = payload_size(system)
    if not turns and measured_bytes > max_bytes and not allow_latest_overflow:
        raise RequestPayloadBudgetError(measured_bytes, max_bytes)
    for turn in reversed(turns):
        candidate_turns = [turn, *reversed(kept_reversed)]
        candidate = [*system, *(message for group in candidate_turns for message in group)]
        candidate_bytes = payload_size(candidate)
        if candidate_bytes <= max_bytes:
            kept_reversed.append(turn)
            measured_bytes = candidate_bytes
            continue
        if not kept_reversed and allow_latest_overflow:
            kept_reversed.append(turn)
            measured_bytes = candidate_bytes
        elif not kept_reversed:
            raise RequestPayloadBudgetError(candidate_bytes, max_bytes)
        break

    result = [
        *system,
        *(message for group in reversed(kept_reversed) for message in group),
    ]
    dropped_turns = len(turns) - len(kept_reversed)
    return result, {
        "message_count": len(result),
        "estimated_request_bytes": measured_bytes,
        "dropped_turns": dropped_turns,
    }
