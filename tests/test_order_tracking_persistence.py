from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from backend.app.agent import router as agent_router_module
from backend.app.agent.graph import AgentRun
from backend.app.agent.trace import build_agent_trace
from backend.app.auth import dependencies as auth_dependencies
from backend.app.auth.security import create_access_token
from backend.app.conversations import router as conversations_router_module
from backend.app.database import Base
from backend.app.models import (
    Dish,
    Order,
    OrderConfirmation,
    OrderItem,
    Restaurant,
    User,
)
from backend.app.orders import router as orders_router_module
from backend.app.services.agent_conversation_context import ConversationContextBuilder
from backend.app.services.agent_conversation_persistence import (
    AgentConversationPersistenceService,
)


@pytest.fixture
def tracking_env(tmp_path, monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "tracking-persist-secret-not-for-prod")
    monkeypatch.setenv("ORDER_STATUS_STEP_SECONDS", "60")
    monkeypatch.setenv("ORDER_STREAM_POLL_SECONDS", "0.05")

    engine = create_engine(
        f"sqlite+pysqlite:///{(tmp_path / 'tracking-persist.sqlite3').as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 20},
    )

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    with factory.begin() as db:
        db.add_all(
            [
                User(
                    id=1, name="Alice", email="alice@track.test", password_hash="unused",
                    is_active=True, city="Bengaluru", diet="veg", allergens=[],
                    budget=Decimal("1000"),
                ),
                User(
                    id=2, name="Bob", email="bob@track.test", password_hash="unused",
                    is_active=True, city="Bengaluru", diet="veg", allergens=[],
                    budget=Decimal("1000"),
                ),
                Restaurant(
                    id="RT01", name="Spice Route", city="Bengaluru", cuisine="South Indian",
                    description="Test", lat=12.9, lng=77.6, rating=4.5,
                    open_hours="00:00-23:59", is_open=True, price_band=1,
                ),
                Dish(
                    id="DT01", restaurant_id="RT01", name="Masala Dosa", veg_type="veg",
                    jain_friendly=True, spice_level=2, allergens=None, price=150,
                    prep_minutes=10, rating=4.5,
                ),
            ]
        )

    def create_order(user_id: int, *, status: str = "placed", age_seconds: int = 0) -> int:
        with factory.begin() as db:
            conf = OrderConfirmation(
                confirmation_id=str(uuid4()),
                user_id=user_id,
                restaurant_id="RT01",
                subtotal=Decimal("150"),
                cart_fingerprint=uuid4().hex + uuid4().hex,
                created_at=datetime.utcnow(),
                expires_at=datetime.utcnow() + timedelta(minutes=5),
                invalidated=False,
                used=True,
            )
            db.add(conf)
            db.flush()
            order = Order(
                user_id=user_id,
                restaurant_id="RT01",
                restaurant_name="Spice Route",
                confirmation_record_id=conf.id,
                subtotal=Decimal("150"),
                status=status,
                created_at=datetime.utcnow() - timedelta(seconds=age_seconds),
            )
            db.add(order)
            db.flush()
            db.add(
                OrderItem(
                    order_id=order.id,
                    dish_id="DT01",
                    dish_name="Masala Dosa",
                    quantity=1,
                    unit_price=Decimal("150"),
                    line_total=Decimal("150"),
                )
            )
            db.flush()
            return order.id

    persistence = AgentConversationPersistenceService(factory)

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    test_app = FastAPI()
    test_app.include_router(orders_router_module.router)
    test_app.include_router(conversations_router_module.router)
    test_app.include_router(agent_router_module.router)

    test_app.dependency_overrides[auth_dependencies.get_db] = override_db
    test_app.dependency_overrides[orders_router_module.get_db] = override_db
    test_app.dependency_overrides[orders_router_module.get_order_stream_session_factory] = (
        lambda: factory
    )
    test_app.dependency_overrides[conversations_router_module.get_conversation_persistence] = (
        lambda: persistence
    )
    test_app.dependency_overrides[agent_router_module.get_conversation_persistence] = (
        lambda: persistence
    )
    test_app.dependency_overrides[agent_router_module.get_context_builder] = (
        lambda: ConversationContextBuilder(persistence)
    )

    with TestClient(test_app) as client:
        yield {
            "client": client,
            "factory": factory,
            "persistence": persistence,
            "create_order": create_order,
            "alice_headers": {"Authorization": f"Bearer {create_access_token(1)}"},
            "bob_headers": {"Authorization": f"Bearer {create_access_token(2)}"},
        }

    engine.dispose()


