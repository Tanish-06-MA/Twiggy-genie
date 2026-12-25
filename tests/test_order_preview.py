from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.auth.dependencies import get_current_user
from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models import Cart, CartItem, Dish, Order, OrderConfirmation, OrderItem, Restaurant, User
from backend.app.services.order_preview import ConfirmationError, validate_confirmation
from backend.app.services.order_tracking import advance_order_status, transition_order_status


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


def _preview_confirmation(client: TestClient) -> str:
    return client.post("/api/orders/preview").json()["confirmation_id"]


def _place_test_order(client: TestClient) -> int:
    assert _add_item(client).status_code == 200
    confirmation_id = _preview_confirmation(client)
    response = client.post("/api/orders", json={"confirmation_id": confirmation_id})
    assert response.status_code == 201
    return response.json()["order_id"]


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


def test_place_order_persists_snapshots_consumes_confirmation_and_clears_cart(order_api):
    client, sessions, _ = order_api
    assert _add_item(client).status_code == 200
    confirmation_id = _preview_confirmation(client)
    response = client.post("/api/orders", json={"confirmation_id": confirmation_id})
    assert response.status_code == 201
    body = response.json()
    assert body["order_id"] > 0
    assert body["restaurant"] == {"id": "R001", "name": "Preview Place"}
    assert body["items"][0]["dish_id"] == "D001"
    assert body["items"][0]["name"] == "Rice"
    assert body["items"][0]["quantity"] == 2
    assert Decimal(body["subtotal"]) == Decimal("200")
    assert body["status"] == "placed"
    with sessions() as db:
        order = db.get(Order, body["order_id"])
        item = db.scalar(select(OrderItem).where(OrderItem.order_id == order.id))
        confirmation = db.scalar(
            select(OrderConfirmation).where(OrderConfirmation.confirmation_id == confirmation_id)
        )
        assert order.restaurant_id == "R001"
        assert order.restaurant_name == "Preview Place"
        assert order.subtotal == Decimal("200")
        assert item.dish_id == "D001"
        assert item.dish_name == "Rice"
        assert item.unit_price == Decimal("100")
        assert item.line_total == Decimal("200")
        assert confirmation.used is True
        assert confirmation.cart_id is None
        assert db.scalar(select(Cart).where(Cart.user_id == 1)) is None


def test_place_order_requires_authentication(order_api):
    client, _, _ = order_api
    app.dependency_overrides.pop(get_current_user)
    response = client.post("/api/orders", json={"confirmation_id": "invalid"})
    assert response.status_code == 401


def test_place_order_rejects_invalid_confirmation(order_api):
    client, _, _ = order_api
    response = client.post("/api/orders", json={"confirmation_id": "00000000-0000-0000-0000-000000000000"})
    assert response.status_code == 409
    assert "invalid" in response.json()["detail"].lower()


def test_place_order_rejects_confirmation_for_another_user(order_api):
    client, _, set_user = order_api
    _add_item(client)
    confirmation_id = _preview_confirmation(client)
    set_user(2)
    response = client.post("/api/orders", json={"confirmation_id": confirmation_id})
    assert response.status_code == 409
    assert "does not belong" in response.json()["detail"].lower()


def test_place_order_rejects_expired_confirmation(order_api):
    client, sessions, _ = order_api
    _add_item(client)
    confirmation_id = _preview_confirmation(client)
    with sessions() as db:
        confirmation = db.scalar(
            select(OrderConfirmation).where(OrderConfirmation.confirmation_id == confirmation_id)
        )
        confirmation.expires_at = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    response = client.post("/api/orders", json={"confirmation_id": confirmation_id})
    assert response.status_code == 409
    assert "expired" in response.json()["detail"].lower()


def test_place_order_rejects_reused_confirmation(order_api):
    client, _, _ = order_api
    _add_item(client)
    confirmation_id = _preview_confirmation(client)
    assert client.post("/api/orders", json={"confirmation_id": confirmation_id}).status_code == 201
    response = client.post("/api/orders", json={"confirmation_id": confirmation_id})
    assert response.status_code == 409
    assert "already been used" in response.json()["detail"].lower()


def test_place_order_rejects_cart_changed_after_preview(order_api):
    client, _, _ = order_api
    _add_item(client)
    confirmation_id = _preview_confirmation(client)
    assert _add_item(client, quantity=1).status_code == 200
    response = client.post("/api/orders", json={"confirmation_id": confirmation_id})
    assert response.status_code == 409
    assert "invalidated" in response.json()["detail"].lower()


