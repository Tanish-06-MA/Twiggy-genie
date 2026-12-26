from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from backend.app.models.cart import Cart, CartItem
from backend.app.models.order_confirmation import OrderConfirmation
from backend.app.models.dish import Dish
from backend.app.models.restaurant import Restaurant
from backend.app.models.user import User
from backend.app.services.dietary_guardrails import GuardrailViolation, validate_dish_for_user
from backend.app.services.opening_hours import is_restaurant_open


MAX_ITEM_QUANTITY = 99


class CartError(ValueError):
    def __init__(self, status_code: int, detail: str):
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def _owned_cart_statement(user_id: int):
    return (
        select(Cart)
        .where(Cart.user_id == user_id)
        .options(selectinload(Cart.restaurant), selectinload(Cart.items).selectinload(CartItem.dish))
    )


def get_cart(db: Session, user: User) -> Cart | None:
    return db.scalar(_owned_cart_statement(user.id))


def _get_or_create_cart(db: Session, user: User, restaurant: Restaurant) -> Cart:
    # Lock the user row so concurrent first additions for this user serialize on PostgreSQL.
    db.scalar(select(User).where(User.id == user.id).with_for_update())
    cart = db.scalar(_owned_cart_statement(user.id).with_for_update())
    if cart is None:
        cart = Cart(user_id=user.id, restaurant_id=restaurant.id)
        db.add(cart)
        db.flush()
    return cart


