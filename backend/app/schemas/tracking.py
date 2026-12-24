from decimal import Decimal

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
