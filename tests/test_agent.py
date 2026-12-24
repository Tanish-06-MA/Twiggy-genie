import asyncio
import os
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
import httpx
from groq import RateLimitError
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.agent import mcp_client
from backend.app.agent import graph as agent_graph
from backend.app.agent.mcp_client import PreviewReceipt
from backend.app.agent.state import conversation_store
from backend.app.agent.trace import build_agent_trace
from backend.app.auth.security import create_access_token
from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models import User
from backend.app.models import Dish, Restaurant
from backend.app.services.cart_service import add_item
from backend.app.services.order_preview import create_order_preview
from backend.app.services.order_placement import place_order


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
        db.add(
            Restaurant(
                id="R101", name="Test Tiffin", city="Bengaluru", cuisine="South Indian",
                description="Test restaurant", lat=12.9, lng=77.6, rating=4.5,
                open_hours="00:00-23:59", is_open=True, price_band=1,
            )
        )
        db.add(
            Dish(
                id="D101", restaurant_id="R101", name="Veg Idli", veg_type="veg",
                jain_friendly=True, spice_level=0, allergens=None, price=100,
                prep_minutes=10, rating=4.5,
            )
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
        yield TestClient(app, base_url="http://localhost"), create_access_token(101), create_access_token(102), sessions
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_agent_route_requires_authentication(agent_api):
    client, _, _, _ = agent_api
    response = client.post("/api/agent/chat", json={"message": "Find dinner"})
    assert response.status_code == 401


def test_agent_route_reuses_authenticated_user_and_returns_conversation(agent_api, monkeypatch):
    client, user_token, _, _ = agent_api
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
    client, user_one_token, user_two_token, _ = agent_api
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


def test_agent_keeps_multi_turn_context_for_clarification(agent_api, monkeypatch):
    client, token, _, _ = agent_api
    seen_turns = []

    async def fake_turn(messages, bearer_token):
        seen_turns.append(list(messages))
        answer_text = "Which cart item should I change?" if len(seen_turns) == 1 else "I’ll check the cart and update that item to 2."
        answer = AIMessage(content=answer_text)
        return agent_graph.AgentRun(
            messages=[*messages, answer], trace=build_agent_trace([answer], 1)
        )

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", fake_turn)
    first = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {token}"},
        json={"message": "Make it 2"},
    ).json()
    second = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {token}"},
        json={"message": "Masala Dosa", "conversation_id": first["conversation_id"]},
    ).json()

    assert first["response"] == "Which cart item should I change?"
    assert second["response"] == "I’ll check the cart and update that item to 2."
    assert [message.content for message in seen_turns[1][-3:]] == [
        "Make it 2", "Which cart item should I change?", "Masala Dosa"
    ]
    assert "Ask one concise clarification only" in agent_graph.AGENT_SYSTEM_PROMPT
    assert "never invent a restaurant, dish, quantity, or user preference" in agent_graph.AGENT_SYSTEM_PROMPT


def test_agent_request_does_not_accept_user_id(agent_api):
    client, user_token, _, _ = agent_api
    response = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {user_token}"},
        json={"message": "Find dinner", "user_id": 102},
    )
    assert response.status_code == 422


def _preview_receipt(expiry=None):
    return PreviewReceipt(
        confirmation_id="confirmation-from-backend",
        expires_at=expiry or (datetime.now(timezone.utc) + timedelta(minutes=5)),
        summary={
            "restaurant": {"id": "R101", "name": "Test Tiffin"},
            "items": [{"name": "Veg Idli", "quantity": 1, "unit_price": "100", "line_total": "100"}],
            "subtotal": "100",
        },
    )


def _install_preview_turn(monkeypatch, receipt=None):
    receipt = receipt or _preview_receipt()

    async def fake_turn(messages, bearer_token):
        answer = AIMessage(content="Preview prepared.")
        return agent_graph.AgentRun(
            messages=[*messages, answer], trace=build_agent_trace([answer], 1), preview_receipt=receipt
        )

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", fake_turn)
    return receipt


