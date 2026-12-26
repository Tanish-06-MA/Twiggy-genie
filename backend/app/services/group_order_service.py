from __future__ import annotations

import hmac
import json
import secrets
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from backend.app.models.dish import Dish
from backend.app.models.group_order import (
    GroupOrder,
    GroupOrderItem,
    GroupOrderMember,
)
from backend.app.models.order import Order, OrderItem
from backend.app.models.order_confirmation import OrderConfirmation
from backend.app.models.restaurant import Restaurant
from backend.app.models.user import User
from backend.app.services.cart_service import (
    MAX_ITEM_QUANTITY,
    authoritative_user_for_update,
)
from backend.app.services.dietary_guardrails import (
    GuardrailViolation,
    validate_dish_for_user,
)
from backend.app.services.opening_hours import is_restaurant_open
from backend.app.services.order_preview import (
    CONFIRMATION_TTL,
    requires_high_value_confirmation,
)
from backend.app.services.order_tracking import (
    _target_status_index,
    advance_order_status,
    order_response,
)


GROUP_INVITE_TTL = timedelta(hours=2)
INVITE_CODE_LENGTH = 8
# Unambiguous uppercase alphabet (omits 0/O/1/I for clean verbal/chat sharing).
_INVITE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"


class GroupOrderError(ValueError):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _naive_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _aware_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _is_expired(group: GroupOrder, now: datetime | None = None) -> bool:
    if group.status in {"placed", "cancelled"}:
        return False
    return _aware_utc(group.expires_at) <= (now or _utc_now())


def _generate_unique_invite_code(db: Session) -> str:
    for _ in range(12):
        code = "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(INVITE_CODE_LENGTH))
        exists = db.scalar(select(GroupOrder.id).where(GroupOrder.invite_code == code))
        if exists is None:
            return code
    raise GroupOrderError(500, "Could not generate a unique invite code. Please retry.")


def _group_load_statement(group_id: int):
    return (
        select(GroupOrder)
        .where(GroupOrder.id == group_id)
        .options(
            selectinload(GroupOrder.restaurant),
            selectinload(GroupOrder.organizer),
            selectinload(GroupOrder.members).selectinload(GroupOrderMember.user),
            selectinload(GroupOrder.items).selectinload(GroupOrderItem.dish),
            selectinload(GroupOrder.items).selectinload(GroupOrderItem.member),
            selectinload(GroupOrder.confirmation),
            selectinload(GroupOrder.placed_order).selectinload(Order.items),
        )
        .execution_options(populate_existing=True)
    )


def _require_member(group: GroupOrder | None, user_id: int) -> GroupOrderMember:
    if group is None:
        raise GroupOrderError(404, "Group order not found.")
    member = next(
        (m for m in group.members if m.user_id == user_id and m.removed_at is None),
        None,
    )
    # Return 404 to non-members so group existence/data is never disclosed.
    if member is None:
        raise GroupOrderError(404, "Group order not found.")
    return member


def _require_organizer(group: GroupOrder | None, user_id: int) -> GroupOrderMember:
    member = _require_member(group, user_id)
    if group.organizer_id != user_id or member.role != "organizer":
        raise GroupOrderError(403, "Only the group organizer can perform this action.")
    return member


def _lock_group_for_member(
    db: Session, group_id: int, user_id: int, *, organizer_only: bool = False
) -> tuple[GroupOrder, GroupOrderMember]:
    group = db.scalar(_group_load_statement(group_id).with_for_update())
    member = (
        _require_organizer(group, user_id)
        if organizer_only
        else _require_member(group, user_id)
    )
    return group, member


def _invalidate_group_confirmation(db: Session, group: GroupOrder) -> None:
    if group.confirmation_record_id is None:
        return
    conf = db.scalar(
        select(OrderConfirmation)
        .where(OrderConfirmation.id == group.confirmation_record_id)
        .with_for_update()
    )
    if conf is not None and not conf.used:
        conf.invalidated = True
    group.confirmation_record_id = None


