from dataclasses import dataclass
from typing import Iterable

from backend.app.models.dish import Dish
from backend.app.models.restaurant import Restaurant
from backend.app.models.user import User
from backend.app.services.dietary_guardrails import GuardrailViolation, validate_dish_for_user
from backend.app.services.opening_hours import is_restaurant_open


@dataclass(frozen=True)
class RestaurantMatch:
    restaurant: Restaurant
    eligible_dishes: list[Dish]
    is_open_now: bool


def eligible_dishes(user: User, dishes: Iterable[Dish]) -> list[Dish]:
    eligible: list[Dish] = []
    for dish in dishes:
        try:
            validate_dish_for_user(user, dish)
        except GuardrailViolation:
            continue
        eligible.append(dish)
    return eligible


def search_restaurants(
    restaurants: Iterable[Restaurant],
    user: User,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    min_rating: float | None = None,
    max_price: int | None = None,
    open_now: bool = False,
    now=None,
) -> list[RestaurantMatch]:
    selected_city = ((city.strip() if city else "") or user.city or "").strip().casefold()
    selected_cuisine = cuisine.strip().casefold() if cuisine else None
    matches: list[RestaurantMatch] = []

    for restaurant in restaurants:
        if selected_city and restaurant.city.strip().casefold() != selected_city:
            continue
        if selected_cuisine and restaurant.cuisine.strip().casefold() != selected_cuisine:
            continue
        if min_rating is not None and restaurant.rating < min_rating:
            continue

        available_dishes = eligible_dishes(user, restaurant.dishes)
        if max_price is not None:
            available_dishes = [dish for dish in available_dishes if dish.price <= max_price]
        if not available_dishes:
            continue

        open_status = is_restaurant_open(restaurant.open_hours, restaurant.is_open, now=now)
        if open_now and not open_status:
            continue
        matches.append(RestaurantMatch(restaurant, available_dishes, open_status))

    return matches
