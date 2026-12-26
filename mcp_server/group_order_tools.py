from __future__ import annotations

from typing import Annotated, Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from backend.app.database import SessionLocal
from backend.app.models.user import User
from backend.app.schemas.group_order import (
    GroupHighValueConfirmationResponse,
    GroupOrderDetailResponse,
    GroupOrderPlacedResponse,
    GroupOrderPreviewResponse,
)
from backend.app.services.group_order_service import (
    GroupOrderError,
    add_group_item as add_group_item_service,
    confirm_high_value_group_order as confirm_high_value_group_service,
    create_group_order as create_group_order_service,
    get_group_order_for_member as get_group_order_service,
    group_detail_response,
    join_group_order as join_group_order_service,
    lock_group_order as lock_group_order_service,
    place_group_order as place_group_order_service,
    preview_group_order as preview_group_order_service,
)
from mcp_server.auth import get_authenticated_user_id


def _load_active_user(db) -> User:
    user = db.get(User, get_authenticated_user_id())
    if user is None or not user.is_active:
        raise ToolError("Authenticated user profile was not found or is inactive.")
    return user


def register_group_order_tools(server) -> None:
    @server.tool(
        name="group_order",
        description="Group order: create, join, view, add_item, lock, preview.",
        structured_output=True,
    )
    def group_order(
        action: Literal["create", "join", "view", "add_item", "lock", "preview"],
        group_id: int = 0,
        restaurant_id: str = "",
        name: str = "",
        invite_code: str = "",
        dish_id: str = "",
        quantity: int = 1,
    ) -> dict:
        db = SessionLocal()
        try:
            user = _load_active_user(db)
            if action == "create":
                if not restaurant_id.strip():
                    raise ToolError("restaurant_id is required to create a group order.")
                group = create_group_order_service(
                    db, user, restaurant_id.strip(), name=name.strip() or None
                )
                return GroupOrderDetailResponse.model_validate(
                    group_detail_response(group, user.id)
                ).model_dump(mode="json")
            if action == "join":
                if not invite_code.strip():
                    raise ToolError("invite_code is required to join a group order.")
                group = join_group_order_service(db, user, invite_code.strip())
                return GroupOrderDetailResponse.model_validate(
                    group_detail_response(group, user.id)
                ).model_dump(mode="json")
            if group_id < 1:
                raise ToolError("group_id is required for this group order action.")
            if action == "view":
                group = get_group_order_service(db, user, group_id)
                return GroupOrderDetailResponse.model_validate(
                    group_detail_response(group, user.id)
                ).model_dump(mode="json")
            if action == "add_item":
                if not dish_id.strip():
                    raise ToolError("dish_id is required to add a group item.")
                group = add_group_item_service(
                    db, user, group_id, dish_id.strip(), quantity
                )
                return GroupOrderDetailResponse.model_validate(
                    group_detail_response(group, user.id)
                ).model_dump(mode="json")
            if action == "lock":
                group = lock_group_order_service(db, user, group_id)
                return GroupOrderDetailResponse.model_validate(
                    group_detail_response(group, user.id)
                ).model_dump(mode="json")
            if action == "preview":
                return GroupOrderPreviewResponse.model_validate(
                    preview_group_order_service(db, user, group_id)
                ).model_dump(mode="json")
            raise ToolError("Unsupported group order action.")
        except GroupOrderError as exc:
            raise ToolError(exc.detail) from None
        finally:
            db.close()

    @server.tool(
        name="create_group_order",
        description="Start a group order at an open restaurant; returns group_id and invite_code.",
        structured_output=True,
    )
    def create_group_order(
        restaurant_id: Annotated[str, Field(min_length=1, max_length=10)],
        name: Annotated[str | None, Field(max_length=100)] = None,
    ) -> GroupOrderDetailResponse:
        db = SessionLocal()
        try:
            user = _load_active_user(db)
            group = create_group_order_service(db, user, restaurant_id, name=name)
            return GroupOrderDetailResponse.model_validate(
                group_detail_response(group, user.id)
            )
        except GroupOrderError as exc:
            raise ToolError(exc.detail) from None
        finally:
            db.close()

    @server.tool(
        name="join_group_order",
        description="Join an open group order with an invite code.",
        structured_output=True,
    )
    def join_group_order(
        invite_code: Annotated[str, Field(min_length=4, max_length=16)],
    ) -> GroupOrderDetailResponse:
        db = SessionLocal()
        try:
            user = _load_active_user(db)
            group = join_group_order_service(db, user, invite_code)
            return GroupOrderDetailResponse.model_validate(
                group_detail_response(group, user.id)
            )
        except GroupOrderError as exc:
            raise ToolError(exc.detail) from None
        finally:
            db.close()

    @server.tool(
        name="get_group_order",
        description="View group participants, item attribution, subtotal, and status.",
        structured_output=True,
    )
    def get_group_order(
        group_id: Annotated[int, Field(ge=1)],
    ) -> GroupOrderDetailResponse:
        db = SessionLocal()
        try:
            user = _load_active_user(db)
            group = get_group_order_service(db, user, group_id)
            return GroupOrderDetailResponse.model_validate(
                group_detail_response(group, user.id)
            )
        except GroupOrderError as exc:
            raise ToolError(exc.detail) from None
        finally:
            db.close()

    @server.tool(
        name="add_group_item",
        description="Add a dish to an open group order under your diet/allergen rules.",
        structured_output=True,
    )
    def add_group_item(
        group_id: Annotated[int, Field(ge=1)],
        dish_id: Annotated[str, Field(min_length=1, max_length=10)],
        quantity: Annotated[int, Field(ge=1, le=99)] = 1,
    ) -> GroupOrderDetailResponse:
        db = SessionLocal()
        try:
            user = _load_active_user(db)
            group = add_group_item_service(db, user, group_id, dish_id, quantity)
            return GroupOrderDetailResponse.model_validate(
                group_detail_response(group, user.id)
            )
        except GroupOrderError as exc:
            raise ToolError(exc.detail) from None
        finally:
            db.close()

    @server.tool(
        name="lock_group_order",
        description="Organizer: finalize/lock a group order before previewing.",
        structured_output=True,
    )
    def lock_group_order(
        group_id: Annotated[int, Field(ge=1)],
    ) -> GroupOrderDetailResponse:
        db = SessionLocal()
        try:
            user = _load_active_user(db)
            group = lock_group_order_service(db, user, group_id)
            return GroupOrderDetailResponse.model_validate(
                group_detail_response(group, user.id)
            )
        except GroupOrderError as exc:
            raise ToolError(exc.detail) from None
        finally:
            db.close()

    @server.tool(
        name="preview_group_order",
        description="Organizer: create checkout preview for a locked group order.",
        structured_output=True,
    )
    def preview_group_order(
        group_id: Annotated[int, Field(ge=1)],
    ) -> GroupOrderPreviewResponse:
        db = SessionLocal()
        try:
            user = _load_active_user(db)
            return GroupOrderPreviewResponse.model_validate(
                preview_group_order_service(db, user, group_id)
            )
        except GroupOrderError as exc:
            raise ToolError(exc.detail) from None
        finally:
            db.close()

    # Exposed for authenticated MCP clients; intentionally EXCLUDED from AGENT_TOOL_NAMES
    # so the LLM can never self-confirm or place a group order.
    @server.tool(
        name="confirm_high_value_group_order",
        description="Organizer: record extra confirmation for a locked group order above INR 2,000.",
        structured_output=True,
    )
    def confirm_high_value_group_order(
        group_id: Annotated[int, Field(ge=1)],
        confirmation_id: Annotated[str, Field(min_length=1, max_length=64)],
    ) -> GroupHighValueConfirmationResponse:
        db = SessionLocal()
        try:
            user = _load_active_user(db)
            return GroupHighValueConfirmationResponse.model_validate(
                confirm_high_value_group_service(db, user, group_id, confirmation_id)
            )
        except GroupOrderError as exc:
            raise ToolError(exc.detail) from None
        finally:
            db.close()

    @server.tool(
        name="place_group_order",
        description="Organizer: place a locked group order with a valid confirmation_id.",
        structured_output=True,
    )
    def place_group_order(
        group_id: Annotated[int, Field(ge=1)],
        confirmation_id: Annotated[str, Field(min_length=1, max_length=64)],
    ) -> GroupOrderPlacedResponse:
        db = SessionLocal()
        try:
            user = _load_active_user(db)
            return GroupOrderPlacedResponse.model_validate(
                place_group_order_service(db, user, group_id, confirmation_id)
            )
        except GroupOrderError as exc:
            raise ToolError(exc.detail) from None
        finally:
            db.close()
