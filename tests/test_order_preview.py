from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.auth.dependencies import get_current_user
from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models import Cart, Dish, OrderConfirmation, Restaurant, User
from backend.app.services.order_preview import ConfirmationError, validate_confirmation


@pytest.fixture
def order_api():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions() as db:
        user = User(
            id=1, name="One", email="one@example.com", password_hash="unused",
            is_active=True, city="Bengaluru", diet="nonveg", allergens=[], budget=Decimal("500"),
        )
        other_user = User(
            id=2, name="Two", email="two@example.com", password_hash="unused",
            is_active=True, city="Bengaluru", diet="nonveg", allergens=[], budget=Decimal("500"),
        )
        restaurant = Restaurant(
            id="R001", name="Preview Place", city="Bengaluru", cuisine="Test",
            description="do not expose", lat=12.9, lng=77.6, rating=4.0,
            open_hours="00:00-23:59", is_open=True, price_band=1,
        )
        dishes = [
            Dish(id="D001", restaurant_id="R001", name="Rice", veg_type="veg", jain_friendly=True,
                 spice_level=1, allergens="dairy", price=100, prep_minutes=10, rating=4.0),
            Dish(id="D002", restaurant_id="R001", name="Meat", veg_type="nonveg", jain_friendly=False,
                 spice_level=1, allergens="peanut", price=150, prep_minutes=10, rating=4.0),
        ]
        db.add_all([user, other_user, restaurant, *dishes])
        db.commit()

    active_user_id = 1

    def db_override():
        with sessions() as db:
            yield db

    def current_user_override():
        with sessions() as db:
            return db.get(User, active_user_id)

    app.dependency_overrides[get_db] = db_override
    app.dependency_overrides[get_current_user] = current_user_override
    client = TestClient(app)

    def set_user(user_id: int):
        nonlocal active_user_id
        active_user_id = user_id

    try:
        yield client, sessions, set_user
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def _add_item(client: TestClient, dish_id: str = "D001", quantity: int = 2):
    return client.post("/api/cart/items", json={"dish_id": dish_id, "quantity": quantity})


def test_valid_preview_returns_current_items_and_totals(order_api):
    client, _, _ = order_api
    assert _add_item(client).status_code == 200
    response = client.post("/api/orders/preview")
    assert response.status_code == 200
    body = response.json()
    assert body["confirmation_id"]
    assert body["restaurant"] == {"id": "R001", "name": "Preview Place"}
    assert body["items"][0]["dish_id"] == "D001"
    assert body["items"][0]["quantity"] == 2
    assert Decimal(body["items"][0]["line_total"]) == Decimal("200")
    assert Decimal(body["subtotal"]) == Decimal("200")
    assert "do not expose" not in response.text


def test_empty_cart_is_rejected(order_api):
    client, _, _ = order_api
    response = client.post("/api/orders/preview")
    assert response.status_code == 422
    assert "empty" in response.json()["detail"].lower()


@pytest.mark.parametrize("failure", ["budget", "diet", "allergen", "closed"])
def test_preview_rechecks_budget_and_guardrails(order_api, failure):
    client, sessions, _ = order_api
    if failure == "diet":
        _add_item(client, "D002", 1)
        with sessions() as db:
            db.get(User, 1).diet = "veg"
            db.commit()
    else:
        _add_item(client, "D001", 2)
        with sessions() as db:
            if failure == "budget":
                db.get(User, 1).budget = Decimal("100")
            elif failure == "allergen":
                db.get(User, 1).allergens = ["dairy"]
            elif failure == "closed":
                db.get(Restaurant, "R001").is_open = False
            db.commit()
    response = client.post("/api/orders/preview")
    assert response.status_code == 422
    expected = {
        "budget": "budget", "diet": "preference", "allergen": "allergen", "closed": "closed"
    }[failure]
    assert expected in response.json()["detail"].lower()


def test_confirmation_is_bound_to_user_and_cart(order_api):
    client, sessions, set_user = order_api
    _add_item(client)
    confirmation_id = client.post("/api/orders/preview").json()["confirmation_id"]
    with sessions() as db:
        confirmation = db.scalar(
            select(OrderConfirmation).where(OrderConfirmation.confirmation_id == confirmation_id)
        )
        assert confirmation.user_id == 1
        assert confirmation.cart_id == db.scalar(select(Cart.id).where(Cart.user_id == 1))
        with pytest.raises(ConfirmationError, match="does not belong"):
            validate_confirmation(db, db.get(User, 2), confirmation_id)
    set_user(2)
    assert client.post("/api/orders/preview").status_code == 422


def test_confirmation_expiration_is_enforced(order_api):
    client, sessions, _ = order_api
    _add_item(client)
    confirmation_id = client.post("/api/orders/preview").json()["confirmation_id"]
    with sessions() as db:
        confirmation = db.scalar(
            select(OrderConfirmation).where(OrderConfirmation.confirmation_id == confirmation_id)
        )
        confirmation.expires_at = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
        with pytest.raises(ConfirmationError, match="expired"):
            validate_confirmation(db, db.get(User, 1), confirmation_id)


def test_cart_mutation_invalidates_confirmation(order_api):
    client, sessions, _ = order_api
    _add_item(client)
    confirmation_id = client.post("/api/orders/preview").json()["confirmation_id"]
    assert _add_item(client, quantity=1).status_code == 200
    with sessions() as db:
        confirmation = db.scalar(
            select(OrderConfirmation).where(OrderConfirmation.confirmation_id == confirmation_id)
        )
        assert confirmation.invalidated is True
        with pytest.raises(ConfirmationError, match="invalidated"):
            validate_confirmation(db, db.get(User, 1), confirmation_id)


def test_previews_have_independent_confirmation_ids(order_api):
    client, sessions, _ = order_api
    _add_item(client)
    first = client.post("/api/orders/preview").json()
    second = client.post("/api/orders/preview").json()
    assert first["confirmation_id"] != second["confirmation_id"]
    with sessions() as db:
        assert validate_confirmation(db, db.get(User, 1), first["confirmation_id"])
        assert validate_confirmation(db, db.get(User, 1), second["confirmation_id"])


def test_preview_requires_authentication(order_api):
    client, _, _ = order_api
    app.dependency_overrides.pop(get_current_user)
    response = client.post("/api/orders/preview")
    assert response.status_code == 401
