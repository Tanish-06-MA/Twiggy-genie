from typing import Annotated

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from backend.app.database import SessionLocal
from backend.app.models.user import User
from backend.app.schemas.cart import CartResponse
from backend.app.services.cart_service import (
    CartError,
    add_item,
    cart_response,
    clear_cart as clear_cart_service,
    get_cart,
    remove_item,
    replace_item,
    update_item,
)
from mcp_server.auth import get_authenticated_user_id


def register_cart_tools(server) -> None:
    @server.tool(
        name="add_to_cart",
        description="Add a dish to the authenticated user's cart, enforcing current restaurant, dietary, allergen, quantity, and budget rules.",
        structured_output=True,
    )
    def add_to_cart(
        dish_id: Annotated[str, Field(min_length=1, max_length=10)],
        quantity: Annotated[int, Field(gt=0, le=99)],
    ) -> CartResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            try:
                cart = add_item(db, user, dish_id, quantity)
            except CartError as exc:
                raise ToolError(exc.detail) from None
            return CartResponse.model_validate(cart_response(cart, user))
        finally:
            db.close()

    @server.tool(
        name="view_cart",
        description="View the authenticated user's current cart and server-calculated prices and subtotal.",
        structured_output=True,
    )
    def view_cart() -> CartResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            return CartResponse.model_validate(cart_response(get_cart(db, user), user))
        finally:
            db.close()

    @server.tool(
        name="update_cart_item",
        description="Set an existing cart item's exact quantity, rechecking dietary, allergen, budget, restaurant, and opening-hours rules.",
        structured_output=True,
    )
    def update_cart_item(
        dish_id: Annotated[str, Field(min_length=1, max_length=10)],
        quantity: Annotated[int, Field(gt=0, le=99)],
    ) -> CartResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            try:
                cart = update_item(db, user, dish_id, quantity)
            except CartError as exc:
                raise ToolError(exc.detail) from None
            return CartResponse.model_validate(cart_response(cart, user))
        finally:
            db.close()

    @server.tool(
        name="replace_cart_item",
        description="Atomically replace an existing cart dish with an eligible dish from the same restaurant, preserving its quantity and rechecking cart guardrails.",
        structured_output=True,
    )
    def replace_cart_item(
        old_dish_id: Annotated[str, Field(min_length=1, max_length=10)],
        new_dish_id: Annotated[str, Field(min_length=1, max_length=10)],
    ) -> CartResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            try:
                cart = replace_item(db, user, old_dish_id, new_dish_id)
            except CartError as exc:
                raise ToolError(exc.detail) from None
            return CartResponse.model_validate(cart_response(cart, user))
        finally:
            db.close()

    @server.tool(
        name="remove_cart_item",
        description="Remove one dish from the authenticated user's cart; never use update_cart_item with quantity 0.",
        structured_output=True,
    )
    def remove_cart_item(
        dish_id: Annotated[str, Field(min_length=1, max_length=10)],
    ) -> CartResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            try:
                cart = remove_item(db, user, dish_id)
            except CartError as exc:
                raise ToolError(exc.detail) from None
            return CartResponse.model_validate(cart_response(cart, user))
        finally:
            db.close()

    @server.tool(
        name="clear_cart",
        description="Clear the authenticated user's entire cart and invalidate pending order previews.",
        structured_output=True,
    )
    def clear_cart() -> CartResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            try:
                clear_cart_service(db, user)
            except CartError as exc:
                raise ToolError(exc.detail) from None
            return CartResponse.model_validate(cart_response(None, user))
        finally:
            db.close()
