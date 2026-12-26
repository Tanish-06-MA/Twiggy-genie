from __future__ import annotations

import importlib.util
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import (
    CheckConstraint,
    Column,
    DOUBLE_PRECISION,
    Float,
    ForeignKeyConstraint,
    MetaData,
    String,
    Numeric,
    UniqueConstraint,
    create_engine,
    event,
    inspect,
    select,
    text,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import dialect as postgresql_dialect
from sqlalchemy.orm import Session

from backend.app.database import Base
from backend.app.models import (
    AgentConversation,
    AgentMessage,
    AgentTurn,
    Cart,
    Dish,
    Order,
    OrderConfirmation,
    OrderItem,
    Restaurant,
    User,
)


def _load_baseline_revision():
    revision_path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / (
        "20261225_01_baseline_and_agent_conversations.py"
    )
    spec = importlib.util.spec_from_file_location("twiggy_baseline_review", revision_path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


class _PostgresInspectorFixture:
    """Inspector-shaped fixture based on PostgreSQL reflection result fields."""

    default_schema_name = "public"

    def __init__(self, table):
        self.table = table
        self.extra_indexes = []
        self.fk_options = {}
        self.reflected_types = {}

    def get_columns(self, _table_name):
        return [
            {
                "name": column.name,
                "type": self.reflected_types.get(column.name, column.type),
                "nullable": column.nullable,
            }
            for column in self.table.columns
        ]

    def get_pk_constraint(self, _table_name):
        return {
            "name": f"{self.table.name}_generated_pk",
            "constrained_columns": [column.name for column in self.table.primary_key.columns],
            "dialect_options": {},
        }

    def get_foreign_keys(self, _table_name):
        results = []
        for position, constraint in enumerate(self.table.foreign_key_constraints):
            options = {
                key: value
                for key, value in {
                    "ondelete": constraint.ondelete,
                    "onupdate": constraint.onupdate,
                    "deferrable": constraint.deferrable,
                    "initially": constraint.initially,
                    "match": constraint.match,
                }.items()
                if value is not None
            }
            options.update(self.fk_options.get(position, {}))
            results.append(
                {
                    "name": f"generated_fk_{position}",
                    "constrained_columns": [element.parent.name for element in constraint.elements],
                    "referred_schema": None,
                    "referred_table": constraint.elements[0].column.table.name,
                    "referred_columns": [element.column.name for element in constraint.elements],
                    "options": options,
                }
            )
        return results

    def get_unique_constraints(self, _table_name):
        results = []
        for position, constraint in enumerate(self.table.constraints):
            if isinstance(constraint, UniqueConstraint):
                results.append(
                    {
                        "name": f"generated_unique_{position}",
                        "column_names": [column.name for column in constraint.columns],
                        "dialect_options": {"postgresql_nulls_not_distinct": False},
                    }
                )
        return results

    def get_indexes(self, _table_name):
        results = [
            {
                "name": f"generated_index_{position}",
                "column_names": [expression.name for expression in index.expressions],
                "unique": bool(index.unique),
                "dialect_options": {},
            }
            for position, index in enumerate(self.table.indexes)
        ]
        return results + self.extra_indexes

    def get_check_constraints(self, _table_name):
        return [
            {"name": f"generated_check_{position}", "sqltext": str(constraint.sqltext)}
            for position, constraint in enumerate(self.table.constraints)
            if isinstance(constraint, CheckConstraint)
        ]


@pytest.fixture
def sqlite_engine(tmp_path):
    engine = create_engine(f"sqlite+pysqlite:///{(tmp_path / 'agent-models.sqlite3').as_posix()}")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(dbapi_connection, _connection_record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    try:
        yield engine
    finally:
        engine.dispose()


def _user(user_id: int = 701) -> User:
    return User(
        id=user_id,
        name="Conversation Test User",
        email=f"conversation-{user_id}@example.test",
        password_hash="not-used",
        is_active=True,
        city="Bengaluru",
        diet="veg",
        allergens=[],
        budget=Decimal("500"),
    )


def _conversation_graph(db: Session):
    user = _user()
    restaurant = Restaurant(
        id="ACR1",
        name="Agent Conversation Restaurant",
        city="Bengaluru",
        cuisine="South Indian",
        description="Test restaurant",
        lat=12.9,
        lng=77.6,
        rating=4.5,
        open_hours="00:00-23:59",
        is_open=True,
        price_band=1,
    )
    dish = Dish(
        id="ACD1",
        restaurant_id="ACR1",
        name="Test Idli",
        veg_type="veg",
        jain_friendly=True,
        spice_level=0,
        allergens=None,
        price=100,
        prep_minutes=10,
        rating=4.5,
    )
    cart = Cart(id=1701, user_id=user.id, restaurant_id=restaurant.id)
    confirmation = OrderConfirmation(
        id=2701,
        confirmation_id="11111111-1111-4111-8111-111111111111",
        user_id=user.id,
        cart_id=cart.id,
        restaurant_id=restaurant.id,
        subtotal=Decimal("100"),
        cart_fingerprint="a" * 64,
        created_at=datetime.now(timezone.utc),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        invalidated=False,
        used=False,
    )
    db.add_all([user, restaurant, dish, cart, confirmation])
    db.flush()
    conversation = AgentConversation(
        user=user,
        pending_order_confirmation=confirmation,
    )
    db.add(conversation)
    db.flush()
    turn = AgentTurn(
        conversation=conversation,
        client_request_id=uuid4(),
        status="running",
    )
    db.add(turn)
    db.flush()
    return user, restaurant, dish, cart, confirmation, conversation, turn


def test_agent_models_create_and_relationships_use_existing_confirmation_primary_key(sqlite_engine):
    with Session(sqlite_engine) as db:
        user, _, _, _, confirmation, conversation, turn = _conversation_graph(db)
        message = AgentMessage(
            conversation=conversation,
            turn=turn,
            sequence=1,
            role="assistant",
            payload={"type": "ai", "content": "Hello"},
        )
        db.add(message)
        db.commit()
        conversation_id = conversation.id
        confirmation_pk = confirmation.id

        loaded = db.scalar(select(AgentConversation).where(AgentConversation.id == conversation_id))
        assert loaded is not None
        assert loaded.user.id == user.id
        assert loaded in user.agent_conversations
        assert loaded.pending_order_confirmation.id == confirmation_pk
        assert loaded.turns[0].messages[0].payload["content"] == "Hello"
        assert loaded.messages[0].sequence == 1


def test_agent_message_sequence_is_unique_per_conversation(sqlite_engine):
    with Session(sqlite_engine) as db:
        _, _, _, _, _, conversation, turn = _conversation_graph(db)
        db.add_all([
            AgentMessage(conversation=conversation, turn=turn, sequence=1, role="user", payload={"content": "one"}),
            AgentMessage(conversation=conversation, turn=turn, sequence=1, role="assistant", payload={"content": "two"}),
        ])
        with pytest.raises(IntegrityError):
            db.commit()


def test_agent_turn_client_request_id_is_unique_per_conversation(sqlite_engine):
    with Session(sqlite_engine) as db:
        _, _, _, _, _, conversation, _ = _conversation_graph(db)
        request_id = uuid4()
        db.add_all([
            AgentTurn(conversation=conversation, client_request_id=request_id, status="running"),
            AgentTurn(conversation=conversation, client_request_id=request_id, status="running"),
        ])
        with pytest.raises(IntegrityError):
            db.commit()


def test_deleting_conversation_cascades_to_turns_and_messages(sqlite_engine):
    with Session(sqlite_engine) as db:
        _, _, _, _, _, conversation, turn = _conversation_graph(db)
        conversation_id = conversation.id
        turn_id = turn.id
        db.add(
            AgentMessage(
                conversation=conversation,
                turn=turn,
                sequence=1,
                role="tool",
                payload={"type": "tool", "tool_call_id": "call-1"},
            )
        )
        db.commit()
        db.delete(conversation)
        db.commit()

        assert db.get(AgentConversation, conversation_id) is None
        assert db.get(AgentTurn, turn_id) is None
        assert db.scalar(select(AgentMessage.id).where(AgentMessage.conversation_id == conversation_id)) is None


def test_baseline_migration_preserves_existing_commerce_tables_and_rows(tmp_path, monkeypatch):
    database_path = tmp_path / "existing-commerce.sqlite3"
    database_url = f"sqlite+pysqlite:///{database_path.as_posix()}"
    engine = create_engine(database_url)

    core_table_names = {
        "restaurants", "dishes", "users", "carts", "cart_items",
        "order_confirmations", "orders", "order_items",
    }
    existing_tables = [table for table in Base.metadata.sorted_tables if table.name in core_table_names]
    Base.metadata.create_all(engine, tables=existing_tables)
    with Session(engine) as db:
        user, restaurant, dish, cart, confirmation, _, _ = _conversation_graph_without_agent_rows(db)
        order = Order(
            id=3701,
            user_id=user.id,
            restaurant_id=restaurant.id,
            restaurant_name=restaurant.name,
            confirmation_record_id=confirmation.id,
            subtotal=Decimal("100"),
            status="placed",
            created_at=datetime.now(timezone.utc),
        )
        order.items.append(
            OrderItem(
                dish_id=dish.id,
                dish_name=dish.name,
                quantity=1,
                unit_price=Decimal("100"),
                line_total=Decimal("100"),
            )
        )
        db.add(order)
        db.commit()

    before = inspect(engine)
    core_columns_before = {
        table_name: [column["name"] for column in before.get_columns(table_name)]
        for table_name in sorted(core_table_names)
    }
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "head")

    after = inspect(engine)
    assert set(after.get_table_names()) >= core_table_names | {
        "agent_conversations", "agent_turns", "agent_messages", "alembic_version"
    }
    assert {
        table_name: [column["name"] for column in after.get_columns(table_name)]
        for table_name in sorted(core_table_names)
    } == core_columns_before
    with Session(engine) as db:
        assert db.get(User, 701).email == "conversation-701@example.test"
        assert db.get(OrderConfirmation, 2701).confirmation_id == "11111111-1111-4111-8111-111111111111"
        order = db.get(Order, 3701)
        assert order.status == "placed"
        assert order.confirmation.id == 2701
        assert order.items[0].dish_id == "ACD1"
    engine.dispose()


def _upgrade(database_url: str, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", database_url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "head")


def _version_rows(engine) -> list[str]:
    inspector = inspect(engine)
    if "alembic_version" not in inspector.get_table_names():
        return []
    with engine.connect() as connection:
        return list(connection.execute(text("SELECT version_num FROM alembic_version")).scalars())


def test_baseline_fresh_database_creates_all_application_tables(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'fresh.sqlite3').as_posix()}"
    _upgrade(database_url, monkeypatch)
    engine = create_engine(database_url)
    expected = set(Base.metadata.tables) | {"alembic_version"}
    assert set(inspect(engine).get_table_names()) >= expected
    assert _version_rows(engine) == ["20261226_04"]
    engine.dispose()


def test_baseline_rejects_partial_users_before_creating_any_tables(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'partial-users.sqlite3').as_posix()}"
    engine = create_engine(database_url)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE users (id INTEGER PRIMARY KEY)")

    with pytest.raises(RuntimeError, match="missing column 'name'"):
        _upgrade(database_url, monkeypatch)

    table_names = set(inspect(engine).get_table_names())
    assert table_names.isdisjoint(set(Base.metadata.tables) - {"users"})
    assert _version_rows(engine) == []
    engine.dispose()


def test_baseline_rejects_existing_table_missing_required_index(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'missing-index.sqlite3').as_posix()}"
    engine = create_engine(database_url)
    Base.metadata.create_all(engine, tables=[User.__table__])
    with engine.begin() as connection:
        connection.exec_driver_sql("DROP INDEX ix_users_email")

    with pytest.raises(RuntimeError, match="users.*missing unique constraint or index"):
        _upgrade(database_url, monkeypatch)

    assert set(inspect(engine).get_table_names()).isdisjoint(set(Base.metadata.tables) - {"users"})
    assert _version_rows(engine) == []
    engine.dispose()


