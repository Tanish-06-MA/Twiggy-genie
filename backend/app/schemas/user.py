from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class UserSignup(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$", max_length=255)
    password: str = Field(min_length=8)
    city: str = Field(default="Bengaluru", max_length=50)
    diet: str = Field(default="nonveg", max_length=20)
    allergens: list[str] = Field(default_factory=list)


class UserLogin(BaseModel):
    email: str = Field(pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$", max_length=255)
    password: str = Field(min_length=1)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    email: str
    city: str
    diet: str
    allergens: list[str]
    created_at: datetime


class UserProfileResponse(UserResponse):
    is_active: bool


class EvaluationTokenRequest(BaseModel):
    diet: Literal["veg", "jain", "eggetarian", "nonveg"]
    allergens: list[str]
    city: str = Field(min_length=1, max_length=50)
    budget: Decimal = Field(gt=0, max_digits=10, decimal_places=2)

    @field_validator("city")
    @classmethod
    def city_must_not_be_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("city must not be blank")
        return value


class EvaluationUserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    diet: str
    allergens: list[str]
    city: str
    budget: Decimal
    is_active: bool


class EvaluationTokenResponse(BaseModel):
    token: str
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: EvaluationUserResponse
