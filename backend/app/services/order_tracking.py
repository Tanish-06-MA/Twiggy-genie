import os
from collections import Counter
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from backend.app.models.dish import Dish
from backend.app.models.order import Order
from backend.app.models.restaurant import Restaurant
from backend.app.models.user import User
from backend.app.services.dietary_guardrails import (
    GuardrailViolation,
    dish_allergen_metadata_status,
    validate_dish_for_user,
)
from backend.app.services.opening_hours import is_restaurant_open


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


def _target_status_index(
    order: Order,
    *,
    now: datetime | None = None,
    step_seconds: int | None = None,
) -> int | None:
    if order.status in {"cancelled", "delivered"} or order.status not in ORDER_STATUS_SEQUENCE:
        return None
    step = step_seconds if step_seconds is not None else _configured_step_seconds()
    if step < 1:
        raise ValueError("Status step duration must be positive.")
    elapsed = max(0.0, ((now or datetime.utcnow()) - order.created_at).total_seconds())
    target_index = min(int(elapsed // step), len(ORDER_STATUS_SEQUENCE) - 1)
    if target_index <= ORDER_STATUS_SEQUENCE.index(order.status):
        return None
    return target_index


def get_order(db: Session, current_user: User, order_id: int) -> Order | None:
    # Read without FOR UPDATE first so non-advancing reads (and SSE polls) never
    # hold row locks that would block concurrent cancellation or pool connections.
    order = db.scalar(_owned_order_statement(order_id, current_user.id))
    if order is None:
        return None
    if _target_status_index(order) is None:
        return order

    locked = db.scalar(_owned_order_statement(order_id, current_user.id).with_for_update())
    if locked is None:
        db.rollback()
        return None
    if advance_order_status(locked):
        db.commit()
    else:
        db.rollback()
    return db.scalar(_owned_order_statement(order_id, current_user.id))


def list_orders(
    db: Session,
    current_user: User,
    *,
    limit: int = 10,
    offset: int = 0,
) -> tuple[list[Order], int]:
    """Return the authenticated user's orders newest-first with pagination."""
    if limit < 1 or limit > 50:
        raise ValueError("limit must be between 1 and 50.")
    if offset < 0:
        raise ValueError("offset must be non-negative.")

    total = int(
        db.scalar(
            select(func.count(Order.id)).where(Order.user_id == current_user.id)
        )
        or 0
    )
    rows = list(
        db.scalars(
            select(Order)
            .where(Order.user_id == current_user.id)
            .order_by(Order.created_at.desc(), Order.id.desc())
            .offset(offset)
            .limit(limit)
            .options(selectinload(Order.items))
        ).all()
    )
    changed = False
    for order in rows:
        if advance_order_status(order):
            changed = True
    if changed:
        db.commit()
    return rows, total


def get_usual_order(db: Session, current_user: User) -> dict:
    """Identify the user's most frequent (tie-broken by most recent) non-cancelled order
    and revalidate it against live restaurant, menu, dietary, allergen, and budget rules.
    """
    authoritative_user = db.scalar(
        select(User)
        .where(User.id == current_user.id)
        .execution_options(populate_existing=True)
    )
    if authoritative_user is None or not authoritative_user.is_active:
        raise ValueError("Authenticated user profile was not found or is inactive.")

    orders = list(
        db.scalars(
            select(Order)
            .where(
                Order.user_id == authoritative_user.id,
                Order.status != "cancelled",
            )
            .order_by(Order.created_at.desc(), Order.id.desc())
            .options(selectinload(Order.items))
        ).all()
    )
    valid_orders = [order for order in orders if order.items]
    if not valid_orders:
        return {
            "found": False,
            "order_count": 0,
            "eligible_to_repeat": False,
            "issues": [],
            "message": (
                "You don't have any previous orders to repeat yet. "
                "What restaurant or dish would you like to order?"
            ),
        }

    combo_counts: Counter[tuple] = Counter()
    latest_for_combo: dict[tuple, Order] = {}
    for order in valid_orders:
        combo_key = (
            order.restaurant_id,
            tuple(sorted((item.dish_id, item.quantity) for item in order.items)),
        )
        combo_counts[combo_key] += 1
        if combo_key not in latest_for_combo:
            latest_for_combo[combo_key] = order

    best_key = max(
        combo_counts.keys(),
        key=lambda key: (
            combo_counts[key],
            latest_for_combo[key].created_at,
            latest_for_combo[key].id,
        ),
    )
    chosen = latest_for_combo[best_key]
    order_count = combo_counts[best_key]

    restaurant = db.scalar(
        select(Restaurant)
        .where(Restaurant.id == chosen.restaurant_id)
        .execution_options(populate_existing=True)
    )
    issues: list[str] = []
    restaurant_open = False
    if restaurant is None:
        issues.append(f"Restaurant '{chosen.restaurant_name}' is no longer available.")
        restaurant_info = {
            "id": chosen.restaurant_id,
            "name": chosen.restaurant_name,
            "is_open": False,
            "open_hours": None,
        }
    else:
        restaurant_open = is_restaurant_open(restaurant.open_hours, restaurant.is_open)
        if not restaurant_open:
            issues.append(f"Restaurant '{restaurant.name}' is currently closed.")
        restaurant_info = {
            "id": restaurant.id,
            "name": restaurant.name,
            "is_open": restaurant_open,
            "open_hours": restaurant.open_hours,
        }

    live_items: list[dict] = []
    live_subtotal = Decimal("0.00")
    all_items_eligible = True
    has_unknown_allergen = False
    for order_item in sorted(chosen.items, key=lambda i: i.dish_id):
        dish = db.scalar(
            select(Dish)
            .where(Dish.id == order_item.dish_id)
            .execution_options(populate_existing=True)
        )
        historical_price = Decimal(order_item.unit_price)
        if dish is None or dish.restaurant_id != chosen.restaurant_id:
            all_items_eligible = False
            issue = f"Dish '{order_item.dish_name}' is no longer available."
            issues.append(issue)
            live_items.append({
                "dish_id": order_item.dish_id,
                "name": order_item.dish_name,
                "quantity": order_item.quantity,
                "historical_unit_price": historical_price,
                "current_unit_price": None,
                "price_changed": False,
                "available": False,
                "eligible": False,
                "allergen_metadata_status": "unknown",
                "issue": issue,
            })
            continue

        current_price = Decimal(dish.price)
        price_changed = current_price != historical_price
        live_subtotal += current_price * order_item.quantity
        allergen_status = dish_allergen_metadata_status(dish)
        if allergen_status == "unknown":
            has_unknown_allergen = True
        item_issue: str | None = None
        eligible = True
        try:
            validate_dish_for_user(authoritative_user, dish)
        except GuardrailViolation as exc:
            eligible = False
            all_items_eligible = False
            item_issue = f"Dish '{dish.name}': {exc.message}"
            issues.append(item_issue)
        if price_changed:
            issues.append(
                f"Price changed for '{dish.name}': INR {historical_price:.2f} -> INR {current_price:.2f}."
            )
        live_items.append({
            "dish_id": dish.id,
            "name": dish.name,
            "quantity": order_item.quantity,
            "historical_unit_price": historical_price,
            "current_unit_price": current_price,
            "price_changed": price_changed,
            "available": True,
            "eligible": eligible,
            "allergen_metadata_status": allergen_status,
            "issue": item_issue,
        })

    budget = Decimal(authoritative_user.budget)
    within_budget = live_subtotal <= budget
    if not within_budget:
        issues.append(
            f"Live subtotal (INR {live_subtotal:.2f}) exceeds your budget (INR {budget:.2f})."
        )

    eligible_to_repeat = bool(
        restaurant is not None and restaurant_open and all_items_eligible and within_budget
    )
    allergen_notice = None
    if has_unknown_allergen:
        allergen_notice = (
            "Some items have unspecified allergen metadata; verify with the restaurant "
            "for hidden ingredients or kitchen cross-contact."
        )
    elif authoritative_user.allergens:
        allergen_notice = (
            "Allergen exclusions use listed catalog metadata only; kitchen cross-contact "
            "is still possible."
        )

    return {
        "found": True,
        "order_count": order_count,
        "last_ordered_at": chosen.created_at,
        "restaurant": restaurant_info,
        "items": live_items,
        "historical_subtotal": Decimal(chosen.subtotal),
        "live_subtotal": live_subtotal,
        "budget": budget,
        "within_budget": within_budget,
        "eligible_to_repeat": eligible_to_repeat,
        "issues": issues,
        "allergen_notice": allergen_notice,
        "message": (
            "Review the revalidated usual order above before adding items to your cart "
            "and confirming."
            if eligible_to_repeat
            else "Your usual order cannot be repeated as-is due to the issues listed above."
        ),
    }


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
