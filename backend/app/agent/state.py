from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from threading import Lock
from typing import Annotated, Any, TypedDict
from uuid import UUID

from langchain_core.messages import AnyMessage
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
