from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.auth.dependencies import get_current_user
from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models import Cart, CartItem, Dish, Restaurant, User


@pytest.fixture
def cart_api():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(
        bind=engine, autoflush=False, autocommit=False, expire_on_commit=False
    )
    session = session_factory()
    user = User(
        id=1, name="Cart User", email="cart@example.com", password_hash="unused",
        is_active=True, city="Bengaluru", diet="nonveg", allergens=[], budget=Decimal("500"),
    )
    other_user = User(
        id=2, name="Other User", email="other@example.com", password_hash="unused",
        is_active=True, city="Bengaluru", diet="nonveg", allergens=[], budget=Decimal("500"),
    )
    restaurants = [
        Restaurant(
            id="R001", name="Open Place", city="Bengaluru", cuisine="Test",
            description="internal description", lat=12.9, lng=77.6, rating=4.0,
            open_hours="00:01-23:59", is_open=True, price_band=1,
        ),
        Restaurant(
            id="R002", name="Closed Place", city="Bengaluru", cuisine="Test",
            description="internal description", lat=12.9, lng=77.6, rating=4.0,
            open_hours="00:01-23:59", is_open=False, price_band=1,
        ),
        Restaurant(
            id="R003", name="Other Open Place", city="Bengaluru", cuisine="Test",
            description="internal description", lat=12.9, lng=77.6, rating=4.0,
            open_hours="00:01-23:59", is_open=True, price_band=1,
        ),
    ]
    dishes = [
        Dish(id="D001", restaurant_id="R001", name="Rice", veg_type="veg", jain_friendly=True,
             spice_level=1, allergens="dairy", price=100, prep_minutes=10, rating=4.0),
        Dish(id="D002", restaurant_id="R001", name="Peanut Rice", veg_type="veg", jain_friendly=True,
             spice_level=1, allergens="peanut", price=200, prep_minutes=10, rating=4.0),
        Dish(id="D003", restaurant_id="R001", name="Meat", veg_type="nonveg", jain_friendly=False,
             spice_level=1, allergens=None, price=150, prep_minutes=10, rating=4.0),
        Dish(id="D004", restaurant_id="R002", name="Closed Dish", veg_type="veg", jain_friendly=True,
             spice_level=1, allergens=None, price=100, prep_minutes=10, rating=4.0),
        Dish(id="D005", restaurant_id="R003", name="Other Dish", veg_type="veg", jain_friendly=True,
             spice_level=1, allergens=None, price=100, prep_minutes=10, rating=4.0),
    ]
    session.add_all([user, other_user, *restaurants, *dishes])
    session.commit()
    session.close()

    active_user = user

    def override_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_current_user] = lambda: active_user
    client = TestClient(app)

    def use_user(user_id: int):
        nonlocal active_user
        db = session_factory()
        active_user = db.get(User, user_id)
        db.close()

    try:
        yield client, use_user
    finally:
        app.dependency_overrides.clear()
        engine.dispose()


def test_empty_cart_and_full_cart_lifecycle(cart_api):
    client, _ = cart_api
    empty = client.get("/api/cart")
    assert empty.status_code == 200
    assert empty.json()["items"] == []
    assert empty.json()["subtotal"] == "0"

    added = client.post("/api/cart/items", json={"dish_id": "D001", "quantity": 2})
    assert added.status_code == 200
    assert Decimal(added.json()["subtotal"]) == Decimal("200")
    assert added.json()["restaurant"]["id"] == "R001"
    assert "internal description" not in added.text

    incremented = client.post("/api/cart/items", json={"dish_id": "D001", "quantity": 1})
    assert incremented.json()["items"][0]["quantity"] == 3
    assert Decimal(incremented.json()["subtotal"]) == Decimal("300")

    updated = client.patch("/api/cart/items/D001", json={"quantity": 4})
    assert updated.status_code == 200
    assert Decimal(updated.json()["subtotal"]) == Decimal("400")

    removed = client.delete("/api/cart/items/D001")
    assert removed.status_code == 200
    assert removed.json()["items"] == []

    client.post("/api/cart/items", json={"dish_id": "D001", "quantity": 1})
    cleared = client.delete("/api/cart")
    assert cleared.status_code == 204
    assert client.get("/api/cart").json()["cart_id"] is None


