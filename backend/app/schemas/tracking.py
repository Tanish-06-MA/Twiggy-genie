from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from backend.app.schemas.cart import CartItemResponse, CartRestaurantResponse
from backend.app.schemas.types import UtcDateTime


class OrderTrackingResponse(BaseModel):
    order_id: int
    restaurant: CartRestaurantResponse
    items: list[CartItemResponse]
    subtotal: Decimal
    status: str
    created_at: UtcDateTime
    cancelled_at: UtcDateTime | None


class OrderHistoryResponse(BaseModel):
    orders: list[OrderTrackingResponse]
    total: int
    limit: int
    offset: int


class UsualOrderItemResponse(BaseModel):
    dish_id: str
    name: str
    quantity: int
    historical_unit_price: Decimal
    current_unit_price: Decimal | None = None
    price_changed: bool = False
    available: bool
    eligible: bool
    allergen_metadata_status: Literal["listed", "unknown"] = "unknown"
    issue: str | None = None


class UsualOrderRestaurantResponse(BaseModel):
    id: str
    name: str
    is_open: bool | None = None
    open_hours: str | None = None


class UsualOrderResponse(BaseModel):
    found: bool
    order_count: int = 0
    last_ordered_at: UtcDateTime | None = None
    restaurant: UsualOrderRestaurantResponse | None = None
    items: list[UsualOrderItemResponse] = []
    historical_subtotal: Decimal | None = None
    live_subtotal: Decimal | None = None
    budget: Decimal | None = None
    within_budget: bool | None = None
    eligible_to_repeat: bool = False
    issues: list[str] = []
    allergen_notice: str | None = None
    message: str | None = None
