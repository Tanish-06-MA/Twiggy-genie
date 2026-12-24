import asyncio
from contextvars import ContextVar, Token

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import Headers
from starlette.responses import JSONResponse

from backend.app.auth.dependencies import get_current_user
from backend.app.database import SessionLocal


_authenticated_user_id: ContextVar[int | None] = ContextVar(
    "mcp_authenticated_user_id", default=None
)


def get_authenticated_user_id() -> int:
    """Return the user ID verified for the current MCP HTTP request."""
    user_id = _authenticated_user_id.get()
    if user_id is None:
        raise RuntimeError("No authenticated MCP user is available in this request.")
    return user_id


def _resolve_user_id(token: str) -> int:
    db = SessionLocal()
    try:
        user = get_current_user(
            HTTPAuthorizationCredentials(scheme="Bearer", credentials=token),
            db,
        )
        return user.id
    finally:
        db.close()


class MCPBearerAuthentication:
    """Authenticate MCP HTTP requests using the existing Twiggy Genie JWT dependency."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        if path != "/mcp" and not path.startswith("/mcp/"):
            await self.app(scope, receive, send)
            return

        authorization = Headers(scope=scope).getlist("authorization")
        token = _bearer_token(authorization)
        if token is None:
            await _unauthorized(scope, receive, send)
            return

        try:
            user_id = await asyncio.to_thread(_resolve_user_id, token)
        except HTTPException:
            await _unauthorized(scope, receive, send)
            return

        context_token: Token[int | None] = _authenticated_user_id.set(user_id)
        try:
            await self.app(scope, receive, send)
        finally:
            _authenticated_user_id.reset(context_token)


def _bearer_token(authorization: list[str]) -> str | None:
    if len(authorization) != 1:
        return None
    scheme, separator, token = authorization[0].partition(" ")
    token = token.strip()
    if scheme.casefold() != "bearer" or not separator or not token or any(c.isspace() for c in token):
        return None
    return token


async def _unauthorized(scope, receive, send) -> None:
    response = JSONResponse(
        {"detail": "Could not validate credentials"},
        status_code=401,
        headers={"WWW-Authenticate": "Bearer"},
    )
    await response(scope, receive, send)
