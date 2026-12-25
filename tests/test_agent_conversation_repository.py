from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import Session, sessionmaker

from backend.app.database import Base
from backend.app.models import (
    AgentConversation,
    AgentMessage,
    AgentTurn,
    OrderConfirmation,
    Restaurant,
    User,
)
from backend.app.repositories.agent_conversations import (
    AgentConversationRepository,
    ConversationNotFound,
    PersistenceConflict,
    TurnStateConflict,
    UnsafeErrorCode,
)
from backend.app.services.agent_conversation_persistence import (
    AgentConversationPersistenceService,
)


@pytest.fixture
def persistence_setup(tmp_path):
    engine = create_engine(
        f"sqlite+pysqlite:///{(tmp_path / 'agent-persistence.sqlite3').as_posix()}",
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
                    id=801,
                    name="Persistence User One",
                    email="persistence-one@example.test",
                    password_hash="unused",
                    city="Bengaluru",
                    diet="veg",
                    allergens=[],
                    budget=Decimal("500"),
                ),
                User(
                    id=802,
                    name="Persistence User Two",
                    email="persistence-two@example.test",
                    password_hash="unused",
                    city="Bengaluru",
                    diet="veg",
                    allergens=[],
                    budget=Decimal("500"),
                ),
                Restaurant(
                    id="APR1",
                    name="Persistence Test Restaurant",
                    city="Bengaluru",
                    cuisine="South Indian",
                    description="Repository test",
                    lat=12.9,
                    lng=77.6,
                    rating=4.5,
                    open_hours="00:00-23:59",
                    is_open=True,
                    price_band=1,
                ),
            ]
        )
    service = AgentConversationPersistenceService(factory)
    yield engine, factory, service
    engine.dispose()


def _confirmation(db: Session, user_id: int = 801) -> OrderConfirmation:
    confirmation = OrderConfirmation(
        confirmation_id=f"test-confirmation-{uuid4()}",
        user_id=user_id,
        restaurant_id="APR1",
        subtotal=Decimal("100"),
        cart_fingerprint="b" * 64,
        created_at=datetime.now(timezone.utc),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        invalidated=False,
        used=False,
    )
    db.add(confirmation)
    db.flush()
    return confirmation


def test_create_and_load_conversation_enforces_ownership(persistence_setup):
    _, _, service = persistence_setup
    conversation = service.create_conversation(801)

    assert service.get_conversation(conversation.id, 801).user_id == 801
    with pytest.raises(ConversationNotFound):
        service.get_conversation(conversation.id, 802)


def test_messages_are_ordered_and_langchain_tool_calls_round_trip(persistence_setup):
    _, _, service = persistence_setup
    conversation = service.create_conversation(801)
    turn = service.start_turn(conversation.id, 801, uuid4()).turn
    messages = [
        HumanMessage(content="Find an open restaurant."),
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "search_restaurants",
                    "args": {"city": "Bengaluru"},
                    "id": "call_search_1",
                    "type": "tool_call",
                }
            ],
        ),
        ToolMessage(
            content='[{"id":"R1","name":"Test"}]',
            tool_call_id="call_search_1",
            name="search_restaurants",
        ),
        AIMessage(content="I found one restaurant."),
    ]

    saved = service.append_messages(conversation.id, 801, turn.id, messages)
    loaded = service.get_langchain_messages(conversation.id, 801)
    by_turn = service.get_messages_by_turn(conversation.id, 801, turn.id)

    assert [row.sequence for row in saved] == [1, 2, 3, 4]
    assert [row.sequence for row in service.get_messages(conversation.id, 801)] == [1, 2, 3, 4]
    assert [row.sequence for row in by_turn] == [1, 2, 3, 4]
    assert isinstance(loaded[1], AIMessage)
    assert loaded[1].tool_calls[0]["id"] == "call_search_1"
    assert loaded[1].tool_calls[0]["args"] == {"city": "Bengaluru"}
    assert isinstance(loaded[2], ToolMessage)
    assert loaded[2].tool_call_id == "call_search_1"
    assert loaded[2].name == "search_restaurants"


def test_concurrent_appends_allocate_unique_monotonic_sequences(persistence_setup):
    _, _, service = persistence_setup
    conversation = service.create_conversation(801)
    turn = service.start_turn(conversation.id, 801, uuid4()).turn

    def append(index: int):
        return service.append_messages(
            conversation.id, 801, turn.id, [HumanMessage(content=f"message {index}")]
        )[0].sequence

    with ThreadPoolExecutor(max_workers=8) as workers:
        returned_sequences = list(workers.map(append, range(24)))

    persisted = service.get_messages(conversation.id, 801)
    assert sorted(returned_sequences) == list(range(1, 25))
    assert [message.sequence for message in persisted] == list(range(1, 25))