def test_place_order_persists_authoritative_order_card_and_refresh_advances_status(
    tracking_env, monkeypatch
):
    client = tracking_env["client"]
    factory = tracking_env["factory"]
    persistence = tracking_env["persistence"]
    alice = tracking_env["alice_headers"]

    order_id = tracking_env["create_order"](1, status="placed", age_seconds=0)
    conv = persistence.create_conversation(1)

    with factory.begin() as db:
        conf = OrderConfirmation(
            confirmation_id="conf-place-persist",
            user_id=1,
            restaurant_id="RT01",
            subtotal=Decimal("150"),
            cart_fingerprint="c" * 64,
            created_at=datetime.utcnow(),
            expires_at=datetime.utcnow() + timedelta(minutes=5),
            invalidated=False,
            used=False,
        )
        db.add(conf)
        db.flush()
        conf_pk = conf.id
    persistence.associate_pending_confirmation(conv.id, 1, conf_pk)

    async def fake_place(_token: str, _confirmation_id: str) -> dict:
        return {
            "order_id": order_id,
            "restaurant": {"id": "RT01", "name": "Spice Route"},
            "items": [
                {
                    "dish_id": "DT01",
                    "name": "Masala Dosa",
                    "quantity": 1,
                    "unit_price": "150.00",
                    "line_total": "150.00",
                }
            ],
            "subtotal": "150.00",
            "status": "placed",
            "created_at": datetime.utcnow().isoformat(),
            "cancelled_at": None,
        }

    monkeypatch.setattr(agent_router_module, "place_order_with_confirmation", fake_place)

    res = client.post(
        "/api/agent/chat",
        headers=alice,
        json={"conversation_id": str(conv.id), "message": "YES"},
    )
    assert res.status_code == 200
    assert res.json()["order_result"]["order_id"] == order_id

    # Simulate elapsed time so the backend advances placed -> preparing.
    with factory.begin() as db:
        order = db.get(Order, order_id)
        order.created_at = datetime.utcnow() - timedelta(seconds=125)

    # Refresh / reopen conversation: tracking card is restored with live status!
    detail = client.get(f"/api/conversations/{conv.id}", headers=alice)
    assert detail.status_code == 200
    messages = detail.json()["messages"]
    assert len(messages) == 2
    restored_card = messages[1]["order_result"]
    assert restored_card is not None
    assert restored_card["order_id"] == order_id
    assert restored_card["status"] == "preparing"
    assert restored_card["restaurant"]["name"] == "Spice Route"


def test_track_order_tool_returns_and_restores_card_while_llm_prose_is_ignored(
    tracking_env, monkeypatch
):
    client = tracking_env["client"]
    alice = tracking_env["alice_headers"]
    order_id = tracking_env["create_order"](1, status="placed", age_seconds=65)
    # Create a second order belonging to Bob that LLM text might hallucinate.
    bob_order_id = tracking_env["create_order"](2, status="placed", age_seconds=0)

    call_count = 0

    async def fake_run(messages, _token, on_event=None):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            return AgentRun(
                messages=[
                    *messages,
                    AIMessage(
                        content="",
                        tool_calls=[
                            {
                                "id": "call_track",
                                "name": "track_order",
                                "args": {"order_id": order_id},
                            }
                        ],
                    ),
                    ToolMessage(
                        content=json.dumps({"order_id": order_id, "status": "accepted"}),
                        name="track_order",
                        tool_call_id="call_track",
                    ),
                    AIMessage(content=f"Order #{order_id} is currently accepted."),
                ],
                trace=build_agent_trace([], 0),
            )
        # Second turn: no tool call, only prose mentioning Bob's order ID.
        return AgentRun(
            messages=[
                *messages,
                AIMessage(content=f"Order ID: {bob_order_id} is delivered!"),
            ],
            trace=build_agent_trace([], 0),
        )

    monkeypatch.setattr(agent_router_module, "run_agent_turn", fake_run)

    r1 = client.post(
        "/api/agent/chat",
        headers=alice,
        json={"message": "Show my order status"},
    )
    assert r1.status_code == 200
    cid = r1.json()["conversation_id"]
    assert r1.json()["order_result"]["order_id"] == order_id
    assert r1.json()["order_result"]["status"] == "accepted"

    r2 = client.post(
        "/api/agent/chat",
        headers=alice,
        json={"conversation_id": cid, "message": "What about that fake order?"},
    )
    assert r2.status_code == 200
    assert r2.json()["order_result"] is None

    # Reopen conversation: first assistant reply has Alice's live card, second has None.
    msgs = client.get(f"/api/conversations/{cid}", headers=alice).json()["messages"]
    assistant_msgs = [m for m in msgs if m["role"] == "assistant"]
    assert assistant_msgs[0]["order_result"]["order_id"] == order_id
    assert assistant_msgs[0]["order_result"]["status"] == "accepted"
    assert assistant_msgs[1]["order_result"] is None


