from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.auth.dependencies import get_current_user
from backend.app.models.user import User
from backend.app.repositories.agent_conversations import (
    ConversationNotFound,
    ConversationSummaryRecord,
    MAX_CONVERSATION_TITLE_LENGTH,
    TurnAlreadyRunning,
    normalize_conversation_title,
)
from backend.app.services.agent_conversation_persistence import (
    AgentConversationPersistenceService,
)


router = APIRouter(prefix="/api/conversations", tags=["conversations"])


def _iso_utc(value: datetime) -> datetime:
    return (
        value.replace(tzinfo=timezone.utc)
        if value.tzinfo is None
        else value.astimezone(timezone.utc)
    )


class ConversationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=MAX_CONVERSATION_TITLE_LENGTH)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return normalize_conversation_title(value)


class ConversationRenameRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=MAX_CONVERSATION_TITLE_LENGTH)

    @field_validator("title")
    @classmethod
    def validate_title(cls, value: str) -> str:
        return normalize_conversation_title(value)


class ConversationSummaryResponse(BaseModel):
    id: UUID
    title: str
    custom_title: str | None = None
    created_at: datetime
    updated_at: datetime
    last_activity_at: datetime
    message_count: int
    has_pending_confirmation: bool
    has_summary: bool


class ConversationListResponse(BaseModel):
    conversations: list[ConversationSummaryResponse]
    total: int
    limit: int
    offset: int


class ConversationMessageResponse(BaseModel):
    id: str
    role: str
    text: str
    created_at: datetime
    sequence: int
    turn_id: UUID
    confirmable: bool = False
    order_result: dict | None = None


class ConversationDetailResponse(ConversationSummaryResponse):
    messages: list[ConversationMessageResponse]


def get_conversation_persistence() -> AgentConversationPersistenceService:
    return AgentConversationPersistenceService()


def _to_summary_response(record: ConversationSummaryRecord) -> ConversationSummaryResponse:
    updated_at = _iso_utc(record.updated_at)
    return ConversationSummaryResponse(
        id=record.id,
        title=record.title,
        custom_title=record.custom_title,
        created_at=_iso_utc(record.created_at),
        updated_at=updated_at,
        last_activity_at=updated_at,
        message_count=record.message_count,
        has_pending_confirmation=record.has_pending_confirmation,
        has_summary=record.has_summary,
    )


@router.get("", response_model=ConversationListResponse)
def list_conversations(
    current_user: Annotated[User, Depends(get_current_user)],
    persistence: Annotated[
        AgentConversationPersistenceService, Depends(get_conversation_persistence)
    ],
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ConversationListResponse:
    records, total = persistence.list_conversations(
        current_user.id, limit=limit, offset=offset
    )
    return ConversationListResponse(
        conversations=[_to_summary_response(record) for record in records],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=ConversationSummaryResponse, status_code=status.HTTP_201_CREATED)
def create_conversation(
    current_user: Annotated[User, Depends(get_current_user)],
    persistence: Annotated[
        AgentConversationPersistenceService, Depends(get_conversation_persistence)
    ],
    payload: ConversationCreateRequest | None = None,
) -> ConversationSummaryResponse:
    title = payload.title if payload is not None else None
    try:
        created = persistence.create_conversation(current_user.id, title=title)
        summary = persistence.get_conversation_summary(created.id, current_user.id)
    except ConversationNotFound:
        raise HTTPException(status_code=404, detail="Authenticated user not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return _to_summary_response(summary)


@router.get("/{conversation_id}", response_model=ConversationDetailResponse)
def get_conversation(
    conversation_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    persistence: Annotated[
        AgentConversationPersistenceService, Depends(get_conversation_persistence)
    ],
) -> ConversationDetailResponse:
    try:
        detail = persistence.get_conversation_detail(conversation_id, current_user.id)
    except ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found.") from None
    summary = _to_summary_response(detail.summary)
    return ConversationDetailResponse(
        **summary.model_dump(),
        messages=[
            ConversationMessageResponse(
                id=msg.id,
                role=msg.role,
                text=msg.text,
                created_at=_iso_utc(msg.created_at),
                sequence=msg.sequence,
                turn_id=msg.turn_id,
                confirmable=msg.confirmable,
                order_result=msg.order_result,
            )
            for msg in detail.messages
        ],
    )


@router.patch("/{conversation_id}", response_model=ConversationSummaryResponse)
def rename_conversation(
    conversation_id: UUID,
    payload: ConversationRenameRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    persistence: Annotated[
        AgentConversationPersistenceService, Depends(get_conversation_persistence)
    ],
) -> ConversationSummaryResponse:
    try:
        summary = persistence.rename_conversation(
            conversation_id, current_user.id, payload.title
        )
    except ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found.") from None
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return _to_summary_response(summary)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_conversation(
    conversation_id: UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    persistence: Annotated[
        AgentConversationPersistenceService, Depends(get_conversation_persistence)
    ],
) -> Response:
    try:
        persistence.delete_conversation(conversation_id, current_user.id)
    except ConversationNotFound:
        raise HTTPException(status_code=404, detail="Conversation not found.") from None
    except TurnAlreadyRunning as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)
