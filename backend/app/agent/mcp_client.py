from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal

from langchain_core.tools import StructuredTool, ToolException
from mcp import Client
from mcp.client.oauth import BearerAuth
from pydantic import Field, create_model


AGENT_TOOL_NAMES = frozenset(
    {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "update_cart_item",
        "replace_cart_item",
        "remove_cart_item",
        "clear_cart",
        "view_cart",
        "preview_order",
        "list_order_history",
        "get_usual_order",
        "track_order",
        "cancel_order",
        "group_order",
    }
)
_CART_MUTATION_TOOLS = frozenset(
    {
        "add_to_cart",
        "update_cart_item",
        "replace_cart_item",
        "remove_cart_item",
        "clear_cart",
    }
)


@dataclass(frozen=True)
class PreviewReceipt:
    confirmation_id: str
    expires_at: datetime
    summary: dict[str, Any]


class MCPToolCallError(RuntimeError):
    pass


def _preview_receipt(payload: Any) -> PreviewReceipt:
    if not isinstance(payload, dict):
        raise ToolException("Order preview returned an invalid structured response.")
    confirmation_id = payload.get("confirmation_id")
    expires_at_value = payload.get("expires_at")
    if not isinstance(confirmation_id, str) or not confirmation_id:
        raise ToolException("Order preview did not return a confirmation ID.")
    if not isinstance(expires_at_value, str):
        raise ToolException("Order preview did not return an expiry time.")
    try:
        expires_at = datetime.fromisoformat(expires_at_value.replace("Z", "+00:00"))
    except ValueError:
        raise ToolException("Order preview returned an invalid expiry time.") from None
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    else:
        expires_at = expires_at.astimezone(timezone.utc)
    return PreviewReceipt(
        confirmation_id=confirmation_id,
        expires_at=expires_at,
        summary={key: value for key, value in payload.items() if key != "confirmation_id"},
    )


def _field_type(schema: dict[str, Any]) -> Any:
    enum_values = schema.get("enum")
    if isinstance(enum_values, list) and enum_values:
        return Literal.__getitem__(tuple(enum_values))
    json_type = schema.get("type")
    if "anyOf" in schema:
        variants = [variant for variant in schema["anyOf"] if variant.get("type") != "null"]
        if variants:
            resolved = _field_type(variants[0])
            return resolved | None if len(variants) < len(schema["anyOf"]) else resolved
    if isinstance(json_type, list):
        types = [item for item in json_type if item != "null"]
        json_type = types[0] if len(types) == 1 else "string"
    if json_type == "integer":
        return int
    if json_type == "number":
        return float
    if json_type == "boolean":
        return bool
    if json_type == "array":
        return list[Any]
    if json_type == "object":
        return dict[str, Any]
    return str


def _input_model(tool: Any) -> type:
    schema = tool.input_schema
    required = set(schema.get("required", []))
    definitions: dict[str, tuple[Any, Any]] = {}
    for name, field_schema in schema.get("properties", {}).items():
        constraints: dict[str, Any] = {}
        for key in ("ge", "gt", "le", "lt", "min_length", "max_length", "pattern"):
            json_key = {
                "ge": "minimum",
                "gt": "exclusiveMinimum",
                "le": "maximum",
                "lt": "exclusiveMaximum",
                "min_length": "minLength",
                "max_length": "maxLength",
                "pattern": "pattern",
            }[key]
            if json_key in field_schema:
                constraints[key] = field_schema[json_key]
            elif key == "ge" and "minimum" in field_schema:
                constraints[key] = field_schema["minimum"]
            elif key == "le" and "maximum" in field_schema:
                constraints[key] = field_schema["maximum"]
        default = field_schema.get("default", ... if name in required else None)
        definitions[name] = (_field_type(field_schema), Field(default, **constraints))
    return create_model(f"MCP_{tool.name}_Input", **definitions)


def _tool_description(tool: Any) -> str:
    return tool.description or f"Call the authenticated {tool.name} MCP tool."


