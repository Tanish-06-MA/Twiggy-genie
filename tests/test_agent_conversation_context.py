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


def test_tool_heavy_turns_do_not_trigger_summary_below_conversational_threshold(context_setup):
    _, _, persistence, conversation = context_setup
    # 10 tool-heavy turns = 50 raw DB messages, but only 20 conversational messages.
    for idx in range(10):
        started = persistence.start_turn(conversation.id, 901, uuid4()).turn
        persistence.append_messages(
            conversation.id,
            901,
            started.id,
            [
                HumanMessage(content=f"Search turn {idx}"),
                AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "search_restaurants", "args": {}, "id": f"c-{idx}", "type": "tool_call"}
                    ],
                ),
                ToolMessage(content="results", tool_call_id=f"c-{idx}", name="search_restaurants"),
                AIMessage(content="", tool_calls=[]),
                AIMessage(content=f"Reply {idx}"),
            ],
        )
        persistence.complete_turn(conversation.id, 901, started.id)

    calls = []
    builder = ConversationContextBuilder(
        persistence,
        lambda prompt: calls.append(prompt) or "should not run",
    )
    context = builder.build(conversation.id, 901)

    assert len(persistence.get_messages(conversation.id, 901)) == 50
    assert calls == []
    assert context.summary_updated is False
    assert context.summary_error_code is None
    assert len(context.recent_turn_ids) == 8


def test_summary_batches_unsummarized_history_instead_of_running_every_turn(context_setup):
    _, _, persistence, conversation = context_setup
    # Build 17 simple turns (34 conversational messages > default 32).
    # Recent window keeps 8 turns (16 msgs), leaving 9 older turns (18 msgs >= 8 batch).
    for idx in range(17):
        _completed_turn(persistence, conversation.id, f"User {idx}", f"Assistant {idx}")

    calls = []

    def summarize(prompt):
        calls.append(prompt)
        return f"Summary #{len(calls)}"

    builder = ConversationContextBuilder(persistence, summarize)
    first_context = builder.build(conversation.id, 901)
    assert len(calls) == 1
    assert first_context.summary_updated is True
    assert first_context.summary_text == "Summary #1"

    # Adding 3 more turns pushes 3 turns (6 conversational msgs < 8) into prefix -> NO summary call.
    for idx in range(17, 20):
        _completed_turn(persistence, conversation.id, f"User {idx}", f"Assistant {idx}")
        ctx = builder.build(conversation.id, 901)
        assert len(calls) == 1
        assert ctx.summary_updated is False
        assert ctx.summary_text == "Summary #1"

    # 4th new turn reaches 8 new conversational msgs -> triggers batched summary #2.
    _completed_turn(persistence, conversation.id, "User 20", "Assistant 20")
    batched_context = builder.build(conversation.id, 901)
    assert len(calls) == 2
    assert batched_context.summary_updated is True
    assert batched_context.summary_text == "Summary #2"
    # Original history is never deleted.
    assert len(persistence.get_messages(conversation.id, 901)) == 42


def test_empty_or_tool_only_prefix_skips_summarizer_call(context_setup):
    _, _, persistence, conversation = context_setup
    started = persistence.start_turn(conversation.id, 901, uuid4()).turn
    persistence.append_messages(
        conversation.id,
        901,
        started.id,
        [
            AIMessage(
                content="",
                tool_calls=[{"name": "view_cart", "args": {}, "id": "only-tool", "type": "tool_call"}],
            ),
            ToolMessage(content="cart state", tool_call_id="only-tool", name="view_cart"),
        ],
    )
    persistence.complete_turn(conversation.id, 901, started.id)
    _completed_turn(persistence, conversation.id, "Latest message", "Latest reply")

    calls = []
    context = ConversationContextBuilder(
        persistence,
        lambda prompt: calls.append(prompt) or "unused",
        max_recent_turns=1,
        summary_threshold_messages=0,
    ).build(conversation.id, 901)

    assert calls == []
    assert context.summary_updated is False
    assert context.summary_error_code is None
    assert len(context.messages) == 2