def test_baseline_rejects_extra_unique_index_before_creating_missing_tables(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'extra-unique-index.sqlite3').as_posix()}"
    engine = create_engine(database_url)
    Base.metadata.create_all(engine, tables=[User.__table__])
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE UNIQUE INDEX ux_users_name_extra ON users (name)")

    with pytest.raises(RuntimeError, match="unexpected unique constraint or index"):
        _upgrade(database_url, monkeypatch)

    assert set(inspect(engine).get_table_names()).isdisjoint(set(Base.metadata.tables) - {"users"})
    assert _version_rows(engine) == []
    engine.dispose()


def test_baseline_rejects_extra_unique_constraint(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'extra-unique-constraint.sqlite3').as_posix()}"
    engine = create_engine(database_url)
    metadata = MetaData()
    user_table = User.__table__.to_metadata(metadata)
    user_table.append_constraint(UniqueConstraint(user_table.c.name, name="db_generated_uq_name"))
    metadata.create_all(engine)

    with pytest.raises(RuntimeError, match="unexpected unique constraint or index"):
        _upgrade(database_url, monkeypatch)

    assert set(inspect(engine).get_table_names()).isdisjoint(set(Base.metadata.tables) - {"users"})
    assert _version_rows(engine) == []
    engine.dispose()