def test_place_order_rejects_empty_cart_without_consuming_confirmation(order_api):
    client, sessions, _ = order_api
    _add_item(client)
    confirmation_id = _preview_confirmation(client)
    with sessions() as db:
        db.query(CartItem).delete()
        db.commit()
    response = client.post("/api/orders", json={"confirmation_id": confirmation_id})
    assert response.status_code == 409
    assert "empty" in response.json()["detail"].lower()
    with sessions() as db:
        confirmation = db.scalar(
            select(OrderConfirmation).where(OrderConfirmation.confirmation_id == confirmation_id)
        )
        assert confirmation.used is False
        assert confirmation.invalidated is False
        assert db.scalar(select(Order).where(Order.confirmation_record_id == confirmation.id)) is None


@pytest.mark.parametrize("failure", ["closed", "diet", "allergen", "budget"])
def test_place_order_rechecks_current_restaurant_user_and_budget(order_api, failure):
    client, sessions, _ = order_api
    dish_id = "D002" if failure == "diet" else "D001"
    _add_item(client, dish_id, 1)
    confirmation_id = _preview_confirmation(client)
    with sessions() as db:
        if failure == "closed":
            db.get(Restaurant, "R001").is_open = False
        elif failure == "diet":
            db.get(User, 1).diet = "veg"
        elif failure == "allergen":
            db.get(User, 1).allergens = ["dairy"]
        elif failure == "budget":
            db.get(User, 1).budget = Decimal("50")
        db.commit()
    response = client.post("/api/orders", json={"confirmation_id": confirmation_id})
    assert response.status_code == 409
    expected = {
        "closed": "closed", "diet": "preference", "allergen": "allergen", "budget": "budget"
    }[failure]
    assert expected in response.json()["detail"].lower()
    with sessions() as db:
        confirmation = db.scalar(
            select(OrderConfirmation).where(OrderConfirmation.confirmation_id == confirmation_id)
        )
        assert confirmation.used is False
        assert db.scalar(select(Cart).where(Cart.user_id == 1)) is not None
        assert db.scalar(select(Order).where(Order.confirmation_record_id == confirmation.id)) is None


def test_failed_placement_leaves_confirmation_usable(order_api):
    client, sessions, _ = order_api
    _add_item(client)
    confirmation_id = _preview_confirmation(client)
    with sessions() as db:
        db.get(Restaurant, "R001").is_open = False
        db.commit()
    assert client.post("/api/orders", json={"confirmation_id": confirmation_id}).status_code == 409
    with sessions() as db:
        db.get(Restaurant, "R001").is_open = True
        db.commit()
        confirmation = validate_confirmation(db, db.get(User, 1), confirmation_id)
        assert confirmation.used is False
    assert client.post("/api/orders", json={"confirmation_id": confirmation_id}).status_code == 201


def test_track_own_order_returns_persisted_order_snapshot(order_api):
    client, _, _ = order_api
    order_id = _place_test_order(client)
    response = client.get(f"/api/orders/{order_id}")
    assert response.status_code == 200
    body = response.json()
    assert body["order_id"] == order_id
    assert body["restaurant"] == {"id": "R001", "name": "Preview Place"}
    assert body["items"][0]["dish_id"] == "D001"
    assert body["items"][0]["name"] == "Rice"
    assert body["items"][0]["quantity"] == 2
    assert Decimal(body["subtotal"]) == Decimal("200")
    assert body["status"] == "placed"
    assert body["created_at"]
    assert body["cancelled_at"] is None


def test_track_order_requires_authentication(order_api):
    client, _, _ = order_api
    order_id = _place_test_order(client)
    app.dependency_overrides.pop(get_current_user)
    assert client.get(f"/api/orders/{order_id}").status_code == 401


def test_track_unknown_order_returns_404(order_api):
    client, _, _ = order_api
    assert client.get("/api/orders/987654").status_code == 404


def test_another_user_cannot_track_or_cancel_order(order_api):
    client, _, set_user = order_api
    order_id = _place_test_order(client)
    set_user(2)
    assert client.get(f"/api/orders/{order_id}").status_code == 404
    assert client.post(f"/api/orders/{order_id}/cancel").status_code == 404


