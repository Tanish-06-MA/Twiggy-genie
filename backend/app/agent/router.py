from __future__ import annotations

import logging
from datetime import datetime, timezone
from time import perf_counter
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
from groq import RateLimitError
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel, ConfigDict, Field

from backend.app.agent.confirmation import (
    ConfirmationIntent,
    classify_confirmation,
    format_preview_for_confirmation,
    pending_from_receipt,
    preview_fingerprint,
)
from backend.app.agent.graph import (
    AgentConfigurationError,
    AgentRun,
    RestaurantSearchRequiredError,
    run_agent_turn,
)
from backend.app.agent.mcp_client import MCPToolCallError, place_order_with_confirmation
from backend.app.agent.state import conversation_store
from backend.app.agent.trace import AgentTrace, build_agent_trace
from backend.app.auth.dependencies import bearer_scheme, get_current_user
from backend.app.models.user import User


router = APIRouter(prefix="/api/agent", tags=["agent"])
logger = logging.getLogger(__name__)


class AgentChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str = Field(min_length=1, max_length=4000)
    conversation_id: UUID | None = None


class AgentChatResponse(BaseModel):
    conversation_id: UUID
    response: str
    trace: AgentTrace
    order_result: dict[str, Any] | None = None


def _finish_deterministically(
    *,
    conversation_id: UUID,
    user_id: int,
    messages: list,
    user_message: str,
    response_text: str,
    request_started_at: float,
    order_result: dict[str, Any] | None = None,
    placement_attempted: bool = False,
) -> AgentChatResponse:
    updated_messages = [
        *messages,
        HumanMessage(content=user_message),
        AIMessage(content=response_text),
    ]
    conversation_store.write(conversation_id, user_id, updated_messages, None)
    trace = build_agent_trace([], 0).model_copy(
        update={
            "request_latency_ms": round((perf_counter() - request_started_at) * 1000, 3),
            "tool_call_count": 1 if placement_attempted else 0,
            "tool_names": ["place_order"] if placement_attempted else [],
        }
    )
    return AgentChatResponse(
        conversation_id=conversation_id,
        response=response_text,
        trace=trace,
        order_result=order_result,
    )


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
    conversation = conversation_store.read(conversation_id, current_user.id)
    if payload.conversation_id is not None and conversation is None:
        raise HTTPException(status_code=404, detail="Conversation not found.")
    messages = list(conversation["messages"]) if conversation else []
    pending = conversation["pending_confirmation"] if conversation else None
    intent = classify_confirmation(payload.message)

    if intent is not ConfirmationIntent.OTHER:
        if pending is None:
            return _finish_deterministically(
                conversation_id=conversation_id,
                user_id=current_user.id,
                messages=messages,
                user_message=payload.message,
                response_text=(
                    "There is no pending order preview to confirm or cancel. "
                    "Ask me to prepare an order preview first."
                ),
                request_started_at=request_started_at,
            )

        pending = conversation_store.claim_pending(conversation_id, current_user.id)
        if pending is None:
            return _finish_deterministically(
                conversation_id=conversation_id,
                user_id=current_user.id,
                messages=messages,
                user_message=payload.message,
                response_text="There is no longer a pending order preview in this conversation.",
                request_started_at=request_started_at,
            )
        if pending.preview_fingerprint != preview_fingerprint(pending.preview):
            return _finish_deterministically(
                conversation_id=conversation_id,
                user_id=current_user.id,
                messages=messages,
                user_message=payload.message,
                response_text=(
                    "The saved order preview could not be verified, so I did not place an order. "
                    "Please review the cart and request a fresh preview."
                ),
                request_started_at=request_started_at,
            )
        if datetime.now(timezone.utc) >= pending.expires_at:
            return _finish_deterministically(
                conversation_id=conversation_id,
                user_id=current_user.id,
                messages=messages,
                user_message=payload.message,
                response_text=(
                    "That order preview has expired, so I did not place an order. "
                    "Please review the cart and request a fresh preview."
                ),
                request_started_at=request_started_at,
            )
        if intent is ConfirmationIntent.NO:
            return _finish_deterministically(
                conversation_id=conversation_id,
                user_id=current_user.id,
                messages=messages,
                user_message=payload.message,
                response_text="Cancelled the pending order preview. I did not place an order.",
                request_started_at=request_started_at,
            )
        if intent is ConfirmationIntent.AMBIGUOUS:
            return _finish_deterministically(
                conversation_id=conversation_id,
                user_id=current_user.id,
                messages=messages,
                user_message=payload.message,
                response_text=(
                    "That was not a clear confirmation, so I did not place an order and cleared "
                    "the preview. Please request a fresh preview, then reply exactly YES or NO."
                ),
                request_started_at=request_started_at,
            )

        try:
            order_result = await place_order_with_confirmation(
                credentials.credentials, pending.confirmation_id
            )
        except MCPToolCallError:
            return _finish_deterministically(
                conversation_id=conversation_id,
                user_id=current_user.id,
                messages=messages,
                user_message=payload.message,
                response_text=(
                    "The backend rejected this preview, so no order was placed. "
                    "Please review the cart and request a fresh preview."
                ),
                request_started_at=request_started_at,
                placement_attempted=True,
            )
        except Exception as exc:
            logger.error(
                "Agent order placement failed unexpectedly (error_type=%s)",
                type(exc).__name__,
            )
            return _finish_deterministically(
                conversation_id=conversation_id,
                user_id=current_user.id,
                messages=messages,
                user_message=payload.message,
                response_text=(
                    "I could not verify the placement result. This preview has been consumed "
                    "in this conversation; check your orders before starting a new preview."
                ),
                request_started_at=request_started_at,
                placement_attempted=True,
            )

        order_id = order_result.get("order_id")
        return _finish_deterministically(
            conversation_id=conversation_id,
            user_id=current_user.id,
            messages=messages,
            user_message=payload.message,
            response_text=f"Your order was placed successfully. Order ID: {order_id}.",
            request_started_at=request_started_at,
            order_result=order_result,
            placement_attempted=True,
        )

    if pending is not None:
        # Expire consent before the model can handle a new request or mutate the cart.
        conversation_store.claim_pending(conversation_id, current_user.id)
    messages.append(HumanMessage(content=payload.message))

    try:
        agent_run: AgentRun = await run_agent_turn(messages, credentials.credentials)
    except AgentConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    except RateLimitError as exc:
        retry_after = exc.response.headers.get("retry-after")
        headers = {"Retry-After": retry_after} if retry_after else None
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                "Our AI service is currently handling too many requests. "
                "Please wait a little and try again."
            ),
            headers=headers,
        ) from None
    except RestaurantSearchRequiredError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Restaurant search could not be completed. Please try again.",
        ) from None
    except Exception as exc:
        logger.error(
            "Agent turn failed unexpectedly (error_type=%s)", type(exc).__name__
        )
        raise HTTPException(
            status_code=502,
            detail="The agent could not complete this request.",
        ) from None

    receipt = agent_run.preview_receipt
    pending = pending_from_receipt(receipt) if receipt else None
    if receipt is not None:
        response_text = format_preview_for_confirmation(receipt)
        updated_messages = [*agent_run.messages, AIMessage(content=response_text)]
    else:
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
        updated_messages = agent_run.messages

    conversation_store.write(
        conversation_id, current_user.id, updated_messages, pending
    )
    trace = agent_run.trace.model_copy(
        update={"request_latency_ms": round((perf_counter() - request_started_at) * 1000, 3)}
    )
    return AgentChatResponse(
        conversation_id=conversation_id,
        response=response_text,
        trace=trace,
    )
