from __future__ import annotations

import os
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from time import perf_counter

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool, ToolException
from langchain_groq import ChatGroq
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from backend.app.agent.mcp_client import PreviewReceipt, get_agent_tools
from backend.app.agent.state import AgentState
from backend.app.agent.trace import AgentTrace, build_agent_trace


AGENT_SYSTEM_PROMPT = (
    "You are Twiggy Genie, a food ordering assistant. Use the available tools for live "
    "restaurant, menu, cart, preview, and order tracking information. Use prior conversation "
    "turns to understand follow-up requests, but verify current cart facts with view_cart. "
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
    "results and never claim an action succeeded unless its tool confirms success. You cannot place orders: "
    "there is no placement tool available to you. Never infer user confirmation from earlier "
    "messages and never invent or repeat a confirmation ID. When an order preview succeeds, "
    "the application will present the authoritative summary and ask the user to confirm."
)


class AgentConfigurationError(RuntimeError):
    pass


class RestaurantSearchRequiredError(RuntimeError):
    """An explicit restaurant-search turn did not produce a valid MCP result."""


@dataclass(frozen=True)
class AgentRun:
    messages: list[AnyMessage]
    trace: AgentTrace
    preview_receipt: PreviewReceipt | None = None


def _configured_model() -> ChatGroq:
    api_key = os.getenv("GROQ_API_KEY")
    model_name = os.getenv("TWIGGY_AGENT_MODEL")
    missing = [
        name
        for name, value in (
            ("GROQ_API_KEY", api_key),
            ("TWIGGY_AGENT_MODEL", model_name),
        )
        if not value
    ]
    if missing:
        raise AgentConfigurationError(
            "Agent configuration is missing: " + ", ".join(missing)
        )
    return ChatGroq(model=model_name, api_key=api_key)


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
    return bool(
        _RESTAURANT_SEARCH_REQUEST.search(text)
        and not _NEGATED_SEARCH_REQUEST.search(text)
    )


def _successful_search_result(message: ToolMessage) -> bool:
    if message.status == "error":
        return False
    payload = _search_payload(message)
    return bool(payload is not None and isinstance(payload.get("results"), list))


def build_agent_graph(
    tools: Sequence[BaseTool], model=None, *, require_restaurant_search: bool = False
):
    base_model = model or _configured_model()
    llm = base_model.bind_tools(list(tools))

    async def call_model(state: AgentState) -> dict[str, list[AnyMessage]]:
        response = await llm.ainvoke(state["messages"])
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
            response = await required_search_llm.ainvoke(state["messages"])
            calls = response.tool_calls if isinstance(response, AIMessage) else []
            if len(calls) != 1 or calls[0].get("name") != "search_restaurants":
                raise RestaurantSearchRequiredError(
                    "The required restaurant search did not run. Please try again."
                )
            required_search_call_ids.add(calls[0]["id"])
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
            result = next(
                (
                    message for message in reversed(state["messages"])
                    if isinstance(message, ToolMessage)
                    and message.tool_call_id in required_search_call_ids
                ),
                None,
            )
            return "assistant" if result and _successful_search_result(result) else "search_failed"

        def reject_missing_search(_state: AgentState) -> None:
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
            {"assistant": "assistant", "search_failed": "search_failed"},
        )
        graph.add_edge("search_failed", END)
        graph.add_conditional_edges("assistant", tools_condition, {"tools": "tools", END: END})
    else:
        graph.add_edge(START, "assistant")
        graph.add_conditional_edges("assistant", tools_condition, {"tools": "tools", END: END})
        graph.add_edge("tools", "assistant")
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

    response_index = next(
        (
            index for index in range(len(messages) - 1, -1, -1)
            if isinstance(messages[index], AIMessage)
            and not messages[index].tool_calls
            and isinstance(messages[index].content, str)
        ),
        None,
    )
    if response_index is None:
        return messages
    response = messages[response_index]
    response_text = response.content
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


async def run_agent_turn(messages: list[AnyMessage], bearer_token: str) -> AgentRun:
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
    graph = build_agent_graph(tools, require_restaurant_search=search_required)
    if not messages or not isinstance(messages[0], SystemMessage):
        messages = [SystemMessage(content=AGENT_SYSTEM_PROMPT), *messages]
    initial_message_count = len(messages)
    result = await graph.ainvoke({"messages": messages})
    elapsed_ms = (perf_counter() - started_at) * 1000
    updated_messages = result["messages"]
    turn_messages = _ground_restaurant_search_response(updated_messages[initial_message_count:])
    updated_messages = [*updated_messages[:initial_message_count], *turn_messages]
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