def test_summary_failure_triggers_shared_cooldown_with_backoff_and_clears_on_success(context_setup):
    _, _, persistence, conversation = context_setup
    for idx in range(3):
        _completed_turn(persistence, conversation.id, f"Pref {idx}", f"Noted {idx}")

    now = [100.0]
    calls = []
    should_fail = [True]

    class FakeRateLimit(RuntimeError):
        response = type("Resp", (), {"headers": {"Retry-After": "180"}})()

    def summarize(prompt):
        calls.append(prompt)
        if should_fail[0]:
            raise FakeRateLimit("429")
        return "Recovered summary."

    def new_builder():
        # Fresh builder per request, matching FastAPI DI behavior.
        return ConversationContextBuilder(
            persistence,
            summarize,
            max_recent_turns=1,
            summary_threshold_messages=1,
            summary_failure_cooldown_seconds=120.0,
            summary_max_cooldown_seconds=900.0,
            clock=lambda: now[0],
        )

    # Initial failure triggers cooldown honoring Retry-After=180s (> base 120s).
    ctx1 = new_builder().build(conversation.id, 901)
    assert len(calls) == 1
    assert ctx1.summary_error_code == "SUMMARY_GENERATION_FAILED"
    assert ctx1.summary_updated is False
    assert len(ctx1.messages) == 2

    # Subsequent requests inside cooldown window skip the LLM entirely.
    now[0] = 200.0
    ctx2 = new_builder().build(conversation.id, 901)
    assert len(calls) == 1
    assert ctx2.summary_error_code == "SUMMARY_COOLDOWN_ACTIVE"
    assert ctx2.summary_updated is False
    assert len(ctx2.messages) == 2

    # After 180s elapses, retry runs; a second failure doubles cooldown to 240s.
    now[0] = 281.0
    ctx3 = new_builder().build(conversation.id, 901)
    assert len(calls) == 2
    assert ctx3.summary_error_code == "SUMMARY_GENERATION_FAILED"

    now[0] = 520.0  # 239s later -> still inside 240s backoff
    ctx4 = new_builder().build(conversation.id, 901)
    assert len(calls) == 2
    assert ctx4.summary_error_code == "SUMMARY_COOLDOWN_ACTIVE"

    # After backoff expires and summarizer recovers, summary succeeds and clears cooldown.
    should_fail[0] = False
    now[0] = 522.0
    ctx5 = new_builder().build(conversation.id, 901)
    assert len(calls) == 3
    assert ctx5.summary_updated is True
    assert ctx5.summary_text == "Recovered summary."
    assert ctx5.summary_error_code is None
    assert len(persistence.get_messages(conversation.id, 901)) == 6


def test_summary_uses_non_streaming_model_with_zero_retries(context_setup, monkeypatch):
    _, _, persistence, conversation = context_setup
    _completed_turn(persistence, conversation.id, "I like dosa.", "Noted.")
    _completed_turn(persistence, conversation.id, "Keep it mild.", "Got it.")
    captured = {}

    class FakeModel:
        streaming = True
        max_retries = 0

        def model_copy(self, *, update):
            copy = FakeModel()
            copy.streaming = update.get("streaming", self.streaming)
            copy.max_retries = self.max_retries
            return copy

        def invoke(self, messages):
            captured["streaming"] = self.streaming
            captured["max_retries"] = self.max_retries
            captured["messages"] = messages
            return AIMessage(content="User likes mild dosa.")

    monkeypatch.setattr("backend.app.agent.graph._configured_model", lambda: FakeModel())
    context = ConversationContextBuilder(
        persistence,
        max_recent_turns=1,
        summary_threshold_messages=1,
    ).build(conversation.id, 901)

    assert context.summary_updated is True
    assert context.summary_text == "User likes mild dosa."
    assert captured["streaming"] is False
    assert captured["max_retries"] == 0


