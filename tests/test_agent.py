import asyncio
import json
import os
from decimal import Decimal
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
import httpx
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.agent import mcp_client
from backend.app.agent import graph as agent_graph
from backend.app.agent.mcp_client import PreviewReceipt
from backend.app.agent.state import (
    MAX_AGENT_REQUEST_BYTES,
    RequestPayloadBudgetError,
    fit_messages_to_payload_budget,
)
from backend.app.agent.router import (
    AgentChatRequest,
    _chat_impl,
    _safe_openrouter_429_diagnostics,
    get_conversation_persistence,
)
from backend.app.agent.trace import build_agent_trace
from backend.app.auth.security import create_access_token
from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models import OrderConfirmation, User
from backend.app.models import Dish, Restaurant
from backend.app.services.cart_service import add_item
from backend.app.services.order_preview import create_order_preview
from backend.app.services.order_placement import place_order
from backend.app.services.agent_conversation_persistence import AgentConversationPersistenceService
from backend.app.services.agent_conversation_context import ConversationContextBuilder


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
    app.dependency_overrides[get_conversation_persistence] = lambda: AgentConversationPersistenceService(sessions)
    try:
        # Avoid restarting the singleton MCP lifespan manager; MCP integration is
        # exercised separately through the SDK client fake below.
        yield TestClient(app, base_url="http://localhost"), create_access_token(101), create_access_token(102), sessions
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_conversation_persistence, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_agent_route_requires_authentication(agent_api):
    client, _, _, _ = agent_api
    response = client.post("/api/agent/chat", json={"message": "Find dinner"})
    assert response.status_code == 401


def test_payload_budget_keeps_system_and_latest_complete_turn():
    messages = [
        SystemMessage(content="policy"),
        HumanMessage(content="old request"),
        AIMessage(content="old answer"),
        HumanMessage(content="latest request"),
        AIMessage(content="latest tool result and answer"),
    ]

    kept, diagnostics = fit_messages_to_payload_budget(
        messages,
        lambda candidate: sum(len(str(message.content).encode()) for message in candidate),
        max_bytes=60,
    )

    assert kept[0].content == "policy"
    assert [message.content for message in kept[1:]] == [
        "latest request", "latest tool result and answer"
    ]
    assert diagnostics["dropped_turns"] == 1
    assert diagnostics["estimated_request_bytes"] <= 60


def test_openrouter_payload_budget_counts_sdk_messages_and_tool_schemas_and_trims_full_turns():
    model = ChatOpenAI(model="openrouter/free", api_key="test", base_url=agent_graph.OPENROUTER_BASE_URL, streaming=True)
    tool_names = [
        "search_restaurants", "get_menu", "add_to_cart", "preview_order",
        "view_cart", "update_cart_item", "replace_cart_item", "track_order", "cancel_order",
    ]
    tools = [
        {
            "name": name,
            "description": "schema description " * 12,
            "parameters": {"type": "object", "properties": {"value": {"type": "string"}}},
        }
        for name in tool_names
    ]
    bound = model.bind_tools(tools)
    messages = [SystemMessage(content="policy")]
    for turn, label in enumerate(("search", "menu", "cart", "preview"), start=1):
        call_id = f"call-{turn}"
        messages.extend([
            HumanMessage(content=f"{label} request"),
            AIMessage(content="", tool_calls=[{
                "name": tool_names[turn - 1], "args": {"value": label},
                "id": call_id, "type": "tool_call",
            }]),
            ToolMessage(content=f"{label} result " + ("x" * 5000), tool_call_id=call_id, name=tool_names[turn - 1]),
            AIMessage(content=f"{label} complete"),
        ])

    payload_size = lambda candidate: agent_graph._openai_compatible_request_payload_bytes(model, bound, candidate)
    initial_size = payload_size(messages)
    kept, diagnostics = fit_messages_to_payload_budget(messages, payload_size)

    assert initial_size > MAX_AGENT_REQUEST_BYTES
    assert diagnostics["estimated_request_bytes"] <= MAX_AGENT_REQUEST_BYTES
    assert diagnostics["dropped_turns"] >= 2
    assert kept[0].content == "policy"
    assert any(message.content == "preview request" for message in kept)
    assert any(message.tool_call_id == "call-4" for message in kept if isinstance(message, ToolMessage))
    assert not any(message.tool_call_id == "call-1" for message in kept if isinstance(message, ToolMessage))
    call_ids = {
        call["id"]
        for message in kept if isinstance(message, AIMessage)
        for call in message.tool_calls
    }
    result_ids = {message.tool_call_id for message in kept if isinstance(message, ToolMessage)}
    assert call_ids == result_ids


