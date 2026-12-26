from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from backend.app.schemas.tracking import OrderTrackingResponse


GroupOrderStatus = Literal["open", "locked", "placed", "cancelled"]
GroupMemberRole = Literal["organizer", "member"]


class GroupOrderCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restaurant_id: str = Field(min_length=1, max_length=10)
    name: str | None = Field(default=None, max_length=100)

    @field_validator("restaurant_id")
    @classmethod
    def strip_restaurant_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("restaurant_id cannot be blank.")
        return cleaned

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        return cleaned or None


class GroupOrderJoinRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    invite_code: str = Field(min_length=4, max_length=16)

    @field_validator("invite_code")
    @classmethod
    def normalize_code(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("invite_code cannot be blank.")
        return cleaned


class GroupOrderItemCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dish_id: str = Field(min_length=1, max_length=10)
    quantity: int = Field(ge=1, le=99)

    @field_validator("dish_id")
    @classmethod
    def strip_dish_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("dish_id cannot be blank.")
        return cleaned


class GroupOrderItemUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=1, le=99)


class GroupOrderConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=1, max_length=64)


class GroupRestaurantInfo(BaseModel):
    id: str
    name: str
    is_open: bool | None = None


class GroupOrderItemResponse(BaseModel):
    id: int
    member_user_id: int
    member_name: str
    dish_id: str
    name: str
    quantity: int
    unit_price: Decimal
    line_total: Decimal
    can_edit: bool = False


class GroupMemberContributionResponse(BaseModel):
    user_id: int
    name: str
    role: GroupMemberRole
    item_count: int
    subtotal: Decimal
    joined_at: datetime


class GroupPreviewInfo(BaseModel):
    confirmation_id: str
    subtotal: Decimal
    expires_at: datetime
    requires_extra_confirmation: bool
    extra_confirmed: bool


class GroupOrderSummaryResponse(BaseModel):
    id: int
    invite_code: str
    name: str | None = None
    status: GroupOrderStatus
    restaurant: GroupRestaurantInfo
    organizer_id: int
    is_organizer: bool
    member_count: int
    item_count: int
    subtotal: Decimal
    expires_at: datetime
    is_expired: bool
    placed_order_id: int | None = None
    created_at: datetime
    updated_at: datetime


class GroupOrderListResponse(BaseModel):
    groups: list[GroupOrderSummaryResponse]


class GroupOrderDetailResponse(GroupOrderSummaryResponse):
    organizer_budget: Decimal
    members: list[GroupMemberContributionResponse]
    items: list[GroupOrderItemResponse]
    my_items: list[GroupOrderItemResponse]
    my_subtotal: Decimal
    active_preview: GroupPreviewInfo | None = None
    placed_order: OrderTrackingResponse | None = None


class GroupOrderPreviewResponse(BaseModel):
    group_id: int
    confirmation_id: str
    restaurant: GroupRestaurantInfo
    items: list[GroupOrderItemResponse]
    subtotal: Decimal
    expires_at: datetime
    requires_extra_confirmation: bool


class GroupHighValueConfirmationResponse(BaseModel):
    group_id: int
    confirmation_id: str
    subtotal: Decimal
    requires_extra_confirmation: bool
    extra_confirmed: bool
    expires_at: datetime


class GroupOrderPlacedResponse(BaseModel):
    group_id: int
    status: GroupOrderStatus
    order: OrderTrackingResponse
