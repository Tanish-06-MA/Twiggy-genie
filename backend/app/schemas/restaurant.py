from pydantic import BaseModel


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


class RestaurantMenuResponse(BaseModel):
    restaurant_id: str
    restaurant_name: str
    city: str
    cuisine: str
    dishes: list[DishMenuItem]
