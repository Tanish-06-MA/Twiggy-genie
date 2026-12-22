from sqlalchemy import CheckConstraint, UniqueConstraint

from backend.app.database import Base
from backend.app.models import Cart, CartItem


def test_cart_tables_are_registered_with_expected_foreign_keys_and_constraints():
    cart = Base.metadata.tables["carts"]
    cart_item = Base.metadata.tables["cart_items"]

    assert cart.c.user_id.unique
    assert {fk.target_fullname for fk in cart.c.user_id.foreign_keys} == {"users.id"}
    assert {fk.target_fullname for fk in cart.c.restaurant_id.foreign_keys} == {
        "restaurants.id"
    }
    assert {fk.target_fullname for fk in cart_item.c.cart_id.foreign_keys} == {"carts.id"}
    assert {fk.target_fullname for fk in cart_item.c.dish_id.foreign_keys} == {"dishes.id"}
    assert any(
        isinstance(constraint, UniqueConstraint)
        and {column.name for column in constraint.columns} == {"cart_id", "dish_id"}
        for constraint in cart_item.constraints
    )
    assert any(
        isinstance(constraint, CheckConstraint) and "quantity > 0" in str(constraint.sqltext)
        for constraint in cart_item.constraints
    )


def test_cart_relationships_are_configured():
    assert Cart.user.property.mapper.class_.__name__ == "User"
    assert Cart.restaurant.property.mapper.class_.__name__ == "Restaurant"
    assert Cart.items.property.mapper.class_.__name__ == "CartItem"
    assert CartItem.cart.property.mapper.class_ is Cart
    assert CartItem.dish.property.mapper.class_.__name__ == "Dish"
