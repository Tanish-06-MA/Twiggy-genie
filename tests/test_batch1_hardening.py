from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.auth.security import create_access_token, hash_password
from backend.app.database import Base, get_db
from backend.app.main import app
from backend.app.models import Dish, OrderConfirmation, Restaurant, User
from backend.app.services.dietary_guardrails import (
    GuardrailViolation,
    validate_dish_for_user,
)
from backend.app.services.restaurant_catalog import eligible_dishes


@pytest.fixture
def batch1_api(monkeypatch):
    monkeypatch.setenv("JWT_SECRET_KEY", "batch1-hardening-secret-key-at-least-32-bytes")
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    with sessions() as db:
        db.add_all(
            [
                Restaurant(
                    id="R1",
                    name="Open Kitchen",
                    city="Bengaluru",
                    cuisine="South Indian",
                    description="Safe restaurant",
                    lat=12.9,
                    lng=77.6,
                    rating=4.5,
                    open_hours="00:00-23:59",
                    is_open=True,
                    price_band=2,
                ),
                Dish(
                    id="D_VEG_J",
                    restaurant_id="R1",
                    name="Jain Dal",
                    veg_type="veg",
                    jain_friendly=True,
                    spice_level=1,
                    allergens=None,
                    price=200,
                    prep_minutes=10,
                    rating=4.5,
                ),
                Dish(
                    id="D_VEG_NJ",
                    restaurant_id="R1",
                    name="Garlic Dal",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=2,
                    allergens=None,
                    price=200,
                    prep_minutes=10,
                    rating=4.4,
                ),
                # Synthetic inconsistent DB rows to verify P0-05 guardrail defense-in-depth.
                Dish(
                    id="D_BAD_NV",
                    restaurant_id="R1",
                    name="Mislabeled Chicken",
                    veg_type="nonveg",
                    jain_friendly=True,
                    spice_level=2,
                    allergens=None,
                    price=250,
                    prep_minutes=15,
                    rating=4.2,
                ),
                Dish(
                    id="D_BAD_EGG",
                    restaurant_id="R1",
                    name="Mislabeled Egg",
                    veg_type="egg",
                    jain_friendly=True,
                    spice_level=1,
                    allergens="egg",
                    price=180,
                    prep_minutes=12,
                    rating=4.1,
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
        yield TestClient(app), sessions
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
        engine.dispose()


def _create_user_and_token(sessions, *, email, diet="veg", allergens=None, city="Bengaluru", budget=500):
    with sessions() as db:
        user = User(
            name="Test User",
            email=email,
            password_hash=hash_password("password123"),
            is_active=True,
            city=city,
            diet=diet,
            allergens=list(allergens or []),
            budget=Decimal(str(budget)),
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user.id, create_access_token(user.id)


# --- P0-01: Strengthen signup validation ---


@pytest.mark.parametrize(
    "overrides",
    [
        {"diet": "keto"},
        {"diet": ""},
        {"diet": "VEG "},
        {"name": "   "},
        {"city": "   "},
        {"city": ""},
        {"allergens": ["   "]},
        {"allergens": ["peanuts", "  "]},
        {"allergens": ["a" * 41]},
        {"allergens": [f"alg{i}" for i in range(31)]},
    ],
)
def test_signup_rejects_invalid_diet_blank_text_and_bad_allergens(batch1_api, overrides):
    client, _ = batch1_api
    payload = {
        "name": "Alice",
        "email": "alice@example.com",
        "password": "password123",
        "city": "Bengaluru",
        "diet": "veg",
        "allergens": [],
        **overrides,
    }
    response = client.post("/api/auth/signup", json=payload)
    assert response.status_code == 422


def test_signup_trims_and_deduplicates_allergens(batch1_api):
    client, sessions = batch1_api
    response = client.post(
        "/api/auth/signup",
        json={
            "name": "  Alice Rao  ",
            "email": "  Alice.Rao@Example.COM ",
            "password": "password123",
            "city": "  Mumbai  ",
            "diet": "jain",
            "allergens": ["  Peanuts ", "peanuts", "Dairy", "DAIRY"],
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Alice Rao"
    assert body["email"] == "alice.rao@example.com"
    assert body["city"] == "Mumbai"
    assert body["diet"] == "jain"
    assert body["allergens"] == ["Peanuts", "Dairy"]

    with sessions() as db:
        stored = db.get(User, body["id"])
        assert stored.email == "alice.rao@example.com"
        assert stored.allergens == ["Peanuts", "Dairy"]


# --- P0-02: Normalize email addresses consistently ---


def test_signup_and_login_normalize_email_and_prevent_case_duplicates(batch1_api):
    client, sessions = batch1_api

    first = client.post(
        "/api/auth/signup",
        json={
            "name": "Alice",
            "email": "  Alice@Example.COM  ",
            "password": "password123",
            "city": "Bengaluru",
            "diet": "veg",
        },
    )
    assert first.status_code == 201
    assert first.json()["email"] == "alice@example.com"

    dup_lower = client.post(
        "/api/auth/signup",
        json={
            "name": "Alice Two",
            "email": "alice@example.com",
            "password": "password123",
            "city": "Pune",
            "diet": "nonveg",
        },
    )
    assert dup_lower.status_code == 409

    dup_mixed = client.post(
        "/api/auth/signup",
        json={
            "name": "Alice Three",
            "email": "  ALICE@example.com ",
            "password": "password123",
            "city": "Delhi",
            "diet": "jain",
        },
    )
    assert dup_mixed.status_code == 409

    login = client.post(
        "/api/auth/login",
        json={"email": "  ALICE@Example.Com  ", "password": "password123"},
    )
    assert login.status_code == 200
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {login.json()['access_token']}"})
    assert me.status_code == 200
    assert me.json()["id"] == first.json()["id"]

    # Legacy mixed-case row in DB must also block lowercase duplicate and allow login.
    _create_user_and_token(sessions, email="LegacyUser@Example.COM")
    legacy_dup = client.post(
        "/api/auth/signup",
        json={
            "name": "Duplicate",
            "email": "legacyuser@example.com",
            "password": "password123",
        },
    )
    assert legacy_dup.status_code == 409
    legacy_login = client.post(
        "/api/auth/login",
        json={"email": "  legacyuser@EXAMPLE.com ", "password": "password123"},
    )
    assert legacy_login.status_code == 200


# --- P0-05: Jain dietary guardrail rejects non-veg / egg even if jain_friendly=True ---


@pytest.mark.parametrize("bad_dish_id", ["D_BAD_NV", "D_BAD_EGG"])
def test_jain_guardrail_rejects_non_veg_or_egg_even_when_jain_friendly_true(
    batch1_api, bad_dish_id
):
    client, sessions = batch1_api
    _, token = _create_user_and_token(sessions, email="jain@example.com", diet="jain")
    headers = {"Authorization": f"Bearer {token}"}

    with sessions() as db:
        user = db.query(User).filter_by(email="jain@example.com").one()
        bad_dish = db.get(Dish, bad_dish_id)
        good_dish = db.get(Dish, "D_VEG_J")
        non_jain_veg = db.get(Dish, "D_VEG_NJ")

        with pytest.raises(GuardrailViolation) as exc_info:
            validate_dish_for_user(user, bad_dish)
        assert exc_info.value.code == "diet_mismatch"

        with pytest.raises(GuardrailViolation):
            validate_dish_for_user(user, non_jain_veg)

        validate_dish_for_user(user, good_dish)
        assert [d.id for d in eligible_dishes(user, [bad_dish, non_jain_veg, good_dish])] == ["D_VEG_J"]

    blocked = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": bad_dish_id, "quantity": 1}
    )
    assert blocked.status_code == 422

    allowed = client.post(
        "/api/cart/items", headers=headers, json={"dish_id": "D_VEG_J", "quantity": 1}
    )
    assert allowed.status_code == 200


# --- P0-09: Invalidate pending confirmations on order-relevant profile changes ---


@pytest.mark.parametrize(
    ("change_payload", "restore_payload"),
    [
        ({"diet": "nonveg"}, {"diet": "jain"}),
        ({"allergens": ["peanuts", "dairy"]}, {"allergens": ["peanuts"]}),
        ({"budget": 300}, {"budget": 500}),
        ({"city": "Mumbai"}, {"city": "Bengaluru"}),
    ],
)
def test_relevant_profile_change_invalidates_confirmation_even_after_restore(
    batch1_api, change_payload, restore_payload
):
    client, sessions = batch1_api
    _, token_a = _create_user_and_token(
        sessions, email="user-a@example.com", diet="jain", allergens=["peanuts"], city="Bengaluru", budget=500
    )
    _, token_b = _create_user_and_token(
        sessions, email="user-b@example.com", diet="jain", allergens=[], city="Bengaluru", budget=500
    )
    headers_a = {"Authorization": f"Bearer {token_a}"}
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # Both users create valid pending confirmations.
    assert client.post("/api/cart/items", headers=headers_a, json={"dish_id": "D_VEG_J", "quantity": 1}).status_code == 200
    conf_a = client.post("/api/orders/preview", headers=headers_a).json()["confirmation_id"]
    assert client.post("/api/cart/items", headers=headers_b, json={"dish_id": "D_VEG_J", "quantity": 1}).status_code == 200
    conf_b = client.post("/api/orders/preview", headers=headers_b).json()["confirmation_id"]

    # User A changes a relevant restriction, then restores the original value.
    assert client.patch("/api/auth/me", headers=headers_a, json=change_payload).status_code == 200
    assert client.patch("/api/auth/me", headers=headers_a, json=restore_payload).status_code == 200

    with sessions() as db:
        row_a = db.query(OrderConfirmation).filter_by(confirmation_id=conf_a).one()
        row_b = db.query(OrderConfirmation).filter_by(confirmation_id=conf_b).one()
        assert row_a.invalidated is True
        assert row_b.invalidated is False

    # Old confirmation MUST fail for User A despite restoring original profile values.
    rejected_a = client.post("/api/orders", headers=headers_a, json={"confirmation_id": conf_a})
    assert rejected_a.status_code == 409

    # User B's confirmation MUST remain isolated and usable.
    placed_b = client.post("/api/orders", headers=headers_b, json={"confirmation_id": conf_b})
    assert placed_b.status_code == 201


def test_name_change_and_noop_updates_do_not_invalidate_pending_confirmation(batch1_api):
    client, sessions = batch1_api
    _, token = _create_user_and_token(
        sessions, email="keep@example.com", diet="jain", allergens=["Peanuts"], city="Bengaluru", budget=500
    )
    headers = {"Authorization": f"Bearer {token}"}

    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D_VEG_J", "quantity": 1}).status_code == 200
    conf_id = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]

    # Unrelated name change + casing-only allergen / identical budget no-ops.
    assert client.patch("/api/auth/me", headers=headers, json={"name": "New Name"}).status_code == 200
    assert client.patch("/api/auth/me", headers=headers, json={"allergens": ["peanuts"]}).status_code == 200
    assert client.patch("/api/auth/me", headers=headers, json={"city": "  bengaluru "}).status_code == 200
    assert client.patch("/api/auth/me", headers=headers, json={"budget": 500}).status_code == 200

    with sessions() as db:
        row = db.query(OrderConfirmation).filter_by(confirmation_id=conf_id).one()
        assert row.invalidated is False

    placed = client.post("/api/orders", headers=headers, json={"confirmation_id": conf_id})
    assert placed.status_code == 201


def test_patch_me_refreshes_stale_identity_map_user_before_change_detection(batch1_api):
    from backend.app.auth.router import update_profile
    from backend.app.schemas.user import UserProfileUpdate
    from fastapi import HTTPException

    client, sessions = batch1_api
    user_id, token = _create_user_and_token(
        sessions, email="stale@example.com", diet="jain", allergens=[], city="Bengaluru", budget=500
    )
    headers = {"Authorization": f"Bearer {token}"}

    # Create a pending confirmation under the current profile.
    assert client.post("/api/cart/items", headers=headers, json={"dish_id": "D_VEG_J", "quantity": 1}).status_code == 200
    conf_id = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]

    # Session 1 loads User into its identity map with budget=500.
    db_one = sessions()
    try:
        stale_user = db_one.get(User, user_id)
        assert stale_user.budget == Decimal("500.00")

        # Concurrent session 2 commits budget=300 while session 1 still holds stale_user (budget=500).
        with sessions() as db_two:
            other = db_two.get(User, user_id)
            other.budget = Decimal("300.00")
            db_two.commit()

        # Without populate_existing=True, update_profile would compare cached 500 == 500
        # and miss invalidating the pending confirmation.
        updated = update_profile(
            UserProfileUpdate(budget=Decimal("500.00")),
            db=db_one,
            current_user=stale_user,
        )
        assert updated.budget == Decimal("500.00")

        with sessions() as db_check:
            conf = db_check.query(OrderConfirmation).filter_by(confirmation_id=conf_id).one()
            assert conf.invalidated is True

        # Concurrent deactivation committed after get_current_user must also be caught.
        with sessions() as db_two:
            other = db_two.get(User, user_id)
            other.is_active = False
            db_two.commit()

        with pytest.raises(HTTPException) as exc_info:
            update_profile(
                UserProfileUpdate(name="Should Fail"),
                db=db_one,
                current_user=updated,
            )
        assert exc_info.value.status_code == 401
    finally:
        db_one.close()