@pytest.mark.parametrize(
    ("payload", "status", "detail"),
    [
        ({"dish_id": "UNKNOWN", "quantity": 1}, 404, "Dish not found"),
        ({"dish_id": "D004", "quantity": 1}, 422, "closed restaurant"),
        ({"dish_id": "D003", "quantity": 1}, 422, "vegetarian preference"),
        ({"dish_id": "D002", "quantity": 1}, 422, "allergen"),
        ({"dish_id": "D001", "quantity": 0}, 422, ""),
        ({"dish_id": "D001", "quantity": 100}, 422, ""),
    ],
)
def test_rejects_invalid_or_ineligible_additions(cart_api, payload, status, detail):
    client, use_user = cart_api
    if payload.get("dish_id") == "D003":
        db = next(app.dependency_overrides[get_db]())
        db.get(User, 1).diet = "veg"
        db.commit()
        db.close()
    elif payload.get("dish_id") == "D002":
        db = next(app.dependency_overrides[get_db]())
        db.get(User, 1).allergens = ["peanuts"]
        db.commit()
        db.close()
    response = client.post("/api/cart/items", json=payload)
    assert response.status_code == status
    if detail:
        assert detail.lower() in response.json()["detail"].lower()


def test_rejects_other_restaurant_and_budget_excess(cart_api):
    client, _ = cart_api
    assert client.post("/api/cart/items", json={"dish_id": "D001", "quantity": 1}).status_code == 200
    response = client.post("/api/cart/items", json={"dish_id": "D005", "quantity": 1})
    assert response.status_code == 409
    assert "another restaurant" in response.json()["detail"].lower()
    assert client.get("/api/cart").json()["items"][0]["dish_id"] == "D001"

    db = next(app.dependency_overrides[get_db]())
    try:
        user = db.get(User, 1)
        user.budget = Decimal("150")
        db.commit()
    finally:
        db.close()
    over_budget = client.patch("/api/cart/items/D001", json={"quantity": 2})
    assert over_budget.status_code == 422
    assert "budget" in over_budget.json()["detail"].lower()


def test_users_cannot_see_or_mutate_each_others_cart(cart_api):
    client, use_user = cart_api
    assert client.post("/api/cart/items", json={"dish_id": "D001", "quantity": 1}).status_code == 200
    use_user(2)
    assert client.get("/api/cart").json()["items"] == []
    assert client.patch("/api/cart/items/D001", json={"quantity": 3}).status_code == 404
    assert client.delete("/api/cart/items/D001").status_code == 404
    assert client.delete("/api/cart").status_code == 204
    use_user(1)
    assert client.get("/api/cart").json()["items"][0]["dish_id"] == "D001"


def test_cart_endpoints_require_authentication(cart_api):
    client, _ = cart_api
    app.dependency_overrides.pop(get_current_user)
    response = client.get("/api/cart")
    assert response.status_code == 401


def test_exact_budget_boundary_allows_equal_and_rejects_plus_one(cart_api):
    client, _ = cart_api
    db = next(app.dependency_overrides[get_db]())
    try:
        user = db.get(User, 1)
        user.budget = Decimal("200")
        db.commit()
    finally:
        db.close()

    # D001 is price 100 -> qty 2 equals exact budget 200 (must succeed).
    exact = client.post("/api/cart/items", json={"dish_id": "D001", "quantity": 2})
    assert exact.status_code == 200
    assert Decimal(exact.json()["subtotal"]) == Decimal("200")

    # Lower budget by 1 -> subtotal 200 == budget + 1 (must fail on update).
    db = next(app.dependency_overrides[get_db]())
    try:
        user = db.get(User, 1)
        user.budget = Decimal("199")
        db.commit()
    finally:
        db.close()
    over_by_one = client.patch("/api/cart/items/D001", json={"quantity": 2})
    assert over_by_one.status_code == 422
    assert "budget" in over_by_one.json()["detail"].lower()


def test_cart_update_rejects_closed_restaurant_and_new_allergen(cart_api):
    client, _ = cart_api
    assert client.post("/api/cart/items", json={"dish_id": "D001", "quantity": 1}).status_code == 200

    # Restaurant closes after item was added.
    db = next(app.dependency_overrides[get_db]())
    try:
        db.get(Restaurant, "R001").is_open = False
        db.commit()
    finally:
        db.close()
    closed_update = client.patch("/api/cart/items/D001", json={"quantity": 2})
    assert closed_update.status_code == 422
    assert "closed" in closed_update.json()["detail"].lower()

    # Reopen restaurant and add D001's allergen ("dairy") to the user profile.
    db = next(app.dependency_overrides[get_db]())
    try:
        db.get(Restaurant, "R001").is_open = True
        db.get(User, 1).allergens = ["dairy"]
        db.commit()
    finally:
        db.close()
    allergen_update = client.patch("/api/cart/items/D001", json={"quantity": 2})
    assert allergen_update.status_code == 422
    assert "allergen" in allergen_update.json()["detail"].lower()
    assert client.get("/api/cart").json()["items"][0]["quantity"] == 1