def test_yes_after_preview_places_once_through_backend_confirmation_service(agent_api, monkeypatch):
    client, user_token, _, sessions = agent_api
    with sessions() as db:
        user = db.get(User, 101)
        add_item(db, user, "D101", 1)
        real_preview = create_order_preview(db, user)
    receipt = PreviewReceipt(
        confirmation_id=real_preview["confirmation_id"],
        expires_at=real_preview["expires_at"].replace(tzinfo=timezone.utc),
        summary={key: value for key, value in real_preview.items() if key != "confirmation_id"},
    )
    _install_preview_turn(monkeypatch, receipt)
    placed = []

    async def real_backend_place(forwarded_token, confirmation_id):
        assert forwarded_token == user_token
        with sessions() as db:
            result = place_order(db, db.get(User, 101), confirmation_id)
            placed.append(result)
            return result

    monkeypatch.setattr("backend.app.agent.router.place_order_with_confirmation", real_backend_place)
    preview_response = client.post(
        "/api/agent/chat", headers={"authorization": f"Bearer {user_token}"}, json={"message": "Order idli",}
    ).json()
    assert receipt.confirmation_id not in preview_response["response"]
    confirmation_response = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {user_token}"},
        json={"message": "YES", "conversation_id": preview_response["conversation_id"]},
    )
    assert confirmation_response.status_code == 200
    assert confirmation_response.json()["order_result"]["order_id"] == placed[0]["order_id"]
    assert len(placed) == 1
    repeated = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {user_token}"},
        json={"message": "YES", "conversation_id": preview_response["conversation_id"]},
    )
    assert repeated.status_code == 200
    assert len(placed) == 1


def test_yes_without_pending_preview_does_not_place(agent_api, monkeypatch):
    client, token, _, _ = agent_api
    async def fail_if_called(*_):
        raise AssertionError("placement must not run")
    monkeypatch.setattr("backend.app.agent.router.place_order_with_confirmation", fail_if_called)
    response = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "YES"})
    assert response.status_code == 200
    assert "no pending" in response.json()["response"].lower()


def test_no_clears_pending_confirmation(agent_api, monkeypatch):
    client, token, _, _ = agent_api
    _install_preview_turn(monkeypatch)
    preview = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "Prepare order"}).json()
    response = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "NO", "conversation_id": preview["conversation_id"]})
    assert "cancelled" in response.json()["response"].lower()
    assert conversation_store.read(UUID(preview["conversation_id"]), 101)["pending_confirmation"] is None


def test_ambiguous_confirmation_does_not_place_and_clears_pending(agent_api, monkeypatch):
    client, token, _, _ = agent_api
    _install_preview_turn(monkeypatch)
    async def fail_if_called(*_):
        raise AssertionError("ambiguous response must not place")
    monkeypatch.setattr("backend.app.agent.router.place_order_with_confirmation", fail_if_called)
    preview = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "Prepare order"}).json()
    response = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "sounds good", "conversation_id": preview["conversation_id"]})
    assert "not a clear confirmation" in response.json()["response"].lower()
    assert conversation_store.read(UUID(preview["conversation_id"]), 101)["pending_confirmation"] is None


def test_expired_confirmation_is_rejected(agent_api, monkeypatch):
    client, token, _, _ = agent_api
    _install_preview_turn(monkeypatch, _preview_receipt(datetime.now(timezone.utc) - timedelta(seconds=1)))
    async def fail_if_called(*_):
        raise AssertionError("expired preview must not place")
    monkeypatch.setattr("backend.app.agent.router.place_order_with_confirmation", fail_if_called)
    preview = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "Prepare order"}).json()
    response = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "YES", "conversation_id": preview["conversation_id"]})
    assert "expired" in response.json()["response"].lower()


