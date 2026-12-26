from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.orm import sessionmaker

from backend.app.agent import router as agent_router_module
from backend.app.agent.graph import AgentRun
from backend.app.agent.trace import build_agent_trace
from backend.app.auth import dependencies as auth_dependencies
from backend.app.auth import router as auth_router_module
from backend.app.auth.security import create_access_token, hash_password
from backend.app.conversations import router as conversations_router_module
from backend.app.database import Base
from backend.app.models import (
    AgentConversation,
    AgentMessage,
    AgentTurn,
    OrderConfirmation,
    Restaurant,
    User,
)
from backend.app.services.agent_conversation_context import ConversationContextBuilder
from backend.app.services.agent_conversation_persistence import (
    AgentConversationPersistenceService,
)


@pytest.fixture
def conv_env(tmp_path, monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "conv-test-secret-not-used-in-production")
    engine = create_engine(
        f"sqlite+pysqlite:///{(tmp_path / 'conversations.sqlite3').as_posix()}",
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
                    id=1,
                    name="Alice",
                    email="alice@example.test",
                    password_hash=hash_password("alice-pass-123"),
                    is_active=True,
                    city="Bengaluru",
                    diet="veg",
                    allergens=[],
                    budget=Decimal("500"),
                ),
                User(
                    id=2,
                    name="Bob",
                    email="bob@example.test",
                    password_hash=hash_password("bob-pass-123"),
                    is_active=True,
                    city="Mumbai",
                    diet="nonveg",
                    allergens=[],
                    budget=Decimal("800"),
                ),
                Restaurant(
                    id="RC01",
                    name="Test Spice House",
                    city="Bengaluru",
                    cuisine="South Indian",
                    description="Test",
                    lat=12.9,
                    lng=77.6,
                    rating=4.5,
                    open_hours="00:00-23:59",
                    is_open=True,
                    price_band=1,
                ),
            ]
        )

    persistence = AgentConversationPersistenceService(factory)

    def override_db():
        db = factory()
        try:
            yield db
        finally:
            db.close()

    test_app = FastAPI()
    test_app.include_router(auth_router_module.router)
    test_app.include_router(conversations_router_module.router)
    test_app.include_router(agent_router_module.router)

    test_app.dependency_overrides[auth_dependencies.get_db] = override_db
    test_app.dependency_overrides[auth_router_module.get_db] = override_db
    test_app.dependency_overrides[conversations_router_module.get_conversation_persistence] = (
        lambda: persistence
    )
    test_app.dependency_overrides[agent_router_module.get_conversation_persistence] = (
        lambda: persistence
    )
    test_app.dependency_overrides[agent_router_module.get_context_builder] = (
        lambda: ConversationContextBuilder(persistence)
    )

    seen_prompts: list[tuple[list[str], str]] = []

    async def fake_run_agent_turn(messages, _token, on_event=None):
        user_texts = [
            str(m.content) for m in messages if isinstance(m, HumanMessage)
        ]
        system_text = str(messages[0].content) if messages else ""
        seen_prompts.append((user_texts, system_text))
        latest_user = user_texts[-1] if user_texts else ""
        reply = f"Reply({len(user_texts)}): {latest_user}"
        if on_event is not None:
            await on_event({"type": "delta", "text": reply})
        ai_msg = AIMessage(
            content=reply,
            tool_calls=[],
        )
        return AgentRun(
            messages=[*messages, ai_msg],
            trace=build_agent_trace([], 0),
        )

    monkeypatch.setattr(agent_router_module, "run_agent_turn", fake_run_agent_turn)

    with TestClient(test_app) as client:
        yield {
            "client": client,
            "factory": factory,
            "persistence": persistence,
            "alice_token": create_access_token(1),
            "bob_token": create_access_token(2),
            "seen_prompts": seen_prompts,
        }

    engine.dispose()


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_unauthenticated_conversation_routes_return_401(conv_env):
    client = conv_env["client"]
    cid = str(uuid4())
    assert client.get("/api/conversations").status_code == 401
    assert client.post("/api/conversations").status_code == 401
    assert client.get(f"/api/conversations/{cid}").status_code == 401
    assert client.patch(f"/api/conversations/{cid}", json={"title": "x"}).status_code == 401
    assert client.delete(f"/api/conversations/{cid}").status_code == 401