def test_persistence_conflict_clears_cooldown_only_when_newer_summary_persisted(context_setup):
    from backend.app.services.agent_conversation_context import _SummaryFailureCooldownStore

    _, _, persistence, conversation = context_setup
    _completed_turn(persistence, conversation.id, "Pref 1", "Noted 1")
    _completed_turn(persistence, conversation.id, "Pref 2", "Noted 2")
    _completed_turn(persistence, conversation.id, "Latest", "Reply")

    store = _SummaryFailureCooldownStore()
    now = [100.0]

    # Seed one prior failure so consecutive_failures == 1 and backoff is active after expiry.
    store.record_failure(conversation.id, now[0], base_seconds=120.0, max_seconds=900.0)
    now[0] = 221.0  # Cooldown just expired, entry still holds failures=1.

    # Case A: Non-summary version bump (e.g. a new turn appended) causes PersistenceConflict
    # WITHOUT advancing summary_through_sequence -> must NOT clear cooldown/failure count.
    def unrelated_version_bump(_prompt):
        _completed_turn(persistence, conversation.id, "Concurrent msg", "Concurrent reply")
        return "Stale summary."

    ctx_non_summary = ConversationContextBuilder(
        persistence,
        unrelated_version_bump,
        max_recent_turns=1,
        summary_threshold_messages=1,
        clock=lambda: now[0],
        cooldown_store=store,
    ).build(conversation.id, 901)

    assert ctx_non_summary.summary_error_code == "SUMMARY_CONCURRENCY_CONFLICT"
    assert ctx_non_summary.summary_text is None
    assert ctx_non_summary.summary_through_sequence == 0
    # Failure counter was preserved: a subsequent failure doubles to 240s instead of resetting to 120s.
    next_delay = store.record_failure(
        conversation.id, now[0], base_seconds=120.0, max_seconds=900.0
    )
    assert next_delay == 240.0

    # Case B: Another writer actually persists a newer summary -> MUST clear cooldown.
    now[0] = 500.0

    def winning_summary_writer(_prompt):
        state = persistence.get_conversation(conversation.id, 901)
        persistence.update_summary(
            conversation.id, 901, "Winning persisted summary.", 2, state.version
        )
        return "Stale summary."

    ctx_winner = ConversationContextBuilder(
        persistence,
        winning_summary_writer,
        max_recent_turns=1,
        summary_threshold_messages=1,
        clock=lambda: now[0],
        cooldown_store=store,
    ).build(conversation.id, 901)

    assert ctx_winner.summary_error_code == "SUMMARY_CONCURRENCY_CONFLICT"
    assert ctx_winner.summary_text == "Winning persisted summary."
    assert ctx_winner.summary_through_sequence == 2
    assert store.is_cooling_down(conversation.id, now[0]) is False
    # Failure counter was reset: a fresh failure starts back at base 120s.
    reset_delay = store.record_failure(
        conversation.id, now[0], base_seconds=120.0, max_seconds=900.0
    )
    assert reset_delay == 120.0


