from __future__ import annotations

from time import perf_counter
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel, ConfigDict, Field

from backend.app.agent.graph import AgentConfigurationError, AgentRun, run_agent_turn
from backend.app.agent.state import conversation_store
from backend.app.agent.trace import AgentTrace
from backend.app.auth.dependencies import bearer_scheme, get_current_user
from backend.app.models.user import User


router = APIRouter(prefix="/api/agent", tags=["agent"])


class AgentChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)
    conversation_id: UUID | None = None


class AgentChatResponse(BaseModel):
    conversation_id: UUID
    response: str
    trace: AgentTrace


@router.post("/chat", response_model=AgentChatResponse)
async def chat(
    payload: AgentChatRequest,
    current_user: Annotated[User, Depends(get_current_user)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
) -> AgentChatResponse:
    request_started_at = perf_counter()
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    conversation_id = payload.conversation_id or uuid4()
    messages = conversation_store.read(conversation_id, current_user.id)
    if payload.conversation_id is not None and messages is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    messages = messages or []
    messages.append(HumanMessage(content=payload.message))

    try:
        agent_run: AgentRun = await run_agent_turn(messages, credentials.credentials)
    except AgentConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except Exception:
        raise HTTPException(
            status_code=502,
            detail="The agent could not complete this request.",
        ) from None

    response_message = next(
        (
            message
            for message in reversed(agent_run.messages)
            if isinstance(message, AIMessage) and not message.tool_calls
        ),
        None,
    )
    if response_message is None:
        raise HTTPException(status_code=502, detail="The agent returned no response.")
    response_text = (
        response_message.content
        if isinstance(response_message.content, str)
        else "\n".join(
            block["text"]
            for block in response_message.content
            if isinstance(block, dict) and isinstance(block.get("text"), str)
        )
    )
    conversation_store.write(conversation_id, current_user.id, agent_run.messages)
    trace = agent_run.trace.model_copy(
        update={"request_latency_ms": round((perf_counter() - request_started_at) * 1000, 3)}
    )
    return AgentChatResponse(
        conversation_id=conversation_id,
        response=response_text,
        trace=trace,
    )