def test_cross_thread_and_cross_user_yes_cannot_use_pending_confirmation(agent_api, monkeypatch):
    client, user_one, user_two, _ = agent_api
    _install_preview_turn(monkeypatch)
    calls = []
    async def fake_place(token, confirmation_id):
        calls.append((token, confirmation_id))
        return {"order_id": 1}
    monkeypatch.setattr("backend.app.agent.router.place_order_with_confirmation", fake_place)
    preview = client.post("/api/agent/chat", headers={"authorization": f"Bearer {user_one}"}, json={"message": "Prepare order"}).json()
    cross_thread = client.post("/api/agent/chat", headers={"authorization": f"Bearer {user_one}"}, json={"message": "YES", "conversation_id": str(uuid4())})
    assert cross_thread.status_code == 404
    cross_user = client.post("/api/agent/chat", headers={"authorization": f"Bearer {user_two}"}, json={"message": "YES", "conversation_id": preview["conversation_id"]})
    assert cross_user.status_code == 404
    assert calls == []


def test_cart_change_after_preview_invalidates_backend_confirmation(agent_api, monkeypatch):
    client, token, _, sessions = agent_api
    with sessions() as db:
        add_item(db, db.get(User, 101), "D101", 1)
        preview = create_order_preview(db, db.get(User, 101))
        confirmation_id = preview["confirmation_id"]
        add_item(db, db.get(User, 101), "D101", 1)
    with sessions() as db:
        with pytest.raises(Exception, match="invalidated"):
            place_order(db, db.get(User, 101), confirmation_id)


def test_place_order_is_not_in_llm_tool_allowlist():
    assert "place_order" not in mcp_client.AGENT_TOOL_NAMES


def test_expected_mcp_business_error_is_given_to_llm_to_explain(monkeypatch):
    class FakeClient:
        def __init__(self, endpoint, *, auth):
            self.auth = auth

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def list_tools(self):
            return SimpleNamespace(tools=[SimpleNamespace(
                name="add_to_cart",
                description="Add an item.",
                input_schema={"type": "object", "properties": {
                    "dish_id": {"type": "string"}, "quantity": {"type": "integer"}
                }, "required": ["dish_id", "quantity"]},
            )])

        async def call_tool(self, name, arguments):
            return SimpleNamespace(
                is_error=True,
                structured_content=None,
                content=[SimpleNamespace(text="Cannot add items from a closed restaurant.")],
            )

    class ExplainingModel:
        def __init__(self):
            self.seen_error = None
            self.calls = 0

        def bind_tools(self, tools):
            assert [tool.name for tool in tools] == ["add_to_cart"]
            return self

        async def ainvoke(self, messages):
            self.calls += 1
            if self.calls == 1:
                return AIMessage(content="", tool_calls=[{
                    "name": "add_to_cart", "args": {"dish_id": "D001", "quantity": 1}, "id": "call-1"
                }])
            tool_message = next(message for message in messages if isinstance(message, ToolMessage))
            self.seen_error = tool_message.content
            return AIMessage(content="That restaurant is closed. I can find an open alternative.")

    monkeypatch.setattr(mcp_client, "Client", FakeClient)
    model = ExplainingModel()

    async def exercise():
        tools = await mcp_client.get_agent_tools("verified-token")
        graph = agent_graph.build_agent_graph(tools, model=model)
        return await graph.ainvoke({"messages": [AIMessage(content="Add this dish")]})

    result = asyncio.run(exercise())
    assert "Cannot add items from a closed restaurant." in model.seen_error
    assert result["messages"][-1].content == "That restaurant is closed. I can find an open alternative."


def test_unexpected_tool_failure_propagates_out_of_graph():
    async def broken_tool(value: str) -> str:
        raise RuntimeError("internal database detail")

    tool = StructuredTool.from_function(
        name="broken_tool", description="A failing test tool.", coroutine=broken_tool
    )

    class CallingModel:
        def bind_tools(self, tools):
            return self

        async def ainvoke(self, messages):
            return AIMessage(content="", tool_calls=[{
                "name": "broken_tool", "args": {"value": "x"}, "id": "call-1"
            }])

    graph = agent_graph.build_agent_graph([tool], model=CallingModel())
    with pytest.raises(RuntimeError, match="internal database detail"):
        asyncio.run(graph.ainvoke({"messages": [AIMessage(content="Run it")]}))


