from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import hmac
import json
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.app.models.order_confirmation import OrderConfirmation
from backend.app.models.cart import Cart
from backend.app.models.user import User
from backend.app.services.cart_service import CartError, validated_cart_snapshot


CONFIRMATION_TTL = timedelta(minutes=5)


class ConfirmationError(ValueError):
    pass


def _fingerprint(lines: list[dict]) -> str:
    snapshot = sorted(
        (
            {"dish_id": line["dish_id"], "quantity": line["quantity"],
             "unit_price": str(line["unit_price"])}
            for line in lines
        ),
        key=lambda item: item["dish_id"],
    )
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(encoded).hexdigest()


def create_order_preview(db: Session, current_user: User) -> dict:
    user, cart, subtotal, lines = validated_cart_snapshot(db, current_user)
    created_at = datetime.utcnow()
    expires_at = created_at + CONFIRMATION_TTL
    confirmation_id = str(uuid4())
    confirmation = OrderConfirmation(
        confirmation_id=confirmation_id,
        user_id=user.id,
        cart_id=cart.id,
        restaurant_id=cart.restaurant_id,
        subtotal=subtotal,
        cart_fingerprint=_fingerprint(lines),
        created_at=created_at,
        expires_at=expires_at,
        invalidated=False,
        used=False,
    )
    db.add(confirmation)
    db.commit()
    return {
        "confirmation_id": confirmation_id,
        "restaurant": {"id": cart.restaurant.id, "name": cart.restaurant.name},
        "items": lines,
        "subtotal": subtotal,
        "expires_at": expires_at,
    }


def validate_confirmation(
    db: Session,
    current_user: User,
    confirmation_id: str,
) -> OrderConfirmation:
    """Validate a confirmation for later use without consuming it."""
    confirmation, _, _, _, _ = validated_confirmation_snapshot(
        db, current_user, confirmation_id
    )
    return confirmation


def validated_confirmation_snapshot(
    db: Session,
    current_user: User,
    confirmation_id: str,
) -> tuple[OrderConfirmation, User, Cart, Decimal, list[dict]]:
    """Lock and validate a confirmation and return its authoritative current cart snapshot."""
    confirmation = db.scalar(
        select(OrderConfirmation).where(
            OrderConfirmation.confirmation_id == confirmation_id
        ).with_for_update()
    )
    if confirmation is None:
        raise ConfirmationError("Confirmation ID is invalid.")
    if confirmation.user_id != current_user.id:
        raise ConfirmationError("Confirmation ID does not belong to this user.")
    if confirmation.used:
        raise ConfirmationError("Confirmation ID has already been used.")
    if confirmation.invalidated:
        raise ConfirmationError("Confirmation ID was invalidated by a cart change.")
    if confirmation.expires_at <= datetime.utcnow():
        raise ConfirmationError("Confirmation ID has expired.")
    try:
        user, cart, subtotal, lines = validated_cart_snapshot(db, current_user)
    except CartError as exc:
        raise ConfirmationError(exc.detail) from None
    if confirmation.cart_id != cart.id or confirmation.restaurant_id != cart.restaurant_id:
        raise ConfirmationError("Confirmation ID no longer matches the current cart.")
    if not hmac.compare_digest(confirmation.cart_fingerprint, _fingerprint(lines)):
        raise ConfirmationError("Cart changed after this preview was created.")
    if confirmation.subtotal != subtotal:
        raise ConfirmationError("Cart subtotal changed after this preview was created.")
    return confirmation, user, cart, subtotal, lines
