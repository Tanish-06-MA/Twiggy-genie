from __future__ import annotations

import math
import json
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


class RestaurantSearchFilterCounts(BaseModel):
    restaurants_before_filtering: int | None = None
    after_city_filtering: int | None = None
    after_dietary_allergen_eligibility: int | None = None
    after_cuisine_rating_price_filters: int | None = None
    after_availability_filtering: int | None = None


class RestaurantSearchDiagnostic(BaseModel):
    availability: str | None
    city: str | None
    cuisine: str | None
    min_rating: float | None
    max_price: int | None
    open_now: bool | None
    page: int | None
    page_size: int | None
    user_diet: str | None
    user_allergen_count: int | None
    filter_counts: RestaurantSearchFilterCounts | None
    returned_total: int | None
    result_restaurant_names: list[str]
    open_result_count: int | None
    closed_result_count: int | None


class AgentTrace(BaseModel):
    request_latency_ms: float
    tool_call_count: int
    tool_names: list[str]
    tool_error_count: int
    llm_call_count: int
    llm_calls: list[LLMCallUsage]
    restaurant_searches: list[RestaurantSearchDiagnostic]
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


def _tool_payload(message: ToolMessage) -> dict | None:
    artifact = getattr(message, "artifact", None)
    if isinstance(artifact, dict):
        return artifact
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


def _restaurant_searches(
    messages: Sequence[AnyMessage],
    search_diagnostics: Sequence[dict] = (),
) -> list[RestaurantSearchDiagnostic]:
    results_by_call = {
        message.tool_call_id: message
        for message in messages
        if isinstance(message, ToolMessage) and message.name == "search_restaurants"
    }
    remaining_diagnostics = list(search_diagnostics)
    diagnostics: list[RestaurantSearchDiagnostic] = []
    for message in messages:
        if not isinstance(message, AIMessage):
            continue
        for call in message.tool_calls:
            if call.get("name") != "search_restaurants":
                continue
            arguments = call.get("args") or {}
            call_id = call.get("id")
            result_message = results_by_call.get(call_id) if call_id else None
            payload = _tool_payload(result_message) if result_message else None
            restaurants = payload.get("results") if payload else None
            restaurants = restaurants if isinstance(restaurants, list) else []
            total = payload.get("total") if payload else None
            call_arguments = arguments if isinstance(arguments, dict) else {}

            def matches_diagnostic(item: dict) -> bool:
                if not all(item.get(key) == value for key, value in call_arguments.items()):
                    return False
                counts = item.get("filter_counts")
                final_count = (
                    counts.get("after_availability_filtering")
                    if isinstance(counts, dict)
                    else None
                )
                return (
                    not isinstance(total, int)
                    or not isinstance(final_count, int)
                    or total == final_count
                )

            diagnostic_index = next(
                (
                    index for index, item in enumerate(remaining_diagnostics)
                    if isinstance(item, dict) and matches_diagnostic(item)
                ),
                None,
            )
            diagnostic = (
                remaining_diagnostics.pop(diagnostic_index)
                if diagnostic_index is not None
                else {}
            )
            filter_counts = diagnostic.get("filter_counts")
            diagnostics.append(
                RestaurantSearchDiagnostic(
                    availability=diagnostic.get("availability", call_arguments.get("availability", "any")),
                    city=diagnostic.get("city", call_arguments.get("city")),
                    cuisine=diagnostic.get("cuisine", call_arguments.get("cuisine")),
                    min_rating=diagnostic.get("min_rating", call_arguments.get("min_rating")),
                    max_price=diagnostic.get("max_price", call_arguments.get("max_price")),
                    open_now=diagnostic.get("open_now", call_arguments.get("open_now", False)),
                    page=diagnostic.get("page", call_arguments.get("page", 1)),
                    page_size=diagnostic.get("page_size", call_arguments.get("page_size", 10)),
                    user_diet=diagnostic.get("user_diet"),
                    user_allergen_count=diagnostic.get("user_allergen_count"),
                    filter_counts=(
                        RestaurantSearchFilterCounts.model_validate(filter_counts)
                        if isinstance(filter_counts, dict)
                        else None
                    ),
                    returned_total=total if isinstance(total, int) and not isinstance(total, bool) else None,
                    result_restaurant_names=[
                        restaurant["name"]
                        for restaurant in restaurants
                        if isinstance(restaurant, dict)
                        and isinstance(restaurant.get("name"), str)
                    ],
                    open_result_count=sum(
                        1 for restaurant in restaurants
                        if isinstance(restaurant, dict) and restaurant.get("is_open") is True
                    ) if payload else None,
                    closed_result_count=sum(
                        1 for restaurant in restaurants
                        if isinstance(restaurant, dict) and restaurant.get("is_open") is False
                    ) if payload else None,
                )
            )
    return diagnostics


def build_agent_trace(
    messages: Sequence[AnyMessage],
    latency_ms: float,
    *,
    restaurant_search_diagnostics: Sequence[dict] = (),
) -> AgentTrace:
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
    if input_invalid or output_invalid:
        cost_status = "pricing_invalid"
        estimated_cost = None
    elif input_price is None or output_price is None:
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
        restaurant_searches=_restaurant_searches(messages, restaurant_search_diagnostics),
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        total_tokens=total_tokens,
        token_usage_complete=token_usage_complete,
        input_usd_per_million=input_price,
        output_usd_per_million=output_price,
        estimated_cost_usd=estimated_cost,
        cost_estimate_status=cost_status,
    )
