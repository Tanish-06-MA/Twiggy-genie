import os
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.app.models.order import Order
from backend.app.models.user import User


CANCELLABLE_ORDER_STATUSES = {"placed", "accepted"}
ORDER_STATUS_SEQUENCE = ("placed", "accepted", "preparing", "out_for_delivery", "delivered")
DEFAULT_STATUS_STEP_SECONDS = 60


def _configured_step_seconds() -> int:
    try:
        return max(1, int(os.getenv("ORDER_STATUS_STEP_SECONDS", DEFAULT_STATUS_STEP_SECONDS)))
    except (TypeError, ValueError):
        return DEFAULT_STATUS_STEP_SECONDS


def transition_order_status(order: Order, next_status: str) -> None:
    """Apply exactly one forward lifecycle transition."""
    if order.status == "cancelled":
        raise ValueError("Cancelled orders cannot progress.")
    if order.status not in ORDER_STATUS_SEQUENCE:
        raise ValueError(f"Unknown order status '{order.status}'.")
    current_index = ORDER_STATUS_SEQUENCE.index(order.status)
    if current_index == len(ORDER_STATUS_SEQUENCE) - 1:
        raise ValueError("Delivered orders cannot progress further.")
    if next_status != ORDER_STATUS_SEQUENCE[current_index + 1]:
        raise ValueError(f"Invalid order status transition: {order.status} -> {next_status}.")
    order.status = next_status


def advance_order_status(
    order: Order,
    *,
    now: datetime | None = None,
    step_seconds: int | None = None,
) -> bool:
    """Advance a simulated order according to elapsed time since placement."""
    if order.status in {"cancelled", "delivered"}:
        return False
    if order.status not in ORDER_STATUS_SEQUENCE:
        return False
    step = step_seconds if step_seconds is not None else _configured_step_seconds()
    if step < 1:
        raise ValueError("Status step duration must be positive.")
    elapsed = max(0.0, ((now or datetime.utcnow()) - order.created_at).total_seconds())
    target_index = min(int(elapsed // step), len(ORDER_STATUS_SEQUENCE) - 1)
    changed = False
    while ORDER_STATUS_SEQUENCE.index(order.status) < target_index:
        index = ORDER_STATUS_SEQUENCE.index(order.status)
        transition_order_status(order, ORDER_STATUS_SEQUENCE[index + 1])
        changed = True
    return changed


def _owned_order_statement(order_id: int, user_id: int):
    return (
        select(Order)
        .where(Order.id == order_id, Order.user_id == user_id)
        .options(selectinload(Order.items))
    )


def get_order(db: Session, current_user: User, order_id: int) -> Order | None:
    order = db.scalar(_owned_order_statement(order_id, current_user.id).with_for_update())
    if order is not None and advance_order_status(order):
        db.commit()
        return db.scalar(_owned_order_statement(order_id, current_user.id))
    return order


def cancel_order(db: Session, current_user: User, order_id: int) -> Order | None:
    order = db.scalar(
        _owned_order_statement(order_id, current_user.id).with_for_update()
    )
    if order is None:
        return None
    advance_order_status(order)
    if order.status == "cancelled":
        raise ValueError("Order has already been cancelled.")
    if order.status not in CANCELLABLE_ORDER_STATUSES:
        db.commit()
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