def test_unexpected_agent_failure_is_generic_and_safely_logged(agent_api, monkeypatch, caplog):
    client, token, _, _ = agent_api

    async def fail_turn(*_):
        raise RuntimeError("private infrastructure detail")

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", fail_turn)
    response = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {token}"},
        json={"message": "Add this dish"},
    )
    assert response.status_code == 502
    assert response.json()["detail"] == "The agent could not complete this request."
    assert "private infrastructure detail" not in response.text
    assert "RuntimeError" in caplog.text
    assert "private infrastructure detail" not in caplog.text


def test_missing_required_restaurant_search_returns_safe_error(agent_api, monkeypatch):
    client, token, _, _ = agent_api

    async def missing_search(*_args):
        raise agent_graph.RestaurantSearchRequiredError("internal diagnostic")

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", missing_search)
    response = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {token}"},
        json={"message": "Find closed vegetarian restaurants in Bengaluru"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == (
        "Restaurant search could not be completed. Please try again."
    )
    assert "internal diagnostic" not in response.text


@pytest.mark.parametrize("retry_after", ["23", None])
def test_groq_rate_limit_returns_safe_429_and_only_forwards_retry_after(
    agent_api, monkeypatch, retry_after
):
    client, token, _, _ = agent_api
    headers = {"retry-after": retry_after} if retry_after is not None else {}
    upstream_response = httpx.Response(
        429,
        headers=headers,
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"),
    )
    rate_limit = RateLimitError(
        "provider details and request metadata", response=upstream_response, body=None
    )

    async def rate_limited_turn(*_):
        raise rate_limit

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", rate_limited_turn)
    response = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {token}"},
        json={"message": "Find dinner"},
    )

    assert response.status_code == 429
    assert response.json()["detail"] == (
        "Our AI service is currently handling too many requests. "
        "Please wait a little and try again."
    )
    assert response.headers.get("retry-after") == retry_after
    assert "provider details" not in response.text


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
                        name="update_cart_item",
                        description="Set the quantity.",
                        input_schema={
                            "type": "object",
                            "properties": {"dish_id": {"type": "string"}, "quantity": {"type": "integer"}},
                            "required": ["dish_id", "quantity"],
                        },
                    ),
                    SimpleNamespace(
                        name="replace_cart_item",
                        description="Replace a dish.",
                        input_schema={
                            "type": "object",
                            "properties": {"old_dish_id": {"type": "string"}, "new_dish_id": {"type": "string"}},
                            "required": ["old_dish_id", "new_dish_id"],
                        },
                    ),
                    SimpleNamespace(
                        name="preview_order",
                        description="Preview the cart.",
                        input_schema={"type": "object", "properties": {}},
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
            if name == "preview_order":
                return SimpleNamespace(
                    is_error=False,
                    structured_content={
                        "confirmation_id": "backend-only-confirmation",
                        "expires_at": "2030-01-01T00:00:00Z",
                        "restaurant": {"name": "Test Tiffin"},
                        "items": [],
                        "subtotal": "0",
                    },
                    content=[],
                )
            return SimpleNamespace(
                is_error=False,
                structured_content={"cart_id": 1},
                content=[],
            )

    monkeypatch.setattr(mcp_client, "Client", FakeClient)
    monkeypatch.setenv("TWIGGY_MCP_URL", "https://twiggy.example/mcp")
    async def exercise_tools():
        receipts = []
        mutations = []
        tools = await mcp_client.get_agent_tools(
            "verified-user-token", on_preview=receipts.append,
            on_cart_mutation=lambda: mutations.append(True),
        )
        assert [tool.name for tool in tools] == [
            "search_restaurants", "add_to_cart", "update_cart_item", "replace_cart_item", "preview_order"
        ]
        search_args = tools[0].args_schema.model_validate({})
        assert search_args.model_dump() == {"city": None, "open_now": False, "page": 1}
        result = await tools[1].ainvoke({"dish_id": "D001", "quantity": 2})
        assert result == {"cart_id": 1}
        await tools[2].ainvoke({"dish_id": "D001", "quantity": 2})
        await tools[3].ainvoke({"old_dish_id": "D001", "new_dish_id": "D002"})
        preview_result = await tools[4].ainvoke({})
        assert "confirmation_id" not in preview_result
        assert receipts[0].confirmation_id == "backend-only-confirmation"
        assert len(mutations) == 3

    asyncio.run(exercise_tools())
    assert captured["clients"][0].endpoint == "https://twiggy.example/mcp"
    assert captured["calls"] == [
        ("verified-user-token", "add_to_cart", {"dish_id": "D001", "quantity": 2}),
        ("verified-user-token", "update_cart_item", {"dish_id": "D001", "quantity": 2}),
        ("verified-user-token", "replace_cart_item", {"old_dish_id": "D001", "new_dish_id": "D002"}),
        ("verified-user-token", "preview_order", {}),
    ]


def test_mcp_string_enums_survive_generic_langchain_schema_conversion():
    server_tool = SimpleNamespace(
        name="search_restaurants",
        input_schema={
            "type": "object",
            "properties": {
                "availability": {"type": "string", "enum": ["any", "open", "closed"], "default": "any"},
                "order_status": {"type": "string", "enum": ["new", "accepted"], "default": "new"},
            },
        },
    )

    input_model = mcp_client._input_model(server_tool)
    assert input_model.model_json_schema()["properties"]["availability"]["enum"] == ["any", "open", "closed"]
    assert input_model.model_json_schema()["properties"]["order_status"]["enum"] == ["new", "accepted"]
    assert input_model.model_validate({"availability": "closed"}).availability == "closed"
    with pytest.raises(ValidationError):
        input_model.model_validate({"availability": "later"})


def test_mcp_bridge_keeps_diagnostics_out_of_model_tool_result(monkeypatch):
    captured = {"diagnostics": [], "arguments": []}
    diagnostic = {
        "city": "Bengaluru",
        "availability": "closed",
        "cuisine": None,
        "min_rating": None,
        "max_price": None,
        "open_now": False,
        "page": 1,
        "page_size": 20,
        "user_diet": "veg",
        "user_allergen_count": 2,
        "filter_counts": {
            "restaurants_before_filtering": 20,
            "after_city_filtering": 20,
            "after_dietary_allergen_eligibility": 17,
            "after_cuisine_rating_price_filters": 17,
            "after_availability_filtering": 17,
        },
    }

    class FakeClient:
        def __init__(self, endpoint, *, auth):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def list_tools(self):
            return SimpleNamespace(tools=[SimpleNamespace(
                name="search_restaurants",
                description="Search restaurants.",
                input_schema={"type": "object", "properties": {"city": {"type": "string"}}},
            )])

        async def call_tool(self, name, arguments):
            captured["arguments"].append(arguments)
            return SimpleNamespace(
                is_error=False,
                structured_content={
                    "results": [{"id": "R1", "name": "Cafe", "is_open": False}],
                    "page": 1,
                    "page_size": 20,
                    "total": 1,
                    "diagnostics": diagnostic,
                },
                content=[],
            )

    monkeypatch.setattr(mcp_client, "Client", FakeClient)

    async def call_search():
        tools = await mcp_client.get_agent_tools(
            "test-token",
            on_restaurant_search_diagnostics=captured["diagnostics"].append,
        )
        return await tools[0].ainvoke({"city": "Bengaluru"})

    model_result = asyncio.run(call_search())

    assert "diagnostics" not in model_result
    assert captured["diagnostics"] == [diagnostic]
    assert captured["arguments"] == [{"city": "Bengaluru"}]


@pytest.mark.parametrize(
    ("availability", "message"),
    [
        ("closed", "Search for closed vegetarian restaurants in Bengaluru"),
        ("open", "Search for open restaurants in Bengaluru"),
        ("any", "Search for vegetarian restaurants in Bengaluru"),
    ],
)
def test_agent_forces_explicit_search_and_grounds_response(monkeypatch, availability, message):
    captured = {"mcp_calls": [], "model_calls": 0}

    class FakeClient:
        def __init__(self, endpoint, *, auth):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return None

        async def list_tools(self):
            return SimpleNamespace(tools=[SimpleNamespace(
                name="search_restaurants",
                description="Use availability any, open, or closed.",
                input_schema={
                    "type": "object",
                    "properties": {
                        "city": {"type": "string", "default": None},
                        "availability": {"type": "string", "enum": ["any", "open", "closed"], "default": "any"},
                        "page": {"type": "integer", "default": 1},
                        "page_size": {"type": "integer", "default": 20},
                    },
                },
            )])

        async def call_tool(self, name, arguments):
            captured["mcp_calls"].append((name, arguments))
            return SimpleNamespace(
                is_error=False,
                structured_content={
                    "results": [
                        {
                            "id": "R1",
                            "name": "Garden Table",
                            "city": "Bengaluru",
                            "is_open": availability == "open",
                        }
                    ],
                    "page": 1,
                    "page_size": 20,
                    "total": 1,
                },
                content=[],
            )

    class ContradictingModel:
        def __init__(self):
            self.bind_choices = []
            self.search_tool = None

        def bind_tools(self, tools, *, tool_choice=None):
            self.bind_choices.append(tool_choice)
            self.search_tool = next(tool for tool in tools if tool.name == "search_restaurants")
            return BoundModel(self, tool_choice)

    class BoundModel:
        def __init__(self, parent, tool_choice):
            self.parent = parent
            self.tool_choice = tool_choice

        async def ainvoke(self, messages):
            captured["model_calls"] += 1
            if self.tool_choice == "search_restaurants":
                assert self.parent.search_tool.args_schema.model_json_schema()["properties"]["availability"]["enum"] == [
                    "any", "open", "closed"
                ]
                return AIMessage(content="", tool_calls=[{
                    "name": "search_restaurants",
                    "args": {"city": "Bengaluru", "availability": availability},
                    "id": "search-1",
                }])
            return AIMessage(content="There are currently no restaurants listed in Bengaluru.")

    monkeypatch.setattr(mcp_client, "Client", FakeClient)
    model = ContradictingModel()
    monkeypatch.setattr(agent_graph, "_configured_model", lambda: model)
    run = asyncio.run(agent_graph.run_agent_turn([HumanMessage(content=message)], "test-token"))

    assert model.bind_choices == [None, "search_restaurants"]
    assert captured["mcp_calls"][0][0] == "search_restaurants"
    assert captured["mcp_calls"][0][1]["availability"] == availability
    assert captured["mcp_calls"][0][1]["city"] == "Bengaluru"
    status_text = "open" if availability == "open" else "closed"
    assert run.messages[-1].content == f"Restaurants returned by the search:\n- Garden Table — {status_text}"
    assert run.trace.restaurant_searches[0].returned_total == 1


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("Search for restaurants", True),
        ("Find closed vegetarian restaurants", True),
        ("Show restaurants in Bengaluru", True),
        ("Search for open restaurants in Bengaluru", True),
        ("Hello there", False),
        ("Make it 2", False),
        ("Add one more", False),
        ("Actually only 1", False),
        ("Replace Idli with Dosa", False),
        ("View my cart", False),
        ("YES", False),
        ("NO", False),
        ("Track order 123", False),
        ("Cancel my order", False),
        ("Do not search for restaurants", False),
    ],
)
def test_explicit_restaurant_search_detector(message, expected):
    assert agent_graph.requires_restaurant_search([HumanMessage(content=message)]) is expected