def test_duplicate_idempotency_key_is_claimed_once_concurrently(persistence_setup):
    _, _, service = persistence_setup
    conversation = service.create_conversation(801)
    request_id = uuid4()

    with ThreadPoolExecutor(max_workers=8) as workers:
        results = list(
            workers.map(
                lambda _: service.start_turn(conversation.id, 801, request_id), range(12)
            )
        )

    assert sum(result.claimed for result in results) == 1
    assert len({result.turn.id for result in results}) == 1
    assert all(result.turn.status == "running" for result in results)


def test_turn_lifecycle_and_safe_error_codes(persistence_setup):
    _, _, service = persistence_setup
    conversation = service.create_conversation(801)
    completed = service.start_turn(conversation.id, 801, uuid4()).turn
    assert service.complete_turn(conversation.id, 801, completed.id).status == "completed"
    failed = service.start_turn(conversation.id, 801, uuid4()).turn
    failed_result = service.fail_turn(conversation.id, 801, failed.id, "PROVIDER_413")
    assert failed_result.status == "failed"
    assert failed_result.error_code == "PROVIDER_413"
    with pytest.raises(UnsafeErrorCode):
        service.fail_turn(conversation.id, 801, uuid4(), "secret token is abc")
    with pytest.raises(TurnStateConflict):
        service.complete_turn(conversation.id, 801, completed.id)


def test_summary_update_is_optimistic_and_advances_version(persistence_setup):
    _, _, service = persistence_setup
    conversation = service.create_conversation(801)
    turn = service.start_turn(conversation.id, 801, uuid4()).turn
    service.append_messages(conversation.id, 801, turn.id, [HumanMessage(content="Hello")])
    current = service.get_conversation(conversation.id, 801)

    updated = service.update_summary(
        conversation.id, 801, "User greeted Genie.", 1, current.version
    )
    assert updated.summary_text == "User greeted Genie."
    assert updated.summary_through_sequence == 1
    assert updated.version == current.version + 1
    with pytest.raises(PersistenceConflict):
        service.update_summary(conversation.id, 801, "stale", 1, current.version)


def test_repository_transaction_rollback_leaves_no_partial_turn_or_messages(persistence_setup):
    _, factory, service = persistence_setup
    conversation = service.create_conversation(801)
    request_id = uuid4()
    version_before = conversation.version

    with factory() as db:
        repository = AgentConversationRepository(db)
        with pytest.raises(RuntimeError, match="force rollback"):
            with db.begin():
                started = repository.start_turn(conversation.id, 801, request_id)
                repository.append_messages(
                    conversation.id,
                    801,
                    started.turn.id,
                    [HumanMessage(content="Must roll back")],
                )
                raise RuntimeError("force rollback")

    with factory() as db:
        assert db.scalar(
            select(AgentTurn.id).where(AgentTurn.client_request_id == request_id)
        ) is None
        assert db.scalar(
            select(func.count()).select_from(AgentMessage).where(
                AgentMessage.conversation_id == conversation.id
            )
        ) == 0
        assert db.get(AgentConversation, conversation.id).version == version_before


def test_confirmation_association_and_claim_are_atomic_and_do_not_consume_order_auth(persistence_setup):
    _, factory, service = persistence_setup
    conversation = service.create_conversation(801)
    with factory.begin() as db:
        confirmation = _confirmation(db)
        confirmation_id = confirmation.id
        public_confirmation_id = confirmation.confirmation_id

    associated = service.associate_pending_confirmation(conversation.id, 801, confirmation_id)
    assert associated.pending_order_confirmation_id == confirmation_id

    with ThreadPoolExecutor(max_workers=2) as workers:
        claims = list(
            workers.map(
                lambda _: service.claim_pending_confirmation(conversation.id, 801), range(2)
            )
        )

    successful = [claim for claim in claims if claim is not None]
    assert len(successful) == 1
    assert successful[0].order_confirmation_id == confirmation_id
    assert successful[0].confirmation_id == public_confirmation_id
    assert service.claim_pending_confirmation(conversation.id, 801) is None
    with factory() as db:
        stored = db.get(OrderConfirmation, confirmation_id)
        assert stored.used is False
        assert stored.invalidated is False
        assert service.get_conversation(conversation.id, 801).pending_order_confirmation_id is None


def test_confirmation_association_cannot_cross_user_ownership(persistence_setup):
    _, factory, service = persistence_setup
    conversation = service.create_conversation(802)
    with factory.begin() as db:
        confirmation = _confirmation(db, user_id=801)
        confirmation_id = confirmation.id

    with pytest.raises(ConversationNotFound):
        service.associate_pending_confirmation(conversation.id, 802, confirmation_id)