def test_oversized_tool_schema_is_rejected_before_model_request():
    model = ChatOpenAI(model="openrouter/free", api_key="test", base_url=agent_graph.OPENROUTER_BASE_URL, streaming=True)
    bound = model.bind_tools([{
        "name": "oversized_tool",
        "description": "x" * MAX_AGENT_REQUEST_BYTES,
        "parameters": {"type": "object", "properties": {}},
    }])
    messages = [SystemMessage(content="policy"), HumanMessage(content="Hello")]
    payload_size = lambda candidate: agent_graph._openai_compatible_request_payload_bytes(model, bound, candidate)

    with pytest.raises(RequestPayloadBudgetError) as error:
        fit_messages_to_payload_budget(messages, payload_size)

    assert error.value.estimated_bytes > MAX_AGENT_REQUEST_BYTES


def test_oversized_system_prompt_is_rejected_before_model_request():
    model = ChatOpenAI(model="openrouter/free", api_key="test", base_url=agent_graph.OPENROUTER_BASE_URL, streaming=True)
    bound = model.bind_tools([])
    messages = [
        SystemMessage(content="x" * MAX_AGENT_REQUEST_BYTES),
        HumanMessage(content="Hello"),
    ]

    with pytest.raises(RequestPayloadBudgetError):
        fit_messages_to_payload_budget(
            messages,
            lambda candidate: agent_graph._openai_compatible_request_payload_bytes(model, bound, candidate),
        )


def test_agent_stream_emits_incremental_safe_events(agent_api, monkeypatch):
    client, user_token, _, _ = agent_api
    callback_modes = []

    async def fake_turn(messages, bearer_token, *, on_event=None):
        callback_modes.append(on_event is not None)
        if on_event is not None:
            await on_event({"type": "tool_start", "tool": "get_menu"})
            await on_event({"type": "delta", "text": "Menu is ready."})
        answer = AIMessage(content="Menu is ready.")
        return agent_graph.AgentRun(
            messages=[*messages, answer],
            trace=build_agent_trace([answer], 10),
        )

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", fake_turn)
    json_request_id = str(uuid4())
    json_response = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {user_token}"},
        json={"message": "Hello", "request_id": json_request_id},
    )
    stream_request_id = str(uuid4())
    response = client.post(
        "/api/agent/chat/stream",
        headers={"authorization": f"Bearer {user_token}"},
        json={"message": "Hello", "request_id": stream_request_id},
    )

    assert json_response.status_code == 200
    assert response.status_code == 200
    assert callback_modes == [False, True]
    assert '"type": "started"' in response.text
    assert '"type": "tool_start"' in response.text
    assert '"type": "delta"' in response.text
    assert '"type": "final"' in response.text
    assert "Menu is ready." in response.text
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    started = next(event for event in events if event["type"] == "started")
    final = next(event for event in events if event["type"] == "final")
    assert started["conversation_id"] == final["conversation_id"]
    assert started["request_id"] == stream_request_id == final["request_id"]
    assert json_response.json()["request_id"] == json_request_id


