from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.models.order import Order, OrderItem
from backend.app.models.user import User
from backend.app.services.cart_service import authoritative_user_for_update
from backend.app.services.order_preview import (
    ConfirmationError,
    validated_confirmation_snapshot,
)


def place_order(db: Session, current_user: User, confirmation_id: str) -> dict:
    try:
        # Use the same user -> confirmation -> cart lock order as cart mutations
        # to serialize placement against edits and avoid duplicate submissions.
        user = authoritative_user_for_update(db, current_user)
        confirmation, user, cart, subtotal, lines = validated_confirmation_snapshot(
            db, user, confirmation_id
        )
        restaurant_info = {"id": cart.restaurant_id, "name": cart.restaurant.name}
        order = Order(
            user_id=user.id,
            restaurant_id=cart.restaurant_id,
            restaurant_name=cart.restaurant.name,
            confirmation_record_id=confirmation.id,
            subtotal=subtotal,
            status="placed",
            created_at=datetime.utcnow(),
            items=[
                OrderItem(
                    dish_id=line["dish_id"],
                    dish_name=line["name"],
                    quantity=line["quantity"],
                    unit_price=line["unit_price"],
                    line_total=line["line_total"],
                )
                for line in lines
            ],
        )
        db.add(order)
        confirmation.used = True
        # Preserve the consumed confirmation while allowing the cart header to be deleted.
        confirmation.cart_id = None
        db.delete(cart)
        db.flush()
        response = {
            "order_id": order.id,
            "restaurant": restaurant_info,
            "items": lines,
            "subtotal": subtotal,
            "status": order.status,
            "created_at": order.created_at,
        }
        db.commit()
        return response
    except IntegrityError:
        db.rollback()
        raise ConfirmationError("Confirmation ID has already been used.") from None
    except Exception:
        db.rollback()
        raise