def test_old_search_turn_does_not_force_unrelated_latest_turn():
    messages = [
        HumanMessage(content="Find closed vegetarian restaurants in Bengaluru"),
        AIMessage(content="I found results."),
        HumanMessage(content="Make the cart quantity 2"),
    ]

    assert agent_graph.requires_restaurant_search(messages) is False


def test_run_agent_turn_keeps_normal_binding_for_non_search_latest_turn(monkeypatch):
    captured = {}

    async def fake_tools(*_args, **_kwargs):
        return []

    class FinishedGraph:
        async def ainvoke(self, state):
            return {"messages": [*state["messages"], AIMessage(content="Updated the cart quantity.")]}

    def fake_build_graph(tools, *, require_restaurant_search=False):
        captured["required"] = require_restaurant_search
        return FinishedGraph()

    monkeypatch.setattr(agent_graph, "get_agent_tools", fake_tools)
    monkeypatch.setattr(agent_graph, "build_agent_graph", fake_build_graph)
    messages = [
        HumanMessage(content="Find closed vegetarian restaurants in Bengaluru"),
        AIMessage(content="I found restaurants."),
        HumanMessage(content="Make it 2"),
    ]

    asyncio.run(agent_graph.run_agent_turn(messages, "test-token"))

    assert captured["required"] is False