def test_agent_returns_clear_413_for_provider_payload_rejection(agent_api, monkeypatch):
    client, user_token, _, _ = agent_api

    class ProviderTooLarge(Exception):
        status_code = 413

    async def reject_turn(messages, bearer_token):
        raise ProviderTooLarge("provider detail omitted")

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", reject_turn)
    response = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {user_token}"},
        json={"message": "Hello"},
    )

    assert response.status_code == 413
    assert "conversation is still too large" in response.json()["detail"]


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
    assert response.json()["request_id"]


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
    profile_prompt = seen_turns[0][0].content
    assert 'Saved city: "Bengaluru"' in profile_prompt
    assert 'Saved diet: "veg"' in profile_prompt
    assert "Interpret 'my city'" in profile_prompt
    assert "do not ask the user to repeat" in profile_prompt
    assert "individual allergen list is not included" in profile_prompt
    assert "never rely on this prompt or model judgment for dietary or commerce enforcement" in profile_prompt
    assert "Ask one concise clarification only" in agent_graph.AGENT_SYSTEM_PROMPT
    assert "never invent a restaurant, dish, quantity, or user preference" in agent_graph.AGENT_SYSTEM_PROMPT


def test_persisted_history_is_used_for_later_turn_after_service_recreation(agent_api, monkeypatch):
    client, token, _, sessions = agent_api
    seen = []

    async def fake_turn(messages, bearer_token):
        seen.append(list(messages))
        answer = AIMessage(content=f"Answer {len(seen)}")
        return agent_graph.AgentRun(messages=[*messages, answer], trace=build_agent_trace([answer], 1))

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", fake_turn)
    first = client.post(
        "/api/agent/chat", headers={"authorization": f"Bearer {token}"},
        json={"message": "Remember I prefer mild food"},
    ).json()

    # Replace the dependency with a newly-created service, like a fresh process request.
    app.dependency_overrides[get_conversation_persistence] = lambda: AgentConversationPersistenceService(sessions)
    second = client.post(
        "/api/agent/chat", headers={"authorization": f"Bearer {token}"},
        json={"message": "What did I say?", "conversation_id": first["conversation_id"]},
    )

    assert second.status_code == 200
    assert [message.content for message in seen[1][-3:]] == [
        "Remember I prefer mild food", "Answer 1", "What did I say?"
    ]


def test_duplicate_request_id_is_not_executed_twice(agent_api, monkeypatch):
    client, token, _, sessions = agent_api
    calls = []

    async def fake_turn(messages, bearer_token):
        calls.append(1)
        answer = AIMessage(content="Completed once")
        return agent_graph.AgentRun(messages=[*messages, answer], trace=build_agent_trace([answer], 1))

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", fake_turn)
    request_id = str(uuid4())
    body = {"message": "Find dinner", "request_id": request_id}
    first = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json=body)
    replay = client.post(
        "/api/agent/chat", headers={"authorization": f"Bearer {token}"},
        json={**body, "conversation_id": first.json()["conversation_id"]},
    )

    assert first.status_code == 200
    assert replay.status_code == 409
    assert len(calls) == 1
    history = AgentConversationPersistenceService(sessions).get_history(UUID(first.json()["conversation_id"]), 101)
    assert len([turn for turn in history.turns if turn.client_request_id == UUID(request_id)]) == 1


def test_distinct_concurrent_turn_is_rejected_while_one_is_running(agent_api, monkeypatch):
    client, token, _, sessions = agent_api
    persistence = AgentConversationPersistenceService(sessions)
    conversation = persistence.create_conversation(101)
    persistence.start_turn(conversation.id, 101, uuid4())
    calls = []

    async def fake_turn(*args, **kwargs):
        calls.append(1)
        return None

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", fake_turn)
    response = client.post(
        "/api/agent/chat", headers={"authorization": f"Bearer {token}"},
        json={"message": "Continue", "conversation_id": str(conversation.id), "request_id": str(uuid4())},
    )
    assert response.status_code == 409
    assert calls == []