def test_cancel_own_order_sets_status_and_timestamp_without_restoring_cart(order_api):
    client, sessions, _ = order_api
    order_id = _place_test_order(client)
    response = client.post(f"/api/orders/{order_id}/cancel")
    assert response.status_code == 200
    assert response.json()["status"] == "cancelled"
    assert response.json()["cancelled_at"] is not None
    with sessions() as db:
        order = db.get(Order, order_id)
        assert order.status == "cancelled"
        assert order.cancelled_at is not None
        assert db.scalar(select(Cart).where(Cart.user_id == 1)) is None


@pytest.mark.parametrize("status", ["preparing", "out_for_delivery", "delivered"])
def test_cannot_cancel_order_after_preparation_starts(order_api, status):
    client, sessions, _ = order_api
    order_id = _place_test_order(client)
    with sessions() as db:
        db.get(Order, order_id).status = status
        db.commit()
    response = client.post(f"/api/orders/{order_id}/cancel")
    assert response.status_code == 409
    assert response.json()["detail"]
    with sessions() as db:
        assert db.get(Order, order_id).status == status
        assert db.get(Order, order_id).cancelled_at is None


def test_accepted_order_can_be_cancelled_and_repeated_cancel_is_rejected(order_api):
    client, sessions, _ = order_api
    order_id = _place_test_order(client)
    with sessions() as db:
        db.get(Order, order_id).status = "accepted"
        db.commit()
    cancelled = client.post(f"/api/orders/{order_id}/cancel")
    assert cancelled.status_code == 200
    timestamp = cancelled.json()["cancelled_at"]
    repeated = client.post(f"/api/orders/{order_id}/cancel")
    assert repeated.status_code == 409
    assert "already been cancelled" in repeated.json()["detail"].lower()
    with sessions() as db:
        order = db.get(Order, order_id)
        assert order.status == "cancelled"
        assert order.cancelled_at.replace(tzinfo=timezone.utc) == datetime.fromisoformat(timestamp)


def test_cancel_order_requires_authentication(order_api):
    client, _, _ = order_api
    order_id = _place_test_order(client)
    app.dependency_overrides.pop(get_current_user)
    assert client.post(f"/api/orders/{order_id}/cancel").status_code == 401


def test_order_simulator_progresses_through_all_lifecycle_states(order_api):
    client, sessions, _ = order_api
    order_id = _place_test_order(client)
    with sessions() as db:
        order = db.get(Order, order_id)
        start = order.created_at
        expected_statuses = ["accepted", "preparing", "out_for_delivery", "delivered"]
        for step, expected in enumerate(expected_statuses, start=1):
            changed = advance_order_status(
                order, now=start + timedelta(seconds=step * 10), step_seconds=10
            )
            assert changed is True
            assert order.status == expected
        assert advance_order_status(
            order, now=start + timedelta(seconds=100), step_seconds=10
        ) is False


def test_simulator_rejects_invalid_transition():
    order = Order(status="placed")
    with pytest.raises(ValueError, match="Invalid order status transition"):
        transition_order_status(order, "preparing")
    assert order.status == "placed"


@pytest.mark.parametrize("terminal_status", ["cancelled", "delivered"])
def test_simulator_does_not_advance_terminal_orders(order_api, terminal_status):
    client, sessions, _ = order_api
    order_id = _place_test_order(client)
    with sessions() as db:
        order = db.get(Order, order_id)
        order.status = terminal_status
        changed = advance_order_status(
            order, now=order.created_at + timedelta(days=1), step_seconds=1
        )
        assert changed is False
        assert order.status == terminal_status


def test_tracking_advances_and_persists_due_status(order_api):
    client, sessions, _ = order_api
    order_id = _place_test_order(client)
    with sessions() as db:
        order = db.get(Order, order_id)
        order.created_at = datetime.utcnow() - timedelta(seconds=61)
        db.commit()
    response = client.get(f"/api/orders/{order_id}")
    assert response.status_code == 200
    assert response.json()["status"] == "accepted"
    with sessions() as db:
        assert db.get(Order, order_id).status == "accepted"


