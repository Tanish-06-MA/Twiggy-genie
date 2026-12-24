from dataclasses import dataclass
from typing import Callable, Iterable, Literal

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


@dataclass(frozen=True)
class RestaurantSearchFilterCounts:
    restaurants_before_filtering: int
    after_city_filtering: int
    after_dietary_allergen_eligibility: int
    after_cuisine_rating_price_filters: int
    after_availability_filtering: int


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
    availability: Literal["any", "open", "closed"] = "any",
    now=None,
    on_diagnostics: Callable[[RestaurantSearchFilterCounts], None] | None = None,
) -> list[RestaurantMatch]:
    if availability not in {"any", "open", "closed"}:
        raise ValueError("availability must be 'any', 'open', or 'closed'")
    # Keep the legacy open_now flag working for existing callers.
    selected_availability = availability
    if selected_availability == "any" and open_now:
        selected_availability = "open"
    restaurants = list(restaurants)
    selected_city = ((city.strip() if city else "") or user.city or "").strip().casefold()
    selected_cuisine = cuisine.strip().casefold() if cuisine else None
    city_matches = [
        restaurant for restaurant in restaurants
        if not selected_city or restaurant.city.strip().casefold() == selected_city
    ]
    dietary_matches: list[tuple[Restaurant, list[Dish]]] = []
    for restaurant in city_matches:
        available_dishes = eligible_dishes(user, restaurant.dishes)
        if available_dishes:
            dietary_matches.append((restaurant, available_dishes))

    filtered_matches: list[tuple[Restaurant, list[Dish]]] = []
    for restaurant, available_dishes in dietary_matches:
        if selected_cuisine and restaurant.cuisine.strip().casefold() != selected_cuisine:
            continue
        if min_rating is not None and restaurant.rating < min_rating:
            continue
        if max_price is not None:
            available_dishes = [dish for dish in available_dishes if dish.price <= max_price]
        if not available_dishes:
            continue
        filtered_matches.append((restaurant, available_dishes))

    matches: list[RestaurantMatch] = []
    for restaurant, available_dishes in filtered_matches:
        open_status = is_restaurant_open(restaurant.open_hours, restaurant.is_open, now=now)
        if selected_availability == "open" and not open_status:
            continue
        if selected_availability == "closed" and open_status:
            continue
        matches.append(RestaurantMatch(restaurant, available_dishes, open_status))

    if on_diagnostics is not None:
        on_diagnostics(
            RestaurantSearchFilterCounts(
                restaurants_before_filtering=len(restaurants),
                after_city_filtering=len(city_matches),
                after_dietary_allergen_eligibility=len(dietary_matches),
                after_cuisine_rating_price_filters=len(filtered_matches),
                after_availability_filtering=len(matches),
            )
        )
    return matches