def test_multiple_conversations_new_chat_preserves_old_and_reopens(conv_env):
    client = conv_env["client"]
    alice = _auth(conv_env["alice_token"])

    # Create first chat via agent turn (auto-created conversation).
    r1 = client.post(
        "/api/agent/chat",
        headers=alice,
        json={"message": "Find spicy South Indian food under 300"},
    )
    assert r1.status_code == 200
    cid_1 = r1.json()["conversation_id"]

    # Create second chat explicitly via POST /api/conversations (New Chat).
    r_new = client.post("/api/conversations", headers=alice)
    assert r_new.status_code == 201
    cid_2 = r_new.json()["id"]
    assert cid_2 != cid_1
    assert r_new.json()["title"] == "New chat"

    # Send a message in the second chat.
    r2 = client.post(
        "/api/agent/chat",
        headers=alice,
        json={"conversation_id": cid_2, "message": "Show open biryani places"},
    )
    assert r2.status_code == 200
    assert r2.json()["conversation_id"] == cid_2

    # Both chats exist, newest first, with titles derived from first user message.
    listing = client.get("/api/conversations", headers=alice)
    assert listing.status_code == 200
    body = listing.json()
    assert body["total"] == 2
    assert [c["id"] for c in body["conversations"]] == [cid_2, cid_1]
    assert body["conversations"][0]["title"] == "Show open biryani places"
    assert body["conversations"][1]["title"] == "Find spicy South Indian food under 300"

    # Pagination works.
    page1 = client.get("/api/conversations?limit=1&offset=0", headers=alice).json()
    page2 = client.get("/api/conversations?limit=1&offset=1", headers=alice).json()
    assert page1["total"] == 2 and len(page1["conversations"]) == 1
    assert page2["total"] == 2 and len(page2["conversations"]) == 1
    assert page1["conversations"][0]["id"] != page2["conversations"][0]["id"]

    # Reopening chat 1 returns only chat 1's messages.
    detail_1 = client.get(f"/api/conversations/{cid_1}", headers=alice)
    assert detail_1.status_code == 200
    msgs_1 = detail_1.json()["messages"]
    assert [m["role"] for m in msgs_1] == ["user", "assistant"]
    assert msgs_1[0]["text"] == "Find spicy South Indian food under 300"
    assert all("biryani" not in m["text"] for m in msgs_1)

    # Continuing chat 1 sends chat 1's saved history, never chat 2's.
    conv_env["seen_prompts"].clear()
    r1_follow = client.post(
        "/api/agent/chat",
        headers=alice,
        json={"conversation_id": cid_1, "message": "Make it extra spicy"},
    )
    assert r1_follow.status_code == 200
    assert r1_follow.json()["conversation_id"] == cid_1
    passed_users, _ = conv_env["seen_prompts"][-1]
    assert passed_users == [
        "Find spicy South Indian food under 300",
        "Make it extra spicy",
    ]
    assert all("biryani" not in text for text in passed_users)

    # Reopening chat 2 still contains only chat 2's messages.
    msgs_2 = client.get(f"/api/conversations/{cid_2}", headers=alice).json()["messages"]
    assert [m["text"] for m in msgs_2 if m["role"] == "user"] == [
        "Show open biryani places"
    ]


def test_logout_login_restores_conversations_and_hides_internal_tool_messages(conv_env):
    client = conv_env["client"]
    persistence = conv_env["persistence"]

    # First login session.
    login_1 = client.post(
        "/api/auth/login",
        json={"email": "alice@example.test", "password": "alice-pass-123"},
    )
    assert login_1.status_code == 200
    token_1 = login_1.json()["access_token"]

    cid = client.post(
        "/api/agent/chat",
        headers=_auth(token_1),
        json={"message": "Order paneer tikka"},
    ).json()["conversation_id"]

    # Add a turn containing internal tool_calls + ToolMessage to verify UI hides them.
    turn = persistence.start_turn(UUID(cid), 1, uuid4()).turn
    persistence.append_messages(
        UUID(cid),
        1,
        turn.id,
        [
            HumanMessage(content="Show menu"),
            AIMessage(
                content="",
                tool_calls=[{"name": "get_menu", "args": {"restaurant_id": "RC01"}, "id": "call_1"}],
            ),
            ToolMessage(content='{"dishes":[]}', name="get_menu", tool_call_id="call_1"),
            AIMessage(content="Here is the menu."),
        ],
    )
    persistence.complete_turn(UUID(cid), 1, turn.id)

    # Second login session (simulates logout + login with fresh token).
    login_2 = client.post(
        "/api/auth/login",
        json={"email": "alice@example.test", "password": "alice-pass-123"},
    )
    assert login_2.status_code == 200
    token_2 = login_2.json()["access_token"]

    listed = client.get("/api/conversations", headers=_auth(token_2)).json()
    assert listed["total"] == 1
    assert listed["conversations"][0]["id"] == cid

    detail = client.get(f"/api/conversations/{cid}", headers=_auth(token_2)).json()
    assert [(m["role"], m["text"]) for m in detail["messages"]] == [
        ("user", "Order paneer tikka"),
        ("assistant", "Reply(1): Order paneer tikka"),
        ("user", "Show menu"),
        ("assistant", "Here is the menu."),
    ]
    # Stable IDs across repeated fetches (no duplicate messages).
    detail_again = client.get(f"/api/conversations/{cid}", headers=_auth(token_2)).json()
    assert [m["id"] for m in detail["messages"]] == [m["id"] for m in detail_again["messages"]]