def test_failed_turn_is_marked_with_safe_code_and_keeps_user_message(agent_api, monkeypatch):
    client, token, _, sessions = agent_api

    async def fail_turn(messages, bearer_token):
        raise RuntimeError("private message contents and credentials must not be stored")

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", fail_turn)
    request_id = uuid4()
    response = client.post(
        "/api/agent/chat", headers={"authorization": f"Bearer {token}"},
        json={"message": "Keep this user message", "request_id": str(request_id)},
    )
    assert response.status_code == 502
    conversation_id = UUID(response.headers.get("x-conversation-id", str(uuid4())))

    # Failed requests do not expose newly-created conversation IDs in JSON errors;
    # find the owned conversation and inspect its durable status and safe metadata.
    with sessions() as db:
        from backend.app.models.agent_conversation import AgentConversation
        row = db.query(AgentConversation).filter_by(user_id=101).one()
        conversation_id = row.id
    history = AgentConversationPersistenceService(sessions).get_history(conversation_id, 101)
    turn = next(item for item in history.turns if item.client_request_id == request_id)
    assert turn.status == "failed"
    assert turn.error_code == "HTTP_502"
    assert "private message contents" not in (turn.error_code or "")
    assert any(message.role == "user" and message.payload["data"]["content"] == "Keep this user message" for message in history.messages)


def test_stream_disconnect_marks_claimed_turn_failed(agent_api):
    from fastapi.security import HTTPAuthorizationCredentials

    _, token, _, sessions = agent_api
    persistence = AgentConversationPersistenceService(sessions)
    with sessions() as db:
        user = db.get(User, 101)
    payload = AgentChatRequest(message="Disconnect", request_id=uuid4())

    async def disconnected(_event):
        raise asyncio.CancelledError

    async def execute():
        await _chat_impl(
            payload,
            user,
            HTTPAuthorizationCredentials(scheme="Bearer", credentials=token),
            persistence,
            ConversationContextBuilder(persistence),
            on_event=disconnected,
        )

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(execute())
    with sessions() as db:
        from backend.app.models.agent_conversation import AgentConversation
        conversation_id = db.query(AgentConversation).filter_by(user_id=101).one().id
    history = persistence.get_history(conversation_id, 101)
    assert history.turns[0].status == "failed"
    assert history.turns[0].error_code == "CLIENT_DISCONNECTED"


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


def _install_preview_turn(monkeypatch, receipt=None, sessions=None):
    receipt = receipt or _preview_receipt()
    if sessions is not None:
        with sessions.begin() as db:
            if db.query(OrderConfirmation).filter_by(confirmation_id=receipt.confirmation_id).first() is None:
                db.add(OrderConfirmation(
                    confirmation_id=receipt.confirmation_id,
                    user_id=101,
                    cart_id=None,
                    restaurant_id="R101",
                    subtotal=Decimal("100"),
                    cart_fingerprint="f" * 64,
                    created_at=datetime.now(timezone.utc),
                    expires_at=receipt.expires_at,
                ))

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
    _install_preview_turn(monkeypatch, receipt, sessions)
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
    # The pending authorization survives replacing the request-scoped service instance.
    assert AgentConversationPersistenceService(sessions).get_pending_confirmation(
        UUID(preview_response["conversation_id"]), 101
    ) is not None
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
    client, token, _, sessions = agent_api
    _install_preview_turn(monkeypatch, sessions=sessions)
    preview = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "Prepare order"}).json()
    response = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "NO", "conversation_id": preview["conversation_id"]})
    assert "cancelled" in response.json()["response"].lower()
    assert AgentConversationPersistenceService(sessions).get_pending_confirmation(UUID(preview["conversation_id"]), 101) is None


