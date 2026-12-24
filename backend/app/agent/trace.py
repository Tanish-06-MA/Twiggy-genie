from __future__ import annotations

import math
import os
from collections.abc import Sequence
from typing import Literal

from langchain_core.messages import AIMessage, AnyMessage, ToolMessage
from pydantic import BaseModel


class LLMCallUsage(BaseModel):
    model_name: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    usage_available: bool
    usage_source: str | None = None


class AgentTrace(BaseModel):
    request_latency_ms: float
    tool_call_count: int
    tool_names: list[str]
    tool_error_count: int
    llm_call_count: int
    llm_calls: list[LLMCallUsage]
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    token_usage_complete: bool
    input_usd_per_million: float | None
    output_usd_per_million: float | None
    estimated_cost_usd: float | None
    cost_estimate_status: Literal[
        "estimated", "pricing_not_configured", "pricing_invalid", "token_usage_missing"
    ]


def _token_count(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _llm_usage(message: AIMessage) -> LLMCallUsage:
    usage_metadata = message.usage_metadata or {}
    response_metadata = message.response_metadata or {}
    provider_usage = response_metadata.get("token_usage") or {}

    values = {
        "input_tokens": _token_count(usage_metadata.get("input_tokens")),
        "output_tokens": _token_count(usage_metadata.get("output_tokens")),
        "total_tokens": _token_count(usage_metadata.get("total_tokens")),
    }
    source_parts = ["usage_metadata"] if any(value is not None for value in values.values()) else []
    fallback_keys = {
        "input_tokens": "prompt_tokens",
        "output_tokens": "completion_tokens",
        "total_tokens": "total_tokens",
    }
    fallback_used = False
    for key, provider_key in fallback_keys.items():
        if values[key] is None:
            values[key] = _token_count(provider_usage.get(provider_key))
            fallback_used |= values[key] is not None
    if fallback_used:
        source_parts.append("response_metadata.token_usage")

    return LLMCallUsage(
        model_name=response_metadata.get("model_name") or response_metadata.get("model"),
        **values,
        usage_available=any(value is not None for value in values.values()),
        usage_source="+".join(source_parts) or None,
    )


def _configured_price(name: str) -> tuple[float | None, bool]:
    value = os.getenv(name)
    if value is None:
        return None, False
    try:
        price = float(value)
    except ValueError:
        return None, True
    if price < 0 or not math.isfinite(price):
        return None, True
    return price, False


def _sum_complete(values: list[int | None]) -> int | None:
    if not values or any(value is None for value in values):
        return None
    return sum(value for value in values if value is not None)


def build_agent_trace(messages: Sequence[AnyMessage], latency_ms: float) -> AgentTrace:
    llm_calls = [_llm_usage(message) for message in messages if isinstance(message, AIMessage)]
    tool_messages = [message for message in messages if isinstance(message, ToolMessage)]
    input_tokens = _sum_complete([usage.input_tokens for usage in llm_calls])
    output_tokens = _sum_complete([usage.output_tokens for usage in llm_calls])
    total_tokens = _sum_complete([usage.total_tokens for usage in llm_calls])
    token_usage_complete = bool(llm_calls) and all(
        usage.input_tokens is not None
        and usage.output_tokens is not None
        and usage.total_tokens is not None
        for usage in llm_calls
    )

    input_price, input_invalid = _configured_price("TWIGGY_AGENT_INPUT_USD_PER_MILLION")
    output_price, output_invalid = _configured_price("TWIGGY_AGENT_OUTPUT_USD_PER_MILLION")
    pricing_configured = input_price is not None and output_price is not None
    if input_invalid or output_invalid:
        cost_status = "pricing_invalid"
        estimated_cost = None
    elif not pricing_configured:
        cost_status = "pricing_not_configured"
        estimated_cost = None
    elif input_tokens is None or output_tokens is None:
        cost_status = "token_usage_missing"
        estimated_cost = None
    else:
        cost_status = "estimated"
        estimated_cost = (
            input_tokens * input_price + output_tokens * output_price
        ) / 1_000_000

    return AgentTrace(
        request_latency_ms=round(max(0.0, latency_ms), 3),
        tool_call_count=len(tool_messages),
        tool_names=[message.name or "unknown" for message in tool_messages],
        tool_error_count=sum(message.status == "error" for message in tool_messages),
        llm_call_count=len(llm_calls),
        llm_calls=llm_calls,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        token_usage_complete=token_usage_complete,
        input_usd_per_million=input_price,
        output_usd_per_million=output_price,
        estimated_cost_usd=estimated_cost,
        cost_estimate_status=cost_status,
    )