def authoritative_user_for_update(db: Session, user: User) -> User:
    authoritative = db.scalar(
        select(User)
        .where(User.id == user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if authoritative is None or not authoritative.is_active:
        raise CartError(401, "Could not validate credentials.")
    return authoritative


def _subtotal(cart: Cart, replacement: tuple[str, int] | None = None) -> Decimal:
    total = Decimal("0")
    for item in cart.items:
        quantity = replacement[1] if replacement and item.dish_id == replacement[0] else item.quantity
        total += Decimal(item.dish.price) * quantity
    return total


def _ensure_budget(user: User, subtotal: Decimal) -> None:
    if subtotal > Decimal(user.budget):
        raise CartError(422, f"Cart subtotal ({subtotal:.2f}) exceeds your budget ({user.budget:.2f}).")


def validated_cart_snapshot(db: Session, user: User) -> tuple[User, Cart, Decimal, list[dict]]:
    """Reload and validate all authoritative data used by an order preview."""
    user = authoritative_user_for_update(db, user)
    cart = db.scalar(_owned_cart_statement(user.id).with_for_update())
    if cart is None or not cart.items:
        raise CartError(422, "Your cart is empty.")
    restaurant = db.scalar(select(Restaurant).where(Restaurant.id == cart.restaurant_id))
    if restaurant is None:
        raise CartError(404, "Cart restaurant not found.")
    if not is_restaurant_open(restaurant.open_hours, restaurant.is_open):
        raise CartError(422, "Cannot preview an order from a closed restaurant.")
    lines: list[dict] = []
    subtotal = Decimal("0")
    for item in cart.items:
        dish = db.scalar(
            select(Dish)
            .where(Dish.id == item.dish_id)
            .execution_options(populate_existing=True)
        )
        if dish is None or dish.restaurant_id != restaurant.id:
            raise CartError(409, "A cart item no longer belongs to the cart restaurant.")
        try:
            validate_dish_for_user(user, dish)
        except GuardrailViolation as exc:
            raise CartError(422, exc.message) from None
        unit_price = Decimal(dish.price)
        line_total = unit_price * item.quantity
        subtotal += line_total
        lines.append({
            "dish_id": dish.id,
            "name": dish.name,
            "quantity": item.quantity,
            "unit_price": unit_price,
            "line_total": line_total,
        })
    _ensure_budget(user, subtotal)
    return user, cart, subtotal, lines


def _invalidate_cart_confirmations(db: Session, cart_id: int) -> None:
    db.query(OrderConfirmation).filter(
        OrderConfirmation.cart_id == cart_id,
        OrderConfirmation.invalidated.is_(False),
        OrderConfirmation.used.is_(False),
    ).update({OrderConfirmation.invalidated: True}, synchronize_session=False)


def _dish_and_restaurant(db: Session, user: User, dish_id: str) -> tuple[Dish, Restaurant]:
    dish = db.scalar(select(Dish).where(Dish.id == dish_id))
    if dish is None:
        raise CartError(404, "Dish not found.")
    restaurant = db.scalar(select(Restaurant).where(Restaurant.id == dish.restaurant_id))
    if restaurant is None:
        raise CartError(404, "Dish restaurant not found.")
    if not is_restaurant_open(restaurant.open_hours, restaurant.is_open):
        raise CartError(422, "Cannot add items from a closed restaurant.")
    try:
        validate_dish_for_user(user, dish)
    except GuardrailViolation as exc:
        raise CartError(422, exc.message) from None
    return dish, restaurant


def add_item(db: Session, user: User, dish_id: str, quantity: int) -> Cart:
    if quantity <= 0 or quantity > MAX_ITEM_QUANTITY:
        raise CartError(422, f"Quantity must be between 1 and {MAX_ITEM_QUANTITY}.")
    user = authoritative_user_for_update(db, user)
    dish, restaurant = _dish_and_restaurant(db, user, dish_id)
    try:
        cart = _get_or_create_cart(db, user, restaurant)
        if cart.items and cart.restaurant_id != restaurant.id:
            raise CartError(409, "Your cart contains items from another restaurant. Clear it before switching restaurants.")
        existing = next((item for item in cart.items if item.dish_id == dish.id), None)
        new_quantity = (existing.quantity if existing else 0) + quantity
        if new_quantity > MAX_ITEM_QUANTITY:
            raise CartError(422, f"A dish quantity cannot exceed {MAX_ITEM_QUANTITY}.")
        subtotal = _subtotal(cart) + Decimal(dish.price) * quantity
        _ensure_budget(user, subtotal)
        if existing:
            existing.quantity = new_quantity
        else:
            cart.restaurant_id = restaurant.id
            cart.items.append(CartItem(dish_id=dish.id, quantity=quantity))
        _invalidate_cart_confirmations(db, cart.id)
        db.commit()
    except CartError:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise CartError(409, "Cart changed concurrently. Please retry the request.") from None
    return db.scalar(_owned_cart_statement(user.id))


def update_item(db: Session, user: User, dish_id: str, quantity: int) -> Cart:
    if quantity <= 0 or quantity > MAX_ITEM_QUANTITY:
        raise CartError(422, f"Quantity must be between 1 and {MAX_ITEM_QUANTITY}.")
    user = authoritative_user_for_update(db, user)
    cart = db.scalar(_owned_cart_statement(user.id).with_for_update())
    item = next((item for item in cart.items if item.dish_id == dish_id), None) if cart else None
    if item is None:
        raise CartError(404, "Cart item not found.")
    dish, restaurant = _dish_and_restaurant(db, user, dish_id)
    if cart.restaurant_id != restaurant.id:
        raise CartError(409, "Dish does not belong to this cart's restaurant.")
    try:
        _ensure_budget(user, _subtotal(cart, (dish_id, quantity)))
        item.quantity = quantity
        _invalidate_cart_confirmations(db, cart.id)
        db.commit()
    except CartError:
        db.rollback()
        raise
    return db.scalar(_owned_cart_statement(user.id))


def replace_item(db: Session, user: User, old_dish_id: str, new_dish_id: str) -> Cart:
    """Atomically swap a cart line while rechecking all current cart guardrails."""
    user = authoritative_user_for_update(db, user)
    cart = db.scalar(_owned_cart_statement(user.id).with_for_update())
    old_item = next((item for item in cart.items if item.dish_id == old_dish_id), None) if cart else None
    if old_item is None:
        raise CartError(404, "The dish to replace is not in your cart.")
    if old_dish_id == new_dish_id:
        raise CartError(422, "Choose a different replacement dish.")

    new_dish, new_restaurant = _dish_and_restaurant(db, user, new_dish_id)
    if new_restaurant.id != cart.restaurant_id:
        raise CartError(409, "Replacement dish must be from the current cart restaurant.")

    try:
        old_quantity = old_item.quantity
        existing_new_item = next(
            (item for item in cart.items if item.dish_id == new_dish_id), None
        )
        final_quantity = old_quantity + (existing_new_item.quantity if existing_new_item else 0)
        if final_quantity > MAX_ITEM_QUANTITY:
            raise CartError(422, f"A dish quantity cannot exceed {MAX_ITEM_QUANTITY}.")

        subtotal = sum(
            (Decimal(item.dish.price) * item.quantity for item in cart.items if item != old_item),
            Decimal("0"),
        ) + Decimal(new_dish.price) * old_quantity
        _ensure_budget(user, subtotal)

        if existing_new_item:
            existing_new_item.quantity = final_quantity
        else:
            cart.items.append(CartItem(dish_id=new_dish_id, quantity=old_quantity))
        cart.items.remove(old_item)
        _invalidate_cart_confirmations(db, cart.id)
        db.commit()
    except CartError:
        db.rollback()
        raise
    except IntegrityError:
        db.rollback()
        raise CartError(409, "Cart changed concurrently. Please retry the request.") from None
    return db.scalar(_owned_cart_statement(user.id))


def remove_item(db: Session, user: User, dish_id: str) -> Cart:
    user = authoritative_user_for_update(db, user)
    cart = db.scalar(_owned_cart_statement(user.id).with_for_update())
    item = next((item for item in cart.items if item.dish_id == dish_id), None) if cart else None
    if item is None:
        raise CartError(404, "Cart item not found.")
    cart.items.remove(item)
    _invalidate_cart_confirmations(db, cart.id)
    db.commit()
    return db.scalar(_owned_cart_statement(user.id))


def clear_cart(db: Session, user: User) -> None:
    user = authoritative_user_for_update(db, user)
    cart = db.scalar(select(Cart).where(Cart.user_id == user.id).with_for_update())
    if cart is not None:
        _invalidate_cart_confirmations(db, cart.id)
        db.delete(cart)
        db.commit()


def cart_response(cart: Cart | None, user: User) -> dict:
    if cart is None:
        return {
            "cart_id": None, "restaurant": None, "items": [],
            "subtotal": Decimal("0"), "budget": Decimal(user.budget),
        }
    items = [
        {
            "dish_id": item.dish.id,
            "name": item.dish.name,
            "quantity": item.quantity,
            "unit_price": Decimal(item.dish.price),
            "line_total": Decimal(item.dish.price) * item.quantity,
        }
        for item in cart.items
    ]
    return {
        "cart_id": cart.id,
        "restaurant": {"id": cart.restaurant.id, "name": cart.restaurant.name},
        "items": items,
        "subtotal": sum((item["line_total"] for item in items), Decimal("0")),
        "budget": Decimal(user.budget),
        "created_at": cart.created_at,
        "updated_at": cart.updated_at,
    }