def test_multiple_orders_isolation_and_cross_user_metadata_protection(tracking_env):
    client = tracking_env["client"]
    persistence = tracking_env["persistence"]
    alice = tracking_env["alice_headers"]

    order_a = tracking_env["create_order"](1, status="placed", age_seconds=0)
    order_b = tracking_env["create_order"](1, status="delivered", age_seconds=0)
    bob_order = tracking_env["create_order"](2, status="placed", age_seconds=0)

    conv = persistence.create_conversation(1)
    for oid, text in (
        (order_a, f"Placed order {order_a}"),
        (order_b, f"Placed order {order_b}"),
        (bob_order, "Forged metadata"),
    ):
        turn = persistence.start_turn(conv.id, 1, uuid4()).turn
        persistence.append_messages(
            conv.id,
            1,
            turn.id,
            [
                HumanMessage(content="check"),
                AIMessage(content=text, additional_kwargs={"order_id": oid}),
            ],
        )
        persistence.complete_turn(conv.id, 1, turn.id)

    msgs = client.get(f"/api/conversations/{conv.id}", headers=alice).json()["messages"]
    assistant_msgs = [m for m in msgs if m["role"] == "assistant"]
    assert assistant_msgs[0]["order_result"]["order_id"] == order_a
    assert assistant_msgs[0]["order_result"]["status"] == "placed"
    assert assistant_msgs[1]["order_result"]["order_id"] == order_b
    assert assistant_msgs[1]["order_result"]["status"] == "delivered"
    # Bob's order ID must NEVER leak into Alice's conversation.
    assert assistant_msgs[2]["order_result"] is None


def test_order_status_sse_auth_terminal_close_and_live_transition(tracking_env):
    client = tracking_env["client"]
    factory = tracking_env["factory"]
    alice = tracking_env["alice_headers"]
    bob = tracking_env["bob_headers"]

    active_id = tracking_env["create_order"](1, status="placed", age_seconds=0)
    done_id = tracking_env["create_order"](1, status="delivered", age_seconds=0)

    # Unauthenticated and cross-user requests are rejected.
    assert client.get(f"/api/orders/{active_id}/stream").status_code == 401
    assert client.get(f"/api/orders/{active_id}/stream", headers=bob).status_code == 404

    # Terminal order emits one status frame and closes immediately.
    with client.stream("GET", f"/api/orders/{done_id}/stream", headers=alice) as resp:
        assert resp.status_code == 200
        events = [
            json.loads(line.removeprefix("data: "))
            for line in resp.iter_lines()
            if line.startswith("data: ")
        ]
    assert len(events) == 1
    assert events[0]["type"] == "status"
    assert events[0]["order"]["order_id"] == done_id
    assert events[0]["order"]["status"] == "delivered"

    # Active order emits initial status, releases its DB session immediately,
    # allows concurrent cancel without deadlocking, and emits cancelled -> closes.
    open_sessions = 0
    closed_sessions = 0

    class TrackingSession:
        def __init__(self, inner):
            self._inner = inner

        def __enter__(self):
            nonlocal open_sessions
            open_sessions += 1
            return self._inner.__enter__()

        def __exit__(self, exc_type, exc, tb):
            nonlocal open_sessions, closed_sessions
            result = self._inner.__exit__(exc_type, exc, tb)
            open_sessions -= 1
            closed_sessions += 1
            return result

    def tracking_factory():
        return TrackingSession(factory())

    alice_token = alice["Authorization"].removeprefix("Bearer ")
    alice_creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=alice_token)

    async def run_live_stream():
        response = await orders_router_module.stream_order_status(
            order_id=active_id,
            credentials=alice_creds,
            session_factory=tracking_factory,
        )
        # Initial auth + snapshot session must already be closed before streaming begins.
        assert open_sessions == 0
        assert closed_sessions == 1

        received = []
        async for chunk in response.body_iterator:
            text = chunk.decode("utf-8") if isinstance(chunk, bytes) else chunk
            for line in text.splitlines():
                if line.startswith("data: "):
                    received.append(json.loads(line.removeprefix("data: ")))
            if len(received) == 1:
                # Session must be closed while waiting between polls so cancel never blocks.
                assert open_sessions == 0
                cancel_resp = client.post(f"/api/orders/{active_id}/cancel", headers=alice)
                assert cancel_resp.status_code == 200
                assert cancel_resp.json()["status"] == "cancelled"
        return received

    live_events = asyncio.run(run_live_stream())
    assert [e["order"]["status"] for e in live_events] == ["placed", "cancelled"]
    assert open_sessions == 0
    assert closed_sessions >= 2


def test_get_order_skips_for_update_lock_when_no_transition_is_due(tracking_env, monkeypatch):
    from backend.app.services import order_tracking

    factory = tracking_env["factory"]
    order_id = tracking_env["create_order"](1, status="placed", age_seconds=0)
    statements: list[str] = []

    engine = factory.kw["bind"]

    def capture_sql(_conn, _cursor, statement, _params, _ctx, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", capture_sql)
    try:
        with factory() as db:
            user = db.get(User, 1)
            order = order_tracking.get_order(db, user, order_id)
            assert order is not None
            assert order.status == "placed"
    finally:
        event.remove(engine, "before_cursor_execute", capture_sql)

    assert not any("FOR UPDATE" in stmt.upper() for stmt in statements)
