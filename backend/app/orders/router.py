from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import get_current_user
from backend.app.database import get_db
from backend.app.models.user import User
from backend.app.schemas.order import (
    HighValueConfirmationRequest,
    HighValueConfirmationResponse,
    OrderPreviewResponse,
)
from backend.app.schemas.placed_order import PlaceOrderRequest, PlacedOrderResponse
from backend.app.schemas.tracking import OrderTrackingResponse
from backend.app.services.cart_service import CartError
from backend.app.services.order_preview import (
    ConfirmationError,
    confirm_high_value_order,
    create_order_preview,
)
from backend.app.services.order_placement import place_order
from backend.app.services.order_tracking import cancel_order, get_order, order_response


router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview", response_model=OrderPreviewResponse)
def preview_order(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> OrderPreviewResponse:
    try:
        return create_order_preview(db, current_user)
    except CartError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None


@router.post("/confirm-high-value", response_model=HighValueConfirmationResponse)
def confirm_high_value_order_endpoint(
    payload: HighValueConfirmationRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> HighValueConfirmationResponse:
    try:
        return confirm_high_value_order(db, current_user, payload.confirmation_id)
    except ConfirmationError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None


@router.post("", response_model=PlacedOrderResponse, status_code=status.HTTP_201_CREATED)
def place_order_endpoint(
    payload: PlaceOrderRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> PlacedOrderResponse:
    try:
        return place_order(db, current_user, payload.confirmation_id)
    except ConfirmationError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None


@router.get("/{order_id}", response_model=OrderTrackingResponse)
def track_order(
    order_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> OrderTrackingResponse:
    order = get_order(db, current_user, order_id)
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found.")
    return order_response(order)


@router.post("/{order_id}/cancel", response_model=OrderTrackingResponse)
def cancel_order_endpoint(
    order_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> OrderTrackingResponse:
    try:
        order = cancel_order(db, current_user, order_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from None
    if order is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Order not found.")
    return order_response(order)