def test_baseline_rejects_unexpected_foreign_key(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'extra-foreign-key.sqlite3').as_posix()}"
    engine = create_engine(database_url)
    metadata = MetaData()
    Restaurant.__table__.to_metadata(metadata)
    user_table = User.__table__.to_metadata(metadata)
    user_table.append_column(Column("restaurant_id", String(10), nullable=True))
    user_table.append_constraint(
        ForeignKeyConstraint(
            ["restaurant_id"], ["restaurants.id"], name="db_generated_fk_restaurant"
        )
    )
    metadata.create_all(engine)

    with pytest.raises(RuntimeError, match="unexpected foreign key"):
        _upgrade(database_url, monkeypatch)

    assert set(inspect(engine).get_table_names()).issubset(
        {"users", "restaurants", "alembic_version"}
    )
    assert _version_rows(engine) == []
    engine.dispose()


def test_baseline_rejects_unexpected_check_constraint(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'extra-check-constraint.sqlite3').as_posix()}"
    engine = create_engine(database_url)
    metadata = MetaData()
    user_table = User.__table__.to_metadata(metadata)
    user_table.append_constraint(CheckConstraint("length(name) > 3", name="db_generated_ck_name"))
    metadata.create_all(engine)

    with pytest.raises(RuntimeError, match="unexpected check constraint"):
        _upgrade(database_url, monkeypatch)

    assert set(inspect(engine).get_table_names()).isdisjoint(set(Base.metadata.tables) - {"users"})
    assert _version_rows(engine) == []
    engine.dispose()