def test_required_search_graph_rejects_missing_tool_call():
    class NoToolModel:
        def bind_tools(self, tools, *, tool_choice=None):
            return self

        async def ainvoke(self, messages):
            return AIMessage(content="There are no restaurants.")

    async def search_restaurants(city: str | None = None, availability: str = "any"):
        return {"results": [], "total": 0}

    search_tool = StructuredTool.from_function(
        name="search_restaurants",
        description="Search restaurants.",
        coroutine=search_restaurants,
    )
    graph = agent_graph.build_agent_graph(
        [search_tool], model=NoToolModel(), require_restaurant_search=True
    )

    with pytest.raises(agent_graph.RestaurantSearchRequiredError, match="did not run"):
        asyncio.run(graph.ainvoke({"messages": [HumanMessage(content="Find restaurants")]}))


def test_trace_reports_restaurant_search_arguments_and_status_counts():
    messages = [
        AIMessage(content="", tool_calls=[{
            "name": "search_restaurants",
            "args": {"availability": "closed", "city": "Bengaluru", "page": 2, "page_size": 5},
            "id": "search-1",
        }]),
        ToolMessage(
            content=(
                '{"results":[{"name":"Closed Cafe","is_open":false},'
                '{"name":"Open Cafe","is_open":true}],"page":2,"page_size":5,"total":7}'
            ),
            name="search_restaurants",
            tool_call_id="search-1",
        ),
    ]

    diagnostic_payload = {
        "availability": "closed",
        "city": "Bengaluru",
        "cuisine": None,
        "min_rating": None,
        "max_price": None,
        "open_now": False,
        "page": 2,
        "page_size": 5,
        "user_diet": "veg",
        "user_allergen_count": 2,
        "filter_counts": {
            "restaurants_before_filtering": 20,
            "after_city_filtering": 20,
            "after_dietary_allergen_eligibility": 17,
            "after_cuisine_rating_price_filters": 8,
            "after_availability_filtering": 7,
        },
    }
    diagnostic = build_agent_trace(
        messages, 10, restaurant_search_diagnostics=[diagnostic_payload]
    ).restaurant_searches[0]
    assert diagnostic.model_dump() == {
        "availability": "closed",
        "city": "Bengaluru",
        "cuisine": None,
        "min_rating": None,
        "max_price": None,
        "open_now": False,
        "page": 2,
        "page_size": 5,
        "user_diet": "veg",
        "user_allergen_count": 2,
        "filter_counts": diagnostic_payload["filter_counts"],
        "returned_total": 7,
        "open_result_count": 1,
        "closed_result_count": 1,
    }
    serialized = diagnostic.model_dump_json().casefold()
    assert "peanuts" not in serialized
    assert "email" not in serialized
    assert "user_id" not in serialized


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
    assert model.bind_tools([tool], tool_choice="smoke_tool") is not None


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


