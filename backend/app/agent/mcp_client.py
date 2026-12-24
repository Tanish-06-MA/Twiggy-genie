from __future__ import annotations

import os
from typing import Any

from langchain_core.tools import StructuredTool, ToolException
from mcp import Client
from mcp.client.oauth import BearerAuth
from pydantic import Field, create_model


AGENT_TOOL_NAMES = frozenset(
    {
        "search_restaurants",
        "get_menu",
        "add_to_cart",
        "view_cart",
        "preview_order",
        "track_order",
        "cancel_order",
    }
)


def _field_type(schema: dict[str, Any]) -> Any:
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


async def get_agent_tools(bearer_token: str) -> list[StructuredTool]:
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
                return result.structured_content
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
