import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from mcp_server.server import mcp_asgi_app, mcp_server

from .database import test_connection
from .auth.router import router as auth_router
from .eval.router import router as eval_router
from .restaurants.router import router as restaurants_router
from .carts.router import router as carts_router
from .orders.router import router as orders_router
from .agent.router import router as agent_router
from .conversations.router import router as conversations_router
from .group_orders.router import router as group_orders_router


LOCAL_FRONTEND_ORIGINS = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
)


def configure_cors(application: FastAPI, configured_origins: str | None = None) -> list[str]:
    if configured_origins is None:
        configured_origins = os.getenv("CORS_ALLOWED_ORIGINS", "")

    origins = list(LOCAL_FRONTEND_ORIGINS)
    for configured_origin in configured_origins.split(","):
        origin = configured_origin.strip().rstrip("/")
        if origin and origin not in origins:
            origins.append(origin)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Accept",
            "Authorization",
            "Cache-Control",
            "Content-Type",
            "Last-Event-ID",
        ],
    )
    return origins


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    async with mcp_server.session_manager.run():
        yield


app = FastAPI(
    title="Twiggy Genie",
    description="AI-powered food ordering commerce API",
    version="1.0.0",
    lifespan=lifespan,
)
configure_cors(app)

app.include_router(auth_router)
app.include_router(eval_router)
app.include_router(restaurants_router)
app.include_router(carts_router)
app.include_router(orders_router)
app.include_router(agent_router)
app.include_router(conversations_router)
app.include_router(group_orders_router)

@app.get("/")
def root():
    return {
        "message": "Twiggy Genie API is running",
        "status": "success"
    }

@app.get("/health")
def health():
    return {"status": "healthy"}

@app.get("/db-health")
def database_health():
    try:
        result = test_connection()

        return {
            "status": "connected",
            "database": "Neon PostgreSQL",
            "test_result": result
        }

    except Exception:
        return {
            "status": "error",
            "database": "connection failed"
        }


# Keep existing API routes first; the MCP ASGI app serves its /mcp route.
app.mount("/", mcp_asgi_app)