def _group_fingerprint(lines: list[dict]) -> str:
    snapshot = sorted(
        (
            {
                "member_user_id": line["member_user_id"],
                "dish_id": line["dish_id"],
                "quantity": line["quantity"],
                "unit_price": str(line["unit_price"]),
            }
            for line in lines
        ),
        key=lambda item: (item["member_user_id"], item["dish_id"]),
    )
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return sha256(encoded).hexdigest()


def _validated_group_snapshot(
    db: Session, group: GroupOrder
) -> tuple[User, Restaurant, Decimal, list[dict]]:
    if not group.items:
        raise GroupOrderError(422, "This group order has no items yet.")

    restaurant = db.scalar(
        select(Restaurant)
        .where(Restaurant.id == group.restaurant_id)
        .execution_options(populate_existing=True)
    )
    if restaurant is None:
        raise GroupOrderError(404, "Group restaurant not found.")
    if not is_restaurant_open(restaurant.open_hours, restaurant.is_open):
        raise GroupOrderError(422, "Cannot checkout a group order from a closed restaurant.")

    organizer = db.scalar(
        select(User)
        .where(User.id == group.organizer_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if organizer is None or not organizer.is_active:
        raise GroupOrderError(401, "Organizer account is no longer active.")

    active_member_ids = {m.user_id for m in group.members if m.removed_at is None}
    lines: list[dict] = []
    subtotal = Decimal("0")
    for item in sorted(group.items, key=lambda i: (i.member_user_id, i.dish_id, i.id)):
        if item.member_user_id not in active_member_ids:
            raise GroupOrderError(
                409, "A removed member still has items in this group order."
            )
        member_user = db.scalar(
            select(User)
            .where(User.id == item.member_user_id)
            .execution_options(populate_existing=True)
        )
        if member_user is None or not member_user.is_active:
            raise GroupOrderError(422, "A group member account is no longer active.")
        dish = db.scalar(
            select(Dish)
            .where(Dish.id == item.dish_id)
            .execution_options(populate_existing=True)
        )
        if dish is None or dish.restaurant_id != restaurant.id:
            raise GroupOrderError(
                409, "A group item is no longer available from this restaurant."
            )
        try:
            validate_dish_for_user(member_user, dish)
        except GuardrailViolation as exc:
            raise GroupOrderError(
                422, f"{member_user.name}'s item '{dish.name}': {exc.message}"
            ) from None
        unit_price = Decimal(dish.price)
        line_total = unit_price * item.quantity
        subtotal += line_total
        lines.append(
            {
                "id": item.id,
                "member_user_id": member_user.id,
                "member_name": member_user.name,
                "dish_id": dish.id,
                "name": dish.name,
                "quantity": item.quantity,
                "unit_price": unit_price,
                "line_total": line_total,
            }
        )

    if subtotal > Decimal(organizer.budget):
        raise GroupOrderError(
            422,
            f"Group subtotal ({subtotal:.2f}) exceeds the organizer's budget ({organizer.budget:.2f}).",
        )
    return organizer, restaurant, subtotal, lines


def _touch(group: GroupOrder) -> None:
    group.updated_at = _utc_now()


def create_group_order(
    db: Session,
    current_user: User,
    restaurant_id: str,
    name: str | None = None,
) -> GroupOrder:
    try:
        user = authoritative_user_for_update(db, current_user)
    except Exception as exc:
        raise GroupOrderError(401, str(exc)) from None

    restaurant = db.scalar(select(Restaurant).where(Restaurant.id == restaurant_id))
    if restaurant is None:
        raise GroupOrderError(404, "Restaurant not found.")
    if not is_restaurant_open(restaurant.open_hours, restaurant.is_open):
        raise GroupOrderError(422, "Cannot start a group order at a closed restaurant.")

    now = _utc_now()
    try:
        group = GroupOrder(
            invite_code=_generate_unique_invite_code(db),
            organizer_id=user.id,
            restaurant_id=restaurant.id,
            name=name,
            status="open",
            expires_at=now + GROUP_INVITE_TTL,
            created_at=now,
            updated_at=now,
        )
        db.add(group)
        db.flush()
        db.add(
            GroupOrderMember(
                group_order_id=group.id,
                user_id=user.id,
                role="organizer",
                joined_at=now,
            )
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise GroupOrderError(409, "Could not create group order due to a conflict. Please retry.") from None
    return db.scalar(_group_load_statement(group.id))


def list_user_groups(db: Session, current_user: User) -> list[GroupOrder]:
    member_group_ids = (
        select(GroupOrderMember.group_order_id)
        .where(
            GroupOrderMember.user_id == current_user.id,
            GroupOrderMember.removed_at.is_(None),
        )
    )
    rows = list(
        db.scalars(
            select(GroupOrder)
            .where(GroupOrder.id.in_(member_group_ids))
            .order_by(GroupOrder.updated_at.desc(), GroupOrder.id.desc())
            .options(
                selectinload(GroupOrder.restaurant),
                selectinload(GroupOrder.organizer),
                selectinload(GroupOrder.members).selectinload(GroupOrderMember.user),
                selectinload(GroupOrder.items).selectinload(GroupOrderItem.dish),
                selectinload(GroupOrder.items).selectinload(GroupOrderItem.member),
                selectinload(GroupOrder.confirmation),
                selectinload(GroupOrder.placed_order).selectinload(Order.items),
            )
        ).all()
    )
    return rows


def get_group_order_for_member(
    db: Session, current_user: User, group_id: int
) -> GroupOrder:
    group = db.scalar(_group_load_statement(group_id))
    _require_member(group, current_user.id)
    if (
        group.placed_order is not None
        and _target_status_index(group.placed_order) is not None
    ):
        locked_order = db.scalar(
            select(Order)
            .where(Order.id == group.placed_order.id)
            .with_for_update()
            .options(selectinload(Order.items))
        )
        if locked_order is not None and advance_order_status(locked_order):
            db.commit()
        else:
            db.rollback()
        group = db.scalar(_group_load_statement(group_id))
    return group


def get_group_placed_order_for_member(
    db: Session, current_user: User, group_id: int
) -> Order:
    """Return the placed Order for a group strictly if the caller is an active member.

    Does not weaken normal GET /api/orders/{order_id} ownership; resolves the
    authoritative placed_order_id solely from the authorized group row.
    """
    group = db.scalar(_group_load_statement(group_id))
    _require_member(group, current_user.id)
    if group.placed_order_id is None or group.placed_order is None:
        raise GroupOrderError(404, "Group order has not been placed yet.")
    order = group.placed_order
    if _target_status_index(order) is None:
        return order
    locked_order = db.scalar(
        select(Order)
        .where(Order.id == order.id)
        .with_for_update()
        .options(selectinload(Order.items))
    )
    if locked_order is None:
        db.rollback()
        raise GroupOrderError(404, "Order not found.")
    if advance_order_status(locked_order):
        db.commit()
    else:
        db.rollback()
    return db.scalar(
        select(Order).where(Order.id == order.id).options(selectinload(Order.items))
    )


def join_group_order(
    db: Session, current_user: User, invite_code: str
) -> GroupOrder:
    code = invite_code.strip().upper()
    try:
        user = authoritative_user_for_update(db, current_user)
    except Exception as exc:
        raise GroupOrderError(401, str(exc)) from None

    group = db.scalar(
        select(GroupOrder)
        .where(GroupOrder.invite_code == code)
        .with_for_update()
        .options(selectinload(GroupOrder.members))
    )
    if group is None:
        raise GroupOrderError(404, "Invite code is invalid.")
    if group.status == "cancelled":
        raise GroupOrderError(409, "This group order has been cancelled.")
    if group.status == "placed":
        raise GroupOrderError(409, "This group order has already been placed.")
    if _is_expired(group):
        raise GroupOrderError(410, "This group order invite has expired.")

    existing = next((m for m in group.members if m.user_id == user.id), None)
    if existing is not None:
        if existing.removed_at is not None:
            raise GroupOrderError(403, "You were removed from this group order.")
        return db.scalar(_group_load_statement(group.id))

    if group.status != "open":
        raise GroupOrderError(409, "This group order is locked and no longer accepting new members.")

    try:
        db.add(
            GroupOrderMember(
                group_order_id=group.id,
                user_id=user.id,
                role="member",
                joined_at=_utc_now(),
            )
        )
        _touch(group)
        db.commit()
    except IntegrityError:
        db.rollback()
        # Safe idempotent recovery if the same user joined concurrently.
        group_after = db.scalar(_group_load_statement(group.id))
        member = next(
            (m for m in (group_after.members if group_after else []) if m.user_id == user.id),
            None,
        )
        if member is not None and member.removed_at is None:
            return group_after
        raise GroupOrderError(409, "Could not join group order due to a concurrent update.") from None
    return db.scalar(_group_load_statement(group.id))


def add_group_item(
    db: Session,
    current_user: User,
    group_id: int,
    dish_id: str,
    quantity: int,
) -> GroupOrder:
    if quantity <= 0 or quantity > MAX_ITEM_QUANTITY:
        raise GroupOrderError(422, f"Quantity must be between 1 and {MAX_ITEM_QUANTITY}.")
    try:
        user = authoritative_user_for_update(db, current_user)
    except Exception as exc:
        raise GroupOrderError(401, str(exc)) from None

    group, _ = _lock_group_for_member(db, group_id, user.id)
    if group.status != "open":
        raise GroupOrderError(409, f"Cannot add items while the group order is '{group.status}'.")
    if _is_expired(group):
        raise GroupOrderError(410, "This group order has expired.")

    restaurant = db.scalar(
        select(Restaurant)
        .where(Restaurant.id == group.restaurant_id)
        .execution_options(populate_existing=True)
    )
    if restaurant is None or not is_restaurant_open(restaurant.open_hours, restaurant.is_open):
        raise GroupOrderError(422, "Cannot add items from a closed restaurant.")

    dish = db.scalar(
        select(Dish).where(Dish.id == dish_id).execution_options(populate_existing=True)
    )
    if dish is None:
        raise GroupOrderError(404, "Dish not found.")
    if dish.restaurant_id != group.restaurant_id:
        raise GroupOrderError(409, "Dish does not belong to this group's restaurant.")
    try:
        validate_dish_for_user(user, dish)
    except GuardrailViolation as exc:
        raise GroupOrderError(422, exc.message) from None

    existing = next(
        (i for i in group.items if i.member_user_id == user.id and i.dish_id == dish.id),
        None,
    )
    new_qty = (existing.quantity if existing else 0) + quantity
    if new_qty > MAX_ITEM_QUANTITY:
        raise GroupOrderError(422, f"A dish quantity cannot exceed {MAX_ITEM_QUANTITY}.")

    try:
        now = _utc_now()
        if existing is not None:
            existing.quantity = new_qty
            existing.updated_at = now
        else:
            db.add(
                GroupOrderItem(
                    group_order_id=group.id,
                    member_user_id=user.id,
                    dish_id=dish.id,
                    quantity=quantity,
                    created_at=now,
                    updated_at=now,
                )
            )
        _invalidate_group_confirmation(db, group)
        _touch(group)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise GroupOrderError(409, "Group cart changed concurrently. Please retry.") from None
    return db.scalar(_group_load_statement(group.id))


def update_group_item(
    db: Session,
    current_user: User,
    group_id: int,
    item_id: int,
    quantity: int,
) -> GroupOrder:
    if quantity <= 0 or quantity > MAX_ITEM_QUANTITY:
        raise GroupOrderError(422, f"Quantity must be between 1 and {MAX_ITEM_QUANTITY}.")
    try:
        user = authoritative_user_for_update(db, current_user)
    except Exception as exc:
        raise GroupOrderError(401, str(exc)) from None

    group, _ = _lock_group_for_member(db, group_id, user.id)
    if group.status != "open":
        raise GroupOrderError(409, f"Cannot update items while the group order is '{group.status}'.")
    if _is_expired(group):
        raise GroupOrderError(410, "This group order has expired.")

    item = next((i for i in group.items if i.id == item_id), None)
    if item is None:
        raise GroupOrderError(404, "Group item not found.")
    if item.member_user_id != user.id and group.organizer_id != user.id:
        raise GroupOrderError(403, "You can only modify your own items in this group order.")

    restaurant = db.scalar(
        select(Restaurant)
        .where(Restaurant.id == group.restaurant_id)
        .execution_options(populate_existing=True)
    )
    if restaurant is None or not is_restaurant_open(restaurant.open_hours, restaurant.is_open):
        raise GroupOrderError(422, "Cannot update items for a closed restaurant.")

    owner_user = db.scalar(
        select(User).where(User.id == item.member_user_id).execution_options(populate_existing=True)
    )
    dish = db.scalar(
        select(Dish).where(Dish.id == item.dish_id).execution_options(populate_existing=True)
    )
    if owner_user is None or dish is None:
        raise GroupOrderError(409, "Item or member is no longer available.")
    try:
        validate_dish_for_user(owner_user, dish)
    except GuardrailViolation as exc:
        raise GroupOrderError(422, exc.message) from None

    item.quantity = quantity
    item.updated_at = _utc_now()
    _invalidate_group_confirmation(db, group)
    _touch(group)
    db.commit()
    return db.scalar(_group_load_statement(group.id))


def remove_group_item(
    db: Session,
    current_user: User,
    group_id: int,
    item_id: int,
) -> GroupOrder:
    try:
        user = authoritative_user_for_update(db, current_user)
    except Exception as exc:
        raise GroupOrderError(401, str(exc)) from None

    group, _ = _lock_group_for_member(db, group_id, user.id)
    if group.status != "open":
        raise GroupOrderError(409, f"Cannot remove items while the group order is '{group.status}'.")

    item = next((i for i in group.items if i.id == item_id), None)
    if item is None:
        raise GroupOrderError(404, "Group item not found.")
    if item.member_user_id != user.id and group.organizer_id != user.id:
        raise GroupOrderError(403, "You can only remove your own items in this group order.")

    db.delete(item)
    _invalidate_group_confirmation(db, group)
    _touch(group)
    db.commit()
    return db.scalar(_group_load_statement(group.id))


def remove_group_member(
    db: Session,
    current_user: User,
    group_id: int,
    member_user_id: int,
) -> GroupOrder:
    try:
        user = authoritative_user_for_update(db, current_user)
    except Exception as exc:
        raise GroupOrderError(401, str(exc)) from None

    group, _ = _lock_group_for_member(db, group_id, user.id, organizer_only=True)
    if group.status in {"placed", "cancelled"}:
        raise GroupOrderError(409, f"Cannot remove members from a '{group.status}' group order.")
    if member_user_id == group.organizer_id:
        raise GroupOrderError(422, "The organizer cannot remove themselves; cancel the group instead.")

    target = next(
        (m for m in group.members if m.user_id == member_user_id and m.removed_at is None),
        None,
    )
    if target is None:
        raise GroupOrderError(404, "Group member not found.")

    target.removed_at = _utc_now()
    db.execute(
        delete(GroupOrderItem).where(
            GroupOrderItem.group_order_id == group.id,
            GroupOrderItem.member_user_id == member_user_id,
        )
    )
    _invalidate_group_confirmation(db, group)
    _touch(group)
    db.commit()
    return db.scalar(_group_load_statement(group.id))


def lock_group_order(db: Session, current_user: User, group_id: int) -> GroupOrder:
    try:
        user = authoritative_user_for_update(db, current_user)
    except Exception as exc:
        raise GroupOrderError(401, str(exc)) from None

    group, _ = _lock_group_for_member(db, group_id, user.id, organizer_only=True)
    if group.status == "locked":
        return group
    if group.status != "open":
        raise GroupOrderError(409, f"Cannot lock a '{group.status}' group order.")
    if _is_expired(group):
        raise GroupOrderError(410, "This group order has expired.")

    _validated_group_snapshot(db, group)
    group.status = "locked"
    _invalidate_group_confirmation(db, group)
    _touch(group)
    db.commit()
    return db.scalar(_group_load_statement(group.id))


def unlock_group_order(db: Session, current_user: User, group_id: int) -> GroupOrder:
    try:
        user = authoritative_user_for_update(db, current_user)
    except Exception as exc:
        raise GroupOrderError(401, str(exc)) from None

    group, _ = _lock_group_for_member(db, group_id, user.id, organizer_only=True)
    if group.status == "open":
        return group
    if group.status != "locked":
        raise GroupOrderError(409, f"Cannot reopen a '{group.status}' group order.")
    if _is_expired(group):
        raise GroupOrderError(410, "This group order has expired.")

    group.status = "open"
    _invalidate_group_confirmation(db, group)
    _touch(group)
    db.commit()
    return db.scalar(_group_load_statement(group.id))


def cancel_group_order(db: Session, current_user: User, group_id: int) -> GroupOrder:
    try:
        user = authoritative_user_for_update(db, current_user)
    except Exception as exc:
        raise GroupOrderError(401, str(exc)) from None

    group, _ = _lock_group_for_member(db, group_id, user.id, organizer_only=True)
    if group.status == "placed":
        raise GroupOrderError(409, "Cannot cancel a group order that has already been placed.")
    if group.status == "cancelled":
        return group

    group.status = "cancelled"
    _invalidate_group_confirmation(db, group)
    _touch(group)
    db.commit()
    return db.scalar(_group_load_statement(group.id))


def preview_group_order(db: Session, current_user: User, group_id: int) -> dict:
    try:
        user = authoritative_user_for_update(db, current_user)
    except Exception as exc:
        raise GroupOrderError(401, str(exc)) from None

    group, _ = _lock_group_for_member(db, group_id, user.id, organizer_only=True)
    if group.status != "locked":
        raise GroupOrderError(
            409,
            "Finalize (lock) the group order before previewing checkout."
            if group.status == "open"
            else f"Cannot preview a '{group.status}' group order.",
        )
    if _is_expired(group):
        raise GroupOrderError(410, "This group order has expired.")

    organizer, restaurant, subtotal, lines = _validated_group_snapshot(db, group)
    _invalidate_group_confirmation(db, group)

    created_at = _naive_utc(_utc_now())
    expires_at = created_at + CONFIRMATION_TTL
    confirmation_id = str(uuid4())
    needs_extra = requires_high_value_confirmation(subtotal)

    confirmation = OrderConfirmation(
        confirmation_id=confirmation_id,
        user_id=organizer.id,
        cart_id=None,
        restaurant_id=restaurant.id,
        subtotal=subtotal,
        cart_fingerprint=_group_fingerprint(lines),
        created_at=created_at,
        expires_at=expires_at,
        invalidated=False,
        used=False,
        requires_extra_confirmation=needs_extra,
        extra_confirmed=False,
    )
    db.add(confirmation)
    db.flush()
    group.confirmation_record_id = confirmation.id
    _touch(group)
    db.commit()

    return {
        "group_id": group.id,
        "confirmation_id": confirmation_id,
        "restaurant": {
            "id": restaurant.id,
            "name": restaurant.name,
            "is_open": is_restaurant_open(restaurant.open_hours, restaurant.is_open),
        },
        "items": [{**line, "can_edit": False} for line in lines],
        "subtotal": subtotal,
        "expires_at": _aware_utc(expires_at),
        "requires_extra_confirmation": needs_extra,
    }


def _validate_group_confirmation(
    db: Session,
    group: GroupOrder,
    organizer: User,
    confirmation_id: str,
    *,
    require_extra_confirmation: bool,
) -> tuple[OrderConfirmation, Restaurant, Decimal, list[dict]]:
    if group.status != "locked":
        raise GroupOrderError(
            409,
            "Group order must be locked for checkout."
            if group.status == "open"
            else f"Group order has already been '{group.status}'.",
        )
    if group.placed_order_id is not None:
        raise GroupOrderError(409, "This group order has already been placed.")
    if _is_expired(group):
        raise GroupOrderError(410, "This group order has expired.")

    confirmation = db.scalar(
        select(OrderConfirmation)
        .where(OrderConfirmation.confirmation_id == confirmation_id)
        .with_for_update()
    )
    if confirmation is None:
        raise GroupOrderError(409, "Confirmation ID is invalid.")
    if confirmation.user_id != organizer.id or group.confirmation_record_id != confirmation.id:
        raise GroupOrderError(409, "Confirmation ID does not match this group order.")
    if confirmation.used:
        raise GroupOrderError(409, "Confirmation ID has already been used.")
    if confirmation.invalidated:
        raise GroupOrderError(409, "Confirmation ID was invalidated. Create a fresh preview.")
    if _aware_utc(confirmation.expires_at) <= _utc_now():
        raise GroupOrderError(409, "Confirmation ID has expired. Create a fresh preview.")

    _, restaurant, subtotal, lines = _validated_group_snapshot(db, group)
    if confirmation.restaurant_id != restaurant.id:
        raise GroupOrderError(409, "Confirmation no longer matches the group restaurant.")
    if not hmac.compare_digest(confirmation.cart_fingerprint, _group_fingerprint(lines)):
        raise GroupOrderError(409, "Group order or dish prices changed after preview. Create a fresh preview.")
    if confirmation.subtotal != subtotal:
        raise GroupOrderError(409, "Group subtotal changed after preview. Create a fresh preview.")
    if (
        require_extra_confirmation
        and confirmation.requires_extra_confirmation
        and not confirmation.extra_confirmed
    ):
        raise GroupOrderError(
            409,
            "Orders above INR 2,000 require an additional explicit confirmation before placement.",
        )
    return confirmation, restaurant, subtotal, lines


def confirm_high_value_group_order(
    db: Session,
    current_user: User,
    group_id: int,
    confirmation_id: str,
) -> dict:
    try:
        user = authoritative_user_for_update(db, current_user)
    except Exception as exc:
        raise GroupOrderError(401, str(exc)) from None

    group, _ = _lock_group_for_member(db, group_id, user.id, organizer_only=True)
    try:
        confirmation, _, subtotal, _ = _validate_group_confirmation(
            db, group, user, confirmation_id, require_extra_confirmation=False
        )
        if not confirmation.requires_extra_confirmation:
            raise GroupOrderError(
                409, "This group order preview does not require high-value confirmation."
            )
        if confirmation.extra_confirmed:
            raise GroupOrderError(409, "High-value confirmation has already been completed.")
        confirmation.extra_confirmed = True
        _touch(group)
        response = {
            "group_id": group.id,
            "confirmation_id": confirmation.confirmation_id,
            "subtotal": subtotal,
            "requires_extra_confirmation": True,
            "extra_confirmed": True,
            "expires_at": _aware_utc(confirmation.expires_at),
        }
        db.commit()
        return response
    except Exception:
        db.rollback()
        raise


def place_group_order(
    db: Session,
    current_user: User,
    group_id: int,
    confirmation_id: str,
) -> dict:
    try:
        user = authoritative_user_for_update(db, current_user)
    except Exception as exc:
        raise GroupOrderError(401, str(exc)) from None

    group, _ = _lock_group_for_member(db, group_id, user.id, organizer_only=True)
    try:
        confirmation, restaurant, subtotal, lines = _validate_group_confirmation(
            db, group, user, confirmation_id, require_extra_confirmation=True
        )
        # Aggregate quantities per dish_id for the authoritative placed Order receipt.
        merged: dict[str, dict] = {}
        for line in lines:
            dish_id = line["dish_id"]
            if dish_id not in merged:
                merged[dish_id] = {
                    "dish_id": dish_id,
                    "dish_name": line["name"],
                    "quantity": 0,
                    "unit_price": line["unit_price"],
                    "line_total": Decimal("0"),
                }
            merged[dish_id]["quantity"] += line["quantity"]
            merged[dish_id]["line_total"] += line["line_total"]

        order = Order(
            user_id=user.id,
            restaurant_id=restaurant.id,
            restaurant_name=restaurant.name,
            confirmation_record_id=confirmation.id,
            subtotal=subtotal,
            status="placed",
            created_at=_naive_utc(_utc_now()),
            items=[
                OrderItem(
                    dish_id=entry["dish_id"],
                    dish_name=entry["dish_name"],
                    quantity=entry["quantity"],
                    unit_price=entry["unit_price"],
                    line_total=entry["line_total"],
                )
                for entry in merged.values()
            ],
        )
        db.add(order)
        db.flush()

        confirmation.used = True
        group.placed_order_id = order.id
        group.status = "placed"
        _touch(group)
        db.commit()

        loaded_order = db.scalar(
            select(Order)
            .where(Order.id == order.id)
            .options(selectinload(Order.items))
        )
        return {
            "group_id": group.id,
            "status": group.status,
            "order": order_response(loaded_order),
        }
    except IntegrityError:
        db.rollback()
        raise GroupOrderError(409, "This group order has already been placed.") from None
    except Exception:
        db.rollback()
        raise


def _active_preview_dict(group: GroupOrder) -> dict | None:
    conf = group.confirmation
    if (
        conf is None
        or conf.used
        or conf.invalidated
        or _aware_utc(conf.expires_at) <= _utc_now()
    ):
        return None
    return {
        "confirmation_id": conf.confirmation_id,
        "subtotal": Decimal(conf.subtotal),
        "expires_at": _aware_utc(conf.expires_at),
        "requires_extra_confirmation": bool(conf.requires_extra_confirmation),
        "extra_confirmed": bool(conf.extra_confirmed),
    }


def group_summary_response(group: GroupOrder, viewer_user_id: int) -> dict:
    active_members = [m for m in group.members if m.removed_at is None]
    item_count = sum(i.quantity for i in group.items)
    subtotal = sum(
        (Decimal(i.dish.price) * i.quantity for i in group.items),
        Decimal("0"),
    )
    return {
        "id": group.id,
        "invite_code": group.invite_code,
        "name": group.name,
        "status": group.status,
        "restaurant": {
            "id": group.restaurant.id,
            "name": group.restaurant.name,
            "is_open": is_restaurant_open(group.restaurant.open_hours, group.restaurant.is_open),
        },
        "organizer_id": group.organizer_id,
        "is_organizer": group.organizer_id == viewer_user_id,
        "member_count": len(active_members),
        "item_count": item_count,
        "subtotal": subtotal,
        "expires_at": _aware_utc(group.expires_at),
        "is_expired": _is_expired(group),
        "placed_order_id": group.placed_order_id,
        "created_at": _aware_utc(group.created_at),
        "updated_at": _aware_utc(group.updated_at),
    }


def group_detail_response(group: GroupOrder, viewer_user_id: int) -> dict:
    summary = group_summary_response(group, viewer_user_id)
    is_organizer = summary["is_organizer"]
    items_out: list[dict] = []
    member_subtotals: dict[int, Decimal] = defaultdict(lambda: Decimal("0"))
    member_counts: dict[int, int] = defaultdict(int)

    for item in sorted(group.items, key=lambda i: (i.member_user_id, i.id)):
        unit_price = Decimal(item.dish.price)
        line_total = unit_price * item.quantity
        member_subtotals[item.member_user_id] += line_total
        member_counts[item.member_user_id] += item.quantity
        items_out.append(
            {
                "id": item.id,
                "member_user_id": item.member_user_id,
                "member_name": item.member.name,
                "dish_id": item.dish.id,
                "name": item.dish.name,
                "quantity": item.quantity,
                "unit_price": unit_price,
                "line_total": line_total,
                "can_edit": (
                    group.status == "open"
                    and (item.member_user_id == viewer_user_id or is_organizer)
                ),
            }
        )

    members_out = [
        {
            "user_id": member.user_id,
            "name": member.user.name,
            "role": member.role,
            "item_count": member_counts[member.user_id],
            "subtotal": member_subtotals[member.user_id],
            "joined_at": _aware_utc(member.joined_at),
        }
        for member in sorted(
            (m for m in group.members if m.removed_at is None),
            key=lambda m: (0 if m.role == "organizer" else 1, m.joined_at),
        )
    ]

    my_items = [item for item in items_out if item["member_user_id"] == viewer_user_id]
    my_subtotal = member_subtotals[viewer_user_id]

    return {
        **summary,
        "organizer_budget": Decimal(group.organizer.budget),
        "members": members_out,
        "items": items_out,
        "my_items": my_items,
        "my_subtotal": my_subtotal,
        "active_preview": _active_preview_dict(group) if is_organizer else None,
        "placed_order": (
            order_response(group.placed_order)
            if group.placed_order is not None
            else None
        ),
    }
