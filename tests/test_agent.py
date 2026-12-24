import asyncio
import os
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import StructuredTool
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.agent import mcp_client
from backend.app.agent import graph as agent_graph
from backend.app.agent.state import conversation_store
from backend.app.agent.trace import build_agent_trace
from backend.app.auth.security import create_access_token
from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models import User


@pytest.fixture
def agent_api(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "agent-test-secret-key-at-least-32-bytes")
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions() as db:
        db.add_all(
            [
                User(
                    id=101,
                    name="Agent User One",
                    email="agent-one@example.com",
                    password_hash="unused",
                    is_active=True,
                    city="Bengaluru",
                    diet="veg",
                    allergens=[],
                    budget=Decimal("500"),
                ),
                User(
                    id=102,
                    name="Agent User Two",
                    email="agent-two@example.com",
                    password_hash="unused",
                    is_active=True,
                    city="Bengaluru",
                    diet="veg",
                    allergens=[],
                    budget=Decimal("500"),
                ),
            ]
        )
        db.commit()

    def override_get_db():
        db = sessions()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        # Avoid restarting the singleton MCP lifespan manager; MCP integration is
        # exercised separately through the SDK client fake below.
        yield TestClient(app, base_url="http://localhost"), create_access_token(101), create_access_token(102)
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_agent_route_requires_authentication(agent_api):
    client, _, _ = agent_api
    response = client.post("/api/agent/chat", json={"message": "Find dinner"})
    assert response.status_code == 401


def test_agent_route_reuses_authenticated_user_and_returns_conversation(agent_api, monkeypatch):
    client, user_token, _ = agent_api
    captured = {}

    async def fake_turn(messages, bearer_token):
        captured["bearer_token"] = bearer_token
        captured["messages"] = messages
        answer = AIMessage(content="I found a few options.")
        return agent_graph.AgentRun(
            messages=[*messages, answer],
            trace=build_agent_trace([answer], 12.5),
        )

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", fake_turn)
    response = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {user_token}"},
        json={"message": "Find dinner"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["response"] == "I found a few options."
    assert body["conversation_id"]
    assert body["trace"]["request_latency_ms"] >= 0
    assert captured["bearer_token"] == user_token


def test_agent_rejects_another_users_conversation(agent_api, monkeypatch):
    client, user_one_token, user_two_token = agent_api
    conversation_id = uuid4()

    async def fake_turn(messages, bearer_token):
        answer = AIMessage(content="Thread created.")
        return agent_graph.AgentRun(
            messages=[*messages, answer],
            trace=build_agent_trace([answer], 1),
        )

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", fake_turn)
    created = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {user_one_token}"},
        json={"message": "Hello", "conversation_id": str(conversation_id)},
    )
    # Client-chosen IDs cannot create a new thread.
    assert created.status_code == 404

    created = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {user_one_token}"},
        json={"message": "Hello"},
    )
    assert created.status_code == 200
    conversation_id = created.json()["conversation_id"]
    denied = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {user_two_token}"},
        json={"message": "Continue", "conversation_id": conversation_id},
    )
    assert denied.status_code == 404


def test_agent_request_does_not_accept_user_id(agent_api):
    client, user_token, _ = agent_api
    response = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {user_token}"},
        json={"message": "Find dinner", "user_id": 102},
    )
    assert response.status_code == 422


def test_mcp_tools_forward_bearer_token_and_exclude_place_order(monkeypatch):
    captured = {"clients": [], "calls": []}

    class FakeClient:
        def __init__(self, endpoint, *, auth):
            self.endpoint = endpoint
            self.auth = auth
            captured["clients"].append(self)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def list_tools(self):
            return SimpleNamespace(
                tools=[
                    SimpleNamespace(
                        name="search_restaurants",
                        description="Search restaurants.",
                        input_schema={
                            "type": "object",
                            "properties": {
                                "city": {
                                    "anyOf": [{"type": "string"}, {"type": "null"}],
                                    "default": None,
                                },
                                "open_now": {"type": "boolean", "default": False},
                                "page": {"type": "integer", "default": 1, "minimum": 1},
                            },
                        },
                    ),
                    SimpleNamespace(
                        name="add_to_cart",
                        description="Add a dish.",
                        input_schema={
                            "type": "object",
                            "properties": {
                                "dish_id": {"type": "string"},
                                "quantity": {"type": "integer", "minimum": 1},
                            },
                            "required": ["dish_id", "quantity"],
                        },
                    ),
                    SimpleNamespace(
                        name="place_order",
                        description="Place an order.",
                        input_schema={"type": "object", "properties": {}},
                    ),
                ]
            )

        async def call_tool(self, name, arguments):
            captured["calls"].append((self.auth._token, name, arguments))
            return SimpleNamespace(
                is_error=False,
                structured_content={"cart_id": 1},
                content=[],
            )

    monkeypatch.setattr(mcp_client, "Client", FakeClient)
    monkeypatch.setenv("TWIGGY_MCP_URL", "https://twiggy.example/mcp")
    async def exercise_tools():
        tools = await mcp_client.get_agent_tools("verified-user-token")
        assert [tool.name for tool in tools] == ["search_restaurants", "add_to_cart"]
        search_args = tools[0].args_schema.model_validate({})
        assert search_args.model_dump() == {"city": None, "open_now": False, "page": 1}
        result = await tools[1].ainvoke({"dish_id": "D001", "quantity": 2})
        assert result == {"cart_id": 1}

    asyncio.run(exercise_tools())
    assert captured["clients"][0].endpoint == "https://twiggy.example/mcp"
    assert captured["calls"] == [
        ("verified-user-token", "add_to_cart", {"dish_id": "D001", "quantity": 2})
    ]