def test_baseline_ignores_generated_constraint_and_index_names(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'renamed-schema-objects.sqlite3').as_posix()}"
    engine = create_engine(database_url)
    metadata = MetaData()
    for table in Base.metadata.sorted_tables:
        table.to_metadata(metadata)
    order_table = metadata.tables[Order.__tablename__]
    for constraint in order_table.constraints:
        if isinstance(constraint, UniqueConstraint):
            constraint.name = "different_database_generated_name"
    for index in order_table.indexes:
        index.name = "different_database_generated_index_name"
    metadata.create_all(engine)

    _upgrade(database_url, monkeypatch)

    assert _version_rows(engine) == ["20261226_04"]
    assert set(inspect(engine).get_table_names()) >= set(Base.metadata.tables)
    engine.dispose()


def test_postgresql_unique_constraint_nulls_not_distinct_is_compared():
    migration = _load_baseline_revision()
    inspector = _PostgresInspectorFixture(AgentConversation.__table__)
    reflected = inspector.get_unique_constraints("agent_conversations")[0]
    pg_options = {
        ("u", reflected["name"]): {
            "deferrable": False,
            "initially": None,
            "postgresql_nulls_not_distinct": True,
        }
    }

    issues = migration._validate_existing_table(
        AgentConversation.__table__, inspector, postgresql_dialect(), pg_options
    )

    assert any("unexpected unique constraint or index" in issue for issue in issues)


def test_postgresql_unique_index_nulls_not_distinct_is_compared():
    migration = _load_baseline_revision()
    inspector = _PostgresInspectorFixture(AgentConversation.__table__)
    inspector.extra_indexes.append(
        {
            "name": "generated_different_unique_index_name",
            "column_names": ["user_id"],
            "unique": True,
            "dialect_options": {"postgresql_nulls_not_distinct": True},
        }
    )

    issues = migration._validate_existing_table(
        AgentConversation.__table__, inspector, postgresql_dialect(), {}
    )

    assert any("unexpected unique constraint or index" in issue for issue in issues)


