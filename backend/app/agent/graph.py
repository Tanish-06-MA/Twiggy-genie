from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from time import perf_counter

from langchain_core.messages import AnyMessage, SystemMessage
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


def build_agent_graph(tools: Sequence[BaseTool], model=None):
    llm = (model or _configured_model()).bind_tools(list(tools))

    async def call_model(state: AgentState) -> dict[str, list[AnyMessage]]:
        response = await llm.ainvoke(state["messages"])
        return {"messages": [response]}

    graph = StateGraph(AgentState)
    graph.add_node("assistant", call_model)
    # MCP business-rule rejections arrive as ToolException and become tool
    # messages for the model. Unexpected exceptions still propagate to the API.
    graph.add_node("tools", ToolNode(list(tools), handle_tool_errors=(ToolException,)))
    graph.add_edge(START, "assistant")
    graph.add_conditional_edges("assistant", tools_condition, {"tools": "tools", END: END})
    graph.add_edge("tools", "assistant")
    return graph.compile()


async def run_agent_turn(messages: list[AnyMessage], bearer_token: str) -> AgentRun:
    started_at = perf_counter()
    preview_receipt: PreviewReceipt | None = None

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
    )
    graph = build_agent_graph(tools)
    if not messages or not isinstance(messages[0], SystemMessage):
        messages = [SystemMessage(content=AGENT_SYSTEM_PROMPT), *messages]
    initial_message_count = len(messages)
    result = await graph.ainvoke({"messages": messages})
    elapsed_ms = (perf_counter() - started_at) * 1000
    updated_messages = result["messages"]
    trace = build_agent_trace(updated_messages[initial_message_count:], elapsed_ms)
    return AgentRun(
        messages=updated_messages,
        trace=trace,
        preview_receipt=preview_receipt,
    )
