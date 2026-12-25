from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from backend.app.database import Base
from backend.app.models import AgentMessage, OrderConfirmation, Restaurant, User
from backend.app.repositories.agent_conversations import PersistenceConflict
from backend.app.services.agent_conversation_context import (
    ConversationContextBuilder,
)
from backend.app.services.agent_conversation_persistence import (
    AgentConversationPersistenceService,
)


@pytest.fixture
def context_setup(tmp_path):
    engine = create_engine(
        f"sqlite+pysqlite:///{(tmp_path / 'agent-context.sqlite3').as_posix()}",
        connect_args={"timeout": 20},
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
                    id=901,
                    name="Context User",
                    email="context-user@example.test",
                    password_hash="unused",
                    city="Bengaluru",
                    diet="veg",
                    allergens=[],
                    budget=Decimal("500"),
                ),
                Restaurant(
                    id="CTX1",
                    name="Context Restaurant",
                    city="Bengaluru",
                    cuisine="South Indian",
                    description="Context test",
                    lat=12.9,
                    lng=77.6,
                    rating=4.4,
                    open_hours="00:00-23:59",
                    is_open=True,
                    price_band=1,
                ),
            ]
        )
    persistence = AgentConversationPersistenceService(factory)
    conversation = persistence.create_conversation(901)
    yield engine, factory, persistence, conversation
    engine.dispose()


def _completed_turn(persistence, conversation_id, user_text, assistant_text=None):
    started = persistence.start_turn(conversation_id, 901, uuid4())
    messages = [HumanMessage(content=user_text)]
    if assistant_text is not None:
        messages.append(AIMessage(content=assistant_text))
    persistence.append_messages(conversation_id, 901, started.turn.id, messages)
    persistence.complete_turn(conversation_id, 901, started.turn.id)
    return started.turn


def _tool_turn(persistence, conversation_id):
    started = persistence.start_turn(conversation_id, 901, uuid4())
    messages = [
        HumanMessage(content="Find restaurants."),
        AIMessage(
            content="",
            tool_calls=[
                {"name": "search_restaurants", "args": {"city": "Bengaluru"}, "id": "call-a", "type": "tool_call"},
                {"name": "get_menu", "args": {"restaurant_id": "R1"}, "id": "call-b", "type": "tool_call"},
            ],
        ),
        ToolMessage(content="search response", tool_call_id="call-a", name="search_restaurants"),
        ToolMessage(content="menu response", tool_call_id="call-b", name="get_menu"),
        AIMessage(content="I found the menu."),
    ]
    persistence.append_messages(conversation_id, 901, started.turn.id, messages)
    persistence.complete_turn(conversation_id, 901, started.turn.id)
    return started.turn, messages


def test_context_selects_newest_complete_turns_with_whole_turn_budget(context_setup):
    _, _, persistence, conversation = context_setup
    _completed_turn(persistence, conversation.id, "old one", "answer one")
    _completed_turn(persistence, conversation.id, "old two", "answer two")
    _completed_turn(persistence, conversation.id, "newest", "latest answer")
    builder = ConversationContextBuilder(
        persistence,
        summarizer=lambda _prompt: "unused",
        max_recent_turns=2,
        max_recent_messages=4,
        summary_threshold_messages=100,
    )

    context = builder.build(conversation.id, 901)

    assert [message.content for message in context.messages] == [
        "old two", "answer two", "newest", "latest answer"
    ]
    assert len(context.recent_turn_ids) == 2