def test_cooldown_store_is_bounded_and_thread_safe():
    import threading
    from backend.app.services.agent_conversation_context import _SummaryFailureCooldownStore

    store = _SummaryFailureCooldownStore(max_entries=16)
    ids = [uuid4() for _ in range(64)]

    def worker(chunk):
        for cid in chunk:
            store.record_failure(cid, 100.0, base_seconds=120.0, max_seconds=900.0)
            store.is_cooling_down(cid, 101.0)

    threads = [
        threading.Thread(target=worker, args=(ids[i::4],))
        for i in range(4)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(store._entries) <= 16


def _search_payload(count=20):
    return {
        "results": [
            {
                "id": f"R{idx:03d}",
                "name": f"Spice House {idx}",
                "city": "Bengaluru",
                "cuisine": "North Indian",
                "rating": 4.4,
                "is_open": idx % 2 == 0,
                "eligible_dish_count": 25,
                "lowest_eligible_dish_price": 120 + idx,
                "open_hours": "10:00-23:00",
            }
            for idx in range(1, count + 1)
        ],
        "page": 1,
        "page_size": count,
        "total": count,
    }


def _menu_payload(restaurant_id="R001", restaurant_name="Spice House 1", count=25):
    return {
        "restaurant_id": restaurant_id,
        "restaurant_name": restaurant_name,
        "city": "Bengaluru",
        "cuisine": "North Indian",
        "dishes": [
            {
                "id": f"D{idx:04d}",
                "name": f"Paneer Special Dish {idx}",
                "veg_type": "veg",
                "jain_friendly": idx % 2 == 0,
                "spice_level": (idx % 5) + 1,
                "allergens": "dairy;peanut" if idx % 3 == 0 else None,
                "price": 180 + idx * 5,
                "prep_minutes": 18,
                "rating": 4.5,
            }
            for idx in range(1, count + 1)
        ],
    }


def _append_single_tool_turn(
    persistence, conversation_id, user_text, tool_name, call_id, content, reply_text, status="success"
):
    started = persistence.start_turn(conversation_id, 901, uuid4()).turn
    persistence.append_messages(
        conversation_id,
        901,
        started.id,
        [
            HumanMessage(content=user_text),
            AIMessage(
                content="",
                tool_calls=[{"name": tool_name, "args": {}, "id": call_id, "type": "tool_call"}],
            ),
            ToolMessage(content=content, name=tool_name, tool_call_id=call_id, status=status),
            AIMessage(content=reply_text),
        ],
    )
    persistence.complete_turn(conversation_id, 901, started.id)
    return started


def test_compacts_old_search_and_menu_but_keeps_newest_turn_full_and_db_immutable(context_setup):
    import json

    _, _, persistence, conversation = context_setup
    raw_search = json.dumps(_search_payload(20), ensure_ascii=False)
    raw_menu = json.dumps(_menu_payload("R001", "Spice House 1", 25), ensure_ascii=False)
    newest_menu = json.dumps(_menu_payload("R002", "Spice House 2", 25), ensure_ascii=False)

    _append_single_tool_turn(
        persistence, conversation.id, "Find restaurants", "search_restaurants", "s-old", raw_search, "Found 20."
    )
    _append_single_tool_turn(
        persistence, conversation.id, "Show menu for R001", "get_menu", "m-old", raw_menu, "Menu shown."
    )
    _append_single_tool_turn(
        persistence, conversation.id, "Show menu for R002", "get_menu", "m-new", newest_menu, "Menu 2 shown."
    )

    context = ConversationContextBuilder(
        persistence,
        max_recent_turns=8,
        max_recent_messages=64,
        summary_threshold_messages=100,
    ).build(conversation.id, 901)

    tool_messages = {msg.tool_call_id: msg for msg in context.messages if isinstance(msg, ToolMessage)}
    # Pairing preserved exactly.
    ai_call_ids = {
        call["id"]
        for msg in context.messages
        if isinstance(msg, AIMessage)
        for call in msg.tool_calls
    }
    assert ai_call_ids == {"s-old", "m-old", "m-new"}
    assert set(tool_messages) == {"s-old", "m-old", "m-new"}

    # Old search compacted with id:name list and no stale availability/price/hours keys or values.
    old_search = json.loads(tool_messages["s-old"].content)
    assert tool_messages["s-old"].name == "search_restaurants"
    assert tool_messages["s-old"].status == "success"
    assert set(old_search.keys()) == {
        "compacted", "tool", "page", "page_size", "total", "returned_count", "restaurants", "note"
    }
    assert old_search["compacted"] is True
    assert old_search["page"] == 1
    assert old_search["page_size"] == 20
    assert old_search["total"] == 20
    assert old_search["returned_count"] == 20
    assert old_search["restaurants"][0] == "R001:Spice House 1"
    assert "is_open" not in old_search
    assert "open_hours" not in old_search
    assert "lowest_eligible_dish_price" not in old_search
    assert "10:00-23:00" not in tool_messages["s-old"].content

    # Old menu compacted with metadata only; omits dish IDs, prices, allergens, eligibility.
    old_menu = json.loads(tool_messages["m-old"].content)
    assert tool_messages["m-old"].name == "get_menu"
    assert tool_messages["m-old"].status == "success"
    assert set(old_menu.keys()) == {
        "compacted", "tool", "restaurant_id", "restaurant_name", "dish_count", "note"
    }
    assert old_menu["compacted"] is True
    assert old_menu["restaurant_id"] == "R001"
    assert old_menu["restaurant_name"] == "Spice House 1"
    assert old_menu["dish_count"] == 25
    assert "D0001" not in tool_messages["m-old"].content
    assert "dairy;peanut" not in tool_messages["m-old"].content
    assert "Paneer Special Dish" not in tool_messages["m-old"].content

    # Newest turn stays full.
    assert json.loads(tool_messages["m-new"].content) == json.loads(newest_menu)

    # Original persisted DB rows are completely unchanged.
    stored = {
        row.payload["data"]["tool_call_id"]: row.payload["data"]["content"]
        for row in persistence.get_messages(conversation.id, 901)
        if row.role == "tool"
    }
    assert stored["s-old"] == raw_search
    assert stored["m-old"] == raw_menu
    assert stored["m-new"] == newest_menu


def test_keep_full_tool_turns_zero_compacts_even_newest_turn(context_setup):
    import json

    _, _, persistence, conversation = context_setup
    raw_search = json.dumps(_search_payload(5), ensure_ascii=False)
    _append_single_tool_turn(
        persistence, conversation.id, "Find restaurants", "search_restaurants", "s-only", raw_search, "Found 5."
    )

    context = ConversationContextBuilder(
        persistence, keep_full_tool_turns=0, summary_threshold_messages=100
    ).build(conversation.id, 901)
    tool_msg = next(msg for msg in context.messages if isinstance(msg, ToolMessage))
    assert json.loads(tool_msg.content)["compacted"] is True


def test_protected_tools_errors_and_malformed_payloads_are_never_compacted(context_setup):
    import json

    _, _, persistence, conversation = context_setup
    protected_payloads = [
        ("view_cart", "p-1", json.dumps({"cart_id": 1, "items": [{"dish_id": "D1", "quantity": 1}], "subtotal": "180"})),
        ("add_to_cart", "p-2", json.dumps({"cart_id": 1, "items": [{"dish_id": "D1", "quantity": 2}], "subtotal": "360"})),
        ("update_cart_item", "p-3", json.dumps({"cart_id": 1, "items": [{"dish_id": "D1", "quantity": 3}], "subtotal": "540"})),
        ("replace_cart_item", "p-4", json.dumps({"cart_id": 1, "items": [{"dish_id": "D2", "quantity": 3}], "subtotal": "500"})),
        ("preview_order", "p-5", json.dumps({"restaurant": {"id": "R1", "name": "Cafe"}, "items": [], "subtotal": "500"})),
        ("track_order", "p-6", json.dumps({"order_id": 42, "status": "preparing", "subtotal": "500"})),
        ("cancel_order", "p-7", json.dumps({"order_id": 42, "status": "cancelled", "subtotal": "500"})),
    ]
    for tool_name, call_id, content in protected_payloads:
        _append_single_tool_turn(persistence, conversation.id, f"Run {tool_name}", tool_name, call_id, content, "Done.")

    # Error search and malformed JSON / unexpected schema must fail open.
    _append_single_tool_turn(
        persistence, conversation.id, "Bad search", "search_restaurants", "e-1",
        json.dumps({"results": [{"id": "R1", "name": "X", "is_open": True}]}), "Failed.", status="error",
    )
    _append_single_tool_turn(
        persistence, conversation.id, "Malformed", "search_restaurants", "bad-1",
        "{not valid json", "Weird payload.",
    )
    _append_single_tool_turn(
        persistence, conversation.id, "Unexpected shape", "get_menu", "bad-2",
        json.dumps({"unexpected": "value"}), "Weird menu.",
    )
    _completed_turn(persistence, conversation.id, "Final turn", "All set.")

    context = ConversationContextBuilder(
        persistence,
        max_recent_turns=16,
        max_recent_messages=80,
        keep_full_tool_turns=1,
        summary_threshold_messages=100,
    ).build(conversation.id, 901)

    tool_messages = {msg.tool_call_id: msg for msg in context.messages if isinstance(msg, ToolMessage)}
    for _, call_id, expected_content in protected_payloads:
        assert tool_messages[call_id].content == expected_content
    assert tool_messages["e-1"].status == "error"
    assert '"is_open": true' in tool_messages["e-1"].content
    assert tool_messages["bad-1"].content == "{not valid json"
    assert tool_messages["bad-2"].content == json.dumps({"unexpected": "value"})


def test_compacted_history_preserves_more_turns_within_18kb_payload_budget(context_setup):
    import json
    from backend.app.agent.state import MAX_AGENT_REQUEST_BYTES, fit_messages_to_payload_budget

    _, _, persistence, conversation = context_setup
    raw_search = json.dumps(_search_payload(20), ensure_ascii=False)
    raw_menu = json.dumps(_menu_payload("R001", "Spice House 1", 25), ensure_ascii=False)
    _append_single_tool_turn(
        persistence, conversation.id, "Search restaurants", "search_restaurants", "b-s1", raw_search, "Found 20."
    )
    _append_single_tool_turn(
        persistence, conversation.id, "Open menu for R001", "get_menu", "b-m1", raw_menu, "Loaded menu."
    )
    _completed_turn(persistence, conversation.id, "Remember I like mild food.", "Got it.")

    def payload_size(candidate):
        # Include fixed 7,545 B overhead (system prompt + profile + 9 tool schemas).
        return 7545 + sum(len(json.dumps(msg.model_dump(mode="json"), ensure_ascii=False).encode("utf-8")) for msg in candidate)

    uncompacted_ctx = ConversationContextBuilder(
        persistence, keep_full_tool_turns=8, summary_threshold_messages=100
    ).build(conversation.id, 901)
    compacted_ctx = ConversationContextBuilder(
        persistence, keep_full_tool_turns=1, summary_threshold_messages=100
    ).build(conversation.id, 901)

    uncompacted_msgs = [*uncompacted_ctx.as_langgraph_messages("rules"), HumanMessage(content="What did I say?")]
    compacted_msgs = [*compacted_ctx.as_langgraph_messages("rules"), HumanMessage(content="What did I say?")]

    _, uncompacted_budget = fit_messages_to_payload_budget(
        uncompacted_msgs, payload_size, max_bytes=MAX_AGENT_REQUEST_BYTES
    )
    kept_compacted, compacted_budget = fit_messages_to_payload_budget(
        compacted_msgs, payload_size, max_bytes=MAX_AGENT_REQUEST_BYTES
    )

    assert uncompacted_budget["dropped_turns"] > compacted_budget["dropped_turns"]
    assert compacted_budget["dropped_turns"] == 0
    assert compacted_budget["estimated_request_bytes"] <= MAX_AGENT_REQUEST_BYTES
    assert any(msg.content == "Search restaurants" for msg in kept_compacted)
    assert any(msg.content == "Open menu for R001" for msg in kept_compacted)
