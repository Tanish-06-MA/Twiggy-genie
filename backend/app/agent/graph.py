from __future__ import annotations

import os
import json
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass
from time import perf_counter
from typing import Any, NoReturn

from langchain_core.callbacks import AsyncCallbackHandler, BaseCallbackHandler
from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, ToolException
from langchain_openai import ChatOpenAI
from langgraph.errors import GraphRecursionError
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from pydantic import SecretStr

from backend.app.agent.mcp_client import PreviewReceipt, get_agent_tools
from backend.app.agent.state import (
    MAX_AGENT_REQUEST_BYTES,
    AgentState,
    fit_messages_to_payload_budget,
)
from backend.app.agent.trace import AgentTrace, build_agent_trace


logger = logging.getLogger(__name__)
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"
DEFAULT_OPENROUTER_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
AGENT_RECURSION_LIMIT = 12
_CART_MUTATION_TOOL_NAMES = frozenset(
    {"add_to_cart", "update_cart_item", "replace_cart_item"}
)
RECURSION_LIMIT_FALLBACK_MESSAGE = (
    "I couldn't finish this request in a single step without repeating actions. "
    "Please try asking for one step at a time (for example, check your cart or "
    "specify the restaurant and dish)."
)


AGENT_SYSTEM_PROMPT = (
    "You are Twiggy Genie, a food ordering assistant. Use the available tools for live "
    "restaurant, menu, cart, preview, and order tracking information. Use prior conversation "
    "turns to understand follow-up requests, but verify current cart facts with view_cart. "
    "Use cuisine only for actual cuisine categories such as South Indian, North Indian, Chinese, or Biryani. "
    "Dietary labels such as veg, vegetarian, non-veg, eggetarian, and Jain may be passed as a dietary search "
    "term; the search service applies them as an additional filter and still enforces the authenticated user's "
    "saved diet and allergen restrictions. Never describe a result as satisfying a dietary request unless the "
    "tool returned it under that filter. "
    "For restaurant availability, use availability='open' only when the user asks for open restaurants, "
    "availability='closed' only when the user asks for closed restaurants, and availability='any' when "
    "they do not specify. Base your answer on the actual search results: when results exist, name the "
    "restaurants and state each result's is_open status accurately. Never claim there are no results "
    "when search_restaurants returned matching restaurants. Do not describe an 'any' result set as open-only. "
    "Ask one concise clarification only when an essential choice is ambiguous or missing; "
    "never invent a restaurant, dish, quantity, or user preference. For an exact quantity "
    "change, inspect the cart and use update_cart_item. For an incremental request such as "
    "'add one more', use add_to_cart with only the requested increment. For a dish swap, "
    "inspect the cart and eligible get_menu first, then use replace_cart_item; it preserves "
    "the current quantity and atomically enforces the backend's guardrails. Follow tool "
    "results and never claim an action succeeded unless its tool confirms success. When restaurant search is "
    "only a step toward a specific menu or cart request, do not list unrelated restaurants; answer with the "
    "requested item/action and confirmed details. You cannot place orders: "
    "there is no placement tool available to you. Never infer user confirmation from earlier "
    "messages and never invent or repeat a confirmation ID. When an order preview succeeds, "
    "the application will present the authoritative summary and ask the user to confirm. For restaurant "
    "hours questions, call search_restaurants and distinguish its open_hours scheduled daily local-time range "
    "from is_open, the current status evaluated in Asia/Kolkata. Treat any is_open value from an earlier turn as "
    "non-authoritative; call search_restaurants when current live open/closed status is needed. Do not infer opening days or future reopening "
    "times that the tool does not return. If a named restaurant is not on the returned page, check later pages "
    "before saying it is absent."
)


class AgentConfigurationError(RuntimeError):
    pass


class RestaurantSearchRequiredError(RuntimeError):
    """An explicit restaurant-search turn did not produce a valid MCP result."""


