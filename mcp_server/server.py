import os

from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings

from mcp_server.auth import MCPBearerAuthentication
from mcp_server.cart_tools import register_cart_tools
from mcp_server.group_order_tools import register_group_order_tools
from mcp_server.order_tools import register_order_tools
from mcp_server.restaurant_tools import register_restaurant_tools


def _environment_entries(variable_name: str) -> list[str]:
    return [
        entry.strip()
        for entry in os.getenv(variable_name, "").split(",")
        if entry.strip()
    ]


_local_hosts = [
    "localhost",
    "localhost:*",
    "127.0.0.1",
    "127.0.0.1:*",
    "[::1]",
    "[::1]:*",
]
_allowed_hosts = list(dict.fromkeys(_local_hosts + _environment_entries("MCP_ALLOWED_HOSTS")))
_allowed_origins = _environment_entries("MCP_ALLOWED_ORIGINS")

mcp_server = MCPServer("Twiggy Genie", version="1.0.0")
register_restaurant_tools(mcp_server)
register_cart_tools(mcp_server)
register_order_tools(mcp_server)
register_group_order_tools(mcp_server)

mcp_asgi_app = MCPBearerAuthentication(mcp_server.streamable_http_app(
    streamable_http_path="/mcp",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        validate_host=True,
        validate_origin=True,
        allowed_hosts=_allowed_hosts,
        allowed_origins=_allowed_origins,
    ),
))