@pytest.mark.parametrize(
    ("price", "expects_extra"),
    [(1999, False), (2000, False), (2001, True)],
)
def test_high_value_threshold_is_strictly_above_2000(order_api, price, expects_extra):
    client, sessions, _ = order_api
    with sessions() as db:
        db.get(User, 1).budget = Decimal("3000")
        db.add(
            Dish(
                id="DHV", restaurant_id="R001", name="Feast Platter", veg_type="veg",
                jain_friendly=True, spice_level=1, allergens=None, price=price,
                prep_minutes=20, rating=4.5,
            )
        )
        db.commit()

    assert _add_item(client, "DHV", 1).status_code == 200
    preview = client.post("/api/orders/preview").json()
    assert preview["requires_extra_confirmation"] is expects_extra
    confirmation_id = preview["confirmation_id"]

    if not expects_extra:
        # Low-value / exact 2000 cannot use step-up endpoint and places normally in 1 step.
        assert client.post(
            "/api/orders/confirm-high-value", json={"confirmation_id": confirmation_id}
        ).status_code == 409
        placed = client.post("/api/orders", json={"confirmation_id": confirmation_id})
        assert placed.status_code == 201
        assert Decimal(placed.json()["subtotal"]) == Decimal(price)
    else:
        # Direct placement without step-up confirmation is blocked.
        bypass = client.post("/api/orders", json={"confirmation_id": confirmation_id})
        assert bypass.status_code == 409
        assert "2,000" in bypass.json()["detail"]
        with sessions() as db:
            record = db.scalar(
                select(OrderConfirmation).where(
                    OrderConfirmation.confirmation_id == confirmation_id
                )
            )
            assert record.used is False
            assert record.extra_confirmed is False
            assert db.scalar(select(Cart).where(Cart.user_id == 1)) is not None


def test_high_value_step_up_enforces_ownership_expiry_mutation_and_replay(order_api):
    client, sessions, set_user = order_api
    with sessions() as db:
        db.get(User, 1).budget = Decimal("5000")
        db.add(
            Dish(
                id="DHV2", restaurant_id="R001", name="Party Box", veg_type="veg",
                jain_friendly=True, spice_level=1, allergens=None, price=2001,
                prep_minutes=25, rating=4.6,
            )
        )
        db.commit()

    assert _add_item(client, "DHV2", 1).status_code == 200
    confirmation_id = _preview_confirmation(client)

    # Wrong user cannot step-up confirm.
    set_user(2)
    wrong_user = client.post(
        "/api/orders/confirm-high-value", json={"confirmation_id": confirmation_id}
    )
    assert wrong_user.status_code == 409
    assert "does not belong" in wrong_user.json()["detail"].lower()

    # Owner completes step-up confirmation; repeating step-up fails.
    set_user(1)
    confirmed = client.post(
        "/api/orders/confirm-high-value", json={"confirmation_id": confirmation_id}
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["extra_confirmed"] is True
    repeated_confirm = client.post(
        "/api/orders/confirm-high-value", json={"confirmation_id": confirmation_id}
    )
    assert repeated_confirm.status_code == 409
    assert "already been completed" in repeated_confirm.json()["detail"].lower()

    # Expiry between step-up confirmation and placement blocks placement.
    with sessions() as db:
        record = db.scalar(
            select(OrderConfirmation).where(OrderConfirmation.confirmation_id == confirmation_id)
        )
        record.expires_at = datetime.utcnow() - timedelta(seconds=1)
        db.commit()
    expired_place = client.post("/api/orders", json={"confirmation_id": confirmation_id})
    assert expired_place.status_code == 409
    assert "expired" in expired_place.json()["detail"].lower()

    # Restore expiry, then mutate cart between step-up and placement -> invalidated.
    with sessions() as db:
        record = db.scalar(
            select(OrderConfirmation).where(OrderConfirmation.confirmation_id == confirmation_id)
        )
        record.expires_at = datetime.utcnow() + timedelta(minutes=5)
        db.commit()
    assert _add_item(client, "D001", 1).status_code == 200
    mutated_place = client.post("/api/orders", json={"confirmation_id": confirmation_id})
    assert mutated_place.status_code == 409
    assert "invalidated" in mutated_place.json()["detail"].lower()

    # Fresh high-value preview -> step-up -> place -> replay rejected.
    fresh_id = _preview_confirmation(client)
    assert client.post(
        "/api/orders/confirm-high-value", json={"confirmation_id": fresh_id}
    ).status_code == 200
    placed = client.post("/api/orders", json={"confirmation_id": fresh_id})
    assert placed.status_code == 201
    replay = client.post("/api/orders", json={"confirmation_id": fresh_id})
    assert replay.status_code == 409
    assert "already been used" in replay.json()["detail"].lower()
