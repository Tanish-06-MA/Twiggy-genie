from __future__ import annotations

from threading import Lock
from typing import Annotated, TypedDict
from uuid import UUID

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]


class Conversation(TypedDict):
    owner_user_id: int
    messages: list[AnyMessage]


class InMemoryConversationStore:
    """Temporary single-process conversation storage; data is lost on restart."""

    def __init__(self) -> None:
        self._conversations: dict[UUID, Conversation] = {}
        self._guard = Lock()

    def read(self, conversation_id: UUID, user_id: int) -> list[AnyMessage] | None:
        with self._guard:
            conversation = self._conversations.get(conversation_id)
            if conversation is None or conversation["owner_user_id"] != user_id:
                return None
            return list(conversation["messages"])

    def write(self, conversation_id: UUID, user_id: int, messages: list[AnyMessage]) -> None:
        with self._guard:
            self._conversations[conversation_id] = {
                "owner_user_id": user_id,
                "messages": list(messages),
            }


conversation_store = InMemoryConversationStore()