def test_cross_user_isolation_and_rejection(conv_env):
    client = conv_env["client"]
    alice = _auth(conv_env["alice_token"])
    bob = _auth(conv_env["bob_token"])

    cid = client.post(
        "/api/agent/chat",
        headers=alice,
        json={"message": "Alice private chat"},
    ).json()["conversation_id"]

    # Bob sees an empty conversation list and gets 404 on every endpoint for Alice's chat.
    assert client.get("/api/conversations", headers=bob).json()["total"] == 0
    assert client.get(f"/api/conversations/{cid}", headers=bob).status_code == 404
    assert (
        client.patch(f"/api/conversations/{cid}", headers=bob, json={"title": "Hacked"}).status_code
        == 404
    )
    assert client.delete(f"/api/conversations/{cid}", headers=bob).status_code == 404
    assert (
        client.post(
            "/api/agent/chat",
            headers=bob,
            json={"conversation_id": cid, "message": "Hijack"},
        ).status_code
        == 404
    )

    # Alice's conversation remains completely intact.
    alice_detail = client.get(f"/api/conversations/{cid}", headers=alice).json()
    assert alice_detail["title"] == "Alice private chat"
    assert [m["text"] for m in alice_detail["messages"] if m["role"] == "user"] == [
        "Alice private chat"
    ]