async def get_agent_tools(
    bearer_token: str,
    *,
    on_preview: Callable[[PreviewReceipt], None] | None = None,
    on_cart_mutation: Callable[[], None] | None = None,
    on_restaurant_search_diagnostics: Callable[[dict[str, Any]], None] | None = None,
) -> list[StructuredTool]:
    """Load allowlisted tools from the authenticated MCP endpoint."""
    endpoint = os.getenv("TWIGGY_MCP_URL", "http://127.0.0.1:8000/mcp")
    async with Client(endpoint, auth=BearerAuth(bearer_token)) as client:
        listed_tools = await client.list_tools()

    tools: list[StructuredTool] = []
    for server_tool in listed_tools.tools:
        if server_tool.name not in AGENT_TOOL_NAMES:
            continue

        tool_name = server_tool.name

        async def call_tool(_tool_name: str = tool_name, **arguments: Any) -> Any:
            async with Client(endpoint, auth=BearerAuth(bearer_token)) as client:
                result = await client.call_tool(_tool_name, arguments)
            if result.is_error:
                detail = "; ".join(
                    block.text for block in result.content if hasattr(block, "text")
                )
                raise ToolException(detail or f"MCP tool {_tool_name} failed.")
            if result.structured_content is not None:
                structured_content = result.structured_content
                if _tool_name == "search_restaurants" and isinstance(structured_content, dict):
                    diagnostics = structured_content.get("diagnostics")
                    if isinstance(diagnostics, dict) and on_restaurant_search_diagnostics is not None:
                        on_restaurant_search_diagnostics(diagnostics)
                    # Keep instrumentation metadata out of the model-facing tool result.
                    structured_content = {
                        key: value
                        for key, value in structured_content.items()
                        if key != "diagnostics"
                    }
                if _tool_name == "preview_order":
                    receipt = _preview_receipt(structured_content)
                    if on_preview is not None:
                        on_preview(receipt)
                    return receipt.summary
                if _tool_name in _CART_MUTATION_TOOLS and on_cart_mutation is not None:
                    on_cart_mutation()
                return structured_content
            if _tool_name in _CART_MUTATION_TOOLS and on_cart_mutation is not None:
                on_cart_mutation()
            return "\n".join(
                block.text for block in result.content if hasattr(block, "text")
            )

        tools.append(
            StructuredTool(
                name=tool_name,
                description=_tool_description(server_tool),
                args_schema=_input_model(server_tool),
                coroutine=call_tool,
            )
        )

    if not tools:
        raise RuntimeError("No permitted Twiggy Genie MCP tools were found.")
    return tools


async def confirm_high_value_order_with_confirmation(
    bearer_token: str, confirmation_id: str
) -> dict[str, Any]:
    """Trusted application-only step-up confirmation; never bound to the LLM."""
    endpoint = os.getenv("TWIGGY_MCP_URL", "http://127.0.0.1:8000/mcp")
    async with Client(endpoint, auth=BearerAuth(bearer_token)) as client:
        available_tools = await client.list_tools()
        if not any(tool.name == "confirm_high_value_order" for tool in available_tools.tools):
            raise MCPToolCallError("High-value order confirmation is unavailable on the MCP server.")
        result = await client.call_tool(
            "confirm_high_value_order", {"confirmation_id": confirmation_id}
        )
    if result.is_error:
        detail = "; ".join(
            block.text for block in result.content if hasattr(block, "text")
        )
        raise MCPToolCallError(detail or "The high-value confirmation was rejected.")
    if not isinstance(result.structured_content, dict):
        raise MCPToolCallError("High-value confirmation returned an invalid structured response.")
    if result.structured_content.get("extra_confirmed") is not True:
        raise MCPToolCallError("High-value confirmation was not recorded by the backend.")
    return result.structured_content


async def place_order_with_confirmation(
    bearer_token: str, confirmation_id: str
) -> dict[str, Any]:
    """Trusted application-only placement; this function is never bound to the LLM."""
    endpoint = os.getenv("TWIGGY_MCP_URL", "http://127.0.0.1:8000/mcp")
    async with Client(endpoint, auth=BearerAuth(bearer_token)) as client:
        available_tools = await client.list_tools()
        if not any(tool.name == "place_order" for tool in available_tools.tools):
            raise MCPToolCallError("Order placement is unavailable on the MCP server.")
        result = await client.call_tool(
            "place_order", {"confirmation_id": confirmation_id}
        )
    if result.is_error:
        detail = "; ".join(
            block.text for block in result.content if hasattr(block, "text")
        )
        raise MCPToolCallError(detail or "The order confirmation was rejected.")
    if not isinstance(result.structured_content, dict):
        raise MCPToolCallError("Order placement returned an invalid structured response.")
    order_id = result.structured_content.get("order_id")
    if isinstance(order_id, bool) or not isinstance(order_id, int) or order_id < 1:
        raise MCPToolCallError("Order placement returned an invalid order ID.")
    return result.structured_content