def test_groq_model_uses_environment_configuration_and_supports_tool_binding(monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "groq-test-key-not-a-real-secret")
    monkeypatch.setenv("TWIGGY_AGENT_MODEL", "configured-tool-model")
    model = agent_graph._configured_model()
    assert model.model_name == "configured-tool-model"
    assert model.groq_api_key.get_secret_value() == "groq-test-key-not-a-real-secret"
    tool = StructuredTool.from_function(
        name="smoke_tool",
        description="A local tool binding check.",
        func=lambda value: value,
    )
    assert model.bind_tools([tool]) is not None


def test_groq_model_reports_missing_environment_configuration(monkeypatch):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("TWIGGY_AGENT_MODEL", raising=False)
    with pytest.raises(agent_graph.AgentConfigurationError, match="GROQ_API_KEY.*TWIGGY_AGENT_MODEL"):
        agent_graph._configured_model()


def test_trace_aggregates_actual_usage_and_separates_configured_cost(monkeypatch):
    monkeypatch.setenv("TWIGGY_AGENT_INPUT_USD_PER_MILLION", "0.1")
    monkeypatch.setenv("TWIGGY_AGENT_OUTPUT_USD_PER_MILLION", "0.2")
    messages = [
        AIMessage(
            content="",
            tool_calls=[{"name": "view_cart", "args": {}, "id": "call-1"}],
            usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
            response_metadata={"model_name": "groq-test-model"},
        ),
        ToolMessage(content="cart result", name="view_cart", tool_call_id="call-1"),
        AIMessage(
            content="Your cart is empty.",
            response_metadata={
                "token_usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                }
            },
        ),
    ]
    trace = build_agent_trace(messages, 25.5)
    assert trace.request_latency_ms == 25.5
    assert trace.tool_call_count == 1
    assert trace.tool_names == ["view_cart"]
    assert trace.llm_call_count == 2
    assert trace.input_tokens == 110
    assert trace.output_tokens == 25
    assert trace.total_tokens == 135
    assert trace.token_usage_complete is True
    assert trace.llm_calls[1].usage_source == "response_metadata.token_usage"
    assert trace.cost_estimate_status == "estimated"
    assert trace.estimated_cost_usd == pytest.approx(0.000016)


def test_trace_marks_missing_usage_and_does_not_assume_zero(monkeypatch):
    monkeypatch.setenv("TWIGGY_AGENT_INPUT_USD_PER_MILLION", "0.1")
    monkeypatch.setenv("TWIGGY_AGENT_OUTPUT_USD_PER_MILLION", "0.2")
    trace = build_agent_trace([AIMessage(content="Done.")], 1)
    assert trace.llm_calls[0].usage_available is False
    assert trace.input_tokens is None
    assert trace.output_tokens is None
    assert trace.total_tokens is None
    assert trace.token_usage_complete is False
    assert trace.estimated_cost_usd is None
    assert trace.cost_estimate_status == "token_usage_missing"


def test_trace_marks_cost_unavailable_when_pricing_is_not_configured(monkeypatch):
    monkeypatch.delenv("TWIGGY_AGENT_INPUT_USD_PER_MILLION", raising=False)
    monkeypatch.delenv("TWIGGY_AGENT_OUTPUT_USD_PER_MILLION", raising=False)
    trace = build_agent_trace([], 0)
    assert trace.estimated_cost_usd is None
    assert trace.cost_estimate_status == "pricing_not_configured"


def test_trace_rejects_invalid_pricing_configuration(monkeypatch):
    monkeypatch.setenv("TWIGGY_AGENT_INPUT_USD_PER_MILLION", "nan")
    monkeypatch.setenv("TWIGGY_AGENT_OUTPUT_USD_PER_MILLION", "0.2")
    trace = build_agent_trace([], 0)
    assert trace.input_usd_per_million is None
    assert trace.estimated_cost_usd is None
    assert trace.cost_estimate_status == "pricing_invalid"


def test_live_groq_model_can_call_a_tool_when_smoke_test_is_enabled():
    if os.getenv("TWIGGY_RUN_GROQ_SMOKE") != "1":
        pytest.skip("Set TWIGGY_RUN_GROQ_SMOKE=1 to call the configured Groq model.")
    model = agent_graph._configured_model()
    tool = StructuredTool.from_function(
        name="groq_tool_call_smoke",
        description="Return the supplied marker unchanged.",
        func=lambda marker: marker,
    )
    response = asyncio.run(
        model.bind_tools([tool]).ainvoke(
            "Call groq_tool_call_smoke with marker set to twiggy-tool-call-ok. "
            "Do not answer in plain text."
        )
    )
    assert any(call["name"] == "groq_tool_call_smoke" for call in response.tool_calls)


