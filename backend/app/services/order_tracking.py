from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.app.models.order import Order
from backend.app.models.user import User


CANCELLABLE_ORDER_STATUSES = {"placed", "accepted"}


def _owned_order_statement(order_id: int, user_id: int):
    return (
        select(Order)
        .where(Order.id == order_id, Order.user_id == user_id)
        .options(selectinload(Order.items))
    )


def get_order(db: Session, current_user: User, order_id: int) -> Order | None:
    return db.scalar(_owned_order_statement(order_id, current_user.id))


def cancel_order(db: Session, current_user: User, order_id: int) -> Order | None:
    order = db.scalar(
        _owned_order_statement(order_id, current_user.id).with_for_update()
    )
    if order is None:
        return None
    if order.status == "cancelled":
        raise ValueError("Order has already been cancelled.")
    if order.status not in CANCELLABLE_ORDER_STATUSES:
        raise ValueError(f"Order cannot be cancelled while its status is '{order.status}'.")
    order.status = "cancelled"
    order.cancelled_at = datetime.utcnow()
    db.commit()
    return db.scalar(_owned_order_statement(order_id, current_user.id))


def order_response(order: Order) -> dict:
    return {
        "order_id": order.id,
        "restaurant": {"id": order.restaurant_id, "name": order.restaurant_name},
        "items": [
            {
                "dish_id": item.dish_id,
                "name": item.dish_name,
                "quantity": item.quantity,
                "unit_price": item.unit_price,
                "line_total": item.line_total,
            }
            for item in order.items
        ],
        "subtotal": order.subtotal,
        "status": order.status,
        "created_at": order.created_at,
        "cancelled_at": order.cancelled_at,
    }