def test_ambiguous_confirmation_does_not_place_and_clears_pending(agent_api, monkeypatch):
    client, token, _, sessions = agent_api
    _install_preview_turn(monkeypatch, sessions=sessions)
    async def fail_if_called(*_):
        raise AssertionError("ambiguous response must not place")
    monkeypatch.setattr("backend.app.agent.router.place_order_with_confirmation", fail_if_called)
    preview = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "Prepare order"}).json()
    response = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "sounds good", "conversation_id": preview["conversation_id"]})
    assert "not a clear confirmation" in response.json()["response"].lower()
    assert AgentConversationPersistenceService(sessions).get_pending_confirmation(UUID(preview["conversation_id"]), 101) is None


def test_expired_confirmation_is_rejected(agent_api, monkeypatch):
    client, token, _, sessions = agent_api
    _install_preview_turn(monkeypatch, _preview_receipt(datetime.now(timezone.utc) - timedelta(seconds=1)), sessions)
    async def fail_if_called(*_):
        raise AssertionError("expired preview must not place")
    monkeypatch.setattr("backend.app.agent.router.place_order_with_confirmation", fail_if_called)
    preview = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "Prepare order"}).json()
    response = client.post("/api/agent/chat", headers={"authorization": f"Bearer {token}"}, json={"message": "YES", "conversation_id": preview["conversation_id"]})
    assert "expired" in response.json()["response"].lower()


def test_cross_thread_and_cross_user_yes_cannot_use_pending_confirmation(agent_api, monkeypatch):
    client, user_one, user_two, sessions = agent_api
    _install_preview_turn(monkeypatch, sessions=sessions)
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
def test_openrouter_rate_limit_returns_safe_429_and_only_forwards_retry_after(
    agent_api, monkeypatch, retry_after
):
    client, token, _, _ = agent_api
    headers = {"retry-after": retry_after} if retry_after is not None else {}

    class ProviderRateLimitError(Exception):
        status_code = 429
        response = SimpleNamespace(headers=headers)

    rate_limit = ProviderRateLimitError("provider details and request metadata")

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


def test_openrouter_429_diagnostics_extract_only_approved_metadata():
    error = SimpleNamespace(
        body={
            "error": {
                "code": 429,
                "message": "must never be logged with prompt or credential contents",
                "metadata": {
                    "limit_source": "upstream_provider_shared_pool",
                    "provider_code": "RESOURCE_EXHAUSTED",
                    "error_type": "rate_limit_exceeded",
                    "prompt": "private prompt marker",
                },
            }
        },
        request_id="req-safe-123",
        response=SimpleNamespace(
            headers={
                "Retry-After": "12",
                "X-RateLimit-Limit-Requests": "20",
                "X-RateLimit-Remaining-Requests": "0",
                "Authorization": "Bearer private-token-marker",
                "X-Unapproved-Debug": "private-debug-marker",
            }
        ),
    )

    diagnostics = _safe_openrouter_429_diagnostics(error)

    assert diagnostics == {
        "limit_source": "upstream_provider_shared_pool",
        "provider_error_code": "RESOURCE_EXHAUSTED",
        "provider_error_type": "rate_limit_exceeded",
        "retry_after": "12",
        "rate_limit_headers": {
            "x-ratelimit-limit-requests": "20",
            "x-ratelimit-remaining-requests": "0",
        },
        "provider_request_id": "req-safe-123",
    }
    serialized = json.dumps(diagnostics)
    assert "private prompt marker" not in serialized
    assert "private-token-marker" not in serialized
    assert "private-debug-marker" not in serialized
    assert "must never be logged" not in serialized


def test_openrouter_429_diagnostics_handles_missing_metadata_and_headers():
    diagnostics = _safe_openrouter_429_diagnostics(Exception("details must not be read"))

    assert diagnostics == {
        "limit_source": None,
        "provider_error_code": None,
        "provider_error_type": None,
        "retry_after": None,
        "rate_limit_headers": {},
        "provider_request_id": None,
    }


