import asyncio
import json
import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy.orm import Session, sessionmaker

from backend.app.auth.dependencies import (
    bearer_scheme,
    get_current_user,
    resolve_user_from_credentials,
)
from backend.app.database import SessionLocal, get_db
from backend.app.models.user import User
from backend.app.schemas.order import (
    HighValueConfirmationRequest,
    HighValueConfirmationResponse,
    OrderPreviewResponse,
)
from backend.app.schemas.placed_order import PlaceOrderRequest, PlacedOrderResponse
from backend.app.schemas.tracking import (
    OrderHistoryResponse,
    OrderTrackingResponse,
    UsualOrderResponse,
)
from backend.app.services.cart_service import CartError
from backend.app.services.order_preview import (
    ConfirmationError,
    confirm_high_value_order,
    create_order_preview,
)
from backend.app.services.order_placement import place_order
from backend.app.services.order_tracking import (
    cancel_order,
    get_order,
    get_usual_order,
    list_orders,
    order_response,
)


router = APIRouter(prefix="/api/orders", tags=["orders"])
_TERMINAL_ORDER_STATUSES = frozenset({"delivered", "cancelled"})
DEFAULT_ORDER_STREAM_POLL_SECONDS = 5.0
_HEARTBEAT_INTERVAL_SECONDS = 25.0


def get_order_stream_session_factory() -> sessionmaker:
    return SessionLocal


def _order_stream_poll_seconds() -> float:
    try:
        return max(
            0.05,
            float(os.getenv("ORDER_STREAM_POLL_SECONDS", DEFAULT_ORDER_STREAM_POLL_SECONDS)),
        )
    except (TypeError, ValueError):
        return DEFAULT_ORDER_STREAM_POLL_SECONDS


def _serialize_tracking_payload(order) -> dict:
    return OrderTrackingResponse.model_validate(order_response(order)).model_dump(
        mode="json"
    )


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


@router.get("", response_model=OrderHistoryResponse)
def list_order_history_endpoint(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> OrderHistoryResponse:
    orders, total = list_orders(db, current_user, limit=limit, offset=offset)
    return OrderHistoryResponse(
        orders=[order_response(order) for order in orders],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/usual", response_model=UsualOrderResponse)
def get_usual_order_endpoint(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> UsualOrderResponse:
    try:
        return UsualOrderResponse.model_validate(get_usual_order(db, current_user))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from None


def _authenticate_and_load_order_snapshot(
    session_factory: sessionmaker,
    credentials: HTTPAuthorizationCredentials | None,
    order_id: int,
) -> tuple[int, dict]:
    with session_factory() as db:
        user = resolve_user_from_credentials(credentials, db)
        order = get_order(db, user, order_id)
        if order is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND, detail="Order not found."
            )
        return user.id, _serialize_tracking_payload(order)


def _poll_order_snapshot(
    session_factory: sessionmaker,
    user_id: int,
    order_id: int,
) -> tuple[str, dict | None]:
    with session_factory() as poll_db:
        user = poll_db.get(User, user_id)
        if user is None or not user.is_active:
            return "unauthorized", None
        order = get_order(poll_db, user, order_id)
        if order is None:
            return "not_found", None
        return "ok", _serialize_tracking_payload(order)


@router.get("/{order_id}/stream")
async def stream_order_status(
    order_id: int,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session_factory: Annotated[sessionmaker, Depends(get_order_stream_session_factory)],
):
    # Do NOT depend on get_db or get_current_user here: FastAPI keeps generator
    # dependencies open until StreamingResponse finishes, which would pin a DB
    # connection and transaction for the full lifetime of the SSE stream.
    user_id, initial_payload = await asyncio.to_thread(
        _authenticate_and_load_order_snapshot,
        session_factory,
        credentials,
        order_id,
    )
    poll_seconds = _order_stream_poll_seconds()

    async def events():
        last_signature = (initial_payload["status"], initial_payload["cancelled_at"])
        yield f"data: {json.dumps({'type': 'status', 'order': initial_payload}, ensure_ascii=False)}\n\n"
        if initial_payload["status"] in _TERMINAL_ORDER_STATUSES:
            return

        idle_elapsed = 0.0
        try:
            while True:
                await asyncio.sleep(poll_seconds)
                idle_elapsed += poll_seconds
                outcome, payload = await asyncio.to_thread(
                    _poll_order_snapshot, session_factory, user_id, order_id
                )
                if outcome == "unauthorized":
                    yield f"data: {json.dumps({'type': 'error', 'status': 401, 'message': 'Could not validate credentials'}, ensure_ascii=False)}\n\n"
                    return
                if outcome == "not_found" or payload is None:
                    yield f"data: {json.dumps({'type': 'error', 'status': 404, 'message': 'Order not found.'}, ensure_ascii=False)}\n\n"
                    return
                signature = (payload["status"], payload["cancelled_at"])
                if signature != last_signature:
                    last_signature = signature
                    idle_elapsed = 0.0
                    yield f"data: {json.dumps({'type': 'status', 'order': payload}, ensure_ascii=False)}\n\n"
                    if payload["status"] in _TERMINAL_ORDER_STATUSES:
                        return
                elif idle_elapsed >= _HEARTBEAT_INTERVAL_SECONDS:
                    idle_elapsed = 0.0
                    yield ": keep-alive\n\n"
        except asyncio.CancelledError:
            raise

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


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
