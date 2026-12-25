"""Uvicorn child runner that disposes the isolated E2E database engine on shutdown."""

from __future__ import annotations

import asyncio
import os
import signal
import sys
from pathlib import Path

import uvicorn


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.database import engine  # noqa: E402
from backend.app.main import app  # noqa: E402


async def _serve(port: int) -> None:
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            lifespan="on",
            timeout_graceful_shutdown=10,
        )
    )
    if os.name == "nt" and hasattr(signal, "SIGBREAK"):
        # CREATE_NEW_PROCESS_GROUP requires CTRL_BREAK_EVENT on Windows.
        # Convert it into Uvicorn's graceful shutdown flag so lifespan cleanup runs.
        def request_graceful_shutdown(_signum, _frame):
            server.should_exit = True

        signal.signal(signal.SIGBREAK, request_graceful_shutdown)
    try:
        await server.serve()
    finally:
        # Uvicorn exits its app lifespan before serve() returns. Dispose the
        # isolated SQLite pool only after MCP and FastAPI shutdown has finished.
        engine.dispose(close=True)


if __name__ == "__main__":
    asyncio.run(_serve(int(sys.argv[1])))
