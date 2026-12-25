from decimal import Decimal

from pydantic import BaseModel, Field

from backend.app.schemas.cart import CartItemResponse, CartRestaurantResponse
from backend.app.schemas.types import UtcDateTime


class OrderPreviewResponse(BaseModel):
    confirmation_id: str
    restaurant: CartRestaurantResponse
    items: list[CartItemResponse]
    subtotal: Decimal
    expires_at: UtcDateTime
    requires_extra_confirmation: bool = False


class HighValueConfirmationRequest(BaseModel):
    confirmation_id: str = Field(min_length=36, max_length=36)


class HighValueConfirmationResponse(BaseModel):
    confirmation_id: str
    restaurant: CartRestaurantResponse
    subtotal: Decimal
    requires_extra_confirmation: bool
    extra_confirmed: bool
    expires_at: UtcDateTime
