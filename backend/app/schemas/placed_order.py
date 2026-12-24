from decimal import Decimal

from pydantic import BaseModel, Field

from backend.app.schemas.cart import CartItemResponse, CartRestaurantResponse
from backend.app.schemas.types import UtcDateTime


class PlaceOrderRequest(BaseModel):
    confirmation_id: str = Field(min_length=36, max_length=36)


class PlacedOrderResponse(BaseModel):
    order_id: int
    restaurant: CartRestaurantResponse
    items: list[CartItemResponse]
    subtotal: Decimal
    status: str
    created_at: UtcDateTime
