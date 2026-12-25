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


E2E_SERVER_STARTUP_TIMEOUT_SECONDS = 45


@pytest.fixture
def agent_e2e_prefix() -> Path:
    workspace = Path(__file__).resolve().parents[1]
    prefix = workspace / f".agent-e2e-{uuid4().hex}"
    yield prefix
    for suffix in (".sqlite3", ".sqlite3-wal", ".sqlite3-shm", ".log"):
        artifact = prefix.with_suffix(suffix)
        for attempt in range(20):
            try:
                artifact.unlink(missing_ok=True)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.05)


def _stop_server(server: subprocess.Popen | None) -> None:
    if server is None:
        return

    if server.poll() is None:
        try:
            graceful_signal = (
                signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT
            )
            server.send_signal(graceful_signal)
        except (OSError, ValueError):
            pass

        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            try:
                server.terminate()
            except OSError:
                pass
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                try:
                    server.kill()
                except OSError:
                    pass
                server.wait(timeout=5)

    # Explicitly reap an already-exited child too, before fixture file cleanup.
    server.wait()
    if server.poll() is None:
        raise RuntimeError("The isolated E2E server did not exit during cleanup.")


def test_stop_server_reaps_child_that_already_exited():
    class ExitedProcess:
        waited = False

        def poll(self):
            return 0

        def wait(self):
            self.waited = True
            return 0

    process = ExitedProcess()
    _stop_server(process)  # type: ignore[arg-type]

    assert process.waited is True


def test_stop_server_terminates_and_waits_after_graceful_timeout():
    class SlowProcess:
        def __init__(self):
            self.exit_code = None
            self.wait_calls = 0
            self.terminated = False

        def poll(self):
            return self.exit_code

        def send_signal(self, _signal):
            pass

        def wait(self, timeout=None):
            self.wait_calls += 1
            if self.wait_calls == 1:
                raise subprocess.TimeoutExpired("agent-e2e-server", timeout)
            self.exit_code = 0
            return self.exit_code

        def terminate(self):
            self.terminated = True

    process = SlowProcess()
    _stop_server(process)  # type: ignore[arg-type]

    assert process.terminated is True
    assert process.wait_calls == 3
    assert process.poll() == 0


def test_agent_e2e_server_shutdown_releases_sqlite_file(tmp_path):
    database_file = tmp_path / "agent-e2e-shutdown.sqlite3"
    database_url = URL.create(
        "sqlite",
        database=str(database_file),
        query={"check_same_thread": "false"},
    )
    setup_engine = create_engine(database_url)
    try:
        Base.metadata.create_all(setup_engine)
    finally:
        setup_engine.dispose(close=True)

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    environment = os.environ.copy()
    environment.update(
        {
            "DATABASE_URL": database_url.render_as_string(hide_password=False),
            "JWT_SECRET_KEY": "agent-e2e-test-secret-key-with-32-bytes-minimum",
            "PYTHON_DOTENV_DISABLED": "1",
        }
    )
    log_path = tmp_path / "agent-e2e-server.log"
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
                creationflags=(
                    subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
                ),
            )

            base_url = f"http://127.0.0.1:{port}"
            deadline = time.monotonic() + E2E_SERVER_STARTUP_TIMEOUT_SECONDS
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    pytest.fail("The isolated FastAPI server exited before its database check.")
                try:
                    response = httpx.get(f"{base_url}/db-health", timeout=1)
                    if response.status_code == 200 and response.json().get("status") == "connected":
                        break
                except httpx.HTTPError:
                    time.sleep(0.1)
            else:
                pytest.fail(
                    "The isolated FastAPI server did not connect to its SQLite database "
                    f"within {E2E_SERVER_STARTUP_TIMEOUT_SECONDS}s."
                )
    finally:
        _stop_server(server)

    database_file.unlink()
    assert not database_file.exists()


def test_live_agent_calls_authenticated_mcp_over_http(agent_e2e_prefix: Path, monkeypatch):
    if os.getenv("TWIGGY_RUN_AGENT_MCP_E2E") != "1":
        pytest.skip("Set TWIGGY_RUN_AGENT_MCP_E2E=1 to run the live OpenRouter/MCP integration.")
    if not os.getenv("OPENROUTER_API_KEY"):
        pytest.fail("OPENROUTER_API_KEY is required for the live integration.")
    jwt_secret = "agent-e2e-test-secret-key-with-32-bytes-minimum"
    monkeypatch.setenv("JWT_SECRET_KEY", jwt_secret)

    database_file = agent_e2e_prefix.with_suffix(".sqlite3")
    database_url = URL.create(
        "sqlite",
        database=str(database_file),
        query={"check_same_thread": "false"},
    )
    engine = create_engine(database_url)
    try:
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
    finally:
        engine.dispose(close=True)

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

            deadline = time.monotonic() + E2E_SERVER_STARTUP_TIMEOUT_SECONDS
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
                pytest.fail(
                    "The isolated FastAPI/MCP test server did not become ready "
                    f"within {E2E_SERVER_STARTUP_TIMEOUT_SECONDS}s."
                )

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
            trace = result["trace"]
            safe_trace = {
                "tool_call_count": trace.get("tool_call_count"),
                "tool_names": trace.get("tool_names"),
                "tool_error_count": trace.get("tool_error_count"),
                "restaurant_searches": [
                    {
                        "returned_total": search.get("returned_total"),
                        "result_restaurant_names": search.get("result_restaurant_names"),
                    }
                    for search in trace.get("restaurant_searches", [])
                ],
                "llm_call_count": trace.get("llm_call_count"),
                "request_latency_ms": trace.get("request_latency_ms"),
            }
            print("Live agent E2E sanitized trace:", json.dumps(safe_trace, sort_keys=True))
            assert trace["tool_call_count"] >= 1
            assert "search_restaurants" in trace["tool_names"]
            assert "place_order" not in trace["tool_names"]
            search_results = [
                search
                for search in trace.get("restaurant_searches", [])
                if "search_restaurants" in trace["tool_names"]
            ]
            assert search_results, "search_restaurants must expose a result summary in the trace"
            assert any(
                "Garden Table E2E" in (search.get("result_restaurant_names") or [])
                for search in search_results
            ), "the authenticated MCP search result should include the seeded restaurant"
            assert "garden table e2e" in result["response"].casefold(), (
                "the final answer should meaningfully mention a restaurant returned by the tool"
            )
            assert trace["request_latency_ms"] > 0
            assert trace["llm_call_count"] >= 1
            assert len(trace["llm_calls"]) == trace["llm_call_count"]
    finally:
        _stop_server(server)