@pytest.mark.parametrize(
    ("provider_status", "expected_status", "expected_hint"),
    [
        (401, 503, "OPENROUTER_API_KEY"),
        (403, 503, "OPENROUTER_API_KEY"),
        (400, 503, "OPENROUTER_MODEL"),
        (404, 503, "OPENROUTER_MODEL"),
        (502, 503, "temporarily unavailable"),
    ],
)
def test_openrouter_provider_errors_are_safe_and_actionable(
    agent_api, monkeypatch, provider_status, expected_status, expected_hint
):
    client, token, _, _ = agent_api

    class ProviderError(Exception):
        status_code = provider_status

    async def fail_provider(*_args, **_kwargs):
        raise ProviderError("sensitive provider body and authorization detail")

    monkeypatch.setattr("backend.app.agent.router.run_agent_turn", fail_provider)
    response = client.post(
        "/api/agent/chat",
        headers={"authorization": f"Bearer {token}"},
        json={"message": "Find dinner"},
    )
    assert response.status_code == expected_status
    assert expected_hint in response.json()["detail"]
    assert "sensitive provider body" not in response.text
    assert "authorization detail" not in response.text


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
                    "results": [{
                        "id": "R1", "name": "Cafe", "is_open": False,
                        "open_hours": "10:00-23:00",
                    }],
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
    assert model_result["results"][0]["open_hours"] == "10:00-23:00"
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
        ("Are there closed restaurants in Bengaluru?", True),
        ("When does Saffron Tiffin open?", True),
        ("Is Chaat Hub open now?", True),
        ("What time is it?", False),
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


def test_search_for_specific_cart_action_does_not_force_restaurant_list():
    messages = [HumanMessage(content="Add idli sambart to my cart from Chaat Hub")]

    assert agent_graph.requires_restaurant_listing(messages) is False


def test_hours_questions_use_live_restaurant_search_in_latest_turn():
    assert "open_hours scheduled daily local-time range" in agent_graph.AGENT_SYSTEM_PROMPT
    assert "is_open, the current status" in agent_graph.AGENT_SYSTEM_PROMPT


def test_run_agent_turn_keeps_normal_binding_for_non_search_latest_turn(monkeypatch):
    captured = {}

    async def fake_tools(*_args, **_kwargs):
        return []

    class FinishedGraph:
        async def ainvoke(self, state):
            return {"messages": [*state["messages"], AIMessage(content="Updated the cart quantity.")]}

    def fake_build_graph(tools, *, require_restaurant_search=False, request_context_filter=None):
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
        "result_restaurant_names": ["Closed Cafe", "Open Cafe"],
        "open_result_count": 1,
        "closed_result_count": 1,
    }
    serialized = diagnostic.model_dump_json().casefold()
    assert "peanuts" not in serialized
    assert "email" not in serialized
    assert "user_id" not in serialized


def test_openrouter_model_uses_environment_configuration_and_supports_tool_binding(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "unit-test-key")
    monkeypatch.setenv("OPENROUTER_MODEL", "openrouter/free")
    model = agent_graph._configured_model()
    assert model.model_name == "openrouter/free"
    assert model.openai_api_base == agent_graph.OPENROUTER_BASE_URL
    assert model.streaming is True
    assert str(model.openai_api_key) != "unit-test-key"
    tool = StructuredTool.from_function(
        name="smoke_tool",
        description="A local tool binding check.",
        func=lambda value: value,
    )
    assert model.bind_tools([tool]) is not None
    assert model.bind_tools([tool], tool_choice="smoke_tool") is not None


def test_openrouter_model_defaults_to_configured_free_model(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "unit-test-key")
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    model = agent_graph._configured_model()
    assert model.model_name == "google/gemma-4-31b-it:free"


