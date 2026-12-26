from __future__ import annotations

from typing import Callable, TypeVar
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from backend.app.database import SessionLocal
from backend.app.models.agent_turn import AgentTurnStatus
from backend.app.repositories.agent_conversations import (
    AgentConversationRepository,
    ConfirmationReference,
    ConversationDetailRecord,
    ConversationHistory,
    ConversationRecord,
    ConversationSummaryRecord,
    MessageRecord,
    PersistenceConflict,
    TurnRecord,
    TurnStartResult,
    deserialize_langchain_messages,
)
from langchain_core.messages import BaseMessage


T = TypeVar("T")


class AgentConversationPersistenceService:
    """Short-transaction facade for the agent conversation repository.

    Each write opens and commits one SessionLocal-style transaction. Callers
    should persist a turn claim before any LLM/MCP work and use separate calls
    for later message/status changes, so no database transaction spans network IO.
    """

    def __init__(self, session_factory: sessionmaker = SessionLocal):
        self._session_factory = session_factory

    def _write(self, operation: Callable[[AgentConversationRepository], T]) -> T:
        try:
            with self._session_factory.begin() as db:
                result = operation(AgentConversationRepository(db))
            return result
        except IntegrityError:
            raise PersistenceConflict(
                "Conversation state conflicts with an existing database constraint."
            ) from None

    def _read(self, operation: Callable[[AgentConversationRepository], T]) -> T:
        with self._session_factory() as db:
            return operation(AgentConversationRepository(db))

    def create_conversation(
        self, user_id: int, title: str | None = None
    ) -> ConversationRecord:
        return self._write(
            lambda repository: repository.create_conversation(user_id, title=title)
        )

    def list_conversations(
        self, user_id: int, limit: int = 30, offset: int = 0
    ) -> tuple[list[ConversationSummaryRecord], int]:
        return self._read(
            lambda repository: repository.list_conversations(
                user_id, limit=limit, offset=offset
            )
        )

    def get_conversation_summary(
        self, conversation_id: UUID, user_id: int
    ) -> ConversationSummaryRecord:
        return self._read(
            lambda repository: repository.get_conversation_summary(
                conversation_id, user_id
            )
        )

    def get_conversation_detail(
        self, conversation_id: UUID, user_id: int
    ) -> ConversationDetailRecord:
        # Use _write so any elapsed simulator status advance on an embedded
        # order tracking card is committed authoritatively to the database.
        return self._write(
            lambda repository: repository.get_conversation_detail(
                conversation_id, user_id
            )
        )

    def rename_conversation(
        self, conversation_id: UUID, user_id: int, title: str
    ) -> ConversationSummaryRecord:
        return self._write(
            lambda repository: repository.rename_conversation(
                conversation_id, user_id, title
            )
        )

    def delete_conversation(self, conversation_id: UUID, user_id: int) -> None:
        self._write(
            lambda repository: repository.delete_conversation(conversation_id, user_id)
        )

    def get_conversation(self, conversation_id: UUID, user_id: int) -> ConversationRecord:
        return self._read(
            lambda repository: repository.get_conversation(conversation_id, user_id)
        )

    def update_summary(
        self,
        conversation_id: UUID,
        user_id: int,
        summary_text: str | None,
        summary_through_sequence: int,
        expected_version: int,
    ) -> ConversationRecord:
        return self._write(
            lambda repository: repository.update_summary(
                conversation_id,
                user_id,
                summary_text,
                summary_through_sequence,
                expected_version,
            )
        )

    def append_messages(
        self,
        conversation_id: UUID,
        user_id: int,
        turn_id: UUID,
        messages: list[BaseMessage],
    ) -> list[MessageRecord]:
        return self._write(
            lambda repository: repository.append_messages(
                conversation_id, user_id, turn_id, messages
            )
        )

    def get_messages(self, conversation_id: UUID, user_id: int) -> list[MessageRecord]:
        return self._read(
            lambda repository: repository.get_messages(conversation_id, user_id)
        )

    def get_messages_by_turn(
        self, conversation_id: UUID, user_id: int, turn_id: UUID
    ) -> list[MessageRecord]:
        return self._read(
            lambda repository: repository.get_messages_by_turn(
                conversation_id, user_id, turn_id
            )
        )

    def get_history(self, conversation_id: UUID, user_id: int) -> ConversationHistory:
        return self._read(
            lambda repository: repository.get_history(conversation_id, user_id)
        )

    def get_langchain_messages(self, conversation_id: UUID, user_id: int) -> list[BaseMessage]:
        return deserialize_langchain_messages(self.get_messages(conversation_id, user_id))

    def start_turn(
        self, conversation_id: UUID, user_id: int, client_request_id: UUID
    ) -> TurnStartResult:
        return self._write(
            lambda repository: repository.start_turn(
                conversation_id, user_id, client_request_id
            )
        )

    def complete_turn(
        self, conversation_id: UUID, user_id: int, turn_id: UUID
    ) -> TurnRecord:
        return self._write(
            lambda repository: repository.complete_turn(
                conversation_id, user_id, turn_id
            )
        )

    def fail_turn(
        self,
        conversation_id: UUID,
        user_id: int,
        turn_id: UUID,
        error_code: str,
    ) -> TurnRecord:
        return self._write(
            lambda repository: repository.fail_turn(
                conversation_id, user_id, turn_id, error_code
            )
        )

    def transition_turn(
        self,
        conversation_id: UUID,
        user_id: int,
        turn_id: UUID,
        status: AgentTurnStatus,
        error_code: str | None = None,
    ) -> TurnRecord:
        if status == "completed":
            return self.complete_turn(conversation_id, user_id, turn_id)
        if status == "failed" and error_code is not None:
            return self.fail_turn(conversation_id, user_id, turn_id, error_code)
        raise ValueError("A turn can transition only to completed or failed.")

    def associate_pending_confirmation(
        self, conversation_id: UUID, user_id: int, order_confirmation_id: int
    ) -> ConversationRecord:
        return self._write(
            lambda repository: repository.associate_pending_confirmation(
                conversation_id, user_id, order_confirmation_id
            )
        )

    def associate_pending_confirmation_by_public_id(
        self, conversation_id: UUID, user_id: int, confirmation_id: str
    ) -> ConversationRecord:
        return self._write(
            lambda repository: repository.associate_pending_confirmation_by_public_id(
                conversation_id, user_id, confirmation_id
            )
        )

    def get_pending_confirmation(self, conversation_id: UUID, user_id: int):
        return self._read(
            lambda repository: repository.get_pending_confirmation(
                conversation_id, user_id
            )
        )

    def claim_pending_confirmation(
        self, conversation_id: UUID, user_id: int
    ) -> ConfirmationReference | None:
        """Claim the conversation pointer only; this does not authorize an order.

        A caller must already have applied the existing explicit YES/NO
        confirmation policy and must still pass the confirmation through the
        existing order placement service, which revalidates OrderConfirmation.
        """
        return self._write(
            lambda repository: repository.claim_pending_confirmation(
                conversation_id, user_id
            )
        )