def test_rename_validation_and_delete_preserves_confirmations_and_blocks_running(conv_env):
    client = conv_env["client"]
    factory = conv_env["factory"]
    persistence = conv_env["persistence"]
    alice = _auth(conv_env["alice_token"])

    cid_keep = client.post(
        "/api/agent/chat", headers=alice, json={"message": "Keep me"}
    ).json()["conversation_id"]
    cid_del = client.post(
        "/api/agent/chat", headers=alice, json={"message": "Delete me later"}
    ).json()["conversation_id"]

    # Rename validation.
    assert (
        client.patch(f"/api/conversations/{cid_del}", headers=alice, json={"title": "   "}).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/conversations/{cid_del}", headers=alice, json={"title": "x" * 121}
        ).status_code
        == 422
    )

    renamed = client.patch(
        f"/api/conversations/{cid_del}",
        headers=alice,
        json={"title": "  Weekend   Tiffin  "},
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Weekend Tiffin"
    assert renamed.json()["custom_title"] == "Weekend Tiffin"

    # Attach an OrderConfirmation and confirm deletion leaves OrderConfirmation intact.
    with factory.begin() as db:
        conf = OrderConfirmation(
            confirmation_id=str(uuid4()),
            user_id=1,
            restaurant_id="RC01",
            subtotal=Decimal("200"),
            cart_fingerprint="a" * 64,
            created_at=datetime.now(timezone.utc),
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            invalidated=False,
            used=False,
        )
        db.add(conf)
        db.flush()
        conf_id = conf.id
    persistence.associate_pending_confirmation(UUID(cid_del), 1, conf_id)

    # Deleting while a turn is running returns 409.
    running_turn = persistence.start_turn(UUID(cid_del), 1, uuid4()).turn
    assert client.delete(f"/api/conversations/{cid_del}", headers=alice).status_code == 409
    persistence.complete_turn(UUID(cid_del), 1, running_turn.id)

    # Deleting idle conversation succeeds, cascades messages/turns, keeps conf & other chat.
    assert client.delete(f"/api/conversations/{cid_del}", headers=alice).status_code == 204
    assert client.get(f"/api/conversations/{cid_del}", headers=alice).status_code == 404
    assert client.get(f"/api/conversations/{cid_keep}", headers=alice).status_code == 200

    with factory() as db:
        assert db.get(OrderConfirmation, conf_id) is not None
        assert db.scalars(
            select(AgentMessage).where(AgentMessage.conversation_id == UUID(cid_del))
        ).all() == []
        assert db.scalars(
            select(AgentTurn).where(AgentTurn.conversation_id == UUID(cid_del))
        ).all() == []


def test_independent_summaries_across_conversations(conv_env):
    persistence = conv_env["persistence"]
    summaries_generated = []

    def fake_summarizer(prompt: str) -> str:
        tag = "DOSA_CHAT" if "dosa" in prompt.lower() else "BIRYANI_CHAT"
        summaries_generated.append(tag)
        return f"Summary for {tag}"

    builder = ConversationContextBuilder(
        persistence,
        summarizer=fake_summarizer,
        max_recent_turns=1,
        max_recent_messages=10,
        summary_threshold_messages=2,
        min_unsummarized_messages=2,
    )

    conv_a = persistence.create_conversation(1)
    conv_b = persistence.create_conversation(1)

    for conv, topic in ((conv_a, "dosa"), (conv_b, "biryani")):
        for idx in range(3):
            turn = persistence.start_turn(conv.id, 1, uuid4()).turn
            persistence.append_messages(
                conv.id,
                1,
                turn.id,
                [
                    HumanMessage(content=f"I like {topic} round {idx}"),
                    AIMessage(content=f"Noted {topic} round {idx}"),
                ],
            )
            persistence.complete_turn(conv.id, 1, turn.id)

    ctx_a = builder.build(conv_a.id, 1)
    ctx_b = builder.build(conv_b.id, 1)
    assert ctx_a.summary_text == "Summary for DOSA_CHAT"
    assert ctx_b.summary_text == "Summary for BIRYANI_CHAT"
    assert "biryani" not in ctx_a.as_langgraph_messages("SYS")[0].content.lower()
    assert "dosa" not in ctx_b.as_langgraph_messages("SYS")[0].content.lower()


def test_streaming_turns_across_conversations_never_mix_or_duplicate(conv_env):
    client = conv_env["client"]
    alice = _auth(conv_env["alice_token"])

    def stream_turn(message: str, cid: str | None = None) -> list[dict]:
        payload = {"message": message, "request_id": str(uuid4())}
        if cid is not None:
            payload["conversation_id"] = cid
        with client.stream("POST", "/api/agent/chat/stream", headers=alice, json=payload) as resp:
            assert resp.status_code == 200
            events = []
            for line in resp.iter_lines():
                if line.startswith("data: "):
                    events.append(json.loads(line.removeprefix("data: ")))
            return events

    events_a = stream_turn("Start chat A about idli")
    final_a = next(e for e in events_a if e["type"] == "final")
    cid_a = final_a["conversation_id"]

    events_b = stream_turn("Start chat B about pulao")
    final_b = next(e for e in events_b if e["type"] == "final")
    cid_b = final_b["conversation_id"]
    assert cid_a != cid_b

    # Continue chat A via stream.
    events_a2 = stream_turn("Add chutney to chat A", cid=cid_a)
    assert next(e for e in events_a2 if e["type"] == "final")["conversation_id"] == cid_a

    msgs_a = client.get(f"/api/conversations/{cid_a}", headers=alice).json()["messages"]
    msgs_b = client.get(f"/api/conversations/{cid_b}", headers=alice).json()["messages"]
    assert [m["text"] for m in msgs_a if m["role"] == "user"] == [
        "Start chat A about idli",
        "Add chutney to chat A",
    ]
    assert [m["text"] for m in msgs_b if m["role"] == "user"] == [
        "Start chat B about pulao",
    ]
    assert len(msgs_a) == 4
    assert len(msgs_b) == 2


def test_conversation_title_migration_upgrade_and_downgrade(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'conv-title-mig.sqlite3').as_posix()}"
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE agent_conversations ("
                "id CHAR(32) PRIMARY KEY, "
                "user_id INTEGER NOT NULL, "
                "created_at DATETIME NOT NULL, "
                "updated_at DATETIME NOT NULL, "
                "version INTEGER NOT NULL, "
                "summary_text TEXT, "
                "summary_through_sequence INTEGER NOT NULL, "
                "pending_order_confirmation_id INTEGER)"
            )
        )
        conn.execute(
            text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)")
        )
        conn.execute(
            text("INSERT INTO alembic_version (version_num) VALUES ('20261226_02')")
        )

    monkeypatch.setenv("DATABASE_URL", database_url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "head")

    cols = {col["name"]: col for col in inspect(engine).get_columns("agent_conversations")}
    assert "title" in cols
    assert cols["title"]["nullable"] is True

    command.downgrade(config, "20261226_02")
    cols_after = {col["name"] for col in inspect(engine).get_columns("agent_conversations")}
    assert "title" not in cols_after
    engine.dispose()
