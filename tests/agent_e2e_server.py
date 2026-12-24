"""Uvicorn child runner that disposes the isolated E2E database engine on shutdown."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import uvicorn


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.database import engine  # noqa: E402
from backend.app.main import app  # noqa: E402


async def _serve(port: int) -> None:
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    try:
        await server.serve()
    finally:
        engine.dispose(close=True)


if __name__ == "__main__":
    asyncio.run(_serve(int(sys.argv[1])))
