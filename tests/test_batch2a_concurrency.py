from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.database import Base
from backend.app.models import Dish, Restaurant, User
from backend.app.services.cart_service import (
    CartError,
    add_item,
    authoritative_user_for_update,
    get_cart,
    validated_cart_snapshot,
)
from backend.app.services.order_preview import (
    ConfirmationError,
    create_order_preview,
    validated_confirmation_snapshot,
)


@pytest.fixture
def concurrency_sessions():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions() as db:
        db.add(
            User(
                id=1,
                name="Alice",
                email="alice@example.com",
                password_hash="unused",
                is_active=True,
                city="Bengaluru",
                diet="veg",
                allergens=[],
                budget=Decimal("500.00"),
            )
        )
        db.add(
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
            )
        )
        db.add(
            Dish(
                id="D1",
                restaurant_id="R1",
                name="Plain Dosa",
                veg_type="veg",
                jain_friendly=True,
                spice_level=1,
                allergens=None,
                price=200,
                prep_minutes=10,
                rating=4.5,
            )
        )
        db.commit()
    try:
        yield sessions
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_authoritative_user_for_update_refreshes_stale_active_status_and_budget(
    concurrency_sessions,
):
    sessions = concurrency_sessions
    with sessions() as db_setup:
        user = db_setup.get(User, 1)
        add_item(db_setup, user, "D1", 1)

    db_one = sessions()
    try:
        stale_user = db_one.get(User, 1)
        assert stale_user.is_active is True
        assert stale_user.budget == Decimal("500.00")

        # Concurrent session lowers budget below the ₹200 cart subtotal.
        with sessions() as db_two:
            other = db_two.get(User, 1)
            other.budget = Decimal("100.00")
            db_two.commit()

        refreshed = authoritative_user_for_update(db_one, stale_user)
        assert refreshed.budget == Decimal("100.00")
        with pytest.raises(CartError) as budget_exc:
            validated_cart_snapshot(db_one, stale_user)
        assert budget_exc.value.status_code == 422
        assert "budget" in budget_exc.value.detail.casefold()

        # Concurrent session deactivates user while db_one still had is_active=True cached earlier.
        with sessions() as db_two:
            other = db_two.get(User, 1)
            other.is_active = False
            db_two.commit()

        with pytest.raises(CartError) as auth_exc:
            authoritative_user_for_update(db_one, stale_user)
        assert auth_exc.value.status_code == 401
    finally:
        db_one.close()


def test_validated_cart_snapshot_refreshes_stale_cached_dish_price(
    concurrency_sessions,
):
    sessions = concurrency_sessions
    with sessions() as db_setup:
        user = db_setup.get(User, 1)
        add_item(db_setup, user, "D1", 1)
        preview = create_order_preview(db_setup, user)
        confirmation_id = preview["confirmation_id"]
        assert preview["subtotal"] == Decimal("200")

    db_one = sessions()
    try:
        user_one = db_one.get(User, 1)
        # Eagerly load Cart -> CartItem -> Dish into db_one's identity map at price=200.
        cached_cart = get_cart(db_one, user_one)
        assert cached_cart.items[0].dish.price == 200

        # Concurrent session updates Dish.price in the database to 250.
        with sessions() as db_two:
            dish_two = db_two.get(Dish, "D1")
            dish_two.price = 250
            db_two.commit()

        # Snapshot must refresh the cached Dish row and compute authoritative ₹250.
        _, _, subtotal, lines = validated_cart_snapshot(db_one, user_one)
        assert subtotal == Decimal("250")
        assert lines[0]["unit_price"] == Decimal("250")

        # Old ₹200 confirmation must be rejected due to fingerprint/subtotal mismatch.
        with pytest.raises(ConfirmationError, match="changed"):
            validated_confirmation_snapshot(db_one, user_one, confirmation_id)
    finally:
        db_one.close()
