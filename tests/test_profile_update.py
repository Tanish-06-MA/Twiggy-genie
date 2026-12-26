from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.agent.router import _system_prompt_for_user
from backend.app.auth.security import create_access_token
from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models import Dish, OrderConfirmation, Restaurant, User


@pytest.fixture
def profile_api(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "profile-update-test-secret-key-at-least-32-bytes")
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    with sessions() as db:
        db.add_all(
            [
                User(
                    id=1,
                    name="Alice Rao",
                    email="alice@example.com",
                    password_hash="unused",
                    is_active=True,
                    city="Bengaluru",
                    diet="veg",
                    allergens=["peanuts"],
                    budget=Decimal("500.00"),
                ),
                User(
                    id=2,
                    name="Bob Sen",
                    email="bob@example.com",
                    password_hash="unused",
                    is_active=True,
                    city="Mumbai",
                    diet="nonveg",
                    allergens=[],
                    budget=Decimal("800.00"),
                ),
                Restaurant(
                    id="R1",
                    name="Spice Tiffin",
                    city="Bengaluru",
                    cuisine="South Indian",
                    description="Open restaurant",
                    lat=12.9,
                    lng=77.6,
                    rating=4.5,
                    open_hours="00:00-23:59",
                    is_open=True,
                    price_band=2,
                ),
                Dish(
                    id="D_VEG_SAFE",
                    restaurant_id="R1",
                    name="Plain Dosa",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=1,
                    allergens=None,
                    price=300,
                    prep_minutes=15,
                    rating=4.5,
                ),
                Dish(
                    id="D_DAIRY",
                    restaurant_id="R1",
                    name="Paneer Butter Masala",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=2,
                    allergens="dairy",
                    price=250,
                    prep_minutes=15,
                    rating=4.4,
                ),
                Dish(
                    id="D_FEAST",
                    restaurant_id="R1",
                    name="Family Feast Platter",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=2,
                    allergens=None,
                    price=2200,
                    prep_minutes=20,
                    rating=4.6,
                ),
            ]
        )
        db.commit()

    def override_get_db():
        db = sessions()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        alice_token = create_access_token(1)
        bob_token = create_access_token(2)
        yield TestClient(app), sessions, alice_token, bob_token
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_get_me_includes_saved_budget(profile_api):
    client, _, alice_token, _ = profile_api
    response = client.get("/api/auth/me", headers={"Authorization": f"Bearer {alice_token}"})
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Alice Rao"
    assert body["email"] == "alice@example.com"
    assert body["city"] == "Bengaluru"
    assert body["diet"] == "veg"
    assert body["allergens"] == ["peanuts"]
    assert Decimal(str(body["budget"])) == Decimal("500.00")