def test_context_contains_summary_and_keeps_recent_turn_intact(context_setup):
    _, _, persistence, conversation = context_setup
    first = _completed_turn(persistence, conversation.id, "I prefer mild food.", "I will remember that.")
    second = _completed_turn(persistence, conversation.id, "Keep it vegetarian.", "Understood.")
    latest = _completed_turn(persistence, conversation.id, "Show me options.", "I can search now.")
    seen_prompts = []

    def summarize(prompt):
        seen_prompts.append(prompt)
        return "User prefers mild vegetarian choices."

    builder = ConversationContextBuilder(
        persistence,
        summarize,
        max_recent_turns=1,
        max_recent_messages=4,
        summary_threshold_messages=1,
    )
    context = builder.build(conversation.id, 901)

    assert context.summary_updated is True
    assert context.summary_text == "User prefers mild vegetarian choices."
    assert context.summary_through_sequence == 4
    assert context.recent_turn_ids == (latest.id,)
    assert [message.content for message in context.messages] == [
        "Show me options.", "I can search now."
    ]
    assert "I prefer mild food." in seen_prompts[0]
    assert "Keep it vegetarian." in seen_prompts[0]
    assert "Show me options." not in seen_prompts[0]
    assert first.id != second.id
    assert len(persistence.get_messages(conversation.id, 901)) == 6


def test_context_preserves_all_tool_calls_and_results_in_a_turn(context_setup):
    _, _, persistence, conversation = context_setup
    turn, original = _tool_turn(persistence, conversation.id)
    context = ConversationContextBuilder(
        persistence, max_recent_turns=1, max_recent_messages=10
    ).build(conversation.id, 901)

    assert context.recent_turn_ids == (turn.id,)
    tool_calls = [call for message in context.messages if isinstance(message, AIMessage) for call in message.tool_calls]
    tool_results = [message for message in context.messages if isinstance(message, ToolMessage)]
    assert {call["id"] for call in tool_calls} == {"call-a", "call-b"}
    assert {message.tool_call_id for message in tool_results} == {"call-a", "call-b"}
    assert [message.type for message in context.messages] == [message.type for message in original]
    assert len(context.as_langgraph_messages("system prompt")) == len(original) + 1


def test_context_excludes_running_failed_and_incomplete_tool_turns(context_setup):
    _, _, persistence, conversation = context_setup
    accepted = _completed_turn(persistence, conversation.id, "keep this", "done")
    failed = persistence.start_turn(conversation.id, 901, uuid4()).turn
    persistence.append_messages(conversation.id, 901, failed.id, [HumanMessage(content="failed turn")])
    persistence.fail_turn(conversation.id, 901, failed.id, "TEST_FAILURE")
    incomplete = persistence.start_turn(conversation.id, 901, uuid4()).turn
    persistence.append_messages(
        conversation.id,
        901,
        incomplete.id,
        [
            HumanMessage(content="missing tool result"),
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "search_restaurants", "args": {}, "id": "missing-result", "type": "tool_call"}
                ],
            ),
        ],
    )
    persistence.complete_turn(conversation.id, 901, incomplete.id)
    running = persistence.start_turn(conversation.id, 901, uuid4()).turn
    persistence.append_messages(conversation.id, 901, running.id, [HumanMessage(content="still running")])
    calls = []
    context = ConversationContextBuilder(
        persistence,
        lambda prompt: calls.append(prompt) or "summary",
        max_recent_turns=8,
        max_recent_messages=20,
        summary_threshold_messages=0,
    ).build(conversation.id, 901)

    assert context.recent_turn_ids == (accepted.id,)
    assert [message.content for message in context.messages] == ["keep this", "done"]
    assert calls == []
    assert context.summary_through_sequence == 0


def test_summary_generation_failure_keeps_previous_summary_and_original_messages(context_setup):
    _, factory, persistence, conversation = context_setup
    first = _completed_turn(persistence, conversation.id, "I like mild food.", "Noted.")
    state = persistence.get_conversation(conversation.id, 901)
    persisted = persistence.update_summary(
        conversation.id, 901, "Previous summary.", 2, state.version
    )
    _completed_turn(persistence, conversation.id, "Keep it vegetarian.", "Understood.")
    _completed_turn(persistence, conversation.id, "Latest question", "Latest answer")

    def fail(_prompt):
        raise RuntimeError("provider payload contains secret-looking details")

    context = ConversationContextBuilder(
        persistence, fail, max_recent_turns=1, max_recent_messages=4, summary_threshold_messages=1
    ).build(conversation.id, 901)

    assert context.summary_error_code == "SUMMARY_GENERATION_FAILED"
    assert context.summary_updated is False
    assert context.summary_text == "Previous summary."
    assert context.summary_through_sequence == 2
    with factory() as db:
        assert db.scalar(
            select(AgentMessage.id).where(
                AgentMessage.conversation_id == conversation.id,
                AgentMessage.sequence == 1,
            )
        ) is not None
        assert len(persistence.get_messages(conversation.id, 901)) == 6
    assert persisted.summary_through_sequence == 2
    assert first.id is not None