def test_openrouter_compatible_stream_parses_tool_calls_with_openrouter_free():
    captured = {}

    def respond(request):
        captured["path"] = request.url.path
        captured["payload"] = json.loads(request.content)
        event = {
            "id": "chatcmpl-test",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "openrouter/free",
            "choices": [{
                "index": 0,
                "delta": {"tool_calls": [{
                    "index": 0,
                    "id": "call-stream-1",
                    "type": "function",
                    "function": {"name": "smoke_tool", "arguments": '{"marker":"stream-ok"}'},
                }]},
                "finish_reason": None,
            }],
        }
        finish = {
            "id": "chatcmpl-test",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "openrouter/free",
            "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
        }
        content = (
            f"data: {json.dumps(event)}\n\n"
            f"data: {json.dumps(finish)}\n\n"
            "data: [DONE]\n\n"
        )
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=content,
            request=request,
        )

    async def exercise():
        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        try:
            model = ChatOpenAI(
                model="openrouter/free",
                api_key="unit-test-key",
                base_url=agent_graph.OPENROUTER_BASE_URL,
                streaming=True,
                stream_usage=False,
                http_async_client=client,
            )
            tool = StructuredTool.from_function(
                name="smoke_tool",
                description="A local streaming test tool.",
                func=lambda marker: marker,
            )
            result = await model.bind_tools([tool], tool_choice="required").ainvoke(
                "Call smoke_tool with marker stream-ok."
            )
            return result
        finally:
            await client.aclose()

    response = asyncio.run(exercise())
    assert captured["path"] == "/api/v1/chat/completions"
    assert captured["payload"]["model"] == "openrouter/free"
    assert captured["payload"]["stream"] is True
    assert captured["payload"]["tools"][0]["function"]["name"] == "smoke_tool"
    assert response.tool_calls == [{"name": "smoke_tool", "args": {"marker": "stream-ok"}, "id": "call-stream-1", "type": "tool_call"}]


def test_openrouter_model_reports_missing_api_key(monkeypatch):
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_MODEL", raising=False)
    with pytest.raises(agent_graph.AgentConfigurationError, match="OPENROUTER_API_KEY"):
        agent_graph._configured_model()


def test_trace_aggregates_actual_usage_and_separates_configured_cost(monkeypatch):
    monkeypatch.setenv("TWIGGY_AGENT_INPUT_USD_PER_MILLION", "0.1")
    monkeypatch.setenv("TWIGGY_AGENT_OUTPUT_USD_PER_MILLION", "0.2")
    messages = [
        AIMessage(
            content="",
            tool_calls=[{"name": "view_cart", "args": {}, "id": "call-1"}],
            usage_metadata={"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
            response_metadata={"model_name": "openrouter-test-model"},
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


def test_live_openrouter_free_streams_tool_call_when_smoke_test_is_enabled(monkeypatch):
    if os.getenv("TWIGGY_RUN_OPENROUTER_SMOKE") != "1":
        pytest.skip("Set TWIGGY_RUN_OPENROUTER_SMOKE=1 to test OpenRouter live.")
    if not os.getenv("OPENROUTER_API_KEY"):
        pytest.fail("OPENROUTER_API_KEY is required for the live OpenRouter smoke test.")
    monkeypatch.setenv("OPENROUTER_MODEL", "openrouter/free")
    model = agent_graph._configured_model()
    tool = StructuredTool.from_function(
        name="openrouter_tool_call_smoke",
        description="Return the supplied marker unchanged.",
        func=lambda marker: marker,
    )

    async def stream_tool_call():
        chunks = []
        async for chunk in model.bind_tools([tool], tool_choice="required").astream(
            "Call openrouter_tool_call_smoke with marker twiggy-tool-call-ok. Do not answer in plain text."
        ):
            chunks.append(chunk)
        if not chunks:
            return None
        response = chunks[0]
        for chunk in chunks[1:]:
            response += chunk
        return response

    response = asyncio.run(stream_tool_call())
    assert response is not None
    assert any(call["name"] == "openrouter_tool_call_smoke" for call in response.tool_calls)


