from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


SupportedDiet = Literal["veg", "jain", "eggetarian", "nonveg"]
_EMAIL_PATTERN = r"^[^\s@]+@[^\s@]+\.[^\s@]+$"


def _normalize_email(value: object) -> object:
    if isinstance(value, str):
        return value.strip().lower()
    return value


def _strip_non_blank(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("must not be blank")
    return cleaned


def _normalize_allergens(value: list[str] | None) -> list[str] | None:
    if value is None:
        return None
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise ValueError("allergens must contain only strings")
        entry = item.strip()
        if not entry:
            raise ValueError("allergens must not contain blank entries")
        if len(entry) > 40:
            raise ValueError("allergen names must be at most 40 characters")
        key = entry.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(entry)
    return cleaned


class UserSignup(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    email: str = Field(pattern=_EMAIL_PATTERN, max_length=255)
    password: str = Field(min_length=8)
    city: str = Field(default="Bengaluru", min_length=1, max_length=50)
    diet: SupportedDiet = "nonveg"
    allergens: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        return _normalize_email(value)

    @field_validator("name", "city")
    @classmethod
    def text_field_must_not_be_blank(cls, value: str) -> str:
        cleaned = _strip_non_blank(value)
        assert cleaned is not None
        return cleaned

    @field_validator("allergens")
    @classmethod
    def allergens_must_be_clean(cls, value: list[str]) -> list[str]:
        cleaned = _normalize_allergens(value)
        assert cleaned is not None
        return cleaned


class UserLogin(BaseModel):
    email: str = Field(pattern=_EMAIL_PATTERN, max_length=255)
    password: str = Field(min_length=1)

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> object:
        return _normalize_email(value)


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
    budget: Decimal


class UserProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    city: str | None = Field(default=None, min_length=1, max_length=50)
    diet: SupportedDiet | None = None
    allergens: list[str] | None = Field(default=None, max_length=30)
    budget: Decimal | None = Field(default=None, gt=0, max_digits=10, decimal_places=2)

    @field_validator("name", "city")
    @classmethod
    def text_field_must_not_be_blank(cls, value: str | None) -> str | None:
        return _strip_non_blank(value)

    @field_validator("allergens")
    @classmethod
    def allergens_must_be_clean(cls, value: list[str] | None) -> list[str] | None:
        return _normalize_allergens(value)


class EvaluationTokenRequest(BaseModel):
    diet: SupportedDiet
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
