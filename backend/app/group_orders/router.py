from __future__ import annotations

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
from backend.app.schemas.tracking import OrderTrackingResponse
from backend.app.schemas.group_order import (
    GroupHighValueConfirmationResponse,
    GroupOrderConfirmationRequest,
    GroupOrderCreateRequest,
    GroupOrderDetailResponse,
    GroupOrderItemCreateRequest,
    GroupOrderItemUpdateRequest,
    GroupOrderJoinRequest,
    GroupOrderListResponse,
    GroupOrderPlacedResponse,
    GroupOrderPreviewResponse,
)
from backend.app.services.group_order_service import (
    GroupOrderError,
    add_group_item,
    cancel_group_order,
    confirm_high_value_group_order,
    create_group_order,
    get_group_order_for_member,
    get_group_placed_order_for_member,
    group_detail_response,
    group_summary_response,
    join_group_order,
    list_user_groups,
    lock_group_order,
    place_group_order,
    preview_group_order,
    remove_group_item,
    remove_group_member,
    unlock_group_order,
    update_group_item,
)
from backend.app.services.order_tracking import order_response


router = APIRouter(prefix="/api/group-orders", tags=["group-orders"])
_TERMINAL_ORDER_STATUSES = frozenset({"delivered", "cancelled"})
_DEFAULT_GROUP_STREAM_POLL_SECONDS = 5.0
_HEARTBEAT_INTERVAL_SECONDS = 25.0


def get_group_order_stream_session_factory() -> sessionmaker:
    return SessionLocal


def _group_stream_poll_seconds() -> float:
    try:
        return max(
            0.05,
            float(os.getenv("ORDER_STREAM_POLL_SECONDS", _DEFAULT_GROUP_STREAM_POLL_SECONDS)),
        )
    except (TypeError, ValueError):
        return _DEFAULT_GROUP_STREAM_POLL_SECONDS


def _serialize_order(order) -> dict:
    return OrderTrackingResponse.model_validate(order_response(order)).model_dump(
        mode="json"
    )


def _auth_and_load_group_order(
    session_factory: sessionmaker,
    credentials: HTTPAuthorizationCredentials | None,
    group_id: int,
) -> tuple[int, dict]:
    with session_factory() as db:
        user = resolve_user_from_credentials(credentials, db)
        order = get_group_placed_order_for_member(db, user, group_id)
        return user.id, _serialize_order(order)


def _poll_group_order(
    session_factory: sessionmaker,
    user_id: int,
    group_id: int,
) -> tuple[str, dict | None]:
    with session_factory() as poll_db:
        user = poll_db.get(User, user_id)
        if user is None or not user.is_active:
            return "unauthorized", None
        try:
            order = get_group_placed_order_for_member(poll_db, user, group_id)
        except GroupOrderError:
            return "not_found", None
        return "ok", _serialize_order(order)


def _handle(fn):
    try:
        return fn()
    except GroupOrderError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None