def _openai_compatible_request_payload_bytes(
    model: Any, bound_model: Any, messages: list[AnyMessage]
) -> int:
    """Estimate the complete OpenAI-compatible chat-completions JSON body.

    ChatOpenAI builds the same payload it sends to OpenRouter, including tools,
    stream mode, model defaults, and converted LangChain messages. Authorization
    headers and secrets are not part of this body.
    """
    bound_kwargs = getattr(bound_model, "kwargs", {})
    if hasattr(model, "_get_request_payload"):
        payload = model._get_request_payload(messages, **bound_kwargs)
    else:
        payload = {
            "messages": [message.model_dump(mode="json") for message in messages],
            **bound_kwargs,
        }
    return len(json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8"))


@dataclass(frozen=True)
class AgentRun:
    messages: list[AnyMessage]
    trace: AgentTrace
    preview_receipt: PreviewReceipt | None = None


def _configured_model() -> ChatOpenAI:
    api_key = os.getenv("OPENROUTER_API_KEY")
    model_name = os.getenv("OPENROUTER_MODEL", DEFAULT_OPENROUTER_MODEL)
    if not api_key:
        raise AgentConfigurationError("Agent configuration is missing: OPENROUTER_API_KEY")
    return ChatOpenAI(
        model=model_name,
        api_key=SecretStr(api_key),
        base_url=OPENROUTER_BASE_URL,
        streaming=True,
        max_retries=0,
    )


_RESTAURANT_SEARCH_REQUEST = re.compile(
    r"\b(?:search(?:\s+for)?|find|show|list|browse|recommend|look\s+for)\b"
    r".{0,120}\brestaurants?\b",
    re.IGNORECASE,
)
_NEGATED_SEARCH_REQUEST = re.compile(
    r"\b(?:do\s+not|don't|dont|never|stop|no\s+need\s+to)\s+"
    r"(?:search|find|show|list|browse|recommend)\b",
    re.IGNORECASE,
)
_RESTAURANT_HOURS_REQUEST = re.compile(
    r"\b(?:what\s+time|when)\b.{0,100}\b(?:open|opens|opening|close|closes|closing|reopen)\b|"
    r"\b(?:opening|closing)\s+hours\b|"
    r"\b(?:is|are|does)\b.{0,80}\b(?:open|closed|reopen)\b",
    re.IGNORECASE,
)
_NON_RESTAURANT_STATE_QUERY = re.compile(
    r"\b(?:order|orders|cart|preview|confirmation|account|chat|ticket)\b",
    re.IGNORECASE,
)
_MENTIONS_RESTAURANT = re.compile(r"\brestaurants?\b", re.IGNORECASE)
_AVAILABILITY_LIST_REQUEST = re.compile(
    r"\b(?:open|closed)\s+restaurants?\b", re.IGNORECASE
)


def _has_recent_uncompacted_search(messages: Sequence[AnyMessage]) -> bool:
    """True only if the immediately preceding turn has a valid uncompacted search result."""
    human_indices = [
        index for index, message in enumerate(messages) if isinstance(message, HumanMessage)
    ]
    if len(human_indices) < 2:
        return False
    previous_turn_messages = messages[human_indices[-2] + 1 : human_indices[-1]]
    for message in previous_turn_messages:
        if (
            not isinstance(message, ToolMessage)
            or message.name != "search_restaurants"
            or message.status == "error"
        ):
            continue
        payload = _search_payload(message)
        if (
            payload is not None
            and isinstance(payload.get("results"), list)
            and not payload.get("compacted")
        ):
            return True
    return False


def requires_restaurant_search(messages: Sequence[AnyMessage]) -> bool:
    """Gate only on explicit discovery language in the latest user message."""
    latest_user_message = next(
        (message for message in reversed(messages) if isinstance(message, HumanMessage)),
        None,
    )
    if latest_user_message is None or not isinstance(latest_user_message.content, str):
        return False
    text = latest_user_message.content.strip()
    if text.casefold() in {"yes", "yes.", "no", "no."}:
        return False
    if _NEGATED_SEARCH_REQUEST.search(text):
        return False
    if _RESTAURANT_SEARCH_REQUEST.search(text) or _AVAILABILITY_LIST_REQUEST.search(text):
        return True
    if not _RESTAURANT_HOURS_REQUEST.search(text):
        return False
    if _NON_RESTAURANT_STATE_QUERY.search(text) and not _MENTIONS_RESTAURANT.search(text):
        return False
    if _has_recent_uncompacted_search(messages):
        return False
    return True


def requires_restaurant_listing(messages: Sequence[AnyMessage]) -> bool:
    latest_user_message = next(
        (message for message in reversed(messages) if isinstance(message, HumanMessage)),
        None,
    )
    if latest_user_message is None or not isinstance(latest_user_message.content, str):
        return False
    text = latest_user_message.content.strip()
    return bool(
        _RESTAURANT_SEARCH_REQUEST.search(text)
        or _AVAILABILITY_LIST_REQUEST.search(text)
    ) and not bool(_NEGATED_SEARCH_REQUEST.search(text))


def _successful_search_result(message: ToolMessage) -> bool:
    if message.status == "error":
        return False
    payload = _search_payload(message)
    return bool(payload is not None and isinstance(payload.get("results"), list))


def _latest_tool_batch(messages: Sequence[AnyMessage]) -> list[ToolMessage]:
    """Return ToolMessages appended by the most recent ToolNode execution only."""
    batch: list[ToolMessage] = []
    for message in reversed(messages):
        if isinstance(message, ToolMessage):
            batch.append(message)
        else:
            break
    batch.reverse()
    return batch


def _completed_preview_order_batch(messages: Sequence[AnyMessage]) -> bool:
    """True when the latest tool batch produced a valid preview with no cart mutation."""
    batch = _latest_tool_batch(messages)
    if not batch:
        return False
    preview_succeeded = any(
        message.name == "preview_order" and message.status != "error"
        for message in batch
    )
    if not preview_succeeded:
        return False
    mutated_in_same_batch = any(
        message.name in _CART_MUTATION_TOOL_NAMES and message.status != "error"
        for message in batch
    )
    return not mutated_in_same_batch


def build_agent_graph(
    tools: Sequence[BaseTool], model=None, *, require_restaurant_search: bool = False,
    request_context_filter=None,
):
    base_model = model or _configured_model()
    llm = base_model.bind_tools(list(tools))

    async def call_model(state: AgentState) -> dict[str, list[AnyMessage]]:
        request_messages = (
            request_context_filter(state["messages"], llm, base_model)
            if request_context_filter is not None
            else state["messages"]
        )
        response = await llm.ainvoke(request_messages)
        return {"messages": [response]}

    graph = StateGraph(AgentState)
    graph.add_node("assistant", call_model)
    # MCP business-rule rejections arrive as ToolException and become tool
    # messages for the model. Unexpected exceptions still propagate to the API.
    graph.add_node("tools", ToolNode(list(tools), handle_tool_errors=(ToolException,)))
    if require_restaurant_search:
        if not any(tool.name == "search_restaurants" for tool in tools):
            raise RestaurantSearchRequiredError(
                "Restaurant search is unavailable for this request."
            )
        required_search_llm = base_model.bind_tools(
            list(tools), tool_choice="search_restaurants"
        )
        required_search_call_ids: set[str] = set()

        async def call_required_search(state: AgentState) -> dict[str, list[AnyMessage]]:
            request_messages = (
                request_context_filter(state["messages"], required_search_llm, base_model)
                if request_context_filter is not None
                else state["messages"]
            )
            response = await required_search_llm.ainvoke(request_messages)
            calls = response.tool_calls if isinstance(response, AIMessage) else []
            if len(calls) != 1 or calls[0].get("name") != "search_restaurants":
                raise RestaurantSearchRequiredError(
                    "The required restaurant search did not run. Please try again."
                )
            call_id = calls[0].get("id")
            if isinstance(call_id, str):
                required_search_call_ids.add(call_id)
            return {"messages": [response]}

        def after_required_search_call(state: AgentState) -> str:
            latest = state["messages"][-1]
            if (
                isinstance(latest, AIMessage)
                and len(latest.tool_calls) == 1
                and latest.tool_calls[0].get("name") == "search_restaurants"
            ):
                return "tools"
            return "search_failed"

        def after_required_search_tool(state: AgentState) -> str:
            if _completed_preview_order_batch(state["messages"]):
                return END
            result = next(
                (
                    message for message in reversed(state["messages"])
                    if isinstance(message, ToolMessage)
                    and message.tool_call_id in required_search_call_ids
                ),
                None,
            )
            return "assistant" if result and _successful_search_result(result) else "search_failed"

        def reject_missing_search(state: AgentState) -> NoReturn:
            raise RestaurantSearchRequiredError(
                "The required restaurant search did not return a result. Please try again."
            )

        graph.add_node("required_search", call_required_search)
        graph.add_node("search_failed", reject_missing_search)
        graph.add_edge(START, "required_search")
        graph.add_conditional_edges(
            "required_search",
            after_required_search_call,
            {"tools": "tools", "search_failed": "search_failed"},
        )
        graph.add_conditional_edges(
            "tools",
            after_required_search_tool,
            {"assistant": "assistant", "search_failed": "search_failed", END: END},
        )
        graph.add_edge("search_failed", END)
        graph.add_conditional_edges("assistant", tools_condition, {"tools": "tools", END: END})
    else:
        def after_tools(state: AgentState) -> str:
            if _completed_preview_order_batch(state["messages"]):
                return END
            return "assistant"

        graph.add_edge(START, "assistant")
        graph.add_conditional_edges("assistant", tools_condition, {"tools": "tools", END: END})
        graph.add_conditional_edges("tools", after_tools, {"assistant": "assistant", END: END})
    return graph.compile()


def _search_payload(message: ToolMessage) -> dict | None:
    content = message.content
    if isinstance(content, dict):
        return content
    if isinstance(content, list):
        content = "".join(
            block.get("text", "") for block in content if isinstance(block, dict)
        )
    if isinstance(content, str):
        try:
            payload = json.loads(content)
        except (TypeError, ValueError):
            return None
        return payload if isinstance(payload, dict) else None
    return None


def _ground_restaurant_search_response(messages: list[AnyMessage]) -> list[AnyMessage]:
    latest_result: dict | None = None
    for message in messages:
        if isinstance(message, ToolMessage) and message.name == "search_restaurants":
            latest_result = _search_payload(message)
    if not latest_result:
        return messages

    results = latest_result.get("results")
    if not isinstance(results, list):
        return messages
    restaurants = [
        item for item in results
        if isinstance(item, dict)
        and isinstance(item.get("name"), str)
        and isinstance(item.get("is_open"), bool)
    ]
    if not restaurants:
        return messages

    response_index: int | None = None
    response: AIMessage | None = None
    response_text = ""
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if (
            isinstance(message, AIMessage)
            and not message.tool_calls
            and isinstance(message.content, str)
        ):
            response_index = index
            response = message
            response_text = message.content
            break
    if response_index is None or response is None:
        return messages
    no_results_claim = re.search(
        r"\b(?:no|zero)\b.{0,100}\b(?:restaurants?|options?|results?)\b|"
        r"\b(?:cannot|can't|couldn't) find\b.{0,100}\b(?:restaurants?|options?)\b",
        response_text,
        re.IGNORECASE,
    )
    normalized_response = response_text.casefold()
    all_results_present = all(
        item["name"].casefold() in normalized_response
        and ("open" if item["is_open"] else "closed") in normalized_response
        for item in restaurants
    )
    if no_results_claim or not all_results_present:
        summary_lines = [
            f"- {item['name']} — {'open' if item['is_open'] else 'closed'}"
            for item in restaurants
        ]
        grounded_response = "Restaurants returned by the search:\n" + "\n".join(summary_lines)
        updated = list(messages)
        updated[response_index] = response.model_copy(update={"content": grounded_response})
        return updated
    return messages


async def run_agent_turn(messages: list[AnyMessage], bearer_token: str, *, on_event=None) -> AgentRun:
    started_at = perf_counter()
    preview_receipt: PreviewReceipt | None = None
    restaurant_search_diagnostics: list[dict] = []

    def remember_preview(receipt: PreviewReceipt) -> None:
        nonlocal preview_receipt
        preview_receipt = receipt

    def invalidate_preview() -> None:
        nonlocal preview_receipt
        preview_receipt = None

    tools = await get_agent_tools(
        bearer_token,
        on_preview=remember_preview,
        on_cart_mutation=invalidate_preview,
        on_restaurant_search_diagnostics=restaurant_search_diagnostics.append,
    )
    search_required = requires_restaurant_search(messages)
    if not messages or not isinstance(messages[0], SystemMessage):
        messages = [SystemMessage(content=AGENT_SYSTEM_PROMPT), *messages]
    initial_message_count = len(messages)
    latest_request_budget = {"estimated_request_bytes": 0, "tool_schema_bytes": 0}

    def fit_for_request(request_messages, bound_model, request_model):
        fitted, budget = fit_messages_to_payload_budget(
            list(request_messages),
            lambda candidate: _openai_compatible_request_payload_bytes(
                request_model, bound_model, candidate
            ),
            max_bytes=MAX_AGENT_REQUEST_BYTES,
        )
        tool_schema_bytes = len(
            json.dumps(getattr(bound_model, "kwargs", {}).get("tools", []), ensure_ascii=False, default=str).encode("utf-8")
        )
        latest_request_budget["estimated_request_bytes"] = budget["estimated_request_bytes"]
        latest_request_budget["tool_schema_bytes"] = tool_schema_bytes
        logger.info(
            "Agent provider request budget (estimated_body_bytes=%d max_body_bytes=%d tool_schema_bytes=%d message_count=%d dropped_turns=%d)",
            budget["estimated_request_bytes"], MAX_AGENT_REQUEST_BYTES, tool_schema_bytes,
            budget["message_count"], budget["dropped_turns"],
        )
        return fitted

    graph = build_agent_graph(
        tools,
        require_restaurant_search=search_required,
        request_context_filter=fit_for_request,
    )

    callbacks: list[BaseCallbackHandler] = []
    if on_event is not None:
        class StreamEvents(AsyncCallbackHandler):
            async def on_llm_new_token(
                self,
                token: str | list[str | dict[str, Any]],
                *,
                chunk: Any = None,
                run_id: Any = None,
                parent_run_id: Any = None,
                tags: list[str] | None = None,
                **kwargs: Any,
            ) -> None:
                message = getattr(chunk, "message", None)
                # Tool-call argument chunks are implementation data, not chat text.
                if getattr(message, "tool_call_chunks", None) or getattr(message, "tool_calls", None):
                    return
                if isinstance(token, str) and token:
                    await on_event({"type": "delta", "text": token})

            async def on_tool_start(
                self,
                serialized: dict[str, Any],
                input_str: str,
                *,
                name: str | None = None,
                run_id: Any = None,
                parent_run_id: Any = None,
                tags: list[str] | None = None,
                metadata: dict[str, Any] | None = None,
                inputs: dict[str, Any] | None = None,
                **kwargs: Any,
            ) -> None:
                await on_event({"type": "tool_start", "tool": name or serialized.get("name", "tool")})

            async def on_tool_end(
                self,
                output: Any,
                *,
                name: str | None = None,
                run_id: Any = None,
                parent_run_id: Any = None,
                tags: list[str] | None = None,
                **kwargs: Any,
            ) -> None:
                await on_event({"type": "tool_end", "tool": name or "tool"})

        callbacks.append(StreamEvents())
    config: RunnableConfig = {"recursion_limit": AGENT_RECURSION_LIMIT}
    if callbacks:
        config["callbacks"] = callbacks
    try:
        result = await graph.ainvoke({"messages": messages}, config=config)
    except GraphRecursionError:
        elapsed_ms = (perf_counter() - started_at) * 1000
        logger.warning(
            "Agent turn reached LangGraph recursion limit (limit=%d)",
            AGENT_RECURSION_LIMIT,
        )
        fallback_message = AIMessage(content=RECURSION_LIMIT_FALLBACK_MESSAGE)
        trace = build_agent_trace(
            [fallback_message],
            elapsed_ms,
            restaurant_search_diagnostics=restaurant_search_diagnostics,
        )
        return AgentRun(
            messages=[*messages, fallback_message],
            trace=trace,
            preview_receipt=None,
        )
    except Exception as exc:
        if getattr(exc, "status_code", None) == 413:
            logger.warning(
                "OpenRouter rejected preflight-bounded request (status=413 estimated_body_bytes=%d max_body_bytes=%d tool_schema_bytes=%d error_type=%s)",
                latest_request_budget["estimated_request_bytes"], MAX_AGENT_REQUEST_BYTES,
                latest_request_budget["tool_schema_bytes"], type(exc).__name__,
            )
        raise
    elapsed_ms = (perf_counter() - started_at) * 1000
    updated_messages = result["messages"]
    turn_messages = updated_messages[initial_message_count:]
    if requires_restaurant_listing(messages):
        turn_messages = _ground_restaurant_search_response(turn_messages)
    updated_messages = [*updated_messages[:initial_message_count], *turn_messages]
    # Persist a bounded history as well, so process memory does not retain
    # unbounded old tool payloads between turns. Keep the newest full turn even
    # if its response text pushes storage just over the next-request budget.
    trace = build_agent_trace(
        turn_messages,
        elapsed_ms,
        restaurant_search_diagnostics=restaurant_search_diagnostics,
    )
    return AgentRun(
        messages=updated_messages,
        trace=trace,
        preview_receipt=preview_receipt,
    )
