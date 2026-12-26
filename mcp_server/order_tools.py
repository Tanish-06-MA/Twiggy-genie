from typing import Annotated

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from backend.app.database import SessionLocal
from backend.app.models.user import User
from backend.app.schemas.order import (
    HighValueConfirmationResponse,
    OrderPreviewResponse,
)
from backend.app.schemas.placed_order import PlacedOrderResponse
from backend.app.schemas.tracking import (
    OrderHistoryResponse,
    OrderTrackingResponse,
    UsualOrderResponse,
)
from backend.app.services.cart_service import CartError
from backend.app.services.order_preview import (
    ConfirmationError,
    confirm_high_value_order as confirm_high_value_order_service,
    create_order_preview,
)
from backend.app.services.order_placement import place_order as place_order_service
from backend.app.services.order_tracking import (
    cancel_order as cancel_order_service,
    get_order,
    get_usual_order as get_usual_order_service,
    list_orders as list_orders_service,
    order_response,
)
from mcp_server.auth import get_authenticated_user_id


def register_order_tools(server) -> None:
    @server.tool(
        name="preview_order",
        description="Revalidate the authenticated user's cart and create a short-lived order confirmation preview.",
        structured_output=True,
    )
    def preview_order() -> OrderPreviewResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            try:
                preview = create_order_preview(db, user)
            except CartError as exc:
                raise ToolError(exc.detail) from None
            return OrderPreviewResponse.model_validate(preview)
        finally:
            db.close()

    @server.tool(
        name="confirm_high_value_order",
        description="Record the additional explicit confirmation required before placing an order above INR 2,000.",
        structured_output=True,
    )
    def confirm_high_value_order(
        confirmation_id: Annotated[
            str,
            Field(
                min_length=36,
                max_length=36,
                pattern=r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$",
            ),
        ],
    ) -> HighValueConfirmationResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            try:
                result = confirm_high_value_order_service(db, user, confirmation_id)
            except ConfirmationError as exc:
                raise ToolError(str(exc)) from None
            return HighValueConfirmationResponse.model_validate(result)
        finally:
            db.close()

    @server.tool(
        name="place_order",
        description="Place an order using the authenticated user's current valid order confirmation.",
        structured_output=True,
    )
    def place_order(
        confirmation_id: Annotated[
            str,
            Field(
                min_length=36,
                max_length=36,
                pattern=r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$",
            ),
        ],
    ) -> PlacedOrderResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            try:
                result = place_order_service(db, user, confirmation_id)
            except ConfirmationError as exc:
                raise ToolError(str(exc)) from None
            return PlacedOrderResponse.model_validate(result)
        finally:
            db.close()

    @server.tool(
        name="list_order_history",
        description="List the authenticated user's recent orders newest-first with pagination.",
        structured_output=True,
    )
    def list_order_history(
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> OrderHistoryResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            try:
                orders, total = list_orders_service(db, user, limit=limit, offset=offset)
            except ValueError as exc:
                raise ToolError(str(exc)) from None
            return OrderHistoryResponse.model_validate({
                "orders": [order_response(order) for order in orders],
                "total": total,
                "limit": limit,
                "offset": offset,
            })
        finally:
            db.close()

    @server.tool(
        name="get_usual_order",
        description="Find the authenticated user's most frequent/recent order and revalidate live availability, prices, diet, allergens, and budget.",
        structured_output=True,
    )
    def get_usual_order() -> UsualOrderResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            try:
                result = get_usual_order_service(db, user)
            except ValueError as exc:
                raise ToolError(str(exc)) from None
            return UsualOrderResponse.model_validate(result)
        finally:
            db.close()

    @server.tool(
        name="track_order",
        description="Track an order owned by the authenticated user using the current order status simulator.",
        structured_output=True,
    )
    def track_order(
        order_id: Annotated[int, Field(gt=0)],
    ) -> OrderTrackingResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            order = get_order(db, user, order_id)
            if order is None:
                raise ToolError("Order not found.")
            return OrderTrackingResponse.model_validate(order_response(order))
        finally:
            db.close()

    @server.tool(
        name="cancel_order",
        description="Cancel an order owned by the authenticated user while its current status allows cancellation.",
        structured_output=True,
    )
    def cancel_order(
        order_id: Annotated[int, Field(gt=0)],
    ) -> OrderTrackingResponse:
        db = SessionLocal()
        try:
            user = db.get(User, get_authenticated_user_id())
            if user is None or not user.is_active:
                raise ToolError("Authenticated user profile was not found or is inactive.")
            try:
                order = cancel_order_service(db, user, order_id)
            except ValueError as exc:
                raise ToolError(str(exc)) from None
            if order is None:
                raise ToolError("Order not found.")
            return OrderTrackingResponse.model_validate(order_response(order))
        finally:
            db.close()
