from pydantic import BaseModel
from typing import Literal


class DishMenuItem(BaseModel):
    id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: str | None
    price: int
    prep_minutes: int
    rating: float


class RestaurantSearchItem(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    is_open: bool
    eligible_dish_count: int
    lowest_eligible_dish_price: int


class RestaurantSearchResponse(BaseModel):
    results: list[RestaurantSearchItem]
    page: int
    page_size: int
    total: int


class MCPRestaurantSearchItem(RestaurantSearchItem):
    # Scheduled daily hours; is_open is the separately evaluated current status.
    open_hours: str | None


class RestaurantSearchFilterCountsResponse(BaseModel):
    restaurants_before_filtering: int
    after_city_filtering: int
    after_dietary_allergen_eligibility: int
    after_cuisine_rating_price_filters: int
    after_availability_filtering: int


class RestaurantSearchDiagnosticsResponse(BaseModel):
    city: str | None
    availability: Literal["any", "open", "closed"]
    cuisine: str | None
    min_rating: float | None
    max_price: int | None
    open_now: bool
    page: int
    page_size: int
    user_diet: str
    user_allergen_count: int
    filter_counts: RestaurantSearchFilterCountsResponse


class MCPRestaurantSearchResponse(BaseModel):
    results: list[MCPRestaurantSearchItem]
    page: int
    page_size: int
    total: int
    diagnostics: RestaurantSearchDiagnosticsResponse


class RestaurantMenuResponse(BaseModel):
    restaurant_id: str
    restaurant_name: str
    city: str
    cuisine: str
    dishes: list[DishMenuItem]
