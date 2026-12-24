from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from backend.app.auth.security import create_access_token
from backend.app.database import Base
from backend.app.models import Dish, Restaurant, User


@pytest.fixture
def agent_e2e_prefix() -> Path:
    workspace = Path(__file__).resolve().parents[1]
    prefix = workspace / f".agent-e2e-{uuid4().hex}"
    yield prefix
    for suffix in (".sqlite3", ".sqlite3-wal", ".sqlite3-shm", ".log"):
        prefix.with_suffix(suffix).unlink(missing_ok=True)


def _stop_server(server: subprocess.Popen | None) -> None:
    if server is None or server.poll() is not None:
        return

    graceful_signal = signal.CTRL_C_EVENT if os.name == "nt" else signal.SIGINT
    try:
        server.send_signal(graceful_signal)
        server.wait(timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        server.terminate()
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)


def test_live_agent_calls_authenticated_mcp_over_http(agent_e2e_prefix: Path, monkeypatch):
    if os.getenv("TWIGGY_RUN_AGENT_MCP_E2E") != "1":
        pytest.skip("Set TWIGGY_RUN_AGENT_MCP_E2E=1 to run the live Groq/MCP integration.")
    if not os.getenv("GROQ_API_KEY") or not os.getenv("TWIGGY_AGENT_MODEL"):
        pytest.fail("GROQ_API_KEY and TWIGGY_AGENT_MODEL are required for the live integration.")
    jwt_secret = "agent-e2e-test-secret-key-with-32-bytes-minimum"
    monkeypatch.setenv("JWT_SECRET_KEY", jwt_secret)

    database_file = agent_e2e_prefix.with_suffix(".sqlite3")
    database_url = URL.create(
        "sqlite",
        database=str(database_file),
        query={"check_same_thread": "false"},
    )
    engine = create_engine(database_url)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions() as db:
        db.add(
            User(
                id=901,
                name="Agent E2E User",
                email="agent-e2e@example.test",
                password_hash="unused-in-isolated-e2e-db",
                is_active=True,
                city="Bengaluru",
                diet="veg",
                allergens=[],
                budget=Decimal("500"),
            )
        )
        db.add(
            Restaurant(
                id="E2E01",
                name="Garden Table E2E",
                city="Bengaluru",
                cuisine="Indian",
                description="Isolated integration-test restaurant.",
                lat=12.97,
                lng=77.59,
                rating=4.7,
                open_hours="00:00-23:59",
                is_open=True,
                price_band=2,
                dishes=[
                    Dish(
                        id="E2D01",
                        name="Garden Vegetable Bowl E2E",
                        veg_type="veg",
                        jain_friendly=True,
                        spice_level=1,
                        allergens=None,
                        price=180,
                        prep_minutes=15,
                        rating=4.8,
                    )
                ],
            )
        )
        db.commit()
    engine.dispose()

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment.update(
        {
            "DATABASE_URL": database_url.render_as_string(hide_password=False),
            "JWT_SECRET_KEY": jwt_secret,
            "TWIGGY_MCP_URL": f"{base_url}/mcp",
            "MCP_ALLOWED_HOSTS": "127.0.0.1:*",
        }
    )
    log_path = agent_e2e_prefix.with_suffix(".log")
    server = None
    try:
        with log_path.open("w", encoding="utf-8") as server_log:
            server = subprocess.Popen(
                [
                    sys.executable,
                    str(Path(__file__).with_name("agent_e2e_server.py")),
                    str(port),
                ],
                cwd=Path(__file__).resolve().parents[1],
                env=environment,
                stdout=server_log,
                stderr=subprocess.STDOUT,
                creationflags=(subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0),
            )

            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    break
                try:
                    health = httpx.get(f"{base_url}/health", timeout=1)
                    if health.status_code == 200:
                        break
                except httpx.HTTPError:
                    time.sleep(0.2)
            else:
                pytest.fail("The isolated FastAPI/MCP test server did not become ready.")

            if server.poll() is not None:
                server_log.flush()
                pytest.fail(f"The isolated FastAPI/MCP test server exited: {log_path.read_text()}")

            unauthenticated_mcp = httpx.post(
                f"{base_url}/mcp",
                headers={"accept": "application/json, text/event-stream"},
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                timeout=5,
            )
            assert unauthenticated_mcp.status_code == 401

            token = create_access_token(901)
            response = httpx.post(
                f"{base_url}/api/agent/chat",
                headers={"authorization": f"Bearer {token}"},
                json={
                    "message": (
                        "Find vegetarian restaurants in my city and recommend an option."
                    )
                },
                timeout=120,
            )
            assert response.status_code == 200, response.text
            result = response.json()
            assert "Garden Table E2E" in result["response"]
            trace = result["trace"]
            assert trace["tool_call_count"] >= 1
            assert "search_restaurants" in trace["tool_names"]
            assert "place_order" not in trace["tool_names"]
            assert trace["request_latency_ms"] > 0
            assert trace["llm_call_count"] >= 1
            assert len(trace["llm_calls"]) == trace["llm_call_count"]
            print("Live agent E2E trace:", json.dumps(trace, sort_keys=True))
    finally:
        _stop_server(server)
        engine.dispose(close=True)