@router.get("", response_model=GroupOrderListResponse)
def list_groups_endpoint(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderListResponse:
    groups = list_user_groups(db, current_user)
    return GroupOrderListResponse(
        groups=[group_summary_response(group, current_user.id) for group in groups]
    )


@router.post("", response_model=GroupOrderDetailResponse, status_code=status.HTTP_201_CREATED)
def create_group_endpoint(
    payload: GroupOrderCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderDetailResponse:
    group = _handle(
        lambda: create_group_order(
            db, current_user, payload.restaurant_id, name=payload.name
        )
    )
    return GroupOrderDetailResponse.model_validate(
        group_detail_response(group, current_user.id)
    )


@router.post("/join", response_model=GroupOrderDetailResponse)
def join_group_endpoint(
    payload: GroupOrderJoinRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderDetailResponse:
    group = _handle(lambda: join_group_order(db, current_user, payload.invite_code))
    return GroupOrderDetailResponse.model_validate(
        group_detail_response(group, current_user.id)
    )


@router.get("/{group_id}", response_model=GroupOrderDetailResponse)
def get_group_endpoint(
    group_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderDetailResponse:
    group = _handle(lambda: get_group_order_for_member(db, current_user, group_id))
    return GroupOrderDetailResponse.model_validate(
        group_detail_response(group, current_user.id)
    )


@router.post("/{group_id}/items", response_model=GroupOrderDetailResponse)
def add_item_endpoint(
    group_id: int,
    payload: GroupOrderItemCreateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderDetailResponse:
    group = _handle(
        lambda: add_group_item(db, current_user, group_id, payload.dish_id, payload.quantity)
    )
    return GroupOrderDetailResponse.model_validate(
        group_detail_response(group, current_user.id)
    )


@router.patch("/{group_id}/items/{item_id}", response_model=GroupOrderDetailResponse)
def update_item_endpoint(
    group_id: int,
    item_id: int,
    payload: GroupOrderItemUpdateRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderDetailResponse:
    group = _handle(
        lambda: update_group_item(db, current_user, group_id, item_id, payload.quantity)
    )
    return GroupOrderDetailResponse.model_validate(
        group_detail_response(group, current_user.id)
    )


@router.delete("/{group_id}/items/{item_id}", response_model=GroupOrderDetailResponse)
def remove_item_endpoint(
    group_id: int,
    item_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderDetailResponse:
    group = _handle(lambda: remove_group_item(db, current_user, group_id, item_id))
    return GroupOrderDetailResponse.model_validate(
        group_detail_response(group, current_user.id)
    )


@router.delete("/{group_id}/members/{member_user_id}", response_model=GroupOrderDetailResponse)
def remove_member_endpoint(
    group_id: int,
    member_user_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderDetailResponse:
    group = _handle(
        lambda: remove_group_member(db, current_user, group_id, member_user_id)
    )
    return GroupOrderDetailResponse.model_validate(
        group_detail_response(group, current_user.id)
    )


@router.post("/{group_id}/lock", response_model=GroupOrderDetailResponse)
def lock_group_endpoint(
    group_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderDetailResponse:
    group = _handle(lambda: lock_group_order(db, current_user, group_id))
    return GroupOrderDetailResponse.model_validate(
        group_detail_response(group, current_user.id)
    )


@router.post("/{group_id}/unlock", response_model=GroupOrderDetailResponse)
def unlock_group_endpoint(
    group_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderDetailResponse:
    group = _handle(lambda: unlock_group_order(db, current_user, group_id))
    return GroupOrderDetailResponse.model_validate(
        group_detail_response(group, current_user.id)
    )


@router.post("/{group_id}/cancel", response_model=GroupOrderDetailResponse)
def cancel_group_endpoint(
    group_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderDetailResponse:
    group = _handle(lambda: cancel_group_order(db, current_user, group_id))
    return GroupOrderDetailResponse.model_validate(
        group_detail_response(group, current_user.id)
    )


@router.post("/{group_id}/preview", response_model=GroupOrderPreviewResponse)
def preview_group_endpoint(
    group_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderPreviewResponse:
    result = _handle(lambda: preview_group_order(db, current_user, group_id))
    return GroupOrderPreviewResponse.model_validate(result)


@router.post("/{group_id}/confirm-high-value", response_model=GroupHighValueConfirmationResponse)
def confirm_high_value_group_endpoint(
    group_id: int,
    payload: GroupOrderConfirmationRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupHighValueConfirmationResponse:
    result = _handle(
        lambda: confirm_high_value_group_order(
            db, current_user, group_id, payload.confirmation_id
        )
    )
    return GroupHighValueConfirmationResponse.model_validate(result)


@router.post("/{group_id}/place", response_model=GroupOrderPlacedResponse)
def place_group_endpoint(
    group_id: int,
    payload: GroupOrderConfirmationRequest,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> GroupOrderPlacedResponse:
    result = _handle(
        lambda: place_group_order(db, current_user, group_id, payload.confirmation_id)
    )
    return GroupOrderPlacedResponse.model_validate(result)


@router.get("/{group_id}/order", response_model=OrderTrackingResponse)
def track_group_order_endpoint(
    group_id: int,
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> OrderTrackingResponse:
    order = _handle(lambda: get_group_placed_order_for_member(db, current_user, group_id))
    return OrderTrackingResponse.model_validate(order_response(order))


@router.get("/{group_id}/order/stream")
async def stream_group_order_status(
    group_id: int,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
    session_factory: Annotated[
        sessionmaker, Depends(get_group_order_stream_session_factory)
    ],
):
    # Short-lived worker-thread sessions only; never hold Depends(get_db) across SSE.
    try:
        user_id, initial_payload = await asyncio.to_thread(
            _auth_and_load_group_order,
            session_factory,
            credentials,
            group_id,
        )
    except GroupOrderError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None

    poll_seconds = _group_stream_poll_seconds()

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
                    _poll_group_order, session_factory, user_id, group_id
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