def test_summary_optimistic_conflict_uses_winning_persisted_summary(context_setup):
    _, _, persistence, conversation = context_setup
    _completed_turn(persistence, conversation.id, "First preference", "Acknowledged.")
    _completed_turn(persistence, conversation.id, "Second preference", "Acknowledged too.")
    _completed_turn(persistence, conversation.id, "Recent message", "Recent answer")

    def concurrent_writer(_prompt):
        state = persistence.get_conversation(conversation.id, 901)
        persistence.update_summary(
            conversation.id, 901, "Winner from another builder.", 2, state.version
        )
        return "Stale generated summary."

    context = ConversationContextBuilder(
        persistence,
        concurrent_writer,
        max_recent_turns=1,
        max_recent_messages=4,
        summary_threshold_messages=1,
    ).build(conversation.id, 901)

    assert context.summary_error_code == "SUMMARY_CONCURRENCY_CONFLICT"
    assert context.summary_updated is False
    assert context.summary_text == "Winner from another builder."
    assert context.summary_through_sequence == 2
    assert len(persistence.get_messages(conversation.id, 901)) == 6


def test_summary_is_not_authoritative_commerce_state(context_setup):
    _, _, persistence, conversation = context_setup
    _completed_turn(persistence, conversation.id, "Hello", "Hi")
    state = persistence.get_conversation(conversation.id, 901)
    persistence.update_summary(
        conversation.id,
        901,
        "Old note: cart had two items and order was pending.",
        2,
        state.version,
    )

    context = ConversationContextBuilder(
        persistence,
        max_recent_turns=1,
        max_recent_messages=4,
        summary_threshold_messages=100,
    ).build(conversation.id, 901)

    assert context.summary_is_authoritative_commerce_state is False
    assert "not authoritative for current cart" in context.as_langgraph_messages("agent rules")[0].content
    assert [message.content for message in context.messages] == ["Hello", "Hi"]


def test_summary_source_redacts_credentials_and_omits_tool_payloads(context_setup):
    _, _, persistence, conversation = context_setup
    started = persistence.start_turn(conversation.id, 901, uuid4()).turn
    persistence.append_messages(
        conversation.id,
        901,
        started.id,
        [
            HumanMessage(content="My password is supersecret and token: abc123; I prefer Jain food."),
            AIMessage(
                content="",
                tool_calls=[
                    {"name": "secret_tool", "args": {"api_key": "gsk_superlongsecretkey"}, "id": "secret-call", "type": "tool_call"}
                ],
            ),
            ToolMessage(
                content="Authorization header: Bearer abc.def.ghi",
                tool_call_id="secret-call",
                name="secret_tool",
            ),
        ],
    )
    persistence.complete_turn(conversation.id, 901, started.id)
    captured = []
    builder = ConversationContextBuilder(
        persistence,
        lambda prompt: captured.append(prompt) or "User prefers Jain food.",
        max_recent_turns=0,
        max_recent_messages=0,
        summary_threshold_messages=0,
    )

    context = builder.build(conversation.id, 901)

    assert context.summary_updated is True
    assert "supersecret" not in captured[0]
    assert "abc123" not in captured[0]
    assert "gsk_superlongsecretkey" not in captured[0]
    assert "Authorization header" not in captured[0]
    assert "I prefer Jain food." in captured[0]