def test_postgresql_fk_deferrable_and_initial_timing_are_compared():
    migration = _load_baseline_revision()
    inspector = _PostgresInspectorFixture(AgentConversation.__table__)
    inspector.fk_options[0] = {"deferrable": True, "initially": "DEFERRED"}

    issues = migration._validate_existing_table(
        AgentConversation.__table__, inspector, postgresql_dialect(), {}
    )

    assert any("unexpected foreign key" in issue for issue in issues)
    deferred = migration._foreign_key_signature(
        ["user_id"], None, "users", ["id"],
        {"deferrable": True, "initially": "DEFERRED"}, "public", "postgresql",
    )
    immediate = migration._foreign_key_signature(
        ["user_id"], None, "users", ["id"],
        {"deferrable": True, "initially": "IMMEDIATE"}, "public", "postgresql",
    )
    assert deferred != immediate


def test_postgresql_unique_constraint_deferrability_is_compared():
    migration = _load_baseline_revision()
    inspector = _PostgresInspectorFixture(AgentConversation.__table__)
    reflected = inspector.get_unique_constraints("agent_conversations")[0]
    pg_options = {
        ("u", reflected["name"]): {
            "deferrable": True,
            "initially": "DEFERRED",
            "postgresql_nulls_not_distinct": False,
        }
    }

    issues = migration._validate_existing_table(
        AgentConversation.__table__, inspector, postgresql_dialect(), pg_options
    )

    assert any("unexpected unique constraint or index" in issue for issue in issues)


def test_postgresql_matching_definitions_ignore_generated_names():
    migration = _load_baseline_revision()
    inspector = _PostgresInspectorFixture(AgentConversation.__table__)
    reflected = inspector.get_unique_constraints("agent_conversations")[0]
    pg_options = {
        ("u", reflected["name"]): {
            "deferrable": False,
            "initially": None,
            "postgresql_nulls_not_distinct": False,
        }
    }

    assert migration._validate_existing_table(
        AgentConversation.__table__, inspector, postgresql_dialect(), pg_options
    ) == []


def test_postgresql_float_reflection_matches_double_precision():
    migration = _load_baseline_revision()
    inspector = _PostgresInspectorFixture(Restaurant.__table__)
    inspector.reflected_types.update(
        lat=DOUBLE_PRECISION(),
        lng=DOUBLE_PRECISION(),
        rating=DOUBLE_PRECISION(),
    )

    assert migration._validate_existing_table(
        Restaurant.__table__, inspector, postgresql_dialect(), {}
    ) == []

    dish_inspector = _PostgresInspectorFixture(Dish.__table__)
    dish_inspector.reflected_types["rating"] = DOUBLE_PRECISION()
    assert migration._validate_existing_table(
        Dish.__table__, dish_inspector, postgresql_dialect(), {}
    ) == []


def test_postgresql_float_normalization_keeps_explicit_precision_and_scale_strict():
    migration = _load_baseline_revision()
    dialect = postgresql_dialect()

    assert migration._type_signature(Float(), dialect) == migration._type_signature(
        DOUBLE_PRECISION(), dialect
    )
    assert migration._type_signature(Float(24), dialect) != migration._type_signature(
        DOUBLE_PRECISION(), dialect
    )
    assert migration._type_signature(Float(24), dialect) != migration._type_signature(
        Float(53), dialect
    )
    assert migration._type_signature(Numeric(10, 2), dialect) != migration._type_signature(
        Numeric(10, 3), dialect
    )


