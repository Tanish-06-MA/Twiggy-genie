from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field

from backend.app.schemas.types import UtcDateTime


class CartItemCreate(BaseModel):
    dish_id: str = Field(min_length=1, max_length=10)
    quantity: int = Field(gt=0, le=99)


class CartItemUpdate(BaseModel):
    quantity: int = Field(gt=0, le=99)


class CartRestaurantResponse(BaseModel):
    id: str
    name: str


class CartItemResponse(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal


class CartResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    cart_id: int | None
    restaurant: CartRestaurantResponse | None
    items: list[CartItemResponse]
    subtotal: Decimal
    budget: Decimal
    created_at: UtcDateTime | None = None
    updated_at: UtcDateTime | None = None
