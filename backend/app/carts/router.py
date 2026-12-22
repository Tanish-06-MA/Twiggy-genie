from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import get_current_user
from backend.app.database import get_db
from backend.app.models.user import User
from backend.app.schemas.cart import CartItemCreate, CartItemUpdate, CartResponse
from backend.app.services.cart_service import (
    CartError,
    add_item,
    cart_response,
    clear_cart,
    get_cart,
    remove_item,
    update_item,
)


router = APIRouter(prefix="/api/cart", tags=["cart"])


def _raise_http_error(exc: CartError) -> None:
    raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None


@router.get("", response_model=CartResponse)
def read_cart(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> CartResponse:
    return cart_response(get_cart(db, current_user), current_user)


@router.post("/items", response_model=CartResponse)
def create_cart_item(
    payload: CartItemCreate,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> CartResponse:
    try:
        cart = add_item(db, current_user, payload.dish_id, payload.quantity)
        return cart_response(cart, current_user)
    except CartError as exc:
        _raise_http_error(exc)


@router.patch("/items/{dish_id}", response_model=CartResponse)
def change_cart_item(
    dish_id: str,
    payload: CartItemUpdate,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> CartResponse:
    try:
        cart = update_item(db, current_user, dish_id, payload.quantity)
        return cart_response(cart, current_user)
    except CartError as exc:
        _raise_http_error(exc)


@router.delete("/items/{dish_id}", response_model=CartResponse)
def delete_cart_item(
    dish_id: str,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> CartResponse:
    try:
        cart = remove_item(db, current_user, dish_id)
        return cart_response(cart, current_user)
    except CartError as exc:
        _raise_http_error(exc)


@router.delete("", status_code=204)
def delete_cart(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    clear_cart(db, current_user)