def test_patch_me_updates_and_persists_all_editable_fields_without_touching_other_users(
    profile_api,
):
    client, sessions, alice_token, bob_token = profile_api
    headers = {"Authorization": f"Bearer {alice_token}"}

    updated = client.patch(
        "/api/auth/me",
        headers=headers,
        json={
            "name": "  Alice K Rao  ",
            "city": "  Chennai  ",
            "diet": "jain",
            "allergens": ["Dairy", "dairy", "  Sesame  "],
            "budget": 950.5,
        },
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["id"] == 1
    assert body["email"] == "alice@example.com"
    assert body["name"] == "Alice K Rao"
    assert body["city"] == "Chennai"
    assert body["diet"] == "jain"
    assert body["allergens"] == ["Dairy", "Sesame"]
    assert Decimal(str(body["budget"])) == Decimal("950.50")

    # Verify DB persistence and fresh GET /api/auth/me.
    with sessions() as db:
        alice = db.get(User, 1)
        bob = db.get(User, 2)
        assert alice.city == "Chennai"
        assert alice.diet == "jain"
        assert alice.allergens == ["Dairy", "Sesame"]
        assert alice.budget == Decimal("950.50")
        # Other user strictly unaffected.
        assert bob.name == "Bob Sen"
        assert bob.city == "Mumbai"
        assert bob.budget == Decimal("800.00")

        # Subsequent chat system prompt picks up updated city and diet immediately.
        prompt = _system_prompt_for_user(alice)
        assert '"Chennai"' in prompt
        assert '"jain"' in prompt

    me_after = client.get("/api/auth/me", headers=headers)
    assert me_after.status_code == 200
    assert Decimal(str(me_after.json()["budget"])) == Decimal("950.50")

    bob_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {bob_token}"})
    assert bob_me.status_code == 200
    assert bob_me.json()["city"] == "Mumbai"
    assert Decimal(str(bob_me.json()["budget"])) == Decimal("800.00")


def test_patch_me_partial_budget_update_preserves_other_fields(profile_api):
    client, _, alice_token, _ = profile_api
    response = client.patch(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {alice_token}"},
        json={"budget": 750},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "Alice Rao"
    assert body["city"] == "Bengaluru"
    assert body["diet"] == "veg"
    assert body["allergens"] == ["peanuts"]
    assert Decimal(str(body["budget"])) == Decimal("750.00")


def test_patch_me_requires_authentication(profile_api):
    client, _, _, _ = profile_api
    assert client.patch("/api/auth/me", json={"budget": 600}).status_code == 401
    assert (
        client.patch(
            "/api/auth/me",
            headers={"Authorization": "Bearer invalid-token"},
            json={"budget": 600},
        ).status_code
        == 401
    )


@pytest.mark.parametrize(
    "bad_payload",
    [
        {"email": "hacker@example.com"},
        {"id": 2},
        {"user_id": 2},
        {"is_active": False},
        {"password": "new-password-123"},
        {"budget": 0},
        {"budget": -100},
        {"budget": "not-a-number"},
        {"budget": 100.123},
        {"budget": None},
        {"name": "   "},
        {"name": None},
        {"city": ""},
        {"city": None},
        {"diet": "keto"},
        {"diet": None},
        {"allergens": ["  "]},
        {"allergens": None},
        {"allergens": ["x" * 41]},
    ],
)
def test_patch_me_rejects_immutable_unknown_and_invalid_fields(profile_api, bad_payload):
    client, _, alice_token, _ = profile_api
    response = client.patch(
        "/api/auth/me",
        headers={"Authorization": f"Bearer {alice_token}"},
        json=bad_payload,
    )
    assert response.status_code == 422


def test_updated_budget_and_allergens_are_enforced_without_bypassing_high_value_gate(
    profile_api,
):
    client, sessions, alice_token, _ = profile_api
    headers = {"Authorization": f"Bearer {alice_token}"}

    # 1. Add ₹300 safe veg item under default ₹500 budget -> succeeds.
    add_ok = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D_VEG_SAFE", "quantity": 1}
    )
    assert add_ok.status_code == 200

    # 2. Lower budget below existing cart subtotal -> preview MUST reject.
    lower = client.patch("/api/auth/me", headers=headers, json={"budget": 200})
    assert lower.status_code == 200
    preview_blocked = client.post("/api/orders/preview", headers=headers)
    assert preview_blocked.status_code == 422
    assert "budget" in preview_blocked.json()["detail"].casefold()

    # 3. Raise budget to ₹3000 and add ₹2200 item -> >₹2000 high-value gate STILL enforced!
    assert client.delete("/api/cart", headers=headers).status_code == 204
    raise_budget = client.patch("/api/auth/me", headers=headers, json={"budget": 3000})
    assert raise_budget.status_code == 200
    cart_resp = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D_FEAST", "quantity": 1}
    )
    assert cart_resp.status_code == 200
    assert Decimal(str(cart_resp.json()["budget"])) == Decimal("3000.00")

    preview = client.post("/api/orders/preview", headers=headers)
    assert preview.status_code == 200
    confirmation_id = preview.json()["confirmation_id"]
    assert preview.json()["requires_extra_confirmation"] is True

    # Direct placement without extra confirmation MUST fail.
    bypass = client.post("/api/orders", headers=headers, json={"confirmation_id": confirmation_id})
    assert bypass.status_code == 409

    # Explicit step-up then placement succeeds.
    step_up = client.post(
        "/api/orders/confirm-high-value",
        headers=headers,
        json={"confirmation_id": confirmation_id},
    )
    assert step_up.status_code == 200
    with sessions() as db:
        record = db.query(OrderConfirmation).filter_by(confirmation_id=confirmation_id).one()
        assert record.extra_confirmed is True
    placed = client.post("/api/orders", headers=headers, json={"confirmation_id": confirmation_id})
    assert placed.status_code == 201

    # 4. Adding dairy allergen immediately blocks dairy dish in menu and cart.
    add_allergen = client.patch("/api/auth/me", headers=headers, json={"allergens": ["dairy"]})
    assert add_allergen.status_code == 200
    menu = client.get("/api/restaurants/R1/menu", headers=headers)
    assert menu.status_code == 200
    assert "D_DAIRY" not in [d["id"] for d in menu.json()["dishes"]]
    blocked_dairy = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D_DAIRY", "quantity": 1}
    )
    assert blocked_dairy.status_code == 422