@pytest.mark.parametrize(
    ("server_version", "expect_native_nulls_column"),
    [((14, 9), False), ((15, 0), True)],
)
def test_postgresql_constraint_catalog_options_are_version_aware(
    server_version, expect_native_nulls_column
):
    migration = _load_baseline_revision()

    class Result:
        def mappings(self):
            return iter(
                [
                    {
                        "conname": "generated_unique_name",
                        "contype": "u",
                        "condeferrable": True,
                        "condeferred": True,
                        "nulls_not_distinct": expect_native_nulls_column,
                    }
                ]
            )

    class Bind:
        dialect = SimpleNamespace(name="postgresql", server_version_info=server_version)
        query = None

        def execute(self, query, _parameters):
            self.query = str(query)
            return Result()

    bind = Bind()
    details = migration._postgres_constraint_options(bind, "agent_conversations")

    assert details[("u", "generated_unique_name")] == {
        "deferrable": True,
        "initially": "DEFERRED",
        "postgresql_nulls_not_distinct": expect_native_nulls_column,
    }
    assert ("i.indnullsnotdistinct" in bind.query) is expect_native_nulls_column


def _conversation_graph_without_agent_rows(db: Session):
    """Seed only legacy commerce rows for the existing-schema migration test."""
    user = _user()
    restaurant = Restaurant(
        id="ACR1", name="Agent Conversation Restaurant", city="Bengaluru",
        cuisine="South Indian", description="Test restaurant", lat=12.9, lng=77.6,
        rating=4.5, open_hours="00:00-23:59", is_open=True, price_band=1,
    )
    dish = Dish(
        id="ACD1", restaurant_id=restaurant.id, name="Test Idli", veg_type="veg",
        jain_friendly=True, spice_level=0, allergens=None, price=100,
        prep_minutes=10, rating=4.5,
    )
    cart = Cart(id=1701, user_id=user.id, restaurant_id=restaurant.id)
    confirmation = OrderConfirmation(
        id=2701, confirmation_id="11111111-1111-4111-8111-111111111111",
        user_id=user.id, cart_id=cart.id, restaurant_id=restaurant.id,
        subtotal=Decimal("100"), cart_fingerprint="a" * 64,
        created_at=datetime.now(timezone.utc),
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        invalidated=False, used=False,
    )
    db.add_all([user, restaurant, dish, cart, confirmation])
    db.flush()
    return user, restaurant, dish, cart, confirmation, None, None


def test_high_value_confirmation_migration_upgrade_and_downgrade(tmp_path, monkeypatch):
    database_url = f"sqlite+pysqlite:///{(tmp_path / 'hv-migration.sqlite3').as_posix()}"
    engine = create_engine(database_url)
    # Create legacy order_confirmations without the two new columns and stamp 20261225_01.
    with engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE order_confirmations ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "confirmation_id VARCHAR(36) NOT NULL UNIQUE, "
            "user_id INTEGER NOT NULL, "
            "cart_id INTEGER, "
            "restaurant_id VARCHAR(10) NOT NULL, "
            "subtotal NUMERIC(10, 2) NOT NULL, "
            "cart_fingerprint VARCHAR(64) NOT NULL, "
            "created_at DATETIME NOT NULL, "
            "expires_at DATETIME NOT NULL, "
            "invalidated BOOLEAN NOT NULL, "
            "used BOOLEAN NOT NULL)"
        ))
        conn.execute(text(
            "INSERT INTO order_confirmations "
            "(confirmation_id, user_id, cart_id, restaurant_id, subtotal, cart_fingerprint, "
            "created_at, expires_at, invalidated, used) "
            "VALUES ('22222222-2222-4222-8222-222222222222', 1, 1, 'R1', 100, 'abc', "
            "'2026-12-26 00:00:00', '2026-12-26 00:05:00', 0, 0)"
        ))
        conn.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"))
        conn.execute(text("INSERT INTO alembic_version (version_num) VALUES ('20261225_01')"))

    monkeypatch.setenv("DATABASE_URL", database_url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "head")

    cols = {col["name"]: col for col in inspect(engine).get_columns("order_confirmations")}
    assert "requires_extra_confirmation" in cols
    assert "extra_confirmed" in cols
    assert cols["requires_extra_confirmation"]["nullable"] is False
    assert cols["extra_confirmed"]["nullable"] is False
    with engine.connect() as conn:
        row = conn.execute(text(
            "SELECT requires_extra_confirmation, extra_confirmed FROM order_confirmations"
        )).one()
        assert tuple(row) == (0, 0)

    command.downgrade(config, "20261225_01")
    cols_after = {col["name"] for col in inspect(engine).get_columns("order_confirmations")}
    assert "requires_extra_confirmation" not in cols_after
    assert "extra_confirmed" not in cols_after
    engine.dispose()
