from decimal import Decimal

from pydantic import BaseModel

from backend.app.schemas.cart import CartItemResponse, CartRestaurantResponse
from backend.app.schemas.types import UtcDateTime


class OrderPreviewResponse(BaseModel):
    confirmation_id: str
    restaurant: CartRestaurantResponse
    items: list[CartItemResponse]
    subtotal: Decimal
    expires_at: UtcDateTime
